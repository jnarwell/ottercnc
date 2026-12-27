"""The post interface: a machine-neutral program model, and the Post every dialect implements.

A Program is what a plan means, in work coordinates and millimetres, before any dialect has
shaped it: tool blocks, each with its moves (rapid or feed) and drilling cycles. A Post turns
one into text for one controller family. The router writer (cam.gcode.write) is not changed by
this: posts.grbl wraps it.

    prog = Program(name="bracket", number=1234, units="inch", work_offset="G54",
                   tools=(ToolBlock(number=3, diameter_mm=6.35, rpm=8000, coolant="flood",
                                    ops=(Move(0, 0, 5, rapid=True), Move(0, 0, -1, 200.0), ...)),))
    text = posts.get("haas").write(prog)

Every value object here is frozen; nothing mutates a Program after it is built.
"""
from __future__ import annotations

import math
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

UNITS = ("mm", "inch")
WORK_OFFSETS = ("G54", "G55", "G56", "G57", "G58", "G59")
COOLANT = ("off", "flood", "mist")
CYCLES = ("G81", "G83", "G73")
MM_PER_INCH = 25.4


class PostError(ValueError):
    """A program this post must not write as it stands (the message says what to change)."""


@dataclass(frozen=True)
class Move:
    """A straight move to (x, y, z) in work coordinates, mm. rapid=True is G0 (feed ignored)."""
    x: float
    y: float
    z: float
    feed: float = 0.0  # mm/min
    rapid: bool = False


@dataclass(frozen=True)
class Arc:
    """A circular move in the XY plane to (x, y, z), mm, about the centre (cx, cy): G02 when cw,
    else G03. A change in Z makes it a helix (Z goes linearly with the angle). Less than a full turn."""
    x: float
    y: float
    z: float
    cx: float
    cy: float
    cw: bool
    feed: float


@dataclass(frozen=True)
class Speed:
    """A new spindle speed from here on, the spindle still running (an S word)."""
    rpm: float


@dataclass(frozen=True)
class Drill:
    """A canned drilling cycle over points (x, y), mm.

    cycle  G81 plain drill, G83 full-retract peck, G73 high-speed (chip-break) peck
    z      hole bottom; r  the R plane (where feed starts); peck  Q for G83/G73
    retract "initial" (G98: back to the Z the cycle started at) or "r" (G99: back to R)"""
    cycle: str
    points: tuple[tuple[float, float], ...]
    z: float
    r: float
    feed: float
    peck: float | None = None
    retract: str = "initial"


@dataclass(frozen=True)
class ToolBlock:
    number: int  # the control's tool (pocket) number, T and H
    diameter_mm: float
    rpm: float
    ops: tuple = ()  # Move | Arc | Speed | Drill, in order
    coolant: str = "flood"
    name: str = ""  # shown in the header comment
    plan_tool: str = ""  # the plan's tool key it came from
    does: str = ""  # what it cuts, for the comment at its tool change ("4 HOLES")


@dataclass(frozen=True)
class Program:
    name: str
    number: int  # O-number
    tools: tuple[ToolBlock, ...]
    units: str = "mm"
    work_offset: str = "G54"
    clearance_mm: float = 25.0  # first Z after G43 (above the work, before any move)
    notes: tuple[str, ...] = ()
    max_rpm: float | None = None  # the control's limit; a block over it is refused
    stamp: str = ""  # date or version shown in the header (kept out of golden tests by default)
    optional_stop: bool = True  # M01 before each tool change after the first (a prove-out stop; Haas post)
    hold: str = ""  # why the control must not run this yet: the Haas post ends the program before its first move
    meta: dict = field(default_factory=dict, compare=False)


def validate(p: Program) -> Program:
    """Refuse a program a careful machinist would not load: the messages name what to fix."""
    if p.units not in UNITS:
        raise PostError(f"units must be one of {UNITS}")
    if p.work_offset not in WORK_OFFSETS:
        raise PostError(f"work offset must be one of {', '.join(WORK_OFFSETS)}")
    if not (isinstance(p.number, int) and 1 <= p.number <= 99999):
        raise PostError("program number must be 1 to 99999")
    if not p.tools:
        raise PostError("the program has no tools")
    if not (math.isfinite(p.clearance_mm) and p.clearance_mm > 0):
        raise PostError("clearance height must be above the work (Z > 0)")
    for tb in p.tools:
        _check_tool(tb, p.max_rpm)
    return p


def _check_tool(tb: ToolBlock, max_rpm: float | None) -> None:
    if not (isinstance(tb.number, int) and 1 <= tb.number <= 200):
        raise PostError(f"tool number {tb.number!r}: must be 1 to 200 (the control's tool table)")
    if not (tb.rpm and tb.rpm > 0):
        raise PostError(f"T{tb.number}: spindle speed unknown")
    if max_rpm and tb.rpm > max_rpm:
        raise PostError(f"T{tb.number}: {tb.rpm:.0f} rpm is over this machine's {max_rpm:.0f} rpm")
    if tb.coolant not in COOLANT:
        raise PostError(f"T{tb.number}: coolant must be one of {COOLANT}")
    if not tb.ops:
        raise PostError(f"T{tb.number}: no moves")
    for op in tb.ops:
        if isinstance(op, Move):
            if not all(math.isfinite(v) for v in (op.x, op.y, op.z)):
                raise PostError(f"T{tb.number}: a move with an unknown position")
            if not op.rapid and not (op.feed > 0):
                raise PostError(f"T{tb.number}: a feed move with no feed")
        elif isinstance(op, Arc):
            if not all(math.isfinite(v) for v in (op.x, op.y, op.z, op.cx, op.cy)):
                raise PostError(f"T{tb.number}: an arc with an unknown position")
            if not op.feed > 0:
                raise PostError(f"T{tb.number}: an arc with no feed")
        elif isinstance(op, Speed):
            if not (op.rpm and op.rpm > 0):
                raise PostError(f"T{tb.number}: spindle speed unknown")
            if max_rpm and op.rpm > max_rpm:
                raise PostError(f"T{tb.number}: {op.rpm:.0f} rpm is over this machine's {max_rpm:.0f} rpm")
        elif isinstance(op, Drill):
            _check_drill(tb.number, op)
        else:
            raise PostError(f"T{tb.number}: unknown operation {type(op).__name__}")


def _check_drill(n: int, d: Drill) -> None:
    if d.cycle not in CYCLES:
        raise PostError(f"T{n}: drilling cycle must be one of {CYCLES}")
    if not d.points:
        raise PostError(f"T{n}: {d.cycle} with no holes")
    if not d.z < d.r:
        raise PostError(f"T{n}: {d.cycle} bottom Z must be below the R plane")
    if not d.feed > 0:
        raise PostError(f"T{n}: {d.cycle} needs a feed")
    if d.cycle in ("G83", "G73") and not (d.peck and d.peck > 0):
        raise PostError(f"T{n}: {d.cycle} needs a peck depth (Q)")
    if d.cycle == "G81" and d.peck:
        raise PostError(f"T{n}: G81 does not peck; use G83 or G73")
    if d.retract not in ("initial", "r"):
        raise PostError(f"T{n}: retract must be 'initial' (G98) or 'r' (G99)")


class Post(ABC):
    """One controller dialect. write() validates first and never returns a partial program."""

    name: str
    extension: str = ".nc"

    @abstractmethod
    def write(self, program: Program) -> str: ...

    def filename(self, program: Program) -> str:
        return f"O{program.number:05d}{self.extension}"
