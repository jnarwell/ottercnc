"""A12: "I tried N combos, optimised to this". The plan carries what the sweep searched (how many
combinations and strategies, per feature), the Pareto front of time vs predicted error, and the
rule that picked the chosen point. All of it is the planner's own numbers."""
from __future__ import annotations

from intent import api

SPEC = {"name": "s", "machine": "shapeoko-4xl", "tools": ["102", "201"],
        "stock": {"x": 60, "y": 40, "z": 6, "material": "6061"},
        "features": [{"id": "p", "kind": "pocket", "geometry": {"rect": [10, 10, 40, 30]}, "depth": 1.0,
                      "intent": {"tolerance_mm": 0.1, "finish": "standard", "priority": "balanced"}}]}


def test_the_plan_carries_its_search():
    d = api.solve(SPEC)
    s = d["search"]["p"]
    rep = api.optimize(SPEC)["features"]["p"]
    assert s["tried"] == rep["tried"] and s["feasible"] == rep["feasible"]
    assert s["tried"] > s["feasible"] > 0
    assert set(s["searched"]["tools"]) == {"102", "201"}
    assert s["searched"]["strategies"] and s["searched"]["dials"] >= 1
    assert s["searched"]["step_downs"] >= 1 and s["searched"]["engagements"] >= 1
    front = s["frontier"]
    assert front and all({"time_s", "pred_error_mm", "tool", "strategy"} <= set(p) for p in front)
    times = [p["time_s"] for p in front]
    assert times == sorted(times)
    # a Pareto front: going slower never makes the predicted error worse
    errs = [p["pred_error_mm"] for p in front]
    assert all(errs[i + 1] <= errs[i] + 1e-9 or front[i + 1]["tool_wear"] < front[i]["tool_wear"]
               for i in range(len(errs) - 1))
    assert s["chosen"]["time_s"] == d["choices"]["p"]["time_s"]
    assert s["priority"] == "balanced" and s["tolerance_mm"] == 0.1
    assert isinstance(s["rejected"], dict)


def test_the_plan_id_still_covers_everything():
    d = api.solve(SPEC)
    assert api.plan_fingerprint(d) == d["plan_id"]
