"""Jobs that design their own workholding: STEP read from every side into setups
(studioapi/stepimport.py), the soft jaws or fixture plate for each setup after the first
(intent/fixture.py), the stack that keeps every cut out of them (intent/stack.py), and the shaft
support locating block end to end (import -> setups -> fixtures -> plans).

    uv run --extra step pytest -q -p no:cacheprovider test_fixture.py
"""
from __future__ import annotations

import base64
import json
import math
from dataclasses import replace
from pathlib import Path

import pytest

from intent import fixture as FX, model as M, profile as P, solve as S, spec as SP, stack as STK
from studioapi.draft import apply as draft_apply
from studioapi.features import FeatureError, apply as feature_apply

REF = Path(__file__).resolve().parent.parent / "reference-parts" / "shaft_support"
LIB = Path(__file__).resolve().parent / "studioapi" / "library" / "haas-vf-2.json"
ROUTER = P.seed_shapeoko_4xl()


def _haas(tmp: Path) -> P.Profile:
    """The Haas VF-2 as Studio adds it from the library: the preset plus the servo-VMC values
    (studioapi add_machine, learn.haas_learn.vmc_typical)."""
    from learn import haas_learn as HL
    prof = json.loads(LIB.read_text())["profile"]
    prof["params"] = {**prof["params"], **HL.vmc_typical("VF-2", date="2026-12-22")}
    (tmp / "haas-vf-2").mkdir(parents=True, exist_ok=True)
    (tmp / "haas-vf-2" / "profile.json").write_text(json.dumps(prof))
    return P.load("haas-vf-2", tmp)


def _floor(p: P.Profile) -> float:
    return M.floor_mm(M.Machine.of(p))


def _step(name: str) -> dict:
    pytest.importorskip("build123d")
    from studioapi.stepimport import step_to_draft
    return step_to_draft(base64.b64encode((REF / f"{name}.step").read_bytes()).decode(), f"{name}.step")


def _step_of(make) -> dict:
    bd = pytest.importorskip("build123d")
    import tempfile
    from studioapi.stepimport import step_to_draft
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "x.step"
        bd.export_step(make(bd), str(p))
        return step_to_draft(base64.b64encode(p.read_bytes()).decode(), "x.step")


def _doc(machine: str) -> dict:
    return {"version": 1, "name": "lb", "machine": machine, "units": "mm",
            "setups": [{"id": "s1", "name": "Setup1", "machine": machine, "op": "milling",
                        "stock": {"mode": "fixed", "x": 120, "y": 60, "z": 12, "material": "6061"},
                        "features": [], "post": {"program": "1001", "wcs": "G54"}, "tools": ["102", "201"],
                        "heights": {"clearance": 5, "retract": 2}, "stack": {"version": 1, "under": "auto"}}],
            "design": {"sketches": [], "regions": [], "history": []}, "job": {"material": "6061"}}


@pytest.fixture(scope="module")
def block():
    return _step("locating_block")


def _marked(doc: dict, floor: float, outline_tol: float = 0.03, later: str = "cosmetic") -> dict:
    """What the locating block's function asks, as the person marks it: the outline (the faces the
    later setups are held by) to outline_tol, setup 1's holes "tolerance", the later setups' `later`."""
    for k, s in enumerate(list(doc["setups"])):
        if s.get("role") == "fixture":   # designed from the part: a mark on it is refused
            continue
        for f in s["features"]:
            m = "tolerance" if f["kind"] == "profile" or k == 0 else later
            extra = {"tolerance_mm": outline_tol} if f["kind"] == "profile" else {}
            doc, _ = feature_apply(doc, {"op": "mark", "id": f["id"], "matters": m, "setup": s["id"], **extra}, floor_mm=floor)
    return doc


# ---------------------------------------------------------------- STEP into setups

def test_the_locating_block_needs_three_setups_each_in_its_own_frame(block):
    sets = block["setups"]
    assert [s["up"] for s in sets] == ["+X", "+Z", "-Z"]
    assert block["unreached"] == [] and block["overcut_mm3"] == 0.0
    s1, s2, s3 = sets
    # inner face up (+X): the 22 bore 6.8 deep, the 16 shoulder through, two M3 (2.5 mm) 8 deep; the outline
    assert s1["thickness"] == pytest.approx(16) and "outline" in s1
    holes1 = sorted((h["dia"], h["depth"]) for h in s1["holes"])
    assert holes1 == [(2.5, 8.0), (2.5, 8.0), (16.0, 16.0), (22.0, 6.8)]
    # top up (+Z): the two M5 counterbores 10 x 5.5 and the 5.5 holes through, in the same setup (concentric)
    assert sorted((h["dia"], h["depth"]) for h in s2["holes"]) == [(5.5, 42.0), (5.5, 42.0), (10.0, 5.5), (10.0, 5.5)]
    # bottom up (-Z): the two 6 mm dowel holes 8 deep
    assert sorted((h["dia"], h["depth"]) for h in s3["holes"]) == [(6.0, 8.0), (6.0, 8.0)]
    assert "outline" not in s2 and "outline" not in s3
    # setup 3's frame is setup 2's turned over about X: the same M5 hole, Y mirrored in the 50 mm block
    assert {(h["x"], h["y"]) for h in s3["held"]["holes"]} == {(8.0, 44.0), (8.0, 6.0)}
    assert all(h["dia"] == 5.5 and h["setup"] == 2 for h in s3["held"]["holes"])
    assert s2["held"]["x"] == pytest.approx(16) and s2["held"]["y"] == pytest.approx(50) and s2["held"]["z"] == pytest.approx(42)
    # the first setup's draft carries the later ones (the draft route makes them setups)
    assert [d["up"] for d in block["draft"]["setups"]] == ["+Z", "-Z"]


@pytest.mark.parametrize("name, holes", [("cover", 3), ("base", 8)])
def test_plates_stay_one_setup(name, holes):
    r = _step(name)
    assert len(r["setups"]) == 1 and "setups" not in r["draft"]
    assert r["draft"]["up"] == "+Z" and len(r["draft"]["holes"]) == holes and "outline" in r["draft"]
    assert r["unreached"] == [] and r["overcut_mm3"] == 0.0


def test_an_undercut_is_named_not_dropped():
    # a 4 mm hole from the top opens into a 12 mm cavity closed at the bottom: no side reaches the cavity
    r = _step_of(lambda bd: bd.Box(40, 40, 10, align=(bd.Align.MIN,) * 3)
                 - bd.Pos(20, 20, 5) * bd.Cylinder(2, 5, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
                 - bd.Pos(20, 20, 3) * bd.Cylinder(6, 2, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN)))
    assert len(r["unreached"]) == 1
    u = r["unreached"][0]
    assert u["volume_mm3"] == pytest.approx(math.pi * 36 * 2, rel=0.05)
    assert u["at"][2] == pytest.approx(4, abs=0.1) and "3-axis machine" in u["text"]
    assert any("not reached from any side" in s for s in r["skipped"])
    assert [(h["dia"], h["depth"]) for h in r["draft"]["holes"]] == [(4.0, 5.0)]  # the hole that is reached


def test_the_draft_route_makes_the_later_setups(block):
    d = draft_apply(_doc("haas-vf-2"), {**block["draft"], "material": "6061"})
    assert [s["name"] for s in d["setups"]] == ["Setup 1 (right face up)", "Setup 2 (top face up)", "Setup 3 (bottom face up)"]
    s2 = d["setups"][1]
    assert s2["role"] == "part" and s2["stock"] == {**d["setups"][0]["stock"], "mode": "fixed", "x": 16.0, "y": 50.0,
                                                    "z": 42.0, "sides": 0, "top": 0, "bottom": 0}
    # imported again as a one-setup part, the later setups go
    one = draft_apply(d, {"thickness": 6, "outline": {"rect": [40, 30]}})
    assert len(one["setups"]) == 1 and "up" not in one["setups"][0]


# ---------------------------------------------------------------- the fixture design

def test_soft_jaws_on_a_mill_from_the_setup_and_the_machine(block, tmp_path):
    haas = _haas(tmp_path)
    fl = _floor(haas)
    d = _marked(draft_apply(_doc(haas.id), {**block["draft"], "material": "6061"}), fl)
    out, notes = FX.design(d, "mill", fl)
    assert notes == []
    roles = [s.get("role") for s in out["setups"]]
    assert roles == [None, "fixture", "part", "fixture", "part"]
    jaws, s2 = out["setups"][1], out["setups"][2]
    assert jaws["serves"] == s2["id"] and s2["fixture"]["setup"] == jaws["id"]
    grip = FX.GRIP_MAX_MM  # 42 mm tall: the full 0.250 in grip
    ledge = FX.LEDGE_MM
    c = max(FX.CLEAR_MIN_MM, 0.03 + max(2 * fl, FX.CLEAR_MIN_MM))
    assert s2["fixture"]["clearance"]["clearance_mm"] == pytest.approx(c, abs=1e-4)
    assert jaws["stock"] == {"mode": "fixed", "x": 152.4, "y": pytest.approx(2 * 38.1 + 50 - 2 * ledge), "z": 50.8,
                             "material": "6061", "sides": 0, "top": 0, "bottom": 0}
    (pk,) = jaws["features"]
    assert pk["kind"] == "pocket" and pk["depth"] == pytest.approx(grip)
    from shapely.geometry import Polygon, box
    poly = Polygon(pk["geometry"]["polygon"])
    ox, oy = (152.4 - 16) / 2, 38.1 - ledge
    part = box(ox, oy, ox + 16, oy + 50)
    assert poly.contains(part) and poly.buffer(-c + 1e-3).within(poly)
    assert not poly.contains(part.buffer(c + 1e-3, join_style="mitre"))  # no more than the clearance on the flats
    st = s2["stack"]
    assert st["hold"] == "vise" and st["under"] == "parallels" and st["above_jaws_mm"] == pytest.approx(42 - grip)
    # the ledges as the part can lie on them: c either way in the pocket
    assert [(p["y0"], p["y1"]) for p in st["parallels"]] == [(0.0, pytest.approx(ledge + c, abs=1e-4)),
                                                             (pytest.approx(50 - ledge - c, abs=1e-4), 50.0)]
    assert st["fixture"]["kind"] == "softjaws" and st["fixture"]["top_mm"] == pytest.approx(42 - grip)
    assert STK.from_dict(st, s2["stock"]).fixture is not None
    srcs = " ".join(x["source"] for x in s2["fixture"]["lines"])
    assert "haastooling.com/p/05-0029" in srcs and "making_soft_jaws" in srcs
    assert not any(ch in json.dumps(s2["fixture"]) for ch in "–—")
    # the dowel holes keep their fit as size and get ISO 2768-m as position: 50 mm faces, ±0.3 mm
    s3 = out["setups"][4]
    assert {f["intent"]["position_mm"] for f in s3["features"]} == {0.3}
    cl = s3["fixture"]["clearance"]
    assert cl["locate_mm"] == pytest.approx(max(2 * fl, FX.CLEAR_MIN_MM) + fl, abs=1e-4)
    # the person picks soft steel: the same jaws in Haas 05-0026's 1018
    steel, _ = feature_apply(out, {"op": "hold", "setup": s2["id"], "pick": "steel"})
    again, _ = FX.design(steel, "mill", fl)
    assert again["setups"][1]["stock"]["material"] == "1018 steel"
    assert "haastooling.com/p/05-0026" in " ".join(x["source"] for x in again["setups"][2]["fixture"]["lines"])
    assert [o["value"] for o in again["setups"][2]["fixture"]["options"]] == ["aluminium", "steel"]


def test_a_fixture_plate_on_a_router_screws_through_holes_already_cut(block):
    fl = _floor(ROUTER)
    d = _marked(draft_apply(_doc("shapeoko-4xl"), {**block["draft"], "material": "6061"}), fl)
    out, notes = FX.design(d, "router", fl)
    assert notes == []
    plate2, s2, plate3, s3 = out["setups"][1:]
    # setup 2 has no through hole along its Z from setup 1: two Pitbull clamps outside the part
    assert plate2["stock"]["material"] == "6061" and s2["stack"]["hold"] == "clamps"
    assert plate2["stock"]["z"] == math.ceil(2 * FX.GRIP_MAX_MM + 12)
    clamps = [a for a in s2["stack"]["around"] if a["kind"] == "clamp"]
    assert clamps == [{"kind": "clamp", "rect": [16.0, 15.475, 35.05, 34.525]},
                      {"kind": "clamp", "rect": [-1.525, 50.0, 17.525, 69.05]}]
    m6 = [f for f in plate2["features"] if f["name"].startswith("Tap drill M6")]
    assert [round(f["geometry"]["cx"] - FX.BORDER_MM, 3) for f in m6] == [16 + 7.62, 8.0]
    assert all(f["geometry"]["dia"] == 5.0 for f in m6)
    assert "PITBULL-INST-0426" in " ".join(x["source"] for x in s2["fixture"]["lines"])
    # the person can still pick tape: an MDF plate
    taped, _ = feature_apply(out, {"op": "hold", "setup": s2["id"], "pick": "tape"})
    tout, _ = FX.design(taped, "router", fl)
    assert tout["setups"][1]["stock"]["material"] == "mdf" and tout["setups"][2]["stack"]["hold"] == "tape"
    assert tout["setups"][1]["stock"]["z"] == math.ceil(2 * FX.GRIP_MAX_MM)
    # screws cannot be picked where there are no holes to screw through: the first that can is used
    screws, _ = feature_apply(out, {"op": "hold", "setup": s2["id"], "pick": "screws"})
    assert FX.design(screws, "router", fl)[0]["setups"][2]["stack"]["hold"] == "clamps"
    # setup 3 stands on its top face: the two M5 clearance holes from setup 2 take M5 screws into the plate
    assert plate3["stock"]["material"] == "6061" and s3["stack"]["hold"] == "screws"
    taps = [f for f in plate3["features"] if f["kind"] == "hole"]
    assert [f["geometry"]["dia"] for f in taps] == [4.2, 4.2]
    assert all(f["depth"] == pytest.approx(FX.GRIP_MAX_MM + 2 * 5) for f in taps)
    assert plate3["stock"]["z"] == math.ceil(FX.GRIP_MAX_MM + 10 + FX.GRIP_MAX_MM)
    heads = [a for a in s3["stack"]["around"] if a["kind"] == "screw"]
    assert len(heads) == 2 and all(a["rect"][2] - a["rect"][0] == pytest.approx(8.5) for a in heads)
    assert s3["stack"]["under"] == "plate" and s3["stack"]["layer"]["thickness_mm"] == plate3["stock"]["z"]
    assert {(round(t["geometry"]["cx"] - FX.BORDER_MM, 3), round(t["geometry"]["cy"] - FX.BORDER_MM, 3)) for t in taps} == {(8.0, 44.0), (8.0, 6.0)}


def test_as_imported_the_block_is_held_and_a_position_it_cannot_hold_is_refused(block, tmp_path):
    haas = _haas(tmp_path)
    fl = _floor(haas)
    # as imported: sizes as before (the outline don't care ±0.2, the holes fits ±0.02), positions ISO 2768-m
    d = draft_apply(_doc(haas.id), {**block["draft"], "material": "6061"})
    s3 = d["setups"][2]
    assert {f["matters"] for f in s3["features"]} == {"fit"}
    assert {(f["intent"]["tolerance_mm"], f["intent"]["position_mm"]) for f in s3["features"]} == {(0.02, 0.3)}
    assert all("position_mm" not in f["intent"] for f in d["setups"][0]["features"])
    out, notes = FX.design(d, "mill", fl)
    assert notes == []
    assert [s.get("role") for s in out["setups"]] == [None, "fixture", "part", "fixture", "part"]
    # a dowel hole that must sit within ±0.01 mm of the held faces: refused, naming it and by how much
    dow = out["setups"][4]["features"][0]
    tight, _ = feature_apply(out, {"op": "mark", "id": dow["id"], "setup": out["setups"][4]["id"], "position_mm": 0.01})
    assert tight["setups"][4]["features"][0]["intent"]["tolerance_mm"] == 0.02  # the size is kept
    out2, notes = FX.design(tight, "mill", fl)
    loc = max(2 * fl, FX.CLEAR_MIN_MM) + fl
    why = out2["setups"][-1]["fixture"]["refused"]
    assert f"{dow['name']} must sit within ±0.01 mm" in why and f"{loc - 0.01:.3f} mm more than {dow['name']} allows" in why
    assert notes == [why]
    # a part too short to grip
    s = {**out["setups"][2], "held": {**out["setups"][2]["held"], "z": 4.0}}
    with pytest.raises(FX.FixtureRefused, match="too little to hold"):
        FX.design_one(s, out["setups"][0], "mill", fl)


def test_position_default_is_iso_2768_m():
    assert [FX.position_default(x, 1) for x in (2, 5, 16, 50, 200, 900, 1500, 3000, 9000)] == \
        [0.1, 0.1, 0.2, 0.3, 0.5, 0.8, 1.2, 2.0, 2.0]


def test_a_one_setup_job_is_unchanged():
    d = _doc("shapeoko-4xl")
    assert FX.design(d, "router", 0.02) == (d, [])


def test_a_redesign_keeps_an_unchanged_fixture_and_its_plan(block, tmp_path):
    haas = _haas(tmp_path)
    fl = _floor(haas)
    d = _marked(draft_apply(_doc(haas.id), {**block["draft"], "material": "6061"}), fl)
    out, _ = FX.design(d, "mill", fl)
    fx = out["setups"][1]
    out["job"]["per_setup"][fx["id"]]["plan"] = {"alt": "balanced", "ok": True}
    # as Studio saves it back: normalizeDoc adds stock keys and changes their order
    out["setups"][1]["stock"] = {"sides": 0, "top": 0, "bottom": 0, **out["setups"][1]["stock"]}
    out["setups"][1]["features"] = [{"heights": {"clearance": None}, **f} for f in fx["features"]]
    fx = out["setups"][1]
    again, _ = FX.design(out, "mill", fl)
    assert again["setups"][1]["features"] == fx["features"]
    assert again["job"]["per_setup"][fx["id"]]["plan"]["ok"] and not again["job"]["per_setup"][fx["id"]].get("stale")
    # the outline tightened: the clearance changes, the fixture is stale, its pocket keeps its id
    tight = _marked(again, fl, outline_tol=0.026)
    moved, _ = FX.design(tight, "mill", fl)
    st = moved["job"]["per_setup"][fx["id"]]
    assert "plan" in st["stale"] and moved["setups"][1]["features"][0]["id"] == fx["features"][0]["id"]


def test_feature_edits_name_their_setup_and_a_fixture_is_not_edited(block, tmp_path):
    haas = _haas(tmp_path)
    fl = _floor(haas)
    d = _marked(draft_apply(_doc(haas.id), {**block["draft"], "material": "6061"}), fl)
    out, _ = FX.design(d, "mill", fl)
    s3 = out["setups"][4]
    e, f = feature_apply(out, {"op": "add", "kind": "hole", "x": 8, "y": 25, "dia": 3, "depth": 2, "setup": s3["id"]})
    assert f["name"] == "Hole3" and e["setups"][4]["features"][-1]["id"] == f["id"]
    assert "plan" in e["job"]["per_setup"][s3["id"]]["stale"] and e["job"].get("stale") == out["job"].get("stale")
    with pytest.raises(FeatureError, match="is a fixture"):
        feature_apply(out, {"op": "add", "kind": "hole", "x": 8, "y": 25, "dia": 3, "depth": 2, "setup": out["setups"][1]["id"]})


# ---------------------------------------------------------------- no cut enters the jaws or the plate

def test_a_cut_into_the_soft_jaws_is_refused(block, tmp_path):
    haas = _haas(tmp_path)
    fl = _floor(haas)
    d = _marked(draft_apply(_doc(haas.id), {**block["draft"], "material": "6061"}), fl)
    out, _ = FX.design(d, "mill", fl)
    # setup 3 as if the part were 12 mm tall here: it stands 6 mm in the jaws, their top 6 mm down
    s3 = {**out["setups"][4], "held": {**out["setups"][4]["held"], "z": 12.0}, "stock": {**out["setups"][4]["stock"], "z": 12.0}}
    _fx, stack, _rec = FX.design_one(s3, out["setups"][0], "mill", fl)
    assert stack["fixture"]["top_mm"] == pytest.approx(6.0)
    spec = FX.setup_spec({**s3, "stack": stack}, ["102"], haas.id)
    # a pocket past the part's left face, deeper than the jaws' top
    spec["features"] = [{"id": "past", "kind": "pocket", "geometry": {"rect": [-4, 15, 6, 35]}, "depth": 8.0,
                         "intent": {"tolerance_mm": 0.2}}]
    p = S.solve(SP.from_dict(spec), haas)
    assert any(e.startswith("past: cuts into the soft jaws") for e in p.errors), p.errors
    # the same pocket above the jaws' top is fine as far as the jaws go
    spec["features"][0]["depth"] = 5.0
    p = S.solve(SP.from_dict(spec), haas)
    assert not any("soft jaws" in e for e in p.errors), p.errors


def test_a_stack_without_a_fixture_reads_as_before():
    st = STK.from_dict({"under": "parallels", "parallels": [{"y0": 0, "y1": 3}], "hold": "vise"}, {"y": 50})
    assert st.fixture is None and "fixture" not in STK.to_dict(st)
    with pytest.raises(STK.StackError, match="stack.fixture is"):
        STK.from_dict({"fixture": {"kind": "glue"}}, {"y": 50})


# ---------------------------------------------------------------- end to end

@pytest.mark.parametrize("kind", ["mill", "router"])
def test_the_locating_block_end_to_end(block, tmp_path, kind):
    prof = _haas(tmp_path) if kind == "mill" else ROUTER
    fl = _floor(prof)
    d = _marked(draft_apply(_doc(prof.id), {**block["draft"], "material": "6061"}), fl)
    out, notes = FX.design(d, prof.kind, fl)
    assert notes == []
    plans = {}
    for s in out["setups"][1:]:  # setup 1 is the raw blank on the default stack, as any one-setup job
        plans[s["name"]] = p = S.solve(SP.from_dict(FX.setup_spec(s, ["201", "102", "112"], prof.id)), prof)
        # whatever the tool library cannot reach, no plan ever goes into the fixture, a ledge or a jaw
        assert not any(w in e for e in p.errors for w in ("soft jaws", "fixture plate", "over the parallel",
                                                           "vise jaw", "runs over screw")), (s["name"], p.errors)
    fx_names = [s["name"] for s in out["setups"] if s.get("role") == "fixture"]
    assert len(fx_names) == 2
    if kind == "mill":
        # both pairs of soft jaws plan, and so does the dowel setup held in them
        assert all(plans[n].ok for n in fx_names), {n: plans[n].errors for n in fx_names}
        assert plans["Setup 3 (bottom face up)"].ok
        # the M5 holes through setup 2 go 0.5 mm past the part between the ledges (stack "parallels")
        s2 = plans["Setup 2 (top face up)"]
        assert any("between the parallels" in line for line in s2.stack["lines"].values())
    else:
        # both aluminium plates plan their pockets and slots; their M6 and M5 tap drills (18.35 and 16.35 mm
        # deep) are longer than T102's 12.7 mm flute: the tool library's limit, said as such
        for n in fx_names:
            assert all("Tools and gauges" in e for e in plans[n].errors), plans[n].errors
        assert plans["Setup 3 (bottom face up)"].ok


# ---------------------------------------------------------------- over HTTP, as Studio does it

def test_the_draft_route_and_the_fixtures_route(block, tmp_path, monkeypatch):
    from agentapi.testing import req, sim_app_server
    monkeypatch.setenv("STUDIO_SETTINGS", str(tmp_path / "settings.json"))
    with sim_app_server(tmp_path) as (port, app):
        import shutil
        from learn import profile as LP
        app.machines_root = tmp_path / "machines"
        shutil.copytree(LP.MACHINES_ROOT, app.machines_root)
        assert req(port, "PUT", "/api/cam/docs/lb", {"doc": _doc("shapeoko-4xl")})[0] == 200
        code, r = req(port, "POST", "/api/jobs/lb/draft", {"draft": {**block["draft"], "material": "6061"}})
        assert code == 200, r
        code, env = req(port, "GET", "/api/cam/docs/lb")
        # as imported (fits on the later holes, positions ISO 2768-m): both fixtures designed
        assert [s.get("role") for s in env["doc"]["setups"]] == [None, "fixture", "part", "fixture", "part"]
        doc = env["doc"]
        # the person picks tape for setup 2: its plate is designed again
        code, r = req(port, "POST", "/api/jobs/lb/features", {"op": "hold", "setup": doc["setups"][2]["id"], "pick": "tape"})
        assert code == 200, r
        code, env = req(port, "GET", "/api/cam/docs/lb")
        assert env["doc"]["setups"][1]["stock"]["material"] == "mdf"
        # the person marks what matters; each edit names its setup, and the fixtures follow
        doc = env["doc"]
        for k, s in enumerate(x for x in doc["setups"] if x.get("role") != "fixture"):
            for f in s["features"]:
                body = {"op": "mark", "id": f["id"], "setup": s["id"],
                        "matters": "tolerance" if f["kind"] == "profile" or k == 0 else "cosmetic"}
                if f["kind"] == "profile":
                    body["tolerance_mm"] = 0.03
                assert req(port, "POST", "/api/jobs/lb/features", body)[0] == 200
        code, env = req(port, "GET", "/api/cam/docs/lb")
        assert [s.get("role") for s in env["doc"]["setups"]] == [None, "fixture", "part", "fixture", "part"]
        code, r = req(port, "POST", "/api/jobs/lb/fixtures", {})
        assert code == 200 and r["refused"] == [] and r["setups"] == 5
        assert req(port, "POST", "/api/jobs/nothing/fixtures", {})[0] == 404


# ---------------------------------------------------------------- security review 2026-12-23
def test_step_import_runs_in_its_own_process_and_matches():
    import base64
    from pathlib import Path
    from studioapi import stepimport as SI
    raw = (Path(__file__).resolve().parent.parent / "reference-parts/shaft_support/cover.step").read_bytes()
    b64 = base64.b64encode(raw).decode()
    assert SI.step_to_draft_isolated(b64, "cover.step") == SI.step_to_draft(b64, "cover.step")


def test_step_import_isolated_refusals():
    import base64
    import pytest
    from pathlib import Path
    from studioapi import stepimport as SI
    with pytest.raises(SI.StepError, match="not a STEP file"):
        SI.step_to_draft_isolated(base64.b64encode(b"hello").decode(), "x.step")
    raw = (Path(__file__).resolve().parent.parent / "reference-parts/shaft_support/base.step").read_bytes()
    with pytest.raises(SI.StepError, match="was stopped"):
        SI.step_to_draft_isolated(base64.b64encode(raw).decode(), "base.step", timeout=0.01)


def test_program_dir_name_never_dots():
    from intent.emit import program_dir_name
    for s in (".", "..", "...", " .. "):
        assert program_dir_name(s) == "program"
    assert program_dir_name("Setup 2 (top face up)") == "Setup-2-top-face-up"
    assert program_dir_name("v1.2") == "v1.2"


# ---------------------------------------------------------------- the bug review of the merged work (2026-12-23)

def _legs(bd):
    """A 60 x 20 x 20 block with a 30 x 10 channel through its bottom: it stands on two legs once
    turned top up (two 4 mm holes in the leg bottoms make the bottom setup 1)."""
    b = bd.Box(60, 20, 20, align=(bd.Align.MIN,) * 3)
    b = b - bd.Box(30, 20, 10, align=(bd.Align.MIN,) * 3).moved(bd.Location((15, 0, 0)))
    b = b - bd.Cylinder(3, 3, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN)).moved(bd.Location((30, 10, 17)))
    for x in (7, 53):
        b = b - bd.Cylinder(2, 4, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN)).moved(bd.Location((x, 10, 0)))
    return b


@pytest.mark.parametrize("kind", ["mill", "router"])
def test_a_part_on_two_legs_gets_a_pocket_for_each(tmp_path, kind):
    from shapely.geometry import Polygon, box
    r = _step_of(_legs)
    assert [s["up"] for s in r["setups"]] == ["-Z", "+Z"]
    held = r["setups"][1]["held"]
    assert len(held["profiles"]) == 2 and held["profile"] == held["profiles"][0]
    legs = sorted(Polygon(p).bounds for p in held["profiles"])
    assert legs == [pytest.approx((0, 0, 15, 20), abs=1e-3), pytest.approx((45, 0, 60, 20), abs=1e-3)]
    prof = _haas(tmp_path) if kind == "mill" else ROUTER
    fl = _floor(prof)
    d = _marked(draft_apply(_doc(prof.id), {**r["draft"], "material": "6061"}), fl)
    out, notes = FX.design(d, prof.kind, fl)
    assert notes == []
    fx, s2 = out["setups"][1], out["setups"][2]
    pks = [f for f in fx["features"] if f["kind"] == "pocket" and "pocket" in f["name"]]
    assert [f["name"] for f in pks] == ([f"{'Jaw' if kind == 'mill' else 'Plate'} pocket {i}" for i in (1, 2)])
    # the stack keeps the cut out of both pockets' surroundings: a union of two polygons
    pk = s2["stack"]["fixture"]["pocket"]
    assert len(pk) == 2 and all(isinstance(p[0], list) for p in pk)
    st = STK.from_dict(s2["stack"], s2["stock"])
    assert STK.to_dict(st)["fixture"]["pocket"] == pk
    u = Polygon(pk[0]).union(Polygon(pk[1]))
    assert u.contains(box(1, 1, 14, 19)) and u.contains(box(46, 1, 59, 19)) and not u.intersects(box(20, 5, 40, 15))
    p = S.solve(SP.from_dict(FX.setup_spec(s2, ["201", "102", "112"], prof.id)), prof)
    assert p.ok, p.errors
    if kind == "router":
        # each clamp pushes on a leg, not on the channel between them
        (right, back) = s2["fixture"]["clamps"]
        mid = (back["rect"][0] + back["rect"][2]) / 2
        assert 0 <= mid <= 15 or 45 <= mid <= 60, mid


def test_soft_jaw_ledges_account_for_the_clearance(block, tmp_path):
    haas = _haas(tmp_path)
    fl = _floor(haas)
    # a looser outline: c 0.2254 mm, and setup 2's M5 holes come 3.25 mm from the faces
    d = _marked(draft_apply(_doc(haas.id), {**block["draft"], "material": "6061"}), fl, outline_tol=0.2)
    out, notes = FX.design(d, "mill", fl)
    assert notes == []
    s2 = out["setups"][2]
    c = s2["fixture"]["clearance"]["clearance_mm"]
    assert c == pytest.approx(0.2 + max(2 * fl, FX.CLEAR_MIN_MM), abs=1e-4)
    ledge = s2["fixture"]["ledge_mm"]
    assert ledge == pytest.approx(math.floor((3.25 - c) * 1000) / 1000) and ledge < FX.LEDGE_MM
    assert s2["fixture"]["spacer_mm"] == pytest.approx(50 - 2 * ledge)
    (p0, p1) = s2["stack"]["parallels"]
    assert p0["y1"] <= 3.25 + 1e-9 and p1["y0"] >= 50 - 3.25 - 1e-9
    assert any("narrowed from 3.175 mm" in x["source"] for x in s2["fixture"]["lines"])
    p = S.solve(SP.from_dict(FX.setup_spec(s2, ["201", "102", "112", "301"], haas.id)), haas)
    assert not any("ledge" in e or "parallel" in e for e in p.errors), p.errors
    # a through-hole nearer the face than the narrowest ledge: refused, naming it, and no parallels to move
    near = {**s2, "features": s2["features"] + [{**s2["features"][0], "id": "fnear", "name": "Near hole",
                                                 "geometry": {"cx": 8, "cy": 2.5, "dia": 2.0}, "depth": 42.0}]}
    with pytest.raises(FX.FixtureRefused, match="Near hole goes through the part 1.5 mm from its front face") as e:
        FX.design_one(near, out["setups"][0], "mill", fl)
    assert "parallel" not in str(e.value)
    # the planner's check says the same in soft jaws: the cut comes off the ledge, nothing to move
    # (as if the part were 12 mm tall here, so T102 reaches through it)
    low = {**s2, "held": {**s2["held"], "z": 12.0}, "stock": {**s2["stock"], "z": 12.0},
           "features": [{**f, "depth": 12.0} if f["depth"] >= 42 - 1e-6 else f for f in s2["features"] if f["depth"] >= 42 - 1e-6]}
    _fx, stack, _rec = FX.design_one(low, out["setups"][0], "mill", fl)
    spec = FX.setup_spec({**low, "stack": stack}, ["102"], haas.id)
    spec["features"] = [{"id": "edge", "kind": "bore", "geometry": {"cx": 8, "cy": 3.0, "dia": 5.0}, "depth": 12.0,
                         "intent": {"tolerance_mm": 0.2}}]
    p = S.solve(SP.from_dict(spec), haas)
    hit = [e for e in p.errors if e.startswith("edge: goes through the part over the soft jaws' ledge")]
    assert hit and not any("move the parallels" in e for e in p.errors), p.errors


def test_a_mark_on_a_fixture_is_refused(block, tmp_path):
    haas = _haas(tmp_path)
    fl = _floor(haas)
    out, _ = FX.design(_marked(draft_apply(_doc(haas.id), {**block["draft"], "material": "6061"}), fl), "mill", fl)
    fx = out["setups"][1]
    with pytest.raises(FeatureError, match="its tolerances follow the part's"):
        feature_apply(out, {"op": "mark", "id": fx["features"][0]["id"], "matters": "cosmetic", "setup": fx["id"]}, floor_mm=fl)
    # the job's own fields still go through
    e, _ = feature_apply(out, {"op": "job", "quantity": 3, "setup": fx["id"]})
    assert e["job"]["quantity"] == 3


def test_a_bad_held_is_a_400_or_a_refusal(block, tmp_path):
    from studioapi.draft import DraftError
    haas = _haas(tmp_path)
    fl = _floor(haas)
    good = block["draft"]["setups"][0]
    bad = [({"profile": [[0, 0], [1, 1]]}, "held.profile: a polygon"),
           ({"profile": [[0, 0], [5, 0], [10, 0]]}, "encloses no area"),
           ({"profile": [[0, 0], [5, 0], [500, 9]]}, "within the setup's"),
           ({"holes": [{"x": 1, "y": 2}]}, r"holes\[0\].dia"),
           ({"holes": [{"x": 1, "y": 2, "dia": 5.5, "screw": 1}]}, r"holes\[0\]: \{x, y, dia, setup\?\}"),
           ({"profiles": "x"}, "profiles: a list"),
           ({"spare": 1}, "unknown spare")]
    for patch, msg in bad:
        sub = {**good, "held": {**good["held"], **patch}}
        with pytest.raises(DraftError, match=msg):
            draft_apply(_doc(haas.id), {**block["draft"], "setups": [sub, block["draft"]["setups"][1]]})
    # a document saved before held was checked: the setup is refused with the reason, never a 500
    d = draft_apply(_doc(haas.id), {**block["draft"], "material": "6061"})
    d["setups"][1]["held"]["holes"] = [{"x": 1, "y": 2}]
    out, notes = FX.design(d, "mill", fl)
    assert len(notes) == 1 and "Bring the part in again" in notes[0]
    assert "refused" in out["setups"][1]["fixture"]


def test_soft_jaws_that_do_not_fit_the_vise_are_refused(block, tmp_path):
    haas = _haas(tmp_path)
    fl = _floor(haas)
    d = _marked(draft_apply(_doc(haas.id), {**block["draft"], "material": "6061"}), fl)
    out, _ = FX.design(d, "mill", fl)
    s2 = out["setups"][2]
    ok = {**s2, "held": {"x": 16, "y": 150, "z": 42, "profile": [], "holes": []}}
    _fx, _st, rec = FX.design_one(ok, out["setups"][0], "mill", fl)   # 143.65 + 76.2 = 219.85 of 225 mm
    assert any("of the vise's 225 mm opening" in x["text"] and "haastooling.com/p/05-0404" in x["source"] for x in rec["lines"])
    wide = {**ok, "held": {**ok["held"], "y": 160}}
    with pytest.raises(FX.FixtureRefused, match=r"need 229.85 mm and the Haas 6 in vise opens 225 mm"):
        FX.design_one(wide, out["setups"][0], "mill", fl)


def test_a_one_setup_part_brought_in_over_three_resets_the_name(block, tmp_path):
    haas = _haas(tmp_path)
    d = draft_apply(_doc(haas.id), {**block["draft"], "material": "6061"})
    assert d["setups"][0]["name"] == "Setup 1 (right face up)" and len(d["setups"]) == 3
    plate = _step("cover")
    again = draft_apply(d, {**plate["draft"], "material": "6061"})
    assert len(again["setups"]) == 1 and again["setups"][0]["name"] == "Setup 1"
    # a name the person typed stays
    d["setups"][0]["name"] = "Op A"
    assert draft_apply(d, {**plate["draft"], "material": "6061"})["setups"][0]["name"] == "Op A"
