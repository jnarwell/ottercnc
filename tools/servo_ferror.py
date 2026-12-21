"""Servo following error as an instrument for the Learn profile.

On a closed-loop LinuxCNC machine every joint reports f-error = commanded - feedback, every
servo cycle (HAL pin joint.N.f-error; stat.joint[i]["ferror_current"] when polled from
Python). Nobody has to mount anything: it is a sensor that is already there. What it measures
depends on where the feedback is:
  encoder on the motor  -> the servo loop's own lag and its stiffness against load at the motor
                           (not belt/frame compliance: that is outside the loop);
  linear scale on the axis -> lag + load deflection of the whole drive train up to the scale.

Model (our own; standard servo-lag analysis, e.g. Ellis, *Control System Design Guide*, ch. 17
on feed-forward and following error):

    e(t) = c_v v(t) + c_a a(t) + c_f sign(v) + c_0 + F_load(t) / k_loop

  c_v [s]   velocity lag: 1/Kv with no velocity feed-forward, ~0 when FF1 is tuned
  c_a [s^2] acceleration lag: inertia not covered by FF2
  c_f [mm]  Coulomb friction / k_loop
  k_loop    loop stiffness against a static load (N/mm), from a known push (the force-gauge
            test we already run on the Shapeoko, held at a position)

Uses in Studio:
  * fit_loop on an air move  -> tuning health (c_v, c_a), friction (c_f): profile keys
    servo_lag_s, servo_accel_lag_s2, friction_mm.
  * load_stiffness from the gauge test -> k_loop (N/mm).
  * cutting_force: same path cut vs air, residual / k_loop -> mean cutting force per move, so
    Kt (force per chip) is measured on every job instead of assumed from tables (EDGE.md:
    "the carriage only feels the mean force").
  * spectrum_peaks at steady speed -> low-frequency structural modes (the ~20 Hz belt/carriage
    modes in EDGE.md) and, with halsampler at the servo rate, anything below Nyquist. The
    1,218 Hz router mode is NOT reachable at a 1 kHz servo rate: `nyquist_ok` says so.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class LoopFit:
    c_v: float
    c_a: float
    c_f: float
    c_0: float
    rms_mm: float
    r2: float
    n: int


def derivatives(t: np.ndarray, pos: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    t = np.asarray(t, float)
    pos = np.asarray(pos, float)
    if t.size < 5 or np.any(np.diff(t) <= 0):
        raise ValueError("need >= 5 samples with increasing time")
    v = np.gradient(pos, t)
    a = np.gradient(v, t)
    return v, a


def fit_loop(t, cmd_pos, ferr, v_dead: float = 1e-3) -> LoopFit:
    """Least squares of e on (v, a, sign v, 1) for one joint. Samples where the joint is
    (nearly) still are kept for c_0 but carry sign 0."""
    v, a = derivatives(t, cmd_pos)
    e = np.asarray(ferr, float)
    sgn = np.where(np.abs(v) > v_dead, np.sign(v), 0.0)
    X = np.column_stack([v, a, sgn, np.ones_like(v)])
    coef, *_ = np.linalg.lstsq(X, e, rcond=None)
    res = e - X @ coef
    ss = float(np.sum((e - e.mean()) ** 2))
    r2 = 1.0 - float(np.sum(res ** 2)) / ss if ss > 0 else 1.0
    return LoopFit(*(float(c) for c in coef), float(np.sqrt(np.mean(res ** 2))), r2, int(e.size))


def load_stiffness(force_N, ferr_mm) -> float:
    """Loop stiffness (N/mm) from static pushes: slope of force against following error."""
    f = np.asarray(force_N, float)
    e = np.asarray(ferr_mm, float)
    if f.size < 3 or np.ptp(e) == 0:
        raise ValueError("need >= 3 pushes with different following errors")
    k, _ = np.polyfit(e, f, 1)
    return float(abs(k))


def cutting_force(ferr_cut, ferr_air, k_loop: float) -> np.ndarray:
    """Force (N) along the joint per sample: (cut - air) following error times k_loop. The air
    run of the same path removes lag and friction (both repeat), leaving the load."""
    c = np.asarray(ferr_cut, float)
    a = np.asarray(ferr_air, float)
    if c.shape != a.shape:
        raise ValueError("cut and air runs must be sampled on the same path points")
    return (c - a) * k_loop


def nyquist_ok(freq_hz: float, sample_hz: float) -> bool:
    return freq_hz < sample_hz / 2


def spectrum_peaks(e, sample_hz: float, n: int = 3, fmin: float = 2.0) -> list[tuple[float, float]]:
    """The n largest spectral peaks (Hz, amplitude mm) of a detrended following-error trace."""
    x = np.asarray(e, float)
    if x.size < 16:
        raise ValueError("need >= 16 samples")
    x = x - np.polyval(np.polyfit(np.arange(x.size), x, 1), np.arange(x.size))
    w = np.hanning(x.size)
    spec = np.abs(np.fft.rfft(x * w)) * 2 / w.sum()
    f = np.fft.rfftfreq(x.size, 1 / sample_hz)
    peaks = [i for i in range(1, len(spec) - 1)
             if f[i] >= fmin and spec[i] >= spec[i - 1] and spec[i] >= spec[i + 1]]
    peaks.sort(key=lambda i: spec[i], reverse=True)
    return [(float(f[i]), float(spec[i])) for i in peaks[:n]]


def profile_updates(fit: LoopFit, k_loop: float | None = None, modes_hz: list[float] = (),
                    source: str = "") -> dict:
    """Learn-profile entries this instrument can fill, with honest confidence."""
    out = {
        "servo_lag_s": {"value": fit.c_v, "conf": "measured" if fit.r2 > 0.9 else "estimated", "source": source},
        "servo_accel_lag_s2": {"value": fit.c_a, "conf": "measured" if fit.r2 > 0.9 else "estimated", "source": source},
        "friction_mm": {"value": fit.c_f, "conf": "estimated", "source": source},
    }
    if k_loop is not None:
        out["loop_stiffness_N_per_mm"] = {"value": k_loop, "conf": "measured", "source": source}
        out["friction_N"] = {"value": fit.c_f * k_loop, "conf": "estimated", "source": source}
    if modes_hz:
        out["low_modes_hz"] = {"value": list(modes_hz), "conf": "estimated", "source": source}
    return out

