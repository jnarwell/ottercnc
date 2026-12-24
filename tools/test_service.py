"""MachineService over FakeGrbl: connect once, jog, stop, re-arm, plan, busy."""
import threading
import time

import pytest

from grbl import FakeGrbl
from policy import Limits, Refused
from safety import SafetyAbort
from service import Busy, MachineService
from test_twin import BENCH


@pytest.fixture
def svc(tmp_path):
    fakes = []

    def factory():
        f = FakeGrbl(banner=False)
        fakes.append(f)
        return f
    s = MachineService(factory, tmp_path, watchdog_period=0.05)
    s.fakes = fakes
    yield s
    if s.link:
        s.disconnect()


def test_connect_once_then_jog(svc):
    svc.connect()
    svc.unlock()
    svc.jog("X", 1.0, 300)
    svc.jog("Y", -0.1, 60)
    st = svc.status()
    assert st["connected"] and st["mpos"][0] == pytest.approx(1.0) and st["mpos"][1] == pytest.approx(-0.1)
    assert len(svc.fakes) == 1  # one port open for the whole session


def test_second_connect_opens_nothing(svc):
    """Connect while connected is a no-op: no second port is opened (it used to raise "already
    connected", which every caller treated as success but logged as a 409)."""
    svc.connect()
    epoch = svc.status()["epoch"]
    svc.connect()
    assert len(svc.fakes) == 1 and svc.status()["connected"] and svc.status()["epoch"] == epoch


def test_jog_limits(svc):
    svc.connect()
    svc.unlock()
    with pytest.raises(Refused):
        svc.jog("X", 20.0, 300)
    with pytest.raises(SafetyAbort):
        svc.jog("Z", -6.0, 100)
    with pytest.raises(Refused):
        svc.jog("Y", 1.0, 5000)


def test_stop_trips_and_blocks_until_rearm(svc):
    svc.connect()
    svc.unlock()
    svc.stop()
    assert svc.status()["tripped"] == "operator STOP"
    with pytest.raises(SafetyAbort):
        svc.jog("X", 0.1, 60)
    svc.rearm()
    svc.unlock()
    svc.jog("X", 0.1, 60)
    assert svc.status()["tripped"] is None


def test_uncommanded_motion_trips(svc):
    svc.connect()
    svc.fakes[0].pos[1] += 2.0
    time.sleep(0.3)
    assert "UNCOMMANDED" in (svc.status()["tripped"] or "")


def test_plan_runs_on_same_connection_and_steps(svc):
    svc.connect()
    svc.unlock()
    seen = []
    lim = Limits(0.1, 0.1, 30.0, frozenset("Y"))
    plan = ["G91 G21 G94 G1 Y0.100 F30", "G91 G21 G94 G1 Y-0.100 F30"]
    out = svc.run_plan(plan, lim, step_fn=lambda i, off, line: seen.append((i, off)), settle=0)
    assert out["ok"] and seen == [(0, 0.0), (1, pytest.approx(0.1)), (2, pytest.approx(0.0))]
    assert len(svc.fakes) == 1


def test_plan_rejected_whole_before_motion(svc):
    svc.connect()
    svc.unlock()
    lim = Limits(0.1, 0.1, 30.0, frozenset("Y"))
    with pytest.raises(Refused):
        svc.run_plan(["G91 G21 G94 G1 Y0.100 F30", "G91 G21 G94 G1 Y0.500 F30"], lim, settle=0)
    assert not any("Y0.100" in r for r in svc.fakes[0].received)


def test_busy_blocks_second_action(svc):
    svc.connect()
    svc.unlock()
    gate = threading.Event()

    def slow_step(i, off, line):
        gate.wait(1)
    lim = Limits(0.1, 0.1, 30.0, frozenset("Y"))
    t = threading.Thread(target=svc.run_plan, args=(["G91 G21 G94 G1 Y0.100 F30"], lim, slow_step, 0))
    t.start()
    time.sleep(0.2)
    with pytest.raises(Busy):
        svc.jog("X", 0.1, 60)
    gate.set()
    t.join()


def test_home_sets_machine_coords_and_closes_a_keep_out_zone(svc):
    svc.rules = BENCH  # a user-defined zone across the front of Y
    svc.connect()
    svc.unlock()
    svc.jog("Y", -5.0, 300)
    out = svc.home()
    assert out["mpos"] == (-3.0, -3.0, -3.0) and svc.status()["homed"]
    assert "$H" in svc.fakes[0].received
    assert svc.wd.tripped is None  # no false NO STATUS during the silent homing
    lo_y = svc.box["Y"][0]
    assert lo_y == pytest.approx(-456 * 0.7)
    svc.jog("Y", -10.0, 1000)  # inside: fine
    pos_y = svc.status()["mpos"][1]
    with pytest.raises(SafetyAbort, match="camera bench"):  # would enter the zone: refused before sending
        for _ in range(40):
            svc.jog("Y", -10.0, 1000)
    assert svc.status()["mpos"][1] >= lo_y - 1e-6 and svc.status()["mpos"][1] < pos_y
    with pytest.raises(SafetyAbort):
        svc.jog("X", 5.0, 300)  # back into the X switch: refused
    assert svc.wd.tripped is None


def test_hold_jog_stops_at_a_keep_out_zone(svc):
    svc.rules = BENCH
    svc.connect()
    svc.unlock()
    svc.home()
    end = time.time() + 30
    while time.time() < end and svc.holdjog._thread is None or (svc.holdjog._thread and svc.holdjog._thread.is_alive() and time.time() < end):
        svc.holdjog.hold("Y", -1, 1000.0)
        time.sleep(0.05)
    svc.holdjog.wait()
    y = svc.status()["mpos"][1]
    # it slows over the last 5 mm and stops AT the keep-out edge: no trip, no error, at_limit set
    assert svc.box["Y"][0] - 1e-6 <= y <= svc.box["Y"][0] + 0.05
    assert svc.holdjog.at_limit and not svc.link.watchdog.tripped


def test_reconnect_forgets_homing(svc):
    svc.connect()
    svc.unlock()
    svc.home()
    svc.disconnect()
    svc.connect()
    assert not svc.status()["homed"]


# ---- STOP and position: the switch is on (Jamie 2026-12-23, "capture place and carry it forward"),
# and a stop keeps homing and work zero only when its record says clean (test_stoprec.py)
def test_stop_switch_point_keeps_position_only_for_a_clean_record():
    import service
    assert service.KEEP_POSITION_AFTER_STOP is True
    assert service.stop_keeps_position(None) is False  # no record: not known clean


def test_stop_then_rearm_unhomes_and_forgets_work_zero(svc):
    # FakeGrbl resets into Alarm (as a reset while moving would): not clean, so position is forgotten
    svc.connect()
    svc.unlock()
    svc.home()
    svc.set_work_zero("XYZ")
    assert svc.box is not None and all(v is not None for v in svc.work_zero.values())
    svc.stop()
    svc.rearm()
    assert svc.box is None and svc.status()["homed"] is False  # home again before cutting
    assert all(v is None for v in svc.work_zero.values())


def test_switch_would_still_unhome_after_an_alarm(monkeypatch, svc):
    import service
    monkeypatch.setattr(service, "KEEP_POSITION_AFTER_STOP", True)
    svc.connect()
    svc.link.alarm = "ALARM:3"  # reset while moving: position lost whatever the decision
    assert service.stop_keeps_position(svc.link) is False


# ---- in-process shutdown = portd's client-loss rule (no portd on Windows)
def test_shutdown_mid_job_stops_then_lets_go_of_the_port(tmp_path):
    from jobrun import JobRunner
    from test_jobrun import home_and_zero, job_text, make_svc, wait_for, write_job, zigzag
    svc = make_svc(tmp_path, lambda: FakeGrbl(banner=False))
    home_and_zero(svc)
    r = JobRunner(svc, tmp_path / "jobs")
    r.load(write_job(tmp_path / "jobs", "z", job_text(zigzag(200, w=20.0, step=0.5))))
    r.start("air")
    assert wait_for(lambda: r.prog.get("n", 0) >= 5, 10)
    fake = svc.fakes[-1]
    svc.shutdown("test shutdown")
    assert "!" in fake.received and "\x18" in fake.received  # feed hold, then reset
    assert svc.link is None and not svc.st.connected and fake.closed


def test_shutdown_when_idle_just_disconnects(svc):
    svc.connect()
    fake = svc.fakes[0]
    svc.shutdown()
    assert "!" not in fake.received and svc.link is None
