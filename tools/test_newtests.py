"""G3, M5b, M7 and H1 on the simulated bench (same executor, readers and analyses as the machine)."""
import json
import time
from pathlib import Path

import pytest

import newtests as N
import suites as S
from calib import Calibration
from dialmeter import DialMeter
from executor import Executor
from gaugeread import GaugeSample
from program import preflight
from service import MachineService
from sim import DIV_PER_MM, SimBench


def _summary(r):
    return json.loads((Path(r["dir"]) / "summary.json").read_text())


def _bench(tmp_path, bench, on_prompt=lambda b, p: None, **kw):
    svc = MachineService(lambda: bench.grbl, tmp_path, watchdog_period=0.05)
    svc.connect()
    svc.unlock()
    meter = DialMeter()
    bench.feed.subscribe(meter.on_frame)
    for extra in kw.get("listeners", ()):
        bench.feed.subscribe(extra)
    bench.feed.start()
    time.sleep(0.3)
    ex = Executor(svc, bench.feed, meter, tmp_path / "runs", Calibration(settle_s=0.05, n_frames=3),
                  ask=lambda p: on_prompt(bench, p), gauge=kw.get("gauge"))
    return svc, ex


def _close(bench, svc):
    bench.feed.stop()
    if svc.link:
        svc.disconnect()


# ---- G3: gauge in front of the pin, dial on the spindle nut ----------------------------------------
class NutBench(SimBench):
    """The pin pushes a gauge (stiffness k_g) through a machine of stiffness k_m. The motor is at
    the controller position y; the nut (and pin) sit back from it by F/k_m. The dial on the
    table reads the nut: it is pushed in as the nut moves -Y."""

    def __init__(self, k_m=300.0, k_g=100.0, y_face=0.05, preload_mm=0.06, hyst_mm=0.0, **kw):
        super().__init__(**kw)
        self.k_m, self.k_g, self.y_face, self.preload, self.hyst = k_m, k_g, y_face, preload_mm, hyst_mm

    def _nut_and_force(self) -> tuple[float, float]:
        """Nut position and force together: F = k_g (face - nut), nut = motor + F/k_m + friction.
        Friction (hyst_mm) holds the nut back the way the motor last moved while loaded."""
        y = self.grbl.pos[1]
        if y != getattr(self, "_last_y", y):
            self._dir = 1.0 if y < self._last_y else -1.0  # +1: moving into the gauge
        self._last_y = y
        r = self.k_g / self.k_m
        nut = (y + r * self.y_face + self.hyst * getattr(self, "_dir", 0.0)) / (1 + r)
        if nut >= self.y_face:  # not touching: the nut is where the motor is
            return y, 0.0
        return nut, self.k_g * (self.y_face - nut)

    def force(self) -> float:
        return self._nut_and_force()[1]

    def nut_y(self) -> float:
        return self._nut_and_force()[0]

    def depth_mm(self) -> float:
        return self.preload + (0.0 - self.nut_y())


class SimGaugeReader:
    """Reads the sim force on every camera frame, shown `delay` s late in tenths, like the LCD."""

    def __init__(self, bench: NutBench, delay: float = 0.3) -> None:
        self.bench, self.delay = bench, delay
        self.n_at = (0, 0)
        self.series: list[GaugeSample] = []
        self._hist: list[tuple[float, float]] = []

    def on_frame(self, f) -> None:
        now = self.bench.force()
        self._hist = (self._hist + [(f.t, now)])[-400:]
        shown = next((v for t, v in reversed(self._hist) if t <= f.t - self.delay), self._hist[0][1])
        self.series = (self.series + [GaugeSample(f.idx, f.t, round(shown, 1), "", 30.0)])[-3000:]

    def lock(self, gray):
        return self.n_at


def test_g3_separates_machine_and_gauge_stiffness(tmp_path):
    b = NutBench(k_m=300.0, k_g=100.0, cosine=1.0, noise_div=0.02, hyst_mm=0.01)
    g = SimGaugeReader(b, delay=0.3)
    svc, ex = _bench(tmp_path, b, listeners=(g.on_frame,), gauge=g)
    test = N.g3_gauge_dial(cap_n=20.0, cycles=(("cycle 1", 1.0, 0.025, 0.0), ("half load", 0.5, 0.025, 0.0)),
                           wait_s=0.4)
    try:
        res = ex.run_suite("g3", [test])
    finally:
        _close(b, svc)
    assert res[0]["ok"], res[0]["error"]
    s = _summary(res[0])
    c1 = s["metrics"]["cycles"][0]
    assert c1["machine_N_per_mm"] == pytest.approx(300, rel=0.15), s["headline"]
    assert c1["side_N_per_mm"] == pytest.approx(100, rel=0.15), s["headline"]
    assert c1["loop_N_per_mm"] == pytest.approx(75, rel=0.1)
    assert c1["side_share"] == pytest.approx(0.75, abs=0.06)
    # friction is in the drive: the loop width (2 x 10 um) is the machine's, the gauge side has none
    assert abs(c1["hyst_machine_um"]) == pytest.approx(20, abs=5) and abs(c1["hyst_side_um"]) < 4
    assert c1["peak_N"] <= 20.0 + 75 * 0.025 + 0.2
    assert [c["name"] for c in s["metrics"]["cycles"]] == ["cycle 1", "half load"]
    lines = (Path(res[0]["dir"]) / "g3-steps.jsonl").read_text().splitlines()
    assert all(len(json.loads(x)["frames"]) == 3 for x in lines)  # each step: 3 frames both instruments read
    assert b.force() < 0.5  # ended where the gauge reads free


def test_g3_refuses_to_start_off_the_gauge(tmp_path):
    b = NutBench(y_face=-1.0)  # gauge 1 mm away: the pin is not on it
    g = SimGaugeReader(b, delay=0.0)
    svc, ex = _bench(tmp_path, b, listeners=(g.on_frame,), gauge=g)
    try:
        res = ex.run_suite("g3", [N.g3_gauge_dial(cap_n=10.0, wait_s=0.2)])
    finally:
        _close(b, svc)
    assert not res[0]["ok"] and "ONTO the gauge" in res[0]["error"]
    assert b.grbl.pos == [0.0, 0.0, 0.0]  # refused before any move


def test_find_gauge_on_camera_listeners(tmp_path):
    from camera import FakeFeed
    from exec_steps import find_gauge
    from gaugeread import GaugeReader
    feed = FakeFeed(lambda: None)
    real = GaugeReader()
    feed.subscribe(DialMeter().on_frame)
    feed.subscribe(real.on_frame)

    class E:
        gauge, cam = None, feed
    assert find_gauge(E()) is real


def test_g3_preflight_and_fence():
    p = preflight(N.g3_gauge_dial())
    assert p.max_depth_mm <= 1.8 + 1e-9 and p.max_away_mm <= 0.5 + 1e-9
    assert 120 < p.est_s < 600


# ---- H1: homing repeatability ------------------------------------------------------------------
def _jog(svc, axis, d, feed):
    while abs(d) > 1e-9:
        part = max(-10.0, min(10.0, d))
        svc.jog(axis, part, feed)
        d -= part


def _homed_at_dial(svc, ex, b, gap=0.8):
    """Home, then put the dial `gap` mm in front of the pin (the operator jogs to it)."""
    svc.home()
    ex.contact_mpos.clear()  # as the server does on Home
    _jog(svc, "X", -50.0, 1000)
    for _ in range(4):
        svc.jog("Z", -5.0, 300)
    b.crown_x = svc.link.poll().mpos[0] + 0.1
    b.y_contact = svc.link.poll().mpos[1] - gap


def test_h1_homing_series_measures_the_shift(tmp_path):
    b = SimBench(cosine=1.0, noise_div=0.02)
    svc, ex = _bench(tmp_path, b)
    shifts_mm = (0.004, -0.006, 0.010)
    try:
        _homed_at_dial(svc, ex, b)
        world = b.y_contact
        ref = ex.run_suite("h1a", S.suites()["home-ref"])
        assert ref[0]["ok"], ref[0]["error"]
        start = json.loads((tmp_path / "runs" / "h1-start-Y-.json").read_text())
        out = []
        for e in shifts_mm:
            svc.home()  # Z top, back-right corner; the pin leaves the dial
            ex.contact_mpos.clear()
            b.y_contact = world + e  # the switch tripped e mm later: the dial sits e further in machine coords
            out.append(ex.run_suite("h1b", S.suites()["home-repeat"])[0])
    finally:
        _close(b, svc)
    assert all(r["ok"] for r in out), [r["error"] for r in out]
    errs = _summary(out[-1])["metrics"]["errors_um"]
    assert errs == pytest.approx([e * 1000 for e in shifts_mm], abs=3.0), errs
    assert _summary(out[-1])["metrics"]["goto_to"][2] == pytest.approx(start["start_mpos"][2], abs=0.01)
    assert "over 3 homings" in out[-1]["headline"]


def test_h1_refuses_when_not_homed(tmp_path):
    b = SimBench()
    svc, ex = _bench(tmp_path, b)
    try:
        r = ex.run_suite("h1b", S.suites()["home-repeat"])[0]
        r2 = ex.run_suite("h1a", S.suites()["home-ref"])[0]
    finally:
        _close(b, svc)
    assert not r["ok"] and "homed" in r["error"]
    assert not r2["ok"] and "homed" in r2["error"]  # touch-off ran, but nothing stored
    assert not (tmp_path / "runs" / "h1-start-Y-.json").exists()


def _lost_motion_bench(lost_um: float = 20.0) -> SimBench:
    """Real-time simulated controller whose Y has only a lost-motion band (no lag, noise, drift).
    SimBench's own backlash only acts on positions it samples per frame, which an instant
    FakeGrbl overshoot-and-back never shows it."""
    from dataclasses import replace
    from machine_model import shapeoko4xl
    from simgrbl import SimGrbl
    m = shapeoko4xl()
    y = replace(m.axis("Y"), lost_motion_um=lost_um, repeat_sigma_um=0.0, full_step_amp_um=0.0,
                half_step_amp_um=0.0, trip_A_um=0.0, overtravel_um_by_feed=(), drift_um_per_min=0.0)
    b = SimBench(cosine=1.0, noise_div=0.02)
    b.grbl = SimGrbl(params=replace(m, axes=tuple(y if a.name == "Y" else a for a in m.axes)), banner=False)
    return b


# ---- M5b: run-lag map -----------------------------------------------------------------------------
def test_runlag_skips_trips_that_do_not_fit_typed_travel(tmp_path):
    b = SimBench(cosine=1.0, noise_div=0.02)
    svc, ex = _bench(tmp_path, b, on_prompt=lambda b, p: 12.0 if p.field == "clear_mm" else None)
    test = N.m_runlag(dists=(0.5, 2, 20), feeds=(300, 3000), reps=1, wait_dist=2, wait_s=1.0)
    try:
        r = ex.run_suite("m5b", [test])[0]
    finally:
        _close(b, svc)
    assert r["ok"], r["error"]
    m = _summary(r)["metrics"]
    assert {s["dist"] for s in m["skipped"]} == {20}
    assert len(m["skipped"]) == 4  # 2 feeds x 2 arrivals
    assert all(abs(t["error_um"]) < 3 for t in m["trips"])  # FakeGrbl is a perfect axis
    assert set(m["wait_effect_um"]) == {"F300 w1s", "F3000 w1s"}
    assert "skipped 4 trips" in r["headline"]


def test_runlag_homed_box_limits_the_trips(tmp_path):
    b = SimBench(cosine=1.0, noise_div=0.02)
    svc, ex = _bench(tmp_path, b)
    test = N.m_runlag(dists=(0.5, 5), feeds=(300,), reps=1, wait_s=0)
    try:
        _homed_at_dial(svc, ex, b)  # FakeGrbl homes to -3: only ~1 mm behind the pin before the box edge
        r = ex.run_suite("m5b", [test])[0]
    finally:
        _close(b, svc)
    assert r["ok"], r["error"]
    m = _summary(r)["metrics"]
    assert {s["dist"] for s in m["skipped"]} == {5}
    assert {t["dist"] for t in m["trips"]} == {0.5}
    assert not any("G1 Y10" in x for x in b.grbl.received)


def test_runlag_sees_backlash_as_arrival_effect(tmp_path):
    b = _lost_motion_bench(20.0)
    svc, ex = _bench(tmp_path, b, on_prompt=lambda b, p: 50.0)
    test = N.m_runlag(dists=(0.5, 2), feeds=(300,), reps=1, wait_s=0)
    try:
        r = ex.run_suite("m5b", [test])[0]
    finally:
        _close(b, svc)
    assert r["ok"], r["error"]
    # arriving moving out leaves the carriage 20 um back from arriving moving in
    assert abs(_summary(r)["metrics"]["arrival_effect_um"]) == pytest.approx(20, abs=4)


def test_runlag_full_plan_fits_the_budget():
    p = preflight(N.m_runlag())
    assert p.max_away_mm == pytest.approx(200, abs=0.1) and p.max_depth_mm <= 0.1 + 1e-9
    assert p.est_s < 25 * 60


# ---- M7: position map -----------------------------------------------------------------------------
def test_position_map_collects_positions_across_runs(tmp_path):
    b = _lost_motion_bench(20.0)
    svc, ex = _bench(tmp_path, b)
    test = N.m_position(n_repeat=3, n_rev=3)
    try:
        r1 = ex.run_suite("m7", [test])[0]
        _jog(svc, "Y", 50.0, 1000)  # next position: pin moved back 50 mm, indicator re-mounted in front of it
        b.y_contact += 50.0
        ex.contact_mpos.clear()
        r2 = ex.run_suite("m7", [test])[0]
    finally:
        _close(b, svc)
    assert r1["ok"] and r2["ok"], (r1["error"], r2["error"])
    m = _summary(r2)["metrics"]
    assert len(m["series"]) == 2
    pos = sorted(e["pos_mm"] for e in m["series"])
    assert pos[1] - pos[0] == pytest.approx(50, abs=0.1)
    assert all(abs(e["lost_motion_um"]) == pytest.approx(20, abs=4) for e in m["series"])
    assert any("NOT_HOMED" in f for f in r2["flags"])


# ---- S3: the machine's own sound (2026-12-19) -------------------------------------------------------
def test_s3_motion_runs_on_the_sim_and_returns_to_the_start(tmp_path):
    b = SimBench()
    svc, ex = _bench(tmp_path, b)
    try:
        svc.home()
        _jog(svc, "X", -60.0, 1000)
        _jog(svc, "Y", -60.0, 1000)
        for _ in range(4):
            svc.jog("Z", -5.0, 300)
        start = svc.link.poll().mpos
        (s3,) = [t for t in S.suites()["sound"] if t.key == "S3-motion"]
        res = ex.run_suite("sound", [s3])[0]
        assert res["ok"], res
        end = svc.link.poll().mpos
        assert all(abs(a - b_) < 1e-6 for a, b_ in zip(start, end)), (start, end)
        marks = [m for m in _summary(res).get("segments", [])]
        assert len(marks) == 11  # Z up, 6 XY feeds, 2 Z, the short moves, Z down
    finally:
        _close(b, svc)
