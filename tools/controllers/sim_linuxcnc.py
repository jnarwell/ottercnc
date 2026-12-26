"""A simulated LinuxCNC / Tormach PathPilot mill on the network: studio-bridge (the real bridge
code, studio-bridge/ in this repo) in front of a simulated LinuxCNC built from a machine preset,
so Studio's LinuxCNC adapter (controllers/linuxcnc.py) talks to it exactly as to a real machine.

  uv run python -m controllers.sim_linuxcnc [--preset tormach-1100mx] [--port 8886] [--host 127.0.0.1]
                                            [--no-atc] [--no-rotary] [--root DIR] [--max-level full]
  -> prints a pairing code; Studio > Machines > Add a machine > LinuxCNC, 127.0.0.1:8886.

  sim = LinuxCNCSim.from_preset("tormach-1100mx", port=8886); token = sim.token()
  client = BridgeClient("127.0.0.1", sim.port, token, level="full").start()

What it adds to studio_bridge.fake_linuxcnc.World (which it extends, never edits):
  - a config written from the preset's `sim` block: PathPilot-style inch machine (the 1100MX
    runs PathPilot in inch; UM10586 uses "G20 G53 G1 Z0 F20"), travel, per-axis max feed and
    acceleration from Tormach's kinematics page, optional A axis, the tool table, and a
    simulator HAL file (so describe() says mode "sim" and f-error is labelled synthetic);
  - motion with per-axis acceleration (trapezoid per block, exact stop at block ends; LinuxCNC
    blends under G64, this sim does not, which makes cycle time an upper bound);
  - M6 as PathPilot documents it (UM10586 10.4.4): with an ATC and the tool in the carousel, Z
    goes to the tool change position, the tray loads the tool, the program carries on; without an
    ATC, or a tool not in the carousel, the spindle stops, the program pauses, the operator changes
    the tool and presses Cycle Start (the bridge's `resume`). T, M61 Q, G43 H, G49 as in LinuxCNC;
  - following error per servo joint, e = c_v v + c_a a + c_f sign(v) (the model in
    servo_ferror.py); the A axis is a stepper drive (Tormach's 4th-axis driver kit), f-error 0;
  - ATC state on simulator-only HAL pins (sim.atc.*), readable through the bridge's hal_pins, so a
    3D view can move the tray. These pin names are this simulator's, not PathPilot's.

Numbers come from the preset; where the preset has none (servo loop coefficients, the A axis
speed, the tray's cycle time are not published by Tormach) the sim says so in `assumptions`.
Binds 127.0.0.1 unless told otherwise. Port 8886 by default; never 8765, 8790, 8820, 8830.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

TOOLS = Path(__file__).resolve().parents[1]
BRIDGE_DIR = TOOLS.parent / "studio-bridge"
LIBRARY = TOOLS / "studioapi" / "library"
DEFAULT_PORT = 8886
FORBIDDEN_PORTS = (8765, 8790, 8820, 8830)
IN = 25.4

if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from studio_bridge import fake_linuxcnc as FL

# simulator-only HAL pins: name in the bridge's telemetry "hal" -> pin in the fake
ATC_PINS = {"atc_tray_in": "sim.atc.tray-in", "atc_pocket": "sim.atc.pocket", "atc_busy": "sim.atc.busy",
            "tool_change_request": "sim.tool-change-request", "tool_in_spindle": "sim.tool-in-spindle"}


# ---------------------------------------------------------------- the spec, from the preset
@dataclass
class PathPilotSpec:
    """What the simulated control needs, in machine units (inch, degree, second)."""
    name: str = "Tormach 1100MX"
    travel_in: tuple[float, float, float] = (18.0, 11.0, 16.25)
    max_vel_in_s: tuple[float, float, float] = (5.0, 5.0, 230 / 60)
    accel_in_s2: tuple[float, float, float] = (30.0, 30.0, 19.1)
    spindle_rpm: tuple[float, float] = (70.0, 10000.0)
    pockets: int | None = 12           # None: no ATC (manual tool changes)
    tc_z_in: float = 0.0               # tool change Z (machine), set per machine with "Set TC POS"
    tray_s: float = 0.0                # tray load/unload time: not published (assumption)
    rotary: dict | None = None         # {"option": ..., "max_vel_deg_s": None | float}
    servo: dict = field(default_factory=lambda: {"c_v_s": 0.0004, "c_a_s2": 0.0, "c_f_mm": 0.0006})
    tools: list[dict] = field(default_factory=list)   # [{"tool": 1, "pocket": 1, "z_in": 0, "d_in": 0}]
    assumptions: dict = field(default_factory=dict)
    sources: dict = field(default_factory=dict)

    @property
    def axes(self) -> str:
        return "XYZA" if self.rotary else "XYZ"

    @classmethod
    def from_preset(cls, preset: str | dict = "tormach-1100mx", *, atc: bool | None = True,
                    rotary: bool | str | None = True) -> PathPilotSpec:
        """atc / rotary: True fits the preset's fitted block, else its sim.options add-on (options.atc;
        the first option with a rotary, or the option named by a string); False leaves it off."""
        d = preset if isinstance(preset, dict) else json.loads((LIBRARY / f"{preset}.json").read_text())
        prof = d.get("profile", d)
        params = prof.get("params", {})
        sim = d.get("sim") or prof.get("sim") or {}
        ctl = (sim.get("controller") or {}).get("settings") or {}
        opts = sim.get("options") or {}

        def pv(key: str, default: float | None = None) -> Any:
            v = params.get(key, {})
            return v.get("value", default) if isinstance(v, dict) else default

        trav = tuple(float(ctl.get(f"travel_{a.lower()}_in") or (pv(f"travel_{a.lower()}_mm") or 0) / IN)
                     for a in "XYZ")
        vel = tuple(float(ctl.get(f"max_velocity_{a.lower()}_in_s") or (pv(f"max_rate_{a.lower()}_mm_min") or 0)
                          / IN / 60) for a in "XYZ")
        acc = tuple(float(ctl.get(f"max_acceleration_{a.lower()}_in_s2") or (pv(f"accel_{a.lower()}_mm_s2") or 0)
                          / IN) for a in "XYZ")
        tc = sim.get("tool_changer") or None
        if tc is None and atc:
            tc = (opts.get("atc") or {}).get("tool_changer")
        if atc is False:
            tc = None
        ro = sim.get("rotary") or None
        if ro is None and rotary:
            name = rotary if isinstance(rotary, str) else next((k for k, v in opts.items() if (v or {}).get("rotary")), None)
            ro = (opts.get(name) or {}).get("rotary") if name else None
        if rotary is False:
            ro = None
        sp = sim.get("spindle") or {}
        rpm = tuple(sp.get("rpm") or (0.0, pv("spindle_max_rpm", 0.0)))
        assumptions = {}
        servo = {"c_v_s": pv("servo_lag_s"), "c_a_s2": pv("servo_accel_lag_s2"), "c_f_mm": pv("servo_friction_mm")}
        for k2, synth in (("c_v_s", 0.0004), ("c_a_s2", 0.0), ("c_f_mm", 0.0006)):
            v = servo[k2]
            if isinstance(v, dict):  # an axis map: one value for the sim
                v = next((float(x) for x in v.values() if x is not None), None)
            if v is None:
                servo[k2] = synth
                assumptions[f"servo.{k2}"] = (f"{synth}: synthetic (studio_bridge.fake_linuxcnc's closed-loop "
                                              "default); Tormach publishes no servo loop data")
            else:
                servo[k2] = float(v)
        tray = None if tc is None else tc.get("change_s")
        if tc is not None and tray is None:
            assumptions["tool_changer.tray_s"] = ("0: the ATC's cycle time is not published; the sim times only "
                                                  "the Z move to the tool change position")
        if ro is not None and ro.get("max_vel_deg_s") is None:
            assumptions["rotary.max_vel_deg_s"] = ("not published: the sim uses fake_linuxcnc's default "
                                                   "50 deg/s and 500 deg/s^2")
        return cls(name=prof.get("name", "LinuxCNC mill"), travel_in=trav, max_vel_in_s=vel, accel_in_s2=acc,
                   spindle_rpm=(float(rpm[0]), float(rpm[1])),
                   pockets=(int(tc["pockets"]) if tc else None), tray_s=float(tray or 0.0),
                   tc_z_in=float(ctl.get("tool_change_z_in", 0.0)), rotary=ro, servo=servo,
                   tools=list(ctl.get("tools") or []), assumptions=assumptions,
                   sources={"preset": prof.get("id"), "controller": (sim.get("controller") or {}).get("source")})


STAND_IN = ("a LinuxCNC / PathPilot control is reached over the network through studio-bridge, not a serial "
            "stream: controllers/sim_linuxcnc.py runs beside the bench (serve) and Studio's LinuxCNC adapter "
            "talks to it; the bench's serial path (the Learn tests' instruments) runs on SimGrbl (Grbl 1.1) "
            "with this machine's axes, which is not PathPilot.")


def serve(spec, argv: list[str] | None = None):
    """simmachine's network hook (gserve --sim <a linuxcnc machine>): this simulator for the machine the
    core built (simmachine.spec.SimSpec), with its fitted options, on --linuxcnc-port (default 8886; a
    free port if that one is taken). Travel, rates and accelerations come from the spec, so the network
    control and the bench agree for every configure option. Returns (LinuxCNCSim, info)."""
    argv = list(argv or [])
    port = DEFAULT_PORT
    if "--linuxcnc-port" in argv:
        port = int(argv[argv.index("--linuxcnc-port") + 1])
    st = dict((spec.controller or {}).get("settings") or {})
    for a in "XYZ":
        al = a.lower()
        st[f"travel_{al}_in"] = float(spec.travel[a]) / IN
        st[f"max_velocity_{al}_in_s"] = float(spec.axes[a]["max_rate_mm_min"]) / IN / 60.0
        st[f"max_acceleration_{al}_in_s2"] = float(spec.axes[a]["accel_mm_s2"]) / IN
    d = {"profile": {"id": spec.id, "name": spec.name, "params": spec.params},
         "sim": {"controller": {**(spec.controller or {}), "settings": st}, "spindle": spec.spindle,
                 "tool_changer": spec.tool_changer, "rotary": spec.rotary}}
    ps = PathPilotSpec.from_preset(d, atc=bool(spec.tool_changer), rotary=bool(spec.rotary))
    try:
        sim = LinuxCNCSim(ps, port=port)
    except OSError:
        sim = LinuxCNCSim(ps, port=0)
    return sim, {"module": "controllers/sim_linuxcnc.py", "host": sim.host, "port": sim.port,
                 "pairing_code": sim.pair_code(), "assumptions": dict(ps.assumptions),
                 "connect": f"Studio > Machines > Add a machine > LinuxCNC, {sim.host}:{sim.port}"}


# ---------------------------------------------------------------- the LinuxCNC configuration
def write_config(spec: PathPilotSpec, folder: str | Path) -> Path:
    """A PathPilot-style INI + tool table + simulator HAL in `folder` (its path names 'tormach' so
    the bridge's deployment heuristic says pathpilot). Returns the INI path."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    ax = spec.axes
    L = [f"# Written by OtterCNC controllers/sim_linuxcnc.py for {spec.name} (a simulator, not Tormach's file).",
         "# Values from the preset's sim block; keys LinuxCNC's (ini-config.adoc).",
         "[EMC]", "VERSION = 1.1", f"MACHINE = {spec.name} (OtterCNC simulator)",
         "[DISPLAY]", "DISPLAY = tormach_mill_ui.py", "",
         "[EMCMOT]", "SERVO_PERIOD = 1000000", "",
         "[HAL]", "HALFILE = sim-pathpilot.hal", "",
         "[KINS]", f"KINEMATICS = trivkins coordinates={ax}", f"JOINTS = {len(ax)}", "",
         "[TRAJ]", f"COORDINATES = {ax}", "LINEAR_UNITS = inch", "ANGULAR_UNITS = degree",
         f"MAX_LINEAR_VELOCITY = {max(spec.max_vel_in_s):.6g}", f"MAX_LINEAR_ACCELERATION = {max(spec.accel_in_s2):.6g}",
         "", "[EMCIO]", "TOOL_TABLE = tool.tbl", "",
         "[SPINDLE_0]", f"MIN_FORWARD_VELOCITY = {spec.spindle_rpm[0]:g}", f"MAX_FORWARD_VELOCITY = {spec.spindle_rpm[1]:g}", ""]
    for j, a in enumerate(ax):
        if a == "A":
            v = (spec.rotary or {}).get("max_vel_deg_s")
            body = ["MIN_LIMIT = -99999", "MAX_LIMIT = 99999"] + ([f"MAX_VELOCITY = {v:g}"] if v else [])
            L += ["[AXIS_A]"] + body + ["", f"[JOINT_{j}]", "TYPE = ANGULAR", "HOME = 0"] + body + ["HOME_SEQUENCE = 2", ""]
            continue
        i = "XYZ".index(a)
        body = [f"MIN_LIMIT = {-spec.travel_in[i]:.6g}", "MAX_LIMIT = 0.0001",
                f"MAX_VELOCITY = {spec.max_vel_in_s[i]:.6g}", f"MAX_ACCELERATION = {spec.accel_in_s2[i]:.6g}"]
        L += [f"[AXIS_{a}]"] + body + ["", f"[JOINT_{j}]", "TYPE = LINEAR", "HOME = 0"] + body
        L += [f"HOME_SEQUENCE = {0 if a == 'Z' else 1}", ""]
    (folder / "tormach_mill_base.ini").write_text("\n".join(L) + "\n")
    tools = spec.tools or [{"tool": t, "pocket": t} for t in range(1, (spec.pockets or 0) + 1)]
    rows = [f"T{t['tool']} P{t.get('pocket', t['tool'])} Z{float(t.get('z_in', 0.0)):.4f} D{float(t.get('d_in', 0.0)):.4f}"
            f" ;{t.get('comment', '')}" for t in tools]
    (folder / "tool.tbl").write_text("\n".join(rows) + ("\n" if rows else ""))
    (folder / "sim-pathpilot.hal").write_text(
        "# simulator HAL (sim_linuxcnc.py): no hardware driver; joints close the loop in the simulator\n"
        + "".join(f"net {a.lower()}-pos-cmd joint.{j}.motor-pos-cmd => sim_axis.{j}.pos-cmd\n" for j, a in enumerate(ax)))
    return folder / "tormach_mill_base.ini"


# ---------------------------------------------------------------- the simulated control
class _Action:
    """A queued non-motion step: a tool change (ATC or manual)."""

    def __init__(self, kind: str, tool: int, lineno: int, duration: float = 0.0) -> None:
        self.kind, self.tool, self.lineno, self.duration = kind, tool, lineno, duration
        self.t0: float | None = None
        self.waiting = False


class PathPilotWorld(FL.World):
    """fake_linuxcnc.World plus acceleration, M6 / T / G43, and a servo f-error model."""

    def __init__(self, ini_path: str, spec: PathPilotSpec, clock: Callable[[], float] = time.monotonic) -> None:
        self.spec = spec
        super().__init__(ini_path, clock=clock, closed_loop=True, version="2.9.0 (PathPilot-style simulator)")

    def reset_state(self) -> None:
        super().reset_state()
        with self.lock:
            tt = self.desc["tool_table"]["tools"]
            self.tools = {t["tool"]: t for t in tt}
            n = self.spec.pockets or 0
            self.carousel = {t["pocket"]: t["tool"] for t in tt if 1 <= t["pocket"] <= n}  # pocket -> tool
            self.tool_in_spindle = 0
            self.tool_prep = 0
            self.tool_changes = 0
            self.seg_v = 0.0
            self.seg_s = 0.0
            self.prev_vel = {a: 0.0 for a in self.axes}
            self.hal.update({p: 0.0 for p in ATC_PINS.values()})

    def stop_motion(self) -> None:
        super().stop_motion()
        self.seg_v = self.seg_s = 0.0
        if hasattr(self, "hal"):
            self.hal.update({ATC_PINS["atc_busy"]: 0.0, ATC_PINS["atc_tray_in"]: 0.0,
                             ATC_PINS["tool_change_request"]: 0.0})

    # ---- interpreter: tool words before the base parser's motion words
    def parse_line(self, line: str, lineno: int) -> str | None:
        s = FL.re.sub(r"\(.*?\)", "", line.split(";")[0]).strip().upper()
        words = [(w, float(n)) for w, n in FL._WORD.findall(s)]
        ms = {int(n) for w, n in words if w == "M"}
        gs = {round(n, 1) for w, n in words if w == "G"}
        t = next((int(n) for w, n in words if w == "T"), None)
        if t is not None:
            if t < 0 or t > 1000:
                return f"T{t} on line {lineno}: tool numbers are 0-1000"
            self.tool_prep = t
        if 61 in ms:
            q = next((int(n) for w, n in words if w == "Q"), None)
            if q is None or q < 0:
                return f"M61 on line {lineno} needs Q (tool number, 0 or greater)"
            self.tool_in_spindle = q
        if 6 in ms:
            self._queue_tool_change(self.tool_prep, lineno)
        if 43.0 in gs:
            h = next((int(n) for w, n in words if w == "H"), None)
            tool = self.tool_prep if (6 in ms) else self.tool_in_spindle
            tool = tool if h is None else h
            self.tool_offset["Z"] = float(self.tools.get(tool, {}).get("z_mm", 0.0)) / self.k
        if 49.0 in gs:
            self.tool_offset["Z"] = 0.0
        return super().parse_line(line, lineno)

    def _queue_tool_change(self, tool: int, lineno: int) -> None:
        if tool == self.tool_in_spindle and not any(isinstance(q[0], _Action) for q in self.queue):
            return
        in_carousel = self.spec.pockets is not None and (tool == 0 or tool in self.carousel.values())
        if in_carousel:
            lo, hi, v, _ = self._lim("Z")
            z = min(max(self.spec.tc_z_in, lo), hi)
            self.queue.append(({"Z": z}, v, lineno))          # Z to the tool change position, at Z's max feed
            self.queue.append((_Action("atc", tool, lineno, self.spec.tray_s), 0.0, lineno))
        else:
            self.queue.append((_Action("manual", tool, lineno), 0.0, lineno))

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
            if self.task_state != FL.STATE_ON or dt == 0:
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
                head = self.queue[0]
                if isinstance(head[0], _Action):
                    self._run_action(head[0], now)
                else:
                    self._step_segment(head, dt, moved)
            elif self.queue and self.paused and isinstance(self.queue[0][0], _Action):
                self._run_action(self.queue[0][0], now)
            if not self.queue and not self.jog and self.interp_state == FL.INTERP_READING:
                if self.task_mode == FL.MODE_AUTO and self.current_line < len(self.program):
                    self._feed_program()
                if not self.queue:
                    self.interp_state = FL.INTERP_IDLE
            self.vel = {a: moved[a] / dt for a in self.axes}
            acc = {a: (self.vel[a] - self.prev_vel[a]) / dt for a in self.axes}
            self.prev_vel = dict(self.vel)
            sv = self.spec.servo
            for j, a in enumerate(self.joint_axis):
                if a is None:
                    continue
                v = self.vel[a]
                if a in "ABC":
                    e = 0.0   # the 4th axis is a stepper drive: the command is the feedback
                else:
                    sgn = 1.0 if v > 1e-6 else -1.0 if v < -1e-6 else 0.0
                    e = sv["c_v_s"] * v + sv["c_a_s2"] * acc[a] + sgn * sv["c_f_mm"] / self.k
                self.ferror[j] = e
                self.ferror_high[j] = max(self.ferror_high[j], abs(e))
            self.hal["spindle.0.speed-in"] = self.spindle["speed"] * self.spindle["direction"] / 60.0
            self.hal[ATC_PINS["tool_in_spindle"]] = float(self.tool_in_spindle)

    def _step_segment(self, head: tuple, dt: float, moved: dict) -> None:
        tgt, vel, line = head
        self.motion_line = line
        d = {a: tgt.get(a, self.pos[a]) - self.pos[a] for a in self.axes}
        dist = math.sqrt(sum(x * x for x in d.values()))
        if dist < 1e-9:
            self.queue.popleft()
            self.seg_v = self.seg_s = 0.0
            return
        u = {a: d[a] / dist for a in self.axes}
        vcap = min(vel * self.feedrate * self.adaptive_feed, self.maxvel_units)
        acap = math.inf
        for a in self.axes:
            if abs(u[a]) > 1e-12:
                _, _, vmax, amax = self._lim(a)
                vcap = min(vcap, vmax / abs(u[a]))
                acap = min(acap, amax / abs(u[a]))
        # trapezoid to a stop at the block end (exact stop), recomputed every step
        v = self.seg_v
        brake = v * v / (2 * acap)
        v = max(v - acap * dt, 0.0) if dist <= brake else min(v + acap * dt, vcap)
        if v <= 0.0:
            v = min(vcap, acap * dt)
        step = v * dt
        if step >= dist:
            for a in self.axes:
                moved[a] = d[a]
                self.pos[a] = tgt.get(a, self.pos[a])
            self.queue.popleft()
            self.seg_v = self.seg_s = 0.0
        else:
            for a in self.axes:
                moved[a] = u[a] * step
                self.pos[a] += moved[a]
            self.seg_v, self.seg_s = v, self.seg_s + step

    def _run_action(self, act: _Action, now: float) -> None:
        if act.kind == "manual":
            if act.t0 is None:   # UM10586 10.4.4: stop the spindle, pause, ask for the tool
                act.t0 = now
                act.waiting = True
                self.spindle.update(direction=0, enabled=0)
                self.paused, self.interp_state = True, FL.INTERP_PAUSED
                self.hal[ATC_PINS["tool_change_request"]] = 1.0
                self.errors.append((FL.OPERATOR_DISPLAY, f"Tool change: put T{act.tool} in the spindle, then press Cycle Start"))
                return
            if self.paused:
                return
            self.tool_in_spindle = act.tool
            self.hal[ATC_PINS["tool_change_request"]] = 0.0
            self._done(act)
            return
        # ATC: the tray comes in, takes the tool in the spindle back to its pocket, loads the new one
        if act.t0 is None:
            act.t0 = now
            self.spindle.update(direction=0, enabled=0)
            pocket = next((p for p, t in self.carousel.items() if t == act.tool), 0)
            self.hal.update({ATC_PINS["atc_busy"]: 1.0, ATC_PINS["atc_tray_in"]: 1.0,
                             ATC_PINS["atc_pocket"]: float(pocket)})
            return   # the tray is in for at least one servo step, so a watcher can see it
        if now - act.t0 < act.duration:
            return
        old = self.tool_in_spindle
        if old and old not in self.carousel.values():
            free = next((p for p in range(1, (self.spec.pockets or 0) + 1) if p not in self.carousel), None)
            if free is not None:
                self.carousel[free] = old
        self.tool_in_spindle = act.tool
        self.hal.update({ATC_PINS["atc_busy"]: 0.0, ATC_PINS["atc_tray_in"]: 0.0})
        self._done(act)

    def _done(self, act: _Action) -> None:
        self.tool_changes += 1
        if self.queue and self.queue[0][0] is act:
            self.queue.popleft()


class _Stat(FL.Stat):
    def poll(self) -> None:
        super().poll()
        w = self._m.world
        with w.lock:
            self.tool_in_spindle = w.tool_in_spindle
            self.pocket_prepped = w.tool_prep
            self.tool_table = tuple(_ToolRow(t["tool"], t["z_mm"] / w.k, t["diameter_mm"] / w.k)
                                    for t in w.tools.values())


@dataclass(frozen=True)
class _ToolRow:
    id: int
    zoffset: float
    diameter: float


def make_fake(world: PathPilotWorld) -> FL.FakeLinuxCNC:
    """The module-shaped fake over this world. The bridge tests `type(lc).__name__ == "FakeLinuxCNC"`
    to keep programs in its own folder, so this stays a FakeLinuxCNC with its stat() replaced."""
    fake = FL.FakeLinuxCNC(world)

    def stat() -> _Stat:
        fake._alive()
        return _Stat(fake)
    fake.stat = stat  # type: ignore[method-assign]
    return fake


# ---------------------------------------------------------------- the network side
class LinuxCNCSim:
    """studio-bridge serving the simulated PathPilot control on host:port (127.0.0.1:8886)."""

    def __init__(self, spec: PathPilotSpec | None = None, *, host: str = "127.0.0.1", port: int = DEFAULT_PORT,
                 root: str | Path | None = None, power_on: bool = True, max_level: str = "full",
                 clock: Callable[[], float] = time.monotonic) -> None:
        if port in FORBIDDEN_PORTS:
            raise ValueError(f"port {port} belongs to the real machine or another service; the sim uses {DEFAULT_PORT}")
        self.spec = spec or PathPilotSpec.from_preset()
        self.root = Path(root) if root else Path(tempfile.mkdtemp(prefix="sim-linuxcnc-"))
        home = self.root / "bridge-home"
        home.mkdir(parents=True, exist_ok=True)
        os.environ.setdefault("STUDIO_BRIDGE_HOME", str(home))  # the bridge's program folder, never ~/.config
        from studio_bridge.config import DEFAULTS, Pairing
        from studio_bridge.control import Bridge
        from studio_bridge.server import BridgeServer
        self.ini = write_config(self.spec, self.root / "tormach-pathpilot")
        self.world = PathPilotWorld(str(self.ini), self.spec, clock=clock)
        if power_on:
            self.world.power_on_and_home()
        self.fake = make_fake(self.world)
        self.cfg = {**DEFAULTS, "max_level": max_level, "hal_pins": dict(ATC_PINS), "name": f"{self.spec.name} (sim)"}
        self.pairing = Pairing(root=str(home))
        self.bridge = Bridge(lambda: self.fake, ini_path=str(self.ini), config=self.cfg)
        self.server = BridgeServer(self.bridge, self.cfg, self.pairing, host=host, port=port)
        self.host, self.port = host, self.server.port
        self.bridge.poll()
        self._stop = threading.Event()
        self.server.start()
        self._poller = threading.Thread(target=self._poll, daemon=True, name="sim-linuxcnc-poll")
        self._poller.start()

    @classmethod
    def from_preset(cls, preset: str | dict = "tormach-1100mx", *, atc: bool | None = True,
                    rotary: bool | str | None = True, **kw: Any) -> LinuxCNCSim:
        return cls(PathPilotSpec.from_preset(preset, atc=atc, rotary=rotary), **kw)

    def _poll(self) -> None:
        while not self._stop.wait(0.05):
            self.bridge.poll()

    def pair_code(self) -> str:
        return self.pairing.new_code()

    def token(self, client: str = "Studio (sim)") -> str:
        """Pair without a person: the sim's own code, used at once."""
        return self.pairing.pair(self.pairing.new_code(), client)

    def close(self) -> None:
        self._stop.set()
        self.server.shutdown()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m controllers.sim_linuxcnc", description=__doc__.split("\n\n")[0])
    p.add_argument("--preset", default="tormach-1100mx")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=DEFAULT_PORT)
    p.add_argument("--root", help="folder for the generated config and the bridge's state (default: a temp folder)")
    p.add_argument("--no-atc", action="store_true", help="no tool changer: M6 asks the operator")
    p.add_argument("--no-rotary", action="store_true", help="no 4th axis")
    p.add_argument("--max-level", default="full", choices=("watch", "override", "full"))
    a = p.parse_args(argv)
    sim = LinuxCNCSim.from_preset(a.preset, atc=not a.no_atc, rotary=not a.no_rotary,
                                  host=a.host, port=a.port, root=a.root, max_level=a.max_level)
    code = sim.pair_code()
    s = sim.spec
    print(f"Simulated {s.name} (PathPilot-style LinuxCNC via studio-bridge) on {sim.host}:{sim.port}\n"
          f"  axes {s.axes}, ATC {f'{s.pockets} pockets' if s.pockets else 'none (manual M6)'}, config {sim.ini}\n"
          f"  PAIRING CODE {code[:3]} {code[3:]} (10 minutes)", flush=True)
    for k2, v in s.assumptions.items():
        print(f"  assumption {k2}: {v}", flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        sim.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
