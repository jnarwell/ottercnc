"""Machinist review 2: runout enters the plan. The runout measured on a tool (TIR at the tip,
/api/tools/<key>/measure) adds to the high flute's chip (so the chip ceiling allows less feed), is
taken out of the size tolerance (the tool cuts a TIR-larger circle) and out of the finish (a once-
per-revolution mark of height TIR: Ra ~ TIR / 4 for that triangular profile), and the plan says so."""
from __future__ import annotations

import numpy as np
import pytest

from intent import api, model as M, optimize, spec as SP
from intent import toollib as TL
from intent.profile import seed_shapeoko_4xl


@pytest.fixture(autouse=True)
def _restore_tools():
    yield
    TL.sync([])


def _with_runout(key, um, **kw):
    e = next(t for t in TL.seed() if t["key"] == key)
    meas = {"runout_um": um, "at": "2026-12-21T09:00:00", "by": "test"} if um else None
    return TL.validate({**e, "measured": meas, **kw})


def _spec(tol=0.1, finish="standard", tools=("201",)):
    return SP.from_dict({"name": "s", "machine": "shapeoko-4xl", "tools": list(tools),
                         "stock": {"x": 60, "y": 40, "z": 6, "material": "6061"},
                         "features": [{"id": "p", "kind": "pocket", "geometry": {"rect": [10, 10, 40, 30]},
                                       "depth": 1.0, "intent": {"tolerance_mm": tol, "finish": finish,
                                                                "priority": "balanced"}}]})


def test_runout_lowers_the_chip_ceiling_by_the_high_flute():
    from cam.tools import TOOLS
    m = M.Machine.of(seed_shapeoko_4xl())
    mat = _spec().material
    TL.sync([_with_runout("201", 0)])
    a = M.feed_limits(m, mat, TOOLS["201"], 400.0, 10000.0, 0.5, 0.3)["chip_max"]
    TL.sync([_with_runout("201", 20)])
    b = M.feed_limits(m, mat, TOOLS["201"], 400.0, 10000.0, 0.5, 0.3)["chip_max"]
    fzmax = M.fz_max(TOOLS["201"], mat)
    g = float(M.chip_factor(0.3))
    assert float(b) == pytest.approx(float(a) * (fzmax - 0.020) / fzmax)
    assert float(a) == pytest.approx(fzmax / g * 10000.0 * 3)


def test_runout_comes_out_of_the_size_tolerance():
    m = M.Machine.of(seed_shapeoko_4xl())
    assert M.deflection_budget_mm(m, 0.1, True, 0.3, True, runout_mm=0.03) < M.deflection_budget_mm(m, 0.1, True, 0.3, True)
    e0 = float(M.size_error_mm(m, 0.0, True))
    assert float(M.size_error_mm(m, 0.0, True, runout_mm=0.03)) == pytest.approx(e0 + 0.03)


def test_a_plan_with_runout_predicts_the_larger_error_and_says_why():
    TL.sync([_with_runout("201", 0)])
    a = optimize.sweep(_spec(), seed_shapeoko_4xl())["features"]["p"]
    TL.sync([_with_runout("201", 25)])
    b = optimize.sweep(_spec(), seed_shapeoko_4xl())["features"]["p"]
    # every plan carries the runout on top of what it predicted without it
    best_a = min(q["pred_error_mm"] for q in a["frontier"])
    best_b = min(q["pred_error_mm"] for q in b["frontier"])
    assert best_b == pytest.approx(best_a + 0.025, abs=2e-3)
    assert b["chosen"]["pred_error_mm"] >= 0.025
    asm = b["assembly"]["201"]
    assert asm["runout_um"] == 25.0 and asm["stickout_mm"] == 19.0 and asm["holder"] == "router-collet"


def test_runout_larger_than_the_tolerance_refuses_with_its_own_reason():
    TL.sync([_with_runout("201", 60)])
    fx = optimize.sweep(_spec(tol=0.05), seed_shapeoko_4xl())["features"]["p"]
    assert fx["feasible"] == 0
    assert any(k.startswith("runout") for k in fx["rejected"])


def test_runout_sets_a_finish_floor():
    TL.sync([_with_runout("201", 8)])   # Ra ~ 2 um from the once-per-rev mark
    fine = optimize.sweep(_spec(finish={"ra_um": 0.8}), seed_shapeoko_4xl())["features"]["p"]
    assert fine["feasible"] == 0 and any("finish" in k and "runout" in k for k in fine["rejected"])
    ok = optimize.sweep(_spec(finish={"ra_um": 3.2}), seed_shapeoko_4xl())["features"]["p"]
    assert ok["feasible"] > 0


def test_the_plan_dict_carries_the_assembly_for_why_this_plan():
    TL.sync([_with_runout("201", 25)])
    d = api.solve({"name": "s", "machine": "shapeoko-4xl", "tools": ["201"],
                   "stock": {"x": 60, "y": 40, "z": 6, "material": "6061"},
                   "features": [{"id": "p", "kind": "pocket", "geometry": {"rect": [10, 10, 40, 30]},
                                 "depth": 1.0, "intent": {"tolerance_mm": 0.1, "finish": "standard"}}]})
    assert d["search"]["p"]["assembly"]["201"]["runout_um"] == 25.0
    assert np.isfinite(d["search"]["p"]["chosen"]["pred_error_mm"])
