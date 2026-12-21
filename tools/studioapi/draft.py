"""Agent-drafted parts: 2.5D parametric geometry (outline, holes, pockets, slots, text, each with a
depth) turned into a job document's design sketches and features (tools/studio/js/ws/doc.js's
format), so a connected assistant drafts CAD through the same document the user edits.

    draft = {"thickness": 6, "material": "6061",
             "outline": {"rect": [w, h]} | {"polygon": [[x, y], ...]},       # cut out of the stock
             "holes":   [{"x", "y", "dia", "depth"?}],                       # depth default: through
             "pockets": [{"rect": [x0, y0, x1, y1]} | {"polygon": [...]}, "depth"],
             "slots":   [{"a": [x, y], "b": [x, y], "depth"}],
             "text":    [{"text", "x", "y", "height", "depth"?}],
             "replace": true}                                                # default: replace the part
Coordinates in mm, part's front-left corner at 0, 0, Z down from the top face.
"""
from __future__ import annotations

import copy
import itertools
import math
import time

from intent.spec import MATERIALS as _LIB

MATERIALS = tuple(_LIB)  # the materials library (intent/spec.py)
MAX_ITEMS = 200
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
    if not isinstance(v, list) or len(v) > MAX_ITEMS:
        raise DraftError(f"{key}: a list of at most {MAX_ITEMS}")
    return v


def feature(kind: str, name: str, geometry: dict, depth: float, matters: str = "dontcare", source: str = "agent") -> dict:
    tol = {"fit": 0.02, "tolerance": 0.05, "cosmetic": 0.2, "dontcare": 0.2}[matters]
    finish = {"fit": "machined", "tolerance": "machined", "cosmetic": "smooth", "dontcare": "any"}[matters]
    return {"id": _uid("f"), "name": name, "kind": kind, "geometry": geometry, "depth": round(depth, 4),
            "heights": {"clearance": None, "retract": None}, "linking": {"ramp": None, "lead": None, "retract": None},
            "pins": {}, "suppressed": False, "source": source, "matters": matters,
            "intent": {"tolerance_mm": tol, "finish": finish, "priority": "balanced", "tools": "auto", "limits": {}}}


def build(spec) -> tuple[list[dict], list[dict], dict]:
    """(sketch entities, features, stock) from a draft spec."""
    if not isinstance(spec, dict):
        raise DraftError("draft: an object (see the tool description)")
    th = _num(spec.get("thickness"), "thickness", 0.1, 300, pos=True)
    mat = spec.get("material", "6061")
    if mat not in MATERIALS:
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
        fs.append(feature("hole", f"Hole{i}", {"cx": x, "cy": y, "dia": dia}, dep, hd.get("matters", "fit") if hd.get("matters") in ("fit", "tolerance", "cosmetic", "dontcare") else "fit"))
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
        fs.append(feature("pocket", f"Pocket{i}", g, dep, "tolerance"))
    for i, sl in enumerate(_list(spec, "slots"), 1):
        a, b = _pt(sl.get("a"), f"slots[{i - 1}].a"), _pt(sl.get("b"), f"slots[{i - 1}].b")
        dep = _num(sl.get("depth"), f"slots[{i - 1}].depth", 0, 300, True)
        sk.append({"id": _uid("e"), "kind": "poly", "pts": [a, b], "closed": False, "as": "slot", "depth": dep, "name": f"Slot{i}"})
        fs.append(feature("slot", f"Slot{i}", {"a": a, "b": b}, dep, "tolerance"))
    for i, tx in enumerate(_list(spec, "text"), 1):
        s = tx.get("text")
        if not isinstance(s, str) or not 0 < len(s) <= 200:
            raise DraftError(f"text[{i - 1}].text: 1 to 200 characters")
        x, y = _pt([tx.get("x"), tx.get("y")], f"text[{i - 1}]")
        hh = _num(tx.get("height"), f"text[{i - 1}].height", 0.5, 500, True)
        dep = _num(tx.get("depth", 0.3), f"text[{i - 1}].depth", 0, 50, True)
        sk.append({"id": _uid("e"), "kind": "text", "x": x, "y": y, "text": s, "cap": hh, "as": "engrave", "depth": dep, "name": f"Text {s[:20]}"})
        fs.append(feature("engrave", f"Text {s[:20]}", {"text": s, "cap_height": hh, "x": x, "y": y}, dep, "cosmetic"))
    if not fs:
        raise DraftError("the draft has nothing to make: give an outline, holes, pockets, slots or text")
    stock = {"mode": "model", "x": 0, "y": 0, "z": th, "material": mat, "sides": 5, "top": 0, "bottom": 0}
    return sk, fs, stock


def apply(doc: dict, spec: dict) -> dict:
    """A new document with the draft as its part (replace, default) or added to it."""
    sk, fs, stock = build(spec)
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
    out["job"] = {**job, "material": stock["material"], "part": {"source": "draft", "by": "assistant"},
                  "stale": sorted(set((job.get("stale") or []) + ["plan", "setup", "cut", "check"]))}
    return out
