"""Hunt round (cam batch): a beginner's first part plans with the defaults on the machine at hand,
and "loosen" knows the tolerance that would hold.

    uv run pytest -q test_cam_fixes.py
"""
from __future__ import annotations

import copy

import pytest

from intent import model as M, optimize, spec as SP
from intent.profile import seed_shapeoko_4xl
from studioapi import draft as D, features as F

ROUTER_FLOOR = 0.0515  # the Shapeoko preset's floor with typical values (studioapi/library)


def _doc():
    d = {"machine": "m", "setups": [{"features": [], "stock": {"z": 6}}], "job": {}}
    return D.apply(d, {"thickness": 6, "outline": {"rect": [80, 50]}}, ROUTER_FLOOR)


@pytest.mark.parametrize("want, floor, got", [
    ("fit", None, "fit"), ("fit", 0.005, "fit"), ("fit", 0.015, "tolerance"), ("fit", ROUTER_FLOOR, "tolerance"),
    ("tolerance", 0.025, "tolerance"), ("tolerance", ROUTER_FLOOR, "tolerance"), ("dontcare", 1.0, "dontcare"),
    ("cosmetic", ROUTER_FLOOR, "cosmetic"),
])
def test_default_matters_is_one_the_machine_can_plan(want, floor, got):
    assert D.plannable(want, floor) == got


def test_new_features_on_a_router_default_to_a_plannable_tolerance():
    doc = _doc()
    for edit in ({"op": "add", "kind": "hole", "x": 20, "y": 20, "dia": 6},
                 {"op": "add", "kind": "pocket", "rect": [30, 10, 50, 30], "depth": 2},
                 {"op": "add", "kind": "slot", "a": [10, 40], "b": [40, 40], "depth": 2}):
        doc, f = F.apply(doc, edit, floor_mm=ROUTER_FLOOR)
        assert f["intent"]["tolerance_mm"] > 2 * ROUTER_FLOOR - 1e-9, f
    # an explicit mark still sets what the person asked for
    doc, f = F.apply(doc, {"op": "mark", "id": f["id"], "matters": "fit"}, floor_mm=ROUTER_FLOOR)
    assert f["matters"] == "fit" and f["intent"]["tolerance_mm"] == 0.02
    # a draft's holes too, unless the draft says
    _, fs, _ = D.build({"thickness": 6, "holes": [{"x": 1, "y": 1, "dia": 3}, {"x": 5, "y": 5, "dia": 3, "matters": "fit"}]},
                       ROUTER_FLOOR)
    assert [f["matters"] for f in fs] == ["tolerance", "fit"]
    assert fs[0]["intent"]["tolerance_mm"] == pytest.approx(0.11)   # opened to twice the floor, as a mark does


def test_imported_sizes_stay_measured_on_a_router():
    """UX inventory G42: every default fell to cosmetic on a router, so Check had nothing to measure.
    Holes, pockets, slots and the outline now default to a measured class the machine can plan."""
    _, fs, _ = D.build({"thickness": 6, "outline": {"polygon": [[0, 0], [80, 0], [80, 50], [0, 50]]},
                        "holes": [{"x": 10, "y": 10, "dia": 6}], "pockets": [{"rect": [30, 10, 50, 30], "depth": 2}],
                        "slots": [{"a": [10, 40], "b": [40, 40], "depth": 2}]}, ROUTER_FLOOR)
    assert {f["kind"]: f["matters"] for f in fs} == {"profile": "tolerance", "hole": "tolerance", "pocket": "tolerance", "slot": "tolerance"}
    assert all(f["intent"]["tolerance_mm"] * D.FLOOR_SHARE >= ROUTER_FLOOR for f in fs)
    # a machine that holds the class keeps it: holes are fits, the rest sizes at ±0.05 mm
    _, fs, _ = D.build({"thickness": 6, "outline": {"rect": [80, 50]}, "holes": [{"x": 10, "y": 10, "dia": 6}]}, 0.005)
    assert [(f["matters"], f["intent"]["tolerance_mm"]) for f in fs] == [("tolerance", 0.05), ("fit", 0.02)]


def _hole(tol):
    return SP.from_dict({"name": "t", "stock": {"x": 80, "y": 50, "z": 6, "material": "6061"}, "tools": ["102", "201"],
                         "features": [{"id": "h", "kind": "bore", "geometry": {"cx": 40, "cy": 25, "dia": 8}, "depth": 6,
                                       "intent": {"tolerance_mm": tol, "priority": "balanced"}}]})


def test_a_tolerance_under_the_floor_comes_back_with_the_tolerance_that_holds():
    prof = seed_shapeoko_4xl()
    floor = M.floor_mm(M.Machine.of(prof))
    tight = floor * 0.5
    fx = optimize.sweep(_hole(tight), prof)["features"]["h"]
    assert fx["feasible"] == 0
    hint = fx["tolerance_hint"]
    assert hint and hint["from_mm"] == pytest.approx(tight)
    assert hint["tolerance_mm"] > floor
    # it holds there, and 0.01 mm tighter it does not
    assert optimize.sweep(_hole(hint["tolerance_mm"]), prof)["features"]["h"]["feasible"] > 0
    assert optimize.sweep(_hole(round(hint["tolerance_mm"] - 0.01, 3)), prof)["features"]["h"]["feasible"] == 0


# ---- imports: islands stand, big drawings come in

def test_an_island_inside_a_pocket_is_left_standing():
    from shapely.geometry import LineString, Polygon
    from intent import solve as S
    island = [[45, 35], [65, 35], [65, 45], [45, 45]]
    _, fs, _ = D.build({"thickness": 6, "pockets": [{"polygon": [[20, 20], [100, 20], [100, 60], [20, 60]], "depth": 3,
                                                     "islands": [island]}]})
    g = fs[0]["geometry"]
    assert g["islands"] == [island]
    spec = SP.from_dict({"name": "t", "stock": {"x": 120, "y": 80, "z": 6, "material": "6061"}, "tools": ["102", "201"],
                         "features": [{"id": "p", "kind": "pocket", "geometry": g, "depth": 3,
                                       "intent": {"tolerance_mm": 0.2, "priority": "balanced"}}]})
    f = spec.features[0]
    assert f.area().area == pytest.approx(80 * 40 - 20 * 10, rel=1e-6)
    plan = S.solve(spec, seed_shapeoko_4xl())
    assert plan.ok, plan.errors
    r = S.TOOLS[plan.jobs[0].tool.key].r
    keep = Polygon(island).buffer(-1e-3)
    mv = plan.jobs[0].moves()
    cutting = [(a, b) for a, b in zip(mv, mv[1:]) if a[2] < 0 and b[2] < 0]
    assert cutting
    for a, b in cutting:
        seg = LineString([a[:2], b[:2]]) if a[:2] != b[:2] else LineString([a[:2], (a[0] + 1e-6, a[1])])
        assert not seg.buffer(r - 0.05).intersects(keep), (a, b)


def test_a_drilled_panel_with_thousands_of_holes_drafts_and_a_bigger_one_is_refused_plainly():
    holes = [{"x": 5 + i % 70 * 7, "y": 5 + i // 70 * 7, "dia": 3} for i in range(4900)]
    _, fs, _ = D.build({"thickness": 6, "outline": {"rect": [500, 500]}, "holes": holes})
    assert len(fs) == 4901
    with pytest.raises(D.DraftError, match=r"^this part has 5,001 holes: OtterCNC takes up to 5,000"):
        D.build({"thickness": 6, "holes": holes + holes[:101]})


@pytest.mark.parametrize("bad", [[[1, 2]], [["a", 1, 2, 3]], "x"])
def test_island_geometry_is_checked(bad):
    with pytest.raises(SP.SpecError, match="islands"):
        SP.from_dict({"name": "t", "stock": {"x": 50, "y": 50, "z": 6}, "tools": ["102"],
                      "features": [{"id": "p", "kind": "pocket", "geometry": {"rect": [5, 5, 40, 40], "islands": bad},
                                    "depth": 2}]})


# ---- text with accented and composite glyphs

@pytest.mark.parametrize("s", ["café", "Ø½ 25°C …", "ñÅ"])
def test_accented_and_composite_letters_are_cut(s):
    from cam import geom
    g = geom.text(s, 6.0)
    assert g.is_valid and g.area > 0
    if s == "café":  # the accent is there: é covers more than e, and reaches above the x-height
        assert geom.text("é", 6.0).area > geom.text("e", 6.0).area * 1.05
        assert geom.text("é", 6.0).bounds[3] > geom.text("e", 6.0).bounds[3] + 1.0


def test_text_with_an_accent_plans():
    from intent import solve as S
    spec = SP.from_dict({"name": "t", "stock": {"x": 80, "y": 50, "z": 6, "material": "6061"}, "tools": ["102", "501"],
                         "features": [{"id": "t", "kind": "engrave", "depth": 0.3,
                                       "geometry": {"text": "café", "cap_height": 8, "x": 10, "y": 20},
                                       "intent": {"tolerance_mm": 0.2, "priority": "balanced"}}]})
    plan = S.solve(spec, seed_shapeoko_4xl())
    assert plan.ok, plan.errors


def test_a_letter_the_font_lacks_is_named():
    from cam import geom
    with pytest.raises(ValueError, match="no letter for '日'"):
        geom.text("a日", 6.0)


# ---- a feature off the part, and the machine's travel

def test_a_feature_off_the_part_is_refused_not_grown_into_the_blank():
    doc = _doc()
    with pytest.raises(F.FeatureError, match=r"^Hole1 is off the part: it reaches X 1997 to 2003"):
        F.apply(doc, {"op": "add", "kind": "hole", "x": 2000, "y": 20, "dia": 6})
    doc, h = F.apply(doc, {"op": "add", "kind": "hole", "x": 20, "y": 20, "dia": 6})
    with pytest.raises(F.FeatureError, match="off the part"):
        F.apply(doc, {"op": "update", "id": h["id"], "x": 2000})
    with pytest.raises(F.FeatureError, match="off the part"):  # long text running past the edge
        F.apply(doc, {"op": "add", "kind": "text", "text": "A long line of text", "x": 2, "y": 20, "height": 8})
    outline = next(f for f in doc["setups"][0]["features"] if f["kind"] == "profile")
    with pytest.raises(F.FeatureError, match="Hole1 is off the part"):  # shrinking the outline past a hole
        F.apply(doc, {"op": "update", "id": outline["id"], "rect": [0, 0, 10, 10]})
    with pytest.raises(D.DraftError, match="off the part"):
        D.build({"thickness": 6, "outline": {"rect": [80, 50]}, "holes": [{"x": 2000, "y": 10, "dia": 6}]})


def test_a_part_longer_than_the_machine_travel_gets_a_plain_refusal():
    from intent import solve as S
    prof = seed_shapeoko_4xl()
    spec = SP.from_dict({"name": "t", "stock": {"x": 2013, "y": 60, "z": 6, "material": "6061"}, "tools": ["201"],
                         "features": [{"id": "p", "kind": "pocket", "geometry": {"rect": [10, 10, 40, 30]}, "depth": 2,
                                       "intent": {"tolerance_mm": 0.2}}]})
    plan = S.solve(spec, prof)
    assert not plan.ok and not plan.jobs
    assert plan.errors[0].startswith("The blank is 2013.0 mm long (X), more than this machine's 865 mm of travel")
    assert plan.no_plan[0]["reason"] == "travel"
    # within travel: plans
    ok = SP.from_dict({**SP.to_dict(spec), "stock": {"x": 80, "y": 60, "z": 6, "material": "6061"}})
    assert S.solve(ok, prof).ok


# ---- STEP that is not 2.5D

def _step_b64(make):
    import base64
    import tempfile
    from pathlib import Path
    bd = pytest.importorskip("build123d")
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "x.step"
        bd.export_step(make(bd), str(p))
        return base64.b64encode(p.read_bytes()).decode()


def test_a_sphere_step_is_not_a_part():
    from studioapi.stepimport import StepError, step_to_draft
    with pytest.raises(StepError, match=r"^ball.step is not a 2.5D part: it has no flat top or bottom"):
        step_to_draft(_step_b64(lambda bd: bd.Sphere(20)), "ball.step")
    # a plate with a hole still comes in
    r = step_to_draft(_step_b64(lambda bd: bd.Box(40, 30, 6) - bd.Cylinder(3, 6)), "plate.step")
    assert r["draft"]["thickness"] == pytest.approx(6) and r["draft"]["holes"]
    assert "material" not in r["draft"]  # nobody picked one: the job keeps its own (round 2)


# ---- strategy numbers a machinist believes

def _plate(mat, pri, tools=("102", "201")):
    return SP.from_dict({"name": "t", "stock": {"x": 90, "y": 60, "z": 6, "material": mat}, "tools": list(tools),
                         "features": [{"id": "outline", "kind": "profile", "geometry": {"rect": [5, 5, 85, 55]}, "depth": 6,
                                       "options": {"side": "outside", "tabs": {"count": 4, "width": 6, "height": 1.5}},
                                       "intent": {"tolerance_mm": 0.2, "priority": pri}},
                                      {"id": "pocket", "kind": "pocket", "geometry": {"rect": [33, 22.5, 57, 37.5]},
                                       "depth": 2, "intent": {"tolerance_mm": 0.2, "priority": pri}}]})


@pytest.mark.parametrize("mat", ["copper c110", "bronze 932", "1018 steel", "6061", "acrylic"])
def test_balanced_keeps_its_margin_where_the_wall_feed_is_set_by_deflection(mat):
    from intent.spec import BALANCED_MARGIN
    rep = optimize.sweep(_plate(mat, "balanced"), seed_shapeoko_4xl())
    for fid, fx in rep["features"].items():
        c = fx["chosen"]
        assert c, (mat, fid, fx["rejected"])
        assert c["pred_error_mm"] <= (1 - BALANCED_MARGIN) * 0.2 + 1e-9, (mat, fid, c)


def test_safest_is_a_plan_per_material_not_one_fixed_time():
    prof = seed_shapeoko_4xl()
    times = {m: optimize.sweep(_plate(m, "accuracy"), prof)["predicted_time_s"] for m in ("6061", "hard maple", "acrylic")}
    assert len(set(times.values())) == 3, times
    # Safest is the fastest plan whose error is within 5 % of the tolerance of the least error there is
    sp = _plate("hard maple", "accuracy")
    g = optimize._feature_grid(sp.features[0], sp, M.Machine.of(prof))
    c = optimize.sweep(sp, prof)["features"]["outline"]["chosen"]
    ok = g["ok"] & (g["tool"] == c["tool"])  # one tool per job: the sweep chose among this tool's rows
    e_min = g["err"][ok].min()
    band = ok & (g["err"] <= e_min + optimize.SAFEST_BAND * 0.2 + 1e-12)
    assert c["pred_error_mm"] <= e_min + optimize.SAFEST_BAND * 0.2 + 1e-4
    assert c["time_s"] == pytest.approx(g["time"][band].min(), abs=0.2)


def test_free_machining_12l14_plans_wherever_1018_does_and_no_slower():
    prof = seed_shapeoko_4xl()
    for pri in ("time", "balanced", "accuracy"):
        a, b = optimize.sweep(_plate("12l14 steel", pri), prof), optimize.sweep(_plate("1018 steel", pri), prof)
        assert b["feasible"] and a["feasible"], (pri, a["features"]["outline"]["rejected"])
        assert a["predicted_time_s"] <= b["predicted_time_s"] + 1e-6, pri
    assert SP.MATERIALS["12l14 steel"].vc_max >= SP.MATERIALS["1018 steel"].vc_max


# ---- Write and load: the ramp check's heightmap sweep is exact and fast

def test_flat_sweep_matches_dense_stamping():
    import math
    import numpy as np
    from cam import geom
    from cam import stocksim as SS
    rng = np.random.default_rng(7)
    st = geom.Stock(40, 30, 6, "6061")
    r = 1.5875
    moves = [(5.0, 5.0, 1.0)]
    for _ in range(40):
        moves.append((float(rng.uniform(0, 40)), float(rng.uniform(0, 30)), float(rng.uniform(-3, 0.5))))
    fast = SS.Heightmap(st)
    slow = SS.Heightmap(st)
    flat = slow.h.ravel()
    for a, b in zip(moves, moves[1:]):
        fast.sweep_flat(a, b, r)
        L = max(math.dist(a[:2], b[:2]), abs(a[2] - b[2]))
        for t in np.linspace(0, 1, max(2, int(L / 0.002))):
            x, y, z = (a[i] + (b[i] - a[i]) * t for i in range(3))
            if z < 0:
                idx, _ = slow._cells(x, y, r)
                flat[idx] = np.minimum(flat[idx], z)
    X, Y = np.meshgrid(fast.cx, fast.cy, indexing="ij")
    # cells right on the edge of the swept disc can go either way by sampling; elsewhere they agree
    edge = np.zeros_like(X, dtype=bool)
    for a, b in zip(moves, moves[1:]):
        dx, dy = b[0] - a[0], b[1] - a[1]
        L2 = dx * dx + dy * dy or 1e-18
        t = np.clip(((X - a[0]) * dx + (Y - a[1]) * dy) / L2, 0, 1)
        d = np.hypot(X - a[0] - t * dx, Y - a[1] - t * dy)
        edge |= np.abs(d - r) < 0.01
    ok = np.isfinite(fast.h) & ~edge
    assert np.abs(fast.h[ok] - slow.h[ok]).max() < 0.01


def test_ramp_check_catches_plunges_after_the_fast_sweep():
    from cam import geom
    from cam import stocksim as SS
    from cam.tools import TOOLS
    st = geom.Stock(40, 30, 6, "6061")
    t = TOOLS["102"]
    # slot along Y at depth 1, then plunge straight down inside the slot (air: fine) and outside it (material)
    path = [(10, 5, 2, 2000), (10, 5, 0, 500)] + [(10, 5 + k * 0.5, -k * 0.5 * 0.05, 300) for k in range(1, 41)]
    path += [(10, 25, -1, 300), (10, 5, -1, 300), (10, 15, 2, 2000), (10, 15, -1, 100), (10, 15, 2, 2000), (30, 15, 2, 2000), (30, 15, -1, 100)]
    bad, _ = SS.check(path, t, st)
    assert [round(e.x) for e in bad] == [30], bad


def test_a_damaged_step_says_so_not_no_thickness():
    """Round 2, m8: a cut-short STEP file came back as "the part has no thickness"."""
    import base64
    from studioapi.stepimport import StepError, step_to_draft
    b64 = lambda t: base64.b64encode(t).decode()  # noqa: E731
    with pytest.raises(StepError, match="cut short or damaged"):
        step_to_draft(b64(b"ISO-10303-21;\nHEADER;\nbroken\n"), "corrupt.step")
    with pytest.raises(StepError, match="is not a STEP file"):
        step_to_draft(b64(b"solid x\nendsolid\n"), "x.step")
