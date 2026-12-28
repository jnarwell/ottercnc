"""The solver and the sweep (intent/spec, model, optimize, solve, compensate).

    uv run pytest -q -p no:cacheprovider test_intent_solve.py
"""
from __future__ import annotations

import math

import numpy as np
import pytest

from intent import compensate, model as M, optimize as O, profile as P, solve as S, spec as SP

PROFILE = P.seed_shapeoko_4xl()
SLOT = {"a": [50, 10], "b": [80, 10]}
POCKET = {"rect": [10, 10, 36, 26]}


def job(kind="slot", geo=SLOT, tol=0.05, tools=("102",), depth=1.5, **intent):
    return SP.from_dict({"name": "t", "stock": {"x": 100, "y": 80, "z": 3.01, "material": "6061"},
                         "tools": list(tools),
                         "features": [{"id": "f", "kind": kind, "geometry": geo, "depth": depth,
                                       # these tests describe the "time" rule (the default is now "balanced")
                                       "intent": {"tolerance_mm": tol, "priority": "time", **intent}}]})


def onset_profile(table: dict) -> P.Profile:
    p = PROFILE.param("chatter_onset_ap_mm")
    return PROFILE.with_param("chatter_onset_ap_mm", {"6061|201": table, "6061|102": table}, "mm", "measured",
                              p["sigma"], "test", "2026-12-20")


# ---------------------------------------------------------------- spec

@pytest.mark.parametrize("bad, msg", [
    ({"stock": {"x": 0, "y": 1, "z": 1}}, "stock.x"),
    ({"stock": {"x": 9, "y": 9, "z": 3, "material": "unobtainium"}}, "material"),
    ({"tools": ["301"]}, "needs a flat end mill"),
    ({"features": [{"id": "a", "kind": "thread", "geometry": {}, "depth": 1}]}, "kind"),
    ({"features": [{"id": "a", "kind": "bore", "geometry": {"cx": 1}, "depth": 1}]}, "needs"),
    ({"features": [{"id": "a", "kind": "slot", "geometry": SLOT, "depth": 1, "intent": {"priority": "cost"}}]},
     "priority"),
    ({"features": [{"id": "a", "kind": "slot", "geometry": SLOT, "depth": 9}]}, "depth"),
])
def test_spec_validation(bad, msg):
    d = {"stock": {"x": 100, "y": 80, "z": 3.01}, "features": [{"id": "a", "kind": "slot", "geometry": SLOT, "depth": 1}]}
    d.update(bad)
    with pytest.raises(SP.SpecError, match=msg):
        SP.from_dict(d)


def test_spec_round_trip_and_defaults():
    d = {"name": "x", "stock": {"x": 100, "y": 80, "z": 3.01}, "defaults": {"tolerance_mm": 0.04, "priority": "accuracy"},
         "features": [{"id": "a", "kind": "slot", "geometry": SLOT, "depth": 1, "intent": {"finish": {"ra_um": 1.2}}}]}
    s = SP.from_dict(d)
    f = s.features[0]
    assert f.intent.tolerance_mm == 0.04 and f.intent.priority == "accuracy" and f.intent.finish_class() == "fine"
    assert SP.from_dict(SP.to_dict(s)) == s


# ---------------------------------------------------------------- model / constraints

def test_deflection_budget_binds_when_tolerance_tight():
    tight = O.sweep(job(tol=0.03), PROFILE)["features"]["f"]["chosen"]
    loose = O.sweep(job(tol=1.0), PROFILE)["features"]["f"]["chosen"]
    assert tight["binding"] == "deflection"
    assert tight["pred_error_mm"] <= 0.03 + 1e-9
    assert loose["binding"] != "deflection"
    assert tight["feed_wall"] < loose["feed_wall"]
    # and per segment: the slot's wall-forming cuts carry the same binding
    plan = S.solve(job(tol=0.03), PROFILE)
    walls = [s for s in plan.jobs[0].segments if s.get("wall")]
    assert walls and any(s["binding"] == "deflection" for s in walls)
    for s in walls:
        if s["binding"] == "deflection":
            assert s["pred_drift_um"] <= s["deflection_budget_um"] + 0.5


def test_higher_rpm_beats_lower_feed_when_stable():
    """Chatter-map lesson: same feed, more rpm = thinner chip = less push-off. Under a
    deflection budget the feed allowed rises with rpm, so the sweep takes the fastest stable dial."""
    s = job(tol=0.03)
    m = M.Machine.of(PROFILE)
    g = O._feature_grid(s.features[0], s, m)
    sel = (g["tool"] == "102") & (g["ap"] == 0.3)
    feeds = {int(d): float(g["f_wall"][np.flatnonzero(sel & (g["dial"] == d))[0]]) for d in range(1, 7)}
    rpm = {int(k): v for k, v in m.dial_rpm.items()}
    for d in range(2, 7):  # deflection-bound feed scales with rpm: the chip per tooth is what is held
        assert feeds[d] / feeds[1] == pytest.approx(rpm[d] / rpm[1], rel=0.02)
    chosen = O.sweep(s, PROFILE)["features"]["f"]["chosen"]
    assert chosen["dial"] == 6 and chosen["binding"] == "deflection"


def test_unstable_dials_avoided():
    """Make the top dials chatter at any useful depth: the choice drops to the fastest dial
    still stable at its step-down, never to a dial past its measured onset."""
    prof = onset_profile({"1": 0.47, "2": 0.22, "3": 0.31, "4": 0.33, "5": 0.02, "6": 0.02})
    c = O.sweep(job(tol=0.05), prof)["features"]["f"]["chosen"]
    assert c["dial"] not in (5, 6)
    onset = 1.5 * {"1": 0.47, "2": 0.22, "3": 0.31, "4": 0.33}[str(c["dial"])]  # 2 vs 3 flutes
    assert c["ap_mm"] <= M.CHATTER_SF * onset + 1e-9


def test_finish_allowance_when_tolerance_below_roughing_drift():
    rep = O.sweep(job("pocket", POCKET, tol=0.025), PROFILE)
    c = rep["features"]["f"]["chosen"]
    assert c["strategy"].startswith("rough+finish")
    single = [r for r in rep["features"]["f"]["frontier"] if r["strategy"] == "single"]
    assert all(r["pred_error_mm"] <= 0.025 for r in single)  # frontier holds only feasible plans
    loose = O.sweep(job("pocket", POCKET, tol=0.3), PROFILE)["features"]["f"]["chosen"]
    assert loose["strategy"] == "single"


def test_unreachable_tolerance_is_refused_with_reason():
    plan = S.solve(job(tol=0.01), PROFILE)
    assert not plan.ok and "tighter than this machine holds" in plan.errors[0]  # plain words (round 2)
    assert any("machine floor" in k for k in plan.no_plan[0]["rejected"])  # the solver's reason stays in the data


def test_machine_max_never_exceeded():
    slow = (PROFILE.with_param("max_rate_x_mm_min", 900.0, "mm/min", "measured", 0, "test", "2026-12-20")
            .with_param("max_rate_z_mm_min", 300.0, "mm/min", "measured", 0, "test", "2026-12-20"))
    for prof, xy, z in ((PROFILE, 2500.0, 600.0), (slow, 900.0, 300.0)):
        plan = S.solve(job("pocket", POCKET, tol=0.1), prof)
        mv = plan.jobs[0].moves()
        for a, b in zip(mv, mv[1:]):
            d = [b[i] - a[i] for i in range(3)]
            L = math.sqrt(sum(v * v for v in d))
            if L < 1e-9:
                continue
            for v, cap in zip(d, (xy, xy, z)):
                assert b[3] * abs(v) / L <= cap + 1e-6, (a, b)


def test_tool_chip_and_rubbing_limits():
    tool = __import__("cam.tools", fromlist=["TOOLS"]).TOOLS["102"]
    mat = SP.MATERIALS["6061"]
    m = M.Machine.of(PROFILE)
    lim = M.feed_limits(m, mat, tool, 286.0, 10913.0, 0.2, 1.0)
    assert float(lim["chip_max"]) == pytest.approx(M.fz_max(tool, mat) * 10913 * 2)
    # thin radial cut: chip thinning lets fz rise
    lim_thin = M.feed_limits(m, mat, tool, 286.0, 10913.0, 0.2, 0.1)
    assert float(lim_thin["chip_max"]) > float(lim["chip_max"])
    assert float(M.min_chip_feed(mat, tool, 31625.0, 1.0)) == pytest.approx(0.004 * 31625 * 2)


def test_steel_surface_speed_gate():
    s = SP.from_dict({"stock": {"x": 100, "y": 80, "z": 6, "material": "1018 steel"}, "tools": ["201"],
                      "features": [{"id": "f", "kind": "slot", "geometry": SLOT, "depth": 0.3,
                                    "intent": {"tolerance_mm": 0.3}}]})
    rep = O.sweep(s, PROFILE)
    # 1018 vc_max 150 -> 224 m/min (MH 27 Table 11 p. 1045, cited 2026-12-21): 1/4 in at dial 1 (218) now fits,
    # dial 2 (273 m/min) and up stay over the ceiling
    assert rep["features"]["f"]["chosen"]["dial"] == 1
    assert any("heat" in k for k in rep["features"]["f"]["rejected"])


# ---------------------------------------------------------------- the sweep

def test_optimizer_frontier_non_dominated_and_fast():
    s = SP.from_dict({"stock": {"x": 100, "y": 80, "z": 3.01}, "tools": ["102", "201", "112"],
                      "features": [{"id": "p", "kind": "pocket", "geometry": POCKET, "depth": 1.5},
                                   {"id": "b", "kind": "bore", "geometry": {"cx": 60, "cy": 40, "dia": 8.0},
                                    "depth": 1.5, "intent": {"tolerance_mm": 0.03}}]})
    rep = O.sweep(s, PROFILE)
    assert rep["tried"] >= 1000
    assert rep["wall_s"] < 10.0
    m = M.Machine.of(PROFILE)
    for f in s.features:
        fr = rep["features"][f.id]
        assert fr["frontier"] and fr["chosen_on_frontier"]
        g = O._feature_grid(f, s, m)  # the same arrays the report came from, unrounded
        ok = np.flatnonzero(g["ok"])
        obj = np.stack([g["time"][ok], g["err"][ok], g["wear"][ok]], 1)
        front = obj[O.pareto(obj)]
        assert len(front) >= len(fr["frontier"]) or len(fr["frontier"]) == 200
        for p in front:  # nothing feasible dominates a frontier point
            assert not ((obj <= p).all(1) & (obj < p).any(1)).any()
        rest = np.setdiff1d(np.arange(len(obj)), O.pareto(obj))
        for q in obj[rest[:50]]:  # and every point off it is dominated (or duplicates one on it)
            assert ((front <= q).all(1)).any()
    nt = rep["next_test"]
    assert nt["test"].startswith("learn:") and 0 < nt["share_of_variance"] <= 1


def test_priorities_change_the_choice():
    t = O.sweep(job("pocket", POCKET, tol=0.05, priority="time"), PROFILE)["features"]["f"]["chosen"]
    a = O.sweep(job("pocket", POCKET, tol=0.05, priority="accuracy"), PROFILE)["features"]["f"]["chosen"]
    assert a["pred_error_mm"] <= t["pred_error_mm"]
    assert t["time_s"] <= a["time_s"]


# ---------------------------------------------------------------- solve: explain, exits, compensation

def test_explain_names_a_binding_constraint_for_every_segment():
    plan = S.solve(job("pocket", POCKET, tol=0.05), PROFILE)
    known = set(M.LIMITS) | {"ramp", "rapid", "link", "machine_rate"}
    segs = plan.jobs[0].segments
    assert len(segs) == len(plan.jobs[0].moves())
    for s in segs:
        assert s["binding"] in known, s
        assert s["confidence"] in P.CONFIDENCE and s["rests_on"]
        assert s["feed"] > 0
    fx = plan.features["f"]
    assert fx["binding"] in M.LIMITS and fx["rests_on"] and fx["predicted_error_mm"] <= 0.05
    assert any("learn:" in x for x in fx["suggest"])  # K is estimated: say which test fixes it


def test_no_vertical_lift_from_the_bottom_of_a_cut():
    plan = S.solve(job("pocket", POCKET, tol=0.05), PROFILE)
    mv = plan.jobs[0].moves()
    for prev2, prev, m in zip(mv, mv[1:], mv[2:]):
        if m[2] > prev[2] and prev[2] < 0 and math.dist(m[:2], prev[:2]) < 1e-9:
            # a vertical lift below the top face only after a rising, moving retrace
            assert prev[2] > prev2[2] and math.dist(prev[:2], prev2[:2]) > 1e-6


def test_lift_exits_retraces_the_cut():
    moves = [(0, 0, 3, 500), (0, 0, -1, 100), (5, 0, -1, 600), (5, 3, -1, 600), (5, 3, 3, 500)]
    out = S.lift_exits(moves)
    assert out[-1] == (5, 2, 3, 500)  # straight up from where the retrace ended
    retrace = out[4:-1]
    assert retrace[-1][2] == pytest.approx(-0.8) and retrace[-1][:2] == pytest.approx((5, 2))


def test_deflection_offset_toward_the_wall_and_capped():
    off = compensate.wall_offset(0.05, (0.0, 1.0))
    assert off == pytest.approx((0.0, M.COMP_MAX_MM))
    moved = compensate.deflection([(1, 1, -1, 600), (2, 1, -1, 600)], [None, (0.0, 0.5)])
    assert moved[0] == (1, 1, -1, 600) and moved[1][1] == pytest.approx(1 + M.COMP_MAX_MM)


def test_pocket_walls_get_pre_offset_into_material():
    plan = S.solve(job("pocket", POCKET, tol=0.05), PROFILE)
    walls = [s for s in plan.jobs[0].segments if s.get("wall") and s.get("comp_um")]
    assert walls
    assert all(0 < s["comp_um"] <= M.COMP_MAX_MM * 1000 + 1e-6 for s in walls)
    assert all(s["pred_residual_um"] <= s["pred_drift_um"] for s in walls)


def test_lost_motion_preview_uses_runner_compensator():
    moves = [(0, 0, 1, 500), (10, 0, 1, 500), (0, 0, 1, 500), (10, 0, 1, 500)]
    pts = compensate.lost_motion_preview(moves, PROFILE)
    assert len(pts) == len(moves) + 2  # a take-up at each of the two X reversals
    assert min(p[0] for p in pts) == pytest.approx(-0.125)  # 129 um -> 5 whole steps


def test_keep_out_refused():
    plan = S.solve(job("pocket", POCKET, tol=0.1, keep_out=[[30, 20, 40, 30]]), PROFILE)
    assert not plan.ok and any("keep-out" in e for e in plan.errors)


def _pareto_every_pair(obj):
    """The definition, row against every row: slow, and what the fast one must equal."""
    keep = [not ((obj <= r).all(1) & (obj < r).any(1)).any() for r in obj]
    idx = np.flatnonzero(keep)
    _, first = np.unique(np.round(obj[idx], 9), axis=0, return_index=True)
    return np.sort(idx[first])


@pytest.mark.parametrize("seed", range(6))
def test_the_fast_front_is_the_front(seed):
    rng = np.random.default_rng(seed)
    obj = rng.random((3000, 3))
    if seed % 2:
        obj = np.round(obj, 1)              # ties and duplicates, as a grid of feeds and depths gives
    if seed >= 4:
        obj[:, 2] = 1.0 / (obj[:, 0] + 0.1)  # a real trade-off: a long front
        obj[::7, 1] = np.nan
    assert O.pareto(obj).tolist() == _pareto_every_pair(obj).tolist()


@pytest.mark.parametrize("mill", [True, False])
def test_a_refusal_on_a_mill_never_calls_a_library_cutter_by_a_pocket_number(mill):
    """On a Haas "T201" would read as pocket 201 of its changer."""
    from intent import refusal
    spec = SP.from_dict({"name": "h", "stock": {"x": 30, "y": 30, "z": 6, "material": "6061"}, "tools": ["102", "201"],
                         "features": [{"id": "a", "kind": "bore", "geometry": {"cx": 15, "cy": 15, "dia": 2.0}, "depth": 6,
                                       "intent": {"tolerance_mm": 0.1}}]})
    g = {"tool": ["102", "201"], "ok": [False, False], "why": ["bore 2.00 too small for a helix"] * 2}
    r = refusal.explain(spec.features[0], spec, g, mill=mill)
    if mill:
        assert r["text"].startswith("The 3.17 mm cutter and the 6.35 mm cutter are too wide"), r["text"]
        assert "T102" not in str(r) and "T201" not in str(r)
    else:
        assert "T102 (3.17 mm) and T201 (6.35 mm)" in r["text"]
