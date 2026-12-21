"""Zero-config discovery: what this LinuxCNC machine is, from its INI (and HAL files, tool table)
plus the live `stat` when LinuxCNC is running. Output is the protocol's `machine` description
(docs/linuxcnc/PROTOCOL.md), every length in mm, every speed in mm/s, every acceleration in
mm/s^2, angles in degrees: units are converted here, at the boundary, and nowhere else.

Sources (all documentation, GFDL; no LinuxCNC code was read into this file):
  ini-config.adoc     [EMC] [DISPLAY] [KINS] [TRAJ] [JOINT_n] [AXIS_L] [SPINDLE_n] [EMCIO] [HAL]
  kinematics.adoc     trivkins `coordinates=` with repeated letters = gantry (one axis, two joints)
  python-interface.adoc  stat.linear_units (machine units per mm), axis_mask, joints,
                      kinematics_type (1 identity, 2 forward only, 3 inverse only, 4 both)
  hostmot2.adoc       Mesa driver names (hm2_eth, hm2_pci, hm2_spi, hm2_rpspi), board names
  docs/prior-art/linuxcnc-techniques.md section 5 (PathPilot layout, from public repos)

Everything inferred (GUI, deployment, sim vs real, closed loop) carries its evidence, so Studio
and `studio-bridge doctor` can show *why* and a person can correct it.
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional, Tuple

from .ini import Ini

AXIS_LETTERS = "XYZABCUVW"
ROTARY = set("ABC")
INCH = 25.4
KINS_TYPES = {1: "identity", 2: "forward_only", 3: "inverse_only", 4: "both"}

# GUI names as they appear in [DISPLAY] DISPLAY (first word; qtvcp takes the screen as its argument)
GUIS = (
    ("probe_basic", "Probe Basic"), ("probe-basic", "Probe Basic"), ("tormach", "PathPilot"),
    ("pathpilot", "PathPilot"), ("gmoccapy", "gmoccapy"), ("qtdragon", "QtDragon"),
    ("qtplasmac", "QtPlasmaC"), ("axis", "AXIS"), ("touchy", "Touchy"), ("gscreen", "Gscreen"),
    ("tklinuxcnc", "TkLinuxCNC"), ("halui", "halui only"), ("dummy", "none (headless)"),
)
MESA_DRIVERS = ("hm2_eth", "hm2_pci", "hm2_spi", "hm2_rpspi", "hostmot2")
MESA_BOARDS = ("7i76e", "7i76", "7i96s", "7i96", "7i95", "7i97", "7i92t", "7i92", "5i25", "6i25",
               "7i77", "7i85s", "7i85", "7i80", "7c80", "7c81", "5i24")
SIM_MARKS = ("basic_sim.tcl", "core_sim", "sim_spindle", "sim-", "sim_axis", "axis_sim", "sim.hal")


def units_of(value: Optional[str]) -> Tuple[str, float]:
    """[TRAJ] LINEAR_UNITS -> ('mm'|'inch', factor to mm). The docs give mm and inch; LinuxCNC
    also takes 'metric'/'in'/'imperial', so do we. Unknown -> mm with factor 1 (flagged by doctor)."""
    v = (value or "mm").strip().lower()
    if v in ("inch", "in", "imperial"):
        return "inch", INCH
    return "mm", 1.0


def parse_kins(line: Optional[str]) -> Dict[str, Any]:
    """'trivkins coordinates=XYYZ kinstype=BOTH' -> {module, params}."""
    if not line:
        return {"module": None, "params": {}}
    parts = line.split()
    params = {}
    for p in parts[1:]:
        k, _, v = p.partition("=")
        params[k.lower()] = v
    return {"module": parts[0], "params": params}


def joints_to_axes(coords: str) -> List[str]:
    """trivkins: joint i drives coordinates[i]; letters may repeat (gantry). Spaces ignored."""
    return [c for c in coords.upper() if c in AXIS_LETTERS]


def _f(x: Optional[float], k: float) -> Optional[float]:
    return None if x is None else round(x * k, 9)


def _read(path: str, limit: int = 2_000_000) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read(limit)
    except OSError:
        return ""


def hal_files(ini: Ini) -> List[Dict[str, Any]]:
    base = os.path.dirname(ini.path) if ini.path else os.getcwd()
    out = []
    for key in ("HALFILE", "POSTGUI_HALFILE", "SHUTDOWN"):
        for name in ini.getall("HAL", key):
            first = name.split()[0] if name.split() else name
            lib = first.startswith("LIB:")
            path = None if lib else (first if os.path.isabs(first) else os.path.join(base, first))
            text = _read(path) if path else ""
            out.append({"key": key, "name": name, "path": path, "lib": lib,
                        "readable": bool(text) or lib, "text": text})
    return out


def detect_gui(ini: Ini) -> Dict[str, Any]:
    raw = (ini.get("DISPLAY", "DISPLAY") or "").strip()
    low = raw.lower()
    name = None
    for mark, label in GUIS:
        if mark in low:
            name = label
            break
    if name is None and low.startswith("qtvcp"):
        name = "QtVCP (" + (raw.split()[-1] if len(raw.split()) > 1 else "default") + ")"
    return {"name": name or (raw.split()[0] if raw else "unknown"), "raw": raw}


def _feedback_from_device(hal_text: str) -> bool:
    """True when some joint's motor-pos-fb is netted (possibly over several `net` lines of one
    signal) to a pin that is neither a stepgen's own position nor the joint's command: an encoder,
    resolver or a drive's reported position. Step/dir and simulator configs loop the command back."""
    pins: Dict[str, List[str]] = {}
    for ln in hal_text.splitlines():
        tok = ln.split("#", 1)[0].split()
        if len(tok) >= 2 and tok[0] == "net":
            pins.setdefault(tok[1], []).extend(t for t in tok[2:] if t not in ("=>", "<=", "<=>"))
    for ps in pins.values():
        if any("motor-pos-fb" in p for p in ps):
            src = [p for p in ps if "motor-pos-fb" not in p and "motor-pos-cmd" not in p
                   and "stepgen" not in p and not p.startswith(("pid.", "sim", "ddt", "mux"))]
            if src:
                return True
    return False


def detect_hardware(ini: Ini, hal: List[Dict[str, Any]]) -> Dict[str, Any]:
    names = " ".join(h["name"].lower() for h in hal)
    text = " ".join(h["text"].lower() for h in hal)
    blob = names + " " + text
    mesa_drv = sorted({d for d in MESA_DRIVERS if d in blob})
    boards = sorted({b for b in MESA_BOARDS if re.search(r"\b" + b + r"\b", blob)})
    ethercat = bool(re.search(r"\blcec\b|ethercat", blob))
    parport = "hal_parport" in blob
    sim_ev = sorted({m for m in SIM_MARKS if m in names})
    evidence = []
    if mesa_drv:
        evidence.append("Mesa hostmot2 driver: " + ", ".join(mesa_drv))
    if ethercat:
        evidence.append("EtherCAT (lcec) in HAL")
    if parport:
        evidence.append("hal_parport in HAL")
    hw = bool(mesa_drv or ethercat or parport)
    if hw:
        mode = "real"
    elif sim_ev:
        mode = "sim"
        evidence.append("simulator HAL: " + ", ".join(sim_ev))
    else:
        mode = "unknown"
        evidence.append("no hardware driver and no simulator HAL file recognised")
    # closed loop = an encoder (or other feedback) drives a joint's motor-pos-fb in HAL
    encoders = _feedback_from_device(text)
    stepgen = bool(re.search(r"stepgen\.\d", text))
    probe = bool(re.search(r"motion\.probe-input", text))
    return {"mode": mode, "evidence": evidence, "mesa": {"drivers": mesa_drv, "boards": boards},
            "ethercat": ethercat, "parport": parport, "encoders_in_hal": encoders,
            "stepgen_in_hal": stepgen, "probe_wired": probe}


def detect_deployment(ini: Ini, gui: Dict[str, Any], hw: Dict[str, Any]) -> Dict[str, Any]:
    path = (ini.path or "").lower()
    ev = []
    if gui["name"] == "PathPilot" or "/tmc/" in path or "tormach" in path:
        ev.append(f"GUI {gui['raw'] or '?'}; INI at {ini.path}")
        return {"kind": "pathpilot", "evidence": ev + ["PathPilot detection is a heuristic from public "
                                                       "repos (techniques.md 5.1): verify"]}
    if hw["mesa"]["drivers"]:
        ev.append("Mesa boards " + (", ".join(hw["mesa"]["boards"]) or "(model not named in HAL)"))
        return {"kind": "mesa-retrofit", "evidence": ev}
    return {"kind": "stock", "evidence": ["stock LinuxCNC (no PathPilot or Mesa marks)"]}


def parse_tool_table(path: Optional[str], k: float) -> Dict[str, Any]:
    """LinuxCNC tool table lines: 'T1 P1 Z0.5 D0.125 ;comment' (tooledit format, docs
    tool-change.adoc). Lengths converted to mm. Bad lines are counted, not fatal (#1704: a line
    starting with ';' once corrupted offsets, so comments-only lines are skipped explicitly)."""
    if not path:
        return {"path": None, "tools": [], "bad_lines": 0, "readable": False}
    text = _read(path)
    tools, bad = [], 0
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith(";"):
            continue
        body, _, comment = s.partition(";")
        words = {}
        for w in body.split():
            if len(w) >= 2 and w[0].isalpha():
                try:
                    words[w[0].upper()] = float(w[1:])
                except ValueError:
                    pass
        if "T" not in words:
            bad += 1
            continue
        tools.append({"tool": int(words["T"]), "pocket": int(words.get("P", words["T"])),
                      "z_mm": _f(words.get("Z", 0.0), k), "diameter_mm": _f(words.get("D", 0.0), k),
                      "comment": comment.strip()})
    return {"path": path, "tools": tools, "bad_lines": bad, "readable": bool(text) or os.path.exists(path)}


def _joint(ini: Ini, i: int, axis: Optional[str], k: float) -> Dict[str, Any]:
    sec = f"JOINT_{i}"
    kk = 1.0 if axis in ROTARY else k
    scale = None
    for key in ("SCALE", "STEP_SCALE", "INPUT_SCALE", "ENCODER_SCALE", "OUTPUT_SCALE"):
        v = ini.num(sec, key)
        if v is not None:
            scale = {"key": key, "per_unit": v, "per_mm": round(v / kk, 9)}
            break
    ferror = ini.num(sec, "FERROR")
    return {
        "index": i, "axis": axis, "type": (ini.get(sec, "TYPE") or ("ANGULAR" if axis in ROTARY else "LINEAR")).upper(),
        "min_limit": _f(ini.num(sec, "MIN_LIMIT"), kk), "max_limit": _f(ini.num(sec, "MAX_LIMIT"), kk),
        "max_velocity": _f(ini.num(sec, "MAX_VELOCITY"), kk),
        "max_acceleration": _f(ini.num(sec, "MAX_ACCELERATION"), kk),
        "backlash": _f(ini.num(sec, "BACKLASH"), kk), "comp_file": ini.get(sec, "COMP_FILE"),
        "comp_file_type": ini.integer(sec, "COMP_FILE_TYPE"),
        "ferror": _f(ferror, kk), "min_ferror": _f(ini.num(sec, "MIN_FERROR"), kk),
        "home": _f(ini.num(sec, "HOME"), kk), "home_offset": _f(ini.num(sec, "HOME_OFFSET"), kk),
        "home_sequence": ini.get(sec, "HOME_SEQUENCE"),
        "home_search_vel": _f(ini.num(sec, "HOME_SEARCH_VEL"), kk),
        "home_use_index": ini.flag(sec, "HOME_USE_INDEX"),
        "scale": scale, "in_ini": ini.has(sec),
    }


def describe(ini: Ini, stat: Optional[Dict[str, Any]] = None, version: Optional[Dict[str, Any]] = None,
             machine_units_per_mm: Optional[float] = None) -> Dict[str, Any]:
    """The machine description. `stat` is a plain snapshot (dict) of linuxcnc.stat when LinuxCNC
    runs; without it, the description comes from the INI alone and says so."""
    warnings: List[str] = list(ini.warnings)
    units, k = units_of(ini.get("TRAJ", "LINEAR_UNITS"))
    if stat and stat.get("linear_units"):
        k_live = 1.0 / float(stat["linear_units"])
        if abs(k_live - k) > 1e-6 * max(k, 1):
            warnings.append(f"INI says {units} but LinuxCNC reports {k_live:g} mm per machine unit; "
                            "using LinuxCNC's value")
            k = k_live
            units = "inch" if abs(k - INCH) < 1e-3 else ("mm" if abs(k - 1) < 1e-6 else f"{k:g} mm")
    if machine_units_per_mm:
        k = 1.0 / machine_units_per_mm

    kins = parse_kins(ini.get("KINS", "KINEMATICS"))
    coords = (kins["params"].get("coordinates") or ini.get("TRAJ", "COORDINATES") or "").replace(" ", "")
    n_joints = ini.integer("KINS", "JOINTS")
    if stat and stat.get("joints"):
        n_joints = int(stat["joints"])
    letters = joints_to_axes(coords)
    if n_joints is None:
        n_joints = len(letters) or 3
    trivial = kins["module"] in (None, "trivkins")
    flags = []
    if kins["module"] is None:
        flags.append("no [KINS] KINEMATICS: a pre-2.8 config? axis/joint mapping assumed XYZ")
        letters = letters or list("XYZ")
    if not trivial:
        flags.append(f"non-trivial kinematics {kins['module']}: joint positions are not axis positions; "
                     "Studio shows axes only and Learn's per-joint tests are off")
    if trivial and letters and len(letters) != n_joints:
        flags.append(f"coordinates={coords} has {len(letters)} letters for {n_joints} joints")
    if ini.has("AXIS_0") and not ini.has("JOINT_0"):
        flags.append("[AXIS_0]-style (LinuxCNC 2.7) config: run update_ini / upgrade to 2.9")
    joint_axis: List[Optional[str]] = [letters[i] if trivial and i < len(letters) else None for i in range(n_joints)]

    if stat and stat.get("axis_mask") is not None:
        mask = int(stat["axis_mask"])
        axes_present = [a for i, a in enumerate(AXIS_LETTERS) if mask & (1 << i)]
    else:
        axes_present = [a for a in AXIS_LETTERS if a in letters] or [a for a in AXIS_LETTERS if ini.has(f"AXIS_{a}")]
    gantry = {a: [i for i, x in enumerate(joint_axis) if x == a] for a in axes_present}
    gantry = {a: js for a, js in gantry.items() if len(js) > 1}

    axes = {}
    for a in axes_present:
        sec = f"AXIS_{a}"
        kk = 1.0 if a in ROTARY else k
        axes[a] = {"min_limit": _f(ini.num(sec, "MIN_LIMIT"), kk), "max_limit": _f(ini.num(sec, "MAX_LIMIT"), kk),
                   "max_velocity": _f(ini.num(sec, "MAX_VELOCITY"), kk),
                   "max_acceleration": _f(ini.num(sec, "MAX_ACCELERATION"), kk),
                   "rotary": a in ROTARY, "joints": [i for i, x in enumerate(joint_axis) if x == a]}
        if not ini.has(sec):
            warnings.append(f"no [{sec}] section: limits for {a} unknown")
    joints = [_joint(ini, i, joint_axis[i], k) for i in range(n_joints)]

    spindles_n = ini.integer("TRAJ", "SPINDLES", 1) or 1
    if stat and stat.get("spindles"):
        spindles_n = int(stat["spindles"])
    spindles = []
    for i in range(spindles_n):
        sec = f"SPINDLE_{i}"
        spindles.append({"index": i, "max_rpm": ini.num(sec, "MAX_FORWARD_VELOCITY"),
                         "min_rpm": ini.num(sec, "MIN_FORWARD_VELOCITY"), "in_ini": ini.has(sec)})

    hal = hal_files(ini)
    unreadable = [h["name"] for h in hal if not h["readable"]]
    if unreadable:
        warnings.append("HAL files not readable (hardware detection is partial): " + ", ".join(unreadable))
    hw = detect_hardware(ini, hal)
    gui = detect_gui(ini)
    dep = detect_deployment(ini, gui, hw)
    tt = ini.get("EMCIO", "TOOL_TABLE")
    tt_path = None if not tt else (tt if os.path.isabs(tt) else os.path.join(os.path.dirname(ini.path or "."), tt))
    traj = {
        "max_linear_velocity": _f(ini.num("TRAJ", "MAX_LINEAR_VELOCITY") or ini.num("TRAJ", "MAX_VELOCITY"), k),
        "max_linear_acceleration": _f(ini.num("TRAJ", "MAX_LINEAR_ACCELERATION") or ini.num("TRAJ", "MAX_ACCELERATION"), k),
        "default_linear_velocity": _f(ini.num("TRAJ", "DEFAULT_LINEAR_VELOCITY"), k),
        "planner_type": ini.integer("TRAJ", "PLANNER_TYPE", 0), "max_jerk": _f(ini.num("TRAJ", "MAX_JERK"), k),
        "arc_blend_enable": ini.integer("TRAJ", "ARC_BLEND_ENABLE"),
        "servo_period_ns": ini.integer("EMCMOT", "SERVO_PERIOD"),
        "no_force_homing": ini.flag("TRAJ", "NO_FORCE_HOMING"),
    }
    if stat:
        if stat.get("cycle_time"):
            traj["cycle_time_s"] = float(stat["cycle_time"])
        if stat.get("max_velocity"):
            traj["live_max_velocity"] = round(float(stat["max_velocity"]) * k, 6)
        if stat.get("max_acceleration"):
            traj["live_max_acceleration"] = round(float(stat["max_acceleration"]) * k, 6)
    kt = stat.get("kinematics_type") if stat else None
    is_lathe = ini.flag("DISPLAY", "LATHE") or (set(axes_present) == {"X", "Z"})
    ferrors_set = [j["ferror"] for j in joints if j["ferror"] is not None]
    return {
        "name": ini.get("EMC", "MACHINE") or os.path.basename(os.path.dirname(ini.path or "")) or "LinuxCNC",
        "ini_path": ini.path, "config_version": ini.get("EMC", "VERSION"),
        "linuxcnc": version or {"version": None, "source": "unknown"},
        "units": {"machine": units, "mm_per_unit": k, "angular": (ini.get("TRAJ", "ANGULAR_UNITS") or "degree")},
        "kinematics": {"module": kins["module"], "params": kins["params"], "coordinates": coords,
                       "trivial": trivial, "type": KINS_TYPES.get(int(kt)) if kt else None,
                       "joints": n_joints, "joint_axis": joint_axis, "gantry": gantry, "flags": flags},
        "axes": axes, "joints": joints, "spindles": spindles, "traj": traj,
        "kind_hint": "lathe" if is_lathe else "mill",
        "gui": gui, "deployment": dep, "mode": {"kind": hw["mode"], "evidence": hw["evidence"]},
        "hardware": {k2: v for k2, v in hw.items() if k2 not in ("mode", "evidence")},
        "probe": {"wired": hw["probe_wired"], "gcodes": ["G38.2", "G38.3", "G38.4", "G38.5"]},
        "tool_table": parse_tool_table(tt_path, k),
        "hal_files": [{"key": h["key"], "name": h["name"], "readable": h["readable"]} for h in hal],
        "display": {"program_prefix": ini.get("DISPLAY", "PROGRAM_PREFIX"),
                    "max_feed_override": ini.num("DISPLAY", "MAX_FEED_OVERRIDE"),
                    "max_spindle_override": ini.num("DISPLAY", "MAX_SPINDLE_OVERRIDE")},
        "ferror_limits_set": bool(ferrors_set) and len(ferrors_set) == len(joints),
        "live": bool(stat), "warnings": warnings,
    }
