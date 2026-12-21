"""CameraFeed: the one and only owner of the camera.

One ffmpeg process reads the iPhone (Continuity Camera) continuously and
  - pipes grey frames at FPS to us (live view, dial tracking, readings), and
  - optionally records the full stream to mp4 segments (raw evidence).
Nothing else may open the camera while this runs: two owners is what broke
the 2026-12-16 pin run (grabs hung while the ffplay viewer held the device).
Every frame we receive is stamped with wall time and logged to frames.csv so
video and readings can be lined up later.
"""
from __future__ import annotations

import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

SKIP_DEVICES = ("desk view",)  # the phone's cropped/warped second camera: never measure with it
RETRY_S = 3.0  # how often a dropped camera is looked for again
# Matched in the avfoundation device names (indexes shift when devices come and go).
# Comma-separated preference list: the first name present wins, e.g. "USB Camera, iPhone"
# uses a tripod webcam and falls back to the phone. Override: gserve --camera "...".
DEVICE_NAME = "iPhone"


def find_device(name: str = DEVICE_NAME) -> str | None:
    """The avfoundation index of the first video device matching the first name in the
    preference list `name` that is present."""
    import re

    out = subprocess.run(["ffmpeg", "-hide_banner", "-f", "avfoundation", "-list_devices", "true", "-i", ""],
                         capture_output=True, text=True, timeout=15).stderr
    video = out.split("video devices:")[-1].split("audio devices:")[0]
    devices = [(m.group(1), m.group(2).lower()) for m in re.finditer(r"\[(\d+)\] (.+)", video)]
    for want in (w.strip().lower() for w in name.split(",") if w.strip()):
        for idx, dev in devices:
            if want in dev and not any(x in dev for x in SKIP_DEVICES):
                return idx
    return None
SIZE = (1920, 1080)  # wanted; a camera that can't (C270 webcam: 1280x720) gets its best mode


def best_size(device: str, want: tuple[int, int] = SIZE, fps: int = 30) -> tuple[int, int]:
    """The largest mode of `device` no bigger than `want` that runs at >= fps. Asking ffmpeg for
    `want` either opens (the size is supported) or lists the modes the device has."""
    import re

    w, h = want
    out = subprocess.run(["ffmpeg", "-hide_banner", "-f", "avfoundation", "-framerate", str(fps),
                          "-video_size", f"{w}x{h}", "-i", f"{device}:none", "-frames:v", "1",
                          "-f", "null", "-"], capture_output=True, text=True, timeout=15).stderr
    if "Supported modes" not in out:
        return want
    modes = {(int(a), int(b)) for a, b, f in re.findall(r"(\d+)x(\d+)@\[([\d.]+)", out)
             if float(f) >= fps - 0.5 and int(a) <= w and int(b) <= h}
    return max(modes, key=lambda m: m[0] * m[1]) if modes else want
FPS = 30  # everything the phone sends (10 until 2026-12-17: 3x finer timing for C3/M4)
RECORD_BITRATE = "3M"
SEGMENT_S = 300


@dataclass(frozen=True)
class Frame:
    idx: int
    t: float  # wall time the frame reached us
    gray: np.ndarray


Listener = Callable[[Frame], None]


class CameraFeed:
    def __init__(self, device: str | None = None, fps: int = FPS, size: tuple[int, int] | None = None,
                 name: str = DEVICE_NAME) -> None:
        # size None: SIZE or the found camera's best mode below it; given: used as is
        self.device, self.fps, self.name = device, fps, name
        self.size, self._probe_size = (size or SIZE), size is None
        self.proc: subprocess.Popen | None = None
        self.record_dir: Path | None = None
        self._latest: Frame | None = None
        self._listeners: list[Listener] = []
        self._times: deque[float] = deque(maxlen=50)
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._log = None
        self.error: str | None = None
        self._auto = device is None
        self._watch: threading.Thread | None = None
        self.reconnects = 0

    # ---- lifecycle
    def command(self) -> list[str]:
        w, h = self.size
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "avfoundation",
               "-framerate", "30", "-pixel_format", "nv12", "-video_size", f"{w}x{h}",
               "-i", f"{self.device}:none",
               "-map", "0:v", "-vf", f"fps={self.fps},format=gray", "-f", "rawvideo", "pipe:1"]
        if self.record_dir is not None:
            cmd += ["-map", "0:v", "-c:v", "h264_videotoolbox", "-b:v", RECORD_BITRATE,
                    "-f", "segment", "-segment_time", str(SEGMENT_S), "-reset_timestamps", "1",
                    "-strftime", "1", str(self.record_dir / "cam-%Y%m%d-%H%M%S.mp4")]
        return cmd

    def start(self, record_dir: Path | None = None) -> None:
        """Open the camera, and keep re-opening it whenever it drops (until stop())."""
        if self.running:
            return
        self.record_dir = record_dir
        if record_dir is not None:
            record_dir.mkdir(parents=True, exist_ok=True)
            self._log = (record_dir / "frames.csv").open("a")
            if self._log.tell() == 0:
                self._log.write("idx,t\n")
        self._stop.clear()
        self._open()
        if self._watch is None or not self._watch.is_alive():
            self._watch = threading.Thread(target=self._watchdog, daemon=True)
            self._watch.start()

    def _open(self) -> bool:
        self.error = None
        if self.device is None or self._auto:
            self._auto = True
            self.device = find_device(self.name)
            if self.device is not None and self._probe_size:
                self.size = best_size(self.device, SIZE, 30)
            if self.device is None:
                self.error = (f"no camera matching {self.name!r} offered to this Mac (USB: plugged in? "
                              "Phone: locked, still, landscape, near the Mac, Wi-Fi + Bluetooth on). "
                              f"Retrying every {RETRY_S:g} s")
                return False
        self.proc = subprocess.Popen(self.command(), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     bufsize=0)
        self._thread = threading.Thread(target=self._read_loop, daemon=True)
        self._thread.start()
        return True

    def _watchdog(self) -> None:
        """Continuity Camera comes and goes (phone picked up, unlocked, asleep): re-find it by name."""
        while not self._stop.wait(RETRY_S):
            if self.running:
                continue
            if self.proc is not None:  # ffmpeg died: reap it before trying again
                self.proc.poll()
                self.proc = None
            if self._open():
                self.reconnects += 1

    def stop(self) -> None:
        self._stop.set()
        if self.proc is not None:
            self.proc.terminate()  # ffmpeg finalises the mp4 segment on SIGTERM
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if self._thread is not None:
            self._thread.join(timeout=2)
        if self._log is not None:
            self._log.close()
            self._log = None
        self.proc = None

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    # ---- frames
    def _read_loop(self) -> None:
        w, h = self.size
        n = w * h
        idx = 0
        assert self.proc is not None and self.proc.stdout is not None
        out = self.proc.stdout
        while not self._stop.is_set():
            buf = bytearray(n)
            view, got = memoryview(buf), 0
            while got < n:
                k = out.readinto(view[got:])
                if not k:
                    err = self.proc.stderr.read().decode(errors="replace") if self.proc.stderr else ""
                    if not self._stop.is_set():
                        self.error = f"camera stopped: {err.strip()[-300:] or 'no data'}"
                    return
                got += k
            self.publish(np.frombuffer(bytes(buf), np.uint8).reshape(h, w), idx)
            idx += 1

    def publish(self, gray: np.ndarray, idx: int, t: float | None = None) -> Frame:
        f = Frame(idx, time.time() if t is None else t, gray)
        self._latest = f
        self._times.append(f.t)
        if self._log is not None:
            self._log.write(f"{f.idx},{f.t:.3f}\n")
        for cb in list(self._listeners):
            try:
                cb(f)
            except Exception as exc:  # a listener bug must not kill the feed
                self.error = f"listener error: {exc!r}"
        return f

    def subscribe(self, cb: Listener) -> None:
        self._listeners.append(cb)

    def latest(self) -> Frame | None:
        return self._latest

    def health(self) -> dict:
        f = self._latest
        ts = list(self._times)
        fps = (len(ts) - 1) / (ts[-1] - ts[0]) if len(ts) > 2 and ts[-1] > ts[0] else 0.0
        return {"running": self.running, "fps": round(fps, 1),
                "age_s": round(time.time() - f.t, 2) if f else None,
                "recording": str(self.record_dir) if self.record_dir else None, "error": self.error,
                "reconnects": self.reconnects}

    def jpeg(self, scale: float = 0.5, overlay: Callable[[np.ndarray, float], None] | None = None) -> bytes | None:
        f = self._latest
        if f is None:
            return None
        img = cv2.cvtColor(cv2.resize(f.gray, None, fx=scale, fy=scale), cv2.COLOR_GRAY2BGR)
        if overlay is not None:
            overlay(img, scale)
        ok, enc = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 80])
        return enc.tobytes() if ok else None


class FakeFeed(CameraFeed):
    """Synthetic camera for tests: render(t) -> grey frame, pushed by a thread at fps."""

    def __init__(self, render: Callable[[], np.ndarray], fps: int = 20) -> None:
        super().__init__(fps=fps)
        self.render = render
        self._alive = False

    def start(self, record_dir: Path | None = None) -> None:
        self._stop.clear()
        self._alive = True

        def loop() -> None:
            i = 0
            while not self._stop.is_set():
                self.publish(self.render(), i)
                i += 1
                time.sleep(1 / self.fps)
        self._thread = threading.Thread(target=loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._alive = False
        if self._thread is not None:
            self._thread.join(timeout=2)

    @property
    def running(self) -> bool:
        return self._alive
