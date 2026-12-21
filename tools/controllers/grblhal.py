"""grblHAL (grblHAL/core). A superset of Grbl 1.1 with differences that matter to a host:

  - realtime bytes 0x87-0x8C, 0x98, 0x9F, 0xA2-0xA4 mean things here (0x87 = full status,
    0x89 = single-block toggle) that they do not mean on FluidNC (0x87-0x8A = run macro);
  - status state may carry the alarm code ("Alarm:11" = homing required) and has extra
    fields (|H: homed, |T: tool, |A: accessories, |MPG:, |SC:, |TLR:, |FW:, |In:);
  - state "Tool": an M6 is waiting for the operator; ack with 0xA3, then cycle start;
  - jog cancel also empties the input buffer (stream.cancel_read_buffer on 0x85), so the
    gnea/grbl#837 race is closed here;
  - $I is extended: [NEWOPT:...], [AXS:n:letters], [FIRMWARE:grblHAL], [PLUGIN:...];
    $pins lists [PIN:...]; $ES gives the settings schema as [SETTING:id|group|name|unit|...];
  - backlash compensation (settings $160-$165) and single-axis homing ($HX).

Facts from grblHAL/core grbl.h (CMD_ values), report.c (field names), errors.h, alarms.h,
system.c ($-command table) at bf39ad2; the code there was read, not copied.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from types import MappingProxyType

from controllers.base import Capabilities, StatusReport
from controllers.codes import CRITICAL
from controllers.grbl11 import REALTIME as GRBL11_RT

REALTIME = MappingProxyType({
    **GRBL11_RT,
    "stop": b"\x19", "status_all": b"\x87", "optional_stop_toggle": b"\x88",
    "single_block_toggle": b"\x89", "mpg_toggle": b"\x8b", "autoreport_toggle": b"\x8c",
    "rapid_10": b"\x98", "soft_estop": b"\x9f", "pid_report": b"\xa2", "tool_ack": b"\xa3",
    "probe_connected_toggle": b"\xa4",
})

CAPS = Capabilities(
    family="grblhal", axes=("X", "Y", "Z"), homing=True, homing_single_axis=True,
    probing=("G38.2", "G38.3", "G38.4", "G38.5"), jog=True, jog_cancel=True,
    jog_cancel_flushes_rx=True, overrides=frozenset({"feed", "rapid", "spindle"}),
    spindle=True, laser_mode=True, coolant=("flood", "mist"), tool_change="manual",
    buffer_model="char-count", rx_buffer_bytes=1024, planner_blocks=35, max_line_chars=257,
    status_fields=frozenset({"MPos", "WPos", "WCO", "WCS", "Bf", "Ln", "F", "FS", "Pn", "Ov", "A",
                             "H", "T", "MPG", "SC", "Sc", "TLR", "FW", "In", "D", "DTG", "AR", "P", "S"}),
    realtime=REALTIME, transports=("serial", "telnet", "websocket"),
    critical_alarms=CRITICAL["grblhal"], status_in_critical_alarm=True,
    resume_in_hold_decel=False, reset_on_open=False, boots_in_alarm=True, backlash_comp=True,
    extras=MappingProxyType({"status_during_homing": False, "alarm_in_state": True,
                             "estop_blocks_reset": True}),  # grblHAL/core#461
)

_OPT = re.compile(r"^\[OPT:([^,\]]*),(\d+),(\d+)(?:,(\d+))?")
_AXS = re.compile(r"^\[AXS:(\d+):([A-Z]+)\]")
_NEWOPT = re.compile(r"^\[NEWOPT:([^\]]*)\]")
_PLUGIN = re.compile(r"^\[PLUGIN:([^\]]*)\]")
_PIN = re.compile(r"^\[PIN:([^\]]*)\]")
_SETTING = re.compile(r"^\[SETTING:([^\]]*)\]")


def caps_from_info(lines: list[str], base: Capabilities = CAPS) -> Capabilities:
    caps, extras = base, dict(base.extras)
    plugins = []
    for ln in (x.strip() for x in lines):
        if m := _OPT.match(ln):
            caps = caps.with_(planner_blocks=int(m.group(2)), rx_buffer_bytes=int(m.group(3)))
            extras["opt_flags"] = m.group(1)
        elif m := _AXS.match(ln):
            caps = caps.with_(axes=tuple(m.group(2)))
        elif m := _NEWOPT.match(ln):
            opts = [o.strip() for o in m.group(1).split(",") if o.strip()]
            extras["newopt"] = tuple(opts)
            tc = "macro" if "ATC" in "".join(opts) else ("manual" if "TC" in opts else "none")
            caps = caps.with_(tool_change=tc, homing="HOME" in opts or caps.homing,
                              probing=() if "NOPROBE" in opts else caps.probing)
            extras["estop"] = "ES" in opts
            extras["mpg"] = "MPG" in opts
        elif m := _PLUGIN.match(ln):
            plugins.append(m.group(1))
        elif ln.startswith("[FIRMWARE:"):
            extras["firmware"] = ln[10:-1]
    extras["plugins"] = tuple(plugins)
    return caps.with_(extras=MappingProxyType(extras))


def parse_pins(lines: list[str]) -> list[tuple[str, str]]:
    """$pins -> [(pin, function), ...] from lines like [PIN:PA0,X limit]."""
    out = []
    for ln in lines:
        if m := _PIN.match(ln.strip()):
            pin, _, fn = m.group(1).partition(",")
            out.append((pin.strip(), fn.strip()))
    return out


@dataclass(frozen=True)
class SettingDef:
    id: int
    group: int
    name: str
    unit: str
    datatype: int
    fmt: str
    min: str
    max: str
    reboot: bool


def parse_settings_schema(lines: list[str]) -> dict[int, SettingDef]:
    """$ES -> {id: SettingDef}. The schema comes from the controller, so plugins' settings
    are included and nothing is assumed from a table compiled into the host."""
    out = {}
    for ln in lines:
        m = _SETTING.match(ln.strip())
        if not m:
            continue
        f = m.group(1).split("|")
        if len(f) < 9:
            continue
        sid = int(f[0])
        out[sid] = SettingDef(sid, int(f[1] or 0), f[2], f[3], int(f[4] or 0), f[5], f[6], f[7], f[8] == "1")
    return out


def homed_axes(rep: StatusReport, caps: Capabilities = CAPS) -> str | None:
    """|H:<homed>[,<mask>] -> the axis letters grblHAL says are homed (None if not reported)."""
    v = rep.fields.get("H")
    if v is None:
        return None
    parts = v.split(",")
    if len(parts) < 2:
        return "".join(caps.axes) if parts[0] == "1" else ""
    mask = int(parts[1] or 0)
    return "".join(a for i, a in enumerate(caps.axes) if mask & (1 << i))


def tool_change_pending(rep: StatusReport) -> bool:
    return rep.state == "Tool"


def open_grblhal(transport, caps: Capabilities = CAPS, **kw):
    from controllers.link import FamilyLink
    return FamilyLink(transport, caps, **kw)


def acknowledge_tool_change(link) -> None:
    """After the operator has changed the tool: ack (0xA3), then cycle start."""
    link.realtime("tool_ack")
    link.realtime("cycle_start")
