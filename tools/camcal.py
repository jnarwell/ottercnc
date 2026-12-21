"""The twin's camera calibration: machine XYZ (mm) -> image (px) for the fixed shop camera, how old
it is, whether the camera has moved since (scene check against a reference frame), and a refit
from frames recorded while the machine stood still at known places.

    uv run python camcal.py check <frame.jpg> [--cal calibration/camera-twin.json]
    uv run python camcal.py refit <rec-chunk-dir>... [--out calibration/camera-twin.json]
    uv run python camcal.py refit-points <points.csv> --frame <frame.jpg> [--out ...]
    uv run python camcal.py from-soundmap [--out calibration/camera-twin.json]

Refit procedure (offline, on recordings; nothing here opens the camera or moves the machine):
with the recorder on, visit 8 or more saved positions spread over the bed at two heights or more
(Go to each, wait 2 s; the 1/8" tool must be in view, not hidden behind the router or a clamp),
then run `refit` on that session's rec/<chunk> folders. The recorder logs each frame with the
machine position (frames.csv), so a standstill gives (position, tool tip in the image) pairs.

Two kinds of model:
  * ref_point "tip": fitted to the tool tip found by vision_detect.find_tool (this refit);
  * ref_point "collet-nut": the 2026-12-19 sound-map fit (vision_soundmap_report.py), which tracks
    the bottom of the collet nut. A physical point P is seen where that model puts the tip at
    P - (0, 0, tip_to_ref_mm). The nut sits about NUT_ABOVE_TIP_MM above the tip (by eye: the
    projected stock front edge lands on the plate's edge with 25 mm; not measured).
"""
from __future__ import annotations

import csv
import json
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import cv2
import numpy as np

import dataroot
import vision_camera as vc

HERE = Path(__file__).resolve().parent
ROOT = dataroot.data_root(HERE.parent)  # or STUDIO_DATA_ROOT (desktop app)
CAL_PATH = ROOT / "calibration" / "camera-twin.json"
SOUNDMAP_CAMERA = ROOT / "2026-12-19" / "vision-soundmap" / "camera.json"

NUT_ABOVE_TIP_MM = 25.0
SOUNDMAP_FITTED_AT = 1797723877.8  # 2026-12-19 15:44:37: the camera was nudged 3.8 px right after
SOUNDMAP_FRAME = (640, 360)
MAX_AGE_S = 7 * 24 * 3600          # older than this: stale even if the scene still matches
MOVED_PX = 1.5                     # scene shift over this: the camera moved since the fit
MIN_SIMILARITY = 0.5               # edge-image correlation under this: a different view
MAX_FIT_RMS_PX = 3.0
MIN_TIPS = 8


class CalibrationError(ValueError):
    pass


@dataclass(frozen=True)
class Calibration:
    M: list                       # 3x4 projection (machine XYZ of the TIP -> px)
    frame_size: tuple             # (w, h) of the frames it was fitted on
    fitted_at: float              # epoch s
    source: str
    ref_point: str = "tip"        # "tip" or "collet-nut"
    tip_to_ref_mm: float = 0.0    # the tracked point is this far above the tip
    rms_px: float | None = None
    n_points: int | None = None
    ref_frame: str | None = None  # grey reference frame (path, relative to the calibration file)
    notes: tuple = field(default_factory=tuple)

    def _M(self) -> np.ndarray:
        return np.asarray(self.M, float)

    def project(self, X) -> np.ndarray:
        """Physical machine points (N, 3) -> image px (N, 2)."""
        X = np.atleast_2d(np.asarray(X, float)) - [0.0, 0.0, self.tip_to_ref_mm]
        return vc.apply(self._M(), X)

    def plane(self, z: float) -> np.ndarray:
        """Homography (x, y) -> (u, v) for the physical plane Z = z."""
        P, zz = self._M(), z - self.tip_to_ref_mm
        return np.c_[P[:, 0], P[:, 1], P[:, 2] * zz + P[:, 3]]

    def to_plane(self, uv, z: float) -> np.ndarray:
        """Image px (N, 2) -> machine XY on the physical plane Z = z."""
        return vc.apply(np.linalg.inv(self.plane(z)), np.atleast_2d(np.asarray(uv, float)))


def _check(cal: Calibration) -> Calibration:
    M = np.asarray(cal.M, float)
    if M.shape != (3, 4) or not np.all(np.isfinite(M)):
        raise CalibrationError("camera model: M must be a finite 3x4 matrix")
    if len(cal.frame_size) != 2 or min(cal.frame_size) <= 0:
        raise CalibrationError("camera model: frame_size (w, h)")
    if cal.ref_point not in ("tip", "collet-nut"):
        raise CalibrationError(f"camera model: ref_point {cal.ref_point!r}")
    return cal


def from_soundmap(doc: dict, ref_frame: str | None = None) -> Calibration:
    """The 2026-12-19 sound-map fit (camera.json from vision_soundmap_report.py)."""
    if doc.get("kind") != "projection":
        raise CalibrationError("sound-map camera.json: not a 3x4 projection")
    return _check(Calibration(
        M=doc["M"], frame_size=SOUNDMAP_FRAME, fitted_at=SOUNDMAP_FITTED_AT,
        source="2026-12-19 sound-map air runs (vision_soundmap_report.py, collet-nut template)",
        ref_point="collet-nut", tip_to_ref_mm=NUT_ABOVE_TIP_MM, rms_px=doc.get("rms_px"),
        n_points=doc.get("n_inliers"), ref_frame=ref_frame,
        notes=(f"nut {NUT_ABOVE_TIP_MM:g} mm above the tip is assumed, not measured",)))


def load(path: Path = CAL_PATH) -> Calibration:
    try:
        d = json.loads(Path(path).read_text())
        cal = Calibration(M=d["M"], frame_size=tuple(d["frame_size"]), fitted_at=float(d["fitted_at"]),
                          source=str(d.get("source", "")), ref_point=d.get("ref_point", "tip"),
                          tip_to_ref_mm=float(d.get("tip_to_ref_mm", 0.0)), rms_px=d.get("rms_px"),
                          n_points=d.get("n_points"), ref_frame=d.get("ref_frame"), notes=tuple(d.get("notes", ())))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise CalibrationError(f"{Path(path).name}: {exc}") from exc
    return _check(cal)


def save(cal: Calibration, path: Path = CAL_PATH) -> None:
    _check(cal)
    d = {**asdict(cal), "frame_size": list(cal.frame_size), "notes": list(cal.notes),
         "fitted": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(cal.fitted_at))}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1))
    tmp.replace(path)


def ref_gray(cal: Calibration, cal_path: Path = CAL_PATH) -> np.ndarray | None:
    if not cal.ref_frame:
        return None
    p = (Path(cal_path).parent / cal.ref_frame)
    g = cv2.imread(str(p), cv2.IMREAD_GRAYSCALE)
    return g


# ------------------------------------------------------------------ has the camera moved?
def _edges(g: np.ndarray) -> np.ndarray:
    g = cv2.GaussianBlur(np.asarray(g, np.float32), (0, 0), 2.0)
    m = np.hypot(cv2.Sobel(g, cv2.CV_32F, 1, 0), cv2.Sobel(g, cv2.CV_32F, 0, 1))
    return m / (float(m.mean()) + 1e-6)


def scene_check(ref: np.ndarray, cur: np.ndarray) -> dict:
    """Shift (px) of the static scene between the reference frame and now (phase correlation on
    edge images) and how alike they are once aligned (correlation, 1 = same view). Things on the
    bed change between frames (router, chips, stock); the slats, rails and walls do not."""
    if ref.shape != cur.shape:
        return {"moved": True, "shift_px": None, "similarity": 0.0, "why": f"frame size {cur.shape[1]}x{cur.shape[0]} vs {ref.shape[1]}x{ref.shape[0]}"}
    a, b = _edges(ref), _edges(cur)
    (dx, dy), _ = cv2.phaseCorrelate(a, b, cv2.createHanningWindow(a.shape[::-1], cv2.CV_32F))
    T = np.float32([[1, 0, -dx], [0, 1, -dy]])
    bb = cv2.warpAffine(b, T, b.shape[::-1], borderMode=cv2.BORDER_REPLICATE)
    m = 12  # ignore the borders the shift brings in
    sim = float(np.corrcoef(a[m:-m, m:-m].ravel(), bb[m:-m, m:-m].ravel())[0, 1])
    shift = float(np.hypot(dx, dy))
    return {"moved": bool(shift > MOVED_PX or sim < MIN_SIMILARITY), "shift_px": round(shift, 2),
            "similarity": round(sim, 3), "why": None}


def status(cal: Calibration | None, now: float, frame_size: tuple | None, scene: dict | None) -> dict:
    """{stale, age_s, reasons[]} for showing next to anything measured through the camera."""
    if cal is None:
        return {"stale": True, "age_s": None, "reasons": ["no camera calibration"], "fitted_at": None}
    reasons = []
    age = round(now - cal.fitted_at)
    if age > MAX_AGE_S:
        reasons.append(f"fit is {age / 86400:.1f} days old")
    if frame_size is not None and tuple(frame_size) != tuple(cal.frame_size):
        reasons.append(f"frames are {frame_size[0]}x{frame_size[1]}, the fit was on {cal.frame_size[0]}x{cal.frame_size[1]}")
    if scene is None:
        reasons.append("no reference frame to tell whether the camera moved")
    elif scene["moved"] and not (scene.get("why") and reasons and "frames are" in reasons[-1]):
        reasons.append(scene.get("why") or f"camera moved since the fit (scene shift {scene['shift_px']} px, similarity {scene['similarity']})")
    return {"stale": bool(reasons), "age_s": age, "reasons": reasons, "fitted_at": cal.fitted_at, "scene": scene}


# ------------------------------------------------------------------ refit from standstills
@dataclass(frozen=True)
class Hold:
    mpos: tuple
    t0: float
    t1: float
    paths: tuple


def _whole_view_dir(chunk: Path) -> str:
    """dial/ holds every frame and is the whole view when it has full/'s size (as
    vision_report.frame_index); else only the 1 Hz full/ frames."""
    dial, full = sorted((chunk / "dial").glob("*.jpg"))[:1], sorted((chunk / "full").glob("*.jpg"))[:1]
    if dial and (not full or cv2.imread(str(dial[0])).shape == cv2.imread(str(full[0])).shape):
        return "dial"
    return "full"


def frame_rows(chunks: list[Path]) -> list[dict]:
    """Recorder chunks (rec/<stamp>/frames.csv + full/*.jpg): every frame with a logged position."""
    out = []
    for c in chunks:
        sub = _whole_view_dir(Path(c))
        with open(Path(c) / "frames.csv", newline="") as fh:
            for r in csv.DictReader(fh):
                mp = (r.get("mpos") or "").strip()
                p = Path(c) / sub / f"{int(r['idx']):07d}.jpg"
                if not mp or not p.is_file():
                    continue
                try:
                    xyz = tuple(float(v) for v in mp.split(";"))
                except ValueError:
                    continue
                if len(xyz) == 3:
                    out.append({"t": float(r["t"]), "mpos": xyz, "path": str(p)})
    return sorted(out, key=lambda r: r["t"])


def holds(rows: list[dict], min_s: float = 1.0, distinct_mm: float = 3.0, max_gap_s: float = 0.6) -> list[Hold]:
    """Runs of frames at one unchanged position lasting min_s or more; a place already held is
    not counted again (within distinct_mm)."""
    out: list[Hold] = []
    run: list[dict] = []

    def close():
        if run and run[-1]["t"] - run[0]["t"] >= min_s:
            p = run[0]["mpos"]
            if all(np.linalg.norm(np.subtract(p, h.mpos)) >= distinct_mm for h in out):
                out.append(Hold(p, run[0]["t"], run[-1]["t"], tuple(r["path"] for r in run)))

    for r in rows:
        if run and (r["mpos"] != run[-1]["mpos"] or r["t"] - run[-1]["t"] > max_gap_s):
            close()
            run = []
        run.append(r)
    close()
    return out


def _median_gray(paths, n: int = 5) -> np.ndarray | None:
    pick = [paths[i] for i in np.linspace(0, len(paths) - 1, min(n, len(paths))).astype(int)]
    gs = [g for g in (cv2.imread(p, cv2.IMREAD_GRAYSCALE) for p in pick) if g is not None]
    return None if not gs else np.median(np.stack(gs), 0).astype(np.float32)


def tips_at_holds(hs: list[Hold]) -> tuple[np.ndarray, np.ndarray, np.ndarray | None]:
    """(positions, tip px) for the holds where the tool shows under the collet nut."""
    import vision_detect as vd
    grays = [_median_gray(h.paths) for h in hs]
    ok = [(h, g) for h, g in zip(hs, grays) if g is not None]
    if len(ok) < 5:
        return np.zeros((0, 3)), np.zeros((0, 2)), None
    bg = vd.ridge_background([g for _, g in ok])  # the tool is elsewhere in most holds
    X, uv = [], []
    for h, g in ok:
        tip = vd.find_tool(g, bg, require_nut=True)
        if tip is not None and tip.length_px >= vd.MIN_LEN_PX:
            X.append(h.mpos)
            uv.append((tip.u, tip.v))
    return np.array(X, float).reshape(-1, 3), np.array(uv, float).reshape(-1, 2), (ok[0][1] if ok else None)


def fit_from_tips(X, uv, frame_size: tuple, fitted_at: float, source: str) -> Calibration:
    X, uv = np.asarray(X, float), np.asarray(uv, float)
    if len(X) < MIN_TIPS:
        raise CalibrationError(f"{len(X)} tool tips found; need {MIN_TIPS} or more at different places")
    if np.ptp(X[:, 2]) < vc.MIN_Z_RANGE_MM:
        raise CalibrationError(f"the positions span {np.ptp(X[:, 2]):.1f} mm in Z; use two heights {vc.MIN_Z_RANGE_MM:g}+ mm apart")
    m = vc.fit_ransac(X, uv, thresh_px=MAX_FIT_RMS_PX, kind="projection")
    r = m.residuals[m.inliers]
    rms = float(np.sqrt(np.mean(r ** 2))) if len(r) else float("inf")
    if m.inliers.sum() < MIN_TIPS or rms > MAX_FIT_RMS_PX:
        raise CalibrationError(f"fit too poor: {int(m.inliers.sum())} inliers, {rms:.2f} px RMS")
    return _check(Calibration(M=(m.M / m.M[2, 3]).round(9).tolist(), frame_size=tuple(frame_size), fitted_at=fitted_at,
                              source=source, ref_point="tip", tip_to_ref_mm=0.0, rms_px=round(rms, 3),
                              n_points=int(m.inliers.sum())))


def refit(chunks: list[Path], source: str = "camcal refit") -> tuple[Calibration, dict]:
    hs = holds(frame_rows(chunks))
    if len(hs) < MIN_TIPS:
        raise CalibrationError(f"{len(hs)} standstills at different places in the recording; need {MIN_TIPS}+ "
                               "(Go to 8+ saved positions over the bed at two heights, 2 s at each)")
    X, uv, ref = tips_at_holds(hs)
    if ref is None:
        raise CalibrationError(f"{len(hs)} standstills in the recording; need {MIN_TIPS}+")
    size = (ref.shape[1], ref.shape[0])
    t_last = max(h.t1 for h in hs)
    cal = fit_from_tips(X, uv, size, t_last, f"{source}: {', '.join(Path(c).name for c in chunks)}")
    return cal, {"holds": len(hs), "tips": len(X), "rms_px": cal.rms_px, "ref": ref}


def refit_points(csv_path: Path, frame_size: tuple, fitted_at: float | None = None) -> Calibration:
    """Fit from a hand-made CSV x,y,z,u,v: machine position of the tip and where the tip is in
    the image (px), e.g. read off frames saved at each saved position. For when the tip detector
    does not find this tool from this camera pose."""
    with open(csv_path, newline="") as fh:
        rows = [r for r in csv.DictReader(fh)]
    try:
        X = np.array([[float(r["x"]), float(r["y"]), float(r["z"])] for r in rows])
        uv = np.array([[float(r["u"]), float(r["v"])] for r in rows])
    except (KeyError, ValueError) as exc:
        raise CalibrationError(f"{Path(csv_path).name}: columns x,y,z,u,v ({exc})") from exc
    return fit_from_tips(X.reshape(-1, 3), uv.reshape(-1, 2), frame_size,
                         time.time() if fitted_at is None else fitted_at, f"points {Path(csv_path).name}")


# ------------------------------------------------------------------ CLI
def _opt(argv: list[str], name: str, default: str | None = None) -> str | None:
    return argv[argv.index(name) + 1] if name in argv and argv.index(name) + 1 < len(argv) else default


def _write(cal: Calibration, ref: np.ndarray | None, out: Path) -> None:
    if ref is not None:
        name = out.with_name(out.stem + "-ref.png").name
        cv2.imwrite(str(out.with_name(name)), np.clip(ref, 0, 255).astype(np.uint8))
        cal = Calibration(**{**asdict(cal), "ref_frame": name, "frame_size": tuple(cal.frame_size), "notes": tuple(cal.notes)})
    save(cal, out)
    print(f"wrote {out} ({cal.ref_point} model, {cal.rms_px} px RMS, {cal.n_points} points)")


def main(argv: list[str]) -> None:
    if not argv or argv[0] not in ("check", "refit", "refit-points", "from-soundmap"):
        raise SystemExit(__doc__)
    out = Path(_opt(argv, "--out", str(CAL_PATH)))
    if argv[0] == "refit-points":  # refit-points pts.csv --frame frame.jpg (size + reference frame)
        g = cv2.imread(_opt(argv, "--frame", ""), cv2.IMREAD_GRAYSCALE)
        if g is None:
            raise SystemExit("--frame: a frame from the camera as it stands now (sets the size and the reference)")
        _write(refit_points(Path(argv[1]), (g.shape[1], g.shape[0])), g, out)
        return
    if argv[0] == "from-soundmap":
        ref = _opt(argv, "--ref")
        g = cv2.imread(ref, cv2.IMREAD_GRAYSCALE) if ref else None
        _write(from_soundmap(json.loads(SOUNDMAP_CAMERA.read_text())), g, out)
    elif argv[0] == "refit":
        chunks = [Path(a) for a in argv[1:] if not a.startswith("--") and a != _opt(argv, "--out")]
        cal, rep = refit(chunks)
        print(f"{rep['holds']} standstills, {rep['tips']} tool tips, {rep['rms_px']} px RMS")
        _write(cal, rep["ref"], out)
    else:
        cal_path = Path(_opt(argv, "--cal", str(CAL_PATH)))
        cal = load(cal_path)
        cur = cv2.imread(argv[1], cv2.IMREAD_GRAYSCALE)
        ref = ref_gray(cal, cal_path)
        scene = scene_check(ref, cur) if ref is not None and cur is not None else None
        print(json.dumps(status(cal, time.time(), None if cur is None else (cur.shape[1], cur.shape[0]), scene), indent=1))


if __name__ == "__main__":
    main(sys.argv[1:])
