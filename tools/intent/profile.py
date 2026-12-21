"""Machine profile: machines/<id>/profile.json.

Schema (shared with the Learn workspace; keep it exact):

    {"id", "name", "kind": "router|mill|lathe|printer", "controller",
     "params": {KEY: {"value", "unit", "confidence": "measured|estimated|default",
                      "sigma", "source", "date": "YYYY-MM-DD"}}}

Profiles are immutable here: `with_param` returns a new Profile. Every prediction the
solver makes names the params it rests on, and an unmeasured param names the Learn test
that would measure it (LEARN_TESTS).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping

import dataroot

REPO = dataroot.data_root(Path(__file__).resolve().parent.parent.parent)  # or STUDIO_DATA_ROOT
MACHINES = REPO / "machines"
KINDS = ("router", "mill", "lathe", "printer")
CONFIDENCE = ("measured", "estimated", "default")
FIELDS = ("value", "unit", "confidence", "sigma", "source", "date")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

REQUIRED = (
    "stiffness_x_n_per_mm", "stiffness_y_n_per_mm", "lost_motion_x_um", "lost_motion_y_um",
    "max_rate_x_mm_min", "max_rate_y_mm_min", "max_rate_z_mm_min",
    "accel_x_mm_s2", "accel_y_mm_s2", "accel_z_mm_s2",
    "steps_per_mm_x", "steps_per_mm_y", "steps_per_mm_z",
    "travel_x_mm", "travel_y_mm", "travel_z_mm",
    "spindle_dial_rpm", "spindle_flutes_default", "chatter_lines_hz", "cut_force_k_n_per_mm2",
)

# param (or prefix) -> the Learn test that measures it
LEARN_TESTS = {
    "stiffness_x_n_per_mm": "learn:stiffness-x",
    "stiffness_y_n_per_mm": "learn:stiffness-y",
    "lost_motion_x_um": "learn:lost-motion-x",
    "lost_motion_y_um": "learn:lost-motion-y",
    "spindle_dial_rpm": "learn:spindle-speed",
    "chatter_onset_ap_mm": "learn:chatter-map",
    "chatter_lines_hz": "learn:tap-test",
    "cut_force_k_n_per_mm2": "learn:chatter-map",
    "deflection_tool_mm_per_n": "learn:deflection-tool",
    "spindle_power_w": "learn:spindle-power-sag",
    "max_rate_x_mm_min": "learn:controller-settings",
    "accel_x_mm_s2": "learn:controller-settings",
}


class ProfileError(ValueError):
    pass


def learn_test(key: str, sub: str | None = None) -> str:
    """The Learn test that would measure `key` (optionally for one sub-key, e.g. a tool)."""
    base = LEARN_TESTS.get(key, "learn:review")
    return f"{base}:{sub}" if sub else base


@dataclass(frozen=True)
class Profile:
    id: str
    name: str
    kind: str
    controller: str
    params: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        frozen = {k: MappingProxyType(dict(v)) for k, v in self.params.items()}
        object.__setattr__(self, "params", MappingProxyType(frozen))

    def has(self, key: str) -> bool:
        return key in self.params

    def value(self, key: str, default: Any = None) -> Any:
        """The stored value; `default` when the key is absent or holds null (a template's
        "no sensible default": the caller's fallback applies, never a None in arithmetic)."""
        p = self.params.get(key)
        v = None if p is None else p["value"]
        return default if v is None else v

    def param(self, key: str) -> Mapping[str, Any]:
        if key not in self.params:
            raise ProfileError(f"profile {self.id}: no param {key!r}")
        return self.params[key]

    def confidence(self, key: str) -> str:
        p = self.params.get(key)
        return p["confidence"] if p else "default"

    def rel_sigma(self, key: str, sub: str | None = None) -> float:
        """sigma / value (for object values, sigma may be an object keyed like the value)."""
        p = self.params.get(key)
        if p is None:
            return 1.0
        v, s = p["value"], p.get("sigma")
        if isinstance(v, dict):
            v = v.get(sub) if sub is not None else None
            s = s.get(sub) if isinstance(s, dict) and sub is not None else s
        if not isinstance(v, (int, float)) or not isinstance(s, (int, float)) or v == 0:
            return 1.0 if p["confidence"] == "default" else 0.5
        return abs(float(s) / float(v))

    def with_param(self, key: str, value: Any, unit: str, confidence: str, sigma: Any,
                   source: str, date: str) -> "Profile":
        entry = {"value": value, "unit": unit, "confidence": confidence, "sigma": sigma,
                 "source": source, "date": date}
        _check_param(key, entry)
        return Profile(self.id, self.name, self.kind, self.controller, {**self.params, key: entry})

    def to_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "kind": self.kind, "controller": self.controller,
                "params": {k: _plain(v) for k, v in self.params.items()}}


def _plain(v: Any) -> Any:
    if isinstance(v, Mapping):
        return {k: _plain(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    return v


def _check_param(key: str, p: Any) -> None:
    if not isinstance(p, Mapping):
        raise ProfileError(f"param {key}: must be an object")
    missing = [f for f in FIELDS if f not in p]
    if missing:
        raise ProfileError(f"param {key}: missing {', '.join(missing)}")
    extra = [f for f in p if f not in FIELDS]
    if extra:
        raise ProfileError(f"param {key}: unknown field(s) {', '.join(extra)}")
    if p["confidence"] not in CONFIDENCE:
        raise ProfileError(f"param {key}: confidence {p['confidence']!r} not in {CONFIDENCE}")
    if not isinstance(p["date"], str) or not DATE.match(p["date"]):
        raise ProfileError(f"param {key}: date {p['date']!r} is not YYYY-MM-DD")
    if not isinstance(p["source"], str) or not p["source"]:
        raise ProfileError(f"param {key}: source must name a file or test id")


def validate(d: Any) -> list[str]:
    """Problems with a profile dict ([] = valid)."""
    errs = []
    if not isinstance(d, dict):
        return ["profile must be a JSON object"]
    for k in ("id", "name", "kind", "controller", "params"):
        if k not in d:
            errs.append(f"missing {k}")
    if errs:
        return errs
    if d["kind"] not in KINDS:
        errs.append(f"kind {d['kind']!r} not in {KINDS}")
    if not isinstance(d["params"], dict):
        return errs + ["params must be an object"]
    for k, p in d["params"].items():
        try:
            _check_param(k, p)
        except ProfileError as exc:
            errs.append(str(exc))
    if d["kind"] in ("router", "mill"):
        errs += [f"missing param {k}" for k in REQUIRED if k not in d["params"]]
    return errs


def from_dict(d: dict) -> Profile:
    errs = validate(d)
    if errs:
        raise ProfileError("; ".join(errs))
    return Profile(d["id"], d["name"], d["kind"], d["controller"], d["params"])


def path_for(machine_id: str, root: Path = MACHINES) -> Path:
    if not re.match(r"^[a-z0-9][a-z0-9._-]{0,63}$", machine_id):
        raise ProfileError(f"bad machine id {machine_id!r}")
    return root / machine_id / "profile.json"


def load(machine_id: str = "shapeoko-4xl", root: Path = MACHINES) -> Profile:
    p = path_for(machine_id, root)
    try:
        d = json.loads(p.read_text())
    except (OSError, ValueError) as exc:
        raise ProfileError(f"cannot read {p}: {exc}") from exc
    return from_dict(d)


def save(profile: Profile, root: Path = MACHINES) -> Path:
    d = profile.to_dict()
    errs = validate(d)
    if errs:
        raise ProfileError("; ".join(errs))
    p = path_for(profile.id, root)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(d, indent=1) + "\n")
    tmp.replace(p)
    return p


# ---------------------------------------------------------------- the seeded Shapeoko 4 XL

def _p(value, unit, conf, sigma, source, date):
    return {"value": value, "unit": unit, "confidence": conf, "sigma": sigma, "source": source, "date": date}


CTRL = "tools/models/shapeoko4xl.json sources.controller (2026-12-13 log.md $$ dump)"


def seed_shapeoko_4xl() -> Profile:
    """Seed profile from what this repo measured (sources cited per param)."""
    P = {
        "stiffness_x_n_per_mm": _p(52.0, "N/mm", "measured", 5.0,
                                   "tools/edge_model.py K_STATIC (2026-12-18 force gauge, gauge in series: lower bound)",
                                   "2026-12-18"),
        "stiffness_y_n_per_mm": _p(77.0, "N/mm", "measured", 5.0,
                                   "tools/edge_model.py K_STATIC (2026-12-18 gauge); 74.2 loop on 2026-12-17/runs/163238-gauge",
                                   "2026-12-18"),
        "lost_motion_x_um": _p(129.2, "um", "measured", 13.0,
                               "calibration/comp.json (2026-12-17/runs/125112-machine M2); recovered blind from cut metal at 132 um, jobs/2026-12-19/RUN.md slot matrix (slope 0.94 +/- 0.08)",
                               "2026-12-19"),
        "lost_motion_y_um": _p(3.3, "um", "measured", 0.5,
                               "calibration/comp.json (2026-12-17 M2 reversal x3: 3.36, 3.30, 3.33)", "2026-12-17"),
        "max_rate_x_mm_min": _p(10000.0, "mm/min", "measured", 0.0, CTRL, "2026-12-13"),
        "max_rate_y_mm_min": _p(10000.0, "mm/min", "measured", 0.0, CTRL, "2026-12-13"),
        "max_rate_z_mm_min": _p(1000.0, "mm/min", "measured", 0.0, CTRL, "2026-12-13"),
        "accel_x_mm_s2": _p(500.0, "mm/s^2", "measured", 0.0, CTRL, "2026-12-13"),
        "accel_y_mm_s2": _p(500.0, "mm/s^2", "measured", 0.0, CTRL, "2026-12-13"),
        "accel_z_mm_s2": _p(270.0, "mm/s^2", "measured", 0.0, CTRL, "2026-12-13"),
        "steps_per_mm_x": _p(40.0, "steps/mm", "measured", 0.0, CTRL, "2026-12-13"),
        "steps_per_mm_y": _p(40.0, "steps/mm", "measured", 0.0, CTRL, "2026-12-13"),
        "steps_per_mm_z": _p(200.0, "steps/mm", "measured", 0.0, CTRL, "2026-12-13"),
        "travel_x_mm": _p(865.0, "mm", "measured", 0.0, "tools/models/shapeoko4xl.json axes X", "2026-12-13"),
        "travel_y_mm": _p(456.0, "mm", "measured", 0.0, "tools/models/shapeoko4xl.json axes Y", "2026-12-13"),
        "travel_z_mm": _p(95.0, "mm", "measured", 0.0, "tools/models/shapeoko4xl.json axes Z", "2026-12-13"),
        # the sender's own caps (tools/jobrun.py FEED_XY_MAX / FEED_Z_MAX): the solver never exceeds either
        "runner_feed_cap_xy_mm_min": _p(2500.0, "mm/min", "measured", 0.0, "tools/jobrun.py FEED_XY_MAX", "2026-12-19"),
        "runner_feed_cap_z_mm_min": _p(600.0, "mm/min", "measured", 0.0, "tools/jobrun.py FEED_Z_MAX", "2026-12-19"),
        "spindle_dial_rpm": _p({"1": 10913, "2": 13690, "3": 18263, "4": 24265, "5": 28563, "6": 31625}, "rpm",
                               "measured", {"1": 330, "2": 820, "3": 550, "4": 730, "5": 860, "6": 950},
                               "2026-12-19 S1 sound (tools/cam/ladders.py SPIN_RPM); dial 2 read 14498-14531 in air "
                               "on 2026-12-19/chatter-map-sound-pass2.json, so sigma covers it; +/-3 % spread (EDGE.md)",
                               "2026-12-19"),
        "spindle_flutes_default": _p(2, "flutes", "default", 0, "tools/cam/tools.py #102 (the tool cut most)", "2026-12-19"),
        "spindle_power_w": _p(700.0, "W", "default", 300.0,
                              "default: 1.25 hp class trim router; EDGE.md: power is not a limit here", "2026-12-19"),
        "chatter_lines_hz": _p([1218.0, 3450.0, 4900.0], "Hz", "measured", [2.0, 250.0, 100.0],
                               "1218 router/Z ring and 4.9 kHz bit line: tap tests 2026-12-19 S2 (EDGE.md); "
                               "3.2-3.7 kHz non-harmonic chatter tone: 2026-12-19/chatter-map-sound-pass2.json",
                               "2026-12-19"),
        # full-slot onset depth (mm) by dial; min of the two repeats; slot with no onset counted only
        # when its twin had one. Mic clipped at dials 5-6 (mic_clipped_dials): those are lower confidence.
        "chatter_onset_ap_mm": _p({"6061|201": {"1": 0.47, "2": 0.22, "3": 0.31, "4": 0.33, "5": 0.61, "6": 0.61}},
                                  "mm", "measured", {"6061|201": 0.12},
                                  "2026-12-19/chatter-map-sound-pass2.json (#201 full slot, ramp 0->2 mm, F900; "
                                  "onset of the 3.2-3.7 kHz tone); dial 6 had no onset in either slot but the mic "
                                  "clipped, so it is set to dial 5's 0.61", "2026-12-19"),
        "mic_clipped_dials": _p([5, 6], "dial", "measured", 0, "2026-12-19/chk_clip.py, chk_clip2.py", "2026-12-19"),
        # side force F = K * ap * fz * (ae/D) (mean-force model; K = 0.6 Kt z / pi with Kt 750, EDGE.md)
        "cut_force_k_n_per_mm2": _p({"6061|201": 430.0, "6061|102": 286.0}, "N/mm^2", "estimated",
                                    {"6061|201": 215.0, "6061|102": 143.0},
                                    "estimate from tools/edge_model.py (Kt 6061 750, normal share 0.6, z/pi); "
                                    "low confidence until 2026-12-19/deflection_fit.py runs on chatter-map-wander.csv",
                                    "2026-12-20"),
        "deflection_tool_mm_per_n": _p({"102": 9.2e-4, "201": 1.4e-4, "112": 7.4e-3}, "mm/N", "estimated",
                                       {"102": 4.6e-4, "201": 0.7e-4, "112": 3.7e-3},
                                       "cantilever estimate (E 600 GPa, core 0.8 D, stickout 15/20/8 mm)", "2026-12-20"),
    }
    return Profile("shapeoko-4xl", "Shapeoko 4 XL", "router", "Grbl 1.1f (Carbide 3D build 20170131)", P)


if __name__ == "__main__":  # write the seed: uv run python -m intent.profile
    print(save(seed_shapeoko_4xl()))
