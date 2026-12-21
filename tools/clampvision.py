"""Estimated clamp footprints from one camera frame: green plastic T-slot clamps -> machine-XY
polygons on the plate plane (work-zero Z), each with a confidence, plus the calibration's
age / stale flag. Read-only: works on a frame it is given (the server's latest, or a file).

Footprint of a clamp of height h from its image blob B: a point p of the footprint is seen at
the plate (its bottom) and h above (its top), so p is in back-projection(B, z0) and in
back-projection(B, z0 + h). Their intersection removes most of the smear a single plane gives
(away from the camera for z0, toward it for z0 + h). h is assumed (CLAMP_HEIGHT_MM).

Limits: needs colour frames (the shop feed is greyscale today, see estimate()); the footprint is
only as good as the camera model (camcal.status says when it is stale); a clamp partly hidden
(router, another clamp) comes out short on the hidden side; a clamp cut by the frame edge is
flagged and shown, but its far end is unknown.
"""
from __future__ import annotations

import cv2
import numpy as np
from shapely.geometry import LineString, Polygon
from shapely.validation import make_valid

CLAMP_HEIGHT_MM = 20.0
HSV_LO = (35, 60, 30)        # OpenCV hue 0..180: green 35..90
HSV_HI = (90, 255, 255)
MIN_BLOB_PX = 60
SIZE_MIN_MM, SIZE_MAX_MM = 5.0, 260.0
TYPICAL_W_MM, TYPICAL_L_MM = (12.0, 70.0), (25.0, 160.0)
GREY_TOL = 6                 # channels within this of each other everywhere: a grey frame
STALE_CONF = 0.15
CLEAR_MARGIN_MM = 2.0        # tool edge to clamp edge, below which a path "passes over" a clamp
TOP_CLEAR_MM = 5.0           # a path this far over the clamp top is clear of it


def is_colour(img: np.ndarray) -> bool:
    if img.ndim != 3 or img.shape[2] < 3:
        return False
    s = img[::4, ::4, :3].astype(np.int16)
    return bool(np.percentile(np.abs(s[..., 1] - s[..., 0]) + np.abs(s[..., 1] - s[..., 2]), 99) > GREY_TOL)


def green_mask(bgr: np.ndarray) -> np.ndarray:
    hsv = cv2.cvtColor(bgr[..., :3], cv2.COLOR_BGR2HSV)
    m = cv2.inRange(hsv, HSV_LO, HSV_HI)
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    return cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))


def blobs(mask: np.ndarray) -> list[np.ndarray]:
    """Convex outlines (N, 2) px of the mask's blobs, largest first."""
    cs, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    cs = [c for c in cs if cv2.contourArea(c) >= MIN_BLOB_PX]
    cs.sort(key=cv2.contourArea, reverse=True)
    return [cv2.convexHull(c).reshape(-1, 2).astype(float) for c in cs]


def _plane_poly(cal, uv: np.ndarray, z: float) -> Polygon | None:
    """Back-projection of image points onto the plane Z = z, or None if any point is at or above
    the horizon of that plane (it would land behind the camera)."""
    Hi = np.linalg.inv(cal.plane(z))
    q = np.c_[uv, np.ones(len(uv))] @ Hi.T
    ref = (np.array([cal.frame_size[0] / 2, cal.frame_size[1] * 0.9, 1.0]) @ Hi.T)[2]  # a bed point
    if np.any(q[:, 2] * ref <= 0):
        return None
    p = Polygon(q[:, :2] / q[:, 2:3])
    return p if p.is_valid else make_valid(p).convex_hull


def footprint(uv: np.ndarray, cal, z0: float, height: float) -> tuple[list, bool]:
    """(machine-XY polygon, tight) for an image blob: the intersection of the plate-plane and
    top-plane back-projections when they overlap (tight), else the plate one alone."""
    lo, hi = _plane_poly(cal, uv, z0), _plane_poly(cal, uv, z0 + height)
    if lo is None:
        return [], False
    if hi is not None:
        f = lo.intersection(hi)
        if f.area > 0.15 * min(lo.area, hi.area):
            f = f.convex_hull
            return [tuple(map(float, p)) for p in f.exterior.coords[:-1]], True
    return [tuple(map(float, p)) for p in lo.exterior.coords[:-1]], False


def _size(poly: Polygon) -> tuple[float, float]:
    r = poly.minimum_rotated_rectangle
    xs = list(r.exterior.coords)
    a = np.hypot(xs[1][0] - xs[0][0], xs[1][1] - xs[0][1])
    b = np.hypot(xs[2][0] - xs[1][0], xs[2][1] - xs[1][1])
    return float(min(a, b)), float(max(a, b))


def _confidence(w: float, l: float, solidity: float, tight: bool, edge: bool, stale: bool) -> float:
    c = 0.9
    if not (TYPICAL_W_MM[0] <= w <= TYPICAL_W_MM[1] and TYPICAL_L_MM[0] <= l <= TYPICAL_L_MM[1]):
        c *= 0.6
    c *= min(1.0, solidity / 0.85)
    c *= 1.0 if tight else 0.6
    c *= 0.7 if edge else 1.0
    return round(min(c, STALE_CONF) if stale else c, 2)


def estimate(img: np.ndarray, cal, plate_z: float | None, cal_status: dict,
             height: float = CLAMP_HEIGHT_MM) -> dict:
    """{status, message, clamps[], calibration} for one frame. status: ok | no-colour |
    no-calibration | no-plane. Clamps: poly (machine XY, mm), conf 0..1, size_mm, height_mm,
    tight, touches_edge, image_px (outline), estimated: True."""
    base = {"clamps": [], "calibration": cal_status, "height_mm": height, "plate_z": plate_z}
    if img is None:
        return {**base, "status": "no-frame", "message": "no camera frame"}
    if not is_colour(img):
        return {**base, "status": "no-colour",
                "message": "the camera frames are grey: clamp detection needs a colour camera"}
    if cal is None:
        return {**base, "status": "no-calibration", "message": "no camera calibration (camcal.py)"}
    if plate_z is None:
        return {**base, "status": "no-plane", "message": "set work zero Z: the clamps are placed on the plate at work Z"}
    h_img, w_img = img.shape[:2]
    stale = bool(cal_status.get("stale"))
    out = []
    mask = green_mask(img)
    for uv in blobs(mask):
        poly, tight = footprint(uv, cal, plate_z, height)
        if len(poly) < 3:
            continue
        P = Polygon(poly)
        w, l = _size(P)
        if not (SIZE_MIN_MM <= w and l <= SIZE_MAX_MM):
            continue
        cnt = uv.astype(np.float32).reshape(-1, 1, 2)
        m = np.zeros((h_img, w_img), np.uint8)  # share of the hull that is green
        cv2.fillConvexPoly(m, uv.astype(np.int32), 1)
        solidity = float((mask[m.astype(bool)] > 0).mean()) if m.any() else 0.0
        edge = bool(uv[:, 0].min() <= 1 or uv[:, 1].min() <= 1 or uv[:, 0].max() >= w_img - 2 or uv[:, 1].max() >= h_img - 2)
        c = cv2.moments(cnt)
        centre = [c["m10"] / c["m00"], c["m01"] / c["m00"]] if c["m00"] else uv.mean(0).tolist()
        out.append({"poly": [[round(x, 1), round(y, 1)] for x, y in poly], "conf": _confidence(w, l, solidity, tight, edge, stale),
                    "size_mm": [round(w, 1), round(l, 1)], "area_mm2": round(P.area), "height_mm": height,
                    "tight": tight, "touches_edge": edge, "image_px": np.round(uv, 1).tolist(),
                    "image_px_centre": [round(v, 1) for v in centre], "estimated": True})
    msg = f"{len(out)} green blob{'s' if len(out) != 1 else ''} as clamps" + (" (calibration stale: positions unreliable)" if stale else "")
    return {**base, "status": "ok", "message": msg, "clamps": out}


# ------------------------------------------------------------------ clearance
def _clamp_poly(c: dict, grow: float) -> Polygon:
    return Polygon(c["poly"]).buffer(grow, join_style=2)


def path_hits(path, tool_r: float, clamps: list[dict], plate_z: float, margin_mm: float = CLEAR_MARGIN_MM) -> list[dict]:
    """Segments of a machine path (x, y, z...) whose tool (radius tool_r) comes within margin_mm of
    a clamp in XY while lower than the clamp top + TOP_CLEAR_MM. One hit per clamp (the first)."""
    out = []
    for k, c in enumerate(clamps):
        zone = _clamp_poly(c, tool_r + margin_mm)
        top = plate_z + float(c.get("height_mm", CLAMP_HEIGHT_MM)) + TOP_CLEAR_MM
        for i in range(len(path) - 1):
            a, b = path[i], path[i + 1]
            if min(a[2], b[2]) >= top:
                continue
            seg = LineString([(a[0], a[1]), (b[0], b[1])]) if (a[0], a[1]) != (b[0], b[1]) else Polygon(
                [(a[0], a[1]), (a[0] + 1e-6, a[1]), (a[0], a[1] + 1e-6)])
            if seg.intersects(zone):
                out.append({"clamp": k, "segment": i, "at": [round(a[0], 1), round(a[1], 1), round(min(a[2], b[2]), 1)],
                            "conf": c.get("conf")})
                break
    return out


def outline_hits(outline_xy, tool_r: float, clamps: list[dict], margin_mm: float = CLEAR_MARGIN_MM) -> list[dict]:
    """A job's cutting outline (machine XY, already the tool-centre path or its bounding box)
    passing within tool_r + margin of a clamp: the job cuts at the plate, under every clamp top."""
    line = LineString([tuple(p[:2]) for p in outline_xy])
    area = Polygon([tuple(p[:2]) for p in outline_xy]) if len(outline_xy) >= 4 else None
    out = []
    for k, c in enumerate(clamps):
        zone = _clamp_poly(c, tool_r + margin_mm)
        if line.intersects(zone) or (area is not None and area.is_valid and area.intersects(zone)):
            out.append({"clamp": k, "conf": c.get("conf")})
    return out
