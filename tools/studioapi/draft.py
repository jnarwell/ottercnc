"""Agent-drafted parts: 2.5D parametric geometry (outline, holes, pockets, slots, text, each with a
depth) turned into a job document's design sketches and features (tools/studio/js/ws/doc.js's
format), so a connected assistant drafts CAD through the same document the user edits.

    draft = {"thickness": 6, "material": "6061",
             "outline": {"rect": [w, h]} | {"polygon": [[x, y], ...]},       # cut out of the stock
             "holes":   [{"x", "y", "dia", "depth"?}],                       # depth default: through
             "pockets": [{"rect": [x0, y0, x1, y1]} | {"polygon": [...]}, "depth",
                         "islands"?: [[[x, y], ...], ...]],                  # left standing inside
             "slots":   [{"a": [x, y], "b": [x, y], "depth"}],
             "text":    [{"text", "x", "y", "height", "depth"?}],
             "replace": true}                                                # default: replace the part
Coordinates in mm, part's front-left corner at 0, 0, Z down from the top face. "material" is
optional: without it the job keeps the material it has (none, until the person picks one).
"""
from __future__ import annotations

import copy
import itertools
import math
import re
import time

from intent.spec import MATERIALS as _LIB
from studioapi import clearance as CL

MATERIALS = tuple(_LIB)
# the face of the model that points up in a setup (studioapi/stepimport.py's directions)
FACE_WORDS = {"+Z": "top", "-Z": "bottom", "+X": "right", "-X": "left", "+Y": "back", "-Y": "front"}  # the materials library (intent/spec.py)
MAX_ITEMS = 5000  # features of one kind in a draft (a drilled panel: thousands of holes); camdocs caps the job
_seq = itertools.count()


class DraftError(ValueError):
    pass


def _uid(p: str) -> str:
    return f"{p}{int(time.time() * 1000):x}{next(_seq):x}"


def _num(v, name: str, lo: float = -5000, hi: float = 5000, pos: bool = False) -> float:
    if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) or not lo <= v <= hi:
        raise DraftError(f"{name}: a number between {lo} and {hi}")
    if pos and v <= 0:
        raise DraftError(f"{name}: must be above 0")
    return float(v)


HELD_KEYS = {"z", "x", "y", "band_mm", "profile", "profiles", "holes"}


def _ring(v, name: str, x: float, y: float) -> list[list[float]]:
    """A footprint polygon of the held setup: 3 to 5000 points within its box, enclosing an area."""
    if not isinstance(v, list) or not 3 <= len(v) <= 5000:
        raise DraftError(f"{name}: a polygon [[x, y], ...] of 3 to 5000 points")
    pts = [_pt(q, f"{name}[{i}]") for i, q in enumerate(v)]
    if any(not -0.5 <= a <= x + 0.5 or not -0.5 <= b <= y + 0.5 for a, b in pts):
        raise DraftError(f"{name}: every point within the setup's {x:g} x {y:g} mm")
    from shapely.geometry import Polygon
    if Polygon(pts).buffer(0).area <= 1e-6:
        raise DraftError(f"{name}: the polygon encloses no area")
    return pts


def held_of(held, where: str) -> dict:
    """The held block of a later setup, checked: its size, the footprint it stands on (profile, or
    profiles when more than one piece) and the through-holes cut before it (holes)."""
    if not isinstance(held, dict):
        raise DraftError(f"{where}: an object {{x, y, z, profile?, profiles?, holes?}}")
    extra = set(held) - HELD_KEYS
    if extra:
        raise DraftError(f"{where}: unknown {', '.join(sorted(extra))}")
    out = {k: _num(held.get(k), f"{where}.{k}", 0.1, 3000, True) for k in ("x", "y", "z")}
    if held.get("band_mm") is not None:
        out["band_mm"] = _num(held["band_mm"], f"{where}.band_mm", 0, 3000)
    if held.get("profile"):
        out["profile"] = _ring(held["profile"], f"{where}.profile", out["x"], out["y"])
    elif "profile" in held:
        out["profile"] = []
    if held.get("profiles") is not None:
        ps = held["profiles"]
        if not isinstance(ps, list) or not 1 <= len(ps) <= 50:
            raise DraftError(f"{where}.profiles: a list of 1 to 50 polygons")
        out["profiles"] = [_ring(p, f"{where}.profiles[{i}]", out["x"], out["y"]) for i, p in enumerate(ps)]
    hs = held.get("holes") or []
    if not isinstance(hs, list) or len(hs) > 500:
        raise DraftError(f"{where}.holes: a list of at most 500 holes")
    out["holes"] = []
    for i, h in enumerate(hs):
        if not isinstance(h, dict) or set(h) - {"x", "y", "dia", "setup"}:
            raise DraftError(f"{where}.holes[{i}]: {{x, y, dia, setup?}}")
        hole = {"x": _num(h.get("x"), f"{where}.holes[{i}].x"), "y": _num(h.get("y"), f"{where}.holes[{i}].y"),
                "dia": _num(h.get("dia"), f"{where}.holes[{i}].dia", 0.1, 500, True)}
        if h.get("setup") is not None:
            sv = h["setup"]
            if not isinstance(sv, int) or isinstance(sv, bool) or not 1 <= sv <= 6:
                raise DraftError(f"{where}.holes[{i}].setup: the setup it was cut in, 1 to 6")
            hole["setup"] = sv
        out["holes"].append(hole)
    return out


def _pt(v, name: str) -> list[float]:
    if not isinstance(v, (list, tuple)) or len(v) != 2:
        raise DraftError(f"{name}: [x, y]")
    return [_num(v[0], f"{name}.x"), _num(v[1], f"{name}.y")]


def _poly(v, name: str) -> list[list[float]]:
    if not isinstance(v, list) or not 3 <= len(v) <= 2000:
        raise DraftError(f"{name}: 3 to 2000 points")
    return [_pt(p, f"{name}[{i}]") for i, p in enumerate(v)]


def _list(spec: dict, key: str) -> list:
    v = spec.get(key) or []
    if not isinstance(v, list):
        raise DraftError(f"{key}: a list")
    if len(v) > MAX_ITEMS:
        raise DraftError(f"this part has {len(v):,} {key}: OtterCNC takes up to {MAX_ITEMS:,} in one job. "
                         f"Split the drawing into smaller parts")
    return v


MATTERS_TOL = {"fit": 0.02, "tolerance": 0.05, "cosmetic": 0.2, "dontcare": 0.2}
FLOOR_SHARE = 0.5  # a default class keeps at least half its tolerance above the machine floor


def class_tolerance(m: str, floor_mm: float | None) -> float:
    """The tolerance a "what matters" class starts at on this machine. "Tolerance" (a size that
    matters) opens to twice the machine floor when ±0.05 mm is inside it, so marking a size plans on
    a machine that holds ±0.05 mm only with no margin (round 2: X-Carve Pro floor ±0.052 mm). "Fit"
    keeps its ±0.02 mm: a mating size the machine cannot hold is refused and the plan says what it holds."""
    tol = MATTERS_TOL[m]
    if m == "tolerance" and floor_mm and tol * FLOOR_SHARE < floor_mm:
        tol = math.ceil(floor_mm / FLOOR_SHARE * 100.0 - 1e-9) / 100.0
    return tol


def plannable(matters: str, floor_mm: float | None) -> str:
    """The default "what matters" for a new feature on this machine: the asked class when its
    tolerance is at least twice the machine floor (step grid + lost motion), else "tolerance",
    which opens to twice the floor (class_tolerance). So a first part plans with the defaults and
    its sizes stay measured: Check has something to measure on every imported part (UX inventory
    G42: on a router every default fell to "cosmetic" and Check said "Nothing to measure").
    An unknown floor keeps the class."""
    if floor_mm is None or matters not in ("fit", "tolerance"):
        return matters
    if MATTERS_TOL[matters] * FLOOR_SHARE >= floor_mm:
        return matters
    return "tolerance"


def feature(kind: str, name: str, geometry: dict, depth: float, matters: str = "dontcare", source: str = "agent",
            floor_mm: float | None = None) -> dict:
    tol = class_tolerance(matters, floor_mm)
    finish = {"fit": "machined", "tolerance": "machined", "cosmetic": "smooth", "dontcare": "any"}[matters]
    return {"id": _uid("f"), "name": name, "kind": kind, "geometry": geometry, "depth": round(depth, 4),
            "heights": {"clearance": None, "retract": None}, "linking": {"ramp": None, "lead": None, "retract": None},
            "pins": {}, "suppressed": False, "source": source, "matters": matters,
            "intent": {"tolerance_mm": tol, "finish": finish, "priority": "balanced", "tools": "auto", "limits": {}}}


OPEN_EDGE_MM = 13.0     # how far a pocket or slot may run past the part to leave its edge open
OUTLINE_SIDES_MM = 15   # a 6.35 mm groove and 8 mm of stock beyond it


def bounds(f: dict) -> tuple[float, float, float, float] | None:
    """Top-view bounds (x0, y0, x1, y1) of a feature's geometry; text measured in the font."""
    g = f.get("geometry") or {}
    if "cx" in g:
        r = float(g["dia"]) / 2
        return (g["cx"] - r, g["cy"] - r, g["cx"] + r, g["cy"] + r)
    if "rect" in g:
        return tuple(float(v) for v in g["rect"])
    if "polygon" in g:
        xs, ys = [p[0] for p in g["polygon"]], [p[1] for p in g["polygon"]]
        return (min(xs), min(ys), max(xs), max(ys))
    if "paths" in g:
        xs, ys = [p[0] for q in g["paths"] for p in q], [p[1] for q in g["paths"] for p in q]
        return (min(xs), min(ys), max(xs), max(ys))
    if "a" in g:
        return (min(g["a"][0], g["b"][0]), min(g["a"][1], g["b"][1]), max(g["a"][0], g["b"][0]), max(g["a"][1], g["b"][1]))
    if "text" in g:
        from cam import geom
        x0, y0, x1, y1 = geom.text(g["text"], float(g["cap_height"]), g.get("font", "sans")).bounds
        return (x0 + g["x"], y0 + g["y"], x1 + g["x"], y1 + g["y"])
    return None


def centred(g: dict) -> dict:
    """Text geometry whose x, y were given as its middle, as the left end of its baseline (what the font draws from)."""
    b = bounds({"geometry": g})
    cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    return {**g, "x": round(2 * g["x"] - cx, 4), "y": round(2 * g["y"] - cy, 4)}


def layout(setup: dict) -> dict:
    """Where everything is, in part coordinates, and where the part sits from work zero: what an assistant needs to
    centre a thing or say where to put the stock (a real run engraved 5 mm off without it)."""
    from intent import fixture as FX
    from .setupview import _wcs_offset
    r = lambda v: round(v + 0.0, 2)  # noqa: E731
    boxes = [(f, bounds(f)) for f in setup.get("features") or [] if not f.get("suppressed")]
    outs = [b for f, b in boxes if b and f.get("kind") == "profile" and (f.get("geometry") or {}).get("side", "outside") == "outside"]
    fr = FX.stock_frame(setup)
    z = _wcs_offset(setup, fr)
    out = {"features": [{"id": f["id"], "name": f.get("name"), "x": [r(b[0]), r(b[2])], "y": [r(b[1]), r(b[3])],
                         "middle": [r((b[0] + b[2]) / 2), r((b[1] + b[3]) / 2)]} for f, b in boxes[:60] if b],
           "stock_mm": [r(fr["x"]), r(fr["y"]), r(fr["z"])],
           "part_zero_from_work_zero": [r(-fr["x0"] - z[0]), r(-fr["y0"] - z[1])],
           "note": "features are in part coordinates; the program and studio_job_path count from work zero, so add "
                   "part_zero_from_work_zero to compare them. stock_mm is the smallest stock this job expects"}
    if outs:
        x0, y0, x1, y1 = min(b[0] for b in outs), min(b[1] for b in outs), max(b[2] for b in outs), max(b[3] for b in outs)
        out["part"] = {"x": [r(x0), r(x1)], "y": [r(y0), r(y1)], "middle": [r((x0 + x1) / 2), r((y0 + y1) / 2)]}
    return out


def off_part(features: list[dict], f: dict) -> str | None:
    """A plain refusal when feature f reaches outside the part's outline (the outside profiles),
    so a mistyped position never quietly grows the blank. None when it is on the part or the
    part has no outline."""
    outs = [bounds(o) for o in features if o.get("kind") == "profile" and o is not f and o.get("id") != f.get("id")
            and (o.get("geometry") or {}).get("side", "outside") == "outside"]
    outs = [b for b in outs if b]
    b = bounds(f)
    if not outs or b is None or f.get("kind") == "face" or (f.get("kind") == "profile" and (f.get("geometry") or {}).get("side", "outside") == "outside"):
        return None
    x0, y0 = min(o[0] for o in outs), min(o[1] for o in outs)
    x1, y1 = max(o[2] for o in outs), max(o[3] for o in outs)
    tol = 1e-6
    if f.get("kind") in ("pocket", "slot"):
        # an open edge (a rabbet, a dado, a slot in from the side): most of it on the part, a little past the edge
        ix, iy = min(b[2], x1) - max(b[0], x0), min(b[3], y1) - max(b[1], y0)
        if min(ix, iy) >= 0 and ix >= 0.5 * (b[2] - b[0]) and iy >= 0.5 * (b[3] - b[1]):
            tol = OPEN_EDGE_MM
    if b[0] < x0 - tol or b[1] < y0 - tol or b[2] > x1 + tol or b[3] > y1 + tol:
        r = lambda v: f"{round(v, 1):g}"  # noqa: E731 - tenths read plainly ("-2.4", not "-2.44754")
        if f.get("kind") in ("engrave", "vcarve") and b[2] - b[0] > x1 - x0 + tol:
            return (f"{f.get('name') or 'The text'} is {r(b[2] - b[0])} mm long and the part is {r(x1 - x0)} mm wide, "
                    "so it would run off the part: use smaller letters or fewer of them")
        return (f"{f.get('name') or 'This feature'} is off the part: it reaches X {r(b[0])} to {r(b[2])}, "
                f"Y {r(b[1])} to {r(b[3])} mm, and the part is X {r(x0)} to {r(x1)}, Y {r(y0)} to {r(y1)} mm. "
                f"Move it onto the part")
    return None


def build(spec, floor_mm: float | None = None) -> tuple[list[dict], list[dict], dict]:
    """(sketch entities, features, stock) from a draft spec. floor_mm: the machine floor, so
    features the draft does not mark get a "what matters" this machine can plan."""
    if not isinstance(spec, dict):
        raise DraftError("draft: an object (see the tool description)")
    th = _num(spec.get("thickness"), "thickness", 0.1, 300, pos=True)
    mat = spec.get("material")
    if mat is not None and mat not in MATERIALS:
        raise DraftError(f"material: one of {', '.join(MATERIALS)}")
    sk, fs = [], []
    ol = spec.get("outline")
    if ol is not None:
        if not isinstance(ol, dict):
            raise DraftError("outline: {rect: [w, h]} or {polygon: [[x, y], ...]}")
        if "rect" in ol:
            r = ol["rect"]
            if not isinstance(r, (list, tuple)) or len(r) != 2:
                raise DraftError("outline.rect: [width, height]")
            w, h = _num(r[0], "outline width", 0, 3000, True), _num(r[1], "outline height", 0, 3000, True)
            sk.append({"id": _uid("e"), "kind": "rect", "x": 0, "y": 0, "w": w, "h": h, "as": "profile-outside", "depth": th, "name": "Outline"})
            fs.append(feature("profile", "Outline", {"rect": [0, 0, w, h], "side": "outside",
                                                    "tabs": {"count": 4, "width": 6, "height": min(1.5, th / 2)}}, th,
                              plannable("tolerance", floor_mm), floor_mm=floor_mm))
        else:
            pts = _poly(ol.get("polygon"), "outline.polygon")
            sk.append({"id": _uid("e"), "kind": "poly", "pts": pts, "closed": True, "as": "profile-outside", "depth": th, "name": "Outline"})
            fs.append(feature("profile", "Outline", {"polygon": pts, "side": "outside",
                                                    "tabs": {"count": 4, "width": 6, "height": min(1.5, th / 2)}}, th,
                              plannable("tolerance", floor_mm), floor_mm=floor_mm))
    for i, hd in enumerate(_list(spec, "holes"), 1):
        x, y = _pt([hd.get("x"), hd.get("y")], f"holes[{i - 1}]")
        dia = _num(hd.get("dia"), f"holes[{i - 1}].dia", 0, 500, True)
        dep = _num(hd.get("depth", th), f"holes[{i - 1}].depth", 0, 300, True)
        sk.append({"id": _uid("e"), "kind": "circle", "cx": x, "cy": y, "r": dia / 2, "as": "hole", "depth": dep, "name": f"Hole{i}"})
        given = hd.get("matters") in ("fit", "tolerance", "cosmetic", "dontcare")
        # a hole the size of a standard screw clearance hole is a clearance hole, not a fit: it comes
        # in with that clearance's tolerance (so it can be drilled) and says what it was taken for
        cl = None if given else CL.recognise(dia)
        if cl:
            f = feature("hole", f"Hole{i}", {"cx": x, "cy": y, "dia": dia}, dep, "tolerance", floor_mm=floor_mm)
            f["intent"]["tolerance_mm"] = max(cl["tolerance_mm"], f["intent"]["tolerance_mm"])
            f["recognised"] = {k: cl[k] for k in ("label", "screw", "fit", "standard", "size_mm", "tolerance_mm")}
            fs.append(f)
            continue
        fs.append(feature("hole", f"Hole{i}", {"cx": x, "cy": y, "dia": dia}, dep, hd["matters"] if given else plannable("fit", floor_mm),
                          floor_mm=floor_mm))
    for i, pk in enumerate(_list(spec, "pockets"), 1):
        dep = _num(pk.get("depth"), f"pockets[{i - 1}].depth", 0, 300, True)
        if "rect" in pk:
            r = pk["rect"]
            if not isinstance(r, (list, tuple)) or len(r) != 4:
                raise DraftError(f"pockets[{i - 1}].rect: [x0, y0, x1, y1]")
            x0, y0, x1, y1 = (_num(v, f"pockets[{i - 1}].rect") for v in r)
            g = {"rect": [min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)]}
            sk.append({"id": _uid("e"), "kind": "rect", "x": g["rect"][0], "y": g["rect"][1], "w": g["rect"][2] - g["rect"][0],
                       "h": g["rect"][3] - g["rect"][1], "as": "pocket", "depth": dep, "name": f"Pocket{i}"})
        else:
            pts = _poly(pk.get("polygon"), f"pockets[{i - 1}].polygon")
            g = {"polygon": pts}
            sk.append({"id": _uid("e"), "kind": "poly", "pts": pts, "closed": True, "as": "pocket", "depth": dep, "name": f"Pocket{i}"})
        if pk.get("islands"):
            isl = pk["islands"]
            if not isinstance(isl, list) or len(isl) > MAX_ITEMS:
                raise DraftError(f"pockets[{i - 1}].islands: a list of at most {MAX_ITEMS:,} polygons")
            g["islands"] = [_poly(q, f"pockets[{i - 1}].islands[{k}]") for k, q in enumerate(isl)]
        fs.append(feature("pocket", f"Pocket{i}", g, dep, plannable("tolerance", floor_mm), floor_mm=floor_mm))
    for i, sl in enumerate(_list(spec, "slots"), 1):
        a, b = _pt(sl.get("a"), f"slots[{i - 1}].a"), _pt(sl.get("b"), f"slots[{i - 1}].b")
        dep = _num(sl.get("depth"), f"slots[{i - 1}].depth", 0, 300, True)
        sk.append({"id": _uid("e"), "kind": "poly", "pts": [a, b], "closed": False, "as": "slot", "depth": dep, "name": f"Slot{i}"})
        fs.append(feature("slot", f"Slot{i}", {"a": a, "b": b}, dep, plannable("tolerance", floor_mm), floor_mm=floor_mm))
    for i, tx in enumerate(_list(spec, "text"), 1):
        s = tx.get("text")
        if not isinstance(s, str) or not 0 < len(s) <= 200:
            raise DraftError(f"text[{i - 1}].text: 1 to 200 characters")
        x, y = _pt([tx.get("x"), tx.get("y")], f"text[{i - 1}]")
        hh = _num(tx.get("height"), f"text[{i - 1}].height", 0.5, 500, True)
        dep = _num(tx.get("depth", 0.3), f"text[{i - 1}].depth", 0, 50, True)
        g = {"text": s, "cap_height": hh, "x": x, "y": y}
        if tx.get("center"):
            g = centred(g)
            x, y = g["x"], g["y"]
        sk.append({"id": _uid("e"), "kind": "text", "x": x, "y": y, "text": s, "cap": hh, "as": "engrave", "depth": dep, "name": f"Text {s[:20]}"})
        fs.append(feature("engrave", f"Text {s[:20]}", g, dep, "cosmetic"))
    from . import features as FT   # carves are made by the same code as an edit on the Part step
    for i, cv in enumerate(_list(spec, "carves"), 1):
        if not isinstance(cv, dict) or cv.get("kind") not in ("vcarve", "engrave", "face", "chamfer"):
            raise DraftError(f"carves[{i - 1}].kind: vcarve, engrave, face or chamfer")
        doc = {"setups": [{"stock": {"z": th}, "features": fs}]}
        fs.append(FT._new({**doc, "_setup": doc["setups"][0]}, cv, "agent", floor_mm))
    for f in fs:
        why = off_part(fs, f)
        if why:
            raise DraftError(why)
    from intent.camdocs import MAX_FEATURES
    if len(fs) > MAX_FEATURES:
        raise DraftError(f"this part has {len(fs):,} features: OtterCNC takes up to {MAX_FEATURES:,} in one job. "
                         f"Split the drawing into smaller parts")
    if not fs:
        raise DraftError("the draft has nothing to make: give an outline, holes, pockets, slots or text")
    # a part cut out of its stock needs stock left outside the cut for its tabs to hold on to: 5 mm all round was
    # narrower than the 6.35 mm cutter's groove, so the tabs held nothing
    stock = {"mode": "model", "x": 0, "y": 0, "z": th, "sides": OUTLINE_SIDES_MM if spec.get("outline") else 5, "top": 0, "bottom": 0}
    if mat is not None:
        stock["material"] = mat
    return sk, fs, stock


def blank_doc(title: str = "New job", machine: str | None = None, material: str | None = None) -> dict:
    """A new job's document, as the page's + makes it (studio/js/ws/doc.js newDoc and newSetup; a test
    holds the two equal). For an assistant that starts a job (POST /api/jobs/<job>/draft {new: true})."""
    m = machine or "shapeoko-4xl"
    setup = {"id": _uid("s"), "name": "Setup 1", "machine": m, "op": "milling",
             "stock": {"mode": "fixed", "x": 120, "y": 60, "z": 12, "material": material or "6061", "sides": 2,
                       "top": 1, "bottom": 0},
             "wcs": {"orientation": "stock", "origin": "top-front-left", "probe": [0, 0, 0]},
             "fixtures": [], "keepouts": [], "stack": {"version": 1, "under": "auto"},
             "heights": {"clearance": 5, "retract": 2}, "linking": {"ramp": "helix", "lead": "arc", "retract": "minimum"},
             "post": {"program": "1001", "comment": "", "wcs": "G54", "post": "grbl-shapeoko", "folder": "jobs/"},
             "tools": ["102", "201", "112"], "features": []}
    return {"version": 1, "name": title, "units": "mm", "machine": m, "setups": [setup],
            "design": {"sketches": [], "regions": [], "history": []},
            "job": {"material": material, "quantity": 1, "priority": "balanced", "part": None, "plan": None, "setup": {},
                    "cut": None, "check": None, "stale": [], "log": []}}


def apply(doc: dict, spec: dict, floor_mm: float | None = None) -> dict:
    """A new document with the draft as its part (replace, default) or added to it."""
    sk, fs, stock = build(spec, floor_mm)
    out = copy.deepcopy(doc)
    setups = out.get("setups") or []
    if not setups:
        raise DraftError("the job document has no setup")
    s0 = setups[0]
    replace = spec.get("replace", True) is not False
    s0["features"] = fs if replace else list(s0.get("features") or []) + fs
    s0["stock"] = {**(s0.get("stock") or {}), **stock}
    if replace:   # another part: the blank measured for the one before is asked for again
        s0["stock"].pop("blank", None)
    later = spec.get("setups") or []
    if not isinstance(later, list) or len(later) > 5:
        raise DraftError("setups: a list of at most 5 later setups (each a draft with up and held)")
    if replace:
        # a part brought in again replaces every setup after the first, its fixtures with them
        out["setups"] = setups = [s0]
        for k in ("up", "frame"):
            s0.pop(k, None)
        (out.get("job") or {}).pop("per_setup", None)
    if replace and re.fullmatch(r"Setup 1 \((?:%s) face up\)" % "|".join(FACE_WORDS.values()), str(s0.get("name") or "")):
        s0["name"] = "Setup 1"   # the name an earlier import gave it; a name the person typed is kept
    if spec.get("up") in FACE_WORDS:
        s0["up"], s0["frame"] = spec["up"], spec.get("frame")
        if later:
            s0["name"] = f"Setup 1 ({FACE_WORDS[spec['up']]} face up)"
    for n, sub in enumerate(later, 2):
        if not isinstance(sub, dict) or sub.get("up") not in FACE_WORDS or not isinstance(sub.get("held"), dict):
            raise DraftError(f"setups[{n - 2}]: a draft with up ({', '.join(FACE_WORDS)}) and held")
        _sk, sfs, _st = build({**sub, "outline": None}, floor_mm)
        held = held_of(sub["held"], f"setups[{n - 2}].held")
        z, x, y = held["z"], held["x"], held["y"]
        st = {**s0["stock"], "mode": "fixed", "x": x, "y": y, "z": z, "sides": 0, "top": 0, "bottom": 0}
        # where each feature must sit relative to the faces this setup is held by: ISO 2768-m for their
        # size until the person says otherwise (intent.fixture.position_default); its size keeps the class
        from intent.fixture import position_default
        pos = position_default(x, y)
        for f in sfs:
            f["intent"] = {**f["intent"], "position_mm": pos}
        sid = _uid("s")
        setups.append({**copy.deepcopy({k: v for k, v in s0.items() if k not in ("features", "stack", "fixture")}),
                       "id": sid, "name": f"Setup {n} ({FACE_WORDS[sub['up']]} face up)", "role": "part",
                       "up": sub["up"], "frame": sub.get("frame"), "held": held, "stock": st, "features": sfs,
                       "post": {**(s0.get("post") or {}), "program": f"{(s0.get('post') or {}).get('program', '1001')}-op{n}",
                                "comment": f"{FACE_WORDS[sub['up']]} face up"},
                       "stack": {"version": 1, "under": "auto"}})
    des = out.get("design") or {"sketches": [], "regions": [], "history": []}
    des["sketches"] = sk if replace else list(des.get("sketches") or []) + sk
    out["design"] = des
    job = out.get("job") or {}
    out["job"] = {**job, "material": stock.get("material", job.get("material")), "part": {"source": "draft", "by": "assistant"},
                  "stale": sorted(set((job.get("stale") or []) + ["plan", "setup", "cut", "check"]))}
    return out
