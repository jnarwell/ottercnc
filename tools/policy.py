"""What our sender may send to Grbl. Anything not explicitly allowed is refused.

Allowed: read-only queries, dwell, and slow relative metric G1 moves on the
run's axes (G91 G21 G94 G1: every move restates units and feed mode, so a G20 or G93 left by
another program cannot change what F or a distance means), each step and the running excursion capped. Never: settings ($..=),
spindle (M/S), coordinate-system writes, rapids, absolute moves.
$X (unlock), $H (home) and $J= (jog) only when granted for this session. A relative probe move
(G91 G21 G94 G38.2-G38.5, the same caps as a move) only under a probe grant (allow_probe), which
only the probe routine (probetest.py) gives, and only where a probe is wired (service.probe_why).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

QUERIES = frozenset({"?", "$I", "$G", "$$", "$#"})
MOVE = re.compile(r"^G91\s*G21\s*G94\s*G1((?:\s*[XYZ]-?\d*\.?\d+)+)\s*F(\d*\.?\d+)$")
PROBE = re.compile(r"^G91\s*G21\s*G94\s*G38\.[2-5]((?:\s*[XYZ]-?\d*\.?\d+)+)\s*F(\d*\.?\d+)$")
JOG = re.compile(r"^\$J=G91\s*G21((?:\s*[XYZ]-?\d*\.?\d+)+)\s*F(\d*\.?\d+)$")  # Grbl jog: cancellable
WORD = re.compile(r"([XYZ])(-?\d*\.?\d+)")
DWELL = re.compile(r"^G4\s*P(\d*\.?\d+)$")
MAX_DWELL_S = 10.0


class Refused(ValueError):
    pass


@dataclass(frozen=True)
class Limits:
    max_step_mm: float
    max_excursion_mm: float
    max_feed: float  # mm/min, the line's F
    axes: frozenset[str]
    # per-axis component caps (X, Y, Z mm/min): F x |d_axis| / |d| must stay under each.
    # None = only max_feed (test programs and instrument fences use that alone)
    axis_feed: tuple[float, float, float] | None = None


@dataclass
class Policy:
    limits: Limits
    allow_unlock: bool = False
    allow_home: bool = False
    allow_jog: bool = False  # $J= hold-to-jog moves (jog policy only, never a test program)
    allow_probe: bool = False  # G38.2-.5 relative probe moves (probetest.py only). The move may stop
    # short at the trip: the offset tracks the whole move until the routine sets it from the report
    offset: dict[str, float] = field(default_factory=lambda: {"X": 0.0, "Y": 0.0, "Z": 0.0})
    # +1 / -1: the direction of the last move this policy passed on each axis (the side of the
    # lost-motion band the tool is on: set_work_zero records it). Absent = unknown.
    last_dir: dict[str, int] = field(default_factory=dict)

    def check(self, line: str) -> None:
        """Raise Refused unless line is allowed; on a move, advance the tracked offset."""
        if "\n" in line or "\r" in line:
            raise Refused("one line at a time")
        s = line.strip().upper()
        if not s:
            raise Refused("empty line")
        if s in QUERIES:
            return
        if s == "$X" and self.allow_unlock:
            return
        if s == "$H" and self.allow_home:
            return
        if (m := DWELL.match(s)) and float(m.group(1)) <= MAX_DWELL_S:
            return
        m = MOVE.match(s) or (JOG.match(s) if self.allow_jog else None) or (PROBE.match(s) if self.allow_probe else None)
        if not m:
            raise Refused(f"not on the allow-list: {line!r}")
        feed = float(m.group(2))
        if feed > self.limits.max_feed:
            raise Refused(f"feed {feed} over limit {self.limits.max_feed} mm/min")
        words = WORD.findall(m.group(1))
        if self.limits.axis_feed is not None:
            self._check_axis_feed(words, feed)
        new = dict(self.offset)
        dirs = dict(self.last_dir)
        for axis, val in words:
            d = float(val)
            if axis not in self.limits.axes:
                raise Refused(f"axis {axis} not enabled for this run")
            if abs(d) > self.limits.max_step_mm:
                raise Refused(f"step {d} mm over limit {self.limits.max_step_mm}")
            new[axis] += d
            if d:
                dirs[axis] = 1 if d > 0 else -1
            if abs(new[axis]) > self.limits.max_excursion_mm + 1e-9:
                raise Refused(f"{axis} would be {new[axis]:+.3f} mm from start, "
                              f"limit {self.limits.max_excursion_mm}")
        self.offset = new
        self.last_dir = dirs

    def _check_axis_feed(self, words: list[tuple[str, str]], feed: float) -> None:
        d = {"X": 0.0, "Y": 0.0, "Z": 0.0}
        for axis, val in words:
            d[axis] += float(val)
        length = sum(v * v for v in d.values()) ** 0.5
        if length == 0:
            return
        for axis, cap in zip("XYZ", self.limits.axis_feed):
            rate = feed * abs(d[axis]) / length
            if rate > cap + 1e-6:
                raise Refused(f"{axis} rate {rate:.0f} mm/min over limit {cap:g} mm/min")
