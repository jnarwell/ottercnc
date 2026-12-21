"""Time a streamed Grbl 1.1 job: junction-deviation corners, finite planner buffer, host link.

Our own model of documented Grbl behaviour (not Grbl source):
  - per-axis-scaled acceleration and rate along each block (as SimGrbl already does);
  - corner speed from the junction deviation ($11; corners.junction_speed_grbl), using the
    smaller of the two blocks' accelerations;
  - the planner holds PLANNER_BLOCKS blocks and plans the newest to stop, so a block's exit
    speed is capped by what can be braked within the blocks behind it in the buffer
    (profile.window_caps). Our sender keeps the buffer full (Bf:0 in the 2026-12-19 logs);
  - the host link: one line per round trip (`line_s`, measured 6.4 ms median 2026-12-18), so
    the job cannot finish faster than lines x line_s.

What SimGrbl does today is `rest_to_rest` (every block from rest to rest); that is kept as a
baseline so a regression is visible.
"""
from __future__ import annotations

from dataclasses import dataclass

from motion import corners, profile
from motion.geometry import AxisLimit, Point, Segment, along, parse_lines, turn_angle

PLANNER_BLOCKS = 15
LINE_S = 0.0064


@dataclass(frozen=True)
class GrblConfig:
    junction_deviation_mm: float = 0.02
    window: int | None = PLANNER_BLOCKS
    line_s: float = LINE_S
    feed_override: float = 1.0


def pieces(segs: list[Segment], lim: dict[str, AxisLimit], cfg: GrblConfig) -> list[profile.Piece]:
    out: list[profile.Piece] = []
    prev = None
    for s in segs:
        acc, rate = along(s, lim)
        vmax = min(s.feed_mm_min * cfg.feed_override / 60.0, rate)
        cap = 0.0
        if prev is not None:
            ps, pacc, pv = prev
            phi = turn_angle(ps.unit(), s.unit())
            cap = corners.junction_speed_grbl(phi, min(acc, pacc), cfg.junction_deviation_mm,
                                              min(vmax, pv))
        out.append(profile.Piece(s.length, vmax, acc, cap))
        prev = (s, acc, vmax)
    return out


def predict(lines: list[str], start: Point, lim: dict[str, AxisLimit],
            cfg: GrblConfig = GrblConfig()) -> dict:
    segs = parse_lines(lines, start)
    ps = pieces(segs, lim, cfg)
    motion = profile.total_time(ps, cfg.window)
    link = len(lines) * cfg.line_s
    return {"time_s": max(motion, link), "motion_s": motion, "link_bound_s": link,
            "rest_to_rest_s": profile.rest_to_rest_time(ps), "segments": len(segs)}


def predict_rest_to_rest(lines: list[str], start: Point, lim: dict[str, AxisLimit]) -> float:
    """The baseline: what SimGrbl's rest-to-rest blocks would take."""
    segs = parse_lines(lines, start)
    return sum(profile.piece_time(s.length, 0.0, 0.0, min(s.feed_mm_min / 60.0, along(s, lim)[1]),
                                  along(s, lim)[0]) for s in segs)

