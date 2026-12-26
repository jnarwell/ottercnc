"""Continuous evidence: every camera frame the app sees, and what the tracker made of it.

Per frame (every frame the camera delivers): a full-resolution JPEG crop around the dial (or the whole frame at
half size when there is no lock), one CSV row with the tracker's verdict, and the run
context (suite, test, step message, controller position). Once a second, the whole
frame at half size. Written by its own thread from a bounded queue, so a slow disk
drops frames (counted) instead of stalling the camera - the failure that killed the
ffmpeg recording.

Layout: <root>/<YYYYMMDD-HHMM>/ chunks of CHUNK_S seconds:
    frames.csv   one row per frame
    dial/<idx>.jpg   crop around the dial (or half-size full frame)
    full/<idx>.jpg   half-size full frame, once a second
"""
from __future__ import annotations

import csv
import queue
import threading
import shutil
import time
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

CHUNK_S = 300  # a new folder every 5 minutes
FULL_EVERY_S = 1.0
CROP_R = 1.7  # crop half-size in dial radii
JPEG_Q = 85
QUEUE_MAX = 90  # 3 s of frames at 30 fps
# Every frame while anything happens; a sample while nothing does (2.9 GB/h idle filled the disk
# toward its last 18 GB on 2026-12-17). "Anything" = a test, any motion, or the dial or gauge
# changing by itself (a bump, a hand on the gauge) -- so idle surprises are still caught whole.
ACTIVE_TAIL_S = 15.0  # keep full rate this long after activity ends
IDLE_EVERY_S = 1.0
IDLE_DEEP_AFTER_S = 600.0  # after 10 min with nothing happening, sample far less often
IDLE_DEEP_EVERY_S = 60.0
CHANGE_DIV = 0.3  # dial change that counts as activity
CHANGE_N = 0.3  # gauge change that counts as activity
MIN_FREE_GB = 5.0  # below this, rows are still written but images stop
# "recording" in health(): an image was written within the longest gap the idle sampling leaves
RECORDING_FRESH_S = IDLE_DEEP_EVERY_S + 5.0
DISK_CHECK_S = 10.0

FIELDS = ["idx", "t", "cx", "cy", "R", "angle", "conf", "div", "status", "center_div", "shift_px",
          "follows", "flips", "reseeds", "M", "size", "crop_x0", "crop_y0", "suite", "test", "msg", "active", "mpos", "dropped",
          "gauge_N", "gauge_text", "gauge_margin", "gauge_x", "gauge_y", "gauge_scale",
          "gauge_crop_x0", "gauge_crop_y0", "gauge_squeeze"]
# full-resolution box around the gauge display, relative to its "N" label (scaled)
GAUGE_BOX = (-200, -60, 360, 200)  # N-relative, fixture px: all three digits (tens reaches -120)


class Recorder:
    def __init__(self, root: Path, detail: Callable[[], dict], context: Callable[[], dict]) -> None:
        self.root, self.detail, self.context = root, detail, context
        self.q: queue.Queue = queue.Queue(maxsize=QUEUE_MAX)
        self.dropped = 0
        self.written = 0
        self.error: str | None = None
        self._last_full = 0.0
        self._last_active = 0.0
        self._last_idle = 0.0
        self._ref: tuple[float | None, float | None] = (None, None)
        self.idle_skipped = 0
        self.images_paused = False
        self._last_image: float | None = None  # time.monotonic() of the last image written
        self._disk_checked = 0.0
        self._chunk: tuple[float, Path, object, csv.DictWriter] | None = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    # ---- camera thread: must never block
    def on_frame(self, f) -> None:
        try:
            d = dict(self.detail() or {})
            ctx = self.context()
            if not self._wanted(f.t, d, ctx):
                self.idle_skipped += 1
                return
            if d.get("idx") != f.idx:  # the dial tracker has not judged this frame (no lock)
                gauge = {k: v for k, v in d.items() if k.startswith("gauge_")} if d.get("gauge_idx") == f.idx else {}
                d = {"idx": f.idx, "t": round(f.t, 3), "status": "no_lock", **gauge}
            self.q.put_nowait((f, d, ctx))
        except queue.Full:
            self.dropped += 1
        except Exception as exc:  # the recorder must never break the camera
            self.error = repr(exc)

    def _wanted(self, t: float, d: dict, ctx: dict) -> bool:
        div, gn = d.get("div"), d.get("gauge_N")
        rd, rg = self._ref
        moved = (div is not None and rd is not None and abs(div - rd) > CHANGE_DIV) or \
                (gn is not None and rg is not None and abs(gn - rg) > CHANGE_N)
        if ctx.get("active", True) or moved:
            self._last_active = t
        if t - self._last_active <= ACTIVE_TAIL_S:
            self._ref = (div if div is not None else rd, gn if gn is not None else rg)
            return True
        every = IDLE_DEEP_EVERY_S if t - self._last_active > IDLE_DEEP_AFTER_S else IDLE_EVERY_S
        if t - self._last_idle >= every:
            self._last_idle = t
            self._ref = (div if div is not None else rd, gn if gn is not None else rg)
            return True
        return False

    # ---- writer thread
    def _run(self) -> None:
        while not self._stop.is_set() or not self.q.empty():
            try:
                f, d, ctx = self.q.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                self._write(f, d, ctx)
            except Exception as exc:
                self.error = repr(exc)

    def _folder(self, t: float) -> tuple[Path, csv.DictWriter, object]:
        if self._chunk is None or t - self._chunk[0] >= CHUNK_S:
            if self._chunk is not None:
                self._chunk[2].close()
            d = self.root / time.strftime("%Y%m%d-%H%M%S", time.localtime(t))
            (d / "dial").mkdir(parents=True, exist_ok=True)
            (d / "full").mkdir(exist_ok=True)
            (d / "gauge").mkdir(exist_ok=True)
            fh = (d / "frames.csv").open("a", newline="")
            w = csv.DictWriter(fh, fieldnames=FIELDS, extrasaction="ignore")
            w.writeheader()
            self._chunk = (t, d, fh, w)
        return self._chunk[1], self._chunk[3], self._chunk[2]

    def _write(self, f, d: dict, ctx: dict) -> None:
        folder, w, fh = self._folder(f.t)
        if f.t - self._disk_checked >= DISK_CHECK_S:
            self._disk_checked = f.t
            free_gb = shutil.disk_usage(self.root).free / 1e9
            self.images_paused = free_gb < MIN_FREE_GB
            if self.images_paused:
                self.error = f"disk nearly full ({free_gb:.1f} GB free): images paused, rows still written"
        if self.images_paused:
            w.writerow({**d, **ctx, "dropped": self.dropped})
            fh.flush()
            self.written += 1
            return
        g = f.gray
        if d.get("cx") is not None:
            h = int(CROP_R * d["R"])
            x0, y0 = max(0, int(d["cx"]) - h), max(0, int(d["cy"]) - h)
            crop = g[y0:int(d["cy"]) + h, x0:int(d["cx"]) + h]
        else:
            x0 = y0 = 0
            crop = cv2.resize(g, None, fx=0.5, fy=0.5)
        cv2.imwrite(str(folder / "dial" / f"{f.idx:07d}.jpg"), crop, [cv2.IMWRITE_JPEG_QUALITY, JPEG_Q])
        gx0 = gy0 = None
        if d.get("gauge_x") is not None:  # the force display, full resolution, every frame
            sc = float(d.get("gauge_scale") or 1.0)
            gx0 = max(0, int(d["gauge_x"] + sc * GAUGE_BOX[0]))
            gy0 = max(0, int(d["gauge_y"] + sc * GAUGE_BOX[1]))
            gcrop = g[gy0:int(d["gauge_y"] + sc * GAUGE_BOX[3]), gx0:int(d["gauge_x"] + sc * GAUGE_BOX[2])]
            if gcrop.size:
                cv2.imwrite(str(folder / "gauge" / f"{f.idx:07d}.jpg"), gcrop, [cv2.IMWRITE_JPEG_QUALITY, JPEG_Q])
        if f.t - self._last_full >= FULL_EVERY_S:
            self._last_full = f.t
            cv2.imwrite(str(folder / "full" / f"{f.idx:07d}.jpg"), cv2.resize(g, None, fx=0.5, fy=0.5),
                        [cv2.IMWRITE_JPEG_QUALITY, 80])
        self._last_image = time.monotonic()
        w.writerow({**d, **ctx, "crop_x0": x0, "crop_y0": y0, "gauge_crop_x0": gx0, "gauge_crop_y0": gy0,
                    "dropped": self.dropped})
        fh.flush()
        self.written += 1

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=5)
        if self._chunk is not None:
            self._chunk[2].close()

    def recording(self, now: float | None = None) -> bool:
        """True while camera frames are being kept: the writer runs, images are not paused for disk,
        and one was written within the idle sampling's longest gap (the status bar's REC)."""
        if self._stop.is_set() or not self._thread.is_alive() or self.images_paused or self._last_image is None:
            return False
        return (time.monotonic() if now is None else now) - self._last_image <= RECORDING_FRESH_S

    def health(self) -> dict:
        return {"recording": self.recording(), "written": self.written, "dropped": self.dropped, "queued": self.q.qsize(),
                "idle_skipped": self.idle_skipped, "images_paused": self.images_paused,
                "error": self.error, "folder": str(self._chunk[1]) if self._chunk else None}


def crop_geometry(row: dict) -> tuple[np.ndarray, int]:
    """The affine that rectifies a saved dial CROP (full-frame M shifted by the crop origin)."""
    M = np.array([float(v) for v in row["M"].split(";")]).reshape(2, 3)
    x0, y0 = float(row["crop_x0"]), float(row["crop_y0"])
    M2 = M.copy()
    M2[:, 2] = M[:, 2] + M[:, 0] * x0 + M[:, 1] * y0
    return M2, int(row["size"])


def crop_to_full(x: float, y: float, row: dict) -> tuple[float, float]:
    """Map a point in a saved dial crop back to full-frame pixels."""
    return x + float(row["crop_x0"]), y + float(row["crop_y0"])


def as_gray(img: np.ndarray) -> np.ndarray:
    return img if img.ndim == 2 else cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
