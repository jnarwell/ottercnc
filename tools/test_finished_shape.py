"""A plan makes the shape that was asked for, or says why not (the audit of 2026-12-31: OK plans that left box-joint
fingers, slots and bosses wrong)."""
import base64

import pytest

from cam import dfm, geom, ops
from cam.tools import TOOLS
from intent import api, kinds, spec as SP
from studioapi import draft as D, features as F
from test_every_kind import _doc

SLOTTED = [[10, 10], [90, 10], [90, 50], [52, 50], [52, 25], [48, 25], [48, 50], [10, 50]]     # a 4 mm slot, 25 deep


def _job(tools, kind="profile", poly=SLOTTED, **kw):
    return {"name": "s", "stock": {"x": 110, "y": 70, "z": 6, "material": "mdf"}, "tools": tools,
            "features": [{"id": "o", "kind": kind, "geometry": {"polygon": poly}, "depth": 5, "intent": {"tolerance_mm": 0.3}, **kw}]}


def test_the_cutter_that_gets_into_the_gap_is_chosen():
    p = api.solve(_job(["201", "102"]))
    assert p["ok"] and {j["tool"] for j in p["jobs"]} == {"102"}
    plain = _job(["201", "102"], poly=[[10, 10], [90, 10], [90, 50], [10, 50]])
    plain["stock"]["material"], plain["features"][0]["depth"] = "6061", 3
    q = api.solve(plain)
    assert q["ok"] and {j["tool"] for j in q["jobs"]} == {"201"}      # no gap: still the faster one


def test_a_small_gap_also_picks_the_cutter_that_enters_it():
    """Too small to refuse a job over when only the big cutter is there, but no reason to skip it when one fits."""
    notch = [[10, 10], [90, 10], [90, 50], [52, 50], [52, 45], [48, 45], [48, 50], [10, 50]]
    j = _job(["201", "102"], poly=notch)
    j["stock"]["material"], j["features"][0]["depth"] = "6061", 3
    p = api.solve(j)
    assert p["ok"] and {q["tool"] for q in p["jobs"]} == {"102"}


def test_a_gap_no_cutter_enters_is_refused_with_the_place():
    p = api.solve(_job(["201"]))
    assert not p["ok"]
    assert "narrower than the 6.350 mm tool" in str(p) and "smaller" in str(p)


def test_corners_are_not_gaps():
    r = SP.from_dict(_job(["201"], poly=[[10, 10], [90, 10], [90, 50], [50, 50], [50, 30], [10, 30]])).features[0]
    star = SP.from_dict(_job(["201"], kind="pocket", poly=[[10, 10], [90, 10], [50, 60]])).features[0]
    assert kinds.gaps_left(r, TOOLS["201"]) == []
    assert kinds.gap_refusal(star, TOOLS["201"]) is None


@pytest.mark.parametrize("past,ok", [(0, True), (6, True), (30, False)])
def test_an_open_edge_runs_past_the_stock_but_a_typo_does_not(past, ok):
    from shapely.geometry import box
    from cam.jobs import Job
    st, t = geom.Stock(60, 60, 6), TOOLS["201"]
    job = Job("o", st, t)
    job.ops.append(ops.pocket("rabbet", box(40, 5, 60 + past, 55), t, 1.0))
    assert dfm.check(job).ok is ok


def test_open_edge_on_the_part_step():
    add = {"op": "add", "kind": "pocket", "depth": 2}
    F.apply(_doc(), {**add, "rect": [60, -7, 87, 67]})
    for bad in ([60, 10, 110, 50], [81, 10, 90, 50]):
        with pytest.raises(F.FeatureError, match="off the part"):
            F.apply(_doc(), {**add, "rect": bad})


@pytest.mark.parametrize("edit", [{"kind": "hole", "x": 20, "y": 20, "dia": 5, "thread": "M6"}, {"kind": "profile", "rect": [1, 1, 9, 9], "tabs": 2},
                                  {"kind": "pocket", "rect": [1, 1, 9, 9], "depth": 1, "rotation": 45}])
def test_what_would_not_be_cut_is_refused(edit):
    with pytest.raises(F.FeatureError, match="would not be cut"):
        F.apply(_doc(), {"op": "add", **edit})


def test_a_v_cut_under_a_faced_top_is_warned_about():
    j = {"name": "f", "stock": {"x": 60, "y": 40, "z": 10, "material": "mdf"}, "tools": ["201", "301"],
         "features": [{"id": "top", "kind": "face", "geometry": {"rect": [5, 5, 55, 35]}, "depth": 1, "intent": {"tolerance_mm": 0.3}},
                      {"id": "v", "kind": "vcarve", "geometry": {"rect": [20, 15, 32, 24]}, "depth": 1.5, "intent": {"tolerance_mm": 0.3}}]}
    w = [x for x in api.solve(j)["warnings"] if x.startswith("v:")]
    assert len(w) == 1 and "0.50 mm" in w[0] and "add 1 mm" in w[0]
    j["features"] = j["features"][1:]
    assert not [x for x in api.solve(j)["warnings"] if x.startswith("v:")]


def test_g187_is_not_called_g18():
    from cam import gcode
    with pytest.raises(gcode.GcodeRefused, match=r"G187 is"):
        gcode.parse("G90\nG187 P1\n")
    with pytest.raises(gcode.GcodeRefused, match=r"G18 is"):
        gcode.parse("G90\nG18\n")


def test_an_o_ring_groove_keeps_its_boss():
    b3d = pytest.importorskip("build123d")
    import tempfile
    import pathlib
    from studioapi import stepimport
    with b3d.BuildPart() as p:
        b3d.Box(60, 60, 10)
        with b3d.BuildSketch(p.faces().sort_by(b3d.Axis.Z)[-1]):
            b3d.Circle(20)
            b3d.Circle(10, mode=b3d.Mode.SUBTRACT)
        b3d.extrude(amount=-3, mode=b3d.Mode.SUBTRACT)
    f = pathlib.Path(tempfile.mkdtemp()) / "ring.step"
    b3d.export_step(p.part, str(f))
    d = stepimport.step_to_draft(base64.b64encode(f.read_bytes()).decode(), "ring.step")["draft"]
    out = str(d)
    assert "islands" in out, out[:400]
