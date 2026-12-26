"""The simulated force gauge (sim.SimGauge): its LCD is read by the real reader (gaugeread.GaugeReader)
off the simulated camera, and the machine-driven gauge test (gaugetest.GaugeTest) measures the
machine model's own loop stiffness through it."""
import time

import pytest

import gaugetest
from gaugeread import GaugeReader, decode
from program import TouchSpec
from service import MachineService, move_line
from policy import Limits, Policy
from sim import SimBench, lcd_frame
from suites import SETUPS


def test_the_real_reader_reads_every_value_the_simulated_lcd_shows():
    for locked_on in (0.0, 23.4):  # the wizard locks with the pin just short of the tip: the display reads 0.0
        r = GaugeReader()
        r.lock(lcd_frame(locked_on))
        for v in [i / 10 for i in range(0, 1000, 7)] + [-1.3, -12.5]:
            n, text, _ = decode(lcd_frame(v), r.digits_at, r.scale, r.squeeze)
            assert n == pytest.approx(v), (locked_on, v, text)


def test_gauge_force_follows_the_carriage_and_the_seat():
    b = SimBench.for_studio(realistic=False)
    g = b.gauges[0]  # Y-: the pin pushes -Y
    assert g.push_mm({"X": g.seat, "Y": g.contact + 0.1}) == 0.0
    assert g.push_mm({"X": g.seat, "Y": g.contact - 0.2}) == pytest.approx(0.2)
    assert g.push_mm({"X": g.seat + 0.4, "Y": g.contact - 0.2}) == pytest.approx(0.4)  # on the flank: sooner
    assert g.push_mm({"X": g.seat + 5.0, "Y": g.contact - 0.2}) == 0.0  # beside the tip
    assert g.push_mm({"X": g.seat, "Y": g.contact - 6.0}) == 0.0  # past it


def test_camera_shows_the_gauge_when_aimed_and_the_dial_otherwise():
    b = SimBench.for_studio(realistic=False)
    dial = b.render()
    b.aim("gauge")
    assert GaugeReader().lock(b.render()) is not None
    b.aim("dial")
    assert b.render().shape == dial.shape and b.view == "dial"


def _goto(svc, x, y):
    link = svc.link
    link.policy = Policy(Limits(max_step_mm=50.0, max_excursion_mm=2000.0, max_feed=3000.0, axes=frozenset("XYZ")))
    try:
        for i, (axis, goal) in enumerate((("X", x), ("Y", y))):
            d = goal - link.wait_idle().mpos["XY".index(axis)]
            while abs(d) > 1e-6:
                part = max(-50.0, min(50.0, d))
                link.send(move_line(axis, part, 3000.0))
                link.wait_idle(timeout=60)
                d -= part
    finally:
        link.policy = svc.jog_policy


def test_gauge_test_measures_the_model_loop_through_the_camera(tmp_path, monkeypatch):
    monkeypatch.setattr(gaugetest, "CYCLES", (("cycle 1", 1.0, 0.025, 0.0), ("cycle 2", 1.0, 0.025, 0.0)))
    b = SimBench.for_studio(realistic=True)
    reader = GaugeReader()
    b.feed.subscribe(reader.on_frame)
    b.feed.start()
    svc = MachineService(lambda: b.grbl, tmp_path / "runs")
    try:
        svc.connect()
        svc.home()
        _goto(svc, *b.gauges[0].hint()["pin"])
        b.aim("gauge")
        time.sleep(0.3)
        reader.lock(b.feed.latest().gray)
        s = gaugetest.GaugeTest(svc, reader, tmp_path / "runs", cap_n=15.0, spec=TouchSpec()).run()
        assert s["ok"], s.get("error")
        k = s["cycles"][-1]["stiffness_N_per_um"] * 1000.0
        assert k == pytest.approx(b.grbl.params.axis("Y").loop.stiffness_N_per_mm, rel=0.2)
        assert abs(s["center"]["seat_side_mm"] + 0.05) <= 0.07  # found the seat (the V also pulls the carriage inside its play)
    finally:
        b.feed.stop()
        if svc.wd is not None:
            svc.wd.stop()
        if svc.link is not None:
            svc.link.close()


def test_stiffness_y_then_x_back_to_back_both_pass(tmp_path, monkeypatch):
    """The two stiffness tests in the plan's order on one simulated machine, the pin moved from the Y
    gauge to the X gauge between them as the wizard does: the second must not depend on what the
    first left behind (2026-12-25 manual build: stiffness-x failed right after stiffness-y)."""
    monkeypatch.setattr(gaugetest, "CYCLES", (("cycle 1", 1.0, 0.025, 0.0), ("cycle 2", 1.0, 0.025, 0.0)))
    b = SimBench.for_studio(realistic=True)
    reader = GaugeReader()
    b.feed.subscribe(reader.on_frame)
    b.feed.start()
    svc = MachineService(lambda: b.grbl, tmp_path / "runs")
    try:
        svc.connect()
        svc.home()
        for g, setup in ((b.gauges[0], "Y-"), (b.gauges[1], "X+")):
            _goto(svc, *g.hint()["pin"])
            b.aim("gauge")
            time.sleep(0.4)
            reader.lock(b.feed.latest().gray)
            s = gaugetest.GaugeTest(svc, reader, tmp_path / "runs", cap_n=50.0, spec=SETUPS[setup][1]).run()  # the Learn run's cap
            assert s["ok"], f"{setup}: {s.get('error')}"
            k = s["cycles"][-1]["stiffness_N_per_um"] * 1000.0
            assert k == pytest.approx(b.grbl.params.axis(g.axis).loop.stiffness_N_per_mm, rel=0.25), setup
    finally:
        b.feed.stop()
        if svc.wd is not None:
            svc.wd.stop()
        if svc.link is not None:
            svc.link.close()
