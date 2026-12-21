"""Operator macros: short G-code programs with variables, run through the job runner's checks.

Every sender has them (CNCjs Macro widget with [xmin]/[posx] variables, gSender Macros panel,
bCNC user buttons). What went wrong with them, and what this does instead:

- CNCjs #1090: a macro pressed while a job was paused or running was written to the controller
  at once, queued behind the program, and ran INSIDE the program after resume. Here a macro is
  refused unless the machine is idle with no job running or paused.
- CNCjs #944 / 291878e7, gSender 93a0e53fc: inline comments broke expression evaluation, and a
  comment-stripping regex ate expressions ("[min(800, 1000)]" has parentheses). Here comments
  are removed BEFORE variables are expanded by a stripper that leaves [ ... ] alone (the runner's
  own stripper would eat the parentheses: test_macro_variables_expressions_and_comments_cncjs_944
  first failed exactly like gSender's), and expressions are parsed, not regex-replaced.
- Expressions are evaluated by a small arithmetic parser (numbers, variables, + - * /, unary
  minus, parentheses, min/max/abs). No eval: a macro file is data.
- gSender #911 (hard-coded "G53 G0 Z-1" fails when the pull-off is > 1 mm), #813 (go to zero
  without lifting Z): a macro is G-code in WORK coordinates in our subset (G0/G1/G90/G91/G4/M0),
  it starts from where the machine is, and the runner's lead-in lifts before any XY move and
  refuses anything outside the allowed region. G53, G10, G92, M3, probing: refused (zeroing and
  probing are Studio actions, not G-code, because work zero is ours).
- CNCjs #760, #1017-style: a macro whose last line is a comment adds nothing and errors nothing.

compile_macro() returns cam.gcode.Seg list; JobRunner.start_generated(translate(...)) runs it.
"""
from __future__ import annotations

import ast
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path

from cam import gcode

VAR = re.compile(r"\[([^\[\]]+)\]")
NAME = re.compile(r"^[A-Za-z0-9 _\-]{1,40}$")
MAX_LINES = 200
FUNCS = {"min": min, "max": max, "abs": abs}
BUSY_STATES = ("starting", "running", "paused")


class MacroError(ValueError):
    pass


@dataclass(frozen=True)
class Macro:
    name: str
    text: str
    description: str = ""

    def __post_init__(self) -> None:
        if not NAME.match(self.name):
            raise MacroError(f"macro name {self.name!r}: 1-40 letters, digits, space, _ or -")
        if len(self.text.splitlines()) > MAX_LINES:
            raise MacroError(f"macro {self.name!r} is over {MAX_LINES} lines")


def _eval(node: ast.AST, ctx: dict[str, float]) -> float:
    if isinstance(node, ast.Expression):
        return _eval(node.body, ctx)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return float(node.value)
    if isinstance(node, ast.Name):
        if node.id not in ctx or ctx[node.id] is None:
            raise MacroError(f"unknown or unset variable {node.id!r}")
        return float(ctx[node.id])
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        v = _eval(node.operand, ctx)
        return -v if isinstance(node.op, ast.USub) else v
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
        a, b = _eval(node.left, ctx), _eval(node.right, ctx)
        if isinstance(node.op, ast.Add):
            return a + b
        if isinstance(node.op, ast.Sub):
            return a - b
        if isinstance(node.op, ast.Mult):
            return a * b
        if b == 0:
            raise MacroError("division by zero")
        return a / b
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in FUNCS
            and not node.keywords and node.args):
        return float(FUNCS[node.func.id](*[_eval(x, ctx) for x in node.args]))
    raise MacroError(f"not allowed in a macro expression: {ast.dump(node)[:60]}")


def evaluate(expr: str, ctx: dict[str, float]) -> float:
    try:
        tree = ast.parse(expr.strip(), mode="eval")
    except SyntaxError as exc:
        raise MacroError(f"cannot read [{expr}]") from exc
    v = _eval(tree, ctx)
    if not math.isfinite(v):
        raise MacroError(f"[{expr}] is not a finite number")
    return v


def strip_comments(text: str) -> str:
    """Remove (...) comments (nested) and ; to end of line, but never inside [ ... ]."""
    out = []
    for n, raw in enumerate(text.splitlines(), 1):
        keep, depth, bracket = [], 0, 0
        for c in raw:
            if depth == 0 and c == "[":
                bracket += 1
            elif depth == 0 and c == "]":
                bracket = max(0, bracket - 1)
            if bracket:
                keep.append(c)
                continue
            if c == ";" and depth == 0:
                break
            if c == "(":
                depth += 1
                continue
            if c == ")" and depth:
                depth -= 1
                continue
            if depth == 0:
                keep.append(c)
        if depth:
            raise MacroError(f"line {n}: unclosed comment")
        out.append("".join(keep))
    return "\n".join(out) + "\n"


def expand(text: str, ctx: dict[str, float]) -> str:
    """Comments out first, then each [expr] replaced by its value."""
    return VAR.sub(lambda m: f"{evaluate(m.group(1), ctx):.4f}", strip_comments(text))


def context(work_pos: tuple[float, float, float] | None, job_segs: list | None = None,
            extra: dict[str, float] | None = None) -> dict[str, float]:
    """Variables a macro may use: posx/posy/posz (work), and the loaded job's bounding box
    xmin..zmax (CNCjs's names, so macros people already have keep working)."""
    ctx: dict[str, float] = {}
    if work_pos is not None:
        ctx.update(posx=work_pos[0], posy=work_pos[1], posz=work_pos[2])
    if job_segs:
        for k, i in (("x", 0), ("y", 1), ("z", 2)):
            vals = [(s.x, s.y, s.z)[i] for s in job_segs]
            ctx[f"{k}min"], ctx[f"{k}max"] = min(vals), max(vals)
    ctx.update(extra or {})
    return ctx


def compile_macro(m: Macro, work_pos: tuple[float, float, float], ctx: dict[str, float],
                  runner_state: str | None = None, rapid_feed: float = 1000.0) -> list[gcode.Seg]:
    """Macro -> work-coordinate segments starting at the current position."""
    if runner_state in BUSY_STATES:
        raise MacroError(f"a job is {runner_state}: macros run only when no job is running or paused "
                         "(CNCjs #1090: a macro sent then runs inside the program)")
    body = expand(m.text, ctx)
    x, y, z = work_pos
    pre = f"G90 G0 Z{z:.4f}\nG0 X{x:.4f} Y{y:.4f}\n"  # start where the machine is
    try:
        segs = gcode.parse(pre + body, rapid_feed=rapid_feed)
    except gcode.GcodeRefused as exc:
        raise MacroError(f"macro {m.name!r}: {exc} (line numbers count 2 added start lines)") from exc
    if any(s.machine for s in segs):  # job files may carry G53 (from an approved G28 rewrite); macros may not
        raise MacroError(f"macro {m.name!r}: G53 (machine coordinates) is not allowed in a macro: "
                         f"use work coordinates or a saved position")
    return [s for s in segs if s.line > 2] or []


def load(path: Path) -> list[Macro]:
    try:
        raw = json.loads(Path(path).read_text())
        if not isinstance(raw, list):
            raise MacroError("macro file must hold a list")
        out = [Macro(str(d["name"]), str(d["text"]), str(d.get("description", ""))) for d in raw]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        if isinstance(exc, MacroError):
            raise
        raise MacroError(f"unreadable macro file: {exc}") from exc
    names = [x.name for x in out]
    if len(set(names)) != len(names):
        raise MacroError("two macros with the same name")
    return out


def save(path: Path, macros: list[Macro]) -> None:
    Path(path).write_text(json.dumps([{"name": m.name, "text": m.text, "description": m.description}
                                      for m in macros], indent=1))
