"""Acoustic features of a cut, from one window of microphone samples. Pure functions on numpy.

One window (WINDOW samples at FS, Hann) gives:
  rms_db        level of the window, dBFS (a full-scale sine is -3 dB)
  bands_db      energy per band (band_names()), dB
  spindle_hz    the spindle's rotation frequency, found from the tooth-pass harmonic series
  rpm           = 60 * spindle_hz;  tooth_hz = flutes * spindle_hz;  tooth_db = level at tooth pass
  flatness      spectral flatness 2-16 kHz (0 = pure tones, 1 = white noise): "is it hissing"
  broadband_db  median level per bin 2-16 kHz: the broadband floor that rises when the tool is
                in the material (tones, harmonics and leakage barely move a median)
  chatter_db    energy in strong peaks that are NOT harmonics of the spindle, relative to the
                tooth-pass harmonics, dB. Chatter rings at a structural mode, not at a multiple
                of the rotation; forced vibration (runout, tooth pass) is always a multiple.
  chatter_hz    the strongest such peak

Router (Makita-type trim router, set by hand): dial 1 ~ 10,000 rpm (167 Hz), range 10k-32k rpm,
so the spindle is searched in SPINDLE_RANGE_HZ unless the dial's rpm is given (rpm_hint).
"""
from __future__ import annotations

import numpy as np

FS = 48_000
WINDOW = 8192  # 171 ms, 5.9 Hz bins: separates spindle harmonics (167 Hz apart) from chatter
SPINDLE_RANGE_HZ = (150.0, 560.0)  # 9k..33.6k rpm
HINT_SPAN = 0.25  # with an rpm hint, search +-25 % around it
N_HARM = 6  # tooth-pass harmonics used to find the spindle
HARM_MAX_HZ = 8000.0
BANDS = ((50, 200), (200, 1000), (1000, 4000), (4000, 10000), (10000, 20000))
BROAD = (2000.0, 16000.0)
CHATTER_RANGE = (100.0, 10000.0)
PEAK_DB = 12.0  # a peak must stand this far above the local floor
PEAK_HALF = 3  # ... and be the maximum within +-3 bins (not a sidelobe of its neighbour)
FLOOR_HALF = 50  # local floor = median over +-50 bins (~300 Hz)
SPINDLE_SNR_DB = 10.0  # tooth-pass line must stand this far above the floor to count
CHATTER_FLOOR_DB = -80.0
SILENT_DB = -160.0
SPEC_BINS, SPEC_LO, SPEC_HI = 128, 50.0, 20000.0
EPS = 1e-20

_win_cache: dict[int, np.ndarray] = {}


def _window(n: int) -> np.ndarray:
    w = _win_cache.get(n)
    if w is None:
        w = _win_cache[n] = np.hanning(n)
    return w


def band_names() -> list[tuple[str, tuple[int, int]]]:
    def k(v: int) -> str:
        return f"{v // 1000}k" if v >= 1000 else str(v)
    return [(f"{k(lo)}-{k(hi)}", (lo, hi)) for lo, hi in BANDS]


def power_spectrum(x: np.ndarray, fs: int = FS, n: int = WINDOW) -> tuple[np.ndarray, np.ndarray]:
    """One-sided power per bin, scaled so a sine of amplitude A peaks at A^2/2 (Hann, zero-padded
    or truncated to the last n samples)."""
    x = np.asarray(x, dtype=np.float64)[-n:]
    if len(x) < n:
        x = np.concatenate([np.zeros(n - len(x)), x])
    w = _window(n)
    spec = np.fft.rfft((x - x.mean()) * w)
    p = (np.abs(spec) ** 2) * 2.0 / (w.sum() ** 2)
    return np.fft.rfftfreq(n, 1.0 / fs), p


def _db(p) -> np.ndarray:
    return 10.0 * np.log10(np.maximum(p, EPS))


def _local_floor(db: np.ndarray, half: int = FLOOR_HALF) -> np.ndarray:
    pad = np.pad(db, half, mode="edge")
    return np.median(np.lib.stride_tricks.sliding_window_view(pad, 2 * half + 1), axis=1)


def _interp_peak(db: np.ndarray, i: int) -> float:
    """Parabolic interpolation of a peak's bin position on the dB spectrum."""
    if i <= 0 or i >= len(db) - 1:
        return float(i)
    a, b, c = db[i - 1], db[i], db[i + 1]
    d = a - 2 * b + c
    return float(i) if d >= 0 else i + 0.5 * (a - c) / d


def find_peaks(db: np.ndarray, floor: np.ndarray, lo: int, hi: int) -> list[int]:
    """Bins in [lo, hi) that are the maximum within +-PEAK_HALF and PEAK_DB over the floor."""
    out = []
    for i in range(max(lo, PEAK_HALF), min(hi, len(db) - PEAK_HALF)):
        if db[i] - floor[i] < PEAK_DB:
            continue
        seg = db[i - PEAK_HALF:i + PEAK_HALF + 1]
        if db[i] >= seg.max() and np.argmax(seg) == PEAK_HALF:
            out.append(i)
    return out


def spindle(freqs: np.ndarray, p: np.ndarray, flutes: int = 2, rpm_hint: float | None = None,
            floor: np.ndarray | None = None) -> tuple[float | None, float | None, float]:
    """(spindle_hz, tooth_db, snr_db): the spindle frequency whose tooth-pass series
    (k * flutes * f, k = 1..N_HARM) is strongest on average (dB), refined by least squares over
    the interpolated harmonic peaks. None when the tooth-pass line is not above the floor."""
    df = freqs[1] - freqs[0]
    db = _db(p)
    floor = _local_floor(db) if floor is None else floor
    if rpm_hint:
        lo, hi = rpm_hint / 60.0 * (1 - HINT_SPAN), rpm_hint / 60.0 * (1 + HINT_SPAN)
    else:
        lo, hi = SPINDLE_RANGE_HZ
    best, best_score = None, -np.inf
    for f0 in np.arange(lo, hi, df / 2):
        orders = [k * flutes for k in range(1, N_HARM + 1) if k * flutes * f0 < HARM_MAX_HZ]
        vals = []
        for m in orders:
            i = int(round(m * f0 / df))
            vals.append(db[max(i - 1, 0):i + 2].max())
        score = float(np.mean(vals))
        if score > best_score:
            best, best_score = f0, score
    if best is None:
        return None, None, 0.0
    # refine: interpolated position of each harmonic; f0 = sum(w f m) / sum(w m^2)
    num = den = 0.0
    tooth_i = int(round(flutes * best / df))
    for k in range(1, N_HARM + 1):
        m = k * flutes
        if m * best >= HARM_MAX_HZ:
            break
        i = int(round(m * best / df))
        j = max(i - 1, 1) + int(np.argmax(db[max(i - 1, 1):i + 2]))
        if db[j] - floor[j] < SPINDLE_SNR_DB:
            continue
        w = p[j]
        f = _interp_peak(db, j) * df
        num += w * f * m
        den += w * m * m
        if k == 1:
            tooth_i = j
    snr = float(db[tooth_i] - floor[tooth_i])
    if den == 0.0 or snr < SPINDLE_SNR_DB:
        return None, None, snr
    return num / den, float(db[tooth_i]), snr


def features(x: np.ndarray, fs: int = FS, flutes: int = 2, rpm_hint: float | None = None) -> dict:
    """All features of the last WINDOW samples of x (floats, full scale = 1)."""
    x = np.asarray(x, dtype=np.float64)
    seg = x[-WINDOW:]
    ms = float(np.mean(seg ** 2)) if len(seg) else 0.0
    rms_db = max(SILENT_DB, 10.0 * np.log10(ms)) if ms > 0 else SILENT_DB
    freqs, p = power_spectrum(x, fs)
    df = freqs[1] - freqs[0]
    db = _db(p)
    bands = [float(_db(p[(freqs >= lo) & (freqs < hi)].sum())) for lo, hi in BANDS]
    out = {"rms_db": float(rms_db), "peak": float(np.max(np.abs(seg))) if len(seg) else 0.0,
           "bands_db": bands, "spindle_hz": None, "rpm": None, "tooth_hz": None, "tooth_db": None,
           "spindle_snr_db": None, "flatness": 0.0, "broadband_db": SILENT_DB,
           "chatter_db": None, "chatter_hz": None}
    if ms <= 0:
        return out
    floor = _local_floor(db)
    b = (freqs >= BROAD[0]) & (freqs < BROAD[1])
    pb = np.maximum(p[b], EPS)
    out["flatness"] = float(np.exp(np.mean(np.log(pb))) / np.mean(pb))
    out["broadband_db"] = float(_db(np.median(pb)))
    f_sp, tooth_db, snr = spindle(freqs, p, flutes, rpm_hint, floor)
    out["spindle_snr_db"] = round(snr, 1)
    if f_sp is None:
        return out
    out.update(spindle_hz=f_sp, rpm=60.0 * f_sp, tooth_hz=flutes * f_sp, tooth_db=tooth_db)
    # chatter: strong peaks that are not multiples of the spindle, vs the tooth-pass series
    lo, hi = (int(v / df) for v in CHATTER_RANGE)
    non_e, non_best, non_f = 0.0, 0.0, None
    for i in find_peaks(db, floor, lo, hi):
        f = _interp_peak(db, i) * df
        k = max(1, round(f / f_sp))
        if abs(f - k * f_sp) <= 1.5 * df + 0.002 * f:
            continue
        e = float(p[max(i - 2, 0):i + 3].sum())
        non_e += e
        if e > non_best:
            non_best, non_f = e, f
    tooth_e = 0.0
    for k in range(1, N_HARM + 1):
        f = k * flutes * f_sp
        if f >= HARM_MAX_HZ:
            break
        i = int(round(f / df))
        tooth_e += float(p[max(i - 2, 0):i + 3].sum())
    out["chatter_db"] = float(max(CHATTER_FLOOR_DB, _db(non_e) - _db(tooth_e))) if non_e > 0 else CHATTER_FLOOR_DB
    out["chatter_hz"] = non_f
    return out


_edges_cache: dict[tuple, np.ndarray] = {}


def log_spectrum(x: np.ndarray, fs: int = FS, bins: int = SPEC_BINS) -> tuple[np.ndarray, np.ndarray]:
    """(centre frequencies, dB): the power spectrum folded into `bins` log-spaced bins from
    SPEC_LO to SPEC_HI (peak of each bin, so lines stay visible). For the live strip."""
    freqs, p = power_spectrum(x, fs)
    return fold_log(freqs, p, bins)


def fold_log(freqs: np.ndarray, p: np.ndarray, bins: int = SPEC_BINS) -> tuple[np.ndarray, np.ndarray]:
    key = (len(freqs), float(freqs[1]), bins)
    edges = _edges_cache.get(key)
    if edges is None:
        e = np.geomspace(SPEC_LO, SPEC_HI, bins + 1)
        idx = np.searchsorted(freqs, e)
        idx[1:] = np.maximum(idx[1:], idx[:-1] + 1)
        edges = _edges_cache[key] = np.minimum(idx, len(freqs) - 1)
    db = _db(p)
    out = np.array([db[edges[i]:max(edges[i + 1], edges[i] + 1)].max() for i in range(bins)])
    centres = np.sqrt(np.geomspace(SPEC_LO, SPEC_HI, bins + 1)[:-1] * np.geomspace(SPEC_LO, SPEC_HI, bins + 1)[1:])
    return centres, out
