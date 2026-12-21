"""What the twin draws on the bed besides the machine, and the clamp warnings (GET /api/fixtures):

  * stock: the loaded job's job.json "stock" (x, y, z) as a box, its top-front-left corner at
    the work zero (cam.jobs: work zero = lower-left corner of the stock top);
  * usable area: the rectangle between the saved positions "area corner 1" / "area corner 2"
    (tool-centre positions, as moveplan.area_outline);
  * clamps: estimated from the server's latest camera frame (clampvision), every few seconds at
    most, with the camera calibration's age / stale flag (camcal);
  * warnings: a plan's path or the job outline (plus the tool radius) passing over a clamp
    estimate. Warnings only: the estimates are not good enough to refuse anything on.
Read-only: nothing here moves the machine or opens the camera.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

import camcal
import clampvision
from moveplan import AREA_CORNERS, PlanError
from moveplan import job_outline as _job_outline

EVERY_S = 5.0            # clamp estimate at most this often
DEFAULT_TOOL_R = 3.175   # 1/4" when no job (and so no tool) is loaded


def stock_box(stock: dict | None, zero: dict) -> dict | None:
    if not stock or any(zero.get(a) is None for a in "XYZ"):
        return None
    x, y, z = (float(stock[k]) for k in "xyz")
    return {"lo": [zero["X"], zero["Y"], zero["Z"] - z], "hi": [zero["X"] + x, zero["Y"] + y, zero["Z"]],
            "size": [x, y, z], "material": stock.get("material")}


def usable_area(positions: list[dict], work_z: float | None) -> dict | None:
    by = {p.get("name"): p for p in positions}
    if any(n not in by for n in AREA_CORNERS):
        return None
    a, b = by[AREA_CORNERS[0]]["mpos"], by[AREA_CORNERS[1]]["mpos"]
    return {"lo": [min(a[0], b[0]), min(a[1], b[1])], "hi": [max(a[0], b[0]), max(a[1], b[1])],
            "z": work_z if work_z is not None else min(a[2], b[2]), "corners": list(AREA_CORNERS)}


def job_outline(job, zero: dict) -> dict | None:
    """Machine-XY rectangle around everything the job cuts, grown by the tool radius."""
    if job is None:
        return None
    dia = (job.tool or {}).get("dia")
    try:
        pts, _ = _job_outline(job.segs, dia, zero, 0.0)
    except PlanError:
        return None
    return {"pts": [[round(x, 3), round(y, 3)] for x, y in pts], "tool_r": (dia or 6.35) / 2, "job": job.id}


class ClampEstimator:
    """Clamp estimates from frame() (an object with .gray and optionally .bgr), cached per frame
    and plate height, recomputed at most every EVERY_S."""

    def __init__(self, frame, cal_path: Path = camcal.CAL_PATH, clock=time.time, every_s: float = EVERY_S) -> None:
        self.frame, self.cal_path, self.clock, self.every_s = frame, Path(cal_path), clock, every_s
        self._lock = threading.Lock()
        self._last: tuple | None = None  # (key, t, result)
        self._cal: tuple | None = None   # (mtime, cal, ref, error)

    def _calibration(self):
        try:
            mt = self.cal_path.stat().st_mtime
        except OSError:
            return None, None, f"no camera calibration at {self.cal_path.name}"
        if self._cal is None or self._cal[0] != mt:
            try:
                cal = camcal.load(self.cal_path)
                self._cal = (mt, cal, camcal.ref_gray(cal, self.cal_path), None)
            except camcal.CalibrationError as exc:
                self._cal = (mt, None, None, str(exc))
        return self._cal[1], self._cal[2], self._cal[3]

    def clamps(self, plate_z: float | None) -> dict:
        with self._lock:
            f = self.frame()
            key = (None if f is None else (f.idx, f.t), plate_z)
            now = self.clock()
            if self._last and (self._last[0] == key or now - self._last[1] < self.every_s):
                if self._last[0][1] == plate_z:
                    return self._last[2]
            out = self._estimate(f, plate_z, now)
            self._last = (key, now, out)
            return out

    def _estimate(self, f, plate_z, now) -> dict:
        cal, ref, err = self._calibration()
        grey = None if f is None else f.gray
        img = None if f is None else (getattr(f, "bgr", None) if getattr(f, "bgr", None) is not None else grey)
        if grey is None and img is not None:
            import cv2
            grey = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        scene = camcal.scene_check(ref, grey) if ref is not None and grey is not None else None
        size = None if img is None else (img.shape[1], img.shape[0])
        st = camcal.status(cal, now, size, scene)
        if err:
            st = {**st, "reasons": [err, *st["reasons"]]}
        st = {**st, "source": cal.source if cal else None, "ref_point": cal.ref_point if cal else None,
              "rms_px": cal.rms_px if cal else None}
        out = clampvision.estimate(img, cal, plate_z, st)
        return {**out, "frame_t": None if f is None else f.t}


def _stale_note(clamps: dict) -> str:
    return " (camera fit stale: position unreliable)" if (clamps.get("calibration") or {}).get("stale") else ""


def plan_warnings(path: list, tool_r: float, clamps: dict) -> list[dict]:
    if clamps.get("status") != "ok" or not clamps.get("clamps") or clamps.get("plate_z") is None:
        return []
    hits = clampvision.path_hits(path, tool_r, clamps["clamps"], clamps["plate_z"])
    return [{"clamp": h["clamp"], "conf": h["conf"], "at": h["at"], "segment": h["segment"],
             "text": f"move {h['segment'] + 1} passes over estimated clamp {h['clamp'] + 1} "
                     f"(confidence {h['conf']}){_stale_note(clamps)}"} for h in hits]


def outline_warnings(outline: dict | None, clamps: dict) -> list[dict]:
    if outline is None or clamps.get("status") != "ok" or not clamps.get("clamps"):
        return []
    hits = clampvision.outline_hits(outline["pts"], outline["tool_r"], clamps["clamps"])
    return [{"clamp": h["clamp"], "conf": h["conf"],
             "text": f"job outline (+ tool radius) is over estimated clamp {h['clamp'] + 1} "
                     f"(confidence {h['conf']}){_stale_note(clamps)}"} for h in hits]


def snapshot(job, zero: dict, positions: list[dict], clamps: dict) -> dict:
    outline = job_outline(job, zero)
    return {"stock": stock_box(job.stock if job is not None else None, zero),
            "stock_why": None if job is not None and job.stock else ("no job loaded" if job is None else "the job has no stock size"),
            "work_zero": [zero.get("X"), zero.get("Y"), zero.get("Z")],
            "area": usable_area(positions, zero.get("Z")),
            "area_why": None if usable_area(positions, zero.get("Z")) else "save 'area corner 1' and 'area corner 2' to show it",
            "job_outline": outline, "clamps": clamps, "warnings": outline_warnings(outline, clamps)}
