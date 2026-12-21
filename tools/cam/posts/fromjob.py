"""Emitted job folders (intent.emit: job.nc + job.json + explain.json, one per tool) -> a Program
for any post, plus the cut map passive learning uses.

job.nc is the router subset (G1 only, rapids as G1 at the rapid feed). Here a G1 at a rapid feed
becomes a real G0 when it starts and ends above the top face (Z > 0), or when it is a straight
retract: the tool going up its own axis (X and Y unchanged) out of the cut, which is how every
pass ends. A move into the material, or sideways inside it, never turns into a rapid. A plunge straight down from a rapid position followed at once
by a straight retract at a rapid feed to the same height is a G81 with G99 (back to R), and
becomes one (the cycle rapids out of the hole where the router program fed out at its rapid
feed); nothing else is recognised as a cycle.

Tool numbers: the plan's tool keys map to the control's tool numbers, either as given, or by
diameter from the tool table read from the control (exactly one tool within 0.02 mm). Anything
ambiguous is refused with the choice to make.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path

from cam import gcode
from cam.posts.base import Drill, Move, PostError, Program, ToolBlock
from cam.tools import RAPID_XY, RAPID_Z, TOOLS

DIA_MATCH_MM = 0.02
_RAPIDS = (RAPID_XY, RAPID_Z)


@dataclass(frozen=True)
class JobPart:
    dir: Path
    tool_key: str
    diameter_mm: float
    tool_name: str
    material: str
    segs: tuple  # gcode.Seg
    explain: tuple  # explain.json segments, or () when they do not line up 1:1 with segs


def read_job(d: Path) -> JobPart:
    d = Path(d)
    try:
        meta = json.loads((d / "job.json").read_text())
        text = (d / "job.nc").read_text()
    except (OSError, ValueError) as exc:
        raise PostError(f"cannot read the job in {d.name}: {exc}") from exc
    segs = tuple(s for s in gcode.parse(text, rapid_feed=RAPID_XY) if not s.machine)
    if not segs:
        raise PostError(f"{d.name}: the program has no moves")
    key = str(meta.get("tool") or "")
    tool = TOOLS.get(key)
    ex: list = []
    try:
        ex = json.loads((d / "explain.json").read_text()).get("segments") or []
    except (OSError, ValueError):
        ex = []
    return JobPart(d, key, tool.dia if tool else float(meta.get("tool_dia_mm") or 0.0),
                   tool.name if tool else key, str((meta.get("stock") or {}).get("material") or ""),
                   segs, tuple(ex) if len(ex) == len(segs) else ())


def is_rapid(prev_z: float | None, s, prev_xy: tuple | None = None) -> bool:
    if s.f not in _RAPIDS or prev_z is None:
        return False
    if prev_z > 0 and s.z > 0:
        return True
    return _straight_up(prev_xy, prev_z, s)


def _straight_up(prev_xy: tuple | None, prev_z: float, s) -> bool:
    """A retract: only Z changes, and it goes up. Up the tool's own axis is clear of the cut."""
    return (prev_xy is not None and s.z > prev_z and math.isclose(s.x, prev_xy[0], abs_tol=1e-6)
            and math.isclose(s.y, prev_xy[1], abs_tol=1e-6))


def ops_from_segs(segs) -> tuple:
    """Moves with real rapids, and G81 cycles where the pattern is exact."""
    moves: list[Move] = []
    z = math.inf  # the post starts every tool at its clearance height, above the work
    xy = None
    for s in segs:
        moves.append(Move(s.x, s.y, s.z, s.f, rapid=is_rapid(z, s, xy)))
        z, xy = s.z, (s.x, s.y)
    out: list = []
    i = 0
    while i < len(moves):
        d = _drill_at(moves, i)
        if d is None:
            out.append(moves[i])
            i += 1
            continue
        prev = out[-1] if out else None
        if isinstance(prev, Drill) and (prev.z, prev.r, prev.feed) == (d.z, d.r, d.feed):
            out[-1] = Drill("G81", prev.points + d.points, d.z, d.r, d.feed, retract="r")
        else:
            out.append(d)
        i += 3
    return tuple(out)


def _drill_at(m: list[Move], i: int) -> Drill | None:
    if i + 2 >= len(m):
        return None
    a, b, c = m[i], m[i + 1], m[i + 2]
    same = all(math.isclose(p.x, a.x, abs_tol=1e-6) and math.isclose(p.y, a.y, abs_tol=1e-6) for p in (b, c))
    out_fast = c.rapid or c.feed in _RAPIDS  # the retract starts in the hole, so it is a G1 at a rapid feed
    if not (a.rapid and not b.rapid and out_fast and same):
        return None
    if not (a.z > 0 and b.z < 0 and math.isclose(c.z, a.z, abs_tol=1e-6)):
        return None
    return Drill("G81", ((a.x, a.y),), b.z, a.z, b.feed, retract="r")


def map_tools(parts: list[JobPart], given: dict[str, int], control_tools: dict) -> dict[str, int]:
    """plan tool key -> control tool number. given wins; else by diameter (one match only)."""
    out: dict[str, int] = {}
    for p in parts:
        if p.tool_key in out:
            continue
        if p.tool_key in given:
            out[p.tool_key] = int(given[p.tool_key])
            continue
        hits = sorted(int(n) for n, t in (control_tools or {}).items()
                      if t.get("diameter_mm") and abs(float(t["diameter_mm"]) - p.diameter_mm) <= DIA_MATCH_MM)
        if len(hits) != 1:
            why = "no tool" if not hits else f"tools {', '.join(f'T{h}' for h in hits)}"
            raise PostError(f"pick the tool number for {p.tool_name} ({p.diameter_mm:.3f} mm): {why} in the "
                            "control's tool table match its diameter")
        out[p.tool_key] = hits[0]
    return out


def tool_rpm(p: JobPart, given: dict[str, float]) -> float:
    if p.tool_key in given and given[p.tool_key]:
        return float(given[p.tool_key])
    rpms = sorted({float(s["rpm"]) for s in p.explain if s.get("rpm")})
    if len(rpms) == 1:
        return rpms[0]
    if not rpms:
        raise PostError(f"spindle speed unknown for {p.tool_name}: give one")
    raise PostError(f"the plan changes speed within {p.tool_name} ({', '.join(f'{r:.0f}' for r in rpms)} rpm): give one")


def build_program(job_dirs: list[Path], *, name: str, number: int, units: str = "mm",
                  work_offset: str = "G54", tool_map: dict | None = None, rpm: dict | None = None,
                  coolant: str = "flood", control_tools: dict | None = None, max_rpm: float | None = None,
                  stamp: str = "") -> Program:
    parts = [read_job(Path(d)) for d in job_dirs]
    if not parts:
        raise PostError("the job has no programs yet: write it first")
    nums = map_tools(parts, {str(k): v for k, v in (tool_map or {}).items()}, control_tools or {})
    blocks = tuple(ToolBlock(nums[p.tool_key], p.diameter_mm, tool_rpm(p, {str(k): v for k, v in (rpm or {}).items()}),
                             ops_from_segs(p.segs), coolant, p.tool_name, p.tool_key) for p in parts)
    return Program(name, int(number), blocks, units, work_offset, max_rpm=max_rpm, stamp=stamp)


def cut_map(job_dirs: list[Path], tool_numbers: dict[str, int]) -> list[dict]:
    """Per cutting move: where, how deep and how wide, from explain.json (work coordinates, mm).
    Moves whose explain segments do not line up are left out (never guessed)."""
    rows = []
    for d in job_dirs:
        p = read_job(Path(d))
        prev = None
        for s, e in zip(p.segs, p.explain):
            if prev is not None and e.get("kind") == "cut" and e.get("ap_mm") and e.get("ae"):
                rows.append({"a": [round(v, 4) for v in prev], "b": [round(s.x, 4), round(s.y, 4), round(s.z, 4)],
                             "feed_mm_min": float(e.get("feed") or s.f), "ap_mm": float(e["ap_mm"]),
                             "ae_frac": float(e["ae"]), "diameter_mm": p.diameter_mm, "rpm": e.get("rpm"),
                             "tool": tool_numbers.get(p.tool_key), "plan_tool": p.tool_key, "material": p.material})
            prev = (s.x, s.y, s.z)
    return rows
