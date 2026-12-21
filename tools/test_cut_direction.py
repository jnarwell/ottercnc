"""Machinist review 5: climb vs conventional. The cutting model is a mean-force model (force =
K x chip area) with no term that depends on direction, so it would predict the same force, drift
and error for both. The sweep therefore does not search direction; the plan records the direction
it cuts (climb, as cam/ops emits with a CW spindle) and lists the difference as an open thesis."""
from __future__ import annotations

from intent import api, optimize, spec as SP
from intent.profile import seed_shapeoko_4xl

SPEC = {"name": "s", "machine": "shapeoko-4xl", "tools": ["201"],
        "stock": {"x": 60, "y": 40, "z": 6, "material": "6061"},
        "features": [{"id": "p", "kind": "pocket", "geometry": {"rect": [10, 10, 40, 30]}, "depth": 1.0,
                      "intent": {"tolerance_mm": 0.1, "finish": "standard"}}]}


def test_the_sweep_records_climb_and_lists_the_open_thesis():
    fx = optimize.sweep(SP.from_dict(SPEC), seed_shapeoko_4xl())["features"]["p"]
    assert fx["cut_direction"] == "climb"
    assert fx["searched"]["directions"] == ["climb"]
    th = fx["open_theses"]
    assert any(t["id"] == "cut-direction" for t in th)
    t = next(t for t in th if t["id"] == "cut-direction")
    assert "conventional" in t["text"] and "no direction term" in t["text"] and t["test"]


def test_the_plan_carries_the_direction_and_thesis():
    s = api.solve(SPEC)["search"]["p"]
    assert s["cut_direction"] == "climb"
    assert any(t["id"] == "cut-direction" for t in s["open_theses"])


def test_the_model_cannot_tell_the_directions_apart():
    import inspect
    from intent import model as M
    # the force model's inputs: nothing about direction, so searching it would only duplicate rows
    sig = inspect.signature(M.deflection_mm)
    assert not any("climb" in p or "direction" in p for p in sig.parameters)
