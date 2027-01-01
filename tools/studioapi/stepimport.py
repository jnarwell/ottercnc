"""STEP -> 2.5D drafts (studioapi/draft.py's format), one per setup, with build123d (OpenCascade)
when installed (`uv sync --extra step`).

A 3-axis machine only cuts along its own Z, so a part is read from each of the six directions it
could lie in (+Z as modelled, then -Z, +X, -X, +Y, -Y up). In each direction the part is turned so
that direction points up, its front-left-bottom corner at 0, 0, 0, and what a tool coming straight
down reaches is read:
  - holes    = full cylindrical walls on a vertical axis whose way up to the top is open (a
               counterbore and the hole under it are two holes, the wider one shallower);
  - pockets  = upward-facing flat floors below the top whose way up is open: depth = top - floor,
               outline = the floor's outer wire, islands = inner wires with material standing on them;
  - cut-outs = non-circular openings through the whole part (the part's silhouette has a hole there);
  - outline  = the outer edge of the part's silhouette, cut in the first setup only.
"Open" is tested on the solid: the feature's own outline swept up from its floor to above the top
must hold no material. A through hole is open from both ends; it is cut from one of them.

Setups: the first is the direction the part lies flattest in (the largest footprint), the steadiest
way to hold a raw blank; each next one is the direction that reaches the most features still not
cut (ties: the larger footprint, then the order above). Each feature is cut in the first setup that
reaches it. A direction without a flat face to sit on and a flat top is never used.

What no listed direction reaches (an undercut, a face that only a tilted tool could cut, a slope or
a fillet) is found by rebuilding the part from the setups (blank minus every cut) and comparing it
with the solid: the material left over is listed in "unreached" with where it is, never dropped.

Each later setup also carries "held": the part as it is after the setups before it (its footprint
in the bottom HELD_BAND_MM, the through holes already cut along this setup's Z), which
intent/fixture.py designs the workholding from.
"""
from __future__ import annotations

import base64
import math
import os
import re
import tempfile

MAX_BYTES = 30_000_000
MAX_FACES = 5000          # a 625-hole plate has about 1,900; past this the six-side read takes minutes
IMPORT_TIMEOUT_S = 120    # the whole read, in its own process (see step_to_draft_isolated)
TOL = 1e-3
VOL_TOL = 1e-2          # mm^3: a boolean's numerical crumbs
# the deepest grip intent/fixture.py uses (0.250 in): the held footprint is read over this band
HELD_BAND_MM = 6.35
DIRS = ("+Z", "-Z", "+X", "-X", "+Y", "-Y")
FACE_WORDS = {"+Z": "top", "-Z": "bottom", "+X": "right", "-X": "left", "+Y": "back", "-Y": "front"}
# build123d rotation (axis, degrees) that turns the named direction to +Z
_ROT = {"+Z": None, "-Z": ("X", 180), "+X": ("Y", -90), "-X": ("Y", 90), "+Y": ("X", 90), "-Y": ("X", -90)}


class StepError(ValueError):
    pass


def _gt(shape) -> str:
    g = shape.geom_type
    return str(getattr(g, "name", g)).upper()


def _pts(wire, n: int = 64) -> list[list[float]]:
    edges_pts = []
    for e in wire.edges():
        k = 2 if _gt(e) == "LINE" else max(4, n // max(1, len(wire.edges())))
        for i in range(k):
            p = e.position_at(i / k)
            edges_pts.append([round(p.X, 4), round(p.Y, 4)])
    return edges_pts


def _circle(wire):
    es = wire.edges()
    if len(es) == 1 and _gt(es[0]) == "CIRCLE":
        c = es[0].arc_center
        return round(c.X, 4), round(c.Y, 4), round(es[0].radius * 2, 4)
    return None


def _read(data_b64, name: str):
    if not isinstance(data_b64, str):
        raise StepError("data_b64: the file as base64")
    raw = base64.b64decode(data_b64, validate=False)
    if not raw or len(raw) > MAX_BYTES:
        raise StepError(f"the file is empty or over {MAX_BYTES // 1_000_000} MB")
    # a STEP file is text that opens with ISO-10303-21 and ends with END-ISO-10303-21; OCCT reads a
    # damaged one as an empty shape, which then said "no thickness" (round 2, m8)
    head = raw[:64].lstrip()
    if not head.startswith(b"ISO-10303-21"):
        raise StepError(f"{name} is not a STEP file (it does not start with ISO-10303-21)")
    if b"END-ISO-10303-21" not in raw[-4096:]:
        raise StepError(f"{name} is cut short or damaged (it has no END-ISO-10303-21): save it again from the CAD program")
    try:
        import build123d as bd
    except ImportError as exc:
        raise StepError("STEP import needs the optional STEP support: in tools/, run `uv sync --extra step`") from exc
    fd, tmp = tempfile.mkstemp(suffix=".step")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
        try:
            shape = bd.import_step(tmp)
        except Exception as exc:  # noqa: BLE001 - OCCT raises many kinds
            raise StepError(f"could not read this STEP file: {exc}") from exc
    finally:
        os.unlink(tmp)
    if len(shape.faces()) > MAX_FACES:
        raise StepError(f"{name} has {len(shape.faces())} faces; OtterCNC reads parts up to {MAX_FACES}. "
                        "Export a simpler version (no threads or text modelled) or one setup at a time")
    if not shape.faces():
        raise StepError(f"{name} has no solid in it: export the part as a solid (not only sketches or curves)")
    solids = shape.solids()
    if solids and (len(solids) > 1 or getattr(shape, "_dim", 3) != 3 or len(shape.faces()) != sum(len(s.faces()) for s in solids)):
        shape = bd.Part(children=list(solids))   # the solids only: loose surfaces and curves beside them are not the part
    return bd, shape


# ---------------------------------------------------------------- frames

class Frame:
    """One direction: the part turned so `up` points to +Z, its bounding box corner at 0, 0, 0.
    p_setup = R p_model + t."""

    def __init__(self, bd, shape, up: str):
        self.bd, self.up = bd, up
        rot = _ROT[up]
        s = shape if rot is None else shape.rotate(getattr(bd.Axis, rot[0]), rot[1])
        bb = s.bounding_box()
        self.t = (-bb.min.X, -bb.min.Y, -bb.min.Z)
        self.solid = s.moved(bd.Location(self.t))
        bb = self.solid.bounding_box()
        self.size = (bb.max.X, bb.max.Y, bb.max.Z)
        self.th = round(bb.max.Z, 4)
        self.R = [[round(c) for c in self._r(v)] for v in ((1, 0, 0), (0, 1, 0), (0, 0, 1))]
        self.R = [list(r) for r in zip(*self.R)]  # rows: R[i][j] maps model axis j to setup axis i
        flat = [f for f in self.solid.faces() if _gt(f) == "PLANE"]
        self.bottom = any(f.normal_at().Z < -1 + TOL and abs(f.center().Z) < TOL for f in flat)
        self.top = any(f.normal_at().Z > 1 - TOL and abs(f.center().Z - self.th) < TOL for f in flat)

    def _r(self, v):
        rot = _ROT[self.up]
        w = self.bd.Vector(*v)
        return tuple(w) if rot is None else tuple(w.rotate(getattr(self.bd.Axis, rot[0]), rot[1]))

    def to_model(self, p):
        """a setup point back in model coordinates"""
        q = [p[i] - self.t[i] for i in range(3)]
        return tuple(sum(self.R[i][j] * q[i] for i in range(3)) for j in range(3))

    def from_model(self, p):
        return tuple(sum(self.R[i][j] * p[j] for j in range(3)) + self.t[i] for i in range(3))

    def back(self, solid):
        """a solid in this frame moved back to model coordinates"""
        bd = self.bd
        s = solid.moved(bd.Location(tuple(-v for v in self.t)))
        rot = _ROT[self.up]
        return s if rot is None else s.rotate(getattr(bd.Axis, rot[0]), -rot[1])

    def to_dict(self) -> dict:
        return {"up": self.up, "R": self.R, "t": [round(v, 4) for v in self.t]}


def _empty(bd, solid, probe) -> bool:
    """True when the probe solid holds no material of `solid`."""
    try:
        x = solid & probe
    except Exception:  # noqa: BLE001 - a failed boolean is not an open path
        return False
    return x is None or not x.solids() or x.volume < VOL_TOL


def _poly(face):
    from shapely.geometry import Polygon
    outer = _pts(face.outer_wire(), 96)
    if len(outer) < 3:
        return Polygon()
    g = Polygon(outer, [q for q in (_pts(w, 96) for w in face.inner_wires()) if len(q) >= 3])
    return g if g.is_valid else g.buffer(0)


def _silhouette(bd, solid, z0: float, z1: float):
    """The union of the solid's sections between z0 and z1 (shapely), sampled between every
    level where a flat face sits, so a step inside the band is seen."""
    from shapely.ops import unary_union
    levels = sorted({round(f.center().Z, 4) for f in solid.faces()
                     if _gt(f) == "PLANE" and abs(f.normal_at().Z) > 1 - TOL and z0 - TOL < f.center().Z < z1 + TOL}
                    | {z0, z1})
    polys = []
    for a, b in zip(levels, levels[1:]):
        if b - a < 2 * TOL:
            continue
        # several heights per interval: a hole across the part (sideways in this frame) splits a
        # section where it passes, never all of them
        for k in (0.05, 0.25, 0.5, 0.75, 0.95):
            sec = solid.intersect(bd.Plane.XY.offset(a + k * (b - a)))
            for f in (sec.faces() if sec else []):
                polys.append(_poly(f))
    return unary_union(polys).simplify(1e-4) if polys else None


def _mirrored(sil, a: Frame, b: Frame):
    import shapely
    return shapely.transform(sil, lambda xy: [b.from_model(a.to_model((x, y, 0.0)))[:2] for x, y in xy])


# ---------------------------------------------------------------- what one direction reaches

def _holes(bd, fr: Frame) -> list[dict]:
    """Full cylindrical walls on a vertical axis, merged into runs, each open to the top."""
    groups: dict = {}
    for f in fr.solid.faces():
        if _gt(f) != "CYLINDER":
            continue
        ax = f.axis_of_rotation
        if abs(abs(ax.direction.Z) - 1) > TOL:
            continue
        r = float(f.radius)
        p = f.position_at(0.5, 0.5)
        n = f.normal_at(p)
        to_axis = bd.Vector(ax.position.X - p.X, ax.position.Y - p.Y, 0)
        if n.X * to_axis.X + n.Y * to_axis.Y <= 0:
            continue  # a boss: its normal points away from the axis (the silhouette has it)
        bb = f.bounding_box()
        key = (round(ax.position.X, 3), round(ax.position.Y, 3), round(r, 4))
        groups.setdefault(key, []).append((bb.min.Z, bb.max.Z, f.area, bb))
    out = []
    for (cx, cy, r), segs in groups.items():
        segs.sort(key=lambda s: s[:3])   # SolidWorks writes a hole as two equal halves: a tie must not compare the boxes
        runs = []
        for z0, z1, area, bb in segs:
            if runs and z0 <= runs[-1][1] + TOL:
                runs[-1][1] = max(runs[-1][1], z1)
                runs[-1][2] += area
                runs[-1][3].append(bb)
            else:
                runs.append([z0, z1, area, [bb]])
        for z0, z1, area, bbs in runs:
            full = 2 * math.pi * r * (z1 - z0)
            x0, x1 = min(b.min.X for b in bbs), max(b.max.X for b in bbs)
            y0, y1 = min(b.min.Y for b in bbs), max(b.max.Y for b in bbs)
            if area < 0.8 * full or abs((x1 - x0) - 2 * r) > 0.01 or abs((y1 - y0) - 2 * r) > 0.01:
                continue  # an arc (a slot end, a fillet), not a hole
            probe = bd.Pos(cx, cy, z0 + TOL) * bd.Cylinder(r * (1 - 1e-4) - 1e-4, fr.th - z0 + 1,
                                                          align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
            if not _empty(bd, fr.solid, probe):
                continue
            a, b = fr.to_model((cx, cy, z0)), fr.to_model((cx, cy, z1))
            axis = "XYZ"[[abs(a[i] - b[i]) > TOL for i in range(3)].index(True)] if (z1 - z0) > TOL else fr.up[1]
            key = ("hole", axis, tuple(sorted((tuple(round(v, 3) for v in a), tuple(round(v, 3) for v in b)))), round(r, 4))
            # through: the hole opens at its bottom (the part's bottom, or a wider hole under it)
            through = z0 < TOL or not fr.solid.is_inside(bd.Vector(cx + 0.95 * r, cy, z0 - 0.01))
            out.append({"key": key, "kind": "hole", "x": round(cx, 4), "y": round(cy, 4), "dia": round(2 * r, 4),
                        "depth": round(fr.th - z0, 4), "through": through, "z0": z0,
                        "removal": bd.Pos(cx, cy, z0) * bd.Cylinder(r, fr.th - z0, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))})
    return out


def _pockets(bd, fr: Frame, holes: list[dict]) -> list[dict]:
    out = []
    hole_c = {(round(h["x"], 2), round(h["y"], 2), round(h["dia"], 3)) for h in holes}
    hole_tops = {(round(h["x"], 2), round(h["y"], 2), round(h["dia"], 3), round(h["z0"], 2)) for h in holes}
    for f in fr.solid.faces():
        if _gt(f) != "PLANE":
            continue
        z = f.center().Z
        if not (f.normal_at().Z > 1 - TOL and TOL < z < fr.th - TOL):
            continue
        c = _circle(f.outer_wire())
        if c and (round(c[0], 2), round(c[1], 2), round(c[2], 3)) in hole_c:
            continue  # a hole's floor (a counterbore, a blind hole)
        sweep = bd.extrude(f.moved(bd.Location((0, 0, TOL))), amount=fr.th - z + 1)
        if not _empty(bd, fr.solid, sweep):
            continue
        islands = []
        for w in f.inner_wires():
            ci = _circle(w)
            if ci and any((round(ci[0], 2), round(ci[1], 2), round(ci[2], 3)) == k[:3] for k in hole_tops):
                continue  # a hole going down from the floor
            pts = _pts(w)
            from shapely.geometry import Polygon
            q = Polygon(pts).representative_point()
            if fr.solid.is_inside(bd.Vector(q.x, q.y, z + 0.01)):
                islands.append(pts)
        m = fr.to_model((f.center().X, f.center().Y, z))
        key = ("pocket", fr.up, tuple(round(v, 3) for v in m))
        face_up = bd.extrude(f, amount=fr.th - z)
        p = {"key": key, "kind": "pocket", "polygon": _pts(f.outer_wire()), "depth": round(fr.th - z, 4),
             "removal": face_up}
        if c and not islands:  # a round floor that no hole claims: a blind hole (with a boss standing in it, an O-ring
            # groove, it stays a pocket: as a hole it was imported without the boss and cut it away)
            p = {"key": key, "kind": "hole", "x": c[0], "y": c[1], "dia": c[2], "depth": round(fr.th - z, 4),
                 "through": False, "z0": z, "removal": face_up}
        elif islands:
            p["islands"] = islands
        out.append(p)
    return out


def _cutouts(bd, fr: Frame, sil, holes: list[dict]) -> list[dict]:
    """Non-circular openings through the whole part: holes in its silhouette that no through
    hole explains."""
    from shapely.geometry import Polygon
    out = []
    geoms = list(getattr(sil, "geoms", [sil])) if sil is not None else []
    for g in geoms:
        for ring in g.interiors:
            q = Polygon(ring)
            c = q.centroid
            if any(abs(h["x"] - c.x) < 0.05 and abs(h["y"] - c.y) < 0.05
                   and abs(math.pi * h["dia"] ** 2 / 4 - q.area) < 0.05 * q.area for h in holes):
                continue
            pts = [[round(x, 4), round(y, 4)] for x, y in list(ring.coords)[:-1]]
            m = fr.to_model((c.x, c.y, fr.th / 2))
            face = bd.Face(bd.Wire.make_polygon([bd.Vector(x, y, 0) for x, y in pts], close=True))
            out.append({"key": ("cutout", fr.up[1], tuple(round(v, 2) for i, v in enumerate(m) if "XYZ"[i] != fr.up[1])),
                        "kind": "pocket", "polygon": pts, "depth": fr.th, "removal": bd.extrude(face, amount=fr.th, dir=(0, 0, 1))})
    return out


def _outline(bd, fr: Frame, sil) -> dict | None:
    if sil is None:
        return None
    g = max(getattr(sil, "geoms", [sil]), key=lambda q: q.area)
    pts = [[round(x, 4), round(y, 4)] for x, y in list(g.exterior.coords)[:-1]]
    box = bd.Box(fr.size[0] + 2, fr.size[1] + 2, fr.th, align=(bd.Align.MIN, bd.Align.MIN, bd.Align.MIN)).moved(bd.Location((-1, -1, 0)))
    face = bd.Face(bd.Wire.make_polygon([bd.Vector(x, y, 0) for x, y in pts], close=True))
    return {"kind": "outline", "polygon": pts, "removal": box - bd.extrude(face, amount=fr.th, dir=(0, 0, 1))}


# ---------------------------------------------------------------- the part

def _draft_of(fr: Frame, feats: list[dict], outline: dict | None) -> dict:
    d = {"thickness": fr.th, "holes": [], "pockets": [], "slots": [], "text": [],
         "up": fr.up, "frame": fr.to_dict()}
    if outline:
        d["outline"] = {"polygon": outline["polygon"]}
    for f in feats:
        if f["kind"] == "hole":
            d["holes"].append({"x": f["x"], "y": f["y"], "dia": f["dia"], "depth": f["depth"]})
        else:
            d["pockets"].append({"polygon": f["polygon"], "depth": f["depth"], **({"islands": f["islands"]} if f.get("islands") else {})})
    return d


def _describe(bd, part, extra) -> list[dict]:
    out = []
    for s in extra.solids():
        if s.volume < VOL_TOL * 10:
            continue
        bb = s.bounding_box()
        c = [round((bb.min.X + bb.max.X) / 2, 2), round((bb.min.Y + bb.max.Y) / 2, 2), round((bb.min.Z + bb.max.Z) / 2, 2)]
        sz = [round(bb.max.X - bb.min.X, 2), round(bb.max.Y - bb.min.Y, 2), round(bb.max.Z - bb.min.Z, 2)]
        out.append({"at": c, "size": sz, "volume_mm3": round(s.volume, 2),
                    "text": f"{round(s.volume, 1):g} mm3 of material near X {c[0]:g} Y {c[1]:g} Z {c[2]:g} (model mm) "
                            "that no listed direction reaches: an undercut, or a face a 3-axis machine cannot cut "
                            "along its Z. It is not planned"})
    return out


def read_setups(bd, shape) -> dict:
    """The setups of a solid (model coordinates as given): see the module doc."""
    bb = shape.bounding_box()
    shape = shape.moved(bd.Location((-bb.min.X, -bb.min.Y, -bb.min.Z)))
    frames = {u: Frame(bd, shape, u) for u in DIRS}
    if frames["+Z"].th <= 0:
        raise StepError("the part has no thickness")
    usable = [u for u in DIRS if frames[u].bottom and frames[u].top]
    if not usable:
        f0 = frames["+Z"]
        raise StepError("{name} is not a 2.5D part: it has no flat " +
                        ("top or bottom" if not (f0.bottom or f0.top) else ("bottom" if not f0.bottom else "top")) +
                        ". OtterCNC plans parts cut from a plate (flat floors, straight walls). "
                        "Export a flat version of the part, or a DXF of its outline")
    cands, sils = {}, {}
    for u in usable:
        fr = frames[u]
        hs = _holes(bd, fr)
        over = ("-" if u[0] == "+" else "+") + u[1]
        # the other side's silhouette is this one's mirror image: slicing the solid is the slow part of an import
        sils[u] = _mirrored(sils[over], frames[over], fr) if sils.get(over) is not None else _silhouette(bd, fr.solid, 0.0, fr.th)
        cands[u] = hs + _pockets(bd, fr, hs) + _cutouts(bd, fr, sils[u], hs)
    foot = {u: frames[u].size[0] * frames[u].size[1] for u in usable}
    order = {u: i for i, u in enumerate(DIRS)}
    keys = {u: {c["key"] for c in cands[u]} for u in usable}
    first = max(usable, key=lambda u: (round(foot[u], 3), len(keys[u]), -order[u]))
    f1 = frames[first]
    outline = _outline(bd, f1, sils[first])
    blank = bd.Box(*frames["+Z"].size, align=(bd.Align.MIN, bd.Align.MIN, bd.Align.MIN))
    # A feature seen from another side may be one the setups so far already cut: a step on the top
    # edge is a floor seen from the top and a wall's floor seen from the side. Its own key differs,
    # so it is only needed while its removal still holds material left by the setups chosen so far
    # (a machinist would reject a flip and soft jaws to cut air: Haas walk, 2026-12-23).
    left_after = blank - f1.back(outline["removal"]) if outline else blank

    def needed(u, c, after) -> bool:
        try:
            x = after & frames[u].back(c["removal"])
        except Exception:  # noqa: BLE001 - a failed boolean keeps the feature
            return True
        return x is not None and bool(x.solids()) and x.volume > VOL_TOL * 10

    taken, per, chosen = set(), {}, []

    def take(u):
        nonlocal left_after
        chosen.append(u)
        per[u] = []
        for c in cands[u]:
            if c["key"] in taken or (len(chosen) > 1 and not needed(u, c, left_after)):
                continue
            taken.add(c["key"])
            per[u].append(c)
        for c in per[u]:
            left_after = left_after - frames[u].back(c["removal"])

    take(first)
    while True:
        left = {u: {c["key"] for c in cands[u] if c["key"] not in taken and needed(u, c, left_after)}
                for u in usable if u not in chosen}
        if not any(left.values()):
            break
        best = max(left, key=lambda u: (len(left[u]), round(foot[u], 3), -order[u]))
        take(best)
    # the part rebuilt from the setups: blank minus every cut; what is left over was not reached
    removed = {u: [frames[u].back(c["removal"]) for c in per[u]] for u in chosen}
    if outline:
        removed[first].insert(0, f1.back(outline["removal"]))
    setups, after = [], blank
    for k, u in enumerate(chosen):
        fr = frames[u]
        d = _draft_of(fr, per[u], outline if k == 0 else None)
        if k:
            held_solid = _to_frame(bd, fr, after)
            band = _silhouette(bd, held_solid, 0.0, min(HELD_BAND_MM, fr.th))
            # every piece the part stands on (two legs are two pieces, each gets its own pocket), largest first
            pieces = sorted((q for q in getattr(band, "geoms", [band]) if q.area > 0), key=lambda q: -q.area) if band is not None else []
            holes = []
            for j, v in enumerate(chosen[:k]):
                for c in per[v]:
                    if c["kind"] == "hole" and c["through"] and c["key"][1] == u[1]:
                        p = fr.from_model(frames[v].to_model((c["x"], c["y"], 0)))
                        holes.append({"x": round(p[0], 4), "y": round(p[1], 4), "dia": c["dia"], "setup": j + 1})
            d["held"] = {"z": fr.th, "x": round(fr.size[0], 4), "y": round(fr.size[1], 4), "band_mm": min(HELD_BAND_MM, fr.th),
                         "profile": _ring(pieces[0]) if pieces else [],
                         **({"profiles": [_ring(q) for q in pieces]} if len(pieces) > 1 else {}),
                         "holes": holes}
        setups.append(d)
        for r in removed[u]:
            after = after - r
    part_vol = shape.volume
    extra = after - shape
    unreached = _describe(bd, shape, extra) if extra is not None and extra.solids() and extra.volume > max(VOL_TOL, 1e-6 * part_vol) else []
    over = shape - after
    overcut = round(over.volume, 3) if over is not None and over.solids() and over.volume > max(VOL_TOL, 1e-6 * part_vol) else 0.0
    return {"setups": setups, "unreached": unreached, "overcut_mm3": overcut, "first": first,
            "sizes": {u: [round(v, 3) for v in frames[u].size] for u in chosen}}


def _ring(poly) -> list[list[float]]:
    return [[round(x, 4), round(y, 4)] for x, y in list(poly.exterior.coords)[:-1]]


def _to_frame(bd, fr: Frame, solid):
    rot = _ROT[fr.up]
    s = solid if rot is None else solid.rotate(getattr(bd.Axis, rot[0]), rot[1])
    return s.moved(bd.Location(fr.t))


# names CAD programs and exporters put in PRODUCT when nobody named the part
_NO_NAME = re.compile(r"^(compound|part|body|solid|shape|assembly|component|unnamed|untitled|default|"
                      r"open cascade.*|product.*|part\d*|body\d*|solid\d*|\d+)$", re.I)
_PRODUCT = re.compile(rb"PRODUCT\s*\(\s*'((?:[^']|'')*)'")


def part_name(data_b64, name: str) -> str:
    """What the part is called, for a new job's name: the STEP product name when the CAD program
    wrote one, else the file name without its extension ("haas_bracket.step" -> "haas bracket")."""
    try:
        raw = base64.b64decode(data_b64, validate=False)[:200_000]
    except (ValueError, TypeError):
        raw = b""
    for m in _PRODUCT.finditer(raw):
        n = " ".join(m.group(1).decode("latin-1").replace("''", "'").split())
        if n and not _NO_NAME.match(n):
            return n[:80]
    stem = re.sub(r"\.(step|stp)$", "", str(name or ""), flags=re.I)
    return " ".join(stem.replace("_", " ").split())[:80] or "Part"


def step_to_draft(data_b64, name: str) -> dict:
    """{name, part_name, draft (the first setup, with the later ones in draft.setups), bbox, skipped,
    setups (every setup's draft), unreached}."""
    bd, shape = _read(data_b64, name)
    try:
        r = read_setups(bd, shape)
    except StepError as exc:
        raise StepError(str(exc).replace("{name}", name)) from None
    skipped = sorted({f"{_gt(f).lower()} face" for f in shape.faces() if _gt(f) not in ("PLANE", "CYLINDER")} |
                     {"sloped face" for f in shape.faces() if _gt(f) == "PLANE" and
                      max(abs(f.normal_at().X), abs(f.normal_at().Y), abs(f.normal_at().Z)) < 1 - TOL})
    if (n := len(shape.solids())) > 1:
        skipped.append(f"{n} separate solids in this file, read as one piece: export one part at a time if they are different parts")
    if r["unreached"]:
        skipped.append(f"not reached from any side: {len(r['unreached'])} place{'s' if len(r['unreached']) > 1 else ''} "
                       "(a 3-axis machine cuts only along its Z)")
    sets = r["setups"]
    first = dict(sets[0])
    if len(sets) > 1:
        first["setups"] = sets[1:]
    sz = r["sizes"][r["first"]]
    return {"name": name, "part_name": part_name(data_b64, name), "draft": first, "bbox": sz, "skipped": skipped, "setups": sets,
            "unreached": r["unreached"], "overcut_mm3": r["overcut_mm3"]}


_IMPORT_LOCK = None


def step_to_draft_isolated(data_b64, name: str, timeout: float = IMPORT_TIMEOUT_S) -> dict:
    """step_to_draft in a child process, one import at a time, with a time limit.

    OpenCascade holds Python's global lock while it works, so an import in the server's own
    process stalled every other thread (STOP, the motion watchdog, streaming) for seconds at a
    time on a dense part (security review 2026-12-23: 5.19 s gaps on a 625-hole plate). A crash
    inside OpenCascade on a hostile file now ends the child, not the server. The child is this
    same Python (or the packaged app run as `-c`, as portd is started)."""
    import json
    import subprocess
    import sys
    import threading
    from pathlib import Path
    global _IMPORT_LOCK
    if _IMPORT_LOCK is None:
        _IMPORT_LOCK = threading.Lock()
    if not isinstance(data_b64, str):
        raise StepError("data_b64: the file as base64")
    if not _IMPORT_LOCK.acquire(blocking=False):
        raise StepError("another STEP file is being read: try again when it is done")
    tools = str(Path(__file__).resolve().parent.parent)
    code = ("import sys, json\n"
            f"sys.path.insert(0, {tools!r})\n"
            "from studioapi.stepimport import step_to_draft, StepError\n"
            "a = json.load(open(sys.argv[1]))\n"
            "try:\n"
            "    out = {'ok': step_to_draft(a['data_b64'], a['name'])}\n"
            "except StepError as e:\n"
            "    out = {'error': str(e)}\n"
            "json.dump(out, open(sys.argv[2], 'w'))\n")
    fd_in, p_in = tempfile.mkstemp(suffix=".json")
    fd_out, p_out = tempfile.mkstemp(suffix=".json")
    os.close(fd_out)
    try:
        with os.fdopen(fd_in, "w") as f:
            json.dump({"data_b64": data_b64, "name": name}, f)
        try:
            proc = subprocess.run([sys.executable, "-c", code, p_in, p_out], stdin=subprocess.DEVNULL,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise StepError(f"reading {name} took over {int(timeout)} s and was stopped: export a simpler "
                            "version of the part, or one setup at a time") from None
        try:
            out = json.loads(Path(p_out).read_text() or "{}")
        except (OSError, ValueError):
            out = {}
        if "ok" in out:
            return out["ok"]
        if "error" in out:
            raise StepError(out["error"])
        tail = (proc.stderr or b"").decode("utf-8", "replace").strip().splitlines()[-1:] or ["no message"]
        raise StepError(f"could not read {name}: the reader stopped ({tail[0][:200]})")
    finally:
        _IMPORT_LOCK.release()
        for q in (p_in, p_out):
            try:
                os.unlink(q)
            except OSError:
                pass
