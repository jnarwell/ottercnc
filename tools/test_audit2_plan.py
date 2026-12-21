"""Audit 2: a new or template machine plans a plain aluminium outline (C1, C2)."""
from __future__ import annotations

import copy

import pytest

from intent import api
from intent import profile as IP
from learn import profile as LP

OUTLINE = {"name": "Setup1", "machine": "fresh", "stock": {"x": 90, "y": 60, "z": 6, "material": "6061"},
           "tools": ["102", "201", "112"],
           "features": [{"id": "f1", "kind": "profile",
                         "geometry": {"rect": [5, 5, 85, 55], "side": "outside",
                                      "tabs": {"count": 4, "width": 6, "height": 1.5}},
                         "depth": 6, "intent": {"tolerance_mm": 0.2, "finish": "rough", "priority": "balanced"},
                         "heights": {"clearance_mm": 5, "retract_mm": 2},
                         "linking": {"ramp": "helix", "lead": "arc", "retract": "minimum"}}],
           "wcs": {"origin": "top-front-left", "offset_mm": [0, 0, 0], "register": "G54"}}


def test_c1_null_value_reads_as_default():
    p = IP.Profile("x", "x", "router", "", {"spindle_power_w": {"value": None, "unit": "W", "confidence": "default",
                                                                "sigma": None, "source": "template",
                                                                "date": "2026-12-20"}})
    assert p.value("spindle_power_w", 700.0) == 700.0
    assert p.value("spindle_power_w") is None


@pytest.fixture(scope="module")
def fresh_plan(tmp_path_factory):
    root = tmp_path_factory.mktemp("machines")
    LP.create_machine("fresh", "Fresh router", "router", "Grbl", root)
    return api.solve(copy.deepcopy(OUTLINE), root=root)


def test_c2_template_router_plans_aluminium_outline(fresh_plan):
    assert fresh_plan["ok"], fresh_plan["errors"]
    ch = fresh_plan["choices"]["f1"]
    assert ch is not None and ch["pred_error_mm"] is not None
    assert fresh_plan["predicted_time_s"] and fresh_plan["predicted_time_s"] > 0


def test_c2_plan_says_it_rests_on_defaults(fresh_plan):
    text = " ".join(fresh_plan["warnings"]).lower()
    assert "default" in text


def test_c2_no_plan_has_structured_reason(tmp_path):
    LP.create_machine("fresh", "Fresh router", "router", "Grbl", tmp_path)
    spec = copy.deepcopy(OUTLINE)
    spec["features"][0]["intent"]["tolerance_mm"] = 0.001  # no hobby router holds a micron
    out = api.solve(spec, root=tmp_path)
    assert out["ok"] is False
    reasons = out.get("no_plan")
    assert isinstance(reasons, list) and reasons
    r = reasons[0]
    assert r["feature"] == "f1" and r["reason"] and isinstance(r.get("rejected"), dict)
    assert "message" in r


# ---------------------------------------------------------------- A10: plans kept with the job
def test_a10_plan_survives_a_restart(tmp_path):
    from types import SimpleNamespace
    root = tmp_path / "machines"
    LP.create_machine("fresh", "Fresh router", "router", "Grbl", root)
    app = SimpleNamespace(machines_root=root, cam_docs_root=tmp_path / "docs", jobs=None)
    code, plan = api.handle(app, "POST", "/api/intent/solve", {}, {"job_spec": copy.deepcopy(OUTLINE)}, None)
    assert code == 200 and plan["ok"]
    with api._PLANS_LOCK:
        api._PLANS.clear()  # = Studio restarted
    code, again = api.handle(app, "GET", f"/api/intent/plans/{plan['plan_id']}", {}, None, None)
    assert code == 200 and again == plan
    metas = api.emit(again, tmp_path / "out", root)  # re-derived and checked, not trusted blindly
    assert metas and (tmp_path / "out").exists()
    code, e = api.handle(app, "GET", "/api/intent/plans/nope", {}, None, None)
    assert code == 404
