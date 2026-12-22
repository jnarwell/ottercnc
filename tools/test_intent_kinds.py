"""Priorities (audit B5), pins (A5) and the new feature kinds (A2).

    uv run pytest -q -p no:cacheprovider test_intent_kinds.py
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from intent import api, kinds, optimize as O, profile as P, spec as SP

PROFILE = P.seed_shapeoko_4xl()
DEFAULT_JOB = json.loads((Path(__file__).parent / "intent" / "audit_default_job.json").read_text())


def one(feature: dict, tools=("102", "201", "301"), z=3.0) -> dict:
    return {"name": "k", "stock": {"x": 100, "y": 60, "z": z, "material": "6061"}, "tools": list(tools),
            "features": [feature]}


def pocket_with(priority: str) -> dict:
    spec = json.loads(json.dumps(DEFAULT_JOB))
    spec["features"][0]["intent"]["priority"] = priority
    return spec


# ---------------------------------------------------------------- priorities

def test_default_priority_is_balanced():
    s = SP.from_dict(one({"id": "a", "kind": "slot", "geometry": {"a": [10, 10], "b": [40, 10]}, "depth": 1}))
    assert s.features[0].intent.priority == "balanced"


def test_balanced_is_within_2x_of_fastest_on_the_audit_pocket():
    t = api.optimize(pocket_with("time"))["features"]["Pocket1"]["chosen"]
    b = api.optimize(pocket_with("balanced"))["features"]["Pocket1"]["chosen"]
    a = api.optimize(pocket_with("accuracy"))["features"]["Pocket1"]["chosen"]
    assert b["time_s"] <= 2.0 * t["time_s"] + 1e-6           # not the 10x of "accuracy"
    assert a["time_s"] > 5 * t["time_s"]
    assert b["pred_error_mm"] <= t["pred_error_mm"]          # buys margin with the time it spends
    assert a["pred_error_mm"] <= b["pred_error_mm"]


def test_balanced_keeps_a_quarter_margin_when_the_floor_allows():
    spec = pocket_with("balanced")
    spec["features"][0]["intent"]["tolerance_mm"] = 0.1
    c = api.optimize(spec)["features"]["Pocket1"]["chosen"]
    assert c["pred_error_mm"] <= 0.075 + 1e-9


# ---------------------------------------------------------------- pins

def test_chosen_and_frontier_carry_pins_that_reproduce_them():
    rep = api.optimize(pocket_with("time"))
    fx = rep["features"]["Pocket1"]
    assert all("pins" in r for r in fx["frontier"])
    pick = fx["frontier"][3]
    spec = pocket_with("time")
    spec["features"][0]["pin"] = pick["pins"]
    plan = api.solve(spec)
    ch = plan["choices"]["Pocket1"]
    assert plan["ok"] and {k: ch[k] for k in ("tool", "dial", "ap_mm", "ae_frac", "strategy")} == \
        {k: pick[k] for k in ("tool", "dial", "ap_mm", "ae_frac", "strategy")}
    cost = plan["features"]["Pocket1"]["pin"]["cost"]
    assert cost["time_s"] == pytest.approx(pick["time_s"] - fx["chosen"]["time_s"], abs=0.2)


def test_pin_off_grid_and_feed_pin():
    spec = pocket_with("time")
    spec["features"][0]["pin"] = {"tool": "201", "ap": 0.12, "feed": 300}
    plan = api.solve(spec)
    ch = plan["choices"]["Pocket1"]
    assert plan["ok"] and ch["ap_mm"] == 0.12 and ch["feed_clear"] <= 300
    cuts = [s for j in plan["jobs"] for s in j["segments"] if s["kind"] == "cut" and s["feature"] == "Pocket1"]
    assert cuts and max(s["feed"] for s in cuts) <= 300


@pytest.mark.parametrize("pin, words", [
    ({"dial": 1, "ap": 2.0}, "chatter"),                          # past the onset at dial 1
    ({"feed": 20000}, "feed over"),
    ({"ae": 0.3}, None),
])
def test_pins_that_break_safety_are_refused_with_the_reason(pin, words):
    spec = pocket_with("time")
    spec["features"][0]["pin"] = pin
    plan = api.solve(spec)
    if words is None:
        assert plan["ok"]
        return
    assert not plan["ok"] and "pins refused" in plan["errors"][0] and words in plan["errors"][0]


def test_pin_ae_on_a_slot_is_explained():
    plan = api.solve(one({"id": "s", "kind": "slot", "geometry": {"a": [10, 10], "b": [40, 10]}, "depth": 1,
                          "pin": {"ae": 0.3}}))
    assert not plan["ok"] and "full immersion" in plan["errors"][0]


def test_bad_pins_are_spec_errors():
    with pytest.raises(SP.SpecError, match="unknown pin"):
        SP.from_dict(one({"id": "s", "kind": "slot", "geometry": {"a": [1, 1], "b": [9, 1]}, "depth": 1,
                          "pin": {"rpm": 9}}))
    with pytest.raises(SP.SpecError, match="not in the job's tools"):
        SP.from_dict(one({"id": "s", "kind": "slot", "geometry": {"a": [1, 1], "b": [9, 1]}, "depth": 1,
                          "pin": {"tool": "112"}}))


# ---------------------------------------------------------------- new kinds

def _emit_ok(plan, tmp_path):
    metas = api.emit(plan, tmp_path)
    assert metas and all(m["dfm_ok"] for m in metas), [m["dfm_text"] for m in metas]
    return metas


def test_outside_profile_with_tabs_cuts_through(tmp_path):
    plan = api.solve(one({"id": "p", "kind": "profile", "geometry": {"rect": [10, 10, 60, 40]}, "depth": 3.1,
                          "options": {"tabs": {"count": 4, "width": 5, "height": 0.8}},
                          "intent": {"tolerance_mm": 0.1}}))
    assert plan["ok"], plan["errors"]
    path = plan["jobs"][0]["path"]
    assert min(p[2] for p in path) == pytest.approx(-3.1, abs=1e-3)
    # tool centre stays a radius off the part: never inside the rectangle
    r = {"102": 3.175, "201": 6.35}[plan["jobs"][0]["tool"]] / 2
    assert all(not (10 + r - 0.03 < p[0] < 60 - r + 0.03 and 10 + r - 0.03 < p[1] < 40 - r + 0.03)
               for p in path if p[2] < 0)
    _emit_ok(plan, tmp_path)


def test_inside_profile_and_climb_direction(tmp_path):
    f = {"id": "h", "kind": "profile", "geometry": {"rect": [20, 15, 40, 35]}, "depth": 3.1,
         "options": {"side": "inside", "tabs": {"count": 0}}, "intent": {"tolerance_mm": 0.1}}
    plan = api.solve(one(f, tools=("102",)))
    assert plan["ok"], plan["errors"]
    cut = [p for p in plan["jobs"][0]["path"] if p[2] < 0]
    assert all(20 < p[0] < 40 and 15 < p[1] < 35 for p in cut)
    _emit_ok(plan, tmp_path)
    tiny = dict(f, geometry={"rect": [20, 15, 22, 17]})
    plan = api.solve(one(tiny, tools=("102",)))
    assert not plan["ok"] and "wider than every part of it" in plan["errors"][0]  # plain words (round 2)


def test_face_and_vee_kinds_emit(tmp_path):
    for f in ({"id": "f", "kind": "face", "depth": 0.3},
              {"id": "e", "kind": "engrave", "geometry": {"text": "AB", "cap_height": 10, "x": 10, "y": 10},
               "depth": 0.2},
              {"id": "v", "kind": "vcarve", "geometry": {"text": "HI", "cap_height": 12, "x": 10, "y": 10},
               "depth": 1.0},
              {"id": "c", "kind": "chamfer", "geometry": {"rect": [10, 10, 60, 40]}, "options": {"width": 0.4}}):
        f = {**f, "intent": {"tolerance_mm": 0.1}}
        plan = api.solve(one(f))
        assert plan["ok"], (f["kind"], plan["errors"])
        _emit_ok(plan, tmp_path / f["id"])


def test_engrave_is_never_a_pocket_and_errors_name_the_problem():
    text = {"text": "AB", "cap_height": 8, "x": 10, "y": 10}
    plan = api.solve(one({"id": "e", "kind": "engrave", "geometry": text, "depth": 0.2}, tools=("201",)))
    assert not plan["ok"] and "too wide for letters" in plan["errors"][0] and "V-bit" in plan["errors"][0]
    plan = api.solve(one({"id": "e", "kind": "pocket", "geometry": text, "depth": 0.2}, tools=("201",)))
    assert not plan["ok"] and "engrave or vcarve" in plan["errors"][0]
    with pytest.raises(SP.SpecError, match="V-bit"):
        SP.from_dict(one({"id": "v", "kind": "vcarve", "geometry": text, "depth": 0.5}, tools=("102",)))
    with pytest.raises(SP.SpecError, match="not planned"):
        SP.from_dict(one({"id": "x", "kind": "thread", "geometry": {}, "depth": 1}))


def test_chamfer_depth_follows_the_v_angle():
    s = SP.from_dict(one({"id": "c", "kind": "chamfer", "geometry": {"rect": [10, 10, 60, 40]},
                          "options": {"width": 0.5}}, tools=("301", "302")))
    from cam.tools import TOOLS
    assert kinds.depth_for(s.features[0], TOOLS["301"]) == pytest.approx(0.5)        # 90 deg
    assert kinds.depth_for(s.features[0], TOOLS["302"]) == pytest.approx(0.5 / 0.57735, rel=1e-3)  # 60 deg


def test_spec_round_trip_with_options_and_pins():
    s = SP.from_dict(one({"id": "p", "kind": "profile", "geometry": {"rect": [10, 10, 60, 40]}, "depth": 3,
                          "pin": {"tool": "201", "strategy": "rough+finish 0.1"}}))
    assert s.features[0].pin["strategy"] == "rough+finish 0.1 mm"
    assert SP.from_dict(SP.to_dict(s)) == s
