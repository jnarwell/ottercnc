"""A1 / A11: feature editing on a job's intent document. Add holes, pockets, slots, profiles and
text on the top face; edit depth and size; mark what matters with a typed tolerance and finish;
job-level quantity and deadline. One implementation (studioapi.features) behind the HTTP route
the UI uses, the agent CLI and MCP."""
from __future__ import annotations

import copy

import pytest

from studioapi import features as F


def plate() -> dict:
    from studioapi import draft
    doc = {"version": 1, "name": "t", "units": "mm", "machine": "shapeoko-4xl",
           "setups": [{"id": "s1", "name": "Setup1", "stock": {"mode": "fixed", "x": 80, "y": 50, "z": 6,
                                                               "material": "6061"}, "tools": [], "features": []}],
           "design": {"sketches": [], "regions": [], "history": []}, "job": {"material": "6061", "stale": []}}
    return draft.apply(doc, {"thickness": 6, "material": "6061", "outline": {"rect": [80, 50]}})


def feats(doc):
    return doc["setups"][0]["features"]


def test_add_every_kind_on_the_top_face():
    doc = plate()
    for op in ({"kind": "hole", "x": 10, "y": 10, "dia": 5, "depth": 6},
               {"kind": "pocket", "rect": [20, 10, 40, 30], "depth": 2},
               {"kind": "slot", "a": [50, 10], "b": [70, 10], "depth": 1.5},
               {"kind": "profile", "rect": [45, 20, 75, 45], "side": "inside", "depth": 3},
               {"kind": "text", "text": "OTTER", "x": 5, "y": 40, "height": 5, "depth": 0.3}):
        before = doc
        doc, f = F.apply(doc, {"op": "add", **op})
        assert feats(before) is not feats(doc) and len(feats(doc)) == len(feats(before)) + 1  # new doc
        assert f["id"] in {x["id"] for x in feats(doc)}
    kinds = [x["kind"] for x in feats(doc)]
    assert kinds == ["profile", "hole", "pocket", "slot", "profile", "engrave"]
    hole = feats(doc)[1]
    assert hole["geometry"] == {"cx": 10.0, "cy": 10.0, "dia": 5.0} and hole["depth"] == 6
    assert set(doc["job"]["stale"]) >= {"plan", "setup", "cut", "check"}


def test_edit_depth_and_size_without_touching_the_input():
    doc = plate()
    doc, h = F.apply(doc, {"op": "add", "kind": "hole", "x": 10, "y": 10, "dia": 5, "depth": 3})
    snap = copy.deepcopy(doc)
    out, f = F.apply(doc, {"op": "update", "id": h["id"], "depth": 4.5, "dia": 6.35, "x": 12})
    assert doc == snap  # immutable
    assert f["depth"] == 4.5 and f["geometry"]["dia"] == 6.35 and f["geometry"]["cx"] == 12
    out, f = F.apply(out, {"op": "update", "id": feats(out)[0]["id"], "rect": [0, 0, 90, 55]})
    assert f["geometry"]["rect"] == [0, 0, 90, 55]
    out, f = F.apply(out, {"op": "update", "id": h["id"], "name": "Bearing bore"})
    assert f["name"] == "Bearing bore"


def test_mark_with_a_typed_tolerance_and_finish():
    doc = plate()
    doc, h = F.apply(doc, {"op": "add", "kind": "hole", "x": 10, "y": 10, "dia": 8, "depth": 6})
    doc, f = F.apply(doc, {"op": "mark", "id": h["id"], "matters": "fit", "tolerance_mm": 0.013, "ra_um": 0.8})
    assert f["matters"] == "fit" and f["intent"]["tolerance_mm"] == 0.013 and f["intent"]["ra_um"] == 0.8
    doc, f = F.apply(doc, {"op": "mark", "id": h["id"], "matters": "cosmetic"})
    assert f["intent"]["tolerance_mm"] == 0.2  # the preset when no number is typed


def test_remove_and_job_intent():
    doc = plate()
    doc, h = F.apply(doc, {"op": "add", "kind": "hole", "x": 10, "y": 10, "dia": 5, "depth": 2})
    doc, _ = F.apply(doc, {"op": "remove", "id": h["id"]})
    assert h["id"] not in {x["id"] for x in feats(doc)}
    doc, j = F.apply(doc, {"op": "job", "quantity": 12, "deadline": "2027-01-15"})
    assert j["quantity"] == 12 and j["deadline"] == "2027-01-15"


@pytest.mark.parametrize("op", [
    {"op": "add", "kind": "hole", "x": 10, "y": 10, "dia": -5, "depth": 2},
    {"op": "add", "kind": "hole", "x": 10, "y": 10, "dia": 5, "depth": 60},       # deeper than the stock
    {"op": "add", "kind": "pocket", "rect": [10, 10], "depth": 2},
    {"op": "add", "kind": "gear", "depth": 2},
    {"op": "update", "id": "nope", "depth": 2},
    {"op": "mark", "id": "nope", "matters": "fit"},
    {"op": "job", "quantity": 0},
    {"op": "job", "deadline": "next tuesday"},
    {"op": "explode"},
])
def test_bad_edits_are_refused_with_the_reason(op):
    with pytest.raises(F.FeatureError):
        F.apply(plate(), op)


def test_http_route_ui_and_agent(tmp_path):
    from agentapi.testing import AGENT, req, sim_app_server
    with sim_app_server(tmp_path) as (port, _app):
        code, out = req(port, "PUT", "/api/cam/docs/fj", {"doc": plate()})
        assert code == 200
        code, out = req(port, "POST", "/api/jobs/fj/features", {"op": "add", "kind": "hole", "x": 10, "y": 10,
                                                                 "dia": 5, "depth": 2})
        assert code == 200, out
        fid = out["feature"]["id"]
        rev = out["rev"]
        code, out = req(port, "POST", "/api/jobs/fj/features", {"op": "update", "id": fid, "depth": 3,
                                                                 "base_rev": rev}, agent=AGENT)
        assert code == 200 and out["feature"]["depth"] == 3
        code, out = req(port, "POST", "/api/jobs/fj/features", {"op": "update", "id": fid, "depth": 4,
                                                                 "base_rev": rev})
        assert code == 409  # someone saved since
        code, out = req(port, "POST", "/api/jobs/fj/features", {"op": "add", "kind": "hole", "dia": 5})
        assert code == 400 and "x" in out["error"]
        env = req(port, "GET", "/api/cam/docs/fj")[1]
        assert env["saved_by"] == AGENT
        assert any(x["id"] == fid and x["depth"] == 3 for x in env["doc"]["setups"][0]["features"])


def test_a_plate_without_a_material_leaves_the_job_unchosen():
    """Making a plate used to set 6061 aluminium though the person never picked it (beginner M6)."""
    from studioapi import draft
    doc = {"version": 1, "name": "t", "units": "mm", "machine": "m",
           "setups": [{"id": "s1", "name": "Setup1", "stock": {"mode": "fixed", "x": 80, "y": 50, "z": 6},
                       "tools": [], "features": []}],
           "design": {"sketches": [], "regions": [], "history": []}, "job": {"material": None, "stale": []}}
    out = draft.apply(doc, {"thickness": 12, "outline": {"rect": [100, 73]}})
    assert out["job"]["material"] is None
    assert "material" not in out["setups"][0]["stock"]
    chosen = draft.apply({**doc, "job": {"material": "birch plywood", "stale": []}}, {"thickness": 12, "outline": {"rect": [100, 73]}})
    assert chosen["job"]["material"] == "birch plywood"
    assert draft.apply(doc, {"thickness": 6, "material": "6061", "outline": {"rect": [80, 50]}})["job"]["material"] == "6061"


def test_a_feature_added_in_studio_can_start_as_dont_care():
    """Beginner B1: every feature a person added started at ±0.02 / ±0.05 mm, tighter than a router
    holds, so a first part could not be planned. Studio adds them as "don't care" until marked."""
    doc, f = F.apply(plate(), {"op": "add", "kind": "hole", "x": 10, "y": 10, "dia": 6, "matters": "dontcare"})
    assert f["matters"] == "dontcare" and f["intent"]["tolerance_mm"] == 0.2 and f["intent"]["finish"] == "any"
    _, g = F.apply(plate(), {"op": "add", "kind": "hole", "x": 10, "y": 10, "dia": 6})
    assert g["matters"] == "fit", "an agent that says nothing still gets the old default"
    with pytest.raises(Exception, match="matters"):
        F.apply(plate(), {"op": "add", "kind": "hole", "x": 10, "y": 10, "dia": 6, "matters": "very"})
