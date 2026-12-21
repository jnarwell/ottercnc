"""MDI: one G-code line typed by the operator becomes a server plan, or is refused with the reason.

Nothing typed here is ever sent to the controller as typed. A motion line (G0 / G1 with X, Y
and/or Z, optional F) is turned into a one-step move sequence (moveplan.plan_sequence) and goes
the way every planned move goes: Builder checks (homed box, keep-out zones, speed limits),
published with a plan id, previewed in the page (the Simulated gate), run by id through
JobRunner.start_generated (pre-check, JobPolicy, sliding watchdog). A dwell (G4 P) becomes a wait
step. Modal words G90 / G91, G53, G54, G21 and F are understood; everything else (spindle,
coolant, offsets G10 / G92, homing, probing, settings, arcs, inches, tool changes, Grbl $
commands) is refused with what to use instead.

parse(line, modal) -> (body for plan_sequence | None, new modal, note). Pure: no machine, no I/O.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace

MAX_LINE = 120
WORD = re.compile(r"([A-Z])\s*([-+]?(?:\d+\.?\d*|\.\d+))")
COMMENT = re.compile(r"\([^)]*\)|;.*$")

# what to use instead, for the things an MDI line may not do here
REFUSE_G = {
    2: "arcs (G2/G3) are not planned here: use straight G1 moves", 3: "arcs (G2/G3) are not planned here: use straight G1 moves",
    10: "G10 would write work offsets into the controller: work zero is held by the server (Work zero section)",
    92: "G92 would shift coordinates in the controller: use Work zero ▸ Zero XY / Zero Z here",
    28: "G28/G30 go to positions stored in the controller: use Go to or a saved position",
    30: "G28/G30 go to positions stored in the controller: use Go to or a saved position",
    38: "probing (G38.x) runs only through the probe routine with its own limits",
    20: "inches (G20) are not accepted: this machine and every plan are in mm (G21)",
    43: "tool length offsets are not used here", 49: "tool length offsets are not used here",
    55: "only one work coordinate system (G54, the server's work zero)",
    56: "only one work coordinate system (G54, the server's work zero)",
    57: "only one work coordinate system (G54, the server's work zero)",
    58: "only one work coordinate system (G54, the server's work zero)",
    59: "only one work coordinate system (G54, the server's work zero)",
}
REFUSE_M = {3: "the spindle is the router's own switch: turn it on by hand",
            4: "the spindle is the router's own switch: turn it on by hand",
            5: "the spindle is the router's own switch: turn it off by hand",
            6: "tool changes: Stop, change the tool, then probe or zero Z again",
            7: "no coolant on this machine", 8: "no coolant on this machine", 9: "no coolant on this machine",
            0: "program pauses belong in a job", 1: "program pauses belong in a job",
            2: "program ends belong in a job", 30: "program ends belong in a job"}
REFUSE_DOLLAR = ("Grbl $ commands are not sent from here: Home, Unlock and the speed limit have their own "
                 "buttons; settings are never written")


class MdiRefused(ValueError):
    pass


@dataclass(frozen=True)
class Modal:
    motion: int = 0  # 0 = G0, 1 = G1
    relative: bool = False  # G91
    feed: float | None = None  # F, mm/min (G1)

    def as_dict(self) -> dict:
        return {"motion": f"G{self.motion}", "distance": "G91" if self.relative else "G90", "feed": self.feed}

    @staticmethod
    def from_dict(d) -> "Modal":
        if d is None:
            return Modal()
        if not isinstance(d, dict):
            raise MdiRefused("modal: an object {motion, distance, feed}")
        motion = {"G0": 0, "G1": 1}.get(d.get("motion", "G0"))
        dist = d.get("distance", "G90")
        feed = d.get("feed")
        if motion is None or dist not in ("G90", "G91"):
            raise MdiRefused("modal: motion G0/G1, distance G90/G91")
        if feed is not None and not (isinstance(feed, (int, float)) and math.isfinite(feed) and feed > 0):
            raise MdiRefused("modal: feed a positive number")
        return Modal(motion, dist == "G91", None if feed is None else float(feed))


def _words(line: str) -> list[tuple[str, float]]:
    text = COMMENT.sub("", line).strip().upper()
    if not text:
        raise MdiRefused("empty line")
    if text.startswith("$"):
        raise MdiRefused(REFUSE_DOLLAR)
    if text in ("?", "!", "~"):
        raise MdiRefused("real-time keys: use Hold / Resume (Space) and STOP (Esc)")
    rest = WORD.sub("", text).replace(" ", "")
    if rest:
        raise MdiRefused(f"not understood: {rest[:20]!r} (one line of G-code words, e.g. G1 X10 Y5 F600)")
    return [(m.group(1), float(m.group(2))) for m in WORD.finditer(text)]


def parse(line, modal: Modal = Modal()) -> tuple[dict | None, Modal, str]:
    """One MDI line -> (plan_sequence body or None, the modal state after it, a note)."""
    if not isinstance(line, str) or not line.strip():
        raise MdiRefused("line: one line of G-code")
    if len(line) > MAX_LINE:
        raise MdiRefused(f"line longer than {MAX_LINE} characters")
    words = _words(line)
    m = modal
    machine = False
    axes: dict[str, float] = {}
    dwell = None
    motion_given = False
    for letter, val in words:
        if letter == "G":
            g = int(val) if val == int(val) else val
            if g in REFUSE_G or (isinstance(g, float) and int(g) == 38):
                raise MdiRefused(REFUSE_G.get(g, REFUSE_G[38]))
            if g in (0, 1):
                m, motion_given = replace(m, motion=int(g)), True
            elif g == 90:
                m = replace(m, relative=False)
            elif g == 91:
                m = replace(m, relative=True)
            elif g == 53:
                machine = True
            elif g in (21, 54, 17, 94):
                pass  # already so
            elif g == 4:
                dwell = 0.0
            else:
                raise MdiRefused(f"G{val:g} is not accepted here")
        elif letter == "M":
            raise MdiRefused(REFUSE_M.get(int(val), f"M{val:g} is not accepted here"))
        elif letter in "XYZ":
            if letter.lower() in axes:
                raise MdiRefused(f"{letter} given twice")
            axes[letter.lower()] = val
        elif letter == "F":
            if not val > 0:
                raise MdiRefused("F must be positive (mm/min)")
            m = replace(m, feed=val)
        elif letter == "P" and dwell is not None:
            dwell = val
        elif letter in ("T", "S"):
            raise MdiRefused("tool and spindle speed are set by hand on this machine (T, S)")
        else:
            raise MdiRefused(f"word {letter}{val:g} is not accepted here")
    if dwell is not None:
        if axes:
            raise MdiRefused("G4 takes only P (seconds)")
        if not 0 < dwell <= 60:
            raise MdiRefused("G4 P: 0..60 s")
        return {"steps": [{"kind": "wait", "s": dwell}], "frame": "machine", "name": f"MDI: {line.strip()[:40]}"}, m, ""
    if not axes:
        return None, m, "modal state updated, no motion" if words else ""
    if machine and m.relative:
        raise MdiRefused("G53 is absolute machine coordinates: not with G91")
    if m.motion == 1 and m.feed is None:
        raise MdiRefused("G1 needs a feed: add F (mm/min)")
    step: dict = {"kind": "by", **{f"d{a}": v for a, v in axes.items()}} if m.relative else {"kind": "to", **axes}
    if m.motion == 1:
        step["feed"] = m.feed
    body = {"steps": [step], "frame": "machine" if (machine or m.relative) else "work",
            "name": f"MDI: {line.strip()[:40]}"}
    note = "G0 runs at the planned travel feed in a straight line" if m.motion == 0 else ""
    if motion_given is False and not modal.motion and m.motion == 0:
        note = "modal G0 (travel feed), straight line"
    return body, m, note
