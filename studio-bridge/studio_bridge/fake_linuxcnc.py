"""A fake of LinuxCNC's `linuxcnc` Python module, for tests and for `studio-bridge serve --fake`.

Written from the documented API (docs/src/config/python-interface.adoc, GFDL): the three
channels (stat / command / error_channel), the `linuxcnc.error` exception, and the stat
attributes and command methods the bridge uses, with the documented meanings:
  - stat attributes change only on poll() (the real stat is a snapshot);
  - positions are in machine units (inch on an inch config), 9-tuples XYZABCUVW;
  - stat.linear_units is machine units per mm (1/25.4 on an inch machine);
  - joint[i] dicts carry ferror_current / ferror_highmark / homed / homing / min/max limits;
  - stat() raises linuxcnc.error while LinuxCNC is not running (the real one fails to attach to
    the status buffer), so the bridge's "LinuxCNC down" path is exercised;
  - error_channel().poll() -> None or (kind, text).

Constant VALUES here are illustrative only: the bridge always uses the names (lc.STATE_ON), never
numbers, so a mismatch with a real build cannot change its behaviour.

The machine behind the fake is a `World` built from a real-format INI: joints, axes (trivkins
coordinates incl. gantry duplicates), units, limits, homing, MDI and programs (a small G-code
subset: G0/G1/G20/G21/G90/G91/F/M2/M30, axis words), jog, overrides, E-stop/abort, and a
following-error model (closed loop when the config has encoders, ~0 for open-loop steppers).
"""
from __future__ import annotations

import math
import os
import re
import threading
import time
from collections import deque
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

from .ini import Ini
from .machine import AXIS_LETTERS, describe

STATE_ESTOP, STATE_ESTOP_RESET, STATE_OFF, STATE_ON = 1, 2, 3, 4
MODE_MANUAL, MODE_AUTO, MODE_MDI = 1, 2, 3
INTERP_IDLE, INTERP_READING, INTERP_PAUSED, INTERP_WAITING = 1, 2, 3, 4
EXEC_ERROR, EXEC_DONE, EXEC_WAITING_FOR_MOTION = 1, 2, 3
AUTO_RUN, AUTO_PAUSE, AUTO_RESUME, AUTO_STEP = 0, 1, 2, 3
JOG_STOP, JOG_CONTINUOUS, JOG_INCREMENT = 0, 1, 2
NML_ERROR, NML_TEXT, NML_DISPLAY = 1, 2, 3
OPERATOR_ERROR, OPERATOR_TEXT, OPERATOR_DISPLAY = 11, 12, 13
RCS_DONE, RCS_EXEC, RCS_ERROR = 1, 2, 3
KINEMATICS_IDENTITY, KINEMATICS_FORWARD_ONLY, KINEMATICS_INVERSE_ONLY, KINEMATICS_BOTH = 1, 2, 3, 4

_WORD = re.compile(r"([A-Za-z])\s*([-+]?\d*\.?\d+)")


class error(Exception):  # noqa: N801 - the documented name is linuxcnc.error
    pass


class World:
    """The simulated controller. Thread-safe; time comes from `clock`."""

    def __init__(self, ini_path: str, clock: Callable[[], float] = time.monotonic,
                 closed_loop: Optional[bool] = None, version: str = "2.9.4") -> None:
        self.lock = threading.RLock()
        self.clock = clock
        self.ini = Ini.read(ini_path)
        self.desc = describe(self.ini)
        self.version = version
        self.running = True
        k = self.desc["units"]["mm_per_unit"]
        self.k = k
        self.axes = list(self.desc["axes"])
        self.joint_axis = self.desc["kinematics"]["joint_axis"]
        self.nj = len(self.joint_axis)
        if closed_loop is None:
            closed_loop = bool(self.desc["hardware"]["encoders_in_hal"])
        self.closed_loop = closed_loop
        self.reset_state()

    # ---- state
    def _lim(self, a: str) -> Tuple[float, float, float, float]:
        ax = self.desc["axes"][a]
        kk = 1.0 if ax["rotary"] else self.k
        lo = (ax["min_limit"] if ax["min_limit"] is not None else -1e9) / kk
        hi = (ax["max_limit"] if ax["max_limit"] is not None else 1e9) / kk
        v = (ax["max_velocity"] or 50.0) / kk
        acc = (ax["max_acceleration"] or 500.0) / kk
        return lo, hi, v, acc

    def reset_state(self) -> None:
        with self.lock:
            self.estop = True
            self.task_state = STATE_ESTOP
            self.task_mode = MODE_MANUAL
            self.interp_state = INTERP_IDLE
            self.exec_state = EXEC_DONE
            self.paused = False
            self.homed = [0] * self.nj
            self.homing_until: Dict[int, float] = {}
            self.pos = {a: 0.0 for a in self.axes}
            self.vel = {a: 0.0 for a in self.axes}
            self.skew = {j: 0.0 for j in range(self.nj)}
            self.queue: Deque[Tuple[Dict[str, float], float, int]] = deque()
            self.jog: Dict[str, float] = {}
            self.jog_target: Dict[str, float] = {}
            self.feedrate = 1.0
            self.rapidrate = 1.0
            self.maxvel_units = self.desc["traj"].get("max_linear_velocity") or 100.0
            self.maxvel_units /= self.k
            self.spindle = {"speed": 0.0, "direction": 0, "enabled": 0, "override": 1.0}
            self.program: List[str] = []
            self.program_path = ""
            self.current_line = 0
            self.motion_line = 0
            self.program_units = 1 if self.desc["units"]["machine"] == "inch" else 2
            self.absolute = True
            self.feed_units_min = 100.0
            self.errors: Deque[Tuple[int, str]] = deque(maxlen=200)
            self.g5x = {a: 0.0 for a in self.axes}
            self.g92 = {a: 0.0 for a in self.axes}
            self.tool_offset = {a: 0.0 for a in self.axes}
            self.ferror = [0.0] * self.nj
            self.ferror_high = [0.0] * self.nj
            self.last_t = self.clock()
            self.hal = {"spindle.0.speed-in": 0.0}
            self.adaptive_feed = 1.0

    def stop_motion(self) -> None:
        self.queue.clear()
        self.jog.clear()
        self.jog_target.clear()
        self.vel = {a: 0.0 for a in self.axes}
        self.interp_state = INTERP_IDLE
        self.paused = False

    # ---- time step
    def advance(self) -> None:
        with self.lock:
            now = self.clock()
            dt = max(0.0, min(now - self.last_t, 0.5))
            self.last_t = now
            for j, until in list(self.homing_until.items()):
                if now >= until:
                    del self.homing_until[j]
                    self.homed[j] = 1
                    a = self.joint_axis[j]
                    if a:
                        h = self.desc["joints"][j]["home"]
                        self.pos[a] = (h or 0.0) / (1.0 if a in "ABC" else self.k)
            if self.task_state != STATE_ON or dt == 0:
                self.vel = {a: 0.0 for a in self.axes}
                return
            moved = {a: 0.0 for a in self.axes}
            if self.jog:
                for a, v in self.jog.items():
                    lo, hi, vmax, _ = self._lim(a)
                    step = max(-vmax, min(vmax, v)) * dt
                    tgt = self.jog_target.get(a)
                    if tgt is not None and abs(tgt - self.pos[a]) <= abs(step):
                        step = tgt - self.pos[a]
                        self.jog_target.pop(a)
                        self.jog[a] = 0.0
                    np_ = self.pos[a] + step
                    if all(self.homed) and not lo <= np_ <= hi:
                        np_ = min(max(np_, lo), hi)
                    moved[a] = np_ - self.pos[a]
                    self.pos[a] = np_
                self.jog = {a: v for a, v in self.jog.items() if v != 0.0}
            elif self.queue and not self.paused:
                tgt, vel, line = self.queue[0]
                self.motion_line = line
                d = {a: tgt.get(a, self.pos[a]) - self.pos[a] for a in self.axes}
                dist = math.sqrt(sum(x * x for x in d.values()))
                v = min(vel * self.feedrate * self.adaptive_feed, self.maxvel_units)
                step = v * dt
                if dist <= step or dist < 1e-9:
                    for a in self.axes:
                        moved[a] = d[a]
                        self.pos[a] = tgt.get(a, self.pos[a])
                    self.queue.popleft()
                else:
                    for a in self.axes:
                        moved[a] = d[a] * step / dist
                        self.pos[a] += moved[a]
            if not self.queue and not self.jog and self.interp_state == INTERP_READING:
                if self.task_mode == MODE_AUTO and self.current_line < len(self.program):
                    self._feed_program()
                if not self.queue:
                    self.interp_state = INTERP_IDLE
            self.vel = {a: moved[a] / dt for a in self.axes}
            for j, a in enumerate(self.joint_axis):
                if a is None:
                    continue
                if self.closed_loop:
                    v = self.vel[a]
                    e = 0.0004 * v + (0.0006 if v > 1e-6 else -0.0006 if v < -1e-6 else 0.0) / self.k
                    e += 0.00002 * math.sin(2 * math.pi * 21.0 * now) / self.k
                    if j and self.joint_axis.count(a) > 1:
                        e *= 1.07
                else:
                    e = 0.0
                self.ferror[j] = e
                self.ferror_high[j] = max(self.ferror_high[j], abs(e))
            self.hal["spindle.0.speed-in"] = self.spindle["speed"] * self.spindle["direction"] / 60.0

    # ---- interpreter (tiny subset)
    def parse_line(self, line: str, lineno: int) -> Optional[str]:
        """Queue the motion of one G-code line; return an error message or None."""
        s = line.split(";")[0]
        s = re.sub(r"\(.*?\)", "", s).strip().upper()
        if not s:
            return None
        words = [(w, float(n)) for w, n in _WORD.findall(s)]
        motion = None
        tgt: Dict[str, float] = {}
        for w, n in words:
            if w == "G":
                if n in (0, 1):
                    motion = int(n)
                elif n == 20:
                    self.program_units = 1
                elif n == 21:
                    self.program_units = 2
                elif n == 90:
                    self.absolute = True
                elif n == 91:
                    self.absolute = False
            elif w == "F":
                self.feed_units_min = n
            elif w == "M" and n in (2, 30):
                self.current_line = len(self.program)
                return None
            elif w == "S":
                self.spindle["speed"] = n
            elif w == "M" and n in (3, 4, 5):
                self.spindle["direction"] = {3: 1, 4: -1, 5: 0}[int(n)]
                self.spindle["enabled"] = int(n != 5)
            elif w in AXIS_LETTERS and w in self.axes:
                tgt[w] = n
        if not tgt:
            return None
        # program units -> machine units
        mu_mm = self.k
        pu_mm = 25.4 if self.program_units == 1 else 1.0
        out = {}
        for a, v in tgt.items():
            f = 1.0 if a in "ABC" else pu_mm / mu_mm
            v = v * f
            mach = v + self.g5x[a] + self.g92[a] + self.tool_offset[a] if self.absolute else self.pos[a] + v
            lo, hi, _, _ = self._lim(a)
            if not lo - 1e-9 <= mach <= hi + 1e-9:
                return f"Move on line {lineno} would exceed {a}'s soft limit"
            out[a] = mach
        if motion is None:
            motion = 1
        vel = (min(self._lim(a)[2] for a in out) if motion == 0
               else self.feed_units_min * (pu_mm / mu_mm) / 60.0)
        self.queue.append((out, vel, lineno))
        return None

    def _feed_program(self) -> None:
        while self.current_line < len(self.program) and not self.queue:
            n = self.current_line
            self.current_line += 1
            err = self.parse_line(self.program[n], n + 1)
            if err:
                self.errors.append((OPERATOR_ERROR, err))
                self.stop_motion()
                return

    # ---- outside events (tests)
    def press_estop(self) -> None:
        with self.lock:
            self.estop = True
            self.task_state = STATE_ESTOP
            self.stop_motion()
            self.errors.append((OPERATOR_TEXT, "External E-stop"))

    def operator_sets_feed(self, f: float) -> None:
        with self.lock:
            self.feedrate = f

    def power_on_and_home(self) -> None:
        """What an operator does at the machine: release E-stop, machine on, home all."""
        with self.lock:
            self.estop = False
            self.task_state = STATE_ON
            for j in range(self.nj):
                self.homed[j] = 1
                a = self.joint_axis[j]
                if a:
                    h = self.desc["joints"][j]["home"]
                    self.pos[a] = (h or 0.0) / (1.0 if a in "ABC" else self.k)


class FakeLinuxCNC:
    """Module-shaped object: fake = FakeLinuxCNC(World(ini)); fake.stat(), fake.command(), ..."""

    error = error

    def __init__(self, world: World) -> None:
        self.world = world
        self.version = world.version
        for name, val in globals().items():
            if name.isupper() and isinstance(val, int):
                setattr(self, name, val)
        self.calls: List[Tuple[str, tuple]] = []
        self.command_opened = 0  # tests: watch level must leave this at 0

    def _alive(self) -> None:
        if not self.world.running:
            raise error("emcStatusBuffer invalid err=3")

    def stat(self) -> "Stat":
        self._alive()
        return Stat(self)

    def command(self) -> "Command":
        self._alive()
        self.command_opened += 1
        return Command(self)

    def error_channel(self) -> "ErrorChannel":
        self._alive()
        return ErrorChannel(self)

    def hal_get(self, pin: str) -> Any:
        with self.world.lock:
            if pin not in self.world.hal:
                raise KeyError(pin)
            return self.world.hal[pin]


def _nine(d: Dict[str, float]) -> Tuple[float, ...]:
    return tuple(float(d.get(a, 0.0)) for a in AXIS_LETTERS)


class Stat:
    def __init__(self, m: FakeLinuxCNC) -> None:
        self._m = m

    def poll(self) -> None:
        m = self._m
        m._alive()
        w = m.world
        w.advance()
        with w.lock:
            desc = w.desc
            self.ini_filename = w.ini.path
            self.estop = int(w.estop)
            self.task_state, self.task_mode = w.task_state, w.task_mode
            self.interp_state, self.exec_state = w.interp_state, w.exec_state
            self.state = RCS_DONE
            self.paused = w.paused
            self.task_paused = int(w.paused)
            self.enabled = w.task_state == STATE_ON
            moving = any(abs(v) > 1e-9 for v in w.vel.values()) or bool(w.queue) or bool(w.jog)
            self.inpos = not moving
            self.queue = len(w.queue)
            self.queue_full = False
            self.axis_mask = sum(1 << AXIS_LETTERS.index(a) for a in w.axes)
            self.joints = w.nj
            self.kinematics_type = KINEMATICS_IDENTITY if desc["kinematics"]["trivial"] else KINEMATICS_BOTH
            self.linear_units = 1.0 / w.k
            self.angular_units = 1.0
            self.program_units = w.program_units
            self.cycle_time = (desc["traj"].get("servo_period_ns") or 1_000_000) / 1e9
            self.max_velocity = w.maxvel_units
            self.max_acceleration = (desc["traj"].get("max_linear_acceleration") or 500.0) / w.k
            self.spindles = len(desc["spindles"])
            pos = _nine(w.pos)
            self.position = pos
            jp = []
            for j, a in enumerate(w.joint_axis):
                jp.append(w.pos.get(a, 0.0) if a else 0.0)
            self.joint_position = tuple(jp)
            self.joint_actual_position = tuple(p - e for p, e in zip(jp, w.ferror))
            act = dict(w.pos)
            for j, a in enumerate(w.joint_axis):
                if a and w.joint_axis.index(a) == j:
                    act[a] = w.pos[a] - w.ferror[j]
            self.actual_position = _nine(act)
            self.homed = tuple(w.homed) + (0,) * (16 - w.nj)
            joints = []
            for j in range(w.nj):
                jd = desc["joints"][j]
                kk = 1.0 if (w.joint_axis[j] or "") in "ABC" and w.joint_axis[j] else w.k
                joints.append({
                    "jointType": 2 if jd["type"] == "ANGULAR" else 1, "units": 1.0 / kk,
                    "backlash": (jd["backlash"] or 0.0) / kk,
                    "min_position_limit": (jd["min_limit"] if jd["min_limit"] is not None else -1e9) / kk,
                    "max_position_limit": (jd["max_limit"] if jd["max_limit"] is not None else 1e9) / kk,
                    "max_ferror": (jd["ferror"] or 0.0) / kk, "min_ferror": (jd["min_ferror"] or 0.0) / kk,
                    "ferror_current": w.ferror[j], "ferror_highmark": w.ferror_high[j],
                    "output": jp[j], "input": jp[j] - w.ferror[j],
                    "velocity": w.vel.get(w.joint_axis[j], 0.0) if w.joint_axis[j] else 0.0,
                    "inpos": int(self.inpos), "homing": int(j in w.homing_until), "homed": w.homed[j],
                    "fault": 0, "enabled": int(self.enabled), "min_soft_limit": 0, "max_soft_limit": 0,
                    "min_hard_limit": 0, "max_hard_limit": 0, "override_limits": 0,
                })
            self.joint = tuple(joints)
            self.axis = tuple({"min_position_limit": w._lim(a)[0], "max_position_limit": w._lim(a)[1],
                               "velocity": w.vel.get(a, 0.0)} if a in w.axes else {} for a in AXIS_LETTERS)
            self.current_vel = math.sqrt(sum(v * v for a, v in w.vel.items() if a in "XYZ"))
            self.feedrate, self.rapidrate = w.feedrate, w.rapidrate
            self.spindle = tuple([{"speed": w.spindle["speed"] * w.spindle["direction"],
                                   "direction": w.spindle["direction"], "enabled": w.spindle["enabled"],
                                   "override": w.spindle["override"], "brake": 0, "increasing": 0,
                                   "override_enabled": 1, "homed": 0, "orient_state": 0,
                                   "orient_fault": 0}] * max(1, self.spindles))
            self.file = w.program_path
            self.current_line = w.current_line
            self.motion_line = w.motion_line
            self.read_line = w.current_line
            self.g5x_index = 1
            self.g5x_offset = _nine(w.g5x)
            self.g92_offset = _nine(w.g92)
            self.tool_offset = _nine(w.tool_offset)
            self.rotation_xy = 0.0
            self.tool_in_spindle = 0
            self.probe_tripped, self.probe_val, self.probing = False, 0, False
            self.probed_position = (0.0,) * 9
            self.adaptive_feed_enabled = False
            self.feed_override_enabled = True
            self.interpreter_errcode = 0
            self.gcodes = ()
            self.mcodes = ()
            self.settings = (0, w.feed_units_min, w.spindle["speed"])
            self.tool_table = ()
            self.velocity = self.current_vel


class Command:
    def __init__(self, m: FakeLinuxCNC) -> None:
        self._m = m

    def _w(self) -> World:
        self._m._alive()
        return self._m.world

    def _call(self, name: str, *a: Any) -> None:
        self._m.calls.append((name, a))

    def state(self, s: int) -> None:
        self._call("state", s)
        w = self._w()
        with w.lock:
            if s == STATE_ESTOP:
                w.press_estop()
            elif s == STATE_ESTOP_RESET:
                w.estop, w.task_state = False, STATE_ESTOP_RESET
            elif s == STATE_ON and not w.estop:
                w.task_state = STATE_ON
            elif s == STATE_OFF:
                w.task_state = STATE_OFF
                w.stop_motion()

    def mode(self, m: int) -> None:
        self._call("mode", m)
        w = self._w()
        with w.lock:
            if w.interp_state != INTERP_IDLE and m != w.task_mode:
                w.errors.append((OPERATOR_ERROR, "Can't change mode while the interpreter is busy"))
                return
            w.task_mode = m

    def _ready(self, w: World) -> bool:
        if w.task_state != STATE_ON:
            w.errors.append((OPERATOR_ERROR, "machine must be on"))
            return False
        return True

    def mdi(self, line: str) -> None:
        self._call("mdi", line)
        w = self._w()
        with w.lock:
            if not self._ready(w):
                return
            if w.task_mode != MODE_MDI:
                w.errors.append((OPERATOR_ERROR, "Must be in MDI mode to issue MDI command"))
                return
            if not all(w.homed) and not w.desc["traj"]["no_force_homing"]:
                w.errors.append((OPERATOR_ERROR, "Can't issue MDI command when not homed"))
                return
            err = w.parse_line(line, 0)
            if err:
                w.errors.append((OPERATOR_ERROR, err))
            elif w.queue:
                w.interp_state = INTERP_READING

    def program_open(self, path: str) -> None:
        self._call("program_open", path)
        w = self._w()
        with w.lock:
            with open(path) as f:
                w.program = f.read().splitlines()
            w.program_path = path
            w.current_line = 0

    def auto(self, what: int, *a: Any) -> None:
        self._call("auto", (what,) + a)
        w = self._w()
        with w.lock:
            if what == AUTO_RUN:
                if not self._ready(w) or w.task_mode != MODE_AUTO:
                    w.errors.append((OPERATOR_ERROR, "Can't run a program: not in AUTO mode / not on"))
                    return
                w.current_line = int(a[0]) if a else 0
                w.interp_state = INTERP_READING
                w._feed_program()
            elif what == AUTO_PAUSE and w.interp_state != INTERP_IDLE:
                w.paused, w.interp_state = True, INTERP_PAUSED
            elif what == AUTO_RESUME and w.paused:
                w.paused, w.interp_state = False, INTERP_READING

    def abort(self) -> None:
        self._call("abort")
        w = self._w()
        with w.lock:
            w.stop_motion()
            w.current_line = 0

    def feedrate(self, f: float) -> None:
        self._call("feedrate", f)
        with self._w().lock:
            self._m.world.feedrate = float(f)

    def rapidrate(self, f: float) -> None:
        self._call("rapidrate", f)
        with self._w().lock:
            self._m.world.rapidrate = float(f)

    def spindleoverride(self, f: float, spindle: int = 0) -> None:
        self._call("spindleoverride", f, spindle)
        with self._w().lock:
            self._m.world.spindle["override"] = float(f)

    def maxvel(self, v: float) -> None:
        self._call("maxvel", v)
        with self._w().lock:
            self._m.world.maxvel_units = float(v)

    def teleop_enable(self, on: int) -> None:
        self._call("teleop_enable", on)

    def jog(self, kind: int, jjogmode: bool, idx: int, *a: Any) -> None:
        self._call("jog", (kind, jjogmode, idx) + a)
        w = self._w()
        with w.lock:
            if not self._ready(w):
                return
            a_ = w.joint_axis[idx] if jjogmode else AXIS_LETTERS[idx]
            if a_ not in w.axes:
                w.errors.append((OPERATOR_ERROR, f"no axis/joint {idx}"))
                return
            if kind == JOG_STOP:
                w.jog.pop(a_, None)
                w.jog_target.pop(a_, None)
            elif kind == JOG_CONTINUOUS:
                w.jog[a_] = float(a[0])
            elif kind == JOG_INCREMENT:
                vel, inc = float(a[0]), float(a[1])
                w.jog[a_] = math.copysign(abs(vel), inc)
                w.jog_target[a_] = w.pos[a_] + inc

    def home(self, j: int) -> None:
        self._call("home", j)
        w = self._w()
        with w.lock:
            if not self._ready(w):
                return
            js = range(w.nj) if j == -1 else [j]
            for jj in js:
                w.homing_until[jj] = w.clock() + 0.2

    def unhome(self, j: int) -> None:
        self._call("unhome", j)

    def wait_complete(self, timeout: float = 5.0) -> int:
        self._call("wait_complete", timeout)
        return RCS_DONE


class ErrorChannel:
    def __init__(self, m: FakeLinuxCNC) -> None:
        self._m = m

    def poll(self) -> Optional[Tuple[int, str]]:
        self._m._alive()
        w = self._m.world
        with w.lock:
            return w.errors.popleft() if w.errors else None


def make(ini_path: str, **kw: Any) -> FakeLinuxCNC:
    return FakeLinuxCNC(World(os.path.abspath(ini_path), **kw))
