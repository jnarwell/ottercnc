"""The simulated touch probe (sim.SimProbe on simgrbl.SimGrbl's probe input) and the probe routine
(probetest.py): Grbl's G38 protocol on the simulated controller, and the three probe tests end to
end through MachineService, the policy's probe grant and the watchdog."""
import time

import pytest

import service
from learn import analyses
from policy import Limits, Policy, Refused
from probetest import ProbeRun
from service import MachineService, move_line
from sim import PLATE_MM, SENSOR, SimBench


@pytest.fixture
def wired(monkeypatch):
    monkeypatch.setattr(service, "_SIM_PROBE", True)


def _machine(tmp_path):
    bench = SimBench.for_studio(realistic=True)
    svc = MachineService(lambda: bench.grbl, tmp_path / "runs")
    svc.connect()
    svc.home()
    return bench, svc


def _close(svc):
    if svc.wd is not None:
        svc.wd.stop()
    if svc.link is not None:
        svc.link.close()


def _goto(svc, target):
    """Travel to a machine position (Z first up, then XY, then Z), as the wizard's move does."""
    link = svc.link
    link.policy = Policy(Limits(max_step_mm=50.0, max_excursion_mm=2000.0, max_feed=3000.0, axes=frozenset("XYZ")))
    try:
        for axis in "XYZ" if target[2] < link.wait_idle().mpos[2] else "ZXY":
            i = "XYZ".index(axis)
            d = target[i] - link.wait_idle().mpos[i]
            while abs(d) > 1e-6:
                part = max(-50.0, min(50.0, d))
                link.send(move_line(axis, part, 3000.0))
                link.wait_idle(timeout=60)
                d -= part
    finally:
        link.policy = svc.jog_policy


def test_policy_admits_probe_moves_only_under_the_grant():
    lim = Limits(max_step_mm=20.0, max_excursion_mm=50.0, max_feed=500.0, axes=frozenset("XYZ"))
    with pytest.raises(Refused):
        Policy(lim).check("G91 G21 G94 G38.2 Z-5.000 F150")
    p = Policy(lim, allow_probe=True)
    p.check("G91 G21 G94 G38.2 Z-5.000 F150")
    assert p.offset["Z"] == pytest.approx(-5.0)
    for bad in ("G38.2 Z-5 F50", "G90 G21 G94 G38.2 Z-5 F50", "G91 G21 G94 G38.2 Z-25 F50", "G91 G21 G94 G38.2 Z-5 F900"):
        with pytest.raises(Refused):
            p.check(bad)


def test_simgrbl_probe_reports_trip_alarm_on_a_miss_and_on_a_closed_input(tmp_path, wired):
    bench, svc = _machine(tmp_path)
    try:
        top = bench.probe.surface_z(-400.0, -250.0)
        _goto(svc, (-400.0, -250.0, top + 5.0))
        link = svc.link
        link.policy = Policy(Limits(20.0, 100.0, 500.0, frozenset("XYZ")), allow_probe=True)
        n0 = len(link.messages)
        link.send("G91 G21 G94 G38.2 Z-10.000 F100", timeout=30)
        rep = [m for m in link.messages[n0:] if m.startswith("[PRB:")][-1]
        z = float(rep.split(",")[2].split(":")[0])
        assert rep.endswith(":1]") and z == pytest.approx(top, abs=0.01)
        st = link.wait_idle()
        assert st.mpos[2] < z  # it stopped past the trip (deceleration), as the real controller does
        assert "Pn:P" in st.raw
        n0 = len(link.messages)
        link.send("G91 G21 G94 G38.3 Z-1.000 F100", timeout=30)  # starts on the closed input
        assert "ALARM:4" in link.messages[n0:]
        link.policy = Policy(Limits(20.0, 100.0, 500.0, frozenset("XYZ")), allow_probe=True, allow_unlock=True)
        link.send("$X")
        link.send("G91 G21 G94 G1 Z3.000 F300")
        link.wait_idle()
        n0 = len(link.messages)
        link.send("G91 G21 G94 G38.3 Z-1.000 F100", timeout=30)  # 3 mm up, 1 mm down: nothing
        assert [m for m in link.messages[n0:] if m.startswith("[PRB:")][-1].endswith(":0]") and link.alarm is None
        n0 = len(link.messages)
        link.send("G91 G21 G94 G38.2 Z-1.000 F100", timeout=30)
        assert "ALARM:5" in link.messages[n0:]
    finally:
        _close(svc)


def test_probe_repeatability_end_to_end(tmp_path, wired):
    bench, svc = _machine(tmp_path)
    try:
        top = bench.probe.surface_z(-400.0, -250.0)
        _goto(svc, (-400.0, -250.0, top + 10.0))
        run = ProbeRun(svc, tmp_path / "runs", "probe-repeatability")
        s = run.run()
        assert s["ok"], s.get("error")
        zs = s["result"]["plate_z"]
        assert len(zs) == 10 and all(abs(z - top) < 0.03 for z in zs)
        props = analyses.run("probe_repeatability", s["result"], {"source": "t", "date": "2026-12-25"})
        assert 0 < props[0]["value"] < 20  # um: the trip scatter plus Z's step (5 um)
        assert (run.folder / "summary.json").exists() and (run.folder / "reports.txt").read_text().count("PRB") == 10
        assert svc.link.policy is svc.jog_policy  # the grant ends with the run
    finally:
        _close(svc)


def test_tool_length_sensor_end_to_end_sign_follows_the_longer_tool(tmp_path, wired):
    bench, svc = _machine(tmp_path)
    try:
        _goto(svc, (SENSOR[0], SENSOR[1], SENSOR[3] + 10.0))

        def person(p):  # the simulated person changes the tool and types what the calipers say
            bench.operator(p.text, 3.2)
            return 3.2
        s = ProbeRun(svc, tmp_path / "runs", "tool-length-sensor", ask=person).run()
        assert s["ok"], s.get("error")
        r = s["result"]
        off = sum(r["new_z"]) / 5 - sum(r["ref_z"]) / 5
        assert off == pytest.approx(3.2, abs=0.02)  # the longer tool touches with the spindle higher
        props = analyses.run("tool_length_sensor", r, {"source": "t", "date": "2026-12-25"})
        assert props[0]["key"] == "tool_sensor_repeat_um"
    finally:
        _close(svc)


def test_surface_map_end_to_end_finds_the_spoilboard_tilt(tmp_path, wired):
    bench, svc = _machine(tmp_path)
    try:
        top = bench.probe.surface_z(-400.0, -250.0)
        _goto(svc, (-400.0, -250.0, top + 8.0))
        t0 = time.time()
        s = ProbeRun(svc, tmp_path / "runs", "surface-map").run()
        assert s["ok"], s.get("error")
        hm = s["result"]["map"]
        assert hm["grid"]["nx"] * hm["grid"]["ny"] == 20
        flat = [v - PLATE_MM for row in hm["z"] for v in row]
        assert max(flat) - min(flat) > 0.05  # the tilt shows
        props = {p["key"]: p for p in analyses.run("surface_map", s["result"], {"source": "t", "date": "2026-12-25"})}
        # the simulated spoilboard: 0.5 and -0.3 mm per m along X and Y -> 0.58 mm/m
        assert props["surface_tilt_mm_per_m"]["value"] == pytest.approx(0.583, abs=0.08)
        assert time.time() - t0 < 300
    finally:
        _close(svc)


def test_probe_routine_refuses_where_no_probe_is_wired(tmp_path):
    assert service.probe_why()
    bench, svc = _machine(tmp_path)
    try:
        s = ProbeRun(svc, tmp_path / "runs", "probe-repeatability").run()
        assert not s["ok"] and "Probing is off" in s["error"]
    finally:
        _close(svc)
