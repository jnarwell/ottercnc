"""Acoustic feed governor: the decision rule (pure), the air-cut baseline, and the loop wired
into the job runner on the simulator. It may only ever LOWER the feed override below the
operator's setting (10 % steps, floor 50 %), step back up toward it when quiet, never stop or
move the machine, and do nothing (and say so) without audio."""
import random
import time

import pytest

import governor as gv
from governor import Baseline, FeedGovernor, GovernorLoop
from jobrun import JobRefused, JobRunner
from simgrbl import SimGrbl
from test_jobrun import finished, make_svc, wait_for, write_job, zigzag, job_text

TH = -10.0
RUNNERS = []


def feat(chatter, now, spindle=166.7, **kw):
    return {"t": now, "chatter_db": chatter, "spindle_hz": spindle, "broadband_db": -90.0, **kw}


def run(g, seq, current=100, operator=100, dt=0.1, t0=1000.0):
    """Feed a sequence of chatter values; apply ops like the runner would. -> feed per step."""
    out = []
    for i, c in enumerate(seq):
        now = t0 + i * dt
        ops, _ = g.decide(now, None if c is None else feat(c, now), current, operator)
        current = gv.apply_ops(current, ops)
        out.append(current)
    return out


def test_no_audio_does_nothing_and_says_so():
    g = FeedGovernor(TH)
    ops, why = g.decide(1000.0, None, 100, 100)
    assert ops == [] and "no audio" in why


def test_stale_audio_does_nothing():
    g = FeedGovernor(TH)
    ops, why = g.decide(1000.0, feat(0.0, 1000.0 - 2.0), 100, 100)
    assert ops == [] and "stale" in why


def test_steps_down_10_after_a_sustained_exceedance_only():
    g = FeedGovernor(TH)
    assert run(g, [0.0, 0.0]) == [100, 100]  # two frames over: not yet
    g = FeedGovernor(TH)
    assert run(g, [0.0, -50.0, 0.0, 0.0]) == [100, 100, 100, 100]  # broken streak restarts
    g = FeedGovernor(TH)
    assert run(g, [0.0] * 3) == [100, 100, 90]


def test_waits_between_steps_and_stops_at_the_floor():
    g = FeedGovernor(TH)
    feeds = run(g, [0.0] * 120)  # 12 s of loud
    assert feeds[2] == 90
    steps = [i for i in range(1, len(feeds)) if feeds[i] != feeds[i - 1]]
    assert all(b - a >= 10 for a, b in zip(steps, steps[1:]))  # >= 1 s apart at 10 Hz
    assert min(feeds) == gv.FLOOR_PCT == feeds[-1]


def test_floor_is_reached_exactly_from_an_odd_setting():
    g = FeedGovernor(TH)
    feeds = run(g, [0.0] * 60, current=57, operator=57)
    assert feeds[-1] == 50 and 47 not in feeds


def test_never_lowers_an_operator_already_below_the_floor():
    g = FeedGovernor(TH)
    assert set(run(g, [0.0] * 50, current=40, operator=40)) == {40}


def test_steps_back_up_when_quiet_but_never_above_the_operator():
    g = FeedGovernor(TH)
    feeds = run(g, [0.0] * 3 + [-60.0] * 200, operator=100)
    assert feeds[2] == 90 and feeds[-1] == 100 and max(feeds) == 100
    g = FeedGovernor(TH)
    feeds = run(g, [0.0] * 3 + [-60.0] * 200, current=95, operator=95)
    assert feeds[2] == 85 and feeds[-1] == 95 and max(feeds) == 95


def test_holds_inside_the_hysteresis_band():
    g = FeedGovernor(TH)
    feeds = run(g, [0.0] * 3 + [TH - 1.0] * 100)
    assert feeds[-1] == 90


def test_quiet_needs_to_last():
    g = FeedGovernor(TH)
    seq = [0.0] * 3 + ([-60.0] * 20 + [TH - 1.0]) * 10  # never 3 s of real quiet
    assert run(g, seq)[-1] == 90


def test_random_sequences_respect_every_limit():
    rnd = random.Random(7)
    for _ in range(200):
        g = FeedGovernor(TH)
        operator = rnd.choice([30, 50, 60, 77, 90, 100])
        current, now = operator, 1000.0
        for _ in range(300):
            now += rnd.choice([0.05, 0.1, 0.3])
            if rnd.random() < 0.02:  # the operator changes the setting mid-run
                operator = current = rnd.choice([30, 50, 60, 77, 90, 100])
            r = rnd.random()
            f = None if r < 0.05 else feat(rnd.choice([0.0, -5.0, -12.0, -60.0, None]), now)
            if f is not None and f["chatter_db"] is None:
                f["spindle_hz"] = None
            ops, _ = g.decide(now, f, current, operator)
            assert set(ops) <= {"-10", "-1", "+10", "+1"}
            new = gv.apply_ops(current, ops)
            assert new <= operator
            assert new >= min(operator, gv.FLOOR_PCT)
            if f is None:
                assert ops == []
            current = new


def test_engagement_metric_uses_its_own_field():
    g = FeedGovernor(-40.0, metric="broadband_db")
    now = 1000.0
    for i in range(3):
        ops, _ = g.decide(now + i * 0.1, feat(-80.0, now + i * 0.1, broadband_db=-30.0), 100, 100)
    assert ops == ["-10"]


def test_baseline_learns_from_an_air_cut_with_the_router_running():
    b = Baseline()
    for i in range(100):
        b.add(feat(-40.0 + (i % 10), 0.0))
    th, why = b.threshold("chatter_db")
    assert th == pytest.approx(max(-31.0 + gv.MARGIN_DB["chatter_db"], gv.MIN_THRESHOLD["chatter_db"]), abs=0.2)
    assert "air cut" in why


def test_baseline_refuses_when_the_spindle_was_off():
    b = Baseline()
    for _ in range(100):
        b.add(feat(None, 0.0, spindle=None))
    th, why = b.threshold("chatter_db")
    assert th is None and "spindle" in why


# ------------------------------------------------------------ in the job runner (simulator)
class FakeAudio:
    def __init__(self):
        self.value = -60.0
        self.alive = True

    def latest(self):
        if not self.alive:
            return None
        return feat(self.value, time.time())


@pytest.fixture
def sim_svc(tmp_path):
    s = make_svc(tmp_path, lambda: SimGrbl(banner=False))
    yield s
    for r in list(RUNNERS):
        if r.running():
            r.abort("test teardown")
            wait_for(lambda: finished(r), 5)
    RUNNERS.clear()
    if s.link:
        s.disconnect()


def homed_runner(svc, tmp_path, audio, n=200):
    jid = write_job(tmp_path / "jobs", "gov", job_text(zigzag(n, w=5.0, step=0.2)))
    svc.connect()
    svc.unlock()
    svc.home()
    svc.work_zero = {"X": -30.0, "Y": -60.0, "Z": -20.0}  # a short lead-in from home
    r = JobRunner(svc, tmp_path / "jobs")
    RUNNERS.append(r)
    r.governor = GovernorLoop(r, audio, svc.note, period_s=0.05)
    r.load(jid)
    return r


def test_governor_off_by_default_changes_nothing(sim_svc, tmp_path):
    audio = FakeAudio()
    audio.value = 0.0  # loud chatter all the way
    r = homed_runner(sim_svc, tmp_path, audio, n=40)
    r.governor.baselines[r.job.id] = {"threshold": TH, "why": "set for the test"}
    r.start("real", confirm=True)
    assert wait_for(lambda: finished(r), 60)
    assert r.feed_req == 100 and r.governor.events == []


def test_governor_lowers_through_the_operator_path_and_logs_why(sim_svc, tmp_path):
    audio = FakeAudio()
    r = homed_runner(sim_svc, tmp_path, audio)
    r.start("real", confirm=True, gov=True, gov_threshold=TH)
    assert wait_for(lambda: r.prog.get("n", 0) >= 5)
    audio.value = 0.0
    assert wait_for(lambda: r.feed_req == 90, 3)
    assert wait_for(lambda: r.status()["feed_ovr"] == 90, 2)  # Grbl's own Ov: field agrees
    ev = r.governor.events[0]
    assert ev["from"] == 100 and ev["to"] == 90 and "chatter" in ev["why"]
    assert r.feed_operator == 100
    # the operator turns it down further: the governor's ceiling follows the operator
    r.feed("-10")
    assert r.feed_operator == 80
    audio.value = -60.0
    time.sleep(0.5)
    assert r.feed_req <= 80
    audio.alive = False  # microphone gone: governor leaves the feed alone and says so
    f = r.feed_req
    time.sleep(0.5)
    assert r.feed_req == f and "no audio" in r.governor.status()["why"]
    r.abort()
    assert wait_for(lambda: finished(r), 5)


def test_governor_can_never_go_above_the_operator(sim_svc, tmp_path):
    audio = FakeAudio()
    r = homed_runner(sim_svc, tmp_path, audio)
    r.start("real", confirm=True)
    assert wait_for(lambda: r.prog.get("n", 0) >= 3)
    r.feed("-10")
    with pytest.raises(JobRefused, match="operator"):
        r.feed("+10", source="governor")
    with pytest.raises(ValueError):
        r.feed("100", source="governor")  # only relative steps
    for _ in range(4):
        r.feed("-10", source="governor")  # 90 -> 50
    with pytest.raises(JobRefused, match="floor"):
        r.feed("-1", source="governor")
    assert r.feed_req == 50 and r.feed_operator == 90
    r.abort()
    assert wait_for(lambda: finished(r), 5)


def test_real_cut_with_governor_but_no_baseline_runs_and_governor_stays_idle(sim_svc, tmp_path):
    audio = FakeAudio()
    audio.value = 0.0
    r = homed_runner(sim_svc, tmp_path, audio, n=40)
    r.start("real", confirm=True, gov=True)  # no air cut heard, no set value
    assert wait_for(lambda: finished(r), 60)
    assert r.prog["state"] == "done" and r.feed_req == 100
    assert "no threshold" in r.governor.status()["why"]


def test_air_cut_learns_the_baseline_used_by_the_real_cut(sim_svc, tmp_path):
    audio = FakeAudio()
    audio.value = -45.0
    r = homed_runner(sim_svc, tmp_path, audio, n=60)
    r.start("air")
    assert wait_for(lambda: finished(r), 60)
    b = r.governor.status()["baselines"][r.job.id]
    assert b["threshold"] == pytest.approx(max(-45.0 + gv.MARGIN_DB["chatter_db"], gv.MIN_THRESHOLD["chatter_db"]))
    r.start("real", confirm=True, gov=True)
    assert r.governor.status()["threshold"] == b["threshold"]
    r.abort()
    assert wait_for(lambda: finished(r), 5)


def _idle_frames():
    """Real C270 mic, router OFF, machine idle, 2026-12-19 lunch: the spindle detector fired on
    41 of 356 frames at random 7.4-11.6k rpm, and chatter_db ranged -17..+22 dB."""
    import csv
    from pathlib import Path
    rows = list(csv.DictReader(open(Path(__file__).parent / "fixtures" / "sound-idle-router-off-2026-12-19.csv")))
    out = []
    for i, r in enumerate(rows):
        rpm = r["rpm"] not in ("", "None") and float(r["rpm"])
        out.append({"t": 1000.0 + i * 0.1, "spindle_hz": rpm / 60 if rpm else None,
                    "chatter_db": float(r["chatter_db"]) if r["chatter_db"] not in ("", "None") else None,
                    "broadband_db": -90.0})
    return out


def test_router_off_noise_never_teaches_a_baseline():
    b = Baseline()
    for f in _idle_frames() * 4:  # even a long air cut with the router off
        b.add(f)
    th, why = b.threshold()
    assert th is None and "router ON" in why


def test_router_off_noise_never_moves_the_feed():
    """Stray spindle detections at the wrong speed are not 'the spindle': with the speed learned
    from the air cut (10k rpm, 166.7 Hz) the governor stays idle on the real idle recording,
    even with a threshold low enough that the noise crosses it."""
    g = FeedGovernor(-30.0, spindle_hz=166.7)
    current = 100
    for f in _idle_frames():
        ops, _ = g.decide(f["t"], f, current, 100)
        current = gv.apply_ops(current, ops)
        assert ops == [], f
    assert current == 100


def test_steady_spindle_air_cut_teaches_its_speed():
    b = Baseline()
    for i in range(100):
        b.add(feat(-25.0 + (i % 5), 1000 + i * 0.1, spindle=166.7 + (i % 3) * 0.5))
    th, why = b.threshold()
    assert th is not None and b.spindle_hz() == pytest.approx(167.2, abs=0.6)
