"""Feature editing on a job's intent document (tools/studio/js/ws/doc.js format): the one
implementation behind POST /api/jobs/<job>/features, the agent CLI (`feature`) and MCP
(studio_edit_feature), so a person and an agent make the same edits.

    {"op": "add", "kind": "hole",    "x", "y", "dia", "depth"}
    {"op": "add", "kind": "pocket",  "rect": [x0, y0, x1, y1] | "polygon": [[x, y], ...], "depth", "islands"?}
    {"op": "add", "kind": "vcarve",  "rect" | "polygon", "islands"?, "depth"?}: a shape carved with a V-bit
    {"op": "add", "kind": "engrave", "paths": [[[x, y], ...], ...] | "rect" | "polygon", "depth"?}: lines
    {"op": "add", "kind": "face",    "rect"? | "polygon"?, "depth"?}: skims the top flat (no shape: all of it)
    {"op": "add", "kind": "chamfer", "rect" | "polygon" | "paths", "width"}: a bevel along edges, V-bit
    ("islands": [[[x, y], ...], ...] outlines left standing inside a pocket or a V-carved shape)
    {"op": "add", "kind": "slot",    "a": [x, y], "b": [x, y], "depth", "width"?} (no width: the tool's)
    {"op": "add", "kind": "profile", "rect" | "polygon", "side": "outside"|"inside", "depth"?}
    {"op": "add", "kind": "text",    "text", "x", "y", "height", "depth"?, "style": "engrave"|"vcarve"}
    (any add: "matters"? fit|tolerance|cosmetic|dontcare; without it a hole is a fit, a pocket, slot or
     profile a tolerance, text cosmetic)
    {"op": "update", "id", any of: depth, name, x, y, dia, rect, polygon, a, b, width, text, height, side, islands, paths,
                     as (pocket | vcarve: the same shape cut the other way)}
    {"op": "mark",   "id", "matters": fit|tolerance|cosmetic|dontcare, "tolerance_mm"?, "position_mm"?, "finish"?, "ra_um"?}
    {"op": "remove", "id"}
    {"op": "job",    "quantity"?, "deadline"? (YYYY-MM-DD), "priority"?}
    {"op": "hold",   "setup", "pick": aluminium|steel (soft jaws) | screws|clamps|tape (a plate)}: how a
                     setup after the first is held (intent/fixture.py designs the fixture again)
    {"op": "outline", "hold": softjaws|vise|mine|blank}: on a mill, how a part whose outline goes through
                     it is held (intent/fixture.py hold_question; the setups are made from the answer)
    {"op": "machine", "machine"?}: plan the job for another machine (over HTTP and MCP: the one in use by default)

Any edit may name "setup" (a setup id): it then applies to that setup (default: setup 1). A
fixture setup (intent/fixture.py) takes only "job": it is designed from the part, marks included. All on the setup's top face, in mm from the part's front-left corner, Z down from the top.
apply() returns (a new document, the feature or job it changed); it never mutates its input and
marks the later steps stale.
"""
from __future__ import annotations

import copy
import math
import datetime as dt

from .draft import DraftError, _num, _poly, _pt, centred, feature, off_part, plannable

KINDS = ("hole", "pocket", "slot", "profile", "text", "vcarve", "engrave", "face", "chamfer")
MAX_PATHS, MAX_PATH_POINTS = 2000, 100_000
MATTERS = {"fit": (0.02, "machined"), "tolerance": (0.05, "machined"), "cosmetic": (0.2, "smooth"),
           "dontcare": (0.2, "any")}
FINISHES = ("any", "machined", "smooth", "fine")
PRIORITIES = ("fastest", "balanced", "accurate")
LATER = ["plan", "setup", "cut", "check"]


class FeatureError(ValueError):
    pass


def _stock_depth(doc: dict) -> float:
    st = doc.get("_setup", doc["setups"][0]).get("stock") or {}
    return float(st.get("z") or 0) + float(st.get("top") or 0) + float(st.get("bottom") or 0)


def _depth(doc: dict, v, name: str = "depth") -> float:
    lim = _stock_depth(doc) + 0.3
    return _num(v, f"{name} (mm, at most the stock thickness {lim - 0.3:g} + 0.3)", 0, lim, pos=True)


def _rect(v, name: str) -> list[float]:
    if not isinstance(v, (list, tuple)) or len(v) != 4:
        raise DraftError(f"{name}: [x0, y0, x1, y1]")
    x0, y0, x1, y1 = (_num(c, name) for c in v)
    if x0 == x1 or y0 == y1:
        raise DraftError(f"{name}: needs a width and a height")
    return [min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)]


def _region(b: dict, kind: str) -> dict:
    if "rect" in b:
        return {"rect": _rect(b["rect"], f"{kind}.rect")}
    if "polygon" in b:
        return {"polygon": _poly(b["polygon"], f"{kind}.polygon")}
    raise DraftError(f"{kind}: give rect [x0, y0, x1, y1] or polygon [[x, y], ...]")


def _islands(v, kind: str) -> list:
    """Outlines left standing; [x0, y0, x1, y1] is a rectangle."""
    if not isinstance(v, list) or len(v) > MAX_PATHS:
        raise DraftError(f"{kind}.islands: a list of at most {MAX_PATHS:,} outlines")
    return [_rect(r, f"{kind}.islands[{i}]") if isinstance(r, (list, tuple)) and len(r) == 4
            and not any(isinstance(c, (list, tuple)) for c in r) else _poly(r, f"{kind}.islands[{i}]") for i, r in enumerate(v)]


def _paths(v, kind: str) -> list:
    if not isinstance(v, list) or not 0 < len(v) <= MAX_PATHS:
        raise DraftError(f"{kind}.paths: 1 to {MAX_PATHS:,} lines, each [[x, y], ...]")
    if any(not isinstance(p, list) or len(p) < 2 for p in v):
        raise DraftError(f"{kind}.paths: each line needs at least 2 points")
    if sum(len(p) for p in v) > MAX_PATH_POINTS:
        raise DraftError(f"{kind}.paths: more than {MAX_PATH_POINTS:,} points: simplify the drawing")
    return [[_pt(q, f"{kind}.paths[{i}][{k}]") for k, q in enumerate(p)] for i, p in enumerate(v)]


def _stood(b: dict, kind: str) -> dict:
    return {"islands": _islands(b["islands"], kind)} if b.get("islands") else {}


def _next_name(doc: dict, stem: str) -> str:
    names = {f.get("name") for f in doc.get("_setup", doc["setups"][0])["features"]}
    n = 1
    while f"{stem}{n}" in names:
        n += 1
    return f"{stem}{n}"


def _new(doc: dict, b: dict, by: str, floor_mm: float | None = None) -> dict:
    f = _new_kind(doc, b, by, floor_mm)
    m = b.get("matters")
    if m is None:
        return f
    if m not in MATTERS:
        raise DraftError(f"matters: one of {', '.join(MATTERS)}")
    tol, fin = MATTERS[m]
    return {**f, "matters": m, "intent": {**f["intent"], "tolerance_mm": tol, "finish": fin}}


def _new_kind(doc: dict, b: dict, by: str, floor_mm: float | None = None) -> dict:
    kind = b.get("kind")
    if kind not in KINDS:
        raise DraftError(f"kind: one of {', '.join(KINDS)}")
    name = str(b.get("name") or "").strip()[:80]
    if kind == "hole":
        x, y = _pt([b.get("x"), b.get("y")], "hole (x, y)")
        g = {"cx": x, "cy": y, "dia": _num(b.get("dia"), "hole dia", 0, 500, True)}
        return feature("hole", name or _next_name(doc, "Hole"), g, _depth(doc, b.get("depth", _stock_depth(doc))),
                       plannable("fit", floor_mm), by, floor_mm)
    if kind == "pocket":
        return feature("pocket", name or _next_name(doc, "Pocket"), {**_region(b, "pocket"), **_stood(b, "pocket")}, _depth(doc, b.get("depth")),
                       plannable("tolerance", floor_mm), by, floor_mm)
    if kind == "slot":
        g = {"a": _pt(b.get("a"), "slot.a"), "b": _pt(b.get("b"), "slot.b")}
        if g["a"] == g["b"]:
            raise DraftError("slot: the start and end must differ")
        if b.get("width") is not None:
            g["width"] = _num(b["width"], "slot width", 0, 500, True)
        return feature("slot", name or _next_name(doc, "Slot"), g, _depth(doc, b.get("depth")),
                       plannable("tolerance", floor_mm), by, floor_mm)
    if kind == "profile":
        side = b.get("side", "outside")
        if side not in ("outside", "inside"):
            raise DraftError("profile.side: outside or inside")
        dep = _depth(doc, b.get("depth", _stock_depth(doc)))
        g = {**_region(b, "profile"), "side": side,
             "tabs": {"count": 4 if side == "outside" else 0, "width": 6, "height": min(1.5, dep / 2)}}
        return feature("profile", name or _next_name(doc, "Profile"), g, dep, plannable("tolerance", floor_mm), by, floor_mm)
    if kind == "vcarve" and "text" not in b:
        g = {**_region(b, "vcarve"), **_stood(b, "vcarve")}
        return feature("vcarve", name or _next_name(doc, "V-carve"), g, _depth(doc, b.get("depth", min(2.0, _stock_depth(doc)))),
                       "cosmetic", by)
    if kind == "engrave" and "text" not in b:
        g = {"paths": _paths(b["paths"], "engrave")} if "paths" in b else _region(b, "engrave")
        return feature("engrave", name or _next_name(doc, "Engrave"), g, _depth(doc, b.get("depth", 0.3)), "cosmetic", by)
    if kind == "face":
        # no shape: the whole top of the blank, worked out when it is planned (kept as a rectangle it would
        # count as part of the part, and the blank would grow around it)
        g = _region(b, "face") if "rect" in b or "polygon" in b else {}
        return feature("face", name or _next_name(doc, "Face"), g, _depth(doc, b.get("depth", 0.5)), "cosmetic", by)
    if kind == "chamfer":
        g = {"paths": _paths(b["paths"], "chamfer")} if "paths" in b else _region(b, "chamfer")
        g["width"] = _num(b.get("width"), "chamfer width", 0.05, 10)
        return feature("chamfer", name or _next_name(doc, "Chamfer"), g, _depth(doc, g["width"]), "cosmetic", by)
    s = b.get("text")
    if not isinstance(s, str) or not 0 < len(s) <= 200:
        raise DraftError("text: 1 to 200 characters")
    x, y = _pt([b.get("x"), b.get("y")], "text (x, y)")
    hh = _num(b.get("height"), "text height", 0.5, 500, True)
    style = b.get("style", kind if kind in ("engrave", "vcarve") else "engrave")
    if style not in ("engrave", "vcarve"):
        raise DraftError("text.style: engrave or vcarve")
    g = {"text": s, "cap_height": hh, "x": x, "y": y, "font": _font(b.get("font", "sans")),
         **({"angle": 90} if style == "vcarve" else {})}
    if b.get("center"):
        g = centred(g)
    dep = _depth(doc, b.get("depth", 0.3 if style == "engrave" else 2.0))
    return feature(style, name or f"Text {s[:20]}", g, dep, "cosmetic", by)


def _font(v) -> str:
    from cam.geom import FONTS
    if v not in FONTS:
        raise DraftError(f"text.font: one of {', '.join(FONTS)}")
    return v


def _updated(doc: dict, f: dict, b: dict) -> dict:
    g = dict(f.get("geometry") or {})
    out = {**f}
    if "depth" in b:
        out["depth"] = round(_depth(doc, b["depth"]), 4)
    if "name" in b:
        nm = str(b["name"] or "").strip()[:80]
        if not nm:
            raise DraftError("name: not empty")
        out["name"] = nm
    if "cx" in g:
        if "x" in b:
            g["cx"] = _num(b["x"], "x")
        if "y" in b:
            g["cy"] = _num(b["y"], "y")
        if "dia" in b:
            g["dia"] = _num(b["dia"], "dia", 0, 500, True)
            if out.get("recognised") and abs(g["dia"] - float(out["recognised"].get("size_mm") or 0)) > 0.02:
                out.pop("recognised")   # a new size is no longer the clearance hole it was read as
    if "text" in g:
        if "x" in b:
            g["x"] = _num(b["x"], "x")
        if "y" in b:
            g["y"] = _num(b["y"], "y")
        if "text" in b:
            if not isinstance(b["text"], str) or not 0 < len(b["text"]) <= 200:
                raise DraftError("text: 1 to 200 characters")
            g["text"] = b["text"]
        if "height" in b:
            g["cap_height"] = _num(b["height"], "text height", 0.5, 500, True)
        if "font" in b:
            g["font"] = _font(b["font"])
        if b.get("center"):
            if "x" not in b or "y" not in b:
                raise DraftError("center: give x and y, where the middle of the text goes")
            g = centred(g)
    if "rect" in b:
        if "rect" not in g and "polygon" not in g:
            raise DraftError(f"{f['name']} has no rectangle to resize")
        g.pop("polygon", None)
        g["rect"] = _rect(b["rect"], "rect")
    if "polygon" in b:
        g.pop("rect", None)
        g["polygon"] = _poly(b["polygon"], "polygon")
    if "a" in b or "b" in b:
        if "a" not in g:
            raise DraftError(f"{f['name']} is not a slot")
        g["a"] = _pt(b.get("a", g["a"]), "a")
        g["b"] = _pt(b.get("b", g["b"]), "b")
        if g["a"] == g["b"]:
            raise DraftError(f"{f['name']}: the start and end must differ: a slot needs a length")
    if "paths" in b:
        if f["kind"] not in ("engrave", "chamfer") or "text" in g:
            raise DraftError("paths: on engraved lines or a chamfer")
        g.pop("rect", None), g.pop("polygon", None)
        g["paths"] = _paths(b["paths"], f["kind"])
    if "islands" in b:
        if f["kind"] not in ("pocket", "vcarve") or "text" in g:
            raise DraftError("islands: on a pocket or a V-carved shape")
        g.pop("islands", None)
        g.update(_stood(b, f["kind"]))
    if "as" in b:
        if f["kind"] not in ("pocket", "vcarve") or "text" in g or b["as"] not in ("pocket", "vcarve"):
            raise DraftError("as: pocket or vcarve, on a pocket or a V-carved shape")
        if b["as"] != f["kind"]:
            out = {**feature(b["as"], out["name"], g, out["depth"], "cosmetic" if b["as"] == "vcarve" else "tolerance", f.get("source", "studio")),
                   "id": f["id"]}
    if "width" in b and f["kind"] == "chamfer":
        g["width"] = _num(b["width"], "chamfer width", 0.05, 10)
        out["depth"] = round(_depth(doc, g["width"]), 4)
    elif "width" in b:
        if "a" not in g:
            raise DraftError(f"{f['name']} is not a slot")
        if b["width"] is None:
            g.pop("width", None)  # the tool's own width
        else:
            g["width"] = _num(b["width"], "slot width", 0, 500, True)
    if "side" in b:
        if f["kind"] != "profile" or b["side"] not in ("outside", "inside"):
            raise DraftError("side: outside or inside, on a profile")
        g["side"] = b["side"]
    out["geometry"] = g
    return out


def class_tolerance(m: str, floor_mm: float | None) -> float:
    """The tolerance a "what matters" class starts at on this machine (studioapi.draft.class_tolerance)."""
    from .draft import class_tolerance as ct
    return ct(m, floor_mm)


def _marked(f: dict, b: dict, floor_mm: float | None = None) -> dict:
    if b.get("position_mm") is not None and not ({"matters", "tolerance_mm", "finish", "ra_um"} & set(b)):
        # only the position: the size, its class and finish stay as they are
        return {**f, "intent": {**(f.get("intent") or {}),
                                "position_mm": round(_num(b["position_mm"], "position_mm (± mm from the held faces)", 0, 10, True), 4)}}
    m = b.get("matters", f.get("matters") or "dontcare")
    if m not in MATTERS:
        raise DraftError(f"matters: one of {', '.join(MATTERS)}")
    tol, fin = class_tolerance(m, floor_mm), MATTERS[m][1]
    it = {**(f.get("intent") or {}), "tolerance_mm": tol, "finish": fin}
    it.pop("ra_um", None)
    if b.get("tolerance_mm") is not None:
        it["tolerance_mm"] = round(_num(b["tolerance_mm"], "tolerance_mm (± mm)", 0, 10, True), 4)
    if b.get("position_mm") is not None:
        # where the feature must sit relative to the faces its setup is held by (intent.fixture)
        it["position_mm"] = round(_num(b["position_mm"], "position_mm (± mm from the held faces)", 0, 10, True), 4)
    if b.get("finish") is not None:
        if b["finish"] not in FINISHES:
            raise DraftError(f"finish: one of {', '.join(FINISHES)}")
        it["finish"] = b["finish"]
    if b.get("ra_um") is not None:
        it["ra_um"] = round(_num(b["ra_um"], "ra_um (surface roughness Ra, µm)", 0, 50, True), 3)
    out = {**f, "matters": m, "intent": it}
    if m != f.get("matters"):
        out.pop("recognised", None)   # the person chose something else than the clearance hole it was read as
    return out


def _job(doc: dict, b: dict) -> dict:
    j = dict(doc.get("job") or {})
    if "quantity" in b:
        q = b["quantity"]
        if not isinstance(q, int) or isinstance(q, bool) or not 1 <= q <= 100000:
            raise DraftError("quantity: a whole number from 1")
        j["quantity"] = q
    if "deadline" in b:
        d = b["deadline"]
        if d is not None:
            try:
                d = dt.date.fromisoformat(str(d)).isoformat()
            except ValueError:
                raise DraftError("deadline: a date, YYYY-MM-DD (or null for none)") from None
        j["deadline"] = d
    if "priority" in b:
        if b["priority"] not in PRIORITIES:
            raise DraftError(f"priority: one of {', '.join(PRIORITIES)}")
        j["priority"] = b["priority"]
    if "material" in b:
        from .draft import MATERIALS
        if b["material"] not in MATERIALS:
            raise DraftError(f"material: one of {', '.join(MATERIALS)}")
        j["material"] = b["material"]
        for s in doc.get("setups") or []:   # the fixture setups keep the material of their own blank
            if s.get("role") != "fixture":
                s["stock"] = {**(s.get("stock") or {}), "material": b["material"]}
        j["stale"] = sorted(set((j.get("stale") or []) + LATER))
        j["per_setup"] = {k: {**v, "stale": sorted(set((v.get("stale") or []) + LATER))} for k, v in (j.get("per_setup") or {}).items()}
        if not j["per_setup"]:
            del j["per_setup"]
    return j


ADD_KEYS = {"hole": {"x", "y", "dia", "depth"}, "pocket": {"rect", "polygon", "islands", "depth"},
            "slot": {"a", "b", "width", "depth"}, "profile": {"rect", "polygon", "side", "depth"},
            "text": {"text", "x", "y", "height", "depth", "style", "font", "center"},
            "face": {"rect", "polygon", "depth"}, "chamfer": {"rect", "polygon", "paths", "width"}}
ADD_KEYS["vcarve"] = ADD_KEYS["text"] | {"rect", "polygon", "islands"}
ADD_KEYS["engrave"] = ADD_KEYS["text"] | {"rect", "polygon", "paths"}
UPDATE_KEYS = {"id", "name", "depth", "x", "y", "dia", "rect", "polygon", "a", "b", "width", "text", "height", "font", "side",
               "center", "islands", "paths", "as"}


def _known(b: dict, op: str) -> None:
    """Refuse what this edit would not use: tabs, a thread or a counterbore sent here was accepted and never cut."""
    if op == "add" and b.get("kind") in KINDS:
        ok, what = ADD_KEYS[b["kind"]] | {"kind", "name", "matters"}, f"a new {b['kind']}"
    elif op == "update":
        ok, what = UPDATE_KEYS, "an update"
    else:
        return
    bad = sorted(k for k in b if k not in ok | {"op", "setup", "base_rev", "by", "label"} and b[k] is not None)
    if bad:
        raise DraftError(f"{what} does not take {', '.join(bad)}: it would not be cut. It takes {', '.join(sorted(ok - {'kind'}))}")


def apply(doc: dict, b: dict, by: str = "studio", floor_mm: float | None = None) -> tuple[dict, dict]:
    """floor_mm: the job machine's floor (step grid + lost motion), so a new feature's default
    "what matters" is one this machine can plan (draft.plannable)."""
    if not isinstance(b, dict):
        raise FeatureError("an edit is an object with an op")
    op = b.get("op")
    if not isinstance(doc, dict) or not doc.get("setups"):
        raise FeatureError("the job document has no setup")
    out = copy.deepcopy(doc)
    sid = b.get("setup")
    s0 = next((s for s in out["setups"] if s.get("id") == sid), None) if sid else out["setups"][0]
    if s0 is None:
        raise FeatureError(f"no setup {sid!r} in this job")
    # a fixture is designed again from the part before every plan, and its pocket's tolerance is what the
    # part's locating rests on (intent.fixture.clearance): a mark on it would be thrown away or, kept,
    # undo the position the setup was promised. Its tolerances follow the part's.
    if s0.get("role") == "fixture" and op == "mark":
        raise FeatureError(f"{s0.get('name')} is a fixture OtterCNC designs from the part: its tolerances follow the part's "
                           "and this machine's. Change what matters on the part's features instead")
    if s0.get("role") == "fixture" and op != "job":
        raise FeatureError(f"{s0.get('name')} is a fixture OtterCNC designs from the part: change the part, not the fixture")
    fs = list(s0.get("features") or [])
    try:
        _known(b, op)
        if op == "job":
            out["job"] = _job(out, b)
            return out, out["job"]
        if op == "machine":
            # the whole job moves: every setup is planned again for that machine
            mid = b.get("machine")
            if not isinstance(mid, str) or not mid:
                raise DraftError("machine: a machine's id")
            out["machine"] = mid
            for s in out["setups"]:
                s["machine"] = mid
            job = out.get("job") or {}
            per = {k: {**v, "stale": sorted(set((v.get("stale") or []) + LATER))} for k, v in (job.get("per_setup") or {}).items()}
            out["job"] = {**job, "stale": sorted(set((job.get("stale") or []) + LATER)), **({"per_setup": per} if per else {})}
            return out, {"machine": mid}
        if op == "hold":
            # how a setup after the first is held (intent.fixture.options): the fixture is designed again
            pick = b.get("pick")
            if not s0.get("held"):
                raise DraftError(f"{s0.get('name')} is held as the job's first setup, not by a fixture OtterCNC designs")
            if pick not in ("aluminium", "steel", "screws", "clamps", "tape"):
                raise DraftError("pick: aluminium | steel (soft jaws) or screws | clamps | tape (a router's plate)")
            s0["fixture_pick"] = pick
            f = {"setup": s0["id"], "pick": pick}
        elif op == "outline":
            # how a part whose outline goes through it is held on a mill (intent.fixture.hold_question):
            # the answer is kept on the setup and the setups are made from it (intent.fixture.faceoff)
            from intent.fixture import OUTLINE_HOLD
            hold = b.get("hold")
            if hold not in OUTLINE_HOLD:
                raise DraftError(f"hold: one of {' | '.join(OUTLINE_HOLD)}")
            if s0.get("faceoff") or s0.get("role") == "fixture":
                raise DraftError(f"{s0.get('name')} is a setup OtterCNC made: answer on the part's first setup")
            s0["outline_hold"] = hold
            s0.pop("faceoff", None)
            f = {"setup": s0["id"], "hold": hold}
        elif op == "add":
            f = _new({**out, "_setup": s0}, b, by, floor_mm)
            why = off_part(fs, f)
            if why:
                raise DraftError(why)
            s0["features"] = [*fs, f]
        elif op in ("update", "mark", "remove"):
            fid = b.get("id")
            cur = next((x for x in fs if x.get("id") == fid), None)
            if cur is None:
                raise DraftError(f"no feature {fid!r} in this job (ids: {', '.join(x['id'] for x in fs)[:300]})")
            if op == "remove":
                f = cur
                s0["features"] = [x for x in fs if x is not cur]
            else:
                f = _updated({**out, "_setup": s0}, cur, b) if op == "update" else _marked(cur, b, floor_mm)
                rest = [x for x in fs if x is not cur]
                if op == "update":
                    # the edited feature against the outline, and when the outline itself moved, the rest against it
                    why = off_part(rest, f) or next((w for w in (off_part([f, *rest], x) for x in rest) if w), None)
                    if why:
                        raise DraftError(why)
                s0["features"] = [f if x is cur else x for x in fs]
        else:
            raise DraftError("op: add | update | mark | remove | job | hold | outline | machine")
    except DraftError as exc:
        raise FeatureError(str(exc)) from None
    job = out.get("job") or {}
    if s0 is not out["setups"][0]:  # a later setup keeps its own step state (job.per_setup)
        per = dict(job.get("per_setup") or {})
        st = dict(per.get(s0["id"]) or {})
        per[s0["id"]] = {**st, "stale": sorted(set((st.get("stale") or []) + LATER))}
        out["job"] = {**job, "per_setup": per}
        return out, f
    out["job"] = {**job, "stale": sorted(set((job.get("stale") or []) + LATER))}
    return out, f
