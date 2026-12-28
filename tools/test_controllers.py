"""Controller adapter layer (tools/controllers/): capabilities, parsing, codes, the planner
model (validated on a real Shapeoko job), the dialect simulator, the network transports."""
from __future__ import annotations

import gzip
import json
import math
import re
import time
from pathlib import Path

import pytest

from controllers import CAPS, detect, open_sim
from controllers import fluidnc, grbl11, grblhal, miniyaml
from controllers.base import LineRefused, StatusTracker, classify, parse_status, sanitize
from controllers.codes import ALARMS, CRITICAL, ERRORS, alarm_text, error_text, loses_position
from controllers.firmsim import FirmwareSim, config_for
from controllers.link import ControllerError, CriticalAlarm, FamilyLink
from controllers.planner import (AxisLimits, Move, arc_segments, hold_distance, junction_speed, plan,
                                 quantize, rest_to_rest_time, total_time, with_backlash)
from controllers.streaming import CharCounter
from controllers.base import Incoming

FIX = Path(__file__).parent / "controllers" / "fixtures"
SHAPEOKO = (AxisLimits(40.0, 10000.0, 500.0), AxisLimits(40.0, 10000.0, 500.0), AxisLimits(200.0, 1000.0, 270.0))


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def drain(sim) -> list[str]:
    out = []
    while (b := sim.readline()):
        out.append(b.decode().strip())
    return out


# ---------------------------------------------------------------- codes
def test_same_number_means_different_things_per_family():
    assert "dual" in alarm_text("grbl11", 10)
    assert "E-stop" in alarm_text("grblhal", 10)
    assert "spindle" in alarm_text("fluidnc", 10)
    assert "homing" in error_text("grbl11", 10) and "soft limit" in error_text("grblhal", 10)
    assert "unknown" in error_text("grbl11", 999)


def test_code_tables_cover_the_documented_ranges():
    assert set(range(1, 18)) | set(range(20, 39)) <= set(ERRORS["grbl11"]) - {18, 19}
    assert set(range(1, 11)) == set(ALARMS["grbl11"])
    assert set(range(1, 23)) == set(ALARMS["grblhal"])
    assert set(range(1, 19)) == set(ALARMS["fluidnc"])
    assert CRITICAL["grbl11"] == {1, 2}
    assert loses_position("grbl11", 1) and loses_position("grbl11", 3) and not loses_position("grbl11", 2)


# ---------------------------------------------------------------- parsing
def test_status_variants_parse():
    r = parse_status("<Run|MPos:-10.000,-5.500,-1.000|Bf:13,128|FS:1000,0|Ov:100,100,100>")
    assert r.state == "Run" and r.mpos == (-10.0, -5.5, -1.0) and r.bf == (13, 128) and r.ov == (100, 100, 100)
    h = parse_status("<Alarm:11|MPos:0.000,0.000,0.000|Bf:35,1023|FS:0,0|H:0,7>")
    assert h.state == "Alarm" and h.alarm_code == 11 and grblhal.homed_axes(h) == "XYZ"
    assert parse_status("<Hold:1|MPos:1,2,3>").sub == 1 and not parse_status("<Hold:1|MPos:1,2,3>").hold_complete
    f = parse_status("<Idle|MPos:100.000,100.000,0.000,0.000|FS:0,0|Pn:P>")
    assert len(f.mpos) == 4 and f.pins == "P"
    assert parse_status("<Bogus|MPos:1,2,3>") is None and parse_status("ok") is None


def test_wpos_only_reports_need_a_wco_before_they_give_mpos():
    tr = StatusTracker()
    a = tr.feed(parse_status("<Idle|WPos:1.000,2.000,3.000|FS:0,0>"))
    assert a.mpos is None  # unknown, never WPos passed off as MPos
    tr.feed(parse_status("<Idle|WPos:1.000,2.000,3.000|FS:0,0|WCO:-10.000,-20.000,-30.000>"))
    c = tr.feed(parse_status("<Idle|WPos:2.000,2.000,3.000|FS:0,0>"))
    assert c.mpos == (-8.0, -18.0, -27.0)
    tr.forget_offsets()
    assert tr.feed(parse_status("<Idle|WPos:2.000,2.000,3.000|FS:0,0>")).mpos is None


def test_classify():
    assert classify("ok").kind == "ok"
    assert classify("error:9").code == 9 and classify("ALARM:2").kind == "alarm"
    assert classify("[MSG:Reset to continue]").kind == "msg"
    assert classify("[PRB:1.000,2.000,3.000:1]").kind == "feedback"
    assert classify("Grbl 1.1f ['$' for help]").kind == "banner"
    assert classify("$110=10000.000").kind == "setting"


def test_detect_banner():
    assert detect("Grbl 1.1f ['$' for help]") == "grbl11"
    assert detect("Grbl 1.1f ['$' or '$HELP' for help]") == "grblhal"
    assert detect("GrblHAL 1.1f ['$' or '$HELP' for help]") == "grblhal"
    assert detect("Grbl 3.9 [FluidNC v3.9.9 (wifi) '$' for help]") == "fluidnc"
    with pytest.raises(ValueError):
        detect("Marlin 2.1")


def test_sanitize_refuses_what_would_act_as_realtime():
    c = CAPS["grbl11"]
    assert sanitize("  G1 X1 F100 ", c) == "G1 X1 F100"
    with pytest.raises(LineRefused, match="realtime"):
        sanitize("(DJ says hello!)", c)  # gnea/grbl#916
    with pytest.raises(LineRefused, match="ASCII"):
        sanitize("(Größe) G0 X1", c)  # UTF-8 bytes >= 0x80 are realtime commands
    with pytest.raises(LineRefused, match="one line"):
        sanitize("G0 X1\nG0 X2", c)
    long = "G1 X1.000 Y1.000 Z1.000 F100 " + "(" + "x" * 60 + ")"
    with pytest.raises(LineRefused, match="line buffer"):
        sanitize(long, c)  # Grbl 1.1: 80-char line buffer, error:11 and the line dropped
    assert sanitize(long, CAPS["grblhal"]) == long.strip()


def test_realtime_bytes_are_per_family():
    assert CAPS["grblhal"].rt("status_all") == b"\x87"
    assert CAPS["fluidnc"].rt("macro0") == b"\x87"  # same byte, a different action
    with pytest.raises(LineRefused):
        CAPS["fluidnc"].rt("status_all")
    with pytest.raises(LineRefused):
        CAPS["grbl11"].rt("tool_ack")


# ---------------------------------------------------------------- $I, $pins, $ES, YAML
def test_grbl11_info_carbide_build():
    caps = grbl11.caps_from_info(["[VER:1.1f.20170131:]", "[OPT:VNZ,14,128]", "ok"])
    assert caps.planner_blocks == 14 and caps.rx_buffer_bytes == 128 and caps.extras["line_numbers"]
    assert grbl11.planner_blocks_from_idle_bf(parse_status("<Idle|MPos:0,0,0|Bf:14,128|FS:0,0>")) == 14
    s = grbl11.parse_settings(["$100=40.000", "$110=10000.000", "[MSG:x]", "ok"])
    assert s == {"$100": 40.0, "$110": 10000.0}
    keys = {x.key for x in grbl11.SETTINGS}
    assert {"$0", "$32", "$100", "$132"} <= keys and len(keys) == len(grbl11.SETTINGS)


def test_grblhal_info_pins_schema():
    caps = grblhal.caps_from_info(["[VER:1.1f.20261215:]", "[OPT:VNMSL,35,1024,3,0]", "[AXS:4:XYZA]",
                                   "[NEWOPT:ENUMS,RT+,HOME,TC,ES,MPG]", "[FIRMWARE:grblHAL]",
                                   "[PLUGIN:Bluetooth v0.01]", "[PLUGIN:SDCARD v1.12]", "ok"])
    assert caps.axes == ("X", "Y", "Z", "A") and caps.planner_blocks == 35 and caps.tool_change == "manual"
    assert caps.extras["estop"] and caps.extras["plugins"] == ("Bluetooth v0.01", "SDCARD v1.12")
    assert grblhal.parse_pins(["[PIN:PA0,X limit]", "[PIN:PB3,Probe]", "ok"]) == [("PA0", "X limit"), ("PB3", "Probe")]
    sch = grblhal.parse_settings_schema(["[SETTING:110|1|X max rate|mm/min|6|###0.000|0|||0|0]", "garbage"])
    assert sch[110].name == "X max rate" and sch[110].unit == "mm/min"


FLUID_CFG = """
name: "Test machine"   # comment
board: 6 Pack
planner_blocks: 32
junction_deviation_mm: 0.01
axes:
  x:
    steps_per_mm: 80.000
    max_rate_mm_per_min: 5000
    homing:
      cycle: 2
      mpos_mm: 0
  y:
    steps_per_mm: 80
    homing:
      cycle: 0
  z:
    steps_per_mm: 400
probe:
  pin: gpio.36:low
coolant:
  flood_pin: gpio.2
PWM:
  output_pin: gpio.4
macros:
  after_homing: G53G00X520Y-165Z130
"""


def test_fluidnc_config_to_caps():
    cfg = miniyaml.loads(FLUID_CFG)
    assert miniyaml.get(cfg, "axes/x/steps_per_mm") == 80.0 and cfg["name"] == "Test machine"
    caps = fluidnc.caps_from_config(cfg)
    assert caps.axes == ("X", "Y", "Z") and caps.extras["homing_axes"] == ("X",)
    assert caps.planner_blocks == 32 and caps.probing and caps.coolant == ("flood",) and caps.spindle
    assert caps.extras["macros"] == ("after_homing",)
    noprobe = fluidnc.caps_from_config(miniyaml.loads("axes:\n  x:\n    steps_per_mm: 1\nprobe:\n  pin: NO_PIN\n"))
    assert noprobe.probing == () and not noprobe.homing


def test_fluidnc_config_dump_drops_pushes_and_set_line_is_checked():
    lines = ["board: x", "<Idle|MPos:0,0,0|FS:0,0>", "axes:", "  x:", "[MSG:INFO: hi]",
             "    steps_per_mm: 5", "ok"]
    assert fluidnc.parse_config_dump(lines)["axes"]["x"]["steps_per_mm"] == 5
    assert fluidnc.set_item_line("/axes/x/steps_per_mm", 80.0) == "$/axes/x/steps_per_mm=80.0"
    with pytest.raises(ValueError):
        fluidnc.set_item_line("/axes/x/../y", 1)
    with pytest.raises(ValueError):
        fluidnc.set_item_line("/axes/x/steps_per_mm", "80!")
    with pytest.raises(miniyaml.YamlError):
        miniyaml.loads("a:\n\tb: 1\n")


# ---------------------------------------------------------------- streaming bookkeeping
def test_char_counter_attributes_replies_in_order():
    cc = CharCounter(20)
    for ln in ("G1 X1", "G1 X2", "G1 X3"):  # 6 bytes each
        assert cc.fits(ln)
        cc.push(ln)
    assert not cc.fits("G1 X4")  # 18 + 6 > 20
    assert cc.answer(Incoming("ok", None, "ok")) == 0
    assert cc.answer(Incoming("error", 20, "error:20")) == 1
    assert cc.error_line == 1 and cc._after == [2]  # line 2 was already in the controller
    with pytest.raises(ValueError):
        cc.answer(Incoming("status", None, "<Idle>"))


# ---------------------------------------------------------------- planner
def _job(name: str = "job-testpart-A1-real"):
    d = json.load(gzip.open(FIX / f"{name}.json.gz", "rt"))
    start = tuple(float(v) for v in re.search(r"MPos:([-\d.]+),([-\d.]+),([-\d.]+)", d["start_status"]).groups())
    moves = []
    for ln in d["lines"]:
        x, y, z, f = re.match(r"G53 G21 (?:G94 )?G1 X(\S+) Y(\S+) Z(\S+) F(\d+)", ln).groups()
        moves.append(Move((float(x), float(y), float(z)), float(f)))
    return d, start, moves


def test_planner_predicts_real_job_time():
    """2026-12-19 testpart-A1 (3415 lines, Shapeoko 4 XL, Grbl 1.1f, Ov 100): Run lasted
    322.99 s. Look-ahead with junction deviation 0.02 predicts it within 1 %; planning every
    block rest-to-rest (SimGrbl today) is 17 % slow."""
    d, start, moves = _job()
    real = d["last_run_s"] - d["first_run_s"]
    t_la = total_time(plan(start, moves, SHAPEOKO, 0.02, lookahead=14))
    t_rr = rest_to_rest_time(start, moves, SHAPEOKO)
    assert abs(t_la - real) / real < 0.01, (t_la, real)
    assert (t_rr - real) / real > 0.10, (t_rr, real)


def test_planner_predicts_a_short_segment_job_too():
    """2026-12-18 coupon-301: 2740 lines, median segment 0.11 mm. Real Run 126.99 s."""
    d, start, moves = _job("job-coupon-301-real")
    real = d["last_run_s"] - d["first_run_s"]
    t_la = total_time(plan(start, moves, SHAPEOKO, 0.02, lookahead=14))
    assert abs(t_la - real) / real < 0.01, (t_la, real)


def test_stream_model_matches_real_job_and_shows_starvation_on_tiny_fast_segments():
    from controllers.streammodel import stream_time
    d, start, moves = _job("job-coupon-301-real")
    real = d["last_run_s"] - d["first_run_s"]
    r = stream_time(start, moves, SHAPEOKO, 0.02, 14)  # send-response, 6.5 ms round trip
    assert abs(r.total_s - real) / real < 0.01
    eng = [Move((-100 + 0.05 * i, -100 + 2 * math.sin(i * 0.05), -10.0), 2500) for i in range(1, 801)]
    one = stream_time((-100.0, -100.0, -10.0), eng, SHAPEOKO, 0.02, 14, inflight=1)
    three = stream_time((-100.0, -100.0, -10.0), eng, SHAPEOKO, 0.02, 14, inflight=3)
    assert one.slowdown > 2.0 and three.slowdown < 1.1


def test_planner_tracks_the_job_as_it_runs():
    """Mid-job, with the planner full, line i+15 is sent when block i finishes (the 15th
    slot frees). The predicted finish of block i lands within 1 s of that, 90 % of the time."""
    d, start, moves = _job()
    prof = plan(start, moves, SHAPEOKO, 0.02, lookahead=14)
    cum, t = [], 0.0
    for p in prof:
        t += p.duration
        cum.append(t)
    tx, t0 = d["tx_s"], d["first_run_s"]
    errs = sorted(abs((tx[i + 15] - t0) - cum[i]) for i in range(200, len(cum) - 15))
    assert errs[int(len(errs) * 0.9)] < 1.0


def test_junction_speed_geometry():
    assert junction_speed((1, 0, 0), (1, 0, 0), 500, 0.02) == math.inf
    assert junction_speed((1, 0, 0), (-1, 0, 0), 500, 0.02) == 0.0
    v90 = junction_speed((1, 0, 0), (0, 1, 0), 500, 0.02)
    s = math.sqrt(0.5 * (1 - 0.0))
    assert v90 == pytest.approx(math.sqrt(500 * 0.02 * s / (1 - s)))


def test_plan_flows_through_collinear_segments_and_stops_at_the_end():
    moves = [Move((i * 1.0, 0.0, 0.0), 3000) for i in range(1, 101)]
    prof = plan((0.0, 0.0, 0.0), moves, SHAPEOKO, 0.02)
    assert prof[0].v_entry == 0 and prof[-1].v_exit == 0
    assert max(p.v_cruise for p in prof) == pytest.approx(50.0)
    one = plan((0.0, 0.0, 0.0), [Move((100.0, 0.0, 0.0), 3000)], SHAPEOKO, 0.02)
    assert total_time(prof) == pytest.approx(total_time(one), rel=1e-6)
    assert rest_to_rest_time((0.0, 0.0, 0.0), moves, SHAPEOKO) > 3 * total_time(prof)


def test_short_lookahead_is_slower_than_long():
    moves = [Move((i * 0.1, 0.0, 0.0), 6000) for i in range(1, 401)]
    t3 = total_time(plan((0.0, 0.0, 0.0), moves, SHAPEOKO, 0.02, lookahead=3))
    t15 = total_time(plan((0.0, 0.0, 0.0), moves, SHAPEOKO, 0.02, lookahead=15))
    assert t3 > t15 * 1.2


def test_quantize_arc_and_hold_distance():
    assert quantize((0.0123, 0.0, 0.0031), SHAPEOKO) == (0.0, 0.0, 0.005)
    n = arc_segments(1.0, 2 * math.pi, 0.002)
    assert n == 49  # a 1 mm radius full circle at $12=0.002: 49 chords of 0.13 mm
    assert arc_segments(100.0, math.pi / 2, 0.002) > arc_segments(10.0, math.pi / 2, 0.002)
    assert hold_distance(50.0, 500.0) == pytest.approx(2.5)


def test_backlash_compensation_inserts_takeups_on_reversal_only():
    moves = [Move((10.0, 0.0, 0.0), 1000), Move((20.0, 0.0, 0.0), 1000), Move((5.0, 0.0, 0.0), 1000),
             Move((5.0, 3.0, 0.0), 1000)]
    out = with_backlash((0.0, 0.0, 0.0), moves, (0.13, 0.0, 0.0))
    comp = [m for m in out if m.comp]
    assert len(comp) == 1 and comp[0].target[0] == pytest.approx(20.0 - 0.13)
    assert out[-1].target == pytest.approx((5.0 - 0.13, 3.0, 0.0))


# ---------------------------------------------------------------- the dialect simulator
def test_sim_feed_hold_decelerates_and_resume_is_dropped_until_complete():
    c = Clock()
    s = FirmwareSim(config_for("grbl11", homing_enabled=False), clock=c)
    drain(s)
    s.write(b"G53 G1 X-100 F3000\n")
    c.t = 0.5
    s.write(b"!")
    s.write(b"?")
    assert drain(s)[-1].startswith("<Hold:1")
    s.write(b"~")  # during the deceleration: dropped
    c.t = 1.0
    s.write(b"?")
    assert drain(s)[-1].startswith("<Hold:0")
    s.write(b"~")
    s.write(b"?")
    assert drain(s)[-1].startswith("<Run")


def test_sim_rapid_runs_at_the_moving_axes_rates():
    """Grbl limits a G0 per axis: X alone at X's $110 (10000), not Z's slower $112 (1000)."""
    from controllers.firmsim import rapid_rate
    ax = config_for("grbl11").axes
    assert rapid_rate((0, 0, 0), (-100, 0, 0), ax) == pytest.approx(10000.0)
    assert rapid_rate((0, 0, 0), (0, 0, -10), ax) == pytest.approx(1000.0)
    assert rapid_rate((0, 0, 0), (-30, -40, 0), ax) == pytest.approx(10000.0 / 0.8)  # Y's share limits it
    c = Clock()
    s = FirmwareSim(config_for("grbl11", homing_enabled=False), clock=c)
    drain(s)
    s.write(b"G53 G0 X-100\n")
    c.t = 1.0  # 100 mm at 10000 mm/min with 500 mm/s^2: about 0.93 s; at 1000 mm/min it would be 6 s
    s.write(b"?")
    assert drain(s)[-1].startswith("<Idle")


def test_sim_reset_alarms_only_while_moving():
    c = Clock()
    s = FirmwareSim(config_for("grbl11", homing_enabled=False), clock=c)
    drain(s)
    s.write(b"G53 G1 X-100 F3000\n")
    c.t = 0.5
    s.write(b"\x18")
    assert "ALARM:3" in drain(s)
    s2 = FirmwareSim(config_for("grbl11", homing_enabled=False), clock=c)
    c.t = 0.0
    drain(s2)
    s2.write(b"G53 G1 X-100 F3000\n")
    c.t = 0.5
    s2.write(b"!")
    c.t = 1.0
    s2.write(b"\x18?")
    out = drain(s2)
    assert "ALARM:3" not in out and out[-1].startswith("<Idle")


def test_sim_planner_full_holds_the_ok_and_bf_reports_it():
    c = Clock()
    s = FirmwareSim(config_for("grbl11", homing_enabled=False), clock=c)
    drain(s)
    for i in range(1, 21):
        s.write(f"G53 G1 X-{i} F600\n".encode())
    oks = drain(s).count("ok")
    assert oks == 14  # 14 planned, the rest wait in the RX buffer without an ok
    s.write(b"?")
    assert "|Bf:0," in drain(s)[-1]


def test_sim_feed_override_acts_on_the_running_block():
    c = Clock()
    s = FirmwareSim(config_for("grbl11", homing_enabled=False), clock=c)
    drain(s)
    s.write(b"G53 G1 X-50 F1200\n")  # 20 mm/s: 2.5 s
    c.t = 0.5
    s.write(b"\x92" * 5)  # -50 %
    c.t = 2.6
    s.write(b"?")
    assert drain(s)[-1].startswith("<Run")  # the block already planned slowed down too
    c.t = 5.0
    s.write(b"?")
    assert drain(s)[-1].startswith("<Idle")


def test_sim_rx_overflow_loses_bytes():
    c = Clock()
    s = FirmwareSim(config_for("grbl11", homing_enabled=False), clock=c)
    drain(s)
    s.write(b"".join(f"G53 G1 X-{i} F600\n".encode() for i in range(1, 40)))
    assert s.rx_lost > 0  # Grbl does not NAK: why the char-counting budget exists


def test_sim_dwell_reads_idle():
    c = Clock()
    s = FirmwareSim(config_for("grbl11", homing_enabled=False), clock=c)
    drain(s)
    s.write(b"G4 P2\n?")
    out = drain(s)
    assert "ok" not in out and out[-1].startswith("<Idle")  # gnea/grbl#166
    c.t = 2.1
    assert "ok" in drain(s)


def test_sim_probe_reports_and_alarms():
    c = Clock()
    s = FirmwareSim(config_for("grbl11", homing_enabled=False, probe_at={"Z": -5.0}), clock=c)
    drain(s)
    s.write(b"G38.2 G91 Z-10 F100\n")
    out = drain(s)
    assert out[0] == "[PRB:0.000,0.000,-5.000:1]" and out[1] == "ok"
    s.write(b"G38.2 G91 Z-1 F100\n")  # starts on the triggered probe
    assert "ALARM:4" in drain(s)


def test_sim_probe_miss_is_alarm_5_for_g38_2_and_quiet_for_g38_3():
    c = Clock()
    s = FirmwareSim(config_for("grbl11", homing_enabled=False, probe_at={"Z": -50.0}), clock=c)
    drain(s)
    s.write(b"G38.3 G91 Z-1 F100\n")
    assert drain(s)[-2:] == ["[PRB:0.000,0.000,-1.000:0]", "ok"]
    s.write(b"G38.2 G91 Z-1 F100\n")
    assert "ALARM:5" in drain(s)


def test_sim_grblhal_tool_change_needs_ack_then_start():
    c = Clock()
    s = FirmwareSim(config_for("grblhal", homing_enabled=False), clock=c)
    drain(s)
    s.write(b"M6 T2\n")
    s.write(b"?")
    assert drain(s)[-1].startswith("<Tool")
    s.write(b"~")
    s.write(b"?")
    assert drain(s)[-1].startswith("<Tool")  # cycle start alone does not end it
    s.write(b"\xa3~")
    assert "ok" in drain(s)


def test_sim_status_formats_per_dialect():
    c = Clock()
    hal = FirmwareSim(config_for("grblhal"), clock=c)
    drain(hal)
    hal.write(b"?")
    assert drain(hal)[-1].startswith("<Alarm:11|")
    w = FirmwareSim(config_for("grbl11", homing_enabled=False, report_wpos=True), clock=c)
    drain(w)
    w.write(b"?")
    assert "|WPos:" in drain(w)[-1]


# ---------------------------------------------------------------- FamilyLink on the sim
@pytest.fixture
def g11():
    link, sim = open_sim("grbl11", homing_enabled=False)
    yield link, sim
    link.close()


def test_link_critical_alarm_refuses_at_once_and_reset_clears(g11):
    link, sim = g11
    sim.trigger_hard_limit()
    time.sleep(0.05)
    t0 = time.time()
    with pytest.raises(CriticalAlarm):
        link.send("$X")
    with pytest.raises(CriticalAlarm, match="status"):
        link.status()
    assert time.time() - t0 < 0.5
    link.realtime("reset")
    time.sleep(0.05)
    assert not link.critical and link.position_lost
    assert link.status().state == "Alarm"
    link.send("$X")
    assert link.status().state == "Idle"


def test_link_resume_waits_for_hold_complete(g11):
    link, sim = g11
    link.send("G53 G1 X-60 F3000")
    time.sleep(0.4)
    link.hold()
    link.resume()  # sent at once, '~' would be lost in Hold:1
    time.sleep(0.05)
    assert link.status().state == "Run"


def test_link_stop_keeps_position(g11):
    link, sim = g11
    link.send("G53 G1 X-60 F3000")
    time.sleep(0.4)
    assert link.stop() is True
    time.sleep(0.05)
    assert "ALARM:3" not in link.messages and link.status().state == "Idle"


def test_link_jog_cancel_catches_the_inflight_jog():
    """grbl11: a $J= sent just before 0x85 is still in the RX buffer, runs after the cancel
    (gnea/grbl#837). FamilyLink.jog_cancel cancels it too; on grblHAL one cancel is enough."""
    for fam in ("grbl11", "grblhal"):
        link, sim = open_sim(fam, homing_enabled=False)
        try:
            link.send("$J=G91 G21 X5 F600")
            time.sleep(0.2)
            sim.write(b"$J=G91 G21 X5 F600\n")  # what a sender has in flight
            with link._lock:
                link.inflight.append("$J=G91 G21 X5 F600")
            link.jog_cancel()
            time.sleep(0.6)
            x = link.status().mpos[0]
            time.sleep(0.4)
            assert link.status().mpos[0] == pytest.approx(x) and x < 4.0, (fam, x)
        finally:
            link.close()


def test_link_stream_char_counting_and_error_attribution():
    link, sim = open_sim("grbl11", homing_enabled=False)
    try:
        lines = [f"G53 G1 X-{i * 0.5:.1f} F6000" for i in range(1, 30)]
        lines[10] = "G53 G1 Q5"  # error:20
        res = link.stream(lines, timeout=20)
        assert res.error_line == 10 and res.error == "error:20"
        assert len(res.in_controller_after_error) > 0  # already in Grbl: they will execute
        assert res.sent < len(lines)
    finally:
        link.close()


def test_link_refuses_gcode_in_alarm_but_allows_queries():
    link, sim = open_sim("grbl11")  # homing enabled: boots in alarm
    try:
        time.sleep(0.05)
        link.status()
        assert link.status().state == "Alarm"
        with pytest.raises(ControllerError):
            link.send("G53 G1 X-1 F100")
        link.send("$I")
    finally:
        link.close()


def test_fluidnc_status_survives_critical_alarm():
    link, sim = open_sim("fluidnc", homing_enabled=False)
    try:
        sim.trigger_hard_limit()
        time.sleep(0.05)
        assert link.critical and link.status().state == "Alarm"
    finally:
        link.close()


# ---------------------------------------------------------------- Grbl11Adapter over GrblLink
def test_grbl11_adapter_wraps_grbllink_and_keeps_its_policy(tmp_path):
    from grbl import GrblLink
    from policy import Limits, Policy, Refused
    from simgrbl import SimGrbl
    pol = Policy(Limits(5.0, 50.0, 1000.0, frozenset("XYZ")), allow_unlock=True)
    link = GrblLink(SimGrbl(), tmp_path / "log.jsonl", pol)
    ad = grbl11.Grbl11Adapter(link)
    try:
        assert ad.status().state == "Idle"
        ad.send("G91 G21 G94 G1 X1.0 F500")
        with pytest.raises(Refused):
            ad.send("G0 X100")  # the policy still decides
        with pytest.raises(LineRefused):
            ad.send("G91 G21 G94 G1 X1.0 F500 (stop!)")
        with pytest.raises(LineRefused):
            ad.realtime("spindle_stop")
    finally:
        ad.close()


# ---------------------------------------------------------------- network transports
def _sim_server(sim, kind: str, **kw):
    """A SimServer on the first free port of its range (8800-8809), per xdist worker."""
    from conftest import ports_for_worker
    from controllers.simserver import PORTS, SimServer
    for p in ports_for_worker(tuple(PORTS)):
        try:
            return SimServer(sim, p, kind, **kw)
        except OSError:
            continue
    raise RuntimeError("no free sim-server port")


def test_telnet_transport_against_sim_server():
    from controllers.simserver import SimServer
    from controllers.transports import TcpTransport
    sim = FirmwareSim(config_for("fluidnc", homing_enabled=False))
    srv = _sim_server(sim, "telnet")
    try:
        link = fluidnc.open_fluidnc(TcpTransport("127.0.0.1", srv.port))
        time.sleep(0.1)
        assert link.status().state == "Idle"
        link.send("G53 G1 X-1 F600")
        link.close()
    finally:
        srv.close()


def test_websocket_transport_reassembles_split_frames():
    from controllers.simserver import SimServer
    from controllers.transports import WebSocketTransport
    sim = FirmwareSim(config_for("fluidnc", homing_enabled=False))
    srv = _sim_server(sim, "websocket", chunk=5)
    try:
        t = WebSocketTransport("127.0.0.1", srv.port)
        link = fluidnc.open_fluidnc(t)
        time.sleep(0.1)
        r = link.status()
        assert r.state == "Idle" and r.mpos == (0.0, 0.0, 0.0)
        link.send("G53 G1 X-1 F600")
        assert any(m.startswith("currentID:") for m in t.control)
        assert not any("currentID" in m for m in link.messages)
        link.close()
    finally:
        srv.close()


def test_sim_server_refuses_ports_outside_the_sim_range():
    with pytest.raises(ValueError):
        from controllers.simserver import SimServer
        SimServer(FirmwareSim(), 8765)


def test_sim_carriage_stops_at_the_frame_and_homing_finds_it():
    """Build 38: before homing, jogs ran the drawn head out of the machine. The carriage now stops at
    the frame (2 mm past the travel, a SIM CHOICE) while MPos keeps counting, as Grbl does; homing
    brings the two together again."""
    c = Clock()
    s = FirmwareSim(config_for("grbl11"), clock=c)
    drain(s)
    s.write(b"$X\n")
    s.write(b"$J=G91 G21 X50 F6000\n")      # from power-up at 0: 50 mm into the frame
    c.t = 2.0
    drain(s)
    assert s.pos[0] == pytest.approx(50.0) and s.physical()[0] == pytest.approx(FirmwareSim.MECH_OVER_MM)
    s.write(b"$J=G91 G21 X-10 F6000\n")     # back off: the lost 48 mm stay lost
    c.t = 4.0
    drain(s)
    assert s.pos[0] == pytest.approx(40.0) and s.physical()[0] == pytest.approx(FirmwareSim.MECH_OVER_MM - 10)
    s.write(b"$J=G91 G21 Y-2000 F6000\n")   # past the far end
    c.t = 30.0
    drain(s)
    assert s.physical()[1] == pytest.approx(-s.cfg.travel[1] - FirmwareSim.MECH_OVER_MM)
    s.write(b"$H\n")
    c.t = 31.0
    drain(s)
    assert s.homed and s.physical() == pytest.approx(s.pos[:3]), "homing finds the carriage again"
