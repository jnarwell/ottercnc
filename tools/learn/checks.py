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


@dataclass(frozen=True)
class Outcome:
    status: str  # pass | fail | pending
    message: str
    value: object = None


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


def evaluate(check: Check, observations: dict | None = None, entered: object = None,
             confirmed_by: str | None = None) -> Outcome:
    """Pure: the outcome of one check given what the caller observed / the operator entered."""
    if check.kind == "auto":
        obs = observations or {}
        if check.observe not in obs:
            why = (obs.get(MISSING) or {}).get(check.observe)
            if why:  # the app knows it can never see this value: say so instead of waiting forever
                return Outcome("fail", why)
            return Outcome("pending", f"waiting for '{check.observe}' from the machine")
        v = obs[check.observe]
        ok = _compare(check.op, v, check.threshold)
        return Outcome("pass" if ok else "fail",
                       f"{check.observe} = {v!r} ({'ok' if ok else 'needs'} {check.op} {check.threshold!r})", v)
    if check.kind == "measure":
        if entered is None:
            return Outcome("pending", f"enter {check.observe} ({check.unit})")
        try:
            v = float(entered)
        except (TypeError, ValueError):
            return Outcome("fail", f"{entered!r} is not a number")
        ok = _compare(check.op, v, check.threshold)
        return Outcome("pass" if ok else "fail",
                       f"{check.observe} = {v:g} {check.unit} ({'plausible' if ok else 'outside'} {check.threshold!r})",
                       v)
    if check.kind == "confirm":
        if not confirmed_by or not str(confirmed_by).strip():
            return Outcome("pending", "a person must confirm this" + (" (critical)" if check.critical else ""))
        return Outcome("pass", f"confirmed by {confirmed_by}", True)
    raise ValueError(f"unknown check kind {check.kind!r}")


# ---- the standard checks ------------------------------------------------------------------------
CONNECTED = Check("connected", "Machine connected and answering status", "auto", "connected", "==", True)
IDLE = Check("idle", "Controller Idle (not Alarm, not running)", "auto", "state", "==", "Idle",
             lesson="the board resets on every port open and boots in Alarm (12-13 runaway)")
HOMED = Check("homed", "Machine homed this session", "auto", "homed", "==", True,
              lesson="un-homed machine coordinates name no place; the homed box and the keep-out zones "
                     "only exist after $H (service.homed_box)")
KEEP_OUT = Check(
    "keep_out", "Nothing in the machine's path (nor in a keep-out zone, when the machine has any)",
    "auto", "setup_in_keep_out", "==", False,
    lesson="keep-out zones are the machine's own (machine settings); a machine with none has only the homed box")
DIAL_LOCK = Check("dial_lock", f"Dial reader locked on the needle, confidence >= {DIAL_MIN_CONF}", "auto",
                  "dial_conf", ">=", DIAL_MIN_CONF,
                  lesson="12-17: readings with no readable dial (125012 M2) had to be thrown away")
GAUGE_READABLE = Check("gauge_readable", "Force-gauge display read by the camera (3 of 3 frames)", "auto",
                       "gauge_readable", "==", True,
                       lesson="12-18: four gauge runs died 'gauge unreadable' (133650, 154440, 155243, 161252)")
MIC_NOT_CLIPPING = Check(
    "mic_not_clipping", f"Microphone peak <= {MIC_MAX_PEAK} of full scale at the LOUDEST setting you will use",
    "auto", "mic_peak", "<=", MIC_MAX_PEAK,
    lesson="12-19 chatter map: the mic clipped at dials 5-6, so levels there are lost (frequency survives)")
WORK_ZERO = Check("work_zero", "Work zero set on the stock (X/Y corner, Z on the top face)", "auto",
                  "work_zero_set", "==", True)
PLUNGER_AXIS = Check(
    "plunger_axis", "The indicator plunger points along the test axis, and only along it: no side load and "
                    "no Z load on the stylus, nothing can drive into the dial body",
    "confirm", critical=True,
    lesson="plungers move along their own axis only: an off-axis load can destroy a dial indicator")
PLATE_THICKNESS = Check(
    "plate_thickness", "Measure the plate thickness with calipers at three places; enter the thinnest",
    "measure", "plate_thickness_mm", "between", (1.5, 25.0), "mm",
    lesson="12-19: the 6061 plate was 3.01 mm; cut depths are planned against the measured value")
STOCK_CLAMPED = Check("stock_clamped", "Stock clamped flat, clamps outside the cut area shown in the preview",
                      "confirm", critical=True)
ROUTER_OFF = Check("router_off", "Router switched OFF at its own switch and stopped", "confirm")
EAR_PROTECTION = Check("ear_protection", "Ear protection on (dials 4-6 are loud)", "confirm")
AIR_CUT_FIRST = Check("air_cut_first", "Air cut of the same program done and watched first (Z raised)",
                      "confirm", critical=True,
                      lesson="12-19: every real cut was paired with an air cut first (acoustic/ air vs real)")
CLEAR_TRAVEL = Check("clear_travel", "Clear travel behind the pin for the whole test (checked by eye)",
                     "confirm")
PIN_IN_COLLET = Check("pin_in_collet", "1/4 in pin gauge in the collet, collet nut tight", "confirm")
TOOL_IN_COLLET = Check("tool_in_collet", "The test's tool in the collet, stick-out as on the job sheet",
                       "confirm")

PROBE_CONFIGURED = Check(
    "probe_configured", "A probe is configured for this machine (Control > Probe is enabled)", "auto",
    "probe_configured", "==", True,
    lesson="probing stays refused (service.probe_why) until a probe is in the machine profile; a test that "
           "needs G38 cannot start before that")
RULE_ALIGNED = Check("rule_aligned", "Steel rule taped flat along the axis, graduations under the crosshair "
                     "at both ends", "confirm")
MICROSCOPE_FOCUS = Check("microscope_focus", "USB microscope on the spindle mount, rule graduations sharp "
                         "across the field", "confirm")
SCRAP_SHEET = Check("scrap_sheet", "Scrap sheet (MDF / ply) clamped flat over the area; marking plunges "
                    "are 0.2 mm deep, nothing else is cut", "confirm", critical=True)

ALL = {c.id: c for c in (CONNECTED, IDLE, HOMED, KEEP_OUT, DIAL_LOCK, GAUGE_READABLE, MIC_NOT_CLIPPING,
                         WORK_ZERO, PLUNGER_AXIS, PLATE_THICKNESS, STOCK_CLAMPED, ROUTER_OFF, EAR_PROTECTION,
                         AIR_CUT_FIRST, CLEAR_TRAVEL, PIN_IN_COLLET, TOOL_IN_COLLET, PROBE_CONFIGURED,
                         RULE_ALIGNED, MICROSCOPE_FOCUS, SCRAP_SHEET)}
