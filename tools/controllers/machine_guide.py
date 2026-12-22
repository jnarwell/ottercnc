"""Get the most from your machine: what the connected controller offers, what is turned off, and the
exact steps to turn each thing on, with where every step comes from.

    checks = haas_checks(read, folder)      pure: a fresh read of a Haas -> [item]
    checks = grbl_checks(settings_text)     pure: a Grbl $$ report -> [item]
    checks = lcnc_checks(machine)           pure: a LinuxCNC bridge description -> [item]
    summary(checks)                         what OtterCNC can do now, and what it cannot

An item: {id, title, status: on | off | unknown | info, found, gives, steps: [str], sources: [key],
unverified: [str], check}. `check` says what "Check again" reads: "control" (the controller, read
only), "folder" (the folder on this computer) or "person" (nothing the controller says shows it).
A step or a number with no source in SOURCES is listed under `unverified`, and the page says so.

GET /api/getmore/<machine id>      a fresh read of the machine, then its items and summary
Reads only: a Haas through controllers.haas (GET /probe and /current, MDC read queries); Grbl
through service.read_settings ($$); LinuxCNC through the bridge's describe. Nothing is written to
any controller, ever: each step is done by the person at the machine.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

# Every page a step or a number comes from. "read" is how it was read (2026-12-22).
SOURCES = {
    "haas_mdc": {"label": "Haas, Machine Data Collection - NGC",
                 "url": "https://www.haascnc.com/service/troubleshooting-and-how-to/how-to/machine-data-collection---ngc.html",
                 "read": "web.archive.org copy of 2025-08-11"},
    "haas_settings": {"label": "Haas Mill Operator's Manual, Settings list",
                      "url": "https://www.haascnc.com/service/online-operator-s-manuals/mill-operator-s-manual/mill---settings.html",
                      "read": "web.archive.org copy of 2025-01-19"},
    "haas_s9": {"label": "Haas Setting 9, Dimensioning",
                "url": "https://www.haascnc.com/service/codes-settings.type=setting.machine=mill.value=S9.html",
                "read": "web.archive.org copy of 2025-04-26"},
    "haas_network": {"label": "Haas, Wired / Wireless Network - NGC (includes Net Share)",
                     "url": "https://www.haascnc.com/service/troubleshooting-and-how-to/how-to/wired--wireless--network---ngc.html",
                     "read": "web.archive.org copy of 2025-07-18"},
    "mm_ngc": {"label": "MachineMetrics, Haas Next Gen Control (a third party, not Haas)",
               "url": "https://docs.machinemetrics.com/docs/machine-connectivity/haas/next-gen-control",
               "read": "fetched 2026-12-22"},
    "haas_wips_cal": {"label": "Haas, WIPS Probe Calibration - NGC (AD0382)",
                      "url": "https://www.haascnc.com/service/troubleshooting-and-how-to/how-to/wips-probe-calibration-ngc-ad0382.html",
                      "read": "web.archive.org copy of 2024-08-05"},
    "haas_wips_op": {"label": "Haas, WIPS Operation (operator's manual supplement)",
                     "url": "https://www.haascnc.com/service/online-operator-s-manuals/wips---interactive-operator-s-manual-supplement/wips---operation.html",
                     "read": "web.archive.org copy of the Arabic edition, 2023-10-01 (field names in English)"},
    "haas_wips_install": {"label": "Haas, WIPS Installation",
                          "url": "https://www.haascnc.com/service/online-operator-s-manuals/wips---interactive-operator-s-manual-supplement/wips---installation.html",
                          "read": "web.archive.org copy of 2023-12-11"},
    "haas_samples": {"label": "Real Haas MTConnect replies (VF-6/40 and UMC-500SS), OtterCNC test fixtures",
                     "url": "https://github.com/Ladder99/BetterHaasModel/tree/main/oem_artifacts",
                     "read": "fixtures/haas_mtc/ in OtterCNC"},
    "grbl_cfg": {"label": "Grbl v1.1 Configuration (gnea/grbl wiki)",
                 "url": "https://github.com/gnea/grbl/wiki/Grbl-v1.1-Configuration", "read": "fetched 2026-12-22"},
    "lcnc_ini": {"label": "LinuxCNC, INI Configuration",
                 "url": "https://linuxcnc.org/docs/html/config/ini-config.html", "read": "fetched 2026-12-22"},
    "lcnc_homing": {"label": "LinuxCNC, Homing Configuration",
                    "url": "https://linuxcnc.org/docs/html/config/ini-homing.html", "read": "fetched 2026-12-22"},
    "lcnc_motion": {"label": "LinuxCNC, motion(9): motion.probe-input",
                    "url": "https://linuxcnc.org/docs/html/man/man9/motion.9.html", "read": "fetched 2026-12-22"},
    "bridge": {"label": "OtterCNC studio-bridge README", "url": "studio-bridge/README.md", "read": "in this repository"},
}

ON, OFF, UNKNOWN, INFO = "on", "off", "unknown", "info"
MTC_MIN_SOFTWARE = "100.20.000.1200"  # Haas MDC page: "we recommend software version 100.20.000.1200 or higher"


def item(id: str, title: str, status: str, found: str, gives: str, steps=(), sources=(), unverified=(),
         check: str = "control", notes=()) -> dict:
    for k in sources:
        assert k in SOURCES, k
    return {"id": id, "title": title, "status": status, "found": found, "gives": gives, "steps": list(steps),
            "sources": list(sources), "unverified": list(unverified), "check": check, "notes": list(notes)}


def _ver(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v or ""))


def folder_state(folder: str) -> tuple[str, str]:
    """(status, words) for the folder OtterCNC saves programs into (Net Share or a USB stick)."""
    f = (folder or "").strip()
    if not f:
        return OFF, "No folder chosen yet"
    p = Path(f).expanduser()
    if not p.is_dir():
        return OFF, f"{f} is not reachable from this computer (share not mounted, or stick not plugged in)"
    if not os.access(p, os.W_OK):
        return OFF, f"{f} is there but this computer cannot write to it"
    return ON, f"Programs are saved to {f}"


# ---------------------------------------------------------------- Haas
def haas_checks(read: dict, folder: str = "") -> list[dict]:
    """read: {found: Found.public(), identity, options, control (haas_discover), host, ports}."""
    f = read.get("found") or {}
    ident = read.get("identity") or {}
    ctl = read.get("control") or {}
    opts = read.get("options") or {}
    host = read.get("host") or "the control"
    ports = read.get("ports") or {}
    mt, md = bool(f.get("mtconnect")), bool(f.get("mdc"))
    out = []

    out.append(item(
        "network", "Network link", ON if (mt or md) else OFF,
        f"The Haas answers at {host}" if (mt or md) else f"Nothing answers at {host}",
        "OtterCNC reaches the control over your shop network. Everything below needs it.",
        ["Press [SETTING], then choose the Network tab and the Wired Connection tab.",
         "Set Wired Network Enabled to ON.",
         "If your network gives addresses automatically (DHCP), set Obtain Address Automatically to ON. "
         "If not, type the IP Address, Subnet Mask, Default Gateway and DNS Server your network administrator gives you.",
         "Press [F4]. Wait until Status in the Wired Network Information box shows UP.",
         "Type the IP Address shown there into OtterCNC (Change, on the machine page)."],
        ["haas_network", "haas_mdc"]))

    sw = ident.get("software") or ""
    old = bool(sw) and _ver(sw) < _ver(MTC_MIN_SOFTWARE)
    name = (ctl.get("devices") or [""])[0] if ctl.get("devices") else ""
    found_mt = (f"MTConnect answers on port {f.get('mtc_port') or ports.get('mtconnect') or 8082}"
                + (f" (device {name})" if name else "") if mt else
                "MTConnect does not answer" + (f" on port {ports.get('mtconnect')}" if ports.get("mtconnect") else ""))
    notes = []
    if old:
        notes.append(f"This control runs software {sw}. Haas recommends {MTC_MIN_SOFTWARE} or higher for MTConnect.")
    if "/" in name or "/" in (ident.get("model") or ""):
        notes.append("Haas says machines with a \"/\" in their name need a patch to use MTConnect. Ask your Haas Factory Outlet whether this one does.")
    out.append(item(
        "mtconnect", "MTConnect", ON if mt else OFF, found_mt,
        "Live state, program, part count, alarms, machine position while it moves, travel limits, maximum spindle "
        "speed, options, tool table and work offsets, all in one read.",
        ["Press [SETTING], then choose the Network tab.",
         "Open the MTConnect tab. Set MTConnect to ON and Port to 8082.",
         "Press [F4] to apply, as on the other Network tabs.",
         "If there is no MTConnect tab, the option may need to be turned on by your Haas Factory Outlet."],
        ["mm_ngc", "haas_mdc"],
        ["The MTConnect tab, its fields and [F4] are from MachineMetrics' guide, not a Haas manual. "
         "Haas's own page gives port 8082 but not the menu."], notes=notes))

    out.append(item(
        "mdc", "Machine Data Collection (Setting 143)", ON if md else OFF,
        f"MDC answers on port {ports.get('mdc') or 5051}" if md else
        "MDC does not answer" + (f" on port {ports.get('mdc')}" if ports.get("mdc") else ""),
        "Spindle load during your own jobs, which OtterCNC uses to learn the cutting force of each material and "
        "tool with no extra machine time. No Haas MTConnect agent publishes spindle load.",
        ["Make sure the machine is on the network (Network link above).",
         "Press [SETTING] and find Setting 143, Machine Data Collection Port.",
         "Set it to 5051. Do not use 8082 or 9090 to 9999: the control uses those.",
         "If OtterCNC uses another port, type the same number in OtterCNC (Change, on the machine page)."],
        ["haas_mdc", "haas_settings", "mm_ngc"],
        ["How to type a value into a setting (the keys) is not in the sources below."]))

    st, words = folder_state(folder)
    share = ctl.get("netshare") or ""
    out.append(item(
        "programs", "Program files: Net Share or USB", st,
        words + (f". The control's Net Share name is {share}." if share else ""),
        "OtterCNC writes each job as an O-number program into this folder. You load it at the control and prove it "
        "out. OtterCNC never sends it to the control by itself.",
        [f"Net Share, on the Haas: press [SETTING], Network tab, Net Share tab. Type a Cnc Network Name"
         + (f" (this control reports {share})" if share else "") + ".",
         "Set Local Net Share Enabled and Local Net Share Security to ON. Type a Local Password. Press [F4] and wait "
         "for Local Net Share to show UP.",
         "On this computer, open \\\\ and the Cnc Network Name. Sign in as .\\haas with that password. "
         "The control's User Data folder then opens here.",
         "Or USB: plug a USB stick into this computer.",
         "Type that folder below and press Use this folder."],
        ["haas_network"],
        ["Loading a program from a USB stick at the control, and which folder the control lists programs from, "
         "are not in the sources below."], check="folder"))

    pr = ctl.get("probing")
    if pr is None or not pr.get("published"):
        sp_st, sp_found = UNKNOWN, ("MTConnect is off, so OtterCNC cannot see the tool table's probe settings"
                                    if not mt else "This control does not publish its tool types")
        ts_st, ts_found = sp_st, sp_found
    else:
        tools = pr.get("probe_tools") or []
        sp_st = ON if tools else OFF
        sp_found = (f"Tool {', '.join(map(str, tools))} is set up as a probe (tool type PROBE)" if tools
                    else "No tool in the tool table has tool type PROBE")
        tt = pr.get("tools_probe_type") or []
        ts_st = ON if tt else OFF
        ts_found = (f"{len(tt)} tool{'s are' if len(tt) != 1 else ' is'} set to be measured on the tool setter "
                    f"(Probe Type {', '.join(map(str, pr.get('probe_type_values') or []))})" if tt
                    else "No tool has a Probe Type set, so the tool setter measures none")
    out.append(item(
        "spindle_probe", "Spindle probe (WIPS work probe)", sp_st, sp_found,
        "Recorded on the machine so plans and Learn know it is there. OtterCNC sends no probe moves itself.",
        ["If a probe is fitted: in the tool offsets table, set the tool type of the probe's tool number to Probe.",
         "Calibrate it: press [EDIT], then VPS > PROBING > CALIBRATION > Spindle Probe Length Calibration. Enter the "
         "probe's tool number and press [CYCLE START].",
         "If no probe is fitted: a probe added later needs a configuration patch from a Haas service technician."],
        ["haas_wips_cal", "haas_wips_install", "haas_samples"],
        ["That tool type PROBE marks the spindle probe is read from real tool tables (VF-6/40, UMC-500SS), not a Haas page."]))
    out.append(item(
        "tool_setter", "Tool setter (WIPS tool probe)", ts_st, ts_found,
        "Tool lengths measured on the machine. OtterCNC reads them from the tool table and checks every T number "
        "against them before it writes a program.",
        ["In the tool offsets table, set Probe Type to 1 or 2 for each tool to measure its length only, with "
         "Edge Measure Height at zero.",
         "Calibrate the setter first: press [EDIT], then VPS > PROBING > CALIBRATION > Tool Probe Calibration, with a "
         "calibration tool of known length and diameter, then press [CYCLE START]."],
        ["haas_wips_op", "haas_wips_cal"],
        ["What Probe Type 1 and 2 each mean (rotating or not) is not spelled out in the sources below."]))

    if ctl.get("units"):
        out.append(item(
            "units", "Program units (Setting 9)", INFO,
            f"The control is set to {ctl['units']}" + (" (Setting 9 = 0)" if ctl["units"] == "inch" else ""),
            "OtterCNC writes programs in the same units (G20 for inch, G21 for mm).",
            ["To change it: Setting 9, Dimensioning, INCH or MM. Offsets convert; programs in memory do not."],
            ["haas_s9", "haas_samples"],
            ["Which number means inch (0 or 1) is not in Haas's page; every real sample read says 0 on US machines."]))

    off = {k: v for k, v in opts.items() if str(v).strip().lower() in ("false", "off", "0", "no")}
    onn = {k: v for k, v in opts.items() if k not in off}
    if opts:
        out.append(item(
            "options", "Options the control reports", INFO,
            f"{len(onn)} on, {len(off)} off",
            "OtterCNC plans with what the control has (for example rigid tapping, through-spindle coolant, the "
            "maximum spindle speed).",
            ["Ask your Haas Factory Outlet about any option that is off."],
            ["haas_samples"],
            ["How an option is bought or turned on is not in the sources below."],
            notes=[f"Off: {', '.join(sorted(off))}."] if off else []))
    return out


# ---------------------------------------------------------------- Grbl
_SET = re.compile(r"^\$(\d+)=(-?\d*\.?\d+)")


def grbl_settings(text: str) -> dict[int, float]:
    return {int(m.group(1)): float(m.group(2)) for m in (_SET.match(x.strip()) for x in (text or "").splitlines()) if m}


def grbl_checks(text: str | None, why_unknown: str = "") -> list[dict]:
    s = grbl_settings(text or "")
    unk = not s

    def st(n, on=lambda v: v != 0):
        return UNKNOWN if unk or n not in s else (ON if on(s[n]) else OFF)

    def val(n):
        return "?" if n not in s else f"{s[n]:g}"

    def saw(n):
        return f"${n}={val(n)}" if n in s else f"${n} is not in this controller's settings report"
    note = why_unknown or "OtterCNC has not read the controller's settings ($$) yet"
    return [
        item("homing", "Homing cycle ($22)", st(22), note if unk else saw(22),
             "A known machine zero every time, so saved positions, keep-out zones and soft limits mean something.",
             ["Fit limit switches at the ends of travel and wire them to the limit pins.",
              "Check each axis moves the right way ($3) and the switches are not shown as triggered.",
              "Set $130, $131 and $132 to the travel, within about 20 %.",
              "Then type $22=1 in the console. OtterCNC never changes a Grbl setting itself."],
             ["grbl_cfg"]),
        item("soft_limits", "Soft limits ($20)", st(20), note if unk else saw(20),
             "Grbl holds any move that would leave the travel, before it starts.",
             ["Soft limits need homing on and the max travel set ($130 to $132).", "Then type $20=1."], ["grbl_cfg"]),
        item("hard_limits", "Hard limits ($21)", st(21), note if unk else saw(21),
             "A limit switch stops all motion at once.",
             ["Wire switches near the end of each axis, then type $21=1. Homing can share the same switches."],
             ["grbl_cfg"]),
        item("travel", "Max travel ($130 to $132)", UNKNOWN if unk else (ON if all(s.get(n, 0) > 0 for n in (130, 131, 132)) else OFF),
             note if unk else f"X {val(130)} mm, Y {val(131)} mm, Z {val(132)} mm",
             "OtterCNC plans inside this travel.", ["Measure each axis end to end and type $130=, $131=, $132= in mm."],
             ["grbl_cfg"]),
        item("probe", "Probe input ($6)", UNKNOWN, "Grbl's settings do not say whether a probe is wired. "
             + ("" if unk or 6 not in s else f"$6={val(6)} (1 inverts the pin)."),
             "Recorded on the machine. OtterCNC sends no probe moves in this version.",
             ["Wire the probe or touch plate to the probe pin. If it reads triggered when open, type $6=1 (a power cycle may be needed)."],
             ["grbl_cfg"], check="person"),
        item("report_units", "Report units ($13)", INFO if not unk else UNKNOWN,
             note if unk else ("Positions reported in inches" if s.get(13) else "Positions reported in mm"),
             "OtterCNC reads either and works in mm inside.", ["$13=1 reports inches, $13=0 mm."], ["grbl_cfg"]),
    ]


# ---------------------------------------------------------------- LinuxCNC
def lcnc_checks(m: dict | None, why_unknown: str = "") -> list[dict]:
    if not m:
        note = why_unknown or "The bridge is not connected"
        return [item("bridge", "studio-bridge link", OFF, note,
                     "OtterCNC reads the machine's INI and HAL through the bridge, and its live state.",
                     ["On the LinuxCNC computer, install and run studio-bridge (see its README). It prints a pairing code.",
                      "In OtterCNC: Add a machine, LinuxCNC, type the computer's name and the code."], ["bridge"])]
    joints = m.get("joints") or []
    axes = m.get("axes") or {}
    homed = [j for j in joints if j.get("home_sequence") not in (None, "")]
    lim = [a for a, v in axes.items() if v.get("min_limit") is not None and v.get("max_limit") is not None
           and abs(v["min_limit"]) < 1e8 and abs(v["max_limit"]) < 1e8]
    tt = m.get("tool_table") or {}
    probe = (m.get("probe") or {}).get("wired")
    return [
        item("bridge", "studio-bridge link", ON, f"Connected: {m.get('name') or 'LinuxCNC'}",
             "OtterCNC reads the machine's INI and HAL through the bridge, and its live state.", [], ["bridge"]),
        item("homing", "Homing sequence", ON if joints and len(homed) == len(joints) else OFF,
             f"{len(homed)} of {len(joints)} joints have HOME_SEQUENCE",
             "HOME ALL homes every joint in order; positions and limits then mean something.",
             ["In the INI, give each [JOINT_n] a HOME_SEQUENCE (lower numbers home first)."], ["lcnc_homing"]),
        item("soft_limits", "Soft limits", ON if lim else OFF,
             f"Set on {', '.join(sorted(lim))}" if lim else "No axis has MIN_LIMIT and MAX_LIMIT",
             "OtterCNC plans inside the soft limits.",
             ["In the INI, set MIN_LIMIT and MAX_LIMIT in each [AXIS_<letter>] section, in machine units. "
              "They apply once the axis is homed."], ["lcnc_ini"]),
        item("probe", "Probe input", ON if probe else OFF if probe is False else UNKNOWN,
             "motion.probe-input is connected in HAL" if probe else "motion.probe-input is not connected in HAL",
             "G38.n probing works on the controller. OtterCNC sends no probe moves in this version.",
             ["In a HAL file, net the probe's input pin to motion.probe-input (TRUE when touching)."], ["lcnc_motion"]),
        item("tool_table", "Tool table", ON if tt.get("tools") or tt.get("path") else OFF,
             f"{len(tt.get('tools') or [])} tools in {tt.get('path') or 'the tool table'}" if tt else "No TOOL_TABLE",
             "OtterCNC reads tool numbers and lengths from it.",
             ["In the INI, [EMCIO] TOOL_TABLE = tool.tbl names the file."], ["lcnc_ini"]),
    ]


# ---------------------------------------------------------------- summary
CAN = {
    "grbl": {"homing": "Home to a known machine zero", "soft_limits": "Have Grbl refuse moves outside the travel",
             "hard_limits": "Stop at a limit switch", "travel": "Plan inside the travel the controller reports",
             "probe": "Use a wired probe input"},
    "linuxcnc": {"bridge": "Read the machine's INI, HAL and live state", "homing": "Home every joint in order",
                 "soft_limits": "Plan inside the soft limits", "probe": "Use the probe input (G38)",
                 "tool_table": "Read tool numbers and lengths"},
    "haas": {"network": None,
             "mtconnect": "Show live state, program, part count and alarms; read travel, maximum spindle speed, options, tool table and offsets",
             "mdc": "Learn cutting force from spindle load during your own jobs",
             "programs": "Save each job as a program in the folder you chose",
             "spindle_probe": "Know the spindle probe is there",
             "tool_setter": "Use the tool lengths the setter measured"},
}


def summary(family: str, checks: list[dict], dnc: bool = False) -> dict:
    """{can: [str], cannot: [str], always: [str]}: what OtterCNC can do on this machine now."""
    can, cannot = [], []
    words = CAN.get(family, {})
    for c in checks:
        w = words.get(c["id"]) if family in CAN else (c["title"] if c["status"] != INFO else None)
        if not w:
            continue
        if c["status"] == ON:
            can.append(w)
        elif c["status"] in (OFF, UNKNOWN):
            cannot.append(f"{w} ({c['title']}: {'off' if c['status'] == OFF else 'not known'})")
    always = []
    if family == "haas":
        if any(c["id"] == "mdc" and c["status"] == ON for c in checks) or any(c["id"] == "mtconnect" and c["status"] == ON for c in checks):
            can.insert(0, "Read the machine's model, serial and software from the control")
        always = ["OtterCNC only reads the Haas. It never moves it or changes a setting.",
                  "Sending a program to the control (DNC) is on: you turned it on, on the machine page." if dnc else
                  "Sending a program to the control (DNC) is off. Only you can turn it on, on the machine page."]
    else:
        always = ["OtterCNC never changes a controller setting. You make each change at the machine."]
    return {"can": can, "cannot": cannot, "always": always}


# ---------------------------------------------------------------- reading the machine (all reads)
def _haas(app, mid: str) -> dict:
    from controllers import haas as H
    from controllers import haas_api as A
    ln = A.load_link(mid, getattr(app, "machines_root", None))
    r = H.HaasReader(ln["host"], ln["mtc_port"], ln["mdc_port"], timeout=2.0)
    try:
        found = r.probe()
        read = {"found": found.public(ln["host"]), "host": ln["host"],
                "ports": {"mtconnect": r.mtc_port, "mdc": r.mdc_port}}
        if found.ok:
            d = r.discover()
            read.update(identity=d["identity"], options=d["options"], control=d.get("control") or {})
    finally:
        r.close()
    checks = haas_checks(read, ln.get("save_folder", ""))
    return {"family": "haas", "machine": mid, "checks": checks, "summary": summary("haas", checks, bool(ln.get("dnc_enabled"))),
            "folder": ln.get("save_folder", ""), "identity": read.get("identity") or {}, "found": read["found"]}


def _grbl(app, mid: str) -> dict:
    from studioapi import settings as S
    text, why = None, ""
    active = S.load(app).get("active_machine")
    if active != mid:
        why = "This machine is not the one OtterCNC is connected to: choose Use in Control, then Check again"
    else:
        read = getattr(getattr(app, "svc", None), "read_settings", None)
        try:
            text = read() if read else None
            if read is None:
                why = "This connection cannot read the controller's settings"
        except Exception as exc:  # noqa: BLE001 - said on the page; nothing was sent but $$
            why = f"Could not read the settings: {exc}. Connect in Control, then Check again"
    checks = grbl_checks(text, why)
    return {"family": "grbl", "machine": mid, "checks": checks, "summary": summary("grbl", checks)}


def _lcnc(app, mid: str) -> dict:
    m, why = None, ""
    try:
        from controllers import lcnc_api as L
        m = L._ctl(app, mid).client.request("describe")["machine"]
    except Exception as exc:  # noqa: BLE001
        why = f"The bridge does not answer: {exc}"
    checks = lcnc_checks(m, why)
    return {"family": "linuxcnc", "machine": mid, "checks": checks, "summary": summary("linuxcnc", checks)}


def guide(app, mid: str) -> dict:
    from studioapi import settings as S
    mine = next((m for m in S.load(app).get("machines") or [] if m["id"] == mid), None)
    if mine is None:
        raise ValueError(f"{mid} is not one of your machines")
    kind = (mine.get("connection") or {}).get("kind")
    if kind in (None, "profile-only"):
        checks = [item("link", "Controller link", OFF, "This machine is a profile only: OtterCNC has no link to its controller",
                       "With a link, OtterCNC reads what the controller offers and shows how to turn on what is off.",
                       ["Add the machine again with its connection: USB (Grbl), LinuxCNC or Haas, from Add a machine."],
                       check="person")]
        out = {"family": "none", "machine": mid, "checks": checks, "summary": summary("none", checks)}
    else:
        out = {"haas": _haas, "linuxcnc": _lcnc}.get(kind, _grbl)(app, mid)
    return {**out, "name": mine.get("name") or mid, "connection": kind,
            "sources": {k: SOURCES[k] for k in sorted({s for c in out["checks"] for s in c["sources"]})}}


def handle(app, method: str, path: str, query: dict, body, agent: str | None):
    parts = [p for p in path.split("/") if p][2:]
    if method == "GET" and len(parts) == 1:
        from controllers import haas as H
        try:
            return 200, guide(app, parts[0])
        except (H.HaasError, OSError) as exc:
            return 409, {"error": str(exc)}
        except ValueError as exc:
            return 404, {"error": str(exc)}
    return None
