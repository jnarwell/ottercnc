"""Microphone capture: continuous recording aligned to wall time, plus live acoustic features.

CoreAudioMic (the default) opens the chosen input through PortAudio/CoreAudio (sounddevice) at
48 kHz mono s16 in 10 ms blocks. CoreAudio stamps each block with the time its first sample
was at the ADC (input latency included, ~11 ms on the MacBook mic); converted to wall time,
the end of every block is published with it. Measured 2026-12-19 on the MacBook Pro mic:
47,999.6 samples/s, no overflows, block times within 0.3 ms of a straight line.
(FfmpegAudio, ffmpeg's avfoundation input, is kept only as a fallback: on this Mac it dropped
41 of 333 512-sample packets, 11 %, in a 4 s test; its pts showed the holes. Do not record with it.)

Each block goes to two independent consumers:

  1. the WRITER thread (a queue, never full in practice): segment files in the session's
     rec folder, audio-<YYYYmmdd-HHMMSS-mmm>.wav, re-encoded losslessly to .flac when the
     segment closes, each with <name>.anchors.csv = rows (sample, t): the sample count at the
     end of a block and the wall time that block arrived. Twice a second the block with the
     least delay is kept. fit_anchors() turns them into t(sample) = t0 + sample / rate, the
     lower envelope of the arrivals, so jitter in when blocks reach us does not move it;
     drift between the audio clock and the Mac clock is fitted too.
  2. a RING of the last second, read by the ANALYSIS thread every HOP_S (acoustic.features).
     Analysis never blocks the reader or the writer: if it is slow it just runs less often.

A dropped device (USB unplugged, phone walked off) is looked for again by name every RETRY_S,
like the camera; every reopen (and every CoreAudio overflow) starts a new segment, so sample
counts stay true within one. What the anchors cannot know is the acoustic path (sound travels
~0.3 m/ms) and any latency CoreAudio does not report: check it once with an event whose time
the serial log knows (the steppers starting a move; see acoustic_report.py --latency-ms).
"""
from __future__ import annotations

import csv
import queue
import re
import shutil
import subprocess
import threading
import time
import wave
from pathlib import Path
from typing import Callable

import numpy as np

import acoustic

FS = acoustic.FS
BLOCK = 480  # 10 ms
SEGMENT_S = 300.0
ANCHOR_EVERY_S = 0.5
HOP_S = 0.05
RING_S = 1.0
LEVEL_S = 0.1
RETRY_S = 3.0
WRITER_MAX_BLOCKS = 12_000  # 2 min of backlog before blocks are dropped (a stalled disk)
MIN_FREE_GB = 2.0
DISK_CHECK_S = 10.0
# Matched in avfoundation names, first present wins: tripod webcam mic (closest to the cut),
# then the phone, then the laptop. Override: gserve --mic "...".
DEVICE_NAME = "USB, Webcam, C920, C922, Brio, iPhone, MacBook"
STALL_S = 1.0  # no callback for this long = the device is gone: reopen


# ------------------------------------------------------------------ devices
def parse_devices(listing: str) -> list[tuple[str, str]]:
    """(index, name) of the audio devices in `ffmpeg -f avfoundation -list_devices true` output."""
    audio_part = listing.split("audio devices:")[-1] if "audio devices:" in listing else ""
    return [(m.group(1), m.group(2).strip()) for m in re.finditer(r"\[(\d+)\] (.+)", audio_part)]


def pick_device(devices: list[tuple[str, str]], pref: str) -> tuple[str, str] | None:
    for want in (w.strip().lower() for w in pref.split(",") if w.strip()):
        for idx, name in devices:
            if want in name.lower():
                return idx, name
    return None


def list_audio_devices() -> list[tuple[str, str]]:
    out = subprocess.run(["ffmpeg", "-hide_banner", "-f", "avfoundation", "-list_devices", "true", "-i", ""],
                         capture_output=True, text=True, timeout=15).stderr
    return parse_devices(out)


def find_audio_device(name: str = DEVICE_NAME) -> tuple[str, str] | None:
    return pick_device(list_audio_devices(), name)


# ------------------------------------------------------------------ files
def read_segment(path: Path) -> np.ndarray:
    """int16 samples of a .wav or .flac segment."""
    path = Path(path)
    if path.suffix == ".wav":
        with wave.open(str(path), "rb") as w:
            return np.frombuffer(w.readframes(w.getnframes()), np.int16).copy()
    out = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(path), "-f", "s16le",
                          "-ac", "1", "pipe:1"], capture_output=True, timeout=600, check=True).stdout
    return np.frombuffer(out, np.int16).copy()


def fit_anchors(samples, times, fs: float = FS) -> tuple[float, float]:
    """(t0, rate): t(sample) = t0 + sample / rate, fitted to the lower envelope of the
    arrival times (a block can arrive late, never early)."""
    n = np.asarray(samples, dtype=np.float64)
    t = np.asarray(times, dtype=np.float64)
    if len(n) == 0:
        raise ValueError("no anchors")
    r = t - n / fs
    if len(n) < 6 or n[-1] - n[0] < 20 * fs:
        return float(r.min()), float(fs)
    k = max(1, len(n) // 15)  # ~15 windows, the earliest arrival of each
    idx = [i + int(np.argmin(r[i:i + k])) for i in range(0, len(n), k)]
    b, a = np.polyfit(n[idx], r[idx], 1)
    # the line through the window minima still sits above the lowest points by their spread
    a += float(np.min(r - (a + b * n)))
    return float(a), float(1.0 / (1.0 / fs + b))


def load_anchors(path: Path) -> tuple[list[int], list[float]]:
    rows = list(csv.DictReader(open(path)))
    return [int(r["sample"]) for r in rows], [float(r["t"]) for r in rows]


class _Segment:
    def __init__(self, folder: Path, t: float) -> None:
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(t)) + f"-{int(t * 1000) % 1000:03d}"
        self.path = folder / f"audio-{stamp}.wav"
        self.w = wave.open(str(self.path), "wb")
        self.w.setnchannels(1)
        self.w.setsampwidth(2)
        self.w.setframerate(FS)
        self.anchor_f = self.path.with_suffix(".anchors.csv").open("w")
        self.anchor_f.write("sample,t\n")
        self.n = 0
        self._best: tuple[float, int, float] | None = None  # (delay, sample, t) in this window
        self._win_end = ANCHOR_EVERY_S * FS

    def write(self, block: np.ndarray, t: float) -> None:
        self.w.writeframes(block.astype("<i2").tobytes())
        self.n += len(block)
        d = t - self.n / FS
        if self._best is None or d < self._best[0]:
            self._best = (d, self.n, t)
        if self.n >= self._win_end:
            self._flush_anchor()
            self._win_end = self.n + ANCHOR_EVERY_S * FS

    def _flush_anchor(self) -> None:
        if self._best is not None:
            self.anchor_f.write(f"{self._best[1]},{self._best[2]:.6f}\n")
            self.anchor_f.flush()
            self._best = None

    def close(self) -> Path:
        self._flush_anchor()
        self.w.close()
        self.anchor_f.close()
        return self.path


def to_flac(wav: Path) -> Path | None:
    """Lossless re-encode; the .wav is removed only after the .flac decodes to the same samples."""
    flac = wav.with_suffix(".flac")
    try:
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(wav), "-c:a", "flac",
                        str(flac)], check=True, timeout=600, capture_output=True)
        if np.array_equal(read_segment(flac), read_segment(wav)):
            wav.unlink()
            return flac
        flac.unlink(missing_ok=True)
    except (subprocess.SubprocessError, OSError):
        flac.unlink(missing_ok=True)
    return None


def _seg_files(stem: Path) -> list[Path]:
    return [stem.with_suffix(x) for x in (".wav", ".flac", ".anchors.csv")]


def retain(ledger: Path, newest: Path, keep_bytes: float) -> list[Path]:
    """List `newest` in the ledger, then remove the oldest listed segments (wav or flac, and
    anchors) until what the ledger lists fits in keep_bytes. The newest is always kept.
    Returns the files removed."""
    ledger.parent.mkdir(parents=True, exist_ok=True)
    stems = [Path(x) for x in ledger.read_text().split("\n") if x.strip()] if ledger.exists() else []
    new = newest.with_suffix("")
    if new not in stems:
        stems.append(new)
    sizes = {s: sum(f.stat().st_size for f in _seg_files(s) if f.exists()) for s in stems}
    stems = [s for s in stems if sizes[s] or s == new]
    total, removed = sum(sizes[s] for s in stems), []
    while total > keep_bytes and len(stems) > 1:
        old = stems.pop(0)
        for f in _seg_files(old):
            if f.exists():
                f.unlink()
                removed.append(f)
        total -= sizes[old]
    tmp = ledger.with_suffix(".tmp")
    tmp.write_text("".join(f"{s}\n" for s in stems))
    tmp.replace(ledger)
    return removed


# ------------------------------------------------------------------ feed
FeatureListener = Callable[[dict], None]


class AudioFeed:
    """Recording + live analysis of blocks pushed in by a source (publish). Subclasses own a
    source: FfmpegAudio (a microphone), SimAudio (sim.py)."""

    def __init__(self, flutes: int = 2, rpm_hint: float | None = None, flac: bool = True,
                 label: str = "", keep_bytes: float | None = None, ledger: Path | None = None) -> None:
        self.flutes, self.rpm_hint, self.flac, self.label = flutes, rpm_hint, flac, label
        # retention (the simulator): segments this feed wrote are listed in `ledger`, and the
        # oldest listed are removed once they pass keep_bytes. Files not in the ledger are never touched.
        self.keep_bytes, self.ledger = keep_bytes, ledger
        self.record_dir: Path | None = None
        self.error: str | None = None
        self.reconnects = 0
        self._ring = np.zeros(int(RING_S * FS), np.int16)
        self._ring_n = 0  # samples ever written to the ring
        self._ring_t = 0.0  # arrival time of the newest sample
        self._ring_lock = threading.Lock()
        self._q: queue.Queue = queue.Queue()
        self._stop = threading.Event()
        self._writer: threading.Thread | None = None
        self._analyser: threading.Thread | None = None
        self._latest: dict | None = None
        self._spectrum: dict | None = None
        self._listeners: list[FeatureListener] = []
        self._ftimes: list[float] = []
        self.dropped_blocks = 0
        self.segments = 0
        self.samples = 0
        self.disk_paused = False
        self.analysis_error: str | None = None
        self.last_segment: Path | None = None

    # ---- lifecycle
    def start(self, record_dir: Path | None = None) -> None:
        self.record_dir = record_dir
        if record_dir is not None:
            Path(record_dir).mkdir(parents=True, exist_ok=True)
        self._stop.clear()
        if self.record_dir is not None and (self._writer is None or not self._writer.is_alive()):
            self._writer = threading.Thread(target=self._write_loop, daemon=True)
            self._writer.start()
        if self._analyser is None or not self._analyser.is_alive():
            self._analyser = threading.Thread(target=self._analyse_loop, daemon=True)
            self._analyser.start()
        self._start_source()

    def _start_source(self) -> None:
        pass

    def _stop_source(self) -> None:
        pass

    def stop(self) -> None:
        self._stop_source()
        self._stop.set()
        self._q.put(("stop",))
        if self._writer is not None:
            self._writer.join(timeout=30)
        if self._analyser is not None:
            self._analyser.join(timeout=5)
        for t in list(getattr(self, "_flac_threads", [])):
            t.join(timeout=60)

    @property
    def running(self) -> bool:
        return not self._stop.is_set()

    # ---- source side: must never block
    def publish(self, block: np.ndarray, t: float | None = None) -> None:
        t = time.time() if t is None else t
        block = np.asarray(block, dtype=np.int16)
        if self.record_dir is not None:
            if self._q.qsize() < WRITER_MAX_BLOCKS:
                self._q.put(("block", block, t))
            else:
                self.dropped_blocks += 1
                self._q.put(("gap",))
        with self._ring_lock:
            n, r = len(block), len(self._ring)
            if n >= r:
                self._ring[:] = block[-r:]
            else:
                i = self._ring_n % r
                k = min(n, r - i)
                self._ring[i:i + k] = block[:k]
                self._ring[:n - k] = block[k:]
            self._ring_n += n
            self._ring_t = t

    def new_segment(self) -> None:
        """The stream was interrupted: what comes next starts a new file."""
        if self.record_dir is not None:
            self._q.put(("gap",))

    # ---- writer
    def _write_loop(self) -> None:
        seg: _Segment | None = None
        last_disk = 0.0
        while True:
            item = self._q.get()
            if item[0] == "stop":
                break
            if item[0] == "gap":
                seg = self._close(seg)
                continue
            _, block, t = item
            now = time.time()
            if now - last_disk > DISK_CHECK_S:
                last_disk = now
                try:
                    free = shutil.disk_usage(self.record_dir).free / 1e9
                except OSError:
                    free = MIN_FREE_GB + 1
                self.disk_paused = free < MIN_FREE_GB
                if self.disk_paused:
                    self.error = f"disk below {MIN_FREE_GB:g} GB free: audio not being written"
                    seg = self._close(seg)
            if self.disk_paused:
                self.dropped_blocks += 1
                continue
            try:
                while len(block):
                    if seg is None:
                        seg = _Segment(Path(self.record_dir), t - len(block) / FS)
                        self.segments += 1
                    room = int(SEGMENT_S * FS) - seg.n
                    part, block = block[:room], block[room:]
                    seg.write(part, t - len(block) / FS)
                    self.samples += len(part)
                    if seg.n >= int(SEGMENT_S * FS):
                        seg = self._close(seg)
            except OSError as exc:
                self.error = f"audio write failed: {exc}"
                seg = None
        self._close(seg)

    def _close(self, seg: _Segment | None) -> None:
        if seg is None:
            return None
        path = seg.close()
        self.last_segment = path
        if self.keep_bytes is not None and self.ledger is not None:
            try:
                retain(self.ledger, path, self.keep_bytes)
            except OSError as exc:
                self.error = f"audio retention failed: {exc}"
        if self.flac:
            th = threading.Thread(target=to_flac, args=(path,), daemon=True)
            self._flac_threads = [x for x in getattr(self, "_flac_threads", []) if x.is_alive()] + [th]
            th.start()
        return None

    # ---- analysis
    def window(self, n: int = acoustic.WINDOW) -> tuple[np.ndarray, float, int]:
        """(last n samples as float, arrival time of the newest, total samples so far)."""
        with self._ring_lock:
            r = len(self._ring)
            n = min(n, r, self._ring_n)
            i = self._ring_n % r
            idx = (np.arange(i - n, i)) % r
            return self._ring[idx].astype(np.float64) / 32768.0, self._ring_t, self._ring_n

    def _analyse_loop(self) -> None:
        seen = 0
        while not self._stop.wait(HOP_S):
            x, t, total = self.window()
            if total == seen or len(x) < BLOCK:
                continue
            seen = total
            try:
                f = acoustic.features(x, flutes=self.flutes, rpm_hint=self.rpm_hint)
                fr, db = acoustic.log_spectrum(x)
            except Exception as exc:  # analysis must never take recording down
                self.analysis_error = repr(exc)
                continue
            f["t"] = t
            self._latest = f
            self._spectrum = {"t": t, "f": [round(v, 1) for v in fr], "db": [round(float(v), 1) for v in db]}
            self._ftimes = (self._ftimes + [time.time()])[-40:]
            for cb in list(self._listeners):
                try:
                    cb(f)
                except Exception as exc:
                    self.analysis_error = f"listener: {exc!r}"

    def subscribe(self, cb: FeatureListener) -> None:
        self._listeners.append(cb)

    def latest(self) -> dict | None:
        return self._latest

    def spectrum(self) -> dict | None:
        return self._spectrum

    def level(self) -> tuple[float, float]:
        x, _, total = self.window(int(LEVEL_S * FS))
        if total == 0 or not len(x):
            return acoustic.SILENT_DB, 0.0
        ms = float(np.mean(x ** 2))
        return (10 * np.log10(ms) if ms > 0 else acoustic.SILENT_DB), float(np.max(np.abs(x)))

    def device(self) -> str:
        return self.label

    def health(self) -> dict:
        lv, pk = self.level()
        f = self._latest
        ts = self._ftimes
        fps = (len(ts) - 1) / (ts[-1] - ts[0]) if len(ts) > 2 and ts[-1] > ts[0] else 0.0
        return {"device": self.device(), "running": self.running, "error": self.error,
                "reconnects": self.reconnects, "level_db": round(lv, 1), "peak": round(pk, 3),
                "clipping": pk >= 0.999, "age_s": round(time.time() - self._ring_t, 2) if self._ring_n else None,
                "features_fps": round(fps, 1), "analysis_error": self.analysis_error,
                "recording": str(self.record_dir) if self.record_dir else None,
                "segments": self.segments, "samples": self.samples, "dropped_blocks": self.dropped_blocks,
                "writer_backlog": self._q.qsize(), "disk_paused": self.disk_paused,
                "flutes": self.flutes, "rpm_hint": self.rpm_hint,
                "features": None if f is None else rounded(f)}


def rounded(f: dict) -> dict:
    out = {}
    for k, v in f.items():
        if isinstance(v, float):
            out[k] = round(v, 3 if k == "t" else 2)
        elif isinstance(v, list):
            out[k] = [round(x, 1) for x in v]
        else:
            out[k] = v
    return out


class FfmpegAudio(AudioFeed):
    """A real microphone through avfoundation, re-found by name whenever it drops."""

    def __init__(self, device: str | None = None, name: str = DEVICE_NAME, **kw) -> None:
        super().__init__(**kw)
        self.dev, self.name = device, name
        self.dev_name: str | None = None
        self._auto = device is None
        self.proc: subprocess.Popen | None = None
        self._reader: threading.Thread | None = None
        self._watch: threading.Thread | None = None

    def device(self) -> str:
        return self.dev_name or (f"avfoundation :{self.dev}" if self.dev else f"(looking for {self.name!r})")

    def command(self) -> list[str]:
        return ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "avfoundation", "-i", f":{self.dev}",
                "-ac", "1", "-ar", str(FS), "-f", "s16le", "pipe:1"]

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def _start_source(self) -> None:
        self._open()
        if self._watch is None or not self._watch.is_alive():
            self._watch = threading.Thread(target=self._watchdog, daemon=True)
            self._watch.start()

    def _open(self) -> bool:
        if self._auto:
            found = find_audio_device(self.name)
            if found is None:
                self.error = (f"no microphone matching {self.name!r} offered to this Mac; "
                              f"retrying every {RETRY_S:g} s")
                return False
            self.dev, self.dev_name = found
        self.error = None
        self.proc = subprocess.Popen(self.command(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
        self._reader = threading.Thread(target=self._read_loop, args=(self.proc,), daemon=True)
        self._reader.start()
        return True

    def _watchdog(self) -> None:
        while not self._stop.wait(RETRY_S):
            if self.running:
                continue
            if self.proc is not None:
                self.proc.poll()
                if self._reader is not None:
                    self._reader.join(timeout=2)
                self.proc = None
                self.new_segment()
            if self._open():
                self.reconnects += 1

    def _read_loop(self, proc: subprocess.Popen) -> None:
        n = BLOCK * 2
        out = proc.stdout
        while not self._stop.is_set():
            buf = bytearray(n)
            view, got = memoryview(buf), 0
            while got < n:
                k = out.readinto(view[got:])
                if not k:
                    err = proc.stderr.read().decode(errors="replace") if proc.stderr else ""
                    if got >= 2:
                        self.publish(np.frombuffer(bytes(buf[:got - got % 2]), "<i2"))
                    if not self._stop.is_set():
                        self.error = f"microphone stopped: {err.strip()[-300:] or 'no data'}"
                    return
                got += k
            self.publish(np.frombuffer(bytes(buf), "<i2"))

    def _stop_source(self) -> None:
        self._stop.set()
        if self.proc is not None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if self._reader is not None:
            self._reader.join(timeout=2)


class CoreAudioMic(AudioFeed):
    """A real microphone through CoreAudio (sounddevice), re-found by name whenever it drops.
    sd: the sounddevice module (injectable for tests)."""

    def __init__(self, name: str = DEVICE_NAME, sd=None, **kw) -> None:
        super().__init__(**kw)
        self.name = name
        self._sd = sd
        self.dev: int | None = None
        self.dev_name: str | None = None
        self.stream = None
        self.overflows = 0
        self.stalls = 0
        self.last_stall: str | None = None
        self._last_cb = 0.0
        self._watch: threading.Thread | None = None
        self._lock = threading.Lock()

    def sd(self):
        if self._sd is None:
            import sounddevice
            self._sd = sounddevice
        return self._sd

    def input_devices(self, refresh: bool = False) -> list[tuple[str, str]]:
        sd = self.sd()
        if refresh and hasattr(sd, "_terminate"):  # PortAudio lists devices once per init:
            try:  # re-init to see a USB mic plugged in after start (only with no stream open)
                sd._terminate()
                sd._initialize()
            except Exception:
                pass
        return [(str(i), d["name"]) for i, d in enumerate(sd.query_devices()) if d.get("max_input_channels", 0) > 0]

    def device(self) -> str:
        return self.dev_name or f"(looking for {self.name!r})"

    @property
    def running(self) -> bool:
        return self.stream is not None and not self._stop.is_set() and time.time() - self._last_cb < STALL_S

    def _start_source(self) -> None:
        self._open(refresh=False)
        if self._watch is None or not self._watch.is_alive():
            self._watch = threading.Thread(target=self._watchdog, daemon=True)
            self._watch.start()

    def _open(self, refresh: bool) -> bool:
        with self._lock:
            found = pick_device(self.input_devices(refresh), self.name)
            if found is None:
                self.error = f"no microphone matching {self.name!r} offered to this Mac; retrying every {RETRY_S:g} s"
                return False
            idx, self.dev_name = found
            self.dev = int(idx)
            try:
                self.stream = self.sd().InputStream(device=self.dev, samplerate=FS, channels=1, dtype="int16",
                                                    blocksize=BLOCK, callback=self._cb, latency="low")
                self._last_cb = time.time()
                self.stream.start()
            except Exception as exc:
                self.stream = None
                self.error = f"cannot open {self.dev_name!r}: {exc}"
                return False
            self.error = None
            return True

    def _cb(self, indata, frames, ti, status) -> None:
        """CoreAudio's thread: stamp and hand over, nothing else."""
        now = time.time()
        if status and getattr(status, "input_overflow", False):
            self.overflows += 1
            self.new_segment()  # samples were lost: the next ones start a new file
        try:
            t_end = ti.inputBufferAdcTime + (now - ti.currentTime) + frames / FS
            if not ti.inputBufferAdcTime:
                t_end = now
        except AttributeError:
            t_end = now
        self._last_cb = now
        self.publish(np.asarray(indata).reshape(-1).copy(), t_end)

    def _close_stream(self) -> None:
        st, self.stream = self.stream, None
        if st is not None:
            try:
                st.abort()
                st.close()
            except Exception:
                pass

    def _watchdog(self) -> None:
        while not self._stop.wait(RETRY_S):
            if self.running:
                continue
            if self.stream is not None:  # stalled: the device went away
                self.stalls += 1
                self.last_stall = time.strftime("%H:%M:%S") + f" {self.dev_name!r} stopped delivering"
                self.error = f"microphone {self.dev_name!r} stopped delivering; looking for it again"
                self._close_stream()
                self.new_segment()
            if self._open(refresh=True):
                self.reconnects += 1

    def _stop_source(self) -> None:
        self._stop.set()
        self._close_stream()

    def health(self) -> dict:
        return {**super().health(), "overflows": self.overflows, "stalls": self.stalls, "last_stall": self.last_stall}


def configure(feed: AudioFeed, body: dict) -> None:
    """Page settings for the analysis (not the recording): flutes of the tool in the router and
    the dial's rpm as a hint for finding the spindle (None = search 9k-33.6k rpm)."""
    if "flutes" in body:
        fl = body["flutes"]
        if not isinstance(fl, int) or isinstance(fl, bool) or not 1 <= fl <= 4:
            raise ValueError("flutes: 1..4")
        feed.flutes = fl
    if "rpm" in body:
        rpm = body["rpm"]
        if rpm is not None and (isinstance(rpm, bool) or not isinstance(rpm, (int, float))
                                or not 8_000 <= rpm <= 35_000):
            raise ValueError("rpm: 8000..35000, or null to search")
        feed.rpm_hint = None if rpm is None else float(rpm)
