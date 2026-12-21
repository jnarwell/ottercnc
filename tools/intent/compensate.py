"""Compensation: cancel what the model predicts the machine will do wrong.

1. Deflection: on a wall-forming move the mean side force pushes the tool away from the
   wall by delta = F * compliance(normal). We pre-offset that move toward the wall by
   min(delta, model.COMP_MAX_MM); the cap keeps the programmed path inside dfm's gouge
   band, and what is left (plus the model's own uncertainty) is the predicted residual.
2. Lost motion: done the way the job runner already does it (tools/lostmotion.py,
   Compensator: motor targets offset by 0 or -b per axis with a take-up at each reversal),
   at send time, from job.json {"comp": true, "comp_um": {...}}. We never bake it into the
   G-code as well (that would compensate twice). `lost_motion_preview` runs the same
   Compensator offline so the UI can show the motor path.
"""
from __future__ import annotations

import math
from typing import Iterable

from intent.model import COMP_MAX_MM

Move = tuple[float, float, float, float]


def deflection(moves: list[Move], offsets: Iterable[tuple[float, float] | None],
               cap: float = COMP_MAX_MM) -> list[Move]:
    """New move list: each move's END point shifted by its (dx, dy) toward the wall (None = no
    shift). offsets[i] belongs to moves[i] (the segment moves[i-1] -> moves[i]). A shift is
    limited to `cap` in length."""
    out = []
    for m, off in zip(moves, offsets):
        if off is None:
            out.append(m)
            continue
        dx, dy = off
        n = math.hypot(dx, dy)
        if n > cap:
            dx, dy = dx * cap / n, dy * cap / n
        out.append((round(m[0] + dx, 4), round(m[1] + dy, 4), m[2], m[3]))
    return out


def wall_offset(delta_mm: float, normal: tuple[float, float], cap: float = COMP_MAX_MM) -> tuple[float, float]:
    """Pre-offset vector for a predicted push-off of delta_mm away from a wall whose
    material lies along `normal` (unit, pointing into the material)."""
    d = min(max(delta_mm, 0.0), cap)
    return (normal[0] * d, normal[1] * d)


def lost_motion_amount(profile) -> dict[str, float]:
    """job.json comp_um for the runner, from the profile."""
    return {"X": round(float(profile.value("lost_motion_x_um")), 1),
            "Y": round(float(profile.value("lost_motion_y_um")), 1)}


def lost_motion_preview(moves: list[Move], profile) -> list[tuple[float, float, float]]:
    """Motor targets the runner would send for these (work-coordinate) moves, with the
    profile's lost motion: the existing lostmotion.Compensator, take-up points included."""
    import lostmotion
    comp = lostmotion.job_amount(lost_motion_amount(profile), "profile")
    lm = lostmotion.Compensator(comp)
    out = []
    prev = None
    for m in moves:
        p = (m[0], m[1], m[2])
        if prev is None:
            out.append(lm.motor(p))
        else:
            take, tgt = lm.move(prev, p)
            if take is not None:
                out.append(take)
            out.append(tgt)
        prev = p
    return out
