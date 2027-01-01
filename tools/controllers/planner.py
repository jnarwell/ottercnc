"""A Grbl-family motion planner model: look-ahead over a bounded block buffer, junction
deviation cornering, per-axis rate/accel limits, whole-step targets, optional backlash
compensation (grblHAL) and arc segment counts.

Own implementation of the published technique (Grbl's README/wiki "junction deviation" and
the classic forward/backward-pass planner), not a port of anyone's planner.c. Why it exists:
SimGrbl plans every block rest-to-rest, which is right for one move and wrong for a job:
Grbl flows through collinear and gently-turning segments. Validated against a real
Shapeoko job in tools/test_controllers.py (test_planner_predicts_real_job_time).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

Point = tuple[float, ...]
MIN_JUNCTION_MM_S = 0.0  # Grbl 1.1 MINIMUM_JUNCTION_SPEED default


@dataclass(frozen=True)
class AxisLimits:
    steps_per_mm: float
    max_rate_mm_min: float
    accel_mm_s2: float


@dataclass(frozen=True)
class Move:
    target: Point  # machine coordinates, mm
    feed_mm_min: float
    rapid: bool = False
    comp: bool = False  # inserted backlash take-up: moves motors, not MPos


@dataclass(frozen=True)
class Profile:
    start: Point
    end: Point
    length: float
    v_entry: float  # mm/s
    v_cruise: float
    v_exit: float
    accel: float
    t_acc: float
    t_cruise: float
    t_dec: float
    comp: bool = False

    @property
    def duration(self) -> float:
        return self.t_acc + self.t_cruise + self.t_dec

    def dist_at(self, t: float) -> float:
        """Distance along the block t seconds after it starts (clamped to the block)."""
        t = min(max(0.0, t), self.duration)
        a, v0, vc = self.accel, self.v_entry, self.v_cruise
        if t <= self.t_acc:
            return v0 * t + 0.5 * a * t * t
        d = v0 * self.t_acc + 0.5 * a * self.t_acc ** 2
        t -= self.t_acc
        if t <= self.t_cruise:
            return d + vc * t
        d += vc * self.t_cruise
        t -= self.t_cruise
        return min(self.length, d + vc * t - 0.5 * a * t * t)


def quantize(p: Point, axes: Sequence[AxisLimits]) -> Point:
    """Targets go to the step grid (Grbl: lround(target * steps_per_mm))."""
    return tuple(round(v * a.steps_per_mm) / a.steps_per_mm for v, a in zip(p, axes))


def _limits(delta: Sequence[float], axes: Sequence[AxisLimits]) -> tuple[float, float]:
    """(accel mm/s^2, max rate mm/s) along a direction: each axis caps its share."""
    L = math.sqrt(sum(d * d for d in delta))
    acc = rate = math.inf
    for d, ax in zip(delta, axes):
        if abs(d) > 1e-12:
            acc = min(acc, ax.accel_mm_s2 * L / abs(d))
            rate = min(rate, ax.max_rate_mm_min / 60.0 * L / abs(d))
    return acc, rate


def junction_speed(u0: Sequence[float], u1: Sequence[float], accel: float, deviation_mm: float) -> float:
    """Max speed (mm/s) through the corner between unit vectors u0 -> u1: the speed at which
    a circle tangent to both segments, deviating `deviation_mm` from the corner, would see
    `accel` centripetal acceleration."""
    cos_t = -sum(a * b for a, b in zip(u0, u1))  # angle between -u0 and u1
    if cos_t > 0.999999:  # full reversal
        return MIN_JUNCTION_MM_S
    if cos_t < -0.999999:  # straight on
        return math.inf
    sin_half = math.sqrt(0.5 * (1.0 - cos_t))
    return math.sqrt(max(MIN_JUNCTION_MM_S ** 2, accel * deviation_mm * sin_half / (1.0 - sin_half)))


@dataclass(frozen=True)
class _Blk:
    start: Point
    end: Point
    length: float
    unit: tuple[float, ...]
    v_nom: float
    accel: float
    v_junction: float  # max entry speed from the corner
    comp: bool


def _blocks(start: Point, moves: Sequence[Move], axes: Sequence[AxisLimits],
            deviation_mm: float) -> list[_Blk]:
    out: list[_Blk] = []
    pos = quantize(start, axes)
    prev_unit: tuple[float, ...] | None = None
    prev_acc = 0.0
    for m in moves:
        end = quantize(m.target, axes)
        delta = [b - a for a, b in zip(pos, end)]
        L = math.sqrt(sum(d * d for d in delta))
        if L < 1e-9:  # zero-length block: Grbl drops it
            continue
        acc, rate = _limits(delta, axes)
        v_nom = rate if m.rapid else min(m.feed_mm_min / 60.0, rate)
        unit = tuple(d / L for d in delta)
        vj = 0.0 if prev_unit is None else junction_speed(prev_unit, unit, min(acc, prev_acc), deviation_mm)
        out.append(_Blk(pos, end, L, unit, v_nom, acc, vj, m.comp))
        pos, prev_unit, prev_acc = end, unit, acc
    return out


def _speeds(blks: Sequence[_Blk], exit_last: float = 0.0, v_start: float = 0.0) -> list[tuple[float, float]]:
    """(entry, exit) speeds per block: backward pass from the stop at the end, then forward
    pass from v_start (rest, unless the first block continues a motion already running)."""
    n = len(blks)
    entry = [0.0] * n
    nxt = exit_last
    for i in range(n - 1, -1, -1):
        b = blks[i]
        cap = min(b.v_nom, blks[i - 1].v_nom, b.v_junction) if i else min(b.v_nom, v_start)
        entry[i] = min(cap, math.sqrt(nxt * nxt + 2 * b.accel * b.length))
        nxt = entry[i]
    out = []
    v = v_start
    for i, b in enumerate(blks):
        v_in = min(entry[i], v)
        v_out_cap = entry[i + 1] if i + 1 < n else exit_last
        v_out = min(v_out_cap, math.sqrt(v_in * v_in + 2 * b.accel * b.length))
        out.append((v_in, v_out))
        v = v_out
    return out


def _first_speeds(blks: Sequence[_Blk], i: int, end: int, v_start: float) -> tuple[float, float]:
    """_speeds(blks[i:end], v_start=v_start)[0], without working out the rest of the window: block i must
    leave slowly enough to meet each later block's cap, so stop looking once the distance already seen
    is enough to brake for anything (a 120,000 line program took 18 s to estimate; test_planner compares)."""
    out2, room, prev = None, 0.0, blks[i].v_nom   # out2: the exit speed squared
    for k in range(i + 1, end):
        b = blks[k]
        cap = min(b.v_nom, prev, b.v_junction)
        lim = cap * cap + room
        if out2 is None or lim < out2:
            out2 = lim
        room += 2 * b.accel * b.length
        prev = b.v_nom
        if room >= out2:
            break
    else:
        out2 = room if out2 is None else min(out2, room)   # the window ends at a stop
    b = blks[i]
    reach = 2 * b.accel * b.length
    v_in = min(b.v_nom, v_start, math.sqrt(out2 + reach))
    return v_in, min(math.sqrt(out2), math.sqrt(v_in * v_in + reach))


def _profile(b: _Blk, v0: float, v1: float) -> Profile:
    a, L = b.accel, b.length
    vc = b.v_nom
    d_acc = max(0.0, (vc * vc - v0 * v0) / (2 * a))
    d_dec = max(0.0, (vc * vc - v1 * v1) / (2 * a))
    if d_acc + d_dec > L:  # never reaches cruise: peak where the two ramps meet
        vc = math.sqrt(max(v0 * v0, v1 * v1, (2 * a * L + v0 * v0 + v1 * v1) / 2))
        d_acc = max(0.0, (vc * vc - v0 * v0) / (2 * a))
        d_dec = max(0.0, L - d_acc)
    t_acc = (vc - v0) / a
    t_dec = (vc - v1) / a
    t_cruise = max(0.0, (L - d_acc - d_dec) / vc) if vc > 0 else 0.0
    return Profile(b.start, b.end, L, v0, vc, v1, a, t_acc, t_cruise, t_dec, b.comp)


def plan(start: Point, moves: Sequence[Move], axes: Sequence[AxisLimits], deviation_mm: float,
         lookahead: int | None = None, v_start: float = 0.0) -> list[Profile]:
    """Speed profile of every block. lookahead: the controller's planner depth (blocks it can
    see ahead; Grbl 1.1 on a 328p 15, with line numbers 14). Each block's exit speed must
    let the machine stop within the blocks then known, as on the controller when the host
    keeps the planner full. None = unlimited (the ideal)."""
    blks = _blocks(start, moves, axes, deviation_mm)
    if not blks:
        return []
    if lookahead is None or lookahead >= len(blks):
        sp = _speeds(blks, v_start=v_start)
        return [_profile(b, *s) for b, s in zip(blks, sp)]
    out: list[Profile] = []
    v_prev = v_start
    for i, b in enumerate(blks):
        v_in = min(v_prev, b.v_junction, b.v_nom) if i else min(v_start, b.v_nom)
        sp = _first_speeds(blks, i, min(i + lookahead, len(blks)), v_in)
        out.append(_profile(b, *sp))
        v_prev = sp[1]
    return out


def total_time(profiles: Sequence[Profile]) -> float:
    return sum(p.duration for p in profiles)


def rest_to_rest_time(start: Point, moves: Sequence[Move], axes: Sequence[AxisLimits]) -> float:
    """What a planner without look-ahead (SimGrbl today) predicts: every block stops."""
    return total_time(plan(start, moves, axes, 0.0, lookahead=1))


# ---------------------------------------------------------------- backlash (grblHAL $160-$165)
def with_backlash(start: Point, moves: Sequence[Move], backlash_mm: Sequence[float],
                  feed_mm_min: float | None = None) -> list[Move]:
    """grblHAL-style backlash compensation: when an axis reverses, a take-up block moves that
    axis by its backlash in the new direction before the real move. Take-up blocks are
    marked comp=True (they move the motors; the reported MPos does not include them).
    Initial direction is taken as positive, as after homing toward +."""
    dirs = [1] * len(start)
    motor = list(start)
    comp_off = [0.0] * len(start)
    out: list[Move] = []
    pos = list(start)
    for m in moves:
        take = [0.0] * len(start)
        for i, (a, b) in enumerate(zip(pos, m.target)):
            d = b - a
            if abs(d) > 1e-9 and backlash_mm[i] > 0:
                s = 1 if d > 0 else -1
                if s != dirs[i]:
                    take[i] = s * backlash_mm[i]
                    dirs[i] = s
        if any(take):
            comp_off = [c + t for c, t in zip(comp_off, take)]
            motor = [p + c for p, c in zip(pos, comp_off)]
            out.append(Move(tuple(motor), feed_mm_min or m.feed_mm_min, m.rapid, comp=True))
        out.append(Move(tuple(t + c for t, c in zip(m.target, comp_off)), m.feed_mm_min, m.rapid))
        pos = list(m.target)
    return out


# ---------------------------------------------------------------- arcs
def arc_segments(radius_mm: float, angle_rad: float, tolerance_mm: float = 0.002) -> int:
    """Chords Grbl cuts an arc into so no chord strays more than `tolerance_mm` ($12) from
    the arc: chord angle = 2 acos(1 - tol / r). Small radii at the default 0.002 mm give
    hundreds of tiny blocks; tiny blocks are what made FluidNC's feed hold a hard stop
    (bdring/FluidNC#1410) and starve a slow link (bdring/FluidNC#930)."""
    if radius_mm <= 0 or tolerance_mm <= 0:
        raise ValueError("radius and tolerance must be positive")
    if tolerance_mm >= radius_mm:
        return 1
    step = 2.0 * math.acos(1.0 - tolerance_mm / radius_mm)
    return max(1, math.floor(abs(angle_rad) / step))


def hold_distance(v_mm_s: float, accel_mm_s2: float) -> float:
    """Distance a feed hold needs to stop from speed v: v^2 / 2a."""
    return v_mm_s * v_mm_s / (2.0 * accel_mm_s2)
