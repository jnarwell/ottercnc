"""Hunt round 2, Learn: setup checks, STOP during setup, blocked tests, the haas read."""
from learn import catalog as CAT
from learn import checks as C
from learn import observe as OB
from learn import programme as PG
from test_learn_programme import _done, router  # noqa: F401 - fixture

# ---- hunt2 learn: checks that only a person can see, STOP during setup, the mic level --------------
def test_path_is_a_persons_confirm_and_keep_out_only_claims_zones():
    t = CAT.get("lost-motion-y")
    kinds = {s.check.id: s.check.kind for s in t.setup if s.check is not None}
    assert kinds["path_clear"] == "confirm" and kinds["keep_out"] == "auto"
    ko = next(s for s in t.setup if s.check is C.KEEP_OUT)
    assert "none set" in CAT.step_text(ko) and "Clamp A" in CAT.step_text(ko, ("Clamp A",))
    assert "path" not in C.KEEP_OUT.text.lower()


def test_stop_during_setup_unpasses_idle_and_homed():
    obs = OB.machine({"connected": True, "state": "Idle", "homed": True, "tripped": "operator STOP"})
    assert obs["state"] == C.STOPPED and obs["homed"] is False
    o = C.evaluate(C.IDLE, obs)
    assert o.status == "fail" and "re-arm" in o.message


def test_mic_level_waits_for_the_gain_step(router):
    t = CAT.get("motion-timing")
    _done(router, "r1", *t.prereqs)
    PG.start("r1", "motion-timing", router)
    for e in t.equipment:
        PG.confirm("r1", e, True, root=router)
    obs = {"connected": True, "state": "Idle", "homed": True, "setup_in_keep_out": False, "mic_peak": 0.01}
    s = PG.step("r1", obs, router)
    idx = next(i for i, x in enumerate(t.setup) if x.check is not None and x.check.id == "mic_not_clipping")
    assert s["steps"][idx]["status"] == "pending"  # silence before the gain is set proves nothing
    gain = next(i for i, x in enumerate(t.setup) if x.check is not None and x.check.id == "mic_gain_set")
    PG.confirm("r1", gain, by="John Tester", root=router)
    s = PG.step("r1", obs, router)
    assert s["steps"][idx]["status"] == "pass"


def test_a_stale_approval_never_stays_on_screen(router):
    """hunt2 learn minor 1: after a reconnect / STOP / home / work zero, reading the session sends it
    back to approval with the reason, before anyone presses run."""
    from types import SimpleNamespace
    from learn import api as A
    from test_learn_run import _approved_lost_motion
    _approved_lost_motion(router)
    svc = SimpleNamespace(epoch=1, status=lambda: {"connected": True})
    app = SimpleNamespace(svc=svc, boot_id="b1", machines_root=router)
    state = PG.load_state("r1", router)
    sess = {**state["session"], "approval": {**state["session"]["approval"], "epoch": 1, "boot": "b1"}}
    PG.save_state({**state, "session": sess}, router)
    code, out = A.handle(app, "GET", "/api/learn/r1/session", {}, None, None)
    assert out["session"]["phase"] == "real_run"  # nothing changed: still approved
    svc.epoch = 2  # e.g. a STOP
    code, out = A.handle(app, "GET", "/api/learn/r1/state", {}, None, None)
    assert out["session"]["phase"] == "approval" and "work zero" in out["session"]["error"]


def test_after_a_sim_run_the_refusal_names_the_setup_spot():
    from learn import run as RUN
    s = {"sim_run": {"start_mpos": [-30.0, -92.6, -40.0]}}
    assert RUN.back_to_start(s, {"mpos": [-30.0, -92.6, -40.0]}) == ""
    msg = RUN.back_to_start(s, {"mpos": [-30.0, -44.05, -40.0]})
    assert "X -30.00, Y -92.60" in msg and "jog back" in msg


def test_a_later_failed_run_keeps_an_accepted_test_done(router):
    _done(router, "r1", "controller-settings", "lost-motion-y")
    st = PG._mark_failed(PG.load_state("r1", router), "lost-motion-y", "s2", "stopped with STOP")
    assert st["tests"]["lost-motion-y"]["status"] == "done"
    assert st["tests"]["lost-motion-y"]["last_failure"]["error"] == "stopped with STOP"
    st = PG._mark_failed(st, "scale-y", "s3", "no contact")
    assert st["tests"]["scale-y"]["status"] == "failed"


def test_stop_error_reads_as_words():
    from learn import run as RUN
    raw = "operator STOP (alarm while waiting: <Alarm|MPos:-395.600,-200.000,-30.000|Bf:14,128|FS:0,0>)"
    assert RUN.error_words(raw) == "stopped with STOP: re-arm the machine in Control, then run again"
    assert "<" not in RUN.error_words("dial lost (alarm while waiting: <Alarm|MPos:1,2,3>)")
