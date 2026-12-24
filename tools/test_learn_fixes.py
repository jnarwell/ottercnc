"""Learn hunt fixes (2026-12-21): plain check words, the person's word on placing an instrument,
run kinds and readings forms, the controller read, the box check, the simulated person and sound,
motion timing of back-and-forth bursts."""
import json
import re

import numpy as np
import pytest

import serial_stats
import simaudio
import soundsuite
import suites
from audio import BLOCK, FS
from grbl import FakeGrbl
from learn import catalog as CAT
from learn import checks as C
from safety import SafetyAbort
from service import MachineService
from sim import SPIN_RPM, SimBench


def test_auto_checks_speak_plain_words():
    for chk, obs in ((C.IDLE, {"state": "Alarm"}), (C.IDLE, {"state": "Idle"}), (C.HOMED, {"homed": False}), (C.IDLE, {})):
        msg = C.evaluate(chk, obs).message
        assert "=" not in msg and "'" not in msg and "_" not in msg, msg  # hunt: "state = 'Idle' (ok == 'Idle')"
    assert "Alarm" in C.evaluate(C.IDLE, {"state": "Alarm"}).message


def test_placing_an_instrument_needs_a_person():
    for t in CAT.TESTS:
        for s in t.setup:
            if s.illustration.startswith(("dial.mount", "gauge.mount")):
                assert s.check and s.check.kind == "confirm", (t.id, s.text)  # hunt M8: never auto-passed
        if "force_gauge" in t.equipment:
            words = " ".join(s.text for s in t.setup).lower()
            assert "dial indicator" not in words, t.id  # hunt M7


def test_every_test_has_a_way_to_run_and_suites_say_if_they_move():
    for t in CAT.TESTS:
        k = CAT.run_kind(t)
        assert k in ("read", "observe", "gauge", "job", "probe", "form", "suite"), (t.id, k)
        if k == "form":
            assert CAT.form(t.id), t.id  # a readings test has its screen (hunt B3)
    assert CAT.run_kind(CAT.get("controller-settings")) == "read"
    assert CAT.moves(CAT.get("lost-motion-y")) and not CAT.moves(CAT.get("controller-settings"))
    d = CAT.to_dict(CAT.get("travel-check"))
    assert d["run"] == "form" and d["form"]


def test_travel_form_validates_in_words():
    good = {"x_min": -860, "x_max": -1, "y_min": -609, "y_max": -1, "z_min": -95, "z_max": -1}
    out = CAT.form_result("travel-check", good)
    assert out["ends"]["x"] == [-860.0, -1.0]
    with pytest.raises(ValueError) as e:
        CAT.form_result("travel-check", {**good, "x_min": 5})
    assert "_" not in str(e.value)  # a sentence, not a field id


def _travel_prof(conf="estimated"):
    return {"params": {f"travel_{a}_mm": {"value": v, "confidence": conf} for a, v in (("x", 865.0), ("y", 456.0), ("z", 95.0))}}


def test_travel_check_verifies_the_configured_travel():
    """Verify, not measure (2026-12-23): clear keeps the configured value as checked; a touch sets it
    short of where it got only with the person's number; more room steps on; a typical value verifies nothing."""
    from learn import analyses as A
    ctx = {"profile": _travel_prof(), "date": "2026-12-23", "test_id": "travel-check"}
    r = CAT.form_result("travel-check", {"x_check": "clear", "x_min": -855.0, "y_check": "touched", "y_min": -412.3,
                                         "y_travel": 407, "z_check": "more", "z_min": -93.0})
    got = {p["key"]: p for p in A.travel(r, ctx)}
    assert got["travel_x_mm"]["value"] == 865.0 and got["travel_x_mm"]["note"].startswith("verified 2026-12-23")
    assert got["travel_y_mm"]["value"] == 407.0 and "412.3" in got["travel_y_mm"]["note"]
    assert got["travel_z_mm"]["value"] == 95.0  # stepped to OtterCNC's own limit: more room than configured
    assert A.travel(CAT.form_result("travel-check", {"x_check": "more", "x_min": -850.2}), ctx)[0]["value"] == 850.2
    with pytest.raises(ValueError):  # a touched axis cannot be set past where it got
        CAT.form_result("travel-check", {"y_check": "touched", "y_min": -400.0, "y_travel": 450})
    with pytest.raises(A.NoData):  # it never got near the configured end: nothing verified
        A.travel(CAT.form_result("travel-check", {"x_check": "clear", "x_min": -600.0}), ctx)
    with pytest.raises(A.NoData, match="travel was left"):  # touched, travel kept: recorded, nothing to save
        A.travel(CAT.form_result("travel-check", {"x_check": "touched", "x_min": -855.0}), ctx)
    with pytest.raises(A.NoData, match="controller's settings"):
        A.travel(CAT.form_result("travel-check", {"x_check": "clear", "x_min": -855.0}),
                 {**ctx, "profile": _travel_prof("default")})


def test_travel_check_only_where_nothing_else_knows_the_travel():
    """A Haas or LinuxCNC keeps its own travel: no travel check, and tests after it take the control's read."""
    from learn import programme as PG
    assert CAT.fits(CAT.get("travel-check"), "Grbl 1.1f") and CAT.fits(CAT.get("travel-check"), "")
    for ctl in ("Haas VF-2 (NGC 100.21)", "linuxcnc 2.9"):
        assert "travel-check" not in [t.id for t in CAT.for_kind("mill", ctl)], ctl
    assert "linuxcnc-config" in PG.EQUIVALENT["travel-check"]


def test_read_settings_reads_and_never_writes(tmp_path):
    fakes = []
    def factory():
        f = FakeGrbl(banner=False, settings={110: 10000.0, 120: 500.0})
        fakes.append(f)
        return f
    s = MachineService(factory, tmp_path, watchdog_period=0.05)
    s.connect()
    try:
        text = s.read_settings()
        assert "$110=10000.000" in text and "$120=500.000" in text
        assert fakes[-1].settings == {110: 10000.0, 120: 500.0}
        from pathlib import Path
        log = Path(s.status()["session_dir"]) / "serial-raw.jsonl"
        sent = [json.loads(x)["data"] for x in log.read_text().splitlines() if json.loads(x)["dir"] == "tx"]
        assert "$$" in sent and not any(re.match(r"\$\d+=", x) for x in sent), sent  # reading only
    finally:
        s.disconnect()
    s2 = MachineService(lambda: FakeGrbl(banner=False, settings={}), tmp_path / "b", watchdog_period=0.05)
    s2.connect()
    try:
        with pytest.raises(SafetyAbort):
            s2.read_settings()  # nothing came back: say so, do not record an empty read
    finally:
        s2.disconnect()


def test_box_check_says_how_far_to_jog():
    from learn import run as RUN
    b = CAT.build("motion-timing", {})
    st = {"homed": True, "mpos": [-3.0, -3.0, -3.0], "box": {"X": (-860, -1), "Y": (-609, -1), "Z": (-95, -1)}}
    why = RUN.box_problem(st, list(b["tests"]))
    assert why and "Jog" in why and "mm" in why
    st["mpos"] = [-400.0, -200.0, -40.0]
    assert RUN.box_problem(st, list(b["tests"])) is None


def test_studio_sim_bench_is_inside_the_homed_box():
    b = SimBench.for_studio()
    h = b.hint()
    for k in ("dial_y", "dial_x"):
        for v in h[k]["tip"] + h[k]["pin"]:
            assert -855 < v < -5, (k, h[k])  # hunt: y_contact -0.3 was past the end of travel


def _prompts(name):
    return [p.text for t in suites.SUITES[name] for p in t.steps if type(p).__name__ == "Prompt"]


def test_simulated_person_follows_the_real_prompts():
    b = SimBench.for_studio()
    texts = [s.text for t in suites.sound_tests() for s in t.steps if type(s).__name__ == "Prompt"]
    dials = [t for t in texts if re.search(r"router dial to \d", t)]
    assert dials, "the spindle prompts changed: SimBench.operator must follow them"
    b.operator(dials[0])
    assert b.audio_context()["spindle_rpm"] == SPIN_RPM[b.spindle_dial]
    taps = [t for t in texts if "tap the" in t.lower()]
    assert taps
    b.operator(taps[0])
    assert b.audio_context()["tapping"]
    b.reset_person()
    assert b.audio_context() == {"spindle_rpm": None, "tapping": None}


def _stream(ctx, secs):
    a = simaudio.SimAudio(lambda: ctx)
    x = np.concatenate([a.block(i * BLOCK / FS) for i in range(int(secs * FS / BLOCK))])
    return x.astype(float) / (32768 if x.dtype.kind == "i" else 1)


def test_sim_audio_has_the_router_and_the_taps():
    rpm = SPIN_RPM[3]
    r = soundsuite.spindle_segment(_stream({"mpos": None, "spindle_rpm": rpm}, 4.0), rpm_hint=rpm)
    assert abs(r["rpm"] - rpm) / rpm < 0.03, r  # hunt B6 NO_AUDIO: the router was silent outside a job
    t = soundsuite.tap_segment(_stream({"mpos": None, "tapping": "bit"}, 14.0))
    assert sum(m["seen_in"] >= 3 for m in t["modes"]) >= 1, t


def test_motion_timing_times_back_and_forth_bursts(tmp_path):
    rows, t = [], 100.0
    def rx(s, dt=0.0):
        nonlocal t
        t += dt
        rows.append({"t": t, "dir": "rx", "data": s})
    def tx(s, dt=0.0):
        nonlocal t
        t += dt
        rows.append({"t": t, "dir": "tx", "data": s})
    for k in range(4):  # four 20 mm out-and-back bursts on X at F1000
        tx("G91 G21 G94 G1 X20.0000 F1000", 0.01); tx("G91 G21 G94 G1 X-20.0000 F1000", 0.001)
        rx("ok", 0.005); rx("ok", 0.001)
        rows.append({"t": t + 0.1, "dir": "tx_rt", "data": "?"})
        rx("<Run|MPos:0,0,0|FS:1000,0>", 0.1)
        rows.append({"t": t + 2.5, "dir": "tx_rt", "data": "?"})
        rx("<Idle|MPos:0,0,0|FS:0,0>", 2.5)
    p = tmp_path / "serial-raw.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows))
    out = serial_stats.analyse(str(p))
    xs = [m for m in out["moves"] if m["axis"] == "X"]
    assert len(xs) == 4 and all(m["lines"] == 2 and m["dist"] == 40.0 for m in xs), out  # hunt: "fewer than 3 timed moves"
    assert serial_stats.analyse(str(p), t0=rows[0]["t"], t1=rows[len(rows) // 2]["t"])["moves"] == xs[:2]  # one run's window


def test_x_lost_motion_reads_the_x_suite_names():
    from learn import analyses as A
    summ = {"M1-repeat-X+": {"metrics": {}}, "M2-reversal-X+": {"metrics": {"lost_motion_um": 108.7, "sd_um": 0.3}}}
    try:
        out = A.ANALYSES["lost_motion_x"]({"summaries": summ}, {})
    except A.NoData as e:
        assert "summary in the recording" not in str(e), e  # hunt: "no M2-reversal*-X summary" on every X run
    else:
        assert out[0]["key"] == "lost_motion_x_um"


def test_cutting_test_writes_its_job_and_takes_the_readings(tmp_path):
    """hunt B4: the cutting tests crashed the wizard and had no way to run; now the plan check
    checks the job, the real run writes it for Control, and the readings form gives the result."""
    from types import SimpleNamespace
    from agentapi.tasks import TaskStore
    from learn import api as A, profile as P, programme as PG, run as RUN
    from test_learn_programme import OK_OBS, _done
    P.create_machine("r1", "Router", "router", "Grbl 1.1f", tmp_path)
    _done(tmp_path, "r1", "spindle-speed", "tap-test", "stiffness-x", "controller-settings")
    s = PG.start("r1", "chatter-map", tmp_path)
    for e in s["equipment"]:
        PG.confirm("r1", e, root=tmp_path)
    for i, stp in enumerate(CAT.get("chatter-map").setup):
        if stp.check is None or stp.check.kind != "auto":
            PG.confirm("r1", i, value=3.01 if stp.check and stp.check.kind == "measure" else None, by="Jamie", root=tmp_path)
    s = PG.step("r1", OK_OBS, tmp_path)
    assert s["phase"] == "sim", s
    s = PG.step("r1", root=tmp_path)
    assert s["phase"] == "approval" and s["sim"]["ok"], s["sim"]  # the job was checked, not "needs ctx['out']"
    PG.approve("r1", "Jamie", True, tmp_path)
    app = SimpleNamespace(svc=SimpleNamespace(status=lambda: {"homed": True}), jobs=SimpleNamespace(root=tmp_path / "jobs"), machines_root=tmp_path)
    store = TaskStore()
    with pytest.raises(RUN.RunRefused):
        RUN.start(app, store, "r1", "real", tmp_path, "bot")  # a person writes it
    t = store.wait(RUN.start(app, store, "r1", "real", tmp_path, None).id, 20)
    assert t.state == "done", t.to_dict()
    s = t.result["session"]
    job = s["jobs"][0]
    assert (tmp_path / "jobs" / job["id"] / "job.nc").exists() and s["phase"] == "real_run"
    code, out = A.handle(app, "POST", "/api/learn/r1/session/submit", {},
                         {"form": {"wander": "1 0.02 0\n2 0.03 0.5\n3 0.025 0", "onsets": "1 2400\n2 2410\n3 2405"},
                          "by": "Jamie"}, None)
    assert code == 200 and out["phase"] == "review", out
    assert "chatter_lines_hz" in [p["key"] for p in out["proposals"]]


def test_a_weaker_read_never_overwrites_a_measurement(tmp_path):
    """controller $$ after a scale test: steps/mm 40 'estimated' must not replace 40 'measured'."""
    from learn import profile as P, programme as PG
    P.create_machine("r1", "Router", "router", "Grbl 1.1f", tmp_path)
    prof = P.load_profile("r1", tmp_path)
    meas = P.make_param("steps_per_mm_x", 40.0, confidence="measured", source="learn")
    d = PG.proposal_diff({**prof, "params": {**prof["params"], "steps_per_mm_x": meas}},
                         {"key": "steps_per_mm_x", "value": 40.0, "confidence": "estimated", "source": "controller $$"})
    assert d["lowers_confidence"] and not d["changes_value"]


def test_progress_ignores_the_last_runs_results():
    """A new run read the previous run's results as its own: 100 % at step 1 (seen on scale X)."""
    from types import SimpleNamespace
    from learn import run as RUN
    plans = [SimpleNamespace(est_s=60.0, test=SimpleNamespace(key="S1-block-scale-X+"))]
    old = {"test": "M2-reversal", "step": 14, "steps": 14, "results": [{"key": "M1-repeat"}, {"key": "M2-reversal"}]}
    assert RUN._progress(old, plans, None)[0] == 0.0
    now = {"test": "S1-block-scale-X+", "step": 1, "steps": 14, "results": old["results"]}
    assert 0.0 < RUN._progress(now, plans, None)[0] < 0.2
