"""Per-segment engagement on a 2.5D heightmap: for each move, how much new material the
tool takes radially (ae / D) and axially (ap), in program order.

Unlike cam.feedsched.Grid (one boolean layer per Z level), a heightmap handles passes at
different step-downs over the same spot (roughing then a full-depth finish pass) and ramps
(each point of the swept region at its own Z).

The swept region of a move a->b is evaluated in closed form, per cell of the move's
bounding window: a cell is covered by the tool disc for the parameter interval where the
disc's centre is within r of it, and since Z is linear along the move the lowest tip over
that interval is at one of its ends. That is exact for the disc (no sampling along the
move) and costs one vectorised pass over the window, which replaced a per-sample
np.unique that took ~150 s on a 3-feature job (2026-12-20 audit B4).
"""
from __future__ import annotations

import math

import numpy as np

CELL = 0.05      # mm
TOL = 1e-4       # mm: a cell this close to the tool tip is already cut


class Heightmap:
    def __init__(self, lo: tuple[float, float], hi: tuple[float, float], tool_d: float, top: float = 0.0):
        pad = tool_d
        self.lo = np.array(lo, float) - pad
        n = np.ceil((np.array(hi, float) + pad - self.lo) / CELL).astype(int) + 1
        self.h = np.full((int(n[1]), int(n[0])), top, np.float32)
        self.d = tool_d
        self.r = tool_d / 2
        self.top = top

    def move(self, a: tuple, b: tuple) -> tuple[float, float]:
        """Cut a->b (x, y, z). Returns (ae/D over the move, largest axial depth taken, mm)."""
        if a[2] >= self.top - TOL and b[2] >= self.top - TOL:
            return 0.0, 0.0
        r = self.r
        ny, nx = self.h.shape
        x0 = max(0, int(math.floor((min(a[0], b[0]) - r - self.lo[0]) / CELL)))
        x1 = min(nx - 1, int(math.ceil((max(a[0], b[0]) + r - self.lo[0]) / CELL)))
        y0 = max(0, int(math.floor((min(a[1], b[1]) - r - self.lo[1]) / CELL)))
        y1 = min(ny - 1, int(math.ceil((max(a[1], b[1]) + r - self.lo[1]) / CELL)))
        if x1 < x0 or y1 < y0:
            return 0.0, 0.0
        cx = self.lo[0] + CELL * np.arange(x0, x1 + 1)
        cy = self.lo[1] + CELL * np.arange(y0, y1 + 1)
        px = cx[None, :] - a[0]
        py = cy[:, None] - a[1]
        dx, dy = b[0] - a[0], b[1] - a[1]
        L2 = dx * dx + dy * dy
        L = math.sqrt(L2)
        if L < 1e-9:
            d2 = px * px + py * py
            cover = d2 <= r * r
            zmin = np.full(cover.shape, min(a[2], b[2]))
        else:
            tc = (px * dx + py * dy) / L2                     # projection parameter of each cell
            perp2 = np.maximum(px * px + py * py - tc * tc * L2, 0.0)
            hw = np.sqrt(np.maximum(r * r - perp2, 0.0)) / L  # half-width of the covering interval
            ta = np.clip(tc - hw, 0.0, 1.0)
            tb = np.clip(tc + hw, 0.0, 1.0)
            cover = (perp2 <= r * r) & (ta <= tb)
            za = a[2] + (b[2] - a[2]) * ta
            zb = a[2] + (b[2] - a[2]) * tb
            zmin = np.minimum(za, zb)
        win = self.h[y0:y1 + 1, x0:x1 + 1]
        cut = cover & (win > zmin + TOL)
        if not cut.any():
            return 0.0, 0.0
        ap = float((win[cut] - zmin[cut]).max())
        win[cut] = zmin[cut].astype(np.float32)
        if L < 1e-6:
            return 1.0, ap
        return min(1.0, float(cut.sum()) * CELL * CELL / (L * self.d)), ap
