"""Toolpath operations. Each returns an Op: the area it cuts, and the tool-centre moves
[(x, y, z, feed), ...] in work coordinates (stock lower-left at 0,0, top face Z 0).

No plunges: every descent into material ramps along the path it is about to cut, at
RAMP_DESIGN_DEG (under the 3 deg rule, so G-code rounding cannot push it over). Vertical
moves happen only in air: above the stock, or down to just above a floor already cut.
cam.stocksim checks that claim on a heightmap of the real moves.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import shapely
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union

from cam.geom import polys
from cam.tools import RAPID_XY, RAPID_Z, SAFE_Z, Tool

RAMP_DEG = 3.0  # the rule
RAMP_DESIGN_DEG = 2.5  # what we generate
SLOPE = math.tan(math.radians(RAMP_DESIGN_DEG))
TAB_GAP_SPARE = 1.0  # mm of level cut a gap between tabs needs past its ramp
LINK_CLEAR = 0.2  # mm above a floor already cut, for links inside a pocket
VEE_CLEAR_Z = 1.0  # hops between V-carve rings (inside the stock outline, above the top face)
VEE_ENTRY_CLEAR = 0.05  # V-bit comes down vertically to this far above the floor already cut
VEE_LINK_MAX = 0.3  # mm: rings closer than this are linked at depth, no retract
ARC_CHORD = 0.01  # mm, chord error when arcs are written as lines
GOUGE_TOL = 0.02  # mm, shared with dfm


@dataclass
class Op:
    name: str
    tool: Tool
    area: object  # shapely geometry this op removes material from (top view)
    depth: float
    moves: list[tuple[float, float, float, float]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    meta: dict = field(default_factory=dict)  # kind: vcarve | pocket | bore | profile


class _Ring:
    """Closed polyline with arc-length parametrisation (s may run past one lap)."""

    def __init__(self, coords):
        c = np.asarray(coords, dtype=float)[:, :2]
        if not np.allclose(c[0], c[-1]):
            c = np.vstack([c, c[:1]])
        self.c = c
        seg = np.hypot(*np.diff(c, axis=0).T)
        self.cum = np.concatenate([[0.0], np.cumsum(seg)])
        self.L = float(self.cum[-1])
        self.line = LineString(c)

    def at(self, s: float) -> tuple[float, float]:
        s = s % self.L
        i = min(int(np.searchsorted(self.cum, s, side="right")) - 1, len(self.c) - 2)
        d = self.cum[i + 1] - self.cum[i]
        t = 0.0 if d <= 0 else (s - self.cum[i]) / d
        a, b = self.c[i], self.c[i + 1]
        return (float(a[0] + (b[0] - a[0]) * t), float(a[1] + (b[1] - a[1]) * t))

    def walk(self, s0: float, s1: float) -> list[float]:
        """Arc-length stations from s0 to s1 (either direction): ends plus every vertex
        crossed, in travel order."""
        lo, hi = min(s0, s1), max(s0, s1)
        st = [s0, s1]
        for k in range(math.floor(lo / self.L), math.floor(hi / self.L) + 1):
            v = self.cum[1:-1] + k * self.L
            st += v[(v > lo + 1e-9) & (v < hi - 1e-9)].tolist()
            if lo + 1e-9 < k * self.L < hi - 1e-9:
                st.append(k * self.L)
        st = sorted(set(st))
        return st if s1 >= s0 else st[::-1]

    def project(self, x, y) -> float:
        return float(self.line.project(Point(x, y)))


class _Path:
    """Move builder that always knows where the tool is."""

    def __init__(self, tool: Tool):
        self.t, self.m = tool, []
        self.pos = None  # (x, y, z)
        # on a SLOPE ramp the vertical rate is feed * SLOPE: cap that at the plunge rate
        self.ramp_feed = min(tool.feed, tool.plunge / SLOPE)

    def to(self, x, y, z, f):
        self.m.append((round(x, 4), round(y, 4), round(z, 4), f))
        self.pos = (x, y, z)

    def retract(self, z=SAFE_Z):
        if self.pos and self.pos[2] < z:
            self.to(self.pos[0], self.pos[1], z, RAPID_Z)

    def travel(self, x, y, z_clear=SAFE_Z):
        """Go to above (x, y) at z_clear (retracting first if needed). Below the clearance
        plane (SAFE_Z) the link runs at cutting feed, never at the rapid rate: a rapid moves
        sideways only at or above it (a stock top higher than measured is not hit at speed)."""
        if self.pos is None:
            self.to(x, y, SAFE_Z, RAPID_XY)
            return
        self.retract(z_clear)
        z = max(z_clear, self.pos[2])
        self.to(x, y, z, RAPID_XY if z >= SAFE_Z - 1e-9 else self.t.feed)

    def down(self, z):
        """Vertical move down, only ever into air (caller's responsibility)."""
        if self.pos[2] > z:
            self.to(self.pos[0], self.pos[1], z, RAPID_Z if z >= 0 else self.t.plunge)

    def along(self, ring: _Ring, s0: float, s1: float, zfun, feed):
        for s in ring.walk(s0, s1)[1:]:
            x, y = ring.at(s)
            self.to(x, y, zfun(s), feed)

    def ramp_loop(self, ring: _Ring, s0: float, z_top: float, z_bot: float):
        """From above ring(s0): down to z_top (air), ramp along the ring to z_bot at
        SLOPE, then one full lap at z_bot so the ramped stretch is cut to depth too.
        Ends at the point where the ramp reached z_bot."""
        x, y = ring.at(s0)
        self.down(z_top)
        if z_top <= z_bot:
            self.along(ring, s0, s0 + ring.L, lambda s: z_bot, self.t.feed)
            return
        lr = (z_top - z_bot) / SLOPE
        sr = s0 + lr
        self.along(ring, s0, sr, lambda s: max(z_bot, z_top - (s - s0) * SLOPE), self.ramp_feed)
        self.along(ring, sr, sr + ring.L, lambda s: z_bot, self.t.feed)


def _rings(g, climb_outside: bool) -> list[list[tuple[float, float]]]:
    """Closed rings of g. Outside of a cut area (the wall) runs CW for climb milling
    with a CW spindle on an outside profile; pocket walls run CCW."""
    out = []
    for p in polys(g):
        ext = list(p.exterior.coords)
        want_ccw = not climb_outside
        out.append(ext if p.exterior.is_ccw == want_ccw else ext[::-1])
        for h in p.interiors:
            r = list(h.coords)
            out.append(r if h.is_ccw != want_ccw else r[::-1])
    return out


def _levels(depth: float, doc: float) -> list[float]:
    """Pass depths (negative z), equal steps no bigger than doc."""
    n = max(1, math.ceil(depth / doc - 1e-9))
    return [-depth * (i + 1) / n for i in range(n)]


# ---------------------------------------------------------------- pocket

def pocket(name: str, area, tool: Tool, depth: float) -> Op:
    """Clear `area` to `depth` with a flat end mill: offset rings inward from the wall,
    cut centre-out, each entered by a ramp along itself."""
    op = Op(name, tool, area, depth, meta={"kind": "pocket"})
    reach = area.buffer(-tool.r)
    if reach.is_empty:
        op.notes.append("nothing reachable: every feature is narrower than the tool")
        return op
    lost = area.difference(reach.buffer(tool.r)).area
    if lost > 0.01 * area.area:
        op.notes.append(f"{lost:.1f} mm2 ({100 * lost / area.area:.0f}%) narrower than the "
                        f"{tool.dia:.2f} mm tool is left uncut")
    step = tool.dia * tool.stepover
    # a ring shorter than half the tool diameter encloses only what the next ring out
    # already cuts (inradius < step + L/2pi < r), so it is dropped rather than helixed
    min_len = 0.5 * tool.dia
    plan = []  # per piece: (piece, rings centre-out)
    for piece in polys(reach):
        groups, k = [], 0
        while True:
            g = piece.buffer(-step * k)
            if g.is_empty or g.area < 1e-3:
                break
            groups.append([_Ring(r) for r in _rings(g, climb_outside=False)])
            k += 1
        rings = [r for grp in reversed(groups) for r in grp if r.L >= min_len]
        inside = piece.buffer(1e-6)
        shapely.prepare(inside)
        plan.append((piece, inside, rings))
    p, zprev = _Path(tool), 0.0
    for z in _levels(depth, tool.doc):
        zc = zprev + LINK_CLEAR
        for piece, prep, rings in plan:
            for ring in rings:
                s0 = 0.0
                if p.pos is not None:
                    s0 = ring.project(p.pos[0], p.pos[1])
                x, y = ring.at(s0)
                inside = (p.pos is not None and p.pos[2] <= zc + 1e-9
                          and prep.contains(LineString([p.pos[:2], (x, y)])))
                p.travel(x, y, zc if inside else SAFE_Z)
                p.ramp_loop(ring, s0, zc, z)
                p.retract(zc)
        p.retract()
        zprev = z
    p.retract()
    op.moves = p.m
    return op


# ---------------------------------------------------------------- V-carve

def swept(op: Op):
    """The floor a flat cutter's program really cuts at the op's full depth, as an area."""
    runs, cur = [], []
    for m in op.moves:
        if m[2] <= -op.depth + 1e-6:
            cur.append(m[:2])
        else:
            if len(cur) > 1:
                runs.append(LineString(cur))
            cur = []
    if len(cur) > 1:
        runs.append(LineString(cur))
    return unary_union([r.buffer(op.tool.r) for r in runs])


def vee_rings(area, tool: Tool, max_depth: float, step: float = 0.05,
              floor_scallop: float = 0.05, cleared=None) -> list[tuple[float, _Ring]]:
    """(target depth, ring) for a V-carve: rings inset by d at depth d / tan(half angle)
    up to max_depth, then flat-floor rings at max_depth spaced for `floor_scallop`.
    cleared: floor a flat cutter has cut (swept()): the V-bit then does the walls and only the floor left."""
    k = tool.vee_k()
    wall_end = max_depth * k
    floor_step = 2 * k * floor_scallop
    out, d = [], step
    if cleared is not None:
        floor = area.buffer(-wall_end)
        # what is narrower than one step beside a wall, the wall's own ring leaves too; opened, so the thin edges
        # of a wider spot are not followed for metres, and smoothed: arcs of the flat cutter's sweep are thousands of points
        rest = floor.difference(cleared).buffer(-floor_step / 2, quad_segs=2)
        rest = unary_union([q for q in polys(rest) if q.area > 1e-4]).buffer(floor_step, quad_segs=2)
        rest = rest.simplify(0.01).intersection(floor)
        while not rest.is_empty and rest.area >= 1e-5:
            for r in _rings(rest, climb_outside=False):
                pts = LineString(r).simplify(GOUGE_TOL / 3).coords   # points a micron apart were 97 % of a logo's program
                if len(pts) < 4:
                    continue
                ring = _Ring(list(pts))
                if ring.L >= 0.3:
                    out.append((max_depth, ring))
            rest = rest.buffer(-floor_step)
    while True:
        if cleared is not None and d > wall_end + 1e-9:
            break
        g = area.buffer(-d)
        if g.is_empty or g.area < 1e-5:
            break
        depth = min(d / k, max_depth)
        for r in _rings(g, climb_outside=False):
            ring = _Ring(r)
            if ring.L >= 0.3:  # smaller: a spot already cut to within step/k by the ring outside it
                out.append((depth, ring))
        d = min(d + step, wall_end) if d < wall_end - 1e-9 else d + floor_step
    return out


class _Allowed:
    """Where a V-bit centre may be at a given depth: area inset by depth * tan(half angle).
    Cached per 0.005 mm inset band (rounded down, so the check is at most 0.005 lenient)."""

    def __init__(self, area, k: float, tol: float = GOUGE_TOL, band: float = 0.005):
        self.area, self.k, self.tol, self.band = area, k, tol, band
        self.cache = {}

    def at(self, depth: float):
        inset = max(0.0, depth * self.k - self.tol)
        key = math.floor(inset / self.band + 1e-9)
        g = self.cache.get(key)
        if g is None:
            g = self.area.buffer(-key * self.band) if key else self.area
            shapely.prepare(g)
            self.cache[key] = g
        return g


def vcarve(name: str, area, tool: Tool, max_depth: float, step: float = 0.1,
           lines: list = (), cleared=None) -> Op:
    """V-carve `area`: walls sharp at the surface, flat floor at max_depth where the
    feature is wider than 2 * max_depth * tan(half angle). `lines`: closed centrelines cut
    as single grooves max_depth deep (their band must be part of `area`, see groove()).
    Depth passes of tool.doc:
    each ring is cut at increasing depth until it reaches its own target and is then
    left alone. Within a pass, rings closer than VEE_LINK_MAX are linked at depth;
    otherwise the bit hops at VEE_CLEAR_Z and comes down just above the floor it has
    already cut there, then ramps."""
    assert tool.kind == "vee"
    op = Op(name, tool, area, max_depth, meta={"kind": "vcarve"})
    k = tool.vee_k()
    grooves = [_Ring(c) for c in lines]
    band = unary_union([g.line.buffer(max_depth * k, join_style="mitre") for g in grooves])
    rest = area.difference(band.buffer(1e-3)) if grooves else area
    rings = vee_rings(rest, tool, max_depth, step, cleared=cleared) + [(max_depth, g) for g in grooves]
    if not rings:
        op.notes.append("nothing to carve")
        return op
    allowed = _Allowed(area, k)
    p = _Path(tool)
    prev = 0.0  # depth (positive) every remaining ring is already cut to
    hops = links = 0
    for lvl in (-z for z in _levels(max_depth, tool.doc)):
        todo = [(min(d, lvl), r) for d, r in rings if d > prev + 1e-9]
        h, li = _vee_level(p, todo, prev, allowed)
        hops, links = hops + h, links + li
        prev = lvl
    p.retract()
    op.moves = p.m
    flat_w = 2 * max_depth * k
    op.notes.append(f"V-carve: {len(rings)} rings, flat floor {max_depth:.2f} mm deep where wider "
                    f"than {flat_w:.2f} mm; {hops} hops, {links} linked at depth")
    return op


def vline(name: str, a, b, tool: Tool, depth: float) -> Op:
    """Straight V-groove from a to b, `depth` deep, in passes of tool.doc. Each pass ramps
    down along a->b at SLOPE (the first from VEE_ENTRY_CLEAR above the top face, in air),
    runs on to b at depth, and comes back to a at depth so the ramped stretch is cut to
    depth too. Ends at a; one retract at the end."""
    assert tool.kind == "vee"
    seg = LineString([a, b])
    k, L = tool.vee_k(), seg.length
    op = Op(name, tool, seg.buffer(depth * k), depth, meta={"kind": "vcarve"})
    levels = _levels(depth, tool.doc)
    first = VEE_ENTRY_CLEAR - levels[0]
    if first / SLOPE > L:
        raise ValueError(f"{name}: {L:.1f} mm line too short to ramp to {-levels[0]:.3f} mm "
                         f"at {RAMP_DESIGN_DEG} deg (need {first / SLOPE:.1f} mm)")
    ring = _Ring([a, b, a])  # out and back: s in [0, L] goes a->b, [L, 2L] comes back
    p = _Path(tool)
    p.travel(*a)
    p.down(VEE_ENTRY_CLEAR)
    for z in levels:
        z0 = p.pos[2]
        sr = (z0 - z) / SLOPE
        p.along(ring, 0.0, sr, lambda s, z=z, z0=z0: max(z, z0 - s * SLOPE), p.ramp_feed)
        p.along(ring, sr, 2 * L, lambda s, z=z: z, tool.feed)
    p.retract()
    op.moves = p.m
    op.notes.append(f"line {L:.1f} mm, {len(levels)} pass(es), groove {2 * depth * k:.2f} mm wide "
                    f"at the top (sharp-tip model)")
    return op


def slot_step_max(a, b) -> float:
    """The deepest step-down whose first ramp fits in one run of the slot (slot() refuses a deeper one). The
    planner's sweep asks this first, so it never picks a cut that has no toolpath."""
    return LineString([a, b]).length * SLOPE - LINK_CLEAR


def slot(name: str, a, b, tool: Tool, depth: float) -> Op:
    """Straight full-width slot from a to b with a flat tool, `depth` deep, in passes of
    tool.doc: each pass ramps down along a->b at SLOPE (the first from LINK_CLEAR above the
    top face, in air), runs on to b and back to a at depth, at the slot feed (0.6 x feed,
    as bores: full engagement). Its width is the tool's cutting diameter, so measuring it
    measures the tool (witness slots, 2026-12-19). Ends at a; one retract."""
    assert tool.kind != "vee"
    seg = LineString([a, b])
    L = seg.length
    op = Op(name, tool, seg.buffer(tool.dia / 2), depth, meta={"kind": "slot", "line": seg})
    levels = _levels(depth, tool.doc)
    if (LINK_CLEAR - levels[0]) / SLOPE > L:
        raise ValueError(f"{name}: {L:.1f} mm slot too short to ramp to {-levels[0]:.3f} mm "
                         f"at {RAMP_DESIGN_DEG} deg (need {(LINK_CLEAR - levels[0]) / SLOPE:.1f} mm)")
    f = tool.feed * 0.6
    ring = _Ring([a, b, a])
    p = _Path(tool)
    p.travel(*a)
    p.down(LINK_CLEAR)
    for z in levels:
        z0 = p.pos[2]
        sr = (z0 - z) / SLOPE
        p.along(ring, 0.0, sr, lambda s, z=z, z0=z0: max(z, z0 - s * SLOPE), min(f, p.ramp_feed))
        p.along(ring, sr, 2 * L, lambda s, z=z: z, f)
    p.retract()
    op.moves = p.m
    op.notes.append(f"slot {L:.1f} mm, {len(levels)} pass(es), {tool.dia:.3f} mm wide")
    return op


def groove(coords, depth: float, tool: Tool):
    """Area a V-groove `depth` deep along the closed centreline `coords` cuts."""
    r = _Ring(coords)
    return Polygon(r.c).buffer(depth * tool.vee_k(), join_style="mitre").difference(
        Polygon(r.c).buffer(-depth * tool.vee_k(), join_style="mitre"))


def _vee_level(p: _Path, todo, prev: float, allowed: _Allowed) -> tuple[int, int]:
    """Cut `todo` [(depth, ring)] in nearest-next order. Returns (hops, links)."""
    if not todo:
        return 0, 0
    lines = [r.line for _, r in todo]
    tree = shapely.STRtree(lines)
    verts = np.vstack([r.c[:-1] for _, r in todo])
    owner = np.concatenate([np.full(len(r.c) - 1, i) for i, (_, r) in enumerate(todo)])
    left = np.ones(len(todo), dtype=bool)
    hops = links = 0
    for _ in range(len(todo)):
        i, linked = None, False
        if p.pos is not None and p.pos[2] < 0:
            here = Point(p.pos[0], p.pos[1])
            near = [j for j in tree.query(here, predicate="dwithin", distance=VEE_LINK_MAX) if left[j]]
            near.sort(key=lambda j: lines[j].distance(here))
            for j in near:
                d, r = todo[j]
                s0 = r.project(*p.pos[:2])
                x, y = r.at(s0)
                zl = max(p.pos[2], -d)  # link at the shallower of the two
                if allowed.at(-zl).contains(LineString([p.pos[:2], (x, y)])):
                    i, linked = j, True
                    break
        if i is None:
            cand = np.flatnonzero(left[owner])
            if p.pos is None:
                v = cand[np.argmin(verts[cand, 0] + verts[cand, 1])]
            else:
                dd = np.hypot(verts[cand, 0] - p.pos[0], verts[cand, 1] - p.pos[1])
                v = cand[np.argmin(dd)]
            i = int(owner[v])
            d, r = todo[i]
            s0 = r.project(*verts[v])
        left[i] = False
        x, y = r.at(s0)
        if linked:
            links += 1
            if p.pos[2] < -d:
                p.to(p.pos[0], p.pos[1], -d, RAPID_Z)  # rise to the shallower ring
            p.to(x, y, p.pos[2], p.t.feed)
            p.ramp_loop(r, s0, p.pos[2], -d)
        else:
            hops += 1
            p.travel(x, y, SAFE_Z if p.pos is None else VEE_CLEAR_Z)
            p.ramp_loop(r, s0, -prev + VEE_ENTRY_CLEAR, -d)
    p.retract(VEE_CLEAR_Z)
    return hops, links


# ---------------------------------------------------------------- profile with tabs

def profile(name: str, parts, tool: Tool, depth: float, tabs: int = 4,
            tab_h: float = 0.6, tab_w: float = 4.0, inside: bool = False, climb: bool = True,
            start: float = 0.0) -> Op:
    """Cut each part in `parts` free (outside profile, climb), leaving `tabs` bridges
    tab_h tall per part. Above the tab tops: full laps, each ramped in from the lap
    above. Below: the gaps between tabs only; each gap is entered by running forward
    over the floor of the pass above, ramping back down to the gap start, then cutting
    the gap, so no wedge is left after a tab. The bit crosses tabs LINK_CLEAR above
    their top, inside the slot.

    start > 0: the slot is already cut to `start` deep (a final pass that frees the part
    after the rest of the job): one pass to `depth` (and the tab top, if it falls between),
    entered down the open slot to LINK_CLEAR above its floor."""
    shape = unary_union(parts) if isinstance(parts, (list, tuple)) else parts
    if inside:  # cut a hole out: the tool runs inside each outline, the material around it stays
        keep = shape.buffer(tool.dia + 1.0).difference(shape)
        op = Op(name, tool, shape, depth, meta={"kind": "profile", "part": keep, "side": "inside"})
    else:
        op = Op(name, tool, shape.buffer(tool.dia).difference(shape), depth,
                meta={"kind": "profile", "part": shape, "side": "outside", "tabs": tabs})
    p = _Path(tool)
    z_tab = -depth + tab_h if tabs else -depth
    if start > 0:
        if not 0 < start < depth:
            raise ValueError(f"{name}: a final pass starts above its depth ({start:g} of {depth:g} mm)")
        levels = sorted({round(-depth, 6)} | ({round(z_tab, 6)} if tabs and -depth < z_tab < -start else set()),
                        reverse=True)
    else:
        levels = sorted(set(_levels(depth, tool.doc) + ([round(z_tab, 6)] if tabs else [])), reverse=True)
    top = LINK_CLEAR if start <= 0 else -start + LINK_CLEAR
    half = (tab_w + tool.dia) / 2  # along the tool-centre path
    for part in polys(shape):
        g = Polygon(part.exterior).buffer(-tool.r if inside else tool.r, quad_segs=16)
        if g.is_empty or g.area < 1e-6:
            raise ValueError(f"{name}: the inside outline is narrower than the {tool.dia:.3f} mm tool")
        # climb with a CW spindle: outside contours run CW, inside ones CCW
        ring = _Ring(_rings(g, climb if not inside else not climb)[0])
        centres = _tab_centres(part, ring, tabs)
        if tabs:
            gap, lr = _tab_gap(ring, centres, half), tool.doc / SLOPE
            if gap < lr + TAB_GAP_SPARE:
                raise ValueError(f"{name}: part too small for {tabs} tabs ({gap:.1f} mm gaps, "
                                 f"need {lr + TAB_GAP_SPARE:.1f})")
        x, y = ring.at(0.0)
        p.travel(x, y)
        zprev, s = (None if start <= 0 else -start), 0.0
        for k, z in enumerate(levels):
            if z >= z_tab - 1e-9:  # full lap
                z0 = top if k == 0 else zprev
                p.ramp_loop(ring, s, z0, z)
                s += (z0 - z) / SLOPE
            else:
                s = _gaps(p, ring, s, centres, half, zprev, z, z_tab)
            zprev = z
        p.retract()
    op.moves = p.m
    if tabs:
        op.notes.append(f"{tabs} tabs per part, {tab_w:.1f} mm wide, {tab_h:.2f} mm tall: "
                        f"cut them by hand after")
    return op


def _tab_gap(ring: _Ring, centres, half: float) -> float:
    return float((np.diff(centres + [centres[0] + ring.L]) - 2 * half).min())


def tab_step_max(shape, tool: Tool, tabs: int, tab_w: float, inside: bool = False) -> float:
    """The deepest step-down whose ramp fits between the tabs of every part (profile() refuses a deeper
    one). The planner's sweep asks this first, so it never picks a cut that has no toolpath."""
    if not tabs:
        return math.inf
    out = math.inf
    for part in polys(shape):
        g = Polygon(part.exterior).buffer(-tool.r if inside else tool.r, quad_segs=16)
        if g.is_empty or g.area < 1e-6:
            continue   # narrower than the tool: profile() says so
        ring = _Ring(_rings(g, True)[0])
        out = min(out, (_tab_gap(ring, _tab_centres(part, ring, tabs), (tab_w + tool.dia) / 2) - TAB_GAP_SPARE) * SLOPE)
    return out


def _tab_centres(part, ring: _Ring, tabs: int) -> list[float]:
    """Arc lengths of tab centres, ascending. A rectangle with 4 tabs gets one at the
    middle of each edge, with 2 tabs the middles of the long edges; anything else gets
    them evenly spaced."""
    if not tabs:
        return []
    c = list(part.exterior.coords)[:-1]
    rect = len(c) == 4 and abs(part.area - part.minimum_rotated_rectangle.area) < 1e-6 * part.area
    if rect and tabs in (2, 4):
        edges = [((c[i][0] + c[i - 1][0]) / 2, (c[i][1] + c[i - 1][1]) / 2,
                  math.dist(c[i], c[i - 1])) for i in range(4)]
        if tabs == 2:
            edges = sorted(edges, key=lambda e: -e[2])[:2]
        return sorted(ring.project(x, y) for x, y, _ in edges)
    return [ring.L * (i + 0.5) / tabs for i in range(tabs)]


def _gaps(p: _Path, ring: _Ring, s: float, centres, half, zprev, z, z_tab) -> float:
    """One pass below the tab tops. Tool is in the slot at arc length s, at or above
    zprev. Returns the arc length it finishes at."""
    L = ring.L
    lr = (zprev - z) / SLOPE
    hover = z_tab + LINK_CLEAR
    base = math.floor(s / L) * L
    gaps = []
    nxt = centres[1:] + [centres[0] + L]
    for c, cn in zip(centres, nxt):
        a, b = base + c + half, base + cn - half
        if a < s - 1e-9:  # gap already behind us on this lap: take it next lap
            a, b = a + L, b + L
        gaps.append((a, b))
    for a, b in sorted(gaps):
        # over the tab (or along the cut slot) at hover height, then down into air
        p.to(*ring.at(s), max(hover, p.pos[2]), RAPID_Z)
        p.along(ring, s, a, lambda _: max(hover, p.pos[2]), p.t.feed)
        p.down(zprev)
        p.along(ring, a, a + lr, lambda _: zprev, p.t.feed)  # floor of the pass above
        p.along(ring, a + lr, a, lambda q: zprev - (a + lr - q) * SLOPE, p.ramp_feed)  # ramp back
        p.along(ring, a, b, lambda _: z, p.t.feed)
        s = b
    return s


# ---------------------------------------------------------------- bore

def leaves_core(dia: float, tool: Tool) -> bool:
    """One turn of the helix clears a hole up to twice the tool's diameter; a wider one keeps a core in
    the middle. Such a hole is cleared as a round pocket."""
    return dia > 2 * tool.dia - 0.02


def bore(name: str, cx: float, cy: float, dia: float, tool: Tool, depth: float) -> Op:
    """Helical bore: tool centre on a circle of (dia - tool.dia)/2, descending at SLOPE
    (and no more than tool.doc per turn), then a full circle at the bottom."""
    op = Op(name, tool, Point(cx, cy).buffer(dia / 2, quad_segs=64), depth, meta={"kind": "bore"})
    if leaves_core(dia, tool):
        # it left the core standing in a blind hole, and drove sideways through it at full depth to get off
        # the wall (every build to 42): never made again, by any caller
        raise ValueError(f"{name}: a {dia:.3f} mm hole is wider than twice the {tool.dia:.3f} mm tool: clear it as a pocket")
    R = (dia - tool.dia) / 2
    if R < 0.1 * tool.dia:
        op.notes.append(f"{dia:.3f} mm hole too small for a helix with the {tool.dia:.3f} mm tool")
        return op
    n = max(24, int(math.pi / math.acos(max(-1.0, 1 - ARC_CHORD / R))))
    chord = 2 * R * math.sin(math.pi / n)
    pitch = min(tool.doc, n * chord * SLOPE)  # slope measured on the chords actually cut
    p = _Path(tool)
    p.travel(cx + R, cy)
    p.down(LINK_CLEAR)
    z, turn = LINK_CLEAR, 0
    while z > -depth + 1e-9:
        for i in range(1, n + 1):
            a = 2 * math.pi * i / n
            z = max(-depth, z - pitch / n)
            p.to(cx + R * math.cos(a), cy + R * math.sin(a), z, min(tool.feed * 0.6, p.ramp_feed))  # CCW: climb inside
        turn += 1
    for i in range(1, n + 1):
        a = 2 * math.pi * i / n
        p.to(cx + R * math.cos(a), cy + R * math.sin(a), -depth, tool.feed * 0.6)
    p.to(cx, cy, -depth, tool.feed * 0.6)  # off the wall before lifting
    p.retract()
    op.moves = p.m
    op.notes.append(f"helix {turn} turns, pitch {pitch:.3f} mm")
    return op


def union(*gs):
    return unary_union([g for g in gs if g is not None and not g.is_empty])
