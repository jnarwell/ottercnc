"""Machinist review 1: stick-out drives deflection. The profile's per-tool compliance is a
cantilever estimate at assumed stick-outs (15 / 20 / 8 mm for #102 / #201 / #112); a tool whose
stick-out differs scales it by (L / L_ref)^3 until that tool assembly has a measured value, which
wins. A plan that cannot hold the tolerance says how short the stick-out would have to be."""
from __future__ import annotations

import pytest

from intent import model as M
from intent import optimize, spec as SP
from intent import toollib as TL
from intent.profile import seed_shapeoko_4xl


@pytest.fixture(autouse=True)
def _restore_tools():
    yield
    TL.sync([])


def _entry(key, **kw):
    e = next(t for t in TL.seed() if t["key"] == key) if key in {t["key"] for t in TL.seed()} else {
        "key": key, "name": key, "kind": "flat", "dia_mm": 6.35, "flutes": 2, "stickout_mm": 20.0}
    return TL.validate({**e, **kw})


def _tool_c(key):
    return M.Machine.of(seed_shapeoko_4xl()).compliance(key, 0.0, 0.0)


def test_catalog_tool_without_a_stickout_keeps_the_profile_value():
    TL.sync([])
    assert _tool_c("201") == pytest.approx(1.4e-4)


def test_stickout_scales_the_tool_compliance_by_the_cube():
    TL.sync([_entry("201", stickout_mm=20.0)])
    at_ref = _tool_c("201")
    TL.sync([_entry("201", stickout_mm=40.0)])
    assert _tool_c("201") == pytest.approx(at_ref * 8.0)
    assert at_ref == pytest.approx(1.4e-4)
    info = M.tool_compliance(M.Machine.of(seed_shapeoko_4xl()), "201")
    assert info.confidence == "estimated" and "stick-out" in info.source


def test_a_measured_assembly_value_wins():
    e = _entry("201", stickout_mm=40.0)
    e = {**e, "learn": {"deflection_tool_mm_per_n": {"value": 2.0e-4, "stickout_mm": 40.0,
                                                     "source": "learn:deflection-tool 2026-12-21"}}}
    TL.sync([TL.validate(e)])
    info = M.tool_compliance(M.Machine.of(seed_shapeoko_4xl()), "201")
    assert info.value == pytest.approx(2.0e-4)
    assert info.confidence == "measured"


def test_a_tool_the_profile_does_not_know_gets_the_same_cantilever_estimate():
    TL.sync([_entry("T9", dia_mm=6.35, stickout_mm=20.0)])
    info = M.tool_compliance(M.Machine.of(seed_shapeoko_4xl()), "T9")
    assert info.value == pytest.approx(1.36e-4, rel=0.03)  # E 600 GPa, core 0.8 D, as the profile's source
    assert info.confidence == "estimated"


def _tight_spec():
    # no deflection pre-offset: the wall drift itself has to fit the tolerance
    return SP.from_dict({"name": "s", "machine": "shapeoko-4xl", "tools": ["102"], "deflection_comp": False,
                         "stock": {"x": 60, "y": 40, "z": 6, "material": "6061"},
                         "features": [{"id": "p", "kind": "pocket", "geometry": {"rect": [10, 10, 40, 30]},
                                       "depth": 3.0, "intent": {"tolerance_mm": 0.02, "finish": "standard",
                                                                "priority": "balanced"}}]})


def test_a_plan_that_misses_on_deflection_names_the_stickout_that_would_hold():
    TL.sync([_entry("102", stickout_mm=100.0)])
    rep = optimize.sweep(_tight_spec(), seed_shapeoko_4xl())
    fx = rep["features"]["p"]
    hint = fx.get("stickout_hint")
    assert hint, fx["rejected"]
    assert hint["tool"] == "102" and hint["stickout_mm"] == 100.0
    assert 0 < hint["needed_mm"] < 100.0
    assert "stick-out" in hint["text"]
    # and the suggestion holds: at that stick-out the sweep finds a plan
    TL.sync([_entry("102", stickout_mm=hint["needed_mm"])])
    assert optimize.sweep(_tight_spec(), seed_shapeoko_4xl())["features"]["p"]["feasible"] > 0


# ---- reach (hunt cam B1): a cut deeper than the flutes, or than the stick-out less the collet
# clearance, is refused with the reason, and a longer tool is chosen when the job has one

def _deep_spec(depth, tools=("201",), kind="pocket"):
    geo = {"rect": [10, 10, 50, 40]}
    return SP.from_dict({"name": "deep", "stock": {"x": 100, "y": 80, "z": 40.0, "material": "6061"},
                         "tools": list(tools),
                         "features": [{"id": "p", "kind": kind, "geometry": geo, "depth": depth,
                                       "intent": {"tolerance_mm": 0.2, "priority": "balanced"}}]})


def test_a_pocket_deeper_than_the_tool_reaches_gets_no_plan_and_says_why():
    TL.sync([_entry("201")])  # the shop's T201: 19 mm flute, 19 mm out of the collet
    assert M.reach_mm(optimize.TOOLS["201"]) == pytest.approx(19.0 - M.COLLET_CLEAR_MM)
    fx = optimize.sweep(_deep_spec(35.0), seed_shapeoko_4xl())["features"]["p"]
    assert fx["feasible"] == 0 and fx["chosen"] is None
    top = next(iter(fx["rejected"]))
    assert top.startswith("reach: 35 mm deep is past T201's reach of 17 mm"), fx["rejected"]
    # the solver refuses the feature (no toolpath is built for it)
    from intent import solve
    plan = solve.solve(_deep_spec(35.0), seed_shapeoko_4xl())
    assert not plan.ok and not plan.jobs and plan.no_plan[0]["feature"] == "p"
    # flute length alone binds too: a long stick-out does not let short flutes cut deeper
    TL.sync([_entry("201", stickout_mm=60.0)])
    fx = optimize.sweep(_deep_spec(35.0), seed_shapeoko_4xl())["features"]["p"]
    assert fx["feasible"] == 0 and "19 mm of flute" in next(iter(fx["rejected"]))


def test_a_longer_tool_in_the_job_is_picked_for_a_deep_pocket():
    TL.sync([_entry("201"), _entry("long", dia_mm=6.35, flutes=2, stickout_mm=50.0, flute_len_mm=40.0)])
    fx = optimize.sweep(_deep_spec(35.0, tools=("201", "long")), seed_shapeoko_4xl())["features"]["p"]
    assert fx["chosen"] and fx["chosen"]["tool"] == "long"
    # and at 6 mm both reach
    fx = optimize.sweep(_deep_spec(6.0, tools=("201",)), seed_shapeoko_4xl())["features"]["p"]
    assert fx["chosen"] and fx["chosen"]["tool"] == "201"


def test_library_flute_length_reaches_the_planner():
    TL.sync([_entry("201", flute_len_mm=10.0)])
    assert optimize.TOOLS["201"].flute_len == 10.0
