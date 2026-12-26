"""The stack under and around the part, and the cut that follows it (intent/stack.py).

Each case plans a job and reads the depths back from the emitted G-code text.

    uv run pytest -q -p no:cacheprovider test_stack.py
"""
from __future__ import annotations

import json
import re
from dataclasses import replace

import pytest

from cam import dfm
from cam.tools import SAFE_Z
from intent import api, emit as E, profile as P, solve as S, spec as SP, stack as STK

ROUTER = P.seed_shapeoko_4xl()
MILL = replace(ROUTER, kind="mill")
Z = 6.0
OUTLINE = {"id": "Outline", "kind": "profile", "depth": Z, "geometry": {"rect": [10, 10, 150, 110]},
           "intent": {"tolerance_mm": 0.2}}
POCKET = {"id": "Pocket", "kind": "pocket", "depth": 2.0, "geometry": {"rect": [40, 40, 70, 70]},
          "intent": {"tolerance_mm": 0.2}}


def job(stack=None, feats=None, z=Z, tools=("201",), y=120.0, mat="mdf") -> dict:
    d = {"name": "t", "stock": {"x": 160, "y": y, "z": z, "material": mat}, "tools": list(tools),
         "features": json.loads(json.dumps(feats or [OUTLINE]))}
    if stack is not None:
        d["stack"] = stack
    return d


def plan(d, prof=ROUTER) -> S.Plan:
    return S.solve(SP.from_dict(d), prof)


def gcode(p: S.Plan) -> list[str]:
    return [E.write_gcode(tj.name, tj.moves(), [], tj.pauses) for tj in p.jobs]


def zs(text: str) -> list[float]:
    return [float(v) for v in re.findall(r"Z(-?\d+\.\d+)", text)]


def gmin(p: S.Plan) -> float:
    return min(min(zs(t)) for t in gcode(p))


def op_min(p: S.Plan, name: str) -> float:
    return min(m[2] for tj in p.jobs for q in tj.ops if q.op.name == name for m in q.op.moves)


def rapids_ok(p: S.Plan) -> None:
    """No rapid goes below the clearance plane (SAFE_Z) except straight up; a vertical rapid down
    stops above the top face (the approach to the ramp)."""
    for tj in p.jobs:
        mv = tj.moves()
        for i, seg in enumerate(tj.segments):
            if seg["kind"] != "air" or seg["binding"] not in ("rapid", "machine_rate") or i == 0:
                continue
            a, b = mv[i - 1], mv[i]
            sideways = abs(a[0] - b[0]) > 1e-6 or abs(a[1] - b[1]) > 1e-6
            if sideways:
                assert min(a[2], b[2]) >= SAFE_Z - 1e-6, (tj.name, i, a, b)
            elif b[2] < a[2]:
                assert b[2] >= 0.0, (tj.name, i, a, b)


# ---------------------------------------------------------------- the cases

def test_sacrificial_sheet_takes_the_through_cut_its_set_amount_and_dfm_allows_it(tmp_path):
    p = plan(job({"under": "sheet", "layer": {"material": "mdf", "thickness_mm": 6}}, [OUTLINE, POCKET]))
    assert p.ok, p.errors
    assert gmin(p) == pytest.approx(-(Z + STK.SHEET_INTO_MM))
    assert op_min(p, "Pocket") >= -2.0 - 1e-6      # not through: untouched
    assert p.stack["lines"]["Outline"] == "through-cut 0.5 mm into the sacrificial sheet (6 mm mdf)"
    assert "Pocket" not in p.stack["lines"]
    rapids_ok(p)
    metas = E.emit(p, tmp_path)                   # the DFM check knows the sheet: the job is OK
    assert all(m["dfm_ok"] for m in metas), [m["dfm_text"] for m in metas]
    assert min(zs((tmp_path / metas[0]["name"] / "job.nc").read_text())) == pytest.approx(-6.5)


def test_sheet_set_amount_is_the_persons_and_stays_inside_the_sheet():
    p = plan(job({"under": "sheet", "layer": {"thickness_mm": 3}, "into_mm": 0.3}))
    assert gmin(p) == pytest.approx(-6.3)
    with pytest.raises(SP.SpecError, match="less than the sheet"):
        SP.from_dict(job({"under": "sheet", "layer": {"thickness_mm": 0.4}, "into_mm": 0.5}))


def test_bare_spoilboard_default_stops_at_the_stock_bottom():
    p = plan(job({"under": "spoilboard"}))
    assert p.ok and gmin(p) == pytest.approx(-Z)
    assert "leaves a thin skin" in p.stack["lines"]["Outline"]
    rapids_ok(p)


def test_bare_spoilboard_tabs_add_tabs_and_stop_at_the_bottom():
    f = {**OUTLINE, "options": {"tabs": {"count": 0}}}
    p = plan(job({"under": "spoilboard", "through": "tabs"}, [f]))
    assert p.ok and gmin(p) == pytest.approx(-Z)
    t = p.spec.features[0].options["tabs"]
    assert t["count"] == STK.DEFAULT_TABS
    # the cutter stands on the tab tops (height above the cut bottom) between the gaps
    tab_top = -Z + float(t["height"])
    assert any(abs(z - (tab_top + 0.2)) < 1e-3 for z in zs(gcode(p)[0]))
    rapids_ok(p)


def test_bare_spoilboard_onion_skin_rough_stops_short_and_the_final_pass_runs_last():
    p = plan(job({"under": "spoilboard", "through": "onion"}, [OUTLINE, POCKET]))
    assert p.ok, p.errors
    names = [q.op.name for q in p.jobs[0].ops]
    assert names[-1] == "Outline final pass" and names.index("Outline") < names.index("Outline final pass")
    assert op_min(p, "Outline") == pytest.approx(-(Z - STK.SKIN_MM))
    assert op_min(p, "Outline final pass") == pytest.approx(-Z)
    assert gmin(p) == pytest.approx(-Z)
    fin = next(q for q in p.jobs[0].ops if q.op.name == "Outline final pass")
    assert min(m[2] for m in fin.op.moves if m[2] < 0) >= -Z - 1e-9
    # the final pass only cuts the skin: it enters the open slot no deeper than LINK_CLEAR above its floor
    first_cut = next(m for m in fin.op.moves if m[2] < 0)
    assert first_cut[2] >= -(Z - STK.SKIN_MM) - 1e-6
    rapids_ok(p)


@pytest.mark.parametrize("hold", ["tape", "vacuum"])
def test_tape_or_vacuum_cuts_the_last_pass_light(hold):
    p = plan(job({"under": "spoilboard", "hold": hold}))
    assert p.ok, p.errors
    tj = p.jobs[0]
    fin = next(q for q in tj.ops if q.role == "release")
    assert fin.op.name == "Outline final pass" and op_min(p, "Outline") == pytest.approx(-(Z - STK.HOLD_LAST_MM))
    cap = STK.HOLD_FEED_SCALE * float(fin.cand["f_clear"])
    lo = sum(len(q.op.moves) for q in tj.ops[:tj.ops.index(fin)])
    segs = tj.segments[lo:lo + len(fin.op.moves)]
    cuts = [s for s in segs if s["kind"] in ("cut", "ramp")]
    assert cuts and all(s["feed"] <= cap + 1e-6 for s in cuts)
    assert any(s["binding"] == "hold" for s in cuts)
    assert gmin(p) == pytest.approx(-Z)
    assert "50% feed" in p.stack["lines"]["Outline"]
    rapids_ok(p)


def test_fixture_plate_is_never_cut():
    f = {**OUTLINE, "depth": Z + 0.3}
    p = plan(job({"under": "plate", "layer": {"thickness_mm": 12}}, [f]))
    assert p.ok and gmin(p) == pytest.approx(-Z)
    assert "fixture plate" in p.stack["lines"]["Outline"]


def test_open_space_goes_through_and_warns_the_part_comes_loose():
    f = {**OUTLINE, "options": {"tabs": {"count": 0}}}
    p = plan(job({"under": "open"}, [f]))
    assert p.ok and gmin(p) == pytest.approx(-(Z + STK.BREAK_MM))
    assert p.stack["loose"] == ["Outline"]
    assert any("comes loose" in w and "add tabs" in w for w in p.warnings)
    with_tabs = plan(job({"under": "open"}))
    assert with_tabs.stack["loose"] == [] and not any("comes loose" in w for w in with_tabs.warnings)
    # tabs keep their height above the stock bottom though the cut goes past it
    t = with_tabs.spec.features[0].options["tabs"]
    assert float(t["height"]) == pytest.approx(0.6 + STK.BREAK_MM)
    rapids_ok(with_tabs)


MILL_FEATS = [{"id": "Hole", "kind": "bore", "depth": Z, "geometry": {"cx": 50, "cy": 30, "dia": 10},
               "intent": {"tolerance_mm": 0.2}},
              {"id": "Edge", "kind": "bore", "depth": Z, "geometry": {"cx": 20, "cy": 6, "dia": 10},
               "intent": {"tolerance_mm": 0.2}}]


def _never_cuts_parallels(p: S.Plan, st: STK.Stack, z: float) -> None:
    for tj in p.jobs:
        r = tj.tool.r
        for m in tj.moves():
            if m[2] <= -z + 1e-6:
                for y0, y1, _h in st.parallels:
                    assert not (m[1] - r < y1 - 1e-6 and m[1] + r > y0 + 1e-6), (m, y0, y1)


def test_mill_default_is_a_vise_on_parallels_and_a_through_hole_over_one_is_refused_with_a_move():
    d = job({"under": "auto"}, MILL_FEATS, y=60.0, mat="6061")
    p = plan(d, MILL)
    assert not p.ok
    err = next(e for e in p.errors if e.startswith("Edge:"))
    assert "over the parallel at Y 0.0 mm to 3.2 mm" in err and "move the parallels to Y" in err
    assert not any(e.startswith("Hole:") for e in p.errors)
    assert p.spec.stack.under == "parallels" and p.spec.stack.hold == "vise"


def test_mill_through_hole_between_the_parallels_goes_through_and_never_reaches_a_parallel():
    d = job({"under": "auto"}, MILL_FEATS[:1], y=60.0, mat="6061")
    p = plan(d, MILL)
    assert p.ok, p.errors
    assert gmin(p) == pytest.approx(-(Z + STK.BREAK_MM))
    _never_cuts_parallels(p, p.spec.stack, Z)
    rapids_ok(p)


def test_the_suggested_parallel_spots_plan_clean():
    d = job({"under": "auto"}, MILL_FEATS, y=60.0, mat="6061")
    err = next(e for e in plan(d, MILL).errors if e.startswith("Edge:"))
    spots = [(float(a), float(b)) for a, b in re.findall(r"Y (\d+\.\d) mm to (\d+\.\d) mm", err.split("move the parallels to")[1])][:2]
    assert len(spots) == 2 and spots[0][1] + STK.PARALLEL_GAP_MM - 1e-6 <= spots[1][0], f"the two parallels overlap: {spots}"
    d2 = job({"under": "parallels", "hold": "vise", "parallels": [{"y0": a, "y1": b, "height_mm": 12.7} for a, b in spots]},
             MILL_FEATS, y=60.0, mat="6061")
    p2 = plan(d2, MILL)
    assert p2.ok, p2.errors
    _never_cuts_parallels(p2, p2.spec.stack, Z)


def test_vise_jaws_refuse_a_cut_past_the_stock_face_below_their_top():
    flush = {**OUTLINE, "geometry": {"rect": [10, 0, 150, 120]}}      # the part is the stock's full depth in Y
    st = {"under": "parallels", "hold": "vise", "parallels": [{"y0": 50, "y1": 53, "height_mm": 12.7}]}
    p = plan(job({**st, "above_jaws_mm": 0}, [flush]), MILL)
    assert any("vise jaw" in e for e in p.errors), p.errors
    p2 = plan(job({**st, "above_jaws_mm": Z + 1}, [flush]), MILL)
    assert not any("vise jaw" in e for e in p2.errors), p2.errors


def test_a_clamp_on_the_path_is_refused():
    p = plan(job({"under": "spoilboard", "around": [{"kind": "clamp", "rect": [0, 50, 12, 70]}]}))
    assert not p.ok and any("clamp 1" in e for e in p.errors)
    clear = plan(job({"under": "spoilboard", "around": [{"kind": "screw", "rect": [1, 1, 3, 3]}]}))
    assert clear.ok, clear.errors


# ---------------------------------------------------------------- old jobs

def test_an_old_router_job_has_no_stack_and_plans_as_the_spoilboard_skin():
    old = job(None, [OUTLINE, POCKET])
    s = SP.from_dict(old)
    assert s.stack is None and "stack" not in SP.to_dict(s)
    p_old = plan(old)
    p_new = plan(job({"under": "spoilboard"}, [OUTLINE, POCKET]))
    assert gcode(p_old) == gcode(p_new)
    assert gmin(p_old) == pytest.approx(-Z)
    assert "read as a bare spoilboard" in p_old.stack["lines"]["Outline"] and p_old.stack["legacy"]


def test_an_old_mill_job_keeps_the_old_rule():
    p = plan(job(None, [{**OUTLINE, "options": {"tabs": {"count": 4}}}], mat="6061"), MILL)
    assert p.spec.stack is None
    assert op_min(p, "Outline") == pytest.approx(-(Z + S.BREAKTHROUGH_MM))
    assert p.spec.features[0].options["tabs"]["height"] == 0.6   # untouched, as before


def test_a_planned_job_spec_reads_back_and_plans_the_same():
    """The plan's job_spec carries the stack's depths (past stock z + 0.3): emit reads it back."""
    d = api.solve(job({"under": "sheet", "layer": {"thickness_mm": 6}, "into_mm": 1.0}))
    again = SP.from_dict(d["job_spec"])
    assert again.features[0].depth == pytest.approx(Z + 1.0)
    p2 = S.solve(again, ROUTER)
    assert p2.spec.features[0].depth == pytest.approx(Z + 1.0)


def test_dfm_still_refuses_more_than_the_allowance():
    p = plan(job({"under": "sheet", "layer": {"thickness_mm": 6}}))
    rep = dfm.check(E._cam_job(p, p.jobs[0]))              # the old 0.3 mm spoilboard limit
    assert not rep.ok and any("more than 0.3 mm into the spoilboard" in e for e in rep.errors)


def test_bad_stacks_are_refused_plainly():
    for st, msg in (({"under": "floor"}, "stack.under"), ({"version": 2}, "stack.version"),
                    ({"under": "parallels"}, "at least one parallel"), ({"under": "sheet"}, "thickness_mm"),
                    ({"around": [{"kind": "clamp", "rect": [5, 5, 1, 1]}]}, "x1 > x0")):
        with pytest.raises(SP.SpecError, match=msg):
            SP.from_dict(job(st))


def test_stack_route_gives_the_kind_default_and_sourced_rules():
    d = api.stack_get("shapeoko-4xl", "60")
    assert d["machine_kind"] == "router" and d["default"]["under"] == "spoilboard"
    assert all(r["source"] for r in d["rules"].values())
    assert STK.to_dict(STK.default_for("mill", {"y": 60}))["parallels"][1] == {"y0": 60 - 3.175, "y1": 60.0, "height_mm": 12.7}
