"""Time a program as a LinuxCNC-class trajectory planner would run it (trapezoidal TP, type 0).

Clean-room: modelled from LinuxCNC's documentation (docs/src/config/ini-config.adoc [TRAJ],
docs/src/gcode/g-code.adoc G61/G64, docs/src/user/user-concepts.adoc "Trajectory Control")
and from the behaviour its issues and commits describe; no LinuxCNC source was copied. Each
behaviour below names where it comes from.

  G61 exact stop ............ every segment from rest to rest (g-code.adoc G61).
  G64 [P tol] [Q naive] ..... blend corners; P bounds the distance from the programmed corner,
                              no P = best speed; Q (default = P) merges near-collinear feeds
                              of equal feed rate into one segment ("naive CAM detector").
  ARC_BLEND_ENABLE=1 ........ tangent circular blend arcs (corners.arc_blend), each using at
                              most half of each neighbouring segment; tangential accel on the
                              arc is half the limit (Ellenberg's split, 22ac5d97e).
  ARC_BLEND_ENABLE=0 ........ parabolic blends (corners.parabolic_blend_speed) at half accel.
  half-accel reservation .... since 2026 (#4220, f44628a47, bdaf7982a) only segments that
                              really blend give up half their acceleration; before, every
                              segment under G64 did (`legacy_half_accel=True`).
  look-ahead depth .......... ARC_BLEND_OPTIMIZATION_DEPTH (default 50); the docs' rule
                              n = v_max / (2 a t_c) says how much is needed.
  one servo cycle ........... the planner touches every segment at least once, so a segment
                              lasts >= one servo period: v <= L / t_c (docs, GAP_CYCLES and
                              min_length ~= v t_c).
  sharp corners ............. no blend past ~179 deg: exact stop (53bc49880).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from motion import corners, profile
from motion.geometry import AxisLimit, Point, Segment, along, parse_lines, turn_angle


@dataclass(frozen=True)
class TPConfig:
    exact_stop: bool = False  # G61
    tolerance: float | None = None  # G64 P (None = best speed)
    naive_q: float | None = None  # G64 Q (None = same as P; 0 = off)
    arc_blend: bool = True  # ARC_BLEND_ENABLE
    depth: int = 50  # ARC_BLEND_OPTIMIZATION_DEPTH
    servo_s: float = 0.001  # SERVO_PERIOD
    legacy_half_accel: bool = False  # TP before #4220
    feed_override: float = 1.0

    @property
    def q(self) -> float:
        if self.naive_q is not None:
            return self.naive_q
        return self.tolerance or 0.0


def _dist_to_line(p: Point, a: Point, b: Point) -> float:
    ab = tuple(y - x for x, y in zip(a, b))
    L2 = sum(d * d for d in ab)
    ap = tuple(y - x for x, y in zip(a, p))
    if L2 == 0:
        return math.sqrt(sum(d * d for d in ap))
    t = max(0.0, min(1.0, sum(x * y for x, y in zip(ap, ab)) / L2))
    return math.dist(p, tuple(x + t * d for x, d in zip(a, ab)))


def naive_cam(segs: list[Segment], q: float) -> list[Segment]:
    """Merge runs of equal-feed segments whose inner points lie within q of the run's chord."""
    if q <= 0 or len(segs) < 2:
        return list(segs)
    out: list[Segment] = []
    run = [segs[0]]
    for s in segs[1:]:
        cand = run + [s]
        a, b = cand[0].start, s.end
        ok = s.feed_mm_min == run[0].feed_mm_min and all(
            _dist_to_line(x.end, a, b) <= q for x in cand[:-1])
        if ok:
            run = cand
        else:
            out.append(Segment(run[0].start, run[-1].end, run[0].feed_mm_min))
            run = [s]
    out.append(Segment(run[0].start, run[-1].end, run[0].feed_mm_min))
    return out


def _cycle_cap(length: float, vmax: float, servo_s: float) -> float:
    return min(vmax, length / servo_s) if servo_s > 0 else vmax


def pieces(segs: list[Segment], lim: dict[str, AxisLimit], cfg: TPConfig) -> list[profile.Piece]:
    if cfg.q > 0 and not cfg.exact_stop:
        segs = naive_cam(segs, cfg.q)
    n = len(segs)
    acc = [along(s, lim)[0] for s in segs]
    vmax = [min(s.feed_mm_min * cfg.feed_override / 60.0, along(s, lim)[1]) for s in segs]
    if cfg.exact_stop:
        return [profile.Piece(s.length, _cycle_cap(s.length, v, cfg.servo_s), a, 0.0)
                for s, v, a in zip(segs, vmax, acc)]
    phis = [turn_angle(segs[i - 1].unit(), segs[i].unit()) if i else math.pi for i in range(n)]
    if not cfg.arc_blend:
        return _parabolic(segs, acc, vmax, phis, cfg)
    return _arc(segs, acc, vmax, phis, cfg)


def _parabolic(segs, acc, vmax, phis, cfg) -> list[profile.Piece]:
    n = len(segs)
    caps = [0.0] * n
    for i in range(1, n):
        caps[i] = corners.parabolic_blend_speed(phis[i], min(acc[i - 1], acc[i]), cfg.tolerance,
                                                segs[i - 1].length, segs[i].length,
                                                min(vmax[i - 1], vmax[i]))
    out = []
    for i, s in enumerate(segs):
        blends = (i > 0 and caps[i] > 0) or (i + 1 < n and caps[i + 1] > 0)
        a = acc[i] / 2 if (cfg.legacy_half_accel or blends) else acc[i]
        out.append(profile.Piece(s.length, _cycle_cap(s.length, vmax[i], cfg.servo_s), a, caps[i]))
    return out


def _arc(segs, acc, vmax, phis, cfg) -> list[profile.Piece]:
    n = len(segs)
    blend = [None] * n  # (radius, trim, v) at the start of segment i
    for i in range(1, n):
        if phis[i] >= corners.SHARP_TURN:
            continue
        blend[i] = corners.arc_blend(phis[i], min(acc[i - 1], acc[i]), cfg.tolerance,
                                     segs[i - 1].length, segs[i].length, min(vmax[i - 1], vmax[i]))
    out: list[profile.Piece] = []
    for i, s in enumerate(segs):
        a_line = acc[i] / 2 if cfg.legacy_half_accel else acc[i]
        if i > 0:
            b = blend[i]
            if b is None or b[0] <= 0:
                cap = 0.0
            elif math.isinf(b[0]):
                cap = math.inf
            else:
                r, _trim, v = b
                arc_len = r * phis[i]
                a_arc = min(acc[i - 1], acc[i]) / 2
                out.append(profile.Piece(arc_len, _cycle_cap(arc_len, v, cfg.servo_s), a_arc, math.inf))
                cap = math.inf
        else:
            cap = 0.0
        t_in = blend[i][1] if i > 0 and blend[i] and math.isfinite(blend[i][1]) else 0.0
        t_out = blend[i + 1][1] if i + 1 < n and blend[i + 1] and math.isfinite(blend[i + 1][1]) else 0.0
        rest = max(0.0, s.length - t_in - t_out)
        if rest > 1e-12:
            out.append(profile.Piece(rest, _cycle_cap(rest, vmax[i], cfg.servo_s), a_line, cap))
        elif cap == 0.0:
            out.append(profile.Piece(1e-9, vmax[i], a_line, 0.0))  # keeps the stop
    return out


def predict(lines: list[str], start: Point, lim: dict[str, AxisLimit], cfg: TPConfig = TPConfig()) -> dict:
    segs = parse_lines(lines, start)
    return predict_segments(segs, lim, cfg)


def predict_segments(segs: list[Segment], lim: dict[str, AxisLimit], cfg: TPConfig = TPConfig()) -> dict:
    ps = pieces(segs, lim, cfg)
    speeds = profile.plan(ps, None if cfg.exact_stop else cfg.depth)
    t = sum(profile.piece_time(p.length, v0, v1, p.vmax, p.accel) for p, (v0, v1) in zip(ps, speeds))
    return {"time_s": t, "pieces": len(ps), "segments": len(segs),
            "min_corner_speed": min((v0 for v0, _ in speeds[1:]), default=0.0), "speeds": speeds}
