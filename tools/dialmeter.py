"""DialMeter: track the indicator needle on every camera frame.

  lock()      find the dial once, fit its rim ellipse (camera tilt), build the
              affine that turns the ellipse back into a circle ("rectify").
  calibrate_ticks()  find the 60 graduations in the rectified face and map
              image angle -> division from the dial's own printed scale.
  on_frame()  every frame: rectify, read the needle, unwrap across revolutions,
              append to the series (this is what makes readings continuous).
  read()      mean of the next n frames after a time (one averaged reading).

Readings are in divisions (0.0005 in each), cumulative since lock, so one or
several needle revolutions are counted rather than folded.
"""
from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import replace, dataclass, field

import cv2
import numpy as np

import dialread
from camera import Frame

DIV_PER_REV = dialread.DIV_PER_REV
DEG_PER_DIV = 360.0 / DIV_PER_REV
MIN_CONF = 1.3
RELOCATE_EVERY_S = 2.0
DIAL_MOVED_PX = 8.0
HALF_TURN_DIV = 30.0
FLIP_LO_DIV, FLIP_HI_DIV = 24.0, 36.0
STATUS_BGR = {"ok": (0, 255, 0), "reseed": (255, 200, 0), "flip": (0, 140, 255), "low_conf": (0, 0, 255)}
END_HOLD_S = 1.0  # keep reading the same needle end while good frames keep coming
RESEED_FRAMES = 8  # this many rejected frames in a row that agree: the history was wrong, not them
RESEED_S = 0.8  # ... and spanning this long, so the rule means the same at any frame rate
RESEED_AGREE_DIV = 1.0


@dataclass(frozen=True)
class Geometry:
    cx: float  # Hough centre/radius in the full frame
    cy: float
    r: float
    M: np.ndarray  # 2x3 affine: full frame -> rectified face
    size: int  # rectified image is size x size, dial centred, radius R
    R: float
    tilt_ratio: float  # minor/major axis of the rim ellipse (1.0 = square-on)
    tilt_deg: float  # direction of the major axis
    ellipse_ok: bool


class Unreadable(RuntimeError):
    """No good frames in time. A test reading can go missing (the recording keeps the
    frames); a touch-off cannot (it needs the needle to feel contact)."""


@dataclass(frozen=True)
class TickCal:
    found: int
    spacing_deg: float
    residual_div_rms: float  # how far printed ticks sit from an even 6 deg spacing
    angles: tuple[float, ...]  # rectified image angle of each tick, sorted
    ok: bool
    hidden: int = 0  # graduations under the needle, not looked for
    ecc_div: float = 0.0  # once-per-turn error amplitude (centre not exactly on the pivot)
    ecc_phase_deg: float = 0.0
    raw_rms: float = 0.0  # residual before the once-per-turn term is taken out
    band_r: float = 0.0  # radius (px, rectified) the graduations were read at


@dataclass(frozen=True)
class Sample:
    idx: int
    t: float
    angle: float
    div: float  # cumulative divisions since lock
    conf: float


@dataclass(frozen=True)
class Reading:
    div: float  # mean
    std: float
    n: int
    conf_min: float
    t0: float
    t1: float


def _ellipse_affine(ex: float, ey: float, a: float, b: float, theta_deg: float,
                    size: int) -> np.ndarray:
    """Affine taking the ellipse (centre ex,ey; semi-axes a along theta, b across) to a
    circle of radius max(a,b) centred in a size x size image."""
    R = max(a, b)
    t = np.radians(theta_deg)
    rot = np.array([[np.cos(t), -np.sin(t)], [np.sin(t), np.cos(t)]])
    scale = np.diag([R / a, R / b])
    A = rot @ scale @ rot.T
    c = np.array([size / 2.0, size / 2.0])
    off = c - A @ np.array([ex, ey])
    return np.hstack([A, off[:, None]]).astype(np.float64)


def face_ellipse(gray: np.ndarray, min_r: float = 60.0):
    """The dial face as the largest bright, ellipse-shaped blob: ((cx, cy), (a, b), theta)
    with semi-axes a, b. Convex hull, so the needle and ticks do not dent the outline."""
    blur = cv2.GaussianBlur(gray, (5, 5), 0)
    _, bw = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    contours, _ = cv2.findContours(bw, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    h, w = gray.shape
    best = None
    for c in contours:
        if len(c) < 20 or cv2.contourArea(c) < np.pi * min_r ** 2:
            continue
        hull = cv2.convexHull(c)
        if len(hull) < 5:
            continue
        (ex, ey), (MA, ma), th = cv2.fitEllipse(hull)
        a, b = MA / 2.0, ma / 2.0
        if min(a, b) / max(a, b) < 0.6 or not (max(a, b) <= ex <= w - max(a, b)
                                               and max(a, b) <= ey <= h - max(a, b)):
            continue
        fill = cv2.contourArea(hull) / (np.pi * a * b)
        if fill < 0.9:
            continue
        mask = np.zeros_like(gray)
        cv2.ellipse(mask, ((ex, ey), (MA * 0.8, ma * 0.8), th), 255, -1)
        if np.median(gray[mask > 0]) < dialread.FACE_MIN:
            continue
        if best is None or a * b > best[1][0] * best[1][1]:
            best = ((ex, ey), (a, b), th)
    return best


def fit_geometry(gray: np.ndarray) -> Geometry | None:
    fe = face_ellipse(gray)
    if fe is not None:
        (ex, ey), (a, b), th = fe
        ok = True
    else:  # fall back to the Hough circle, no tilt correction
        d = dialread.locate_dial(gray)
        if d is None:
            return None
        ex, ey, a, b, th, ok = d.cx, d.cy, d.r, d.r, 0.0, False
    R = float(max(a, b))
    size = int(round(2.3 * R)) | 1
    M = _ellipse_affine(ex, ey, a, b, th, size)
    return Geometry(float(ex), float(ey), R, M, size, R, float(min(a, b) / R), float(th), ok)


def _hough_near(gray: np.ndarray, hx: float, hy: float, min_r: int = 30):
    """Bright-faced circle containing (hx, hy), nearest centre first."""
    g = cv2.medianBlur(gray, 5)
    h, w = g.shape
    found = cv2.HoughCircles(g, cv2.HOUGH_GRADIENT, dp=1.2, minDist=20, param1=120, param2=30,
                             minRadius=min_r, maxRadius=min(h, w) // 2)
    if found is None:
        return None
    best = None
    for cx, cy, r in found[0]:
        dist = np.hypot(cx - hx, cy - hy)
        if dist > r or not (r <= cx <= w - r and r <= cy <= h - r):
            continue
        if dialread._face_brightness(g, cx, cy, r) < dialread.FACE_MIN:
            continue
        if best is None or dist < best[0]:
            best = (dist, float(cx), float(cy), float(r))
    return None if best is None else best[1:]


def _rim_ellipse(gray: np.ndarray, cx: float, cy: float, r: float):
    """Fit an ellipse to strong edges within +-6 % of the circle; None if it is not dial-like."""
    edges = cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 0), 60, 150)
    ys, xs = np.nonzero(edges)
    band = np.abs(np.hypot(xs - cx, ys - cy) - r) < 0.06 * r
    if band.sum() < 40:
        return None
    (ex, ey), (MA, ma), th = cv2.fitEllipse(np.column_stack([xs[band], ys[band]]).astype(np.float32))
    a, b = MA / 2.0, ma / 2.0
    if min(a, b) / max(a, b) < 0.75 or np.hypot(ex - cx, ey - cy) > 0.1 * r:
        return None
    return (ex, ey), (a, b), th


def rim_from_click(gray: np.ndarray, hx: float, hy: float, max_r: int = 450,
                   rays: int = 120) -> tuple[tuple[float, float], tuple[float, float], float] | None:
    """Dial face outline from a click near its centre: along rays outward, the face is
    bright and the bezel is a long dark run. Robust circle (RANSAC) then ellipse fit,
    so rays that stop on a tick, the needle or printing are thrown out."""
    g = cv2.GaussianBlur(gray, (5, 5), 0).astype(np.float32)
    h, w = g.shape
    ann = []
    for rr in range(20, 80, 4):
        for a in np.linspace(0, 2 * np.pi, 36, endpoint=False):
            x, y = int(hx + rr * np.cos(a)), int(hy + rr * np.sin(a))
            if 0 <= x < w and 0 <= y < h:
                ann.append(g[y, x])
    if not ann:
        return None
    face = float(np.percentile(ann, 75))  # the face is the bright majority near the centre
    thr = 0.6 * face
    radii = np.arange(8, max_r, 1.0)
    pts = []
    for a in np.linspace(0, 2 * np.pi, rays, endpoint=False):
        xs, ys = hx + radii * np.cos(a), hy + radii * np.sin(a)
        ok = (xs >= 0) & (xs < w - 1) & (ys >= 0) & (ys < h - 1)
        if not ok.all():
            xs, ys = xs[ok], ys[ok]
        prof = cv2.remap(g, xs.astype(np.float32)[None, :], ys.astype(np.float32)[None, :],
                         cv2.INTER_LINEAR)[0]
        bright = np.nonzero(prof >= thr)[0]
        if not len(bright):
            continue
        dark = prof < thr
        run = 0
        for i in range(bright[0], len(prof)):
            run = run + 1 if dark[i] else 0
            if run >= 8:  # a long dark run: the bezel, not a tick
                k = i - run + 1
                pts.append((xs[k], ys[k]))
                break
    if len(pts) < 20:
        return None
    P = np.array(pts, np.float64)
    rng = np.random.default_rng(0)
    best = None
    for _ in range(300):
        a, b, c = P[rng.choice(len(P), 3, replace=False)]
        # circle through three points
        d = 2 * (a[0] * (b[1] - c[1]) + b[0] * (c[1] - a[1]) + c[0] * (a[1] - b[1]))
        if abs(d) < 1e-6:
            continue
        ux = ((a @ a) * (b[1] - c[1]) + (b @ b) * (c[1] - a[1]) + (c @ c) * (a[1] - b[1])) / d
        uy = ((a @ a) * (c[0] - b[0]) + (b @ b) * (a[0] - c[0]) + (c @ c) * (b[0] - a[0])) / d
        r = np.hypot(a[0] - ux, a[1] - uy)
        if r < 25 or np.hypot(ux - hx, uy - hy) > 0.5 * r:
            continue
        inl = np.abs(np.hypot(P[:, 0] - ux, P[:, 1] - uy) - r) < max(2.0, 0.03 * r)
        if best is None or inl.sum() > best.sum():
            best = inl
    if best is None or best.sum() < 0.4 * len(P) or best.sum() < 12:
        return None
    (ex, ey), (MA, ma), th = cv2.fitEllipse(P[best].astype(np.float32))
    return (ex, ey), (MA / 2.0, ma / 2.0), th


def rim_fit(gray: np.ndarray, cx: float, cy: float, r: float, rays: int = 360):
    """Sub-pixel face/bezel edge. Along each ray in [0.75r, 1.25r]: the white face ends at
    the strongest falling edge that is followed by a dark run (the black rim). The rim
    is about the same thickness all round, so a dark run much shorter than the median
    is a tick, the needle or print and is dropped. Ellipse fit with two rounds of
    residual rejection. Returns ((ex, ey), (a, b), theta, rim_px, n_used) or None."""
    g = cv2.GaussianBlur(gray, (3, 3), 0).astype(np.float32)
    h, w = g.shape
    radii = np.arange(0.75 * r, 1.25 * r, 0.5, dtype=np.float32)
    ang = np.linspace(0, 2 * np.pi, rays, endpoint=False, dtype=np.float32)
    xs = cx + radii[None, :] * np.cos(ang)[:, None]
    ys = cy + radii[None, :] * np.sin(ang)[:, None]
    prof = cv2.remap(g, xs, ys, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    pts, runs = [], []
    n0 = max(4, len(radii) // 5)
    for k in range(rays):
        p = prof[k]
        face_k = float(np.median(p[:n0]))  # this ray's own face level (shading varies)
        rim_k = float(np.min(p))
        if face_k - rim_k < 20:  # no contrast on this ray
            continue
        thr = 0.5 * (face_k + rim_k)
        dark = p < thr
        i = n0
        while i < len(p):
            if dark[i]:
                j = i
                while j < len(p) and dark[j]:
                    j += 1
                if j - i >= 6:  # >= 3 px dark: the rim, not a tick line
                    # sub-pixel: linear interpolation of the threshold crossing
                    a0, a1 = p[i - 1], p[i]
                    frac = (a0 - thr) / (a0 - a1) if a0 != a1 else 0.0
                    rr = radii[0] + (i - 1 + frac) * 0.5
                    pts.append((cx + rr * np.cos(ang[k]), cy + rr * np.sin(ang[k])))
                    runs.append((j - i) * 0.5)
                    break
                i = j
            i += 1
    if len(pts) < 60:
        return None
    P, runs = np.array(pts), np.array(runs)
    rim = float(np.median(runs))
    keep = runs >= 0.5 * rim  # shorter than half the rim: not the rim
    P = P[keep]
    el = None
    for _ in range(3):
        if len(P) < 30:
            return None
        el = cv2.fitEllipse(P.astype(np.float32))
        (ex, ey), (MA, ma), th = el
        # radial residual against the fitted ellipse
        t = np.radians(th)
        dx, dy = P[:, 0] - ex, P[:, 1] - ey
        u = dx * np.cos(t) + dy * np.sin(t)
        v = -dx * np.sin(t) + dy * np.cos(t)
        rho = np.hypot(u / (MA / 2), v / (ma / 2))
        res = (rho - 1) * np.hypot(u, v)
        mad = float(np.median(np.abs(res - np.median(res)))) + 1e-6
        good = np.abs(res - np.median(res)) < max(1.0, 3 * 1.4826 * mad)
        if good.all():
            break
        P = P[good]
    (ex, ey), (MA, ma), th = el
    return (ex, ey), (MA / 2.0, ma / 2.0), th, rim, len(P)


def fit_geometry_at(gray: np.ndarray, hx: float, hy: float, half: int = 450) -> tuple[Geometry, tuple] | None:
    """Lock on the dial under a click at (hx, hy). Returns geometry and a tracking window."""
    h, w = gray.shape
    x0, y0 = int(max(0, hx - half)), int(max(0, hy - half))
    x1, y1 = int(min(w, hx + half)), int(min(h, hy + half))
    crop = gray[y0:y1, x0:x1]
    el = rim_from_click(crop, hx - x0, hy - y0, max_r=half)
    if el is None:
        return None
    (ex, ey), (a, b), th = el
    fine = rim_fit(crop, ex, ey, max(a, b))  # refine to sub-pixel on the black rim
    if fine is not None:
        (ex, ey), (a, b), th, _, _ = fine
    ok = min(a, b) / max(a, b) > 0.75
    R = float(max(a, b))
    size = int(round(2.3 * R)) | 1
    M = _ellipse_affine(ex + x0, ey + y0, a, b, th, size)
    g = Geometry(float(ex + x0), float(ey + y0), R, M, size, R, float(min(a, b) / R), float(th), ok)
    win = (int(max(0, g.cx - 1.8 * R)), int(max(0, g.cy - 1.8 * R)),
           int(min(w, g.cx + 1.8 * R)), int(min(h, g.cy + 1.8 * R)))
    return g, win


def locate_centre(gray: np.ndarray) -> tuple[float, float] | None:
    fe = face_ellipse(gray)
    if fe is not None:
        return fe[0]
    d = dialread.locate_dial(gray)
    return (d.cx, d.cy) if d else None


def rectify(gray: np.ndarray, g: Geometry) -> np.ndarray:
    return cv2.warpAffine(gray, g.M, (g.size, g.size), flags=cv2.INTER_LINEAR,
                          borderMode=cv2.BORDER_REPLICATE)


def find_ticks(rect: np.ndarray, R: float, needle_deg: float | None = None) -> TickCal:
    """Graduations: dark radial marks in the outer band of the face, 6 deg apart."""
    c = rect.shape[0] / 2.0
    step = 0.1
    angles = np.arange(0.0, 360.0, step)
    a = np.radians(angles)[:, None]
    best = None
    for lo in (0.70, 0.76, 0.82, 0.88):  # pick the band where the 60-fold pattern is strongest
        radii = np.linspace(lo, lo + 0.08, 8) * R
        xs = c + radii[None, :] * np.sin(a)
        ys = c - radii[None, :] * np.cos(a)
        vals = cv2.remap(rect.astype(np.float32), xs.astype(np.float32), ys.astype(np.float32),
                         cv2.INTER_LINEAR)
        prof = 255.0 - vals.mean(axis=1)
        power = np.abs(np.fft.rfft(prof - prof.mean()))[DIV_PER_REV]
        if best is None or power > best[0]:
            best = (power, prof, float((lo + 0.04) * R))
    prof = best[1]
    prof = prof - np.median(prof)
    if needle_deg is not None:
        near = np.abs((angles - needle_deg + 180) % 360 - 180) < 4
        prof = np.where(near, 0.0, prof)
    thr = 0.35 * np.percentile(prof, 99)
    n = len(prof)
    peaks = []
    half = int(round(2.0 / step))  # local max over +-2 deg
    for i in range(n):
        v = prof[i]
        if v < thr:
            continue
        win = prof[[(i + k) % n for k in range(-half, half + 1)]]
        if v >= win.max():
            w = np.clip(win - thr, 0, None)
            off = float(np.sum(w * np.arange(-half, half + 1)) / (np.sum(w) + 1e-9)) * step
            peaks.append((angles[i] + off) % 360)
    peaks = sorted(peaks)
    if len(peaks) < 10:
        return TickCal(len(peaks), 0.0, 99.0, tuple(peaks), False)
    # fit even spacing: phase from the 60-fold harmonic, then residual per tick
    ph = np.angle(np.sum(np.exp(1j * np.radians(np.array(peaks) * DIV_PER_REV))))
    base = np.degrees(ph) / DIV_PER_REV
    p = np.array(peaks)
    res = (((p - base + DEG_PER_DIV / 2) % DEG_PER_DIV) - DEG_PER_DIV / 2) / DEG_PER_DIV
    raw_rms = float(np.sqrt(np.mean(np.square(res))))
    # A smooth once-per-turn error is the rectifying centre sitting a little off the
    # pivot (measured 2026-12-17: ~0.15 div, all ticks on one side shifted the same way).
    # It is geometry, fit and reported, not scatter in the printed scale.
    th = np.radians(p)
    A = np.column_stack([np.ones_like(th), np.cos(th), np.sin(th)])
    coef, *_ = np.linalg.lstsq(A, res, rcond=None)
    rms = float(np.sqrt(np.mean(np.square(res - A @ coef))))
    ecc = float(np.hypot(coef[1], coef[2]))
    ecc_ph = float(np.degrees(np.arctan2(coef[2], coef[1])) % 360)
    sp = float(np.median(np.diff(peaks)))
    hidden = 0
    if needle_deg is not None:  # graduations inside the masked +-4 deg around the needle
        slots = (base + DEG_PER_DIV * np.arange(DIV_PER_REV)) % 360
        masked = int(np.sum(np.abs((slots - needle_deg + 180) % 360 - 180) < 4))
        hidden = min(masked, max(0, DIV_PER_REV - len(peaks)))  # one at the mask edge may still show
    expected = DIV_PER_REV - hidden
    ok = len(peaks) >= 0.8 * expected and rms < 0.1
    return TickCal(len(peaks), sp, rms, tuple(peaks), ok, hidden, ecc, ecc_ph, raw_rms, best[2])


RECENTRE_MAX_PX = 6.0  # a bigger correction means a bad tick fit, not an off centre


def recentre(gray: np.ndarray, g: Geometry, needle_deg: float | None = None,
             rounds: int = 3) -> tuple[Geometry, TickCal | None]:
    """Move the rectifying centre onto the needle's pivot, using the printed graduations.

    The rim fit puts the centre a little off the pivot. Seen from a wrong centre, every
    graduation shifts in angle by -(d . t)/r (d = centre error, t = tangent), a smooth
    once-per-turn pattern; the needle, whose line is fitted through the centre, is
    biased the same way. Fitting that pattern on the ticks gives d; shifting the
    rectification by d makes both ticks and needle read from the true pivot.
    2026-12-17: 0.13 div once-per-turn on the real dial before this."""
    tk = None
    if needle_deg is None:  # mask the needle so it isn't taken for a graduation
        r0 = rectify(gray, g)
        needle_deg = dialread.needle_angle(r0, dialread.Dial(g.size / 2, g.size / 2, g.R)).angle_deg
    for _ in range(rounds):
        tk = find_ticks(rectify(gray, g), g.R, needle_deg)
        if not tk.ok or tk.band_r <= 0 or tk.ecc_div < 0.01:
            break
        ph = np.radians(tk.ecc_phase_deg)
        b, c = tk.ecc_div * np.cos(ph), tk.ecc_div * np.sin(ph)  # res = b cos + c sin (div)
        k = np.radians(DEG_PER_DIV) * tk.band_r
        dx, dy = -b * k, -c * k  # assumed centre minus true pivot, rectified px
        if np.hypot(dx, dy) > RECENTRE_MAX_PX:
            break
        M = g.M.copy()
        M[:, 2] += (dx, dy)  # the true pivot now lands on the rectified centre
        inv = cv2.invertAffineTransform(M)
        cx, cy = inv @ np.array([g.size / 2.0, g.size / 2.0, 1.0])
        g = replace(g, M=M, cx=float(cx), cy=float(cy))
    return g, tk


def _ridge_cover(rect: np.ndarray, R: float, deg: float, lo: float = 0.2, hi: float = 0.75,
                 contrast: float = 6.0) -> float:
    """Fraction of the band lo..hi (in R) along `deg` where a thin line is darker than the
    face right beside it. Relative to the local face, so a thin light pointer counts as
    much as the thick dark counterweight; inside the tick ring, so graduations don't."""
    c = rect.shape[0] / 2.0
    g = cv2.GaussianBlur(rect.astype(np.float32), (3, 3), 0)
    a = np.radians(deg)
    u = np.array([np.sin(a), -np.cos(a)])
    nrm = np.array([np.cos(a), np.sin(a)])
    radii = np.arange(lo * R, hi * R, 1.0)

    def at(t: float) -> np.ndarray:
        X = c + radii * u[0] + t * nrm[0]
        Y = c + radii * u[1] + t * nrm[1]
        return cv2.remap(g, X[None].astype(np.float32), Y[None].astype(np.float32), cv2.INTER_LINEAR)[0]
    core = np.min([at(t) for t in (-1.5, -0.75, 0.0, 0.75, 1.5)], axis=0)
    side = np.median([at(t) for t in (-7.0, -6.0, -5.0, 5.0, 6.0, 7.0)], axis=0)
    return float(np.mean(side - core > contrast))


POINTER_MARGIN = 0.2  # coverage difference needed to call one end the pointer


def end_vote(rect: np.ndarray, R: float, deg: float) -> tuple[float, float]:
    """(the end that looks like the pointer: deg or deg+180, how clearly). The pointer is
    the end whose thin line runs out toward the graduations; the tail (counterweight) is
    short. Measured on 2026-12-17 frames: pointer covers ~1.0 of the band, tail ~0.5, at
    both a horizontal and a diagonal needle."""
    line = needle_line(rect, R, deg)
    f, b = _ridge_cover(rect, R, line), _ridge_cover(rect, R, (line + 180.0) % 360.0)
    return ((deg + 180.0) % 360.0 if b > f else deg), abs(f - b)


def pointer_end(rect: np.ndarray, R: float, deg: float) -> float:
    """The pointer end if it is clear-cut, else `deg` unchanged."""
    choice, margin = end_vote(rect, R, deg)
    return choice if margin >= POINTER_MARGIN else deg


def needle_line(rect: np.ndarray, R: float, coarse_deg: float) -> float:
    """Refine the needle angle: at each radius along the coarse direction find the dark
    ridge's centre across the needle (darkness-weighted, sub-pixel), then fit a line
    through those centres and the pivot. Angles: 0 = up, clockwise positive."""
    c = rect.shape[0] / 2.0
    g = rect.astype(np.float32)
    a = np.radians(coarse_deg)
    u = np.array([np.sin(a), -np.cos(a)])  # along the needle
    nrm = np.array([np.cos(a), np.sin(a)])  # across it (clockwise side positive)
    radii = np.arange(0.18 * R, 0.72 * R, 1.0)
    span = max(4.0, 0.06 * R)
    ts = np.arange(-span, span + 0.01, 0.5)
    X = c + radii[:, None] * u[0] + ts[None, :] * nrm[0]
    Y = c + radii[:, None] * u[1] + ts[None, :] * nrm[1]
    v = cv2.remap(g, X.astype(np.float32), Y.astype(np.float32), cv2.INTER_LINEAR)
    dark = np.clip(np.percentile(v, 80, axis=1)[:, None] - v, 0, None)
    wsum = dark.sum(axis=1)
    ok = wsum > 0.25 * np.median(wsum[wsum > 0]) if (wsum > 0).any() else wsum > 0
    if ok.sum() < 10:
        return coarse_deg
    off = (dark * ts[None, :]).sum(axis=1)[ok] / wsum[ok]
    rr = radii[ok]
    wt = wsum[ok]
    # line through the pivot: off = k * r  (weighted least squares)
    k = float(np.sum(wt * rr * off) / np.sum(wt * rr * rr))
    return float((coarse_deg + np.degrees(np.arctan(k))) % 360)


@dataclass
class DialMeter:
    geometry: Geometry | None = None
    ticks: TickCal | None = None
    series: deque = field(default_factory=lambda: deque(maxlen=20000))
    shift_px: float = 0.0
    lost: str | None = None
    _last_angle: float | None = None
    _turns_div: float = 0.0
    center_div: float | None = None
    _recent: list = field(default_factory=list)
    flips: int = 0
    _last_locate: float = 0.0
    _cond: threading.Condition = field(default_factory=threading.Condition)
    _taps: list = field(default_factory=list)
    window: tuple | None = None  # tracking window (x0, y0, x1, y1) from a click lock
    _centres: list = field(default_factory=list)
    _baseline: tuple | None = None
    follows: int = 0
    reseeds: int = 0
    _last_ok_wall: float = 0.0
    _rejected: list = field(default_factory=list)  # consecutive flip-rejected readings
    last_detail: dict = field(default_factory=dict)  # what the last frame was judged as (for the recorder)
    recentre_note: str = ""

    def lock_at(self, gray: np.ndarray, x: float, y: float) -> Geometry:
        out = fit_geometry_at(gray, x, y)
        if out is None:
            raise RuntimeError("no dial under that point: click the middle of the dial face")
        self.window = out[1]
        return self._set(self._centred(gray, out[0]))

    def lock(self, gray: np.ndarray) -> Geometry:
        g = fit_geometry(gray)
        if g is None:
            raise RuntimeError("no dial in view: point the camera at the indicator")
        self.window = None
        return self._set(self._centred(gray, g))

    def set_center(self, div: float) -> None:
        """Centre the one-turn window on this reading (the touch-off calls it at P0)."""
        self.center_div = div

    def _follow(self, gray: np.ndarray, x: float, y: float) -> None:
        """The picture moved (phone shifted or reframed): move the lock with the dial.
        The needle angle is measured against the face, so it is unaffected; the
        reading's unwrap state is kept. shift_px still reports the total move."""
        out = fit_geometry_at(gray, x, y, half=int(1.6 * self.geometry.R))
        if out is None:
            return
        self.geometry, self.window = self._centred(gray, out[0]), out[1]
        self.follows += 1

    def _centred(self, gray: np.ndarray, g: Geometry) -> Geometry:
        """The lock with its centre moved onto the needle pivot (see recentre). Kept as
        fitted if the graduations can't be read well enough to say where the pivot is."""
        try:
            g2, tk = recentre(gray, g)
        except Exception as exc:  # the lock must not fail because the refinement did
            self.recentre_note = f"not recentred: {exc!r}"
            return g
        moved = float(np.hypot(g2.cx - g.cx, g2.cy - g.cy))
        self.recentre_note = (f"centre moved {moved:.2f} px onto the pivot; once-per-turn "
                              f"{tk.ecc_div:.3f} div left" if tk is not None else "not recentred")
        return g2

    def _set(self, g: Geometry) -> Geometry:
        self.geometry, self._last_angle, self._turns_div = g, None, 0.0
        self.center_div, self._recent, self._rejected = None, [], []
        self.shift_px, self.lost = 0.0, None
        self._centres, self._baseline, self._last_locate = [], None, 0.0
        self.series.clear()
        return g

    def calibrate_ticks(self, gray: np.ndarray) -> TickCal:
        g = self._need()
        rect = rectify(gray, g)
        n = dialread.needle_angle(rect, dialread.Dial(g.size / 2, g.size / 2, g.R))
        self.ticks = find_ticks(rect, g.R, n.angle_deg)
        return self.ticks

    def _need(self) -> Geometry:
        if self.geometry is None:
            raise RuntimeError("dial not locked")
        return self.geometry

    def measure(self, gray: np.ndarray) -> tuple[float, float]:
        g = self._need()
        rect = rectify(gray, g)
        n = dialread.needle_angle(rect, dialread.Dial(g.size / 2, g.size / 2, g.R))
        if n.confidence < MIN_CONF:
            return n.angle_deg, n.confidence
        return needle_line(rect, g.R, self._choose_end(rect, g.R, n.angle_deg)), n.confidence

    def _choose_end(self, rect: np.ndarray, R: float, coarse: float) -> float:
        """Which end of the needle to read. The pointer detector decides when it is
        clear-cut; otherwise stay on the end nearest the last good reading (switching
        ends reads half a turn, 30 div, wrong). Either end gives the same reading
        CHANGES, so consistency is what matters."""
        choice, margin = end_vote(rect, R, coarse)
        if margin >= POINTER_MARGIN:
            return choice
        last = self._last_angle
        if last is not None and time.time() - self._last_ok_wall < END_HOLD_S:
            alt = (coarse + 180.0) % 360
            d0 = abs((coarse - last + 180) % 360 - 180)
            d1 = abs((alt - last + 180) % 360 - 180)
            return coarse if d0 <= d1 else alt
        return coarse

    def on_frame(self, f: Frame) -> Sample | None:
        if self.geometry is None:
            return None
        if f.t - self._last_locate > RELOCATE_EVERY_S:
            self._last_locate = f.t
            if self.window is not None:
                x0, y0, x1, y1 = self.window
                hit = rim_fit(f.gray[y0:y1, x0:x1], self.geometry.cx - x0, self.geometry.cy - y0,
                              self.geometry.R)
                c = None if hit is None else (hit[0][0] + x0, hit[0][1] + y0)
            else:
                c = locate_centre(f.gray)
            if c is not None:
                # compare like with like: the baseline is this same check's first answer after
                # the lock, and the shift is the median of the last few checks (one bad fit
                # is not a bump)
                self._centres = (self._centres + [c])[-5:]
                if self._baseline is None:
                    self._baseline = c
                mx = float(np.median([p[0] for p in self._centres]))
                my = float(np.median([p[1] for p in self._centres]))
                self.shift_px = float(np.hypot(mx - self._baseline[0], my - self._baseline[1]))
                if self.window is not None and np.hypot(mx - self.geometry.cx, my - self.geometry.cy) > 1.5:
                    self._follow(f.gray, mx, my)
        angle, conf = self.measure(f.gray)
        s, status = self._judge(f, angle, conf)
        g = self.geometry
        self.last_detail = {"idx": f.idx, "t": round(f.t, 3), "cx": round(g.cx, 2), "cy": round(g.cy, 2),
                            "R": round(g.R, 2), "angle": round(angle, 3), "conf": round(conf, 2),
                            "div": None if s.div != s.div else round(s.div, 4), "status": status,
                            "center_div": None if self.center_div is None else round(self.center_div, 3),
                            "shift_px": round(self.shift_px, 2), "follows": self.follows,
                            "M": ";".join(f"{v:.6g}" for v in g.M.ravel()), "size": g.size,
                            "flips": self.flips, "reseeds": self.reseeds}
        with self._cond:
            self.series.append(s)
            for tap in self._taps:
                tap.append(s)
            self._cond.notify_all()
        return s

    def _judge(self, f: Frame, angle: float, conf: float) -> tuple[Sample, str]:
        if conf < MIN_CONF:
            return Sample(f.idx, f.t, angle, float("nan"), conf), "low_conf"
        raw = angle / DEG_PER_DIV
        if self.center_div is None:
            self.center_div = raw
        # the indicator's travel is under one turn: no revolution counting, just a
        # fixed one-turn window around the centre (P0 once a touch-off sets it)
        div = self.center_div + ((raw - self.center_div + HALF_TURN_DIV) % (2 * HALF_TURN_DIV)
                                 - HALF_TURN_DIV)
        ref = float(np.median(self._recent)) if len(self._recent) >= 3 else None
        status = "ok"
        if ref is not None and FLIP_LO_DIV < abs(div - ref) < FLIP_HI_DIV:
            # half a turn from the last few frames: a pointer/tail mix-up - in this frame,
            # or in the history. A short run is the frame; a long steady run is the history.
            self._rejected.append((f.t, div))
            run = [d for t, d in self._rejected if t >= f.t - RESEED_S]
            if (len(self._rejected) < RESEED_FRAMES or f.t - self._rejected[0][0] < RESEED_S
                    or np.ptp(run) > RESEED_AGREE_DIV):
                self.flips += 1
                return Sample(f.idx, f.t, angle, float("nan"), conf), "flip"
            self._recent = [d for _, d in self._rejected[-3:]]
            self.reseeds += 1
            status = "reseed"
        self._rejected = []
        self._recent = (self._recent + [div])[-3:]
        self._last_angle, self._turns_div = angle, div
        self._last_ok_wall = time.time()
        return Sample(f.idx, f.t, angle, div, conf), status

    def read(self, after: float, n: int = 5, timeout: float = 5.0) -> Reading:
        """Average the first n good frames that arrive after time `after`."""
        end = time.time() + timeout
        with self._cond:
            while True:
                good = [s for s in self.series if s.t > after and s.div == s.div]
                if len(good) >= n:
                    good = good[:n]
                    break
                left = end - time.time()
                if left <= 0:
                    raise Unreadable(f"dial unreadable: {len(good)}/{n} good frames in {timeout}s")
                self._cond.wait(left)
        v = np.array([s.div for s in good])
        return Reading(float(v.mean()), float(v.std(ddof=1)) if n > 1 else 0.0, n,
                       float(min(s.conf for s in good)), good[0].t, good[-1].t)

    def tap(self) -> list[Sample]:
        """Start collecting every new sample into the returned list (until untap)."""
        buf: list[Sample] = []
        with self._cond:
            self._taps.append(buf)
        return buf

    def untap(self, buf: list[Sample]) -> None:
        with self._cond:
            if buf in self._taps:
                self._taps.remove(buf)

    def latest(self) -> Sample | None:
        return self.series[-1] if self.series else None

    def overlay(self, img: np.ndarray, scale: float) -> None:
        g, s = self.geometry, self.latest()
        if g is None:
            return
        c = (int(g.cx * scale), int(g.cy * scale))
        cv2.circle(img, c, int(g.r * scale), (0, 200, 255), 2)
        if s is not None and s.angle == s.angle:
            # always show what the tracker saw; the colour says what it decided
            colour = STATUS_BGR.get(self.last_detail.get("status", "ok"), (0, 255, 0))
            a = np.radians(s.angle)
            tip = (int(c[0] + 0.7 * g.r * scale * np.sin(a)), int(c[1] - 0.7 * g.r * scale * np.cos(a)))
            cv2.line(img, c, tip, colour, 2)
            st = self.last_detail.get("status")
            if st and st != "ok":
                cv2.putText(img, st, (c[0] - 30, c[1] + int(g.r * scale) + 22), cv2.FONT_HERSHEY_SIMPLEX,
                            0.6, colour, 2)
