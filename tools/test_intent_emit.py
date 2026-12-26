"""Emit + API + one end-to-end job (intent/emit.py, intent/api.py).

    uv run pytest -q -p no:cacheprovider test_intent_emit.py
"""
from __future__ import annotations

import json
import math

import pytest

import jobrun
from cam import gcode, geom
from intent import api, emit as E, profile as P, solve as S, spec as SP

PROFILE = P.seed_shapeoko_4xl()

PART = {
    "name": "studio-part", "stock": {"x": 100, "y": 80, "z": 3.01, "material": "6061"}, "tools": ["102", "201"],
    "defaults": {"tolerance_mm": 0.05, "priority": "time"},
    "features": [
        {"id": "pocket", "kind": "pocket", "geometry": {"rect": [10, 10, 36, 26], "islands": [[21.5, 16.5, 24.5, 19.5]]},
         "depth": 1.5, "intent": {"tolerance_mm": 0.03}},
        {"id": "bore", "kind": "bore", "geometry": {"cx": 60, "cy": 40, "dia": 6.2}, "depth": 1.5},
        {"id": "witness", "kind": "slot", "geometry": {"a": [50, 10], "b": [80, 10]}, "depth": 1.0},
    ],
}


@pytest.fixture(scope="module")
def root(tmp_path_factory):
    r = tmp_path_factory.mktemp("machines")
    P.save(PROFILE, r)
    return r


@pytest.fixture(scope="module")
def emitted(root, tmp_path_factory):
    out = tmp_path_factory.mktemp("jobs")
    plan = api.solve(PART, root)
    metas = api.emit(plan, out, root)
    return plan, metas


def test_emitted_job_passes_jobrun_dfm_check(emitted):
    plan, metas = emitted
    assert plan["ok"] and len(metas) == 1
    d = metas[0]["dir"]
    from pathlib import Path
    d = Path(d)
    ok, head = jobrun.dfm_status(d)
    assert ok, head
    assert head.endswith(": OK")
    meta = json.loads((d / "job.json").read_text())
    assert meta["dfm_ok"] is True and meta["tool"] == "102"
    from intent.profile import seed_shapeoko_4xl
    lm = seed_shapeoko_4xl()  # the example machine's measured lost motion, from its file
    assert meta["comp"] is True
    assert meta["comp_um"]["X"] == pytest.approx(lm.value("lost_motion_x_um"), abs=0.05)
    assert meta["comp_um"]["Y"] == pytest.approx(lm.value("lost_motion_y_um"), abs=0.05)
    assert jobrun.job_setup(meta)[0] is not None  # the runner can draw its stock
    text = (d / "dfm.txt").read_text()
    assert "intent pocket:" in text and "binding" in text


def test_emitted_gcode_parses_and_respects_runner_caps(emitted):
    _, metas = emitted
    from pathlib import Path
    text = (Path(metas[0]["dir"]) / "job.nc").read_text()
    segs = gcode.parse(text)
    assert "G4" not in text and "G0" not in text.replace("G0 ", "")
    prev = None
    for s in segs:
        p = (s.x, s.y, s.z)
        if prev is not None:
            assert jobrun.feed_ok(prev, p, s.f, jobrun.default_rates()) is None
        prev = p
    assert min(s.z for s in segs) == pytest.approx(-1.5, abs=1e-6)


def test_no_full_depth_dwell_in_emitted_gcode(emitted):
    """Never stop at the bottom of a cut: no dwell, no pause below the top face, and every
    vertical lift below the top face comes after a moving, rising retrace."""
    _, metas = emitted
    from pathlib import Path
    text = (Path(metas[0]["dir"]) / "job.nc").read_text()
    assert not any(l.strip().startswith("G4") for l in text.splitlines())
    segs = gcode.parse(text)
    for a, b, c in zip(segs, segs[1:], segs[2:]):
        if c.z > b.z and b.z < 0 and math.hypot(c.x - b.x, c.y - b.y) < 1e-9:
            assert b.z > a.z and math.hypot(b.x - a.x, b.y - a.y) > 1e-6, (a, b, c)
    z = None
    for line in text.splitlines():
        if line.startswith("G1") and " Z" in line:
            z = float(line.split(" Z")[1].split()[0])
        if line.strip() == "M0":
            assert z is not None and z > 0


def test_explain_json_for_the_ui(emitted):
    _, metas = emitted
    from pathlib import Path
    ex = json.loads((Path(metas[0]["dir"]) / "explain.json").read_text())
    assert set(ex["features"]) == {"pocket", "bore", "witness"}
    nseg = len(gcode.parse((Path(metas[0]["dir"]) / "job.nc").read_text()))
    assert len(ex["segments"]) >= nseg - 1  # one record per move (writer drops no-op moves)
    assert all(s.get("binding") for s in ex["segments"])
    assert ex["next_test"]["test"].startswith("learn:")
    for fx in ex["features"].values():
        assert fx["binding"] and fx["confidence"] in P.CONFIDENCE and fx["rests_on"]


def test_dial_change_gets_a_pause_in_air(root, tmp_path):
    """Two features that want different dials: the job pauses (M0, at safe Z) with a note."""
    prof = PROFILE.with_param("chatter_onset_ap_mm", {"6061|201": {"1": 0.47, "2": 0.22, "3": 0.31, "4": 0.33,
                                                                   "5": 0.61, "6": 0.61}}, "mm", "measured",
                              {"6061|201": 0.12}, "test", "2026-12-20")
    s = SP.from_dict({**PART, "features": [
        {"id": "a", "kind": "slot", "geometry": {"a": [10, 10], "b": [40, 10]}, "depth": 1.0},
        {"id": "b", "kind": "slot", "geometry": {"a": [10, 30], "b": [40, 30]}, "depth": 1.0,
         "intent": {"priority": "tool_life"}}]})
    plan = S.solve(s, prof)
    dials = {q.feature.id: q.dial for q in plan.jobs[0].ops}
    metas = E.emit(plan, tmp_path)
    text = open(metas[0]["dir"] + "/job.nc").read()
    assert dials["a"] != dials["b"]  # time wants the top dial, tool life a slower one
    assert text.count("M0") == 1 and "DIAL" in text
    gcode.parse(text)


def test_infeasible_plan_is_not_emitted(root, tmp_path):
    spec = {**PART, "features": [{"id": "x", "kind": "slot", "geometry": {"a": [10, 10], "b": [40, 10]},
                                  "depth": 1.0, "intent": {"tolerance_mm": 0.01}}]}
    plan = api.solve(spec, root)
    assert not plan["ok"]
    with pytest.raises(E.EmitRefused):
        api.emit(plan, tmp_path, root)


def test_api_profile_get_and_optimize(root):
    assert api.profile_get("shapeoko-4xl", root)["id"] == "shapeoko-4xl"
    rep = api.optimize(PART, root)
    assert rep["tried"] >= 1000 and rep["feasible"] and rep["job_tool"] == "102"
    json.dumps(rep)  # JSON-safe


def test_api_emit_refuses_a_stale_plan(root, tmp_path):
    """A value the plan read moved after solving (test_plan_profile_reads.py: what does not count)."""
    import shutil
    plan = api.solve(PART, root)
    moved = tmp_path / "machines"
    shutil.copytree(root, moved)
    e = PROFILE.param("stiffness_x_n_per_mm")
    P.save(PROFILE.with_param("stiffness_x_n_per_mm", e["value"] * 2, e["unit"], e["confidence"], e["sigma"],
                              e["source"], e["date"]), moved)
    with pytest.raises(E.EmitRefused, match="profile changed"):
        api.emit(plan, tmp_path / "out", moved)


def test_end_to_end_nameplate(root, tmp_path):
    """Nameplate: lettering pocketed with the 1/16 in tool, from cam.geom text, through the
    sweep and the solver, emitted, then read back exactly as the runner will read it."""
    letters = geom.text("OTTR", 16.0)  # at 8 mm the strokes are narrower than the tool (21% uncut)
    x0, y0, x1, y1 = letters.bounds
    spec = {"name": "nameplate", "stock": {"x": 70, "y": 30, "z": 3.175, "material": "6061"}, "tools": ["112"],
            "features": [{"id": "name", "kind": "pocket", "depth": 0.4,
                          "geometry": {"text": "OTTR", "cap_height": 16.0, "x": 35 - (x0 + x1) / 2, "y": 15 - (y0 + y1) / 2},
                          "intent": {"tolerance_mm": 0.1, "finish": "fine"}}]}
    plan = api.solve(spec, root)
    assert plan["ok"], plan["errors"]
    metas = api.emit(plan, tmp_path, root)
    from pathlib import Path
    d = Path(metas[0]["dir"])
    assert jobrun.dfm_status(d)[0]
    segs = gcode.parse((d / "job.nc").read_text())
    assert min(s.z for s in segs) == pytest.approx(-0.4, abs=1e-6)
    cut = [s for s in segs if s.z < 0]
    assert all(0 < s.x < 70 and 0 < s.y < 30 for s in cut)
    ex = json.loads((d / "explain.json").read_text())
    assert ex["features"]["name"]["chosen"]["tool"] == "112"
    assert any(s["kind"] == "cut" for s in ex["segments"])


def test_a_refused_write_names_what_changed_in_the_profile(tmp_path):
    """Round 2: a passive snapshot staled a Haas plan and the refusal did not say why."""
    from intent import api as A
    from learn import profile as LP
    assert A._last_change("m-0123456789ab", tmp_path) == ""
    LP.append_history("m-0123456789ab", {"key": "cut_force_k_n_per_mm2", "before": 1, "after": 2,
                                          "evidence": {"event": "passive spindle-load fit"}}, tmp_path)
    words = A._last_change("m-0123456789ab", tmp_path)
    assert "passive spindle-load fit at " in words and words.endswith(": cutting force per chip area)")


def test_a_passive_refinement_writes_the_reviewed_plan_with_a_note_a_deliberate_change_refuses(tmp_path):
    """Haas path: the passive spindle-load fit refined K while another job cut, and the planned job
    could not be written. Passive-only moves write the plan as reviewed and say a newer value waits."""
    from intent import api as A
    from learn import profile as LP
    m, k = "m-0123456789ab", "cut_force_k_n_per_mm2"
    assert A._passive_note(m, tmp_path, None) is None and A._passive_note(m, tmp_path, [k]) is None
    LP.append_history(m, {"key": k, "before": 1, "after": 2, "evidence": {"event": "passive spindle-load fit"}}, tmp_path)
    note = A._passive_note(m, tmp_path, [k])
    assert note and "cutting force per chip area" in note and "Plan again" in note
    LP.append_history(m, {"key": k, "before": 2, "after": 3, "evidence": {"event": "learn: chatter-map"}}, tmp_path)
    assert A._passive_note(m, tmp_path, [k]) is None, "a test result is deliberate: the write is refused"
    assert A._passive_note(m, tmp_path, [k, "stiffness_x_n_per_mm"]) is None, "a key with no passive history refuses"
