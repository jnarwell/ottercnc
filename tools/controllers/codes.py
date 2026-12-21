"""Error and alarm codes per firmware family: protocol facts, re-worded in our own text.

Sources (numbers and meanings only, no text copied):
  grbl11   gnea/grbl doc/csv/error_codes_en_US.csv, alarm_codes_en_US.csv (v1.1h, bfb67f0)
  grblhal  grblHAL/core errors.h, alarms.h (bf39ad2, 2026-12-15)
  fluidnc  bdring/FluidNC FluidNC/src/Error.h, Alarm.h (2026-12-19)

The same number means different things on different firmware: alarm 10 is a dual-switch
homing failure on Grbl 1.1, E-stop on grblHAL and a spindle-control fault on FluidNC; error 10
is "soft limits need homing" on Grbl 1.1 and a soft-limit violation on the other two. One
shared table would mislabel faults, so there is one table per family.
"""
from __future__ import annotations

from types import MappingProxyType

_COMMON_ERRORS = {
    1: "G-code word without its letter",
    2: "number missing or badly formatted",
    3: "$-command not recognised",
    4: "negative value where a positive one is needed",
    5: "homing is not enabled in the settings",
    6: "step pulse time too short",
    7: "settings storage read failed; defaults restored",
    8: "$-command needs the controller Idle",
    9: "G-code locked out while in alarm or jogging",
    11: "line too long for the line buffer; the line was dropped",
    12: "setting would make the step rate too high",
    13: "safety door open",
    14: "startup or build-info line too long to store",
    15: "jog target outside machine travel; jog ignored",
    16: "jog command malformed or contains a forbidden word",
    17: "laser mode needs a PWM spindle output",
    20: "unsupported or invalid G-code command",
    21: "two commands from the same modal group in one block",
    22: "feed rate not set",
    23: "command needs an integer value",
    24: "two commands that both need axis words in one block",
    25: "word repeated in the block",
    26: "command needs axis words and has none",
    27: "invalid line number",
    28: "a word this command needs (e.g. P or L) has no value",
    29: "work coordinate system not supported",
    30: "G53 is only allowed with G0 or G1",
    31: "axis words given where nothing uses them",
    32: "arc needs at least one axis word in the selected plane",
    33: "motion target invalid",
    34: "arc radius invalid",
    35: "G2/G3 offset form without an I/J/K in the active plane",
    36: "unused value words in the block",
    37: "dynamic tool length offset not on the tool length axis",
}

GRBL11_ERRORS = {**_COMMON_ERRORS,
                 10: "soft limits need homing enabled",
                 38: "tool number above the maximum"}

GRBLHAL_ERRORS = {**_COMMON_ERRORS,
                  10: "soft limit: target outside machine travel",
                  18: "reset asserted",
                  19: "zero or negative where a positive number is required",
                  38: "illegal tool table entry",
                  39: "value out of range",
                  40: "tool change pending",
                  41: "spindle not running",
                  42: "illegal plane for this command",
                  43: "feed rate above the maximum",
                  44: "spindle speed out of range",
                  45: "a limit switch is engaged",
                  46: "homing required",
                  47: "tool error",
                  48: "value word conflict",
                  49: "power-on self test failed",
                  50: "E-stop asserted",
                  51: "motor fault",
                  52: "setting value out of range",
                  53: "setting disabled",
                  54: "invalid canned-cycle retract position",
                  55: "illegal homing configuration",
                  56: "coordinate system locked",
                  57: "unexpected program demarcation (%)",
                  58: "auxiliary port unavailable",
                  60: "SD card mount failed",
                  61: "file read failed",
                  62: "could not open directory",
                  63: "directory not found",
                  64: "SD card not mounted",
                  65: "file system not mounted",
                  66: "file system is read only",
                  70: "Bluetooth init failed",
                  71: "expression: unknown operator",
                  72: "expression: divide by zero",
                  73: "expression: argument out of range",
                  74: "expression: invalid argument",
                  75: "expression: syntax error",
                  76: "expression: invalid result",
                  77: "authentication required",
                  78: "access denied",
                  79: "not allowed during a critical event",
                  80: "flow control outside a macro",
                  81: "flow control syntax error",
                  82: "flow control stack overflow",
                  83: "flow control out of memory",
                  84: "could not open file",
                  85: "file system format failed",
                  86: "auxiliary port unusable",
                  87: "a tool is already in the spindle",
                  88: "no tool in the spindle",
                  89: "file delete failed",
                  90: "cutter compensation active",
                  91: "cutter compensation conflict",
                  92: "cutter compensation invalid",
                  93: "bad comment"}

FLUIDNC_ERRORS = {**_COMMON_ERRORS,
                  5: "setting disabled",
                  10: "soft limit: target outside machine travel",
                  18: "no homing cycles configured",
                  19: "single-axis homing not allowed",
                  38: "value above the maximum",
                  39: "P parameter above the maximum",
                  40: "a control or limit pin is active at startup",
                  60: "file system mount failed", 61: "file read failed",
                  62: "could not open directory", 63: "directory not found",
                  64: "file is empty", 65: "file not found", 66: "could not open file",
                  67: "file system busy", 68: "could not delete directory",
                  69: "could not delete file", 70: "could not rename file",
                  80: "setting number out of range", 81: "invalid setting value",
                  82: "could not create file", 83: "format failed", 90: "message failed",
                  100: "NVS write failed", 101: "NVS stats failed",
                  110: "authentication failed", 111: "end of line", 112: "end of file",
                  113: "reset", 114: "no data",
                  120: "another interface is busy (a job is running on another channel)",
                  130: "jog cancelled",
                  150: "bad pin specification", 151: "bad runtime config setting",
                  152: "configuration invalid", 160: "upload failed", 161: "download failed",
                  162: "read-only setting",
                  170: "expression: divide by zero", 171: "expression: invalid argument",
                  172: "expression: invalid result", 173: "expression: unknown operator",
                  174: "expression: argument out of range", 175: "expression: syntax error",
                  176: "flow control syntax error", 177: "flow control outside a macro",
                  178: "flow control out of memory", 179: "flow control stack overflow",
                  180: "parameter assignment failed", 181: "invalid G-code value word",
                  182: "no saved modal state"}

_COMMON_ALARMS = {
    1: "hard limit: machine stopped abruptly, position likely lost; re-home",
    2: "soft limit: motion target outside machine travel; position kept",
    3: "reset during motion: position likely lost; re-home",
    4: "probe already in the triggered (or untriggered, G38.4/5) state before the cycle",
    5: "probe did not make contact within the programmed travel",
    6: "homing cycle reset",
    7: "safety door opened during homing",
    8: "homing pull-off did not clear the limit switch",
    9: "homing did not find the limit switch within the search distance",
}

GRBL11_ALARMS = {**_COMMON_ALARMS,
                 10: "homing: second switch of a dual axis did not trigger"}

GRBLHAL_ALARMS = {**_COMMON_ALARMS,
                  10: "E-stop asserted: clear it, then reset",
                  11: "homing required",
                  12: "a limit switch is engaged",
                  13: "probe protection triggered",
                  14: "spindle at speed timeout or spindle fault",
                  15: "homing: auto-squaring switch not reached",
                  16: "power-on self test failed",
                  17: "motor fault",
                  18: "homing failed",
                  19: "Modbus exception",
                  20: "I/O expander exception",
                  21: "settings storage (NVS) failed",
                  22: "buffer overflow"}

FLUIDNC_ALARMS = {**_COMMON_ALARMS,
                  10: "spindle control fault",
                  11: "a control or limit pin is active at startup",
                  12: "homing: ambiguous switch",
                  13: "hard stop",
                  14: "unhomed: homing required",
                  15: "initialisation failed",
                  16: "I/O expander reset: reboot required",
                  17: "G-code error in a macro or file",
                  18: "probe hit a hard limit"}

ERRORS = MappingProxyType({"grbl11": MappingProxyType(GRBL11_ERRORS),
                           "grblhal": MappingProxyType(GRBLHAL_ERRORS),
                           "fluidnc": MappingProxyType(FLUIDNC_ERRORS)})
ALARMS = MappingProxyType({"grbl11": MappingProxyType(GRBL11_ALARMS),
                           "grblhal": MappingProxyType(GRBLHAL_ALARMS),
                           "fluidnc": MappingProxyType(FLUIDNC_ALARMS)})

# Alarms after which the controller waits for a reset and acts on nothing else.
CRITICAL = MappingProxyType({
    "grbl11": frozenset({1, 2}),  # protocol.c: hard and soft limit block all but reset
    "grblhal": frozenset({1, 2, 10, 17, 20}),  # alarms.h alarm_is_critical()
    "fluidnc": frozenset({1, 2, 13, 16}),  # Protocol.cpp: state Critical
})


def error_text(family: str, code: int) -> str:
    return ERRORS[family].get(code, f"unknown error {code} on {family}")


def alarm_text(family: str, code: int) -> str:
    return ALARMS[family].get(code, f"unknown alarm {code} on {family}")


def loses_position(family: str, code: int) -> bool:
    """Alarms after which machine coordinates no longer name the same place."""
    return code in (1, 3, 6) or (family == "fluidnc" and code == 13)
