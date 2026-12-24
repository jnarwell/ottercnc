"""Learning a Haas VMC: typical values from Haas spec sheets, and what the control says on connect.

Templates: a Haas VF-series machine is kind "mill" whose priors come from the model's spec
sheet, confidence "default" (shown as Typical value), each naming its source. A value read from
the control replaces them.

Learn on connect (learn_on_connect): identity, software version, travels, max rpm, the tool
table and work offsets, read through the read-only adapter. Profile params get source
"read from the control (...)" and the date; the full read, with its timestamp, is kept in
machines/<id>/control.json (tool table and offsets are not profile params). One history line per
changed key, as every profile change.

Analyses haas_control and haas_passive (registered into learn.analyses.ANALYSES) are the same
reads as Learn tests, so the programme shows them done.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path

from learn import profile as P

READ_SOURCE = "read from the control"

# Spec-sheet priors. Sources: Haas VF-2 page and VF-series brochure (haascnc.com, read
# 2026-12-21: 30 x 16 x 20 in travel, 8100 rpm, 30 hp / 22.4 kW, 1000 ipm rapids, 650 ipm max
# cutting); VF-2 machine layout drawing (1/17/2023). VF-4 travels: 50 x 20 x 25 in, as its own
# control reports them (MTConnect linear limits on a VF-4, REL-100.20). Typical values only.
_HAAS_SHEET = "Haas VF-series spec sheet (haascnc.com), typical"
# VF-1 and VF-3 from Haas Automation UK's pages (haas.co.uk/machines/vf-1/, /vf-3/, read 2026-12-24):
# 20 x 16 x 20 in and 40 x 20 x 25 in, the same 8100 rpm 30 hp spindle, rapids and max cutting feed.
VF_SPECS: dict[str, dict] = {
    "VF-1": {"travel_mm": (508.0, 406.0, 508.0), "max_rpm": 8100.0, "power_w": 22400.0,
             "rapid_mm_min": 25400.0, "cut_mm_min": 16510.0, "pockets": 20, "taper": "40 taper (CT or BT)"},
    "VF-3": {"travel_mm": (1016.0, 508.0, 635.0), "max_rpm": 8100.0, "power_w": 22400.0,
             "rapid_mm_min": 25400.0, "cut_mm_min": 16510.0, "pockets": 20, "taper": "40 taper (CT or BT)"},
    "VF-2": {"travel_mm": (762.0, 406.0, 508.0), "max_rpm": 8100.0, "power_w": 22400.0,
             "rapid_mm_min": 25400.0, "cut_mm_min": 16510.0, "pockets": 20, "taper": "40 taper (CT or BT)"},
    "VF-4": {"travel_mm": (1270.0, 508.0, 635.0), "max_rpm": 8100.0, "power_w": 22400.0,
             "rapid_mm_min": 25400.0, "cut_mm_min": 16510.0, "pockets": 20, "taper": "40 taper (CT or BT)"},
}


def model_key(model: str) -> str | None:
    """'VF2D', 'VF-2SS', 'VF-2' -> 'VF-2'; None if not a VF model in the table."""
    m = re.match(r"^VF-?(\d+)", str(model or "").upper().strip())
    if not m:
        return None
    k = f"VF-{m.group(1)}"
    return k if k in VF_SPECS else None


def vf_template(model: str | None, date: str | None = None) -> dict[str, dict]:
    """Profile params from the spec sheet (confidence default). Unknown model: VF-2 values,
    said so in the source."""
    key = model_key(model or "") or "VF-2"
    s = VF_SPECS[key]
    src = f"{_HAAS_SHEET}: {key}" + ("" if model_key(model or "") else f" (model {model or '?'} not in the table)")
    d = date or P.today()
    out = {}
    for a, v in zip("xyz", s["travel_mm"]):
        out[f"travel_{a}_mm"] = P.make_param(f"travel_{a}_mm", v, confidence="default", source=src, date=d)
        out[f"max_rate_{a}_mm_min"] = P.make_param(f"max_rate_{a}_mm_min", s["rapid_mm_min"], confidence="default",
                                                   source=src, date=d)
    out["spindle_max_rpm"] = P.make_param("spindle_max_rpm", s["max_rpm"], confidence="default", source=src, date=d)
    out["spindle_power_w"] = P.make_param("spindle_power_w", s["power_w"], confidence="default", source=src, date=d)
    return out


# Typical values for a servo VMC where the spec sheet is silent, each with where it comes from.
# Confidence "default": the planner keeps wide margins on them until Learn measures this machine.
_STIFF_SRC = ("Rosjordet and Hovland 2019, Methods for Experimentally Determining Stiffness of a Multi-Axis "
              "Machining Centre, Modeling Identification and Control 40(1) 11-25, doi:10.4173/mic.2019.1.2, "
              "Table 7: a mid-range 3-axis machining centre, tool to table, lowest of the {a} readings "
              "{v:g} N/um; typical for a VMC, not this machine")
_REV_SRC = ("Bojanic, Jovicic and Zeljkovic 2015, Determination of accuracy of positioning CNC machine tools, "
            "Annals of the Faculty of Engineering Hunedoara 13(3), Tables 5-6: ISO 230-2 reversal "
            "value B on the {a} axis of a milling machining centre (FM 38, Sinumerik 840D), {v:g} um; typical for a servo VMC, "
            "not this machine")
_RES_SRC = ("Haas Setting 9 (Dimensioning): programmed units to 0.0001 in or 0.001 mm "
            "(haascnc.com/service/codes-settings.type=setting.machine=mill.value=S9.html); the program's "
            "resolution, the finest step a Haas program can ask for")
_FEED_SRC = "https://www.haas.co.uk/machines/vf-2/ FEEDRATES Max Cutting 650 in/min / 16.5 m/min"
VMC_TYPICAL = {
    "stiffness_x_n_per_mm": (14800.0, _STIFF_SRC.format(a="x", v=14.8)),
    "stiffness_y_n_per_mm": (18400.0, _STIFF_SRC.format(a="y", v=18.4)),
    "lost_motion_x_um": (2.2, _REV_SRC.format(a="X", v=2.2)),
    "lost_motion_y_um": (7.26, _REV_SRC.format(a="Y", v=7.26)),
    "steps_per_mm_x": (1000.0, _RES_SRC),
    "steps_per_mm_y": (1000.0, _RES_SRC),
    "steps_per_mm_z": (1000.0, _RES_SRC),
}


def vmc_typical(model: str | None, date: str | None = None) -> dict[str, dict]:
    """The servo-VMC values above, plus the model's max cutting feed as the feed cap plans respect
    (a router's runner cap; on a Haas the control's own limit)."""
    d = date or P.today()
    out = {k: P.make_param(k, v, confidence="default", source=src, date=d) for k, (v, src) in VMC_TYPICAL.items()}
    key = model_key(model or "") or "VF-2"
    cut = VF_SPECS[key]["cut_mm_min"]
    src = _FEED_SRC if key == "VF-2" else f"{_HAAS_SHEET}: {key} max cutting feed"
    for k in ("runner_feed_cap_xy_mm_min", "runner_feed_cap_z_mm_min"):
        out[k] = P.make_param(k, cut, confidence="estimated", source=src, date=d)
    return out


_MIGRATING: set[tuple[str, str]] = set()


def _is_template(p: dict | None, t: dict | None) -> bool:
    """A param still holding the kind's template value: nobody (person, Learn, the control) set it."""
    if p is None:
        return True  # an older profile without the key reads as the template (profile.upgrade_profile)
    return (isinstance(p, dict) and isinstance(t, dict) and p.get("source") == "template"
            and p.get("confidence") == "default" and p.get("value") == t.get("value"))


def migrate_template(machine_id: str, root: Path | None = None) -> list[str]:
    """A Haas VF profile that still holds the mill template's stiffness, lost motion, resolution or
    feed cap (a library Haas added before those values were applied on add) gets the cited servo-VMC
    values (vmc_typical) for exactly those keys, written with one history line each. A value with any
    other source (the person's, Learn's, the control's) is never touched. Returns the keys changed;
    run on every load, it changes nothing the second time."""
    guard = (str(root), machine_id)
    if guard in _MIGRATING:
        return []
    try:
        data = json.loads((P.machine_dir(machine_id, root) / "profile.json").read_text())
    except (OSError, ValueError, P.ProfileError):
        return []
    if not isinstance(data, dict) or data.get("kind") != "mill" or not str(data.get("controller") or "").lower().startswith("haas"):
        return []
    m = re.search(r"VF-?\d+", f"{data.get('name', '')} {data.get('id', '')}".upper())
    model = model_key(m.group(0)) if m else None
    if model is None:
        return []
    tmpl, params = P.template("mill"), data.get("params") or {}
    new = {k: v for k, v in vmc_typical(model).items() if _is_template(params.get(k), tmpl.get(k))}
    if not new:
        return []
    _MIGRATING.add(guard)
    try:
        P.apply_update(machine_id, new, {"event": "servo-VMC typical values", "model": model,
                                         "source": "learn.haas_learn.VMC_TYPICAL, in place of template values only"},
                       "studio", root)
    finally:
        _MIGRATING.discard(guard)
    return sorted(new)


PRESETS = Path(__file__).resolve().parents[1] / "studioapi" / "library"


def preset_params(model: str | None) -> dict[str, dict] | None:
    """The shipped preset's params when the control identifies as a model with one (haas-vf-2.json
    for a VF-2), else None. Its template-only rows are left out: the mill template has them."""
    key = model_key(model or "")
    if not key:
        return None
    from studioapi import configure as CF   # haas-vf-2.json carries VF-1 to VF-4 as its sizes
    want = f"haas-{key.lower()}"
    for f in sorted(PRESETS.glob("haas-*.json")):
        try:
            d = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        size = next((o for a in CF.axes_of(d) if a["key"] == "size" for o in a["options"] if o.get("id") == want), None)
        if size is not None:
            params = CF.resolve(d, {"size": size["value"]})["file"]["profile"]["params"]
        elif d["profile"]["id"] == want:
            params = d["profile"]["params"]
        else:
            continue
        return {k: v for k, v in params.items() if v.get("source") != "template" and k in P.KEYS}
    return None


def control_path(machine_id: str, root: Path | None = None) -> Path:
    return P.machine_dir(machine_id, root) / "control.json"


def load_control(machine_id: str, root: Path | None = None) -> dict | None:
    p = control_path(machine_id, root)
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None


def read_control(reader, with_raw: bool = False) -> dict:
    """Everything the control tells us in the first minute, with when. reader: controllers.haas.HaasReader.
    Identity (model, serial, software, control generation), options and data items come from the
    control itself (controllers.haas_discover); nobody is asked for them. with_raw: also the exact
    replies, under "raw" (for the capture; not kept in control.json)."""
    found = reader.probe()
    if not found.ok:
        raise RuntimeError(found.message(reader.host))
    disc = reader.discover()
    out = {"source": READ_SOURCE, "read_at": dt.datetime.now().isoformat(timespec="seconds"),
           "host": reader.host, "ports": {"mtconnect": reader.mtc_port, "mdc": reader.mdc_port},
           "services": {"mtconnect": found.mtconnect, "mdc": found.mdc},
           "identity": disc["identity"], "generation": disc["generation"], "options": disc["options"],
           "data_items": disc["data_items"], "formats": disc["formats"], "control": disc.get("control") or {},
           "units": reader.units(), "travel_mm": reader.travel_mm(),
           "max_rpm": reader.max_rpm(),
           "tool_table": {str(k): v for k, v in reader.tool_table().items()},
           "work_offsets": reader.work_offsets(), "units_source": reader.units_source}
    return {**out, "raw": disc["raw"]} if with_raw else out


def controller_label(read: dict) -> str:
    """'Haas NGC 100.24.000.1012', from what the control said (generation and software)."""
    ident = read.get("identity") or {}
    gen = (read.get("generation") or {}).get("generation") or ident.get("generation") or ""
    return " ".join(x for x in ("Haas", gen if gen != "unknown" else "", ident.get("software", "")) if x)


def params_from_read(read: dict) -> dict[str, dict]:
    """Profile params the read fills. Travel is the soft-limit span (estimated, as for LinuxCNC);
    max rpm is what the control enforces (measured)."""
    d = str(read.get("read_at", ""))[:10] or P.today()
    via = "+".join(k for k, v in (read.get("services") or {}).items() if v) or "?"
    src = f"{READ_SOURCE} ({via}, {read.get('read_at', '')})"
    out = {}
    for a, v in (read.get("travel_mm") or {}).items():
        if isinstance(v, (int, float)) and v > 0:
            out[f"travel_{a}_mm"] = P.make_param(f"travel_{a}_mm", float(v), confidence="estimated", source=src, date=d)
    if read.get("max_rpm"):
        out["spindle_max_rpm"] = P.make_param("spindle_max_rpm", float(read["max_rpm"]), confidence="measured",
                                              sigma=0.0, source=src, date=d)
    return out


def learn_on_connect(machine_id: str, reader, root: Path | None = None, actor: str = "haas") -> dict:
    """Read the control and write it down: control.json (full read), profile params and the
    controller line, history; the first time, the raw replies too (controllers.haas_capture)."""
    from controllers import haas as H
    from controllers import haas_capture as HC
    read = read_control(reader)
    P.write_json(control_path(machine_id, root), read)
    new = params_from_read(read)
    cur = P.load_profile(machine_id, root)["params"]
    # a value the control reports again, unchanged, is no news: no history row per reconnect (hunt2 haas m7)
    def same(k: str, v: dict) -> bool:
        c = cur.get(k) or {}
        return (c.get("value") == v["value"] and c.get("confidence") == v["confidence"]
                and str(c.get("source") or "").startswith(READ_SOURCE))
    new = {k: v for k, v in new.items() if not same(k, v)}
    ev = {"event": "learned on connect", "from": READ_SOURCE, "read_at": read["read_at"], "host": read["host"]}
    if new:
        P.apply_update(machine_id, new, ev, actor, root)
    _set_controller(machine_id, controller_label(read), ev, actor, root)
    try:
        cap = HC.save_once(machine_id, "connect", lambda: H.capture_with(reader), root)
    except (OSError, RuntimeError, ValueError) as exc:  # a capture never blocks learning
        cap, read = None, {**read, "capture_error": str(exc)}
    from learn import programme as PG
    st = PG.load_state(machine_id, root)
    PG.save_state({**st, "tests": {**st["tests"], "haas-control": {
        "status": "done", "date": read["read_at"][:10], "session": "connect"}}}, root)
    return {"read": read, "profile_keys": sorted(new), "capture": str(cap) if cap else None}


def _set_controller(machine_id: str, label: str, ev: dict, actor: str, root: Path | None) -> None:
    """The profile's controller line, as the control reports it (one history row when it changes)."""
    prof = P.load_profile(machine_id, root)
    if not label or prof.get("controller") == label:
        return
    P.save_profile({**prof, "controller": label}, root)
    P.append_history(machine_id, {"key": None, "before": None, "after": None, "actor": actor,
                                  "evidence": {**ev, "event": "controller read from the control",
                                               "before": prof.get("controller"), "after": label}}, root)


def create_haas_machine(machine_id: str, name: str, model: str, software: str, root: Path | None = None,
                        actor: str = "user", generation: str = "") -> dict:
    """A new kind-"mill" profile with the VF-series priors on top of the mill template. model,
    software and generation are what the control reported (never asked of the person)."""
    label = controller_label({"identity": {"software": software}, "generation": {"generation": generation}})
    P.create_machine(machine_id, name, "mill", label, root, actor=actor)
    preset = preset_params(model)
    base = preset if preset is not None else vf_template(model)
    src = f"studioapi/library preset for {model_key(model)}" if preset is not None else _HAAS_SHEET
    return P.apply_update(machine_id, {**base, **vmc_typical(model)},
                          {"event": "Haas VF template", "model": model, "source": src}, actor, root)


# ---- analyses (learn.analyses contract: (result, ctx) -> [proposal])
def haas_control(result: dict, ctx: dict) -> list[dict]:
    from learn.analyses import NoData, _prop
    read = result.get("read")
    if not read:
        raise NoData("nothing read from the control")
    out = [_prop(k, p["value"], {**ctx, "source": p["source"]}, sigma=p["sigma"], confidence=p["confidence"],
                 note=READ_SOURCE) for k, p in params_from_read(read).items()]
    if not out:
        raise NoData("the control reported no travel or spindle limit (MTConnect off?)")
    return out


def haas_passive(result: dict, ctx: dict) -> list[dict]:
    from learn.analyses import NoData, _prop
    fit = result.get("fit") or {}
    kmap = {k: v["kc_n_mm2"] for k, v in fit.items() if v.get("confidence") in ("medium", "high")}
    if not kmap:
        raise NoData(passive_why(fit))
    n = sum(fit[k]["n"] for k in kmap)
    sigma = max(float(fit[k].get("sigma_n_mm2") or 0.0) for k in kmap)  # as the passive write keeps it (haas N7)
    return [_prop("cut_force_k_n_per_mm2", kmap, ctx, sigma=sigma, confidence="estimated",
                  note=f"spindle load against the known cut, {n} samples")]


def passive_why(fit: dict) -> str:
    """Why the spindle load gives nothing yet, honestly: too few cuts seen (run more programs), or
    cuts too light for the spindle to feel (more of the same never helps: hunt2 haas N6)."""
    if not fit:
        return ("OtterCNC has not seen a program it wrote cutting on this Haas yet: run one of its programs, "
                "then read again")
    light = {k: v for k, v in fit.items() if v.get("too_light")}
    if light and len(light) == len(fit):
        worst = max(light.values(), key=lambda v: v.get("n", 0))
        cuts = ", ".join(k.replace("|", " with ") for k in light)
        return (f"the cuts seen so far ({cuts}, {sum(v['n'] for v in light.values())} samples) load the spindle only "
                f"{worst.get('signal_pct', 0):.1f} % above idle: too light for the spindle load to show the cutting "
                "force. More of the same cuts will not change that. It needs heavier cuts (a wider or deeper pass, "
                "a larger tool); until then, abort this test")
    n = sum(int(v.get("n") or 0) for v in fit.values())
    return f"not enough cutting yet ({n} samples): run more of OtterCNC's programs on this Haas, then read again"


ANALYSES = {"haas_control": haas_control, "haas_passive": haas_passive}


def _register() -> None:
    from learn import analyses
    analyses.ANALYSES.update(ANALYSES)
