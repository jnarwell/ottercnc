"""The generalised simulator reproduces the Shapeoko 4 XL bench it replaces (simmachine.build.bench_for
vs sim.SimBench.for_studio's own build): same machine model, same instrument places, same dial,
gauge and probe test outputs within their scatter. Run before `gserve --sim` was switched over."""
import time

import pytest

import gaugetest
import service
from gaugeread import GaugeReader
from machine_model import shapeoko4xl
from policy import Limits, Policy
from probetest import ProbeRun
from service import MachineService, move_line
from sim import SimBench, default_layout
from simmachine import build, drives
from simmachine.layout import layout_for
from suites import SETUPS


def test_layout_rule_gives_the_shapeoko_bench_exactly():
    got = layout_for((865.0, 456.0, 95.0))
    for k, v in default_layout().items():
        assert tuple(got[k]) == tuple(v) if isinstance(v, tuple) else got[k] == v, k


def test_fitted_model_is_the_belt_instance():
    b = build.bench_for(None)
    assert b.params.axes == tuple(drives.belt_instance(a) for a in shapeoko4xl().axes)
    assert b.params.axes == shapeoko4xl().axes  # a belt has no drive-type terms: nothing added
    assert b.machine.id == "shapeoko-4-xl" and b.controller_how == "builtin"


def _service(b, tmp):
    build.apply_process(b)
    svc = MachineService(lambda: b.grbl, tmp)
    svc.connect()
    svc.home()
    return svc


def _close(svc):
    if svc.wd is not None:
        svc.wd.stop()
    if svc.link is not None:
        svc.link.close()


def _goto(svc, target):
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


def _dial_script(b, svc):
    """Reversals on Y in front of the Y- dial: the depth the dial sees after each stop (um)."""
    h = b.hint()["dial_y"]
    _goto(svc, (h["pin"][0], h["pin"][1], -20.0))
    out = []
    for d in (-1.5, 0.5, -0.5, 0.5, -0.5, 0.05, -0.05, 0.2, -0.2):
        svc.link.send(move_line("Y", d, 300.0))
        svc.link.wait_idle(timeout=30)
        out.append(b.depth_mm() * 1000.0)
    return out


@pytest.fixture
def wired(monkeypatch):
    monkeypatch.setattr(service, "_SIM_PROBE", True)


def test_dial_readings_match(tmp_path):
    runs = {}
    for name, b in (("old", SimBench.for_studio(realistic=True, seed=3)), ("new", build.bench_for(None, seed=3))):
        svc = _service(b, tmp_path / name)
        try:
            runs[name] = _dial_script(b, svc)
        finally:
            _close(svc)
    # the drift term grows with the clock (0.237 um/min): the two runs differ by well under 0.05 um
    assert runs["old"] == pytest.approx(runs["new"], abs=0.05), runs


def test_probe_and_tool_length_outputs_match(tmp_path, wired):
    out = {}
    for name, b in (("old", SimBench.for_studio(realistic=True, seed=1)), ("new", build.bench_for(None, seed=1))):
        svc = _service(b, tmp_path / name)
        try:
            top = b.probe.surface_z(-400.0, -250.0)
            _goto(svc, (-400.0, -250.0, top + 10.0))
            s = ProbeRun(svc, tmp_path / name / "runs", "probe-repeatability").run()
            assert s["ok"], s.get("error")
            out[name] = s["result"]["plate_z"]
        finally:
            _close(svc)
    assert out["old"] == pytest.approx(out["new"], abs=0.006), out  # Z's step is 5 um


def test_gauge_stiffness_matches(tmp_path, monkeypatch):
    monkeypatch.setattr(gaugetest, "CYCLES", (("cycle 1", 1.0, 0.025, 0.0), ("cycle 2", 1.0, 0.025, 0.0)))
    k = {}
    for name, b in (("old", SimBench.for_studio(realistic=True)), ("new", build.bench_for(None))):
        reader = GaugeReader()
        b.feed.subscribe(reader.on_frame)
        b.feed.start()
        svc = _service(b, tmp_path / name)
        try:
            _goto(svc, (*b.gauges[0].hint()["pin"], -20.0))
            b.aim("gauge")
            time.sleep(0.4)
            reader.lock(b.feed.latest().gray)
            s = gaugetest.GaugeTest(svc, reader, tmp_path / name / "runs", cap_n=50.0, spec=SETUPS["Y-"][1]).run()
            assert s["ok"], s.get("error")
            k[name] = s["cycles"][-1]["stiffness_N_per_um"] * 1000.0
        finally:
            b.feed.stop()
            _close(svc)
    assert k["old"] == pytest.approx(k["new"], rel=0.05), k
