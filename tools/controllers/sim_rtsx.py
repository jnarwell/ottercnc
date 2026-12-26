"""The stock RealTime CNC RTS-X control (RTS-2 board, RTS-X software) as a simulator: what the
Onefinity Gen 2 Elite ships with ("Redline CNC Controller powered by RealTime CNC").

What it is, and what it is not. RTS-X software and firmware are closed source and the link
between them is not published (docs.realtimecnc.com/system_overview, read 2026-12-25: "RTS-X
software and firmware is closed source"). No third-party sender drives a stock RTS-2: a job
reaches it as a file, loaded on the RTS-X screen, from a USB drive or through the RTS-X web file
manager (docs.realtimecnc.com/software_remote). So this module simulates what the documentation
says the control DOES with a program, not its wire format:

  - the supported G- and M-codes (docs.realtimecnc.com/gcodes), and "Error line N: <message>"
    with the documented messages (docs.realtimecnc.com/troubleshooting, Program Error Codes);
  - the checks before START: homed ("Home machine before starting program."), Idle ("Unable
    to start program.  Machine not ready."), toolpath inside travel ("Out of Bounds", naming
    the axis) (docs.realtimecnc.com/software_run);
  - homing one axis at a time, Z then X then Y then the fourth axis (docs .../gs_homing);
    travel limits apply only once homed (docs .../settings, Travel Limits);
  - E-stop: the program stops and the machine is no longer homed (docs .../troubleshooting);
  - RTS-2 closed-loop motor errors: the machine stops, that axis is not homed, each motor is
    reset by hand, then home again (docs .../troubleshooting, Motor Errors (RTS-2)). Onefinity's
    product page says instead that after a collision the machine "resumes exactly where it left
    off" (onefinitycnc.com/product-page/gen2eliteseries); the control's own manual is followed;
  - PAUSE decelerates to a stop; with "Raise Z and Allow Jogging on Pause" the tool rises and
    the spindle stops, START returns and continues; M0 pauses the same way and shows "M0 Pause"
    with the line's comment (docs .../software_run);
  - feed and spindle overrides 10-200 % (onefinitycnc.com/compare-product);
  - M6 by Tool Change Mode: Disabled ignores it, Manual and Easy ATC need the tool setter
    enabled (docs .../settings, Tool Settings); tool numbers 1-255; spindle speed at most
    24,000 RPM over the Redline VFD (docs .../spindle);
  - nine work offsets, G54-G59.3 (docs .../gcodes, .../specifications).

Coordinates are the RTS-X control's own: each axis gets its Home Position when homed and moves
between Min Travel and Max Travel (docs .../settings). For the Elite the defaults are not
published; `elite_config()` uses home 0 at the front-left-top corner with X and Y travel
positive and Z travel negative, from the docs' own examples (offsets: a work zero "+100mm from
the X home position"; tool settings: a manual tool change position "X=500 Y=0 Z=0 ... near the
front of the machine") and an owner's answer on the Onefinity forum for the original machines ("X home is on
the leftmost position, Y is on the frontmost position, while Z is on the topmost position").
OtterCNC's machine frame homes at 0 with travel negative; `to_otter` / `from_otter` convert.

Motion timing uses controllers.planner (look-ahead, junction deviation). The RTS-X planner is
not published; its settings are only max velocity and acceleration per axis (docs .../settings),
so timing here is an estimate. What this simulator chooses where the docs are silent is marked
SIM CHOICE in the code. Status names other than "Hardware E-Stop" are this module's labels.

Two ways in: the Python API (RtsxSim.load / start / pause / ...), and a transport with the
firmsim shape (write / readline / close / pulse_reset) whose lines are this simulator's own
JSON format ("rtsx-sim/1"), one command or event per line. It stands for a person at the RTS-X
screen, not for any RealTime CNC protocol.

The live alternative: RealTime CNC's RTS-CE (github.com/RealTime-CNC/rts-ce, GPLv3, v1.0.0) is
grblHAL for the same board, a grbl-compatible USB serial port. A machine flashed with it is a
grblHAL controller, simulated by controllers.firmsim (dialect "grblhal").
"""
from __future__ import annotations

import json
import math
import queue
import re
import threading
import time
from dataclasses import dataclass, replace

from controllers.planner import AxisLimits, Move, plan, arc_segments, hold_distance

AXES = "XYZA"
IN = 25.4
PROTOCOL = "rtsx-sim/1"

# simmachine (the one simulator, `gserve --sim onefinity-elite-journeyman`) reads this: the stock RTS-X has
# no serial stream a sender can drive, so this simulator cannot sit on the bench's serial path.
STAND_IN = ("stock RTS-X takes jobs as files (its screen, a USB drive, its web file manager), not a G-code "
            "stream: no sender drives it, so controllers/sim_rtsx.py (RtsxSim: load / start / pause, or its "
            "own JSON-lines channel rtsx-sim/1) cannot sit on the serial path. The bench's motion here runs on "
            "SimGrbl (Grbl 1.1) and is not what an RTS-X does. --sim-option rts-ce fits RealTime CNC's RTS-CE "
            "(grblHAL on the same RTS-2 board), which is a serial stream and is simulated (firmsim grblhal).")

# ---------------------------------------------------------------- documented codes and messages
# docs.realtimecnc.com/gcodes, "Summary of G-Codes" / "Summary of M-Codes" (read 2026-12-25)
G_CODES = ("0", "1", "2", "3", "4", "17", "18", "19", "20", "21", "28", "53", "54", "55", "56", "57",
           "58", "59", "59.1", "59.2", "59.3", "90", "91", "92")
M_CODES = ("0", "2", "30", "3", "4", "5", "6", "7", "8", "9", "64", "65")
WCS = ("54", "55", "56", "57", "58", "59", "59.1", "59.2", "59.3")
# docs.realtimecnc.com/troubleshooting, "Program Error Codes"
E_TRAVEL = "Machine travel exceeded"
E_UNSUPPORTED = "Unsupported GCODE command"
E_NO_FEED = "Undefined feed rate"
E_TOOL = "Invalid tool number"
E_ARC_TARGET = "Invalid arc target"
E_ARC_RADIUS = "Invalid arc radius"
E_ARC_OFFSETS = "Offsets missing in plane"
E_NUMBER = "Invalid number format"
E_NEGATIVE = "Invalid negative value"
E_VALUE = "Value missing"
E_REPEAT = "Word repeated"
E_CONFLICT = "Axis command conflict"
E_NO_AXIS = "No axis words"
E_NOT_READY = "Machine not ready"
E_HOMING = "Homing error"
# docs.realtimecnc.com/software_run and /troubleshooting, "Running Programs"
M_HOME_FIRST = "Home machine before starting program."
M_NOT_READY = "Unable to start program.  Machine not ready."
M_OUT_OF_BOUNDS = "Out of Bounds"
M_MOTOR_ERROR = "Closed-Loop Motor Error Detected"
M_MOTOR_CLEARED = "Closed-Loop Motor Errors Cleared"
M_ESTOP = "Hardware E-Stop"
M_M0 = "M0 Pause"
SPINDLE_MAX_RPM = 24000.0  # docs .../spindle: "The highest speed the controller will command is 24,000 RPM."
OVR_RANGE = (10, 200)  # onefinitycnc.com/compare-product: "Feed Override Yes 10-200%"
TOOL_RANGE = (1, 255)  # docs .../troubleshooting: "Tool numbers must be from 1 to 255."
HOMING_ORDER = "ZXYA"  # docs .../gs_homing: "Z moves up first ... X ... Y ... The fourth axis"

_WORD = re.compile(r"([A-Za-z])\s*([^A-Za-z\s]*)")


@dataclass
class RtsxConfig:
    """One machine's RTS-X Motors tab, plus the General and Tool settings the run depends on."""
    axes: str = "XYZ"
    travel_min: tuple[float, ...] = (0.0, 0.0, -163.0)
    travel_max: tuple[float, ...] = (1245.0, 838.0, 0.0)
    home_position: tuple[float, ...] = (0.0, 0.0, 0.0)
    limits: tuple[AxisLimits, ...] = (AxisLimits(125.0, 15240.0, 300.0), AxisLimits(125.0, 15240.0, 300.0),
                                      AxisLimits(200.0, 5715.0, 150.0))
    step_rate_limit_hz: float = 100_000.0  # docs .../settings: Max Step Rate "over the controller's 100 kHz limit"
    tool_change_mode: str = "disabled"  # disabled | manual | easy_atc
    tool_setter: bool = False
    raise_z_on_pause: bool = False
    power_up_units: str = "mm"
    junction_deviation_mm: float = 0.02  # SIM CHOICE: the RTS-X planner is not published
    arc_tolerance_mm: float = 0.002  # SIM CHOICE
    home_s: float = 0.2  # SIM CHOICE: seconds per axis homed

    def step_rate_ok(self) -> dict[str, bool]:
        """Max Step Rate = steps/mm x max velocity; the RTS-X software flags it above 100 kHz."""
        return {a: lim.steps_per_mm * lim.max_rate_mm_min / 60.0 <= self.step_rate_limit_hz
                for a, lim in zip(self.axes, self.limits)}


def elite_config(travel=(1245.0, 838.0, 163.0), limits: tuple[AxisLimits, ...] | None = None, **kw) -> RtsxConfig:
    """The Onefinity Gen 2 Elite on its RTS-2, in RTS-X coordinates (see the module docstring)."""
    tx, ty, tz = travel
    cfg = RtsxConfig(travel_min=(0.0, 0.0, -tz), travel_max=(tx, ty, 0.0), home_position=(0.0, 0.0, 0.0))
    if limits is not None:
        cfg = replace(cfg, limits=tuple(limits))
    return replace(cfg, **kw)


def config_from_preset(preset: dict, **kw) -> RtsxConfig:
    """An RtsxConfig from a studio-machine-profile file: travels, rates, accelerations, steps."""
    p = preset["profile"]["params"]
    v = lambda k: float(p[k]["value"])  # noqa: E731
    limits = tuple(AxisLimits(v(f"steps_per_mm_{a}"), v(f"max_rate_{a}_mm_min"), v(f"accel_{a}_mm_s2")) for a in "xyz")
    return elite_config((v("travel_x_mm"), v("travel_y_mm"), v("travel_z_mm")), limits, **kw)


def to_otter(p_rtsx, travel_xy=(1245.0, 838.0)):
    """RTS-X machine position (home front-left-top, X/Y positive) -> OtterCNC's frame (home
    back-right-top, travel negative). The axes point the same way; only the zero moves."""
    return (p_rtsx[0] - travel_xy[0], p_rtsx[1] - travel_xy[1], *p_rtsx[2:])


def from_otter(p_otter, travel_xy=(1245.0, 838.0)):
    return (p_otter[0] + travel_xy[0], p_otter[1] + travel_xy[1], *p_otter[2:])


# ---------------------------------------------------------------- program -> operations
class LineError(Exception):
    def __init__(self, msg: str) -> None:
        super().__init__(msg)
        self.msg = msg


@dataclass
class Op:
    kind: str  # move | dwell | pause | spindle | tool | output | coolant | end | error
    line: int
    move: Move | None = None
    seconds: float = 0.0
    text: str = ""
    value: float = 0.0


@dataclass
class Modal:
    motion: str = "0"
    plane: str = "17"
    inches: bool = False
    absolute: bool = True
    wcs: str = "54"
    feed: float | None = None  # mm/min
    spindle_rpm: float = 0.0
    spindle_on: str = "5"
    tool: int = 0


def _strip(line: str) -> tuple[str, str]:
    """Code without comments, and the first comment's text (M0 shows it)."""
    comment = ""
    m = re.search(r"\(([^)]*)\)", line)
    if m:
        comment = m.group(1).strip()
    code = re.sub(r"\([^)]*\)", " ", line)
    if ";" in code:
        if not comment:
            comment = code.split(";", 1)[1].strip()
        code = code.split(";", 1)[0]
    return code.strip(), comment


def parse_words(code: str) -> list[tuple[str, str]]:
    out = []
    pos = 0
    for m in _WORD.finditer(code):
        if code[pos:m.start()].strip():
            raise LineError(E_NUMBER)
        letter, num = m.group(1).upper(), m.group(2)
        if num == "":
            raise LineError(E_VALUE)
        try:
            float(num)
        except ValueError:
            raise LineError(E_NUMBER) from None
        out.append((letter, num))
        pos = m.end()
    if code[pos:].strip():
        raise LineError(E_NUMBER)
    return out


def _code(num: str) -> str:
    v = float(num)
    return str(int(v)) if v == int(v) else f"{v:g}"


class Compiler:
    """Walks a program as the control would, keeping modal state, into operations in machine
    coordinates (mm). Stops at the first line the control would refuse."""

    def __init__(self, cfg: RtsxConfig, start, offsets: dict[str, list[float]], g92: list[float], modal: Modal) -> None:
        self.cfg = cfg
        self.n = len(cfg.axes)
        self.pos = list(start)
        self.offsets = offsets
        self.g92 = g92
        self.m = modal

    def work_origin(self) -> list[float]:
        o = self.offsets[self.m.wcs]
        return [o[i] + self.g92[i] for i in range(self.n)]

    def line(self, text: str, number: int) -> list[Op]:
        code, comment = _strip(text)
        if not code:
            return []
        words = parse_words(code)
        seen: dict[str, str] = {}
        gs, ms = [], []
        for letter, num in words:
            if letter == "G":
                c = _code(num)
                if c not in G_CODES:
                    raise LineError(E_UNSUPPORTED)
                gs.append(c)
            elif letter == "M":
                c = _code(num)
                if c not in M_CODES:
                    raise LineError(E_UNSUPPORTED)
                ms.append(c)
            elif letter in "XYZAFSPTIJKRN":
                if letter in seen:
                    raise LineError(E_REPEAT)
                seen[letter] = num
            else:
                raise LineError(E_UNSUPPORTED)
        m = self.m
        ops: list[Op] = []
        # non-motion modal words first, as G-code orders them
        for g in gs:
            if g in ("17", "18", "19"):
                m.plane = g
            elif g in ("20", "21"):
                m.inches = g == "20"
            elif g in ("90", "91"):
                m.absolute = g == "90"
            elif g in WCS:
                m.wcs = g
        k = IN if m.inches else 1.0
        if "F" in seen:
            f = float(seen["F"])
            if f < 0:
                raise LineError(E_NEGATIVE)
            m.feed = f * k
        if "S" in seen:
            s = float(seen["S"])
            if s < 0:
                raise LineError(E_NEGATIVE)
            m.spindle_rpm = min(s, SPINDLE_MAX_RPM)
            if m.spindle_on in ("3", "4"):
                ops.append(Op("spindle", number, value=m.spindle_rpm, text=m.spindle_on))
        if "T" in seen:
            t = float(seen["T"])
            if t != int(t) or not TOOL_RANGE[0] <= t <= TOOL_RANGE[1]:
                raise LineError(E_TOOL)
        axis_words = {a: float(seen[a]) for a in self.cfg.axes if a in seen}
        motion_gs = [g for g in gs if g in ("0", "1", "2", "3", "28")]
        non_modal = [g for g in gs if g in ("4", "53", "92", "28")]
        if len(motion_gs) > 1 or ("92" in gs and motion_gs):
            raise LineError(E_CONFLICT)
        if "4" in gs:
            if "P" not in seen:
                raise LineError(E_VALUE)
            p = float(seen["P"])
            if p < 0:
                raise LineError(E_NEGATIVE)
            ops.append(Op("dwell", number, seconds=p))  # SIM CHOICE: P in seconds (unit not documented)
        if "92" in gs:
            if not axis_words:
                raise LineError(E_NO_AXIS)  # docs: "At least one coordinate must be specified."
            org = self.work_origin()
            for i, a in enumerate(self.cfg.axes):
                if a in axis_words:
                    # current work position becomes the given value
                    self.g92[i] += (self.pos[i] - org[i]) - axis_words[a] * (k if a != "A" else 1.0)
            axis_words = {}
        for g in motion_gs:
            if g != "28":
                m.motion = g
        if "28" in gs:
            ops.append(self._move(list(self.cfg.home_position), True, number))
        elif axis_words or (m.motion in ("2", "3") and motion_gs):
            if m.motion in ("1", "2", "3") and m.feed is None:
                raise LineError(E_NO_FEED)
            target = list(self.pos)
            if "53" in gs:
                for i, a in enumerate(self.cfg.axes):
                    if a in axis_words:
                        target[i] = axis_words[a] * (k if a != "A" else 1.0)
            else:
                org = self.work_origin()
                for i, a in enumerate(self.cfg.axes):
                    if a in axis_words:
                        v = axis_words[a] * (k if a != "A" else 1.0)
                        target[i] = (org[i] + v) if m.absolute else (self.pos[i] + v)
            if m.motion in ("0", "1"):
                ops.append(self._move(target, m.motion == "0", number))
            else:
                ops.extend(self._arc(target, seen, k, number))
        elif non_modal and "53" in gs:
            raise LineError(E_NO_AXIS)
        for mc in ms:
            if mc in ("3", "4", "5"):
                m.spindle_on = mc
                ops.append(Op("spindle", number, value=m.spindle_rpm if mc != "5" else 0.0, text=mc))
            elif mc in ("7", "8", "9"):
                ops.append(Op("coolant", number, text=mc))
            elif mc in ("64", "65"):
                if "P" not in seen:
                    raise LineError(E_VALUE)
                ops.append(Op("output", number, value=float(seen["P"]), text=mc))
            elif mc == "6":
                t = int(float(seen["T"])) if "T" in seen else m.tool
                if not TOOL_RANGE[0] <= t <= TOOL_RANGE[1]:
                    raise LineError(E_TOOL)
                ops.append(Op("tool", number, value=t))
            elif mc == "0":
                ops.append(Op("pause", number, text=comment))
            elif mc in ("2", "30"):
                ops.append(Op("end", number))
        return ops

    def _move(self, target, rapid: bool, number: int) -> Op:
        mv = Move(tuple(target), self.m.feed or 0.0, rapid=rapid)
        self.pos = list(target)
        return Op("move", number, move=mv)

    def _arc(self, target, seen, k, number) -> list[Op]:
        plane = {"17": (0, 1, "IJ"), "18": (2, 0, "KI"), "19": (1, 2, "JK")}[self.m.plane]
        a0, a1, letters = plane
        s = self.pos
        cw = self.m.motion == "2"
        dx, dy = target[a0] - s[a0], target[a1] - s[a1]
        if "R" in seen:
            r = float(seen["R"]) * k
            d = math.hypot(dx, dy)
            if d == 0 or d > 2 * abs(r) + 1e-6:
                raise LineError(E_ARC_RADIUS)
            h = math.sqrt(max(0.0, r * r - d * d / 4)) / d
            sign = (-1 if cw else 1) * (1 if r > 0 else -1)
            ci = dx / 2 - sign * h * dy
            cj = dy / 2 + sign * h * dx
        else:
            if not any(c in seen for c in letters):
                raise LineError(E_ARC_OFFSETS)
            ci = float(seen.get(letters[0], 0)) * k
            cj = float(seen.get(letters[1], 0)) * k
        r0 = math.hypot(ci, cj)
        r1 = math.hypot(dx - ci, dy - cj)
        if r0 == 0 or abs(r0 - r1) > max(0.005, 0.001 * r0):  # SIM CHOICE: Grbl's arc tolerance
            raise LineError(E_ARC_TARGET)
        c0, c1 = s[a0] + ci, s[a1] + cj
        t0 = math.atan2(s[a1] - c1, s[a0] - c0)
        t1 = math.atan2(target[a1] - c1, target[a0] - c0)
        sweep = t1 - t0
        if cw and sweep >= 0:
            sweep -= 2 * math.pi
        if not cw and sweep <= 0:
            sweep += 2 * math.pi
        n = max(1, arc_segments(r0, sweep, self.cfg.arc_tolerance_mm))
        ops = []
        start = list(s)
        for i in range(1, n + 1):
            f = i / n
            p = [start[j] + (target[j] - start[j]) * f for j in range(self.n)]  # linear axes (helix)
            p[a0] = c0 + r0 * math.cos(t0 + sweep * f)
            p[a1] = c1 + r0 * math.sin(t0 + sweep * f)
            if i == n:
                p = list(target)
            ops.append(self._move(p, False, number))
        return ops


def compile_program(text: str, cfg: RtsxConfig, start, offsets, g92, modal: Modal) -> list[Op]:
    """Operations up to the first refused line, which becomes an 'error' op (the run stops there)."""
    c = Compiler(cfg, start, offsets, list(g92), modal)
    ops: list[Op] = []
    for i, line in enumerate(text.splitlines(), 1):
        try:
            ops.extend(c.line(line, i))
        except LineError as e:
            ops.append(Op("error", i, text=e.msg))
            break
    return ops


def out_of_bounds(ops: list[Op], cfg: RtsxConfig) -> str | None:
    """The first axis a toolpath leaves the travel on, or None."""
    for op in ops:
        if op.kind == "error":
            return None
        if op.kind == "move":
            for i, a in enumerate(cfg.axes):
                v = op.move.target[i]
                if v < cfg.travel_min[i] - 1e-6 or v > cfg.travel_max[i] + 1e-6:
                    return a
    return None


# ---------------------------------------------------------------- the control
@dataclass
class _Batch:
    """Consecutive moves planned together, with their start time."""
    profiles: list
    lines: list[int]
    t0: float
    start: tuple


@dataclass
class _Pause:
    raised: bool = False
    resume_at: tuple | None = None
    spindle: tuple | None = None  # (code, rpm) to restore
    why: str = "pause"


class RtsxSim:
    def __init__(self, cfg: RtsxConfig | None = None, clock=time.monotonic) -> None:
        self.cfg = cfg or elite_config()
        self.clock = clock
        self.lock = threading.RLock()
        n = len(self.cfg.axes)
        self.n = n
        self.pos = [0.0] * n
        self.homed = [False] * n
        self.state = "Idle"
        self.offsets = {w: [0.0] * n for w in WCS}
        self.g92 = [0.0] * n
        self.modal = Modal(inches=self.cfg.power_up_units == "in")
        self.feed_ovr = 100
        self.spindle_ovr = 100
        self.spindle = ("5", 0.0)
        self.coolant: set[str] = set()
        self.outputs: dict[int, bool] = {}
        self.tool = 0
        self.program: str | None = None
        self.ops: list[Op] = []
        self.pc = 0
        self.batch: _Batch | None = None
        self.wait_until = 0.0
        self.pause: _Pause | None = None
        self.motor_errors: set[str] = set()
        self.switch_faults: set[str] = set()
        self.messages: list[str] = []  # what the RTS-X screen shows, in order
        self.error_log: list[str] = []  # "Error line N: message"
        self.events: queue.Queue[dict] = queue.Queue()
        self.line = 0
        self.home_queue: list[str] = []
        self.home_t = 0.0

    # ------------------------------------------------------------ messages
    def _say(self, msg: str, **extra) -> None:
        self.messages.append(msg)
        self.events.put({"event": "message", "text": msg, **extra})

    def _error(self, line: int, msg: str) -> None:
        txt = f"Error line {line}: {msg}"
        self.error_log.append(txt)
        self.events.put({"event": "error", "line": line, "message": msg, "text": txt})

    # ------------------------------------------------------------ program
    def load(self, text: str) -> None:
        with self.lock:
            self._pump()
            if self.state not in ("Idle",):
                self._say(M_NOT_READY)
                return
            self.program = text
            self.events.put({"event": "loaded", "lines": len(text.splitlines())})

    def start(self) -> bool:
        """START: runs the loaded program, or resumes it after a pause."""
        with self.lock:
            self._pump()
            if self.state == "Paused":
                return self._resume()
            if not all(self.homed):
                self._say(M_HOME_FIRST)
                return False
            if self.state != "Idle" or self.program is None:
                self._say(M_NOT_READY)
                return False
            modal = replace(self.modal)
            ops = compile_program(self.program, self.cfg, self.pos, self.offsets, self.g92, modal)
            axis = out_of_bounds(ops, self.cfg)
            if axis:
                self._say(f"{M_OUT_OF_BOUNDS}: {axis}", axis=axis)
                return False
            self.ops, self.pc, self.state = ops, 0, "Running"
            self.events.put({"event": "started"})
            self._step(self.clock())
            return True

    def pause_program(self) -> None:
        """PAUSE: decelerate to a stop (and raise Z / stop the spindle if set)."""
        with self.lock:
            self._pump()
            if self.state != "Running":
                return
            self._hold(self.clock(), "pause")

    def cancel(self) -> None:
        """CANCEL: stops the program (not an emergency stop)."""
        with self.lock:
            self._pump()
            if self.state not in ("Running", "Paused"):
                return
            now = self.clock()
            if self.batch:
                self._advance_to(now)
                self.batch = None
            self._finish("cancelled")

    def abort(self) -> None:
        """ABORT (sidebar): stops all motion immediately."""
        with self.lock:
            now = self.clock()
            if self.batch:
                self.pos = self._pos_at(now)
                self.batch = None
            self.home_queue = []
            if self.state in ("Running", "Paused", "Homing", "MDI"):
                self._finish("aborted")

    def mdi(self, text: str) -> bool:
        """An MDI line (or lines). Travel limits apply once the machine is homed."""
        with self.lock:
            self._pump()
            if self.state != "Idle":
                self._error(0, E_NOT_READY)
                return False
            c = Compiler(self.cfg, self.pos, self.offsets, list(self.g92), replace(self.modal))
            ops: list[Op] = []
            for i, ln in enumerate(text.splitlines(), 1):
                try:
                    ops.extend(c.line(ln, i))
                except LineError as e:
                    self._error(i, e.msg)
                    return False
            if all(self.homed) and out_of_bounds(ops, self.cfg):
                self._error(1, E_TRAVEL)
                return False
            self.g92, self.modal = c.g92, c.m  # modal state and G92 persist, as typed
            self.ops, self.pc, self.state = ops, 0, "MDI"
            self._step(self.clock())
            return True

    def set_override(self, feed: int | None = None, spindle: int | None = None) -> None:
        with self.lock:
            if feed is not None:
                self.feed_ovr = max(OVR_RANGE[0], min(OVR_RANGE[1], int(feed)))
            if spindle is not None:
                self.spindle_ovr = max(OVR_RANGE[0], min(OVR_RANGE[1], int(spindle)))

    def set_work_zero(self, wcs: str = "54", axes: str = "XYZ") -> None:
        """Zero the work position here (the WCS zero buttons)."""
        with self.lock:
            for a in axes:
                i = self.cfg.axes.index(a)
                self.offsets[wcs][i] = self.pos[i]

    # ------------------------------------------------------------ homing
    def home_all(self) -> None:
        with self.lock:
            self._pump()
            if self.state not in ("Idle",):
                self._say(M_NOT_READY)
                return
            order = [a for a in HOMING_ORDER if a in self.cfg.axes]
            self._begin_homing(order)

    def home_axis(self, axis: str) -> None:
        with self.lock:
            self._pump()
            if self.state != "Idle":
                self._say(M_NOT_READY)
                return
            self._begin_homing([axis])

    def _begin_homing(self, order: list[str]) -> None:
        self.state, self.home_queue, self.home_t = "Homing", list(order), self.clock()
        self.events.put({"event": "homing", "axes": "".join(order)})

    def _homing_tick(self, now: float) -> None:
        while self.state == "Homing" and self.home_queue and now >= self.home_t + self.cfg.home_s:
            a = self.home_queue.pop(0)
            i = self.cfg.axes.index(a)
            self.home_t += self.cfg.home_s
            if a in self.motor_errors:  # docs: "an axis with a motor error cannot be homed"
                self._fail_homing(f"Failed to detect {a} home switch", a)
                return
            fault = next((s for s in self.switch_faults if s.rstrip("12") == a), None)
            if fault:  # docs: "For a dual-motor Y axis, the message names the sensor (Y1 or Y2)"
                self._fail_homing(f"Failed to detect {fault} home switch", a)
                return
            self.pos[i] = self.cfg.home_position[i]
            self.homed[i] = True
            self.events.put({"event": "homed", "axis": a})
        if self.state == "Homing" and not self.home_queue:
            self.state = "Idle"

    def _fail_homing(self, msg: str, axis: str) -> None:
        self.home_queue = []
        self.state = "Idle"
        self._say(msg, axis=axis)
        self._error(0, E_HOMING)

    # ------------------------------------------------------------ faults
    def estop(self, pressed: bool = True) -> None:
        """The E-stop cuts motor power; the control sees the motor supply drop."""
        with self.lock:
            now = self.clock()
            if pressed:
                if self.batch:
                    self.pos = self._pos_at(now)
                    self.batch = None
                self.ops, self.pc, self.pause, self.home_queue = [], 0, None, []
                self.homed = [False] * self.n
                self.spindle = ("5", 0.0)
                self.state = M_ESTOP
                self._say(M_ESTOP)
            elif self.state == M_ESTOP:
                self.state = "Idle"
                self.events.put({"event": "estop_released"})

    def motor_error(self, axis: str) -> None:
        """A closed-loop motor stalls, is blocked or reports a fault (RTS-2)."""
        with self.lock:
            now = self.clock()
            self._pump()
            if self.batch:
                self.pos = self._pos_at(now)
                self.batch = None
            self.ops, self.pc, self.pause, self.home_queue = [], 0, None, []
            self.motor_errors.add(axis)
            self.homed[self.cfg.axes.index(axis)] = False
            self.spindle = ("5", 0.0)
            self.state = "Motor Error"
            self._say(M_MOTOR_ERROR, motors={a: ("Error" if a in self.motor_errors else "Ready") for a in self.cfg.axes})

    def reset_motor(self, axis: str) -> None:
        with self.lock:
            self.motor_errors.discard(axis)
            if not self.motor_errors and self.state == "Motor Error":
                self.state = "Idle"
                self._say(M_MOTOR_CLEARED)

    # ------------------------------------------------------------ execution
    def _scaled(self, mv: Move) -> Move:
        if mv.rapid:
            return mv
        return Move(mv.target, mv.feed_mm_min * self.feed_ovr / 100.0, rapid=False)

    def _step(self, now: float) -> None:
        """Run operations until one takes time (a batch of moves, a dwell) or the run stops."""
        while self.state in ("Running", "MDI") and self.batch is None and now >= self.wait_until:
            if self.pc >= len(self.ops):
                self._finish("done")
                return
            op = self.ops[self.pc]
            self.line = op.line
            if op.kind == "move":
                j = self.pc
                moves, lines = [], []
                while j < len(self.ops) and self.ops[j].kind == "move":
                    moves.append(self._scaled(self.ops[j].move))
                    lines.append(self.ops[j].line)
                    j += 1
                profiles = plan(tuple(self.pos), moves, self.cfg.limits, self.cfg.junction_deviation_mm)
                self.batch = _Batch(profiles, lines, max(now, self.wait_until), tuple(self.pos))
                self.pc = j
                return
            self.pc += 1
            if op.kind == "dwell":
                self.wait_until = max(now, self.wait_until) + op.seconds
            elif op.kind == "spindle":
                self.spindle = (op.text, op.value)
            elif op.kind == "coolant":
                if op.text == "9":
                    self.coolant.clear()
                else:
                    self.coolant.add(op.text)
            elif op.kind == "output":
                self.outputs[int(op.value)] = op.text == "64"
            elif op.kind == "tool":
                mode = self.cfg.tool_change_mode
                if mode == "disabled":  # docs: "all tool change commands (M6) ... will be ignored"
                    continue
                if not self.cfg.tool_setter:  # docs: "A tool setter is required"
                    self._error(op.line, E_NOT_READY)
                    self._finish("error")
                    return
                self.tool = int(op.value)
                if mode == "manual":
                    self._hold(now, "tool", text=f"T{self.tool}")
                    return
                self.events.put({"event": "tool", "tool": self.tool, "mode": mode})
            elif op.kind == "pause":
                self._hold(now, "m0", text=op.text)
                return
            elif op.kind == "end":
                self._finish("done")
                return
            elif op.kind == "error":
                self._error(op.line, op.text)
                self._finish("error")
                return

    def _finish(self, why: str) -> None:
        self.state = "Idle"
        self.batch, self.pause, self.ops, self.pc = None, None, [], 0
        self.events.put({"event": "finished", "why": why, "line": self.line})

    def _hold(self, now: float, why: str, text: str = "") -> None:
        """Decelerate along the path to a stop; then Paused."""
        stop_at = None
        if self.batch:
            stop_at = self._stop_point(now)
        self.pause = _Pause(why=why)
        if why == "m0":
            self._say(f"{M_M0}" + (f": {text}" if text else ""))
        elif why == "tool":
            self._say(f"Tool change {text}")  # SIM CHOICE: the manual tool change prompt text is not documented
        self.state = "Paused"
        if stop_at is not None:
            self.pos = list(stop_at)
        self.batch = None
        if self.cfg.raise_z_on_pause and all(self.homed):
            zi = self.cfg.axes.index("Z")
            self.pause.raised = True
            self.pause.resume_at = tuple(self.pos)
            self.pause.spindle = self.spindle
            self.spindle = ("5", 0.0)
            self.pos[zi] = self.cfg.travel_max[zi]
        self.events.put({"event": "paused", "why": why, "line": self.line})

    def _resume(self) -> bool:
        p = self.pause
        if p and p.raised:
            self.pos = list(p.resume_at)
            if p.spindle:
                self.spindle = p.spindle
        self.pause = None
        self.state = "Running"
        # what was left of the interrupted batch runs again from where the machine stopped
        self.events.put({"event": "resumed"})
        self._step(self.clock())
        return True

    def _stop_point(self, now: float):
        """Where the machine stops if a hold begins now: v^2 / 2a further along the path. The
        moves not yet finished are put back in front of the program counter."""
        b = self.batch
        t = now - b.t0
        s_pos = list(b.start)
        idx = 0
        for idx, pr in enumerate(b.profiles):
            if t <= pr.duration:
                break
            t -= pr.duration
        else:
            return list(b.profiles[-1].end) if b.profiles else s_pos
        pr = b.profiles[idx]
        d = pr.dist_at(t)
        v = self._speed(pr, t)
        stop = min(pr.length, d + hold_distance(v, pr.accel)) if pr.accel > 0 else d
        f = stop / pr.length if pr.length else 1.0
        p = [pr.start[i] + (pr.end[i] - pr.start[i]) * f for i in range(self.n)]
        # remaining moves: rest of this one (if any) and the batch's later ones
        rest = []
        if f < 1.0:
            rest.append(Op("move", b.lines[idx], move=Move(tuple(pr.end), self._feed_of(idx), rapid=False)))
        for k in range(idx + 1, len(b.profiles)):
            rest.append(Op("move", b.lines[k], move=Move(tuple(b.profiles[k].end), self._feed_of(k), rapid=False)))
        self.ops[self.pc:self.pc] = rest
        return p

    def _feed_of(self, k: int) -> float:
        # the nominal feed of the k-th move of the current batch: the cruise speed it was planned at
        pr = self.batch.profiles[k]
        return max(1.0, pr.v_cruise * 60.0 * 100.0 / self.feed_ovr)

    @staticmethod
    def _speed(pr, t: float) -> float:
        if t < pr.t_acc:
            return pr.v_entry + pr.accel * t
        if t < pr.t_acc + pr.t_cruise:
            return pr.v_cruise
        return max(0.0, pr.v_cruise - pr.accel * (t - pr.t_acc - pr.t_cruise))

    def _pos_at(self, now: float) -> list[float]:
        b = self.batch
        if not b:
            return list(self.pos)
        t = now - b.t0
        for i, pr in enumerate(b.profiles):
            if t <= pr.duration:
                self.line = b.lines[i]
                d = pr.dist_at(max(0.0, t))
                f = d / pr.length if pr.length else 1.0
                return [pr.start[j] + (pr.end[j] - pr.start[j]) * f for j in range(self.n)]
            t -= pr.duration
        return list(b.profiles[-1].end) if b.profiles else list(self.pos)

    def _advance_to(self, now: float) -> None:
        self.pos = self._pos_at(now)

    def _pump(self) -> None:
        now = self.clock()
        self._homing_tick(now)
        for _ in range(10000):
            if self.batch:
                end = self.batch.t0 + sum(p.duration for p in self.batch.profiles)
                if now < end:
                    self._advance_to(now)
                    return
                self.pos = list(self.batch.profiles[-1].end) if self.batch.profiles else self.pos
                self.wait_until = end
                self.batch = None
            if self.state in ("Running", "MDI"):
                if now < self.wait_until:
                    return
                self._step(now)
                if self.batch is None:
                    return
            else:
                return

    # ------------------------------------------------------------ reading
    def status(self) -> dict:
        with self.lock:
            self._pump()
            org = [self.offsets[self.modal.wcs][i] + self.g92[i] for i in range(self.n)]
            return {
                "state": self.state, "mpos": [round(v, 4) for v in self.pos],
                "wpos": [round(self.pos[i] - org[i], 4) for i in range(self.n)],
                "homed": dict(zip(self.cfg.axes, self.homed)), "wcs": f"G{self.modal.wcs}",
                "feed_ovr": self.feed_ovr, "spindle_ovr": self.spindle_ovr,
                "spindle": {"code": f"M{self.spindle[0]}", "rpm": min(SPINDLE_MAX_RPM, self.spindle[1] * self.spindle_ovr / 100.0)
                            if self.spindle[0] in ("3", "4") else 0.0},
                "tool": self.tool, "line": self.line,
                "motors": {a: ("Error" if a in self.motor_errors else "Ready") for a in self.cfg.axes},
            }

    def wait_until_idle(self, timeout: float = 30.0) -> None:
        end = time.time() + timeout
        while time.time() < end:
            if self.status()["state"] in ("Idle", "Paused", M_ESTOP, "Motor Error"):
                return
            time.sleep(0.005)
        raise TimeoutError("rtsx sim did not stop")

    # ------------------------------------------------------------ transport (rtsx-sim/1, JSON lines)
    _buf = b""

    def write(self, data: bytes) -> None:
        self._buf += data
        while b"\n" in self._buf:
            raw, self._buf = self._buf.split(b"\n", 1)
            if not raw.strip():
                continue
            try:
                cmd = json.loads(raw)
            except ValueError:
                self.events.put({"event": "bad_command", "text": raw.decode(errors="replace")})
                continue
            self._command(cmd)

    def _command(self, c: dict) -> None:
        k = c.get("cmd")
        acts = {
            "hello": lambda: self.events.put({"event": "hello", "protocol": PROTOCOL, "axes": self.cfg.axes}),
            "status": lambda: self.events.put({"event": "status", **self.status()}),
            "load": lambda: self.load(c.get("text", "")),
            "start": self.start, "pause": self.pause_program, "cancel": self.cancel, "abort": self.abort,
            "home": lambda: self.home_axis(c["axis"]) if c.get("axis") else self.home_all(),
            "mdi": lambda: self.mdi(c.get("line", "")),
            "override": lambda: self.set_override(c.get("feed"), c.get("spindle")),
            "estop": lambda: self.estop(bool(c.get("pressed", True))),
            "motor_error": lambda: self.motor_error(c["axis"]), "reset_motor": lambda: self.reset_motor(c["axis"]),
            "zero": lambda: self.set_work_zero(c.get("wcs", "54"), c.get("axes", "XYZ")),
        }
        if k not in acts:
            self.events.put({"event": "bad_command", "text": str(k)})
            return
        acts[k]()

    def readline(self) -> bytes:
        with self.lock:
            self._pump()
        try:
            ev = self.events.get(timeout=0.005)
        except queue.Empty:
            return b""
        return (json.dumps(ev) + "\n").encode()

    def close(self) -> None:
        pass

    def pulse_reset(self) -> None:
        """Power-cycle the controller: not homed, nothing running."""
        with self.lock:
            self.__init__(self.cfg, self.clock)
