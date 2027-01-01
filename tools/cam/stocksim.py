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
EDGE_MM = 0.016  # a rim this thin is not a plunge. The planner shifts a wall pass up to 0.015 mm toward the wall
#                  (intent.model.COMP_MAX_MM, against push-off) and not the moves between passes, and moves are
#                  written to 0.0001 mm: a tool that comes back down its own slot can stand that far outside it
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


    SWEEP_CHUNK = 4.0  # mm of move per vectorised sweep (keeps the cell box small)

    def sweep_flat(self, a, b, rad: float) -> None:
        """Lower every cell to the lowest Z a flat tool of radius rad reaches over it while its
        axis moves straight from a to b (Z linear along the move): for each cell, the stretch of
        the move whose disc covers the cell, solved exactly, and Z at that stretch's low end.
        The same result as stamping the disc at every point of the move, without the loop."""
        (xa, ya, za), (xb, yb, zb) = a, b
        if za >= 0 and zb >= 0:
            return
        L = math.hypot(xb - xa, yb - ya)
        n = max(1, int(math.ceil(L / self.SWEEP_CHUNK)))
        for c in range(n):
            t0, t1 = c / n, (c + 1) / n
            self._sweep_piece((xa + (xb - xa) * t0, ya + (yb - ya) * t0, za + (zb - za) * t0),
                              (xa + (xb - xa) * t1, ya + (yb - ya) * t1, za + (zb - za) * t1), rad)

    def _sweep_piece(self, a, b, rad: float) -> None:
        (xa, ya, za), (xb, yb, zb) = a, b
        if za >= 0 and zb >= 0:
            return
        r = self.res
        i0 = max(int(math.floor((min(xa, xb) - rad - self.x0) / r)), 0)
        i1 = min(int(math.ceil((max(xa, xb) + rad - self.x0) / r)), len(self.cx) - 1)
        j0 = max(int(math.floor((min(ya, yb) - rad - self.y0) / r)), 0)
        j1 = min(int(math.ceil((max(ya, yb) + rad - self.y0) / r)), len(self.cy) - 1)
        if i1 < i0 or j1 < j0:
            return
        wx = (self.cx[i0:i1 + 1] - xa)[:, None]
        wy = (self.cy[j0:j1 + 1] - ya)[None, :]
        dx, dy = xb - xa, yb - ya
        L2 = dx * dx + dy * dy
        ww = wx * wx + wy * wy - rad * rad
        if L2 < 1e-18:  # a plunge or a pause: the disc at one point, Z down to the lower end
            cover = ww <= 0
            zlow = np.full(cover.shape, min(za, zb))
        else:
            wd = wx * dx + wy * dy
            disc = wd * wd - L2 * ww
            ok = disc >= 0
            sq = np.sqrt(np.where(ok, disc, 0.0))
            ta = np.clip((wd - sq) / L2, 0.0, 1.0)
            tb = np.clip((wd + sq) / L2, 0.0, 1.0)
            cover = ok & (ta <= tb) & ((wd - sq) / L2 <= 1.0) & ((wd + sq) / L2 >= 0.0)
            t = tb if zb < za else ta
            zlow = za + (zb - za) * t
        blk = self.h[i0:i1 + 1, j0:j1 + 1]
        np.minimum(blk, np.where(cover, zlow, np.inf), out=blk)

    def sweep_vee(self, a, b, rad: float, k: float) -> None:
        """The same for a V-bit (k: half-width per mm of depth): each cell drops to the lowest the cone passes over
        it on the way from a to b. Along the move the cone's height over a cell is convex, so the low point is solved
        exactly. Stamping the cone every 0.05 mm took minutes on a sign (test_stocksim_vee.py keeps it to compare)."""
        (xa, ya, za), (xb, yb, zb) = a, b
        L = math.hypot(xb - xa, yb - ya)
        n = max(1, int(math.ceil(L / self.SWEEP_CHUNK)))
        for c in range(n):
            t0, t1 = c / n, (c + 1) / n
            self._sweep_cone(xa + (xb - xa) * t0, ya + (yb - ya) * t0, za + (zb - za) * t0,
                             xa + (xb - xa) * t1, ya + (yb - ya) * t1, za + (zb - za) * t1, rad, k)

    def _sweep_cone(self, xa, ya, za, xb, yb, zb, rad, k) -> None:
        low = min(za, zb)
        if low >= 0:
            return
        reach, r = min(rad, -low * k), self.res   # further out the cone is above the stock top
        i0 = max(int(math.floor((min(xa, xb) - reach - self.x0) / r)), 0)
        i1 = min(int(math.ceil((max(xa, xb) + reach - self.x0) / r)), len(self.cx) - 1)
        j0 = max(int(math.floor((min(ya, yb) - reach - self.y0) / r)), 0)
        j1 = min(int(math.ceil((max(ya, yb) + reach - self.y0) / r)), len(self.cy) - 1)
        if i1 < i0 or j1 < j0:
            return
        wx, wy = (self.cx[i0:i1 + 1] - xa)[:, None], (self.cy[j0:j1 + 1] - ya)[None, :]
        L = math.hypot(xb - xa, yb - ya)
        if L < 1e-9:
            d2 = wx * wx + wy * wy
            z = np.where(d2 <= rad * rad, low + np.sqrt(d2) / k, np.inf)
        else:
            ux, uy, slope = (xb - xa) / L, (yb - ya) / L, (zb - za) / L
            along, off2 = wx * ux + wy * uy, (wx * uy - wy * ux) ** 2
            half2 = rad * rad - off2                    # the stretch of the move whose shank covers the cell
            half = np.sqrt(np.maximum(half2, 0.0))
            lo, hi = np.maximum(along - half, 0.0), np.minimum(along + half, L)
            q = slope * k
            if abs(q) < 1:
                u = along - q / math.sqrt(1 - q * q) * np.sqrt(off2)
            else:                                       # steeper than the cone: the low end of the stretch
                u = np.full(along.shape, L if slope < 0 else 0.0)
            u = np.minimum(np.maximum(u, lo), hi)
            z = np.where((half2 >= 0) & (lo <= hi), za + slope * u + np.sqrt((along - u) ** 2 + off2) / k, np.inf)
        blk = self.h[i0:i1 + 1, j0:j1 + 1]
        np.minimum(blk, z, out=blk)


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


def check(moves, tool, stock, res: float = 0.1, progress=None) -> tuple[list[Entry], Heightmap]:
    """moves: [(x, y, z, f), ...] or gcode.Seg list. Returns the entries that break the
    rule, and the final heightmap. progress(fraction) every few hundred moves."""
    hm = Heightmap(stock, res=res)
    flat = hm.h.ravel()
    pts = [(m[0], m[1], m[2]) if isinstance(m, tuple) else (m.x, m.y, m.z) for m in moves]
    tan = math.tan(math.radians(RAMP_DEG))
    bad = []
    every = max(1, len(pts) // 50)
    for n in range(1, len(pts)):
        if progress and n % every == 0:
            progress(n / len(pts))
        (xa, ya, za), (xb, yb, zb) = pts[n - 1], pts[n]
        if za >= 0 and zb >= 0:
            continue
        run = math.hypot(xb - xa, yb - ya)
        dz = za - zb
        if dz > run * tan + TOL:  # steep: does it go down into material?
            idx, d = hm._cells(xb, yb, max(_radius(tool, zb), res) - EDGE_MM)
            if len(idx):
                surf = np.maximum(_surface(tool, zb, d), hm.floor)  # spoilboard is not aluminium
                eng = float(np.max(np.minimum(dz, flat[idx] - surf), initial=0.0))
                if eng > run * tan + TOL:
                    bad.append(Entry(n, xb, yb, zb, eng, run))
        # sweep the move into the heightmap
        if tool.kind != "vee":
            hm.sweep_flat((xa, ya, za), (xb, yb, zb), tool.r)
            continue
        hm.sweep_vee((xa, ya, za), (xb, yb, zb), tool.r, tool.vee_k())
    return bad, hm


def raw_max_descent_deg(moves) -> float:
    """Steepest descending move that ends below Z 0, ignoring whether it is in air."""
    worst = 0.0
    pts = [(m[0], m[1], m[2]) if isinstance(m, tuple) else (m.x, m.y, m.z) for m in moves]
    for (xa, ya, za), (xb, yb, zb) in zip(pts, pts[1:]):
        if zb < 0 and zb < za:
            worst = max(worst, math.degrees(math.atan2(za - zb, math.hypot(xb - xa, yb - ya))))
    return worst
