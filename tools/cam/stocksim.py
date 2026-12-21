"""Material-aware check of the no-plunge rule on the real moves.

A heightmap of the stock top (cell = res mm) is cut by sweeping the tool along every
move. For each descending move, the vertical part that actually removes material is

    engaged = min(dz, max over the footprint at the end of (material - tool surface))

(the lateral cutting a move does is not counted: only how far the tool bottom went down
into material that was there before the move). The rule holds when
engaged <= horizontal length * tan(3 deg) + TOL, i.e. every entry into material ramps at
3 deg or less; vertical moves are fine only in air (or within TOL of a floor).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

RAMP_DEG = 3.0
TOL = 0.005  # mm: one Z step on this machine (200 steps/mm) and G-code rounding


@dataclass(frozen=True)
class Entry:
    index: int  # move index (the move that ends at x, y, z)
    x: float
    y: float
    z: float
    engaged: float  # mm of vertical cut into material
    run: float  # horizontal length of the move

    @property
    def angle(self) -> float:
        return math.degrees(math.atan2(self.engaged, self.run))


class Heightmap:
    def __init__(self, stock, pad: float = 8.0, res: float = 0.1):
        self.res, self.x0, self.y0 = res, -pad, -pad
        nx = int(math.ceil((stock.x + 2 * pad) / res)) + 1
        ny = int(math.ceil((stock.y + 2 * pad) / res)) + 1
        self.cx = self.x0 + np.arange(nx) * res
        self.cy = self.y0 + np.arange(ny) * res
        X, Y = np.meshgrid(self.cx, self.cy, indexing="ij")
        inside = (X >= 0) & (X <= stock.x) & (Y >= 0) & (Y <= stock.y)
        self.h = np.where(inside, 0.0, -np.inf)  # top of material; -inf = no stock
        self.floor = -stock.z  # below this is spoilboard: not counted as entry

    def _cells(self, x, y, rad):
        """Flat indices and distances of cells within rad of (x, y)."""
        r = self.res
        i0, i1 = int(math.floor((x - rad - self.x0) / r)), int(math.ceil((x + rad - self.x0) / r))
        j0, j1 = int(math.floor((y - rad - self.y0) / r)), int(math.ceil((y + rad - self.y0) / r))
        i0, j0 = max(i0, 0), max(j0, 0)
        i1, j1 = min(i1, len(self.cx) - 1), min(j1, len(self.cy) - 1)
        if i1 < i0 or j1 < j0:
            return np.zeros(0, dtype=int), np.zeros(0)
        ii, jj = np.meshgrid(np.arange(i0, i1 + 1), np.arange(j0, j1 + 1), indexing="ij")
        d = np.hypot(self.cx[ii] - x, self.cy[jj] - y)
        m = d <= rad
        return (ii[m] * len(self.cy) + jj[m]), d[m]


def _surface(tool, z, d):
    """Height of the tool's lower surface at distance d from its axis."""
    if tool.kind == "vee":
        return z + d / tool.vee_k()
    return np.full_like(d, z)


def _radius(tool, z) -> float:
    """Footprint that can touch material at or below the top face (Z 0)."""
    if tool.kind == "vee":
        return min(tool.r, max(0.0, -z) * tool.vee_k())
    return tool.r


def check(moves, tool, stock, res: float = 0.1) -> tuple[list[Entry], Heightmap]:
    """moves: [(x, y, z, f), ...] or gcode.Seg list. Returns the entries that break the
    rule, and the final heightmap."""
    hm = Heightmap(stock, res=res)
    flat = hm.h.ravel()
    pts = [(m[0], m[1], m[2]) if isinstance(m, tuple) else (m.x, m.y, m.z) for m in moves]
    tan = math.tan(math.radians(RAMP_DEG))
    bad = []
    for n in range(1, len(pts)):
        (xa, ya, za), (xb, yb, zb) = pts[n - 1], pts[n]
        if za >= 0 and zb >= 0:
            continue
        run = math.hypot(xb - xa, yb - ya)
        dz = za - zb
        if dz > run * tan + TOL:  # steep: does it go down into material?
            idx, d = hm._cells(xb, yb, max(_radius(tool, zb), res))
            if len(idx):
                surf = np.maximum(_surface(tool, zb, d), hm.floor)  # spoilboard is not aluminium
                eng = float(np.max(np.minimum(dz, flat[idx] - surf), initial=0.0))
                if eng > run * tan + TOL:
                    bad.append(Entry(n, xb, yb, zb, eng, run))
        # sweep the move into the heightmap
        k = max(1, int(math.ceil(max(run, abs(dz)) / (res / 2))))
        for t in np.arange(1, k + 1) / k:
            x, y, z = xa + (xb - xa) * t, ya + (yb - ya) * t, za + (zb - za) * t
            if z >= 0:
                continue
            idx, d = hm._cells(x, y, _radius(tool, z))
            if len(idx):
                flat[idx] = np.minimum(flat[idx], _surface(tool, z, d))
    return bad, hm


def raw_max_descent_deg(moves) -> float:
    """Steepest descending move that ends below Z 0, ignoring whether it is in air."""
    worst = 0.0
    pts = [(m[0], m[1], m[2]) if isinstance(m, tuple) else (m.x, m.y, m.z) for m in moves]
    for (xa, ya, za), (xb, yb, zb) in zip(pts, pts[1:]):
        if zb < 0 and zb < za:
            worst = max(worst, math.degrees(math.atan2(za - zb, math.hypot(xb - xa, yb - ya))))
    return worst
