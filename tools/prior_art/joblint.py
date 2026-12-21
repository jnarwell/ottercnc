"""Static safety checks on a job's segments (work coordinates, Z 0 = stock top), before it is
ever streamed. Each check is a failure another sender's generated or user programs hit:

- gSender 9422b6e24 (surfacing): "XY move before Z move" at the start of a job, a "rapid plunge
  at center", and cutting past the maximum depth. CNCjs #184, bCNC #1524: the first move of a
  job drove Z down (or to a G28 position) before going over the work.
- gSender #164, #813: the tool left at cutting depth when the job ends or stops; a following
  "go to zero" drags it through the work. A job should end lifted.
- bCNC #1487: some moves of a pocket went deeper than the rest after a transform.

jobrun.translate already adds a Z-first lead-in and a final retract; this lints the PROGRAM, so
CAM output is caught in Manufacture, not discovered by the runner on the machine.
"""
from __future__ import annotations

from dataclasses import dataclass

from cam.gcode import Seg


@dataclass(frozen=True)
class Finding:
    code: str
    line: int
    text: str


def lint(segs: list[Seg], max_depth: float, clear_z: float = 1.0) -> list[Finding]:
    """max_depth: the deepest the job may go (> 0, mm below the stock top)."""
    if not max_depth > 0:
        raise ValueError("max_depth must be > 0")
    out: list[Finding] = []
    if not segs:
        return [Finding("empty", 0, "the job has no moves")]
    first = segs[0]
    if first.z < clear_z - 1e-9:
        out.append(Finding("first-move-low", first.line,
                           f"the first move goes to Z{first.z:.3f}, below the clearance Z{clear_z:g}: "
                           "lift before any XY travel"))
    prev = first
    for s in segs[1:]:
        xy = abs(s.x - prev.x) > 1e-6 or abs(s.y - prev.y) > 1e-6
        if s.rapid and xy and min(s.z, prev.z) < -1e-9:
            out.append(Finding("rapid-in-stock", s.line, f"rapid move at Z{min(s.z, prev.z):.3f}: inside the stock"))
        if s.rapid and not xy and s.z < prev.z - 1e-9 and s.z < clear_z - 1e-9:
            out.append(Finding("rapid-plunge", s.line, f"rapid down to Z{s.z:.3f}: plunge at feed"))
        if xy and s.rapid and prev.z < clear_z - 1e-9 and s.z < clear_z - 1e-9:
            out.append(Finding("rapid-xy-low", s.line, "rapid XY travel below the clearance height"))
        if s.z < -max_depth - 1e-9:
            out.append(Finding("too-deep", s.line, f"Z{s.z:.3f} is deeper than the {max_depth:g} mm allowed"))
        prev = s
    if segs[-1].z < clear_z - 1e-9:
        out.append(Finding("ends-low", segs[-1].line, f"the job ends at Z{segs[-1].z:.3f}: retract at the end"))
    return out
