"""Straight segments from job lines, with the per-axis limits a planner sees along each one.

Our own code. The per-axis scaling (a move's acceleration and rate are the tightest axis limit
divided by that axis's share of the move) is how every Cartesian controller we drive limits a
coordinated move: Grbl 1.1 (planner.c behaviour, as SimGrbl already models it) and LinuxCNC's
canon layer (docs: "the per-segment maxaccel from canon already respects every joint limit for
that direction", issue #4220).
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

AXES = "XYZ"
WORD = re.compile(r"([XYZF])(-?\d+(?:\.\d*)?)")

Point = tuple[float, float, float]


@dataclass(frozen=True)
class AxisLimit:
    max_rate_mm_min: float
    accel_mm_s2: float
    steps_per_mm: float = 0.0  # 0 = no step grid


@dataclass(frozen=True)
class Segment:
    start: Point
    end: Point
    feed_mm_min: float

    @property
    def vec(self) -> Point:
        return tuple(b - a for a, b in zip(self.start, self.end))

    @property
    def length(self) -> float:
        return math.sqrt(sum(d * d for d in self.vec))

    def unit(self) -> Point:
        L = self.length
        return tuple(d / L for d in self.vec) if L > 0 else (0.0, 0.0, 0.0)


def limits_from_params(params) -> dict[str, AxisLimit]:
    """machine_model.MachineParams -> {axis: AxisLimit}."""
    return {a.name: AxisLimit(a.max_rate_mm_min, a.accel_mm_s2, a.steps_per_mm) for a in params.axes}


def along(seg: Segment, lim: dict[str, AxisLimit]) -> tuple[float, float]:
    """(accel mm/s^2, max speed mm/s) along the segment from per-axis limits."""
    L = seg.length
    acc, rate = math.inf, math.inf
    for a, d in zip(AXES, seg.vec):
        if abs(d) > 1e-12:
            al = lim[a]
            acc = min(acc, al.accel_mm_s2 * L / abs(d))
            rate = min(rate, al.max_rate_mm_min / 60.0 * L / abs(d))
    return acc, rate


def parse_lines(lines: list[str], start: Point | None = None) -> list[Segment]:
    """Absolute `G53 G21 G1 X.. Y.. Z.. F..` lines (the job runner's format; missing words keep
    their previous value) -> segments. Zero-length lines are dropped."""
    pos = list(start) if start is not None else None
    feed = 0.0
    out: list[Segment] = []
    for line in lines:
        words = dict(WORD.findall(line.upper()))
        if "F" in words:
            feed = float(words["F"])
        nxt = list(pos) if pos is not None else [0.0, 0.0, 0.0]
        for i, a in enumerate(AXES):
            if a in words:
                nxt[i] = float(words[a])
        if pos is not None:
            seg = Segment(tuple(pos), tuple(nxt), feed)
            if seg.length > 1e-9:
                out.append(seg)
        pos = nxt
    return out


def turn_angle(u: Point, w: Point) -> float:
    """Angle the path turns through between unit directions u then w (0 = straight on,
    pi = full reversal)."""
    c = max(-1.0, min(1.0, sum(p * q for p, q in zip(u, w))))
    return math.acos(c)
