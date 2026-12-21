"""Test programs: steps, the standard touch-off, and the preflight that checks every
move of a test before anything moves.

Positions in a test are relative. Until the first TouchOff the only allowed motion
is AWAY from the indicator tip on the touch axis. After it, position 0 is P0 (tip
preloaded), and the fence bounds how deep into the tip, how far away, and how far
sideways the program may go. "depth" > 0 means pushed further into the tip than P0.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from policy import Refused

AXES = "XYZ"


# ---- steps -------------------------------------------------------------------------
@dataclass(frozen=True)
class Move:
    axis: str
    dist: float
    feed: float


@dataclass(frozen=True)
class Path:
    """Moves queued back to back: the machine flows through without stopping."""
    moves: tuple[Move, ...]


@dataclass(frozen=True)
class Read:
    label: str
    settle: float | None = None  # None: from calibration
    n: int | None = None  # frames averaged; None: from calibration


@dataclass(frozen=True)
class Hold:
    label: str
    seconds: float
    every: float  # a reading every `every` s (0 = every frame)


@dataclass(frozen=True)
class Capture:
    """Start/stop recording every frame's reading + controller status (dynamics)."""
    label: str
    on: bool


@dataclass(frozen=True)
class TouchOff:
    pass


@dataclass(frozen=True)
class Prompt:
    text: str
    field: str | None = None  # a number to type in (e.g. force_N), None = just Continue
    unit: str = ""
    lo: float | None = None  # a typed value outside [lo, hi] stops the test before anything else moves
    hi: float | None = None


@dataclass(frozen=True)
class Listen:
    """Record `seconds` of sound under `label` (the microphone records all the time; this marks
    the span so the analysis can cut it out). Nothing moves."""
    label: str
    seconds: float


@dataclass(frozen=True)
class TickCal:
    """Calibrate the dial's scale from its printed graduations (camera only)."""


@dataclass(frozen=True)
class Trip:
    """Travel `dist` mm AWAY from P0 at `feed`, optionally wait at the far end, come back (M5b).
    The return runs at `feed` to TRIP_SLOW_MM short, then slowly onto P0 ("in": arrives moving
    into the tip) or TRIP_OVERSHOOT_MM past it and back ("out": arrives moving away). At run
    time a trip that does not fit the travel available (homed box, or the clear travel typed
    in when not homed) is skipped and recorded as skipped."""
    dist: float
    feed: float
    wait_s: float = 0.0
    arrive: str = "in"
    rep: int = 0

    @property
    def label(self) -> str:
        return f"{self.dist:g} F{self.feed:g} {self.arrive} w{self.wait_s:g} #{self.rep}"


@dataclass(frozen=True)
class GaugeDial:
    """G3: the pin loads the force gauge in steps while the dial reads the spindle. Starts
    with the pin ON the gauge (a few N): steps out until the gauge reads free, then runs the
    load cycles (name, cap fraction, step mm, hold s at the peak) from that point. Every step
    records the gauge force and the dial from the same camera frames."""
    cycles: tuple[tuple[str, float, float, float], ...]
    cap_n: float = 50.0
    wait_s: float = 0.6  # after each step: gauge display lag p90 0.38 s (run 163238) + margin
    feed: float = 30.0
    max_backoff_mm: float = 0.5  # the nut drags the dial with it: keep free motion small
    max_approach_mm: float = 0.3
    max_past_mm: float = 1.5
    dial_max_div: float = 40.0  # stop stepping in when the spindle has moved the dial this far


@dataclass(frozen=True)
class MarkStart:
    """After a touch-off: store P0 + `away_mm` (machine coordinates) as the start point of a
    homing series (H1). Needs the machine homed."""
    away_mm: float = 1.5


@dataclass(frozen=True)
class GoToStart:
    """Before the touch-off: drive to the stored start point (absolute, machine coordinates):
    X/Y first at the current Z (just homed: Z is at the top), then Z down. Needs the machine
    homed and the target inside the homed box."""
    extra_away_mm: float = 0.0
    xy_feed: float = 1000.0
    z_feed: float = 300.0


Step = (Move | Path | Read | Hold | Capture | TouchOff | Prompt | Listen | TickCal | Trip | GaugeDial | MarkStart
        | GoToStart)
MOVING = (Move, Path, TouchOff, Trip, GaugeDial, GoToStart)  # steps that need the machine
TRIP_SLOW_MM, TRIP_SLOW_FEED, TRIP_OVERSHOOT_MM, TRIP_CHUNK_MM = 0.3, 60.0, 0.1, 10.0
GOTO_MAX_MM = 1000.0  # one GoToStart may cross the whole homed box, never more


# ---- test definition ---------------------------------------------------------------
@dataclass(frozen=True)
class TouchSpec:
    axis: str = "Y"
    toward: int = -1  # direction that pushes the pin into the tip (-Y: tip in front of pin)
    backoff_mm: float = 0.5
    step_mm: float = 0.025  # one microstep at 40 steps/mm: used from contact to preload
    seek_step_mm: float = 0.05  # before contact
    feed: float = 10.0
    max_travel_mm: float = 3.0  # from the backed-off point; past this without contact: abort
    contact_div: float = 1.0
    preload_div: float = 15.0
    approach_gap_mm: float = 0.12  # fast approach stops this far short of the last contact
    fast_feed: float = 60.0


@dataclass(frozen=True)
class Fence:
    max_in_mm: float = 0.25  # deeper than P0 into the tip
    max_out_mm: float = 2.0  # away from P0
    max_lateral_mm: float = 0.0  # sideways while the tip may be touching
    clear_mm: float = 0.6  # this far away from P0 the tip is certainly free
    max_lateral_clear_mm: float = 0.0  # sideways once clear
    max_feed: float = 600.0
    max_step_mm: float = 2.0
    allow_z: bool = False
    allow_goto: bool = False  # GoToStart: an absolute drive checked at run time against the homed box


@dataclass(frozen=True)
class Test:
    key: str
    title: str
    purpose: str
    setup: str  # what must be on the machine (shown to Jamie before the suite starts)
    analysis: str  # analyze.py routine
    steps: tuple[Step, ...]
    touch: TouchSpec = field(default_factory=TouchSpec)
    fence: Fence = field(default_factory=Fence)
    contact: bool = True  # False: no indicator contact involved (camera-only tests)


@dataclass(frozen=True)
class Plan:
    test: Test
    moves: int
    reads: int
    prompts: int
    est_s: float
    max_depth_mm: float
    max_away_mm: float
    max_lateral_mm: float


def _move_s(m: Move) -> float:
    return abs(m.dist) / m.feed * 60.0 + 0.15


def preflight(test: Test, settle: float = 0.3, n: int = 5, fps: float = 10.0) -> Plan:
    """Walk the whole program; raise Refused on the first move outside the fence."""
    t, f = test.touch, test.fence
    pos = {a: 0.0 for a in AXES}
    touched = not test.contact
    moves = reads = prompts = 0
    est = 0.0
    deep = away = lat = 0.0

    def check_move(m: Move, where: str) -> None:
        nonlocal deep, away, lat
        if m.axis not in AXES:
            raise Refused(f"{where}: bad axis {m.axis}")
        if m.axis == "Z" and not f.allow_z:
            raise Refused(f"{where}: Z moves not allowed in this test")
        if abs(m.dist) > f.max_step_mm + 1e-9:
            raise Refused(f"{where}: step {m.dist} mm over {f.max_step_mm}")
        if not 0 < m.feed <= f.max_feed:
            raise Refused(f"{where}: feed {m.feed} outside (0, {f.max_feed}]")
        pos[m.axis] += m.dist
        depth = pos[t.axis] * t.toward
        side = max(abs(pos[a]) for a in AXES if a != t.axis)
        if test.contact and not touched:
            if m.axis != t.axis or m.dist * t.toward > 0:
                raise Refused(f"{where}: before the touch-off only moves away from the tip are allowed")
            return
        if depth > f.max_in_mm + 1e-9:
            raise Refused(f"{where}: {depth:.3f} mm into the tip past P0, fence {f.max_in_mm}")
        if -depth > f.max_out_mm + 1e-9:
            raise Refused(f"{where}: {-depth:.3f} mm away from P0, fence {f.max_out_mm}")
        clear = -depth >= f.clear_mm
        cap = f.max_lateral_clear_mm if clear else f.max_lateral_mm
        if side > cap + 1e-9:
            raise Refused(f"{where}: {side:.3f} mm sideways with the tip "
                          f"{'clear' if clear else 'possibly touching'}, fence {cap}")
        deep, away, lat = max(deep, depth), max(away, -depth), max(lat, side)

    for i, s in enumerate(test.steps, 1):
        where = f"{test.key} step {i}"
        if isinstance(s, TouchOff):
            if not test.contact:
                raise Refused(f"{where}: touch-off in a no-contact test")
            if touched and any(abs(pos[a]) > 1e-9 for a in AXES if a != t.axis):
                raise Refused(f"{where}: touch-off must start in line with P0 (sideways offset left)")
            touched = True
            pos = {a: 0.0 for a in AXES}
            moves += 1
            est += t.backoff_mm / t.fast_feed * 60 + 0.4 / t.step_mm * (t.step_mm / t.feed * 60 + 0.5)
        elif isinstance(s, Move):
            check_move(s, where)
            moves += 1
            est += _move_s(s) + 0.2
        elif isinstance(s, Path):
            for j, m in enumerate(s.moves, 1):
                check_move(m, f"{where}.{j}")
                est += abs(m.dist) / m.feed * 60.0
            moves += len(s.moves)
            est += 0.3
        elif isinstance(s, Read):
            reads += 1
            est += (s.settle if s.settle is not None else settle) + (s.n or n) / fps
        elif isinstance(s, Hold):
            reads += int(s.seconds / s.every) if s.every > 0 else int(s.seconds * fps)
            est += s.seconds
        elif isinstance(s, Prompt):
            prompts += 1
            est += 10.0
        elif isinstance(s, Listen):
            if not 0 < s.seconds <= 120:
                raise Refused(f"{where}: listen {s.seconds} s outside (0, 120]")
            est += s.seconds
        elif isinstance(s, Trip):
            if s.arrive not in ("in", "out"):
                raise Refused(f"{where}: arrive must be 'in' or 'out'")
            for j, m in enumerate(trip_moves(t, s), 1):
                check_move(m, f"{where}.{j}")
                est += abs(m.dist) / m.feed * 60.0
            moves += 1
            reads += 2
            est += s.wait_s + 2 * (settle + n / fps) + 0.6
        elif isinstance(s, GaugeDial):
            if test.contact:
                raise Refused(f"{where}: the gauge/dial step is for a no-contact test")
            if s.max_approach_mm + s.max_past_mm > f.max_in_mm + 1e-9:
                raise Refused(f"{where}: approach + past contact {s.max_approach_mm + s.max_past_mm} mm "
                              f"over the fence {f.max_in_mm}")
            if s.max_backoff_mm > f.max_out_mm + 1e-9:
                raise Refused(f"{where}: back-off {s.max_backoff_mm} mm over the fence {f.max_out_mm}")
            if not 0 < s.feed <= f.max_feed or not 0 < s.cap_n <= 50.0:
                raise Refused(f"{where}: feed {s.feed} or cap {s.cap_n} N out of range")
            for name, frac, step, hold in s.cycles:
                if not 0 < step <= min(0.1, f.max_step_mm) or not 0 < frac <= 1.0:
                    raise Refused(f"{where}: cycle {name}: step {step} mm / cap fraction {frac} out of range")
                n_steps = 2 * s.cap_n * frac / 74.0 / step + 4  # G2: ~74 N/mm loop
                reads += int(n_steps)
                est += n_steps * (s.wait_s + 0.35) + hold
            deep, away = max(deep, s.max_approach_mm + s.max_past_mm), max(away, s.max_backoff_mm)
            moves += 1
        elif isinstance(s, MarkStart):
            if not touched or not test.contact:
                raise Refused(f"{where}: the start point is marked after a touch-off")
        elif isinstance(s, GoToStart):
            if not f.allow_goto:
                raise Refused(f"{where}: absolute drives not allowed in this test")
            if touched or not test.contact:
                raise Refused(f"{where}: drive to the start point only before the touch-off")
            pos = {a: 0.0 for a in AXES}  # where it ends is the new reference until the touch-off
            moves += 1
            est += 45.0
        elif isinstance(s, (Capture, TickCal)):
            pass
        else:
            raise Refused(f"{where}: unknown step {s!r}")
    return Plan(test, moves, reads, prompts, est, deep, away, lat)


# ---- small builders used by the library ----------------------------------------------
def into(t: TouchSpec, dist: float, feed: float) -> Move:
    """Move `dist` mm toward the tip (negative dist = away)."""
    return Move(t.axis, t.toward * dist, feed)


def away(t: TouchSpec, dist: float, feed: float) -> Move:
    return into(t, -dist, feed)


def trip_moves(t: TouchSpec, s: Trip) -> list[Move]:
    out, back = trip_legs(t, s)
    return trip_prep(t) + out + back


def trip_prep(t: TouchSpec) -> list[Move]:
    """Before each trip's reference reading: a slow small out-and-in, so every reference is
    'arrived moving in' whatever the previous trip did (else its arrival leaks into this one)."""
    return [away(t, TRIP_OVERSHOOT_MM, TRIP_SLOW_FEED), into(t, TRIP_OVERSHOOT_MM, TRIP_SLOW_FEED)]


def trip_legs(t: TouchSpec, s: Trip) -> tuple[list[Move], list[Move]]:
    """One trip: out in chunks; back at speed to TRIP_SLOW_MM short, then slowly onto P0."""
    def chunks(d: float) -> list[float]:
        out = [TRIP_CHUNK_MM] * int(d // TRIP_CHUNK_MM)
        rest = round(d - TRIP_CHUNK_MM * len(out), 4)
        return out + ([rest] if rest > 1e-9 else [])
    fast = max(0.0, round(s.dist - TRIP_SLOW_MM, 4))
    slow = round(s.dist - fast, 4)
    out = [away(t, c, s.feed) for c in chunks(s.dist)]
    back = [into(t, c, s.feed) for c in reversed(chunks(fast))]
    if s.arrive == "in":
        back.append(into(t, slow, TRIP_SLOW_FEED))
    else:
        back += [into(t, slow + TRIP_OVERSHOOT_MM, TRIP_SLOW_FEED), away(t, TRIP_OVERSHOOT_MM, TRIP_SLOW_FEED)]
    return out, back
