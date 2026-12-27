"""A simulated Onefinity controller (the original Woodworker / Machinist / Journeyman / Foreman
controller): a fork of the Buildbotics controller, a Raspberry Pi running a web server in front of
an AVR step generator. A host does not stream G-code to it: it uploads a file over HTTP and
presses start, or sends MDI lines over a websocket, and reads the machine state the server
pushes back. This module simulates that control from the outside.

  uv run python -m controllers.sim_bbctrl [--preset onefinity-woodworker] [--port 0] [--host 127.0.0.1]
  -> http://127.0.0.1:<port>/api/... and ws://127.0.0.1:<port>/websocket

Facts (file and line in OneFinityCNC/onefinity-firmware v1.6.6 = 44b85bad, read 2026-12-26;
docs/machines/onefinity-woodworker/SOURCES.md lists every one). Nothing here is copied from that
GPLv2 code; it is written from these facts.
  - HTTP API (src/py/bbctrl/Web.py 904-942): PUT /api/home[/<axis>], /api/start, /api/estop,
    /api/clear, /api/stop, /api/pause, /api/unpause, /api/pause/optional, /api/position/<axis>
    {"position"}, /api/override/feed/<f>, /api/override/speed/<f>, /api/jog {"x": -1..1, "ts"};
    PUT /api/file/<name> (raw body: the program, FileHandler.py 20-30), GET /api/file/<name>
    selects it, DELETE /api/file[/<name>]; GET /api/config/load. A PUT answers "ok" as JSON
    (APIHandler.py), an error {"message", "code"}.
  - Websocket /websocket (Web.py 840-876): the server sends the state variables that changed, as
    one JSON object, at most every 0.25 s (State.py set(): call_later(0.25)), plus
    {"heartbeat": n} every 3 s; a text message from the client is an MDI line (on_message ->
    mach.mdi), "$name=value" sets a variable.
  - State names (src/avr/src/state.c 59-80): xx = READY | ESTOPPED | RUNNING | JOGGING | STOPPING |
    HOLDING; pr = User pause | User stop | Program pause | Optional pause | Switch found; cycle =
    idle | running | mdi | homing | jogging (Mach.py); "Cannot enter X cycle while in Y cycle".
  - Homing (Mach.py 61-68, 276-316; State.py 394-470): axes in the order z, x, y; stall homing:
    back off zero-backoff at the search velocity, seek toward the home end up to 1.5 x the soft
    range, back off zero-backoff at F100, set the home position (min-soft-limit for -min modes,
    max for -max). An axis whose max-soft-limit is not 1 mm above its min cannot be homed
    ("Cannot home X axis: max-soft-limit must be at least 1mm greater than min-soft-limit").
    A seek that finds nothing logs "Switch not found", and the controller e-stops (Mach.py 136-140).
  - Soft limits (CAMotics src/gcode/plan/LinePlanner.cpp 84-101): checked only on homed axes;
    "X axis position 900mm is greater than maximum soft limit 816mm".
  - E-stop and clear reset the planner and its state: every motor unhomed, positions and offsets
    zeroed (Mach.py 160-162, Planner.py 327-342, State.py 109-116).
  - Starting needs a selected file, not homing (Mach.py 329-334).
  - Feed override is stored but not applied ("TODO implement feed override", avr/src/exec.c 77);
    spindle override scales the spindle (avr/src/spindle.c 86).
  - Jog (avr/src/jog.c 60-116): each axis value is a fraction of that axis' max velocity; near a
    soft limit the axis slows to a stop.
  - Unknown codes are a warning ("Not implemented: G41", CAMotics interp/GCodeInterpreter.cpp 67),
    and cutter compensation a warning (ControllerImpl.cpp 739); the program carries on.
  - Planner (Planner.py 82-104 and CAMotics PlannerConfig.h 42-59): per-axis max velocity
    (m/min), acceleration (km/min^2) and jerk (km/min^3), S-curve moves; junction-accel from the
    config (200000 mm/min^2 in Onefinity's defaults), junction deviation 0.05 mm (CAMotics default),
    arcs to max-deviation / 10; MDI jerk capped at 1000 km/min^3.
  - Onefinity's M6 (onefinity_defaults.json 432): M70, G21, S0, M0 with "Change tool and attach
    probe", F100, G38.2 Z-10, G92 Z<probe-zdim 15.4>, G0 Z30, M0 "Remove probe, start spindle", M72.

SIM CHOICES (not from the source, listed in `assumptions` as well):
  - every move stops at its end (CAMotics blends corners at the junction velocity): run time is an
    upper bound; a pause decelerates from the current speed as if the acceleration were zero;
    jog ramps are acceleration-limited, not jerk-limited.
  - the physical position at power-up (where homing starts) is mid-travel unless given; the
    mechanical end the stall homing finds is zero-backoff beyond the home soft limit.
  - the probe touches when the tip reaches `probe_contact_z` (machine Z), unset = never.
  - error texts the source does not spell out (a parse error) are this module's own.

Coordinates: the controller's own (home X 0 at the left, Y 0 at the front, Z 0 at the top; X/Y
positive, Z negative), Onefinity's defaults (onefinity_defaults.json: X/Y homing-mode stall-min,
min-soft-limit 0; Z stall-max, max-soft-limit 0). to_otter / from_otter convert to OtterCNC's frame
(home 0 at the back right top, travel negative): only the zero moves.
Binds 127.0.0.1 unless told otherwise; never 8765, 8790, 8820, 8830.
"""
from __future__ import annotations

import argparse
import base64
import copy
import hashlib
import json
import math
import re
import socket
import struct
import sys
import threading
import time
from dataclasses import dataclass, field, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

TOOLS = Path(__file__).resolve().parents[1]
LIBRARY = TOOLS / "studioapi" / "library"
FORBIDDEN_PORTS = (8765, 8790, 8820, 8830)
DEFAULT_PORT = 0  # any free port: the real control serves on port 80 (bbctrl/__init__.py 125)
IN = 25.4
AXES = "xyz"
PROTOCOL = "bbctrl-sim/1"

STAND_IN = ("the Onefinity (Buildbotics) controller is a network control: a host uploads a file over HTTP "
            "and starts it, or sends MDI over a websocket; there is no serial G-code stream. "
            "controllers/sim_bbctrl.py runs beside the bench (serve) with the controller's HTTP API and "
            "websocket; the bench's serial path (the Learn tests' instruments) runs on SimGrbl (Grbl 1.1) "
            "with this machine's axes, which is not the Buildbotics planner.")

# ---------------------------------------------------------------- facts (see the module docstring)
STATES = ("READY", "ESTOPPED", "RUNNING", "JOGGING", "STOPPING", "HOLDING")
HOMING_ORDER = "zxy"
JUNCTION_DEVIATION_MM = 0.05     # CAMotics PlannerConfig.h 42 (Planner.py does not set it)
MDI_JERK_CAP_KM_MIN3 = 1000.0    # Planner.py 101-105
SEEK_BACKOFF_FEED_MM_MIN = 100.0  # Mach.py 66: "G91 G1 G53 <axis>[zero_backoff] F100"
STALL_SETTLE_S = 0.25            # Mach.py 63: "G4 P0.25"
TC_MSG_ATTACH = "Change tool and attach probe"      # onefinity_defaults.json 432
TC_MSG_REMOVE = "Remove probe, start spindle"
SWITCH_NOT_FOUND = "Switch not found"               # Mach.py 139
SIM_ASSUMPTIONS = {
    "cornering": "every move stops at its end; CAMotics blends corners, so run time is an upper bound",
    "pause": "decelerates from the current speed as if acceleration were zero at that instant",
    "jog": "acceleration-limited ramps, not jerk-limited",
    "power_up_position": "mid-travel unless given; reported as 0 until homed (State.py reset)",
    "stall_end": "the mechanical end found by stall homing is zero-backoff beyond the home soft limit",
    "probe": "touches when the tip reaches probe_contact_z (machine Z); unset = never touches",
}


@dataclass
class Motor:
    """One axis' motor settings, in the controller's own units (config-template.json)."""
    axis: str
    travel_per_rev: float = 10.0       # mm
    microsteps: int = 16
    step_angle: float = 1.8            # degrees
    max_velocity: float = 10.0         # m/min
    max_accel: float = 750.0           # km/min^2
    max_jerk: float = 1000.0           # km/min^3
    min_soft_limit: float = 0.0        # mm
    max_soft_limit: float = 816.0
    homing_mode: str = "stall-min"     # manual | switch-min | switch-max | stall-min | stall-max
    search_velocity: float = 1.688     # m/min
    zero_backoff: float = 1.5          # mm
    enabled: bool = True

    @property
    def steps_per_mm(self) -> float:
        return 360.0 / self.step_angle * self.microsteps / self.travel_per_rev

    @property
    def v(self) -> float:  # mm/s
        return self.max_velocity * 1000.0 / 60.0

    @property
    def a(self) -> float:  # mm/s^2
        return self.max_accel * 1e6 / 3600.0

    @property
    def j(self) -> float:  # mm/s^3
        return self.max_jerk * 1e6 / 216000.0

    @property
    def home_dir(self) -> int:
        return -1 if self.homing_mode.endswith("-min") else (1 if self.homing_mode.endswith("-max") else 0)

    @property
    def home_position(self) -> float:
        return self.min_soft_limit if self.home_dir < 0 else (self.max_soft_limit if self.home_dir > 0 else 0.0)

    def fail_reason(self) -> str | None:
        """State.py axis_home_fail_reason, for the modes this machine uses."""
        if not self.enabled:
            return "Motor disabled"
        if self.max_soft_limit <= self.min_soft_limit + 1:
            return "max-soft-limit must be at least 1mm greater than min-soft-limit"
        return None


@dataclass
class BbctrlConfig:
    motors: dict[str, Motor] = field(default_factory=dict)
    junction_accel: float = 200000.0  # mm/min^2
    max_deviation: float = 0.05       # mm
    program_start: str = "G90\nG17\n"
    tool_change: str = ""             # the M6 override; "" = M6 just sets the tool
    probe_zdim: float = 15.4          # mm
    min_spin: float = 6000.0
    max_spin: float = 24000.0
    name: str = "Onefinity"
    assumptions: dict = field(default_factory=lambda: dict(SIM_ASSUMPTIONS))

    @property
    def travel(self) -> tuple[float, float]:
        return (self.motors["x"].max_soft_limit - self.motors["x"].min_soft_limit,
                self.motors["y"].max_soft_limit - self.motors["y"].min_soft_limit)


def _tc_macro(probe_zdim: float) -> str:
    return ("M70\nG21\nS0\nM0 M6 (MSG, %s)\nF100\nG38.2 Z-10\nG92 Z%s\nG0 Z30\nM0 (MSG, %s)\nM72\n"
            % (TC_MSG_ATTACH, f"{probe_zdim:g}", TC_MSG_REMOVE))


def config_from_spec(spec) -> BbctrlConfig:
    """The controller for the machine the core built (simmachine.spec.SimSpec): travel, steps,
    rates and accelerations from the spec (so every size option and the Z-20 slider agree with the
    bench), jerk, homing and the macros from sim.controller.settings."""
    st = dict((spec.controller or {}).get("settings") or {})
    return _config(st, {a: float(spec.travel[a]) for a in "XYZ"},
                   {a: dict(spec.axes[a]) for a in "XYZ"}, name=spec.name)


def config_from_preset(preset: dict | str = "onefinity-woodworker", options: list[str] | None = None) -> BbctrlConfig:
    """From a library preset id (or its parsed file), through the core's spec builder."""
    from simmachine import spec as S
    pid = preset if isinstance(preset, str) else preset["profile"]["id"]
    return config_from_spec(S.spec_for(pid, options=options))


def _config(st: dict, travel: dict, axes: dict, name: str = "Onefinity") -> BbctrlConfig:
    jerk = st.get("max_jerk_km_min3") or {}
    # the controller's own max-accel (km/min^2); the spec's accel_mm_s2 is a trapezoid equivalent for
    # the Grbl-style bench and would limit twice
    accel = st.get("max_accel_km_min2") or {}
    modes = st.get("homing_mode") or {"X": "stall-min", "Y": "stall-min", "Z": "stall-max"}
    search = st.get("search_velocity_m_min") or {}
    backoff = st.get("zero_backoff_mm") or {}
    motors = {}
    for a in "XYZ":
        ax = axes[a]
        mode = modes.get(a, "stall-min")
        lo, hi = (-travel[a], 0.0) if mode.endswith("-max") else (0.0, travel[a])
        step_angle, micro = float(st.get("step_angle_deg", 1.8)), int(st.get("microsteps", 16))
        motors[a.lower()] = Motor(
            axis=a, travel_per_rev=360.0 / step_angle * micro / float(ax["steps_per_mm"]), microsteps=micro,
            step_angle=step_angle, max_velocity=float(ax["max_rate_mm_min"]) / 1000.0,
            max_accel=float(accel[a]) if a in accel else float(ax["accel_mm_s2"]) * 3600.0 / 1e6,
            max_jerk=float(jerk.get(a, 1000.0)),
            min_soft_limit=lo, max_soft_limit=hi, homing_mode=mode,
            search_velocity=float(search.get(a, 1.688)), zero_backoff=float(backoff.get(a, 1.5)))
    zdim = float(st.get("probe_zdim_mm", 15.4))
    tc = st.get("tool_change_macro")
    return BbctrlConfig(motors=motors, junction_accel=float(st.get("junction_accel_mm_min2", 200000.0)),
                        max_deviation=float(st.get("max_deviation_mm", 0.05)),
                        program_start=str(st.get("program_start", "G90\nG17\n")),
                        tool_change=_tc_macro(zdim) if tc in (None, "onefinity") else str(tc),
                        probe_zdim=zdim, min_spin=float(st.get("min_spin_rpm", 6000.0)),
                        max_spin=float(st.get("max_spin_rpm", 24000.0)), name=name)


def to_otter(p, travel_xy=(816.0, 816.0)):
    """Controller machine position (home front-left-top, X/Y positive) -> OtterCNC's frame (home
    back-right-top, travel negative). The axes point the same way; only the zero moves."""
    return (p[0] - travel_xy[0], p[1] - travel_xy[1], p[2])


def from_otter(p, travel_xy=(816.0, 816.0)):
    return (p[0] + travel_xy[0], p[1] + travel_xy[1], p[2])


# ---------------------------------------------------------------- jerk-limited motion
def _accel_part(v: float, a: float, j: float) -> tuple[float, float, float]:
    """0 -> v under accel a and jerk j: (jerk time, constant-accel time, distance)."""
    if v <= 0:
        return 0.0, 0.0, 0.0
    if v * j >= a * a:
        tj, tc = a / j, v / a - a / j
    else:
        tj, tc = math.sqrt(v / j), 0.0
    return tj, tc, v * (2 * tj + tc) / 2.0


def scurve(length: float, v: float, a: float, j: float) -> list[tuple[float, float]]:
    """Rest-to-rest S-curve over `length`: [(duration, jerk), ...] (seven phases)."""
    if length <= 1e-12 or v <= 0:
        return []
    tj, tc, d = _accel_part(v, a, j)
    if 2 * d > length:
        lo, hi = 0.0, v
        for _ in range(80):
            mid = (lo + hi) / 2
            if 2 * _accel_part(mid, a, j)[2] > length:
                hi = mid
            else:
                lo = mid
        v = lo
        tj, tc, d = _accel_part(v, a, j)
    tv = max(0.0, (length - 2 * d) / v) if v > 0 else 0.0
    return [(tj, j), (tc, 0.0), (tj, -j), (tv, 0.0), (tj, -j), (tc, 0.0), (tj, j)]


def stop_phases(v: float, a: float, j: float) -> list[tuple[float, float]]:
    tj, tc, _ = _accel_part(v, a, j)
    return [(tj, -j), (tc, 0.0), (tj, j)]


def run_phases(phases, t: float, v0: float = 0.0) -> tuple[float, float]:
    """(distance, speed) t seconds into the phases, starting at speed v0 with zero acceleration."""
    s, v, acc = 0.0, v0, 0.0
    for dur, jk in phases:
        dt = min(dur, t)
        s += v * dt + acc * dt * dt / 2 + jk * dt ** 3 / 6
        v += acc * dt + jk * dt * dt / 2
        acc += jk * dt
        t -= dt
        if t <= 0:
            break
    return s, max(0.0, v)


def duration(phases) -> float:
    return sum(d for d, _ in phases)


@dataclass
class Move:
    start: tuple[float, float, float]
    end: tuple[float, float, float]
    length: float
    phases: list
    point: object       # s -> (x, y, z)
    line: int
    rapid: bool = False
    v0: float = 0.0     # entry speed (after a pause: the decel profile starts moving)
    probe: str | None = None  # "38.2" ... when a probing move
    t0: float = 0.0


# ---------------------------------------------------------------- G-code
_WORD = re.compile(r"([A-Za-z])\s*([-+]?(?:\d+\.?\d*|\.\d+))")


def _strip(line: str) -> tuple[str, str]:
    """(code, MSG text) without comments."""
    msg = ""
    m = re.search(r"\(\s*MSG\s*,\s*([^)]*)\)", line, re.I)
    if m:
        msg = m.group(1).strip()
    code = re.sub(r"\([^)]*\)", " ", line).split(";", 1)[0]
    return code.strip(), msg


@dataclass
class Modal:
    absolute: bool = True
    inches: bool = False
    wcs: int = 1          # 1..9 = G54..G59.3
    motion: str = "0"
    feed: float = 0.0     # mm/min
    plane: str = "17"


class GcodeError(Exception):
    pass


# ---------------------------------------------------------------- the control
class BbctrlSim:
    """The control's state machine and motion, driven by a clock (status() advances it)."""

    def __init__(self, cfg: BbctrlConfig | None = None, clock=time.monotonic, power_up=None) -> None:
        self.cfg = cfg or _config({}, {"X": 816.0, "Y": 816.0, "Z": 133.0},
                                  {a: {"steps_per_mm": 320.0 if a != "Z" else 800.0,
                                       "max_rate_mm_min": 10000.0 if a != "Z" else 3000.0,
                                       "accel_mm_s2": 750e6 / 3600} for a in "XYZ"})
        self.clock = clock
        self.lock = threading.RLock()
        m = self.cfg.motors
        mid = [(m[a].min_soft_limit + m[a].max_soft_limit) / 2 for a in AXES]
        self.phys = list(power_up) if power_up is not None else mid   # where the carriage really is
        self.origin = [-p for p in self.phys]                         # reported = phys + origin
        self.vars: dict = {}
        self.changes: dict = {}
        self.listeners: list = []
        self.files: dict[str, str] = {}
        self.log: list[dict] = []
        self.messages: list[dict] = []
        self._msg_id = 0
        self.probe_contact_z: float | None = None
        self.stall_miss: set[str] = set()   # axes whose stall homing finds nothing (fault injection)
        self.optional_pause = False
        self._reset_state()
        self._set("xx", "READY")
        self._set("xc", 0)
        self._set("cycle", "idle")
        self._set("pr", "")
        self._set("selected", "")
        self._set("files", [])
        self._set("fo", 1000)
        self._set("so", 1000)

    # ------------------------------------------------------------ state variables
    def _set(self, name: str, value) -> None:
        if self.vars.get(name, object()) != value:
            self.vars[name] = value
            self.changes[name] = value
            if name == "xx":
                self.vars["xc"] = self.vars.get("xc", 0) + 1
                self.changes["xc"] = self.vars["xc"]

    def _reset_state(self) -> None:
        """Planner.reset -> State.reset: every motor unhomed, positions and offsets zeroed."""
        self.ops: list = []
        self.move: Move | None = None
        self.wait_until = 0.0
        self.program: list[str] = []
        self.pc = 0
        self.mode = None       # None | "program" | "mdi" | "homing"
        self.home_queue: list = []
        self.jog_v = {a: 0.0 for a in AXES}
        self.jog_target = {a: 0.0 for a in AXES}
        self.modal = Modal()
        self.saved_modal: Modal | None = None
        self.wcs = {i: [0.0, 0.0, 0.0] for i in range(1, 10)}
        self.g92 = [0.0, 0.0, 0.0]
        self.spindle = 0.0
        self.spin_dir = 0
        self.s_word = 0.0
        self.paused_move: Move | None = None
        for a in AXES:
            self._set(f"{a}_homed", False)
            self._set(f"offset_{a}", 0.0)
        self.origin = [-p for p in self.phys]
        self._publish_pos()
        self._set("tool", self.vars.get("tool", 0))
        self._set("line", -1)
        self._set("s", 0.0)

    def _publish_pos(self) -> None:
        for i, a in enumerate(AXES):
            self._set(f"{a}p", round(self.phys[i] + self.origin[i], 4))

    def pos(self) -> list[float]:
        return [self.phys[i] + self.origin[i] for i in range(3)]

    def homed(self, a: str) -> bool:
        return bool(self.vars.get(f"{a}_homed"))

    def _log(self, level: str, msg: str, where: str = "") -> None:
        rec = {"level": level, "msg": msg, "where": where}
        self.log.append(rec)
        self.changes.setdefault("log", []).append(rec)
        if msg == SWITCH_NOT_FOUND:
            self._estop()

    def _message(self, text: str) -> None:
        self.messages = self.messages + [{"text": text, "id": self._msg_id}]
        self._msg_id += 1
        self._set("messages", self.messages)

    # ------------------------------------------------------------ cycles
    def _begin_cycle(self, cycle: str) -> None:
        cur = self.vars.get("cycle", "idle")
        if cur == cycle:
            return
        if cur != "idle":
            raise RuntimeError(f"Cannot enter {cycle} cycle while in {cur} cycle")
        self._set("cycle", cycle)

    def _end_cycle(self) -> None:
        self.mode = None
        self._set("xx", "READY")
        self._set("cycle", "idle")
        self._set("v", 0.0)

    # ------------------------------------------------------------ the API (Web.py handlers)
    def upload(self, name: str, text: str) -> None:
        with self.lock:
            safe = name.replace("\\", "_").replace("/", "_").replace("#", "-").replace("?", "-")
            self.files[safe] = text
            self._set("files", sorted(self.files))
            self._set("selected", safe)

    def select(self, name: str) -> str:
        with self.lock:
            if name not in self.files:
                raise KeyError(name)
            self._set("selected", name)
            return self.files[name]

    def delete(self, name: str | None = None) -> None:
        with self.lock:
            if not name:
                self.files.clear()
            else:
                self.files.pop(name, None)
            if self.vars.get("selected") not in self.files:
                self._set("selected", "")
            self._set("files", sorted(self.files))

    def start(self) -> bool:
        with self.lock:
            self._pump()
            name = self.vars.get("selected", "")
            if not name:
                return False
            if self.vars["xx"] == "ESTOPPED":
                return False
            try:
                self._begin_cycle("running")
            except RuntimeError as e:
                self._log("error", str(e))
                return False
            self.program = self.cfg.program_start.splitlines() + self.files[name].splitlines()
            self.pc, self.mode = 0, "program"
            self._set("xx", "RUNNING")
            self._step(self.clock())
            return True

    def mdi(self, text: str) -> None:
        with self.lock:
            self._pump()
            if not text:
                return
            if text[0] == "$":
                name, _, val = text[1:].partition("=")
                if _:
                    v: object = val
                    if val.lower() in ("true", "false"):
                        v = val.lower() == "true"
                    else:
                        try:
                            v = float(val)
                        except ValueError:
                            pass
                    self._set(name, v)
                return
            if self.vars["xx"] == "ESTOPPED":
                return
            try:
                self._begin_cycle("mdi")
            except RuntimeError as e:
                self._log("info", f"Exception during MDI: {e}")
                return
            self.program, self.pc, self.mode = text.splitlines(), 0, "mdi"
            self._set("xx", "RUNNING")
            self._step(self.clock())

    def home(self, axis: str | None = None) -> None:
        with self.lock:
            self._pump()
            if self.vars["xx"] == "ESTOPPED":
                return
            axes = HOMING_ORDER if axis is None else axis.lower()
            queue = []
            for a in axes:
                reason = self.cfg.motors[a].fail_reason() if a in self.cfg.motors else "Not mapped to motor"
                if reason:
                    self._log("error", f"Cannot home {a.upper()} axis: {reason}")
                    continue
                queue.append(a)
            if not queue:
                return
            self._begin_cycle("homing")
            self.home_queue, self.mode = queue, "homing"
            self._set("xx", "RUNNING")
            self._step(self.clock())

    def unhome(self, axis: str) -> None:
        with self.lock:
            self._set(f"{axis.lower()}_homed", False)

    def estop(self) -> None:
        with self.lock:
            self._pump()
            self._estop()

    def _estop(self) -> None:
        if self.vars.get("xx") == "ESTOPPED":
            return
        if self.move is not None:  # stops where it is
            self._freeze_move(self.clock())
        self._set("xx", "ESTOPPED")
        self._reset_state()
        self.mode = None
        self._set("cycle", "idle")
        self._set("v", 0.0)

    def clear(self) -> None:
        with self.lock:
            if self.vars["xx"] == "ESTOPPED":
                self._reset_state()
                self._set("xx", "READY")
                self._set("pr", "")

    def pause(self, reason: str = "User pause") -> None:
        with self.lock:
            self._pump()
            if self.vars["xx"] in ("RUNNING", "JOGGING"):
                self._hold(self.clock(), reason)

    def unpause(self) -> None:
        with self.lock:
            self._pump()
            if self.vars["xx"] == "HOLDING" and self.vars.get("pr") in ("User pause", "Program pause", "Optional pause"):
                self._resume(self.clock())

    def set_optional_pause(self, on: bool = True) -> None:
        self.optional_pause = bool(on)

    def stop(self) -> None:
        with self.lock:
            self._pump()
            now = self.clock()
            if self.vars["xx"] == "RUNNING" and self.move is not None:
                self._set("xx", "STOPPING")
                self._decelerate(now)
                self.program, self.pc = [], 0
                self.stop_after = True
            elif self.mode or self.vars["xx"] == "HOLDING":
                self._stop_now()

    def _stop_now(self) -> None:
        self.move, self.paused_move, self.ops = None, None, []
        self.program, self.pc, self.home_queue = [], 0, []
        self._set("line", 0)
        self._set("pr", "")
        self._end_cycle()

    def override_feed(self, f: float) -> None:
        with self.lock:
            self._set("fo", int(1000 * f))  # stored; not applied (avr/src/exec.c 77)

    def override_speed(self, f: float) -> None:
        with self.lock:
            self._set("so", int(1000 * f))
            self._apply_spindle()

    def set_position(self, axis: str, value: float) -> None:
        """PUT /api/position/<axis>: homed -> a G92 offset; unhomed -> the absolute position."""
        with self.lock:
            self._pump()
            a = axis.lower()
            i = AXES.index(a)
            if self.homed(a):
                self.mdi(f"G92 {a.upper()}{value:g}")
            else:
                self.origin[i] = value + self.vars.get(f"offset_{a}", 0.0) - self.phys[i]
                self._publish_pos()

    def jog(self, axes: dict) -> None:
        with self.lock:
            self._pump()
            if self.vars["xx"] not in ("READY", "JOGGING", "HOLDING") or (self.mode and self.mode != "jog"):
                return
            for k, v in axes.items():
                if k.lower() in AXES:
                    self.jog_target[k.lower()] = max(-1.0, min(1.0, float(v)))
            if any(self.jog_target.values()) or any(self.jog_v.values()):
                self._begin_cycle("jogging")
                self.mode = "jog"
                self._set("xx", "JOGGING")
                self.jog_t = self.clock()

    def snapshot(self) -> dict:
        with self.lock:
            self._pump()
            return dict(self.vars)

    def take_changes(self) -> dict:
        with self.lock:
            self._pump()
            out, self.changes = self.changes, {}
            return out

    def status(self) -> dict:
        """A compact view for tests and the 3D twin (machine coordinates, both frames)."""
        with self.lock:
            self._pump()
            p = self.pos()
            return {"state": self.vars["xx"], "cycle": self.vars["cycle"], "pr": self.vars.get("pr", ""),
                    "mpos": [round(v, 4) for v in p], "otter": [round(v, 4) for v in to_otter(p, self.cfg.travel)],
                    "homed": {a: self.homed(a) for a in AXES}, "line": self.vars.get("line", -1),
                    "tool": self.vars.get("tool", 0), "spindle_rpm": self.vars.get("s", 0.0),
                    "wpos": [round(p[i] - self.vars.get(f"offset_{a}", 0.0), 4) for i, a in enumerate(AXES)]}

    def wait_until_idle(self, timeout: float = 30.0) -> bool:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            st = self.status()
            if st["cycle"] == "idle" and st["state"] in ("READY", "ESTOPPED"):
                return True
            time.sleep(0.01)
        return False

    # ------------------------------------------------------------ the engine
    def _pump(self) -> None:
        self._step(self.clock())

    def _step(self, now: float) -> None:
        for _ in range(100000):
            st = self.vars["xx"]
            if st == "ESTOPPED":
                return
            if self.mode == "jog":
                self._jog_step(now)
                return
            if self.move is not None:
                if not self._advance_move(now):
                    return
                continue
            if self.wait_until > now:
                return
            if st in ("HOLDING",):
                return
            if getattr(self, "stop_after", False):
                self.stop_after = False
                self._stop_now()
                return
            if self.mode == "homing":
                if not self._home_next(now):
                    return
                continue
            if self.mode in ("program", "mdi"):
                if self.pc >= len(self.program):
                    self._finish()
                    return
                ln = self.program[self.pc]
                self.pc += 1
                if self.mode == "program":
                    self._set("line", max(0, self.pc - len(self.cfg.program_start.splitlines())))
                try:
                    self._exec_line(ln, now)
                except GcodeError as e:
                    self._log("error", str(e), where=f"{self.vars.get('selected', '')}:{self.vars.get('line', 0)}")
                    self._stop_now()
                    return
                continue
            return

    def _finish(self) -> None:
        if self.mode == "program":
            self.spindle, self.spin_dir = 0.0, 0
            self._apply_spindle()
        self._end_cycle()

    def _advance_move(self, now: float) -> bool:
        """True when the move finished (the engine goes on), False while it is still running."""
        mv = self.move
        t = now - mv.t0
        T = duration(mv.phases)
        s, v = run_phases(mv.phases, min(t, T), mv.v0)
        if mv.probe and self.probe_contact_z is not None:
            # the tip reaches the contact plane: stop there (CAMotics seek: Switch found)
            sc = self._probe_hit(mv)
            if sc is not None and s >= sc:
                self._place(mv.point(sc))
                self.move = None
                self.wait_until = now
                self._set("v", 0.0)
                return True
        if t < T:
            self._place(mv.point(min(s, mv.length)))
            self._set("v", round(v * 60.0, 1))
            return False
        self._place(mv.point(mv.length))
        self.move = None
        self.wait_until = mv.t0 + T
        self._set("v", 0.0)
        if mv.probe and not getattr(mv, "is_stop", False):
            if mv.probe in ("38.2", "38.4", "38.6-stall"):  # G38.2/.4 and the homing seek raise; .3/.5 do not
                self._log("error", SWITCH_NOT_FOUND)
            return self.vars["xx"] != "ESTOPPED"
        if getattr(mv, "hold_after", False):
            self._set("xx", "HOLDING")
            self._set("pr", mv.hold_after)
            if mv.hold_after == "Switch found" or (mv.hold_after == "Optional pause" and not self.optional_pause):
                self._resume(self.wait_until)
            return False
        return True

    def _probe_hit(self, mv: Move) -> float | None:
        z0, z1 = mv.start[2], mv.end[2]
        c = self.probe_contact_z
        if z1 >= z0 or not (z1 <= c <= z0):
            return None
        return (z0 - c) / (z0 - z1) * mv.length

    def _place(self, p) -> None:
        for i in range(3):
            self.phys[i] = p[i] - self.origin[i]
        self._publish_pos()

    def _freeze_move(self, now: float) -> None:
        mv = self.move
        s, _ = run_phases(mv.phases, min(now - mv.t0, duration(mv.phases)), mv.v0)
        self._place(mv.point(min(s, mv.length)))
        self.move = None

    def _limits(self, u, rapid_or_feed: float | None, mdi: bool) -> tuple[float, float, float]:
        """Path speed, accel, jerk along unit vector u (mm/s, mm/s^2, mm/s^3)."""
        v = a = j = math.inf
        for i, ax in enumerate(AXES):
            c = abs(u[i])
            if c < 1e-12:
                continue
            m = self.cfg.motors[ax]
            jk = min(m.j, MDI_JERK_CAP_KM_MIN3 * 1e6 / 216000.0) if mdi else m.j
            v, a, j = min(v, m.v / c), min(a, m.a / c), min(j, jk / c)
        if rapid_or_feed is not None:
            v = min(v, rapid_or_feed / 60.0)
        return v, a, j

    def _line_move(self, target, feed: float | None, line: int, now: float, probe: str | None = None) -> None:
        start = tuple(self.pos())
        d = [target[i] - start[i] for i in range(3)]
        L = math.sqrt(sum(x * x for x in d))
        if L < 1e-9:
            return
        u = [x / L for x in d]
        v, a, j = self._limits(u, feed, self.mode == "mdi")
        self._go(Move(start, tuple(target), L, scurve(L, v, a, j),
                      lambda s, st=start, uu=u: tuple(st[i] + uu[i] * s for i in range(3)), line,
                      rapid=feed is None, probe=probe), now)

    def _go(self, mv: Move, now: float) -> None:
        mv.t0 = max(now, self.wait_until)
        self.move = mv

    def _check_soft(self, p) -> None:
        for i, a in enumerate(AXES):
            if not self.homed(a):
                continue
            m = self.cfg.motors[a]
            if p[i] < m.min_soft_limit - 1e-9:
                raise GcodeError(f"{a.upper()} axis position {p[i]:g}mm is less than minimum soft limit {m.min_soft_limit:g}mm")
            if p[i] > m.max_soft_limit + 1e-9:
                raise GcodeError(f"{a.upper()} axis position {p[i]:g}mm is greater than maximum soft limit {m.max_soft_limit:g}mm")

    def _decelerate(self, now: float) -> None:
        """Replace the running move by its stop from the current speed, along the same path."""
        mv = self.move
        t = min(now - mv.t0, duration(mv.phases))
        s, v = run_phases(mv.phases, t, mv.v0)
        L0 = mv.length
        if mv.length > 0:
            u = [(mv.end[i] - mv.start[i]) / mv.length for i in range(3)]
        else:
            u = [0.0, 0.0, 0.0]
        _, a, j = self._limits(u, None, False)
        ph = stop_phases(v, a, j)
        dstop, _ = run_phases(ph, duration(ph), v)
        dstop = min(dstop, L0 - s)
        here = mv.point(s)
        rest = (mv, s + dstop)
        stopm = Move(here, mv.point(s + dstop), dstop, ph, lambda q, base=s, m=mv: m.point(min(base + q, m.length)),
                     mv.line, v0=v, probe=mv.probe)
        stopm.is_stop = True
        stopm.t0 = now
        self.move = stopm
        self.paused_move = rest

    def _hold(self, now: float, reason: str) -> None:
        if self.mode == "jog":
            self.jog_target = {a: 0.0 for a in AXES}
            return
        if self.move is not None:
            self._decelerate(now)
            self.move.hold_after = reason
        else:
            self._set("xx", "HOLDING")
            self._set("pr", reason)

    def _resume(self, now: float) -> None:
        self._set("pr", "")
        self._set("xx", "RUNNING")
        if self.paused_move is not None:
            mv, s = self.paused_move
            self.paused_move = None
            rest = mv.length - s
            if rest > 1e-9:
                here = mv.point(s)
                u = [(mv.end[i] - mv.start[i]) / mv.length for i in range(3)]
                v, a, j = self._limits(u, None if mv.rapid else self._feed_of(mv), False)
                nm = Move(here, mv.end, rest, scurve(rest, v, a, j),
                          lambda q, base=s, m=mv: m.point(min(base + q, m.length)), mv.line,
                          rapid=mv.rapid, probe=mv.probe)
                nm.t0 = now
                self.move = nm
        self.wait_until = now
        self._step(now)

    def _feed_of(self, mv: Move) -> float:
        return getattr(mv, "feed", None) or self.modal.feed or 1000.0

    # ------------------------------------------------------------ homing (Mach.py stall procedure)
    def _home_next(self, now: float) -> bool:
        if not getattr(self, "_home_steps", None):
            if not self.home_queue:
                self._end_cycle()
                return False
            a = self.home_queue.pop(0)
            m = self.cfg.motors[a]
            i = AXES.index(a)
            hd = m.home_dir
            zb = m.zero_backoff
            sv = m.search_velocity * 1000.0
            end_phys = m.home_position + hd * zb  # the mechanical end (SIM CHOICE)
            self._home_steps = [("move", a, -hd * zb, sv), ("dwell", STALL_SETTLE_S), ("unhome", a),
                                ("seek", a, end_phys, sv, (m.max_soft_limit - m.min_soft_limit) * 1.5),
                                ("move", a, -hd * zb, SEEK_BACKOFF_FEED_MM_MIN), ("sethome", a, i)]
        step = self._home_steps.pop(0)
        kind = step[0]
        if kind == "move":
            _, a, dist, f = step
            i = AXES.index(a)
            tgt = self.pos()
            tgt[i] += dist
            self._axis_move(i, tgt, f, now)
        elif kind == "dwell":
            self.wait_until = max(now, self.wait_until) + step[1]
        elif kind == "unhome":
            self._set(f"{step[1]}_homed", False)
        elif kind == "seek":
            _, a, end_phys, f, reach = step
            i = AXES.index(a)
            if a in self.stall_miss:
                tgt = self.pos()
                tgt[i] += self.cfg.motors[a].home_dir * reach
                self._axis_move(i, tgt, f, now)
                self.move.probe = "38.6-stall"
                self._home_steps = []
                self.home_queue = []
                self.move.after_fail = True
                return True
            dist = end_phys - self.phys[i]
            if abs(dist) > reach:
                dist = math.copysign(reach, dist)
            tgt = self.pos()
            tgt[i] += dist
            self._axis_move(i, tgt, f, now)
        elif kind == "sethome":
            _, a, i = step
            m = self.cfg.motors[a]
            self.origin[i] = m.home_position - self.phys[i]
            self._set(f"{a}_homed", True)
            self._publish_pos()
        return True

    def _axis_move(self, i: int, tgt, feed: float, now: float) -> None:
        start = tuple(self.pos())
        L = abs(tgt[i] - start[i])
        if L < 1e-9:
            return
        u = [0.0, 0.0, 0.0]
        u[i] = math.copysign(1.0, tgt[i] - start[i])
        v, a, j = self._limits(u, feed, False)
        self._go(Move(start, tuple(tgt), L, scurve(L, v, a, j),
                      lambda s, st=start, uu=u: tuple(st[k] + uu[k] * s for k in range(3)), 0), now)

    # ------------------------------------------------------------ jogging (avr/src/jog.c)
    def _jog_step(self, now: float) -> None:
        dt = max(0.0, now - getattr(self, "jog_t", now))
        self.jog_t = now
        moving = False
        for i, a in enumerate(AXES):
            m = self.cfg.motors[a]
            target = self.jog_target[a] * m.v
            v = self.jog_v[a]
            dv = m.a * dt
            v = min(target, v + dv) if target > v else max(target, v - dv)
            p = self.phys[i] + self.origin[i]
            if self.homed(a):  # slow to a stop at the soft limits
                room = (m.max_soft_limit - p) if v > 0 else (p - m.min_soft_limit)
                vmax_room = math.sqrt(max(0.0, 2 * m.a * room))
                if abs(v) > vmax_room:
                    v = math.copysign(vmax_room, v)
                newp = min(m.max_soft_limit, max(m.min_soft_limit, p + v * dt))
            else:
                newp = p + v * dt
            self.phys[i] = newp - self.origin[i]
            self.jog_v[a] = v
            if abs(v) > 1e-6 or abs(target) > 1e-9:
                moving = True
        self._publish_pos()
        if not moving:
            self.mode = None
            self._set("xx", "READY")
            self._set("cycle", "idle")

    # ------------------------------------------------------------ one line of G-code
    def _to_mm(self, v: float) -> float:
        return v * IN if self.modal.inches else v

    def _offset(self, i: int) -> float:
        return self.wcs[self.modal.wcs][i] + self.g92[i]

    def _publish_offsets(self) -> None:
        for i, a in enumerate(AXES):
            self._set(f"offset_{a}", round(self._offset(i), 4))

    def _exec_line(self, raw: str, now: float) -> None:
        if raw.strip() == "(end tool change)":
            self._in_tc = False
            return
        code, msg = _strip(raw)
        line = self.pc
        if not code:
            return
        if re.search(r"[A-Za-z]\s*$", code) and not re.search(r"\d\s*$", code):
            raise GcodeError(f"Invalid G-code: '{code}'")  # SIM CHOICE text
        words = [(w.upper(), float(n)) for w, n in _WORD.findall(code)]
        leftover = _WORD.sub("", code).strip()
        if leftover and not leftover.startswith("["):
            raise GcodeError(f"Invalid G-code: '{code}'")  # SIM CHOICE text
        g = [n for w, n in words if w == "G"]
        mcodes = [int(n) for w, n in words if w == "M"]
        vals = {w: n for w, n in words if w not in "GMN"}
        md = self.modal
        for n in g:
            k = f"{n:g}"
            if k in ("20", "21"):
                md.inches = k == "20"
            elif k in ("90", "91"):
                md.absolute = k == "90"
            elif k in ("17", "18", "19"):
                md.plane = k
            elif k in ("54", "55", "56", "57", "58", "59"):
                md.wcs = int(k) - 53
                self._publish_offsets()
            elif k in ("59.1", "59.2", "59.3"):
                md.wcs = 6 + int(k[-1])
                self._publish_offsets()
            elif k in ("40", "49", "94", "61", "64", "80", "17.1", "90.1", "91.1"):
                pass
            elif k in ("41", "42"):
                self._log("warning", "Cutter radius compensation not implemented")
            elif k in ("0", "1", "2", "3", "4", "28", "28.2", "28.3", "38.2", "38.3", "38.4", "38.5", "53", "92", "10"):
                pass
            else:
                self._log("warning", f"Not implemented: G{k}")
        if "F" in vals:
            md.feed = self._to_mm(vals["F"])
        if "S" in vals:
            self.s_word = vals["S"]
            self._apply_spindle()
        if "T" in vals:
            self._set("tool", int(vals["T"]))
        for mc in mcodes:
            if mc in (3, 4):
                self.spin_dir = 1 if mc == 3 else -1
                self._apply_spindle()
            elif mc == 5:
                self.spin_dir = 0
                self._apply_spindle()
            elif mc == 70:
                self.saved_modal = replace(md)
            elif mc == 72 and self.saved_modal is not None:
                self.modal = md = replace(self.saved_modal)
            elif mc in (2, 30):
                self.pc = len(self.program)
                return
            elif mc == 6:
                if self.cfg.tool_change and not getattr(self, "_in_tc", False):
                    macro = [ln for ln in self.cfg.tool_change.splitlines()]
                    self.program[self.pc:self.pc] = macro + ["(end tool change)"]
                    self._in_tc = True
            elif mc in (0, 1):
                pass
            elif mc in (7, 8, 9, 71):
                pass
            else:
                self._log("warning", f"Not implemented: M{mc}")
        axes_given = {a: vals[a.upper()] for a in AXES if a.upper() in vals}
        gk = [f"{n:g}" for n in g]
        motion = next((k for k in gk if k in ("0", "1", "2", "3", "38.2", "38.3", "38.4", "38.5")), None)
        if motion in ("0", "1", "2", "3"):
            md.motion = motion
        if "92" in gk:
            p = self.pos()
            for a, v in axes_given.items():
                i = AXES.index(a)
                self.g92[i] = p[i] - self.wcs[md.wcs][i] - self._to_mm(v)
            self._publish_offsets()
            axes_given = {}
        elif "10" in gk and vals.get("L") in (2.0, 20.0):
            cs = int(vals.get("P", 1)) or md.wcs
            if cs > 9:
                raise GcodeError(f"Invalid coordinate system number {cs}")
            p = self.pos()
            for a, v in axes_given.items():
                i = AXES.index(a)
                self.wcs[cs][i] = (p[i] - self.g92[i] - self._to_mm(v)) if vals["L"] == 20.0 else self._to_mm(v)
            self._publish_offsets()
            axes_given = {}
        elif "28.3" in gk:
            p = self.pos()
            for a, v in axes_given.items():
                i = AXES.index(a)
                self.origin[i] = self._to_mm(v) - self.phys[i]
                self._set(f"{a}_homed", True)
            self._publish_pos()
            axes_given = {}
        elif "28.2" in gk:
            for a in axes_given:
                self._set(f"{a}_homed", False)
            axes_given = {}
        if "4" in gk:
            self.wait_until = max(now, self.wait_until) + float(vals.get("P", 0.0))
        if mcodes and (0 in mcodes or 1 in mcodes):
            if msg:
                self._message(msg)
            reason = "Program pause" if 0 in mcodes else "Optional pause"
            if reason == "Program pause" or self.optional_pause:
                self._set("xx", "HOLDING")
                self._set("pr", reason)
            return
        if not axes_given:
            return
        p = self.pos()
        tgt = list(p)
        g53 = "53" in gk
        for a, v in axes_given.items():
            i = AXES.index(a)
            mm = self._to_mm(v)
            if g53:
                tgt[i] = mm
            elif md.absolute:
                tgt[i] = mm + self._offset(i)
            else:
                tgt[i] = p[i] + mm
        if motion and motion.startswith("38"):
            self._check_soft(tgt)
            if md.feed <= 0:
                raise GcodeError("Feed rate is zero")  # SIM CHOICE text
            self._line_move(tgt, md.feed, line, now, probe=motion)
            return
        mo = md.motion
        if mo in ("2", "3"):
            self._arc(p, tgt, vals, mo, line, now)
            return
        self._check_soft(tgt)
        if mo == "1" and md.feed <= 0:
            raise GcodeError("Feed rate is zero")  # SIM CHOICE text
        self._line_move(tgt, None if mo == "0" else md.feed, line, now)

    def _arc(self, p, tgt, vals, mo, line, now) -> None:
        md = self.modal
        if md.feed <= 0:
            raise GcodeError("Feed rate is zero")  # SIM CHOICE text
        ia, ja = (0, 1) if md.plane == "17" else ((2, 0) if md.plane == "18" else (1, 2))
        ka = 3 - ia - ja
        if "R" in vals:
            r = self._to_mm(vals["R"])
            dx, dy = tgt[ia] - p[ia], tgt[ja] - p[ja]
            dd = math.hypot(dx, dy)
            if dd < 1e-9 or abs(r) < dd / 2 - 1e-6:
                raise GcodeError("Invalid arc radius")  # SIM CHOICE text
            h = math.sqrt(max(0.0, r * r - dd * dd / 4))
            sgn = (1 if mo == "3" else -1) * (1 if r > 0 else -1)
            cx = p[ia] + dx / 2 - sgn * h * dy / dd
            cy = p[ja] + dy / 2 + sgn * h * dx / dd
        else:
            off = {"17": ("I", "J"), "18": ("K", "I"), "19": ("J", "K")}[md.plane]
            cx = p[ia] + self._to_mm(vals.get(off[0], 0.0))
            cy = p[ja] + self._to_mm(vals.get(off[1], 0.0))
        r0 = math.hypot(p[ia] - cx, p[ja] - cy)
        r1 = math.hypot(tgt[ia] - cx, tgt[ja] - cy)
        if r0 < 1e-9 or abs(r0 - r1) > max(0.005, 0.001 * r0):
            raise GcodeError("Invalid arc end point")  # SIM CHOICE text
        a0 = math.atan2(p[ja] - cy, p[ia] - cx)
        a1 = math.atan2(tgt[ja] - cy, tgt[ia] - cx)
        cw = mo == "2"
        sweep = (a0 - a1) if cw else (a1 - a0)
        sweep %= 2 * math.pi
        if sweep < 1e-9:
            sweep = 2 * math.pi
        dz = tgt[ka] - p[ka]
        L = math.hypot(sweep * r0, dz)
        # soft limits on the arc's extremes
        for k in range(17):
            ang = a0 + (-1 if cw else 1) * sweep * k / 16
            q = list(p)
            q[ia], q[ja], q[ka] = cx + r0 * math.cos(ang), cy + r0 * math.sin(ang), p[ka] + dz * k / 16
            self._check_soft(q)
        v, a, j = self._limits([1.0 if ia == 0 or ja == 0 else 0.0, 1.0 if 1 in (ia, ja) else 0.0,
                                1.0 if 2 in (ia, ja) else 0.0], md.feed, self.mode == "mdi")
        v = min(v, math.sqrt(a * r0))  # centripetal: the planner's junction speed for a radius (LinePlanner.cpp 493)

        def point(s, p=tuple(p)):
            f = s / L
            ang = a0 + (-1 if cw else 1) * sweep * f
            q = list(p)
            q[ia], q[ja], q[ka] = cx + r0 * math.cos(ang), cy + r0 * math.sin(ang), p[ka] + dz * f
            return tuple(q)
        self._go(Move(tuple(p), tuple(tgt), L, scurve(L, v, a, j), point, line), now)

    def _apply_spindle(self) -> None:
        s = abs(self.s_word) if self.spin_dir else 0.0
        if s:
            s = min(max(s, self.cfg.min_spin), self.cfg.max_spin)
        self.spindle = s * self.vars.get("so", 1000) / 1000.0
        self._set("s", round(self.spindle, 1))

    # ------------------------------------------------------------ a text channel for the bench
    def write(self, data: bytes) -> None:
        """JSON lines (bbctrl-sim/1): {"cmd": "home" | "start" | "pause" | "unpause" | "stop" |
        "estop" | "clear" | "mdi" | "upload" | "status"}. Not the real control's: its HTTP API is
        the network server below."""
        for raw in data.decode(errors="replace").splitlines():
            try:
                c = json.loads(raw)
                cmd = c["cmd"]
            except (ValueError, KeyError, TypeError):
                self._out({"event": "bad_command", "text": raw})
                continue
            if cmd == "hello":
                self._out({"event": "hello", "protocol": PROTOCOL})
            elif cmd == "status":
                self._out({"event": "status", **self.status()})
            elif cmd == "upload":
                self.upload(c.get("name", "job.nc"), c.get("text", ""))
            elif cmd == "mdi":
                self.mdi(c.get("line", ""))
            elif cmd in ("home", "start", "pause", "unpause", "stop", "estop", "clear"):
                getattr(self, cmd)()
            else:
                self._out({"event": "bad_command", "text": raw})

    def _out(self, obj: dict) -> None:
        self.__dict__.setdefault("_outq", []).append((json.dumps(obj) + "\n").encode())

    def readline(self) -> bytes:
        q = self.__dict__.setdefault("_outq", [])
        return q.pop(0) if q else b""

    def pulse_reset(self) -> None:
        """Power cycle: the controller boots unhomed with positions zeroed."""
        with self.lock:
            self._reset_state()
            self._set("xx", "READY")
            self._set("cycle", "idle")

    def close(self) -> None:
        pass


# ---------------------------------------------------------------- the network server
GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def _ws_frame(text: str) -> bytes:
    data = text.encode()
    n = len(data)
    if n < 126:
        head = struct.pack("!BB", 0x81, n)
    elif n < 65536:
        head = struct.pack("!BBH", 0x81, 126, n)
    else:
        head = struct.pack("!BBQ", 0x81, 127, n)
    return head + data


def _ws_read(sock: socket.socket) -> tuple[int, bytes] | None:
    def exact(k: int) -> bytes:
        buf = b""
        while len(buf) < k:
            c = sock.recv(k - len(buf))
            if not c:
                raise ConnectionError("closed")
            buf += c
        return buf
    b0, b1 = exact(2)
    op, n = b0 & 0x0F, b1 & 0x7F
    if n == 126:
        n = struct.unpack("!H", exact(2))[0]
    elif n == 127:
        n = struct.unpack("!Q", exact(8))[0]
    mask = exact(4) if b1 & 0x80 else b"\0\0\0\0"
    data = bytes(c ^ mask[i % 4] for i, c in enumerate(exact(n)))
    return op, data


class _Handler(BaseHTTPRequestHandler):
    server_version = "bbctrl-sim"
    sim: BbctrlSim

    def log_message(self, *a) -> None:  # quiet
        pass

    def _json(self, code: int, obj) -> None:
        body = json.dumps(obj, separators=(",", ":")).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> bytes:
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""

    def do_GET(self) -> None:  # noqa: N802
        sim = self.server.sim
        path = unquote(self.path.split("?", 1)[0])
        if path == "/websocket" and self.headers.get("Upgrade", "").lower() == "websocket":
            return self._websocket()
        if path == "/api/config/load":
            return self._json(200, self.server.config_json)
        if path.startswith("/api/file/"):
            try:
                text = sim.select(path[len("/api/file/"):])
            except KeyError:
                return self._json(400, {"message": "Unable to read file - doesn't appear to be GCode.", "code": 400})
            body = text.encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/api/state":  # this simulator's own: the whole variable set
            return self._json(200, sim.snapshot())
        return self._json(404, {"message": "Not found", "code": 404})

    def do_DELETE(self) -> None:  # noqa: N802
        path = unquote(self.path.split("?", 1)[0])
        if path.startswith("/api/file"):
            self.server.sim.delete(path[len("/api/file/"):] if path.startswith("/api/file/") else None)
            return self._json(200, "ok")
        return self._json(405, {"message": "Method Not Allowed", "code": 405})

    def do_PUT(self) -> None:  # noqa: N802
        sim = self.server.sim
        path = unquote(self.path.split("?", 1)[0])
        raw = self._body()
        try:
            if path.startswith("/api/file/"):
                sim.upload(path[len("/api/file/"):], raw.decode(errors="replace"))
                return self._json(200, "ok")
            js = json.loads(raw) if raw else {}
            m = re.fullmatch(r"/api/home(?:/([xyzabcXYZABC])(/set|/clear)?)?", path)
            if m:
                if m.group(2) == "/clear":
                    sim.unhome(m.group(1))
                else:
                    sim.home(m.group(1))
                return self._json(200, "ok")
            simple = {"/api/start": sim.start, "/api/estop": sim.estop, "/api/clear": sim.clear,
                      "/api/stop": sim.stop, "/api/pause": sim.pause, "/api/unpause": sim.unpause,
                      "/api/pause/optional": lambda: sim.set_optional_pause(True)}
            if path in simple:
                simple[path]()
                return self._json(200, "ok")
            m = re.fullmatch(r"/api/position/([xyzabcXYZABC])", path)
            if m:
                sim.set_position(m.group(1), float(js["position"]))
                return self._json(200, "ok")
            m = re.fullmatch(r"/api/override/(feed|speed)/([\d.]+)", path)
            if m:
                (sim.override_feed if m.group(1) == "feed" else sim.override_speed)(float(m.group(2)))
                return self._json(200, "ok")
            if path == "/api/jog":
                js.pop("ts", None)
                sim.jog(js)
                return self._json(200, "ok")
        except (ValueError, KeyError, RuntimeError) as e:
            return self._json(400, {"message": str(e), "code": 400})
        return self._json(404, {"message": "Not found", "code": 404})

    def _websocket(self) -> None:
        sim = self.server.sim
        key = self.headers.get("Sec-WebSocket-Key", "")
        acc = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
        self.send_response(101, "Switching Protocols")
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", acc)
        self.end_headers()
        self.wfile.flush()
        sock = self.connection
        wlock = threading.Lock()
        alive = threading.Event()
        alive.set()

        def send(obj) -> None:
            with wlock:
                sock.sendall(_ws_frame(json.dumps(obj, separators=(",", ":"))))

        def reader() -> None:
            try:
                while alive.is_set():
                    fr = _ws_read(sock)
                    op, data = fr
                    if op == 8:
                        break
                    if op == 1:
                        sim.mdi(data.decode(errors="replace").strip())
                    elif op == 9:
                        with wlock:
                            sock.sendall(bytes([0x8A, len(data)]) + data)
            except (OSError, ConnectionError):
                pass
            alive.clear()

        threading.Thread(target=reader, daemon=True).start()
        try:
            send(sim.snapshot())
            last_hb, n = time.monotonic(), 0
            seen = dict(sim.snapshot())
            while alive.is_set() and not self.server.stopping.is_set():
                time.sleep(0.25)  # State.py: changes are pushed at most every 0.25 s
                cur = sim.snapshot()
                diff = {k: v for k, v in cur.items() if seen.get(k, object()) != v}
                if diff:
                    send(diff)
                    seen.update(diff)
                if time.monotonic() - last_hb >= 3.0:
                    send({"heartbeat": n})
                    n += 1
                    last_hb = time.monotonic()
        except OSError:
            pass
        alive.clear()


class BbctrlServer:
    """The simulated control on host:port: HTTP API + websocket (see the module docstring)."""

    def __init__(self, sim: BbctrlSim, host: str = "127.0.0.1", port: int = DEFAULT_PORT) -> None:
        if port in FORBIDDEN_PORTS:
            raise ValueError(f"port {port} belongs to the real machine or another service")
        self.sim = sim
        self.httpd = ThreadingHTTPServer((host, port), _Handler)
        self.httpd.daemon_threads = True
        self.httpd.sim = sim
        self.httpd.stopping = threading.Event()
        self.httpd.config_json = config_json(sim.cfg)
        self.host, self.port = host, self.httpd.server_address[1]
        self._t = threading.Thread(target=self.httpd.serve_forever, daemon=True, name="sim-bbctrl-http")
        self._t.start()
        self._stop = threading.Event()
        self._poll = threading.Thread(target=self._poller, daemon=True, name="sim-bbctrl-clock")
        self._poll.start()

    def _poller(self) -> None:
        while not self._stop.wait(0.05):
            self.sim.status()

    def close(self) -> None:
        self._stop.set()
        self.httpd.stopping.set()
        self.httpd.shutdown()
        self.httpd.server_close()


def config_json(cfg: BbctrlConfig) -> dict:
    """GET /api/config/load: the parts of the controller's config.json this simulator uses, under
    the config's own key names (config-template.json)."""
    motors = []
    for a in "xyyz":  # motors 0..3: X, Y, Y (the second Y motor), Z, as Onefinity maps them
        m = cfg.motors[a]
        motors.append({"axis": m.axis, "travel-per-rev": m.travel_per_rev, "microsteps": m.microsteps,
                       "step-angle": m.step_angle, "max-velocity": m.max_velocity, "max-accel": m.max_accel,
                       "max-jerk": m.max_jerk, "min-soft-limit": m.min_soft_limit,
                       "max-soft-limit": m.max_soft_limit, "homing-mode": m.homing_mode,
                       "search-velocity": m.search_velocity, "zero-backoff": m.zero_backoff,
                       "enabled": m.enabled})
    return {"settings": {"junction-accel": cfg.junction_accel, "max-deviation": cfg.max_deviation, "units": "METRIC"},
            "tool": {"min-spin": cfg.min_spin, "max-spin": cfg.max_spin},
            "probe": {"probe-zdim": cfg.probe_zdim}, "motors": motors,
            "gcode": {"program-start": cfg.program_start, "tool-change": cfg.tool_change}}


def serve(spec, argv: list[str] | None = None):
    """simmachine's network hook (gserve --sim <a bbctrl machine>): this control for the machine the
    core built, on --bbctrl-port (default: any free port). Returns (server, info)."""
    argv = list(argv or [])
    port = DEFAULT_PORT
    if "--bbctrl-port" in argv:
        port = int(argv[argv.index("--bbctrl-port") + 1])
    cfg = config_from_spec(spec)
    srv = BbctrlServer(BbctrlSim(cfg), port=port)
    return srv, {"module": "controllers/sim_bbctrl.py", "host": srv.host, "port": srv.port,
                 "http": f"http://{srv.host}:{srv.port}/api/", "websocket": f"ws://{srv.host}:{srv.port}/websocket",
                 "assumptions": dict(cfg.assumptions),
                 "connect": "no Studio adapter for this control yet: upload with PUT /api/file/<name>, then PUT /api/start"}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m controllers.sim_bbctrl", description=__doc__.split("\n\n")[0])
    p.add_argument("--preset", default="onefinity-woodworker")
    p.add_argument("--option", action="append", default=[], help="a sim option of the preset (z20)")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=DEFAULT_PORT)
    a = p.parse_args(argv)
    cfg = config_from_preset(a.preset, a.option)
    srv = BbctrlServer(BbctrlSim(cfg), host=a.host, port=a.port)
    print(f"Simulated {cfg.name} controller (Buildbotics fork) on http://{srv.host}:{srv.port}/ "
          f"(websocket /websocket)", flush=True)
    for k, v in cfg.assumptions.items():
        print(f"  assumption {k}: {v}", flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        srv.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
