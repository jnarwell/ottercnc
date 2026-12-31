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
  G55..G59.3   -> removed when the file uses one of them and no other; two or more are refused
  G43 / G44 / G49 and H, D -> removed (each cutter's Z zero is set by hand at its change)
  G4           -> removed (a dwell after M3 is covered by the pause; the runner does not wait mid-cut)
  G91.1, G40.1, G50, G61, G64 P, G97 -> removed (arc centres are read that way already; the rest have no meaning here)
  G18 / G19 arcs -> the same arc as short straight moves
  K0 on a flat arc (FreeCAD), A0 / B0 / C0 with no rotary axis -> removed
  arcs with R  -> the same arc with I and J
  G73 / G81 / G82 / G83 -> the plunges and retracts they stand for (G98 and G99 both followed)
  X or Y before any Z -> a retract to the top of travel first (homed), so the move is made high
  M7 / M8 / M9 -> removed (no coolant control)

Refused outright, never rewritten: Grbl $ settings, G10, G92, G28.1 / G30.1 (they write controller
state), a file for a laser or a 3D printer. Everything else is left exactly as written for the runner's own parser (cam.gcode) to
accept or refuse.

transform(text, homed_box) -> Transformed(text, changes, refused, source_sha256)
"""
from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from jobrun import strip_comments

INCH = Decimal("25.4")
LENGTH_WORDS = "XYZIJKRQF"  # F in G20 is inch/min
KINDS = ["units", "spindle", "tool", "height", "cycle", "arc", "wcs", "dwell", "coolant", "name"]
WCS = {Decimal(v) for v in ("54", "55", "56", "57", "58", "59", "59.1", "59.2", "59.3")}
CYCLES = {Decimal(v) for v in (73, 81, 82, 83)}
NO_MEANING = {Decimal(v) for v in ("40.1", "50", "61", "61.1", "64", "97")}   # path blending, scaling off, rpm mode
ARC_CHORD = 0.005   # mm, as cam.gcode
CYCLE_WORDS = CYCLES | {Decimal(v) for v in (80, 98, 99)}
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
    wcs: str | None = None        # the one work offset this file uses
    absolute: bool = True
    plane: int = 17
    motion: int = 0               # 0 1 2 3, or a drilling cycle 73 81 82 83
    pos: list = field(default_factory=lambda: [None, None, None])   # work mm; None: not known yet
    cyc: dict = field(default_factory=dict)                         # Z, R, Q of the cycle in force, mm
    z0: float | None = None       # the height the cycle was called from (G98 returns there)
    back_to_r: bool = False       # G99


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
    if re.match(r"O\s*[A-Z]", code) and not re.match(r"O\s*<", code):   # Mastercam and SolidCAM: the part's name as the O word
        return [], {"line": n, "before": raw, "after": [], "why": "program name removed", "kind": "name"}, None
    if re.match(r"O\s*(<|\d+\s*(SUB|CALL|IF|WHILE|DO|REPEAT|ENDSUB))", code) or re.search(r"#\s*[\d<\[]", code):
        return None, None, {"line": n, "text": raw, "why": "this file calculates as it runs (variables or subprograms): post it as plain moves"}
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
    if homing is not None:
        named = {a for a, _ in words if a in "XYZ"} or set("XYZ")
        st.pos = [None if a in named else p for a, p in zip("XY", st.pos)] + [math.inf]   # it retracts first: high from here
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
    if words and all(a in "ON" for a, _ in words) and any(a == "O" for a, _ in words):
        return [], {"line": n, "before": raw, "after": [], "why": "program number removed", "kind": "name"}, None
    dwell = Decimal(4) in g
    for a, v in words:
        if a in "ST":
            continue
        if a == "G" and _gnum(v) in WCS:
            name = f"G{_num(v)}"
            if st.wcs not in (None, name):
                return None, None, {"line": n, "text": raw, "why": f"{name} after {st.wcs}: this file cuts from two work "
                                    "zeros and OtterCNC holds one. Post each setup as its own file"}
            st.wcs = name
            kinds.append("wcs")
            why.append(f"{name} removed: the server's work zero is the only coordinate system")
            continue
        if a in "HD" or (a == "G" and _gnum(v) in (Decimal(43), Decimal(44), Decimal(49))):
            if a != "G" or _gnum(v) != Decimal(49):   # G49 alone changes nothing: the runner reads it
                kinds.append("tool")
                why.append("tool length and radius offsets removed: Z zero is set by hand for each cutter")
                continue
        if a == "G" and _gnum(v) == Decimal("91.1"):
            kinds.append("arc")
            why.append("G91.1 removed: arc centres are read from the arc's start already")
            continue
        if a == "G" and _gnum(v) in NO_MEANING:
            kinds.append("name")
            why.append(f"G{_num(v)} removed: it changes nothing here")
            continue
        if a == "P" and any(x in NO_MEANING for x in g):
            continue
        if a == "K" and Decimal(v) == 0 and st.plane == 17 and not {Decimal(18), Decimal(19)} & set(g):
            kinds.append("arc")
            why.append("K0 removed: the arc is flat")
            continue
        if a in "ABC" and Decimal(v) == 0:
            kinds.append("name")
            why.append(f"{a}0 removed: this machine has no rotary axis")
            continue
        if a in "ABC":
            return None, None, {"line": n, "text": raw, "why": f"{a}{_num(v)} turns a rotary axis: this machine has three axes"}
        if a == "G" and _gnum(v) in (Decimal(17), Decimal(18), Decimal(19)):
            st.plane = int(Decimal(v))
            if st.plane != 17:
                kinds.append("arc")
                continue
        if a == "G" and _gnum(v) == Decimal(4):
            kinds.append("dwell")
            why.append("dwell removed: " + ("the spindle pause covers it" if st.spindle_on else "the program does not wait here"))
            continue
        if dwell and a in "PXU":
            continue
        if a == "M" and int(Decimal(v)) in (3, 4, 5, 6, 7, 8, 9):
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
    moved, bad = _motion(keep, st, box, kinds, why)
    if bad:
        return None, None, {"line": n, "text": raw, "why": bad}
    if not kinds:
        return None, None, None
    rest = [(a, v) for a, v in keep if a != "N"]
    after = pauses + (moved if moved is not None else [" ".join(a + v for a, v in rest)] if rest else [])
    kind = sorted(set(kinds), key=KINDS.index)[0]
    return after, {"line": n, "before": raw, "after": after, "why": "; ".join(why), "kind": kind}, None


def _mm(v: float) -> str:
    return _num(f"{v:.4f}")


def _motion(keep, st: _State, box, kinds, why) -> tuple[list[str] | None, str | None]:
    """Follow the program's position (mm, `keep` is already mm) and spell out what the runner does not read:
    arcs by radius, drilling cycles, a sideways move before any height is known. (lines or None, refusal or None)"""
    vals = {a: float(v) for a, v in keep if a in "XYZIJKRQPLF"}
    gs = [_gnum(v) for a, v in keep if a == "G"]
    other = [(a, v) for a, v in keep if a not in "XYZIJKRQPLN" and not (a == "G" and _gnum(v) in CYCLE_WORDS)]
    for v in gs:
        if v in (Decimal(0), Decimal(1), Decimal(2), Decimal(3)):
            st.motion = int(v)
        elif v in CYCLES:
            if st.motion not in (73, 81, 82, 83):
                st.z0, st.cyc = None if st.pos[2] == math.inf else st.pos[2], {}
            st.motion = int(v)
        elif v == Decimal(80):
            st.motion = 0
        elif v == Decimal(90):
            st.absolute = True
        elif v == Decimal(91):
            st.absolute = False
        elif v == Decimal(98):
            st.back_to_r = False
        elif v == Decimal(99):
            st.back_to_r = True
    cycle_words = [v for v in gs if v in CYCLE_WORDS]
    axes = [a for a in "XYZ" if a in vals]
    if Decimal(53) in gs:
        for i, a in enumerate("XYZ"):
            if a in vals:
                st.pos[i] = None
        return None, None
    if st.motion in (73, 81, 82, 83):
        for a in "ZRQ":
            if a in vals:
                st.cyc[a] = vals[a]
        if not axes:
            if cycle_words:
                kinds.append("cycle")
            return ([" ".join(a + v for a, v in other)] if other else []) if cycle_words else None, None
        if not st.absolute:
            return None, "a drilling cycle in G91 (relative) is not read here: post it in absolute (G90)"
        if int(vals.get("L", vals.get("K", 1))) > 1:
            return None, "a drilling cycle that repeats (L or K) is not read here: post each hole on its own line"
        if "Z" not in st.cyc or "R" not in st.cyc:
            return None, f"G{st.motion} with no {'Z' if 'Z' not in st.cyc else 'R'}: the hole's {'depth' if 'Z' not in st.cyc else 'start height'} is missing"
        z, r = st.cyc["Z"], st.cyc["R"]
        if st.z0 is None or z > r:
            return None, (f"G{st.motion} before any Z height is set" if st.z0 is None else
                          f"G{st.motion}: the hole's bottom (Z{_mm(z)}) is above its start (R{_mm(r)})")
        kinds.append("cycle")
        why.append(f"G{st.motion}: the drilling moves written out")
        high = max(st.z0, r)
        out = [" ".join(a + v for a, v in other)] if other else []
        if st.pos[2] is None or st.pos[2] < r:
            out.append(f"G0 Z{_mm(high)}")
        xy = [f"{a}{_mm(vals[a])}" for a in "XY" if a in vals]
        out += (["G0 " + " ".join(xy)] if xy else []) + [f"G0 Z{_mm(r)}"]
        q = abs(st.cyc.get("Q", 0)) if st.motion in (73, 83) else 0
        d = r
        while q > 1e-6 and d - q > z + 1e-6 and len(out) < 2000:
            d -= q
            out.append(f"G1 Z{_mm(d)}")
            out += [f"G0 Z{_mm(r)}", f"G0 Z{_mm(min(r, d + .5))}"] if st.motion == 83 else [f"G0 Z{_mm(min(r, d + .5))}"]
        end = r if st.back_to_r else high
        out += [f"G1 Z{_mm(z)}", f"G0 Z{_mm(end)}"]
        for i, a in enumerate("XY"):
            if a in vals:
                st.pos[i] = vals[a]
        st.pos[2] = end
        return out, None
    if cycle_words:   # G80, G98, G99 with nothing to drill
        kinds.append("cycle")
        why.append("drilling-cycle words removed")
    was = list(st.pos)
    for i, a in enumerate("XYZ"):
        if a in vals:
            st.pos[i] = vals[a] if st.absolute else None if was[i] is None else was[i] + vals[a]
    plain = [(a, v) for a, v in keep if a != "N" and not (a == "G" and _gnum(v) in CYCLE_WORDS)]
    if st.motion in (2, 3) and axes and "R" in vals:
        i0, i1 = [0. if v is None else v for v in was[:2]], [0. if v is None else v for v in st.pos[:2]]
        if None in was[:2]:
            return None, "an arc before the program has set X and Y"
        dx, dy, r = i1[0] - i0[0], i1[1] - i0[1], vals["R"]
        d = math.hypot(dx, dy)
        if d < 1e-6:
            return None, "an arc by radius that ends where it starts (a full circle needs I and J)"
        if d / 2 > abs(r) + .01:
            return None, f"an arc of radius {abs(r):g} mm cannot reach a point {d:.3f} mm away"
        h = math.sqrt(max(0., r * r - d * d / 4)) * (1 if (st.motion == 3) == (r > 0) else -1)
        kinds.append("arc")
        why.append("the arc's radius written as its centre (I, J)")
        plain = [(a, v) for a, v in plain if a not in "RIJ"] + [("I", _num(f"{dx / 2 - h * dy / d:.5f}")), ("J", _num(f"{dy / 2 + h * dx / d:.5f}"))]
    if st.motion in (2, 3) and axes and st.plane != 17:
        pts, bad = _upright(was, st.pos, vals, st.plane, st.motion == 2)
        if bad:
            return None, bad
        kinds.append("arc")
        why.append(f"an arc in the G{st.plane} plane written as short straight moves")
        head = " ".join(a + v for a, v in plain if a not in "XYZIJKR" and not (a == "G" and _gnum(v) in (Decimal(2), Decimal(3))))
        return ([head] if head else []) + ["G1 " + " ".join(f"{a}{_mm(c)}" for a, c in zip("XYZ", p)) for p in pts] , None
    line = [" ".join(a + v for a, v in plain)] if plain else []
    if axes and st.pos[2] is None and st.motion in (0, 1):
        if box is None:
            return None, "the program moves sideways before it sets a height: home the machine first, then import again"
        kinds.append("height")
        why.append("the program moves sideways before it sets a height: a retract to the top of travel goes first")
        st.pos[2] = math.inf   # high, in machine terms; the next Z in the file sets it
        line = [f"G53 G0 Z{_num(f'{box["Z"][1]:.3f}')}"] + ([line[0]] if line else [])
    return line if cycle_words or line != [" ".join(a + v for a, v in keep if a != "N")] else None, None


def _upright(p, q, vals, plane, cw):
    """An arc in the XZ (G18) or YZ (G19) plane, p to q in mm, as points. RS-274: G18's clockwise is seen from +Y."""
    if any(v is None or math.isinf(v) for v in (*p, *q)):
        return None, "an arc before the program has set X, Y and Z"
    a, b, t = (2, 0, 1) if plane == 18 else (1, 2, 0)      # first axis, second axis, the straight one
    if "R" in vals:
        r = vals["R"]; da, db = q[a] - p[a], q[b] - p[b]; d = math.hypot(da, db)
        if d < 1e-6 or d / 2 > abs(r) + .01:
            return None, f"an arc of radius {abs(r):g} mm cannot reach its end"
        h = math.sqrt(max(0., r * r - d * d / 4)) * (1 if cw != (r > 0) else -1)
        ca, cb = p[a] + da / 2 - h * db / d, p[b] + db / 2 + h * da / d
    else:
        ca, cb = p[a] + vals.get("XYZ"[a].translate({88: "I", 89: "J", 90: "K"}), 0.), p[b] + vals.get("XYZ"[b].translate({88: "I", 89: "J", 90: "K"}), 0.)
    r = math.hypot(p[a] - ca, p[b] - cb)
    if r < 1e-6 or abs(math.hypot(q[a] - ca, q[b] - cb) - r) > .01:
        return None, "arc end is not on the circle"
    a0 = math.atan2(p[b] - cb, p[a] - ca); w = math.atan2(q[b] - cb, q[a] - ca) - a0
    if cw and w >= -1e-9:
        w -= 2 * math.pi
    if not cw and w <= 1e-9:
        w += 2 * math.pi
    k = max(1, math.ceil(abs(w) / (2 * math.acos(max(-1., 1 - ARC_CHORD / r)) if r > ARC_CHORD else math.pi / 4)))
    out = []
    for i in range(1, k + 1):
        c = [0., 0., 0.]
        c[a], c[b], c[t] = ca + r * math.cos(a0 + w * i / k), cb + r * math.sin(a0 + w * i / k), p[t] + (q[t] - p[t]) * i / k
        out.append(tuple(q) if i == k else tuple(c))
    return out, None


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


def _not_a_router_file(code: list[str]) -> dict | None:
    """A 3D printer's or a laser's file: said once, not as thousands of words the runner cannot read."""
    e = s = moves = 0
    first_e = first_s = 0
    for n, raw in enumerate(code, 1):
        c = raw.upper()
        if not re.match(r"\s*(N\d+\s*)?(G0*[123]\b|[XYIJ])", c):
            continue
        moves += 1
        if re.search(r"E-?\d*\.?\d", c):
            e += 1; first_e = first_e or n
        if re.search(r"S\d", c):
            s += 1; first_s = first_s or n
    if moves > 10 and e > moves / 4:
        return {"line": first_e, "text": code[first_e - 1].strip(), "why": "this is a 3D printer's file (it feeds filament with E): a router cannot cut it"}
    # M4 or a power word and never a height: a laser, whatever the power words look like
    body = "\n".join(code).upper()
    if moves > 10 and not re.search(r"Z\s*[-+]?[\d.]", body):
        return {"line": 1, "text": code[0].strip() if code else "", "why": "this file never sets a height (no Z in it): it is for a laser, a plotter or a drag knife, and a router would not reach the stock"}
    if moves > 10 and s > moves / 4:
        return {"line": first_s, "text": code[first_s - 1].strip(), "why": "this is a laser's file (it sets the power on every move): a router cannot cut it"}
    return None


def transform(text: str, homed_box: dict | None) -> Transformed:
    """homed_box: the service's box {axis: (lo, hi)} in machine coordinates, or None (not homed)."""
    raw_lines = text.splitlines()
    code_lines = strip_comments(text).splitlines()
    if wrong := _not_a_router_file(code_lines):
        return Transformed(text, (), (wrong,), hashlib.sha256(text.encode()).hexdigest())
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
