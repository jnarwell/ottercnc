"""A machine profile read as the simulator's input: SimSpec.

Input: a preset in studioapi/library/<id>.json, or one of its configure options (an option's id,
e.g. haas-vf-3, takes the preset's file with the option's params on top). The `sim` block
(docs/machines/PROCESS.md) is read from the file's top level, or from inside "profile", and an
option may carry its own `sim` keys over the preset's.

Precedence for every number, highest first:
  0. a configure option's own sourced params (its travel, for a size option), over the base machine's
     controller settings (those are the base machine's);
  1. this project's own fitted model for that machine (FITTED: measured on the owner's Shapeoko),
     taken whole: it is the belt model's instance for that machine;
  2. the profile's sim block (sim.controller.settings $100-$132, then sim.axes {"accel_x_mm_s2":
     {value, unit, source, kind}, ...} for a control with no $ settings, sim.errors, ...), each
     with its source;
  3. the profile's params that carry a source (confidence other than "default": the library's
     template defaults are not measurements and are skipped);
  4. the drive and motor type's typical value (drives.TYPICAL), marked kind "typical".
Every term the spec ends up with is listed in `provenance` with where it came from.
"""
from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parent
LIBRARY = TOOLS / "studioapi" / "library"
MODELS = TOOLS / "models"
# this project's own fitted models, by preset id: measured on the owner's machine (models/*.json sources)
FITTED = {"shapeoko-4-xl": "shapeoko4xl.json"}
DEFAULT_ID = "shapeoko-4-xl"  # `gserve --sim` alone: the fitted Shapeoko 4 XL bench, as before
AXES = "XYZ"

FAMILIES_BY_TEXT = (  # controller family from the profile's controller text, when there is no sim.controller
    (r"grbl\s*hal", "grblhal"), (r"fluidnc", "fluidnc"), (r"haas", "haas_ngc"),
    (r"pathpilot|linuxcnc", "linuxcnc"), (r"redline|realtime cnc|rts-x", "rtsx"),
    (r"grbl", "grbl11"),
)


class SpecError(ValueError):
    pass


@dataclass
class SimSpec:
    id: str
    name: str
    kind: str  # router | mill
    controller_text: str
    family: str  # grbl11 | grblhal | fluidnc | haas_ngc | linuxcnc | ...
    travel: dict  # {"X": mm, "Y": mm, "Z": mm}
    axes: dict  # {"X": {"steps_per_mm", "max_rate_mm_min", "accel_mm_s2"}, ...}
    junction_deviation_mm: float
    drive: dict  # {"X": "belt", "Y": ..., "Z": ..., "motors": "stepper_open", "motors_by_axis": {...}}
    controller: dict  # the sim.controller block (settings, rx_buffer, planner_blocks, source)
    spindle: dict
    bed: dict
    tool_changer: dict | None
    rotary: dict | None
    errors: dict  # sim.errors as given
    model3d: str
    fitted: str | None  # models/<file> when this project has a fitted model for the machine
    file: str  # the library file it came from
    params: dict = field(default_factory=dict)  # the profile's params (value + source each)
    provenance: list = field(default_factory=list)  # [{"term", "value", "unit", "source", "kind"}]
    notes: list = field(default_factory=list)
    options: list = field(default_factory=list)  # the sim.options fitted (an ATC, a rotary, another controller)
    declared_missing: list = field(default_factory=list)  # sim.missing: what the machine's agent looked for and did not find
    assumptions: dict = field(default_factory=dict)  # sim.assumptions: the controller simulator's stated choices
    option_of: str | None = None  # the base preset's id when this is one of its configure options (a size)
    unmodelled: list = field(default_factory=list)  # sim.errors entries the motion model has no term for (build.py)

    def public(self) -> dict:
        """What the API shows about the simulated machine."""
        return {"id": self.id, "name": self.name, "kind": self.kind, "controller": self.controller_text,
                "family": self.family, "travel": self.travel, "drive": self.drive, "model3d": self.model3d,
                "spindle": self.spindle, "bed": self.bed, "tool_changer": self.tool_changer,
                "rotary": self.rotary, "fitted": self.fitted, "options": list(self.options), "notes": list(self.notes)}


# ---------------------------------------------------------------- the library
def _files() -> list[Path]:
    return sorted(LIBRARY.glob("*.json"))


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _options(d: dict) -> list[dict]:
    out = []
    for ax in (d.get("configure") or {}).get("axes") or []:
        for o in ax.get("options") or []:
            if o.get("id"):
                out.append(o)
    return out


def presets() -> list[dict]:
    """Every machine the simulator can be built as: each library preset and each configure option
    that names a machine id. [{"id", "name", "kind", "file", "option"}]"""
    seen, out = set(), []
    for f in _files():
        d = _load(f)
        p = d.get("profile") or {}
        pid = p.get("id") or f.stem
        if pid not in seen:
            seen.add(pid)
            out.append({"id": pid, "name": p.get("name") or pid, "kind": p.get("kind") or "router",
                        "file": f.name, "option": None})
        for o in _options(d):
            if o["id"] in seen:
                continue
            seen.add(o["id"])
            out.append({"id": o["id"], "name": o.get("name") or o["id"], "kind": p.get("kind") or "router",
                        "file": f.name, "option": o["id"]})
    return out


def _find(mid: str) -> tuple[dict, dict | None, Path]:
    for f in _files():
        d = _load(f)
        p = d.get("profile") or {}
        if (p.get("id") or f.stem) == mid:
            return d, None, f
    for f in _files():
        d = _load(f)
        for o in _options(d):
            if o["id"] == mid:
                return d, o, f
    raise SpecError(f"no machine preset {mid!r}: one of {', '.join(x['id'] for x in presets())}")


def _sim_block(d: dict, option: dict | None) -> dict:
    sim = copy.deepcopy(d.get("sim") or (d.get("profile") or {}).get("sim") or {})
    if option and isinstance(option.get("sim"), dict):
        sim.update(copy.deepcopy(option["sim"]))
    return sim


def _param(params: dict, key: str):
    """A profile param's value when it carries a source (not the library template's default)."""
    p = params.get(key)
    if not isinstance(p, dict) or p.get("value") is None:
        return None, None
    if p.get("confidence") == "default" or p.get("source") in (None, "", "template"):
        return None, None
    return p["value"], p


def family_of(text: str) -> str | None:
    t = (text or "").lower()
    for pat, fam in FAMILIES_BY_TEXT:
        if re.search(pat, t):
            return fam
    return None


# ---------------------------------------------------------------- the spec
def sim_options(mid: str | None = None) -> dict:
    """The add-ons a machine can be simulated with (sim.options: {name: partial sim block, e.g.
    {"tool_changer": {...}} for an ATC, {"rotary": {...}} for a 4th axis})."""
    d, option, _ = _find(mid or DEFAULT_ID)
    return dict(_sim_block(d, option).get("options") or {})


def spec_for(mid: str | None = None, options: list[str] | None = None) -> SimSpec:
    """The simulated machine for a preset (or option) id; None: the default (the fitted Shapeoko).
    options: names from sim.options to fit (an ATC, a rotary), each a partial sim block on top."""
    mid = mid or DEFAULT_ID
    d, option, path = _find(mid)
    prof = d.get("profile") or {}
    params = copy.deepcopy(prof.get("params") or {})
    if option:
        for k, v in (option.get("params") or {}).items():
            params[k] = {**params.get(k, {}), **v} if isinstance(v, dict) else v
    sim = _sim_block(d, option)
    avail = sim.get("options") or {}
    for name in options or ():
        if name not in avail:
            raise SpecError(f"{mid} has no simulated option {name!r}: {', '.join(avail) or 'none'}")
        sim.update(copy.deepcopy(avail[name]))
    kind = prof.get("kind") or "router"
    prov: list[dict] = []
    notes: list[str] = []

    def note(term: str, value, unit: str, source: str, kind_: str) -> None:
        prov.append({"term": term, "value": value, "unit": unit, "source": source, "kind": kind_})

    fitted = FITTED.get(mid)
    fit = _load(MODELS / fitted) if fitted else None

    # travel, steps, rates, accelerations: fitted model > sim.controller.settings ($130.. etc.) > sourced params
    ctl = dict(sim.get("controller") or {})
    settings = {str(k): v for k, v in (ctl.get("settings") or {}).items()}
    travel, axes = {}, {}
    for i, a in enumerate(AXES):
        al = a.lower()
        row = {}
        for key, dollar, pkey, unit in (("travel_mm", 130 + i, f"travel_{al}_mm", "mm"),
                                        ("steps_per_mm", 100 + i, f"steps_per_mm_{al}", "steps/mm"),
                                        ("max_rate_mm_min", 110 + i, f"max_rate_{al}_mm_min", "mm/min"),
                                        ("accel_mm_s2", 120 + i, f"accel_{al}_mm_s2", "mm/s^2")):
            if fit is not None:
                ax = next(x for x in fit["axes"] if x["name"] == a)
                row[key] = float(ax[key])
                note(f"{a}.{key}", row[key], unit, f"models/{fitted}: {fit['sources'].get('controller', '')}", "measured")
                continue
            ov = (option.get("params") or {}).get(pkey) if option and not (option.get("sim") or {}).get("controller") else None
            if isinstance(ov, dict) and ov.get("value") is not None and ov.get("source") not in (None, "", "template"):
                # a configure option's own number (its size) beats the base machine's controller settings
                row[key] = float(ov["value"])
                note(f"{a}.{key}", row[key], unit, str(ov["source"]), ov.get("confidence") or "estimated")
                continue
            sv = settings.get(f"${dollar}", settings.get(str(dollar)))
            if key == "travel_mm" and ctl.get("travel_from_params"):
                sv = None  # the board's $130-$132 are the sender's soft travel (Carbide), not the machine's
            if isinstance(sv, dict):  # {"value", "source", ...}: a control's own setting with its source
                sv = sv.get("value")
            if sv is not None:
                row[key] = float(sv)
                note(f"{a}.{key}", row[key], unit, ctl.get("source") or "sim.controller.settings", "vendor")
                continue
            ax = (sim.get("axes") or {}).get(pkey)
            if isinstance(ax, dict) and ax.get("value") is not None:
                row[key] = float(ax["value"])
                note(f"{a}.{key}", row[key], ax.get("unit") or unit, str(ax.get("source") or "sim.axes"),
                     ax.get("kind") or "vendor")
                continue
            v, p = _param(params, pkey)
            if v is not None:
                row[key] = float(v)
                note(f"{a}.{key}", row[key], unit, str(p.get("source")), p.get("confidence") or "estimated")
                continue
            raw = params.get(pkey) or {}
            if raw.get("value") is not None:  # only the template default exists: used, and said so
                row[key] = float(raw["value"])
                note(f"{a}.{key}", row[key], unit, "library template default (no source)", "default")
                notes.append(f"{a} {key} is the library's template default, not a sourced value")
                continue
            raise SpecError(f"{mid}: no {pkey} in the preset and no sim.controller setting ${dollar}")
        travel[a] = row.pop("travel_mm")
        axes[a] = row
    jd = float(fit["junction_deviation_mm"]) if fit else float(settings.get("$11", settings.get("11", 0.01)))
    note("junction_deviation_mm", jd, "mm",
         f"models/{fitted}" if fit else (ctl.get("source") if ("$11" in settings or "11" in settings)
                                         else "Grbl default $11=0.010 (gnea/grbl defaults.h DEFAULT_JUNCTION_DEVIATION)"),
         "measured" if fit else ("vendor" if ("$11" in settings or "11" in settings) else "typical"))

    family = (ctl.get("family") or family_of(prof.get("controller", "")) or "grbl11")
    if not ctl.get("family"):
        notes.append(f"controller family {family!r} read from the profile's controller text "
                     f"({prof.get('controller', '')!r}); no sim.controller block")

    drive = dict(sim.get("drive") or {})
    if not drive:
        if fit is not None or kind == "router":
            drive = {"X": "belt", "Y": "belt", "Z": "lead_screw", "motors": "stepper_open"}
        else:
            drive = {"X": "ball_screw", "Y": "ball_screw", "Z": "ball_screw", "motors": "servo"}
        drive["notes"] = "assumed from the machine kind: the preset has no sim.drive block"
        notes.append(drive["notes"])
    for a in AXES:
        drive.setdefault(a, "ball_screw" if kind == "mill" else "belt")
    drive.setdefault("motors", "servo" if kind == "mill" else "stepper_open")

    spindle = dict(sim.get("spindle") or {})
    if not spindle:
        rpm_max, p = _param(params, "spindle_max_rpm")
        spindle = {"kind": "spindle" if kind == "mill" else "router",
                   "rpm": [0, rpm_max] if rpm_max else None, "source": (p or {}).get("source")}
    tc = sim.get("tool_changer")
    need = tc.get("requires_spindle") if isinstance(tc, dict) else None
    if need:  # an add-on changer that only fits another spindle: the simulator fits that spindle, and says so
        was = spindle.get("name") or spindle.get("kind") or "the preset's spindle"
        spindle = dict(need) if isinstance(need, dict) else {"name": str(need)}
        notes.append(f"the tool changer needs {spindle.get('name') or spindle.get('kind') or 'another spindle'}: "
                     f"the simulator uses it instead of {was}")
    bed = dict(sim.get("bed") or {})
    bed.setdefault("kind", "t_slot_table" if kind == "mill" else "slats")
    rotary = _rotary(sim.get("rotary"), note, notes)
    return SimSpec(id=mid, name=prof.get("name") if not option else (option.get("name") or mid), kind=kind,
                   controller_text=prof.get("controller", ""), family=family, travel=travel, axes=axes,
                   junction_deviation_mm=jd, drive=drive, controller=ctl, spindle=spindle, bed=bed,
                   tool_changer=sim.get("tool_changer"), rotary=rotary, errors=dict(sim.get("errors") or {}),
                   model3d=str(sim.get("model3d") or prof.get("id") or mid), fitted=fitted, file=path.name, params=params,
                   provenance=prov, notes=notes, options=list(options or ()),
                   option_of=(prof.get("id") or path.stem) if option else None,
                   declared_missing=[str(m) for m in (sim.get("missing") or [])],
                   assumptions=dict(sim.get("assumptions") or {}))


# a rotary's rate when its profile publishes none: studio_bridge.fake_linuxcnc's own default (50 deg/s,
# 500 deg/s^2), the same number controllers/sim_linuxcnc.py falls back to; not a machine's number
ROTARY_FALLBACK = {"max_rate_deg_min": 3000.0, "accel_deg_s2": 500.0}


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _rotary(r, note, notes: list) -> dict | None:
    """The rotary block as the tooling layer reads it (max_rate_deg_min, accel_deg_s2, backlash_arcsec
    as numbers), every term with where it came from; the block's own keys are kept."""
    if not isinstance(r, dict):
        return None
    out = dict(r)
    src = str(r.get("source") or "sim.rotary")
    rate = _num(r.get("max_rate_deg_min"))
    if rate is None and _num(r.get("max_dps")) is not None:
        rate = _num(r["max_dps"]) * 60.0
    if rate is None and _num(r.get("max_vel_deg_s")) is not None:
        rate = _num(r["max_vel_deg_s"]) * 60.0
    if rate is None:
        rate = ROTARY_FALLBACK["max_rate_deg_min"]
        note("A.max_rate_deg_min", rate, "deg/min", "not published: studio_bridge fake_linuxcnc's default 50 deg/s", "default")
        notes.append("the rotary's speed is not published: the simulator uses 50 deg/s (a simulator default)")
    else:
        note("A.max_rate_deg_min", rate, "deg/min", src, "vendor")
    acc = _num(r.get("accel_deg_s2"))
    if acc is None:
        acc = ROTARY_FALLBACK["accel_deg_s2"]
        note("A.accel_deg_s2", acc, "deg/s^2", "not published: studio_bridge fake_linuxcnc's default 500 deg/s^2", "default")
    else:
        note("A.accel_deg_s2", acc, "deg/s^2", src, "vendor")
    bl = _num(r.get("backlash_arcsec"))
    if bl is None:
        if r.get("backlash_arcsec") is not None:
            out["backlash_arcsec_text"] = r["backlash_arcsec"]
            notes.append(f"rotary backlash {r['backlash_arcsec']!r} is a setting range, not a number: the simulator uses 0")
        bl = 0.0
        note("A.backlash_arcsec", bl, "arcsec", "not a published number (0)", "default")
    else:
        note("A.backlash_arcsec", bl, "arcsec", src, "vendor")
    out.update(max_rate_deg_min=rate, accel_deg_s2=acc, backlash_arcsec=bl)
    return out
