"""FluidNC (bdring/FluidNC, ESP32). Grbl 1.1 protocol on the wire, configured by a YAML file:

  - configuration is YAML (`$CD` / `$Config/Dump` prints it; `$/axes/x/steps_per_mm=80`
    sets one item); `$` settings by number mostly do not exist. Capabilities come from the
    config (axes, homing cycles, probe pin, planner_blocks, junction_deviation_mm);
  - transports: USB serial, telnet (TCP 23) and WebSocket (output as binary frames that
    may split lines anywhere; text frames "currentID:"/"CURRENT_ID:"/"PING..." are control);
    over TCP there is no echo (bdring/FluidNC#1082);
  - realtime 0x87-0x8A run macros 0-3 (on grblHAL the same bytes are reports/toggles);
  - states: "Hold:0/1", "Door:0-3", "Sleep"; a critical alarm (hard/soft limit, hard stop)
    still answers '?' as Alarm; feed hold during homing is ignored (bdring/FluidNC#724 fix);
  - status goes Idle during G4 and spindle waits while a file runs (bdring/FluidNC#1065), so
    "Idle" is not "job done".

Facts from FluidNC/src RealtimeCmd.h, Report.cpp, Error.h, Alarm.h, ProcessSettings.cpp,
WebUI/WSChannel.cpp (2026-12-19); read, not copied.
"""
from __future__ import annotations

from types import MappingProxyType

from controllers import miniyaml
from controllers.base import Capabilities
from controllers.codes import CRITICAL
from controllers.grbl11 import REALTIME as GRBL11_RT

REALTIME = MappingProxyType({
    **{k: v for k, v in GRBL11_RT.items()},
    "macro0": b"\x87", "macro1": b"\x88", "macro2": b"\x89", "macro3": b"\x8a",
})

CAPS = Capabilities(
    family="fluidnc", axes=("X", "Y", "Z"), homing=True, homing_single_axis=True,
    probing=("G38.2", "G38.3", "G38.4", "G38.5"), jog=True, jog_cancel=True,
    jog_cancel_flushes_rx=False, overrides=frozenset({"feed", "rapid", "spindle"}),
    spindle=True, laser_mode=True, coolant=("flood", "mist"), tool_change="macro",
    buffer_model="char-count", rx_buffer_bytes=256, planner_blocks=16, max_line_chars=256,
    status_fields=frozenset({"MPos", "WPos", "WCO", "Bf", "Ln", "FS", "Pn", "Ov", "A", "SD"}),
    realtime=REALTIME, transports=("serial", "telnet", "websocket"),
    critical_alarms=CRITICAL["fluidnc"], status_in_critical_alarm=True,
    resume_in_hold_decel=False, reset_on_open=True, boots_in_alarm=True, backlash_comp=False,
    extras=MappingProxyType({"status_during_homing": True, "dwell_state": "Idle",
                             "telnet_port": 23, "websocket_ports": (80, 81)}),
)

AXIS_KEYS = ("x", "y", "z", "a", "b", "c", "u", "v", "w")


def caps_from_config(cfg: dict, base: Capabilities = CAPS) -> Capabilities:
    """Capabilities from a parsed config.yaml / `$CD` dump."""
    axes_cfg = cfg.get("axes") or {}
    axes = tuple(k.upper() for k in AXIS_KEYS if isinstance(axes_cfg.get(k), dict))
    homing_axes = [k.upper() for k in AXIS_KEYS
                   if isinstance(axes_cfg.get(k), dict)
                   and isinstance(axes_cfg[k].get("homing"), dict)
                   and (axes_cfg[k]["homing"].get("cycle") or 0) > 0]
    probe = cfg.get("probe") or {}
    has_probe = bool(probe.get("pin")) and str(probe.get("pin")).upper() != "NO_PIN"
    spindles = [k for k in ("PWM", "10V", "Laser", "RelayOnly", "BESC", "YL620", "H2A", "H100",
                            "HuanyangSpindle", "NowForever", "DacSpindle", "ModbusVFD", "Huanyang")
                if k in cfg]
    extras = {**base.extras, "homing_axes": tuple(homing_axes), "spindles": tuple(spindles),
              "junction_deviation_mm": cfg.get("junction_deviation_mm"),
              "arc_tolerance_mm": cfg.get("arc_tolerance_mm"), "name": cfg.get("name"),
              "board": cfg.get("board"), "macros": tuple((cfg.get("macros") or {}).keys())}
    return base.with_(
        axes=axes or base.axes,
        homing=bool(homing_axes),
        probing=base.probing if has_probe else (),
        planner_blocks=int(cfg.get("planner_blocks") or base.planner_blocks),
        spindle=bool(spindles),
        laser_mode="Laser" in spindles,
        coolant=tuple(c for c in ("flood", "mist") if (cfg.get("coolant") or {}).get(f"{c}_pin")) or base.coolant,
        extras=MappingProxyType(extras))


def parse_config_dump(lines: list[str]) -> dict:
    """`$CD` output (YAML, then "ok") -> config dict. Status reports and [MSG:] pushes that
    arrive in the middle (FluidNC auto-reports) are dropped, not parsed as YAML."""
    body = [ln for ln in lines if ln.strip() and not ln.startswith(("<", "[", "ok", "error:"))]
    return miniyaml.loads("\n".join(body))


def set_item_line(path: str, value) -> str:
    """One config item: `$/axes/x/steps_per_mm=80.000`. Validated: path segments are
    identifiers, the value is one printable token (no realtime chars, no newline)."""
    parts = [p for p in path.strip("/").split("/") if p]
    if not parts or not all(p.replace("_", "").isalnum() for p in parts):
        raise ValueError(f"bad config path {path!r}")
    v = ("true" if value else "false") if isinstance(value, bool) else str(value)
    if any(c in v for c in "\r\n?!~") or not v.isprintable():
        raise ValueError(f"bad config value {v!r}")
    return "$/" + "/".join(parts) + "=" + v


def open_fluidnc(transport, caps: Capabilities = CAPS, **kw):
    from controllers.link import FamilyLink
    return FamilyLink(transport, caps, **kw)
