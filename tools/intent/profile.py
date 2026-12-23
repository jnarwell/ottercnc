"""Machine profile: machines/<id>/profile.json.

Schema (shared with the Learn workspace; keep it exact):

    {"schema_version", "id", "name", "kind": "router|mill|lathe|printer", "controller",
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


SCHEMA_VERSION = 1  # the same as learn.profile.SCHEMA_VERSION (one format, two readers)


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
        return {"schema_version": SCHEMA_VERSION, "id": self.id, "name": self.name, "kind": self.kind, "controller": self.controller,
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


def upgrade(d: Any) -> Any:
    """learn.profile.upgrade_version: an older format read as this one, a newer one refused."""
    from learn import profile as LP
    try:
        return LP.upgrade_version(d)
    except LP.ProfileError as exc:
        raise ProfileError(str(exc)) from exc


def from_dict(d: dict) -> Profile:
    d = upgrade(d)
    errs = validate(d)
    if errs:
        raise ProfileError("; ".join(errs))
    return Profile(d["id"], d["name"], d["kind"], d["controller"], d["params"])


def path_for(machine_id: str, root: Path = MACHINES) -> Path:
    if not re.match(r"^[a-z0-9][a-z0-9._-]{0,63}$", machine_id):
        raise ProfileError(f"bad machine id {machine_id!r}")
    return root / machine_id / "profile.json"


def load(machine_id: str = "shapeoko-4xl", root: Path = MACHINES) -> Profile:
    from learn import profile as LP
    LP.ensure_examples(root)  # a fresh data root starts with the shipped example machines
    from learn import haas_learn as HL  # a library Haas still on template values gets the servo-VMC ones
    HL.migrate_template(machine_id, root)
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


# ---------------------------------------------------------------- the example Shapeoko 4 XL
# Measured numbers are data, not code: the owner's Shapeoko ships as an example machine
# (examples/machines/shapeoko-4xl/profile.json, CC BY 4.0) and is read from that file.

def example(machine_id: str = "shapeoko-4xl") -> Profile:
    from learn import profile as LP
    return from_dict(json.loads((LP.EXAMPLES / machine_id / "profile.json").read_text()))


def seed_shapeoko_4xl() -> Profile:
    """The shipped example Shapeoko 4 XL profile (from its file; sources cited per param)."""
    return example("shapeoko-4xl")
