"""Outcome spec -> what the machine does, per segment, with the reason for each number.

1. optimize.sweep picks, per feature, tool / dial / step-down / engagement / strategy.
2. cam.ops builds the toolpaths (pocket, bore, slot; plus a finish ring for rough+finish).
3. Exits: no vertical lift from the bottom of a cut; the tool backs along the path it just
   cut while rising (it never stops at full depth).
4. Per segment, on a heightmap of the stock in program order: the real radial and axial
   engagement, whether the move forms a final wall (and its normal), then the feed from the
   same model as the sweep. Wall moves carry the deflection budget and get the pre-offset.
5. explain: per segment and per feature, the binding constraint, the headroom to the next
   one, predicted drift/error, confidence, the params it rests on and the Learn test that
   would measure the weakest one.

Decision rule, plainly: take the deepest step-down the measured chatter map allows (with a
safety factor) at the fastest-cutting dial; at that dial the feed is the lowest of the
ceilings (chip, deflection budget, machine/runner rate, power, allowance). Because the
deflection ceiling is a chip-thickness ceiling, a higher rpm at the same feed thins the chip
and raises it: the sweep prefers the higher stable dial whenever it does not rub (minimum
chip) or overheat (surface speed). If a wall's predicted drift exceeds what the tolerance
leaves after the step grid and lost motion, rough with an allowance and finish light.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace

import numpy as np
import shapely
from shapely.geometry import LineString, Point, box

from cam import gcode, ops as camops
from cam.tools import RAPID_XY, RAPID_Z, SAFE_Z, TOOLS, Tool
from intent import compensate, model as M, optimize
from intent.engage import Heightmap
from intent import pathtime
from intent.profile import Profile, learn_test, not_reading
from intent.spec import Feature, JobSpec

LIFT_BACK_MM = 1.0       # length of path retraced while lifting out of a cut
FEED_QUANT = 10.0        # mm/min
WALL_PROBE = 0.05        # mm beyond the tool radius to look for material
CHORD_ROOM = 0.01        # mm kept free inside the gouge band for chord sag
AE_MIN = 0.01            # below this the move is a link over cleared floor
CONF_ORDER = {"measured": 0, "estimated": 1, "default": 2}


@dataclass
class OpPlan:
    op: camops.Op
    feature: Feature
    role: str              # clear | finish | slot
    dial: int
    rpm: float
    cand: dict             # the sweep's chosen row
    wall_area: object      # the feature's final region (wall test)
    allowance: float
    feed_scale: float = 1.0  # a release pass under tape / vacuum: this share of the planned feed (intent.stack)


@dataclass
class ToolJob:
    name: str
    tool: Tool
    ops: list
    segments: list = field(default_factory=list)   # explain per move (aligned with moves())
    pauses: dict = field(default_factory=dict)       # move index -> operator note (dial change)
    dials: list = field(default_factory=list)
    cycles: list = field(default_factory=list)       # drilling: intent.drilling.Cycle per hole (segments say which)

    def moves(self) -> list:
        return [m for p in self.ops for m in p.op.moves]


@dataclass
class Plan:
    spec: JobSpec
    profile: Profile
    report: dict
    jobs: list
    ok: bool
    errors: list
    warnings: list
    features: dict
    no_plan: list = field(default_factory=list)  # [{feature, reason, message, rejected, next_test}]
    stack: dict = field(default_factory=dict)    # intent.stack.explain + "lines": per feature, what the bottom does


# ---------------------------------------------------------------- toolpath building

def finish_ring(name: str, area, tool: Tool, depth: float, ap: float) -> camops.Op:
    """One contour on the final wall per level of `ap`, each entered by a ramp along itself
    from just above the level finished before (the roughing has cleared the inside)."""
    op = camops.Op(name, tool, area, depth, meta={"kind": "pocket"})
    reach = area.buffer(-tool.r)
    if reach.is_empty:
        op.notes.append("finish ring: nothing reachable")
        return op
    rings = [camops._Ring(r) for r in camops._rings(reach, climb_outside=False)]
    rings = [r for r in rings if r.L >= 0.5 * tool.dia]
    p, zprev = camops._Path(tool), 0.0
    for z in camops._levels(depth, ap):
        zc = zprev + camops.LINK_CLEAR
        for ring in rings:
            s0 = ring.project(*p.pos[:2]) if p.pos is not None else 0.0
            x, y = ring.at(s0)
            p.travel(x, y, camops.SAFE_Z)
            p.ramp_loop(ring, s0, zc, z)
            p.retract(zc)
        p.retract()
        zprev = z
    p.retract()
    op.moves = p.m
    op.notes.append(f"finish ring: {len(rings)} contour(s), passes of {ap:.3f} mm")
    return op


def lift_exits(moves: list, dz: float = camops.LINK_CLEAR, back: float = LIFT_BACK_MM) -> list:
    """Replace each vertical lift that starts below the top face with: retrace up to `back`
    mm of the path just cut (point by point, so arcs stay arcs) while rising dz, then lift
    straight up from there. The tool never stops at the bottom of a cut. The rise rate
    (dz / back) is steeper than any ramp, so the retrace stays inside the cut it came from.
    A lift that ends below the top face (over a tab) is still in the slot: the tool then runs back
    forward over the same points before going on, since a straight line from the end of the retrace
    cut across the arc of a corner (0.042 mm into the part, 2026-12-30)."""
    out: list = []
    for m in moves:
        prev = out[-1] if out else None
        vertical_up = (prev is not None and m[2] > prev[2] + 1e-9 and prev[2] < -1e-9
                       and abs(m[0] - prev[0]) < 1e-9 and abs(m[1] - prev[1]) < 1e-9)
        if vertical_up:
            trail = _back_along(out, back)
            if trail:
                rise = min(dz, m[2] - prev[2])
                total = trail[-1][2]
                for x, y, s in trail:
                    out.append((round(x, 4), round(y, 4), round(prev[2] + rise * s / total, 4), prev[3]))
                if out[-1][2] < m[2] - 1e-9:
                    out.append((out[-1][0], out[-1][1], m[2], m[3]))
                if m[2] < -1e-9:
                    out += [(round(x, 4), round(y, 4), m[2], prev[3]) for x, y, _ in reversed(trail[:-1])]
                    out.append((prev[0], prev[1], m[2], prev[3]))
                continue
        out.append(m)
    return out


def _back_along(path: list, back: float) -> list[tuple[float, float, float]]:
    """[(x, y, distance back)] retracing the path from its end, up to `back` mm, over points
    at the end's depth (or, if the end was reached by a ramp, back up that ramp)."""
    z = path[-1][2]
    trail, run, i = [], 0.0, len(path) - 1
    while i > 0:
        a, b = path[i], path[i - 1]
        same = abs(b[2] - z) < 1e-9
        if not same and trail:
            break
        d = math.dist(a[:2], b[:2])
        if d < 1e-9:
            if not same:
                break
            i -= 1
            continue
        if run + d >= back:
            t = (back - run) / d
            trail.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, back))
            return trail
        run += d
        trail.append((b[0], b[1], run))
        if not same:
            break  # one ramp segment is enough
        i -= 1
    return trail


def _ops_for(f: Feature, c: dict, tool: Tool, spec: JobSpec | None = None,
             release=None) -> list[tuple[camops.Op, str, object]]:
    if f.kind in ("profile", "face", "engrave", "vcarve", "chamfer"):
        from intent import kinds
        return kinds.ops_for(f, c, tool, spec, release)
    A = float(c["allow"])
    area = f.area()
    if f.kind == "slot":
        g = f.geometry
        op = camops.slot(f.id, tuple(g["a"]), tuple(g["b"]), tool, f.depth)
        return [(op, "slot", area)]
    if f.kind == "bore" and not camops.leaves_core(f.geometry["dia"] - 2 * A, tool):
        g = f.geometry
        if not A:
            return [(camops.bore(f.id, g["cx"], g["cy"], g["dia"], tool, f.depth), "clear", area)]
        rough = camops.bore(f"{f.id} rough", g["cx"], g["cy"], g["dia"] - 2 * A, tool, f.depth)
        fin = finish_ring(f"{f.id} finish", area, replace(tool, feed=round(c["f_wall"])), f.depth, c["ap_f"])
        return [(rough, "clear", area), (fin, "finish", area)]
    if not A:
        return [(camops.pocket(f.id, area, tool, f.depth), "clear", area)]
    rough = camops.pocket(f"{f.id} rough", area.buffer(-A, join_style="mitre"), tool, f.depth)
    fin = finish_ring(f"{f.id} finish", area, replace(tool, feed=round(c["f_wall"])), f.depth, c["ap_f"])
    return [(rough, "clear", area), (fin, "finish", area)]


# ---------------------------------------------------------------- per-segment solve

def _wall_normal(area, kind: str, a, b, r: float):
    """Unit normal toward final-wall material beside the move a->b, or None (no wall)."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    L = math.hypot(dx, dy)
    if L < 1e-6:
        return None
    nl = (-dy / L, dx / L)
    mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
    reg = area.buffer(r) if kind == "slot" else area
    out = []
    for n in (nl, (-nl[0], -nl[1])):
        q = (mx + n[0] * (r + WALL_PROBE), my + n[1] * (r + WALL_PROBE))
        if not reg.contains(Point(q)):
            out.append(n)
    if len(out) == 1:
        return out[0]
    if len(out) == 2 and kind == "slot":
        return out[0]  # both sides are wall: the slot wanders sideways (no single side to offset)
    return None


def _axis_cap(a, b, feed: float, m: M.Machine) -> tuple[float, bool]:
    d = [b[i] - a[i] for i in range(3)]
    L = math.sqrt(sum(v * v for v in d))
    if L < 1e-12:
        return feed, False
    cap = feed
    for v, lim in zip(d, (m.feed_xy_max, m.feed_xy_max, m.feed_z_max)):
        if abs(v) > 1e-9:
            cap = min(cap, lim * L / abs(v))
    return cap, cap < feed - 1e-9


def _conf(keys: list[str], p: Profile, extra: str | None = None) -> str:
    """The label a prediction carries (measured / estimated / default): words, not a number the program
    is made from, so these reads do not make a written plan stale (intent.profile not_reading)."""
    with not_reading():
        cs = [p.confidence(k) for k in keys if p.has(k)]
    if extra:
        cs.append(extra)
    return max(cs, key=lambda c: CONF_ORDER[c]) if cs else "default"


def _suggest(keys: list[str], p: Profile, tool_key: str) -> list[str]:
    """Which Learn test would firm a prediction up: advice, not read for the program (see _conf)."""
    out = []
    with not_reading():
        for k in keys:
            if p.has(k) and p.confidence(k) != "measured":
                sub = tool_key if k in ("cut_force_k_n_per_mm2", "chatter_onset_ap_mm", "deflection_tool_mm_per_n") else None
                out.append(f"{k} is {p.confidence(k)}: run {learn_test(k, sub)}")
    return out


def _vee_segments(tj: ToolJob, m: M.Machine, progress=None) -> None:
    """V-bits: no force model, so every cutting move runs at the candidate's chart feed (or the
    pinned one), ramps at the ramp feed, air at the rapid rate (all capped per axis)."""
    p = m.profile
    gi, prev = 0, None
    for opp in tj.ops:
        f_cut, f_ramp = float(opp.cand["f_clear"]), float(opp.cand["f_ramp"])
        bind = str(opp.cand["bind"])
        new_moves = []
        for mv in opp.op.moves:
            a = prev if prev is not None else (mv[0], mv[1], SAFE_Z, mv[3])
            seg = {"i": gi, "op": opp.op.name, "feature": opp.feature.id, "dial": opp.dial, "rpm": round(opp.rpm)}
            gi += 1
            below = a[2] < -1e-9 or mv[2] < -1e-9
            if not below:
                f, capped = _axis_cap(a, mv, min(mv[3], RAPID_XY if abs(mv[2] - a[2]) < 1e-9 else RAPID_Z), m)
                seg.update(kind="air", binding="machine_rate" if capped else "rapid")
            elif mv[2] < a[2] - 1e-9:
                f, capped = _axis_cap(a, mv, min(mv[3], f_ramp), m)
                seg.update(kind="ramp", binding="machine_rate" if capped else "ramp")
            elif mv[2] > a[2] + 1e-9:
                f, _ = _axis_cap(a, mv, min(mv[3], f_cut), m)
                seg.update(kind="lift", binding="link")
            else:
                f, capped = _axis_cap(a, mv, f_cut, m)
                seg.update(kind="cut", binding="machine_rate" if capped else bind)
            f = max(FEED_QUANT, math.floor(f / FEED_QUANT) * FEED_QUANT)
            seg["feed"] = f
            seg["margin"] = None
            rests = list(M.RESTS_ON.get(seg["binding"], []))
            seg["rests_on"] = rests
            seg["confidence"] = "default" if seg["kind"] in ("cut", "ramp") else _conf(rests, p)
            new_moves.append((mv[0], mv[1], mv[2], f))
            tj.segments.append(seg)
            prev = mv
        opp.op.moves = new_moves
        feeds = [q[3] for q in new_moves]
        opp.op.tool = replace(opp.op.tool, feed=max(feeds) if feeds else opp.op.tool.feed)
        if progress:
            progress(len(new_moves))


def _drill_segments(tj: ToolJob, m: M.Machine, progress=None) -> None:
    """Drills and spot drills: every feed move at the drill chart's feed (intent.drilling), rapids at
    the rapid rate (capped per axis). Each move says which hole's cycle it belongs to (tj.cycles), so
    a mill's post writes the canned cycle and a router runs the moves as they stand."""
    gi, prev = 0, None
    for opp in tj.ops:
        k = len(tj.cycles)
        tj.cycles.append(opp.op.meta["cycle"])
        new_moves = []
        for mv in opp.op.moves:
            a = prev if prev is not None else (mv[0], mv[1], SAFE_Z, mv[3])
            seg = {"i": gi, "op": opp.op.name, "feature": opp.feature.id, "dial": opp.dial, "rpm": round(opp.rpm),
                   "cycle": k}
            gi += 1
            rapid = mv[3] in (RAPID_XY, RAPID_Z)
            f, capped = _axis_cap(a, mv, mv[3], m)
            if not rapid:
                seg.update(kind="drill", binding="machine_rate" if capped else "drill_chart")
            elif mv[2] > a[2] + 1e-9:
                seg.update(kind="lift", binding="rapid")
            else:
                seg.update(kind="air", binding="machine_rate" if capped else "rapid")
            f = max(FEED_QUANT, math.floor(f / FEED_QUANT) * FEED_QUANT)
            seg["feed"] = f
            seg["margin"] = None
            seg["rests_on"] = list(M.RESTS_ON.get(seg["binding"], []))
            seg["confidence"] = "estimated" if seg["kind"] == "drill" else _conf(seg["rests_on"], m.profile)
            new_moves.append((mv[0], mv[1], mv[2], f))
            tj.segments.append(seg)
            prev = mv
        opp.op.moves = new_moves
        if progress:
            progress(len(new_moves))


def _segments(tj: ToolJob, spec: JobSpec, m: M.Machine, progress=None) -> None:
    """Fill per-segment feeds (rewriting op.moves), pre-offsets and explain records.
    progress(n) is called with the number of moves done since the last call."""
    if tj.tool.kind in ("drill", "spot"):
        _drill_segments(tj, m, progress)
        return
    if tj.tool.kind == "vee":
        _vee_segments(tj, m, progress)
        return
    mat = spec.material
    tool = tj.tool
    K = M.cut_k(m, mat, tool)
    onset, oconf, osrc = M.onset_table(m, mat, tool)
    allm = tj.moves()
    xs, ys = [p[0] for p in allm], [p[1] for p in allm]
    hm = Heightmap((min(xs), min(ys)), (max(xs), max(ys)), tool.dia)
    p = m.profile
    clipped = set(p.value("mic_clipped_dials") or [])
    prev = None
    gi = 0
    for opp in tj.ops:
        it = opp.feature.intent
        budget = M.deflection_budget_mm(m, it.tolerance_mm, spec.lost_motion_comp, K.rel_sigma, spec.deflection_comp,
                                        M.runout_mm(tool))
        rpm = opp.rpm
        base_link = float(opp.cand["f_clear"])
        ramp_cap = float(opp.cand["f_ramp"])
        new_moves, offsets = [], []
        for mv in opp.op.moves:
            seg = {"i": gi, "op": opp.op.name, "feature": opp.feature.id, "dial": opp.dial, "rpm": round(rpm)}
            gi += 1
            a = prev if prev is not None else (mv[0], mv[1], SAFE_Z, mv[3])
            b = mv
            below = a[2] < -1e-9 or b[2] < -1e-9
            ae, ap = hm.move(a[:3], b[:3]) if below else (0.0, 0.0)
            off = None
            if not below:
                f = min(mv[3], RAPID_XY if abs(b[2] - a[2]) < 1e-9 else RAPID_Z)
                f, capped = _axis_cap(a, b, f, m)
                # a link under the clearance plane is tagged at cutting feed by cam.ops: not a rapid
                level = abs(b[2] - a[2]) < 1e-9
                still = abs(b[0] - a[0]) < 1e-9 and abs(b[1] - a[1]) < 1e-9
                rapid = (level and mv[3] == RAPID_XY) or (still and mv[3] == RAPID_Z)
                seg.update(kind="air", binding=("machine_rate" if capped else "rapid") if rapid else "link", margin=None)
            elif b[2] < a[2] - 1e-9:
                f, capped = _axis_cap(a, b, min(mv[3], ramp_cap), m)
                seg.update(kind="ramp", binding="machine_rate" if capped else "ramp", margin=None,
                           ae=round(ae, 3), ap_mm=round(ap, 3))
            elif b[2] > a[2] + 1e-9:
                f, _ = _axis_cap(a, b, min(mv[3], base_link), m)
                seg.update(kind="lift", binding="link", margin=None)
            elif ae < AE_MIN:
                f, _ = _axis_cap(a, b, base_link, m)
                seg.update(kind="link", binding="link", margin=None)
            else:
                f, off = _cut(seg, opp, tool, K, m, mat, a, b, ae, max(ap, 1e-3), rpm, budget, onset)
                pf = (opp.feature.pin or {}).get("feed")
                if pf is not None and pf < f:
                    f = pf
                    seg["binding"] = "pin"
            if opp.feed_scale < 1 and seg["kind"] in ("cut", "ramp"):
                cap = opp.feed_scale * float(opp.cand["f_clear"])
                if cap < f:
                    f = cap
                    seg["binding"] = "hold"
            f = max(FEED_QUANT, math.floor(f / FEED_QUANT) * FEED_QUANT)
            if seg["kind"] == "cut" and f < M.min_chip_feed(mat, tool, rpm, ae):
                seg["warning"] = "chip under the rubbing floor at this rpm"
            seg["feed"] = f
            rests = list(M.RESTS_ON.get(seg["binding"], []))
            extra = None
            if seg["kind"] in ("cut", "ramp"):
                rests.append("chatter_onset_ap_mm")
                extra = "estimated" if (oconf != "measured" or opp.dial in clipped) else None
            seg["rests_on"] = rests
            seg["confidence"] = _conf(rests, p, extra)
            sug = _suggest(rests, p, tool.key)
            if seg["kind"] in ("cut", "ramp") and opp.dial in clipped:
                sug.append(f"dial {opp.dial}: mic clipped in the chatter map; re-run learn:chatter-map:{tool.key} "
                           f"with a lower mic gain")
            if sug:
                seg["suggest"] = sug
            new_moves.append((mv[0], mv[1], mv[2], f))
            offsets.append(off)
            tj.segments.append(seg)
            prev = mv
            if progress and len(new_moves) % 200 == 0:
                progress(200)
        if progress:
            progress(len(new_moves) % 200)
        if spec.deflection_comp:
            new_moves = compensate.deflection(new_moves, offsets)
        opp.op.moves = new_moves
        feeds = [q[3] for q in new_moves]
        opp.op.tool = replace(opp.op.tool, feed=max(feeds) if feeds else opp.op.tool.feed)


def _cut(seg, opp: OpPlan, tool: Tool, K, m: M.Machine, mat, a, b, ae, ap, rpm, budget, onset):
    normal = None
    if opp.role in ("finish", "slot", "profile", "release") or (opp.role == "clear" and not opp.allowance):
        normal = _wall_normal(opp.wall_area, opp.feature.kind, a, b, tool.r)
    c = m.compliance(tool.key, *normal) if normal else m.worst_compliance(tool.key)
    lim = M.feed_limits(m, mat, tool, K.value, rpm, ap, ae,
                        budget if normal else None,
                        opp.allowance if (opp.role == "clear" and opp.allowance) else None, c)
    f, bi, head = M.resolve(lim)
    f, capped = _axis_cap(a, b, float(f), m)
    binding = "machine_rate" if capped else M.LIMITS[int(bi)]
    delta = float(M.deflection_mm(m, K.value, tool, rpm, ap, ae, f, c))
    stable = float(M.a_lim(onset[str(opp.dial)], max(ae, M.X_FLOOR)))
    seg.update(kind="cut", ae=round(ae, 3), ap_mm=round(ap, 3), binding=binding,
               margin=None if not np.isfinite(head) else round(float(head), 3),
               chatter_margin=round(1.0 - ap / stable, 3), wall=bool(normal), pred_drift_um=round(delta * 1000, 1))
    off = None
    if normal is not None:
        if opp.feature.kind != "slot":
            off = _inside(opp, tool, b, compensate.wall_offset(delta, normal))
        comp = math.hypot(*off) if off else 0.0
        res = max(delta - comp, delta * K.rel_sigma) if comp > 0 else delta
        seg.update(comp_um=round(comp * 1000, 1), pred_residual_um=round(res * 1000, 1),
                   deflection_budget_um=round(budget * 1000, 1))
    return f, off


_ALLOWED: dict = {}


def _inside(opp: OpPlan, tool: Tool, b, off: tuple[float, float]) -> tuple[float, float] | None:
    """Shrink a pre-offset until the shifted point stays inside dfm's gouge band, with room
    for the chord sag of arcs written as lines (CHORD_ROOM)."""
    key = id(opp.op)
    if key not in _ALLOWED or _ALLOWED[key][0] is not opp.op:
        g = opp.op.area.buffer(-tool.r + camops.GOUGE_TOL - CHORD_ROOM)
        shapely.prepare(g)
        _ALLOWED[key] = (opp.op, g)
    g = _ALLOWED[key][1]
    for k in (1.0, 0.66, 0.33):
        if shapely.contains_xy(g, b[0] + off[0] * k, b[1] + off[1] * k):
            return (off[0] * k, off[1] * k)
    return None


# ---------------------------------------------------------------- the plan

def _keepout_errors(spec: JobSpec, jobs: list) -> list[str]:
    boxes = [box(*r) for f in spec.features for r in f.intent.keep_out]
    if not boxes:
        return []
    errs = []
    for tj in jobs:
        mv = tj.moves()
        for (a, b) in zip(mv, mv[1:]):
            seg = LineString([a[:2], b[:2]]) if math.dist(a[:2], b[:2]) > 1e-9 else Point(b[:2])
            env = seg.buffer(tj.tool.r)
            for k, bx in enumerate(boxes):
                if env.intersects(bx):
                    errs.append(f"{tj.name}: toolpath enters keep-out {k + 1} near X{b[0]:.2f} Y{b[1]:.2f}")
                    break
            if errs:
                break
    return errs


def _travel_errors(spec: JobSpec, profile: Profile, jobs: list | None = None) -> list[str]:
    """The blank (and, once planned, the toolpath's span with the tool) against the machine's
    travel: a plain refusal per axis that does not fit. Axes the profile does not give: no check."""
    errs = []
    names = {"x": "long (X)", "y": "deep (Y)", "z": "thick (Z)"}
    for ax in ("x", "y", "z"):
        lim = profile.value(f"travel_{ax}_mm")
        if not isinstance(lim, (int, float)) or lim <= 0:
            continue
        need = float(spec.stock[ax])
        what = "The blank is"
        if jobs and ax in "xy":
            k = "xy".index(ax)
            vals = [(m[k] - tj.tool.r, m[k] + tj.tool.r) for tj in jobs for m in tj.moves()]
            if vals:
                span = max(v[1] for v in vals) - min(v[0] for v in vals)
                if span > need:
                    need, what = span, "The toolpath spans"
        if need > lim + 1e-6:
            # the blank itself too big: a smaller part or a bigger machine; the toolpath past the
            # blank: something reaches off the part (round 2, p-e)
            fix = ("this part does not fit this machine: cut it on a bigger one, or split it"
                   if what == "The blank is" else "a feature reaches past the part: move it onto the part")
            errs.append(f"{what} {need:.1f} mm {names[ax]}, more than this machine's {lim:.0f} mm of travel: {fix}")
    return errs


def op_rank(q: OpPlan) -> int:
    """cut_rank of the op's feature; a release pass (the one that frees a part) after everything."""
    return 3 if q.role == "release" else cut_rank(q.feature)


def cut_rank(f: Feature) -> int:
    """When a feature is cut: 0 facing (the top is made first), 2 an outside profile (it frees the
    part from the blank), 1 everything inside the part."""
    if f.kind == "face":
        return 0
    if f.kind == "profile" and (f.options or {}).get("side", "outside") != "inside":
        return 2
    return 1


# A mill cuts a part free on parallels or in a vise: a profile cut to exactly the stock's thickness
# leaves a skin and a burr on the bottom edge, so it goes this far below. 0.25 mm (.010 in) is the
# conventional amount, not a cited figure; the spec allows up to stock z + 0.3. A router keeps the
# depth it was given (it would cut the spoilboard). This is the rule for a job with no stack; a job
# that describes what is under the part plans by intent.stack (which applies this one for old jobs).
BREAKTHROUGH_MM = 0.25


def breakthrough(spec: JobSpec, profile: Profile) -> JobSpec:
    if profile.kind != "mill":
        return spec
    z = float(spec.stock["z"])
    feats = tuple(replace(f, depth=z + BREAKTHROUGH_MM) if f.kind == "profile" and f.depth >= z - 1e-6
                  and f.depth < z + BREAKTHROUGH_MM else f for f in spec.features)
    return replace(spec, features=feats)


class Cancelled(Exception):
    """The caller's progress callback asked to stop (a cancelled background task)."""


def _faced_first(spec: JobSpec) -> list[str]:
    """Depths count from the stock top: facing takes that much off every V-cut under it, so it comes out narrower."""
    faces = [f for f in spec.features if f.kind == "face"]
    out = []
    for f in spec.features:
        if f.kind not in ("vcarve", "chamfer", "engrave"):
            continue
        t = max((q.depth for q in faces if q.region().intersects(f.area())), default=0.0)
        if t > 1e-6:
            out.append(f"{f.id}: its {f.depth:g} mm depth counts from the stock top before facing, so {max(0.0, f.depth - t):.2f} mm "
                       f"of it is left in the faced surface: add {t:g} mm to its depth, or face in a job of its own first")
    return out


def _clear_floor(f: Feature, vee: Tool, spec: JobSpec, profile: Profile, m: M.Machine, in_use=()):
    """The flat cutter's pass over a V-carve's wide floor (kinds.clearing), planned by the same sweep and gates as
    any pocket, or None when there is little floor or no flat cutter here can cut it."""
    from intent import kinds
    got = kinds.clearing(f, vee, spec)
    if got is None:
        return None
    floor, pocket, tools = got
    if not m.continuous:   # a tool change by hand costs more than a slower cutter: use one already in the job
        tools = tuple(t for t in tools if t in in_use) or tools
    c = optimize.sweep(replace(spec, features=(pocket,), tools=tools), profile)["_chosen"][f.id]
    if c is None:
        return None
    rpm = m.dial_rpm[str(int(c["dial"]))]
    tool = replace(TOOLS[c["tool"]], feed=float(round(c["f_clear"])), doc=float(c["ap"]), stepover=float(c["x"]),
                   router_dial=f"S{rpm:.0f}" if m.continuous else f"{int(c['dial'])} (~{rpm:.0f} rpm)")
    op = camops.pocket(f"{f.id} floor", floor, tool, f.depth)
    if not op.moves:
        return None
    op.notes = [n for n in op.notes if "left uncut" not in n]   # the V-bit cuts it next
    op.moves = gcode.thin(lift_exits(op.moves))
    return OpPlan(op, pocket, "clear", int(c["dial"]), rpm, c, floor, 0.0, 1.0)


def solve(spec: JobSpec, profile: Profile, progress=None) -> Plan:
    """progress(fraction 0..1, stage) is called as the work proceeds (sweep, then the
    per-move engagement solve, which is most of the time); it may raise Cancelled."""
    def sweep_prog(k, n, stage):
        if progress:
            progress(0.1 * k / max(n, 1), stage)
    too_big = _travel_errors(spec, profile)
    if too_big:  # nothing to plan on this machine: say so before any sweep
        rows = [{"feature": f.id, "reason": "travel", "message": too_big[0], "rejected": {too_big[0]: 1},
                 "next_test": None} for f in spec.features]
        rep = {"tried": 0, "wall_s": 0.0, "features": {}, "next_test": {}, "feasible": False, "predicted_time_s": 0.0}
        return Plan(spec, profile, rep, [], False, too_big, [], {f.id: {"feasible": False, "rejected": {too_big[0]: 1}}
                                                                 for f in spec.features}, rows)
    from intent import stack as STK
    spec, prep = STK.prepare(spec, profile.kind)
    rep = optimize.sweep(spec, profile, progress=sweep_prog)
    chosen = rep.pop("_chosen")
    m = M.Machine.of(profile)
    errors, warnings, no_plan = [], [], []
    v_only = []
    feats = {}
    by_tool: dict[str, list[OpPlan]] = {}
    for f in spec.features:
        c = chosen[f.id]
        fr = rep["features"][f.id]
        if c is None:
            np_row = _no_plan(f, fr, rep)
            errors.append(np_row["message"])
            no_plan.append(np_row)
            feats[f.id] = {"feasible": False, "rejected": fr["rejected"], **({"pin": fr["pin"]} if f.pin else {})}
            continue
        dial = int(c["dial"])
        rpm = m.dial_rpm[str(dial)]
        base = TOOLS[c["tool"]]
        if base.kind == "drill":  # a drilled hole: its spot and its drill, each in its own tool's program
            from intent import drilling
            try:
                built = drilling.ops_for(f, c, base, spec, m)
            except ValueError as exc:
                errors.append(f"{f.id}: {exc}")
                no_plan.append({"feature": f.id, "reason": "toolpath", "message": f"{f.id}: {exc}",
                                "rejected": {str(exc): 1}, "next_test": None})
                feats[f.id] = {"feasible": False, "rejected": {str(exc): 1}}
                continue
            for op, role, area, tk, sp in built:
                op.tool = replace(op.tool, router_dial=f"S{sp.rpm:.0f}" if m.continuous else f"{sp.dial} (~{sp.rpm:.0f} rpm)")
                cand = {**c, "tool": tk, "dial": sp.dial, "f_clear": sp.feed, "f_ramp": sp.feed, "bind": "drill_chart"}
                by_tool.setdefault(tk, []).append(OpPlan(op, f, role, sp.dial, float(sp.rpm), cand, area, 0.0))
            feats[f.id] = _drill_explain(f, c, fr, m, spec)
            continue
        tool = replace(base, feed=float(round(c["f_clear"])), doc=float(c["ap"]), stepover=float(c["x"]),
                       router_dial=f"S{rpm:.0f}" if m.continuous else f"{dial} (~{rpm:.0f} rpm)")
        first = _clear_floor(f, tool, spec, profile, m, by_tool) if f.kind == "vcarve" else None
        if f.kind == "vcarve" and first is None and not any(TOOLS[t].kind == "flat" for t in spec.tools):
            from intent import kinds as KD
            wide = f.region().buffer(-f.depth * tool.vee_k()).area
            if wide >= KD.CLEAR_MIN_MM2:
                v_only.append((f.id, wide))
        try:
            if first is not None:
                from intent import kinds
                by_tool.setdefault(first.cand["tool"], []).append(first)
                built = [(camops.vcarve(f.id, f.region(), tool, f.depth, kinds.VEE_STEP, cleared=camops.swept(first.op)),
                          "groove", f.region())]
            else:
                built = _ops_for(f, c, tool, spec, prep.release.get(f.id))
        except ValueError as exc:  # cam.ops refusals (too small for its tabs, too short to ramp ...)
            errors.append(f"{f.id}: {exc}")
            no_plan.append({"feature": f.id, "reason": "toolpath", "message": f"{f.id}: {exc}",
                            "rejected": {str(exc): 1}, "next_test": None})
            feats[f.id] = {"feasible": False, "rejected": {str(exc): 1}}
            continue
        for op, role, area in built:
            if not op.moves:
                errors.append(f"{op.name}: no toolpath ({'; '.join(op.notes)})")
                continue
            if tool.kind != "vee":  # a V-bit lifts out of its own V: cam.ops.vcarve's exits stand
                op.moves = lift_exits(op.moves)
            op.moves = gcode.thin(op.moves)
            scale = prep.release[f.id].feed_scale if role == "release" else 1.0
            by_tool.setdefault(c["tool"], []).append(OpPlan(op, f, role, dial, rpm, c, area, float(c["allow"]), scale))
        feats[f.id] = _feature_explain(f, c, fr, m, spec)
        if first is not None:
            k = first.cand
            feats[f.id]["clearing"] = {"tool": k["tool"], "dial": int(k["dial"]), "ap_mm": round(float(k["ap"]), 4),
                                       "feed_mm_min": round(float(k["f_clear"]))}
            if feats[f.id].get("chosen"):
                feats[f.id]["chosen"]["clearing"] = feats[f.id]["clearing"]
    jobs = []
    multi = len(by_tool) > 1
    total = sum(len(q.op.moves) for plans in by_tool.values() for q in plans) or 1
    done = [0]

    def seg_prog(n):
        done[0] += n
        if progress:
            progress(0.1 + 0.9 * min(1.0, done[0] / total),
                     f"engagement {done[0]:,}/{total:,} moves")
    # the part stays part of the blank until the end: facing first, the outside profile (the cut that
    # frees it) last, within each tool's program and across programs (round 2: a Haas bracket was cut
    # free on its tabs, then its holes and pocket were machined)
    # a spot drill runs before the drills it starts holes for (a tie otherwise keeps the spec's order)
    for tk in sorted(by_tool, key=lambda k: (max(op_rank(q) for q in by_tool[k]),
                                             min(op_rank(q) for q in by_tool[k]),
                                             0 if all(q.role == "spot" for q in by_tool[k]) else 1)):
        plans = by_tool.pop(tk)
        by_tool[tk] = plans
    for tk, plans in by_tool.items():
        # stable: spec order within a rank and dial; fewest dial changes inside each rank
        plans = sorted(plans, key=lambda q: (op_rank(q), q.dial))
        if TOOLS[tk].kind in ("drill", "spot"):
            plans = _hole_order(plans)
        name = f"{spec.name}-{tk}" if multi else spec.name
        tj = ToolJob(name, replace(TOOLS[tk], router_dial=plans[0].op.tool.router_dial,
                                   **({"feed": plans[0].op.tool.feed} if TOOLS[tk].kind in ("drill", "spot") else {})),
                     plans)
        _segments(tj, spec, m, seg_prog)
        idx, cur = 0, plans[0].dial
        tj.dials = [cur]
        for q in plans:
            if q.dial != cur:
                if not m.continuous:  # a mill's post writes the new S word; a router stops for the dial
                    tj.pauses[idx] = f"set the router to DIAL {q.dial} (~{q.rpm:.0f} rpm) for {q.op.name}, let it settle"
                cur = q.dial
                tj.dials.append(cur)
            idx += len(q.op.moves)
        jobs.append(tj)
    if multi:
        if m.continuous:  # a mill: one program, the tool changer and each tool's length offset (G43 H)
            warnings.append(f"{len(by_tool)} tools ({', '.join(by_tool)}): load each in the tool changer with its "
                            "length offset set; the program changes them")
        else:
            warnings.append(f"{len(by_tool)} tools: one job per tool ({', '.join(by_tool)}); re-zero Z after each change")
    errors += _keepout_errors(spec, jobs)
    errors += _travel_errors(spec, profile, jobs)
    s_err, s_warn = STK.check(prep.stack, spec, jobs)
    errors += s_err
    warnings += prep.warnings + s_warn + _faced_first(spec)
    if v_only:
        warnings.append(f"the V-bit clears {sum(a for _, a in v_only):.0f} mm2 of flat floor by itself ({', '.join(i for i, _ in v_only)}), "
                        "which is slow: with a flat end mill in the job too, that clears the floor first and the V-bit only does the edges")
    if jobs:
        with not_reading():   # words only: a measurement landing later does not make the program stale
            warnings += _default_warnings(profile, m.continuous)
    if jobs:
        took = pathtime.feature_seconds(jobs, profile, m.continuous)
        for fid, sec in took.items():
            if (feats.get(fid) or {}).get("chosen"):
                feats[fid]["chosen"]["path_s"] = round(sec, 1)
        rep["predicted_time_s"] = round(sum(took.values()), 1)
    stack_info = {**STK.explain(prep.stack, profile.kind), "lines": prep.lines, "loose": prep.loose}
    return Plan(spec, profile, rep, jobs, not errors, errors, warnings, feats, no_plan, stack_info)


# the params every cutting plan's feeds and size prediction rest on
PLAN_BASIS = ("stiffness_x_n_per_mm", "stiffness_y_n_per_mm", "lost_motion_x_um", "lost_motion_y_um",
              "cut_force_k_n_per_mm2", "deflection_tool_mm_per_n", "chatter_onset_ap_mm", "spindle_dial_rpm")


def _default_warnings(p: Profile, continuous: bool = False) -> list[str]:
    """Say plainly when the plan rests on typical values rather than this machine's measurements.
    A programmable spindle has no dial table to measure (its speed is the S word)."""
    basis = [k for k in PLAN_BASIS if not (continuous and k == "spindle_dial_rpm")]
    unmeasured = [k for k in basis if p.confidence(k) == "default" or p.value(k) in (None, {}, [])]
    if not unmeasured:
        return []
    tests = sorted({learn_test(k) for k in unmeasured})
    return [f"this plan rests on default values, not measurements of this machine ({', '.join(unmeasured)}): "
            f"its step-downs and feeds keep wide margins, so it is slow. Measuring them ({', '.join(tests)}) "
            f"would tighten it."]


def _no_plan(f: Feature, fr: dict, rep: dict) -> dict:
    """Why a feature has no plan, as data the UI can show (never only a sentence)."""
    if fr.get("pin") and fr["pin"].get("refused"):
        return {"feature": f.id, "reason": "pins", "message": f"{f.id}: pins refused: {fr['pin']['refused']}",
                "rejected": fr["rejected"], "next_test": None}
    # one plain sentence (intent.refusal); the solver's raw reasons and counts stay in "rejected"
    ref = fr.get("refusal") or {"text": "no plan holds what was asked", "add": None, "tools": {}}
    hint = fr.get("stickout_hint")
    th = fr.get("tolerance_hint")
    tail = (f" {ref['add']}" if ref.get("add") else
            f" It holds ±{th['tolerance_mm']:g} mm here." if th else f" {hint['text']}." if hint else "")
    return {"feature": f.id, "reason": "infeasible", "message": f"{f.id}: {ref['text']}.{tail}",
            "plain": ref["text"], "add_tool": ref.get("add"), "per_tool": ref.get("tools"),
            "rejected": fr["rejected"], "tried": fr.get("tried"), "next_test": rep.get("next_test") or None}


def _feature_explain(f: Feature, c: dict, fr: dict, m: M.Machine, spec: JobSpec) -> dict:
    p = m.profile
    tool = TOOLS[c["tool"]]
    if tool.kind == "vee":
        return _vee_explain(f, c, fr, m)
    K = M.cut_k(m, spec.material, tool)
    onset, oconf, osrc = M.onset_table(m, spec.material, tool)
    binding = c["bind"]
    rests = list(M.RESTS_ON.get(binding, [])) + ["chatter_onset_ap_mm"]
    clipped = int(c["dial"]) in (p.value("mic_clipped_dials") or [])
    conf = _conf(rests, p, "estimated" if (oconf != "measured" or clipped) else None)
    # the size prediction rests on the force model and the lost motion whatever binds the feed
    pred_rests = ["cut_force_k_n_per_mm2", "stiffness_x_n_per_mm", "stiffness_y_n_per_mm",
                  "deflection_tool_mm_per_n", "lost_motion_x_um", "lost_motion_y_um", "steps_per_mm_x"]
    pconf = max(_conf(pred_rests, p), K.confidence, key=lambda q: CONF_ORDER[q])
    sug = _suggest(rests + [k for k in pred_rests if k not in rests], p, tool.key)
    if oconf != "measured":
        sug.append(f"chatter map for #{tool.key} is {oconf} ({osrc}): run learn:chatter-map:{tool.key}")
    return {"feasible": True, "chosen": fr["chosen"], "binding": binding,
            "margin_to_next_limit": None if not np.isfinite(c["head"]) else round(float(c["head"]), 3),
            "chatter_margin": round(1 - c["risk"], 3),
            "predicted_error_mm": round(float(c["err"]), 4), "tolerance_mm": f.intent.tolerance_mm,
            "error_margin_mm": round(f.intent.tolerance_mm - float(c["err"]), 4),
            "predicted_wall_drift_mm": round(float(c["delta"]), 4),
            "confidence": conf, "rests_on": rests,
            "prediction_confidence": pconf, "prediction_rests_on": pred_rests, "cut_force_k": {"value": K.value, "source": K.source,
                                                                    "confidence": K.confidence},
            "chatter_onset": {"mm": onset[str(int(c["dial"]))], "source": osrc, "confidence": oconf,
                              "mic_clipped": clipped},
            "suggest": sug, "tried": fr["tried"], "feasible_count": fr["feasible"],
            "frontier_size": len(fr["frontier"]), **({"pin": fr["pin"]} if fr.get("pin") else {})}


def _hole_order(plans: list) -> list:
    """Holes in the order of the nearest one next, from the work zero corner: the same order for the
    spot drill and the drill, and no zigzag across the part between holes."""
    left, out, at = list(plans), [], (0.0, 0.0)
    while left:
        q = min(left, key=lambda p: (math.dist(at, p.op.moves[0][:2]), p.op.moves[0][1], p.op.moves[0][0]))
        left.remove(q)
        out.append(q)
        at = q.op.moves[0][:2]
    return out


def _drill_explain(f: Feature, c: dict, fr: dict, m: M.Machine, spec: JobSpec) -> dict:
    """A drilled hole: the drill maker's chart, the cycle and the size band a drill makes."""
    from intent import drilling
    d = drilling.chosen_words(f, c, spec, m)
    chosen = {**(fr["chosen"] or {}), **d}
    return {"feasible": True, "chosen": chosen, "binding": "drill_chart", "margin_to_next_limit": None,
            "chatter_margin": None, "predicted_error_mm": round(float(c["err"]), 4),
            "tolerance_mm": f.intent.tolerance_mm, "error_margin_mm": round(f.intent.tolerance_mm - float(c["err"]), 4),
            "predicted_wall_drift_mm": 0.0, "confidence": "estimated", "rests_on": list(M.RESTS_ON["drill_chart"]),
            "prediction_confidence": "estimated",
            "prediction_rests_on": [f"a drilled hole is 0 to +{drilling.DRILL_OVER_MM:g} mm over the drill"],
            "drilling": d,
            "suggest": [f"{f.id}: drilled with {TOOLS[c['tool']].name}; a test hole in scrap checks the size "
                        f"({d['drilled_mm'][0]:.3f} to {d['drilled_mm'][1]:.3f} mm expected)"],
            "tried": fr["tried"], "feasible_count": fr["feasible"], "frontier_size": len(fr["frontier"]),
            **({"pin": fr["pin"]} if fr.get("pin") else {})}


def _vee_explain(f: Feature, c: dict, fr: dict, m: M.Machine) -> dict:
    tool = TOOLS[c["tool"]]
    rests = list(M.RESTS_ON.get(c["bind"], []))
    return {"feasible": True, "chosen": fr["chosen"], "binding": c["bind"],
            "margin_to_next_limit": None if not np.isfinite(c["head"]) else round(float(c["head"]), 3),
            "chatter_margin": None,
            "predicted_error_mm": round(float(c["err"]), 4), "tolerance_mm": f.intent.tolerance_mm,
            "error_margin_mm": round(f.intent.tolerance_mm - float(c["err"]), 4),
            "predicted_wall_drift_mm": 0.0, "confidence": "default", "rests_on": rests,
            "prediction_confidence": "default", "prediction_rests_on": ["steps_per_mm_x", "lost_motion_x_um"],
            "suggest": [f"#{tool.key} {tool.name}: feeds from the tool library's chart (no measured force or "
                        f"chatter model for V-bits); a {f.kind} on scrap is the test that would check it"],
            "tried": fr["tried"], "feasible_count": fr["feasible"], "frontier_size": len(fr["frontier"]),
            **({"pin": fr["pin"]} if fr.get("pin") else {})}
