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
