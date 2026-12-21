"""Sound suite: interactive sound tests, run step by step with the operator (router on/off,
dial settings, tapping the bit, motion only). Each step is marked by wall-clock start/end in a
marks file; the analysis cuts those spans out of the time-stamped recording (audio.py writes
5-minute .wav/.flac segments, each with (sample, wall time) anchors) and measures them:

  spindle  rpm from the tooth-pass series with NO rpm hint (so dial 1..6 can be measured),
           how steadily it is heard, level and band levels
  tap      each tap found from the envelope; the ringing modes (FFT of 0.25 s after each tap),
           and how many taps each mode is seen in
  motion / anything else: level, band levels, flatness

    uv run python soundsuite.py mark ../2026-12-19/sound-suite/marks.csv "spindle dial 1" start
    uv run python soundsuite.py report ../2026-12-19/sound-suite/marks.csv ../2026-12-19/rec/audio
"""
from __future__ import annotations

import csv
import json
import re
import sys
import time
from pathlib import Path

import numpy as np

import acoustic
from audio import fit_anchors, load_anchors, read_segment

FS = acoustic.FS
HOP_S = 0.25  # spindle frames every 0.25 s
TAP_WIN_S = 0.25  # ringing analysed after each tap
TAP_MIN_GAP_S = 0.3
MODE_LO, MODE_HI = 80.0, 8000.0
MODE_TOL_HZ = 15.0


# ---------------------------------------------------------------- recording access
def _segments(audio_dir: Path) -> list[tuple[Path, float, float, int]]:
    """(file, t_start, rate, n_samples) for each recorded segment that has anchors."""
    out = []
    for anc in sorted(Path(audio_dir).glob("*.anchors.csv")):
        stem = str(anc)[: -len(".anchors.csv")]
        f = next((Path(stem + s) for s in (".flac", ".wav") if Path(stem + s).exists()), None)
        if f is None:
            continue
        n, t = load_anchors(anc)
        if not n:
            continue
        t0, rate = fit_anchors(n, t)
        out.append((f, t0, rate, n[-1] + int(rate * 0.1)))
    return out


def audio_between(audio_dir: Path, t_start: float, t_end: float) -> np.ndarray:
    """Float samples (full scale 1) recorded between two wall-clock times, across segments."""
    if t_end <= t_start:
        raise ValueError("end before start")
    parts = []
    for f, t0, rate, n_est in _segments(audio_dir):
        if t0 > t_end or t0 + n_est / rate < t_start:
            continue
        x = read_segment(f).astype(np.float64) / 32768.0
        a = max(0, int(round((t_start - t0) * rate)))
        b = min(len(x), int(round((t_end - t0) * rate)))
        if b > a:
            parts.append(x[a:b])
    if not parts:
        raise LookupError(f"no recording covers {t_start:.1f}..{t_end:.1f}")
    return np.concatenate(parts)


# ---------------------------------------------------------------- analyses
def _level(x: np.ndarray) -> float:
    ms = float(np.mean(x ** 2)) if len(x) else 0.0
    return round(10 * np.log10(ms), 1) if ms > 0 else acoustic.SILENT_DB


def general_segment(x: np.ndarray, fs: int = FS) -> dict:
    f = acoustic.features(x[-min(len(x), fs * 4):], fs)
    return {"secs": round(len(x) / fs, 2), "level_db": _level(x), "peak": round(float(np.max(np.abs(x))), 3),
            "bands_db": [round(b, 1) for b in f["bands_db"]], "flatness": round(f["flatness"], 3)}


# Carbide 3D compact router speed dial, nominal rpm (measured 2026-12-19: dial 1 = 10,900).
# The dial picks which octave the harmonic search looks in: with no tool engaged the odd
# harmonics are weak, so the harmonic series alone can't tell 11k from 22k.
DIAL_RPM = {1: 10_000, 2: 12_000, 3: 17_000, 4: 22_000, 5: 27_000, 6: 30_000}


def dial_of(label: str) -> int | None:
    m = re.search(r"dial\s*(\d)", label.lower())
    return int(m.group(1)) if m and int(m.group(1)) in DIAL_RPM else None


def spindle_segment(x: np.ndarray, fs: int = FS, flutes: int = 2, rpm_hint: float | None = None) -> dict:
    """Spindle speed frame by frame (searched +-25 % around rpm_hint when given), then the
    median of the frames that agree."""
    out = general_segment(x, fs)
    hop, win = int(HOP_S * fs), acoustic.WINDOW
    hz = []
    n_frames = 0
    for e in range(win, len(x) + 1, hop):
        n_frames += 1
        f = acoustic.features(x[e - win:e], fs, flutes=flutes, rpm_hint=rpm_hint)
        if f["spindle_hz"] is not None and np.isfinite(f["spindle_hz"]):
            hz.append(f["spindle_hz"])
    if not hz:
        return {**out, "rpm": None, "heard_frac": 0.0, "frames": n_frames}
    med = float(np.median(hz))
    agree = [h for h in hz if abs(h - med) <= 0.03 * med]
    if not agree:
        return {**out, "rpm": None, "heard_frac": 0.0, "frames": n_frames}
    return {**out, "rpm": round(float(np.median(agree)) * 60), "rpm_spread": round((max(agree) - min(agree)) * 60),
            "tooth_hz": round(float(np.median(agree)) * flutes, 1),
            "heard_frac": round(len(agree) / max(1, n_frames), 2), "frames": n_frames}


def _peaks(db: np.ndarray, freqs: np.ndarray, k: int = 6) -> list[tuple[float, float]]:
    floor = acoustic._local_floor(db)
    lo, hi = np.searchsorted(freqs, MODE_LO), np.searchsorted(freqs, MODE_HI)
    idx = [i for i in range(max(lo, 1), min(hi, len(db) - 1))
           if db[i] >= db[i - 1] and db[i] > db[i + 1] and db[i] - floor[i] > 10.0]
    idx = sorted(idx, key=lambda i: -db[i])[:k]
    return [(float(freqs[i]), float(db[i])) for i in idx]


def tap_segment(x: np.ndarray, fs: int = FS) -> dict:
    """Taps = envelope peaks well above the segment's median envelope; modes = spectral peaks
    of the ringing after each tap, grouped across taps."""
    out = general_segment(x, fs)
    env = np.convolve(np.abs(x), np.ones(int(0.005 * fs)) / int(0.005 * fs), mode="same")
    thr = max(10 * float(np.median(env)), 0.2 * float(env.max()))
    starts, last = [], -1e9
    for i in np.flatnonzero(env > thr):
        if i - last > TAP_MIN_GAP_S * fs:
            starts.append(int(i))
        last = i if i - last > TAP_MIN_GAP_S * fs or not starts else last
    n = int(TAP_WIN_S * fs)
    seen: list[dict] = []
    for s in starts:
        seg = x[s + int(0.005 * fs): s + int(0.005 * fs) + n]
        if len(seg) < n // 2:
            continue
        nfft = 1 << 16
        p = np.abs(np.fft.rfft(seg * np.hanning(len(seg)), nfft)) ** 2
        freqs = np.fft.rfftfreq(nfft, 1 / fs)
        for f, d in _peaks(10 * np.log10(p + 1e-30), freqs):
            m = next((m for m in seen if abs(m["hz"] - f) <= MODE_TOL_HZ), None)
            if m is None:
                seen.append({"hz": f, "db": d, "hits": [f]})
            else:
                m["hits"].append(f)
                m["db"] = max(m["db"], d)
    modes = [{"hz": round(float(np.median(m["hits"])), 1), "seen_in": len(m["hits"]), "db": round(m["db"], 1)}
             for m in seen]
    modes.sort(key=lambda m: (-m["seen_in"], -m["db"]))
    return {**out, "taps": len(starts), "modes": modes[:8]}


# ---------------------------------------------------------------- marks + report
FIELDS = ["label", "start", "end"]


def _read_marks(path: Path) -> list[dict]:
    return list(csv.DictReader(open(path))) if Path(path).exists() else []


def mark(path: Path, label: str, which: str, t: float | None = None) -> dict:
    """Record the start or end of a step. A step's end needs its start."""
    if which not in ("start", "end"):
        raise ValueError("start or end")
    t = time.time() if t is None else float(t)
    rows = _read_marks(path)
    open_row = next((r for r in reversed(rows) if r["label"] == label and not r["end"]), None)
    if which == "start":
        rows.append({"label": label, "start": f"{t:.3f}", "end": ""})
    elif open_row is None:
        raise ValueError(f"{label!r}: no start to end")
    else:
        open_row["end"] = f"{t:.3f}"
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    return rows[-1] if which == "start" else open_row


STEPS_PER_MM = 40.0  # Shapeoko 4 X/Y/Z: the step rate (Hz) is feed/60 * this


def _spectrum(x: np.ndarray, fs: int, n: int = 8192) -> tuple[np.ndarray, np.ndarray]:
    w = np.hanning(n)
    segs = [x[i:i + n] * w for i in range(0, max(1, len(x) - n + 1), n // 2) if len(x[i:i + n]) == n]
    if not segs:
        raise ValueError("segment shorter than one analysis window")
    p = np.mean([np.abs(np.fft.rfft(s)) ** 2 for s in segs], axis=0)
    return np.fft.rfftfreq(n, 1 / fs), 10 * np.log10(p + 1e-20)


def motion_segment(x: np.ndarray, fs: int = FS, feed: float | None = None) -> dict:
    """Router off, axes moving: level, the strongest lines, and how far the stepper line
    (feed/60 * steps per mm) stands above the local floor."""
    freqs, db = _spectrum(x, fs)
    floor = acoustic._local_floor(db)
    prom = db - floor
    idx = [i for i in range(2, len(db) - 1) if prom[i] > 10 and db[i] >= db[i - 1] and db[i] > db[i + 1]
           and 50 <= freqs[i] <= 12_000]
    idx = sorted(idx, key=lambda i: -prom[i])[:6]
    out = {**general_segment(x, fs), "peaks": [{"hz": round(float(freqs[i]), 1),
                                                "above_floor_db": round(float(prom[i]), 1)} for i in idx]}
    if feed:
        f0 = feed / 60.0 * STEPS_PER_MM
        band = (freqs >= f0 * 0.97) & (freqs <= f0 * 1.03)
        out.update(feed=feed, step_hz=round(f0, 1),
                   step_line_db=round(float(prom[band].max()), 1) if band.any() else None)
    return out


def analyse(label: str, x: np.ndarray, fs: int = FS) -> dict:
    kind = label.split()[0].lower()
    if kind == "spindle":
        d = dial_of(label)
        return {**spindle_segment(x, fs, rpm_hint=DIAL_RPM[d] if d else None), "dial": d}
    if kind == "tap":
        return tap_segment(x, fs)
    if kind == "move":
        m = re.search(r"F(\d+(?:\.\d+)?)", label)
        return motion_segment(x, fs, float(m.group(1)) if m else None)
    return general_segment(x, fs)


def report(marks_path: Path, audio_dir: Path) -> list[dict]:
    out = []
    for r in _read_marks(marks_path):
        if not r["end"]:
            continue
        row = {"label": r["label"], "start": float(r["start"]), "end": float(r["end"])}
        try:
            row.update(analyse(r["label"], audio_between(audio_dir, row["start"], row["end"])))
        except (LookupError, ValueError) as exc:
            row["error"] = str(exc)
        out.append(row)
    return out


def main(argv: list[str]) -> int:
    if len(argv) >= 4 and argv[0] == "mark":
        print(json.dumps(mark(Path(argv[1]), argv[2], argv[3])))
        return 0
    if len(argv) == 3 and argv[0] == "report":
        rows = report(Path(argv[1]), Path(argv[2]))
        out = Path(argv[1]).with_name("report.json")
        out.write_text(json.dumps(rows, indent=1))
        for r in rows:
            extra = (f"rpm {r.get('rpm')} (heard {r.get('heard_frac')})" if "rpm" in r else
                     f"taps {r.get('taps')} modes {[m['hz'] for m in r.get('modes', [])[:4]]}" if "taps" in r else "")
            print(f"{r['label']:<28} {r.get('secs', '-'):>6}s {r.get('level_db', '-'):>7} dB  {extra} {r.get('error', '')}")
        print(f"-> {out}")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
