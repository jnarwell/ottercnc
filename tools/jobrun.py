"""Job runner: stream a CAM job (.nc) to the Shapeoko through our own sender.

Work zero is held by MachineService (set by the operator: "work zero here" = current MPos),
never written to Grbl. Every segment from cam.gcode.parse() is translated to machine
coordinates, snapped to whole motor steps, and sent as ONE line shape only:

    G53 G21 G94 G1 X<mm> Y<mm> Z<mm> F<int mm/min>

(G53 = this block in machine coordinates, non-modal; G21 = mm; G94 = F is mm/min, so a G93
inverse-time mode left by another program cannot turn F into 1/min. Never G0, G2/G3, G10, G92.)
The whole translated program is checked before anything is sent (speed limits: every axis
component of every line under that axis's limit, speeds.py; every target
inside the allowed region, each line exactly the generated one). Streaming is
send-response; the watchdog's allowed region slides along the last WINDOW_LINES targets.
Real cuts need homing, a DFM OK and the operator's confirmation; air cuts (Z raised) may
run un-homed inside the 150 mm-from-connect cap. M0/M1 pause until the operator continues.

Lost-motion compensation (lostmotion.py, off unless the run asks for it): translate() then
sends MOTOR targets (commanded tool point + 0 or -b per axis, with a take-up move inserted at
each reversal). Every check below (feed caps, region, the pre-check, the watchdog window) runs
on those motor targets, i.e. on exactly what is sent; MPos reads the motor, not the tool.
"""
from __future__ import annotations

import json
import math
import re
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable

import lostmotion
import resume as resume_mod
from prior_art import heightmap as heightmap_mod
import machine_rules
import speeds
from cam import gcode
from governor import FLOOR_PCT as GOV_FLOOR_PCT
from policy import QUERIES, Refused
from safety import SafetyAbort
from service import JOG_LIMITS, MachineService, snap

# Feed caps are the session's speed limits (svc.rates(): the controller's $110-$112, or a lower
# session limit), per axis component. The lead-in and retract we add move Z at this fraction of
# Z's limit, so a feed override up to 200 % keeps them inside it.
LEAD_Z_FRACTION = 0.5
# Lines Grbl may still be executing: the newest (sent, waiting for its ok) + 15 planner blocks
# + up to 5 blocks already moved out of the planner into the stepper segment buffer
# (stepper.h SEGMENT_BUFFER_SIZE 6; a tiny block can be a single 10 ms segment) = 21; +3 spare.
# 20 tripped a straight run of 0.05 mm engraving moves on the sim (test_jobrun_verify).
WINDOW_LINES = 24
RESUME_WAIT_S = 2.0  # cycle start waits out Hold:1; a hold from 10000 mm/min at 500 mm/s^2 takes 0.33 s
AIR_DEFAULT_MM = 10.0
AIR_RANGE_MM = (1.0, 50.0)
LINT_BLOCKS = ("rapid-in-stock", "rapid-plunge", "too-deep")  # prior_art.joblint findings that refuse a real cut
LINT_THROUGH_MM = 1.0  # a through-cut may go this far past the stock's bottom (into the spoilboard)
AIR_CLEAR_MM = 2.0  # air cut: the smallest gap over work Z 0 (the stock top) that may be asked for
SEND_TIMEOUT_S = 15.0  # ok overdue only after this long with the machine NOT running or held
MAX_JOB_BYTES = 20_000_000
JOB_LINE = re.compile(r"^G53 G21 G94 G1 X(-?\d+\.\d{3}) Y(-?\d+\.\d{3}) Z(-?\d+\.\d{3}) F(\d+)$")
# The line shape before 2026-12-20 (no G94): only for reading old session logs, never sent.
JOB_LINE_V1 = re.compile(r"^G53 G21 G1 X(-?\d+\.\d{3}) Y(-?\d+\.\d{3}) Z(-?\d+\.\d{3}) F(\d+)$")
PAUSE = re.compile(r"\bM0*([01])(?!\d)")
MAX_FEED_OVR = 200  # %: Grbl's own ceiling; refused lower if the job's peak would pass an axis limit
FEED_OPS = {"100": "feed_100", "+10": "feed_plus10", "-10": "feed_minus10",
            "+1": "feed_plus1", "-1": "feed_minus1"}
OV = re.compile(r"\|Ov:(\d+),")
# Resume after a clean stop without homing again (stoprec.py, Jamie 2026-12-23): refused, with
# "home first", when the re-entry point sits this close to the homed box (half an inch: Jamie's own
# bound on the error), or when the air path runs this close over the stock.
RESUME_EDGE_MM = 12.7
RESUME_STOCK_MM = 5.0

Point = tuple[float, float, float]


class JobRefused(SafetyAbort):
    pass


# ---------------------------------------------------------------- translation
@dataclass(frozen=True)
class Region:
    lo: Point
    hi: Point
    why: str
    keep_out: tuple = ()  # machine_rules.Zone boxes inside the region a move may not cross

    def contains(self, p: Point) -> bool:
        return all(self.lo[i] - 1e-6 <= p[i] <= self.hi[i] + 1e-6 for i in range(3))


@dataclass(frozen=True)
class Step:
    kind: str  # "move" | "pause" | "dwell" (host-side wait at the last target, est_s long)
    target: Point | None = None
    feed: int = 0
    line: str = ""
    src: int = 0  # source line in job.nc (0 = lead-in / retract we added)
    est_s: float = 0.0
    cmd: Point | None = None  # where the TOOL should be after this step (= target without comp)


@dataclass(frozen=True)
class Plan:
    steps: tuple[Step, ...]
    start: Point | None
    lo: Point
    hi: Point
    est_s: float
    clamped: int
    air_mm: float | None
    comp: tuple = ()  # ((axis, mm), ...) lost-motion compensation applied; () = none
    peak: tuple = (0.0, 0.0, 0.0)  # highest per-axis component feed (mm/min) over the moves

    @property
    def lines(self) -> list[str]:
        return [s.line for s in self.steps if s.kind == "move"]


def fmt_line(p: Point, feed: int) -> str:
    x, y, z = (v + 0.0 for v in p)  # no "-0.000"
    return f"G53 G21 G94 G1 X{x:.3f} Y{y:.3f} Z{z:.3f} F{feed:d}"


def capped_feed(a: Point, b: Point, f: float, rates: speeds.Rates) -> int:
    """Feed for a -> b with every axis component under its limit (only ever lowered)."""
    d = [b[i] - a[i] for i in range(3)]
    length = math.sqrt(sum(v * v for v in d))
    cap = f
    for v, lim in zip(d, rates):
        if abs(v) > 1e-9:
            cap = min(cap, lim * length / abs(v))
    return max(1, int(math.floor(cap + 1e-9)))


def feed_ok(a: Point, b: Point, f: float, rates: speeds.Rates) -> str | None:
    d = [b[i] - a[i] for i in range(3)]
    length = math.sqrt(sum(v * v for v in d))
    if length == 0:
        return None
    for ax, v, lim in zip("XYZ", d, rates):
        if f * abs(v) / length > lim + 1e-6:
            return f"{ax} rate {f * abs(v) / length:.0f} mm/min over limit {lim:.0f}"
    return None


def _comp_why(exc: Exception) -> str:
    """A compensation file problem in words (no OS error numbers or absolute paths)."""
    cause = exc.__cause__
    if isinstance(cause, FileNotFoundError):
        return "this machine has no lost-motion calibration yet"
    if isinstance(cause, OSError):
        return "the lost-motion calibration file cannot be read"
    if isinstance(cause, ValueError):
        return "the lost-motion calibration file is not valid JSON"
    return re.sub(r"(/[^\s:]+)+", lambda m: Path(m.group(0)).name, str(exc))


def components(a: Point, b: Point, f: float) -> tuple[float, float, float]:
    """Each axis's share of the feed f on a -> b (mm/min)."""
    d = [b[i] - a[i] for i in range(3)]
    length = math.sqrt(sum(v * v for v in d))
    return (0.0, 0.0, 0.0) if length == 0 else tuple(f * abs(v) / length for v in d)


def peak_components(start: Point | None, steps) -> tuple[float, float, float]:
    """The highest per-axis component feed over a plan's moves (what a feed override scales)."""
    peak, prev = [0.0, 0.0, 0.0], start
    for s in steps:
        if s.kind != "move":
            continue
        if prev is not None:
            peak = [max(p, c) for p, c in zip(peak, components(prev, s.target, s.feed))]
        prev = s.target
    return tuple(peak)


def strip_comments(text: str) -> str:
    """Comments removed, nested parentheses included, one output line per input line (so
    line numbers still point into job.nc). cam.jobs writes headers like
    "(router dial 1 (~10k rpm))" that cam.gcode.parse cannot read. An unclosed "(" is
    left in place for parse to refuse."""
    out = []
    for raw in text.splitlines():
        keep, depth, start = [], 0, 0
        for i, c in enumerate(raw):
            if c == ";" and depth == 0:
                raw = raw[:i]
                break
            if c == "(":
                if depth == 0:
                    keep.append(raw[start:i])
                depth += 1
            elif c == ")" and depth > 0:
                depth -= 1
                if depth == 0:
                    start = i + 1
        out.append(raw if depth else "".join(keep) + raw[start:])
    return "\n".join(out) + "\n"


def pause_lines(text: str) -> list[int]:
    """Source line numbers carrying M0/M1 (cam.gcode.parse accepts and drops them)."""
    return [n for n, line in enumerate(strip_comments(text).upper().splitlines(), 1) if PAUSE.search(line)]


def pause_notes(text: str) -> dict[int, str]:
    """For each M0/M1 line: the operator note from a comment on that line or the line just
    before it (CAM writes "(set the router to dial 4, then Continue)" there). Display only."""
    raw = text.splitlines()
    out = {}
    for n in pause_lines(text):
        for k in (n - 1, n - 2):
            if 0 <= k < len(raw):
                m = re.findall(r"\(([^()]*)\)", raw[k])
                if m:
                    out[n] = m[-1].strip()[:200]
                    break
    return out


def _snap_pt(p: Point) -> Point:
    return (snap("X", p[0]), snap("Y", p[1]), snap("Z", p[2]))


def _move(a: Point, b: Point, f: float, src: int, rates: speeds.Rates,
          cmd: Point | None = None) -> tuple[Step, bool]:
    feed = capped_feed(a, b, f, rates)
    length = math.dist(a, b)
    return (Step("move", b, feed, fmt_line(b, feed), src, length / feed * 60.0, b if cmd is None else cmd),
            feed < math.floor(f))


def air_lift(segs, air_mm: float) -> float:
    """How far an air cut lifts the whole path: the gap asked for plus the job's deepest point."""
    work = gcode.work_only(segs)
    return air_mm + max(0.0, -min(s.z for s in work)) if work else air_mm


def _machine_points(segs, zero: dict, dz: float, start: Point | None) -> list[tuple[float, float, float]]:
    """Each segment's target in machine coordinates. G53 segments are machine already (and are
    never lifted for an air cut: they sit at safe Z); an axis left unknown (NaN) keeps the
    previous point's machine coordinate (forward from `start`, else back from the next known)."""
    raw = []
    for s in segs:
        if s.machine:
            raw.append([s.x, s.y, s.z])
        else:
            raw.append([s.x + zero["X"], s.y + zero["Y"], s.z + zero["Z"] + dz])
    prev = list(start) if start is not None else [math.nan] * 3
    for p in raw:
        for i in range(3):
            if math.isnan(p[i]):
                p[i] = prev[i]
        prev = p
    nxt = [math.nan] * 3
    for p in reversed(raw):
        for i in range(3):
            if math.isnan(p[i]):
                p[i] = nxt[i]
        nxt = p
    if any(math.isnan(v) for p in raw for v in p):
        raise JobRefused("the program never says where one axis is (G53 moves only)")
    return [tuple(p) for p in raw]


def default_rates() -> speeds.Rates:
    """The model file's max rates: for checks and drawings made without a machine (tests, the
    page's path preview, offline reports). A run always uses the session's own (svc.rates())."""
    m = speeds.from_model()
    if m is None:
        raise JobRefused("machine speed limits unknown (no model file)")
    return m.rate


def translate(segs: list[gcode.Seg], zero: dict, start: Point | None, air_mm: float | None = None,
              pauses: list[int] = (), comp: dict[str, float] | None = None,
              rates: speeds.Rates | None = None, comp_maps: dict | None = None) -> Plan:
    """Work-coordinate segments -> machine-coordinate steps. With `start` (current MPos):
    a lead-in first (Z up to the clear height, then XY, then the program's first point), so
    the tool never drags across the plate. A retract to the program's top Z at the end.
    With `comp` ({"X": mm, ...}, whole steps): lost-motion compensation (lostmotion.py); the
    lead-in then approaches the first point in + on each compensated axis.
    rates: the speed limits (X, Y, Z mm/min) every line is capped to; None = the model file's."""
    rates = tuple(rates) if rates is not None else default_rates()
    z_lead = rates[2] * LEAD_Z_FRACTION
    if any(zero.get(a) is None for a in "XYZ"):
        raise JobRefused("work zero not set (set XY and Z here first)")
    dz = 0.0
    if air_mm is not None and segs:
        # air_mm = the smallest gap the air cut ever has over the stock top (work Z 0): the path
        # is lifted by air_mm plus the job's deepest point (Jamie, 2026-12-19)
        if air_mm < AIR_CLEAR_MM - 1e-9:
            raise JobRefused(f"air cut gap {air_mm:g} mm over the stock top is too small; use at least "
                             f"{AIR_CLEAR_MM:g} mm")
        dz = air_lift(segs, air_mm)
    if not segs:
        raise JobRefused("the job has no moves")
    pts = [(_snap_pt(p), s.f, s.line) for p, s in zip(_machine_points(segs, zero, dz, start), segs)]
    if not pts:
        raise JobRefused("the job has no moves")
    top = max(p[2] for p, _, _ in pts)
    steps: list[Step] = []
    clamped = 0
    pause_q = sorted(pauses)
    lm = lostmotion.Compensator(comp or {}, comp_maps if comp is not None else None)
    motor = start  # where the motor is (= cur, the commanded point, without compensation)

    def add(a: Point, b: Point, f: float, src: int) -> Point:
        nonlocal clamped, motor
        if a is not None and a == b:
            return b
        if a is None:  # no start: the plan begins at its first point (page check only)
            motor = lm.motor(b)
            st, c = _move(motor, motor, f, src, rates, b)
        else:
            tu, mb = lm.move(a, b)
            if tu is not None and tu != motor:  # reversal: motor takes up the play, tool stays at a
                st, c = _move(motor, tu, f, src, rates, a)
                steps.append(st)
                clamped += c
                motor = tu
            st, c = _move(motor, mb, f, src, rates, b)
            motor = mb
        steps.append(st)
        clamped += c
        return b

    cur = start
    first, f0, src0 = pts[0]
    while pause_q and pause_q[0] < src0:  # a pause before any motion comes before the lead-in
        steps.append(Step("pause", src=pause_q.pop(0)))
    if start is not None:
        z_clear = max(start[2], first[2])
        cur = add(cur, (start[0], start[1], z_clear), z_lead, 0)
        if lm.b:  # approach the first point in + on each compensated axis: known side of the band
            pre = _snap_pt(tuple(first[i] - (lostmotion.PRELOAD_MM if a in lm.b else 0.0)
                                 for i, a in enumerate("XY")) + (z_clear,))
            cur = add(cur, pre, f0, 0)
        cur = add(cur, (first[0], first[1], z_clear), f0, 0)
    for p, f, src in pts:
        while pause_q and pause_q[0] < src:
            steps.append(Step("pause", src=pause_q.pop(0)))
        cur = add(cur, p, f, src)
    for n in pause_q:
        steps.append(Step("pause", src=n))
    if cur[2] < top:
        add(cur, (cur[0], cur[1], top), z_lead, 0)
    prog = [p for p, _, _ in pts]
    if lm.b:  # the box the motor really visits (program part), not only the commanded one
        prog += [s.target for s in steps if s.kind == "move" and s.src != 0]
    lo = tuple(min(p[i] for p in prog) for i in range(3))
    hi = tuple(max(p[i] for p in prog) for i in range(3))
    est = sum(s.est_s for s in steps) + _corner_s(steps)
    return Plan(tuple(steps), start, lo, hi, est, clamped, air_mm, tuple(sorted(lm.b.items())),
                peak_components(start, steps))


def planner_est_s(plan: Plan, rates: speeds.Rates | None = None) -> float:
    """The plan's time through Grbl's look-ahead planner (controllers.planner, the one SimGrbl and
    FirmwareSim run; senders P14 / linuxcnc P-M1): junction deviation, 15-block window, the
    machine model's accelerations, the session's max rates. Pauses and dwells add their est_s.
    Shown beside est_s (the stop-at-corners estimate the runner has always used)."""
    from controllers import planner
    from machine_model import shapeoko4xl
    from simgrbl import PLANNER_BLOCKS
    m = shapeoko4xl()
    axes = tuple(planner.AxisLimits(m.axis(a).steps_per_mm,
                                    (rates[i] if rates else m.axis(a).max_rate_mm_min), m.axis(a).accel_mm_s2)
                 for i, a in enumerate("XYZ"))
    moves = [planner.Move(s.target, float(s.feed)) for s in plan.steps if s.kind == "move" and s.target]
    if not moves:
        return sum(s.est_s for s in plan.steps)
    start = plan.start or moves[0].target
    t = planner.total_time(planner.plan(start, moves, axes, m.junction_deviation_mm, lookahead=PLANNER_BLOCKS))
    return t + sum(s.est_s for s in plan.steps if s.kind != "move")


def _corner_s(steps: list[Step], accel: float = 500.0) -> float:
    """A stop-start at each sharp corner (as cam.dfm.cycle_time)."""
    t, prev, last = 0.0, None, None
    for s in steps:
        if s.kind != "move":
            continue
        if last is not None:
            d = math.dist(last, s.target)
            if d > 1e-9:
                u = tuple((s.target[i] - last[i]) / d for i in range(3))
                if prev is not None and sum(p * q for p, q in zip(u, prev)) < 0.7:
                    t += s.feed / 60.0 / accel
                prev = u
        last = s.target
    return t


# ---------------------------------------------------------------- policy
def job_region(svc: MachineService) -> Region:
    """Homed: the homed box less this machine's keep-out zones (user-defined; none by default).
    Not homed: 150 mm from where we connected."""
    if svc.box is not None:
        b = svc.box
        zones = tuple(getattr(svc, "zones_at_home", ()) or ())
        label = machine_rules.Rules(zones).label()
        return Region(tuple(b[a][0] for a in "XYZ"), tuple(b[a][1] for a in "XYZ"),
                      label, tuple(getattr(svc, "keep_zones", ()) or ()))
    link = svc.link
    if link is None or link.status is None:
        raise JobRefused("not connected")
    off = svc.jog_policy.offset
    origin = [link.status.mpos[i] - off[a] for i, a in enumerate("XYZ")]
    cap = JOG_LIMITS.max_excursion_mm
    return Region(tuple(o - cap for o in origin), tuple(o + cap for o in origin),
                  f"not homed: {cap:.0f} mm from where you connected")


class JobPolicy:
    """Allow-list for a running job: only the generated lines, in order, each re-checked
    (shape, every axis component under `rates` from the previous target, inside the region).
    Plus read-only queries."""

    def __init__(self, expected: list[str], region: Region, start: Point, rates: speeds.Rates) -> None:
        self.expected, self.region, self.prev, self.i = list(expected), region, start, 0
        self.rates = tuple(float(r) for r in rates)
        self.offset = {"X": 0.0, "Y": 0.0, "Z": 0.0}  # GrblLink reads it; jobs never move it

    def check(self, line: str) -> None:
        if "\n" in line or "\r" in line:
            raise Refused("one line at a time")
        s = line.strip()
        if s.upper() in QUERIES:
            return
        m = JOB_LINE.match(s)
        if not m:
            raise Refused(f"not a job line: {line!r}")
        if self.i >= len(self.expected) or s != self.expected[self.i]:
            raise Refused(f"not the next generated line of this job: {line!r}")
        tgt = (float(m.group(1)), float(m.group(2)), float(m.group(3)))
        feed = float(m.group(4))
        if feed <= 0:
            raise Refused(f"feed {feed:g}")
        if (why := feed_ok(self.prev, tgt, feed, self.rates)) is not None:
            raise Refused(f"{why}: {line!r}")
        if not self.region.contains(tgt):
            bad = next(a for i, a in enumerate("XYZ")
                       if not self.region.lo[i] - 1e-6 <= tgt[i] <= self.region.hi[i] + 1e-6)
            k = "XYZ".index(bad)
            raise Refused(f"{bad} {tgt[k]:.3f} outside {self.region.lo[k]:.1f}..{self.region.hi[k]:.1f} "
                          f"({self.region.why}): {line!r}")
        if (z := machine_rules.segment_hits(self.prev, tgt, self.region.keep_out)) is not None:
            raise Refused(f"crosses the keep-out zone {z.name!r}"
                          f"{' (' + z.why + ')' if z.why else ''}: {line!r}")
        self.prev, self.i = tgt, self.i + 1


EDGE = {("X", 0): "left", ("X", 1): "right", ("Y", 0): "front", ("Y", 1): "back", ("Z", 0): "bottom", ("Z", 1): "top"}


def past_edge(lo, hi, region: Region) -> str:
    """Which edge a job passes and by how much, and whether it could fit at all (the first question on every forum)."""
    out = []
    for i, a in enumerate("XYZ"):
        under, over = region.lo[i] - lo[i], hi[i] - region.hi[i]
        room, need = region.hi[i] - region.lo[i], hi[i] - lo[i]
        if max(under, over) <= 1e-6:
            continue
        if need > room + 1e-6:
            out.append(f"{a} needs {need:.1f} mm and the machine has {room:.1f}")
        elif under > 1e-6:
            out.append(f"{under:.1f} mm past the {EDGE[a, 0]} end of {a}: set work zero {a} at least that much {'higher' if a == 'Z' else 'further ' + EDGE[a, 1]}")
        else:
            out.append(f"{over:.1f} mm past the {EDGE[a, 1]} end of {a}: set work zero {a} at least that much {'lower' if a == 'Z' else 'further ' + EDGE[a, 0]}")
    return "; ".join(out)


def precheck(plan: Plan, region: Region, rates: speeds.Rates) -> None:
    """The whole program through a fresh policy before anything moves; fails closed."""
    if plan.start is None:
        raise JobRefused("no start position")
    if not region.contains(plan.start):
        raise JobRefused(f"machine is outside the allowed region ({region.why})")
    pol = JobPolicy(plan.lines, region, plan.start, rates)
    for line in plan.lines:
        try:
            pol.check(line)
        except Refused as exc:
            raise JobRefused(f"job refused before sending anything: {exc}") from exc


# ---------------------------------------------------------------- job files
def list_jobs(root: Path) -> list[dict]:
    out = []
    # jobs/<date>/<name>/job.nc, and Studio's posts jobs/<date>/<name>/<tool>/job.nc
    for nc in sorted([*root.glob("*/*/job.nc"), *root.glob("*/*/*/job.nc")]):
        d = nc.parent
        ok, head = dfm_status(d)
        rel = d.relative_to(root).parts
        out.append({"id": "/".join(rel), "name": "/".join(rel[1:]), "date": rel[0],
                    "dfm_ok": ok, "dfm": head, **({} if ok else {"dfm_errors": dfm_errors(d)}),
                    **({"dfm_warnings": w} if (w := dfm_warnings(d)) else {}), "preview": (d / "preview.svg.png").is_file()})
    return out


def dfm_status(d: Path) -> tuple[bool, str]:
    """OK only if dfm.txt says OK and job.json (when present) agrees."""
    try:
        text = (d / "dfm.txt").read_text()
    except OSError:
        return False, "no dfm.txt"
    head = text.splitlines()[0] if text.strip() else ""
    ok = head.rstrip().endswith(": OK")
    meta = d / "job.json"
    if meta.is_file():
        try:
            ok = ok and json.loads(meta.read_text()).get("dfm_ok") is True
        except ValueError:
            ok = False
    return ok, head


def dfm_errors(d: Path, most: int = 8) -> list[str]:
    """Why the check failed: dfm.txt's ERROR lines (the first `most`), else what is missing."""
    try:
        text = (d / "dfm.txt").read_text()
    except OSError:
        return ["no dfm.txt: this program was never checked"]
    errs = [ln.strip()[5:].strip() for ln in text.splitlines() if ln.strip().startswith("ERROR")]
    more = len(errs) - most
    return errs[:most] + ([f"and {more} more"] if more > 0 else []) or [
        "imported G-code nobody has checked: after its air cut, a person presses I checked this program in Control > G-code file"
        if imported(d) else "dfm.txt and job.json do not both say OK"]


def imported(d: Path) -> bool:
    """A G-code file from elsewhere (studioapi/gcode.py), which a person may say they checked."""
    try:
        return json.loads((d / "job.json").read_text()).get("source") == "imported"
    except (OSError, ValueError, AttributeError):
        return False


def dfm_warnings(d: Path, most: int = 6) -> list[str]:
    """dfm.txt's WARN lines: the check passed, and a person should still know these before cutting."""
    try:
        text = (d / "dfm.txt").read_text()
    except OSError:
        return []
    return [ln.strip()[4:].strip() for ln in text.splitlines() if ln.strip().startswith("WARN")][:most]


def job_dir(root: Path, job_id: str) -> Path:
    """Only a folder from the listing; no paths of the caller's making."""
    ids = {j["id"] for j in list_jobs(root)}
    if job_id not in ids:
        raise JobRefused(f"unknown job {job_id!r}")
    return root / job_id


# ---------------------------------------------------------------- runner
@dataclass(frozen=True)
class Loaded:
    id: str
    dir: Path
    segs: tuple
    pauses: tuple
    dfm_ok: bool
    dfm_text: str
    comp_default: bool = False  # job.json "comp": true = this job is meant to run compensated
    stock: dict | None = None  # job.json "stock" {x, y, z[, material]} in mm, for drawing only
    tool: dict | None = None  # job.json "tool" key, described from cam.tools when known
    comp_um: object = None  # job.json "comp_um" {axis: um}: this job's own amount (checked at use)
    notes: dict | None = None  # M0 line -> operator note (pause_notes), display only


def job_setup(meta: dict) -> tuple[dict | None, dict | None]:
    """Stock and tool from job.json, for display: stock only when x, y, z are numbers."""
    st = meta.get("stock")
    stock = None
    if isinstance(st, dict) and all(isinstance(st.get(k), (int, float)) and not isinstance(st.get(k), bool)
                                    and math.isfinite(st[k]) and st[k] > 0 for k in "xyz"):
        stock = {k: float(st[k]) for k in "xyz"}
        if isinstance(st.get("material"), str):
            stock["material"] = st["material"][:40]
    key = meta.get("tool")
    tool = None
    if isinstance(key, str) and key:
        from cam.tools import TOOLS
        t = TOOLS.get(key)
        tool = {"key": key[:20], "name": t.name if t else None, "kind": t.kind if t else None,
                "dia": t.dia if t else None, "angle": (t.angle or None) if t else None}
    return stock, tool


LONG_PROGRAM = 20_000  # moves: above this a status poll does not wait for the program's check
CHECK_WAIT_S = 1.0
NOT_CHECKED = object()


class JobRunner:
    def __init__(self, svc: MachineService, root: Path, comp_path: Path = lostmotion.COMP_PATH) -> None:
        self.svc, self.root, self.comp_path = svc, root, Path(comp_path)
        self.job: Loaded | None = None
        self.air_mm = AIR_DEFAULT_MM
        self._thread: threading.Thread | None = None
        self._continue = threading.Event()
        self._sent_t = 0.0
        self._abort = threading.Event()
        self.prog: dict = {}
        self._check_cache: tuple | None = None
        self._lint_cache: tuple | None = None
        self.air_done_key: tuple | None = None
        # Surface height map (prior_art.heightmap, senders P10): OFF unless the operator turns one
        # on for this session (use_heightmap). It is part of every gate key, so a new map resets
        # "air cut done" and "Simulated".
        self.heightmap: heightmap_mod.HeightMap | None = None
        # Studio's "Simulated" gate: the operator played the path preview to its end for this job,
        # this work zero and air gap, in this epoch (svc.epoch: STOP, re-arm, homing, zero change).
        self.previewed_key: tuple | None = None
        self.feed_req = 100
        self.feed_operator = 100  # the operator's own setting: the acoustic governor's ceiling
        self._feed_lock = threading.Lock()
        self._check_lock = threading.RLock()
        self._check_thread: threading.Thread | None = None
        self.governor = None  # governor.GovernorLoop when the app has audio; opt-in per run
        self.run_targets: tuple = ()  # (start, target 1, ...) of the run in progress, for the twin
        self.run_srcs: tuple = ()  # job.nc line of each target (0 = lead-in / retract / generated)
        self.run_cmds: tuple = ()  # where the tool should be after each target (= target without comp)
        self.run_rates: speeds.Rates | None = None  # the speed limits the run in progress was checked with
        self.run_peak: tuple = (0.0, 0.0, 0.0)  # its highest per-axis component feed (mm/min)
        # what a stopped run carries forward (on_stop_record): the stop, its line, the zero and air gap
        # it ran at, the gates it had passed. A resume or a new run at that same zero may use them.
        self.carry: dict | None = None
        # the gates a resumed run was started on (carried from its stop), good while that run's epoch lasts
        self.run_gates: dict | None = None
        # why this machine may not run a job yet, "" = it may (gserve sets it on the real machine:
        # learn.calibrated.router_why). The simulator and a bare runner have no such gate.
        self.calibration_fn: Callable[[], str] | None = None

    # ---- loading / settings
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _idle_only(self) -> None:
        if self.running():
            raise JobRefused("a job is running")

    def _armed(self) -> None:
        """Refuse up front (not from the run thread) while a STOP or trip is in force."""
        wd = self.svc.wd
        if wd is not None and wd.tripped:
            raise JobRefused(f"watchdog tripped ({wd.tripped}): press Re-arm when the machine is still")

    def not_calibrated(self) -> str:
        return self.calibration_fn() if self.calibration_fn is not None else ""

    on_done = before_load = None   # cutrecord.install: the run goes into its job document

    def load(self, job_id: str) -> dict:
        self._idle_only()
        if self.before_load is not None:
            self.before_load()
        d = job_dir(self.root, job_id)
        nc = d / "job.nc"
        if nc.stat().st_size > MAX_JOB_BYTES:
            raise JobRefused("job.nc too large")
        text = nc.read_text()
        try:
            segs = gcode.parse(strip_comments(text))
        except gcode.GcodeRefused as exc:
            raise JobRefused(f"job.nc refused: {exc}") from exc
        ok, _ = dfm_status(d)
        try:
            dfm_text = (d / "dfm.txt").read_text()
        except OSError:
            dfm_text = "(no dfm.txt)"
        comp_default, stock, tool, comp_um = False, None, None, None
        try:
            meta = json.loads((d / "job.json").read_text())
            if isinstance(meta, dict):
                comp_default = meta.get("comp") is True
                comp_um = meta.get("comp_um")
                stock, tool = job_setup(meta)
        except (OSError, ValueError):
            pass
        self.job = Loaded(job_id, d, tuple(segs), tuple(pause_lines(text)), ok, dfm_text, comp_default,
                          stock, tool, comp_um, pause_notes(text))
        self.prog, self._check_cache, self._lint_cache = {}, None, None
        self.svc.note(f"job loaded: {job_id} ({len(segs)} segments, DFM {'OK' if ok else 'NOT OK'})")
        return self.status()

    def unload(self) -> None:
        self._idle_only()
        self.job, self.prog, self._check_cache, self._lint_cache = None, {}, None, None

    def set_air(self, mm: float) -> None:
        if not AIR_RANGE_MM[0] <= mm <= AIR_RANGE_MM[1]:
            raise ValueError(f"air-cut offset {mm:g} mm outside {AIR_RANGE_MM[0]:g}..{AIR_RANGE_MM[1]:g}")
        self.air_mm = float(mm)

    def preview_png(self) -> bytes:
        if self.job is None:
            raise FileNotFoundError("no job")
        return (self.job.dir / "preview.svg.png").read_bytes()

    # ---- lost-motion compensation
    def comp_config(self) -> dict:
        """The calibration file, re-read every time (Jamie edits it between runs). A loaded job's
        own "comp_um" replaces the file's amount (the file must still load)."""
        try:
            c = lostmotion.load(self.comp_path)
            if self.job is not None and self.job.comp_um is not None:
                mm = lostmotion.job_amount(self.job.comp_um, f"{self.job.id}/job.json")
                c = {**c, "mm": mm, "um": dict(self.job.comp_um),
                     "source": {a: f"{self.job.id}/job.json comp_um" for a in mm}}
            return c
        except lostmotion.CompError as exc:
            raise JobRefused(f"lost-motion compensation unavailable: {_comp_why(exc)}") from exc

    # ---- pre-run lint of the program (prior_art.joblint, senders P14)
    def lint(self) -> list[dict]:
        """Static checks on the loaded program: rapids inside the stock, rapid plunges, deeper than
        the stock (+ LINT_THROUGH_MM for a through-cut), first move low, ends low. The first three
        refuse a real cut (LINT_BLOCKS); all are listed with the check. Depth is only judged when
        job.json gives the stock thickness."""
        if self.job is None:
            return []
        from prior_art import joblint
        key = self.job.id
        if self._lint_cache and self._lint_cache[0] == key:
            return self._lint_cache[1]
        st = self.job.stock or {}
        depth = st["z"] + LINT_THROUGH_MM if st.get("z") else 1e6
        out = [{"code": f.code, "line": f.line, "text": f.text, "blocks": f.code in LINT_BLOCKS}
               for f in joblint.lint(gcode.work_only(self.job.segs), depth, clear_z=0.0)]
        self._lint_cache = (key, out)
        return out

    # ---- surface height map (explicit opt-in)
    def use_heightmap(self, hm: "heightmap_mod.HeightMap | None") -> dict:
        """Turn the height map on for this session's runs (None = off). Not while running."""
        self._idle_only()
        if hm is not None and not isinstance(hm, heightmap_mod.HeightMap):
            raise ValueError("a HeightMap or None")
        self.heightmap, self._check_cache = hm, None
        self.svc.note("height map " + (f"ON ({hm.source or 'no source'}, {hm.grid.nx}x{hm.grid.ny} nodes)"
                                       if hm is not None else "off"))
        return self.heightmap_preview() or {"on": False}

    def _hm_id(self) -> str | None:
        if self.heightmap is None:
            return None
        import hashlib
        return hashlib.sha1(self.heightmap.to_json().encode()).hexdigest()[:12]

    def _zero_key(self) -> tuple:
        """Work zero as it enters the gate keys, with the height map's identity when one is on."""
        z = tuple(self.svc.work_zero.values())
        return z if self.heightmap is None else (*z, self._hm_id())

    def _applied(self, segs: list) -> "heightmap_mod.Applied | None":
        if self.heightmap is None:
            return None
        if any(s.machine for s in segs):
            raise JobRefused("height map: this program has G53 (machine-coordinate) moves; the map "
                             "cannot bend those. Turn the map off for this job")
        try:
            return heightmap_mod.apply(segs, self.heightmap, self.svc.work_zero,
                                       getattr(self.svc, "zref_mxy", None))
        except heightmap_mod.HeightMapError as exc:
            raise JobRefused(f"height map: {exc}") from exc

    def _job_segs(self, segs: list | None = None) -> list:
        """The job's segments, bent to the height map when one is on (air cuts too: the lift is
        added after, by translate)."""
        segs = list(self.job.segs if segs is None else segs)
        a = self._applied(segs)
        return segs if a is None else list(a.segs)

    def heightmap_preview(self) -> dict | None:
        """What the map would do to this job: the Z correction range, points past the map's edge
        and pieces added by splitting. Its own preview: the page shows this before any run."""
        if self.heightmap is None:
            return None
        out = {"on": True, "id": self._hm_id(), "source": self.heightmap.source,
               "nodes": [self.heightmap.grid.nx, self.heightmap.grid.ny]}
        if self.job is None or any(v is None for v in self.svc.work_zero.values()):
            return {**out, "error": "load a job and set work zero to preview the correction"}
        try:
            a = self._applied(list(self.job.segs))
        except JobRefused as exc:
            return {**out, "error": str(exc)}
        return {**out, "error": None, "max_dz": round(a.max_dz, 4), "min_dz": round(a.min_dz, 4),
                "outside": a.outside, "added": a.added}

    def _zero(self, comp: bool) -> dict:
        """Work zero for this run. Compensated: an axis whose zero was approached in - (recorded by
        set_work_zero, P-C2) is taken at motor + b, where the tool really was; + or unknown = the
        reference side, as before. Uncompensated runs use the MPos as set."""
        zero = dict(self.svc.work_zero)
        if not comp:
            return zero
        b = lostmotion.active(self._comp(True))
        for a, side in (getattr(self.svc, "work_zero_side", None) or {}).items():
            if side and a in b and side[1] == -1 and zero.get(a) == side[0]:
                zero[a] = snap(a, zero[a] + b[a])
        return zero

    def _comp_maps(self, comp: bool) -> dict | None:
        """Position maps (lostmotion P-C1) from the calibration file, only for a compensated run."""
        return self.comp_config().get("map") if comp else None

    def _comp(self, comp: bool) -> dict | None:
        if not comp:
            return None
        mm = self.comp_config()["mm"]
        try:  # P-C4: the link names the axes its controller compensates itself (none on Grbl 1.1)
            lostmotion.refuse_double(mm, getattr(self.svc.link, "controller_comp_axes", ()))
        except lostmotion.CompError as exc:
            raise JobRefused(f"lost-motion compensation refused: {exc}") from exc
        return mm

    def comp_off_reason(self) -> str | None:
        """Why a job that asks for compensation runs without it by default (no calibration yet),
        or None when the job's own default stands."""
        if not (self.job and self.job.comp_default):
            return None
        try:
            self.comp_config()
            return None
        except JobRefused as exc:
            return (f"{exc}; this run is uncompensated (sizes may be off by the machine's lost motion "
                    f"until the lost-motion Learn test calibrates it)")

    def want_comp(self, comp: bool | None) -> bool:
        """The run's choice; None = the job's own default (job.json "comp"), which falls back to
        off, with a stated reason, when the machine has no compensation calibration yet."""
        if comp is None:
            return bool(self.job and self.job.comp_default) and self.comp_off_reason() is None
        if not isinstance(comp, bool):
            raise ValueError(f"comp must be true or false, not {comp!r}")
        return comp

    # ---- checks
    def _region(self) -> Region:
        return job_region(self.svc)

    def _rates(self) -> speeds.Rates:
        """The session's speed limits; refuses (JobRefused) if they are unknown."""
        try:
            return self.svc.rates()
        except SafetyAbort as exc:
            raise JobRefused(str(exc)) from exc

    def _view_rates(self) -> speeds.Rates:
        """For drawings and summaries: the session's limits, or the model file's if not connected."""
        r = self.svc.rates_or_none()
        return r if r is not None else default_rates()

    def plan(self, mode: str, comp: bool = False, from_line: int | None = None) -> tuple[Plan, Region]:
        """mode 'air' or 'real', from the machine's current position, fully pre-checked.
        from_line: resume at that job.nc line with the safe re-entry of resume.py."""
        if self.job is None:
            raise JobRefused("no job loaded")
        link = self.svc.link
        if link is None or link.status is None:
            raise JobRefused("not connected")
        if self.svc.box is None and any(s.machine for s in self.job.segs):
            raise JobRefused("this program has G53 moves (from G28/G30): they are machine positions, "
                             "so it needs the machine homed, air cut too")
        if mode == "real":
            if self.svc.box is None:
                raise JobRefused("real cut needs the machine homed (air cut is allowed un-homed)")
            if not self.job.dfm_ok:
                raise JobRefused("DFM is not OK for this job")
        if mode == "real":
            bad = [f for f in self.lint() if f["code"] in LINT_BLOCKS]
            if bad:
                raise JobRefused(f"job lint: line {bad[0]['line']}: {bad[0]['text']}")
        start = link.status.mpos
        rates = self._rates()
        air = self.air_mm if mode == "air" else None
        if from_line is None:
            plan = translate(self._job_segs(), self._zero(comp), start, air, list(self.job.pauses),
                             self._comp(comp), rates, self._comp_maps(comp))
        else:
            plan = self._resume_plan(mode, comp, from_line, start, rates)
        region = self._region()
        precheck(plan, region, rates)
        return plan, region

    def _resume_plan(self, mode: str, comp: bool, from_line: int, start: Point, rates) -> Plan:
        """The job from `from_line` on, behind a retract / XY / (spindle prompt) / plunge."""
        if self.heightmap is not None:  # the re-entry plunge is not bent to the map yet
            raise JobRefused("resume with a height map on is not supported yet: turn the map off")
        try:
            rp = resume_mod.resume(list(self.job.segs), from_line, self.job.pauses, self.job.notes)
        except resume_mod.ResumeRefused as exc:
            raise JobRefused(f"resume: {exc}") from exc
        e = rp.entry
        plan = translate(self._job_segs(rp.segs), self._zero(comp), start, self.air_mm if mode == "air" else None,
                         list(rp.pauses), self._comp(comp), rates, self._comp_maps(comp))
        if mode == "real":
            z = self._zero(comp)
            pt = _snap_pt((e.point[0] + z["X"], e.point[1] + z["Y"], e.point[2] + z["Z"]))
            try:
                plan = Plan(resume_mod.with_spindle_prompt(plan.steps, e, pt), *[getattr(plan, f) for f in
                            ("start", "lo", "hi", "est_s", "clamped", "air_mm", "comp", "peak")])
            except resume_mod.ResumeRefused as exc:
                raise JobRefused(f"resume: {exc}") from exc
        return plan

    def resume_points(self) -> dict:
        """GET /api/job/ops: where a resume may start (operations by their comment), and the range."""
        if self.job is None:
            raise JobRefused("no job loaded")
        try:
            text = (self.job.dir / "job.nc").read_text()
        except OSError as exc:
            raise JobRefused(f"job.nc: {exc}") from exc
        segs = self.job.segs
        return {"ops": resume_mod.operations(text, segs), "first_line": segs[0].line if segs else None,
                "last_line": segs[-1].line if segs else None, "suggest": self.resume_suggestion()}

    def resume_suggestion(self) -> dict | None:
        """The line the last run was really on when it stopped (resume.locate from the last MPos,
        not the last line sent: gSender #781), and the operator note before it. None if no run
        of this job has stopped part-way."""
        p = self.prog
        if self.job is None or p.get("kind", "job") != "job" or p.get("state") not in ("stopped", "paused"):
            return None
        line = p.get("src_exec")
        if not line:
            return None
        return {"line": line, "certain": bool(p.get("exec_certain")), "sent_line": p.get("src"),
                "note_before": resume_mod.note_before(self.job.pauses, self.job.notes, line)}

    def _where(self) -> resume_mod.Where | None:
        """Where the run in progress (or the one just stopped) is, from the last MPos."""
        link = self.svc.link
        if not self.run_targets or link is None or link.status is None:
            return None
        try:
            return resume_mod.locate(self.run_targets, self.run_srcs, link.status.mpos, self.prog.get("n", 0))
        except resume_mod.ResumeRefused:
            return None

    def check_soon(self, wait_s: float = CHECK_WAIT_S) -> dict | None:
        """check_summary for a status poll. A long program takes seconds to check, so that runs on its own
        thread and the poll answers after wait_s with "still checking": not ok, so nothing may cut yet."""
        if self.job is None or len(self.job.segs) < LONG_PROGRAM:
            return self.check_summary()
        job, t = self.job, self._check_thread
        if t is None or not t.is_alive():
            if (now := self.check_cached()) is not NOT_CHECKED:
                return now
            t = self._check_thread = threading.Thread(target=self.check_summary, name="job-check", daemon=True)
            t.start()
        t.join(wait_s)
        if self.job is job and (now := self.check_cached()) is not NOT_CHECKED:
            return now
        busy = {"ok": False, "checking": True,
                "error": f"still checking this program ({len(job.segs):,} moves): ready in a few seconds"}
        return {m: dict(busy) for m in ("real", "air", "real_comp")}

    def check_cached(self):
        """The finished check for the job as it stands (None: no zero yet), or NOT_CHECKED."""
        return self.check_summary(cached_only=True)

    def check_summary(self, cached_only: bool = False) -> dict | None:
        """Bounding box / time / verdict for the page; cached until zero, box or air change."""
        if self.job is None or any(v is None for v in self.svc.work_zero.values()):
            return None
        try:
            region = self._region()
        except SafetyAbort:
            return None
        try:
            cmm = tuple(sorted(lostmotion.active(self.comp_config()["mm"]).items()))
        except JobRefused:
            cmm = None
        try:
            rates = self._view_rates()
        except JobRefused:
            return None
        key = (self.job.id, self._zero_key(), region, self.air_mm, self.svc.box is None, cmm,
               rates)
        if self._check_cache and self._check_cache[0] == key:
            return self._check_cache[1]
        if cached_only:
            return NOT_CHECKED
        with self._check_lock:  # one caller works it out, the rest wait for it: each doing it froze the app on a long job
            if self._check_cache and self._check_cache[0] == key:
                return self._check_cache[1]
            if self._zero_key() != key[1]:  # the zero moved while we waited: this key is no longer the job's
                return self.check_summary()
            return self._check_now(key, region, cmm, rates)

    def _check_now(self, key, region, cmm, rates) -> dict:
        out: dict = {}
        try:
            segs = self._job_segs()
        except JobRefused as exc:
            out = {m: {"ok": False, "error": str(exc)} for m in ("real", "air", "real_comp")}
            out["heightmap"] = self.heightmap_preview()
            self._check_cache = (key, out)
            return out
        out.update(self._check_modes(segs, self.svc.work_zero, region, cmm, rates, ("real", "air", "real_comp")))
        if self.heightmap is not None:
            out["heightmap"] = self.heightmap_preview()
        self._check_cache = (key, out)
        return out

    def check_at(self, zero: dict) -> dict | None:
        """The same check as check_summary, for the loaded job at another work zero ({X, Y, Z} MPos):
        what setting that zero would do to the air and real cut. None when no job or no box yet."""
        if self.job is None or any(zero.get(a) is None for a in "XYZ"):
            return None
        try:
            region, rates, segs = self._region(), self._view_rates(), self._job_segs()
        except (SafetyAbort, JobRefused):
            return None
        return self._check_modes(segs, zero, region, None, rates, ("real", "air"))

    def _check_modes(self, segs, zero, region, cmm, rates, modes) -> dict:
        out: dict = {}
        for mode in modes:
            if mode == "real_comp" and cmm is None:
                out[mode] = {"ok": False, "error": "no compensation file"}
                continue
            try:
                p = translate(segs, zero, None,
                              self.air_mm if mode == "air" else None, list(self.job.pauses),
                              dict(cmm) if mode == "real_comp" else None, rates)
                bad = [a for i, a in enumerate("XYZ")
                       if p.lo[i] < region.lo[i] - 1e-6 or p.hi[i] > region.hi[i] + 1e-6]
                err = None if not bad else f"{'/'.join(bad)} outside the allowed region ({region.why}): {past_edge(p.lo, p.hi, region)}"
                if (mode != "air" or any(s.machine for s in segs)) and self.svc.box is None:
                    err = err or "needs homing"
                out[mode] = {"ok": err is None, "error": err, "lo": p.lo, "hi": p.hi,
                             "est_s": round(p.est_s), "est_planner_s": round(planner_est_s(p, rates)),
                             "lines": len(p.lines), "clamped": p.clamped}
            except SafetyAbort as exc:
                out[mode] = {"ok": False, "error": str(exc)}
        return out

    # ---- run
    def start(self, mode: str, confirm: bool = False, comp: bool | None = None, gov: bool = False,
              gov_threshold: float | None = None, require_gates: bool = False,
              from_line: int | None = None, after_stop: str | None = None, untouched: bool = False) -> dict:
        """comp: lost-motion compensation on/off for this run; None = the job's default.
        gov: the acoustic feed governor (governor.py) for this real cut; off by default.
        gov_threshold: its threshold in dB; None = learned from this job's air cut."""
        if mode not in ("air", "real"):
            raise ValueError(f"mode {mode!r}")
        if not isinstance(gov, bool):
            raise ValueError("gov must be true or false")
        if gov_threshold is not None:
            gov_threshold = float(gov_threshold)
            if not -120.0 <= gov_threshold <= 60.0:
                raise ValueError(f"governor threshold {gov_threshold:g} dB outside -120..60")
        if gov and self.governor is None:
            raise JobRefused("acoustic governor unavailable: this app has no audio")
        self._idle_only()
        self._armed()
        if self.svc.st.busy:
            raise JobRefused(f"machine busy: {self.svc.st.busy}")
        why = self.not_calibrated()
        if why:
            raise JobRefused(why)
        if mode == "real" and confirm is not True:
            raise JobRefused("confirm that the router is ON at speed and the plate is clamped")
        carried = None
        if after_stop is not None:  # "Resume from here" after a stop: the stop's own rules (stoprec.py)
            carried = self._resume_after(after_stop, mode, from_line, untouched)
        # the gates a stopped run had passed hold for a new run at the same zero too, once the stop
        # kept position (or a home and the same zero put it back): a STOP changes nothing they proved
        cg = self.carried_gates()
        if require_gates:  # Studio's gate chain, checked here too: Simulated -> Air cut -> Real cut
            if mode == "air" and not (self.previewed() or cg.get("previewed")):
                raise JobRefused("play the path preview to its end first (Simulated gate, for this job and zero)")
            if mode == "real" and not (self.air_done() or cg.get("air_done")):
                raise JobRefused("air cut first, for this job and zero (a STOP, re-arm, re-home or zero "
                                 f"change since resets it; last: {self.svc.epoch_why})")
        use_comp = self.want_comp(comp)
        comp_off = self.comp_off_reason() if comp is None else None
        plan, region = self.plan(mode, use_comp, from_line)  # refuses here, before the thread, with the reason
        if carried is not None:
            self._resume_edge(carried, from_line, mode)
        self.run_rates, self.run_peak = self._rates(), plan.peak
        self._abort.clear()
        self._continue.clear()
        self.feed_req = self.feed_operator = 100
        n = len(plan.lines)
        self.prog = {"kind": "job", "mode": mode, "n": 0, "N": n, "t0": time.time(), "est_s": plan.est_s,
                     "state": "starting", "error": None, "pause": None, "comp": dict(plan.comp),
                     "from_line": from_line, **({"comp_off": comp_off} if comp_off else {}),
                     # a whole run, or the rest of one that did: its air cut then covers the job
                     "covers_start": from_line is None or bool((carried or {}).get("covers_start")),
                     **({"after_stop": after_stop} if after_stop else {})}
        if carried is not None:
            self.svc.note(f"JOB {mode.upper()} resumes after {after_stop} at line {from_line}"
                          + (" (tool and stock confirmed untouched)" if mode == "real" else ""))
        # the gates this run started on (its own or carried from a stop), so a stop in it carries them on
        self.run_gates = {"job_id": self.job.id, "epoch": self.svc.epoch,
                          "previewed": bool(self.previewed() or cg.get("previewed")),
                          "air_done": bool(self.air_done() or cg.get("air_done"))}
        self.carry = None  # a new run of the job: a stop in it makes the next carry
        if comp_off:
            self.svc.note(f"JOB {mode.upper()}: lost-motion compensation off: {comp_off}")
        self._targets(plan)
        if self.governor is not None:
            self.prog["gov"] = bool(gov and mode == "real")
            self.governor.begin(mode, self.job.id, gov, gov_threshold)
        self._thread = threading.Thread(target=self._run, args=(plan, region, mode), daemon=True)
        self._thread.start()
        return self.status()

    def run_macro(self, name: str, path: Path) -> dict:
        """Run a stored macro (prior_art.macros, senders P12): compiled to work segments from the
        machine's current position, translated like a job (G53 machine lines only, so no G10/G92,
        no spindle word reaches the controller), then start_generated: homed only, the same
        pre-check, policy, watchdog and STOP. Refused while a job runs or is paused (CNCjs #1090)."""
        from prior_art import macros
        link = self.svc.link
        if link is None or link.status is None:
            raise JobRefused("not connected")
        z = self.svc.work_zero
        if any(v is None for v in z.values()):
            raise JobRefused("macro: set work zero first (macros are written in work coordinates)")
        try:
            m = next((x for x in macros.load(path) if x.name == name), None)
            if m is None:
                raise JobRefused(f"no macro {name!r} in {Path(path).name}")
            mp = link.status.mpos
            wpos = tuple(mp[i] - z[a] for i, a in enumerate("XYZ"))
            segs = macros.compile_macro(m, wpos, macros.context(wpos, self.job.segs if self.job else None),
                                        self.prog.get("state"))
        except macros.MacroError as exc:
            raise JobRefused(f"macro: {exc}") from exc
        if not segs:
            raise JobRefused(f"macro {name!r} has no moves")
        plan = translate(segs, dict(z), mp, None, [], None, self._rates())
        return self.start_generated(plan, "macro", f"macro:{name}", name)

    def start_generated(self, plan: Plan, kind: str, plan_id: str, name: str) -> dict:
        """Run a generated plan (a planned move or a demo: no job file, no router) through the
        same pre-check, policy, sliding watchdog and controls as a job. Homed only."""
        self._idle_only()
        self._armed()
        if self.svc.st.busy:
            raise JobRefused(f"machine busy: {self.svc.st.busy}")
        if self.svc.box is None:
            raise JobRefused("planned moves need the machine homed")
        region = self._region()
        rates = self._rates()
        precheck(plan, region, rates)
        self.run_rates, self.run_peak = rates, plan.peak
        self._abort.clear()
        self._continue.clear()
        self.feed_req = self.feed_operator = 100
        self.prog = {"kind": kind, "mode": kind, "plan_id": plan_id, "name": name, "n": 0,
                     "N": len(plan.lines), "t0": time.time(), "est_s": plan.est_s,
                     "state": "starting", "error": None, "pause": None}
        self._targets(plan)
        self._thread = threading.Thread(target=self._run, args=(plan, region, kind, f"{kind} {name} ({plan_id})"),
                                        daemon=True)
        self._thread.start()
        return dict(self.prog)

    # ---- after a STOP: what the stopped run carries forward (stoprec.py)
    def stop_context(self, mpos, epoch: int) -> dict | None:
        """What was running at a stop, read on the stopping thread: the job, mode, the line the
        machine was ON (resume.locate from the last MPos before the reset, not the last line sent)
        and the gates it had passed, keyed on the epoch before the STOP."""
        p = self.prog
        # the run may have ended a moment ago, on this very stop (its thread saw the trip while
        # stop_now still waited for the deceleration)
        just_ended = p.get("state") == "stopped" and time.time() - p.get("ended_t", 0.0) < 5.0
        if not p or (p.get("state") not in ("starting", "running", "paused") and not just_ended):
            return None
        kind = p.get("kind", "job")
        out = {"kind": kind, "mode": p.get("mode"), "sent": p.get("n"), "of_sent": p.get("N"),
               "from_line": p.get("from_line"), "state": "running" if just_ended else p.get("state")}
        if kind != "job" or self.job is None:
            return {**out, "name": p.get("name"), "plan_id": p.get("plan_id")}
        line, certain = p.get("src"), False
        if mpos is not None and self.run_targets:
            try:
                w = resume_mod.locate(self.run_targets, self.run_srcs, tuple(mpos), p.get("n", 0))
                line, certain = w.src, w.certain
            except resume_mod.ResumeRefused:
                pass
        zk, air = self._zero_key(), self.air_mm
        segs = self.job.segs
        return {**out, "job": self.job.id, "line": line or None, "certain": certain, "sent_line": p.get("src"),
                "of_line": segs[-1].line if segs else None,
                "gates": {"previewed": self.previewed_key == (self.job.id, zk, air, epoch) or self._run_gate("previewed", epoch),
                          "air_done": self.air_done_key in {(self.job.id, zk, air, c, epoch) for c in ((), self._comp_key())}
                          or self._run_gate("air_done", epoch),
                          "covers_start": bool(p.get("covers_start", p.get("from_line") is None))},
                "zero_key": list(zk), "air_mm": air}

    def _run_gate(self, name: str, epoch: int) -> bool:
        """A gate the running (resumed) run was started on, as of the stop's epoch."""
        rg = self.run_gates
        return bool(rg and self.job is not None and rg["job_id"] == self.job.id and rg["epoch"] == epoch and rg[name])

    def on_stop_record(self, rec: dict, ctx: dict) -> None:
        """A stop record is ready: a stopped job run carries its place and gates forward."""
        run = rec.get("running") or {}
        if run.get("kind") != "job" or not run.get("job"):
            return
        g = run.get("gates") or {}
        self.carry = {"stop_id": rec["id"], "job_id": run["job"], "mode": run.get("mode"),
                      "line": run.get("line"), "certain": bool(run.get("certain")), "clean": bool(rec.get("clean")),
                      "why_not_clean": rec.get("why_not_clean"), "zero_key": run.get("zero_key"),
                      "air_mm": run.get("air_mm"), "homes": ctx.get("homes", 0),
                      "previewed": bool(g.get("previewed")), "air_done": bool(g.get("air_done")),
                      "covers_start": bool(g.get("covers_start")), "mpos": rec.get("mpos")}

    def _carry_why(self, c: dict | None) -> str | None:
        """None when the stopped run's place and gates may be used now; else why not, in words."""
        if c is None:
            return "no stopped run to resume"
        if self.job is None or c["job_id"] != self.job.id:
            return "the stopped run was another program"
        wd = self.svc.wd
        if wd is not None and wd.tripped:
            return "re-arm first"
        if not c["clean"] and getattr(self.svc, "homes", 0) <= c["homes"]:
            return "the stop may have lost position: Home, then Restore work zero"
        if c["zero_key"] is None or list(self._zero_key()) != list(c["zero_key"]):
            return "work zero is not the one the stopped run used: Restore work zero"
        if c["air_mm"] != self.air_mm:
            return f"the air gap changed since the stop ({c['air_mm']:g} mm then)"
        return None

    def carried_gates(self) -> dict:
        """The gates the stopped run had passed, when its carry may be used now; else none."""
        c = self.carry
        if self._carry_why(c) is None:
            return {"previewed": c["previewed"], "air_done": c["air_done"]}
        rg = self.run_gates
        if rg is not None and self.job is not None and rg["job_id"] == self.job.id and rg["epoch"] == self.svc.epoch:
            return {"previewed": rg["previewed"], "air_done": rg["air_done"]}
        return {}

    def _resume_after(self, stop_id: str, mode: str, from_line: int | None, untouched: bool) -> dict:
        c = self.carry
        if c is None or c["stop_id"] != stop_id:
            raise JobRefused("that stop is not this job's last stop: resume from the line by hand")
        why = self._carry_why(c)
        if why:
            raise JobRefused(f"resume: {why}")
        if from_line is None:
            raise JobRefused("resume: which line (from_line)")
        if mode == "real" and untouched is not True:
            raise JobRefused("resume: confirm the tool and the stock were not touched since the stop")
        if mode == "real" and c["mode"] != "real" and not c["air_done"]:
            raise JobRefused("resume: the air cut was stopped part-way; finish it before the real cut")
        return c

    def _resume_edge(self, c: dict, from_line: int, mode: str) -> None:
        """Clean stop, no home since: the air cut resumes on the position the controller kept. Refused
        (home first) when its re-entry point sits within RESUME_EDGE_MM of the homed box, or the air
        path runs within RESUME_STOCK_MM of the stock."""
        if mode != "air" or getattr(self.svc, "homes", 0) > c["homes"]:
            return
        box = self.svc.box
        e = resume_mod.entry_for(list(self.job.segs), from_line)
        z, dz = self.svc.work_zero, air_lift(self.job.segs, self.air_mm)
        entry = (e.point[0] + z["X"], e.point[1] + z["Y"], e.point[2] + z["Z"] + dz)  # where the plunge ends
        if box is not None:
            for i, a in enumerate("XYZ"):
                lo, hi = box[a]
                d = min(entry[i] - lo, hi - entry[i])
                if d < RESUME_EDGE_MM:
                    raise JobRefused(f"resume: the re-entry point is {max(d, 0):.1f} mm from the {a} travel limit "
                                     f"(OtterCNC's resume margin is {RESUME_EDGE_MM:g} mm): Home, Restore work zero, then resume")
        if self.air_mm < RESUME_STOCK_MM:
            raise JobRefused(f"resume: the air path runs {self.air_mm:g} mm over the stock (OtterCNC's resume "
                             f"margin is {RESUME_STOCK_MM:g} mm): Home, Restore work zero, then resume")

    def stop_offer(self) -> dict | None:
        """The Cut page's after-a-stop card: the carry, whether it may be used now and why not."""
        c = self.carry
        if c is None or self.job is None or c["job_id"] != self.job.id:
            return None
        why = self._carry_why(c)
        home_first = None
        if why is None and c["mode"] == "air" and c["line"]:
            try:
                self._resume_edge(c, c["line"], "air")
            except (JobRefused, resume_mod.ResumeRefused) as exc:
                home_first = str(exc).removeprefix("resume: ")
        return {**{k: c[k] for k in ("stop_id", "mode", "line", "certain", "clean", "why_not_clean",
                                     "previewed", "air_done", "covers_start", "mpos")},
                "why_not": why, "home_first": home_first,
                "homed_since": getattr(self.svc, "homes", 0) > c["homes"]}

    def _targets(self, plan: Plan) -> None:
        moves = [s for s in plan.steps if s.kind == "move"]
        self.run_targets = (plan.start,) + tuple(s.target for s in moves)
        self.run_srcs = (0,) + tuple(s.src for s in moves)
        self.run_cmds = (plan.start,) + tuple(s.cmd if s.cmd is not None else s.target for s in moves)

    def _run(self, plan: Plan, region: Region, mode: str, label: str | None = None) -> None:
        svc = self.svc
        key = (self.job.id, self._zero_key(), self.air_mm, plan.comp, svc.epoch) if label is None else None
        comp_txt = ", lost-motion comp " + " ".join(f"{a} {b:.3f}" for a, b in plan.comp) if plan.comp else ""
        label = label or f"job {self.job.id} ({mode}{comp_txt})"
        try:
            with svc.program(JOG_LIMITS, name=label) as drv:
                link = drv.link
                wd = link.watchdog
                if wd is None or not wd.is_alive():
                    raise SafetyAbort("watchdog not running")
                s = link.status
                if s is None or max(abs(a - b) for a, b in zip(s.mpos, plan.start)) > 0.03:
                    raise JobRefused("machine moved since the check; press Run again")
                link.policy = JobPolicy(plan.lines, region, plan.start, self.run_rates)
                # Feed override to 100 % first: the port is attached without a reset, so an
                # override left over from before (Carbide Motion, a previous run) would still
                # apply, and above 100 % it could take an axis past its limit.
                link.realtime("feed_100")
                what = self.job.id + comp_txt if key is not None else label
                if key is not None:  # what acoustic_report.py needs to know depth and pairing offline
                    z = svc.work_zero
                    svc.note(f"JOB setup: work zero X {z['X']:.3f} Y {z['Y']:.3f} Z {z['Z']:.3f}"
                             + (f", air gap {self.air_mm:g} mm over the stock top (path +"
                                f"{air_lift(self.job.segs, self.air_mm):.3f} mm)" if mode == "air" else ""))
                svc.note(f"{'JOB ' if key is not None else ''}{mode.upper()} start: {what}, {len(plan.lines)} lines")
                try:
                    self._sent_t = time.time()
                    self._stream(link, wd, plan)
                    self._settle(link, wd, self._sent_t)
                finally:
                    self._credit_jog(link, plan.start)
            self.prog = {**self.prog, "state": "done"}
            if (mode == "air" and key is not None and key[-1] == svc.epoch  # nothing reset it meanwhile
                    and self.prog.get("covers_start", True)):  # the whole air path was traced (a resume alone is not)
                self.air_done_key = key
            svc.note(f"JOB {mode.upper()} done in {time.time() - self.prog['t0']:.0f} s")
            if key is not None and self.on_done is not None:
                self.on_done()
        except Exception as exc:
            msg = "aborted by operator" if self._abort.is_set() else str(exc)
            w = self._where()  # the last MPos before anything moves again: for "resume at line"
            where = {"src_exec": w.src, "exec_certain": w.certain} if w is not None else {}
            self.prog = {**self.prog, **where, "state": "stopped", "error": msg, "ended_t": time.time()}
            svc.note(f"JOB stopped: {msg}")
        finally:
            if self.governor is not None and key is not None:
                self.governor.end()

    def _credit_jog(self, link, start: Point) -> None:
        """The jog policy counts its 150 mm cap from where we connected by summing moves:
        add the job's net displacement so that origin stays put. (A trip un-homes and
        resets the jog policy anyway.)"""
        s = link.status
        if s is None or (link.watchdog is not None and link.watchdog.tripped):
            return
        pol = self.svc.jog_policy
        pol.offset = {a: pol.offset[a] + s.mpos[i] - start[i] for i, a in enumerate("XYZ")}

    def _stream(self, link, wd, plan: Plan) -> None:
        pts: list[Point] = [plan.start]
        done_s = 0.0
        for st in plan.steps:
            self._check()
            if st.kind == "pause":
                s = self._settle(link, wd, self._sent_t)
                pts = [s.mpos]
                self._wait_continue(st.src)
                continue
            if st.kind == "dwell":
                s = self._settle(link, wd, self._sent_t)
                pts = [s.mpos]
                self._dwell(st.est_s)
                done_s += st.est_s
                continue
            pts = (pts + [st.target])[-(WINDOW_LINES + 1):]
            wd.begin_window(pts)
            self._sent_t = time.time()
            link.send(st.line, timeout=SEND_TIMEOUT_S, track=False, busy_ok=True)
            done_s += st.est_s
            self.prog = {**self.prog, "n": self.prog["n"] + 1, "state": "running", "done_s": done_s,
                         "src": st.src}

    def _check(self) -> None:
        if self._abort.is_set():
            raise SafetyAbort("aborted by operator")
        wd = self.svc.wd
        if wd is not None and wd.tripped:
            raise SafetyAbort(f"watchdog tripped ({wd.tripped})")

    def _settle(self, link, wd, after: float):
        """Wait (as long as it takes while Run/Hold) for Idle at the same position on two
        status reports, both received after the last line was sent."""
        last = None
        while True:
            self._check()
            s = link.status
            if s is not None and s.t <= after:
                time.sleep(0.05)
                continue
            if s is None or time.time() - s.t > 3.0:
                raise SafetyAbort("no status while waiting for the job to finish")
            if s.state == "Alarm":
                raise SafetyAbort(f"alarm: {s.raw}")
            if s.state == "Idle" and last is not None and last.mpos == s.mpos and s.t > last.t:
                wd.end_move(s.mpos)
                return s
            if s.state != "Idle":
                last = None
            elif last is None or s.t > last.t:
                last = s
            time.sleep(0.05)

    def _dwell(self, seconds: float) -> None:
        end = time.time() + seconds
        while time.time() < end:
            self._check()
            time.sleep(min(0.05, max(0.0, end - time.time())))

    def _wait_continue(self, src: int) -> None:
        self._continue.clear()
        note = ((self.job.notes or {}).get(src) if self.job else None)
        msg = f"{note} (M0, line {src})" if note else f"M0/M1 at line {src}: press Continue"
        if src == resume_mod.RESUME_PAUSE_SRC:
            msg = resume_mod.SPINDLE_PROMPT
        self.prog = {**self.prog, "state": "paused", "pause": msg}
        self.svc.note(f"JOB paused (M0/M1, line {src})" + (f": {note}" if note else ""))
        while not self._continue.wait(0.1):
            self._check()
        self.prog = {**self.prog, "state": "running", "pause": None}

    # ---- operator controls (realtime: they do not need the machine lock)
    def _rt(self, key: str) -> None:
        if not self.running():
            raise JobRefused("no job running")
        link = self.svc.link
        if link is None:
            raise JobRefused("not connected")
        link.realtime(key)

    def hold(self) -> None:
        self._rt("!")
        self.svc.note("JOB feed hold")

    def resume(self) -> None:
        """Cycle start. Grbl ignores it while the hold is still decelerating (Hold:1; grblHAL#720,
        FluidNC#81), so wait for Hold:0 first (bounded): one press must resume."""
        link = self.svc.link
        if link is not None and self.running():
            end = time.time() + RESUME_WAIT_S
            while time.time() < end:
                try:
                    s = link.poll(timeout=0.5)
                except Exception:
                    break
                if not s.raw.startswith("<Hold:1"):
                    break
                time.sleep(0.02)
        self._rt("~")
        self.svc.note("JOB resume")

    def feed(self, op: str, source: str = "operator") -> None:
        """source "operator": the page's buttons; that setting becomes the governor's ceiling.
        source "governor": relative steps only, and never to above the operator's setting."""
        if op not in FEED_OPS:
            raise ValueError(f"feed override {op!r}: one of {', '.join(FEED_OPS)}")
        if source not in ("operator", "governor"):
            raise ValueError(f"feed source {source!r}")
        if source == "governor" and op == "100":
            raise ValueError("the governor sends relative steps only")
        with self._feed_lock:
            want = 100 if op == "100" else max(10, self.feed_req + int(op))
            if want > 100 and (why := self.override_refusal(want)) is not None:
                raise JobRefused(why)
            if source == "governor" and want > self.feed_operator:
                raise JobRefused(f"governor step to {want}% refused: above the operator's {self.feed_operator}%")
            if source == "governor" and want < min(GOV_FLOOR_PCT, self.feed_operator):
                raise JobRefused(f"governor step to {want}% refused: below its {GOV_FLOOR_PCT}% floor")
            self._rt(FEED_OPS[op])
            self.feed_req = want
            if source == "operator":
                self.feed_operator = want

    def max_override(self) -> int:
        """The highest feed override for the run in progress: Grbl's 200 %, lowered so the
        run's peak per-axis component feed stays under each axis's limit; 100 if none."""
        if self.run_rates is None:
            return 100
        return max(100, speeds.peak_override_pct(self.run_peak, self.run_rates, MAX_FEED_OVR))

    def override_limit(self) -> str | None:
        """Why this run cannot go to Grbl's 200 %, for the page to say beside the presets (None: it can)."""
        if self.run_rates is None or self.max_override() >= MAX_FEED_OVR:
            return None
        a, p, r = max(zip("XYZ", self.run_peak, self.run_rates), key=lambda t: t[1] / t[2])
        return f"Up to {self.max_override()}%: this program already moves {a} at {p:.0f} mm/min, and its limit is {r:g}."

    def override_refusal(self, want: int) -> str | None:
        """Why `want` % is refused, or None. Over 100 % only while a run is in progress."""
        if want <= 100:
            return None
        if not self.running() or self.run_rates is None:
            return "no run in progress"
        if want > MAX_FEED_OVR:
            return f"feed override above {MAX_FEED_OVR}% (Grbl's maximum)"
        for a, p, r in zip("XYZ", self.run_peak, self.run_rates):
            if p * want / 100.0 > r + 1e-6:
                return (f"feed override {want}% refused: {a} would reach {p * want / 100.0:.0f} mm/min, over its "
                        f"limit {r:g} (this run peaks at {p:.0f} on {a}; at most {self.max_override()}%)")
        return None

    def continue_(self) -> None:
        if self.prog.get("state") != "paused":
            raise JobRefused("the job is not paused at an M0/M1")
        self._continue.set()

    def abort(self, why: str = "operator abort (job)") -> None:
        """= STOP: feed hold + soft reset. Position is lost; home again before cutting."""
        self._abort.set()
        self._continue.set()
        self.svc.stop(why)

    # ---- page
    def status(self) -> dict:
        j = self.job
        if j is None:
            return {"loaded": False, "jobs_root": str(self.root)}
        p = dict(self.prog) if self.prog.get("kind", "job") == "job" else {}  # moves: /api/twin/state
        if p:
            p["elapsed_s"] = round(time.time() - p["t0"], 1)
            if self.running() and (w := self._where()) is not None:
                # the line the machine is ON (MPos on the sent path); "src" is the last line SENT,
                # up to a planner ahead of it (gSender #781)
                p["src_exec"], p["exec_certain"] = w.src, w.certain
            rem = max(0.0, p["est_s"] - p.get("done_s", 0.0))
            p["eta_s"] = round(rem * 100.0 / max(10, self._ovr()))
            p.pop("t0", None)
        link = self.svc.link
        zero = dict(self.svc.work_zero)
        chk = self.check_soon()
        return {"loaded": True, "id": j.id, "segments": len(j.segs), "pauses": len(j.pauses),
                "not_calibrated": self.not_calibrated(), "dfm_ok": j.dfm_ok, "dfm_text": j.dfm_text,
                **({} if j.dfm_ok else {"dfm_errors": dfm_errors(j.dir)}), "work_zero": zero, "air_mm": self.air_mm,
                "stock": j.stock, "tool": j.tool, "imported": imported(j.dir),
                "check": chk, "lint": self.lint(), "running": self.running(), "progress": p or None,
                "feed_ovr": self._ovr(), "held": bool(link and link.status and link.status.state == "Hold"),
                "air_done": self.air_done(),
                "carried": self.carried_gates(), "stop": self.stop_offer(),
                "heightmap": (chk or {}).get("heightmap") if chk else self.heightmap_preview(),
                "previewed": self.previewed(),
                "epoch": {"n": self.svc.epoch, "why": self.svc.epoch_why},
                "comp": self._comp_status(), "feed_operator": self.feed_operator,
                "feed_max": self.max_override() if self.running() else MAX_FEED_OVR,
                "feed_max_why": self.override_limit() if self.running() else None,
                "governor": self.governor.status() if self.governor is not None else None,
                "mpos": list(link.status.mpos) if link and link.status else None}

    def air_done(self) -> bool:
        """An air cut finished for this job, work zero, air gap and comp, and nothing since has
        reset what it proved (STOP, trip, re-arm, homing, a zero set or restored, reconnect)."""
        j, wd = self.job, self.svc.wd
        if j is None or (wd is not None and wd.tripped):
            return False
        zero = self._zero_key()
        return self.air_done_key in {(j.id, zero, self.air_mm, c, self.svc.epoch) for c in ((), self._comp_key())}

    def mark_checked(self, who: str) -> dict:
        """A person watched an imported program's air cut and says it is right: it may then cut. Only
        G-code from elsewhere: a program OtterCNC planned and refused is planned again, never signed off."""
        self._idle_only()
        j, who = self.job, " ".join(str(who or "").split())[:80] or "a person"
        if j is None:
            raise JobRefused("no job loaded")
        if not imported(j.dir):
            raise JobRefused("only G-code from another program is checked by a person: plan this one again")
        if not self.air_done():
            raise JobRefused("run its air cut and watch it first")
        if not j.dfm_ok:
            head = f"{j.dir.name}: OK"
            meta = json.loads((j.dir / "job.json").read_text())
            when = time.strftime("%Y-%m-%dT%H:%M:%S")
            (j.dir / "dfm.txt").write_text(f"{head}\n  note   imported G-code, checked by {who} after its air cut, {when} "
                                           f"(not planned by OtterCNC)\n  segments {len(j.segs)}\n")
            (j.dir / "job.json").write_text(json.dumps({**meta, "dfm_ok": True, "reviewed_by": who, "reviewed_at": when}, indent=1))
            self.job = replace(j, dfm_ok=True, dfm_text=(j.dir / "dfm.txt").read_text())
            self.svc.note(f"imported program checked by {who}: {j.id}")
        return self.status()

    def _preview_key(self) -> tuple | None:
        if self.job is None or any(v is None for v in self.svc.work_zero.values()):
            return None
        return (self.job.id, self._zero_key(), self.air_mm, self.svc.epoch)

    def mark_previewed(self, played_s: float, total_s: float) -> dict:
        """The operator played this job's air-path preview to its end (the page's player, at
        >= real time over the whole path, no skipping). Recorded for this job, zero, air gap
        and epoch; Studio's air cut asks for it (require_preview)."""
        key = self._preview_key()
        if key is None:
            raise JobRefused("no job loaded, or work zero not set: nothing to preview")
        if self.running():
            raise JobRefused("a job is running")
        try:
            played, total = float(played_s), float(total_s)
        except (TypeError, ValueError):
            raise ValueError("played_s and total_s: seconds") from None
        if not (total > 0 and played >= total * 0.98):
            raise JobRefused(f"preview not played to its end ({played:.1f} of {total:.1f} s)")
        self.previewed_key = key
        self.svc.note(f"job preview watched: {self.job.id} ({total:.0f} s path)")
        return {"previewed": True}

    def previewed(self) -> bool:
        k = self._preview_key()
        return k is not None and self.previewed_key == k

    def _comp_key(self) -> tuple:
        try:
            return tuple(sorted(lostmotion.active(self.comp_config()["mm"]).items()))
        except JobRefused:
            return ()

    def _comp_status(self) -> dict:
        """job_default: what a run with no comp choice uses (off when uncalibrated);
        job_wants: what the job file asked for; off_reason: why those differ."""
        j = self.job
        wants = bool(j and j.comp_default)
        try:
            c = self.comp_config()
            return {"available": True, "mm": c["mm"], "um": c["um"], "source": c["source"],
                    "job_default": wants, "job_wants": wants, "off_reason": None, "error": None}
        except JobRefused as exc:
            return {"available": False, "mm": {}, "um": {}, "source": {},
                    "job_default": False, "job_wants": wants, "off_reason": self.comp_off_reason(),
                    "error": str(exc)}

    def _ovr(self) -> int:
        link = self.svc.link
        m = OV.search(link.status.raw) if link and link.status else None
        return int(m.group(1)) if m else self.feed_req
