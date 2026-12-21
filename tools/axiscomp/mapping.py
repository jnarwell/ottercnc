"""Measure an axis's position error along its travel and turn it into a CompTable.

Protocol after ISO 230-2:2014 (positioning accuracy of numerically controlled axes), in our
own words and code: targets spread irregularly over the travel (so a periodic error such as
the belt's 2 mm tooth pitch or the 40 mm pulley turn is not sampled at one phase), each
approached from both directions with an overrun larger than the lost motion, several runs.
From the readings:

  mean deviation per target and direction   -> the table rows (type 1 offsets)
  reversal value B_i = mean(+) - mean(-)     -> the lost motion at that target
  repeatability R_i = 4 s (per direction)    -> whether the map is worth applying

The table is what LinuxCNC calls a type-1 COMP_FILE (docs/src/config/ini-config.adoc), and is
applied by axiscomp.table.AxisCompensator; for Grbl it is applied by the sender.
"""
from __future__ import annotations

import math
import random
import statistics as st
from dataclasses import dataclass

from axiscomp.table import CompTable


@dataclass(frozen=True)
class Reading:
    target: float  # commanded position, mm
    direction: int  # +1 approached travelling +, -1 travelling -
    actual: float  # measured position, mm (same frame as target)
    run: int = 0


def plan_targets(lo: float, hi: float, n: int = 11, seed: int = 0, jitter_frac: float = 0.3) -> list[float]:
    """n targets over [lo, hi], evenly spaced then shifted by up to +-jitter_frac of the
    spacing (ISO 230-2 asks for non-uniform spacing), ends kept."""
    if n < 2 or hi <= lo:
        raise ValueError("need n >= 2 and hi > lo")
    step = (hi - lo) / (n - 1)
    rng = random.Random(seed)
    pts = [lo] + [lo + i * step + rng.uniform(-jitter_frac, jitter_frac) * step for i in range(1, n - 1)] + [hi]
    return [round(p, 3) for p in pts]


def plan_moves(targets: list[float], overrun: float, runs: int = 5) -> list[tuple[float, int, int]]:
    """(position to stop at, direction of approach, run) in order: each run goes up through the
    targets then down, approaching every target from beyond by `overrun`."""
    if overrun <= 0:
        raise ValueError("overrun must exceed the lost motion")
    out = []
    for r in range(runs):
        for t in targets:
            out.append((t, 1, r))
        for t in reversed(targets):
            out.append((t, -1, r))
    return out


def summarize(readings: list[Reading]) -> dict:
    by: dict[tuple[float, int], list[float]] = {}
    for x in readings:
        by.setdefault((x.target, x.direction), []).append(x.actual - x.target)
    targets = sorted({t for t, _ in by})
    rows, B, R = [], {}, {}
    for t in targets:
        up, dn = by.get((t, 1), []), by.get((t, -1), [])
        if not up or not dn:
            raise ValueError(f"target {t}: needs readings from both directions")
        mu, md = st.fmean(up), st.fmean(dn)
        rows.append((t, mu, md))
        B[t] = mu - md
        s_up = st.stdev(up) if len(up) > 1 else 0.0
        s_dn = st.stdev(dn) if len(dn) > 1 else 0.0
        R[t] = 4 * max(s_up, s_dn)
    return {"rows": rows, "reversal": B, "repeatability": R,
            "mean_reversal": st.fmean(B.values()),
            "systematic_span": max(max(u, d) for _, u, d in rows) - min(min(u, d) for _, u, d in rows)}


def fit_table(axis: str, readings: list[Reading]) -> CompTable:
    s = summarize(readings)
    return CompTable.from_rows(axis, s["rows"], kind=1)


def worth_applying(summary: dict, step_mm: float) -> bool:
    """A map helps only where its systematic part beats both the step grid and the scatter."""
    rep = max(summary["repeatability"].values())
    return summary["systematic_span"] > max(step_mm, rep)


def synthetic(targets: list[float], runs: int, pitch_err_um_per_m: float, lost_um: float,
              periodic_um: float = 0.0, period_mm: float = 40.0, noise_um: float = 0.5,
              seed: int = 0) -> list[Reading]:
    """Readings from a known axis (for tests and the simulator): linear pitch error, lost
    motion (tool lags by half of it each way) and a periodic error."""
    rng = random.Random(seed)
    out = []
    for t, d, r in plan_moves(targets, overrun=max(1.0, 3 * lost_um / 1000), runs=runs):
        e_um = pitch_err_um_per_m * t / 1000 - d * lost_um / 2 \
            + periodic_um * math.sin(2 * math.pi * t / period_mm) + rng.gauss(0, noise_um)
        out.append(Reading(t, d, t + e_um / 1000, r))
    return out


# A proposed Learn entry (fields as learn.catalog.LearnTest); not registered there by this
# branch: see docs/prior-art/linuxcnc-techniques.md "Learn: screw/belt error map".
LEARN_SCREW_MAP = {
    "id": "axis_error_map_x",
    "title": "X position error along the travel (belt/screw map)",
    "measures": ("pitch_error_x_um_per_m", "lost_motion_x_um", "periodic_error_x_um"),
    "why": "Sizes are right but positions drift over the bed: belt stretch, pulley run-out and "
           "screw pitch error are position-dependent and repeatable, so they can be mapped and "
           "compensated like LinuxCNC's COMP_FILE.",
    "equipment": ("computer", "usb_microscope", "steel_rule_300"),
    "minutes": 25.0,
    "risk": "low",
    "cuts_metal": False,
    "sim_ok": True,
    "prereqs": ("homing", "lost_motion_x"),
}
