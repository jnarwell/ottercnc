"""Resume a job at a chosen line (or operation) with a safe re-entry.

The re-entry, in this order, all through jobrun.translate (so the same snapping, speed caps,
lost-motion compensation, pre-check, JobPolicy and sliding watchdog as a whole job):
  1. retract: Z up to the job's clear height (its highest Z; never lower than where the tool is),
  2. XY over the entry point at that height,
  3. real cut only: a pause, "router ON at speed", until the operator presses Continue,
  4. plunge to the entry point (where the tool was before the chosen line) at the job's own
     plunge feed (its slowest Z-down move),
  5. the job from the chosen line on, including any M0/M1 pauses after it.

Also where a stopped job really was (locate): the line count a sender shows is the last line
SENT, which runs up to a full planner ahead of the machine (gSender #781, 97151383b); resuming
there skips the cut in between. locate() finds the line from where the machine stopped (MPos) on
the path of the lines that were sent.

Pure functions: no machine, no I/O. jobrun.JobRunner.start(from_line=...) uses them.

This is the one resume implementation. prior_art/recovery.py (the sender-prior-art pass) had a
second one; its locate() and the "note before this line" moved here, its tests run against this
module, and the rest was dropped. Kept from this module: the retract to the job's own highest Z
(not only the highest Z before the line: a clamp later in the job may stand taller), the
spindle prompt before the plunge on a real cut, and the operations list. Prior art it answers:
gSender #155 / bCNC #1524 (start-from-line plunged, then moved: here retract, XY, plunge at the
job's plunge feed), gSender 747d7ba58 / bCNC adab60e (feed and modes before the line: every
segment comes from cam.gcode.parse of the whole file), bCNC #1806 (a line inside an arc restarts
the arc: its pieces carry the arc's line).
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace

from cam import gcode

WINDOW_LINES = 24  # as jobrun.WINDOW_LINES: lines Grbl may still hold when one is acked
RESUME_PAUSE_SRC = -1  # the spindle prompt's pause step (no job.nc line)
SPINDLE_PROMPT = "Resume: router ON at speed, then Continue (the tool plunges to the entry point next)"
PLUNGE_DEFAULT = 300.0  # mm/min, only if the job has no Z-down move to copy
OP_COMMENT = re.compile(r"^\s*\((.{2,80})\)\s*$")


class ResumeRefused(ValueError):
    pass


@dataclass(frozen=True)
class Entry:
    line: int  # the job.nc line the job resumes at
    index: int  # its index in the job's segments
    point: tuple[float, float, float]  # where the tool was before it (work coordinates)
    clear_z: float  # work Z of the retract height
    plunge_f: float


def plunge_feed(segs) -> float:
    downs = [b.f for a, b in zip(segs, segs[1:]) if b.z < a.z - 1e-6 and abs(b.x - a.x) < 1e-6
             and abs(b.y - a.y) < 1e-6 and not b.rapid and b.f > 0]
    return min(downs) if downs else PLUNGE_DEFAULT


def entry_for(segs, line: int) -> Entry:
    """The re-entry for resuming at job.nc line `line`: the first move at or after it."""
    if not isinstance(line, int) or isinstance(line, bool):
        raise ResumeRefused("from_line: a job.nc line number")
    if len(segs) < 2:
        raise ResumeRefused("the job has too few moves to resume inside it")
    k = next((i for i, s in enumerate(segs) if s.line >= line), None)
    if k is None:
        raise ResumeRefused(f"line {line} is after the job's last move (line {segs[-1].line})")
    if k == 0:
        raise ResumeRefused(f"line {line} is at or before the first move: run the whole job instead")
    prev = segs[k - 1]
    top = max(s.z for s in segs)
    return Entry(segs[k].line, k, (prev.x, prev.y, prev.z), max(top, prev.z), plunge_feed(segs))


def resume_segs(segs, e: Entry) -> list:
    """The re-entry moves (clear height over the entry point, then the plunge) and the rest."""
    first = segs[e.index]
    over = gcode.Seg(e.point[0], e.point[1], e.clear_z, first.f, e.line)
    plunge = gcode.Seg(e.point[0], e.point[1], e.point[2], e.plunge_f, e.line)
    return [over, plunge] + [replace(s) for s in segs[e.index:]]


def with_spindle_prompt(steps: tuple, e: Entry, plunge_pt) -> tuple:
    """Insert the spindle pause right before the plunge move (the first move to the entry point
    after the clear-height move). plunge_pt: the entry point in machine coordinates."""
    out = list(steps)
    for i, st in enumerate(out):
        if st.kind == "move" and st.src == e.line and all(abs(a - b) < 0.02 for a, b in zip(st.cmd or st.target, plunge_pt)):
            from jobrun import Step  # noqa: PLC0415 (jobrun imports this module)
            out.insert(i, Step("pause", src=RESUME_PAUSE_SRC))
            return tuple(out)
    raise ResumeRefused("internal: no plunge move found for the re-entry")


def operations(text: str, segs) -> list[dict]:
    """Resume points the page offers: each comment line (an operation name) that has a move after
    it, with the first move's line. The first operation is left out (= the whole job)."""
    lines = text.splitlines()
    out, seen = [], set()
    move_lines = [s.line for s in segs]
    for n, raw in enumerate(lines, start=1):
        m = OP_COMMENT.match(raw)
        if not m:
            continue
        nxt = next((ln for ln in move_lines if ln > n), None)
        if nxt is None or nxt in seen or nxt <= move_lines[0]:
            continue
        seen.add(nxt)
        out.append({"line": nxt, "label": m.group(1).strip()})
    return out[:200]


def resume(segs, line: int, pauses=(), notes: dict | None = None) -> "ResumePlan":
    """Everything the resume dialog and the runner need for resuming at job.nc `line`."""
    e = entry_for(segs, line)
    rest = resume_segs(segs, e)
    return ResumePlan(tuple(rest), e, tuple(n for n in pauses if n >= e.line),
                      note_before(pauses, notes, e.line), len({s.line for s in segs[:e.index]}))


@dataclass(frozen=True)
class ResumePlan:
    segs: tuple  # work-coordinate segments for jobrun.translate (clear height, plunge, the rest)
    entry: Entry
    pauses: tuple[int, ...]  # M0/M1 lines still ahead
    note_before: str | None  # the operator note at the last pause before the resume line
    skipped_lines: int  # job.nc lines of motion not re-run

    @property
    def from_line(self) -> int:
        return self.entry.line


def note_before(pauses, notes: dict | None, line: int) -> str | None:
    """The note of the last M0/M1 before `line` ("set the router to dial 4"): the dialog shows it,
    since the resumed run will not stop there (gSender 2786c8146)."""
    before = [n for n in pauses if n < line]
    return (notes or {}).get(before[-1]) if before else None


# ---------------------------------------------------------------- where a stopped job was
@dataclass(frozen=True)
class Where:
    index: int  # 1-based run line the machine was on (0 = before the first line)
    fraction: float  # how far along that line's move, 0..1
    distance_mm: float  # from MPos to that move: > tol means "not on the path"
    src: int  # job.nc line of that move (0 = lead-in / retract / generated)
    certain: bool


def _seg_dist(p, a, b) -> tuple[float, float]:
    """(distance from p to segment ab, fraction along ab of the closest point)."""
    d = [b[i] - a[i] for i in range(3)]
    L2 = sum(v * v for v in d)
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, sum((p[i] - a[i]) * d[i] for i in range(3)) / L2))
    q = [a[i] + d[i] * t for i in range(3)]
    return math.dist(p, q), t


def locate(targets, srcs, mpos, sent: int, tol_mm: float = 0.05, window: int = WINDOW_LINES) -> Where:
    """Which sent line the machine was executing when it stopped.

    targets/srcs: JobRunner.run_targets / run_srcs (index 0 = the start position).
    sent: lines sent (JobRunner.prog["n"]). Only the last `window` sent lines can still have been
    executing; anything earlier had finished. Ties (a corner shared by two moves) go to the
    EARLIER move: re-cutting a little is safe, skipping is not."""
    if not targets or sent < 0:
        raise ResumeRefused("no run to locate")
    sent = min(sent, len(targets) - 1)
    if sent == 0:
        d0 = math.dist(mpos, targets[0])
        return Where(0, 0.0, d0, 0, d0 <= tol_mm)
    best = None
    for k in range(max(1, sent - window), sent + 1):
        d, t = _seg_dist(mpos, targets[k - 1], targets[k])
        if best is None or d < best[0] - 1e-9:
            best = (d, k, t)
    d, k, t = best
    src = srcs[k] if k < len(srcs) else 0
    return Where(k, t, d, src, d <= tol_mm)
