import json

import pytest

from learn import api, catalog
from learn import profile as P
from learn import programme as PG

OK_OBS = {"state": "Idle", "homed": True, "setup_in_keep_out": False, "dial_conf": 1.8, "mic_peak": 0.4,
          "gauge_readable": True, "work_zero_set": True, "connected": True}
REV = {"M1-repeat": {"metrics": {"sigma_um": 0.4}},
       "M2-reversal": {"metrics": {"lost_motion_um": 3.3, "in_um": [0.0] * 10, "out_um": [3.3] * 10,
                                   "sigma_in_um": 0.3, "sigma_out_um": 0.4}}}


@pytest.fixture
def router(tmp_path):
    P.create_machine("r1", "Router", "router", "Grbl 1.1f", tmp_path)
    return tmp_path


def _done(root, mid, *tests):
    st = PG.load_state(mid, root)
    PG.save_state({**st, "tests": {**st["tests"], **{t: {"status": "done", "date": P.today()} for t in tests}}}, root)


def _to_setup_done(root, mid, test_id, by="Jamie"):
    s = PG.start(mid, test_id, root)
    for e in s["equipment"]:
        s = PG.confirm(mid, e, root=root)
    assert s["phase"] == "setup"
    t = catalog.get(test_id)
    for i, st in enumerate(t.setup):
        if st.check is None or st.check.kind != "auto":
            value = 3.01 if st.check is not None and st.check.kind == "measure" else None
            s = PG.confirm(mid, i, value=value, by=by, root=root)
    return PG.step(mid, OK_OBS, root)


def test_new_router_starts_with_the_controller_and_cuts_metal_last(router):
    rec = PG.recommend(P.load_profile("r1", router), PG.load_state("r1", router))
    ids = [r["id"] for r in rec]
    assert ids[0] == "controller-settings"
    ready = [r for r in rec if not r["blocked_by"]]
    assert [r["id"] for r in ready] == ["controller-settings", "spindle-speed"]
    blocked = [r for r in rec if r["blocked_by"]]
    assert all(rec.index(b) > rec.index(r) for b in blocked for r in ready)
    _done(router, "r1", "controller-settings", "spindle-speed", "tap-test")
    rec = [r for r in PG.recommend(P.load_profile("r1", router), PG.load_state("r1", router)) if not r["blocked_by"]]
    order = [r["id"] for r in rec]
    metal = [i for i, r in enumerate(rec) if r["cuts_metal"]]
    no_metal = [i for i, r in enumerate(rec) if not r["cuts_metal"]]
    assert metal and max(no_metal) < min(metal), order
    assert order.index("lost-motion-x") < order.index("blind-matrix")


def test_owned_equipment_moves_tests_up(router):
    _done(router, "r1", "controller-settings")
    base = {r["id"]: r["score"] for r in PG.recommend(P.load_profile("r1", router), PG.load_state("r1", router))}
    PG.set_equipment_owned("r1", ["force_gauge", "pin_quarter", "camera"], router)
    own = {r["id"]: r["score"] for r in PG.recommend(P.load_profile("r1", router), PG.load_state("r1", router))}
    assert own["stiffness-x"] > base["stiffness-x"]


def test_measured_keys_drop_out_and_stale_comes_back(router):
    prof = P.apply_update("r1", {"lost_motion_y_um": P.make_param("lost_motion_y_um", 3.3, confidence="measured",
                                                                  source="x")}, {}, "t", router)
    _done(router, "r1", "controller-settings", "lost-motion-y")
    ids = [r["id"] for r in PG.recommend(prof, PG.load_state("r1", router))]
    assert "lost-motion-y" not in ids
    st = PG.load_state("r1", router)
    st["tests"]["lost-motion-y"]["date"] = "2020-01-01"
    assert "lost-motion-y" in [r["id"] for r in PG.recommend(prof, st)]


def test_prereqs_block_start(router):
    with pytest.raises(PG.LearnError, match="runs after Read the controller's settings") as e:
        PG.start("r1", "lost-motion-y", router)
    assert "controller-settings" not in str(e.value)  # titles, never raw ids (hunt2 learn M6)
    with pytest.raises(PG.LearnError):
        PG.start("r1", "no-such-test", router)


def test_real_run_needs_setup_sim_and_a_named_human(router):
    _done(router, "r1", "controller-settings")
    s = PG.start("r1", "lost-motion-y", router)
    with pytest.raises(PG.LearnError):
        PG.approve("r1", "Jamie", True, router)  # still in equipment
    with pytest.raises(PG.LearnError):
        PG.submit("r1", {"summaries": REV}, router)
    for e in s["equipment"]:
        PG.confirm("r1", e, root=router)
    with pytest.raises(PG.LearnError, match="checked by the machine"):
        PG.confirm("r1", 1, by="Jamie", root=router)  # 'homed' is an auto check
    with pytest.raises(PG.LearnError, match="who confirms"):
        PG.confirm("r1", 2, root=router)
    s = PG.step("r1", {**OK_OBS, "dial_conf": 0.5}, router)
    assert s["phase"] == "setup"
    t = catalog.get("lost-motion-y")
    for i, st in enumerate(t.setup):
        if st.check is None or st.check.kind != "auto":
            PG.confirm("r1", i, by="Jamie", root=router)
    s = PG.step("r1", {**OK_OBS, "dial_conf": 0.5}, router)
    assert s["phase"] == "setup"  # dial not locked: no further
    s = PG.step("r1", OK_OBS, router)
    assert s["phase"] == "sim"
    with pytest.raises(PG.LearnError):
        PG.approve("r1", "Jamie", True, router)  # sim not run
    s = PG.step("r1", root=router)
    assert s["phase"] == "approval" and s["sim"]["ok"]
    with pytest.raises(PG.LearnError):
        PG.submit("r1", {"summaries": REV}, router)
    for by, human in (("agent", False), ("", True), ("Jamie", "yes")):
        with pytest.raises(PG.LearnError):
            PG.approve("r1", by, human, router)
    with pytest.raises(api.ApiError):
        api.session_approve("r1", "an agent", root=router)  # human defaults to False
    s = PG.approve("r1", "Jamie", True, router)
    assert s["phase"] == "real_run" and s["approval"]["by"] == "Jamie"
    with pytest.raises(PG.LearnError, match="simulated"):
        PG.submit("r1", {"summaries": REV, "sim": True}, router)
    s = PG.submit("r1", {"summaries": REV}, router, source="2026-12-20/runs/x")
    assert s["phase"] == "review"
    (prop,) = s["proposals"]
    assert prop["key"] == "lost_motion_y_um" and prop["raises_confidence"]
    assert prop["before"]["confidence"] == "default" and prop["after"]["value"] == 3.3
    s = PG.accept("r1", root=router, by="Jamie")
    assert s["phase"] == "done"
    p = P.load_profile("r1", router)["params"]["lost_motion_y_um"]
    assert p["confidence"] == "measured" and p["source"] == "2026-12-20/runs/x"
    hist = P.read_history("r1", router)
    assert hist[-1]["evidence"]["approved_by"] == "Jamie" and hist[-1]["evidence"]["test"] == "lost-motion-y"
    assert PG.programme_state("r1", router)["tests"]["lost-motion-y"]["status"] == "done"


def test_session_survives_a_restart(router):
    _done(router, "r1", "controller-settings")
    s = PG.start("r1", "lost-motion-x", router)
    PG.confirm("r1", s["equipment"] and next(iter(s["equipment"])), root=router)
    on_disk = json.loads((router / "r1" / "learn_state.json").read_text())["session"]
    # a new process sees exactly the same session, and carries on from it
    assert PG.current("r1", router) == on_disk
    assert sum(on_disk["equipment"].values()) == 1 and on_disk["phase"] == "equipment"
    with pytest.raises(PG.LearnError, match="still in"):
        PG.start("r1", "lost-motion-x", router)
    for e in on_disk["equipment"]:
        PG.confirm("r1", e, root=router)
    assert api.session_get("r1", router)["phase"] == "setup"
    s = PG.abort("r1", "dial not here", router)
    assert s["phase"] == "aborted"
    assert PG.programme_state("r1", router)["tests"]["lost-motion-x"]["status"] == "never"
    PG.start("r1", "lost-motion-x", router)  # a new one may start after the abort


def test_measured_plate_reaches_the_builder_and_failed_analysis_stays_retryable(router, tmp_path):
    _done(router, "r1", "controller-settings", "spindle-speed", "tap-test", "stiffness-x")
    s = _to_setup_done(router, "r1", "chatter-map")
    assert s["context"]["plate_thickness_mm"] == 3.01
    assert s["phase"] == "sim"
    PG.save_state({**PG.load_state("r1", router),
                   "session": {**s, "context": {**s["context"], "out": str(tmp_path / "job")}}}, router)
    s = PG.step("r1", root=router)
    assert s["sim"]["ok"] and (tmp_path / "job" / "job.nc").exists()
    PG.approve("r1", "Jamie", True, router)
    s = PG.submit("r1", {"sound": [], "wander": []}, router)
    # audit 1, A1: no dead end - the approved session stays in real_run, the test shows the failure
    assert s["phase"] == "real_run" and s["retryable"] and s["attempts"] == 1 and s["error"]
    assert PG.programme_state("r1", router)["tests"]["chatter-map"]["status"] == "failed"
    s = PG.record_run("r1", "real", {"ok": False, "error": "dial lost"}, router)
    assert s["phase"] == "real_run" and s["attempts"] == 2 and s["last_run"]["error"] == "dial lost"
    s = PG.submit("r1", {"sound": [], "wander": []}, router)  # and it can be submitted again
    assert s["phase"] == "real_run" and s["attempts"] == 3


def test_reject_keeps_the_profile(router):
    _done(router, "r1", "controller-settings")
    _to_setup_done(router, "r1", "lost-motion-y")
    PG.step("r1", root=router)
    PG.approve("r1", "Jamie", True, router)
    PG.submit("r1", {"summaries": REV}, router)
    before = P.load_profile("r1", router)
    n = len(P.read_history("r1", router))
    assert api.propose_update("r1", router)[0]["key"] == "lost_motion_y_um"
    api.reject_update("r1", "Jamie", "dial was loose", router)
    assert P.load_profile("r1", router) == before and len(P.read_history("r1", router)) == n


def test_api_lists_and_errors(router):
    assert api.list_machines(router)[0]["id"] == "r1"
    assert any(t["id"] == "chatter-map" for t in api.catalog("router")["tests"])
    assert not any(t["id"] == "chatter-map" for t in api.catalog("printer")["tests"])
    with pytest.raises(api.ApiError):
        api.get_profile("nope", router)
    st = api.programme_state("r1", router)
    assert st["next"]["id"] == "controller-settings"


def _reviewing(root):
    _done(root, "r1", "controller-settings")
    _to_setup_done(root, "r1", "lost-motion-y")
    PG.step("r1", root=root)
    PG.approve("r1", "Jamie", True, root)
    PG.submit("r1", {"summaries": REV}, root)


def _http_reject(root, *, simulated, own_copy=True):
    from types import SimpleNamespace
    bench = SimpleNamespace(hint=lambda: {"note": "simulated"}) if simulated else None
    app = SimpleNamespace(machines_root=root if own_copy else None, sim_bench=bench)
    code, out = api.handle(app, "POST", "/api/learn/r1/reject", {}, {"by": "Jamie"}, None)
    assert code == 200, out


@pytest.mark.parametrize("simulated", [True, False])
def test_a_practice_run_unlocks_what_waits_for_it_and_keeps_nothing(router, simulated):
    """On the simulator nothing is saved, so without this no test after the first could ever be practised.
    Turning a result down on a real machine still leaves the next test waiting."""
    from learn import calibrated
    _reviewing(router)
    st = PG.load_state("r1", router)
    before, n = P.load_profile("r1", router), len(P.read_history("r1", router))
    waits = next(t for t in catalog.for_kind("router", "Grbl 1.1f") if "lost-motion-y" in t.prereqs)
    assert "lost-motion-y" in PG._prereq_ok(st, waits, None)
    _http_reject(router, simulated=simulated)
    st = PG.load_state("r1", router)
    assert PG.test_status(st, catalog.get("lost-motion-y")) == ("practised" if simulated else "never")
    assert ("lost-motion-y" in PG._prereq_ok(st, waits, None)) is (not simulated)
    assert P.load_profile("r1", router) == before and len(P.read_history("r1", router)) == n
    assert calibrated.router_why("r1", router)   # practice is never a calibration
