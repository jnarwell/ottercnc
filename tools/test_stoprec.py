"""Stop records and recovery after a STOP (stoprec.py, service.py, jobrun.py carry).

Real job folders through MachineService + JobRunner + the live watchdog on SimGrbl, which resets
like Grbl 1.1: once stopped it comes back Idle at the same MPos; mid-motion it reports ALARM:3.
"""
from __future__ import annotations

import json
import time

import pytest

import stoprec
from jobrun import JobRefused, JobRunner
from simgrbl import SimGrbl
from test_jobrun import job_text, make_svc, wait_for, write_job, zigzag


# ------------------------------------------------------------ pure classification
def ev(outcome="decelerated", mpos=(-400.0, -200.0, -55.0)):
    return {"t": 100.0, "t_reset": 100.1, "outcome": outcome, "n_msgs": 0, "state": "Hold",
            "raw": "<Hold:0|MPos:-400.000,-200.000,-55.000|FS:1200,0>", "mpos": mpos}


def after(state="Idle", mpos=(-400.0, -200.0, -55.0)):
    return {"state": state, "mpos": mpos, "raw": ""}


def test_clean_only_when_the_hold_finished_and_nothing_says_otherwise():
    assert stoprec.classify(ev(), after(), ["Grbl 1.1f ['$' for help]"], None) == (True, "")
    assert stoprec.classify(ev("idle"), after(), [], None)[0] is True


_NO = object()


@pytest.mark.parametrize("case,why", [
    (dict(e=ev("timeout")), "still slowing down when the controller was reset"),
    (dict(e=ev("silent")), "did not answer"),
    (dict(e=ev("critical")), "limit alarm"),
    (dict(msgs=["ALARM:3", "Grbl 1.1f"]), "ALARM:3"),
    (dict(a=None), "did not answer after the reset"),
    (dict(a=after("Alarm")), "came back in alarm"),
    (dict(a=after(mpos=(-400.0, -200.0, -54.9))), "position changed"),
    (dict(crit="ALARM:1"), "limit alarm"),
    (dict(e=ev(mpos=None)), "no position"),
])
def test_anything_uncertain_is_not_clean(case, why):
    a = case.get("a", _NO)
    clean, w = stoprec.classify(case.get("e", ev()), after() if a is _NO else a, case.get("msgs", []), case.get("crit"))
    assert clean is False and why in w, w


def test_who_stopped_it():
    assert stoprec.who("operator STOP") == "person"
    assert stoprec.who("operator abort (job)") == "person"
    assert stoprec.who("STOP sent by claude") == "agent"
    assert stoprec.who("UNCOMMANDED motion: MPos ...") == "watchdog"
    assert stoprec.who("program aborted while moving: x") == "program"


def test_record_words_feed_and_the_persons_text(tmp_path):
    rec = stoprec.build(ev(), "operator STOP", {"work_zero": {"X": -441.2, "Y": -212.05, "Z": -54.5},
                                                  "running": {"kind": "job", "line": 517, "of_line": 1533}},
                        True, "", after())
    assert rec["feed_mm_min"] == 1200.0 and rec["spindle_rpm"] == 0.0
    assert stoprec.words(rec) == "Stopped at line 517 of 1533, X 41.20 Y 12.05 Z -0.50 in work coordinates"
    f = tmp_path / "stops.jsonl"
    stoprec.append(f, rec)
    stoprec.append(f, {**rec, "id": "stop-2"})
    out = stoprec.set_text(f, rec["id"], "  clamp lifted  ")
    assert out["what_happened"] == "clamp lifted"
    assert [r["id"] for r in stoprec.read(f)] == ["stop-2", rec["id"]]
    assert stoprec.read(f)[1]["what_happened"] == "clamp lifted"


# ------------------------------------------------------------ on the simulated controller
def sim_svc(tmp_path):
    svc = make_svc(tmp_path, lambda: SimGrbl(banner=False))
    svc.connect()
    svc.home()
    return svc


ZERO = {"X": -100.0, "Y": -150.0, "Z": -60.0}  # near home: the lead-in is short


def long_job(tmp_path, name="long"):
    # 60 zigzag rows of 20 mm at 3000 mm/min: ~25 s, long enough to stop part-way
    text = job_text(zigzag(60, w=20.0, step=1.0)).replace("F1200", "F3000")
    return write_job(tmp_path / "jobs", name, text)


def runner(svc, tmp_path, jid, zero=None):
    r = JobRunner(svc, tmp_path / "jobs")
    svc.work_zero = dict(zero or ZERO)
    r.load(jid)
    records = []
    svc.stop_context = lambda e, epoch: {"running": r.stop_context(e.get("mpos"), epoch)}
    svc.stop_listeners.append(lambda rec, ctx: (records.append(rec), r.on_stop_record(rec, ctx)))
    return r, records


def stop_mid(svc, r, records, after_lines=40):
    assert wait_for(lambda: r.prog.get("n", 0) >= after_lines, 60)
    svc.stop("operator STOP")
    assert wait_for(lambda: records and not r.running(), 15)
    return records[-1]


@pytest.fixture
def sim(tmp_path):
    svc = sim_svc(tmp_path)
    yield svc
    if svc.wd is not None:
        svc.wd.stop()
    if svc.link is not None:
        svc.link.close()


def test_clean_stop_mid_air_cut_keeps_homing_and_resumes_from_the_line(sim, tmp_path):
    r, records = runner(sim, tmp_path, long_job(tmp_path))
    r.previewed_key = r._preview_key()
    r.start("air", require_gates=True)
    rec = stop_mid(sim, r, records)
    assert rec["clean"] is True, rec
    run = rec["running"]
    assert run["kind"] == "job" and run["mode"] == "air" and run["line"] and run["of_line"] and run["gates"]["previewed"]
    assert rec["mpos"] and rec["wpos"] and rec["by"] == "person"
    sim.rearm()
    assert sim.box is not None and sim.work_zero["X"] == ZERO["X"]  # nothing to redo
    offer = r.status()["stop"]
    assert offer["clean"] and offer["why_not"] is None and offer["line"] == run["line"]
    assert r.status()["carried"]["previewed"] is True and not r.previewed()  # STOP moved the epoch
    homes = sim.homes
    r.start("air", require_gates=True, from_line=offer["line"], after_stop=offer["stop_id"])
    assert wait_for(lambda: not r.running(), 180)
    assert r.prog["state"] == "done" and sim.homes == homes  # no re-home
    assert r.air_done()  # the stopped part plus the rest: the whole air path


def test_a_resume_by_hand_alone_does_not_count_as_the_air_cut(sim, tmp_path):
    r, _ = runner(sim, tmp_path, write_job(tmp_path / "jobs", "short", job_text(zigzag(6, w=10.0))))
    r.start("air", from_line=8)
    assert wait_for(lambda: not r.running(), 60)
    assert r.prog["state"] == "done" and not r.air_done()


def test_resume_near_a_travel_limit_asks_for_a_home_first(sim, tmp_path):
    # Z zero 20 mm under the top of the box: the air path's re-entry (10.5 mm up) sits within
    # RESUME_EDGE_MM of the Z travel limit
    near = {**ZERO, "Z": sim.box["Z"][1] - 20.0}
    r, records = runner(sim, tmp_path, long_job(tmp_path), near)
    r.previewed_key = r._preview_key()
    r.start("air", require_gates=True)
    rec = stop_mid(sim, r, records, 25)
    assert rec["clean"], (rec["why_not_clean"], rec["outcome"], rec["after"], rec["mpos"])
    sim.rearm()
    with pytest.raises(JobRefused, match="travel limit.*Home"):
        r.start("air", require_gates=True, from_line=rec["running"]["line"], after_stop=rec["id"])
    sim.home()  # homed since the stop: the same zero, now trusted again
    sim.work_zero = dict(near)
    r.start("air", require_gates=True, from_line=rec["running"]["line"], after_stop=rec["id"])
    r.abort("test")


def test_real_cut_resume_needs_router_tick_and_untouched(sim, tmp_path):
    r, records = runner(sim, tmp_path, long_job(tmp_path))
    r.air_done_key = (r.job.id, r._zero_key(), r.air_mm, (), sim.epoch)  # the air cut was done
    r.start("real", confirm=True, require_gates=True)
    rec = stop_mid(sim, r, records, 30)
    assert rec["clean"] and rec["running"]["mode"] == "real" and rec["running"]["gates"]["air_done"]
    sim.rearm()
    line = rec["running"]["line"]
    with pytest.raises(JobRefused, match="router is ON"):
        r.start("real", confirm=False, require_gates=True, from_line=line, after_stop=rec["id"])
    with pytest.raises(JobRefused, match="not touched"):
        r.start("real", confirm=True, require_gates=True, from_line=line, after_stop=rec["id"])
    r.start("real", confirm=True, require_gates=True, from_line=line, after_stop=rec["id"], untouched=True)
    assert wait_for(lambda: r.prog.get("state") == "paused", 30)  # the router prompt before the plunge
    assert "router ON" in r.prog["pause"]
    r.abort("test")


def test_unclean_stop_needs_home_and_the_same_zero_before_resume(sim, tmp_path):
    r, records = runner(sim, tmp_path, long_job(tmp_path))
    r.previewed_key = r._preview_key()
    r.start("air", require_gates=True)
    assert wait_for(lambda: r.prog.get("n", 0) >= 40, 60)
    sim.link.t.hold_decel_s = 3.0  # the hold takes longer than STOP waits: reset while moving
    sim.stop("operator STOP")
    assert wait_for(lambda: records and not r.running(), 15)
    rec = records[-1]
    assert rec["clean"] is False and "ALARM:3" in (rec["why_not_clean"] or "") or "slowing" in rec["why_not_clean"]
    sim.link.t.hold_decel_s = 0.0
    sim.rearm()
    assert sim.box is None and sim.work_zero["X"] is None  # position may be lost: forgotten
    assert "Home" in r.status()["stop"]["why_not"]
    sim.home()
    with pytest.raises(JobRefused, match="work zero"):
        r.start("air", require_gates=True, from_line=rec["running"]["line"], after_stop=rec["id"])
    sim.set_work_zero_at("XYZ", (ZERO["X"], ZERO["Y"], ZERO["Z"]))  # Restore work zero
    assert r.status()["stop"]["why_not"] is None
    r.start("air", require_gates=True, from_line=rec["running"]["line"], after_stop=rec["id"])
    assert wait_for(lambda: r.prog.get("n", 0) >= 5, 30)
    r.abort("test")


def test_a_second_stop_after_an_unclean_one_cannot_keep_position(sim, tmp_path):
    r, records = runner(sim, tmp_path, long_job(tmp_path))
    r.start("air")
    assert wait_for(lambda: r.prog.get("n", 0) >= 20, 60)
    sim.link.t.hold_decel_s = 3.0
    sim.stop("operator STOP")
    assert wait_for(lambda: len(records) == 1, 15) and not records[0]["clean"]
    sim.link.t.hold_decel_s = 0.0
    time.sleep(0.3)
    sim.wd.tripped = None  # a later STOP while still stopped, the alarm cleared ($X): otherwise clean
    sim.link.t.state, sim.link.alarm = "Idle", None
    sim.stop("operator STOP")
    assert wait_for(lambda: len(records) == 2, 15)
    assert records[1]["clean"] is False and "earlier stop" in records[1]["why_not_clean"]


def test_stop_records_are_kept_with_the_job_and_the_run_log(tmp_path):
    """Through gserve.App: the run log's stops.jsonl, the job's, the person's text in both."""
    import gserve
    from camera import CameraFeed  # noqa: F401  (App needs a feed; the sim bench has one)
    from sim import SimBench
    bench = SimBench.for_studio(realistic=True)
    svc = gserve.MachineService(lambda: bench.grbl, tmp_path / "runs")
    app = gserve.App(svc, bench.feed, tmp_path / "runs", record=False, cal_path=None, jobs_root=tmp_path / "jobs",
                     positions_path=tmp_path / "pos.json", twin_dir=tmp_path / "twin")
    try:
        svc.connect()
        svc.home()
        svc.work_zero = dict(ZERO)
        app.jobs.load(long_job(tmp_path))
        app.jobs.start("air")
        assert wait_for(lambda: app.jobs.prog.get("n", 0) >= 20, 60)
        app.stop_control = "Esc key"
        app.stop("operator STOP")
        assert wait_for(lambda: svc.last_stop is not None and app.stops(job=True), 15)
        rec = app.stops(job=True)[0]
        assert rec["control"] == "Esc key" and rec["running"]["job"] == app.jobs.job.id
        app.stop_text(rec["id"], "chip packed the slot")
        assert app.stops()[0]["what_happened"] == "chip packed the slot"
        assert app.stops(job=True)[0]["what_happened"] == "chip packed the slot"
        assert json.loads((app.jobs.job.dir / "stops.jsonl").read_text().splitlines()[0])["id"] == rec["id"]
    finally:
        if svc.wd is not None:
            svc.wd.stop()
        if svc.link is not None:
            svc.link.close()


def test_a_stop_during_an_open_learn_test_names_the_test(tmp_path):
    """A Learn test moves the machine through plain moves (to the test spot): the record says the
    test was running, with the move as its step, so the person's note lands on the test."""
    import shutil
    import gserve
    from learn import programme as PG
    from sim import SimBench
    machines = tmp_path / "machines"
    shutil.copytree(gserve.HERE.parent / "machines", machines)
    PG.start("shapeoko-4xl", "lost-motion-x", machines)
    bench = SimBench.for_studio(realistic=True)
    svc = gserve.MachineService(lambda: bench.grbl, tmp_path / "runs")
    app = gserve.App(svc, bench.feed, tmp_path / "runs", record=False, cal_path=None, jobs_root=tmp_path / "jobs",
                     positions_path=tmp_path / "pos.json", twin_dir=tmp_path / "twin")
    app.machines_root = machines
    try:
        svc.connect()
        svc.home()
        assert "running" not in app._stop_context({"mpos": None}, svc.epoch)  # open, but nothing moving
        svc.st.busy = "move"   # the test's move to the test spot
        run = app._stop_context({"mpos": None}, svc.epoch)["running"]
        assert run["kind"] == "test" and run["name"] == "lost-motion-x" and run["machine"] == "shapeoko-4xl"
        assert run["move"]["kind"] == "move"
        PG.abort("shapeoko-4xl", "done here", machines)
        assert app._stop_context({"mpos": None}, svc.epoch)["running"]["kind"] == "move"  # closed: just a move
        svc.st.busy = None
    finally:
        if svc.wd is not None:
            svc.wd.stop()
        if svc.link is not None:
            svc.link.close()
