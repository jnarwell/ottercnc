"""The original (belt) Inventables X-Carve's X-Controller: Inventables' Grbl 1.1g build on an
ATmega328P (inventables/grbl, release v1.1g, master 03d5ca0, 2018-08-16). It is the same family of
changes as the X-Carve Pro build (sim_grbl_xcp.XcpSim): the feed-hold input is a safety door and Z
parks on it. Each difference below is read from that source (file: what it says):

  - grbl.h: GRBL_VERSION "1.1g", GRBL_VERSION_BUILD "20170629-Inventables"; report.c: banner
    "Grbl 1.1g ['$' for help]", $I prints "[VER:1.1g.20170629-Inventables:]".
  - config.h: DEFAULTS_X_CARVE_1000MM, CPU_MAP_ATMEGA328P, BAUD_RATE 115200, ENABLE_M7,
    ENABLE_SAFETY_DOOR_INPUT_PIN (cpu_map.h: the door shares the feed-hold pin, Uno A1),
    PARKING_ENABLE (Z to machine -5.0 mm, 5 mm pull-out at 100 mm/min, then 500 mm/min),
    SAFETY_DOOR_SPINDLE_DELAY 1.0 s, HOMING_INIT_LOCK, homing Z first then X and Y together.
    report.c: $I options "[OPT:VMP+,15,128]" (variable spindle, M7, parking, door pin; 16 planner
    blocks, planner.h, 15 reported free; RX 128 bytes, serial.h).
  - settings.c: stock 1.1 settings, no $40; $10 stores the whole mask (case 10).
  - defaults.h DEFAULTS_X_CARVE_1000MM: 8 microsteps x 200 / (2 mm GT2 pitch x 20 teeth) = 40
    steps/mm on X and Y; 2 microsteps x 200 / 2.117 mm ("ACME 3/8-12 Leadscrew") = 188.947 on Z;
    rates 8000/8000/500 mm/min, accelerations 500/500/50 mm/s^2, travel 740/790/100 mm, $30=12000
    (Inventables' change from stock 10000), homing off, $23=3, pull-off 1 mm.

Everything else (RX counting, planner, feed hold, jog, alarms, probing, homing positions as stock
1.1 limits.c sets them) is XcpSim / firmsim behaviour, unchanged.
"""
from __future__ import annotations

import re

from controllers.planner import AxisLimits
from controllers.sim_grbl_xcp import XcpSim, xcp_config

VERSION = "1.1g"
BUILD = "20170629-Inventables"
OPT = "VMP+"  # report.c for this config.h: VARIABLE_SPINDLE, ENABLE_M7, PARKING_ENABLE, ENABLE_SAFETY_DOOR_INPUT_PIN
BAUD = 115200

# defaults.h DEFAULTS_X_CARVE_1000MM (the define config.h selects), in report.c's $$ order.
SETTINGS: dict[int, float] = {
    0: 10, 1: 255, 2: 0, 3: 3, 4: 0, 5: 0, 6: 0, 10: 1, 11: 0.02, 12: 0.002, 13: 0,
    20: 0, 21: 0, 22: 0, 23: 3, 24: 25.0, 25: 750.0, 26: 250, 27: 1.0, 30: 12000.0, 31: 0.0, 32: 0,
    100: 8 * 200 / (2.0 * 20), 101: 8 * 200 / (2.0 * 20), 102: 2 * 200 / 2.117,
    110: 8000.0, 111: 8000.0, 112: 500.0,
    120: 500.0, 121: 500.0, 122: 50.0,
    130: 740.0, 131: 790.0, 132: 100.0,
}

PARKING = {"target_mm": -5.0, "rate_mm_min": 500.0, "pullout_rate_mm_min": 100.0, "pullout_mm": 5.0,
           "spindle_delay_s": 1.0}


def xcarve_config(settings: dict | None = None, **kw):
    """A firmsim config with the X-Controller's numbers; `settings` ($n -> value) over the defaults."""
    return xcp_config({**SETTINGS, **{int(k): float(v) for k, v in (settings or {}).items()}}, **kw)


class XCarveSim(XcpSim):
    """XcpSim with the X-Controller build's text, settings and parking delay (module docstring)."""

    parking = PARKING

    def __init__(self, cfg=None, clock=None, boot: bool = True, settings: dict | None = None) -> None:
        mine = {**SETTINGS, **{int(k): float(v) for k, v in (settings or {}).items()}}
        super().__init__(cfg or xcarve_config(mine), clock=clock, boot=boot, settings=mine)
        self.settings = mine  # only this build's settings: no XCP $40

    def _say(self, s: str) -> None:
        if s.startswith("Grbl 1.1f [") or s.startswith("Grbl 1.1h-XCPd"):
            s = f"Grbl {VERSION} ['$' for help]"
        super(XcpSim, self)._say(s)

    def _info(self) -> None:
        self._say(f"[VER:{VERSION}.{BUILD}:]")
        self._say(f"[OPT:{OPT},{self.cfg.planner_blocks},{self.cfg.rx_bytes}]")
        self._say("ok")

    def _dollar(self, up: str) -> None:
        m = re.fullmatch(r"\$10=(\S+)", up)
        if m and self.state in ("Idle", "Alarm"):
            try:
                self.settings[10] = float(int(float(m.group(1))))  # settings.c case 10: the whole mask
            except ValueError:
                self._say("error:2")
                return
            self._apply_settings()
            self._say("ok")
            return
        super()._dollar(up)

    def _line(self, s: str) -> None:
        super(XcpSim, self)._line(s)  # no $40 echo in this build

    def _apply_settings(self) -> None:
        s = self.settings
        c = self.cfg
        c.axes = tuple(AxisLimits(s[100 + i], s[110 + i], s[120 + i]) for i in range(3))
        c.junction_deviation_mm, c.travel = s[11], (s[130], s[131], s[132])
        c.homing_enabled, c.soft_limits, c.report_wpos = bool(s[22]), bool(s[20]), not (int(s[10]) & 1)


def make(spec, params, seed: int = 0):
    """simmachine's controller plugin (sim.controller.sim_class names this module): the X-Controller
    build over the machine's mechanics, with the tool changer / rotary layer. Settings: defaults.h,
    then the preset's sim.controller.settings; a size option's own axes over both."""
    from simmachine.controllers import axis_settings
    from simmachine.firmmech import MechFirmware
    from simmachine.tooling import Tooling

    class XCarveMachine(Tooling, MechFirmware, XCarveSim):
        def _dollar(self, up: str) -> None:  # this build's own $$ format (report.c), not firmmech's
            XCarveSim._dollar(self, up)

    ctl = spec.controller or {}
    given = {}
    for k, v in (ctl.get("settings") or {}).items():
        m = re.fullmatch(r"\$?(\d+)", str(k))
        if m and isinstance(v, (int, float)):
            given[int(m.group(1))] = float(v)
    s = {**SETTINGS, **given}
    if getattr(spec, "option_of", None):  # a size option (500 or 750 mm rails): its own axes
        s.update(axis_settings(params))
    cfg = xcarve_config(s, planner_blocks=int(ctl.get("planner_blocks") or 15),
                        rx_bytes=int(ctl.get("rx_buffer") or 128), line_chars=int(ctl.get("line_chars") or 80))
    t = XCarveMachine(cfg, params, seed=seed, settings=s)
    t.setup_tooling(spec.tool_changer, spec.rotary)
    return t
