"""Calibration arithmetic behind gSender's XY-squaring and movement-tuning wizards, reimplemented
from what the wizards ask the user to do (Squaring: mark three points of an L, measure the three
distances; Movement tuning: command a long move, measure it). The formulas are textbook (law of
cosines; proportional scale); the protocol is in docs/prior-art/sender-failures.md ("Learn").
"""
from __future__ import annotations

import math


def corner_angle_deg(a: float, b: float, c: float) -> float:
    """Angle between sides a and b of a triangle whose third side is c (law of cosines).
    For squaring: a = the X leg, b = the Y leg, c = the diagonal, all measured on the marks."""
    if min(a, b, c) <= 0 or a + b <= c or a + c <= b or b + c <= a:
        raise ValueError("not a triangle: check the three measurements")
    return math.degrees(math.acos((a * a + b * b - c * c) / (2 * a * b)))


def squareness(a: float, b: float, c: float) -> dict:
    """Out-of-square in degrees and as the diagonal difference, plus the shift of the Y leg's far
    end over its length (what a squaring adjustment has to move)."""
    ang = corner_angle_deg(a, b, c)
    err = ang - 90.0
    ideal_c = math.hypot(a, b)
    return {"angle_deg": ang, "error_deg": err, "diagonal_error_mm": c - ideal_c,
            "shift_mm_over_y_leg": b * math.tan(math.radians(err))}


def scale_steps(steps_per_mm: float, commanded_mm: float, measured_mm: float) -> dict:
    """New steps/mm so the machine moves what it is told: steps scale with commanded/measured."""
    if steps_per_mm <= 0 or commanded_mm <= 0 or measured_mm <= 0:
        raise ValueError("steps/mm and distances must be > 0")
    ratio = commanded_mm / measured_mm
    if not 0.9 <= ratio <= 1.1:
        raise ValueError(f"measured {measured_mm:g} mm for {commanded_mm:g} commanded: over 10 % off, "
                         "re-measure before changing steps/mm")
    return {"new_steps_per_mm": steps_per_mm * ratio, "error_pct": (measured_mm / commanded_mm - 1) * 100}
