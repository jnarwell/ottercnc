"""Machine profile store: machines/<id>/profile.json + machines/<id>/history.jsonl.

profile.json, exactly (another agent's intent engine reads it):

  {"schema_version": 1, "id", "name", "kind": "router|mill|lathe|printer", "controller",
   "params": {KEY: {"value", "unit", "confidence": "measured|estimated|default", "sigma",
                    "source": "file or test id", "date": "YYYY-MM-DD"}}}

history.jsonl: one line per change of one key, append-only, {ts, machine, key, before, after,
evidence, actor}. Nothing here rewrites or truncates it.

Registry: every folder under the machines root with a profile.json; machines/registry.json holds
the selected machine. Functions return new dicts and never mutate their arguments.
"""
from __future__ import annotations

import copy
import datetime as dt
import json
import os
import re
import tempfile
from pathlib import Path

import dataroot

REPO = dataroot.data_root(Path(__file__).resolve().parents[2])  # or STUDIO_DATA_ROOT
MACHINES_ROOT = REPO / "machines"
# example machines shipped with the code (CC BY 4.0, examples/machines/LICENSE): a fresh data
# root starts with them; measured numbers live only in profile files, never in code
EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "machines"
KINDS = ("router", "mill", "lathe", "printer")
CONFIDENCE = ("measured", "estimated", "default")
# profiles are collected as a dataset: bump SCHEMA_VERSION on any format change and teach
# upgrade_profile to read the older one (a newer file is refused, never misread)
SCHEMA_VERSION = 1
TOP_FIELDS = ("schema_version", "id", "name", "kind", "controller", "params")
PARAM_FIELDS = ("value", "unit", "confidence", "sigma", "source", "date")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# key -> (unit, value type): "num" number, "dial_map" {"1": rpm, ...}, "list" [hz, ...],
# "kmap" {"material|tool_id": N/mm^2}, "int" whole number, "amap" {"X": number, ...} per axis,
# "jmap" {"Y": [1, 2], ...} axis -> joint indices (gantry axes have two)
KEYS: dict[str, tuple[str, str]] = {
    "stiffness_x_n_per_mm": ("N/mm", "num"),
    "stiffness_y_n_per_mm": ("N/mm", "num"),
    "lost_motion_x_um": ("um", "num"),
    "lost_motion_y_um": ("um", "num"),
    **{f"max_rate_{a}_mm_min": ("mm/min", "num") for a in "xyz"},
    **{f"accel_{a}_mm_s2": ("mm/s^2", "num") for a in "xyz"},
    **{f"steps_per_mm_{a}": ("steps/mm", "num") for a in "xyz"},
    **{f"travel_{a}_mm": ("mm", "num") for a in "xyz"},
    "spindle_dial_rpm": ("rpm", "dial_map"),
    "spindle_flutes_default": ("flutes", "int"),
    "chatter_lines_hz": ("Hz", "list"),
    "cut_force_k_n_per_mm2": ("N/mm^2", "kmap"),
    "deflection_tool_mm_per_n": ("mm/N", "tmap"),
    "chatter_onset_ap_mm": ("mm", "onset_map"),
    "mic_clipped_dials": ("dial", "list"),
    "runner_feed_cap_xy_mm_min": ("mm/min", "num"),
    "runner_feed_cap_z_mm_min": ("mm/min", "num"),
    "spindle_power_w": ("W", "num"),
    "spindle_max_rpm": ("rpm", "num"),  # the control's limit (VMCs report it; a router's dial map has none)
    # closed-loop controllers (LinuxCNC servo machines): following error as an instrument
    # (servo_ferror.py, docs/prior-art/linuxcnc-techniques.md section 4); None elsewhere
    "servo_lag_s": ("s", "amap"),
    "servo_accel_lag_s2": ("s^2", "amap"),
    "servo_friction_mm": ("mm", "amap"),
    "loop_stiffness_n_per_mm": ("N/mm", "amap"),
    "ferror_limit_mm": ("mm", "amap"),
    "axis_map": ("joints", "jmap"),
    # prior-art Learn tests (docs/prior-art/sender-failures.md "Learn", proposed-patches-linuxcnc P-L1)
    "squareness_xy_deg": ("deg", "num"),
    "surface_tilt_mm_per_m": ("mm/m", "num"),
    "surface_residual_mm": ("mm", "num"),
    "probe_repeat_um": ("um", "num"),
    "probe_plate_mm": ("mm", "num"),
    "tool_sensor_repeat_um": ("um", "num"),
    "spindle_tram_x_mm_per_m": ("mm/m", "num"),
    "spindle_tram_y_mm_per_m": ("mm/m", "num"),
    "spoilboard_flatness_mm": ("mm", "num"),
    "pitch_error_x_um_per_m": ("um/m", "num"),
    "periodic_error_x_um": ("um", "num"),
}
# servo / following-error keys: they apply only to LinuxCNC machines (keys_for, coverage)
LATER_KEYS = ("servo_lag_s", "servo_accel_lag_s2", "servo_friction_mm", "loop_stiffness_n_per_mm",
              "ferror_limit_mm", "axis_map")
PRIOR_ART_KEYS = ("squareness_xy_deg", "surface_tilt_mm_per_m", "surface_residual_mm", "probe_repeat_um",
                  "probe_plate_mm", "tool_sensor_repeat_um", "spindle_tram_x_mm_per_m",
                  "spindle_tram_y_mm_per_m", "spoilboard_flatness_mm", "pitch_error_x_um_per_m",
                  "periodic_error_x_um")

TEMPLATE_DATE = "2026-12-20"
_T = "template"


def _p(value, unit: str, sigma=None, confidence: str = "default", source: str = _T) -> dict:
    return {"value": value, "unit": unit, "confidence": confidence, "sigma": sigma, "source": source,
            "date": TEMPLATE_DATE}


# Typical values per kind, all confidence "default": a starting point the intent engine may use
# with wide margins, never a claim about this machine. None = not applicable / no sensible default.
_NEW = {"chatter_onset_ap_mm": None, "mic_clipped_dials": None, "runner_feed_cap_xy_mm_min": None,
        "runner_feed_cap_z_mm_min": None, "spindle_power_w": None, "spindle_max_rpm": None, **{k: None for k in PRIOR_ART_KEYS},
        **{k: None for k in LATER_KEYS}}
_DEFAULTS: dict[str, dict[str, object]] = {
    "router": {"stiffness_x_n_per_mm": 40.0, "stiffness_y_n_per_mm": 40.0, "lost_motion_x_um": 50.0,
               "lost_motion_y_um": 50.0, "max_rate_x_mm_min": 5000.0, "max_rate_y_mm_min": 5000.0,
               "max_rate_z_mm_min": 1000.0, "accel_x_mm_s2": 300.0, "accel_y_mm_s2": 300.0,
               "accel_z_mm_s2": 150.0, "steps_per_mm_x": 40.0, "steps_per_mm_y": 40.0, "steps_per_mm_z": 200.0,
               "travel_x_mm": 400.0, "travel_y_mm": 400.0, "travel_z_mm": 75.0,
               "spindle_dial_rpm": {"1": 10000.0, "2": 12000.0, "3": 17000.0, "4": 22000.0, "5": 27000.0,
                                    "6": 30000.0},
               "spindle_flutes_default": 2, "chatter_lines_hz": [], "cut_force_k_n_per_mm2": {},
               "deflection_tool_mm_per_n": {"*": 0.025}, **_NEW},
    "mill": {"stiffness_x_n_per_mm": 2000.0, "stiffness_y_n_per_mm": 2000.0, "lost_motion_x_um": 25.0,
             "lost_motion_y_um": 25.0, "max_rate_x_mm_min": 2500.0, "max_rate_y_mm_min": 2500.0,
             "max_rate_z_mm_min": 1500.0, "accel_x_mm_s2": 200.0, "accel_y_mm_s2": 200.0, "accel_z_mm_s2": 150.0,
             "steps_per_mm_x": 400.0, "steps_per_mm_y": 400.0, "steps_per_mm_z": 400.0,
             "travel_x_mm": 300.0, "travel_y_mm": 150.0, "travel_z_mm": 250.0, "spindle_dial_rpm": {},
             "spindle_flutes_default": 3, "chatter_lines_hz": [], "cut_force_k_n_per_mm2": {},
             "deflection_tool_mm_per_n": {"*": 0.002}, **_NEW},
    "lathe": {"stiffness_x_n_per_mm": 3000.0, "stiffness_y_n_per_mm": None, "lost_motion_x_um": 50.0,
              "lost_motion_y_um": None, "max_rate_x_mm_min": 1500.0, "max_rate_y_mm_min": None,
              "max_rate_z_mm_min": 2000.0, "accel_x_mm_s2": 200.0, "accel_y_mm_s2": None, "accel_z_mm_s2": 200.0,
              "steps_per_mm_x": 400.0, "steps_per_mm_y": None, "steps_per_mm_z": 400.0,
              "travel_x_mm": 100.0, "travel_y_mm": None, "travel_z_mm": 350.0, "spindle_dial_rpm": {},
              "spindle_flutes_default": 1, "chatter_lines_hz": [], "cut_force_k_n_per_mm2": {},
              "deflection_tool_mm_per_n": {"*": 0.002}, **_NEW},
    "printer": {"stiffness_x_n_per_mm": None, "stiffness_y_n_per_mm": None, "lost_motion_x_um": 20.0,
                "lost_motion_y_um": 20.0, "max_rate_x_mm_min": 18000.0, "max_rate_y_mm_min": 18000.0,
                "max_rate_z_mm_min": 600.0, "accel_x_mm_s2": 3000.0, "accel_y_mm_s2": 3000.0, "accel_z_mm_s2": 100.0,
                "steps_per_mm_x": 80.0, "steps_per_mm_y": 80.0, "steps_per_mm_z": 400.0,
                "travel_x_mm": 220.0, "travel_y_mm": 220.0, "travel_z_mm": 250.0, "spindle_dial_rpm": {},
                "spindle_flutes_default": None, "chatter_lines_hz": [], "cut_force_k_n_per_mm2": {},
                "deflection_tool_mm_per_n": None, **_NEW},
}


class ProfileError(ValueError):
    pass


def today() -> str:
    return dt.date.today().isoformat()


def check_id(machine_id: str) -> str:
    if not isinstance(machine_id, str) or not ID_RE.match(machine_id):
        raise ProfileError(f"bad machine id {machine_id!r}: lower-case letters, digits and '-', <= 64 chars")
    return machine_id


def template(kind: str) -> dict[str, dict]:
    if kind not in KINDS:
        raise ProfileError(f"unknown kind {kind!r}; one of {', '.join(KINDS)}")
    return {k: _p(copy.deepcopy(_DEFAULTS[kind][k]), KEYS[k][0]) for k in KEYS}


# ---- validation ---------------------------------------------------------------------------------
def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _check_value(key: str, v) -> None:
    kind = KEYS[key][1]
    if v is None:
        return
    if kind == "num" and not _num(v):
        raise ProfileError(f"{key}: value must be a number or null, got {v!r}")
    if kind == "int" and not (isinstance(v, int) and not isinstance(v, bool) and v > 0):
        raise ProfileError(f"{key}: value must be a positive whole number, got {v!r}")
    if kind == "list" and not (isinstance(v, list) and all(_num(x) for x in v)):
        raise ProfileError(f"{key}: value must be a list of numbers, got {v!r}")
    if kind == "dial_map" and not (isinstance(v, dict) and all(isinstance(k, str) and _num(x) for k, x in v.items())):
        raise ProfileError(f"{key}: value must map dial setting (string) -> rpm, got {v!r}")
    if kind == "tmap" and not (isinstance(v, dict) and all(isinstance(k, str) and _num(x) for k, x in v.items())):
        raise ProfileError(f"{key}: value must map tool id (or '*') -> number, got {v!r}")
    if kind == "amap" and not (isinstance(v, dict) and all(
            isinstance(k, str) and len(k) == 1 and k in "XYZABCUVW" and _num(x) for k, x in v.items())):
        raise ProfileError(f"{key}: value must map axis letter -> number, got {v!r}")
    if kind == "jmap" and not (isinstance(v, dict) and all(
            isinstance(k, str) and len(k) == 1 and k in "XYZABCUVW" and isinstance(js, list)
            and all(isinstance(j, int) and not isinstance(j, bool) and j >= 0 for j in js) for k, js in v.items())):
        raise ProfileError(f"{key}: value must map axis letter -> [joint index, ...], got {v!r}")
    if kind == "onset_map":
        ok = isinstance(v, dict) and all(
            isinstance(k, str) and k.count("|") == 1 and isinstance(d, dict)
            and all(isinstance(dk, str) and _num(dx) for dk, dx in d.items()) for k, d in v.items())
        if not ok:
            raise ProfileError(f"{key}: value must map 'material|tool_id' -> {{dial: depth_mm}}, got {v!r}")
    if kind == "kmap":
        if not isinstance(v, dict):
            raise ProfileError(f"{key}: value must map 'material|tool_id' -> N/mm^2, got {v!r}")
        for k, x in v.items():
            if not (isinstance(k, str) and k.count("|") == 1 and all(k.split("|")) and _num(x)):
                raise ProfileError(f"{key}: entry {k!r}: {x!r} is not 'material|tool_id' -> number")


def _empty(v) -> bool:
    return v is None or (isinstance(v, (dict, list)) and len(v) == 0)


def validate_param(key: str, p: dict) -> None:
    if key not in KEYS:
        raise ProfileError(f"unknown profile key {key!r}")
    if not isinstance(p, dict) or tuple(sorted(p)) != tuple(sorted(PARAM_FIELDS)):
        raise ProfileError(f"{key}: fields must be exactly {PARAM_FIELDS}, got {sorted(p) if isinstance(p, dict) else p!r}")
    _check_value(key, p["value"])
    if p["unit"] != KEYS[key][0]:
        raise ProfileError(f"{key}: unit must be {KEYS[key][0]!r}, got {p['unit']!r}")
    if p["confidence"] not in CONFIDENCE:
        raise ProfileError(f"{key}: confidence must be one of {CONFIDENCE}")
    if p["sigma"] is not None and not (_num(p["sigma"]) and p["sigma"] >= 0):
        raise ProfileError(f"{key}: sigma must be a non-negative number or null")
    if not isinstance(p["source"], str) or not p["source"]:
        raise ProfileError(f"{key}: source must name a file or test id")
    if not isinstance(p["date"], str) or not DATE_RE.match(p["date"]):
        raise ProfileError(f"{key}: date must be YYYY-MM-DD")
    if p["confidence"] == "measured" and _empty(p["value"]):
        raise ProfileError(f"{key}: a measured value cannot be empty")


def validate_profile(p: dict) -> dict:
    """The profile, valid and at the current schema version (a version-0 dict is upgraded)."""
    p = upgrade_version(p)
    if not isinstance(p, dict) or tuple(sorted(p)) != tuple(sorted(TOP_FIELDS)):
        raise ProfileError(f"profile fields must be exactly {TOP_FIELDS}")
    if p["schema_version"] != SCHEMA_VERSION:
        raise ProfileError(f"schema_version must be {SCHEMA_VERSION}, got {p['schema_version']!r}")
    check_id(p["id"])
    if p["kind"] not in KINDS:
        raise ProfileError(f"kind must be one of {KINDS}")
    for f in ("name", "controller"):
        if not isinstance(p[f], str):
            raise ProfileError(f"{f} must be a string")
    if not isinstance(p["params"], dict) or set(p["params"]) != set(KEYS):
        missing, extra = set(KEYS) - set(p.get("params", {})), set(p.get("params", {})) - set(KEYS)
        raise ProfileError(f"params must hold every key exactly (missing {sorted(missing)}, extra {sorted(extra)})")
    for k, v in p["params"].items():
        validate_param(k, v)
    return p


# ---- files --------------------------------------------------------------------------------------
def _root(root: Path | None) -> Path:
    return Path(root) if root is not None else MACHINES_ROOT


def machine_dir(machine_id: str, root: Path | None = None) -> Path:
    return _root(root) / check_id(machine_id)


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def write_json(path: Path, data: dict) -> None:
    _atomic_write(path, json.dumps(data, indent=1, sort_keys=False) + "\n")


def ensure_examples(root: Path | None = None) -> list[str]:
    """A data root with no machines yet gets the shipped examples (once: a root that holds any
    machine is left alone). Returns the ids written."""
    r = _root(root)
    if (r.exists() and any(r.glob("*/profile.json"))) or not EXAMPLES.is_dir():
        return []
    done = []
    for src in sorted(EXAMPLES.glob("*/profile.json")):
        prof = validate_profile(upgrade_profile(json.loads(src.read_text())))
        save_profile(prof, root)
        append_history(prof["id"], {"key": None, "before": None, "after": None, "actor": "studio",
                                    "evidence": {"event": "example", "file": f"examples/machines/{src.parent.name}/profile.json",
                                                 "licence": "CC BY 4.0"}}, root)
        done.append(prof["id"])
    return done


def load_profile(machine_id: str, root: Path | None = None) -> dict:
    ensure_examples(root)
    from learn import haas_learn  # a library Haas still on template values gets the servo-VMC ones
    haas_learn.migrate_template(machine_id, root)
    path = machine_dir(machine_id, root) / "profile.json"
    if not path.exists():
        raise ProfileError(f"no machine {machine_id!r} (no {path})")
    try:
        data = json.loads(path.read_text())
    except json.JSONDecodeError as exc:
        raise ProfileError(f"{path}: not valid JSON ({exc})") from exc
    return validate_profile(upgrade_profile(data))


def upgrade_profile(data: dict) -> dict:
    """An older profile, read as the current version: version 0 (no schema_version) gains the
    field; keys added since get template defaults (confidence "default", never "measured").
    A newer version is refused. Returns a new dict; unknown keys are left for validate to refuse."""
    if not isinstance(data, dict):
        return data
    data = upgrade_version(data)
    if not isinstance(data.get("params"), dict) or data.get("kind") not in KINDS:
        return data
    missing = set(KEYS) - set(data["params"])
    if not missing:
        return data
    tmpl = template(data["kind"])
    return {**data, "params": {**data["params"], **{k: tmpl[k] for k in missing}}}


def upgrade_version(data):
    """Only the format step: no schema_version is version 0 (the first format, same fields) and
    gains it; a newer version is refused. Returns a new dict (or the argument when nothing to do)."""
    if not isinstance(data, dict):
        return data
    v = data.get("schema_version", 0)
    if isinstance(v, int) and not isinstance(v, bool) and v > SCHEMA_VERSION:
        raise ProfileError(f"profile schema_version {v} is newer than this Studio reads ({SCHEMA_VERSION}): update Studio")
    return {"schema_version": SCHEMA_VERSION, **data} if v == 0 else data


def save_profile(profile: dict, root: Path | None = None) -> None:
    p = validate_profile(profile)
    write_json(machine_dir(p["id"], root) / "profile.json", p)


def append_history(machine_id: str, entry: dict, root: Path | None = None) -> dict:
    """Append one line; never rewrites. Returns the line written."""
    line = {"ts": dt.datetime.now().isoformat(timespec="seconds"), "machine": machine_id, **entry}
    path = machine_dir(machine_id, root) / "history.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as f:
        f.write(json.dumps(line, sort_keys=False) + "\n")
    return line


def read_history(machine_id: str, root: Path | None = None) -> list[dict]:
    path = machine_dir(machine_id, root) / "history.jsonl"
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text().splitlines() if l.strip()]


# ---- registry -----------------------------------------------------------------------------------
def create_machine(machine_id: str, name: str, kind: str, controller: str = "",
                   root: Path | None = None, actor: str = "user") -> dict:
    check_id(machine_id)
    if (machine_dir(machine_id, root) / "profile.json").exists():
        raise ProfileError(f"machine {machine_id!r} already exists")
    prof = {"schema_version": SCHEMA_VERSION, "id": machine_id, "name": str(name), "kind": kind, "controller": str(controller),
            "params": template(kind)}
    save_profile(prof, root)
    append_history(machine_id, {"key": None, "before": None, "after": None, "actor": actor,
                                "evidence": {"event": "created", "template": kind}}, root)
    return copy.deepcopy(prof)


def list_machines(root: Path | None = None) -> list[dict]:
    ensure_examples(root)
    r = _root(root)
    sel = selected_machine(root)
    out = []
    for d in sorted(r.glob("*/profile.json")) if r.exists() else []:
        try:
            p = load_profile(d.parent.name, root)
        except ProfileError:
            continue
        out.append({"id": p["id"], "name": p["name"], "kind": p["kind"], "controller": p["controller"],
                    "selected": p["id"] == sel})
    return out


def select_machine(machine_id: str, root: Path | None = None) -> str:
    load_profile(machine_id, root)  # must exist
    write_json(_root(root) / "registry.json", {"selected": machine_id})
    return machine_id


def selected_machine(root: Path | None = None) -> str | None:
    path = _root(root) / "registry.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text()).get("selected")
    except json.JSONDecodeError:
        return None


# ---- updates ------------------------------------------------------------------------------------
def make_param(key: str, value, *, confidence: str, source: str, sigma=None, date: str | None = None) -> dict:
    p = {"value": copy.deepcopy(value), "unit": KEYS[key][0] if key in KEYS else "", "confidence": confidence,
         "sigma": sigma, "source": source, "date": date or today()}
    validate_param(key, p)
    return p


def with_params(profile: dict, new: dict[str, dict]) -> dict:
    """A new profile with some params replaced (validated); the argument is untouched."""
    out = copy.deepcopy(profile)
    for k, p in new.items():
        validate_param(k, p)
        out["params"][k] = copy.deepcopy(p)
    return validate_profile(out)


def apply_update(machine_id: str, new: dict[str, dict], evidence: dict, actor: str,
                 root: Path | None = None) -> dict:
    """Write the new params and one history line per changed key. Returns the new profile."""
    before = load_profile(machine_id, root)
    after = with_params(before, new)
    save_profile(after, root)
    for k in new:
        append_history(machine_id, {"key": k, "before": before["params"][k], "after": after["params"][k],
                                    "evidence": evidence, "actor": actor}, root)
    return after


SERVO_KEYS = frozenset(LATER_KEYS)  # meaningful only where following error is reported (LinuxCNC)


VMC_KEYS = frozenset({"spindle_max_rpm"})  # read from a VMC's control (Haas); a router has a dial


def keys_for(profile: dict) -> tuple[str, ...]:
    """The keys that apply to this machine: servo/following-error keys only on LinuxCNC machines,
    the control-reported spindle limit only on a Haas."""
    c = str(profile.get("controller") or "").lower()
    skip = (set() if "linuxcnc" in c else set(SERVO_KEYS)) | (set() if "haas" in c else set(VMC_KEYS))
    return tuple(k for k in KEYS if k not in skip)


def coverage(profile: dict) -> dict:
    """Per key that applies to this machine (keys_for): confidence and whether it holds a value; plus counts."""
    keys = {}
    for k in keys_for(profile):
        p = profile["params"][k]
        keys[k] = {"confidence": p["confidence"], "has_value": not _empty(p["value"]),
                   "source": p["source"], "date": p["date"]}
    counts = {c: sum(1 for v in keys.values() if v["confidence"] == c) for c in CONFIDENCE}
    return {"keys": keys, "counts": counts, "measured_fraction": round(counts["measured"] / len(keys), 3)}
