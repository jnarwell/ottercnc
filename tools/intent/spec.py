"""The outcome spec: what must be achieved, not what the machine should do.

A job is a stock, a material, the tools on hand (keys of cam.tools.TOOLS) and features.
Each feature has geometry and an intent:

    tolerance_mm   size tolerance on the walls it forms (+/-)
    finish         "rough" | "standard" | "fine" | {"ra_um": x}
    priority       "balanced" (default) | "time" | "accuracy" | "tool_life"
                   time: fastest plan inside the tolerance; balanced: of the plans at most 2x
                   the fastest, the fastest that keeps >= 25 % of the tolerance as margin, else
                   the one with the most margin;
                   accuracy: most margin (least predicted error); tool_life: least wear
    keep_out       [[x0, y0, x1, y1], ...] the toolpath may not enter (work mm, top view)
    max_tool_wear  fraction of the tool's life this feature may use (0-1)

Per-job `defaults` fill any intent field a feature leaves out.

Geometry kinds (work mm, stock lower-left at 0,0, top face Z 0):
    pocket  {"rect": [x0, y0, x1, y1]} or {"polygon": [[x, y], ...]} or
            {"text": "ABC", "cap_height": 8, "x": 10, "y": 10}; optional "islands": [[x0,y0,x1,y1], ...]
    bore    {"cx", "cy", "dia"}
    slot    {"a": [x, y], "b": [x, y]}   (full-width, the tool's own diameter)
    profile {"rect"|"polygon": ...} the part outline; options: side "outside"|"inside",
            tabs {count, width, height}, lead {"in": "ramp", "out": "retrace"}, climb (bool).
            Cuts through the stock (depth up to stock z + 0.3) with a flat end mill.
    face    {"rect": ...} (default: the whole stock top); a flat end mill skims `depth`.
    engrave {"text", "cap_height", "x", "y"} (glyph outlines as centrelines) or
            {"paths": [[[x, y], ...], ...]} (open or closed polylines); V-bit or small flat.
    vcarve  {"text", ...} | {"polygon"} | {"rect"}: a V-bit carves the region, its depth set
            by the local width (sharp walls); depth = the deepest it may go (flat floor there).
    chamfer {"paths": ...} | {"rect"} | {"polygon"} (the edges); options.width = chamfer leg
            in mm; a V-bit along the edge at depth = width / tan(half angle).

Pins (optional, per feature): "pin": {"tool", "dial", "ap", "ae", "strategy", "feed"} fix any
of the solver's choices. The solver plans the rest, explains the cost against the unpinned
plan, and refuses (with the reason) a pin that breaks the tolerance or a safety gate.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any

from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union

FINISHES = ("rough", "standard", "fine")
PRIORITIES = ("balanced", "time", "accuracy", "tool_life")
KINDS = ("pocket", "bore", "slot", "profile", "face", "engrave", "vcarve", "chamfer")
FLAT_ONLY = ("pocket", "bore", "slot", "profile", "face")   # flat end mill kinds
VEE_ONLY = ("vcarve", "chamfer")                            # V-bit kinds (engrave: either)
PIN_KEYS = ("tool", "dial", "ap", "ae", "strategy", "feed")
SIDES = ("outside", "inside")
OPTION_KEYS = {"profile": {"side", "tabs", "lead", "climb"}, "chamfer": {"width"}, "vcarve": set(),
               "engrave": set(), "face": set(), "pocket": set(), "bore": set(), "slot": set()}
BALANCED_MARGIN = 0.25    # "balanced" keeps at least this share of the tolerance unused ...
BALANCED_TIME_CAP = 2.0   # ... among plans no slower than this multiple of the fastest


@dataclass(frozen=True)
class Material:
    key: str
    kt: float          # N/mm^2 tangential specific cutting force (edge_model.KT)
    vc_max: float      # m/min: dry carbide surface-speed ceiling (tool heat)
    fz_scale: float    # chip-load ceiling relative to 6061
    h_min: float       # mm: smallest chip that cuts rather than rubs
    source: str
    label: str = ""
    group: str = "Metals"
    confidence: str = "estimated"   # estimated: a cited figure | default: no citation, a starting guess
    margin: float = 0.3             # relative uncertainty on kt (and the force it predicts)


# Values without a citation are confidence "default" with a wide margin: the solver widens its
# force uncertainty by `margin` and says the material is a guess. A test cut replaces them.
NO_CITE = ("no citation: Studio's starting estimate (order of magnitude for the material class); "
           "treat as a guess until a test cut on scrap or a Learn test measures it")
DEFAULT_MARGIN = 0.8

MATERIALS = {
    "6061": Material("6061", 750.0, 1200.0, 1.0, 0.004, "edge_model.KT; Al has no practical vc ceiling on a router",
                     "6061 aluminium", "Aluminium", "estimated", 0.3),
    "brass 360": Material("brass 360", 900.0, 600.0, 0.9, 0.004, "edge_model.KT; Sandvik N-group",
                          "Brass 360", "Copper alloys", "estimated", 0.3),
    "1018 steel": Material("1018 steel", 2100.0, 150.0, 0.4, 0.006,
                           "edge_model.KT; EDGE.md (AlTiN 1/8 in at 109 m/min in window)", "1018 steel", "Steel",
                           "estimated", 0.3),
    "304 stainless": Material("304 stainless", 2600.0, 100.0, 0.3, 0.008, "edge_model.KT", "304 stainless", "Steel",
                              "estimated", 0.3),
    # wood: cut across and along the grain; the force is far below aluminium's, the chip must stay
    # thick (a thin chip burns), so h_min is high and the chip ceiling generous
    "hard maple": Material("hard maple", 120.0, 2000.0, 2.0, 0.02, NO_CITE, "Hard maple", "Wood", "default", DEFAULT_MARGIN),
    "red oak": Material("red oak", 110.0, 2000.0, 2.0, 0.02, NO_CITE, "Red oak", "Wood", "default", DEFAULT_MARGIN),
    "walnut": Material("walnut", 90.0, 2000.0, 2.0, 0.02, NO_CITE, "Black walnut", "Wood", "default", DEFAULT_MARGIN),
    "pine": Material("pine", 50.0, 2000.0, 2.2, 0.025, NO_CITE, "Pine (softwood)", "Wood", "default", DEFAULT_MARGIN),
    "mdf": Material("mdf", 70.0, 2000.0, 2.0, 0.02, NO_CITE, "MDF", "Wood", "default", DEFAULT_MARGIN),
    "birch plywood": Material("birch plywood", 100.0, 2000.0, 1.8, 0.02, NO_CITE, "Birch plywood", "Wood", "default",
                              DEFAULT_MARGIN),
    # plastics: heat is the limit (they melt and weld to the flute), so vc_max is low and h_min high
    "acrylic": Material("acrylic", 150.0, 400.0, 1.2, 0.02, NO_CITE, "Acrylic (cast PMMA)", "Plastics", "default",
                        DEFAULT_MARGIN),
    "hdpe": Material("hdpe", 60.0, 500.0, 1.6, 0.03, NO_CITE, "HDPE", "Plastics", "default", DEFAULT_MARGIN),
    "delrin": Material("delrin", 130.0, 600.0, 1.4, 0.02, NO_CITE, "Delrin (acetal)", "Plastics", "default",
                       DEFAULT_MARGIN),
    # FR4: glass-fibre epoxy, abrasive: wear (vc) rather than force limits it
    "fr4": Material("fr4", 300.0, 250.0, 0.6, 0.005, NO_CITE, "PCB FR4", "Composites", "default", DEFAULT_MARGIN),
}
WOODS = tuple(k for k, m in MATERIALS.items() if m.group == "Wood")


def material_dict(m: Material) -> dict:
    return {"key": m.key, "label": m.label or m.key, "group": m.group, "kt_n_per_mm2": m.kt,
            "vc_max_m_min": m.vc_max, "fz_scale": m.fz_scale, "h_min_mm": m.h_min,
            "confidence": m.confidence, "margin": m.margin, "source": m.source}


class SpecError(ValueError):
    pass


@dataclass(frozen=True)
class Intent:
    tolerance_mm: float = 0.05
    finish: Any = "standard"
    priority: str = "balanced"
    keep_out: tuple = ()
    max_tool_wear: float = 0.25

    def finish_class(self) -> str:
        """rough|standard|fine; an Ra target maps to fine at <= 1.6 um, else standard."""
        if isinstance(self.finish, dict):
            ra = self.finish.get("ra_um")
            if not isinstance(ra, (int, float)) or ra <= 0:
                raise SpecError(f"finish Ra target must be a positive number, not {ra!r}")
            return "fine" if ra <= 1.6 else "standard"
        return self.finish


@dataclass(frozen=True)
class Feature:
    id: str
    kind: str
    geometry: dict
    depth: float
    intent: Intent
    pin: dict = field(default_factory=dict)
    options: dict = field(default_factory=dict)

    def paths(self) -> list[list[tuple[float, float]]]:
        """engrave / chamfer centrelines: given paths, or the outline rings of the region."""
        g = self.geometry
        if "paths" in g:
            return [[(float(x), float(y)) for x, y in p] for p in g["paths"]]
        from cam.geom import polys
        out = []
        for p in polys(self.region()):
            out.append(list(p.exterior.coords))
            out += [list(h.coords) for h in p.interiors]
        return out

    def region(self):
        """The closed region of rect / polygon / text geometry (no islands)."""
        g = self.geometry
        if "rect" in g:
            return box(*g["rect"])
        if "polygon" in g:
            return Polygon(g["polygon"]).buffer(0)
        if "text" in g:
            from cam import geom
            from shapely import affinity
            t = geom.text(g["text"], float(g["cap_height"]))
            return affinity.translate(t, float(g.get("x", 0.0)), float(g.get("y", 0.0)))
        raise SpecError(f"{self.id}: {self.kind} needs rect, polygon or text")

    def area(self):
        """Top-view region the feature removes (slot: the tool decides the width; this is the line;
        engrave / chamfer: the centrelines; profile: the part outline it cuts around)."""
        g = self.geometry
        if self.kind == "bore":
            return Point(g["cx"], g["cy"]).buffer(g["dia"] / 2, quad_segs=64)
        if self.kind == "slot":
            return LineString([tuple(g["a"]), tuple(g["b"])])
        if self.kind in ("engrave", "chamfer"):
            from shapely.geometry import MultiLineString
            return MultiLineString(self.paths())
        if self.kind in ("profile", "face"):
            return self.region()
        if "rect" in g:
            a = box(*g["rect"])
        elif "polygon" in g:
            a = Polygon(g["polygon"]).buffer(0)
        elif "text" in g:
            from cam import geom
            t = geom.text(g["text"], float(g["cap_height"]))
            from shapely import affinity
            a = affinity.translate(t, float(g.get("x", 0.0)), float(g.get("y", 0.0)))
        else:
            raise SpecError(f"{self.id}: pocket needs rect, polygon or text")
        islands = [box(*r) for r in g.get("islands", [])]
        return a.difference(unary_union(islands)) if islands else a


@dataclass(frozen=True)
class JobSpec:
    name: str
    stock: dict          # {"x", "y", "z", "material"}
    tools: tuple         # keys of cam.tools.TOOLS
    features: tuple
    machine: str = "shapeoko-4xl"
    single_tool: bool = True  # the runner has no tool change: one tool per emitted job
    lost_motion_comp: bool = True
    deflection_comp: bool = True

    @property
    def material(self) -> Material:
        return MATERIALS[self.stock["material"]]


def _intent(d: dict, base: Intent) -> Intent:
    known = {"tolerance_mm", "finish", "priority", "keep_out", "max_tool_wear"}
    extra = set(d) - known
    if extra:
        raise SpecError(f"unknown intent field(s): {', '.join(sorted(extra))}")
    it = replace(base, **{k: (tuple(tuple(r) for r in v) if k == "keep_out" else v) for k, v in d.items()})
    if not isinstance(it.tolerance_mm, (int, float)) or not 0 < it.tolerance_mm < 5:
        raise SpecError(f"tolerance_mm {it.tolerance_mm!r} must be in (0, 5) mm")
    if it.priority not in PRIORITIES:
        raise SpecError(f"priority {it.priority!r} not in {PRIORITIES}")
    if it.finish_class() not in FINISHES:
        raise SpecError(f"finish {it.finish!r} not in {FINISHES} or {{'ra_um': x}}")
    if not 0 < it.max_tool_wear <= 1:
        raise SpecError(f"max_tool_wear {it.max_tool_wear!r} must be in (0, 1]")
    for r in it.keep_out:
        if len(r) != 4 or r[2] <= r[0] or r[3] <= r[1]:
            raise SpecError(f"keep_out {r!r} must be [x0, y0, x1, y1] with x1 > x0, y1 > y0")
    return it


def _geometry(fid: str, kind: str, g: Any, stock: dict) -> dict:
    if g is None and kind == "face":
        g = {"rect": [0, 0, stock["x"], stock["y"]]}
    if not isinstance(g, dict):
        raise SpecError(f"{fid}: geometry must be an object")
    need = {"bore": ("cx", "cy", "dia"), "slot": ("a", "b")}.get(kind, ())
    miss = [k for k in need if k not in g]
    if miss:
        raise SpecError(f"{fid}: {kind} geometry needs {', '.join(miss)}")
    if kind == "bore" and not g["dia"] > 0:
        raise SpecError(f"{fid}: bore dia must be > 0")
    region = ("rect", "polygon", "text")
    if kind in ("pocket", "profile", "face", "vcarve") and not any(k in g for k in region):
        raise SpecError(f"{fid}: {kind} geometry needs rect, polygon or text")
    if kind in ("profile", "face") and "text" in g:
        raise SpecError(f"{fid}: {kind} of text is not planned: engrave or vcarve the text instead")
    if kind in ("engrave", "chamfer") and not any(k in g for k in ("paths",) + region):
        raise SpecError(f"{fid}: {kind} geometry needs paths (polylines), rect, polygon or text")
    if "paths" in g:
        ps = g["paths"]
        if (not isinstance(ps, list) or not ps or len(ps) > 2000
                or any(not isinstance(p, list) or len(p) < 2 for p in ps)):
            raise SpecError(f"{fid}: paths must be 1..2000 polylines of >= 2 [x, y] points")
        for p in ps:
            for q in p:
                if not (isinstance(q, (list, tuple)) and len(q) == 2
                        and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in q)):
                    raise SpecError(f"{fid}: path point {q!r} must be [x, y]")
    if "text" in g:
        if not isinstance(g["text"], str) or not g["text"].strip() or len(g["text"]) > 200:
            raise SpecError(f"{fid}: text must be 1..200 characters")
        if not isinstance(g.get("cap_height"), (int, float)) or not 0.5 <= g["cap_height"] <= 500:
            raise SpecError(f"{fid}: text needs cap_height in [0.5, 500] mm")
    return dict(g)


def _options(fid: str, kind: str, o: Any) -> dict:
    o = dict(o or {})
    extra = set(o) - OPTION_KEYS[kind]
    if extra:
        raise SpecError(f"{fid}: unknown {kind} option(s): {', '.join(sorted(extra))}")
    if kind == "profile":
        side = o.setdefault("side", "outside")
        if side not in SIDES:
            raise SpecError(f"{fid}: profile side {side!r} not in {SIDES}")
        tabs = {"count": 4, "width": 4.0, "height": 0.6, **(o.get("tabs") or {})}
        if set(tabs) - {"count", "width", "height"}:
            raise SpecError(f"{fid}: tabs are {{count, width, height}}")
        if not (isinstance(tabs["count"], int) and 0 <= tabs["count"] <= 32):
            raise SpecError(f"{fid}: tabs.count must be an integer 0..32")
        for k, lo, hi in (("width", 0.5, 50.0), ("height", 0.1, 20.0)):
            if not isinstance(tabs[k], (int, float)) or not lo <= tabs[k] <= hi:
                raise SpecError(f"{fid}: tabs.{k} must be in [{lo}, {hi}] mm")
        o["tabs"] = tabs
        lead = {"in": "ramp", "out": "retrace", **(o.get("lead") or {})}
        if lead != {"in": "ramp", "out": "retrace"}:
            raise SpecError(f"{fid}: lead is {{\"in\": \"ramp\", \"out\": \"retrace\"}}: the cutter ramps in "
                            f"along the contour (no plunge) and retraces while lifting out; arc leads "
                            f"into uncut stock are not planned")
        o["lead"] = lead
        o["climb"] = bool(o.get("climb", True))
    if kind == "chamfer":
        w = o.get("width")
        if not isinstance(w, (int, float)) or not 0.05 <= w <= 10:
            raise SpecError(f"{fid}: chamfer needs options.width (the leg, mm) in [0.05, 10]")
    return o


def _pin(fid: str, p: Any, tools: tuple) -> dict:
    if p is None:
        return {}
    if not isinstance(p, dict):
        raise SpecError(f"{fid}: pin must be an object with any of {PIN_KEYS}")
    extra = set(p) - set(PIN_KEYS)
    if extra:
        raise SpecError(f"{fid}: unknown pin(s) {', '.join(sorted(extra))}: pins are {', '.join(PIN_KEYS)}")
    out = {}
    if "tool" in p:
        if str(p["tool"]) not in tools:
            raise SpecError(f"{fid}: pinned tool {p['tool']!r} is not in the job's tools {list(tools)}")
        out["tool"] = str(p["tool"])
    if "dial" in p:
        if not isinstance(p["dial"], int) or isinstance(p["dial"], bool):
            raise SpecError(f"{fid}: pinned dial must be an integer")
        out["dial"] = p["dial"]
    for k, lo, hi in (("ap", 0.01, 25.0), ("ae", 0.02, 1.0), ("feed", 10.0, 20000.0)):
        if k in p:
            v = p[k]
            if not isinstance(v, (int, float)) or isinstance(v, bool) or not lo <= v <= hi:
                raise SpecError(f"{fid}: pinned {k} must be a number in [{lo}, {hi}]")
            out[k] = float(v)
    if "strategy" in p:
        out["strategy"] = parse_strategy(fid, p["strategy"])
    return out


def parse_strategy(fid: str, v: Any) -> str:
    """"single" | "rough+finish" (any allowance) | "rough+finish 0.1 mm" (that allowance)."""
    s = str(v).strip()
    if s in ("single", "rough+finish"):
        return s
    import re
    m = re.fullmatch(r"rough\+finish\s+([0-9.]+)\s*(mm)?", s)
    if not m:
        raise SpecError(f"{fid}: pinned strategy {v!r}: use 'single', 'rough+finish' or 'rough+finish 0.1 mm'")
    return f"rough+finish {float(m.group(1)):g} mm"


def from_dict(d: dict) -> JobSpec:
    """Validate and build a JobSpec from plain JSON (the API's input)."""
    if not isinstance(d, dict):
        raise SpecError("job spec must be an object")
    from cam.tools import TOOLS
    st = d.get("stock") or {}
    for k in ("x", "y", "z"):
        if not isinstance(st.get(k), (int, float)) or st[k] <= 0:
            raise SpecError(f"stock.{k} must be a positive number")
    mat = st.get("material", "6061")
    if mat not in MATERIALS:
        raise SpecError(f"material {mat!r} not in {sorted(MATERIALS)}")
    tools = tuple(str(t) for t in (d.get("tools") or ("102", "201", "112")))
    for t in tools:
        if t not in TOOLS:
            raise SpecError(f"tool {t!r} not in the library ({', '.join(TOOLS)})")
    base = _intent(d.get("defaults") or {}, Intent())
    feats, seen = [], set()
    for i, f in enumerate(d.get("features") or ()):
        fid = str(f.get("id") or f"f{i + 1}")
        if fid in seen:
            raise SpecError(f"duplicate feature id {fid!r}")
        seen.add(fid)
        kind = f.get("kind")
        if kind not in KINDS:
            raise SpecError(f"{fid}: kind {kind!r} is not planned (kinds: {', '.join(KINDS)})")
        _tools_for(fid, kind, tools, f.get("pin"))
        depth = f.get("depth")
        if kind == "chamfer" and not depth:
            depth = 0.0  # set by the width and the V-bit's angle
        elif not isinstance(depth, (int, float)) or isinstance(depth, bool) or not 0 < depth <= st["z"] + 0.3:
            raise SpecError(f"{fid}: depth {depth!r} must be in (0, stock z + 0.3]")
        feats.append(Feature(fid, kind, _geometry(fid, kind, f.get("geometry"), st), float(depth),
                             _intent(f.get("intent") or {}, base), _pin(fid, f.get("pin"), tools),
                             _options(fid, kind, f.get("options"))))
    if not feats:
        raise SpecError("no features")
    return JobSpec(str(d.get("name") or "studio-job"), {"x": st["x"], "y": st["y"], "z": st["z"], "material": mat},
                   tools, tuple(feats), str(d.get("machine") or "shapeoko-4xl"),
                   bool(d.get("single_tool", True)), bool(d.get("lost_motion_comp", True)),
                   bool(d.get("deflection_comp", True)))


def _tools_for(fid: str, kind: str, tools: tuple, pin: Any) -> None:
    """Refuse early, naming the real problem, when no tool in the job can cut this kind."""
    from cam.tools import TOOLS
    kinds = {TOOLS[t].kind for t in tools}
    if kind in FLAT_ONLY and "flat" not in kinds:
        raise SpecError(f"{fid}: a {kind} needs a flat end mill; the job's tools have none ({list(tools)}: "
                        f"{', '.join(sorted(kinds))})")
    if kind in VEE_ONLY and "vee" not in kinds:
        vees = [k for k, t in TOOLS.items() if t.kind == "vee"]
        raise SpecError(f"{fid}: a {kind} is cut with a V-bit; add one of {vees} to the job's tools")


def to_dict(s: JobSpec) -> dict:
    def it(i: Intent) -> dict:
        return {"tolerance_mm": i.tolerance_mm, "finish": i.finish, "priority": i.priority,
                "keep_out": [list(r) for r in i.keep_out], "max_tool_wear": i.max_tool_wear}
    return {"name": s.name, "stock": dict(s.stock), "tools": list(s.tools), "machine": s.machine,
            "single_tool": s.single_tool, "lost_motion_comp": s.lost_motion_comp,
            "deflection_comp": s.deflection_comp,
            "features": [{"id": f.id, "kind": f.kind, "geometry": f.geometry, "depth": f.depth,
                          "intent": it(f.intent), **({"pin": dict(f.pin)} if f.pin else {}),
                          **({"options": dict(f.options)} if f.options else {})} for f in s.features]}
