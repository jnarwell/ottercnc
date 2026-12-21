"""A LinuxCNC machine description (from studio-bridge, PROTOCOL.md `machine`) turned into
Studio's own descriptors: the controller Capabilities, and a draft machine profile
(learn/profile.py schema) whose values say they came from the controller's configuration.

Confidence follows learn.analyses.controller_settings (the Grbl `$$` reader), so a LinuxCNC
machine and a Grbl machine mean the same thing by the same word:
  - max rates and accelerations: "measured", sigma 0 — the controller enforces them;
  - travel (soft-limit span) and steps per mm (SCALE): "estimated" — configured, not measured;
  - f-error limits, axis map: "measured" (they are what the controller does), source names the INI.
Every source string starts with "controller-config:linuxcnc:" so the UI can label them
"from controller config". No profile value is invented: what the INI does not say stays default.
"""
from __future__ import annotations

from types import MappingProxyType
from typing import Any

from controllers.base import Capabilities

SOURCE = "controller-config:linuxcnc"
STATUS_FIELDS = frozenset({"state", "task", "homed", "pos", "offsets", "tool", "joints", "velocity", "overrides",
                           "spindles", "program", "program_units", "probe", "hal", "errors", "epoch"})


def closed_loop(machine: dict, ferror_high: list[float] | None = None) -> dict:
    """Is following error a real measurement here? From HAL (an encoder drives motor-pos-fb) or,
    once the machine has moved, from a non-zero f-error high-water mark (step/dir machines feed
    the commanded position back, so their f-error stays ~0: techniques.md 5.2)."""
    hw = machine.get("hardware", {})
    if hw.get("encoders_in_hal"):
        return {"closed_loop": True, "why": "HAL nets an encoder into joint motor-pos-fb"}
    if ferror_high and any(abs(x) > 1e-6 for x in ferror_high):
        return {"closed_loop": True, "why": "following error has been non-zero while moving"}
    if machine.get("mode", {}).get("kind") == "sim":
        return {"closed_loop": False, "why": "simulator: f-error is synthetic"}
    return {"closed_loop": False, "why": "no encoder feedback found in HAL (step/dir: f-error is ~0)"}


def capabilities(machine: dict, level: str = "watch", ferror_high: list[float] | None = None) -> Capabilities:
    km = machine["kinematics"]
    axes = tuple(machine["axes"])
    cl = closed_loop(machine, ferror_high)
    sensors = ["probe" if machine.get("probe", {}).get("wired") else None, "joint_velocity",
               "following_error" if cl["closed_loop"] else None,
               "spindle_speed" if machine.get("spindles") else None]
    extras = {
        "level": level, "kinematics": km["module"], "coordinates": km["coordinates"], "trivial_kins": km["trivial"],
        "joint_axis": list(km["joint_axis"]), "gantry": dict(km["gantry"]), "kins_flags": list(km["flags"]),
        "machine_units": machine["units"]["machine"], "deployment": machine["deployment"]["kind"],
        "gui": machine["gui"]["name"], "mode": machine["mode"]["kind"], "closed_loop": cl["closed_loop"],
        "closed_loop_why": cl["why"], "sensors": [s for s in sensors if s],
        "linuxcnc_version": (machine.get("linuxcnc") or {}).get("version"),
        "ferror_limits": {str(j["index"]): j["ferror"] for j in machine["joints"] if j["ferror"] is not None},
        "planner_type": machine["traj"].get("planner_type"), "cycle_time_s": machine["traj"].get("cycle_time_s"),
        "comp": {str(j["index"]): {"backlash": j["backlash"], "comp_file": j["comp_file"]}
                 for j in machine["joints"] if j["backlash"] or j["comp_file"]},
        "note": "planner queue depth is LinuxCNC's own; programs run in the controller, not streamed",
    }
    return Capabilities(
        family="linuxcnc", axes=axes, homing=True, homing_single_axis=True,
        probing=tuple(machine.get("probe", {}).get("gcodes", ())), jog=True, jog_cancel=True,
        jog_cancel_flushes_rx=True, overrides=frozenset({"feed", "rapid", "spindle", "max_velocity"}),
        spindle=bool(machine.get("spindles")), laser_mode=False, coolant=("flood", "mist"),
        tool_change="iocontrol", buffer_model="queue", rx_buffer_bytes=0, planner_blocks=0, max_line_chars=255,
        status_fields=STATUS_FIELDS, realtime=MappingProxyType({}), transports=("websocket",),
        critical_alarms=frozenset(), status_in_critical_alarm=True, resume_in_hold_decel=False,
        reset_on_open=False, boots_in_alarm=True,
        backlash_comp=any(j["backlash"] or j["comp_file"] for j in machine["joints"]),
        extras=MappingProxyType(extras))


def _param(key: str, value: Any, confidence: str, note: str, date: str, ini: str, sigma: float | None = None) -> dict:
    from learn.profile import make_param
    p = make_param(key, value, confidence=confidence, source=f"{SOURCE}:{ini}", sigma=sigma, date=date)
    return {**p, "_note": note}


def draft_params(machine: dict, date: str) -> dict[str, dict]:
    """Profile params the controller config can fill. Each dict is profile-shaped plus `_note`
    (strip it with `clean` before saving). Only linear X/Y/Z map to the profile's per-axis keys."""
    ini = machine.get("ini_path") or "INI"
    out: dict[str, dict] = {}
    for a, ax in machine["axes"].items():
        a_l = a.lower()
        if a not in "XYZ":
            continue
        if ax["max_velocity"] is not None:
            out[f"max_rate_{a_l}_mm_min"] = _param(f"max_rate_{a_l}_mm_min", round(ax["max_velocity"] * 60.0, 3),
                                                   "measured", f"[AXIS_{a}] MAX_VELOCITY: the controller enforces it",
                                                   date, ini, 0.0)
        if ax["max_acceleration"] is not None:
            out[f"accel_{a_l}_mm_s2"] = _param(f"accel_{a_l}_mm_s2", round(ax["max_acceleration"], 3), "measured",
                                               f"[AXIS_{a}] MAX_ACCELERATION: the controller enforces it", date, ini, 0.0)
        if ax["min_limit"] is not None and ax["max_limit"] is not None:
            out[f"travel_{a_l}_mm"] = _param(f"travel_{a_l}_mm", round(ax["max_limit"] - ax["min_limit"], 3),
                                             "estimated", "soft-limit span, not a measured travel", date, ini)
        js = ax["joints"]
        sc = [machine["joints"][j]["scale"] for j in js if machine["joints"][j]["scale"]]
        if sc:
            out[f"steps_per_mm_{a_l}"] = _param(f"steps_per_mm_{a_l}", round(abs(sc[0]["per_mm"]), 6), "estimated",
                                                f"[JOINT_{js[0]}] {sc[0]['key']}: configured; the scale test proves it",
                                                date, ini)
    fl = {a: machine["joints"][ax["joints"][0]]["ferror"] for a, ax in machine["axes"].items()
          if ax["joints"] and machine["joints"][ax["joints"][0]]["ferror"] is not None}
    if fl:
        out["ferror_limit_mm"] = _param("ferror_limit_mm", fl, "measured", "[JOINT_n] FERROR: LinuxCNC stops past it",
                                        date, ini, 0.0)
    km = machine["kinematics"]
    if km["trivial"]:
        amap = {a: ax["joints"] for a, ax in machine["axes"].items() if ax["joints"]}
        if amap:
            out["axis_map"] = _param("axis_map", amap, "estimated",
                                     "from [KINS] coordinates; the axis-map test confirms it by watching", date, ini)
    return out


def clean(params: dict[str, dict]) -> dict[str, dict]:
    return {k: {f: v for f, v in p.items() if not f.startswith("_")} for k, p in params.items()}
