"""Grbl parser state ($G -> "[GC:...]"), offsets ($# -> "[G54:...]") and settings ($$), and
what in them can hurt OUR sender.

Our job lines are "G53 G21 G1 X Y Z F" and our steps "G91 G21 G1 ..." / "$J=G91 G21 ...". In
Grbl 1.1 (gcode.c, NON_MODAL_ABSOLUTE_OVERRIDE) a G53 block ignores G91, the active work offset
(G54-G59), G92 and the tool-length offset, and every line carries G21 and F. So the classic
leftovers other senders tripped on do not move our tool:
  CNCjs #469 (jog cancels G91), #140, #204 (inch mode), bCNC #1208 (restart in G54), #1658,
  gSender #118 (test run resets to G54), bCNC #1637 (G91 left by the console).
What remains, because we attach to a running controller WITHOUT a reset (grbl.SerialTransport
keeps DTR high so the board does not reboot and twitch):
  - G93 inverse-time feed left by another program: F then means 1/min, not mm/min. Grbl scales
    the rate by the move length (planner.c: programmed_rate *= millimeters), so a long lead-in
    at "F2000" runs at the machine's max rate. Our feed caps check the number, not its meaning.
  - $13=1 (report inches): MPos arrives in inches; every position check compares mm to inches
    (CNCjs #206, gSender 03cb60821 "optimistic unit updates for G20/G21").
  - $10 without MPos: status has WPos only and our parser never sees a position (fails closed:
    the watchdog trips "no status"; flagged so the message says why).
  - feed override not 100 % (the runner resets it to 100 at job start; jogs do not).
  - check mode ($C, state "Check"): lines are acknowledged and nothing moves (gSender #504).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

GC = re.compile(r"^\[GC:([^\]]*)\]$")
OFFSET = re.compile(r"^\[(G5[4-9]|G28|G30|G92|TLO|PRB):([^\]]*)\]$")
SETTING = re.compile(r"^\$(\d+)=(-?[\d.]+)")


@dataclass(frozen=True)
class Modal:
    motion: str = "G0"
    wcs: str = "G54"
    plane: str = "G17"
    units: str = "G21"
    distance: str = "G90"
    feed_mode: str = "G94"
    spindle: str = "M5"
    coolant: str = "M9"
    tool: int = 0
    feed: float = 0.0
    speed: float = 0.0
    words: tuple[str, ...] = field(default_factory=tuple)


def parse_gc(line: str) -> Modal:
    """'[GC:G0 G54 G17 G21 G90 G94 M5 M9 T0 F0 S0]' -> Modal."""
    m = GC.match(line.strip())
    if not m:
        raise ValueError(f"not a $G report: {line!r}")
    words = tuple(m.group(1).split())
    kw: dict = {"words": words}
    groups = {"motion": {"G0", "G1", "G2", "G3", "G38.2", "G38.3", "G38.4", "G38.5", "G80"},
              "wcs": {f"G{n}" for n in range(54, 60)}, "plane": {"G17", "G18", "G19"},
              "units": {"G20", "G21"}, "distance": {"G90", "G91"}, "feed_mode": {"G93", "G94"},
              "spindle": {"M3", "M4", "M5"}}
    coolant = [w for w in words if w in ("M7", "M8", "M9")]
    for w in words:
        for k, vals in groups.items():
            if w in vals:
                kw[k] = w
        if w[0] == "T":
            kw["tool"] = int(float(w[1:]))
        elif w[0] == "F":
            kw["feed"] = float(w[1:])
        elif w[0] == "S":
            kw["speed"] = float(w[1:])
    if coolant:
        kw["coolant"] = " ".join(coolant)
    return Modal(**kw)


def parse_offsets(lines: list[str]) -> dict[str, tuple[float, ...]]:
    """'$#' reply lines -> {"G54": (x, y, z), "G92": (...), "TLO": (z,), ...}."""
    out = {}
    for ln in lines:
        m = OFFSET.match(ln.strip())
        if m:
            vals = m.group(2).split(":")[0]
            out[m.group(1)] = tuple(float(v) for v in vals.split(","))
    return out


def parse_settings(lines: list[str]) -> dict[int, float]:
    out = {}
    for ln in lines:
        m = SETTING.match(ln.strip())
        if m:
            out[int(m.group(1))] = float(m.group(2))
    return out


@dataclass(frozen=True)
class Hazard:
    code: str
    severity: str  # "block" (do not move) | "fix" (we can restore it) | "info"
    text: str


def hazards(modal: Modal | None = None, settings: dict[int, float] | None = None,
            feed_ovr: int | None = None, state: str | None = None) -> list[Hazard]:
    """What in the controller's state would make our lines do something other than what they
    say. Empty = safe to move with our line shapes."""
    out: list[Hazard] = []
    if modal is not None:
        if modal.feed_mode == "G93":
            out.append(Hazard("G93", "fix", "inverse-time feed (G93) is active: our F values would mean "
                              "1/min and long moves would run at the machine's max rate; send G94 first"))
        if modal.motion.startswith("G38"):
            out.append(Hazard("probe-motion", "info", f"motion mode {modal.motion} left from a probe"))
        if modal.spindle in ("M3", "M4"):
            out.append(Hazard("spindle", "info", f"spindle output on ({modal.spindle} S{modal.speed:g})"))
    if settings is not None:
        if settings.get(13, 0) != 0:
            out.append(Hazard("$13", "block", "$13=1: Grbl reports positions in INCHES; every position "
                              "check would compare mm to inches. Set $13=0"))
        mask = int(settings.get(10, 1))
        if not mask & 1:
            out.append(Hazard("$10", "block", f"$10={mask}: status reports WPos, not MPos; set $10 to an "
                              "odd value (bit 0) so reports carry machine position"))
    if feed_ovr is not None and feed_ovr != 100:
        out.append(Hazard("feed-ovr", "fix", f"feed override at {feed_ovr} %: reset to 100 % (0x90)"))
    if state is not None and state.split(":")[0] in ("Check", "Door", "Sleep"):
        out.append(Hazard("state", "block", f"controller state {state}: nothing would move as planned"))
    return out
