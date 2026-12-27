"""The Inventables X-Carve Pro controller: Grbl 1.1h-XCPd.20230214a, a Grbl 1.1h fork on an
ATmega2560 with four on-board TI DRV8711 stepper drivers (inventables/grbl-xcp, master acbb1d2,
2023-03-02). It is the Grbl 1.1 dialect of firmsim.py with these differences, each read from
that source (file: what it says):

  - grbl.h: GRBL_VERSION "1.1h-XCPd.20230214a"; report.c: the banner is "Grbl <version>
    ['$' for help]" and $I prints "[VER:<version>:]" (no ".build" suffix).
  - config.h: BAUD_RATE 57600; PARKING_ENABLE (Z to machine -5.0 mm, 5 mm pull-out at
    100 mm/min, then 500 mm/min); ENABLE_M7; ENABLE_DUAL_AXIS on Y (self-squaring gantry);
    cpu_map.h: CONTROL_SAFETY_DOOR_BIT = CONTROL_FEED_HOLD_BIT, so the HMI Pause button is a
    safety door: it stops the spindle and parks Z (commit cc693b6 "Stop spindle when pause
    button is pressed"). Serial '!' is still a plain feed hold; 0x84 is the door.
  - planner.h/serial.h: 16 planner blocks (Bf reports 15 free), RX 128 bytes.
  - settings.c/report.c: a $40 setting (echo received lines as [echo:...]); $10 keeps only
    bits 0-1. defaults.h DEFAULTS_X_CARVE_PRO: $10=1, so status lines carry no Bf field.
  - defaults.h: homing on, $23=3 (X and Y home toward their negative ends), pull-off 2 mm,
    soft and hard limits off. limits.c (stock 1.1h): a negative-homing axis is set to
    -max_travel + pull-off, so after $H MPos reads -1217.200,-1217.200,-2.000 on the 4x4. An
    Inventables staff reply confirms that readout as correct (community.inventables.com
    /t/x-carve-pro-not-homing-properly/127655, 2022-01-11).

Everything else (RX character counting, planner, feed hold, jog, alarms, probing) is
firmsim's Grbl 1.1 behaviour, unchanged. Parking moves are timed at their feed (no ramps:
500 mm/s^2 reaches 500 mm/min in 17 ms).
"""
from __future__ import annotations

import re

from controllers.firmsim import AXES, FirmwareSim, SimConfig
from controllers.planner import AxisLimits, quantize

VERSION = "1.1h-XCPd.20230214a"
OPT = "VMP2"  # report.c build options for this config: variable spindle, M7, parking, dual axis

# defaults.h DEFAULTS_X_CARVE_PRO, in $$ order (report.c, with the XCP's $40 after $32).
# Steps/mm: 4 microsteps x 200 steps / (10 mm lead x 34/18 belt reduction) on X and Y;
# 8 x 200 / 10 mm on Z.
SETTINGS: dict[int, float] = {
    0: 10, 1: 255, 2: 0, 3: 14, 4: 0, 5: 0, 6: 0, 10: 1, 11: 0.02, 12: 0.002, 13: 0,
    20: 0, 21: 0, 22: 1, 23: 3, 24: 25.0, 25: 750.0, 26: 250, 27: 2.0, 30: 24000.0, 31: 0.0, 32: 0,
    40: 0,
    100: 4 * 200 / (10.0 * 34 / 18), 101: 4 * 200 / (10.0 * 34 / 18), 102: 8 * 200 / 10.0,
    110: 7620.0, 111: 7620.0, 112: 2540.0,
    120: 250.0, 121: 350.0, 122: 500.0,
    130: 1219.2, 131: 1219.2, 132: 130.0,
}
_FLOAT = {11, 12, 24, 25, 27, 100, 101, 102, 110, 111, 112, 120, 121, 122, 130, 131, 132}
_RPM = {30, 31}

PARKING = {"target_mm": -5.0, "rate_mm_min": 500.0, "pullout_rate_mm_min": 100.0, "pullout_mm": 5.0,
           "spindle_delay_s": 4.0}


def xcp_config(settings: dict | None = None, **kw) -> SimConfig:
    """A firmsim config with the XCP's numbers; `settings` ($n -> value) overrides the defaults."""
    s = {**SETTINGS, **{int(k): float(v) for k, v in (settings or {}).items()}}
    axes = tuple(AxisLimits(s[100 + i], s[110 + i], s[120 + i]) for i in range(3))
    base = dict(dialect="grbl11", axes=axes, junction_deviation_mm=s[11], planner_blocks=15, rx_bytes=128,
                line_chars=80, travel=(s[130], s[131], s[132]), homing_enabled=bool(s[22]),
                soft_limits=bool(s[20]), report_wpos=not (int(s[10]) & 1))
    return SimConfig(**{**base, **kw})


class XcpSim(FirmwareSim):
    """firmsim's Grbl 1.1 with the X-Carve Pro build's differences (module docstring)."""

    parking = PARKING  # config.h PARKING_* and SAFETY_DOOR_SPINDLE_DELAY; a sibling build overrides it

    def __init__(self, cfg: SimConfig | None = None, clock=None, boot: bool = True,
                 settings: dict | None = None) -> None:
        self.settings = {**SETTINGS, **{int(k): float(v) for k, v in (settings or {}).items()}}
        self.door: dict | None = None
        self.door_held = False  # the HMI Pause button held in (the door input reads open)
        self.spindle = (0, 0.0)  # (3 | 4 | 0, rpm), the modal state
        self.echo_seen: list[str] = []
        kw = {} if clock is None else {"clock": clock}
        super().__init__(cfg or xcp_config(self.settings), boot=boot, **kw)

    # ------------------------------------------------------------ test hooks: the HMI buttons
    def press_pause(self, held: bool = False) -> None:
        """The HMI Pause button: wired to the feed-hold pin, which this build reads as the door."""
        with self.lock:
            self.door_held = held
            self._safety_door()

    def release_pause(self) -> None:
        with self.lock:
            self.door_held = False

    # ------------------------------------------------------------ dialect text
    def _boot(self, power_up: bool) -> None:
        self.door = None
        if power_up:
            self.spindle = (0, 0.0)
        super()._boot(power_up)

    def _say(self, s: str) -> None:
        if s.startswith("Grbl 1.1f ["):
            s = f"Grbl {VERSION} ['$' for help]"
        super()._say(s)

    def _info(self) -> None:
        self._say(f"[VER:{VERSION}:]")
        self._say(f"[OPT:{OPT},{self.cfg.planner_blocks},{self.cfg.rx_bytes}]")
        self._say("ok")

    def _dollar(self, up: str) -> None:
        if up == "$$" and self.state in ("Idle", "Alarm"):
            for k, v in self.settings.items():
                if k in _FLOAT:
                    self._say(f"${k}={v:.3f}")
                elif k in _RPM:
                    self._say(f"${k}={v:.0f}")
                else:
                    self._say(f"${k}={int(v)}")
            self._say("ok")
            return
        if up.startswith("$") and "=" in up and up[1:up.index("=")].isdigit() and self.state in ("Idle", "Alarm"):
            k, v = int(up[1:up.index("=")]), up[up.index("=") + 1:]
            try:
                val = float(v)
            except ValueError:
                self._say("error:2")
                return
            if k not in self.settings:
                self._say("error:3")
                return
            if k == 10:
                val = float(int(val) & 3)  # settings.c: only the two report bits are kept
            self.settings[k] = val
            self._apply_settings()
            self._say("ok")
            return
        super()._dollar(up)

    def _apply_settings(self) -> None:
        s = self.settings
        c = self.cfg
        c.axes = tuple(AxisLimits(s[100 + i], s[110 + i], s[120 + i]) for i in range(3))
        c.junction_deviation_mm, c.travel = s[11], (s[130], s[131], s[132])
        c.homing_enabled, c.soft_limits, c.report_wpos = bool(s[22]), bool(s[20]), not (int(s[10]) & 1)

    def _line(self, s: str) -> None:
        if s and int(self.settings[40]):
            echo = s.upper().replace(" ", "")
            self.echo_seen.append(echo)
            self._say(f"[echo:{echo}]")
        super()._line(s)

    # ------------------------------------------------------------ homing: limits.c set positions
    def _home(self) -> None:
        if not self.cfg.homing_enabled:
            self._say("error:5")
            return
        super()._home()
        mask, pull = int(self.settings[23]), self.settings[27]
        self.pos = [-t + pull if mask & (1 << i) else -pull for i, t in enumerate(self.cfg.travel)]
        self.pos = list(quantize(tuple(self.pos), self.cfg.axes))

    # ------------------------------------------------------------ spindle state for door restore
    def _gcode(self, up: str, jog: bool) -> None:
        if not jog:
            ms = [int(float(v)) for v in re.findall(r"M(\d+\.?\d*)", up)]
            sv = re.findall(r"S(\d*\.?\d+)", up)
            rpm = float(sv[-1]) if sv else self.spindle[1]
            mode = self.spindle[0]
            for m in ms:
                if m in (3, 4):
                    mode = m
                elif m in (5, 2, 30):
                    mode = 0
            self.spindle = (mode, rpm)
        super()._gcode(up, jog)

    # ------------------------------------------------------------ the safety door (Pause button, 0x84)
    def _byte(self, b: bytes) -> None:
        if b == b"\x84":
            self.received.append("\x84")
            if not self.critical:
                self._safety_door()
            return
        if b == b"~" and self.door is not None:
            self.received.append("~")
            self._door_resume()
            return
        if b == b"!" and self.door is not None:
            self.received.append("!")
            return  # already suspended
        super()._byte(b)

    def _safety_door(self) -> None:
        if self.state in ("Alarm", "Home") or self.door is not None:
            if self.door is not None and self.door["phase"] == "restore":
                self.door["restart"] = True  # protocol.c: re-opened during restore -> retract again
            return
        self._advance()
        if self.run is not None and self.hold is None and self.state in ("Run", "Jog"):
            if self.state == "Jog":  # protocol.c: a door during a jog cancels the jog
                self._jog_cancel()
                self.door = None
                return
            self._feed_hold()
        self.state = "Door"
        self.door = {"phase": "hold"}
        self._door_step()

    def _segments(self, points: list[tuple[list[float], float]], t: float) -> list[tuple]:
        segs, p = [], list(self.pos)
        for q, feed in points:
            d = sum((a - b) ** 2 for a, b in zip(q, p)) ** 0.5
            dt = 60.0 * d / feed if feed > 0 else 0.0
            segs.append((t, t + dt, p, list(q)))
            t, p = t + dt, list(q)
        return segs

    def _door_step(self) -> None:
        """Advance the door's phases: hold -> retract -> parked -> (resume) restore -> done."""
        d = self.door
        if d is None:
            return
        now = self.clock()
        if d["phase"] == "hold":
            if self.hold is not None and not self._hold_done():
                return
            FirmwareSim._advance(self)  # where the hold stopped (along the run)
            d["restore"] = list(self.pos)
            z = self.pos[2]
            waypoint = min(z + self.parking["pullout_mm"], self.parking["target_mm"])
            d["waypoint"] = waypoint
            pts = []
            if self.cfg.homing_enabled and z < self.parking["target_mm"]:
                if z < waypoint:
                    pts.append(([self.pos[0], self.pos[1], waypoint], self.parking["pullout_rate_mm_min"]))
                pts.append(([self.pos[0], self.pos[1], self.parking["target_mm"]], self.parking["rate_mm_min"]))
            start = self.hold["t_stop"] if self.hold is not None else now  # parking starts when stopped
            d["segs"] = self._segments(pts, min(start, now))
            d["spindle_was"] = self.spindle
            d["phase"] = "retract"
        if d["phase"] == "retract":
            self._door_move(now)
            if now >= d["segs"][-1][1] if d["segs"] else True:
                d["phase"] = "parked"
        if d["phase"] == "restore":
            self._door_move(now)
            if d.get("restart"):  # the door opened again: park again from here
                d.pop("restart")
                d["phase"] = "hold"
                d["restore_keep"] = d["restore"]
                self._door_step()
                d["restore"] = d.pop("restore_keep")
                return
            if not d["segs"] or now >= d["segs"][-1][1]:
                self.pos = list(d["restore"])
                self.door = None
                if self.hold is not None:
                    self.state = "Hold"
                    FirmwareSim._cycle_start(self)
                else:
                    self.state = "Idle"

    def _door_move(self, now: float) -> None:
        for t0, t1, p0, p1 in self.door["segs"]:
            if now < t1:
                f = 0.0 if t1 <= t0 else max(0.0, (now - t0) / (t1 - t0))
                self.pos = [a + (b - a) * f for a, b in zip(p0, p1)]
                return
        if self.door["segs"]:
            self.pos = list(self.door["segs"][-1][3])

    def _door_resume(self) -> None:
        self._door_step()
        d = self.door
        if d is None or d["phase"] != "parked" or self.door_held:
            return  # protocol.c: resume only once retracted and the door reads closed
        now = self.clock()
        pts = []
        if self.cfg.homing_enabled and self.pos[2] <= self.parking["target_mm"] + 1e-9 and d["restore"][2] < self.parking["target_mm"]:
            pts.append(([self.pos[0], self.pos[1], d["waypoint"]], self.parking["rate_mm_min"]))
        segs = self._segments(pts, now)  # fast back down to the pull-out point first
        t = segs[-1][1] if segs else now
        if d["spindle_was"][0]:
            t += self.parking["spindle_delay_s"]  # then the spindle restarts and is given its delay to spin up (4 s here)
        here = list(segs[-1][3]) if segs else list(self.pos)
        segs.append((t, t, here, here))
        if self.cfg.homing_enabled:
            start = segs[-1][3]
            dz = abs(start[2] - d["restore"][2])
            segs.append((t, t + 60.0 * dz / self.parking["pullout_rate_mm_min"], list(start), list(d["restore"])))
        d["segs"], d["phase"] = segs, "restore"
        self.spindle = d["spindle_was"]

    # ------------------------------------------------------------ time and status
    def _advance(self) -> None:
        if self.door is not None and self.door["phase"] != "hold":
            self._door_step()
            return
        super()._advance()
        if self.door is not None:
            self._door_step()

    def _pump(self) -> None:
        if self.door is not None:
            self._door_step()
        super()._pump()

    def _status(self) -> str:
        line = super()._status()
        if self.door is not None:
            d = self.door
            if d["phase"] == "restore":
                n = 3
            elif d["phase"] == "parked":
                n = 1 if self.door_held else 0
            else:
                n = 2
            _, _, rest = line[1:].partition("|")
            line = f"<Door:{n}|{rest}"
        if not int(self.settings[10]) & 2:  # $10 bit 1 off: no Bf field (the XCP default, $10=1)
            parts = line[1:-1].split("|")
            line = "<" + "|".join(p for p in parts if not p.startswith("Bf:")) + ">"
        return line


def open_xcp(settings: dict | None = None, **kw) -> XcpSim:
    return XcpSim(settings=settings, **kw)


# ---------------------------------------------------------------- the core simulator's plugin
def make(spec, params, seed: int = 0):
    """simmachine's controller plugin (sim.controller.sim_class names this module): the X-Carve Pro
    build over the machine's mechanics (simmachine.firmmech: AxisDrive per axis, the probe input, the
    bench's carriage reads) with the tool changer / rotary layer. Settings: defaults.h with the
    preset's sim.controller.settings on top; axis limits and travel from them, as the board does."""
    from simmachine.firmmech import MechFirmware
    from simmachine.tooling import Tooling

    class XcpMachine(Tooling, MechFirmware, XcpSim):
        def _dollar(self, up: str) -> None:  # the XCP's own $$ format (report.c), not firmmech's
            XcpSim._dollar(self, up)

    ctl = spec.controller or {}
    given = {}
    for k, v in (ctl.get("settings") or {}).items():
        m = re.fullmatch(r"\$?(\d+)", str(k))
        if m and isinstance(v, (int, float)):
            given[int(m.group(1))] = float(v)
    from simmachine.controllers import axis_settings
    s = {**SETTINGS, **given}
    if getattr(spec, "option_of", None):  # a size option (the 4x2): its axes, not the 4x4's defaults.h $130
        s.update(axis_settings(params))
    cfg = xcp_config(s, planner_blocks=int(ctl.get("planner_blocks") or 15), rx_bytes=int(ctl.get("rx_buffer") or 128),
                     line_chars=int(ctl.get("line_chars") or 80))
    t = XcpMachine(cfg, params, seed=seed, settings=s)
    t.setup_tooling(spec.tool_changer, spec.rotary)
    return t
