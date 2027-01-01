"""One setup of a job, as each step sees it: the Python side of studio/js/ws/setups.js viewDoc / unview.

A job read from several sides has more than one setup (and the fixtures OtterCNC designs to hold
it, intent/fixture.py). The first setup keeps its step state (plan, setup, cut, check, stale, log)
in doc.job, so a one-setup job is exactly as before; every other setup keeps its own in
doc.job.per_setup[setup id]. A fixture setup also keeps its own material (its jaws or plate are not
the part's material). The Plan and Setup tools for a later setup (soft jaws, setup 2) read and write
through these, so they record what the page records.
"""
from __future__ import annotations

PER = ("plan", "setup", "cut", "check", "stale", "log")
FRESH = {"plan": None, "setup": {}, "cut": None, "check": None, "stale": [], "log": []}


def is_fixture(s: dict | None) -> bool:
    return bool(s) and s.get("role") == "fixture"


def _keys(s: dict) -> tuple:
    return PER + ("material",) if is_fixture(s) else PER


def pick(doc: dict, sid: str | None) -> tuple[int, dict]:
    """(index, setup): the one asked for (KeyError if the job has none of that id), else the first."""
    ss = (doc or {}).get("setups") or []
    if not ss:
        raise KeyError("the job has no setups")
    if not sid:
        return 0, ss[0]
    for i, s in enumerate(ss):
        if s.get("id") == sid:
            return i, s
    raise KeyError(f"no setup {sid!r} in this job (setups: {', '.join(str(s.get('id')) for s in ss)})")


def job_state(doc: dict, sid: str | None) -> dict:
    """doc.job as the step for setup `sid` sees it (viewDoc's job)."""
    i, s = pick(doc, sid)
    job = dict((doc or {}).get("job") or {})
    if i == 0:
        return job
    own = (job.get("per_setup") or {}).get(s["id"]) or {}
    out = {**job, **FRESH}
    for k in _keys(s):
        if k in own:
            out[k] = own[k]
    if is_fixture(s):
        out["material"] = own.get("material") or (s.get("stock") or {}).get("material") or job.get("material")
    out.pop("per_setup", None)
    return out


def with_job_state(doc: dict, sid: str | None, state: dict) -> dict:
    """The document with the step state for setup `sid` put back (unview's job)."""
    i, s = pick(doc, sid)
    job = dict((doc or {}).get("job") or {})
    if i == 0:
        return {**doc, "job": {**state, **({"per_setup": job["per_setup"]} if "per_setup" in job else {})}}
    keys = _keys(s)
    own = {k: v for k, v in state.items() if k in keys}
    shared = {k: v for k, v in state.items() if k not in keys and k != "per_setup"}
    per = {**(job.get("per_setup") or {}), s["id"]: own}
    return {**doc, "job": {**job, **shared, "per_setup": per}}


def summary(doc: dict) -> list[dict]:
    """The setups as the job's setup strip lists them: [{id, n, name, role, serves, planned, written}]."""
    out = []
    for n, s in enumerate((doc or {}).get("setups") or [], 1):
        st = job_state(doc, s.get("id"))
        out.append({"id": s.get("id"), "n": n, "name": s.get("name"), "role": s.get("role") or "part",
                    "serves": s.get("serves"), "refused": (s.get("fixture") or {}).get("refused"),
                    "planned": bool((st.get("plan") or {}).get("plan_id")),
                    "written": bool((st.get("setup") or {}).get("job_id"))})
    return out


STACK_VERSION, SHEET_INTO, PARALLEL_H = 1, 0.5, 12.7   # js/ws/stack.js


def _pocket(pk: list) -> list:
    """js/ws/stack.js fixturePocket: a ring, or a list of rings, as numbers."""
    if pk and isinstance(pk[0], list) and pk[0] and isinstance(pk[0][0], list):
        return [_pocket(p) for p in pk]
    return [[float(p[0]), float(p[1])] for p in pk]


def stack_for_api(s: dict | None) -> dict | None:
    """What is under and around the stock as the planner gets it: js/ws/stack.js stackForApi, the same
    keys and defaults, so a setup held on parallels, a sheet, soft jaws or a fixture plate plans the same
    from the server (held equal by test_agent_flow.py against the page's own output)."""
    if not s:
        return None
    if s.get("under") == "auto":
        return {"version": STACK_VERSION, "under": "auto"}
    out = {"version": STACK_VERSION, "under": s.get("under"), "hold": s.get("hold") or "clamps",
           "through": s.get("through") or "skin"}
    lay = s.get("layer") or {}
    if lay.get("thickness_mm") or lay.get("material"):
        out["layer"] = {"material": lay.get("material") or None, "thickness_mm": lay.get("thickness_mm") or None}
    if s.get("under") == "sheet":
        out["into_mm"] = s["into_mm"] if s.get("into_mm") is not None else SHEET_INTO
    if s.get("under") == "parallels":
        out["parallels"] = [{"y0": float(p["y0"]), "y1": float(p["y1"]),
                             "height_mm": float(p["height_mm"] if p.get("height_mm") is not None else PARALLEL_H)}
                            for p in s.get("parallels") or []]
    if out["hold"] == "vise":
        out["above_jaws_mm"] = float(s.get("above_jaws_mm") or 0)
    if s.get("around"):
        out["around"] = [{"kind": a.get("kind"), "rect": [float(v) for v in a["rect"]]} for a in s["around"]]
    fx = s.get("fixture")
    if fx:
        out["fixture"] = {"kind": fx.get("kind"), "top_mm": float(fx["top_mm"]), "outer": [float(v) for v in fx["outer"]],
                          "pocket": _pocket(fx["pocket"])}
    return out


def _wcs_offset(setup: dict, fr: dict) -> list[float]:
    """js/ws/doc.js wcsOffset: work zero in stock coordinates for the setup's origin."""
    w = setup.get("wcs") or {}
    if w.get("origin") == "probe":
        return [float(v or 0) for v in (w.get("probe") or [0, 0, 0])]
    z, y, x = (str(w.get("origin") or "top-front-left").split("-") + ["", "", ""])[:3]
    return [{"left": 0, "mid": fr["x"] / 2, "right": fr["x"]}.get(x, 0),
            {"front": 0, "mid": fr["y"] / 2, "back": fr["y"]}.get(y, 0),
            {"top": 0, "mid": -fr["z"] / 2, "bottom": -fr["z"]}.get(z, 0)]


SOLVER = {"pocket": "pocket", "profile": "profile", "slot": "slot", "face": "face", "hole": "bore",
          "engrave": "engrave", "vcarve": "vcarve", "chamfer": "chamfer"}   # js/ws/doc.js FEATURE_KINDS solver


def _shift(g: dict | None, dx: float, dy: float) -> dict | None:
    """js/ws/doc.js shiftGeometry."""
    if not g:
        return g
    P = lambda p: [p[0] + dx, p[1] + dy]  # noqa: E731
    o = dict(g)
    if g.get("rect"):
        o["rect"] = [g["rect"][0] + dx, g["rect"][1] + dy, g["rect"][2] + dx, g["rect"][3] + dy]
    if g.get("polygon"):
        o["polygon"] = [P(p) for p in g["polygon"]]
    if g.get("islands"):
        o["islands"] = [[r[0] + dx, r[1] + dy, r[2] + dx, r[3] + dy] if len(r) == 4 and isinstance(r[0], (int, float))
                        else [P(p) for p in r] for r in g["islands"]]
    if g.get("paths"):
        o["paths"] = [[P(p) for p in pl] for pl in g["paths"]]
    if g.get("cx") is not None:
        o["cx"], o["cy"] = g["cx"] + dx, g["cy"] + dy
    if g.get("a"):
        o["a"], o["b"] = P(g["a"]), P(g["b"])
    if g.get("x") is not None and g.get("text") is not None:
        o["x"], o["y"] = g["x"] + dx, g["y"] + dy
    return o


def page_spec(setup: dict, tools: list[str], machine: str | None = None) -> tuple[dict, list[dict]]:
    """The setup as the planner's job_spec, the way js/ws/doc.js toJobSpec builds it on the Plan step, and the
    features it skips: every feature kind the planner knows (faces, engraving and chamfers too), the stack
    under and around the stock (stack_for_api: parallels, a sheet, the soft jaws OtterCNC designed), stock left
    under the part, keep-out areas, each feature's own heights, linking, tool-wear limit and pinned choices,
    and the work offset. The assistant's plan of any setup is then the plan the person's Plan it makes."""
    from intent import fixture as FX
    fr = FX.stock_frame(setup)
    hs = setup.get("heights") or {"clearance": 5, "retract": 2}
    lk = setup.get("linking") or {}
    ko = [[k["x0"] - fr["x0"], k["y0"] - fr["y0"], k["x1"] - fr["x0"], k["y1"] - fr["y0"]] for k in setup.get("keepouts") or []]
    feats, skipped = [], []
    for f in setup.get("features") or []:
        if f.get("suppressed"):
            continue
        kind = SOLVER.get(f.get("kind"))
        if not kind:
            skipped.append({"id": f["id"], "name": f.get("name"), "why": f"{f.get('kind')}: not a feature kind the solver knows"})
            continue
        it = f.get("intent") or {}
        intent = {"tolerance_mm": it.get("tolerance_mm"),
                  "finish": {"ra_um": it["ra_um"]} if (it.get("ra_um") or 0) > 0 else FX._FINISH.get(it.get("finish"), "standard"),
                  "priority": FX._PRI.get(it.get("priority"), "balanced")}
        if (it.get("limits") or {}).get("max_tool_wear"):
            intent["max_tool_wear"] = it["limits"]["max_tool_wear"]
        if ko:
            intent["keep_out"] = ko
        geometry = _shift(f.get("geometry"), -fr["x0"], -fr["y0"])
        if f["kind"] == "face" and not ((f.get("geometry") or {}).get("rect") or (f.get("geometry") or {}).get("polygon")):
            geometry = {**(geometry or {}), "rect": [0, 0, fr["x"], fr["y"]]}
        fh, fl = f.get("heights") or {}, f.get("linking") or {}
        g = {"id": f["id"], "kind": kind, "geometry": geometry,
             "depth": round(float(f["depth"]) + (0 if f["kind"] == "face" else fr["top"]), 4), "intent": intent,
             "heights": {"clearance_mm": fh["clearance"] if fh.get("clearance") is not None else hs.get("clearance"),
                         "retract_mm": fh["retract"] if fh.get("retract") is not None else hs.get("retract")},
             "linking": {"ramp": fl.get("ramp") or lk.get("ramp") or "helix", "lead": fl.get("lead") or lk.get("lead") or "arc",
                         "retract": fl.get("retract") or lk.get("retract") or "minimum"}}
        if f.get("pins"):
            g["pin"] = dict(f["pins"])
        feats.append(g)
    pool = list(tools)
    if any((f.get("intent") or {}).get("tools") == "loaded" for f in setup.get("features") or []):
        pool = pool[:1]
    st = setup.get("stock") or {}
    stock = {"x": round(fr["x"], 3), "y": round(fr["y"], 3), "z": round(fr["z"], 3), "material": st.get("material")}
    if float(st.get("bottom") or 0) > 0:
        stock["bottom"] = round(float(st["bottom"]), 3)
    spec = {"name": setup.get("name"), "machine": machine or setup.get("machine"), "stock": stock, "tools": pool,
            "features": feats,
            "wcs": {"origin": (setup.get("wcs") or {}).get("origin"), "offset_mm": [round(v, 3) for v in _wcs_offset(setup, fr)],
                    "register": (setup.get("post") or {}).get("wcs") or "G54"}}
    stack = stack_for_api(setup.get("stack"))
    if stack:
        spec["stack"] = stack
    return spec, skipped
