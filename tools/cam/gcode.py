"""G-code in and out, for the subset our job runner accepts.

Write: G21 G90 and G1 only (rapids as G1 at the rapid feed), work coordinates.
Read: the same subset plus G0, G2/G3 (XY plane, I/J centre, linearised), comments,
M0/M1, and M2/M30 as the end of the program (lines after it are not read). Anything that writes controller state or starts a spindle is refused:
the operator runs the router by hand, and work zero lives in our sender, not in Grbl.
G4 (dwell) is refused too: it used to be accepted and dropped, so a dwell the program asked
for never happened and was missing from the time estimate (gSender #715; LinuxCNC/Grbl G4 P
is seconds). Our CAM writes none; MDI (mdi.py) runs a dwell as a host-side wait.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

from cam.tools import RAPID_Z

ARC_CHORD = 0.005  # mm
# (?!\d): M3 must not match inside M30 (program end); M1x-M9x stay refused, except M30
REFUSED = re.compile(r"\b(M0?[345678](?!\d)|M(?!30(?!\d))[1-9]\d|S\d|T\d|(?:G10|G92|G28|G30|G38|G43|G5[4-9]|G20)(?!\d)"
                     r"|G91\.1|G1[89](?!\d)|G0?4(?![\d.]))")
END = re.compile(r"\bM0*(2|30)(?![\d.])")  # program end: nothing after it is part of the program
WORD = re.compile(r"([A-Z])\s*([-+]?(?:\d+\.?\d*|\.\d+))")  # "Z15." and "X+5" too: Fusion and Mastercam write them


def write(name: str, moves, header: list[str] = (), decimals: int = 3) -> str:
    """moves: [(x, y, z, f), ...] in work coordinates -> G-code text."""
    out = [f"({_comment(name)})"] + [f"({_comment(h)})" for h in header] + ["G21 G90 G17 G94"]
    last = {"X": None, "Y": None, "Z": None, "F": None}
    if moves:  # Z first, alone: never a diagonal from wherever the machine is
        z0 = f"{moves[0][2]:.{decimals}f}"
        out.append(f"G1 Z{z0} F{RAPID_Z:g}")
        last["Z"], last["F"] = z0, f"{RAPID_Z:g}"
    for x, y, z, f in moves:
        w = []
        for k, v in (("X", x), ("Y", y), ("Z", z)):
            s = f"{v:.{decimals}f}"
            if last[k] != s:
                w.append(f"{k}{s}")
                last[k] = s
        if not w:
            continue
        fs = f"{f:g}"
        if last["F"] != fs:
            w.append(f"F{fs}")
            last["F"] = fs
        out.append("G1 " + " ".join(w))
    out.append("M2")
    return "\n".join(out) + "\n"


def _comment(s: str) -> str:
    """Grbl comments cannot nest and end at the first ')': keep the text, swap brackets."""
    return str(s).replace("(", "[").replace(")", "]").replace(";", ",").replace("\n", " ")


@dataclass(frozen=True)
class Seg:
    """One straight move in work coordinates; line = source line number."""
    x: float
    y: float
    z: float
    f: float
    line: int
    rapid: bool = False
    # G53: x/y/z are MACHINE coordinates (work zero not applied). NaN on any axis (machine or
    # work move) = "where the previous move left it": the line did not name that axis and its
    # work position is unknown since a G53 move (jobrun.translate fills it in machine terms).
    machine: bool = False


def work_only(segs) -> list:
    """The segments in work coordinates with every axis known (drawings, lint, height maps)."""
    return [s for s in segs if not getattr(s, "machine", False)
            and not any(math.isnan(v) for v in (s.x, s.y, s.z))]


class GcodeRefused(ValueError):
    pass


def parse(text: str, rapid_feed: float = 2000.0, phantom_origin: bool = False) -> list[Seg]:
    """G-code -> straight segments (arcs linearised). Raises GcodeRefused on anything
    outside the subset, naming the line.

    Moves before the program has set any X or Y (our writer's leading Z-only line) only set Z:
    they are not segments, so nothing goes to work X0 Y0 that the program never asked for.
    phantom_origin=True keeps the old behaviour (a segment at X0 Y0), only for re-reading
    logs of runs made before 2026-12-19 16:50."""
    pos = [0.0, 0.0, None]  # Z unknown until the program sets it
    xy_set = phantom_origin
    absolute, mode, feed = True, 1, None
    segs: list[Seg] = []
    for n, raw in enumerate(text.splitlines(), 1):
        s = re.sub(r"\(.*?\)|;.*$", "", raw).strip().upper()
        if not s or s == "%":
            continue
        if m := REFUSED.search(s):
            raise GcodeRefused(f"line {n}: {m.group(1)} is not allowed ({raw.strip()!r})")
        ends = END.search(s) is not None
        words = WORD.findall(s)
        if "".join(a + b for a, b in words).replace(" ", "").replace("+", "") != re.sub(r"\s+", "", s).replace("+", ""):
            raise GcodeRefused(f"line {n}: cannot read {raw.strip()!r}")
        vals: dict[str, float] = {}
        g53 = False
        for a, b in words:
            v = float(b)
            if a == "G":
                g = round(v, 1)
                if g in (0, 1, 2, 3):
                    mode = int(g)
                elif g == 90:
                    absolute = True
                elif g == 91:
                    absolute = False
                elif g in (17, 21, 94, 40, 49, 80, 61, 64):
                    pass
                elif g == 53:
                    g53 = True  # this line only, machine coordinates
                else:
                    raise GcodeRefused(f"line {n}: G{b} is not allowed")
            elif a == "M":
                if int(v) not in (0, 1, 2, 30, 5, 9):
                    raise GcodeRefused(f"line {n}: M{b} is not allowed")
            elif a in "XYZIJF":
                vals[a] = v
            elif a == "N":
                pass
            else:
                raise GcodeRefused(f"line {n}: word {a} is not allowed")
        if "F" in vals:
            feed = vals["F"]
        if ends and any(k in vals for k in "XYZ"):
            raise GcodeRefused(f"line {n}: a move on the program-end line ({raw.strip()!r})")
        if ends:
            break  # M2 / M30: end of program; what follows (often a % or blank) is not run
        if not any(k in vals for k in "XYZ"):
            if g53:
                raise GcodeRefused(f"line {n}: G53 with no axis to move")
            continue
        if g53:
            if mode not in (0, 1):
                raise GcodeRefused(f"line {n}: G53 moves must be straight (G0/G1)")
            if mode == 1 and feed is None:
                raise GcodeRefused(f"line {n}: feed move with no F")
            nan = float("nan")
            mt = [vals.get(k, nan) for k in "XYZ"]
            segs.append(Seg(*mt, rapid_feed if mode == 0 else feed, n, rapid=mode == 0, machine=True))
            pos = [nan if k in vals else pos[i] for i, k in enumerate("XYZ")]
            if "Z" in vals:
                xy_set = True  # after a G53 the machine is somewhere real: what follows are moves
            continue
        tgt = list(pos)
        for i, k in enumerate("XYZ"):
            if k in vals:
                if not absolute and tgt[i] is not None and math.isnan(tgt[i]):
                    raise GcodeRefused(f"line {n}: relative {k} move after a G53/G28 move: its work "
                                       f"position is unknown there (use G90)")
                tgt[i] = vals[k] if absolute or tgt[i] is None else tgt[i] + vals[k]
        if tgt[2] is None:
            raise GcodeRefused(f"line {n}: XY move before any Z is set")
        if not xy_set and "X" not in vals and "Y" not in vals:
            pos = tgt  # Z only, before any XY: remember the height, no move to X0 Y0
            continue
        xy_set = True
        if mode == 0:
            segs.append(Seg(*tgt, rapid_feed, n, rapid=True))
        elif mode == 1:
            if feed is None:
                raise GcodeRefused(f"line {n}: feed move with no F")
            segs.append(Seg(*tgt, feed, n))
        else:
            if feed is None:
                raise GcodeRefused(f"line {n}: arc with no F")
            if any(v is None or math.isnan(v) for v in (*pos, *tgt)):
                raise GcodeRefused(f"line {n}: an arc from a position unknown in work coordinates "
                                   f"(after a G53/G28 move): move there with G0/G1 first")
            segs += _arc(pos, tgt, vals.get("I", 0.0), vals.get("J", 0.0), mode == 2, feed, n)
        pos = tgt
    return segs


def _arc(p0, p1, i, j, cw, f, n) -> list[Seg]:
    cx, cy = p0[0] + i, p0[1] + j
    r = math.hypot(p0[0] - cx, p0[1] - cy)
    if abs(math.hypot(p1[0] - cx, p1[1] - cy) - r) > 0.01:
        raise GcodeRefused(f"line {n}: arc end is not on the circle")
    a0 = math.atan2(p0[1] - cy, p0[0] - cx)
    a1 = math.atan2(p1[1] - cy, p1[0] - cx)
    sweep = a1 - a0
    if cw and sweep >= 0:
        sweep -= 2 * math.pi
    if not cw and sweep <= 0:
        sweep += 2 * math.pi
    step = 2 * math.acos(max(-1.0, 1 - ARC_CHORD / r)) if r > ARC_CHORD else math.pi / 4
    k = max(1, math.ceil(abs(sweep) / step))
    return [Seg(cx + r * math.cos(a0 + sweep * t / k), cy + r * math.sin(a0 + sweep * t / k),
                p0[2] + (p1[2] - p0[2]) * t / k, f, n) for t in range(1, k + 1)]


SIMPLIFY_TOL = 0.003  # mm: below the step size (0.025) and the 0.005 arc chord


THIN_TOL = 0.002   # mm: a point dropped by thin() lay this close to the line that replaces it
THIN_LEN = 0.4     # mm: only steps shorter than this are merged
THIN_RUN = 24      # points at most in one merged move


def thin(moves):
    """Merge runs of tiny steps at one feed (a ramp round a small hole came out as 0.02 mm steps: 325,000
    lines for a 34 mm plate, more than a router can be sent at the planned feed). In 3D, so ramps merge
    too. Every dropped point is within THIN_TOL of its new line; ends, corners and longer moves stay."""
    out, i, n = [], 0, len(moves)
    if not n:
        return out
    out.append(moves[0])
    while i < n - 1:
        ax, ay, az, _ = moves[i]
        f, best, j = moves[i + 1][3], i + 1, i + 2
        while (j < n and j - i <= THIN_RUN and moves[j][3] == f and math.dist(moves[j - 2][:3], moves[j - 1][:3]) < THIN_LEN
               and math.dist(moves[j - 1][:3], moves[j][:3]) < THIN_LEN):
            dx, dy, dz = moves[j][0] - ax, moves[j][1] - ay, moves[j][2] - az
            ll = dx * dx + dy * dy + dz * dz
            for k in range(i + 1, j):
                px, py, pz = moves[k][0] - ax, moves[k][1] - ay, moves[k][2] - az
                t = (px * dx + py * dy + pz * dz) / ll if ll else 0.0
                t = min(1.0, max(0.0, t))
                if (px - t * dx) ** 2 + (py - t * dy) ** 2 + (pz - t * dz) ** 2 > THIN_TOL ** 2:
                    break
            else:
                best, j = j, j + 1
                continue
            break
        out.append(moves[best])
        i = best
    return out


def simplify(moves, tol: float = SIMPLIFY_TOL):
    """Drop points that lie within `tol` of the line through their neighbours, inside runs
    at one Z and one feed. V-carve rings come out of the offsetter as many 0.05 mm pieces;
    Grbl's 15-block planner cannot keep speed through those when lines are sent one by one."""
    from shapely.geometry import LineString
    out, run = [], []

    def flush():
        if len(run) > 2:
            keep = LineString([(m[0], m[1]) for m in run]).simplify(tol, preserve_topology=False)
            z, f = run[0][2], run[0][3]
            out.extend((round(x, 4), round(y, 4), z, f) for x, y in keep.coords)
        else:
            out.extend(run)

    for m in moves:
        if run and (m[2] != run[-1][2] or m[3] != run[-1][3]):
            flush()
            run = [out.pop()] if out and out[-1][2] == m[2] and out[-1][3] == m[3] else []
        run.append(m)
    flush()
    return out
