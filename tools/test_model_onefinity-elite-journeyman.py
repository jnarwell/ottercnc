"""Onefinity Gen 2 Elite Journeyman: the preset and its sim block, the stock RTS-X control's
simulator (controllers/sim_rtsx.py) against what docs.realtimecnc.com says it does, and the
RTS-CE (grblHAL) alternative on controllers/firmsim.py."""
import json
import time

import pytest

from controllers import firmsim as F
from controllers import sim_rtsx as R
from studioapi import profiles as PR

ID = "onefinity-elite-journeyman"
PRESET = json.loads((PR.LIBRARY / f"{ID}.json").read_text())
SIM = PRESET["sim"]


# ---------------------------------------------------------------- the preset and its sim block
def test_sim_block_names_the_model_and_drive():
    assert SIM["version"] == 1 and SIM["model3d"] == ID
    assert {SIM["drive"][a] for a in "XYZ"} == {"ball_screw"}
    assert SIM["drive"]["motors"] == "stepper_closed"
    assert "https://" in SIM["drive"]["source"]


def test_sim_block_controller_is_the_stock_rtsx_with_rtsce_as_the_live_alternative():
    c = SIM["controller"]
    assert c["family"] == "rtsx" and c["simulator"] == "controllers/sim_rtsx.py"
    assert c["rx_buffer"] is None and c["planner_blocks"] is None  # not published
    assert "https://docs.realtimecnc.com" in c["source"]
    alt = SIM["options"]["rts-ce"]["controller"]  # the live alternative: --sim-option rts-ce
    assert alt["family"] == "grblhal" and alt["rx_buffer"] == 1024 and alt["planner_blocks"] == 100
    assert "https://github.com/RealTime-CNC/rts-ce" in alt["source"]
    assert c["settings"]["mpos_offset_mm"] == [PRESET["profile"]["params"]["travel_x_mm"]["value"],
                                               PRESET["profile"]["params"]["travel_y_mm"]["value"], 0.0]


def test_sim_block_parts_are_sourced_or_absent():
    assert SIM["rotary"] is None and SIM["tool_changer"] is None  # base machine: both are options
    for k in ("spindle", "bed"):
        assert "https://" in SIM[k]["source"], k
    for name, part in (("atc", "tool_changer"), ("a-axis", "rotary")):
        assert "https://" in SIM["options"][name][part]["source"], name
    for term, e in SIM["errors"].items():
        assert e["source"] and e["kind"] in ("vendor", "paper", "measured_public", "typical"), term


def test_tool_changer_is_the_optional_easy_atc_rack():
    tc = SIM["options"]["atc"]["tool_changer"]  # an add-on: --sim-option atc
    assert tc["kind"] == "rack" and SIM["tool_changer"] is None
    assert tc["requires_spindle"]["name"].startswith("Redline 80 mm ER20") and "redlinecnc.com" in tc["requires_spindle"]["source"]
    assert tc["pockets"] == 4 and tc["max_pockets"] == 16
    assert "collet nut" in tc["change_method"] and "tool setter" in tc["change_method"]
    assert any("80 mm ER20" in r for r in tc["requires"])
    assert tc["change_s"] is None  # not published: left for the core's typical value
    assert "onefinitycnc.com/product-page/onefinity-easy-atc" in tc["source"]
    assert "docs.realtimecnc.com/settings" in tc["source"]
    assert "tool_changer_option" not in SIM and "rotary_option" not in SIM


def test_steps_per_mm_follow_the_screw_leads_and_2000_steps_per_rev():
    p = PRESET["profile"]["params"]
    assert p["steps_per_mm_x"]["value"] == p["steps_per_mm_y"]["value"] == 2000 / 16
    assert p["steps_per_mm_z"]["value"] == 2000 / 10
    for a in "xyz":
        assert p[f"steps_per_mm_{a}"]["confidence"] == "estimated"


# ---------------------------------------------------------------- the stock RTS-X control
class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t

    def run(self, sim, seconds: float, step: float = 0.05) -> dict:
        end = self.t + seconds
        st = sim.status()
        while self.t < end:
            self.t += step
            st = sim.status()
        return st


@pytest.fixture
def rig():
    clk = Clock()
    sim = R.RtsxSim(R.config_from_preset(PRESET), clock=clk)
    return sim, clk


def homed(rig):
    sim, clk = rig
    sim.home_all()
    clk.run(sim, 1.0)
    assert all(sim.homed)
    return sim, clk


def test_config_from_preset_takes_the_presets_numbers():
    cfg = R.config_from_preset(PRESET)
    assert cfg.travel_max[:2] == (1245.0, 838.0) and cfg.travel_min[2] == -163.0
    assert cfg.limits[0].max_rate_mm_min == 15240.0 and cfg.limits[2].max_rate_mm_min == 5715.0
    assert cfg.limits[0].steps_per_mm == 125.0
    assert all(cfg.step_rate_ok().values())  # 125 x 15240 / 60 = 31.75 kHz < 100 kHz


def test_start_refused_until_homed(rig):
    sim, clk = rig
    sim.load("G0 X10\n")
    assert not sim.start()
    assert sim.messages[-1] == "Home machine before starting program."


def test_homing_goes_z_then_x_then_y(rig):
    sim, clk = rig
    sim.home_all()
    order = []
    for _ in range(40):
        clk.t += 0.05
        sim.status()
    while not sim.events.empty():
        ev = sim.events.get()
        if ev["event"] == "homed":
            order.append(ev["axis"])
    assert order == ["Z", "X", "Y"]


def test_a_program_runs_to_its_end(rig):
    sim, clk = homed(rig)
    sim.load("G21 G90\nG0 X100 Y100\nG1 Z-5 F600\nG2 X120 Y100 I10 J0 F1200\nG0 Z0\nM30\n")
    assert sim.start()
    st = clk.run(sim, 20)
    assert st["state"] == "Idle"
    assert st["mpos"][:3] == [120.0, 100.0, 0.0]


def test_out_of_bounds_names_the_axis_and_does_not_start(rig):
    sim, clk = homed(rig)
    sim.load("G0 X10 Y10\nG0 X1300\n")
    assert not sim.start()
    assert sim.messages[-1] == "Out of Bounds: X"
    assert sim.status()["state"] == "Idle"


@pytest.mark.parametrize("line,msg", [
    ("G38.2 Z-10 F100", "Unsupported GCODE command"),
    ("G41 D1", "Unsupported GCODE command"),
    ("M98 P1", "Unsupported GCODE command"),
    ("G1 X10", "Undefined feed rate"),
    ("T300 M6", "Invalid tool number"),
    ("G2 X10 Y0 F100", "Offsets missing in plane"),
    ("G2 X10 Y0 I1 J0 F100", "Invalid arc target"),
    ("G2 X50 Y0 R10 F100", "Invalid arc radius"),
    ("G92", "No axis words"),
    ("G0 X1 X2", "Word repeated"),
    ("G0 X", "Value missing"),
    ("G0 X1.2.3", "Invalid number format"),
])
def test_refused_lines_stop_the_program_with_the_documented_message(rig, line, msg):
    sim, clk = homed(rig)
    sim.load(f"G0 X20 Y20\n{line}\nG0 X30\n")
    assert sim.start()
    clk.run(sim, 5)
    assert sim.error_log[-1] == f"Error line 2: {msg}"
    assert sim.status()["state"] == "Idle"
    assert sim.status()["mpos"][0] == 20.0  # line 3 never ran


def test_mdi_travel_exceeded_once_homed(rig):
    sim, clk = homed(rig)
    assert not sim.mdi("G0 Y900")
    assert sim.error_log[-1] == "Error line 1: Machine travel exceeded"


def test_pause_decelerates_and_resume_finishes(rig):
    sim, clk = homed(rig)
    sim.load("G1 X1000 F6000\n")
    sim.start()
    clk.run(sim, 2.0)
    x_at_pause = sim.status()["mpos"][0]
    sim.pause_program()
    st = clk.run(sim, 1.0)
    assert st["state"] == "Paused"
    assert x_at_pause < st["mpos"][0] < 1000  # it stopped further on, not at once and not at the end
    assert sim.start()
    st = clk.run(sim, 15)
    assert st["state"] == "Idle" and st["mpos"][0] == pytest.approx(1000.0)


def test_raise_z_on_pause_stops_the_spindle_and_returns(rig):
    sim, clk = rig
    sim.cfg.raise_z_on_pause = True
    homed(rig)
    sim.load("M3 S18000\nG1 Z-10 F3000\nG1 X500 F3000\n")
    sim.start()
    clk.run(sim, 2.0)
    sim.pause_program()
    st = sim.status()
    assert st["mpos"][2] == 0.0 and st["spindle"]["rpm"] == 0.0
    sim.start()
    st = clk.run(sim, 0.05)
    assert st["mpos"][2] == pytest.approx(-10.0) and st["spindle"]["rpm"] == 18000.0
    assert clk.run(sim, 15)["mpos"][0] == pytest.approx(500.0)


def test_m0_pauses_with_its_comment(rig):
    sim, clk = homed(rig)
    sim.load("G0 X10\nM0 (flip the part)\nG0 X20\n")
    sim.start()
    st = clk.run(sim, 2)
    assert st["state"] == "Paused" and sim.messages[-1] == "M0 Pause: flip the part"
    sim.start()
    assert clk.run(sim, 2)["mpos"][0] == 20.0


def test_estop_stops_and_unhomes(rig):
    sim, clk = homed(rig)
    sim.load("G1 X800 F3000\n")
    sim.start()
    clk.run(sim, 1)
    sim.estop(True)
    st = sim.status()
    assert st["state"] == "Hardware E-Stop" and not any(st["homed"].values())
    sim.estop(False)
    sim.load("G0 X1\n")
    assert not sim.start() and sim.messages[-1] == "Home machine before starting program."


def test_motor_error_unhomes_that_axis_and_blocks_homing_until_reset(rig):
    sim, clk = homed(rig)
    sim.load("G1 X800 F3000\n")
    sim.start()
    clk.run(sim, 1)
    sim.motor_error("X")
    st = sim.status()
    assert st["state"] == "Motor Error" and st["motors"]["X"] == "Error"
    assert st["homed"] == {"X": False, "Y": True, "Z": True}
    assert sim.messages[-1] == "Closed-Loop Motor Error Detected"
    sim.reset_motor("X")
    assert sim.messages[-1] == "Closed-Loop Motor Errors Cleared"
    homed(rig)


def test_homing_fails_on_a_missing_y2_sensor(rig):
    sim, clk = rig
    sim.switch_faults.add("Y2")
    sim.home_all()
    clk.run(sim, 1)
    assert "Failed to detect Y2 home switch" in sim.messages
    assert sim.homed == [True, False, True]


def test_overrides_clamp_to_10_200(rig):
    sim, _ = rig
    sim.set_override(feed=500, spindle=1)
    assert (sim.feed_ovr, sim.spindle_ovr) == (200, 10)


def test_spindle_speed_tops_out_at_24000(rig):
    sim, clk = homed(rig)
    sim.mdi("M3 S30000")
    clk.run(sim, 0.1)
    assert sim.status()["spindle"]["rpm"] == 24000.0


def test_tool_change_modes(rig):
    sim, clk = homed(rig)
    sim.load("T2 M6\nG0 X5\n")
    sim.start()
    assert clk.run(sim, 1)["mpos"][0] == 5.0  # disabled: M6 ignored
    sim.cfg.tool_change_mode = "manual"
    sim.start()
    clk.run(sim, 1)
    assert sim.error_log[-1] == "Error line 1: Machine not ready"  # no tool setter
    sim.cfg.tool_setter = True
    sim.start()
    st = clk.run(sim, 0.2)
    assert st["state"] == "Paused" and st["tool"] == 2


def test_work_offsets_g54_to_g59_3_and_g92(rig):
    sim, clk = homed(rig)
    sim.mdi("G0 X100 Y50")
    clk.run(sim, 2)
    sim.set_work_zero("54")
    assert sim.status()["wpos"][:2] == [0.0, 0.0]
    sim.mdi("G59.3")
    clk.run(sim, 0.1)
    assert sim.status()["wcs"] == "G59.3" and sim.status()["wpos"][0] == 100.0
    sim.mdi("G92 X0")
    clk.run(sim, 0.1)
    assert sim.status()["wpos"][0] == 0.0


def test_inch_programs(rig):
    sim, clk = homed(rig)
    sim.load("G20 G90\nG0 X2 Y1\n")
    sim.start()
    assert clk.run(sim, 3)["mpos"][:2] == [50.8, 25.4]


def test_frames_convert_between_rtsx_and_otter():
    assert R.to_otter((0.0, 0.0, 0.0)) == (-1245.0, -838.0, 0.0)
    assert R.from_otter(R.to_otter((12.5, 400.0, -30.0))) == (12.5, 400.0, -30.0)
    assert R.to_otter((1245.0, 838.0, -163.0)) == (0.0, 0.0, -163.0)


def test_transport_speaks_its_json_lines(rig):
    sim, clk = rig
    sim.write(b'{"cmd":"hello"}\n{"cmd":"home"}\n')
    clk.run(sim, 1)
    sim.write(b'{"cmd":"status"}\nnot json\n')
    events = []
    for _ in range(50):
        ln = sim.readline()
        if ln:
            events.append(json.loads(ln))
    kinds = [e["event"] for e in events]
    assert kinds[0] == "hello" and events[0]["protocol"] == "rtsx-sim/1"
    st = next(e for e in events if e["event"] == "status")
    assert all(st["homed"].values())
    assert "bad_command" in kinds
    sim.pulse_reset()
    assert not any(sim.homed)


def test_real_clock_run_goes_idle():
    sim = R.RtsxSim(R.config_from_preset(PRESET, home_s=0.01))
    sim.home_all()
    time.sleep(0.1)
    sim.load("G0 X5\n")
    assert sim.start()
    sim.wait_until_idle(5)
    assert sim.status()["mpos"][0] == 5.0


# ---------------------------------------------------------------- RTS-CE: grblHAL on the same board
def test_rtsce_alternative_runs_on_the_grblhal_simulator():
    alt = SIM["options"]["rts-ce"]["controller"]
    cfg = F.config_for("grblhal", planner_blocks=alt["planner_blocks"], rx_bytes=alt["rx_buffer"],
                       travel=(1245.0, 838.0, 163.0))
    sim = F.FirmwareSim(cfg)
    out = b"".join(sim.readline() for _ in range(5)).decode()
    assert "GrblHAL" in out
    sim.write(b"?")
    st = b"".join(sim.readline() for _ in range(5)).decode()
    assert "<Alarm" in st  # homing required at power-up, as grblHAL reports it
