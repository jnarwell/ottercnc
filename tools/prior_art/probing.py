"""Touch plate, corner and tool-length (BitSetter-style) arithmetic, and probe plans.

Nothing here sends anything: it builds the plans the probe routine (probetest.py) runs under its
probe grant (policy.allow_probe, only where a probe is wired: service.probe_why) and does the
arithmetic on what the probe reports. Work zero stays
ours (MachineService.work_zero, machine coordinates); nothing is written to Grbl (no G10/G92/
G43.1), which removes a whole family of sender bugs outright:

- gSender #466, #64, #477, #594, #723: wrong Z after zeroing from a plate (thickness counted
  twice or not at all, units, tool diameter). Here: one function per quantity, each tested.
- gSender #411: the corner probe ignored the plate's own wall offsets. Here they are inputs.
- bCNC #1278, #1035, #1208; gSender #118: work offsets lost or switched to G54 after a stop, a
  tool change or a "test run". Ours live in the sender; a tool change shifts Z zero by the
  measured length difference and nothing else.
- gSender #673, #870, #320, bCNC #1029, #1364: after a longer tool, the job's top Z (or the
  return to it) is above the machine's travel: soft-limit alarm mid-job. Here
  `after_tool_change` says so before anything moves.
- gSender 2-stage probing (seek fast, back off, touch slow) and bCNC #1216 / ef697b5 (a failed
  probe result must never be used, and nothing moves after the alarm reset).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

PRB = re.compile(r"^\[PRB:(-?[\d.]+),(-?[\d.]+),(-?[\d.]+)(?:,[-\d.,]*)?:([01])\]$")
MAX_PLATE_MM = 50.0


class ProbeError(ValueError):
    pass


@dataclass(frozen=True)
class Touch:
    """One probe report: where the machine stopped (machine coords, mm), and whether it touched."""
    x: float
    y: float
    z: float
    ok: bool


def parse_report(line: str) -> Touch:
    m = PRB.match(line.strip())
    if not m:
        raise ProbeError(f"not a probe report: {line!r}")
    return Touch(float(m.group(1)), float(m.group(2)), float(m.group(3)), m.group(4) == "1")


def _touched(t: Touch) -> Touch:
    if not t.ok:
        raise ProbeError("the probe did not touch: result not used (bCNC #1216)")
    return t


def trip_to_tool(t: Touch, axis: str, direction: int, lost_motion_mm: float) -> float:
    """The TOOL's coordinate on `axis` at the trip (LinuxCNC bf4fb9c24, P-C3). [PRB:] is the
    motor's trip position; after travel in + the tool sits at the motor (the reference side of
    lostmotion.Compensator), after travel in - it sits b above it. The trip point, never the stop
    point (the machine stops v^2/2a further: offsets.probe_overtravel)."""
    if direction not in (1, -1):
        raise ProbeError("direction must be +1 or -1")
    if not 0 <= lost_motion_mm <= 1.0:
        raise ProbeError(f"lost motion {lost_motion_mm!r} mm outside 0..1")
    motor = {"X": t.x, "Y": t.y, "Z": t.z}[axis.upper()]
    _touched(t)
    return motor + (lost_motion_mm if direction < 0 else 0.0)


def z_zero_from_plate(t: Touch, plate_mm: float) -> float:
    """Machine Z of the stock top = where the tool touched the plate top, minus the plate."""
    if not 0 < plate_mm <= MAX_PLATE_MM:
        raise ProbeError(f"plate thickness {plate_mm!r} mm outside 0..{MAX_PLATE_MM:g}")
    return _touched(t).z - plate_mm


@dataclass(frozen=True)
class CornerPlate:
    """A corner touch plate on the stock corner. wall_x/wall_y: how far the plate's inner X/Y
    walls sit OUTSIDE the stock edges (0 for a probe touched directly on the stock)."""
    thickness_mm: float
    wall_x_mm: float = 0.0
    wall_y_mm: float = 0.0


def edge_from_touch(touch_coord: float, direction: int, tool_dia_mm: float, wall_mm: float = 0.0) -> float:
    """The stock edge from a side touch. The probe moved in `direction` (+1/-1) and its side met
    the wall, so the wall is one tool radius beyond the tool centre; the stock edge is
    `wall_mm` further back toward the tool (the plate's wall stands outside the stock)."""
    if direction not in (1, -1):
        raise ProbeError("direction must be +1 or -1")
    if not 0 < tool_dia_mm <= 50:
        raise ProbeError(f"tool diameter {tool_dia_mm!r} mm: measure it, then probe")
    wall = touch_coord + direction * tool_dia_mm / 2.0
    return wall - direction * wall_mm


def corner_zero(tx: Touch, ty: Touch, tz: Touch, plate: CornerPlate, tool_dia_mm: float,
                dir_x: int = 1, dir_y: int = 1) -> dict[str, float]:
    """Work zero (machine coordinates) from X, Y and Z touches on a corner plate. dir_x = +1:
    the probe moved +X toward the stock's -X edge (front-left corner on our machine)."""
    return {"X": edge_from_touch(_touched(tx).x, dir_x, tool_dia_mm, plate.wall_x_mm),
            "Y": edge_from_touch(_touched(ty).y, dir_y, tool_dia_mm, plate.wall_y_mm),
            "Z": z_zero_from_plate(tz, plate.thickness_mm)}


def probe_plan(axis: str, direction: int, seek_mm: float, fast: float = 150.0, slow: float = 25.0,
               backoff_mm: float = 1.0) -> list[str]:
    """Two-stage probe (fast seek, back off, slow touch), relative moves only:
    G38.2 alarms on a miss, so a missing plate stops the machine instead of driving on."""
    axis = axis.upper()
    if axis not in "XYZ" or len(axis) != 1 or direction not in (1, -1):
        raise ProbeError("axis X/Y/Z and direction +1/-1")
    if not (0 < seek_mm <= 50 and 0 < backoff_mm < seek_mm and 0 < slow <= fast <= 500):
        raise ProbeError("seek 0..50 mm, backoff < seek, 0 < slow <= fast <= 500 mm/min")
    d = direction
    return [f"G91 G21 G94 G38.2 {axis}{d * seek_mm:.3f} F{fast:g}",
            f"G91 G21 G94 G1 {axis}{-d * backoff_mm:.3f} F{fast:g}",
            f"G91 G21 G94 G38.2 {axis}{d * (backoff_mm + 1.0):.3f} F{slow:g}",
            f"G91 G21 G94 G1 {axis}{-d * backoff_mm:.3f} F{fast:g}"]


@dataclass(frozen=True)
class ToolSetter:
    """BitSetter-style fixed sensor. `ref_z`: machine Z where the tool that set work Z zero
    touched the sensor, in the same homing session (machine Z means nothing across a re-home
    if the switches moved, and nothing at all un-homed)."""
    ref_z: float
    session: str  # MachineService.session_dir or a homing count: a stale reference is refused

    def offset(self, new: Touch, session: str) -> float:
        """How much longer (+) the new tool is than the reference tool."""
        if session != self.session:
            raise ProbeError("tool-length reference is from another session: probe the first tool again")
        return _touched(new).z - self.ref_z  # a longer tool touches the sensor with the spindle higher


def after_tool_change(zero: dict, setter: ToolSetter, new: Touch, session: str,
                      job_top_work_z: float, box_z_hi: float) -> dict:
    """New work zero after a tool change, and whether the job still fits under the machine top.
    A tool `d` mm longer touches the sensor with the spindle `d` mm higher, so its tip reaches the
    stock top (work Z 0) with the spindle `d` mm higher too: zero Z moves up by `d`. The job's highest point then sits at zero Z + top: refused here,
    not by a soft-limit alarm in the middle of the job."""
    if zero.get("Z") is None:
        raise ProbeError("work Z zero not set")
    d = setter.offset(new, session)
    new_zero = {**zero, "Z": zero["Z"] + d}
    top = new_zero["Z"] + job_top_work_z
    if top > box_z_hi + 1e-9:
        raise ProbeError(f"with this tool the job's top Z {top:.3f} is above the machine's "
                         f"{box_z_hi:.3f}: use a shorter stick-out or lower the job's clearance")
    return new_zero
