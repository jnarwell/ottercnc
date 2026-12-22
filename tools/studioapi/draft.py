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
import time

from intent.spec import MATERIALS as _LIB

MATERIALS = tuple(_LIB)  # the materials library (intent/spec.py)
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
LOOSER = ("fit", "tolerance", "cosmetic")
FLOOR_SHARE = 0.5  # a default class keeps at least half its tolerance above the machine floor


def plannable(matters: str, floor_mm: float | None) -> str:
    """The default "what matters" for a new feature on this machine: the asked class when its
    tolerance is at least twice the machine floor (step grid + lost motion), else the next
    looser one, so a first part plans with the defaults. An unknown floor keeps the class."""
    if floor_mm is None or matters not in LOOSER:
        return matters
    for m in LOOSER[LOOSER.index(matters):]:
        if MATTERS_TOL[m] * FLOOR_SHARE >= floor_mm:
            return m
    return "cosmetic"


def feature(kind: str, name: str, geometry: dict, depth: float, matters: str = "dontcare", source: str = "agent") -> dict:
    tol = MATTERS_TOL[matters]
    finish = {"fit": "machined", "tolerance": "machined", "cosmetic": "smooth", "dontcare": "any"}[matters]
    return {"id": _uid("f"), "name": name, "kind": kind, "geometry": geometry, "depth": round(depth, 4),
            "heights": {"clearance": None, "retract": None}, "linking": {"ramp": None, "lead": None, "retract": None},
            "pins": {}, "suppressed": False, "source": source, "matters": matters,
            "intent": {"tolerance_mm": tol, "finish": finish, "priority": "balanced", "tools": "auto", "limits": {}}}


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
    if "a" in g:
        return (min(g["a"][0], g["b"][0]), min(g["a"][1], g["b"][1]), max(g["a"][0], g["b"][0]), max(g["a"][1], g["b"][1]))
    if "text" in g:
        from cam import geom
        x0, y0, x1, y1 = geom.text(g["text"], float(g["cap_height"])).bounds
        return (x0 + g["x"], y0 + g["y"], x1 + g["x"], y1 + g["y"])
    return None


def off_part(features: list[dict], f: dict) -> str | None:
    """A plain refusal when feature f reaches outside the part's outline (the outside profiles),
    so a mistyped position never quietly grows the blank. None when it is on the part or the
    part has no outline."""
    outs = [bounds(o) for o in features if o.get("kind") == "profile" and o is not f and o.get("id") != f.get("id")
            and (o.get("geometry") or {}).get("side", "outside") == "outside"]
    outs = [b for b in outs if b]
    b = bounds(f)
    if not outs or b is None or (f.get("kind") == "profile" and (f.get("geometry") or {}).get("side", "outside") == "outside"):
        return None
    x0, y0 = min(o[0] for o in outs), min(o[1] for o in outs)
    x1, y1 = max(o[2] for o in outs), max(o[3] for o in outs)
    tol = 1e-6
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
                                                    "tabs": {"count": 4, "width": 6, "height": min(1.5, th / 2)}}, th))
        else:
            pts = _poly(ol.get("polygon"), "outline.polygon")
            sk.append({"id": _uid("e"), "kind": "poly", "pts": pts, "closed": True, "as": "profile-outside", "depth": th, "name": "Outline"})
            fs.append(feature("profile", "Outline", {"polygon": pts, "side": "outside",
                                                    "tabs": {"count": 4, "width": 6, "height": min(1.5, th / 2)}}, th))
    for i, hd in enumerate(_list(spec, "holes"), 1):
        x, y = _pt([hd.get("x"), hd.get("y")], f"holes[{i - 1}]")
        dia = _num(hd.get("dia"), f"holes[{i - 1}].dia", 0, 500, True)
        dep = _num(hd.get("depth", th), f"holes[{i - 1}].depth", 0, 300, True)
        sk.append({"id": _uid("e"), "kind": "circle", "cx": x, "cy": y, "r": dia / 2, "as": "hole", "depth": dep, "name": f"Hole{i}"})
        fs.append(feature("hole", f"Hole{i}", {"cx": x, "cy": y, "dia": dia}, dep, hd["matters"] if hd.get("matters") in ("fit", "tolerance", "cosmetic", "dontcare") else plannable("fit", floor_mm)))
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
        fs.append(feature("pocket", f"Pocket{i}", g, dep, plannable("tolerance", floor_mm)))
    for i, sl in enumerate(_list(spec, "slots"), 1):
        a, b = _pt(sl.get("a"), f"slots[{i - 1}].a"), _pt(sl.get("b"), f"slots[{i - 1}].b")
        dep = _num(sl.get("depth"), f"slots[{i - 1}].depth", 0, 300, True)
        sk.append({"id": _uid("e"), "kind": "poly", "pts": [a, b], "closed": False, "as": "slot", "depth": dep, "name": f"Slot{i}"})
        fs.append(feature("slot", f"Slot{i}", {"a": a, "b": b}, dep, plannable("tolerance", floor_mm)))
    for i, tx in enumerate(_list(spec, "text"), 1):
        s = tx.get("text")
        if not isinstance(s, str) or not 0 < len(s) <= 200:
            raise DraftError(f"text[{i - 1}].text: 1 to 200 characters")
        x, y = _pt([tx.get("x"), tx.get("y")], f"text[{i - 1}]")
        hh = _num(tx.get("height"), f"text[{i - 1}].height", 0.5, 500, True)
        dep = _num(tx.get("depth", 0.3), f"text[{i - 1}].depth", 0, 50, True)
        sk.append({"id": _uid("e"), "kind": "text", "x": x, "y": y, "text": s, "cap": hh, "as": "engrave", "depth": dep, "name": f"Text {s[:20]}"})
        fs.append(feature("engrave", f"Text {s[:20]}", {"text": s, "cap_height": hh, "x": x, "y": y}, dep, "cosmetic"))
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
    stock = {"mode": "model", "x": 0, "y": 0, "z": th, "sides": 5, "top": 0, "bottom": 0}
    if mat is not None:
        stock["material"] = mat
    return sk, fs, stock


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
    des = out.get("design") or {"sketches": [], "regions": [], "history": []}
    des["sketches"] = sk if replace else list(des.get("sketches") or []) + sk
    out["design"] = des
    job = out.get("job") or {}
    out["job"] = {**job, "material": stock.get("material", job.get("material")), "part": {"source": "draft", "by": "assistant"},
                  "stale": sorted(set((job.get("stale") or []) + ["plan", "setup", "cut", "check"]))}
    return out
