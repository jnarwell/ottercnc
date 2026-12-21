"""The bridge core: one LinuxCNC, read through `stat` and the error channel, commanded (only
above watch level) through `command`. Every rule that protects the machine lives here, on the
LinuxCNC computer, so no client (Studio, an agent, a script) can get around it.

Integration levels (docs/prior-art/linuxcnc-techniques.md 5.3):
  watch     read only. The command channel is never opened.
  override  + feed override inside bounds (0.5..1.0, steps of at most 0.1), feed hold, stop
            (abort), back to 100 %. Yields to the operator: if the override is not what Studio
            last set, someone moved the slider/knob, and Studio stays out until `reclaim`.
  full      + MDI, programs, jog, home, resume. LinuxCNC's own soft limits, f-error limits and
            homing rules stay in force underneath; nothing here writes HAL pins or the INI.

Granted level = min(what the client asks, the owner's ceiling in config.json, what the machine
allows): on real hardware without an f-error limit on every joint (or one over 5 mm) the
ceiling is watch (techniques.md 5.2, retrofit risk: an encoder sign error is a runaway only
FERROR catches).

Never, at any level: E-stop reset or machine on (a person at the machine does that), queueing
anything across an E-stop/off/abort (lessons #8/#9, LinuxCNC #5004 #4831: a queued MDI ran after
E-stop). Each such transition bumps `epoch`; a request carrying an older epoch is refused, so a
plan made before an E-stop cannot run after it.
"""
from __future__ import annotations

import collections
import logging
import math
import os
import re
import threading
import time
from typing import Any, Callable, Deque, Dict, List, Optional

from .config import LEVELS, level_index
from .discover import ini_from_proc, linuxcnc_version
from .ini import Ini, IniError
from .machine import AXIS_LETTERS, describe

log = logging.getLogger("studio-bridge")

OVERRIDE_BOUNDS = {"stock": (0.5, 1.0, 0.1), "pathpilot": (0.5, 1.0, 0.1), "mesa-retrofit": (0.5, 1.0, 0.1)}
FERROR_MAX_MM = 5.0
SAMPLE_MAX_S = 60.0
SAMPLE_MAX_HZ = 500.0
PROGRAM_MAX_BYTES = 20 * 1024 * 1024
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}\.(ngc|nc|tap|gcode)$")
_UNITS_WORD = re.compile(r"\bG\s*2[01](?![\d.])", re.I)


class Refused(Exception):
    """A request this machine, in its state and level, will not do. code is machine-readable,
    message is for a person, hint says what to do instead."""

    def __init__(self, code: str, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.code, self.message, self.hint = code, message, hint

    def as_dict(self) -> Dict[str, str]:
        return {"code": self.code, "message": self.message, "hint": self.hint}


class HalReader:
    """Optional HAL pins (spindle speed feedback, spindle load), read at most twice a second.
    `getter(pin) -> value` comes from the `hal` module, `halcmd -s getp`, or the fake."""

    def __init__(self, pins: Dict[str, str], getter: Optional[Callable[[str], Any]], clock=time.monotonic) -> None:
        self.pins = {"spindle_speed_rps": "spindle.0.speed-in", **pins}
        self.getter = getter
        self.clock = clock
        self.values: Dict[str, Any] = {}
        self.errors: Dict[str, str] = {}
        self._t = -1.0

    def read(self) -> Dict[str, Any]:
        if self.getter is None or self.clock() - self._t < 0.5:
            return self.values
        self._t = self.clock()
        out = {}
        for name, pin in self.pins.items():
            try:
                out[name] = float(self.getter(pin))
                self.errors.pop(name, None)
            except Exception as exc:  # noqa: BLE001 - a missing pin is data, not a crash
                self.errors[name] = f"{pin}: {exc}"
        self.values = out
        return out


def default_hal_getter(module: Any) -> Optional[Callable[[str], Any]]:
    if hasattr(module, "hal_get"):
        return module.hal_get
    try:
        import hal  # type: ignore  # LinuxCNC's own HAL python module, on the LinuxCNC host
        if hasattr(hal, "get_value"):
            return hal.get_value
    except ImportError:
        pass
    import subprocess

    def halcmd(pin: str) -> float:
        out = subprocess.run(["halcmd", "-s", "getp", pin], capture_output=True, text=True, timeout=2, check=True)
        v = out.stdout.strip()
        return {"TRUE": 1.0, "FALSE": 0.0}.get(v, float(v) if v else math.nan)
    return halcmd


class Bridge:
    def __init__(self, module_loader: Callable[[], Any], ini_path: Optional[str] = None,
                 config: Optional[Dict[str, Any]] = None, clock=time.monotonic) -> None:
        self.loader = module_loader
        self.ini_arg = ini_path
        self.cfg = config or {"max_level": "watch", "hal_pins": {}}
        self.clock = clock
        self.lock = threading.RLock()
        self.lc: Any = None
        self.stat: Any = None
        self.err: Any = None
        self.cmd: Any = None
        self.up = False
        self.down_reason = "not connected yet"
        self.machine: Optional[Dict[str, Any]] = None
        self.version: Dict[str, Any] = {"version": None, "series": None, "source": "not checked"}
        self.k = 1.0
        self.epoch = 0
        self._was_on = False
        self.errors: Deque[Dict[str, Any]] = collections.deque(maxlen=500)
        self.err_seq = 0
        self.ovr_set: Optional[float] = None
        self.yielded = False
        self.hal: Optional[HalReader] = None
        self._next_try = 0.0
        self._backoff = 0.5
        self.restarts = 0

    # ------------------------------------------------------------------ connection
    def connect(self) -> bool:
        """(Re)attach to LinuxCNC. Never raises; sets up/down_reason. Survives LinuxCNC restarts
        and GUI changes: the INI is re-read every time, since a different config may be running."""
        with self.lock:
            if self.clock() < self._next_try:
                return self.up
            try:
                lc = self.loader()
                st = lc.stat()
                st.poll()
                errc = lc.error_channel()
            except ImportError as exc:
                return self._down(f"the linuxcnc Python module is not importable here ({exc}): run the bridge "
                                  "with the Python LinuxCNC uses (doctor shows which)")
            except Exception as exc:  # noqa: BLE001 - linuxcnc.error and friends
                return self._down(f"LinuxCNC is not running ({exc})")
            self.lc, self.stat, self.err, self.cmd = lc, st, errc, None
            ini = getattr(st, "ini_filename", None) or ini_from_proc() or self.ini_arg
            try:
                self.machine = self._describe(ini)
            except IniError as exc:
                return self._down(str(exc))
            if not self.up and self.restarts:
                self.epoch += 1
                self._log("text", "LinuxCNC (re)connected: Studio must re-check state before commanding")
            self.up, self.down_reason = True, ""
            self.restarts += 1
            self._backoff = 0.5
            self.hal = HalReader(dict(self.cfg.get("hal_pins") or {}), default_hal_getter(lc), self.clock)
            log.info("attached to LinuxCNC %s, INI %s", self.version.get("version"), ini)
            return True

    def _describe(self, ini_path: Optional[str]) -> Dict[str, Any]:
        if not ini_path:
            raise IniError("LinuxCNC is running but its INI path is unknown: pass --ini")
        ini = Ini.read(ini_path)
        self.version = linuxcnc_version(self.lc)
        snap = {k: getattr(self.stat, k, None) for k in ("linear_units", "axis_mask", "joints", "kinematics_type",
                                                         "cycle_time", "max_velocity", "max_acceleration", "spindles")}
        m = describe(ini, snap, self.version)
        self.k = m["units"]["mm_per_unit"]
        return m

    def _down(self, reason: str) -> bool:
        if self.up:
            self.epoch += 1
            self._log("error", f"lost LinuxCNC: {reason}")
        self.up, self.down_reason = False, reason
        self.lc = self.stat = self.err = self.cmd = None
        self._next_try = self.clock() + self._backoff
        self._backoff = min(self._backoff * 2, 5.0)
        return False

    def describe_offline(self) -> Optional[Dict[str, Any]]:
        """The INI alone, for doctor and for Studio before LinuxCNC starts."""
        p = self.ini_arg or ini_from_proc()
        if not p:
            return None
        return describe(Ini.read(p), None, self.version)

    # ------------------------------------------------------------------ errors
    def _log(self, kind: str, text: str) -> None:
        self.err_seq += 1
        self.errors.append({"seq": self.err_seq, "t": time.time(), "kind": kind, "text": text})

    def _drain(self) -> None:
        lc = self.lc
        kinds = {}
        for name, kind in (("NML_ERROR", "error"), ("OPERATOR_ERROR", "error"), ("NML_TEXT", "text"),
                           ("OPERATOR_TEXT", "text"), ("NML_DISPLAY", "display"), ("OPERATOR_DISPLAY", "display")):
            if hasattr(lc, name):
                kinds[getattr(lc, name)] = kind
        for _ in range(100):
            e = self.err.poll()
            if not e:
                return
            self._log(kinds.get(e[0], "error"), str(e[1]))

    # ------------------------------------------------------------------ status
    def poll(self) -> bool:
        with self.lock:
            if not self.up and not self.connect():
                return False
            try:
                self.stat.poll()
                self._drain()
            except Exception as exc:  # noqa: BLE001
                return self._down(f"LinuxCNC stopped answering ({exc})")
            s, lc = self.stat, self.lc
            on = not s.estop and s.task_state == lc.STATE_ON
            if self._was_on and not on:
                self.epoch += 1
            self._was_on = on
            if self.ovr_set is not None and not self.yielded and abs(float(s.feedrate) - self.ovr_set) > 1e-3:
                self.yielded = True
                self._log("text", f"operator moved feed override to {float(s.feedrate) * 100:.0f} %: Studio yields "
                                  "until it is handed back")
            return True

    def situation(self) -> str:
        s, lc = self.stat, self.lc
        if not self.up:
            return "offline"
        if s.estop:
            return "estop"
        if s.task_state != lc.STATE_ON:
            return "off"
        if any(j.get("homing") for j in s.joint[: self._nj()]):
            return "homing"
        if s.paused or getattr(s, "task_paused", 0) or s.interp_state == getattr(lc, "INTERP_PAUSED", -99):
            return "paused"
        if s.interp_state != lc.INTERP_IDLE:
            return "running"
        if not s.inpos:
            return "jogging" if s.task_mode == lc.MODE_MANUAL else "running"
        return "idle"

    def _nj(self) -> int:
        return int(self.machine["kinematics"]["joints"]) if self.machine else 0

    def _axes(self) -> List[str]:
        return list(self.machine["axes"]) if self.machine else []

    def _mm(self, v: float, axis: str) -> float:
        return round(float(v) * (1.0 if axis in "ABC" else self.k), 6)

    def _axisdict(self, nine) -> Dict[str, float]:
        return {a: self._mm(nine[AXIS_LETTERS.index(a)], a) for a in self._axes()}

    def telemetry(self, since_err: int = 0) -> Dict[str, Any]:
        """One frame of the protocol's `telemetry` message (all mm, mm/s)."""
        with self.lock:
            base = {"type": "telemetry", "t": self.clock(), "wall": time.time(), "epoch": self.epoch,
                    "linuxcnc": "up" if self.up else "down"}
            if not self.up:
                return {**base, "state": "offline", "reason": self.down_reason,
                        "errors": [e for e in self.errors if e["seq"] > since_err]}
            s, lc = self.stat, self.lc
            task = {"state": _name(lc, "STATE_", s.task_state), "mode": _name(lc, "MODE_", s.task_mode),
                    "interp": _name(lc, "INTERP_", s.interp_state), "estop": bool(s.estop)}
            cmd, act = self._axisdict(s.position), self._axisdict(s.actual_position)
            g5x, g92, tlo = self._axisdict(s.g5x_offset), self._axisdict(s.g92_offset), self._axisdict(s.tool_offset)
            work = {a: round(cmd[a] - g5x[a] - g92[a] - tlo[a], 6) for a in cmd}
            joints = []
            ja = self.machine["kinematics"]["joint_axis"]
            for i in range(self._nj()):
                j = s.joint[i]
                a = ja[i] if i < len(ja) else None
                kk = 1.0 if (a and a in "ABC") else self.k
                joints.append({"index": i, "axis": a, "homed": bool(j.get("homed")), "homing": bool(j.get("homing")),
                               "fault": bool(j.get("fault")), "pos": round(float(s.joint_position[i]) * kk, 6),
                               "ferror": round(float(j.get("ferror_current", 0.0)) * kk, 7),
                               "ferror_high": round(float(j.get("ferror_highmark", 0.0)) * kk, 7),
                               "vel": round(float(j.get("velocity", 0.0)) * kk, 5)})
            hal = self.hal.read() if self.hal else {}
            spindles = []
            for i, sp in enumerate(list(s.spindle)[: max(1, int(getattr(s, "spindles", 1) or 1))]):
                d = {"index": i, "speed_cmd_rpm": float(sp.get("speed", 0.0)), "direction": int(sp.get("direction", 0)),
                     "enabled": bool(sp.get("enabled")), "override": float(sp.get("override", 1.0))}
                if i == 0 and "spindle_speed_rps" in hal:
                    d["speed_fb_rpm"] = round(hal["spindle_speed_rps"] * 60.0, 1)
                if i == 0 and "spindle_load" in hal:
                    d["load"] = hal["spindle_load"]
                spindles.append(d)
            return {**base, "state": self.situation(), "task": task,
                    "homed": [bool(h) for h in list(s.homed)[: self._nj()]],
                    "pos": {"cmd": cmd, "act": act, "work": work},
                    "offsets": {"g5x_index": int(getattr(s, "g5x_index", 1)), "g5x": g5x, "g92": g92, "tool": tlo},
                    "tool": int(getattr(s, "tool_in_spindle", 0)), "joints": joints,
                    "velocity": round(float(getattr(s, "current_vel", 0.0)) * self.k, 4),
                    "overrides": {"feed": float(s.feedrate), "rapid": float(getattr(s, "rapidrate", 1.0)),
                                  "max_velocity": round(float(getattr(s, "max_velocity", 0.0)) * self.k, 4),
                                  "studio_set": self.ovr_set, "yielded": self.yielded},
                    "spindles": spindles,
                    "program": {"file": getattr(s, "file", ""), "line": int(getattr(s, "current_line", 0)),
                                "motion_line": int(getattr(s, "motion_line", 0)), "queue": int(getattr(s, "queue", 0))},
                    "program_units": {1: "inch", 2: "mm", 3: "cm"}.get(int(getattr(s, "program_units", 2)), "mm"),
                    "probe": {"tripped": bool(s.probe_tripped), "value": bool(getattr(s, "probe_val", 0)),
                              "position": self._axisdict(s.probed_position)},
                    "hal": {k2: v for k2, v in hal.items()},
                    "errors": [e for e in self.errors if e["seq"] > since_err]}

    # ------------------------------------------------------------------ levels
    def ceiling(self) -> Dict[str, Any]:
        """The most this machine allows now, and why."""
        cfg = self.cfg.get("max_level", "watch")
        why = [f"owner ceiling on this computer: {cfg}"]
        top = level_index(cfg)
        m = self.machine
        if m and m["mode"]["kind"] != "sim" and top > 0:
            ferrs = [j["ferror"] for j in m["joints"]]
            if not m["ferror_limits_set"] or any(f is None or f > FERROR_MAX_MM for f in ferrs):
                top = 0
                why.append(f"watch only: every joint needs [JOINT_n] FERROR set, at most {FERROR_MAX_MM} mm, "
                           "on real hardware (an encoder sign error is a runaway only FERROR stops)")
        return {"level": LEVELS[top], "why": why}

    def grant(self, requested: str) -> str:
        return LEVELS[min(level_index(requested), level_index(self.ceiling()["level"]))]

    # ------------------------------------------------------------------ commands
    def _command(self, level: str, need: str, epoch: Optional[int]) -> Any:
        if level_index(level) < level_index(need):
            raise Refused("level", f"this needs integration level '{need}'; this connection is at '{level}'",
                          "raise the level in Studio (and on this computer: studio-bridge allow <level>)")
        if not self.poll():
            raise Refused("linuxcnc_down", f"LinuxCNC is not available: {self.down_reason}")
        if epoch is not None and int(epoch) != self.epoch:
            raise Refused("stale", "the machine went through an E-stop, power-off, abort or restart since this "
                                   "was planned; nothing is carried across",
                          "look at the machine, then ask again")
        if self.cmd is None:
            self.cmd = self.lc.command()  # opened only here: watch-level sessions never reach this
        return self.cmd

    def _need_on(self, homed: bool = True) -> None:
        s, lc = self.stat, self.lc
        if s.estop or s.task_state != lc.STATE_ON:
            raise Refused("not_ready", "the machine is in E-stop or off",
                          "release E-stop and turn the machine on at the machine; Studio never does that")
        if homed and not all(list(s.homed)[: self._nj()]) and not self.machine["traj"]["no_force_homing"]:
            raise Refused("not_ready", "not all joints are homed", "home at the machine (or ask Studio to home at "
                                                                   "full level)")

    def _need_idle(self) -> None:
        if self.stat.interp_state != self.lc.INTERP_IDLE or not self.stat.inpos:
            raise Refused("busy", "the interpreter or motion is busy: LinuxCNC would queue this behind it "
                                  "(#5004: a queued MDI ran after an E-stop)", "wait until the machine is idle")

    def _mode(self, mode: int) -> None:
        if self.stat.task_mode != mode:
            self.cmd.mode(mode)
            self.cmd.wait_complete(2.0)
            self.stat.poll()
            if self.stat.task_mode != mode:
                raise Refused("busy", "LinuxCNC did not change mode (is another UI using it?)")

    def do(self, op: str, args: Dict[str, Any], level: str) -> Dict[str, Any]:
        with self.lock:
            fn = getattr(self, "op_" + op.replace(".", "_"), None)
            if fn is None or op.startswith("_"):
                raise Refused("bad_request", f"unknown op {op!r}")
            if op not in ("ping", "sample"):
                self.poll()  # every check below reads LinuxCNC as it is now, not as of the last frame
            return fn(args, level)

    # ---- read ops (any level)
    def op_ping(self, a: Dict[str, Any], level: str) -> Dict[str, Any]:
        return {"pong": True, "t": self.clock()}

    def op_describe(self, a: Dict[str, Any], level: str) -> Dict[str, Any]:
        self.poll()
        return {"machine": self.machine or self.describe_offline(), "version": self.version, "up": self.up,
                "ceiling": self.ceiling(), "reason": self.down_reason}

    def op_status(self, a: Dict[str, Any], level: str) -> Dict[str, Any]:
        self.poll()
        return self.telemetry(int(a.get("since_err", 0)))

    def op_errors(self, a: Dict[str, Any], level: str) -> Dict[str, Any]:
        return {"errors": list(self.errors)[-int(a.get("last", 100)):]}

    def op_sample(self, a: Dict[str, Any], level: str) -> Dict[str, Any]:
        """Following error at up to SAMPLE_MAX_HZ for up to SAMPLE_MAX_S (read only). Polls a stat of
        its own so the telemetry loop is not disturbed. User-space polling: the effective rate is
        reported, not assumed (techniques.md section 4: chatter needs halsampler)."""
        secs = min(max(float(a.get("seconds", 2.0)), 0.05), SAMPLE_MAX_S)
        hz = min(max(float(a.get("rate_hz", 100.0)), 1.0), SAMPLE_MAX_HZ)
        if not self.up and not self.poll():
            raise Refused("linuxcnc_down", f"LinuxCNC is not available: {self.down_reason}")
        st = self.lc.stat()
        ja = self.machine["kinematics"]["joint_axis"]
        kk = [1.0 if (x and x in "ABC") else self.k for x in ja]
        t, pos, fe = [], [], []
        t0 = self.clock()
        end = t0 + secs
        self.lock.release()  # long read: let telemetry and other requests run meanwhile
        try:
            while self.clock() < end:
                st.poll()
                t.append(round(self.clock() - t0, 6))
                pos.append([round(float(st.joint_position[i]) * kk[i], 6) for i in range(len(ja))])
                fe.append([round(float(st.joint[i].get("ferror_current", 0.0)) * kk[i], 7) for i in range(len(ja))])
                time.sleep(1.0 / hz)
        finally:
            self.lock.acquire()
        n = len(t)
        return {"t": t, "joint_pos": pos, "ferror": fe, "joint_axis": ja, "requested_hz": hz,
                "effective_hz": round((n - 1) / t[-1], 2) if n > 1 and t[-1] > 0 else 0.0}

    # ---- override level
    def op_hold(self, a: Dict[str, Any], level: str) -> Dict[str, Any]:
        cmd = self._command(level, "override", None)  # making things safer never needs a current epoch
        lc = self.lc
        if self.stat.interp_state != lc.INTERP_IDLE:
            cmd.auto(lc.AUTO_PAUSE)
        for i in range(len(self._axes())):
            if self.stat.task_mode == lc.MODE_MANUAL:
                cmd.jog(lc.JOG_STOP, False, AXIS_LETTERS.index(self._axes()[i]))
        return {"held": True}

    def op_stop(self, a: Dict[str, Any], level: str) -> Dict[str, Any]:
        cmd = self._command(level, "override", None)
        cmd.abort()
        self.epoch += 1  # nothing planned before an abort runs after it
        self._log("text", f"Studio sent abort ({a.get('source') or 'no source given'})")
        return {"aborted": True, "epoch": self.epoch}

    def op_feed_override(self, a: Dict[str, Any], level: str) -> Dict[str, Any]:
        cmd = self._command(level, "override", None)
        if self.yielded:
            raise Refused("yielded", "the operator took the feed override; Studio stays out",
                          "hand it back in Studio (Reclaim) once the operator agrees")
        f = float(a["value"])
        now = float(self.stat.feedrate)
        dep = self.machine["deployment"]["kind"]
        lo, hi, step = OVERRIDE_BOUNDS.get(dep, OVERRIDE_BOUNDS["stock"])
        if level == "full":
            lo, hi, step = 0.0, float(self.machine["display"].get("max_feed_override") or 1.2), 2.0
        if not (math.isfinite(f) and lo <= f <= hi):
            raise Refused("bounds", f"feed override {f:.2f} outside {lo:.2f}..{hi:.2f} at level {level}")
        if abs(f - now) > step + 1e-9:
            raise Refused("bounds", f"feed override step {now:.2f} -> {f:.2f} is more than {step:.2f}",
                          "change it in smaller steps")
        cmd.feedrate(f)
        self.ovr_set = f
        return {"feed": f}

    def op_feed_100(self, a: Dict[str, Any], level: str) -> Dict[str, Any]:
        cmd = self._command(level, "override", None)
        if self.yielded:
            raise Refused("yielded", "the operator took the feed override; Studio stays out")
        cmd.feedrate(1.0)
        self.ovr_set = 1.0
        return {"feed": 1.0}

    def op_reclaim(self, a: Dict[str, Any], level: str) -> Dict[str, Any]:
        self._command(level, "override", None)
        self.yielded, self.ovr_set = False, None
        self._log("text", "feed override handed back to Studio")
        return {"yielded": False}

    # ---- full level
    def op_resume(self, a: Dict[str, Any], level: str) -> Dict[str, Any]:
        cmd = self._command(level, "full", a.get("epoch"))
        self._need_on()
        cmd.auto(self.lc.AUTO_RESUME)
        return {"resumed": True}

    def op_mdi(self, a: Dict[str, Any], level: str) -> Dict[str, Any]:
        cmd = self._command(level, "full", a.get("epoch"))
        line = str(a.get("line", "")).strip()
        if not line or "\n" in line or "\r" in line or len(line) > 254:
            raise Refused("bad_request", "one non-empty line (at most 254 characters) at a time")
        self._need_on()
        self._need_idle()
        units = a.get("units", "mm")
        pu = {1: "inch", 2: "mm", 3: "cm"}.get(int(getattr(self.stat, "program_units", 2)), "mm")
        if units not in ("mm", "inch"):
            raise Refused("bad_request", "units must be 'mm' or 'inch'")
        if pu != units and not _UNITS_WORD.search(line):
            raise Refused("units", f"the machine is in {'G20 (inch)' if pu == 'inch' else 'G21 (mm)'} and this "
                                   f"line is in {units}", f"start the line with {'G21' if units == 'mm' else 'G20'}")
        self._mode(self.lc.MODE_MDI)
        cmd.mdi(line)
        rc = cmd.wait_complete(float(a.get("timeout", 5.0)))
        self.poll()
        return {"sent": line, "rc": rc, "errors": [e for e in self.errors if e["seq"] > int(a.get("since_err", 0))]}

    def _program_dir(self) -> str:
        if type(self.lc).__name__ == "FakeLinuxCNC":   # the fake writes nothing outside the bridge's own folder
            from .config import home
            return os.path.join(home(), "fake-nc_files", "studio")
        pre = (self.machine or {}).get("display", {}).get("program_prefix") or "~/linuxcnc/nc_files"
        return os.path.join(os.path.expanduser(pre), "studio")

    def op_program_upload(self, a: Dict[str, Any], level: str) -> Dict[str, Any]:
        self._command(level, "full", None)
        name, text = str(a.get("name", "")), a.get("text")
        if not _NAME.match(name):
            raise Refused("bad_request", "program name: letters, digits, . _ - and an .ngc/.nc/.tap/.gcode ending")
        if not isinstance(text, str) or len(text.encode()) > PROGRAM_MAX_BYTES:
            raise Refused("bad_request", f"program text missing or over {PROGRAM_MAX_BYTES // 2 ** 20} MB")
        d = self._program_dir()
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, name)
        with open(path + ".tmp", "w") as f:
            f.write(text)
        os.replace(path + ".tmp", path)
        return {"path": path, "bytes": len(text.encode())}

    def op_program_run(self, a: Dict[str, Any], level: str) -> Dict[str, Any]:
        cmd = self._command(level, "full", a.get("epoch"))
        name = str(a.get("name", ""))
        if not _NAME.match(name):
            raise Refused("bad_request", "run a program uploaded with program.upload (by name)")
        path = os.path.join(self._program_dir(), name)
        if not os.path.exists(path):
            raise Refused("bad_request", f"no uploaded program {name!r}")
        self._need_on()
        self._need_idle()
        self._mode(self.lc.MODE_AUTO)
        cmd.program_open(path)
        cmd.auto(self.lc.AUTO_RUN, int(a.get("start_line", 0)))
        return {"running": path}

    def op_jog(self, a: Dict[str, Any], level: str) -> Dict[str, Any]:
        cmd = self._command(level, "full", a.get("epoch"))
        axis = str(a.get("axis", "")).upper()
        if axis not in self._axes():
            raise Refused("bad_request", f"no axis {axis!r} on this machine ({''.join(self._axes())})")
        self._need_on(homed=False)
        self._need_idle()
        homed = all(list(self.stat.homed)[: self._nj()])
        kk = 1.0 if axis in "ABC" else self.k
        feed = float(a.get("feed_mm_min", 0))
        if not feed > 0:
            raise Refused("bad_request", "feed_mm_min must be > 0")
        vel = feed / 60.0 / kk
        lc = self.lc
        self._mode(lc.MODE_MANUAL)
        if homed:
            cmd.teleop_enable(1)
            jjog, idx = False, AXIS_LETTERS.index(axis)
        else:
            km = self.machine["kinematics"]
            if not km["trivial"] or axis in km["gantry"]:
                raise Refused("not_ready", f"{axis} can only be jogged after homing on this machine "
                                           f"({'gantry: jogging one side racks it' if axis in km['gantry'] else 'non-trivial kinematics'})")
            cmd.teleop_enable(0)
            jjog, idx = True, km["joint_axis"].index(axis)
        if "distance_mm" in a:
            d = float(a["distance_mm"]) / kk
            if not (math.isfinite(d) and 0 < abs(d) <= 1000 / kk):
                raise Refused("bounds", "jog distance must be 0 < |d| <= 1000 mm")
            cmd.jog(lc.JOG_INCREMENT, jjog, idx, vel, d)
        else:
            cmd.jog(lc.JOG_CONTINUOUS, jjog, idx, math.copysign(vel, float(a.get("direction", 1))))
        return {"jogging": axis, "joint_mode": jjog}

    def op_jog_stop(self, a: Dict[str, Any], level: str) -> Dict[str, Any]:
        cmd = self._command(level, "override", None)  # stopping is always allowed from override up
        for ax in self._axes():
            cmd.jog(self.lc.JOG_STOP, False, AXIS_LETTERS.index(ax))
        return {"stopped": True}

    def op_home(self, a: Dict[str, Any], level: str) -> Dict[str, Any]:
        cmd = self._command(level, "full", a.get("epoch"))
        self._need_on(homed=False)
        self._need_idle()
        if any(j.get("homing") for j in self.stat.joint[: self._nj()]):
            raise Refused("busy", "a joint is homing (#3314: a second home request mid-homing ran an axis "
                                  "the wrong way)")
        j = int(a.get("joint", -1))
        self._mode(self.lc.MODE_MANUAL)
        cmd.teleop_enable(0)
        cmd.home(j)
        return {"homing": j}

    def op_machine_on(self, a: Dict[str, Any], level: str) -> Dict[str, Any]:
        raise Refused("never", "Studio never releases E-stop or turns a LinuxCNC machine on",
                      "do it at the machine, where you can see it")

    op_estop_reset = op_machine_on


def _name(lc: Any, prefix: str, value: Any) -> str:
    for n in dir(lc):
        if n.startswith(prefix) and getattr(lc, n) == value:
            return n[len(prefix):].lower()
    return str(value)
