"""A simulated Grbl 1.1 that takes real time to move and moves like the fitted machine.

FakeGrbl (grbl.py) answers instantly and moves perfectly: right for unit tests. SimGrbl plans
the moves in its planner with Grbl's look-ahead (junction deviation corners, the newest block
planned to stop, the controller's max rate and acceleration per axis), reports Run/Jog with
the position part-way along while it moves, honours feed hold (!), resume (~), jog cancel (0x85),
reset (Ctrl-X), $$ (its own planner settings) and feed override (0x90-0x94, applied to blocks queued after it), probes
(G38.2-G38.5, relative, when a probe is wired: `probe`, see below), keeps at most
PLANNER_BLOCKS in its planner (the "ok" for a line waits for a free slot, as on Grbl), takes
absolute machine-coordinate moves (G53 G21 [G94] G1), and passes every finished move through the machine model, so the carriage
lags, overtravels, drifts and scatters like the measured machine. MPos is the motor position,
as on the real controller; `carriage()` is where the tool really is (what a dial would see).

Probing follows Grbl 1.1's mc_probe_cycle (gnea/grbl motion_control.c): the cycle starts once the
moves before it have finished; a probe input already in the state the cycle looks for is ALARM:4
(and ok); the input is checked as the tool moves (every PROBE_DT_S here, Grbl checks every step);
at the trip the step position is kept as the probe position and the axes slow to a stop at the
axis' acceleration (so the machine ends past the trip, as offsets.probe_overtravel says); then
[PRB:x,y,z:1] and ok. A move that ends without the input changing: G38.2/G38.4 ALARM:5, then
[PRB:...:0] and ok; G38.3/G38.5 [PRB:...:0] and ok. `probe` is any object with contact(x, y, z) ->
bool (the input, at a tool position in machine mm) and begin() (called as each cycle starts); the
status report carries Pn:P while the input is on. Without one, G38 is error:20 as before.
"""
from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass

from controllers import planner
from grbl import FakeGrbl
from machine_model import AxisDrive, MachineParams, Trapezoid, shapeoko4xl

AXES = "XYZ"
# Grbl 1.1 on the 328p: 16-block ring, 15 usable; the Carbide 1.1f build (line numbers on,
# [OPT:VNZ,...]) has one less, and every idle report on our Shapeoko says Bf:14 (2026-12-19
# session-111340, 332,872 reports). gnea/grbl planner.h sets BLOCK_BUFFER_SIZE to 15 when
# USE_LINE_NUMBERS is on, so 14 usable.
PLANNER_BLOCKS = 14
# Grbl's stepper segment buffer (stepper.h SEGMENT_BUFFER_SIZE 6: 5 usable) holds the next
# ~10 ms pieces (DT_SEGMENT, ACCELERATION_TICKS_PER_SECOND 100) of motion. A block leaves the
# planner (freeing a slot, so the next line gets its ok) once its LAST segment is prepped, i.e.
# while it is still executing: up to 5 tiny blocks run outside the 15 planner slots.
SEGMENT_SLOTS = 5
DT_SEGMENT_S = 0.010
MOTION = ("G91 G21 G1", "G91 G21 G94 G1", "$J=G91 G21", "G53 G21 G1", "G53 G21 G94 G1")
PROBE_LINE = ("G91 G21 G38.", "G91 G21 G94 G38.")
PROBE_DT_S = 0.001  # how often the probe input is sampled along a probe move
OVR_STEP = {b"\x91": 10, b"\x92": -10, b"\x93": 1, b"\x94": -1}


def settings_of(params: MachineParams) -> dict[int, float]:
    """What Grbl's $$ would report for these axes: $100-$102 steps/mm, $110-$112 max rate
    (mm/min), $120-$122 acceleration (mm/s^2), $130-$132 travel (mm); and what the simulator does
    about limits: $22=1 (it homes), $20=0 and $21=0 (it has no soft or hard limits), as a real Grbl
    1.1 reports them (without them Get more said "Not known" for a machine that had just homed)."""
    out: dict[int, float] = {20: 0, 21: 0, 22: 1}
    for i, a in enumerate(AXES):
        p = params.axis(a)
        out.update({100 + i: p.steps_per_mm, 110 + i: p.max_rate_mm_min, 120 + i: p.accel_mm_s2,
                    130 + i: p.travel_mm})
    return out


@dataclass(frozen=True)
class ProfileTraj:
    """A look-ahead block profile (controllers.planner.Profile) with Trapezoid's interface:
    `at(t)` = distance along the block t s after it starts, `duration`."""
    p: planner.Profile

    @property
    def duration(self) -> float:
        return self.p.duration

    def at(self, t: float) -> float:
        return self.p.dist_at(t)

    @property
    def v0(self) -> float:
        return self.p.v_entry

    @property
    def v1(self) -> float:
        return self.p.v_exit

    def decel_started(self, t: float) -> bool:
        return t > self.p.t_acc + self.p.t_cruise


@dataclass(frozen=True)
class _Decel:
    """Slowing to a stop from v at acceleration a over d mm (a probe trip): Trapezoid's interface."""
    v: float
    a: float
    d: float

    @property
    def duration(self) -> float:
        return self.v / self.a if self.v > 0 else 0.0

    def at(self, t: float) -> float:
        t = min(max(t, 0.0), self.duration)
        return min(self.d, self.v * t - 0.5 * self.a * t * t)


@dataclass
class Block:
    start: list[float]
    end: list[float]
    feed: float
    t0: float
    traj: Trapezoid  # along the move's length
    length: float
    jog: bool
    line: str = ""
    probe: str = ""  # "38.2".."38.5": a probe cycle (see the module docstring)
    checked: float = 0.0  # probe: time up to which the input has been sampled

    def at(self, t: float) -> list[float]:
        if self.length == 0:
            return list(self.end)
        f = abs(self.traj.at(t - self.t0)) / self.length
        return [a + (b - a) * f for a, b in zip(self.start, self.end)]

    @property
    def t_end(self) -> float:
        return self.t0 + self.traj.duration


class SimGrbl(FakeGrbl):
    simulated = True   # safety.connect_gate: see controllers/firmsim.py

    def __init__(self, params: MachineParams | None = None, seed: int = 0, clock=time.monotonic,
                 lookahead: bool = True, **kw) -> None:
        super().__init__(**kw)
        self.params = params or shapeoko4xl()
        # Grbl's look-ahead (controllers.planner, the planner FirmwareSim uses too). False = every
        # block from rest to rest, the old model (12-41 % slow on recorded jobs): kept as a baseline.
        self.lookahead = lookahead
        self._axes = tuple(planner.AxisLimits(self.params.axis(a).steps_per_mm, self.params.axis(a).max_rate_mm_min,
                                              self.params.axis(a).accel_mm_s2) for a in AXES)
        if "settings" not in kw:  # $$ reports the simulated machine's own planner settings
            self.settings = settings_of(self.params)
        self.clock = clock
        self.drives = {a.name: AxisDrive(a, seed=seed + i) for i, a in enumerate(self.params.axes)}
        self.blocks: list[Block] = []
        self.hold_since: float | None = None
        self.pending: list[tuple[str, bool]] = []  # lines waiting for a planner slot (no ok yet)
        self.feed_ovr = 100
        self.lock = threading.RLock()  # the camera thread reads carriage() while the link writes
        # set to a list to record (line, motor end, carriage) for every finished block: where the
        # tool really stopped (lost motion and all), for checking compensation end to end
        self.trace: list | None = None
        # how long a feed hold reports Hold:1 (still decelerating) before Hold:0. 0 = at once (the
        # default). Above grbl.STOP_WAIT_S it makes STOP reset mid-deceleration: ALARM:3, position
        # lost, as on the real controller (gnea/grbl#413). The simulator's "unclean stop" switch.
        self.hold_decel_s = 0.0
        self.probe = None  # a wired probe input (see the module docstring); None: G38 is refused
        self.probe_waiting: str | None = None  # a probe line waiting for the moves before it to finish
        # the controller's planner and RX sizes (a profile's sim.controller block may set them; the
        # defaults are the Carbide 1.1f build's, see PLANNER_BLOCKS)
        self.planner_blocks = PLANNER_BLOCKS
        self.rx_bytes = 128

    # -- motion
    def _limits(self, deltas: list[float]) -> tuple[float, float]:
        """(accel, max rate) along a move, from the axes it uses (Grbl scales per axis)."""
        L = math.sqrt(sum(d * d for d in deltas))
        acc, rate = math.inf, math.inf
        for a, d in zip(AXES, deltas):
            if d:
                p = self.params.axis(a)
                acc = min(acc, p.accel_mm_s2 * L / abs(d))
                rate = min(rate, p.max_rate_mm_min * L / abs(d))
        return acc, rate

    def _queue(self, line: str, jog: bool) -> None:
        import re
        feed_m = re.search(r"F([\d.]+)", line)
        feed = (float(feed_m.group(1)) if feed_m else 100.0) * self.feed_ovr / 100.0
        start = list(self.blocks[-1].end if self.blocks else self.pos)
        gc = list(self.gc)
        end = list(start)
        absolute = line.startswith("G53")
        for axis, val in re.findall(r"([XYZ])(-?[\d.]+)", line):
            i = AXES.index(axis)
            spm = self.params.axis(axis).steps_per_mm
            old = gc[i]
            gc[i] = float(val) if absolute else gc[i] + float(val)
            end[i] += (round(gc[i] * spm) - round(old * spm)) / spm
        self.gc = gc
        deltas = [b - a for a, b in zip(start, end)]
        L = math.sqrt(sum(d * d for d in deltas))
        acc, rate = self._limits(deltas) if L else (1.0, 1.0)
        now = self.clock()
        t0 = max(now, self.blocks[-1].t_end if self.blocks else now)
        self.blocks.append(Block(start, end, feed, t0, Trapezoid.plan(L, feed, acc, rate), L, jog, line))
        if self.lookahead:
            self._replan(now)

    def _replan(self, now: float) -> None:
        """Grbl's planner after a block is added: the blocks still in the planner (the newest
        PLANNER_BLOCKS) are planned again, the newest to stop, corners at the junction speed. The
        block executing is re-planned only while it has not begun to slow down (its steps up to
        then are the same whatever its exit speed); a block already slowing keeps its plan, and
        the next one enters at the speed it leaves with."""
        if self.hold_since is not None:
            now = self.hold_since  # held: the motion is frozen there
        bl = self.blocks
        first = max(0, len(bl) - self.planner_blocks)
        while first < len(bl) - 1:  # finished blocks (not popped yet) and ones already slowing are fixed
            b = bl[first]
            if b.t_end <= now or (b.t0 <= now and not (isinstance(b.traj, ProfileTraj)
                                                        and not b.traj.decel_started(now - b.t0))):
                first += 1
            else:
                break
        prev = bl[first - 1] if first else None
        if prev is not None and prev.t_end <= now:  # the planner ran dry: this block starts from rest
            v_start, t = 0.0, max(now, prev.t_end)
        elif prev is not None:
            v_start, t = (prev.traj.v1 if isinstance(prev.traj, ProfileTraj) else 0.0), prev.t_end
        else:
            b0 = bl[first]
            running = b0.t0 <= now and isinstance(b0.traj, ProfileTraj)
            v_start, t = (b0.traj.v0 if running else 0.0), b0.t0
        todo = [b for b in bl[first:] if b.length > 0]
        profs = planner.plan(tuple(todo[0].start), [planner.Move(tuple(b.end), b.feed) for b in todo],
                             self._axes, self.params.junction_deviation_mm, v_start=v_start) if todo else []
        if len(profs) != len(todo):  # a block shorter than a step: leave the old plan alone
            return
        it = iter(profs)
        for b in bl[first:]:
            b.t0 = t
            if b.length > 0:
                b.traj = ProfileTraj(next(it))
            t = b.t0 + b.traj.duration

    def _advance(self) -> None:
        now = self.clock()
        if self.hold_since is not None:
            return
        if self.probe_waiting is not None and not self.blocks:
            line, self.probe_waiting = self.probe_waiting, None
            self._probe_start(line)
        if self.blocks and self.blocks[0].probe and self.blocks[0].t0 <= now:
            self._probe_check(now)
        while self.blocks and self.blocks[0].t_end <= now:
            b = self.blocks.pop(0)
            if b.probe:
                self._probe_end(b)
            self.pos = list(b.end)
            for a, v in zip(AXES, b.end):
                self.drives[a].move_to(v, b.feed, b.t_end)
            if self.trace is not None:
                self.trace.append((b.line, tuple(b.end),
                                   tuple(b.end[i] + self.drives[a].carriage(b.t_end) - self.drives[a].motor
                                         for i, a in enumerate(AXES))))
        if self.blocks and self.blocks[0].t0 <= now:
            self.pos = self.blocks[0].at(now)

    # -- probing (Grbl 1.1 mc_probe_cycle; see the module docstring)
    def _probe_wanted(self, kind: str) -> bool:
        """The input state that ends the cycle: contact for G38.2/.3, loss of contact for G38.4/.5."""
        return kind in ("38.2", "38.3")

    def _probe_on(self, p) -> bool:
        return bool(self.probe.contact(*p))

    def _probe_start(self, line: str) -> None:
        import re
        kind = re.search(r"G38\.([2-5])", line).group(0)[1:]
        self.probe.begin()
        if self._probe_on(self.pos) == self._probe_wanted(kind):  # already there: Grbl refuses the cycle
            self.state = "Alarm"
            self.out.put(b"ALARM:4\r\n")
            self.out.put(b"ok\r\n")
            return
        self._queue(re.sub(r"G38\.[2-5]", "G1", line), jog=False)
        b = self.blocks[-1]
        b.probe, b.checked = kind, b.t0

    def _probe_check(self, now: float) -> None:
        """Sample the input along the probe move up to now; at the trip, keep the step position and
        slow to a stop from the speed at the trip."""
        b = self.blocks[0]
        if b.probe.startswith("stop"):
            return
        t, end = max(b.checked, b.t0), min(now, b.t_end)
        want = self._probe_wanted(b.probe)
        while t <= end:
            p = b.at(t)
            if self._probe_on(p) == want:
                trip = [round(v * self.params.axis(a).steps_per_mm) / self.params.axis(a).steps_per_mm
                        for a, v in zip(AXES, p)]
                dt = 1e-3
                v = abs(b.traj.at(t - b.t0 + dt) - b.traj.at(t - b.t0 - dt)) / (2 * dt) if b.length else 0.0
                acc, _ = self._limits([e - s_ for s_, e in zip(b.start, b.end)]) if b.length else (1.0, 1.0)
                d_stop = v * v / (2 * acc) if v > 0 else 0.0
                unit = [(e - s_) / b.length for s_, e in zip(b.start, b.end)] if b.length else [0.0] * 3
                stop = [q + u * d_stop for q, u in zip(p, unit)]
                snapped = [round(v_ * self.params.axis(a).steps_per_mm) / self.params.axis(a).steps_per_mm
                           for a, v_ in zip(AXES, stop)]
                self.blocks[0] = Block(list(p), snapped, b.feed, t, _Decel(v, acc, d_stop), d_stop, False,
                                       b.line, probe="stop" + b.probe, checked=t)
                self.blocks[0].trip = trip  # type: ignore[attr-defined]
                self.gc = list(snapped)
                self.pos = list(p)
                return
            t += PROBE_DT_S
        b.checked = t

    def _probe_end(self, b: Block) -> None:
        """The probe move has finished: tripped (it stopped past the trip) or ran its whole length."""
        tripped = b.probe.startswith("stop")
        at = getattr(b, "trip", None) if tripped else b.end
        prb = ",".join(f"{v:.3f}" for v in at)
        if not tripped and b.probe in ("38.2", "38.4"):
            self.state = "Alarm"
            self.out.put(b"ALARM:5\r\n")
        self.out.put(f"[PRB:{prb}:{1 if tripped else 0}]\r\n".encode())
        self.out.put(b"ok\r\n")

    def carriage(self, axis: str) -> float:
        """Where the tool really is on this axis (mm), lag/overtravel/noise included."""
        with self.lock:
            return self._carriage(axis)

    def _carriage(self, axis: str) -> float:
        self._advance()
        d = self.drives[axis]
        moving = self.blocks and self.blocks[0].t0 <= self.clock()
        i = AXES.index(axis)
        if moving and d.p.follow_lag_s:  # a servo loop: the carriage trails the command by v / Kv
            return self._motor_at(self.clock() - d.p.follow_lag_s)[i]
        return self.pos[i] + (d.carriage(self.clock()) - d.motor if not moving else 0.0)

    def _motor_at(self, t: float) -> list[float]:
        """The commanded (motor) position at time t, within the blocks still held."""
        if not self.blocks or t <= self.blocks[0].t0:
            return list(self.blocks[0].start if self.blocks else self.pos)
        for b in self.blocks:
            if t <= b.t_end:
                return b.at(t)
        return list(self.blocks[-1].end)

    def _extra_axes(self) -> str:
        """Axes past XYZ in the status report (a rotary: simmachine.tooling adds it); none here."""
        return ""

    def _stop_here(self) -> None:
        """Stop at the current position, whole steps (jog cancel / reset)."""
        self._advance()
        snapped = []
        for a, v in zip(AXES, self.pos):
            spm = self.params.axis(a).steps_per_mm
            snapped.append(round(v * spm) / spm)
        self.pos, self.gc, self.blocks, self.pending = snapped, list(snapped), [], []
        for a, v in zip(AXES, snapped):
            self.drives[a].move_to(v, 100.0, self.clock())

    def _release(self) -> None:
        """Lines waiting for a planner slot go in (and get their ok) as blocks finish."""
        self._advance()
        while self.pending and self.planned() < self.planner_blocks:
            line, jog = self.pending.pop(0)
            self._queue(line, jog)
            self.out.put(b"ok\r\n")

    def _prepped(self) -> int:
        """Blocks already wholly in the segment buffer (out of the planner, still to run)."""
        if self.hold_since is not None:
            now = self.hold_since
        else:
            now = self.clock()
        used, n = 0, 0
        for b in self.blocks:
            rem = b.t_end - max(now, b.t0)
            used += max(1, math.ceil(rem / DT_SEGMENT_S - 1e-9))
            if used > SEGMENT_SLOTS:
                break
            n += 1
        return n

    def planned(self) -> int:
        """Blocks holding a planner slot (what Bf: counts down from 15)."""
        return len(self.blocks) - self._prepped()

    def readline(self) -> bytes:
        with self.lock:
            self._release()
        try:  # short wait: a freed planner slot answers its pending line promptly, as on Grbl
            return self.out.get(timeout=0.005)
        except Exception:
            return b""

    # -- protocol
    def _status(self) -> bytes:
        self.pos[1] += self.drift_mm
        self._advance()
        if self.state == "Alarm":
            state = "Alarm"
        elif self.hold_since is not None:
            state = "Hold:1" if self.clock() - self.hold_since < self.hold_decel_s else "Hold:0"
        elif self.blocks:
            state = "Jog" if self.blocks[0].jog else "Run"
        else:
            state = self.state
        x, y, z = self.pos
        pins = "|Pn:P" if self.probe is not None and self._probe_on(self.pos) else ""
        return (f"<{state}|MPos:{x:.3f},{y:.3f},{z:.3f}{self._extra_axes()}|Bf:{self.planner_blocks - self.planned()},{self.rx_bytes}"
                f"|FS:0,0{pins}|Ov:{self.feed_ovr},100,100>\r\n").encode()

    def power_cycle(self, state: str = "Idle") -> None:
        """The board loses power and comes back: motion and planner gone, MPos zero, the banner. Idle with
        homing lock off ($22=0), Alarm with it on."""
        if self.blocks:
            self._stop_here()
        self.hold_since, self.pending, self.feed_ovr, self.probe_waiting = None, [], 100, None
        self.pos[:] = [0.0, 0.0, 0.0]
        self.state = state
        self.out.put(b"\r\nGrbl 1.1f ['$' for help]\r\n")

    def write(self, data: bytes) -> None:
        with self.lock:
            self._write(data)

    def _write(self, data: bytes) -> None:
        if data == b"!":
            self.received.append("!")
            if self.blocks and self.hold_since is None:
                self._advance()
                self.hold_since = self.clock()
            return
        if data == b"~":
            self.received.append("~")
            if self.hold_since is not None:
                dt = self.clock() - self.hold_since
                self.hold_since = None
                for b in self.blocks:
                    b.t0 += dt
            return
        if data == b"\x90" or data in OVR_STEP:
            self.received.append(data.decode("latin-1"))
            self.feed_ovr = 100 if data == b"\x90" else min(200, max(10, self.feed_ovr + OVR_STEP[data]))
            return
        if data == b"\x85":
            self.received.append("\x85")
            if self.blocks and self.blocks[0].jog:
                self._stop_here()
            return
        if data == b"\x18":
            # Grbl 1.1 (mc_reset): a reset while the steppers run aborts the cycle with ALARM:3 and
            # the position is no longer trusted; a reset once stopped (Hold:0, Idle) keeps MPos and
            # comes back Idle (the real Shapeoko, 2026-12-17 session-115539)
            moving = bool(self.blocks) and (self.hold_since is None or self.clock() - self.hold_since < self.hold_decel_s)
            self._stop_here() if self.blocks else None
            self.hold_since, self.pending, self.feed_ovr = None, [], 100  # reset: overrides back to 100 %
            self.probe_waiting = None
            self.received.append("\x18")
            if self.hung:
                return
            if moving:
                self.out.put(b"ALARM:3\r\n")
                self.state = "Alarm"
            self.out.put(b"Grbl 1.1f ['$' for help]\r\n")
            if self.state == "Alarm":
                self.out.put(b"[MSG:'$H'|'$X' to unlock]\r\n")
            return
        if data == b"?":
            super().write(data)
            return
        line = data.decode().strip().upper()
        if self.state != "Alarm" and self.probe is not None and line.startswith(PROBE_LINE):
            self.received.append(line)
            self._advance()
            if self.blocks or self.pending:  # Grbl finishes the moves before a probe cycle first
                self.probe_waiting = line
            else:
                self._probe_start(line)
            return
        if self.state != "Alarm" and line.startswith(MOTION):
            self.received.append(line)
            jog = line.startswith("$J=")
            self._advance()
            if self.pending or self.planned() >= self.planner_blocks:
                self.pending.append((line, jog))  # planner full: no ok until a block finishes
                return
            self._queue(line, jog=jog)
            self.out.put(b"ok\r\n")
            return
        if line == "$H":
            self.blocks, self.hold_since = [], None
        super().write(data)
        if line == "$H":
            for a, v in zip(AXES, self.pos):
                self.drives[a].motor = v
