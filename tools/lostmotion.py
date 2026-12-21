"""Sender-side lost-motion (backlash) compensation for the job runner.

The machine: on a reversal of travel the tool stays put while the motor turns through the
lost motion b (X: ~129 um measured, Y: ~3.3 um). Grbl knows nothing of it; Carbide Motion
neither. We do it in the sender, in machine coordinates, before anything is sent:

    reference side: the tool is AT the commanded point after travel in + on that axis
    after travel in - the motor has to be b further in -, so it is sent to cmd - b

So the commanded program (tool positions, work coordinates) is unchanged; the MOTOR targets
we send carry an offset of 0 or -b per axis. On each reversal one extra short move is
inserted at the reversal point, along the reversing axes only (the take-up: motor moves b,
tool does not), then the program continues with the new offset. The first travel on an
axis sets its offset without a take-up (the tool's side of the band before the job is not
known); the job runner's lead-in makes that first travel a 1 mm approach in + at clear
height (PRELOAD_MM), so the first cut starts on the reference side.

Consequences the operator sees:
  - MPos (Grbl, the page, the watchdog) reads the MOTOR position: during - travel it reads
    up to b below where the tool really is. That is the compensation working, not an error.
  - the watchdog's targets are these motor targets, so it expects the compensated motion.
  - feature sizes and positions relative to each other are corrected; the absolute position
    relative to work zero carries whichever side of the band the tool was on when zero was
    set (jog onto the zero last in + on X and Y to match the reference side).
  - whole steps only: b is rounded to whole motor steps (X 0.129 -> 0.125 mm; Y 0.0033 -> 0,
    i.e. no Y compensation is possible at 0.025 mm/step).

Position map (P-C1, LinuxCNC COMP_FILE): an axis may carry "map": {"type": 0|1, "rows":
[[nominal, fwd, rev], ...]} beside lost_motion_um (axiscomp.table.CompTable validates it:
ascending, <= 256 rows, linear between rows, held past the ends). With a map the motor target is
cmd + the map's correction for the direction of travel, so belt/screw error along the travel is
corrected too; the map then wins over the scalar (LinuxCNC ignores BACKLASH with a COMP_FILE)
and carries its own reversal (fwd - rev). Take-ups stay separate single-axis moves.
"""
from __future__ import annotations

import json
from pathlib import Path

import dataroot
from service import STEP_MM, snap

COMP_PATH = dataroot.data_root(Path(__file__).resolve().parent.parent) / "calibration" / "comp.json"  # or STUDIO_DATA_ROOT
AXES = ("X", "Y")  # Z: nothing measured; refused in the file
MAX_UM = 500.0  # a larger figure is a measurement fault, not a machine
PRELOAD_MM = 1.0  # lead-in approach in + on each compensated axis; must exceed b
EPS = 1e-9

Point = tuple[float, float, float]


class CompError(ValueError):
    pass


def load(path: Path = COMP_PATH) -> dict:
    """{"mm": {"X": 0.125, ...} (whole steps), "um": {...} (as measured), "source": {...}}.
    Raises CompError for anything but a clean file."""
    try:
        d = json.loads(Path(path).read_text())
    except (OSError, ValueError) as exc:
        raise CompError(f"compensation file {path}: {exc}") from exc
    axes = d.get("axes")
    if not isinstance(axes, dict) or not axes:
        raise CompError(f"{path}: no 'axes'")
    mm, um, src, maps = {}, {}, {}, {}
    for a, v in axes.items():
        if a not in AXES:
            raise CompError(f"{path}: axis {a!r} (only {', '.join(AXES)})")
        u = v.get("lost_motion_um") if isinstance(v, dict) else None
        if not isinstance(u, (int, float)) or not 0.0 <= u <= MAX_UM:
            raise CompError(f"{path}: {a} lost_motion_um {u!r} not in 0..{MAX_UM:g}")
        um[a] = float(u)
        mm[a] = snap(a, u / 1000.0)
        src[a] = v.get("source", "")
        if v.get("map") is not None:
            maps[a] = _load_map(a, v["map"], path)
    out = {"mm": mm, "um": um, "source": src, "path": str(path)}
    if maps:
        out["map"] = maps
    return out


def refuse_double(comp: dict[str, float], controller_axes) -> None:
    """P-C4: a controller that compensates itself (adapter caps.backlash_comp with BACKLASH or a
    COMP_FILE on an axis) and our take-ups on the same axis would correct twice. Refused, not
    guessed: turn one off (or read the controller's value into the profile instead)."""
    both = sorted(a for a in active(comp) if a in set(controller_axes or ()))
    if both:
        raise CompError(f"{', '.join(both)}: the controller already compensates lost motion on "
                        "this axis; the sender's compensation would apply it twice")


def _load_map(axis: str, m, path) -> "object":
    from axiscomp.table import CompTable, CompTableError
    if not isinstance(m, dict) or not isinstance(m.get("rows"), list):
        raise CompError(f"{path}: {axis} map must be {{type, rows}}")
    try:
        # machine coordinates are negative from home, so files may list rows from 0 down: order
        # them; a repeated nominal is still refused (strictly ascending after sorting)
        rows = sorted((tuple(r) for r in m["rows"]), key=lambda r: r[0] if r and isinstance(r[0], (int, float)) else 0)
        t = CompTable.from_rows(axis, rows, m.get("type"))
    except (CompTableError, TypeError) as exc:
        raise CompError(f"{path}: {axis} map: {exc}") from exc
    worst = max(max(abs(r.fwd_err), abs(r.rev_err)) for r in t.rows)
    if worst * 1000.0 > MAX_UM:
        raise CompError(f"{path}: {axis} map error {worst * 1000:.0f} um over {MAX_UM:g}: a measurement fault")
    return t


def job_amount(comp_um, path: str = "job.json") -> dict[str, float]:
    """A job's own amount ({"X": um, ...}, job.json "comp_um"), checked like the file and
    rounded to whole steps the same way. Used for dose tests (several amounts in one session)."""
    if not isinstance(comp_um, dict) or not comp_um:
        raise CompError(f"{path}: comp_um must be {{axis: um}}, not {comp_um!r}")
    mm = {}
    for a, u in comp_um.items():
        if a not in AXES:
            raise CompError(f"{path}: comp_um axis {a!r} (only {', '.join(AXES)})")
        if isinstance(u, bool) or not isinstance(u, (int, float)) or not 0.0 <= u <= MAX_UM:
            raise CompError(f"{path}: comp_um {a} {u!r} not in 0..{MAX_UM:g}")
        mm[a] = snap(a, u / 1000.0)
    return mm


def active(comp: dict | None) -> dict[str, float]:
    """Axes that get a correction after step rounding (b > 0)."""
    return {a: b for a, b in (comp or {}).items() if b > 0}


class Compensator:
    """Commanded points in, motor points out, one move at a time."""

    def __init__(self, comp: dict[str, float], maps: dict | None = None) -> None:
        for a, b in comp.items():
            if a not in AXES or b < 0 or abs(snap(a, b) - b) > 1e-9:
                raise CompError(f"comp {a} {b!r}: X/Y, >= 0, whole steps of {STEP_MM.get(a, '?')} mm")
        self.maps = {a: t for a, t in (maps or {}).items() if a in AXES}
        if any(t.axis != a for a, t in self.maps.items()):
            raise CompError("a comp map is bound to its own axis")
        self.b = {**active(comp), **{a: 0.0 for a in self.maps}}  # axes that reverse with a take-up
        self.dir = {a: 0 for a in self.b}
        self.off = {a: 0.0 for a in self.b}

    def offset(self) -> Point:
        return tuple(self.off.get(a, 0.0) for a in "XYZ")

    def _off(self, a: str, pos: float) -> float:
        t = self.maps.get(a)
        if t is None:
            return self.off.get(a, 0.0)
        d = self.dir.get(a, 0)
        return t.correction(pos, d) if d else 0.0  # unknown side before the first travel: none

    def motor(self, cmd: Point) -> Point:
        return tuple(snap(a, cmd[i] + self._off(a, cmd[i])) for i, a in enumerate("XYZ"))

    def move(self, a: Point, b: Point) -> tuple[Point | None, Point]:
        """Commanded a -> b. Returns (take-up motor point or None, motor target for b)."""
        takeup = False
        for ax, lm in self.b.items():
            i = "XYZ".index(ax)
            d = b[i] - a[i]
            if abs(d) <= EPS:
                continue
            s = 1 if d > 0 else -1
            if s != self.dir[ax]:
                takeup |= self.dir[ax] != 0  # first travel on the axis: absorbed, no take-up
                self.dir[ax] = s
                if ax not in self.maps:
                    self.off[ax] = 0.0 if s > 0 else -lm
        tu = self.motor(a) if takeup else None  # tool at a, motor on the new direction's side
        return tu, self.motor(b)
