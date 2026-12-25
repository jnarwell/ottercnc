"""A machine model's configurations: most hobby and prosumer models come in several sizes, with a
choice of spindle or router, and with add-ons (a tool-length sensor, a touch probe). A library file
(studioapi/library/<key>.json) carries them in its envelope as "configure"; its "profile" is the
model's reference configuration (the one its id names), so a file without "configure" still loads
as one fixed preset.

    "configure": {
      "model": "Shapeoko 4", "sub": "Carbide 3D",
      "axes": [
        {"key": "size", "title": "Which size is it?", "line": "...", "picture": "footprint",
         "default": null,
         "options": [{"value": "xl", "title": "XL", "sub": "33 x 17.5 in",
                      "id": "shapeoko-4-xl", "name": "Shapeoko 4 XL (Carbide 3D, stock spec)", "short": "Shapeoko 4 XL",
                      "params": {"travel_x_mm": {"value": 838.2, "source": "https://... what it says"}, ...}}]},
        {"key": "spindle", "defaults_when": [{"when": {"size": ["ss"]}, "value": "12k"}]?,
         "options": [{"value": "ccr", "title": "...", "when": {"size": ["xl"]}?,
                      "params": {...}, "facts": [{"what": "collet", "value": "1/4 in", "source": "https://..."}]}]},
        {"key": "addons", "multi": true, ..., "options": [{"value": "bitsetter", "title": "BitSetter",
                      "probe": "bitsetter", "equipment": ["tool_sensor"]}, {"value": "none", "title": "None of these", "only": true}]}
      ]}

Choosing (resolve): every axis gets a value (a multi axis a list); an axis with one option, or a
default, needs no answer. Each option's params become the profile's values, confidence
"estimated" with their source. A key an axis owns (set by any of its options) that the chosen
option does not set goes back to the kind's template value, so changing from a router with a
published dial table to a VFD spindle does not keep the router's dial. facts are published figures
no profile key holds (minimum rpm, collet): they are shown and kept in the record, never planned on.

The machine keeps what was chosen in machines/<id>/configuration.json; changing it later (apply)
rewrites the values the configuration owns, except a value measured on this machine, which is kept
and named in the answer.
"""
from __future__ import annotations

import copy
import datetime as dt
import json
from pathlib import Path

from learn import profile as P

READ_DATE = "2026-12-24"   # when the configuration options' figures were read from their sources


class ConfigError(ValueError):
    pass


AXIS_LABELS = {"size": "Size", "spindle": "Spindle", "addons": "Add-ons"}

def axes_of(data: dict) -> list[dict]:
    c = data.get("configure") if isinstance(data, dict) else None
    return list(c.get("axes") or []) if isinstance(c, dict) else []


def _visible(opt: dict, choice: dict) -> bool:
    for k, allowed in (opt.get("when") or {}).items():
        if choice.get(k) not in allowed:
            return False
    return True


def default_for(axis: dict, choice: dict):
    """The axis's default given the answers so far: the first "defaults_when" entry whose when
    matches (a VF-2SS's standard spindle is the 12k), else "default"."""
    for d in axis.get("defaults_when") or []:
        if _visible(d, choice):
            return d["value"]
    return axis.get("default")


def options_for(axis: dict, choice: dict) -> list[dict]:
    """The axis's options given the answers so far (a spindle sold only on some sizes)."""
    return [o for o in axis["options"] if _visible(o, choice)]


def public(data: dict) -> dict | None:
    """What the setup pages need: each axis with its options, without the params."""
    c = data.get("configure") if isinstance(data, dict) else None
    if not isinstance(c, dict):
        return None
    keep = ("value", "title", "sub", "icon", "when", "only", "footprint_mm", "facts", "short")
    return {"model": c.get("model"), "sub": c.get("sub"), "line": c.get("line"),
            "axes": [{"key": a["key"], "title": a.get("title"), "line": a.get("line"), "multi": bool(a.get("multi")),
                      "picture": a.get("picture"), "default": a.get("default"),
                      "defaults_when": a.get("defaults_when") or [],
                      "options": [{k: o[k] for k in keep if k in o} for o in a["options"]]} for a in c["axes"]]}


def _param(key: str, spec: dict, date: str) -> dict:
    if key not in P.KEYS:
        raise ConfigError(f"{key}: not a profile key")
    src = str(spec.get("source") or "")
    if "https://" not in src:
        raise ConfigError(f"{key}: a configuration value names its source URL")
    return P.make_param(key, spec["value"], confidence="estimated", source=src, date=spec.get("date") or date)


def complete(data: dict, choice: dict | None) -> dict:
    """Every axis answered: the person's answers, else the axis's only option or its default.
    Unknown values and a missing answer with no default are refused."""
    got = dict(choice or {})
    out: dict = {}
    for a in axes_of(data):
        opts = options_for(a, out)
        vals = [o["value"] for o in opts]
        v = got.get(a["key"])
        if a.get("multi"):
            if v is None:
                v = default_for(a, out) if default_for(a, out) is not None else []
            if not isinstance(v, list) or any(x not in vals for x in v):
                raise ConfigError(f"{a['key']}: a list of {', '.join(vals)}")
            only = {o["value"] for o in opts if o.get("only")}
            out[a["key"]] = [x for x in v if x not in only]
            continue
        if v is None:
            v = vals[0] if len(vals) == 1 else default_for(a, out)
        if v not in vals:
            raise ConfigError(f"{a['key']}: one of {', '.join(vals)}" if v is not None
                              else f"{a['key']}: choose one of {', '.join(vals)}")
        out[a["key"]] = v
    return out


def _chosen(data: dict, choice: dict) -> list[tuple[dict, list[dict]]]:
    rows = []
    for a in axes_of(data):
        v = choice[a["key"]]
        picked = [o for o in a["options"] if (o["value"] in v if a.get("multi") else o["value"] == v)]
        rows.append((a, picked))
    return rows


def owned_keys(data: dict) -> set[str]:
    """Every profile key some option of some axis sets."""
    return {k for a in axes_of(data) for o in a["options"] for k in (o.get("params") or {})}


def resolve(data: dict, choice: dict | None, date: str = READ_DATE) -> dict:
    """The library file for this configuration: id, name and params set from the chosen options;
    plus the probe entry, the equipment and the record to keep. data is not changed."""
    if not axes_of(data):
        return {"file": copy.deepcopy(data), "choice": {}, "probe": None, "equipment": [], "short": None,
                "facts": [], "params": {}}
    ch = complete(data, choice)
    out = copy.deepcopy(data)
    prof = out["profile"]
    tmpl = P.template(prof["kind"])
    params: dict[str, dict] = {}
    for k in owned_keys(data):
        params[k] = copy.deepcopy(tmpl[k])
    probe, equipment, facts, short, labels = None, [], [], None, []
    for a, picked in _chosen(data, ch):
        for o in picked:
            for k, spec in (o.get("params") or {}).items():
                params[k] = _param(k, spec, date)
            for f in o.get("facts") or []:
                facts.append({"axis": a["key"], "option": o["value"], **f})
            if o.get("id"):
                prof["id"] = P.check_id(o["id"])
            if o.get("name"):
                prof["name"] = o["name"]
            if o.get("short"):
                short = o["short"]
            if o.get("probe"):
                probe = o["probe"] if probe is None else _merge_probe(probe, o["probe"])
            equipment += list(o.get("equipment") or [])
            labels.append(o["title"])
        if a.get("multi") and not any(o.get("probe") for o in picked) and any(o.get("probe") for o in a["options"]):
            probe = probe or "none"
    prof["params"] = {**prof["params"], **params}
    P.validate_profile(copy.deepcopy(prof))
    out.pop("configure", None)
    out["configuration"] = record(data, ch, facts, date)
    return {"file": out, "choice": ch, "probe": probe, "equipment": list(dict.fromkeys(equipment)),
            "short": short, "facts": facts, "params": params, "labels": labels}


_PROBE_PAIR = {frozenset({"spindle-probe", "tool-setter"}): "probe-and-setter",
               frozenset({"touch-plate", "bitsetter"}): "bitsetter"}


def _merge_probe(a: str, b: str) -> str:
    """Two add-ons that are both probing: a VMC's probe and setter are one entry; a router keeps the
    BitSetter (the probe entry holds one router kind; the touch plate is still on the equipment list)."""
    if a == b:
        return a
    return _PROBE_PAIR.get(frozenset({a, b}), "probe-and-setter" if {a, b} & {"spindle-probe", "tool-setter"} else a)


def record(data: dict, choice: dict, facts: list[dict], date: str) -> dict:
    c = data.get("configure") or {}
    return {"model": c.get("model"), "from_id": data["profile"]["id"], "choice": choice, "facts": facts,
            "read": date}


def summary(data: dict, choice: dict) -> list[dict]:
    """[{axis, title, value}] in the axes' words, for the machine page."""
    rows = []
    for a, picked in _chosen(data, complete(data, choice)):
        rows.append({"axis": a["key"], "title": a.get("label") or AXIS_LABELS.get(a["key"], a["key"].capitalize()),
                     "value": ", ".join(o["title"] for o in picked) or "None"})
    return rows


# ---- the machine's record -------------------------------------------------------------------------
def _path(machine_id: str, root: Path | None) -> Path:
    return P.machine_dir(machine_id, root) / "configuration.json"


def load(machine_id: str, root: Path | None) -> dict | None:
    try:
        d = json.loads(_path(machine_id, root).read_text())
        return d if isinstance(d, dict) and isinstance(d.get("choice"), dict) else None
    except (OSError, ValueError):
        return None


def save(machine_id: str, rec: dict, root: Path | None) -> None:
    p = _path(machine_id, root)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({**rec, "set": dt.date.today().isoformat()}, indent=1) + "\n")


def library_files() -> dict[str, dict]:
    from . import profiles as PR
    out = {}
    for f in sorted(PR.LIBRARY.glob("*.json")) if PR.LIBRARY.is_dir() else []:
        try:
            out[f.stem] = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
    return out


def model_of(machine_id: str, root: Path | None) -> tuple[str | None, dict]:
    """(library key, choice so far) for a machine: its record, else the preset it was added from
    (history 'example' from_id: the reference profile or one of its size ids), else (None, {})."""
    lib = library_files()
    rec = load(machine_id, root)
    if rec:
        for key, d in lib.items():
            if d["profile"]["id"] == rec.get("from_id"):
                return key, dict(rec["choice"])
    try:
        rows = P.read_history(machine_id, root)
    except P.ProfileError:
        rows = []
    froms = [str((r.get("evidence") or {}).get("from_id") or "") for r in rows
             if (r.get("evidence") or {}).get("event") == "example"]
    for fid in froms:
        for key, d in lib.items():
            if d["profile"]["id"] == fid:
                return key, _size_by_id(d, fid)
            for a in axes_of(d):
                for o in a["options"]:
                    if o.get("id") == fid:
                        return key, {a["key"]: o["value"]}
    return None, {}


def _size_by_id(d: dict, pid: str) -> dict:
    for a in axes_of(d):
        for o in a["options"]:
            if o.get("id") == pid:
                return {a["key"]: o["value"]}
    return {}


def plan_apply(machine_id: str, key: str, choice: dict, root: Path | None) -> tuple[dict, dict, dict, list, dict]:
    """What apply would rewrite, without writing: (library data, resolved, new params, kept keys,
    the current profile). The approval card for a configuration change shows this."""
    lib = library_files()
    if key not in lib or not axes_of(lib[key]):
        raise ConfigError(f"no configurable model {key!r}")
    data = lib[key]
    prof = P.load_profile(machine_id, root)
    if prof["kind"] != data["profile"]["kind"]:
        raise ConfigError(f"{machine_id} is a {prof['kind']}; {data['configure'].get('model') or key} is a "
                          f"{data['profile']['kind']}")
    res = resolve(data, choice)
    new, kept = {}, []
    for k, p in res["params"].items():
        have = prof["params"][k]
        if have["confidence"] == "measured":
            if have["value"] != p["value"]:
                kept.append(k)
            continue
        if have["value"] != p["value"] or have["confidence"] != p["confidence"]:
            new[k] = p  # a value that stays the same is not rewritten (no "no change" line in the history)
    return data, res, new, kept, prof


def apply(machine_id: str, key: str, choice: dict, root: Path | None, actor: str = "studio") -> dict:
    """Change a machine's configuration: the values the configuration owns are rewritten (a value
    measured on this machine is kept), the probe entry follows the add-ons, the record is saved.
    Returns {changed, kept, probe, equipment, short, record}."""
    from . import probe as PB
    data, res, new, kept, _prof = plan_apply(machine_id, key, choice, root)
    rec = res["file"]["configuration"]
    if new:
        P.apply_update(machine_id, new, {"event": "configuration", "model": rec["model"], "choice": res["choice"]},
                       actor, root)
    else:
        P.append_history(machine_id, {"key": None, "before": None, "after": None, "actor": actor,
                                      "evidence": {"event": "configuration", "model": rec["model"],
                                                   "choice": res["choice"]}}, root)
    if res["probe"] is not None:
        try:
            PB.put(machine_id, {**PB.get(machine_id, root), "kind": res["probe"]}, root)
        except PB.ProbeError:
            PB.put(machine_id, {"kind": res["probe"]}, root)
    save(machine_id, rec, root)
    return {"changed": sorted(new), "kept": sorted(kept), "probe": res["probe"], "equipment": res["equipment"],
            "short": res["short"], "configuration": rec, "summary": summary(data, res["choice"])}
