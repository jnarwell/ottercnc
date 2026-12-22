"""Keep-out zones and the home checklist are per machine and user-defined: no machine (the owner's
Shapeoko included) has a zone by default; every machine starts with the generic checklist.
D2: saved positions belong to a machine id; the simulator gets its own (empty) list."""
from __future__ import annotations

import json

import pytest

import machine_rules as MR
from agentapi.testing import req, sim_app_server
from grbl import FakeGrbl
from jobrun import JobRefused, JobRunner
from moveplan import plan_move
from positions import PositionError, Positions
from safety import SafetyAbort
from service import homed_box
from studioapi import settings as S
from test_jobrun import home_and_zero, job_text, make_svc, write_job

HOME = (-3.0, -3.0, -3.0)
ZONE = {"name": "vise", "why": "the vise jaws", "x": [-300.0, -200.0], "y": [-250.0, -150.0], "z": None}
ZERO = {"X": None, "Y": None, "Z": None}


# ---------------------------------------------------------------- rules
@pytest.mark.parametrize("mid", [None, "shapeoko4xl", "shapeoko-4xl", "my-router"])
def test_no_machine_has_zones_by_default(tmp_path, monkeypatch, mid):
    monkeypatch.setenv("STUDIO_SETTINGS", str(tmp_path / "s.json"))
    if mid:
        S.update(None, {"machines": [{"id": mid, "connection": {"kind": "this-server"}}]})
    r = S.machine_rules(None)
    assert r.keep_out == () and r.home_checklist == ("Path clear", "Hand near STOP")


def test_no_zones_moves_anywhere_in_the_homed_box():
    box = homed_box(HOME)
    assert box["Y"][0] == pytest.approx(-456.0 + 2.0)  # the whole travel, ends kept off
    for corner in ((-862.0, -453.0, -92.0), (-2.0, -453.0, -92.0), (-862.0, -2.0, -2.0), (-430.0, -440.0, -50.0)):
        p = plan_move({"target": dict(zip("xyz", corner))}, (-400.0, -150.0, -3.0), box, ZERO)
        assert p.ok, (corner, p.why)


def test_user_rules_from_settings():
    r = MR.resolve({"keep_out": [ZONE], "home_checklist": ["Dust boot off"]})
    assert r.home_checklist == ("Dust boot off",)
    box = homed_box(HOME, r)
    assert box["Y"][0] == pytest.approx(-454.0)  # an interior zone does not shrink the box
    assert MR.segment_hits((-350, -200, -50), (-150, -200, -50), r.keep_out).name == "vise"
    assert MR.segment_hits((-350, -100, -50), (-150, -100, -50), r.keep_out) is None


@pytest.mark.parametrize("bad", [{"keep_out": [{"name": "x"}]}, {"keep_out": [{"name": "x", "y": [5, 1]}]},
                                 {"keep_out": [ZONE, ZONE]}, {"home_checklist": ["", "a"]}, {"other": 1}])
def test_bad_rules_refused(bad):
    with pytest.raises(MR.RulesError):
        MR.parse(bad)


def test_settings_store_machine_rules(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_SETTINGS", str(tmp_path / "s.json"))
    st = S.update(None, {"machines": [{"id": "my-router", "connection": {"kind": "this-server"},
                                       "rules": {"keep_out": [ZONE], "home_checklist": ["Path clear"]}}]})
    assert st["machines"][0]["rules"]["home_checklist"] == ["Path clear"]
    assert S.machine_rules(None).keep_out[0].name == "vise"
    with pytest.raises(S.SettingsError):
        S.update(None, {"machines": [{"id": "x", "rules": {"keep_out": "all"}}]})


def test_interior_zone_refuses_a_job_that_crosses_it(tmp_path):
    svc = make_svc(tmp_path, lambda: FakeGrbl(banner=False))
    svc.rules = MR.resolve({"keep_out": [ZONE]})
    try:
        home_and_zero(svc, {"X": -350.0, "Y": -200.0, "Z": -60.0})
        jid = write_job(tmp_path / "jobs", "across", job_text([(0, 0), (200, 0), (200, 5), (0, 0)]))
        r = JobRunner(svc, tmp_path / "jobs")
        r.load(jid)
        with pytest.raises(JobRefused, match="vise"):
            r.plan("air", False)
    finally:
        svc.disconnect()


def test_go_to_plan_refuses_crossing_a_mid_bed_zone():
    box = homed_box(HOME, MR.resolve({"keep_out": [ZONE]}))
    p = plan_move({"target": {"x": -150, "y": -200, "z": -50}}, (-350.0, -200.0, -50.0), box, ZERO, )
    assert not p.ok and any("vise" in w for w in p.why)
    ok = plan_move({"target": {"x": -150, "y": -100}}, (-350.0, -100.0, -3.0), box, ZERO)
    assert ok.ok, ok.why


def test_step_jog_and_hold_jog_room_stop_at_a_mid_bed_zone(tmp_path):
    svc = make_svc(tmp_path, lambda: FakeGrbl(banner=False))
    svc.rules = MR.resolve({"keep_out": [{"name": "vise", "x": [-300.0, -200.0], "y": [-250.0, -150.0]}]})
    try:
        svc.connect()
        svc.unlock()
        svc.home()  # FakeGrbl homes to (-3, -3, -3); move to X -195 at Y -200, beside the vise
        for _ in range(19):
            svc.jog("X", -10.0, 3000)
        svc.jog("Y", -10.0, 3000)
        for _ in range(19):
            svc.jog("Y", -10.0, 3000)
        svc.jog("X", -2.0, 3000)
        pos = svc.status()["mpos"]
        assert pos[0] == pytest.approx(-195.0) and pos[1] == pytest.approx(-203.0)
        assert svc.jog_room()["X"][0] == pytest.approx(5.0)  # hold jog stops at the zone's edge
        with pytest.raises(SafetyAbort, match="vise"):
            svc.jog("X", -10.0, 3000)
    finally:
        svc.disconnect()


def test_catalog_keep_out_step_names_the_zones():
    from learn import catalog as CAT
    t = next(t for t in CAT.TESTS if any(s.text == CAT.PATH_CLEAR for s in t.setup))
    plain = [s["text"] for s in CAT.to_dict(t)["setup"] if s["check"] and s["check"]["id"] == "keep_out"]
    named = [s["text"] for s in CAT.to_dict(t, ("vise",))["setup"] if s["check"] and s["check"]["id"] == "keep_out"]
    # round 2: "Nothing in the machine's path" is the person's own check; the keep-out step only claims
    # the zones, and says so when the machine has none
    assert plain == [f"{CAT.KEEP_OUT_TEXT} (this machine has none set)"]
    assert named == [f"{CAT.KEEP_OUT_TEXT} (vise)"]
    path = [s for s in CAT.to_dict(t)["setup"] if s["text"] == CAT.PATH_CLEAR]
    assert path and all(s["check"]["id"] != "keep_out" for s in path)


# ---------------------------------------------------------------- on a server: the zones API
def test_server_machine_has_no_zones_and_the_generic_checklist(tmp_path):
    with sim_app_server(tmp_path) as (port, app):
        m = req(port, "GET", "/api/machines")[1][0]
        assert m["home_checklist"] == ["Path clear", "Hand near STOP"] and m["keep_out"] == []
        app.svc.connect()
        app.svc.unlock()
        app.svc.home()
        assert app.svc.box["Y"][0] < -440
        app.svc.disconnect()


def test_zones_api_add_edit_remove_and_checklist(tmp_path):
    with sim_app_server(tmp_path) as (port, app):
        base = "/api/studio/machines/shapeoko4xl"
        assert req(port, "GET", base + "/rules")[1]["keep_out"] == []
        app.svc.connect()
        app.svc.unlock()
        app.svc.home()
        bench = {"name": "camera bench", "why": "cameras", "y": [-456.0, -319.2]}
        code, out = req(port, "POST", base + "/keep-out", bench)
        assert code == 200 and out["keep_out"][0]["name"] == "camera bench"
        assert app.svc.box["Y"][0] == pytest.approx(-319.2)  # applied without re-homing
        code, out = req(port, "POST", base + "/keep-out", {**bench, "y": [-456.0, -400.0]})  # edit by name
        assert code == 200 and len(out["keep_out"]) == 1 and app.svc.box["Y"][0] == pytest.approx(-400.0)
        assert req(port, "POST", base + "/keep-out", {"name": "bad", "y": [3, 1]})[0] == 400
        code, out = req(port, "POST", base + "/home-checklist", {"items": ["Dust boot up", "Hand near STOP"]})
        assert code == 200 and req(port, "GET", "/api/machines")[1][0]["home_checklist"][0] == "Dust boot up"
        code, out = req(port, "POST", base + "/keep-out/camera%20bench/remove", {})
        assert code == 200 and out["keep_out"] == [] and app.svc.box["Y"][0] < -440
        assert req(port, "POST", base + "/keep-out/camera%20bench/remove", {})[0] == 400
        code, _ = req(port, "POST", base + "/keep-out", bench, agent="claude")
        assert code == 403  # zones belong to the person at the machine
        app.svc.disconnect()


# ---------------------------------------------------------------- D2: positions per machine
def test_positions_belong_to_a_machine(tmp_path):
    f = tmp_path / "positions.json"
    f.write_text(json.dumps({"frame": "MPos", "positions": [{"name": "gauge setup", "mpos": [-1, -1, -1]}]}))
    assert [p["name"] for p in Positions(f, machine="shapeoko4xl").list()] == ["gauge setup"]  # legacy = owner
    assert Positions(f, machine="sim").list() == []
    with pytest.raises(PositionError, match="belongs to"):
        Positions(f, machine="sim").save("mine", [-2, -2, -2])


def test_sim_server_starts_with_its_own_empty_positions(tmp_path, monkeypatch):
    import gserve
    real = tmp_path / "positions.json"
    real.write_text(json.dumps({"frame": "MPos", "positions": [{"name": "audit mid", "mpos": [-1, -1, -1]}]}))
    monkeypatch.setattr(gserve, "POSITIONS", real)
    monkeypatch.setattr(gserve, "ROOT", tmp_path)
    path, machine = gserve.sim_positions()
    assert machine == gserve.SIM_MACHINE_ID
    assert Positions(path, machine=machine).list() == []
