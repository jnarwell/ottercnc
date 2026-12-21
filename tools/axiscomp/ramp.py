"""How a correction change is applied in time: LinuxCNC's ramp vs our take-up move.

LinuxCNC (docs/src/code/code-notes.adoc; behaviour of the motion controller since 2005, see
the BACKLASH INI notes) does not jump the motor by the correction when the direction flips:
it slews the correction toward its new value at most half the joint's velocity and
acceleration limits, ON TOP of the planned motion. Consequences its docs name:
  - total joint velocity/acceleration can reach 150 % of the limits (so steppers need
    STEPGEN_MAXACCEL 1.5-2x MAX_ACCELERATION when backlash is set; ini-config.adoc);
  - while the ramp runs the tool lags the command: the first part of the move after a
    reversal is short by what remains of the ramp.

Ours (lostmotion.Compensator, jobrun): a separate take-up move at the reversal point along the
reversing axes, at the program's feed; the tool waits, then the program continues. No limit
is exceeded and the path is not distorted, at the cost of time per reversal.

`ramp_profile` integrates the LinuxCNC-style ramp (our implementation) so the two can be
compared: path error after a reversal and time.
"""
from __future__ import annotations

import math


def ramp_profile(delta: float, v_lim: float, a_lim: float, dt: float = 0.001) -> list[float]:
    """Correction value per servo cycle while slewing by `delta` at half the axis limits,
    braking so it lands without overshoot. Returns the list of values until it arrives."""
    v_max, a_max = 0.5 * v_lim, 0.5 * a_lim
    s, v, out = 0.0, 0.0, []
    target = abs(delta)
    sign = 1.0 if delta >= 0 else -1.0
    for _ in range(1_000_000):
        to_go = target - s
        if to_go <= 1e-12:
            break
        stop = v * v / (2 * a_max)
        if stop >= to_go:
            v = max(0.0, v - a_max * dt)
        else:
            v = min(v_max, v + a_max * dt)
        s = min(target, s + max(v, a_max * dt * 0.5) * dt)
        out.append(sign * s)
    return out


def ramp_time(delta: float, v_lim: float, a_lim: float) -> float:
    """Closed form: slewing |delta| at half velocity/acceleration from rest to rest."""
    d, v, a = abs(delta), 0.5 * v_lim, 0.5 * a_lim
    if d == 0:
        return 0.0
    if v * v / a >= d:
        return 2 * math.sqrt(d / a)
    return 2 * v / a + (d - v * v / a) / v


def takeup_time(b: float, feed_mm_min: float, accel: float) -> float:
    """Our take-up move: b at the program feed, rest to rest."""
    if b <= 0:
        return 0.0
    v = feed_mm_min / 60.0
    if v * v / accel >= b:
        return 2 * math.sqrt(b / accel)
    return 2 * v / accel + (b - v * v / accel) / v


def affected_length_after_reversal(delta: float, v_lim: float, a_lim: float,
                                  feed_mm_min: float) -> float:
    """With the LinuxCNC-style ramp, the length of programmed path after a reversal along
    which the tool still lags the command (it starts |delta| behind and catches up as the ramp
    finishes): feed x ramp time. A wall cut across a reversal is short over this length."""
    return feed_mm_min / 60.0 * ramp_time(delta, v_lim, a_lim)
