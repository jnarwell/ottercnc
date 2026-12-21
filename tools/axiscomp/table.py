"""Position- and direction-dependent axis error map (screw/belt pitch error + lost motion).

Behaviour modelled on LinuxCNC's documented joint compensation (docs/src/config/ini-config.adoc
`BACKLASH`, `COMP_FILE`, `COMP_FILE_TYPE`; docs/src/code/code-notes.adoc motor_pos_cmd /
pos_fb), reimplemented here; no LinuxCNC code copied:

  * a table of (nominal, fwd, rev) rows, nominal strictly ascending, at most 256 rows;
    type 0: fwd/rev are the ACTUAL positions reached travelling + / -;
    type 1: fwd/rev are OFFSETS from nominal travelling + / - (LinuxCNC's docs);
  * between rows the error is interpolated linearly; outside the table the end row's error
    holds (LinuxCNC pads the table with end entries of zero slope);
  * the direction is the sign of the commanded motion; while an axis stands still the last
    direction's correction is kept (LinuxCNC: "not moving, use whatever was there before");
  * a scalar backlash b is the special case of one row with errors +b/2 and -b/2. When a
    table is given, the scalar is ignored (LinuxCNC: "If COMP_FILE is specified ... BACKLASH
    is not used");
  * the correction is added to the commanded position to get the motor position, and
    subtracted from motor feedback to get the tool position: probes and work zeros taken from
    the motor reading must have it removed (code-notes.adoc; LinuxCNC bf4fb9c24 keeps probe
    results "with backlash correction applied").

Pitfalls from LinuxCNC's history that the tests in test_axiscomp.py check against:
  54e9300eb (2008): the ramp compared the target with zero instead of with the current
    value, so comp went wrong whenever fwd and rev errors had the same sign (any real screw
    map). Here every step goes from the current value to the target, sign-agnostic.
  17ca741f7 (2007): screw comp entries were loaded without the axis number set (all went to
    one axis). Here a map is bound to its axis name and refuses another.
"""
from __future__ import annotations

import bisect
import math
from dataclasses import dataclass

MAX_ROWS = 256


class CompTableError(ValueError):
    pass


@dataclass(frozen=True)
class Row:
    nominal: float
    fwd_err: float  # actual - nominal travelling +
    rev_err: float  # actual - nominal travelling -


@dataclass(frozen=True)
class CompTable:
    axis: str
    rows: tuple[Row, ...]

    @staticmethod
    def from_rows(axis: str, rows: list[tuple[float, float, float]], kind: int) -> "CompTable":
        """kind 0: (nominal, actual+, actual-); kind 1: (nominal, offset+, offset-)."""
        if kind not in (0, 1):
            raise CompTableError(f"{axis}: comp table type must be 0 or 1, not {kind!r}")
        if not rows:
            raise CompTableError(f"{axis}: empty comp table")
        if len(rows) > MAX_ROWS:
            raise CompTableError(f"{axis}: {len(rows)} rows, at most {MAX_ROWS}")
        out = []
        for r in rows:
            if len(r) != 3 or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in r):
                raise CompTableError(f"{axis}: bad row {r!r}")
            n, f, b = (float(v) for v in r)
            out.append(Row(n, f - n, b - n) if kind == 0 else Row(n, f, b))
        for a, b in zip(out, out[1:]):
            if not b.nominal > a.nominal:
                raise CompTableError(f"{axis}: nominals must be strictly ascending ({a.nominal} then {b.nominal})")
        return CompTable(axis, tuple(out))

    @staticmethod
    def backlash(axis: str, b_mm: float) -> "CompTable":
        """The scalar case: +b/2 travelling +, -b/2 travelling - (LinuxCNC BACKLASH)."""
        if not 0 <= b_mm < 5:
            raise CompTableError(f"{axis}: backlash {b_mm!r} mm out of range")
        return CompTable(axis, (Row(0.0, b_mm / 2, -b_mm / 2),))

    @staticmethod
    def parse(axis: str, text: str, kind: int) -> "CompTable":
        rows = []
        for i, line in enumerate(text.splitlines(), 1):
            line = line.split("#")[0].strip()
            if not line:
                continue
            try:
                rows.append(tuple(float(v) for v in line.split()))
            except ValueError as exc:
                raise CompTableError(f"{axis}: line {i}: {line!r}") from exc
        return CompTable.from_rows(axis, rows, kind)

    def error(self, pos: float, direction: int) -> float:
        """Actual - nominal at commanded `pos` travelling `direction` (+1 / -1)."""
        if direction not in (1, -1):
            raise CompTableError(f"direction must be +1 or -1, not {direction!r}")
        rs = self.rows
        pick = (lambda r: r.fwd_err) if direction > 0 else (lambda r: r.rev_err)
        if pos <= rs[0].nominal:
            return pick(rs[0])
        if pos >= rs[-1].nominal:
            return pick(rs[-1])
        i = bisect.bisect_right([r.nominal for r in rs], pos) - 1
        a, b = rs[i], rs[i + 1]
        t = (pos - a.nominal) / (b.nominal - a.nominal)
        return pick(a) + (pick(b) - pick(a)) * t

    def correction(self, pos: float, direction: int) -> float:
        """What to ADD to the commanded position to get the motor target (= -error)."""
        return -self.error(pos, direction)


class AxisCompensator:
    """Commanded positions in, motor positions out, for one axis, with the direction held
    while the axis stands still. `tool_from_motor` undoes it for probe/zero readings."""

    def __init__(self, table: CompTable, axis: str) -> None:
        if table.axis != axis:
            raise CompTableError(f"table for axis {table.axis} given to axis {axis}")
        self.table = table
        self.axis = axis
        self.dir = 0
        self.last_cmd: float | None = None
        self.corr = 0.0

    def motor(self, cmd: float) -> float:
        if self.last_cmd is not None:
            d = cmd - self.last_cmd
            if d > 0:
                self.dir = 1
            elif d < 0:
                self.dir = -1
        self.last_cmd = cmd
        if self.dir:
            self.corr = self.table.correction(cmd, self.dir)
        return cmd + self.corr

    def tool_from_motor(self, motor_pos: float) -> float:
        """Where the tool is for a motor reading taken now (probe trip, zero), i.e. motor
        minus the correction in force for the current direction."""
        return motor_pos - self.corr
