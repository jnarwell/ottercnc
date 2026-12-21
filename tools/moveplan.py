"""Planned moves and demos for the twin: pure geometry, no I/O, no machine.

A plan is a list of machine-coordinate points, each reached by ONE generated line of the
job runner's shape (G53 G21 G1 X Y Z F, whole motor steps), plus host-side dwells. Nothing is
clipped: a point outside the allowed region makes the plan ok=False with the reason, and a
refused plan never gets an id. Path policy: if XY changes by more than XY_DIRECT_MM, Z goes
up to the travel height first, XY moves at that height, then Z comes down; else one direct
line. Demos fly in the air at the travel height inside the homed box.

Feeds asked for above the speed limits (`rates`: X, Y, Z mm/min, the session's svc.rates();
None = the model file's) are lowered to them; the job runner's pre-check checks them again.
"""
from __future__ import annotations

import machine_rules
import math
from dataclasses import dataclass

from jobrun import Plan, Step, _corner_s, _snap_pt, default_rates, fmt_line, peak_components

Point = tuple[float, float, float]
Box = dict[str, tuple[float, float]]

FEED_XY_DEFAULT = 1500.0
FEED_Z_DEFAULT = 400.0
XY_DIRECT_MM = 0.5
SAFE_Z_MARGIN_MM = 2.0  # default travel height: this far under the top of the homed box
MAX_POINTS = 5000
MAX_DWELL_S = 10.0
CIRCLE_SEGMENTS = 72  # 100 mm circle: chord error 0.05 mm
VISIT_ABOVE_MM = 5.0
VISIT_DWELL_S = 1.0


class PlanError(ValueError):
    """Bad request (not a refusal of a well-formed plan)."""


@dataclass(frozen=True)
class Leg:
    """One point to reach (feed in mm/min), or a dwell at the previous point."""
    p: Point
    feed: float = 0.0
    dwell_s: float = 0.0


@dataclass(frozen=True)
class Planned:
    kind: str  # "move" | "demo"
    name: str
    start: Point
    legs: tuple[Leg, ...]
    why: tuple[str, ...]
    step_of: tuple[int, ...] = ()  # sequences: the step each leg belongs to (for the page)

    @property
    def ok(self) -> bool:
        return not self.why

    def path(self) -> list[list[float]]:
        """[[x, y, z, f], ...]: the start (f 0) then every point; a dwell repeats its point
        with f = 0 and adds the dwell as a 5th element."""
        out = [[*self.start, 0]]
        for leg in self.legs:
            out.append([*leg.p, 0, leg.dwell_s] if leg.dwell_s else [*leg.p, round(leg.feed)])
        return out

    def bbox(self) -> dict:
        pts = [self.start] + [leg.p for leg in self.legs]
        return {"lo": [min(p[i] for p in pts) for i in range(3)],
                "hi": [max(p[i] for p in pts) for i in range(3)]}

    def to_job_plan(self) -> Plan:
        steps = []
        for leg in self.legs:
            if leg.dwell_s:
                steps.append(Step("dwell", est_s=leg.dwell_s))
            else:
                steps.append(Step("move", leg.p, int(leg.feed), fmt_line(leg.p, int(leg.feed)), 0, 0.0))
        timed, prev = [], self.start
        for s in steps:
            if s.kind == "move":
                s = Step("move", s.target, s.feed, s.line, 0, math.dist(prev, s.target) / s.feed * 60.0)
                prev = s.target
            timed.append(s)
        pts = [self.start] + [s.target for s in timed if s.kind == "move"]
        lo = tuple(min(p[i] for p in pts) for i in range(3))
        hi = tuple(max(p[i] for p in pts) for i in range(3))
        est = sum(s.est_s for s in timed) + _corner_s(timed)
        return Plan(tuple(timed), self.start, lo, hi, est, 0, None, (), peak_components(self.start, timed))

    def est_s(self) -> float:
        return round(self.to_job_plan().est_s, 1) if self.legs else 0.0


# ---------------------------------------------------------------- helpers
def num(v, what: str) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise PlanError(f"{what}: not a number ({v!r})") from None
    if not math.isfinite(f):
        raise PlanError(f"{what}: not finite")
    return f


def seg_feed(a: Point, b: Point, fxy: float, fz: float) -> int:
    """Feed for a -> b: fxy if it moves in XY, else fz; lowered so no axis component exceeds
    its own feed (fxy for X and Y, fz for Z). Whole mm/min, never rounded up."""
    d = [b[i] - a[i] for i in range(3)]
    length = math.sqrt(sum(v * v for v in d))
    f = fxy if abs(d[0]) > 1e-9 or abs(d[1]) > 1e-9 else fz
    for v, lim in zip(d, (fxy, fxy, fz)):
        if abs(v) > 1e-9:
            f = min(f, lim * length / abs(v))
    return max(1, int(math.floor(f + 1e-9)))


def _caps(rates) -> tuple[float, float]:
    """(XY, Z) caps from the speed limits: X and Y share one feed, so the lower of the two."""
    r = tuple(rates) if rates is not None else default_rates()
    return min(r[0], r[1]), r[2]


def feeds(body: dict, rates=None) -> tuple[float, float]:
    fxy = num(body["feed"], "feed") if body.get("feed") is not None else FEED_XY_DEFAULT
    fz = num(body["feed_z"], "feed_z") if body.get("feed_z") is not None else FEED_Z_DEFAULT
    if fxy <= 0 or fz <= 0:
        raise PlanError("feeds must be positive")
    cxy, cz = _caps(rates)
    return min(fxy, cxy), min(fz, cz)


def default_safe_z(box: Box) -> float:
    return box["Z"][1] - SAFE_Z_MARGIN_MM


def outside(p: Point, box: Box) -> str | None:
    for i, a in enumerate("XYZ"):
        lo, hi = box[a]
        if not lo - 1e-6 <= p[i] <= hi + 1e-6:
            closed = getattr(box, "closed", {}).get(a)  # machine_rules.HomedBox: the zone that shut it
            extra = f" ({closed} is closed)" if closed and (p[i] < lo or p[i] > hi) else ""
            return f"{a} {p[i]:.3f} outside {lo:.1f}..{hi:.1f}{extra}"
    return None


class Builder:
    """Accumulates legs from a start, snapping to whole steps and skipping no-op moves."""

    def __init__(self, start: Point, fxy: float, fz: float) -> None:
        self.start = _snap_pt(start)
        self.cur = self.start
        self.fxy, self.fz = fxy, fz
        self.legs: list[Leg] = []
        self.step = 0  # sequences: which step the next legs belong to
        self.marks: list[int] = []

    def to(self, p: Point, fxy: float | None = None, fz: float | None = None) -> None:
        p = _snap_pt(p)
        if p == self.cur:
            return
        self.legs.append(Leg(p, seg_feed(self.cur, p, fxy or self.fxy, fz or self.fz)))
        self.marks.append(self.step)
        self.cur = p

    def dwell(self, s: float) -> None:
        if s > 0:
            self.legs.append(Leg(self.cur, 0.0, s))
            self.marks.append(self.step)

    def done(self, kind: str, name: str, box: Box | None, extra_why: list[str] = (),
             marks: bool = False) -> Planned:
        why = list(extra_why)
        if box is None:
            why.append("not homed: planned moves need the machine homed")
        else:
            if (w := outside(self.start, box)) is not None:
                why.append(f"start is outside the allowed region: {w}")
            for leg in self.legs:
                if (w := outside(leg.p, box)) is not None:
                    why.append(f"point {leg.p[0]:.3f}, {leg.p[1]:.3f}, {leg.p[2]:.3f}: {w}")
                    break
            prev = self.start
            for leg in self.legs:  # mid-bed keep-out zones (machine_rules.HomedBox.zones)
                if (z := machine_rules.segment_hits(prev, leg.p, getattr(box, "zones", ()))) is not None:
                    why.append(f"move to {leg.p[0]:.3f}, {leg.p[1]:.3f}, {leg.p[2]:.3f} crosses the keep-out "
                               f"zone {z.name!r}{' (' + z.why + ')' if z.why else ''}")
                    break
                prev = leg.p
        if len(self.legs) > MAX_POINTS:
            why.append(f"{len(self.legs)} points, more than {MAX_POINTS}")
        return Planned(kind, name, self.start, tuple(self.legs), tuple(why),
                       tuple(self.marks) if marks else ())


# ---------------------------------------------------------------- moves
def resolve_target(body: dict, start: Point, work_zero: dict) -> Point:
    tgt = body.get("target")
    if not isinstance(tgt, dict) or not tgt:
        raise PlanError("target: an object with x, y and/or z")
    if set(tgt) - set("xyzXYZ"):
        raise PlanError(f"target: unknown keys {sorted(set(tgt) - set('xyzXYZ'))}")
    frame = body.get("frame", "machine")
    if frame not in ("machine", "work"):
        raise PlanError("frame: 'machine' or 'work'")
    out = list(start)
    for i, a in enumerate("XYZ"):
        v = tgt.get(a.lower(), tgt.get(a))
        if v is None:
            continue
        v = num(v, f"target.{a.lower()}")
        if frame == "work":
            if work_zero.get(a) is None:
                raise PlanError(f"work zero for {a} not set")
            v += work_zero[a]
        out[i] = v
    return tuple(out)


def travel_z(body: dict, box: Box | None, start: Point, target: Point) -> tuple[float, list[str]]:
    why = []
    if body.get("safe_z") is not None:
        z = num(body["safe_z"], "safe_z")
        if box is not None and not box["Z"][0] <= z <= box["Z"][1]:
            why.append(f"safe_z {z:.3f} outside the box Z {box['Z'][0]:.1f}..{box['Z'][1]:.1f}")
    else:
        z = default_safe_z(box) if box is not None else start[2]
    return max(z, start[2], target[2]), why


def plan_move(body: dict, start: Point, box: Box | None, work_zero: dict, rates=None) -> Planned:
    fxy, fz = feeds(body, rates)
    target = _snap_pt(resolve_target(body, start, work_zero))
    zt, why = travel_z(body, box, start, target)
    b = Builder(start, fxy, fz)
    s = b.start
    final_from = s
    if math.hypot(target[0] - s[0], target[1] - s[1]) > XY_DIRECT_MM:
        b.to((s[0], s[1], zt))
        b.to((target[0], target[1], zt))
        final_from = b.cur
    appr = body.get("approach")
    if appr is None:
        b.to(target)
        return b.done("move", "move", box, why)
    refused = approach(b, final_from, target, appr, fz, rates=rates)
    return b.done("move", "move", box, why + ([refused] if refused else []))


def approach(b: Builder, final_from: Point, target: Point, appr, fz: float,
             fxy: float | None = None, fz_fast: float | None = None, rates=None) -> str | None:
    """Stop `dist` short of `target` on the leg from `final_from`, then step in. Returns the
    reason when the approach cannot be planned (a refusal), else None."""
    if not isinstance(appr, dict):
        raise PlanError("approach: an object {dist, step, feed, dwell_s?}")
    dist = num(appr.get("dist"), "approach.dist")
    step = num(appr.get("step"), "approach.step")
    af = num(appr.get("feed", min(fz, 100.0)), "approach.feed")
    dwell = num(appr.get("dwell_s", 0.0), "approach.dwell_s")
    if not (dist > 0 and 0 < step <= dist and af > 0 and 0 <= dwell <= MAX_DWELL_S):
        raise PlanError("approach: need dist > 0, 0 < step <= dist, feed > 0, 0 <= dwell_s <= 10")
    n = math.ceil(dist / step - 1e-9)
    if n > MAX_POINTS:
        raise PlanError(f"approach: {n} steps, more than {MAX_POINTS}")
    leg = [target[i] - final_from[i] for i in range(3)]
    L = math.sqrt(sum(v * v for v in leg))
    if L < dist - 1e-9:
        return f"approach dist {dist:g} mm is longer than the final leg ({L:.3f} mm)"
    u = [v / L for v in leg]
    b.to(tuple(target[i] - u[i] * dist for i in range(3)), fxy, fz_fast)
    cxy, cz = _caps(rates)
    afxy, afz = min(af, cxy), min(af, cz)
    for k in range(1, n + 1):
        r = max(0.0, dist - k * step)
        b.to(tuple(target[i] - u[i] * r for i in range(3)), afxy, afz)
        b.dwell(dwell)
    return None


# ---------------------------------------------------------------- sequences
# The twin's Sequence regime: an ordered list of steps, each resolved from where the previous
# one ended. Absolute steps name machine (or work) coordinates; "by"/"back" are offsets. Every
# point goes through the same Builder (whole steps, feed caps) and Builder.done (not homed,
# outside the homed box or across a keep-out zone) as a single move; a refused sequence gets no id.
STEP_KEYS = {
    "to": {"kind", "x", "y", "z", "feed", "approach"},
    "xy": {"kind", "x", "y", "feed", "approach"},
    "lift": {"kind", "z", "feed"},
    "down": {"kind", "z", "feed", "approach"},
    "by": {"kind", "dx", "dy", "dz", "feed"},
    "back": {"kind", "dx", "dy", "dz", "feed"},
    "wait": {"kind", "s"},
}
STEP_AXES = {"to": "xyz", "xy": "xy", "lift": "z", "down": "z"}
NAME_MAX = 60


def _step_target(i: int, st: dict, cur: Point, frame: str, work_zero: dict) -> Point:
    kind = st["kind"]
    if kind in ("by", "back"):
        d = [num(st.get(k, 0.0), f"step {i + 1}: {k}") for k in ("dx", "dy", "dz")]
        if max(abs(v) for v in d) > 1000:
            raise PlanError(f"step {i + 1}: offset over 1000 mm")
        return tuple(cur[k] + d[k] for k in range(3))
    out = list(cur)
    given = 0
    for a in STEP_AXES[kind]:
        v = st.get(a)
        if v is None:
            if kind != "to":
                raise PlanError(f"step {i + 1}: {kind} needs {a}")
            continue
        v = num(v, f"step {i + 1}: {a}")
        if frame == "work":
            if work_zero.get(a.upper()) is None:
                raise PlanError(f"work zero for {a.upper()} not set")
            v += work_zero[a.upper()]
        out["xyz".index(a)] = v
        given += 1
    if not given:
        raise PlanError(f"step {i + 1}: give x, y and/or z")
    return tuple(out)


def plan_sequence(body: dict, start: Point, box: Box | None, work_zero: dict, rates=None) -> Planned:
    if "target" in body:
        raise PlanError("give target or steps, not both")
    steps = body.get("steps")
    if not isinstance(steps, list) or not steps:
        raise PlanError("steps: a non-empty list")
    if len(steps) > MAX_POINTS:
        raise PlanError(f"{len(steps)} steps, more than {MAX_POINTS}")
    fxy, fz = feeds(body, rates)
    cxy, cz = _caps(rates)
    frame = body.get("frame", "machine")
    if frame not in ("machine", "work"):
        raise PlanError("frame: 'machine' or 'work'")
    name = body.get("name")
    name = str(name).strip()[:NAME_MAX] if isinstance(name, str) and name.strip() else "sequence"
    b = Builder(start, fxy, fz)
    why: list[str] = []
    for i, st in enumerate(steps):
        if not isinstance(st, dict) or st.get("kind") not in STEP_KEYS:
            raise PlanError(f"step {i + 1}: kind must be one of {', '.join(STEP_KEYS)}")
        kind = st["kind"]
        if set(st) - STEP_KEYS[kind]:
            raise PlanError(f"step {i + 1}: unknown keys {sorted(set(st) - STEP_KEYS[kind])}")
        b.step = i
        if kind == "wait":
            s = num(st.get("s"), f"step {i + 1}: s")
            if not 0 < s <= MAX_DWELL_S:
                raise PlanError(f"step {i + 1}: wait 0..{MAX_DWELL_S:g} s")
            b.dwell(s)
            continue
        if st.get("feed") is not None:
            f = num(st["feed"], f"step {i + 1}: feed")
            if f <= 0:
                raise PlanError(f"step {i + 1}: feed must be positive")
            sxy, sz = min(f, cxy), min(f, cz)
        else:
            sxy, sz = fxy, fz
        cur = b.cur
        target = _snap_pt(_step_target(i, st, cur, frame, work_zero))
        if kind == "lift" and target[2] < cur[2] - 1e-9:
            why.append(f"step {i + 1}: Retract must raise Z ({target[2]:.3f} is below {cur[2]:.3f})")
        if kind == "down" and target[2] > cur[2] + 1e-9:
            why.append(f"step {i + 1}: Approach must lower Z ({target[2]:.3f} is above {cur[2]:.3f})")
        if st.get("approach") is not None:
            refused = approach(b, cur, target, st["approach"], sz, sxy, sz, rates=rates)
            if refused:
                why.append(f"step {i + 1}: {refused}")
        else:
            b.to(target, sxy, sz)
    if not any(not leg.dwell_s for leg in b.legs):
        why.append("no motion: every step ends where the sequence starts")
    return b.done("move", name, box, why, marks=True)


# ---------------------------------------------------------------- demos
TRACE_ABOVE_MM = 5.0
TRACE_FEED = 600.0

DEMOS = [
    {"id": "square", "name": "Square", "desc": "100 mm square at travel height, F2000, centred here",
     "params": {"size": 100, "feed": 2000, "cx": "current X", "cy": "current Y", "z": "safe Z"}},
    {"id": "circle", "name": "Circle", "desc": "100 mm circle as 72 straight G53 G1 segments, F2000",
     "params": {"dia": 100, "feed": 2000, "segments": CIRCLE_SEGMENTS, "cx": "current X",
                "cy": "current Y", "z": "safe Z"}},
    {"id": "diamond-in-square", "name": "Diamond in square",
     "desc": "100 mm square, then the diamond through its side midpoints, F2000",
     "params": {"size": 100, "feed": 2000, "cx": "current X", "cy": "current Y", "z": "safe Z"}},
    {"id": "visit-positions", "name": "Visit saved positions",
     "desc": "tour the saved positions at travel height, stopping 5 mm above each for 1 s",
     "params": {"above": VISIT_ABOVE_MM, "dwell_s": VISIT_DWELL_S, "feed": FEED_XY_DEFAULT}},
    {"id": "trace-box", "name": "Trace usable area",
     "desc": "the rectangle between the saved positions 'area corner 1' and 'area corner 2' (tool "
     "centre), at a set height over the work top (default 5 mm), F600, 1 s at each corner",
     "params": {"above": TRACE_ABOVE_MM, "feed": TRACE_FEED, "dwell_s": 1.0}},
    {"id": "trace-job", "name": "Trace job outline",
     "desc": "the loaded job's cutting outline plus the tool radius, at a set height over the work "
     "top (default 5 mm), F600, 1 s at each corner: watch for clamps",
     "params": {"above": TRACE_ABOVE_MM, "feed": TRACE_FEED, "dwell_s": 1.0, "margin": 1.0}},
    {"id": "z-steps", "name": "Z steps", "desc": "from travel height: Z down 10 mm in 1 mm steps "
     "with 0.5 s dwells, then back up", "params": {"depth": 10, "step": 1, "dwell_s": 0.5}},
]


def job_outline(segs, tool_dia: float | None, work_zero: dict, margin: float) -> tuple[list, float]:
    """Machine-XY rectangle around every point of a job at or below the work top (Z <= 0),
    grown by the tool radius and a margin; and the work-zero Z. Raises if nothing cuts."""
    from cam.gcode import work_only
    cut = [s for s in work_only(segs) if s.z <= 1e-6]  # G53 moves are machine positions, not cuts
    if not cut:
        raise PlanError("the loaded job never goes below the work top")
    if any(work_zero.get(a) is None for a in "XYZ"):
        raise PlanError("trace-job needs work zero X, Y and Z set")
    r = (tool_dia or 6.35) / 2 + margin
    x0 = min(s.x for s in cut) - r + work_zero["X"]
    x1 = max(s.x for s in cut) + r + work_zero["X"]
    y0 = min(s.y for s in cut) - r + work_zero["Y"]
    y1 = max(s.y for s in cut) + r + work_zero["Y"]
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)], work_zero["Z"]


AREA_CORNERS = ("area corner 1", "area corner 2")


def area_outline(positions: list[dict], work_top) -> tuple[list, float]:
    """Rectangle (machine XY) between the saved positions AREA_CORNERS, at the work-zero Z
    (work_top, passed in as (None, z)). The corners are tool-centre positions: no offset."""
    by = {p.get("name"): p for p in positions}
    if any(n not in by for n in AREA_CORNERS):
        raise PlanError("save the two corners first as 'area corner 1' and 'area corner 2'")
    if work_top is None or work_top[1] is None:
        raise PlanError("trace-box needs work zero Z set")
    (ax, ay, _), (bx, by_, _) = by[AREA_CORNERS[0]]["mpos"], by[AREA_CORNERS[1]]["mpos"]
    x0, x1, y0, y1 = min(ax, bx), max(ax, bx), min(ay, by_), max(ay, by_)
    if x1 - x0 < 1 or y1 - y0 < 1:
        raise PlanError("the two area corners are less than 1 mm apart")
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)], work_top[1]


def _param(params: dict, key: str, default: float, lo: float, hi: float) -> float:
    v = num(params.get(key, default), key)
    if not lo <= v <= hi:
        raise PlanError(f"{key} {v:g} outside {lo:g}..{hi:g}")
    return v


def _outline(b: Builder, pts: list[tuple[float, float]], z: float) -> None:
    for x, y in pts:
        b.to((x, y, z))


def plan_demo(demo_id: str, params: dict, start: Point, box: Box | None,
              positions: list[dict], outline: tuple | None = None, rates=None) -> Planned:
    if not isinstance(params, dict):
        raise PlanError("params: an object")
    if demo_id not in {d["id"] for d in DEMOS}:
        raise PlanError(f"unknown demo {demo_id!r}")
    if demo_id == "trace-box":
        outline = area_outline(positions, outline)
    cxy, cz = _caps(rates)
    dflt = {"visit-positions": FEED_XY_DEFAULT, "trace-job": TRACE_FEED, "trace-box": TRACE_FEED}.get(demo_id, 2000.0)
    feed = _param(params, "feed", dflt, 10, cxy)
    b = Builder(start, feed, min(FEED_Z_DEFAULT, cz))
    s = b.start
    why: list[str] = []
    if params.get("z") is not None:
        z = num(params["z"], "z")
        if box is not None and not box["Z"][0] <= z <= box["Z"][1]:
            why.append(f"z {z:.3f} outside the box Z {box['Z'][0]:.1f}..{box['Z'][1]:.1f}")
    else:
        z = max(default_safe_z(box), s[2]) if box is not None else s[2]
    cx = num(params.get("cx", s[0]), "cx")
    cy = num(params.get("cy", s[1]), "cy")
    b.to((s[0], s[1], z))  # up first, wherever we are
    if demo_id in ("square", "diamond-in-square"):
        h = _param(params, "size", 100.0, 1, 400) / 2
        sq = [(cx - h, cy - h), (cx + h, cy - h), (cx + h, cy + h), (cx - h, cy + h), (cx - h, cy - h)]
        _outline(b, sq, z)
        if demo_id == "diamond-in-square":
            dm = [(cx, cy - h), (cx + h, cy), (cx, cy + h), (cx - h, cy), (cx, cy - h)]
            _outline(b, dm, z)
        b.to((cx, cy, z))
    elif demo_id == "circle":
        r = _param(params, "dia", 100.0, 2, 400) / 2
        n = int(_param(params, "segments", CIRCLE_SEGMENTS, 8, 720))
        _outline(b, [(cx + r * math.cos(2 * math.pi * k / n), cy + r * math.sin(2 * math.pi * k / n))
                     for k in range(n + 1)], z)
        b.to((cx, cy, z))
    elif demo_id in ("trace-job", "trace-box"):
        if outline is None:
            raise PlanError("load a job first: trace-job follows the loaded job's outline")
        pts, z_top = outline
        above = _param(params, "above", TRACE_ABOVE_MM, 0.5, 50)
        dwell = _param(params, "dwell_s", 1.0, 0, MAX_DWELL_S)
        zt = z_top + above
        if zt > z:
            why.append(f"trace height {zt:.2f} is above travel height {z:.2f}")
        b.to((pts[0][0], pts[0][1], z))      # over the first corner at travel height
        b.to((pts[0][0], pts[0][1], zt))     # down to the trace height
        for x, y in pts[1:]:
            b.to((x, y, zt))
            b.dwell(dwell)
        b.to((pts[0][0], pts[0][1], z))      # back up
    elif demo_id == "z-steps":
        depth = _param(params, "depth", 10.0, 0.1, 50)
        step = _param(params, "step", 1.0, 0.05, depth)
        dwell = _param(params, "dwell_s", 0.5, 0, MAX_DWELL_S)
        b.to((cx, cy, z))
        n = math.ceil(depth / step - 1e-9)
        for k in range(1, n + 1):
            b.to((cx, cy, z - min(depth, k * step)))
            b.dwell(dwell)
        b.to((cx, cy, z))
    else:  # visit-positions
        above = _param(params, "above", VISIT_ABOVE_MM, 0, 50)
        dwell = _param(params, "dwell_s", VISIT_DWELL_S, 0, MAX_DWELL_S)
        if not positions:
            why.append("no saved positions")
        for pos in positions:
            px, py, pz = pos["mpos"]
            hover = min(pz + above, z)
            b.to((px, py, z))
            b.to((px, py, hover))
            b.dwell(dwell)
            b.to((px, py, z))
    name = next(d["name"] for d in DEMOS if d["id"] == demo_id)
    return b.done("demo", name, box, why)
