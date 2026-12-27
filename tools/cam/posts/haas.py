"""Haas mill post (NGC and classic control; written from the Haas Mill Operator's Manual
programming chapter and its sample programs).

Shape of every program:

    %
    O01234 (NAME)
    (header comments: units, work offset, tool list)
    G00 G17 G40 G49 G80 G90          safe start: rapid, XY plane, no cutter comp, no length
    G20 | G21                        offset, no canned cycle, absolute. On a Haas, G20/G21 in a
                                     program does not switch units: it alarms if Setting 9 differs,
                                     which is the check we want.
    per tool:
      M01                            optional stop before every tool change but the first (on by
                                     default; Program.optional_stop). Haas: "M01 works the same as
                                     M00, except the Optional Stop feature must be on. Press
                                     [OPTION STOP] to toggle the feature on and off" (Haas Mill
                                     Operator's Manual, M-codes, M01 Optional Program Stop:
                                     haascnc.com/service/codes-settings.type=mcode.machine=mill.value=M01.html,
                                     read 2026-12-25 from Haas's indexed page; the site refuses
                                     automated reads). With OPTION STOP off the control runs
                                     straight through, so the stop costs nothing in production.
      T3 M06
      G00 G90 G54 X.. Y..            first XY of the tool's work, at the Z the tool change left
      S8000 M03
      G43 H03 Z<clearance> M08       length offset on, coolant on (M08 flood, M07 mist)
      ... G00 / G01 / G02 G03 (I J from the start) / S changes / G81 G83 G73 (G98 or G99) ... G80
      G00 Z<clearance>
      M09
      M05
      G28 G91 Z0.                    Z home through the current position
      G90
    M30
    %

Every number carries a decimal point (a Haas reads "X1" as one inch, but other controls and
Setting 77 differ; a point is never wrong). A rapid that changes XY and Z is split so it never
dives diagonally: going down, XY first; going up, Z first.
"""
from __future__ import annotations

import re
import textwrap

from cam.posts.base import MM_PER_INCH, Arc, Drill, Move, Post, PostError, Program, Speed, ToolBlock, validate

SAFE_START = "G00 G17 G40 G49 G80 G90"
COOLANT_ON = {"flood": "M08", "mist": "M07", "off": ""}
_COMMENT_BAD = re.compile(r"[^A-Z0-9 .,:=+\-/#*]")


def comment(text: str) -> str:
    """Haas comments: parentheses, no nesting. Upper case and a safe character set, so nothing
    in a job name can end the comment early or be read as a word."""
    s = _COMMENT_BAD.sub(" ", str(text).upper())  # parentheses and ';' are outside the set
    return "(" + " ".join(s.split())[:70] + ")"


def _wrapped(text: str, width: int = 68) -> list[str]:
    """A sentence as several comments: one comment is cut at 70 characters."""
    return [comment(x) for x in textwrap.wrap(str(text), width)]


class _Fmt:
    def __init__(self, units: str) -> None:
        self.k = 1.0 / MM_PER_INCH if units == "inch" else 1.0
        self.d = 4 if units == "inch" else 3
        self.fd = 2 if units == "inch" else 1

    def c(self, mm: float) -> str:
        v = round(mm * self.k, self.d)
        s = f"{v:.{self.d}f}"
        return "0." + "0" * self.d if s.startswith("-") and float(s) == 0 else s

    def f(self, mm_min: float) -> str:
        return f"{mm_min * self.k:.{self.fd}f}"


class HaasPost(Post):
    name = "haas"
    extension = ".nc"

    def write(self, program: Program) -> str:
        p = validate(program)
        fm = _Fmt(p.units)
        out = ["%", f"O{p.number:05d} {comment(p.name)}"]
        if p.hold:
            out += [comment("NOT CALIBRATED - DO NOT RUN"), *_wrapped(p.hold)]
        out += [comment(n) for n in self._header(p, fm)]
        if p.hold:
            # M30 before anything else ends the program: nothing after it is reached from the top. Not a
            # #3000 alarm: with macros switched off a control may read that line as a comment and run on.
            out += [comment("M30 BELOW STOPS IT HERE - CALIBRATE THEN SAVE AGAIN"), "M30"]
        out += [SAFE_START, "G20" if p.units == "inch" else "G21"]
        for i, tb in enumerate(p.tools):
            if i and p.optional_stop:
                out.append("M01")   # stops only with OPTION STOP on: check the part before the next tool
            out += _Block(tb, p, fm).lines()
        out += ["M30", "%"]
        return "\n".join(out) + "\n"

    @staticmethod
    def _header(p: Program, fm: _Fmt) -> list[str]:
        hdr = [f"units {'inch' if p.units == 'inch' else 'mm'}  work offset {p.work_offset}"]
        if p.stamp:
            hdr.append(f"made by OtterCNC {p.stamp}")
        for tb in p.tools:
            d = fm.c(tb.diameter_mm)
            hdr.append(f"T{tb.number} D{d} {tb.name or tb.plan_tool}".strip())
        return hdr + list(p.notes)


class _Block:
    """One tool's lines. Modal state (motion code, last X/Y/Z/F) lives here only."""

    def __init__(self, tb: ToolBlock, p: Program, fm: _Fmt) -> None:
        self.tb, self.p, self.fm = tb, p, fm
        self.out: list[str] = []
        self.mode: str | None = "G00"
        self.pos: dict[str, str | None] = {"X": None, "Y": None, "Z": None}
        self.feed: str | None = None
        self.z_mm = p.clearance_mm
        self.xy_mm = (0.0, 0.0)

    def lines(self) -> list[str]:
        tb, fm = self.tb, self.fm
        x0, y0 = _first_xy(tb)
        self.xy_mm = (x0, y0)
        what = f"T{tb.number} {tb.name or tb.plan_tool}" + (f" - {tb.does}" if tb.does else "")
        self.out += [comment(what), f"T{tb.number} M06",
                     f"G00 G90 {self.p.work_offset} X{fm.c(x0)} Y{fm.c(y0)}", f"S{tb.rpm:.0f} M03"]
        self.pos.update(X=fm.c(x0), Y=fm.c(y0))
        cool = COOLANT_ON[tb.coolant]
        self.out.append(f"G43 H{tb.number:02d} Z{fm.c(self.p.clearance_mm)}" + (f" {cool}" if cool else ""))
        self.pos["Z"] = fm.c(self.p.clearance_mm)
        for op in tb.ops:
            if isinstance(op, Drill):
                self._drill(op)
            elif isinstance(op, Arc):
                self._arc(op)
            elif isinstance(op, Speed):
                self.out.append(f"S{op.rpm:.0f}")
            else:
                self._move(op)
        self._rapid(None, None, self.p.clearance_mm)
        self.out += (["M09"] if cool else []) + ["M05", "G28 G91 Z0.", "G90"]
        return self.out

    def _emit(self, code: str, x: float | None, y: float | None, z: float | None, feed: float | None) -> None:
        fm, w = self.fm, []
        if x is not None or y is not None:
            self.xy_mm = (self.xy_mm[0] if x is None else x, self.xy_mm[1] if y is None else y)
        for k, v in (("X", x), ("Y", y), ("Z", z)):
            if v is None:
                continue
            s = fm.c(v)
            if self.pos[k] != s:
                w.append(f"{k}{s}")
                self.pos[k] = s
        if not w:
            return
        if feed is not None:
            fs = fm.f(feed)
            if fs != self.feed:
                w.append(f"F{fs}")
                self.feed = fs
        self.out.append(" ".join(([code] if code != self.mode else []) + w))
        self.mode = code
        if z is not None:
            self.z_mm = z

    def _rapid(self, x: float | None, y: float | None, z: float | None) -> None:
        xy_changes = any(v is not None and self.pos[k] != self.fm.c(v) for k, v in (("X", x), ("Y", y)))
        z_changes = z is not None and self.pos["Z"] != self.fm.c(z)
        if xy_changes and z_changes:  # never a diagonal rapid
            if z < self.z_mm:
                self._emit("G00", x, y, None, None)
                self._emit("G00", None, None, z, None)
            else:
                self._emit("G00", None, None, z, None)
                self._emit("G00", x, y, None, None)
            return
        self._emit("G00", x, y, z, None)

    def _move(self, m: Move) -> None:
        if m.rapid:
            self._rapid(m.x, m.y, m.z)
        else:
            self._emit("G01", m.x, m.y, m.z, m.feed)

    def _arc(self, a: Arc) -> None:
        """G02/G03 X Y (Z) I J F: I and J from the start point to the centre (Haas default,
        incremental). Every word is written: the start point is where the last move left it."""
        fm = self.fm
        sx, sy = self.xy_mm
        code = "G02" if a.cw else "G03"
        w = [f"X{fm.c(a.x)}", f"Y{fm.c(a.y)}"]
        zs = fm.c(a.z)
        if zs != self.pos["Z"]:
            w.append(f"Z{zs}")
        w += [f"I{fm.c(a.cx - sx)}", f"J{fm.c(a.cy - sy)}"]
        fs = fm.f(a.feed)
        if fs != self.feed:
            w.append(f"F{fs}")
            self.feed = fs
        self.out.append(" ".join(([code] if code != self.mode else []) + w))
        self.mode = code
        self.pos.update(X=fm.c(a.x), Y=fm.c(a.y), Z=zs)
        self.xy_mm = (a.x, a.y)
        self.z_mm = a.z

    def _drill(self, d: Drill) -> None:
        fm = self.fm
        if d.r > self.z_mm + 1e-9:
            raise PostError(f"T{self.tb.number}: {d.cycle} R plane is above where the cycle starts")
        initial = self.z_mm
        (x, y), rest = d.points[0], d.points[1:]
        self._rapid(x, y, None)
        words = [("G98" if d.retract == "initial" else "G99"), d.cycle, f"X{fm.c(x)}", f"Y{fm.c(y)}",
                 f"Z{fm.c(d.z)}", f"R{fm.c(d.r)}"]
        if d.cycle in ("G83", "G73"):
            words.append(f"Q{fm.c(d.peck)}")
        fs = fm.f(d.feed)
        words.append(f"F{fs}")
        self.feed = fs
        self.out.append(" ".join(words))
        self.pos.update(X=fm.c(x), Y=fm.c(y))
        self.xy_mm = d.points[-1]
        for px, py in rest:
            w = [f"{k}{fm.c(v)}" for k, v in (("X", px), ("Y", py)) if self.pos[k] != fm.c(v)]
            self.pos.update(X=fm.c(px), Y=fm.c(py))
            if w:
                self.out.append(" ".join(w))
        self.out.append("G80")
        self.mode = None  # G80 cancels the cycle; the next move names its motion code
        self.z_mm = initial if d.retract == "initial" else d.r
        self.pos["Z"] = fm.c(self.z_mm)


def _first_xy(tb: ToolBlock) -> tuple[float, float]:
    for op in tb.ops:
        if isinstance(op, Speed):
            continue
        if isinstance(op, Drill):
            return op.points[0]
        return op.x, op.y
    raise PostError(f"T{tb.number}: no moves")
