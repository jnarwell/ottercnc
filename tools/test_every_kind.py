"""Every cut the planner can make can be asked for on the page and by an assistant, and plans."""
import pytest

from intent import api, fixture as FX
from studioapi import draft as D, features as F, setupview as SV

L = [[20, 20], [60, 20], [60, 30], [30, 30], [30, 50], [20, 50]]
OPEN = [[22, 22], [28, 22], [28, 28], [22, 28]]
CASES = {
    "vcarve": ({"kind": "vcarve", "polygon": L, "islands": [OPEN], "depth": 1.5}, ["301"]),
    "engrave lines": ({"kind": "engrave", "paths": [[[10, 10], [40, 30], [70, 10]], [[10, 40], [70, 40]]], "depth": 0.3}, ["301"]),
    "engrave shape": ({"kind": "engrave", "polygon": L}, ["301"]),
    "face": ({"kind": "face", "depth": 0.5}, ["201"]),
    "chamfer": ({"kind": "chamfer", "rect": [0, 0, 80, 60], "width": 1}, ["301"]),
    "pocket with islands": ({"kind": "pocket", "polygon": L, "islands": [[23, 23, 27, 27]], "depth": 2}, ["112"]),
}


def _doc():
    fs = D.build({"thickness": 10, "material": "mdf", "outline": {"rect": [80, 60]}})[1]
    fs[0]["suppressed"] = False
    return {"version": 1, "job": {}, "setups": [{"id": "s1", "name": "k", "features": fs, "machine": None,
            "stock": {"mode": "model", "x": 80, "y": 60, "z": 10, "sides": 15, "top": 0, "bottom": 0, "material": "mdf"},
            "wcs": {"origin": "top-front-left"}, "post": {}}]}


@pytest.mark.parametrize("name", CASES)
def test_added_kind_plans(name):
    b, tools = CASES[name]
    doc, f = F.apply(_doc(), {"op": "add", **b})
    s = doc["setups"][0]
    s["features"][0]["suppressed"] = f["kind"] != "face"    # one feature, one cutter; a face covers the blank
    if f["kind"] == "face":
        s["features"] = [s["features"][0], f]
    spec, skipped = SV.page_spec(s, tools)
    spec["features"] = [q for q in spec["features"] if q["id"] == f["id"]]
    assert not skipped
    p = api.solve(spec)
    assert p["ok"], (p["errors"], p["no_plan"])
    assert min(q[2] for j in p["jobs"] for q in j["path"]) < -0.05
    other = [q for q in FX.setup_spec(s, tools)["features"] if q["id"] == f["id"]]   # a later setup takes it too
    assert other and other[0]["geometry"] == spec["features"][0]["geometry"]


def test_facing_the_top_does_not_grow_the_blank():
    doc = _doc()
    before = FX.stock_frame(doc["setups"][0])
    doc, _ = F.apply(doc, {"op": "add", "kind": "face", "depth": 0.5})
    assert FX.stock_frame(doc["setups"][0]) == before


def test_draft_takes_carves():
    _, fs, _ = D.build({"thickness": 10, "outline": {"rect": [80, 60]},
                        "carves": [{"kind": "vcarve", "polygon": L, "islands": [OPEN]}, {"kind": "chamfer", "rect": [0, 0, 80, 60], "width": 1}]})
    assert [f["kind"] for f in fs] == ["profile", "vcarve", "chamfer"]
    with pytest.raises(D.DraftError, match="off the part"):
        D.build({"thickness": 10, "outline": {"rect": [40, 40]}, "carves": [{"kind": "engrave", "paths": [[[10, 10], [70, 10]]]}]})


def test_a_pocket_becomes_a_vcarve_and_back():
    doc, f = F.apply(_doc(), {"op": "add", "kind": "pocket", "polygon": L, "islands": [OPEN], "depth": 2})
    doc, v = F.apply(doc, {"op": "update", "id": f["id"], "as": "vcarve"})
    assert (v["kind"], v["id"], v["geometry"]) == ("vcarve", f["id"], f["geometry"])
    doc, p = F.apply(doc, {"op": "update", "id": f["id"], "as": "pocket"})
    assert p["kind"] == "pocket" and p["geometry"] == f["geometry"]


@pytest.mark.parametrize("bad", [{"kind": "engrave", "paths": []}, {"kind": "engrave", "paths": [[[1, 1]]]}, {"kind": "chamfer", "rect": [0, 0, 9, 9]},
                                 {"kind": "vcarve"}, {"kind": "pocket", "rect": [0, 0, 9, 9], "depth": 1, "islands": [[[1, 1]]]}])
def test_bad_shapes_are_refused_in_words(bad):
    with pytest.raises((F.FeatureError, D.DraftError)):
        F.apply(_doc(), {"op": "add", **bad})
