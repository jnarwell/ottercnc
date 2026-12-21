"""Image measurements on one camera frame: the tool (a thin dark vertical line under the dark
collet nut), its visible length, chips moving near it, and the break detector over time.

The end mill shows as a vertical "ridge": a column darker than the pixels `d` to its left and
right. Static ridges (panel slots, plate edges) are removed by subtracting the per-pixel median
ridge response over frames taken with the machine in many different places.
"""
from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

RIDGE_D = 3          # px either side of the line (the 1/8" tool is ~3 px wide at 640x360)
RIDGE_VLEN = 9       # rows of vertical smoothing for finding the line
TRACE_FRAC = 0.35    # trace the line while the response stays above this share of its peak
MIN_PEAK = 6.0       # grey levels: weaker peaks are "no tool here"
MIN_LEN_PX = 5
NUT_MAX = 0.09       # the collet nut right above the line: centre darker than this x frame median
NUT_SIDE_MAX = 0.2   # ... and 8-12 px either side too (a dark clamp behind the tool is not this dark)


@dataclass(frozen=True)
class Tip:
    u: float          # tip column (px)
    v: float          # tip row (px): bottom end of the visible tool
    top_v: float      # top end of the line = bottom of the collet nut
    peak: float       # ridge strength (grey levels)
    nut_dark: float   # mean grey just above the line / frame median (< 1 = darker)
    nut_side: float   # the same 8-12 px either side of the line

    @property
    def length_px(self) -> float:
        return self.v - self.top_v

    @property
    def nut_ok(self) -> bool:
        """The line ends at the collet nut (so its length is the visible tool), not at
        something dark behind the tool."""
        return self.nut_dark < NUT_MAX and self.nut_side < NUT_SIDE_MAX


def gray(img: np.ndarray) -> np.ndarray:
    g = img if img.ndim == 2 else cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return g.astype(np.float32)


def ridge_raw(g: np.ndarray, d: int = RIDGE_D) -> np.ndarray:
    """Darker-than-both-sides response per pixel (no vertical smoothing)."""
    s = cv2.GaussianBlur(g, (0, 0), 1.0)
    left = cv2.copyMakeBorder(s, 0, 0, d, 0, cv2.BORDER_REPLICATE)[:, :-d]
    right = cv2.copyMakeBorder(s, 0, 0, 0, d, cv2.BORDER_REPLICATE)[:, d:]
    return np.maximum(np.minimum(left, right) - s, 0)


def ridge(g: np.ndarray, d: int = RIDGE_D, vlen: int = RIDGE_VLEN) -> np.ndarray:
    return cv2.blur(ridge_raw(g, d), (1, vlen))


def ridge_background(grays: list[np.ndarray]) -> np.ndarray:
    """Per-pixel median ridge over frames with the tool in many places: what never moves."""
    if not grays:
        raise ValueError("no frames for the ridge background")
    return np.median(np.stack([ridge(g) for g in grays]), 0).astype(np.float32)


def _trace(R0: np.ndarray, u: int, v: int, step: int, floor: float, max_gap: int = 2) -> tuple[int, int]:
    """Follow the line from (u, v) up (step -1) or down (+1) while R0 >= floor; returns the end."""
    h, w = R0.shape
    end_v, end_u, gap, y, x = v, u, 0, v, u
    while 0 <= y + step < h:
        y += step
        lo, hi = max(0, x - 1), min(w, x + 2)
        k = int(np.argmax(R0[y, lo:hi])) + lo
        if R0[y, k] >= floor:
            end_v, end_u, x, gap = y, k, k, 0
        else:
            gap += 1
            if gap > max_gap:
                break
    return end_v, end_u


def _subpixel_end(R0: np.ndarray, u: int, v: int, step: int, floor: float) -> float:
    """Where the column response crosses `floor` just past the traced end (linear interpolation)."""
    h = R0.shape[0]
    a = R0[v, u]
    nxt = v + step
    if not 0 <= nxt < h:
        return float(v)
    b = R0[nxt, max(0, u - 1):u + 2].max()
    if a <= b or a < floor:
        return float(v)
    return float(v + step * min(1.0, max(0.0, (a - floor) / (a - b))))


def _nut(g: np.ndarray, u: float, top_v: float, med: float) -> tuple[float, float]:
    tv, uu = int(round(top_v)), int(round(u))
    h, w = g.shape
    y0, y1 = max(0, tv - 8), max(1, tv - 2)
    c = g[y0:y1, max(0, uu - 3):min(w, uu + 4)]
    sides = [g[y0:y1, max(0, uu - 12):max(0, uu - 7)], g[y0:y1, min(w, uu + 8):min(w, uu + 13)]]
    sides = [x for x in sides if x.size]
    cd = float(c.mean()) / med if c.size else 9.9
    sd = float(np.mean([x.mean() for x in sides])) / med if sides else 9.9
    return round(cd, 3), round(sd, 3)


def find_tool(g: np.ndarray, bg: np.ndarray | None = None, roi: tuple[int, int, int, int] | None = None,
              require_nut: bool = False, candidates: int = 6) -> Tip | None:
    """Strongest moving vertical dark line in `roi` (x0, y0, x1, y1) with its ends.

    require_nut: only accept a line that ends under the collet nut -- used when searching the
    whole frame without a prediction."""
    h, w = g.shape
    x0, y0, x1, y1 = roi or (0, 0, w, h)
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(w, x1), min(h, y1)
    if x1 - x0 < 2 * RIDGE_D + 3 or y1 - y0 < RIDGE_VLEN:
        return None
    pad = RIDGE_D + 4
    ax0, ay0, ax1, ay1 = max(0, x0 - pad), max(0, y0 - 12), min(w, x1 + pad), min(h, y1 + 12)
    sub = g[ay0:ay1, ax0:ax1]
    R0 = cv2.blur(ridge_raw(sub), (1, 3))
    R = cv2.blur(ridge_raw(sub), (1, RIDGE_VLEN))
    if bg is not None:
        R = R - bg[ay0:ay1, ax0:ax1]
        R0 = np.maximum(R0 - cv2.blur(bg[ay0:ay1, ax0:ax1], (1, 1)), 0)
    inner = np.full(R.shape, -np.inf, np.float32)
    inner[y0 - ay0:y1 - ay0, x0 - ax0:x1 - ax0] = R[y0 - ay0:y1 - ay0, x0 - ax0:x1 - ax0]
    med = float(np.median(g)) or 1.0
    best: Tip | None = None
    work = inner.copy()
    for _ in range(candidates):
        vv, uu = np.unravel_index(int(np.argmax(work)), work.shape)
        peak = float(work[vv, uu])
        if not np.isfinite(peak) or peak < MIN_PEAK:
            break
        work[max(0, vv - 25):vv + 26, max(0, uu - 6):uu + 7] = -np.inf  # suppress this line
        floor = TRACE_FRAC * float(R0[vv, max(0, uu - 1):uu + 2].max())
        bv, bu = _trace(R0, int(uu), int(vv), +1, floor)
        tv, tu = _trace(R0, int(uu), int(vv), -1, floor)
        if bv - tv < MIN_LEN_PX:
            continue
        top_v = _subpixel_end(R0, tu, tv, -1, floor) + ay0
        nut, side = _nut(g, tu + ax0, top_v, med)
        if require_nut and not (nut < NUT_MAX and side < NUT_SIDE_MAX):
            continue
        cols = R0[max(0, bv - 4):bv + 1, max(0, bu - 2):bu + 3]
        wts = cols.sum(0)
        ucen = bu - 2 + float((wts * np.arange(len(wts))).sum() / wts.sum()) if wts.sum() > 0 else float(bu)
        tip = Tip(u=ucen + ax0, v=_subpixel_end(R0, bu, bv, +1, floor) + ay0,
                  top_v=top_v, peak=peak, nut_dark=nut, nut_side=side)
        if best is None or tip.length_px * tip.peak > best.length_px * best.peak:
            best = tip
        if not require_nut:
            break  # with a prediction window the strongest line is the answer
    return best


def motion_energy(prev: np.ndarray, cur: np.ndarray, u: float, v: float, len_px: float,
                  half_w: int = 35, below: int = 25, tool_half: int = 12) -> float | None:
    """Mean |cur - prev| around the tool tip (chips flying), excluding the tool/nut column above
    the tip, divided by the frame-wide median |cur - prev| (+1) so global flicker cancels."""
    h, w = cur.shape
    x0, x1 = int(max(0, u - half_w)), int(min(w, u + half_w + 1))
    y0, y1 = int(max(0, v - max(len_px, 10))), int(min(h, v + below + 1))
    if x1 - x0 < 5 or y1 - y0 < 5:
        return None
    d = np.abs(cur[y0:y1, x0:x1] - prev[y0:y1, x0:x1])
    m = np.ones(d.shape, bool)
    cx, cy = int(round(u)) - x0, int(round(v)) - y0 + 3
    m[:max(0, cy), max(0, cx - tool_half):max(0, cx + tool_half + 1)] = False
    if not m.any():
        return None
    glob = float(np.median(np.abs(cur[::4, ::4] - prev[::4, ::4])))
    return float(d[m].mean()) / (glob + 1.0)


def paint_out_tool(img: np.ndarray, tip: Tip, keep_frac: float) -> np.ndarray:
    """Synthetic break: inpaint the tool below `keep_frac` of its visible length (0 = snapped at
    the nut). Returns a new image; the input is untouched."""
    out = img.copy()
    cut_v = tip.top_v + keep_frac * tip.length_px
    mask = np.zeros(img.shape[:2], np.uint8)
    u = int(round(tip.u))
    mask[int(cut_v):int(np.ceil(tip.v)) + 3, max(0, u - 3):u + 4] = 255
    return cv2.inpaint(out, mask, 3, cv2.INPAINT_TELEA)


# ------------------------------------------------------------------ break detector over time
@dataclass(frozen=True)
class BreakConfig:
    drop_frac: float = 0.30   # shorter than (1 - drop_frac) x baseline ...
    k: int = 6                # ... for k consecutive observed frames -> alarm
    baseline_n: int = 45      # running median over this many good lengths
    warmup: int = 10          # good lengths needed before alarms are possible


def break_scan(lengths: list[float | None], hidden_px: list[float], cfg: BreakConfig = BreakConfig()) -> tuple[list[dict], list[bool], list[float | None]]:
    """lengths: visible tool length per frame (None = tool not found where predicted).
    hidden_px: how much of the tool the stock hides at that frame (in-metal depth, px; 0 above).
    Returns (alarms, short flag per frame, baseline per frame). A frame is short when the tool is
    missing (above the stock) or shorter than baseline*(1-drop_frac) - hidden. Short frames never
    feed the baseline. An alarm's frame is the k-th short frame in a row (when it would fire)."""
    good: list[float] = []
    alarms, short, base = [], [], []
    run = 0
    in_alarm = False
    for i, (L, hid) in enumerate(zip(lengths, hidden_px)):
        b = float(np.median(good[-cfg.baseline_n:])) if len(good) >= cfg.warmup else None
        base.append(b)
        if b is None:
            short.append(False)
            if L is not None and hid <= 0:
                good.append(L)
            continue
        if L is None and hid > 0:
            short.append(False)  # in the metal the tip is often hidden (chips, the cut wall): no evidence
            continue
        is_short = L is None or L < b * (1 - cfg.drop_frac) - hid
        short.append(is_short)
        if is_short:
            run += 1
            if run >= cfg.k and not in_alarm:
                alarms.append({"frame": i, "first_short_frame": i - cfg.k + 1, "baseline_px": round(b, 2),
                               "seen_px": None if L is None else round(L, 2)})
                in_alarm = True
        else:
            run = 0
            in_alarm = False
            if hid <= 0:
                good.append(L)
    return alarms, short, base
