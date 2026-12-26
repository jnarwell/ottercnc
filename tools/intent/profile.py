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

import contextvars
import hashlib
import json
import re
from collections.abc import Iterator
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
        _note("has", key)
        return key in self.params

    def value(self, key: str, default: Any = None) -> Any:
        """The stored value; `default` when the key is absent or holds null (a template's
        "no sensible default": the caller's fallback applies, never a None in arithmetic).
        While a plan is solved (reading()), a per-tool table comes back as a Mapping that notes
        which of its rows the planner looked at."""
        p = self.params.get(key)
        v = None if p is None else p["value"]
        if isinstance(v, Mapping) and _READS.get() is not None:
            return _Rows(key, v)   # each row asked is noted; its confidence only if confidence() is asked
        _note("val", key)
        return default if v is None else v

    def param(self, key: str) -> Mapping[str, Any]:
        _note("entry", key)
        if key not in self.params:
            raise ProfileError(f"profile {self.id}: no param {key!r}")
        return self.params[key]

    def confidence(self, key: str) -> str:
        _note("conf", key)
        p = self.params.get(key)
        return p["confidence"] if p else "default"

    def rel_sigma(self, key: str, sub: str | None = None) -> float:
        """sigma / value (for object values, sigma may be an object keyed like the value)."""
        _note("row", key, sub) if sub is not None else _note("entry", key)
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

    def learn_tests(self) -> list:
        """The Learn tests this machine is offered (its kind and controller decide)."""
        _note("tests")
        from learn import catalog as CAT
        return CAT.for_kind(self.kind, self.controller)

    def with_param(self, key: str, value: Any, unit: str, confidence: str, sigma: Any,
                   source: str, date: str) -> "Profile":
        entry = {"value": value, "unit": unit, "confidence": confidence, "sigma": sigma,
                 "source": source, "date": date}
        _check_param(key, entry)
        return Profile(self.id, self.name, self.kind, self.controller, {**self.params, key: entry})

    def to_dict(self) -> dict:
        return {"schema_version": SCHEMA_VERSION, "id": self.id, "name": self.name, "kind": self.kind, "controller": self.controller,
                "params": {k: _plain(v) for k, v in self.params.items()}}


# ---------------------------------------------------------------- what a plan read from the profile
# A plan rests on the profile values the planner read, not on the whole file. While solve runs
# inside reading(), every lookup notes what it asked (a param, one row of a per-tool table, the
# first row for a material, the list of rows); uses_digest() replays those questions against a
# profile and hashes the answers. Emit compares the digest against the profile as it is then, so a
# write the plan never read (another machine key, another material's row, a source or date
# rewritten with the same value, the controller's software version) leaves the plan writable,
# and any value the plan did read that moved refuses it.
_READS: contextvars.ContextVar[set | None] = contextvars.ContextVar("profile_reads", default=None)


def _note(op: str, key: str = "", sub: str | None = None) -> None:
    r = _READS.get()
    if r is not None:
        r.add((op, key, sub))


class reading:
    """with P.reading() as reads: ... -> reads is the set of (op, key, sub) the block asked."""

    def __enter__(self) -> set:
        self.reads: set = set()
        self._tok = _READS.set(self.reads)
        return self.reads

    def __exit__(self, *exc) -> None:
        _READS.reset(self._tok)


class not_reading:
    """with P.not_reading(): ... reads made here are not recorded: what only words of the plan rest
    on (the "rests on default values" warning), never a number the program is made from."""

    def __enter__(self) -> None:
        self._tok = _READS.set(None)

    def __exit__(self, *exc) -> None:
        _READS.reset(self._tok)


class _Rows(Mapping):
    """A per-tool table (value {"6061|201": ...}) that notes each row asked for."""

    def __init__(self, key: str, rows: Mapping) -> None:
        self._key, self._rows = key, rows

    def __getitem__(self, sub: str) -> Any:
        _note("row", self._key, sub)
        return self._rows[sub]

    def __contains__(self, sub: object) -> bool:
        _note("row", self._key, str(sub))
        return sub in self._rows

    def __iter__(self) -> Iterator[str]:
        _note("rows", self._key)
        return iter(self._rows)

    def __len__(self) -> int:
        _note("rows", self._key)
        return len(self._rows)

    def __bool__(self) -> bool:  # "value(...) or {}" must not count as reading every row
        return True

    def __eq__(self, other: object) -> bool:  # "value(k) in (None, {}, [])": is the table empty?
        if not isinstance(other, Mapping):
            return False
        if not isinstance(other, _Rows) and not other:
            _note("empty", self._key)
            return not self._rows
        _note("rows", self._key)
        return dict(self._rows) == dict(other)

    __hash__ = None  # type: ignore[assignment]

    def first(self, prefix: str) -> str | None:
        _note("first", self._key, prefix)
        return first_row(self._rows, prefix)


def first_row(rows: Mapping, prefix: str) -> str | None:
    """The first row whose key starts with prefix ("6061|": the same material, any tool)."""
    if isinstance(rows, _Rows):
        return rows.first(prefix)
    return next((k for k in rows if str(k).startswith(prefix)), None)


def _answer(profile: "Profile", op: str, key: str, sub: str | None) -> Any:
    """What a noted question answers on this profile (values only: source and date are provenance)."""
    if op == "kind":
        return profile.kind
    if op == "has":
        return key in profile.params
    if op == "tests":
        from learn import catalog as CAT
        return sorted(t.id for t in CAT.for_kind(profile.kind, profile.controller))
    p = profile.params.get(key)
    if p is None:
        return None
    if op == "entry":
        return [_plain(p["value"]), p.get("unit"), _plain(p.get("sigma")), p["confidence"]]
    if op == "conf":
        return p["confidence"]
    if op == "val":
        return [_plain(p["value"]), p.get("unit")]
    v = p["value"] if isinstance(p["value"], Mapping) else {}
    if op == "row":
        s = p.get("sigma")
        return [_plain(v.get(sub)), _plain(s.get(sub) if isinstance(s, Mapping) else s)] if sub in v else None
    if op == "rows":
        return list(v)
    if op == "empty":
        return not v
    if op == "first":
        return first_row(v, sub or "")
    raise ValueError(f"unknown profile read {op!r}")


def reads_list(reads: set) -> list[list]:
    """The reads in a stable order, as JSON (kind always: a machine of another kind is another plan)."""
    return sorted([list(r) for r in reads | {("kind", "", None)}], key=lambda r: (r[0], r[1], r[2] or ""))


def uses(profile: "Profile", reads: list) -> dict[str, str]:
    """{profile key: hash of what the reads of that key answer on this profile}."""
    by: dict[str, list] = {}
    for op, key, sub in reads:
        by.setdefault(key or op, []).append([op, sub, _answer(profile, op, key, sub)])
    return {k: hashlib.sha256(json.dumps(v, sort_keys=True, default=str).encode()).hexdigest()[:12]
            for k, v in sorted(by.items())}


def uses_fingerprint(u: dict[str, str]) -> str:
    return hashlib.sha256(json.dumps(u, sort_keys=True).encode()).hexdigest()[:16]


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
