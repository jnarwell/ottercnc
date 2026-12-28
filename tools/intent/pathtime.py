"""How long the planned programs really take: the toolpaths themselves, timed with the look-ahead
planner model checked against recorded runs (motion.grbl_planner).

The sweep ranks thousands of candidates before any path exists, so its time is a formula that charges
every pass a full lift and return. The path links most passes at depth: a V-carved name the sweep put
at 27 min plays in 12. What a person is told is the path's time; the sweep's own stays in `time_s`."""
from __future__ import annotations

from intent.profile import not_reading
from motion import grbl_planner, profile as velocity
from motion.geometry import AxisLimit, Segment


def limits(prof) -> dict[str, AxisLimit]:
    with not_reading():   # words only: what the plan says it takes does not make a program stale
        return {a.upper(): AxisLimit(float(prof.value(f"max_rate_{a}_mm_min")), float(prof.value(f"accel_{a}_mm_s2")))
                for a in "xyz"}


def feature_seconds(jobs, prof, continuous: bool = False) -> dict[str, float]:
    """{feature id: seconds} over every tool job. continuous: a mill's control looks far ahead."""
    lim = limits(prof)
    cfg = grbl_planner.GrblConfig(window=None if continuous else grbl_planner.PLANNER_BLOCKS)
    out: dict[str, float] = {}
    for tj in jobs:
        segs, owner, prev = [], [], None
        for q in tj.ops:
            for m in q.op.moves:
                p = tuple(float(v) for v in m[:3])
                if prev is not None and p != prev:
                    segs.append(Segment(prev, p, float(m[3])))
                    owner.append(q.feature.id)
                prev = p
        ps = grbl_planner.pieces(segs, lim, cfg)
        for fid, p, (v0, v1) in zip(owner, ps, velocity.plan(ps, cfg.window)):
            out[fid] = out.get(fid, 0.0) + velocity.piece_time(p.length, v0, v1, p.vmax, p.accel)
    return out
