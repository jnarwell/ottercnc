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
VF_SPECS: dict[str, dict] = {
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


def control_path(machine_id: str, root: Path | None = None) -> Path:
    return P.machine_dir(machine_id, root) / "control.json"


def load_control(machine_id: str, root: Path | None = None) -> dict | None:
    p = control_path(machine_id, root)
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None


def read_control(reader) -> dict:
    """Everything the control tells us in the first minute, with when. reader: controllers.haas.HaasReader."""
    found = reader.probe()
    if not found.ok:
        raise RuntimeError(found.message(reader.host))
    ident = reader.identity()
    return {"source": READ_SOURCE, "read_at": dt.datetime.now().isoformat(timespec="seconds"),
            "host": reader.host, "ports": {"mtconnect": reader.mtc_port, "mdc": reader.mdc_port},
            "services": {"mtconnect": found.mtconnect, "mdc": found.mdc},
            "identity": ident, "units": reader.units(), "travel_mm": reader.travel_mm(),
            "max_rpm": reader.max_rpm(),
            "tool_table": {str(k): v for k, v in reader.tool_table().items()},
            "work_offsets": reader.work_offsets()}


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
    """Read the control and write it down: control.json (full read), profile params, history."""
    read = read_control(reader)
    P.write_json(control_path(machine_id, root), read)
    new = params_from_read(read)
    if new:
        P.apply_update(machine_id, new, {"event": "learned on connect", "from": READ_SOURCE,
                                         "read_at": read["read_at"], "host": read["host"]}, actor, root)
    from learn import programme as PG
    st = PG.load_state(machine_id, root)
    PG.save_state({**st, "tests": {**st["tests"], "haas-control": {
        "status": "done", "date": read["read_at"][:10], "session": "connect"}}}, root)
    return {"read": read, "profile_keys": sorted(new)}


def create_haas_machine(machine_id: str, name: str, model: str, software: str, root: Path | None = None,
                        actor: str = "user") -> dict:
    """A new kind-"mill" profile with the VF-series priors on top of the mill template."""
    P.create_machine(machine_id, name, "mill", f"Haas NGC {software}".strip(), root, actor=actor)
    return P.apply_update(machine_id, vf_template(model), {"event": "Haas VF template", "model": model,
                                                           "source": _HAAS_SHEET}, actor, root)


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
        raise NoData("not enough cutting yet: spindle load needs more of your programs' cuts")
    n = sum(fit[k]["n"] for k in kmap)
    return [_prop("cut_force_k_n_per_mm2", kmap, ctx, confidence="estimated",
                  note=f"spindle load against the known cut, {n} samples")]


ANALYSES = {"haas_control": haas_control, "haas_passive": haas_passive}


def _register() -> None:
    from learn import analyses
    analyses.ANALYSES.update(ANALYSES)
