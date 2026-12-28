"""The shop's tool library: the cutters actually on the shelf, as the person keeps them.

cam/tools.py is the CATALOG (every cutter Studio has cutting data for); this library is what the
shop owns, how many, coating, stick-out and what was measured. It is seeded from the catalog's
shop tools (Jamie's shop, photos 2026-12-18) and written only when the person changes it:

    <data root>/studio/toollib.json   {"version": 1, "tools": [entry, ...]}

Entry: {key, name, kind flat|ball|vee|chamfer|drill|spot, dia_mm, flutes, stickout_mm, flute_len_mm,
        angle_deg (vee/chamfer: included; spot: point, required; drill: point, optional), coating, tool_material, count, materials (None = any, or a list of
        material groups such as ["Wood"]), notes, source, measured {dia_mm?, stickout_mm?,
        runout_um?, at, by} | None}

Plans choose from it (for_material), and plans that use a tool not in it are flagged (missing).
sync() makes library tools plannable: cam.tools.TOOLS = the catalog + the library (measured
diameters win), rebuilt from a pristine copy every time so nothing accumulates.

Every function returns a new list; nothing mutates its argument.
"""
from __future__ import annotations

import copy
import datetime as dt
import json
import math
import os
import re
import tempfile
import threading
from dataclasses import replace
from pathlib import Path

from cam.tools import TOOLS, Tool

VERSION = 1
KINDS = ("flat", "ball", "vee", "chamfer", "drill", "spot")
COATINGS = ("uncoated", "TiN", "TiAlN", "AlTiN", "ZrN", "DLC", "diamond", "other")
TOOL_MATERIALS = ("carbide", "HSS", "cobalt", "diamond")
HOLDERS = ("router-collet", "er-collet", "shrink-fit", "other")  # router-collet: the machine's own
LEARNED = ("deflection_tool_mm_per_n",)  # Learn results that attach to a tool assembly
CAM_KIND = {"flat": "flat", "ball": "ball", "vee": "vee", "chamfer": "vee", "drill": "drill", "spot": "spot"}
SOLVER_KINDS = ("flat", "vee", "drill", "spot")  # what the planner plans with (ball: not yet)
KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")
CATALOG: dict[str, Tool] = dict(TOOLS)  # pristine copy, taken at import
_LOCK = threading.Lock()

_SHOP_SRC = "seeded from the cutters in the shop (2026-12-18); cutting data from Carbide 3D's chart, scaled"
# key -> (count, coating, materials, stickout, notes). The end mills' stick-outs are the ones the
# profile's tool-bend estimate is made at (intent.model.REF_STICKOUT_MM: 15 mm for 1/8 in, 20 mm for
# 1/4 in), a little shank showing above the flutes so the collet grips the shank. The seed used to give
# the flute length itself, so the reach check (stick-out less 2 mm clear of the collet) cut T102 to
# 10.7 mm and a first 6 mm hole in 12 mm plywood had no plan (round 2, beginner B1).
_SHOP = {
    "101": (1, "uncoated", None, 15.0, ""),
    "102": (1, "uncoated", None, 15.0, "only one on the shelf"),
    "201": (3, "uncoated", None, 20.0, "three, all uncoated"),
    "251": (1, "uncoated", ["Wood"], 20.0, "downcut: wood only (it packs chips in metal); flute count not "
                                           "checked on the tool"),
    "302": (1, "uncoated", None, 11.1, ""),
    "501": (1, "uncoated", None, 3.0, ""),
    "502": (1, "uncoated", None, 3.0, ""),
}
_EXTRA = {  # shop tools the catalog has no cutting data for yet
    "251": {"name": '#251 1/4" downcut flat', "kind": "flat", "dia_mm": 6.35, "flutes": 2, "flute_len_mm": 19.0,
            "angle_deg": None},
}


class ToolLibError(ValueError):
    pass


def path_for(app, machine: str | None = None) -> Path:
    """The shop's library, or a Haas's own (machines/<id>/toollib.json): a VMC's tools are the ones
    in its control's tool table, not the router shelf."""
    if machine and control_tools(app, machine) is not None:
        from learn import profile as P
        return P.machine_dir(machine, getattr(app, "machines_root", None)) / "toollib.json"
    from studioapi import settings as S
    return S.path_for(app).parent / "toollib.json"


# ---- a Haas: the tools its control reports ---------------------------------------------------------
CONTROL_SRC = "read from the control's tool table"
ASSUMED = "kind, flutes, stick-out and flute length are assumed until you set them"


def control_tools(app, machine: str) -> dict | None:
    """{tool number: {diameter_mm, length_mm, ...}} read from a Haas (control.json), or None when
    the machine is not a Haas in this Studio."""
    from learn import haas_learn as HL
    from learn import profile as P
    root = getattr(app, "machines_root", None)
    try:
        if not (P.machine_dir(machine, root) / "haas.json").is_file():
            return None
    except P.ProfileError:
        return None
    ctl = HL.load_control(machine, root) or {}
    return {str(k): v for k, v in (ctl.get("tool_table") or {}).items()}


def from_control(table: dict, flutes: int = 3, read_at: str = "") -> list[dict]:
    """One entry per tool the control reports with a diameter: T number as the key, the diameter
    (geometry + wear) and length offset from the control; the rest assumed and said so."""
    out = []
    for n in sorted(table, key=lambda k: int(k)):
        t = table[n] or {}
        d = (t.get("diameter_mm") or 0.0) + (t.get("diameter_wear_mm") or 0.0)
        if not d or d <= 0 or d > 50:
            continue
        ln = t.get("length_mm")
        stick = round(min(max(3.0 * d, 10.0), 150.0), 1)
        # the offset itself is shown in its own column in the shop's units; the note only says where from
        notes = (f"length offset H{n} read from the control. " if ln else "") + ASSUMED
        # the key is the T number; the name is the size only (the post writes "T2 1/4 in", not "T2 T2 ...")
        out.append(validate({"key": f"T{n}", "name": _frac_name(d), "kind": "flat", "dia_mm": round(d, 4),
                             "flutes": flutes, "stickout_mm": stick, "flute_len_mm": round(min(stick, 3.0 * d), 1),
                             "coating": "other", "tool_material": "carbide", "count": 1, "materials": None,
                             "notes": notes, "source": f"{CONTROL_SRC}{f' ({read_at})' if read_at else ''}",
                             "holder": "other", "measured": None, "control": {"number": int(n), "length_mm": ln}}))
    return out


def _frac_name(mm: float) -> str:
    for den in (2, 4, 8, 16, 32, 64):
        k = mm / 25.4 * den
        if abs(k - round(k)) < 1e-3:
            k = round(k)
            return f'{k}/{den} in' if k % den else f'{k // den} in'
    return f"{mm:g} mm"


def load_machine(app, machine: str) -> list[dict]:
    """A Haas's library: the control's table, with what the person set on each tool kept (kind,
    flutes, stick-out, coating, notes, measurements). Diameter and length always come from the
    control; a tool the control no longer reports is gone."""
    from learn import haas_learn as HL
    from learn import profile as P
    table = control_tools(app, machine)
    if table is None:
        raise ToolLibError(f"{machine} is not a Haas in this Studio")
    root = getattr(app, "machines_root", None)
    read_at = str((HL.load_control(machine, root) or {}).get("read_at") or "")[:16]
    try:
        flutes = int(P.load_profile(machine, root)["params"]["spindle_flutes_default"]["value"] or 3)
    except (P.ProfileError, KeyError, TypeError, ValueError):
        flutes = 3
    seeded = from_control(table, flutes, read_at)
    p = path_for(app, machine)
    saved = {t["key"]: t for t in load(p)} if p.is_file() else {}
    out = []
    for e in seeded:
        s = saved.get(e["key"])
        if s is not None:
            e = validate({**s, "dia_mm": e["dia_mm"], "source": e["source"], "control": e["control"],
                          "notes": s.get("notes") or e["notes"]})
        out.append(e)
    return out


def _from_catalog(key: str) -> dict:
    t = CATALOG[key]
    kind = "vee" if t.kind == "vee" else t.kind
    return {"name": t.name, "kind": kind, "dia_mm": t.dia, "flutes": t.flutes, "flute_len_mm": t.flute_len,
            "angle_deg": t.angle or None}


def seed() -> list[dict]:
    out = []
    for key, (count, coat, mats, stick, notes) in _SHOP.items():
        base = _EXTRA.get(key) or _from_catalog(key)
        out.append({"key": key, **base, "stickout_mm": stick, "coating": coat, "tool_material": "carbide",
                    "count": count, "materials": mats, "notes": notes, "source": _SHOP_SRC, "measured": None,
                    "holder": "router-collet", "helix_deg": None, "learn": {}})
    return out


def shelf_entry(key: str) -> dict:
    """A catalog cutter as a new library entry, as the shop's own seed keeps it (one, uncoated,
    carbide). The stick-out: the seed's where it has one, else the flutes plus a little shank
    showing (a V-bit or engraver: its flute length)."""
    if key in _SHOP:
        return next(e for e in seed() if e["key"] == key)
    base = _from_catalog(key)
    stick = base["flute_len_mm"] if base["kind"] == "vee" else round(base["flute_len_mm"] + 2.3, 1)
    return {"key": key, **base, "stickout_mm": stick, "coating": "uncoated", "tool_material": "carbide",
            "count": 1, "materials": None, "notes": "", "source": "chosen in setup (catalog cutting data)",
            "measured": None, "holder": "router-collet", "helix_deg": None, "learn": {}}


def set_shelf(path: Path, keys: list[str]) -> list[dict]:
    """The cutters the person says they have (setup's shop page): catalog cutters become exactly
    these (one already in the library keeps what was recorded for it), and a cutter the person
    added themselves (not a catalog key) stays. Writes the file, so a new install's library is
    what was chosen, never the seed."""
    if not isinstance(keys, list) or not all(isinstance(k, str) for k in keys):
        raise ToolLibError("keys: a list of catalog tool keys")
    bad = [k for k in keys if k not in CATALOG and k not in _EXTRA]
    if bad:
        raise ToolLibError(f"not catalog cutters: {', '.join(bad)}")
    with _LOCK:
        try:
            cur = load(path) if Path(path).exists() else []
        except ToolLibError:
            cur = []
        have = {e["key"]: e for e in cur}
        own = [e for e in cur if e["key"] not in CATALOG and e["key"] not in _EXTRA]
        picked = [have.get(k) or validate(shelf_entry(k)) for k in dict.fromkeys(keys)]
        return _write(path, [*picked, *own])


def _num(v, name: str, lo: float, hi: float) -> float:
    if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) or not lo < v <= hi:
        raise ToolLibError(f"{name}: a number above {lo:g} and at most {hi:g}")
    return float(v)


def validate(e: dict) -> dict:
    """A clean copy of the entry, or ToolLibError naming the field."""
    if not isinstance(e, dict):
        raise ToolLibError("a tool is an object")
    key = str(e.get("key") or "")
    if not KEY.match(key):
        raise ToolLibError("key: letters, digits, '-' and '_' (1-32), such as 102 or my-8mm")
    kind = e.get("kind")
    if kind not in KINDS:
        raise ToolLibError(f"kind: one of {', '.join(KINDS)}")
    name = str(e.get("name") or "").strip()[:80] or (key if key[:1] in "Tt" and key[1:].isdigit() else f"T{key}")
    out = {"key": key, "name": name, "kind": kind,
           "dia_mm": _num(e.get("dia_mm"), "diameter", 0.0, 50.0),
           "flutes": e.get("flutes")}
    if not isinstance(out["flutes"], int) or isinstance(out["flutes"], bool) or not 1 <= out["flutes"] <= 8:
        raise ToolLibError("flutes: a whole number from 1 to 8")
    ang = e.get("angle_deg")
    if kind in ("vee", "chamfer", "spot"):
        out["angle_deg"] = _num(ang, "angle", 0.0, 179.0)
    elif kind == "drill" and ang not in (None, ""):
        out["angle_deg"] = _num(ang, "point angle", 60.0, 179.0)
    else:
        out["angle_deg"] = None
    out["stickout_mm"] = _num(e.get("stickout_mm", 20.0), "stick-out", 0.0, 200.0)
    out["flute_len_mm"] = _num(e.get("flute_len_mm") or min(out["stickout_mm"], 4 * out["dia_mm"]), "flute length", 0.0, 200.0)
    coat = e.get("coating") or "uncoated"
    if coat not in COATINGS:
        raise ToolLibError(f"coating: one of {', '.join(COATINGS)}")
    tm = e.get("tool_material") or "carbide"
    if tm not in TOOL_MATERIALS:
        raise ToolLibError(f"tool material: one of {', '.join(TOOL_MATERIALS)}")
    cnt = e.get("count", 1)
    if not isinstance(cnt, int) or isinstance(cnt, bool) or not 0 <= cnt <= 999:
        raise ToolLibError("count: how many you have, 0 to 999")
    mats = e.get("materials")
    if mats is not None and (not isinstance(mats, list) or not all(isinstance(m, str) for m in mats)):
        raise ToolLibError("materials: a list of material groups (such as Wood), or null for any")
    only = e.get("machines") or None
    if only is not None and (not isinstance(only, list) or not all(isinstance(m, str) and m for m in only)):
        raise ToolLibError("machines: a list of machine ids this tool is kept for, or null for every machine")
    meas = e.get("measured")
    if meas is not None and not isinstance(meas, dict):
        raise ToolLibError("measured: an object or null")
    holder = e.get("holder") or "router-collet"
    if holder not in HOLDERS:
        raise ToolLibError(f"holder: one of {', '.join(HOLDERS)}")
    hx = e.get("helix_deg")
    out["helix_deg"] = None if hx in (None, "") else _num(hx, "helix angle", 0.0, 60.0)
    out["holder"] = holder
    out["learn"] = _learned(e.get("learn"))
    out.update({"coating": coat, "tool_material": tm, "count": cnt, "materials": mats, "machines": only,
                "notes": str(e.get("notes") or "")[:300], "source": str(e.get("source") or "added in Studio")[:200],
                "measured": copy.deepcopy(meas)})
    ctl = e.get("control")
    if isinstance(ctl, dict) and isinstance(ctl.get("number"), int):  # a Haas tool: its T number and H length
        ln = ctl.get("length_mm")
        out["control"] = {"number": ctl["number"], "length_mm": float(ln) if isinstance(ln, (int, float)) else None}
    return out


def _learned(d) -> dict:
    """Learn results attached to this assembly: {param: {value, stickout_mm, source, at?}}."""
    if d in (None, {}):
        return {}
    if not isinstance(d, dict):
        raise ToolLibError("learn: an object of measured parameters")
    out = {}
    for k, v in d.items():
        if k not in LEARNED or not isinstance(v, dict):
            raise ToolLibError(f"learn: {k!r} is not a tool-assembly parameter ({', '.join(LEARNED)})")
        out[k] = {"value": _num(v.get("value"), k, 0.0, 1.0),
                  "stickout_mm": _num(v.get("stickout_mm"), "learn stick-out", 0.0, 200.0),
                  "source": str(v.get("source") or "learn")[:200], "at": str(v.get("at") or "")[:40]}
    return out


# ---- the file -----------------------------------------------------------------------------------
def load(path: Path) -> list[dict]:
    try:
        d = json.loads(Path(path).read_text())
    except FileNotFoundError:
        return seed()
    except ValueError as exc:
        raise ToolLibError(f"{Path(path).name} is not JSON ({exc}): fix or remove it") from exc
    tools = d.get("tools") if isinstance(d, dict) else None
    if not isinstance(tools, list):
        raise ToolLibError(f"{Path(path).name}: no tools list")
    return [validate(t) for t in tools]


def _write(path: Path, tools: list[dict]) -> list[dict]:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=p.name, suffix=".tmp")
    with os.fdopen(fd, "w") as fh:
        json.dump({"version": VERSION, "tools": tools}, fh, indent=1)
    os.replace(tmp, p)
    return tools


def _free_key(tools: list[dict]) -> str:
    """The next free tool number from 1001: digits like the catalog's 101 to 502 (it was "T1001", so
    the tag read "TT1001", round 2 n13). An older library's "T1001" still counts as taken."""
    taken = {t["key"] for t in tools} | set(CATALOG)
    n = 1001
    while str(n) in taken or f"T{n}" in taken:
        n += 1
    return str(n)


def add(path: Path, entry: dict) -> list[dict]:
    with _LOCK:
        tools = load(path)
        e = dict(entry or {})
        if not e.get("key"):
            e["key"] = _free_key(tools)
        if any(t["key"] == str(e["key"]) for t in tools):
            raise ToolLibError(f"tool {e['key']} is already in the library: edit it instead")
        return _write(path, [*tools, validate(e)])


def update(path: Path, key: str, patch: dict) -> list[dict]:
    if not isinstance(patch, dict):
        raise ToolLibError("send the fields to change")
    with _LOCK:
        tools = load(path)
        if not any(t["key"] == key for t in tools):
            raise KeyError(f"no tool {key!r} in the library")
        clean = {k: v for k, v in patch.items() if k not in ("key", "measured", "learn")}
        return _write(path, [validate({**t, **clean}) if t["key"] == key else t for t in tools])


def measure(path: Path, key: str, m: dict) -> list[dict]:
    """Record what was measured on the tool (calipers, pin gauge, indicator)."""
    if not isinstance(m, dict):
        raise ToolLibError("send the measured values")
    rec = {"at": dt.datetime.now().isoformat(timespec="seconds"), "by": str(m.get("by") or "studio")[:60]}
    if m.get("dia_mm") is not None:
        rec["dia_mm"] = _num(m["dia_mm"], "measured diameter", 0.0, 50.0)
    if m.get("stickout_mm") is not None:
        rec["stickout_mm"] = _num(m["stickout_mm"], "measured stick-out", 0.0, 200.0)
    if m.get("runout_um") is not None:
        rec["runout_um"] = _num(m["runout_um"], "runout", -1e-9, 1000.0)
    if len(rec) == 2:
        raise ToolLibError("measured: give a diameter, a stick-out or a runout")
    with _LOCK:
        tools = load(path)
        if not any(t["key"] == key for t in tools):
            raise KeyError(f"no tool {key!r} in the library")
        out = []
        for t in tools:
            if t["key"] == key:
                merged = {**(t.get("measured") or {}), **rec}
                t = {**t, "measured": merged, **({"stickout_mm": rec["stickout_mm"]} if "stickout_mm" in rec else {})}
            out.append(t)
        return _write(path, out)


def attach_learn(path: Path, key: str, param: str, value: float, stickout_mm: float, source: str) -> list[dict]:
    """A Learn result measured on this tool assembly (tool + holder + stick-out). It wins over
    the profile's estimate while the assembly keeps that stick-out."""
    rec = _learned({param: {"value": value, "stickout_mm": stickout_mm, "source": source,
                            "at": dt.datetime.now().isoformat(timespec="seconds")}})
    with _LOCK:
        tools = load(path)
        if not any(t["key"] == key for t in tools):
            raise KeyError(f"no tool {key!r} in the library")
        return _write(path, [{**t, "learn": {**(t.get("learn") or {}), **rec}} if t["key"] == key else t
                             for t in tools])


def runout_um(e: dict) -> float:
    return float((e.get("measured") or {}).get("runout_um") or 0.0)


def remove(path: Path, key: str) -> list[dict]:
    with _LOCK:
        tools = load(path)
        if not any(t["key"] == key for t in tools):
            raise KeyError(f"no tool {key!r} in the library")
        return _write(path, [t for t in tools if t["key"] != key])


# ---- what plans use -----------------------------------------------------------------------------
def dia(e: dict) -> float:
    return float((e.get("measured") or {}).get("dia_mm") or e["dia_mm"])


def to_cam(e: dict) -> Tool:
    """The planner's Tool for a library entry: the catalog's cutting data when it has the key,
    else feeds estimated from diameter and flutes (0.03 mm/tooth at the dial-1 ~10k rpm)."""
    d = dia(e)
    lc = (e.get("learn") or {}).get("deflection_tool_mm_per_n")
    lc = lc if lc and abs(lc["stickout_mm"] - e["stickout_mm"]) < 1e-6 else None  # only at the measured stick-out
    asm = {"stickout_mm": e["stickout_mm"], "runout_um": runout_um(e), "holder": e.get("holder") or "router-collet",
           "helix_deg": e.get("helix_deg"), "compliance_mm_per_n": lc["value"] if lc else None,
           "compliance_source": lc["source"] if lc else "", "tool_material": e.get("tool_material") or ""}
    base = CATALOG.get(e["key"])
    if base is not None:
        return replace(base, dia=d, flutes=e["flutes"], flute_len=float(e["flute_len_mm"]), **asm)
    feed = min(1200.0, 0.03 * e["flutes"] * 10000.0)
    return Tool(e["key"], e["name"], CAM_KIND[e["kind"]], d, e["flutes"], e["flute_len_mm"],
                angle=float(e.get("angle_deg") or 0.0), feed=feed, plunge=round(feed / 5.0),
                doc=round(max(0.05, 0.04 * d), 3), stepover=0.35, **asm)


def sync(tools: list[dict]) -> None:
    """cam.tools.TOOLS := catalog + library (in place: every module holds that dict)."""
    fresh = dict(CATALOG)
    for e in tools:
        fresh[e["key"]] = to_cam(e)
    with _LOCK:
        TOOLS.clear()
        TOOLS.update(fresh)


def _group(material: str) -> str | None:
    from intent.spec import MATERIALS
    m = MATERIALS.get(material)
    return m.group if m else None


def for_material(tools: list[dict], material: str) -> list[str]:
    """Keys the planner may use for this material: on the shelf, a kind it plans, allowed here."""
    g = _group(material)
    return [t["key"] for t in tools
            if t["count"] > 0 and CAM_KIND[t["kind"]] in SOLVER_KINDS
            and (not t.get("materials") or g in t["materials"])]


def for_machine(tools: list[dict], machine: str | None, known=None) -> list[dict]:
    """The shop's tools a plan for this machine may use: those kept for every machine, or for this
    one. A tool kept for a machine that is gone (not in `known`) is the shop's again."""
    if not machine:
        return tools
    out = []
    for t in tools:
        only = [m for m in (t.get("machines") or []) if known is None or m in known]
        if not only or machine in only:
            out.append(t)
    return out


def missing(tools: list[dict], keys) -> list[str]:
    have = {t["key"] for t in tools if t["count"] > 0}
    out = []
    for k in keys:
        k = str(k)
        if k not in have and k not in out:
            out.append(k)
    return out
