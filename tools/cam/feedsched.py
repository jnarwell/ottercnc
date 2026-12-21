"""Offline feed scheduling: raise the feed where the tool is cutting less than the program's
heaviest cut, never past that load.

The program is simulated on a 2D grid per Z level (what the tool has already removed at that
depth). For each flat move inside the stock, the radial engagement ae (width of new material
swept, as a fraction x of the tool diameter) gives two loads relative to a full slot at the
written feed:
- material removal  ~ f * x
- peak chip thickness ~ f * g(x), g(x) = 2*sqrt(x(1-x)) for x < 0.5, else 1
The scheduled feed is the written one scaled until the larger of the two reaches the
program's own maximum, capped at MAX_SCALE and MAX_FEED. Moves above the stock and moves in
already-cleared material only take the caps. Ramps, helixes and plunges (Z changes) keep the
written feed. Long moves are split so a light stretch is not held back by a heavy one.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

CELL = 0.05        # mm
MAX_FEED = 1000.0  # mm/min (governor ceiling; well under the 2500 XY limit)
MAX_SCALE = 2.0    # never more than twice the written feed
SPLIT_MM = 1.0
SAMPLE_MM = 0.1


@dataclass(frozen=True)
class Move:
    x: float
    y: float
    z: float
    f: float


def chip_factor(x: float) -> float:
    x = min(max(x, 0.0), 1.0)
    return 2.0 * math.sqrt(x * (1.0 - x)) if x < 0.5 else 1.0


def _split(a: Move, b: Move) -> list[Move]:
    n = max(1, math.ceil(math.dist((a.x, a.y), (b.x, b.y)) / SPLIT_MM)) if a.z == b.z else 1
    return [Move(a.x + (b.x - a.x) * i / n, a.y + (b.y - a.y) * i / n, b.z, b.f) for i in range(1, n + 1)]


class Grid:
    def __init__(self, lo, hi, tool_d: float):
        self.lo = np.array(lo, float) - tool_d
        n = np.ceil((np.array(hi, float) + tool_d - self.lo) / CELL).astype(int) + 1
        self.shape = (int(n[1]), int(n[0]))
        self.levels: dict[float, np.ndarray] = {}
        r = tool_d / 2 / CELL
        k = int(math.ceil(r))
        yy, xx = np.mgrid[-k:k + 1, -k:k + 1]
        m = xx * xx + yy * yy <= r * r
        self.off = (yy[m], xx[m])
        self.d = tool_d

    def sweep(self, z: float, a, b) -> float:
        """Remove the tool's path a->b at level z; return the new area swept / (length * D)."""
        cut = self.levels.setdefault(round(z, 4), np.zeros(self.shape, bool))
        length = math.dist(a, b)
        n = max(1, math.ceil(length / SAMPLE_MM))
        new = 0
        for i in range(n + 1):
            p = (np.array(a) + (np.array(b) - np.array(a)) * i / n - self.lo) / CELL
            iy = np.clip(self.off[0] + int(round(p[1])), 0, self.shape[0] - 1)
            ix = np.clip(self.off[1] + int(round(p[0])), 0, self.shape[1] - 1)
            fresh = ~cut[iy, ix]
            new += int(fresh.sum())
            cut[iy[fresh], ix[fresh]] = True
        if length < 1e-9:
            return 0.0
        return min(1.0, new * CELL * CELL / (length * self.d))


def schedule(moves: list[Move], tool_d: float, top_z: float = 0.0) -> tuple[list[Move], dict]:
    """Return the scheduled moves and a summary (written vs scheduled time, loads)."""
    xs = [m.x for m in moves]
    ys = [m.y for m in moves]
    grid = Grid((min(xs), min(ys)), (max(xs), max(ys)), tool_d)
    pieces: list[tuple[Move, Move, float | None]] = []  # (from, to, engagement or None = keep feed)
    prev = moves[0]
    for m in moves[1:]:
        if m.z < top_z - 1e-9 and abs(m.z - prev.z) < 1e-9:
            a = prev
            for s in _split(prev, m):
                x = grid.sweep(s.z, (a.x, a.y), (s.x, s.y))
                pieces.append((a, s, x))
                a = s
        else:
            if m.z < top_z - 1e-9:  # ramp / helix / plunge: clear its footprint at the end depth
                grid.sweep(m.z, (prev.x, prev.y), (m.x, m.y))
            pieces.append((prev, m, None if m.z < top_z - 1e-9 or prev.z < top_z - 1e-9 else 0.0))
        prev = m
    cut = [(p[1].f, p[2]) for p in pieces if p[2] is not None and p[2] > 0]
    max_mrr = max((f * x for f, x in cut), default=1.0)
    max_chip = max((f * chip_factor(x) for f, x in cut), default=1.0)
    out = [moves[0]]
    t_w = t_s = 0.0
    for a, b, x in pieces:
        d = math.dist((a.x, a.y, a.z), (b.x, b.y, b.z))
        f = b.f
        if x is not None:
            lim = [f * MAX_SCALE, MAX_FEED]
            if x > 1e-6:
                lim += [max_mrr / x, max_chip / chip_factor(x)]
            f = max(b.f, min(lim)) if b.f < MAX_FEED else b.f
        out.append(Move(b.x, b.y, b.z, round(f)))
        t_w += d / b.f * 60.0
        t_s += d / f * 60.0
    return out, {"written_s": round(t_w, 1), "scheduled_s": round(t_s, 1),
                 "saving_pct": round(100 * (1 - t_s / t_w), 1) if t_w else 0.0,
                 "max_mrr_rel": round(max_mrr, 1), "max_chip_rel": round(max_chip, 1),
                 "moves_in": len(moves), "moves_out": len(out)}
