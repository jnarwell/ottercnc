"""Corner speeds: how fast a path may pass a corner between two straight segments.

All formulas are derived here from geometry (our derivations, not copied code):

* Tangent-arc corner. A circle tangent to both segments, whose closest point lies `dev` from
  the corner, has radius R = dev * cos(phi/2) / (1 - cos(phi/2)) for a turn of phi (the
  interior angle is pi - phi). Passing at v with normal acceleration a_n needs v^2 = a_n R.
  - Grbl 1.1 uses this as its "junction deviation" speed (the path still goes through the
    corner; the circle only sets the speed): Sonny Jeon's published description of Grbl's
    planner, setting $11.
  - LinuxCNC's arc blender (ARC_BLEND_ENABLE=1, Ellenberg 2014-2015, tp/blendmath) really
    inserts that arc, with `dev` = the G64 P tolerance, trimmed so it fits on both segments.
* Parabolic blend (LinuxCNC ARC_BLEND_ENABLE=0, and its fallback). The outgoing segment
  starts accelerating (at a/2) while the incoming one decelerates (at a/2). At blend speed v
  the path passes the corner at distance v^2 sin(phi/2) / (2 a) (midpoint of the overlap), so
  the G64 P tolerance caps v at sqrt(2 a P / sin(phi/2)). The overlap takes v/(a/2) seconds
  and covers v^2/a of path, the same as running through the corner at v: a parabolic blend is
  time-equivalent to a junction at v whose neighbouring ramps use a/2.
"""
from __future__ import annotations

import math

SHARP_TURN = math.radians(179.0)  # past this, nothing blends: exact stop (LinuxCNC 53bc49880)


def arc_radius_for_deviation(dev: float, phi: float) -> float:
    """Radius of the tangent arc whose midpoint is `dev` from the corner, for turn phi."""
    if phi <= 1e-9:
        return math.inf
    c = math.cos(phi / 2)
    if c <= 1e-12:
        return 0.0
    one_minus_c = 2 * math.sin(phi / 4) ** 2  # 1 - cos(phi/2) without cancellation
    return math.inf if one_minus_c <= 0 else dev * c / one_minus_c


def arc_trim(radius: float, phi: float) -> float:
    """Distance from the corner to each tangent point of an arc of `radius` for turn phi."""
    return radius * math.tan(phi / 2)


def junction_speed_grbl(phi: float, accel: float, deviation: float, vmax: float) -> float:
    """Grbl-style junction speed (mm/s)."""
    if phi <= 1e-9:
        return vmax
    if phi >= SHARP_TURN:
        return 0.0
    return min(vmax, math.sqrt(accel * arc_radius_for_deviation(deviation, phi)))


def parabolic_blend_speed(phi: float, accel: float, tol: float | None, len_prev: float,
                          len_next: float, vmax: float) -> float:
    """LinuxCNC-style parabolic blend speed (mm/s). The blend runs both ramps at accel/2 and
    may use at most half of each segment (so the next corner still has room)."""
    if phi <= 1e-9:
        return vmax
    if phi >= SHARP_TURN:
        return 0.0
    a2 = accel / 2
    v = math.sqrt(a2 * min(len_prev, len_next))  # v^2/(2 a2) <= L/2
    if tol is not None and tol > 0:
        v = min(v, math.sqrt(2 * accel * tol / math.sin(phi / 2)) if math.sin(phi / 2) > 0 else v)
    return min(v, vmax)


def arc_blend(phi: float, accel: float, tol: float | None, len_prev: float, len_next: float,
              vmax: float, normal_frac: float = math.sqrt(3) / 2) -> tuple[float, float, float]:
    """LinuxCNC-style tangent arc blend: (radius, trim on each side, max speed on the arc).

    `normal_frac` is the share of the acceleration limit the arc may use sideways; the rest
    stays for speeding up/down along it (sqrt(3)/2 normal with 1/2 tangential keeps the vector
    sum at the limit: our modelling choice, after Ellenberg's tangential-acceleration split,
    LinuxCNC 22ac5d97e). Trims use at most half of each segment."""
    if phi <= 1e-9:
        return math.inf, 0.0, vmax
    if phi >= SHARP_TURN:
        return 0.0, 0.0, 0.0
    r_geom = min(len_prev, len_next) / 2 / math.tan(phi / 2)
    r = r_geom if tol is None or tol <= 0 else min(r_geom, arc_radius_for_deviation(tol, phi))
    v = min(vmax, math.sqrt(normal_frac * accel * r))
    return r, arc_trim(r, phi), v
