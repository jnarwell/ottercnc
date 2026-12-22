"""The tester layer: the first-run intake, the data-sharing switch and its consent, the anonymous
install id. Files live beside the install's settings (settings.path_for): one set per install,
the same on the simulator and on a real machine, under the app's data root:

    <settings dir>/tester/intake.json     the intake answers
    <settings dir>/tester/sharing.json    {"on", "consent_at", "consent_version"}
    <settings dir>/tester/install_id      random, made the first time sharing is switched on

Nothing here sends anything (telemetry.py does, and only once consent_at is set and sharing is on).
A tester build (OTTERCNC_BUILD=tester, or a TESTER_BUILD file beside this module that the tester
release ships) proposes sharing on; any other build proposes it off. Either way the consent step,
or the Settings switch, records the person's choice before anything leaves the computer.

Every function returns new data; nothing mutates its argument.
"""
from __future__ import annotations

import json
import os
import secrets
import tempfile
import threading
import time
from pathlib import Path

from . import settings as S

CONSENT_VERSION = 1
NOTICE_URL = "https://www.ottercnc.org/data.html"

ROLES = ("hobbyist", "machinist", "engineer", "student")
EXPERIENCE = ("new", "1-5", "5-15", "15+")            # years of CNC
MACHINE_TYPES = ("router", "mill", "lathe", "other")
CONTROLLERS = ("grbl", "grblhal", "fluidnc", "linuxcnc", "haas", "fanuc", "siemens", "mach", "centroid", "other", "unknown")
PROBING = ("probe", "tool_setter", "none")
MATERIALS = ("wood", "plastic", "aluminium", "brass", "steel", "stainless", "titanium", "composite")
TOLERANCES_MM = (0.1, 0.05, 0.02, 0.01, 0.005)
MAX_PROBLEM = 600
MAX_OTHER = 60
# what the person measures and probes with (the setup wizard's checklist); Learn's own catalog ids
# among them also go to settings "equipment"
INSTRUMENTS = ("calipers", "micrometer", "dial_indicator", "test_indicator", "height_gauge", "pin_gauges",
               "gauge_blocks", "block_123", "bore_gauge", "steel_rule_300", "surface_plate", "square",
               "spindle_probe", "touch_plate", "tool_sensor", "edge_finder",
               "camera", "usb_microscope", "microphone", "force_gauge")
INTAKE_FIELDS = ("role", "experience", "machine_type", "machine_model", "controller", "controller_other", "probing",
                 "instruments", "materials", "tolerance_mm", "tolerance_unsure", "problem")

_LOCK = threading.Lock()
_MOVE_LOCK = threading.Lock()


class TesterError(ValueError):
    pass


# ---------------------------------------------------------------- files
def folder(app) -> Path:
    """One per install, next to the install's settings, whichever machine the app runs. A tester
    folder the simulator kept by itself (before one set per install) moves here, so consent and
    the install id stay the same."""
    d = S.path_for(app).parent / "tester"
    sim = S.sim_file(app)
    old = sim.parent / "tester" if sim is not None else d
    if old != d and not d.exists() and old.is_dir():
        with _MOVE_LOCK:
            if not d.exists() and old.is_dir():
                d.parent.mkdir(parents=True, exist_ok=True)
                old.rename(d)
    return d


def _read_json(p: Path, default):
    try:
        v = json.loads(p.read_text())
    except (OSError, ValueError):
        return default
    return v if isinstance(v, type(default)) else default


def write_json(p: Path, data) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=p.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(json.dumps(data, indent=1) + "\n")
        os.replace(tmp, p)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def is_tester_build() -> bool:
    flag = os.environ.get("OTTERCNC_BUILD", "").strip().lower()
    if flag in ("tester", "public"):  # the environment overrides the shipped TESTER_BUILD file
        return flag == "tester"
    return (Path(__file__).with_name("TESTER_BUILD")).exists()


# ---------------------------------------------------------------- intake
def _one(v, name: str, allowed: tuple) -> str:
    if v not in allowed:
        raise TesterError(f"{name}: one of {', '.join(allowed)}")
    return v


def _many(v, name: str, allowed: tuple) -> list[str]:
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise TesterError(f"{name}: a list")
    bad = [x for x in v if x not in allowed]
    if bad:
        raise TesterError(f"{name}: unknown {', '.join(bad)} (one of {', '.join(allowed)})")
    out = list(dict.fromkeys(v))
    if name == "probing" and "none" in out and len(out) > 1:
        out = [x for x in out if x != "none"]   # picking a probe after "neither" means the probe
    return out


def _text(v, name: str, limit: int) -> str:
    if not isinstance(v, str):
        raise TesterError(f"{name}: text")
    return " ".join(v.split())[:limit] if name != "problem" else v.strip()[:limit]


def validate_intake(patch) -> dict:
    """The patch with every field checked; unknown fields refused. null clears a field."""
    if not isinstance(patch, dict):
        raise TesterError("body: {field: value, ...}")
    out: dict = {}
    for k, v in patch.items():
        if k not in INTAKE_FIELDS:
            raise TesterError(f"unknown intake field {k!r}")
        if v is None:
            out[k] = None
        elif k == "role":
            out[k] = _one(v, k, ROLES)
        elif k == "experience":
            out[k] = _one(v, k, EXPERIENCE)
        elif k == "machine_type":
            out[k] = _one(v, k, MACHINE_TYPES)
        elif k == "controller":
            out[k] = _one(v, k, CONTROLLERS)
        elif k == "controller_other":
            out[k] = _text(v, k, MAX_OTHER)
        elif k == "probing":
            out[k] = _many(v, k, PROBING)
        elif k == "instruments":
            out[k] = _many(v, k, INSTRUMENTS)
        elif k == "machine_model":
            out[k] = _text(v, k, MAX_OTHER)
        elif k == "materials":
            out[k] = _many(v, k, MATERIALS)
        elif k == "tolerance_mm":
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0.001 <= v <= 5:
                raise TesterError("tolerance_mm: a number of mm, 0.001 to 5")
            out[k] = float(v)
        elif k == "tolerance_unsure":   # "Not sure yet" on the accuracy question
            if not isinstance(v, bool):
                raise TesterError("tolerance_unsure: true or false")
            out[k] = v
        elif k == "problem":
            out[k] = _text(v, k, MAX_PROBLEM)
    return out


def load_intake(app) -> dict:
    data = _read_json(folder(app) / "intake.json", {})
    return {k: data.get(k) for k in INTAKE_FIELDS} | {"updated": data.get("updated")}


def update_intake(app, patch) -> dict:
    p = validate_intake(patch)
    with _LOCK:
        cur = load_intake(app)
        nxt = {**cur, **p, "updated": time.strftime("%Y-%m-%dT%H:%M:%S")}
        write_json(folder(app) / "intake.json", nxt)
    from . import telemetry
    telemetry.note_intake(app, nxt)
    return nxt


def answered(intake: dict) -> int:
    return sum(1 for k in INTAKE_FIELDS if intake.get(k) not in (None, "", [], False))


# ---------------------------------------------------------------- sharing + consent
def load_sharing(app) -> dict:
    d = _read_json(folder(app) / "sharing.json", {})
    consent_at = d.get("consent_at") if d.get("consent_version") == CONSENT_VERSION else None
    proposed = is_tester_build()
    return {"on": bool(d.get("on", proposed)) if consent_at else proposed, "consent_at": consent_at,
            "consent_version": CONSENT_VERSION, "proposed": proposed}


def set_sharing(app, on) -> dict:
    """The person's choice, from the consent step or the Settings switch. It records consent."""
    if not isinstance(on, bool):
        raise TesterError("on: true or false")
    with _LOCK:
        write_json(folder(app) / "sharing.json", {"on": on, "consent_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                                  "consent_version": CONSENT_VERSION})
        if on:
            install_id(app)
    return load_sharing(app)


def may_send(app) -> bool:
    s = load_sharing(app)
    return bool(s["consent_at"] and s["on"])


def install_id(app, create: bool = True) -> str | None:
    """Random, stored in the data root, never derived from the person or the computer."""
    p = folder(app) / "install_id"
    try:
        v = p.read_text().strip()
        if 16 <= len(v) <= 64:
            return v
    except OSError:
        pass
    if not create:
        return None
    v = secrets.token_urlsafe(16)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(v + "\n")
    return v


def public(app) -> dict:
    sh = load_sharing(app)
    return {"build": "tester" if is_tester_build() else "public", "intake": load_intake(app),
            "sharing": sh, "install_id": install_id(app, create=False), "notice_url": NOTICE_URL}
