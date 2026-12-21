"""Grbl 1.1 (gnea/grbl v1.1h; the Shapeoko runs Carbide 3D's 1.1f build).

Two ways in:
  Grbl11Adapter(link)   wraps our existing grbl.GrblLink (policy, watchdog, log all kept);
                        nothing in grbl.py changes. Adds the parsed status, codes, caps.
  open_grbl11(transport) a FamilyLink with Grbl 1.1 capabilities (for new code and the sim).

Facts from gnea/grbl doc/markdown/interface.md, commands.md, jogging.md, settings.md and
doc/csv/*.csv (numbers and meanings; text is ours).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from types import MappingProxyType

from controllers.base import Capabilities, Controller, LineRefused, StatusReport, parse_status
from controllers.codes import CRITICAL

REALTIME = MappingProxyType({
    "status": b"?", "feed_hold": b"!", "cycle_start": b"~", "reset": b"\x18",
    "safety_door": b"\x84", "jog_cancel": b"\x85",
    "feed_100": b"\x90", "feed_plus10": b"\x91", "feed_minus10": b"\x92",
    "feed_plus1": b"\x93", "feed_minus1": b"\x94",
    "rapid_100": b"\x95", "rapid_50": b"\x96", "rapid_25": b"\x97",
    "spindle_100": b"\x99", "spindle_plus10": b"\x9a", "spindle_minus10": b"\x9b",
    "spindle_plus1": b"\x9c", "spindle_minus1": b"\x9d", "spindle_stop": b"\x9e",
    "flood_toggle": b"\xa0", "mist_toggle": b"\xa1",
})

CAPS = Capabilities(
    family="grbl11", axes=("X", "Y", "Z"), homing=True, homing_single_axis=False,
    probing=("G38.2", "G38.3", "G38.4", "G38.5"), jog=True, jog_cancel=True,
    jog_cancel_flushes_rx=False, overrides=frozenset({"feed", "rapid", "spindle"}),
    spindle=True, laser_mode=True, coolant=("flood",), tool_change="none",
    buffer_model="char-count", rx_buffer_bytes=128, planner_blocks=15, max_line_chars=80,
    status_fields=frozenset({"MPos", "WPos", "WCO", "Bf", "Ln", "F", "FS", "Pn", "Ov", "A"}),
    realtime=REALTIME, transports=("serial",), critical_alarms=CRITICAL["grbl11"],
    status_in_critical_alarm=False, resume_in_hold_decel=False, reset_on_open=True,
    boots_in_alarm=True, backlash_comp=False,
    extras=MappingProxyType({"status_during_homing": False, "dwell_state": "Idle",
                             "wco_every_reports": (10, 30)}),
)


@dataclass(frozen=True)
class Setting:
    key: str  # "$110"
    name: str
    unit: str
    kind: str  # "int" | "float" | "bool" | "mask"


def _s(n: int, name: str, unit: str, kind: str) -> Setting:
    return Setting(f"${n}", name, unit, kind)


SETTINGS = tuple([
    _s(0, "step pulse time", "us", "int"), _s(1, "step idle delay", "ms", "int"),
    _s(2, "step pulse invert", "mask", "mask"), _s(3, "direction invert", "mask", "mask"),
    _s(4, "step enable invert", "", "bool"), _s(5, "limit pins invert", "", "bool"),
    _s(6, "probe pin invert", "", "bool"), _s(10, "status report options", "mask", "mask"),
    _s(11, "junction deviation", "mm", "float"), _s(12, "arc tolerance", "mm", "float"),
    _s(13, "report in inches", "", "bool"), _s(20, "soft limits", "", "bool"),
    _s(21, "hard limits", "", "bool"), _s(22, "homing cycle", "", "bool"),
    _s(23, "homing direction invert", "mask", "mask"), _s(24, "homing locate feed", "mm/min", "float"),
    _s(25, "homing search seek", "mm/min", "float"), _s(26, "homing switch debounce", "ms", "int"),
    _s(27, "homing pull-off", "mm", "float"), _s(30, "max spindle speed", "rpm", "float"),
    _s(31, "min spindle speed", "rpm", "float"), _s(32, "laser mode", "", "bool"),
] + [_s(100 + 10 * k + i, f"{a} {what}", unit, "float")
     for k, (what, unit) in enumerate((("steps/mm", "steps/mm"), ("max rate", "mm/min"),
                                       ("acceleration", "mm/s^2"), ("max travel", "mm")))
     for i, a in enumerate("XYZ")])

_SETTING_LINE = re.compile(r"^\$(\d+)=(-?[\d.]+)")
_OPT = re.compile(r"^\[OPT:([^,\]]*),(\d+),(\d+)")
_VER = re.compile(r"^\[VER:([^:\]]*):?([^\]]*)\]")


def parse_settings(lines: list[str]) -> dict[str, float]:
    """`$$` output -> {"$110": 10000.0, ...}. Lines that are not settings are skipped."""
    out = {}
    for ln in lines:
        m = _SETTING_LINE.match(ln.strip())
        if m:
            out[f"${m.group(1)}"] = float(m.group(2))
    return out


def caps_from_info(lines: list[str], base: Capabilities = CAPS) -> Capabilities:
    """`$I` -> capabilities. [OPT:flags,blocks,rx]: the planner and RX sizes this build has.
    Carbide's 1.1f has line numbers (N) on, so a 15-block ring with 14 usable, while plain 1.1
    has 15: Bf at idle says which (14 in every Shapeoko log, 2026-12-19 session-111340)."""
    caps = base
    for ln in lines:
        m = _OPT.match(ln.strip())
        if m:
            flags, blocks, rx = m.group(1), int(m.group(2)), int(m.group(3))
            caps = caps.with_(planner_blocks=blocks, rx_buffer_bytes=rx,
                              homing_single_axis="H" in flags,
                              coolant=("flood", "mist") if "M" in flags else ("flood",),
                              extras=MappingProxyType({**caps.extras, "opt_flags": flags,
                                                       "line_numbers": "N" in flags,
                                                       "parking": "P" in flags,
                                                       "variable_spindle": "V" in flags}))
    return caps


def planner_blocks_from_idle_bf(rep: StatusReport) -> int | None:
    """The usable planner depth, read from an Idle report's Bf (the truth when $I lies)."""
    if rep.state == "Idle" and rep.bf:
        return rep.bf[0]
    return None


_OURS = {"status": "?", "feed_hold": "!", "cycle_start": "~", "reset": "reset",
         "jog_cancel": "jog_cancel", "feed_100": "feed_100", "feed_plus10": "feed_plus10",
         "feed_minus10": "feed_minus10", "feed_plus1": "feed_plus1", "feed_minus1": "feed_minus1"}


class Grbl11Adapter(Controller):
    """grbl.GrblLink behind the Controller interface. Every line still goes through the
    link's Policy and watchdog; only realtime commands GrblLink allows are offered."""

    caps = CAPS

    def __init__(self, link) -> None:
        self.link = link

    def status(self, timeout: float = 2.0) -> StatusReport:
        s = self.link.poll(timeout=timeout)
        rep = parse_status(s.raw)
        if rep is None:
            raise LineRefused(f"unparseable status {s.raw!r}")
        return rep

    def send(self, line: str, timeout: float = 15.0) -> str:
        from controllers.base import sanitize
        return self.link.send(sanitize(line, self.caps), timeout=timeout)

    def realtime(self, name: str) -> None:
        key = _OURS.get(name)
        if key is None:
            raise LineRefused(f"GrblLink does not send realtime {name!r}")
        self.link.realtime(key)

    def close(self) -> None:
        self.link.close()


def open_grbl11(transport, **kw):
    from controllers.link import FamilyLink
    return FamilyLink(transport, CAPS, **kw)
