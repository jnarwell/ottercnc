"""Cancel and Abort of a learn run that moves the machine stop it as STOP does (hunt2 learn B1, M1).

On the simulated machine (sim.SimBench with SimGrbl, as gserve --sim, through the real MachineService, executor and App): a run
of the motion-timing moves (X back and forth from the home corner, 20 mm at 1000 mm/min, queued back to back) is
stopped three ways mid-move: STOP, Cancel (POST .../tasks/<id>/cancel) and Abort (POST
.../session/abort). Each time the axes must come to rest within the time STOP takes (plus the
0.05 s status poll), the run must end, and no run may be left holding the machine or waiting on a
prompt. Before the fix Cancel let the buffered moves run on for ~4 s with reversals and Abort left
the whole remaining test running.
"""
import time

import pytest

import gserve
from agentapi.tasks import SHARED
from learn import api as A
from learn import profile as P
from learn import programme as PG
from learn import run as RUN
from program import Fence, Move, Path, Prompt, preflight
from program import Test as Program
from service import MachineService
from sim import SimBench

MID = "r1"


def _moves_test() -> Program:
    steps = (Prompt("Router OFF. Continue to start moving."),
             *(Path(tuple(m for _ in range(6) for m in (Move("X", -20.0, 1000.0), Move("X", 20.0, 1000.0))))
               for _ in range(3)))
    fence = Fence(max_in_mm=0.25, max_out_mm=21.0, max_lateral_mm=21.0, clear_mm=0.6,
                  max_lateral_clear_mm=21.0, max_feed=2500.0, max_step_mm=20.0, allow_z=True)
    return Program("S3-motion", "motion", "", "", "sound", steps, fence=fence, contact=False)


@pytest.fixture
def bench(tmp_path):
    P.create_machine(MID, "Router", "router", "Grbl 1.1f", tmp_path / "machines")
    sb = SimBench(realistic=True)  # SimGrbl: a planner buffer and real-time motion, as gserve --sim
    svc = MachineService(lambda: sb.grbl, tmp_path, watchdog_period=0.05)
    (tmp_path / "runs").mkdir()
    app = gserve.App(svc, sb.feed, tmp_path / "runs", record=False, cal_path=None, jobs_root=tmp_path / "jobs")
    app.machines_root = tmp_path / "machines"
    st = PG.load_state(MID, app.machines_root)
    PG.save_state({**st, "tests": {"controller-settings": {"status": "done", "date": P.today()}}}, app.machines_root)
    svc.connect()
    yield app, svc, tmp_path / "machines"
    if svc.link:
        svc.disconnect()


def _ready(svc) -> None:
    """Re-armed, homed, Idle (the moves go -X first, so they fit from the home corner)."""
    if svc.status().get("tripped"):
        time.sleep(0.3)
        svc.rearm()
    if not svc.status().get("homed"):
        svc.home()
    end = time.monotonic() + 30
    while svc.status().get("state") != "Idle" and time.monotonic() < end:
        time.sleep(0.05)


def _start(app, root):
    """Start the run as the wizard's run task does, answer its prompt, wait until X is moving."""
    t = _moves_test()
    plans = [preflight(t, app.ex.cal.settle_s, app.ex.cal.n_frames)]
    if PG.current(MID, root) is None or PG.current(MID, root)["phase"] in ("done", "aborted", "failed"):
        PG.start(MID, "motion-timing", root)
    task = SHARED.start("learn-run", lambda rep: RUN._work(app, MID, "real", root, [t], plans, rep, True),
                        {"machine": MID, "mode": "real", "moves": True})
    end = time.monotonic() + 10
    while app.prompt is None and time.monotonic() < end:
        time.sleep(0.02)
    assert app.prompt is not None, "the run never asked to start"
    app.answer({})
    x0 = app.svc.status()["mpos"][0]
    while abs(app.svc.status()["mpos"][0] - x0) < 5.0 and time.monotonic() < end + 10:
        time.sleep(0.02)
    time.sleep(0.15)  # mid-move, several moves still queued in the controller
    return task


def _rest_after(svc, t0: float, timeout: float = 8.0) -> tuple[float, float, int]:
    """(seconds until MPos stopped changing, mm travelled after t0, direction reversals after t0)."""
    last, last_change, travelled, rev, sign = None, t0, 0.0, 0, 0
    while time.monotonic() - t0 < timeout:
        x = svc.status()["mpos"][0]
        if last is not None:
            d = x - last
            if abs(d) > 1e-4:
                travelled += abs(d)
                last_change = time.monotonic()
                s = 1 if d > 0 else -1
                if sign and s != sign:
                    rev += 1
                sign = s
            elif time.monotonic() - last_change > 1.0:
                break
        last = x
        time.sleep(0.02)
    return last_change - t0, travelled, rev


def _baseline_stop(app, svc, root) -> float:
    _ready(svc)
    task = _start(app, root)
    t0 = time.monotonic()
    app.stop()
    took, _, _ = _rest_after(svc, t0)
    SHARED.wait(task.id, 15)
    return took


def test_cancel_stops_motion_as_stop_does(bench):
    app, svc, root = bench
    stop_s = _baseline_stop(app, svc, root)
    _ready(svc)
    task = _start(app, root)
    t0 = time.monotonic()
    code, _ = A.handle(app, "POST", f"/api/learn/tasks/{task.id}/cancel", {}, {}, None)
    assert code == 200
    took, travelled, rev = _rest_after(svc, t0)
    assert took <= stop_s + 0.3, f"Cancel took {took:.2f} s to stop the axes, STOP {stop_s:.2f} s"
    assert rev == 0, "the axis reversed after Cancel: queued moves kept running"
    assert travelled < 5.0
    w = SHARED.wait(task.id, 15)
    assert w.state == "cancelled", w.error
    assert svc.status()["tripped"]  # stopped the STOP way: re-arm before the next run
    assert app.prompt is None and not (app._suite_thread and app._suite_thread.is_alive())


def test_abort_mid_move_stops_motion_and_frees_the_machine(bench):
    app, svc, root = bench
    stop_s = _baseline_stop(app, svc, root)
    _ready(svc)
    task = _start(app, root)
    t0 = time.monotonic()
    code, s = A.handle(app, "POST", f"/api/learn/{MID}/session/abort", {}, {"reason": "test"}, None)
    took, travelled, rev = _rest_after(svc, t0)
    assert code == 200 and s["phase"] == "aborted"
    assert took <= stop_s + 0.3, f"Abort took {took:.2f} s to stop the axes, STOP {stop_s:.2f} s"
    assert rev == 0 and travelled < 5.0
    assert task.state == "cancelled"  # ended before the abort answered: nothing runs on after it
    assert A.live_run(MID) is None
    assert not (app._suite_thread and app._suite_thread.is_alive())


def test_abort_at_the_start_prompt_frees_the_machine(bench):
    """Abort while the run waits on "Continue to start moving": no orphan run, a new run may start."""
    app, svc, root = bench
    _ready(svc)
    t = _moves_test()
    plans = [preflight(t, app.ex.cal.settle_s, app.ex.cal.n_frames)]
    PG.start(MID, "motion-timing", root)
    task = SHARED.start("learn-run", lambda rep: RUN._work(app, MID, "real", root, [t], plans, rep, True),
                        {"machine": MID, "mode": "real", "moves": True})
    end = time.monotonic() + 10
    while app.prompt is None and time.monotonic() < end:
        time.sleep(0.02)
    assert app.prompt is not None
    x0 = svc.status()["mpos"][0]
    code, s = A.handle(app, "POST", f"/api/learn/{MID}/session/abort", {}, {"reason": "test"}, None)
    assert code == 200 and s["phase"] == "aborted"
    assert task.state == "cancelled" and app.prompt is None
    assert not (app._suite_thread and app._suite_thread.is_alive())
    time.sleep(0.5)
    assert abs(svc.status()["mpos"][0] - x0) < 1e-3  # nothing moved
    _ready(svc)  # the next run is not refused "a suite is already running"
    RUN._guard(app, [t])
