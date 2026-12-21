"""Job time from a Grbl-style planner: per-axis rate and acceleration limits, junction speed
from the junction deviation ($11), trapezoids, a finite look-ahead, and feed override.

Why: gSender #715 ("remaining time completely wrong"), #611 (wrong when the feed is reduced),
#648 (estimate never refreshes), MI-1942 / 751 (estimation rework), CNCjs #116 (large files);
bCNC e958f07 (progress estimated while compiling). Length / feed ignores acceleration, which on
a router dominates short moves: a v-carve of 0.05 mm pieces never reaches its feed.

The junction speed formula is the published junction-deviation model (a circle of radius R
tangent to both moves, deviating `delta` from the corner): v^2 = a * R with
R = delta * sin(theta/2) / (1 - sin(theta/2)), theta the angle between the two directions'
reversal. The look-ahead limit models Grbl's 15-block planner: a block can only be left at a
speed from which the machine can still stop within the blocks queued behind it.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from machine_model import MachineParams, shapeoko4xl

PLANNER_BLOCKS = 15
MIN_JUNCTION_MM_S = 0.0


@dataclass(frozen=True)
class Block:
    length: float  # mm
    v_max: float  # mm/s: feed capped by every axis' max rate
    accel: float  # mm/s^2 along the move
    unit: tuple[float, float, float]
    stop_after: bool = False  # a pause/dwell after it: the machine comes to rest


def blocks_from_points(points: list[tuple[float, float, float]], feeds: list[float],
                       params: MachineParams | None = None, feed_ovr_pct: float = 100.0,
                       stops: set[int] = frozenset()) -> list[Block]:
    """Moves points[i] -> points[i+1] at feeds[i] mm/min. stops: indexes of moves after which the
    machine halts (M0, dwell)."""
    p = params or shapeoko4xl()
    out = []
    for i, (a, b) in enumerate(zip(points, points[1:])):
        d = [b[k] - a[k] for k in range(3)]
        L = math.sqrt(sum(v * v for v in d))
        if L < 1e-9:
            continue
        u = tuple(v / L for v in d)
        acc, rate = math.inf, math.inf
        for ax, c in zip("XYZ", u):
            if abs(c) > 1e-12:
                prm = p.axis(ax)
                acc = min(acc, prm.accel_mm_s2 / abs(c))
                rate = min(rate, prm.max_rate_mm_min / abs(c))
        f = min(feeds[i] * feed_ovr_pct / 100.0, rate)
        out.append(Block(L, f / 60.0, acc, u, i in stops))
    return out


def junction_speed(prev: Block, nxt: Block, delta_mm: float) -> float:
    cos_t = -sum(a * b for a, b in zip(prev.unit, nxt.unit))  # 1 = straight on, -1 = reversal
    if cos_t > 0.999999:  # reversal
        return MIN_JUNCTION_MM_S
    if cos_t < -0.999999:  # straight on
        return min(prev.v_max, nxt.v_max)
    s = math.sqrt(0.5 * (1.0 - cos_t))  # sin(theta/2)
    a = min(prev.accel, nxt.accel)
    v = math.sqrt(max(0.0, a * delta_mm * s / (1.0 - s)))
    return min(v, prev.v_max, nxt.v_max)


def _trap_time(L: float, v0: float, v1: float, vmax: float, a: float) -> float:
    """Shortest time over L from v0 to v1, never above vmax, |accel| <= a (v0, v1 reachable)."""
    vpeak = math.sqrt(max(0.0, (2 * a * L + v0 * v0 + v1 * v1) / 2.0))
    if vpeak <= vmax:
        return max(0.0, (vpeak - v0) / a + (vpeak - v1) / a)
    d_acc = (vmax * vmax - v0 * v0) / (2 * a)
    d_dec = (vmax * vmax - v1 * v1) / (2 * a)
    return (vmax - v0) / a + (vmax - v1) / a + max(0.0, L - d_acc - d_dec) / vmax


def plan_times(blocks: list[Block], delta_mm: float = 0.02, lookahead: int = PLANNER_BLOCKS) -> list[float]:
    """Seconds for each block, with entry/exit speeds from a backward then forward pass."""
    n = len(blocks)
    if n == 0:
        return []
    jmax = [0.0] * (n + 1)  # speed at the junction before block i; jmax[n] = end of job = 0
    for i in range(1, n):
        jmax[i] = 0.0 if blocks[i - 1].stop_after else junction_speed(blocks[i - 1], blocks[i], delta_mm)
    # finite look-ahead: when block i is executing, at most `lookahead` blocks are queued behind
    # it, and the last of them must end at rest
    if lookahead:
        suffix = [0.0] * (n + 1)
        for i in range(n - 1, -1, -1):
            suffix[i] = suffix[i + 1] + blocks[i].length
        for i in range(1, n):
            ahead = suffix[i] - suffix[min(n, i + lookahead)]
            jmax[i] = min(jmax[i], math.sqrt(2 * blocks[i].accel * ahead))
    v = list(jmax)
    for i in range(n - 1, -1, -1):  # backward: able to slow down to the next junction
        v[i] = min(v[i], math.sqrt(v[i + 1] ** 2 + 2 * blocks[i].accel * blocks[i].length))
    for i in range(n):  # forward: able to speed up from the previous junction
        v[i + 1] = min(v[i + 1], math.sqrt(v[i] ** 2 + 2 * blocks[i].accel * blocks[i].length))
    return [_trap_time(b.length, v[i], v[i + 1], b.v_max, b.accel) for i, b in enumerate(blocks)]


def estimate(points, feeds, params: MachineParams | None = None, feed_ovr_pct: float = 100.0,
             stops: set[int] = frozenset(), lookahead: int = PLANNER_BLOCKS) -> float:
    p = params or shapeoko4xl()
    blocks = blocks_from_points(points, feeds, p, feed_ovr_pct, stops)
    return sum(plan_times(blocks, p.junction_deviation_mm, lookahead))


def naive(points, feeds) -> float:
    """length / feed: what jobrun.Step.est_s sums (plus its corner allowance)."""
    return sum(math.dist(a, b) / f * 60.0 for a, b, f in zip(points, points[1:], feeds))


def remaining(times: list[float], executed: int, fraction: float = 0.0) -> float:
    """Seconds left when block `executed` (1-based, from resume.locate) is `fraction` done.
    Counting from the line EXECUTING, not the line last sent (gSender #715, 97151383b)."""
    if executed <= 0:
        return sum(times)
    k = min(executed, len(times))
    return times[k - 1] * (1.0 - fraction) + sum(times[k:])
