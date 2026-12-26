"""Tool changer and rotary (4th axis) for any simulated controller: a mixin over its transport.

    class Machine(Tooling, SimGrbl): ...      (controllers.py builds these)

Tool changer (profile sim.tool_changer: {"kind", "pockets", "change_s", "tools": {n: length_mm},
"reference_tool": n}):
  `M6 T<n>` (or `T<n> M6`) waits for the moves before it to finish (an M-code does on every
  controller here), then the change takes change_s seconds, during which the line has no ok and
  later lines wait; then the tool in the spindle is n. The probe sees the new tool's length:
  sim.SimProbe.tool_offset_mm = tools[n] - tools[reference] (tool lengths in mm, gauge line to tip;
  a pocket with no length given holds a tool as long as the reference tool). `tool_change(n)` does
  the same without a line (the API). A pocket number outside 1..pockets is error:20.

Rotary (sim.rotary: {"axis": "A", "max_rate_deg_min", "accel_deg_s2", "backlash_arcsec"}):
  a motion line with an A word moves A (absolute in G90 / G53, relative in G91) as a trapezoid at
  the rotary's own rate and acceleration, alongside the XYZ part of the line, which goes on to the
  controller without the A word. The status report carries A as a fourth MPos value, as grblHAL
  reports a 4-axis machine; GrblLink reads the first three and ignores the rest. `rotary_state()`
  reports commanded, planned and actual A (actual: inside the backlash band, as AxisDrive's lost motion).
"""
from __future__ import annotations

import re
import threading

from machine_model import Trapezoid

_A = re.compile(r"A(-?\d*\.?\d+)")
_T = re.compile(r"T(\d+)")
_M6 = re.compile(r"(?<![\d.])M0*6(?![\d.])")


class Tooling:
    """Mixin: needs the controller's write(), readline(), clock, `received` and an `out` queue."""

    def setup_tooling(self, tool_changer: dict | None, rotary: dict | None) -> None:
        self.tc = dict(tool_changer) if tool_changer else None
        self.rot = dict(rotary) if rotary else None
        self.tool = int(self.tc.get("reference_tool", 1)) if self.tc else None
        self.tc_busy: dict | None = None  # {"tool", "t_start" (None until the planner is empty), "line"}
        self.tc_held: list[bytes] = []  # lines written while a change runs wait for it
        self.tc_log: list[dict] = []
        self.a_cmd, self.a_from, self.a_t0, self.a_traj = 0.0, 0.0, 0.0, None
        self.a_play = 0.0
        self.a_absolute = True
        self._tlock = threading.RLock()
        self.probe_ref = None  # sim.SimProbe, set by the bench builder

    # ---------------------------------------------------------- tool changer
    def tool_lengths(self) -> dict[int, float]:
        return {int(k): float(v) for k, v in ((self.tc or {}).get("tools") or {}).items()}

    def _tool_offset(self, n: int | None) -> float:
        if not self.tc or n is None:
            return 0.0
        L = self.tool_lengths()
        ref = int(self.tc.get("reference_tool", 1))
        return L.get(n, L.get(ref, 0.0)) - L.get(ref, 0.0)

    def _valid_tool(self, n: int) -> bool:
        return self.tc is not None and 1 <= n <= int(self.tc.get("pockets") or 1)

    def tool_change(self, n: int) -> dict:
        """Start a change to tool n now (no G-code line): it finishes change_s seconds later."""
        with self._tlock:
            if self.tc is None:
                raise ValueError("this machine has no tool changer")
            if not self._valid_tool(n):
                raise ValueError(f"no pocket {n}: the changer has {self.tc.get('pockets')}")
            if self.tc_busy is not None:
                raise ValueError("a tool change is running")
            self.tc_busy = {"tool": n, "t_start": None, "line": None}
            self._tick()
            return self.tooling_state()

    def _tc_line(self, line: str) -> bool:
        """An M6 line: True when it was taken here (the changer's own, or refused)."""
        if self.tc is None or not _M6.search(line):
            return False
        m = _T.search(line)
        n = int(m.group(1)) if m else self.tool
        self.received.append(line)
        if not self._valid_tool(n):
            self.out.put(b"error:20\r\n")
            return True
        self.tc_busy = {"tool": n, "t_start": None, "line": line}
        return True

    def _moving(self) -> bool:
        if hasattr(self, "run") and not hasattr(self, "pending"):  # firmsim: a run in progress
            return self.run is not None
        return bool(getattr(self, "blocks", None))

    def _tick(self) -> None:
        """Advance the tool change; replay the lines that waited for it."""
        with self._tlock:
            tc = self.tc_busy
            if tc is None:
                return
            now = self.clock()
            if tc["t_start"] is None:
                if self._moving():
                    return
                tc["t_start"] = now
            if now - tc["t_start"] < float(self.tc.get("change_s") or 0.0):
                return
            self.tool = tc["tool"]
            if self.probe_ref is not None:
                self.probe_ref.tool_offset_mm = self._tool_offset(self.tool)
            self.tc_log.append({"tool": self.tool, "t_start": tc["t_start"], "t_end": now})
            self.tc_busy = None
            if tc["line"] is not None:
                self.out.put(b"ok\r\n")
            held, self.tc_held = self.tc_held, []
        for data in held:
            self.write(data)

    # ---------------------------------------------------------- rotary
    def _a_now(self) -> float:
        if self.a_traj is None:
            return self.a_cmd
        t = self.clock() - self.a_t0
        if t >= self.a_traj.duration:
            self.a_traj = None
            return self.a_cmd
        return self.a_from + self.a_traj.at(t)

    def _a_line(self, up: str) -> str:
        """Take the A word off a motion line, start the A move; return the rest of the line."""
        if re.search(r"G90(?![\d.])", up):
            self.a_absolute = True
        if re.search(r"G91(?![\d.])", up):
            self.a_absolute = False
        m = _A.search(up)
        val = float(m.group(1))
        jog = up.startswith("$J=")
        absolute = (self.a_absolute and not (jog and "G91" in up)) or "G53" in up
        start = self._a_now()
        target = val if absolute else self.a_cmd + val
        rate = float(self.rot.get("max_rate_deg_min") or 0.0)
        if rate <= 0:
            raise ValueError("sim.rotary has no max_rate_deg_min")
        f = re.search(r"F(\d*\.?\d+)", up)
        feed = min(rate, float(f.group(1))) if f else rate
        d = target - start
        half = float(self.rot.get("backlash_arcsec") or 0.0) / 3600.0 / 2.0
        self.a_play = min(max(self.a_play - d, -half), half)
        self.a_from, self.a_t0, self.a_cmd = start, self.clock(), target
        self.a_traj = Trapezoid.plan(d, feed, float(self.rot.get("accel_deg_s2") or 360.0), rate) if d else None
        return " ".join(_A.sub("", up).split())

    def rotary_state(self) -> dict | None:
        if self.rot is None:
            return None
        a = self._a_now()
        return {"axis": self.rot.get("axis", "A"), "commanded_deg": round(self.a_cmd, 4),
                "position_deg": round(a, 4), "actual_deg": round(a + self.a_play, 5),
                "moving": self.a_traj is not None}

    def tooling_state(self) -> dict:
        return {"tool_changer": None if self.tc is None else
                {"kind": self.tc.get("kind"), "pockets": self.tc.get("pockets"), "change_s": self.tc.get("change_s"),
                 "tool": self.tool, "changing": None if self.tc_busy is None else self.tc_busy["tool"],
                 "tool_offset_mm": round(self._tool_offset(self.tool), 4), "changes": len(self.tc_log)},
                "rotary": self.rotary_state()}

    # ---------------------------------------------------------- transport
    def write(self, data: bytes) -> None:
        if len(data) <= 1 or not data.endswith(b"\n"):  # realtime bytes go straight on
            self._tick()
            return super().write(data)
        with self._tlock:
            self._tick()
            if self.tc_busy is not None:
                self.tc_held.append(data)
                return
            up = data.decode(errors="replace").strip().upper()
            if self._tc_line(up):
                return
            if self.rot is not None and _A.search(up) and re.search(r"G0|G1|G53|\$J=", up):
                rest = self._a_line(up)
                if not re.search(r"[XYZ]-?\d", rest):  # only A moved: acknowledged here
                    self.received.append(up)
                    self.out.put(b"ok\r\n")
                    return
                data = (rest + "\n").encode()
        return super().write(data)

    def readline(self) -> bytes:
        self._tick()
        return super().readline()

    def _extra_axes(self) -> str:
        return "" if self.rot is None else f",{self._a_now():.3f}"
