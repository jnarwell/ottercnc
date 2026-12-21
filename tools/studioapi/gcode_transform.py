"""Imported CAM output -> what this runner may send, as an explicit, previewed transform.

The router's spindle is set by hand (the Shapeoko's dial), and work zero lives in the server, so
spindle, tool and controller-state words never reach the controller. Instead of refusing an
ordinary Fusion / Carbide Create / VCarve post, each such line is rewritten and listed:

  M3 / M4 / S  -> M0 pause "set the spindle to <rpm> rpm by hand"  (S alone: only when it changes
                  the speed of a running spindle; otherwise it is remembered and removed)
  M5           -> M0 pause "turn the spindle off by hand"
  T / M6       -> M0 pause "change to tool N" (a T without M6 is a pre-select: removed)
  G20          -> G21, every length and feed in the inch part of the program times 25.4, exactly
                  (decimal arithmetic on the written digits)
  G28 / G30    -> refused unless the machine is homed; homed: a retract to safe Z (the top of the
                  homed box) and a G53 move to the home position for the axes the line named
                  (the controller's stored G28/G30 positions are never read or used)
  G54          -> removed (the server's work zero is the only coordinate system)
  M7 / M8 / M9 -> removed (no coolant control)

Refused outright, never rewritten: Grbl $ settings, G10, G92, G28.1 / G30.1 (they write controller
state). Everything else is left exactly as written for the runner's own parser (cam.gcode) to
accept or refuse.

transform(text, homed_box) -> Transformed(text, changes, refused, source_sha256)
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from jobrun import strip_comments

INCH = Decimal("25.4")
LENGTH_WORDS = "XYZIJKRF"  # F in G20 is inch/min
WORD = re.compile(r"([A-Z])\s*([-+]?(?:\d+\.?\d*|\.\d+))")


@dataclass(frozen=True)
class Transformed:
    text: str
    changes: tuple  # ({line, before, after: [lines], why, kind}, ...)
    refused: tuple  # ({line, text, why}, ...)
    source_sha256: str


def runnable(text: str) -> str:
    """The text as the runner parses it (comments out, one line per line)."""
    return strip_comments(text)


def _comment(s: str) -> str:
    return str(s).replace("(", "[").replace(")", "]").replace(";", ",")


def _pause(note: str) -> str:
    return f"M0 ({_comment(note)}, then Continue)"


def _num(v: str) -> str:
    d = Decimal(v)
    s = format(d.normalize(), "f")
    return "0" if s in ("-0", "") else s


def _inch(v: str) -> str:
    return _num(str(Decimal(v) * INCH))


@dataclass
class _State:
    inch: bool = False
    rpm: str | None = None
    spindle_on: bool = False
    tool: str | None = None


def _words(code: str) -> list[tuple[str, str]] | None:
    words = WORD.findall(code)
    if "".join(a + b for a, b in words).replace("+", "") != re.sub(r"\s+", "", code).replace("+", ""):
        return None
    return words


def _gnum(v: str) -> Decimal | None:
    try:
        return Decimal(v)
    except InvalidOperation:
        return None


def _line(n: int, raw: str, code: str, st: _State, box) -> tuple[list[str] | None, dict | None, dict | None]:
    """(replacement lines or None = keep raw, change or None, refusal or None)."""
    if code.startswith("$"):
        return None, None, {"line": n, "text": raw, "why": "Grbl $ commands (settings) are never sent from a job"}
    words = _words(code)
    if words is None:
        return None, None, None  # the runner's parser names what it cannot read
    g = [_gnum(v) for a, v in words if a == "G"]
    for v in g:
        if v in (Decimal(10), Decimal(92), Decimal("92.1"), Decimal("28.1"), Decimal("30.1")):
            return None, None, {"line": n, "text": raw,
                                "why": f"G{_num(str(v))} writes coordinates into the controller: work zero is held "
                                       f"by the server (set it in Control)"}
    homing = next((v for v in g if v in (Decimal(28), Decimal(30))), None)
    if homing is not None and box is None:
        return None, None, {"line": n, "text": raw,
                            "why": f"G{int(homing)} goes to the machine's home position: home the machine first, "
                                   f"then import again"}
    pauses, kinds, why = [], [], []
    keep: list[tuple[str, str]] = []
    m_codes = [int(Decimal(v)) for a, v in words if a == "M"]
    s_word = next((v for a, v in words if a == "S"), None)
    t_word = next((v for a, v in words if a == "T"), None)
    if any(v == Decimal(20) for v in g):
        st.inch = True
    if any(v == Decimal(21) for v in g):
        st.inch = False
    if t_word is not None:
        st.tool = _num(t_word)
        kinds.append("tool")
        if 6 not in m_codes:
            why.append(f"T{st.tool} pre-selects tool {st.tool}: the change itself happens at M6")
    if 6 in m_codes:
        kinds.append("tool")
        pauses.append(_pause(f"change to tool {st.tool or '?'} by hand and set Z zero for it"))
        why.append(f"M6: change to tool {st.tool or '?'} by hand (the controller has no tool changer)")
    if s_word is not None:
        new = _num(s_word)
        kinds.append("spindle")
        if st.spindle_on and new != st.rpm and not ({3, 4} & set(m_codes)):
            pauses.append(_pause(f"set the spindle to {new} rpm by hand"))
            why.append(f"S{new}: the spindle speed is set by hand on this machine")
        elif not ({3, 4} & set(m_codes)):
            why.append(f"S{new}: remembered for the next spindle start (set by hand)")
        st.rpm = new
    for mc in (3, 4):
        if mc in m_codes:
            kinds.append("spindle")
            txt = (f"set the spindle to {st.rpm} rpm by hand" if st.rpm else
                   "turn the spindle on by hand (the program gives no speed)")
            if mc == 4:
                txt += " [M4 asks for reverse rotation: check the cutter suits it]"
            pauses.append(_pause(txt))
            why.append(f"M{mc}: the spindle is switched and set by hand on this machine")
            st.spindle_on = True
    if 5 in m_codes:
        kinds.append("spindle")
        pauses.append(_pause("turn the spindle off by hand"))
        why.append("M5: the spindle is switched off by hand on this machine")
        st.spindle_on = False
    if {7, 8, 9} & set(m_codes):
        kinds.append("coolant")
        why.append("coolant words removed: this machine has no coolant control")
    for a, v in words:
        if a in "ST":
            continue
        if a == "M" and int(Decimal(v)) in (3, 4, 5, 6, 7, 8, 9):
            continue
        if a == "G" and _gnum(v) == Decimal(54):
            kinds.append("wcs")
            why.append("G54 removed: the server's work zero is the only coordinate system")
            continue
        if a == "G" and _gnum(v) == Decimal(20):
            kinds.append("units")
            keep.append(("G", "21"))
            continue
        keep.append((a, v))
    if st.inch and any(a in LENGTH_WORDS for a, _ in keep):
        kinds.append("units")
        keep = [(a, _inch(v) if a in LENGTH_WORDS else v) for a, v in keep]
    if "units" in kinds:
        why.append("inch program: converted to mm (x 25.4, exact)")
    if homing is not None:
        return _home(n, raw, keep, homing, box, pauses, why)
    if not kinds:
        return None, None, None
    rest = [(a, v) for a, v in keep if a != "N"]
    after = pauses + ([" ".join(a + v for a, v in rest)] if rest else [])
    kind = sorted(set(kinds), key=["units", "spindle", "tool", "wcs", "coolant"].index)[0]
    return after, {"line": n, "before": raw, "after": after, "why": "; ".join(why), "kind": kind}, None


def _home(n, raw, keep, homing, box, pauses, why):
    axes = [a for a, _ in keep if a in "XYZ"] or ["X", "Y", "Z"]
    modal = [(a, v) for a, v in keep if a == "G" and _gnum(v) not in (Decimal(28), Decimal(30))]
    top = {a: box[a][1] for a in "XYZ"}
    after = list(pauses) + [f"G53 G0 Z{_num(f'{top['Z']:.3f}')}"]
    xy = [a for a in "XY" if a in axes]
    if xy:
        after.append("G53 G0 " + " ".join(f"{a}{_num(f'{top[a]:.3f}')}" for a in xy))
    if modal:
        after.append(" ".join(a + v for a, v in modal))
    why = why + [f"G{int(homing)}: retract to safe Z (machine Z {top['Z']:.3f}), then a G53 move to the home "
                 f"position for {'/'.join(xy) or 'Z only'}; the controller's stored position is not used"]
    return after, {"line": n, "before": raw, "after": after, "why": "; ".join(why), "kind": "home"}, None


def transform(text: str, homed_box: dict | None) -> Transformed:
    """homed_box: the service's box {axis: (lo, hi)} in machine coordinates, or None (not homed)."""
    raw_lines = text.splitlines()
    code_lines = strip_comments(text).splitlines()
    st = _State()
    out, changes, refused = [], [], []
    for n, (raw, code) in enumerate(zip(raw_lines, code_lines), 1):
        c = code.strip().upper()
        if not c or c == "%":
            out.append(raw)
            continue
        after, change, ref = _line(n, raw, c, st, homed_box)
        if ref:
            refused.append(ref)
            out.append(raw)
        elif change:
            changes.append(change)
            out.extend(after)
        else:
            out.append(raw)
    sha = hashlib.sha256(text.encode()).hexdigest()
    return Transformed("\n".join(out) + "\n", tuple(changes), tuple(refused), sha)
