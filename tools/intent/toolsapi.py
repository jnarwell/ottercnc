"""GET /api/tools: the one tool library (cam/tools.py), for Studio's pickers and for agents.

The UI used to carry its own table and disagreed with it (audit 1, C8: T201 shown as 2-flute;
cam/tools.py, which the solver and the chip-load maths use, says 3). This is the only source.
"""
from __future__ import annotations

import re

from cam.tools import TOOLS, Tool
from intent import spec as SP

INCH = 25.4


def _frac(mm: float) -> str:
    for d in (2, 4, 8, 16, 32, 64):
        n = mm / INCH * d
        if abs(n - round(n)) < 1e-3:
            k = round(n)
            return f'{k}/{d}"' if k % d else f'{k // d}"'
    return f"{mm:g} mm"


def _tag(key: str) -> str:
    """The tool as a label shows it: a Haas's tools are already T<n> (not "TT5")."""
    return str(key) if re.fullmatch(r"T\d+", str(key)) else f"T{key}"


def describe(t: Tool) -> dict:
    cuts = [k for k in SP.KINDS
            if (t.kind == "vee" and k in ("engrave", "vcarve", "chamfer"))
            or (t.kind == "flat" and k not in SP.VEE_ONLY)]   # ball: not planned by the solver yet
    shape = f"{t.angle:g}° V" if t.kind == "vee" else t.kind
    return {"key": t.key, "name": t.name, "kind": t.kind, "dia_mm": t.dia, "flutes": t.flutes,
            "flute_len_mm": t.flute_len, "angle_deg": t.angle or None,
            "label": f"{_tag(t.key)} · {_frac(t.dia)} {t.flutes}FL {shape}",
            "chart": {"feed_mm_min": t.feed, "plunge_mm_min": t.plunge, "doc_mm": t.doc, "stepover": t.stepover,
                      "material": "6061", "source": "cam/tools.py (Carbide 3D Shapeoko chart, scaled)"},
            "plans": cuts}


def tools() -> list[dict]:
    return [describe(t) for t in TOOLS.values()]


def _lib_row(e: dict) -> dict:
    from intent import toollib as TL
    t = TL.to_cam(e)
    # a twist drill drills through holes, a spot drill starts them (intent/drilling.py: speeds from the
    # drill maker's chart, so no end-mill chart row here)
    word = {"drill": "drill", "spot": "spot drill"}.get(e["kind"], "drill")
    row = describe(t) if t.kind in ("flat", "vee", "ball") else {
        "key": t.key, "name": t.name, "kind": e["kind"], "dia_mm": t.dia, "flutes": t.flutes,
        "flute_len_mm": t.flute_len, "angle_deg": e.get("angle_deg"),
        "label": f"{_tag(t.key)} · {_frac(t.dia)} " + (f"{e['angle_deg']:g}° {word}" if e.get("angle_deg") else word),
        "chart": None, "plans": ["bore"] if e["kind"] == "drill" else []}
    if e["kind"] == "chamfer":
        row["label"] = row["label"].replace(" V", " chamfer")
    return {**row, "kind": e["kind"], "name": e["name"], "in_library": True,
            **{k: e[k] for k in ("stickout_mm", "coating", "tool_material", "count", "materials", "notes",
                                 "source", "measured", "holder", "helix_deg", "learn")},
            "machines": e.get("machines"), "nominal_dia_mm": e["dia_mm"]}


def attach_from_learn(path, session: dict) -> list[str]:
    """After a Learn session is accepted: a tool-assembly result (the tool's own bend) attaches to
    the tool in the library at the stick-out it is held at now. Returns the tool keys attached."""
    from intent import toollib as TL
    tk = str((session.get("context") or {}).get("tool") or "")
    accepted = set((session.get("decision") or {}).get("accepted") or [])
    lib = {e["key"]: e for e in TL.load(path)}
    if tk not in lib:
        return []
    done = []
    for p in session.get("proposals") or []:
        if p.get("key") not in TL.LEARNED or p["key"] not in accepted:
            continue
        v = ((p.get("after") or {}).get("value") or {}).get(tk)
        if v:
            TL.attach_learn(path, tk, p["key"], float(v), lib[tk]["stickout_mm"],
                            f"learn:{session.get('test_id')} {session.get('id')}")
            done.append(tk)
    return done


def _haas(app, machine: str | None) -> bool:
    from intent import toollib as TL
    return bool(machine) and TL.control_tools(app, machine) is not None


def library_for(app, machine: str | None = None) -> list[dict]:
    """The tools plans for this machine choose from: a Haas's control table, else the shop's tools
    less those kept for another machine."""
    from intent import toollib as TL
    if _haas(app, machine):
        return TL.load_machine(app, machine)
    from studioapi import settings as S
    known = {m["id"] for m in S.load(app)["machines"]}
    return TL.for_machine(TL.load(TL.path_for(app)), machine, known)


def listing(app, machine: str | None = None) -> dict:
    """The library first (in_library), then catalog tools the shop does not have. A Haas: only the
    tools its control reports (the router catalog is not a VMC's tool crib)."""
    from intent import toollib as TL
    if _haas(app, machine):
        lib = TL.load_machine(app, machine)
        return {"tools": [{**_lib_row(e), "control": e.get("control")} for e in lib], "library": [e["key"] for e in lib],
                "kinds": list(TL.KINDS), "coatings": list(TL.COATINGS), "tool_materials": list(TL.TOOL_MATERIALS),
                "holders": list(TL.HOLDERS), "machine": machine, "from_control": True,
                "source": TL.CONTROL_SRC}
    lib = TL.load(TL.path_for(app))
    keys = {e["key"] for e in lib}
    usable = {e["key"] for e in library_for(app, machine)}   # for_this: a plan for ?machine= may use it
    rows = [{**_lib_row(e), "for_this": e["key"] in usable} for e in lib]
    rows += [{**describe(t), "in_library": False} for k, t in TL.CATALOG.items() if k not in keys]
    return {"tools": rows, "library": [e["key"] for e in lib], "kinds": list(TL.KINDS),
            "coatings": list(TL.COATINGS), "tool_materials": list(TL.TOOL_MATERIALS), "holders": list(TL.HOLDERS),
            "source": "the shop's tool library (studio/toollib.json; seeded from tools/cam/tools.py)"}


def handle(app, method: str, path: str, query: dict, body, agent: str | None):
    """GET /api/tools | /api/tools/<key>; POST /api/tools {tool}; PUT /api/tools/<key> {fields};
    ?machine=<id> (or "machine" in the body): a Haas's own library, from its control's tool table
    (edit kind, flutes, stick-out and so on; adding and removing happen at the control);
    POST /api/tools/<key>/measure {dia_mm?, stickout_mm?, runout_um?, by}; DELETE /api/tools/<key>;
    POST /api/tools/check {tools: [keys], material?} -> {missing, for_material};
    POST /api/tools/shelf {keys: [catalog keys]}: the shop's cutters as chosen in setup;
    {add: [key], remove: [key]}: one cutter on or off the shelf (Machines > Equipment on hand), the
    rest of the library as it is."""
    from intent import toollib as TL
    b = body if isinstance(body, dict) else {}
    route = path[len("/api/tools"):].strip("/")
    q = {k: (v[0] if isinstance(v, list) else v) for k, v in (query or {}).items()}
    mid = str(q.get("machine") or b.get("machine") or "") or None
    haas = _haas(app, mid)
    p = TL.path_for(app, mid if haas else None)
    try:
        if method == "GET" and not route:
            return 200, listing(app, mid)
        if method == "GET":
            row = next((r for r in listing(app, mid)["tools"] if r["key"] == route), None)
            return (200, row) if row else (404, {"error": f"no tool {route!r}"})
        if haas and method in ("POST", "DELETE") and (not route or method == "DELETE"):
            return 409, {"error": "The Haas's tools are the ones in its tool table: load the tool and set its "
                                  "offsets at the control, then read the control again."}
        if haas and method in ("POST", "PUT") and route != "check":
            TL._write(p, TL.load_machine(app, mid))  # edits land on the control's list as it is now
        if method == "POST" and route == "check":
            lib = library_for(app, mid)
            keys = b.get("tools") or []
            if not isinstance(keys, list):
                raise TL.ToolLibError("tools: a list of tool keys")
            out = {"missing": TL.missing(lib, keys)}
            if b.get("material"):
                out["for_material"] = TL.for_material(lib, str(b["material"]))
            return 200, out
        if method == "POST" and route == "shelf":   # setup's shop page: the cutters on the shelf
            keys = b.get("keys")
            if keys is None and ("add" in b or "remove" in b):
                add, rem = list(b.get("add") or []), set(b.get("remove") or [])
                cur = [e["key"] for e in TL.load(TL.path_for(app))] if TL.path_for(app).exists() else []
                keys = [k for k in dict.fromkeys(cur + add) if k not in rem and (k in TL.CATALOG or k in TL._EXTRA)]
            lib = TL.set_shelf(TL.path_for(app), keys)
            TL.sync(lib)
            return 200, {"library": [e["key"] for e in lib]}
        if method == "POST" and not route:
            new = b.get("tool") if isinstance(b.get("tool"), dict) else b
            # the reach check trusts the flute length: a new cutter must say it (round 2, N3), a
            # cutter from the catalog brings its own
            if (new.get("kind") in ("flat", "ball", "drill") and str(new.get("key") or "") not in TL.CATALOG
                    and not new.get("flute_len_mm")):
                raise TL.ToolLibError("flute length: how long the cutting edges are, in mm (the plan checks "
                                      "every cut's depth against it)")
            lib = TL.add(p, new)
            TL.sync(lib)
            return 200, {"tool": _lib_row(lib[-1]), "library": [e["key"] for e in lib]}
        if method == "POST" and route.endswith("/measure"):
            key = route[:-len("/measure")]
            lib = TL.measure(p, key, b)
        elif method == "PUT" and route:
            key = route
            lib = TL.update(p, key, b.get("tool") if isinstance(b.get("tool"), dict) else b)
        elif method == "DELETE" and route:
            lib = TL.remove(p, route)
            TL.sync(lib)
            return 200, {"deleted": route, "library": [e["key"] for e in lib]}
        else:
            return None
        if haas:
            lib = TL.load_machine(app, mid)
        TL.sync(lib)
        return 200, {"tool": _lib_row(next(e for e in lib if e["key"] == key)), "library": [e["key"] for e in lib]}
    except KeyError as exc:
        return 404, {"error": str(exc).strip("'\"")}
    except TL.ToolLibError as exc:
        return 400, {"error": str(exc)}
