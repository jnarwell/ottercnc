"""Speed limits for everything our sender moves: jobs, jogs (step and hold) and planned moves.

By default the limits are the machine's own: the controller's max rates ($110-$112, mm/min) and
accelerations ($120-$122, mm/s^2), read at connect with Grbl's `$$` (a read-only query; nothing
here ever writes a $ setting). If the controller does not report them, the model file
(models/shapeoko4xl.json, from the 2026-12-13 $$ dump) is used. If neither is known, motion is
refused.

The operator may set a lower session limit (XY and Z, mm/min), never above the machine's own.

Un-homed, the position is unknown: jogs keep the old conservative caps (UNHOMED_*), and those
are also lowered to the session limit when it is lower. The slow caps that protect something
specific (instrument fences, probing / BitSetter approach, homing) do not live here and are
not affected.
"""
from __future__ import annotations

import json
import math
import re
import time
from dataclasses import dataclass
from pathlib import Path

AXES = "XYZ"
RATE_KEYS = (110, 111, 112)  # Grbl 1.1: X/Y/Z max rate, mm/min
ACCEL_KEYS = (120, 121, 122)  # Grbl 1.1: X/Y/Z acceleration, mm/s^2
SETTING = re.compile(r"^\$(\d+)=(-?\d*\.?\d+)\s*$")
MODEL_PATH = Path(__file__).resolve().parent / "models" / "shapeoko4xl.json"
READ_TIMEOUT_S = 5.0
RATE_RANGE = (1.0, 100_000.0)  # mm/min: a reported rate outside this is not believed
# Un-homed (position unknown): today's conservative jog caps, as before this change.
UNHOMED_STEP_FEED = 1000.0  # step jog, any axis
UNHOMED_HOLD_FEED = (1000.0, 1000.0, 300.0)  # hold-jog X, Y, Z
# Hold-to-jog, homed: Jamie's decision 2026-12-20: XY up to 2500 mm/min, Z 600. Inside
# the homed box exactly as before; holdjog.py slows the last few mm before a limit. Step jogs,
# go-to and jobs use the machine's own limits.
HOLD_JOG_CAP = (2500.0, 2500.0, 600.0)

Rates = tuple[float, float, float]


class SpeedsUnknown(RuntimeError):
    """Neither the controller nor the model file gave the machine's max rates."""


@dataclass(frozen=True)
class MachineSpeeds:
    rate: Rates  # mm/min, X Y Z
    accel: Rates | None  # mm/s^2, X Y Z (None if not known)
    source: str  # where they came from, for the status line and the log

    def as_dict(self) -> dict:
        return {"rate": dict(zip(AXES, self.rate)),
                "accel": None if self.accel is None else dict(zip(AXES, self.accel)),
                "source": self.source}


def parse_settings(lines) -> dict[int, float]:
    """`$N=value` lines (Grbl's $$ report) -> {N: value}. Anything else is ignored."""
    out: dict[int, float] = {}
    for line in lines:
        m = SETTING.match(str(line).strip())
        if m:
            out[int(m.group(1))] = float(m.group(2))
    return out


def _rates_ok(vals) -> bool:
    return all(isinstance(v, (int, float)) and math.isfinite(v) and RATE_RANGE[0] <= v <= RATE_RANGE[1]
               for v in vals)


def from_settings(settings: dict[int, float], source: str) -> MachineSpeeds | None:
    """The max rates from a $$ report; None unless all three are there and believable."""
    rate = tuple(settings.get(k) for k in RATE_KEYS)
    if any(v is None for v in rate) or not _rates_ok(rate):
        return None
    acc = tuple(settings.get(k) for k in ACCEL_KEYS)
    ok = all(isinstance(v, (int, float)) and math.isfinite(v) and v > 0 for v in acc)
    accel = tuple(float(v) for v in acc) if ok else None
    return MachineSpeeds(tuple(float(v) for v in rate), accel, source)


def from_model(path: Path = MODEL_PATH) -> MachineSpeeds | None:
    """The max rates kept in the machine model file; None if it is missing or incomplete."""
    try:
        m = json.loads(Path(path).read_text())
        axes = {a["name"]: a for a in m["axes"]}
        rate = tuple(float(axes[a]["max_rate_mm_min"]) for a in AXES)
        acc = tuple(float(axes[a]["accel_mm_s2"]) for a in AXES) if all(
            "accel_mm_s2" in axes[a] for a in AXES) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not _rates_ok(rate):
        return None
    src = (m.get("sources") or {}).get("controller", "") if isinstance(m, dict) else ""
    return MachineSpeeds(rate, acc, f"model file {Path(path).name}" + (f" ({src[:60]})" if src else ""))


def read_controller(link, timeout: float = READ_TIMEOUT_S) -> dict[int, float]:
    """Send `$$` (read-only) on the link and parse the report that came back before its ok.
    The connect gate (safety.controller_state) has usually just read it: that report is used once
    instead of asking twice."""
    lines = getattr(link, "settings_lines", None)
    if isinstance(lines, list):
        link.settings_lines = None
        return parse_settings(lines)
    start = len(link.messages)
    link.send("$$", timeout=timeout)
    return parse_settings(link.messages[start:])


def resolve(link, model_path: Path = MODEL_PATH) -> tuple[MachineSpeeds | None, str]:
    """The machine's limits: the controller's $$, else the model file, else None.
    Returns (speeds, a sentence for the log)."""
    why = ""
    try:
        got = from_settings(read_controller(link), f"controller $$ at connect {time.strftime('%H:%M:%S')}")
        if got is not None:
            return got, f"speed limits from the controller ($110-$112): {fmt_rates(got.rate)}"
        why = "the controller's $$ had no usable $110-$112"
    except Exception as exc:  # no reply, error, alarm: fall back, say why
        why = f"reading $$ failed ({exc})"
    got = from_model(model_path)
    if got is not None:
        return got, f"{why}; speed limits from the {got.source}: {fmt_rates(got.rate)}"
    return None, f"{why}, and no model file: machine speed limits unknown, motion refused"


def fmt_rates(r) -> str:
    return " / ".join(f"{a} {v:g}" for a, v in zip(AXES, r)) + " mm/min"


def check_session(xy, z, machine: Rates) -> Rates:
    """A session limit from the operator: positive, finite, never above the machine's own."""
    out = []
    for a, v in (("X", xy), ("Y", xy), ("Z", z)):
        try:
            f = float(v)
        except (TypeError, ValueError):
            raise ValueError(f"speed limit {a}: a number in mm/min, not {v!r}") from None
        if not math.isfinite(f) or f < RATE_RANGE[0]:
            raise ValueError(f"speed limit {a}: at least {RATE_RANGE[0]:g} mm/min")
        cap = machine["XYZ".index(a)]
        if f > cap + 1e-9:
            raise ValueError(f"speed limit {a} {f:g} mm/min is above the machine's own {cap:g}: "
                             "a session limit can only lower it")
        out.append(f)
    return tuple(out)


def effective(machine: Rates, session: Rates | None) -> Rates:
    if session is None:
        return tuple(machine)
    return tuple(min(m, s) for m, s in zip(machine, session))


def step_feed_caps(rates: Rates, homed: bool) -> Rates:
    """What a step jog may use per axis: the limits homed, the old 1000 mm/min un-homed."""
    return tuple(rates) if homed else tuple(min(r, UNHOMED_STEP_FEED) for r in rates)


def hold_feed_caps(rates: Rates, homed: bool) -> Rates:
    """What a hold-jog may use per axis: the old 1000 / 300 (Z) un-homed; homed HOLD_JOG_CAP
    (2500 XY / 600 Z); always lowered by the limits in force."""
    caps = HOLD_JOG_CAP if homed else UNHOMED_HOLD_FEED
    return tuple(min(r, c) for r, c in zip(rates, caps))


def peak_override_pct(peak: Rates, rates: Rates, ceiling: int) -> int:
    """The highest feed override (whole %, <= ceiling) at which no axis component of the job
    (its peak per-axis feed, mm/min) exceeds that axis's limit."""
    best = ceiling
    for p, r in zip(peak, rates):
        if p > 1e-9:
            best = min(best, int(math.floor(100.0 * r / p + 1e-9)))
    return best
