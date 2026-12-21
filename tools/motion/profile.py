"""Velocity profile over a chain of path pieces: look-ahead with a finite window, then time.

Our own implementation of the textbook two-pass constant-acceleration look-ahead (Altintas,
*Manufacturing Automation* 2nd ed. ch. 6; the same scheme is described for Grbl's planner by
its author and for LinuxCNC's TP in its docs, "ARC_BLEND_OPTIMIZATION_DEPTH"). A piece has a
length, a top speed, an acceleration, and a cap on the speed at which it may be entered (the
corner/junction speed). The path starts and ends at rest.

`window` models a planner that only sees a fixed number of pieces ahead (Grbl's 15-block
buffer; LinuxCNC's optimization depth): whatever piece is last in view must be able to stop,
so the exit speed of piece i is capped by what can be braked within pieces i+1 .. i+window-1.
"""
from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class Piece:
    length: float  # mm
    vmax: float  # mm/s
    accel: float  # mm/s^2
    entry_cap: float = math.inf  # mm/s, the speed allowed at the start of this piece


def window_caps(pieces: list[Piece], window: int | None) -> list[float]:
    """Exit-speed cap per piece from a planner that sees `window` pieces (None = all)."""
    n = len(pieces)
    if window is None or window >= n:
        return [math.inf] * n
    caps = []
    for i in range(n):
        last = min(n - 1, i + window - 1)
        v = 0.0  # the last piece in view must end at rest
        for k in range(last, i, -1):
            p = pieces[k]
            v = min(math.sqrt(v * v + 2 * p.accel * p.length), p.vmax, p.entry_cap)
        caps.append(v if last > i else 0.0)
    return caps


def plan(pieces: list[Piece], window: int | None = None) -> list[tuple[float, float]]:
    """(entry, exit) speed per piece, both passes applied."""
    n = len(pieces)
    if n == 0:
        return []
    wcap = window_caps(pieces, window)
    # backward: exit of i <= entry allowed for i+1, braking-limited
    exit_ = [0.0] * n
    entry = [0.0] * n
    nxt_entry = 0.0
    for i in range(n - 1, -1, -1):
        p = pieces[i]
        exit_[i] = min(nxt_entry, wcap[i], p.vmax)
        entry[i] = min(p.entry_cap, p.vmax, math.sqrt(exit_[i] ** 2 + 2 * p.accel * p.length))
        nxt_entry = entry[i]
    # forward: entry of i <= exit of i-1, accel-limited
    prev_exit = 0.0
    out = []
    for i in range(n):
        p = pieces[i]
        v0 = min(entry[i], prev_exit)
        v1 = min(exit_[i], math.sqrt(v0 * v0 + 2 * p.accel * p.length))
        out.append((v0, v1))
        prev_exit = v1
    return out


def piece_time(length: float, v0: float, v1: float, vmax: float, accel: float) -> float:
    """Seconds for a constant-accel trapezoid from v0 to v1 over `length`."""
    if length <= 0:
        return 0.0
    vp = min(vmax, math.sqrt(max(0.0, (2 * accel * length + v0 * v0 + v1 * v1) / 2)))
    vp = max(vp, v0, v1)
    if vp <= 0:
        return math.inf
    d_ramp = (2 * vp * vp - v0 * v0 - v1 * v1) / (2 * accel)
    cruise = max(0.0, length - d_ramp)
    return (vp - v0) / accel + (vp - v1) / accel + cruise / vp


def total_time(pieces: list[Piece], window: int | None = None) -> float:
    speeds = plan(pieces, window)
    return sum(piece_time(p.length, v0, v1, p.vmax, p.accel) for p, (v0, v1) in zip(pieces, speeds))


def rest_to_rest_time(pieces: list[Piece]) -> float:
    """Every piece from rest to rest (what SimGrbl does today: no junction speed)."""
    return sum(piece_time(p.length, 0.0, 0.0, p.vmax, p.accel) for p in pieces)


def scurve_rest_to_rest(length: float, vmax: float, accel: float, jerk: float) -> float:
    """Seconds for a jerk-limited (7-phase S-curve) move from rest to rest. Our own closed
    form from the standard constant-jerk phases (Biagiotti & Melchiorri, *Trajectory Planning
    for Automatic Machines and Robots*, sec. 3.4); the cruise speed is lowered by bisection
    when the move is too short to reach vmax."""
    if length <= 0:
        return 0.0

    def ramp(v: float) -> tuple[float, float]:  # (time, distance) to reach v from 0
        if v * jerk >= accel * accel:
            t = v / accel + accel / jerk
        else:
            t = 2 * math.sqrt(v / jerk)
        return t, v * t / 2

    t, d = ramp(vmax)
    if 2 * d <= length:
        return 2 * t + (length - 2 * d) / vmax
    lo, hi = 0.0, vmax
    for _ in range(60):
        mid = (lo + hi) / 2
        if 2 * ramp(mid)[1] <= length:
            lo = mid
        else:
            hi = mid
    return 2 * ramp(lo)[0]
