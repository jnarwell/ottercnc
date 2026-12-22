"""Setup checks as data. Three kinds:

  auto     the software verifies it from an observation the caller supplies (machine state,
           dial reader, microphone level). Never confirmable by hand: no observation, no pass.
  measure  the operator types a measured number; the software checks it is plausible and keeps
           it in the session context (e.g. plate thickness feeds the job builder).
  confirm  nothing can sense it; a person confirms it, by name. `critical` ones carry the
           lesson that made them a check and cannot be skipped.

The lessons from the hand-run week are written in here, each with where it came from.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

KINDS = ("auto", "measure", "confirm")
OPS = ("==", ">=", "<=", "between")

DIAL_MIN_CONF = 1.3  # dialmeter.MIN_CONF: below this the reader does not trust a needle angle
MIC_MAX_PEAK = 0.9  # full scale = 1.0; audio.py flags clipping at >= 0.999. Headroom for the loudest dial


@dataclass(frozen=True)
class Check:
    id: str
    text: str
    kind: str  # auto | measure | confirm
    observe: str = ""  # auto: observation key; measure: context key the value is stored as
    op: str = ""
    threshold: object = None  # value, or (lo, hi) for "between"
    unit: str = ""
    critical: bool = False  # confirm: must be confirmed explicitly, by a named person
    lesson: str = ""  # why this check exists (date, evidence)
    after: str = ""  # auto: stays pending until the setup step with this check id has passed


@dataclass(frozen=True)
class Outcome:
    status: str  # pass | fail | pending
    message: str
    value: object = None


STOPPED = "Stopped"  # observations "state" after a STOP or watchdog trip, until re-armed
MISSING = "_missing"  # observations key: {observed key: why the app can never read it here}


def _compare(op: str, value: object, threshold: object) -> bool:
    if op == "==":
        return value == threshold
    if isinstance(value, bool) or not isinstance(value, (int, float)) or math.isnan(float(value)):
        return False
    v = float(value)
    if op == ">=":
        return v >= float(threshold)
    if op == "<=":
        return v <= float(threshold)
    if op == "between":
        lo, hi = threshold
        return float(lo) <= v <= float(hi)
    raise ValueError(f"unknown op {op!r}")


# What an automatic check saw, in the words a machinist reads (hunt M5: never "state = 'Idle' (ok == 'Idle')").
# observe key -> (what it watches, words when it passes, words when it does not; {v} is the value)
WORDS = {
    "connected": ("the connection", "connected", "not connected: press Connect in Control"),
    "state": ("the machine state", "the machine is {v}", "the machine is {v}, not Idle"),
    "homed": ("homing", "homed", "not homed: home the machine in Control"),
    "setup_in_keep_out": ("the keep-out zones", "the tool is outside every keep-out zone",
                          "the tool is inside a keep-out zone: jog it out"),
    "dial_conf": ("the dial reading", "the camera reads the dial",
                  "the camera does not read the dial yet: aim it at the dial face, then press Lock dial"),
    "gauge_readable": ("the gauge display", "the camera reads the gauge display",
                       "the camera does not read the gauge display yet: aim it at the display, then press Lock gauge"),
    "mic_peak": ("the microphone level", "the microphone is not clipping (peak {v:.0%} of full scale)",
                 "the microphone clips (peak {v:.0%} of full scale): turn its gain down"),
    "work_zero_set": ("the work zero", "work zero set on X, Y and Z", "work zero not set on X, Y and Z yet"),
    "probe_configured": ("the probe", "a probe is set up", "no probe set up for this machine"),
    "haas_answering": ("the Haas", "the Haas answers", "the Haas does not answer: check its network settings"),
    "haas_cut_samples": ("a program cutting", "OtterCNC has seen {v} spindle load samples from its programs",
                         "OtterCNC has not seen one of its programs cutting on this Haas yet"),
}


def _say(text: str, v: object) -> str:
    try:
        return text.format(v=v)
    except (ValueError, TypeError):
        return text.format(v="")


def _range(check: Check) -> str:
    if check.op == "between":
        lo, hi = check.threshold
        return f"{lo:g} to {hi:g} {check.unit}".strip()
    return f"{ {'>=': 'at least', '<=': 'at most', '==': ''}.get(check.op, '')} {check.threshold:g} {check.unit}".strip()


def evaluate(check: Check, observations: dict | None = None, entered: object = None,
             confirmed_by: str | None = None) -> Outcome:
    """Pure: the outcome of one check given what the caller observed / the operator entered."""
    if check.kind == "auto":
        obs = observations or {}
        what, yes, no = WORDS.get(check.observe, (check.text.lower(), check.text, f"not yet: {check.text.lower()}"))
        if check.observe not in obs:
            why = (obs.get(MISSING) or {}).get(check.observe)
            if why:  # the app knows it can never see this value: say so instead of waiting forever
                return Outcome("fail", why)
            return Outcome("pending", f"waiting for {what}")
        v = obs[check.observe]
        ok = _compare(check.op, v, check.threshold)
        msg = _say(yes if ok else no, v)
        if check.observe == "state" and not ok and v == "Alarm":
            msg += ": unlock or home it in Control"
        if check.observe == "state" and not ok and v == STOPPED:
            msg = "the machine is stopped (STOP): re-arm it in Control, then home it"
        return Outcome("pass" if ok else "fail", msg, v)
    if check.kind == "measure":
        if entered is None:
            return Outcome("pending", f"enter the value in {check.unit}" if check.unit else "enter the value")
        try:
            v = float(entered)
        except (TypeError, ValueError):
            return Outcome("fail", f"{entered!r} is not a number")
        ok = _compare(check.op, v, check.threshold)
        return Outcome("pass" if ok else "fail",
                       f"{v:g} {check.unit}".strip() + (" recorded" if ok else f" is outside {_range(check)}: measure again"),
                       v)
    if check.kind == "confirm":
        if not confirmed_by or not str(confirmed_by).strip():
            return Outcome("pending", "a person must confirm this" + (" (critical)" if check.critical else ""))
        return Outcome("pass", f"confirmed by {confirmed_by}", True)
    raise ValueError(f"unknown check kind {check.kind!r}")


# ---- the standard checks ------------------------------------------------------------------------
CONNECTED = Check("connected", "Machine connected and answering status", "auto", "connected", "==", True)
IDLE = Check("idle", "Controller Idle (not Alarm, not running)", "auto", "state", "==", "Idle",
             lesson="a controller in Alarm or still running cannot start a test")
HOMED = Check("homed", "Machine homed this session", "auto", "homed", "==", True,
              lesson="positions mean nothing until the machine is homed; travel limits and keep-out zones "
                     "apply only after homing")
# what the software can see (the tool against the machine's keep-out zones) and what only a person
# can (the path itself) are two steps, so neither ticks itself for the other (hunt2 learn minor 5)
KEEP_OUT = Check(
    "keep_out", "The tool is outside every keep-out zone the machine has",
    "auto", "setup_in_keep_out", "==", False,
    lesson="keep-out zones come from the machine's settings; with none, only the travel limits apply")
PATH_CLEAR = Check("path_clear", "Nothing in the machine's path: you looked along every move of the test",
                   "confirm", critical=True,
                   lesson="the software knows the keep-out zones, not what is on the table")
DIAL_LOCK = Check("dial_lock", "The camera reads the dial needle clearly", "auto",
                  "dial_conf", ">=", DIAL_MIN_CONF,
                  lesson="readings taken without a clear view of the dial cannot be used")
GAUGE_READABLE = Check("gauge_readable", "The camera reads the force gauge display", "auto",
                       "gauge_readable", "==", True,
                       lesson="the test stops if the camera loses the gauge display")
MIC_NOT_CLIPPING = Check(
    "mic_not_clipping", "The microphone does not clip with the router running at the fastest speed you will use",
    "auto", "mic_peak", "<=", MIC_MAX_PEAK,
    lesson="a clipped recording loses the sound level at that speed", after="mic_gain_set")
WORK_ZERO = Check("work_zero", "Work zero set on the stock (X/Y corner, Z on the top face)", "auto",
                  "work_zero_set", "==", True)
PLUNGER_AXIS = Check(
    "plunger_axis", "The indicator plunger points along the test axis, and only along it: no side load and "
                    "no Z load on the stylus, nothing can drive into the dial body",
    "confirm", critical=True,
    lesson="plungers move along their own axis only: an off-axis load can destroy a dial indicator")
# the same rule for a force gauge (hunt M7: a gauge step must not talk about a dial)
GAUGE_AXIS = Check(
    "gauge_axis", "The gauge's tip points along the test axis, and only along it: the pin loads it square, "
                  "no side load and no Z load on the tip, nothing can drive into the gauge body",
    "confirm", critical=True,
    lesson="a force gauge takes load along its own axis only: an off-axis load misreads and can bend or "
           "break the gauge's tip")
# placing an instrument is a person's word, not a software guess (hunt M8)
DIAL_PLACED = Check("dial_placed", "Dial base clamped on the table where the step says, the indicator and its "
                    "base out of the machine's path", "confirm", critical=True)
GAUGE_PLACED = Check("gauge_placed", "Force gauge clamped on the table where the step says, its body and the "
                     "clamp out of the machine's path", "confirm", critical=True)
MIC_GAIN_SET = Check("mic_gain_set", "Gain set with the router running at the fastest speed you will use",
                     "confirm",
                     lesson="a level checked in silence says nothing about the loudest setting")
PLATE_THICKNESS = Check(
    "plate_thickness", "Measure the plate thickness with calipers at three places; enter the thinnest",
    "measure", "plate_thickness_mm", "between", (1.5, 25.0), "mm",
    lesson="cut depths are planned from the measured thickness")
STOCK_CLAMPED = Check("stock_clamped", "Stock clamped flat, clamps clear of the cut area (Control shows the path once the job is written)",
                      "confirm", critical=True)
ROUTER_OFF = Check("router_off", "Spindle switched off and stopped", "confirm")
EAR_PROTECTION = Check("ear_protection", "Ear protection on", "confirm")
AIR_CUT_FIRST = Check("air_cut_first", "I air cut the job in Control first (Z raised) and watch it end to end, before any cut",
                      "confirm", critical=True,
                      lesson="an air cut shows the whole path before any metal is cut")
CLEAR_TRAVEL = Check("clear_travel", "Clear travel behind the pin for the whole test (checked by eye)",
                     "confirm")
PIN_IN_COLLET = Check("pin_in_collet", "1/4 in pin gauge in the collet, collet nut tight", "confirm")
TOOL_IN_COLLET = Check("tool_in_collet", "The test's tool in the collet, stick-out as on the job sheet",
                       "confirm")

PROBE_CONFIGURED = Check(
    "probe_configured", "A probe is set up for this machine", "auto",
    "probe_configured", "==", True,
    lesson="probing tests cannot start until a probe is set up for this machine")
RULE_ALIGNED = Check("rule_aligned", "Steel rule taped flat along the axis, graduations under the crosshair "
                     "at both ends", "confirm")
MICROSCOPE_FOCUS = Check("microscope_focus", "USB microscope on the spindle mount, rule graduations sharp "
                         "across the field", "confirm")
SCRAP_SHEET = Check("scrap_sheet", "Scrap sheet (MDF / ply) clamped flat over the area; marking plunges "
                    "are 0.2 mm deep, nothing else is cut", "confirm", critical=True)

# a Haas is only read (controllers/haas_api.py watch): these come from what OtterCNC reads, never a tick
HAAS_ANSWERING = Check("haas_answering", "OtterCNC reads the Haas over the network", "auto",
                       "haas_answering", "==", True)
HAAS_CUTTING = Check("haas_cutting", "OtterCNC has seen a program it wrote cutting on this Haas", "auto",
                     "haas_cut_samples", ">=", 1)

ALL = {c.id: c for c in (HAAS_ANSWERING, HAAS_CUTTING, CONNECTED, IDLE, HOMED, KEEP_OUT, PATH_CLEAR, DIAL_LOCK, GAUGE_READABLE, MIC_NOT_CLIPPING,
                         WORK_ZERO, PLUNGER_AXIS, PLATE_THICKNESS, STOCK_CLAMPED, ROUTER_OFF, EAR_PROTECTION,
                         AIR_CUT_FIRST, CLEAR_TRAVEL, PIN_IN_COLLET, TOOL_IN_COLLET, PROBE_CONFIGURED,
                         RULE_ALIGNED, MICROSCOPE_FOCUS, SCRAP_SHEET, GAUGE_AXIS, DIAL_PLACED, GAUGE_PLACED,
                         MIC_GAIN_SET)}
