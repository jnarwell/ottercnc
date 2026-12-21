"""End to end on the simulated bench: touch-off, suites, analyses, calibration hand-off."""
import json

import pytest

import suites as S
from calib import Calibration
from dialmeter import DialMeter
from executor import Executor
from service import MachineService
from sim import SimBench


@pytest.fixture
def bench(tmp_path):
    b = SimBench()
    svc = MachineService(lambda: b.grbl, tmp_path, watchdog_period=0.05)
    svc.connect()
    svc.unlock()
    meter = DialMeter()
    b.feed.subscribe(meter.on_frame)
    b.feed.start()
    import time
    time.sleep(0.3)
    answers = iter([0.0, 3.3, 6.6, 0.0] + [10, 20, 30, 20, 10] * 3)
    ex = Executor(svc, b.feed, meter, tmp_path / "runs", Calibration(settle_s=0.05, n_frames=3),
                  ask=lambda p: next(answers) if p.field else None)
    yield b, svc, ex
    b.feed.stop()
    if svc.link:
        svc.disconnect()


def test_touch_off_sets_p0_and_is_repeatable(bench):
    b, svc, ex = bench
    res = ex.run_suite("t", [S.m_repeat(n=3), S.m_repeat(n=3)])
    assert all(r["ok"] for r in res), res
    tos = [json.loads((__import__("pathlib").Path(r["dir"]) / "summary.json").read_text())["touch"][0] for r in res]
    assert abs(tos[0]["contact_mpos"] - tos[1]["contact_mpos"]) <= 0.05 + 1e-9
    assert tos[1]["fast_mm"] > 0  # second touch-off used the known contact
    assert "repeatability" in res[0]["headline"]


def test_crown_sweep_recovers_gain(bench):
    b, svc, ex = bench
    res = ex.run_suite("t", [S.cal_gain_crown(step=0.15)])
    assert res[0]["ok"], res
    s = json.loads((__import__("pathlib").Path(res[0]["dir"]) / "summary.json").read_text())
    assert s["metrics"]["cosine_factor"] == pytest.approx(0.84, abs=0.04)
    assert s["metrics"]["crown_mm"] == pytest.approx(0.1, abs=0.05)
    assert ex.cal.um_per_div == pytest.approx(12.7 / 0.84, rel=0.05)  # handed on to later tests


def test_noise_ticks_and_eye(bench):
    b, svc, ex = bench
    res = ex.run_suite("t", [S.cal_free_noise(seconds=2), S.cal_dial_scale(),
                             S.cal_contact_noise(seconds=2), S.cal_reader_vs_eye()])
    assert all(r["ok"] for r in res), res
    assert ex.cal.noise_div is not None and ex.cal.noise_div < 0.3
    assert ex.cal.tick_residual_div is not None


def test_machine_suite_short(bench):
    b, svc, ex = bench
    res = ex.run_suite("t", [S.m_reversal(n=3), S.m_step_loop(loops=1), S.m_speed(feeds=(30, 300), reps=1),
                             S.m_excursion(dists=(1, 5), reps=1)])
    assert all(r["ok"] for r in res), [r["error"] for r in res]
    assert "lost motion" in res[0]["headline"] and "measured/commanded" in res[1]["headline"]


def test_stop_during_hold_aborts_and_keeps_data(bench):
    b, svc, ex = bench
    import threading
    import time
    def stop_in_hold():
        while not ex.state.get("hold"):
            time.sleep(0.05)
        time.sleep(0.5)
        svc.stop()
    threading.Thread(target=stop_in_hold, daemon=True).start()
    res = ex.run_suite("t", [S.cal_contact_noise(seconds=20), S.m_repeat(n=2)])
    assert len(res) == 1 and not res[0]["ok"] and "operator STOP" in res[0]["error"]
    assert (__import__("pathlib").Path(res[0]["dir"]) / "readings.csv").exists()


def test_preflight_refuses_whole_suite_before_motion(bench):
    from program import Fence, Read, Test, TouchOff, into
    b, svc, ex = bench
    bad = Test("bad", "bad", "", "", "repeat", (TouchOff(), into(S.TY, 0.5, 10), Read("x")),
               fence=Fence(max_in_mm=0.25))
    from policy import Refused
    with pytest.raises(Refused):
        ex.run_suite("t", [S.m_repeat(n=2), bad])
    assert not any("G1" in r for r in b.grbl.received)


def _metrics(r):
    return json.loads((__import__("pathlib").Path(r["dir"]) / "summary.json").read_text())["metrics"]


def _bench_with(tmp_path, on_prompt):
    b = SimBench()
    svc = MachineService(lambda: b.grbl, tmp_path, watchdog_period=0.05)
    svc.connect()
    svc.unlock()
    meter = DialMeter()
    b.feed.subscribe(meter.on_frame)
    b.feed.start()
    import time
    time.sleep(0.3)
    ex = Executor(svc, b.feed, meter, tmp_path / "runs", Calibration(settle_s=0.05, n_frames=3),
                  ask=lambda p: on_prompt(b, p))
    return b, svc, ex


def test_shim_gain_recovers_cosine(tmp_path):
    shim_mm = 0.10

    def on_prompt(b, p):
        if p.field == "shim_mm":
            return shim_mm
        if "Slide the shim" in p.text:
            b.y_contact += shim_mm
        elif "Take the shim out" in p.text:
            b.y_contact -= shim_mm
        return None
    b, svc, ex = _bench_with(tmp_path, on_prompt)
    try:
        res = ex.run_suite("g", S.suites()["gain"])
    finally:
        b.feed.stop()
        svc.disconnect()
    assert res[0]["ok"], res[0].get("error")
    um = _metrics(res[0])["um_per_div"]
    assert abs(um - 12.7 / b.cosine) < 0.4, res[0]["headline"]
    assert abs(ex.cal.um_per_div - um) < 0.01 and "shim" in ex.cal.gain_source


def test_shim_too_thick_stops_before_moving(tmp_path):
    b, svc, ex = _bench_with(tmp_path, lambda b, p: 0.5 if p.field == "shim_mm" else None)
    try:
        res = ex.run_suite("g", S.suites()["gain"])
    finally:
        b.feed.stop()
        svc.disconnect()
    assert not res[0]["ok"] and "outside" in res[0]["error"]
    assert b.grbl.pos == [0.0, 0.0, 0.0]


def test_block_scale_reads_two_inches(tmp_path):
    def on_prompt(b, p):
        if "Turn the block" in p.text:
            b.y_contact += 50.8
        return None
    b, svc, ex = _bench_with(tmp_path, on_prompt)
    try:
        res = ex.run_suite("s", S.suites()["scale"])
    finally:
        b.feed.stop()
        svc.disconnect()
    assert res[0]["ok"], res[0].get("error")
    m = _metrics(res[0])
    assert abs(m["error_um"]) < 15, res[0]["headline"]  # sim has no scale error; gain is nominal
    assert len(m["lengths_mm"]) == 4


def test_block_not_turned_aborts_without_crash(tmp_path):
    b, svc, ex = _bench_with(tmp_path, lambda b, p: None)  # block left short side: no contact
    try:
        res = ex.run_suite("s", S.suites()["scale"])
    finally:
        b.feed.stop()
        svc.disconnect()
    assert not res[0]["ok"] and "no contact" in res[0]["error"]


def test_every_suite_passes_preflight():
    from program import preflight
    keys = []
    for setup in S.SETUPS:
        for name, tests in S.suites(setup).items():
            for t in tests:
                preflight(t)
                if t.contact:
                    keys.append(t.key)
                if t.contact:  # every move into the tip is along the setup's axis
                    assert t.touch.axis == S.SETUPS[setup][1].axis and t.touch.toward == S.SETUPS[setup][1].toward
    assert len(keys) == len(set(keys))


def test_reader_switching_needle_end_is_marked_not_fatal(tmp_path):
    holder = {}

    def on_prompt(b, p):
        if p.field == "shim_mm":
            return 0.1
        holder["ex"].meter.reseeds += 1  # what a mid-test end switch looks like to the executor
        return None
    b, svc, ex = _bench_with(tmp_path, on_prompt)
    holder["ex"] = ex
    try:
        res = ex.run_suite("g", S.suites()["gain"])
    finally:
        b.feed.stop()
        svc.disconnect()
    assert res[0]["ok"], res[0].get("error")
    assert any("READER_SWITCHED_END" in f for f in res[0]["flags"])


def test_missing_reading_does_not_kill_the_run(bench, monkeypatch):
    from dialmeter import Unreadable
    b, svc, ex = bench
    real, calls = ex._read, {"n": 0}

    def flaky(settle, n):
        if settle is None and n is None:
            calls["n"] += 1
            if calls["n"] == 3:  # 1 = touch-off P0, 2 = "P0 0", 3 = "P0 1"
                raise Unreadable("dial unreadable: 0/3 good frames in 5s")
        return real(settle, n)
    monkeypatch.setattr(ex, "_read", flaky)
    res = ex.run_suite("t", [S.m_repeat(n=4)])
    assert res[0]["ok"], res[0].get("error")
    assert any("MISSING_READINGS: 1" in f for f in res[0]["flags"])
    rows = list(__import__("csv").DictReader((__import__("pathlib").Path(res[0]["dir"]) / "readings.csv").open()))
    assert [r["div"] for r in rows if r["label"] == "P0 1"] == [""]
