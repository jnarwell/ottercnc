"""A Grbl-family controller simulator, one class for Grbl 1.1, grblHAL and FluidNC dialects.

It is a transport (write / readline / close / pulse_reset), so GrblLink, our FamilyLink and
the sim servers all sit on it unchanged. It goes beyond SimGrbl where the firmware projects'
bug trackers show hosts get hurt (docs/prior-art/firmware-failures.md):

  - a character-counted RX buffer: lines wait there until the planner has room; realtime
    bytes bypass it; bytes past its size are lost (Grbl does not NAK);
  - the planner model in planner.py (look-ahead, junction deviation), so timing is real;
  - feed hold decelerates (Hold:1) before it is complete (Hold:0); '~' during Hold:1 is
    dropped, as on Grbl 1.1 (protocol.c: cycle start only acts on a completed hold);
  - reset while moving raises ALARM:3; reset after a completed hold does not (gnea/grbl#413);
  - jog cancel empties the planner; on Grbl 1.1 a $J= still in the RX buffer runs after
    it (gnea/grbl#837);
  - critical alarms (hard/soft limit) answer nothing but reset, on Grbl 1.1 not even '?'
    (gnea/grbl#224, #205);
  - G4 and M-codes wait for the planner to empty, and the state reads Idle during a dwell
    (gnea/grbl#166, bdring/FluidNC#1065);
  - probing (G38.2/.3) with PRB reports and ALARM:4/5; grblHAL tool change (state Tool);
  - per-dialect status lines (grblHAL "Alarm:11", WPos+WCO reporting, Pn:P).
"""
from __future__ import annotations

import math
import queue
import re
import threading
import time
from dataclasses import dataclass, field

from controllers.planner import AxisLimits, Move, Profile, plan, quantize

AXES = "XYZ"
_WORD = re.compile(r"([A-Z])(-?\d*\.?\d+)")


def rapid_rate(start, end, axes) -> float:
    """G0's feed: as fast as the move can go with no axis past its own max rate (Grbl 1.1
    planner.c plan_buffer_line limits the rapid rate by each moving axis's $110-112 over its
    share of the move), so an X-only G0 runs at X's rate, not the slowest axis's."""
    d = [e - s for s, e in zip(start, end)]
    n = sum(v * v for v in d) ** 0.5
    if n <= 0:
        return min(a.max_rate_mm_min for a in axes)
    return min(a.max_rate_mm_min / (abs(v) / n) for a, v in zip(axes, d) if v)

@dataclass
class SimConfig:
    dialect: str = "grbl11"  # grbl11 | grblhal | fluidnc
    axes: tuple[AxisLimits, ...] = (AxisLimits(40.0, 10000.0, 500.0), AxisLimits(40.0, 10000.0, 500.0),
                                    AxisLimits(200.0, 1000.0, 270.0))
    junction_deviation_mm: float = 0.02
    planner_blocks: int = 14  # Carbide's Grbl 1.1f build reports Bf:14 idle (line numbers on)
    rx_bytes: int = 128
    line_chars: int = 80
    travel: tuple[float, ...] = (865.0, 456.0, 95.0)  # homes to 0, travel negative (Shapeoko)
    homing_enabled: bool = True
    soft_limits: bool = True
    report_wpos: bool = False  # $10=0
    report_alarm_substate: bool = True  # grblHAL: "Alarm:<code>"
    status_in_critical: bool = False  # Grbl 1.1: '?' ignored until reset
    status_during_homing: bool = False
    jog_cancel_flushes_rx: bool = False
    home_s: float = 0.2
    probe_at: dict[str, float] = field(default_factory=dict)  # axis -> coordinate of contact


def config_for(dialect: str, **kw) -> SimConfig:
    base = {"grbl11": {},
            "grblhal": dict(planner_blocks=35, rx_bytes=1024, line_chars=257, jog_cancel_flushes_rx=True),
            "fluidnc": dict(planner_blocks=16, rx_bytes=256, line_chars=256, status_in_critical=True,
                            status_during_homing=True, report_alarm_substate=False)}[dialect]
    return SimConfig(dialect=dialect, **{**base, **kw})


BANNER = {"grbl11": "Grbl 1.1f ['$' for help]",
          "grblhal": "GrblHAL 1.1f ['$' or '$HELP' for help]",
          "fluidnc": "Grbl 3.9 [FluidNC v3.9.9 (sim) '$' for help]"}
CRITICAL = {"grbl11": {1, 2}, "grblhal": {1, 2, 10, 17, 20}, "fluidnc": {1, 2, 13, 16}}
RT = {"status": {b"?"}, "hold": {b"!"}, "start": {b"~"}, "reset": {b"\x18"}, "jog_cancel": {b"\x85"}}
TOOL_ACK = b"\xa3"


@dataclass
class _Run:
    """Motion being executed: profiles with absolute start times."""
    profiles: list[Profile]
    t0: list[float]
    jog: bool
    lines: list[str]
    moves: list[Move]  # what each profile was planned from (nominal feed kept for re-planning)


class FirmwareSim:
    simulated = True   # safety.connect_gate: a simulator's refusal does not tell anyone to cut power

    def __init__(self, cfg: SimConfig | None = None, clock=time.monotonic, boot: bool = True) -> None:
        self.cfg = cfg or SimConfig()
        self.clock = clock
        self.lock = threading.RLock()
        self.out: queue.Queue[bytes] = queue.Queue()
        self.received: list[str] = []  # every line parsed and every realtime byte, in order
        self.closed = False
        self.pos = [0.0, 0.0, 0.0]  # motor = reported MPos
        self.phys = [0.0, 0.0, 0.0]  # where the carriage really is (physical(); drawn by the simulator only)
        self._phys_from = [0.0, 0.0, 0.0]
        self._phys_sync = False
        self.wco = [0.0, 0.0, 0.0]
        self.rx = bytearray()
        self.rx_lost = 0
        self.run: _Run | None = None
        self.hold: dict | None = None  # {"t", "s", "v", "a", "t_stop"} along self.run
        self.state = "Idle"
        self.alarm: int | None = None
        self.critical = False
        self.homed = False
        self.feed = 0.0
        self.distance_abs = True
        self.feed_ovr = 100
        self.dwell_until = 0.0
        self.sync_line: str | None = None  # an M-code/G4 waiting for the planner to empty
        self.tool_pending = False
        self.tool_acked = False
        self.reports = 0
        self.pulses = 0
        if boot:
            self._boot(power_up=True)

    # ------------------------------------------------------------ transport
    def write(self, data: bytes) -> None:
        with self.lock:
            for b in data:
                self._byte(bytes([b]))
            self._pump()

    def readline(self) -> bytes:
        with self.lock:
            self._pump()
        try:
            return self.out.get(timeout=0.005)
        except queue.Empty:
            return b""

    def close(self) -> None:
        self.closed = True

    def pulse_reset(self) -> None:
        with self.lock:
            self.pulses += 1
            self.rx.clear()
            self.run, self.hold = None, None
            self._boot(power_up=True)

    # ------------------------------------------------------------ test hooks
    def trigger_hard_limit(self) -> None:
        with self.lock:
            self._advance()
            self.run, self.hold = None, None
            self._alarm(1)

    def wait_until_idle(self, timeout: float = 30.0) -> None:
        end = time.time() + timeout
        while time.time() < end:
            with self.lock:
                self._pump()
                if self.run is None and not self.rx and self.sync_line is None:
                    return
            time.sleep(0.005)
        raise TimeoutError("sim did not go idle")

    # ------------------------------------------------------------ boot / alarms
    def _say(self, s: str) -> None:
        self.out.put((s + "\r\n").encode())

    def _boot(self, power_up: bool) -> None:
        self.feed_ovr, self.sync_line, self.tool_pending, self.dwell_until = 100, None, False, 0.0
        self.distance_abs, self.critical = True, False
        if power_up:
            self.homed, self.alarm = False, None
        was_alarm = self.state == "Alarm" and not power_up
        self._say(BANNER[self.cfg.dialect])
        if self.alarm is not None or was_alarm or (power_up and self.cfg.homing_enabled):
            self.state = "Alarm"
            if self.alarm is None and self.cfg.dialect == "grblhal":
                self.alarm = 11  # homing required
            self._say("[MSG:'$H'|'$X' to unlock]")
        else:
            self.state = "Idle"

    def _alarm(self, code: int) -> None:
        self.state, self.alarm = "Alarm", code
        self._say(f"ALARM:{code}")
        if code in CRITICAL[self.cfg.dialect]:
            self.critical = True
            self._say("[MSG:Reset to continue]")

    # ------------------------------------------------------------ bytes in
    def _byte(self, b: bytes) -> None:
        if b == b"\x18":
            self.received.append("\x18")
            self._reset()
            return
        if self.critical and b != b"?":
            return  # everything but reset (and '?' where answered) is ignored
        if b == b"?":
            self.received.append("?")
            if not self.critical or self.cfg.status_in_critical:
                if self.state != "Home" or self.cfg.status_during_homing:
                    self._say(self._status())
            return
        if b == b"!":
            self.received.append("!")
            self._feed_hold()
            return
        if b == b"~":
            self.received.append("~")
            self._cycle_start()
            return
        if b == b"\x85":
            self.received.append("\x85")
            self._jog_cancel()
            return
        if b == TOOL_ACK and self.cfg.dialect == "grblhal":
            self.received.append("\xa3")
            self.tool_acked = True
            return
        if b in (b"\x90", b"\x91", b"\x92", b"\x93", b"\x94"):
            self.received.append(b.decode("latin-1"))
            step = {b"\x90": None, b"\x91": 10, b"\x92": -10, b"\x93": 1, b"\x94": -1}[b]
            new = 100 if step is None else min(200, max(10, self.feed_ovr + step))
            if new != self.feed_ovr:
                self.feed_ovr = new
                self._replan_now()  # Grbl 1.1: an override acts on the motion already planned
            return
        if b[0] >= 0x80:
            self.received.append(b.decode("latin-1"))
            return  # another realtime command we do not model
        if b == b"\r":
            return
        if len(self.rx) >= self.cfg.rx_bytes:
            self.rx_lost += 1  # overflow: Grbl drops the byte silently
            return
        self.rx += b

    def _reset(self) -> None:
        self._advance()
        moving = (self.run is not None and not (self.hold and self._hold_done())) or self.state == "Home"
        self.pos = list(quantize(tuple(self.pos), self.cfg.axes))
        self.run, self.hold, self.sync_line = None, None, None
        self.rx.clear()
        if self.critical:  # a reset lifts the lock; the alarm itself stays until $X / $H
            self.critical = False
            if self.alarm == 1:
                self.homed = False
        elif moving:  # position likely lost (Grbl: ALARM:3, or :6 during homing)
            self.alarm = 6 if self.state == "Home" else 3
            self.homed = False
            self._say(f"ALARM:{self.alarm}")
            self.state = "Alarm"
        self._boot(power_up=False)

    # ------------------------------------------------------------ motion state
    def _profile_at(self, now: float) -> tuple[int, float] | None:
        """(block index, seconds into it) for a run at `now`, or None when it is over."""
        r = self.run
        for i, (p, t0) in enumerate(zip(r.profiles, r.t0)):
            if now < t0 + p.duration:
                return i, max(0.0, now - t0)
        return None

    def _point(self, i: int, d: float) -> list[float]:
        p = self.run.profiles[i]
        f = 0.0 if p.length == 0 else d / p.length
        return [a + (b - a) * f for a, b in zip(p.start, p.end)]

    def _path_s(self, i: int, d: float) -> float:
        return sum(p.length for p in self.run.profiles[:i]) + d

    def _at_s(self, s: float) -> list[float]:
        for i, p in enumerate(self.run.profiles):
            if s <= p.length or i == len(self.run.profiles) - 1:
                return self._point(i, min(s, p.length))
            s -= p.length
        return list(self.pos)

    def _hold_done(self) -> bool:
        return self.hold is not None and self.clock() >= self.hold["t_stop"]

    def _advance(self) -> None:
        now = self.clock()
        r = self.run
        if r is None:
            return
        if self.hold is not None:
            h = self.hold
            tau = min(now, h["t_stop"]) - h["t"]
            self.pos = self._at_s(h["s"] + h["v"] * tau - 0.5 * h["a"] * tau * tau)
            if h.get("cancel") and now >= h["t_stop"]:  # jog cancel done: Idle, rest dropped
                self.pos = list(quantize(tuple(self.pos), self.cfg.axes))
                self.run, self.hold, self.state = None, None, "Idle"
            return
        at = self._profile_at(now)
        if at is None:
            self.pos = list(r.profiles[-1].end)
            self.run = None
            if self.state in ("Run", "Jog"):
                self.state = "Idle"
            return
        i, t = at
        self.pos = self._point(i, r.profiles[i].dist_at(t))

    def _queued(self) -> int:
        if self.run is None:
            return 0
        now = self.clock() if self.hold is None else self.hold["t"]
        return sum(1 for p, t0 in zip(self.run.profiles, self.run.t0) if t0 + p.duration > now)

    def _enqueue(self, targets: list[tuple[float, ...]], feed: float, jog: bool, line: str) -> None:
        now = self.clock()
        last = tuple(self.run.profiles[-1].end) if self.run else tuple(self.pos)
        moves = []
        for t in targets:
            q = quantize(t, self.cfg.axes)
            if q != quantize(last, self.cfg.axes):  # zero-length blocks are dropped, as on Grbl
                moves.append(Move(q, feed))
                last = q
        if not moves:
            return
        r = self.run
        if r is None:
            profs = self._plan(tuple(self.pos), moves, jog)
            self.run = _Run(profs, self._times(profs, now), jog, [line], moves)
            self.state = "Jog" if jog else "Run"
            return
        at = self._profile_at(now)
        k = at[0] if at else len(r.profiles) - 1
        kept = r.profiles[:k + 1]
        rest = r.moves[k + 1:] + moves
        start_t = r.t0[k] + kept[-1].duration
        profs = self._plan(tuple(kept[-1].end), rest, r.jog, v_start=kept[-1].v_exit)
        self.run = _Run(kept + profs, r.t0[:k + 1] + self._times(profs, max(start_t, now)), r.jog,
                        r.lines + [line], r.moves[:k + 1] + rest)

    def _plan(self, start, moves: list[Move], jog: bool, v_start: float = 0.0) -> list[Profile]:
        k = 1.0 if jog else self.feed_ovr / 100.0
        return plan(start, [Move(m.target, m.feed_mm_min * k, m.rapid) for m in moves], self.cfg.axes,
                    self.cfg.junction_deviation_mm, v_start=v_start)

    def _replan_now(self) -> None:
        """Re-plan what is left of the run from here at the current speed (feed override)."""
        if self.run is None or self.hold is not None or self.run.jog:
            return
        self._advance()
        sv = self._speed_now()
        if sv is None:
            return
        i, _, v = sv
        r = self.run
        rest = r.moves[i:]
        profs = self._plan(tuple(self.pos), rest, False, v_start=v)
        if len(profs) != len(rest):  # the current block was all but done: leave it
            return
        now = self.clock()
        self.run = _Run(r.profiles[:i] + profs, r.t0[:i] + self._times(profs, now), r.jog, r.lines,
                        r.moves[:i] + rest)

    @staticmethod
    def _times(profs: list[Profile], t: float) -> list[float]:
        out = []
        for p in profs:
            out.append(t)
            t += p.duration
        return out

    # ------------------------------------------------------------ realtime actions
    def _speed_now(self) -> tuple[int, float, float] | None:
        at = self._profile_at(self.clock())
        if at is None:
            return None
        i, t = at
        p = self.run.profiles[i]
        if t <= p.t_acc:
            v = p.v_entry + p.accel * t
        elif t <= p.t_acc + p.t_cruise:
            v = p.v_cruise
        else:
            v = max(0.0, p.v_cruise - p.accel * (t - p.t_acc - p.t_cruise))
        return i, t, v

    def _feed_hold(self) -> None:
        if self.run is None or self.hold is not None or self.state not in ("Run", "Jog"):
            return
        self._advance()
        sv = self._speed_now()
        if sv is None:
            return
        i, t, v = sv
        a = self.run.profiles[i].accel
        total = sum(p.length for p in self.run.profiles)
        s = self._path_s(i, self.run.profiles[i].dist_at(t))
        v = min(v, math.sqrt(max(0.0, 2 * a * (total - s))))  # cannot overshoot the path end
        self.hold = {"t": self.clock(), "s": s, "v": v, "a": a, "t_stop": self.clock() + v / a}
        if self.state == "Jog":
            self.hold["jog"] = True
        self.state = "Hold"

    def _cycle_start(self) -> None:
        if self.tool_pending:
            if self.cfg.dialect == "grblhal" and not self.tool_acked:
                return
            self.tool_pending, self.state = False, "Idle"
            self._ok_sync()
            return
        if self.hold is None or not self._hold_done():
            return  # dropped: only a completed hold resumes
        self._advance()
        r = self.run
        stop = list(self.pos)
        s_stop = self.hold["s"] + self.hold["v"] ** 2 / (2 * self.hold["a"])
        remaining, acc = [], 0.0
        for p, mv in zip(r.profiles, r.moves):
            acc += p.length
            if acc > s_stop + 1e-9:
                remaining.append(mv)
        self.hold, self.run = None, None
        self.pos = stop
        if remaining:
            profs = self._plan(tuple(stop), remaining, r.jog)
            self.run = _Run(profs, self._times(profs, self.clock()), r.jog, r.lines, remaining)
            self.state = "Jog" if r.jog else "Run"
        else:
            self.state = "Idle"

    def _jog_cancel(self) -> None:
        if self.state != "Jog" and not (self.hold and self.hold.get("jog")):
            return  # only acts on a jog (interface.md)
        if self.hold is None:
            self._feed_hold()
        if self.hold is not None:  # decelerate (state stays Jog), then drop the rest: _advance
            self.hold["cancel"] = True
            self.state = "Jog"
            self._advance()
        if self.cfg.jog_cancel_flushes_rx:
            self.rx.clear()

    # ------------------------------------------------------------ the parser loop
    def _pump(self) -> None:
        self._advance()
        now = self.clock()
        if self.critical or (self.hold is not None and self.hold.get("cancel")):
            return
        if self.sync_line is not None:
            if self.run is None and now >= self.dwell_until:
                self.sync_line = None
                if self.state == "Home":
                    self.state = "Idle"
                self._say("ok")
            else:
                return
        while b"\n" in self.rx and not self.tool_pending:
            if now < self.dwell_until:
                return
            if self._queued() >= self.cfg.planner_blocks:
                return  # planner full: the line waits in the RX buffer, no ok yet
            raw, _, rest = bytes(self.rx).partition(b"\n")
            self.rx = bytearray(rest)
            self._line(raw.decode(errors="replace").strip())
            if self.sync_line is not None or self.tool_pending:
                return

    def _ok_sync(self) -> None:
        self._say("ok")

    def _line(self, s: str) -> None:
        if not s:
            self._say("ok")
            return
        self.received.append(s)
        up = s.upper().replace(" ", "")
        if len(s) + 1 > self.cfg.line_chars:
            self._say("error:11")
            return
        if up.startswith("$"):
            self._dollar(up)
            return
        if self.state == "Alarm":
            self._say("error:9")
            return
        if self.state == "Jog":
            self._say("error:9")  # G-code locked out while jogging
            return
        self._gcode(up, jog=False)

    def _dollar(self, up: str) -> None:
        busy = self.state not in ("Idle", "Alarm")
        if up.startswith("$J="):
            if self.state not in ("Idle", "Jog"):
                self._say("error:8" if self.state != "Alarm" else "error:9")
                return
            self._gcode(up[3:], jog=True)
            return
        if busy:
            self._say("error:8")
            return
        if up == "$X":
            if self.state == "Alarm":
                self._say("[MSG:Caution: Unlocked]")
            self.state, self.alarm = "Idle", None
            self._say("ok")
        elif up.startswith("$H"):
            self._home()
        elif up == "$I":
            self._info()
        elif up in ("$$", "$#", "$G", "$CD", "$PINS"):
            self._say("ok")
        else:
            self._say("ok")

    def _home(self) -> None:
        if not self.cfg.homing_enabled:
            self._say("error:5")
            return
        self.state = "Home"
        self.dwell_until = self.clock() + self.cfg.home_s
        self.pos = [-3.0 if i < 2 else -1.0 for i in range(3)]
        self.homed, self.alarm = True, None
        self._phys_sync = True
        self.sync_line = "$H"

    def _info(self) -> None:
        d = self.cfg.dialect
        if d == "grblhal":
            for s in ("[VER:1.1f.20261215:]", f"[OPT:VNMSL,{self.cfg.planner_blocks},{self.cfg.rx_bytes},3,0]",
                      "[AXS:3:XYZ]", "[NEWOPT:ENUMS,RT+,HOME,TC,ES,SED]", "[FIRMWARE:grblHAL]",
                      "[DRIVER:sim]", "[BOARD:sim]"):
                self._say(s)
        elif d == "fluidnc":
            self._say("[VER:3.9 FluidNC v3.9.9 (sim):]")
            self._say("[OPT:PHS]")
        else:
            self._say("[VER:1.1f.20170131:]")
            self._say(f"[OPT:VNZ,{self.cfg.planner_blocks},{self.cfg.rx_bytes}]")
        self._say("ok")

    def _gcode(self, up: str, jog: bool) -> None:
        words = _WORD.findall(up)
        g = [float(v) for k, v in words if k == "G"]
        m = [int(float(v)) for k, v in words if k == "M"]
        vals = {k: float(v) for k, v in words if k not in "GMN"}
        if any(k not in "XYZFSTP" for k in vals):
            self._say("error:20")
            return
        absolute = self.distance_abs
        if 91.0 in g:
            absolute = False
            if not jog:
                self.distance_abs = False
        if 90.0 in g:
            absolute = True
            if not jog:
                self.distance_abs = True
        if "F" in vals:
            if not jog:
                self.feed = vals["F"]
        feed = vals.get("F", self.feed)
        if 4.0 in g:
            self.sync_line = up
            self.dwell_until = self.clock() + vals.get("P", 0.0)
            self.state = "Idle" if self.run is None else self.state
            return
        if m:
            if 6 in m and self.cfg.dialect == "grblhal":
                self.tool_pending, self.tool_acked, self.state = True, False, "Tool"
                return
            self.sync_line = up  # M-codes wait for the planner to empty (gnea/grbl#734)
            return
        axes = {k: v for k, v in vals.items() if k in AXES}
        if 38.2 in g or 38.3 in g:
            self._probe(axes, feed, absolute, g)
            return
        if not axes:
            self._say("ok")
            return
        if feed <= 0 and 0.0 not in g:
            self._say("error:22")
            return
        last = list(self.run.profiles[-1].end) if self.run else list(self.pos)
        target = list(last)
        g53 = 53.0 in g
        for k, v in axes.items():
            i = AXES.index(k)
            if g53:
                target[i] = v
            elif absolute:
                target[i] = v + self.wco[i]
            else:
                target[i] = last[i] + v
        if self.homed and self.cfg.soft_limits and not self._inside(target):
            if jog:
                self._say("error:15")
            else:
                self._advance()
                self.run, self.hold = None, None
                self._alarm(2)
            return
        rapid_feed = rapid_rate(last, target, self.cfg.axes)
        self._enqueue([tuple(target)], rapid_feed if 0.0 in g else feed, jog, up)
        self._say("ok")

    # SIM CHOICE, not measured on any machine: the carriage can go this far past the home switch and
    # past the far end of the published travel before it meets the frame.
    MECH_OVER_MM = 2.0

    def physical(self) -> list[float]:
        """Where the carriage really is. It follows MPos until a move runs it into the frame; there it
        stops and the steps are lost, while MPos keeps counting (as Grbl does: it cannot know). Homing
        finds the carriage again. The simulator draws this; MPos stays what every check uses."""
        with self.lock:
            self._advance()
            self._track_phys()
            return list(self.phys)

    def _track_phys(self) -> None:
        # sampled at each status report and each read: a move that leaves the frame and comes back
        # between two samples is caught at its sampled ends only
        if self._phys_sync:   # homed: carriage and count agree again (after any subclass's own home position)
            self.phys, self._phys_from, self._phys_sync = list(self.pos[:3]), list(self.pos[:3]), False
            return
        for i, t in enumerate(self.cfg.travel[:3]):
            d = self.pos[i] - self._phys_from[i]
            self.phys[i] = min(self.MECH_OVER_MM, max(-t - self.MECH_OVER_MM, self.phys[i] + d))
        self._phys_from = list(self.pos[:3])

    def _inside(self, p: list[float]) -> bool:
        return all(-t <= v <= 0.0 for v, t in zip(p, self.cfg.travel))

    def _probe(self, axes: dict, feed: float, absolute: bool, g: list[float]) -> None:
        if self.run is not None:
            self.sync_line = None  # simplification: probe only from rest
        target = list(self.pos)
        for k, v in axes.items():
            i = AXES.index(k)
            target[i] = v if absolute else self.pos[i] + v
        contact = None
        for k, c in self.cfg.probe_at.items():
            i = AXES.index(k)
            lo, hi = sorted((self.pos[i], target[i]))
            if abs(self.pos[i] - c) < 1e-9:
                self._alarm(4)
                return
            if lo <= c <= hi:
                f = (c - self.pos[i]) / (target[i] - self.pos[i])
                contact = [a + (b - a) * f for a, b in zip(self.pos, target)]
        stop = contact or target
        self.pos = list(quantize(tuple(stop), self.cfg.axes))
        prb = ",".join(f"{v:.3f}" for v in self.pos)
        self._say(f"[PRB:{prb}:{1 if contact else 0}]")
        if contact is None and 38.2 in g:
            self._alarm(5)
            return
        self._say("ok")

    # ------------------------------------------------------------ status
    def _status(self) -> str:
        self._advance()
        self._track_phys()
        st = self.state
        if st == "Hold":
            st = f"Hold:{0 if self._hold_done() else 1}"
        elif st == "Alarm" and self.cfg.report_alarm_substate and self.alarm is not None \
                and self.cfg.dialect == "grblhal":
            st = f"Alarm:{self.alarm}"
        x = [f"{v:.3f}" for v in self.pos]
        self.reports += 1
        if self.cfg.report_wpos:
            w = [f"{p - o:.3f}" for p, o in zip(self.pos, self.wco)]
            parts = [st, "WPos:" + ",".join(w)]
        else:
            parts = [st, "MPos:" + ",".join(x)]
        parts.append(f"Bf:{self.cfg.planner_blocks - self._queued()},{self.cfg.rx_bytes - len(self.rx)}")
        parts.append(f"FS:{0 if self.run is None else round(self.feed)},0")
        pins = "P" if any(abs(self.pos[AXES.index(k)] - c) < 1e-9 for k, c in self.cfg.probe_at.items()) else ""
        if pins:
            parts.append(f"Pn:{pins}")
        if self.reports % 10 == 1:
            parts.append("WCO:" + ",".join(f"{v:.3f}" for v in self.wco))
        elif self.reports % 10 == 2:
            parts.append(f"Ov:{self.feed_ovr},100,100")
        return "<" + "|".join(parts) + ">"
