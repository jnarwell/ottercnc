"""Round-2 hunt fixes in the planner: a beginner's first part plans on a stock preset with the
stock tools, a router with no chatter map is not held to aluminium's step-down in wood, Fastest /
Balanced / Safest are different plans, the cut-out is cut last, a long user tool is not preferred
over the stub, and a refusal is one plain sentence that says which tool to add."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from intent import api, model as M, optimize, solve as S, spec as SP, toollib as TL
from intent import profile as P
from intent.profile import seed_shapeoko_4xl
from studioapi import profiles as PR

LIB = Path(__file__).parent / "studioapi" / "library"


@pytest.fixture(autouse=True)
def _shop_library():
    TL.sync(TL.seed())
    yield
    TL.sync([])


def _preset(root: Path, key: str) -> str:
    return PR.import_file(json.loads((LIB / f"{key}.json").read_text()), root)["id"]


def _plate(machine, mat, z, feats, pri="balanced", tools=None):
    lib = TL.seed()
    return {"name": "t", "machine": machine, "stock": {"x": 110, "y": 83, "z": z, "material": mat},
            "tools": tools or TL.for_material(lib, mat),
            "features": [{**f, "intent": {"tolerance_mm": 0.2, **f.get("intent", {}), "priority": pri}} for f in feats]}


BEGINNER = [{"id": "Outline", "kind": "profile", "depth": 12.0, "geometry": {"rect": [5, 5, 105, 78]}},
            {"id": "Hole1", "kind": "bore", "depth": 12.0, "geometry": {"cx": 25, "cy": 25, "dia": 6.0}},
            {"id": "Pocket1", "kind": "pocket", "depth": 3.0, "geometry": {"rect": [45, 25, 75, 55]}}]


def test_a_first_6mm_hole_in_12mm_plywood_plans_on_the_x_carve_with_the_stock_tools(tmp_path):
    mid = _preset(tmp_path, "x-carve-pro-4x4")
    for pri in ("time", "balanced", "accuracy"):
        rep = api.optimize(_plate(mid, "birch plywood", 12.0, BEGINNER, pri), root=tmp_path)
        assert rep["feasible"], (pri, {k: v["rejected"] for k, v in rep["features"].items() if not v["chosen"]})
        assert rep["features"]["Hole1"]["chosen"]["tool"] == "102"
    # the shelf's 1/8 in end mill sits with shank showing above its flutes: it reaches its 12.7 mm of flute
    t102 = next(t for t in TL.seed() if t["key"] == "102")
    assert t102["stickout_mm"] > t102["flute_len_mm"] and M.reach_mm(TL.to_cam(t102)) == pytest.approx(12.7)


def test_wood_on_a_router_with_no_chatter_map_cuts_about_a_millimetre_a_pass_or_more(tmp_path):
    mid = _preset(tmp_path, "x-carve-pro-4x4")
    rep = api.optimize(_plate(mid, "birch plywood", 12.0, BEGINNER[:1], "time", tools=["201"]), root=tmp_path)
    c = rep["features"]["Outline"]["chosen"]
    # Carbide Create's conservative default for its #201 in hardwood is .04 in (1.0 mm) a pass
    assert c["ap_mm"] >= 1.0, c
    assert 12.0 / c["ap_mm"] <= 12, "no 150-pass plates"
    m = M.Machine.of(P.load(mid, tmp_path))
    onset, conf, src = M.onset_table(m, SP.MATERIALS["birch plywood"], optimize.TOOLS["201"])
    al, _, _ = M.onset_table(m, SP.MATERIALS["6061"], optimize.TOOLS["201"])
    assert conf == "default" and "Kt" in src
    assert min(onset.values()) == pytest.approx(min(al.values()) * 750.0 / SP.MATERIALS["birch plywood"].kt)


@pytest.mark.parametrize("mat", ["birch plywood", "6061"])
def test_fastest_balanced_and_safest_are_three_plans(tmp_path, mat):
    mid = _preset(tmp_path, "x-carve-pro-4x4")
    t = {pri: api.optimize(_plate(mid, mat, 6.0, [dict(BEGINNER[0], depth=6.0), dict(BEGINNER[2])], pri), root=tmp_path)
         for pri in ("time", "balanced", "accuracy")}
    times = [t[p]["predicted_time_s"] for p in ("time", "balanced", "accuracy")]
    assert times[0] < times[1] < times[2], times
    risk = {p: t[p]["features"]["Outline"]["chosen"]["chatter_risk"] for p in t}
    assert risk["balanced"] <= optimize.BALANCED_RISK + 1e-9 and risk["accuracy"] <= optimize.SAFEST_RISK + 1e-9


def _haas(tmp_path) -> str:
    from learn import haas_learn as HL, profile as LP
    mid = _preset(tmp_path, "haas-vf-2")
    d = LP.load_profile(mid, tmp_path)
    d["params"].update(HL.vmc_typical("VF-2"))
    LP.save_profile(d, tmp_path)
    return mid


BRACKET = [{"id": "Outline", "kind": "profile", "depth": 12.7, "geometry": {"rect": [5, 5, 106.6, 68.5]}},
           {"id": "Hole1", "kind": "bore", "depth": 12.7, "geometry": {"cx": 17.7, "cy": 17.7, "dia": 8.5}},
           {"id": "Hole2", "kind": "bore", "depth": 12.7, "geometry": {"cx": 93.9, "cy": 17.7, "dia": 8.5}},
           {"id": "Pocket1", "kind": "pocket", "depth": 6.0, "geometry": {"rect": [35, 30, 75, 55]}}]


def test_the_outline_is_cut_last_so_the_part_is_never_machined_on_its_tabs(tmp_path):
    mid = _haas(tmp_path)
    spec = _plate(mid, "6061", 12.7, BRACKET, tools=["102", "201"])
    plan = api.solve(spec, root=tmp_path)
    assert plan["ok"], plan["errors"]
    assert plan["cut_order"][-1] == "Outline" and plan["cut_order"][:3] != ["Outline"]
    ops = [q.feature.id for tj in api._PLANS[plan["plan_id"]].jobs for q in tj.ops]
    assert ops[-1] == "Outline" and "Outline" not in ops[:ops.index("Outline")]
    # across tool programs too: the program holding the cut-out runs last
    r = SP.from_dict({**spec, "machine": "shapeoko-4xl", "stock": {**spec["stock"], "z": 6.0},
                      "features": [dict(f, depth=min(f["depth"], 6.0), intent={"tolerance_mm": 0.2}) for f in
                                   BRACKET[:1]] + [{"id": "Slot1", "kind": "slot", "depth": 1.0,
                                                    "geometry": {"a": [40, 15], "b": [70, 15]},
                                                    "intent": {"tolerance_mm": 0.2}, "pin": {"tool": "102"}}]})
    p = S.solve(r, seed_shapeoko_4xl())
    assert [q.feature.id for tj in p.jobs for q in tj.ops][-1] == "Outline"


def test_a_mill_with_a_tool_changer_gives_each_feature_its_own_fastest_tool(tmp_path):
    mid = _haas(tmp_path)
    spec = SP.from_dict(_plate(mid, "6061", 12.7, BRACKET, "time", tools=["102", "201"]))
    prof = P.load(mid, tmp_path)
    rep = optimize.sweep(spec, prof)
    assert rep["job_tool"] is None
    m = M.Machine.of(prof)
    for f in spec.features:
        g = optimize._feature_grid(f, spec, m)
        assert rep["features"][f.id]["chosen"]["time_s"] == pytest.approx(g["time"][g["ok"]].min(), abs=0.2)


def test_a_long_user_tool_is_not_preferred_over_the_stock_stub():
    long_ = TL.validate({"key": "203", "name": "1/4 long", "kind": "flat", "dia_mm": 6.35, "flutes": 3,
                         "stickout_mm": 60.0})
    TL.sync([*TL.seed(), long_])
    m = M.Machine.of(seed_shapeoko_4xl())
    mat = SP.MATERIALS["6061"]
    # same material, same force per chip area, whoever made the tool
    assert M.cut_k(m, mat, optimize.TOOLS["203"]).value == M.cut_k(m, mat, optimize.TOOLS["201"]).value
    # and the stability as held: 60 mm out is softer than 20 mm out, so its onset is lower
    a = M.onset_table(m, mat, optimize.TOOLS["203"])[0]
    b = M.onset_table(m, mat, optimize.TOOLS["201"])[0]
    assert all(a[k] < b[k] for k in b)
    spec = SP.from_dict({"name": "s", "stock": {"x": 80, "y": 50, "z": 6, "material": "6061"},
                         "tools": ["102", "201", "203"],
                         "features": [{"id": "o", "kind": "profile", "depth": 6, "geometry": {"rect": [0, 0, 80, 50]},
                                       "intent": {"tolerance_mm": 0.2}},
                                      {"id": "s", "kind": "slot", "depth": 2, "geometry": {"a": [10, 25], "b": [40, 25]},
                                       "intent": {"tolerance_mm": 0.2}}]})
    rep = optimize.sweep(spec, seed_shapeoko_4xl())
    assert {fx["chosen"]["tool"] for fx in rep["features"].values()} == {"201"}


def test_a_refusal_is_one_plain_sentence_with_no_solver_counts_and_names_the_tool_to_add():
    lib = [{**e, "stickout_mm": 12.7} if e["key"] == "102" else e for e in TL.seed()]
    TL.sync(lib)
    spec = {"name": "b", "stock": {"x": 110, "y": 83, "z": 20, "material": "birch plywood"},
            "tools": TL.for_material(lib, "birch plywood"),
            "features": [{"id": "Hole1", "kind": "bore", "depth": 12, "geometry": {"cx": 20, "cy": 20, "dia": 6},
                          "intent": {"tolerance_mm": 0.2}},
                         {"id": "Hole2", "kind": "bore", "depth": 18, "geometry": {"cx": 60, "cy": 20, "dia": 6},
                          "intent": {"tolerance_mm": 0.2}}]}
    plan = api.solve(spec)
    msgs = {r["feature"]: r["message"] for r in plan["no_plan"]}
    for m in msgs.values():
        assert not re.search(r"\(\d+\)", m), m           # no "(864)" counts
        assert "helix" not in m and "intent" not in m
    # set too short in the collet: say so, with how far out it needs to be
    assert "T102 is 12.7 mm out of the collet" in msgs["Hole1"] and "at least 14 mm out" in msgs["Hole1"]
    # no tool long or small enough: say which tool to add
    assert "Add a flat end mill no wider than 5 mm with at least 18 mm of flute" in msgs["Hole2"]
    assert all(r.get("plain") for r in plan["no_plan"])


def test_marking_a_size_tolerance_opens_to_what_this_machine_holds():
    from studioapi import features as F
    assert F.class_tolerance("tolerance", 0.015) == 0.05       # the Shapeoko holds it
    assert F.class_tolerance("tolerance", 0.052) == pytest.approx(0.11)  # X-Carve Pro template floor
    assert F.class_tolerance("fit", 0.052) == 0.02             # a fit stays a fit; the plan says what holds
    assert F.class_tolerance("tolerance", None) == 0.05


# ---- round 2, the rest of cam.md

def test_a_drawn_cut_out_is_planned_inside_with_its_own_tabs():
    """n14: the Studio document keeps side and tabs on a profile's geometry, and the planner read
    them only from options: a window drawn as a cut-out was cut as an outside profile."""
    d = {"name": "s", "stock": {"x": 80, "y": 50, "z": 6, "material": "birch plywood"}, "tools": ["102", "201"],
         "features": [{"id": "Out", "kind": "profile", "depth": 6, "intent": {"tolerance_mm": 0.2},
                       "geometry": {"rect": [0, 0, 80, 50], "side": "outside", "tabs": {"count": 3, "width": 6, "height": 1.5}}},
                      {"id": "Win", "kind": "profile", "depth": 6, "intent": {"tolerance_mm": 0.2},
                       "geometry": {"rect": [20, 10, 60, 40], "side": "inside", "tabs": {"count": 0, "width": 6, "height": 1.5}}}]}
    s = SP.from_dict(d)
    o = {f.id: f.options for f in s.features}
    assert o["Win"]["side"] == "inside" and o["Win"]["tabs"]["count"] == 0
    assert o["Out"]["side"] == "outside" and o["Out"]["tabs"] == {"count": 3, "width": 6, "height": 1.5}
    assert "side" not in s.features[1].geometry
    # options still win over the geometry (an agent's spec)
    d2 = json.loads(json.dumps(d))
    d2["features"][1]["options"] = {"side": "outside"}
    assert SP.from_dict(d2).features[1].options["side"] == "outside"


def test_a_slot_with_a_width_is_cut_to_that_width():
    """N5: a slot had no width (the planned tool's). With one it is the pocket it draws, cut by a
    smaller tool and finished to the width."""
    from intent import api
    spec = {"name": "s", "stock": {"x": 80, "y": 50, "z": 6, "material": "6061"}, "tools": ["102", "201"],
            "features": [{"id": "Slot1", "kind": "slot", "depth": 2, "geometry": {"a": [10, 25], "b": [40, 25], "width": 8},
                          "intent": {"tolerance_mm": 0.05}}]}
    d = api.solve(spec)
    assert d["ok"], d["errors"]
    ys = [p[1] for j in d["jobs"] for p in j["path"] if p[2] < 0]
    assert 25 - 4 < min(ys) and max(ys) < 25 + 4 and max(ys) - min(ys) > 1.0  # inside the 8 mm, wider than one pass
    with pytest.raises(SP.SpecError, match="slot needs a length"):
        SP.from_dict({**spec, "features": [{**spec["features"][0], "geometry": {"a": [10, 25], "b": [10, 25], "width": 8}}]})


def test_slot_width_and_zero_length_in_the_feature_editor():
    """N5 / m10: the editor takes a slot width (and clears it back to the tool's), and refuses a
    slot whose start and end are the same point, when added or when moved there."""
    from studioapi import features as F
    from studioapi.draft import DraftError
    doc = {"setups": [{"features": [], "stock": {"z": 6}}]}
    base = {"op": "add", "kind": "slot", "a": [10, 10], "b": [40, 10], "depth": 2}
    feat = F._new_kind(doc, {**base, "width": 6}, "pytest")
    assert feat["geometry"]["width"] == 6
    assert "width" not in F._updated(doc, feat, {"width": None})["geometry"]
    assert F._updated(doc, feat, {"width": 8})["geometry"]["width"] == 8
    with pytest.raises(DraftError, match="start and end must differ"):
        F._new_kind(doc, {**base, "b": [10, 10]}, "pytest")
    with pytest.raises(DraftError, match="a slot needs a length"):
        F._updated(doc, feat, {"b": [10, 10]})


def test_new_tool_numbers_are_digits_and_old_t_numbers_stay_taken(tmp_path):
    from intent import toollib as TL
    p = tmp_path / "tools.json"
    TL._write(p, TL.seed())
    tools = TL.add(p, {"kind": "flat", "dia_mm": 3.175, "flutes": 2, "stickout_mm": 20, "flute_len_mm": 12})
    k = tools[-1]["key"]
    assert k.isdigit() and int(k) >= 1001 and tools[-1]["name"] == f"T{k}"
    assert TL._free_key([*tools, {"key": f"T{int(k) + 1}"}]) == str(int(k) + 2)
    assert TL.validate({"key": "T1002", "kind": "flat", "dia_mm": 3, "flutes": 2})["name"] == "T1002"  # not "TT1002"


def test_plain_off_part_and_travel_words():
    from studioapi.draft import off_part
    out = {"kind": "profile", "id": "O", "geometry": {"rect": [0, 0, 100, 50], "side": "outside"}}
    txt = {"kind": "engrave", "id": "T", "name": "Text1", "geometry": {"text": "WIDE TEXT HERE ON A PART", "cap_height": 9, "x": -2.44754, "y": 20}}
    m = off_part([out, txt], txt)
    assert m.startswith("Text1 is ") and "use smaller letters" in m and "2.44754" not in m
    hole = {"kind": "bore", "id": "H", "name": "Hole1", "geometry": {"cx": 99.123456, "cy": 25, "dia": 6}}
    assert "102.1" in off_part([out, hole], hole) and "102.123456" not in off_part([out, hole], hole)


def test_the_nc_header_time_is_the_plans(tmp_path):
    """n12: the .nc header said "est. 2.3 min" (the DFM check's generic estimate) where the plan
    said 3 min 50 s."""
    from intent import emit
    TL.sync(TL.seed())
    s = SP.from_dict({"name": "s", "stock": {"x": 80, "y": 50, "z": 6, "material": "6061"}, "tools": ["102", "201"],
                      "features": [{"id": "P1", "kind": "pocket", "depth": 2, "geometry": {"rect": [20, 10, 60, 40]},
                                    "intent": {"tolerance_mm": 0.2}}]})
    plan = S.solve(s, P.load("shapeoko-4xl"))
    emit.emit(plan, tmp_path)
    head = (tmp_path / plan.jobs[0].name / "job.nc").read_text()
    want = plan.features["P1"]["chosen"]["path_s"] / 60   # the plan's stated time is the path's own
    assert f"est. {want:.1f} min by the plan" in head


def test_tools_refused_for_one_reason_are_named_together():
    """The live 20-hole job read "T102 ... is too wide to cut a 2 mm hole; T201 ... is too wide to cut
    a 2 mm hole; T251 ...": the reason is said once."""
    from intent.refusal import _joined
    assert _joined({"102": "T102 (3.17 mm) is too wide to cut a 2 mm hole", "201": "T201 (6.35 mm) is too wide to cut a 2 mm hole",
                    "251": "T251 (6.35 mm) is too wide to cut a 2 mm hole"}) == \
        "T102 (3.17 mm), T201 (6.35 mm) and T251 (6.35 mm) are too wide to cut a 2 mm hole"
    assert _joined({"102": "T102 (3.17 mm) is too wide to cut a 2 mm hole", "201": "T201 reaches 10.7 mm, and this is 12 mm deep"}) == \
        "T102 (3.17 mm) is too wide to cut a 2 mm hole; T201 reaches 10.7 mm, and this is 12 mm deep"


def test_fastest_never_picks_a_step_down_that_cannot_ramp_in_between_the_tabs(tmp_path):
    """Jamie, build 38 (8.1): Fastest failed on "tabs" while Balanced and Safest planned the same part."""
    from cam import ops
    from cam.tools import TOOLS
    from shapely.geometry import box
    mid = _preset(tmp_path, "x-carve-pro-4x4")
    tool = TOOLS["112"]
    limit = ops.tab_step_max(box(5, 5, 65, 45), tool, 4, 6)
    from dataclasses import replace
    ops.profile("p", box(5, 5, 65, 45), replace(tool, doc=limit - 0.01), 6, tabs=4, tab_w=6, tab_h=1.5)
    with pytest.raises(ValueError, match="too small for 4 tabs"):   # the sweep's limit is the toolpath's own
        ops.profile("p", box(5, 5, 65, 45), replace(tool, doc=limit + 0.01), 6, tabs=4, tab_w=6, tab_h=1.5)
    f = {"id": "Outline", "kind": "profile", "depth": 6.0, "geometry": {"rect": [5, 5, 45, 35]},
         "options": {"side": "outside", "tabs": {"count": 4, "width": 6, "height": 1.5}}}
    d = api.solve(_plate(mid, "mdf", 6, [f], pri="time", tools=["112"]), tmp_path)
    assert d["ok"], d["errors"]
    c = d["choices"]["Outline"]
    assert c["ap_mm"] <= ops.tab_step_max(box(5, 5, 45, 35), tool, 4, 6) + 1e-9
    tight = {**f, "options": {"side": "outside", "tabs": {"count": 16, "width": 6, "height": 1.5}}}
    d = api.solve(_plate(mid, "mdf", 6, [tight], pri="time", tools=["112"]), tmp_path)
    assert not d["ok"] and "use fewer or narrower tabs" in d["no_plan"][0]["plain"]


def test_text_is_cut_in_the_font_the_person_picked():
    from cam import geom
    from studioapi import features as FE
    wide = {}
    for k in geom.FONTS:
        x0, y0, x1, y1 = geom.text("Hare", 10, k).bounds
        wide[k] = round(x1 - x0, 2)
        assert 9.0 < geom.text("H", 10, k).bounds[3] < 11.5, k   # capitals are the height asked for
    assert len(set(wide.values())) == len(geom.FONTS) and geom.text("Hare", 10).equals(geom.text("Hare", 10, "sans"))
    with pytest.raises(FE.DraftError, match="font"):
        FE._font("comic")


def test_the_plan_states_the_time_its_own_path_takes():
    """The sweep's formula lifts and returns on every pass; the path links them at depth. A V-carved name
    was announced at 27 min and played in 12."""
    from intent import pathtime
    from motion import grbl_planner
    TL.sync(TL.seed())
    s = SP.from_dict({"name": "s", "stock": {"x": 90, "y": 60, "z": 6, "material": "6061"}, "tools": ["102", "302"],
                      "features": [{"id": "P1", "kind": "pocket", "depth": 2, "geometry": {"rect": [10, 10, 40, 30]},
                                    "intent": {"tolerance_mm": 0.2}},
                                   {"id": "T", "kind": "vcarve", "depth": 1, "intent": {"tolerance_mm": 0.2},
                                    "geometry": {"text": "Jamie", "x": 45, "y": 45, "cap_height": 12, "anchor": "center"}}]})
    prof = P.load("shapeoko-4xl")
    plan = S.solve(s, prof)
    c = {f: plan.features[f]["chosen"] for f in ("P1", "T")}
    assert plan.report["predicted_time_s"] == pytest.approx(sum(x["path_s"] for x in c.values()), abs=0.2)
    lim, total = pathtime.limits(prof), 0.0
    for tj in plan.jobs:   # the twin: the program's own lines through the same planner model
        mv = tj.moves()
        lines = [f"G1 X{m[0]:.4f} Y{m[1]:.4f} Z{m[2]:.4f} F{m[3]:.1f}" for m in mv[1:]]
        total += grbl_planner.predict(lines, tuple(mv[0][:3]), lim)["motion_s"]
    assert plan.report["predicted_time_s"] == pytest.approx(total, rel=0.02)
    assert c["T"]["path_s"] < 0.7 * c["T"]["time_s"], "the formula's hops are not in the path"
