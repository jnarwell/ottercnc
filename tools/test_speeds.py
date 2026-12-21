"""Speed limits: from the controller's $$ (read only), else the model file, else no motion.
Homed step jogs, planned moves and jobs may use the machine's max rates (hold-jogs: 2500 XY /
600 Z homed, slowing in the last 5 mm before a limit); un-homed jogs
keep the old caps; a session limit lowers everything; the feed override goes to 200 % but
never past an axis's max rate; instrument fences keep their own slow caps."""
import json
import time
from pathlib import Path

import pytest

import speeds
from cam.gcode import Seg
from grbl import FakeGrbl, GrblLink
from jobrun import JobPolicy, JobRefused, JobRunner, Region, precheck, translate
from policy import Limits, Policy, Refused
from program import Fence
from safety import SafetyAbort
from service import MachineService
from simgrbl import SimGrbl

SHAPEOKO = {110: 10000.0, 111: 10000.0, 112: 1000.0, 120: 500.0, 121: 500.0, 122: 270.0}


def _svc(tmp_path, settings=SHAPEOKO, model_path=speeds.MODEL_PATH, period=0.05):
    fakes = []

    def factory():
        f = FakeGrbl(banner=False, settings=settings)
        fakes.append(f)
        return f
    s = MachineService(factory, tmp_path, watchdog_period=period, model_path=model_path)
    s.fakes = fakes
    return s


@pytest.fixture
def svc(tmp_path):
    s = _svc(tmp_path)
    yield s
    s.holdjog.release()
    s.holdjog.wait()
    if s.link:
        s.disconnect()


def _homed(s):
    s.connect()
    s.unlock()
    s.home()
    return s


# ---------------------------------------------------------------- the limit source
def test_parse_settings_reads_only_setting_lines():
    got = speeds.parse_settings(["$110=8000.000", "$112=900.5", "[MSG:x]", "ok", "$0=10", "junk=1"])
    assert got == {110: 8000.0, 112: 900.5, 0: 10.0}


def test_from_settings_needs_all_three_rates():
    assert speeds.from_settings({110: 8000.0, 111: 8000.0}, "x") is None
    assert speeds.from_settings({110: 8000.0, 111: 8000.0, 112: 0.0}, "x") is None  # not believable
    s = speeds.from_settings(SHAPEOKO, "c")
    assert s.rate == (10000.0, 10000.0, 1000.0) and s.accel == (500.0, 500.0, 270.0)


def test_controller_values_are_used(tmp_path):
    s = _svc(tmp_path, settings={**SHAPEOKO, 110: 8000.0, 112: 750.0})
    s.connect()
    try:
        st = s.speed_status()
        assert st["known"] and st["machine"] == {"X": 8000.0, "Y": 10000.0, "Z": 750.0}
        assert st["source"].startswith("controller $$")
        assert st["accel"] == {"X": 500.0, "Y": 500.0, "Z": 270.0}
        assert s.rates() == (8000.0, 10000.0, 750.0)
        sent = [r for r in s.fakes[0].received if r.startswith("$")]
        assert sent == ["$G", "$$"]  # read only (parser state, settings once): no $N= write, ever
    finally:
        s.disconnect()


def test_falls_back_to_the_model_file_when_the_controller_says_nothing(tmp_path):
    s = _svc(tmp_path, settings={})
    s.connect()
    try:
        st = s.speed_status()
        assert st["known"] and st["source"].startswith("model file shapeoko4xl.json")
        assert st["machine"] == {"X": 10000.0, "Y": 10000.0, "Z": 1000.0}
    finally:
        s.disconnect()


def test_falls_back_to_the_model_file_when_dollar_dollar_fails(tmp_path):
    s = _svc(tmp_path, settings="error")  # the controller answers $$ with an error
    s.connect()
    try:
        assert s.speed_status()["source"].startswith("model file")
    finally:
        s.disconnect()


def test_neither_known_refuses_motion(tmp_path):
    s = _svc(tmp_path, settings={}, model_path=tmp_path / "missing.json")
    s.connect()
    try:
        s.unlock()
        st = s.speed_status()
        assert not st["known"] and "unknown" in st["error"]
        with pytest.raises(SafetyAbort, match="speed limits unknown"):
            s.jog("X", 1.0, 100)
        with pytest.raises(SafetyAbort, match="speed limits unknown"):
            s.holdjog.hold("X", 1, 100.0)
        with pytest.raises(SafetyAbort, match="speed limits unknown"):
            s.rates()
        assert s.status()["mpos"] == [0.0, 0.0, 0.0]
    finally:
        s.disconnect()


def test_simulator_reports_dollar_dollar_from_its_model():
    sim = SimGrbl(banner=False)
    sim.write(b"$$\n")
    lines = []
    while True:
        r = sim.readline().decode().strip()
        if r:
            lines.append(r)
        if r == "ok":
            break
    got = speeds.parse_settings(lines)
    assert got[110] == 10000.0 and got[112] == 1000.0 and got[120] == 500.0 and got[122] == 270.0
    assert got[100] == 40.0 and got[102] == 200.0


def test_simulator_read_through_a_real_link(tmp_path):
    link = GrblLink(SimGrbl(banner=False), tmp_path / "raw.jsonl", Policy(Limits(1, 1, 1, frozenset("X"))))
    try:
        got, why = speeds.resolve(link)
        assert got.rate == (10000.0, 10000.0, 1000.0) and "controller" in why
    finally:
        link.close()


# ---------------------------------------------------------------- session limit
def test_session_limit_lowers_and_cannot_raise(svc):
    svc.connect()
    svc.set_speed_limit(3000, 400)
    assert svc.rates() == (3000.0, 3000.0, 400.0)
    st = svc.speed_status()
    assert st["session"] == {"xy": 3000.0, "z": 400.0} and st["effective"]["Z"] == 400.0
    with pytest.raises(ValueError, match="above the machine"):
        svc.set_speed_limit(12000, 400)
    with pytest.raises(ValueError):
        svc.set_speed_limit(0, 400)
    svc.set_speed_limit(None, None)  # clear
    assert svc.rates() == (10000.0, 10000.0, 1000.0) and svc.speed_status()["session"] is None


def test_session_limit_applies_to_homed_jogs(svc):
    _homed(svc)
    svc.set_speed_limit(3000, 400)
    svc.jog("X", -5.0, 3000)
    with pytest.raises(Refused):
        svc.jog("X", -5.0, 3001)
    with pytest.raises(Refused):
        svc.jog("Z", -1.0, 500)
    with pytest.raises(ValueError):
        svc.holdjog.hold("X", -1, 3500.0)


def test_session_limit_also_lowers_the_unhomed_caps(svc):
    svc.connect()
    svc.unlock()
    svc.set_speed_limit(500, 100)
    with pytest.raises(Refused):
        svc.jog("X", 1.0, 600)
    with pytest.raises(ValueError):
        svc.holdjog.hold("Z", 1, 200.0)


# ---------------------------------------------------------------- jogs: homed vs not
def test_homed_step_jog_accepts_the_machine_max(svc):
    _homed(svc)
    svc.jog("X", -10.0, 10000)
    svc.jog("Y", -10.0, 10000)
    svc.jog("Z", -5.0, 1000)
    with pytest.raises(Refused):
        svc.jog("X", -10.0, 10001)
    with pytest.raises(Refused):
        svc.jog("Z", -1.0, 1001)  # Z has its own (lower) max
    assert svc.status()["mpos"] == pytest.approx([-13.0, -13.0, -8.0])


def test_unhomed_step_jog_keeps_the_old_cap(svc):
    svc.connect()
    svc.unlock()
    svc.jog("X", 1.0, 1000)
    with pytest.raises(Refused):
        svc.jog("X", 1.0, 1001)


def test_homed_hold_jog_cap_is_2500_xy_600_z(svc):
    """Jamie, 2026-12-20: hold-to-jog homed may go to 2500 mm/min XY, Z 600; step jogs
    (above) may use the machine's own limits."""
    _homed(svc)
    assert svc.speed_status()["hold_feed"] == {"X": 2500.0, "Y": 2500.0, "Z": 600.0}
    with pytest.raises(ValueError):
        svc.holdjog.hold("X", -1, 2501.0)
    with pytest.raises(ValueError):
        svc.holdjog.hold("Z", 1, 601.0)
    end = time.time() + 0.4
    while time.time() < end:
        svc.holdjog.hold("X", -1, 2500.0)
        time.sleep(0.05)
    svc.holdjog.release()
    svc.holdjog.wait()
    assert svc.holdjog.last_error is None and svc.wd.tripped is None
    assert svc.status()["mpos"][0] < -3.0 - 4.0
    assert all(abs(float(r.split("X")[1].split()[0])) <= 10.0 + 1e-9
               for r in svc.fakes[0].received if r.startswith("$J="))  # chunks within the step cap


def test_hold_jog_stops_at_the_box_edge_slowly(svc):
    """Held towards the homed box edge: full speed only until 5 mm before it, then 300 mm/min,
    and it stops exactly at the edge (no watchdog trip, no refusal)."""
    from holdjog import SLOW_ZONE_MM
    SLOW_ZONE_MM = SLOW_ZONE_MM["X"]
    _homed(svc)
    svc.jog("X", -10.0, 2500)
    svc.jog("X", -10.0, 2500)
    assert svc.jog_room()["X"] == pytest.approx((840.0, 22.0))
    n0 = len(svc.fakes[0].received)  # step jogs are $J= too (senders P3): count the hold only
    end = time.time() + 2.5
    while time.time() < end:
        svc.holdjog.hold("X", 1, 2500.0)
        time.sleep(0.05)
    assert svc.holdjog.status()["at_limit"] == "X+"
    svc.holdjog.release()
    svc.holdjog.wait()
    assert svc.wd.tripped is None and svc.holdjog.last_error is None
    assert svc.status()["mpos"][0] == pytest.approx(svc.box["X"][1])
    x, fast_end = -23.0, None
    for r in svc.fakes[0].received[n0:]:
        if r.startswith("$J="):
            d, f = float(r.split("X")[1].split()[0]), float(r.split("F")[1])
            x += d
            if f > 300:
                fast_end = x
            else:
                assert svc.box["X"][1] - (x - d) <= SLOW_ZONE_MM + 0.03  # slow only in the zone
    assert svc.box["X"][1] - fast_end >= SLOW_ZONE_MM - 1e-6  # full speed ends 5 mm before the edge


def test_hold_jog_z_down_slows_above_the_work_zero_top(svc):
    """Z down: full speed (600) until 3 mm above the work-zero top, then slow, also below it."""
    _homed(svc)
    for _ in range(4):
        svc.jog("Z", -5.0, 1000)  # Z -23
    svc.set_work_zero_at("Z", (0.0, 0.0, -30.0))
    n0 = len(svc.fakes[0].received)  # step jogs are $J= too: scan only the hold-jog's lines
    end = time.time() + 2.0
    while time.time() < end:
        svc.holdjog.hold("Z", -1, 600.0)
        time.sleep(0.05)
    svc.holdjog.release()
    svc.holdjog.wait()
    assert svc.wd.tripped is None and svc.holdjog.last_error is None
    z = -23.0
    for r in svc.fakes[0].received[n0:]:
        if r.startswith("$J=") and " Z" in r:
            d, f = float(r.split("Z")[1].split()[0]), float(r.split("F")[1])
            if f > 150:
                assert z + d >= -30.0 + 3.0 - 1e-6  # fast chunks end 3 mm above the stock top
            z += d
    assert svc.status()["mpos"][2] < -27.0  # it went on into the slow zone


def test_hold_jog_toward_a_keep_out_zone_stops_at_it(svc):
    from test_twin import BENCH
    svc.rules = BENCH  # a user-defined zone across the front of Y
    _homed(svc)
    y_lo = svc.box["Y"][0]
    for _ in range(31):
        svc.jog("Y", -10.0, 10000)
    assert svc.jog_room()["Y"][0] < 10.0
    end = time.time() + 2.5
    while time.time() < end:
        svc.holdjog.hold("Y", -1, 2500.0)
        time.sleep(0.05)
    svc.holdjog.release()
    svc.holdjog.wait()
    assert svc.wd.tripped is None
    assert svc.status()["mpos"][1] == pytest.approx(y_lo)


def test_hold_jog_cap_is_lowered_by_a_session_limit(svc):
    _homed(svc)
    svc.set_speed_limit(600, 200)
    assert svc.speed_status()["hold_feed"] == {"X": 600.0, "Y": 600.0, "Z": 200.0}


def test_unhomed_hold_jog_keeps_the_old_caps(svc):
    svc.connect()
    svc.unlock()
    with pytest.raises(ValueError):
        svc.holdjog.hold("X", 1, 1001.0)
    with pytest.raises(ValueError):
        svc.holdjog.hold("Z", 1, 301.0)


def test_unhoming_goes_back_to_the_old_caps(svc):
    _homed(svc)
    svc.jog("X", -10.0, 5000)
    svc._unhome("test")
    with pytest.raises(Refused):
        svc.jog("X", -1.0, 5000)


def test_policy_axis_caps_check_each_component():
    lim = Limits(10.0, 1000.0, 10000.0, frozenset("XYZ"), axis_feed=(10000.0, 10000.0, 1000.0))
    Policy(lim).check("G91 G21 G94 G1 X5 Z0.4 F10000")  # Z component ~800 mm/min: fine
    with pytest.raises(Refused, match="Z"):
        Policy(lim).check("G91 G21 G94 G1 X1 Z1 F2000")  # Z component 1414


# ---------------------------------------------------------------- jobs: translation and policy
ZERO = {"X": -400.0, "Y": -100.0, "Z": -60.0}
RATES = (10000.0, 10000.0, 1000.0)


def test_translate_caps_each_component_at_the_given_rates():
    segs = [Seg(0, 0, 3, 500, 1), Seg(100, 0, 3, 9000, 2), Seg(100, 0, -1, 5000, 3)]
    p = translate(segs, ZERO, start=(-3.0, -3.0, -3.0), rates=RATES)
    feeds = [int(line.rsplit("F", 1)[1]) for line in p.lines]
    assert 9000 in feeds  # XY at 9000 (was capped at 2500)
    assert feeds[-2] == 1000  # the Z plunge asked 5000: capped at Z's 1000 (was 600)
    assert feeds[-1] == 500  # our retract: half Z's limit, so a 200 % override stays inside it
    assert p.peak[0] == pytest.approx(9000.0) and p.peak[2] == pytest.approx(1000.0)
    slow = translate(segs, ZERO, start=(-3.0, -3.0, -3.0), rates=(3000.0, 3000.0, 400.0))
    assert max(int(line.rsplit("F", 1)[1]) for line in slow.lines) == 3000


def test_job_policy_refuses_a_component_over_its_rate():
    region = Region((-800.0, -300.0, -90.0), (-1.0, -1.0, -1.0), "test box")
    start = (-10.0, -10.0, -10.0)
    ok = "G53 G21 G94 G1 X-110.000 Y-10.000 Z-10.000 F9000"
    JobPolicy([ok], region, start, RATES).check(ok)
    with pytest.raises(Refused, match="X rate"):
        JobPolicy([ok], region, start, (5000.0, 5000.0, 1000.0)).check(ok)


def test_precheck_uses_the_rates_it_is_given():
    segs = [Seg(0, 0, 3, 500, 1), Seg(100, 0, 3, 9000, 2)]
    p = translate(segs, ZERO, start=(-3.0, -3.0, -3.0), rates=RATES)
    region = Region((-800.0, -300.0, -90.0), (-1.0, -1.0, -1.0), "test box")
    precheck(p, region, RATES)
    with pytest.raises(JobRefused):
        precheck(p, region, (5000.0, 5000.0, 1000.0))


# ---------------------------------------------------------------- feed override
def _write_job(root: Path, nc: str) -> str:
    d = root / "2026-12-19" / "fast"
    d.mkdir(parents=True)
    (d / "job.nc").write_text(nc)
    (d / "dfm.txt").write_text("DFM: OK\n")
    (d / "job.json").write_text(json.dumps({"dfm_ok": True}))
    return "2026-12-19/fast"


def _running(tmp_path, nc, rates_xy=None):
    s = MachineService(lambda: SimGrbl(banner=False), tmp_path / "runs", watchdog_period=0.05)
    s.connect()
    s.unlock()
    s.home()
    if rates_xy is not None:
        s.set_speed_limit(rates_xy, 1000)
    s.set_work_zero_at("XYZ", (-300.0, -100.0, -50.0))
    r = JobRunner(s, tmp_path / "jobs")
    r.load(_write_job(tmp_path / "jobs", nc))
    r.start("air")
    t0 = time.time()
    while r.prog.get("state") != "running" and time.time() - t0 < 10:
        time.sleep(0.02)
    return s, r


def test_override_up_to_200_when_the_job_is_slow(tmp_path):
    s, r = _running(tmp_path, "G21 G90\nG1 X-1 Y-1 Z-1 F300\n" + "".join(
        f"G1 X{-1 - (i % 2) * 50} Y-{1 + i} F2000\n" for i in range(40)))
    try:
        assert r.max_override() == 200
        for _ in range(10):
            r.feed("+10")
        assert r.feed_req == 200
        with pytest.raises(JobRefused):
            r.feed("+1")  # Grbl's own ceiling
    finally:
        r.abort("test end")
        r._thread.join(10)
        s.disconnect()


def test_override_refused_past_an_axis_max(tmp_path):
    # X runs at 6000 mm/min: 166 % would put X at its 10000 max; 170 % would pass it
    s, r = _running(tmp_path, "G21 G90\nG1 X-1 Y-1 Z-1 F300\n" + "".join(
        f"G1 X{-1 - (i % 2) * 200} Y-1 F6000\n" for i in range(20)))
    try:
        assert r.max_override() == 166
        for _ in range(6):
            r.feed("+10")
        assert r.feed_req == 160
        with pytest.raises(JobRefused, match="X"):
            r.feed("+10")
        assert r.feed_req == 160
        for _ in range(6):
            r.feed("+1")
        assert r.feed_req == 166
        with pytest.raises(JobRefused):
            r.feed("+1")
    finally:
        r.abort("test end")
        r._thread.join(10)
        s.disconnect()


def test_override_ceiling_follows_the_session_limit(tmp_path):
    s, r = _running(tmp_path, "G21 G90\nG1 X-1 Y-1 Z-1 F300\n" + "".join(
        f"G1 X{-1 - (i % 2) * 200} Y-1 F2000\n" for i in range(20)), rates_xy=3000)
    try:
        assert r.max_override() == 150
        with pytest.raises(JobRefused):
            for _ in range(6):
                r.feed("+10")
        assert r.feed_req == 150
    finally:
        r.abort("test end")
        r._thread.join(10)
        s.disconnect()


# ---------------------------------------------------------------- instrument caps unchanged
def test_instrument_fence_caps_are_unchanged():
    assert Fence(max_out_mm=1.0, max_step_mm=1.0).max_feed == 600.0
    from holdjog import HoldJog  # noqa: F401  (module still imports)
    from gaugetest import LIMITS, MOVE_FEED
    assert LIMITS.max_feed == MOVE_FEED and LIMITS.axis_feed is None


def test_a_fenced_program_keeps_its_own_cap_when_homed(svc):
    _homed(svc)
    lim = Limits(max_step_mm=1.0, max_excursion_mm=5.0, max_feed=60.0, axes=frozenset("Y"))
    with svc.program(lim, "contact test") as drv:
        drv.move("Y", -0.5, 60)
        with pytest.raises(Refused):
            drv.move("Y", -0.5, 61)
