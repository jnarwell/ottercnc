"""The X-Carve Pro 4x4 preset (studioapi/library/x-carve-pro-4x4.json): it loads, its sim block is
complete and sourced, and its controller dialect (Grbl 1.1h-XCPd, controllers/sim_grbl_xcp.py)
behaves as the firmware source says. The 3D model's own test is twin/test/x_carve_pro_4x4.test.mjs."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from controllers.sim_grbl_xcp import PARKING, SETTINGS, VERSION, XcpSim
from learn import profile as P

HERE = Path(__file__).parent
PRESET = HERE / "studioapi" / "library" / "x-carve-pro-4x4.json"
DRIVES = {"belt", "lead_screw", "ball_screw", "rack_pinion"}
MOTORS = {"stepper_open", "stepper_closed", "servo"}
KINDS = {"vendor", "paper", "measured_public", "typical"}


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


@pytest.fixture()
def preset() -> dict:
    return json.loads(PRESET.read_text())


def homed(c: Clock) -> XcpSim:
    s = XcpSim(clock=c)
    drain(s)
    s.write(b"$H\n")
    c.t += 1.0
    drain(s)
    return s


def status(s: XcpSim) -> str:
    s.write(b"?")
    return drain(s)[-1]


def mpos(line: str) -> list[float]:
    return [float(v) for v in line.split("MPos:")[1].split("|")[0].rstrip(">").split(",")]


# ---------------------------------------------------------------- the preset
def test_preset_profile_is_valid_and_keeps_the_spec_sheet_values(preset):
    pr = P.validate_profile(preset["profile"])
    assert pr["id"] == "x-carve-pro-4x4" and pr["kind"] == "router"
    p = pr["params"]
    assert p["travel_x_mm"]["value"] == 1219.2 and p["travel_y_mm"]["value"] == 1219.2
    assert p["travel_z_mm"]["value"] == 165.1  # the spec sheet's 6.5 in, kept
    assert p["spindle_max_rpm"]["value"] == 24000.0 and p["spindle_power_w"]["value"] == 1500.0


def test_firmware_defaults_replace_the_template_values(preset):
    p = preset["profile"]["params"]
    assert p["steps_per_mm_x"]["value"] == pytest.approx(800 / (10 * 34 / 18), abs=1e-4)
    assert p["steps_per_mm_z"]["value"] == 160.0
    assert [p[f"max_rate_{a}_mm_min"]["value"] for a in "xyz"] == [7620.0, 7620.0, 2540.0]
    assert [p[f"accel_{a}_mm_s2"]["value"] for a in "xyz"] == [250.0, 350.0, 500.0]
    for k in ("steps_per_mm_x", "max_rate_z_mm_min", "accel_y_mm_s2"):
        assert p[k]["confidence"] == "estimated" and "grbl-xcp" in p[k]["source"]


def test_sim_block_is_complete_and_every_number_has_a_source(preset):
    sim = preset["sim"]
    assert sim["version"] == 1 and sim["model3d"] == "x-carve-pro-4x4"
    d = sim["drive"]
    assert d["X"] == d["Y"] == d["Z"] == "ball_screw" and d["motors"] == "stepper_open"
    assert {"X", "Y", "Z", "motors"} <= set(d) and d["notes"] and d["sources"]
    assert {d[a] for a in "XYZ"} <= DRIVES and d["motors"] in MOTORS
    c = sim["controller"]
    assert c["family"] == "grbl11" and c["rx_buffer"] == 128 and c["planner_blocks"] == 15 and c["source"]
    assert sim["spindle"]["kind"] == "spindle" and sim["spindle"]["rpm"] == [8000, 24000]
    assert sim["tool_changer"] is None and sim["rotary"] is None
    assert sim["bed"]["kind"] == "t_slot_table"
    for name, e in sim["errors"].items():
        assert e["source"] and e["kind"] in KINDS and e["unit"], name
        assert isinstance(e["value"], (int, float)), name


def test_preset_settings_and_the_sim_agree(preset):
    data = {int(k[1:]): v for k, v in preset["sim"]["controller"]["settings"].items()}
    assert set(data) == set(SETTINGS)
    for k, v in SETTINGS.items():
        assert data[k] == pytest.approx(v, abs=1e-4), f"${k}"
    assert preset["sim"]["controller"]["version"] == VERSION
    park = preset["sim"]["controller"]["safety_door"]["parking"]
    assert park["target_mpos_mm"] == PARKING["target_mm"] and park["rate_mm_min"] == PARKING["rate_mm_min"]


def test_4x2_option_still_configures(preset):
    sizes = {o["value"]: o for o in preset["configure"]["axes"][0]["options"]}
    assert sizes["4x2"]["params"]["travel_y_mm"]["value"] == 609.6


# ---------------------------------------------------------------- the dialect
def test_banner_build_info_and_settings_dump():
    s = XcpSim(clock=Clock())
    assert drain(s)[0] == "Grbl 1.1h-XCPd.20230214a ['$' for help]"
    s.write(b"$I\n")
    assert drain(s) == ["[VER:1.1h-XCPd.20230214a:]", "[OPT:VMP2,15,128]", "ok"]
    s.write(b"$$\n")
    out = drain(s)
    assert "$40=0" in out and "$100=42.353" in out and "$23=3" in out and "$132=130.000" in out
    assert out.index("$32=0") + 1 == out.index("$40=0") and out.index("$40=0") + 1 == out.index("$100=42.353")


def test_homing_lands_front_left_at_minus_travel_plus_pulloff():
    s = homed(Clock())
    assert mpos(status(s)) == pytest.approx([-1217.2, -1217.2, -2.0], abs=0.03)


def test_default_status_has_no_buffer_field_until_10_is_3():
    c = Clock()
    s = homed(c)
    assert "|Bf:" not in status(s)
    s.write(b"$10=3\n")
    assert drain(s) == ["ok"]
    assert "|Bf:15,128" in status(s)
    s.write(b"$10=255\n")  # settings.c keeps only the two report bits
    drain(s)
    assert s.settings[10] == 3


def test_echo_setting_40():
    s = homed(Clock())
    s.write(b"$40=1\n")
    drain(s)
    s.write(b"g0 x-1 (comment)\n")
    out = drain(s)
    assert out[0].startswith("[echo:G0X-1") and out[-1] == "ok"


def test_planner_holds_fifteen_blocks():
    s = homed(Clock())
    for i in range(1, 21):
        s.write(f"G53 G1 X-{1000 - i} F600\n".encode())
    assert drain(s).count("ok") == 15


def test_soft_limits_are_off_by_default():
    s = homed(Clock())
    s.write(b"G53 G0 X5\n")  # beyond 0: Grbl with $20=0 takes it
    assert drain(s) == ["ok"]


def test_pause_button_is_a_safety_door_that_parks_z_and_resumes():
    c = Clock()
    s = homed(c)
    s.write(b"M3 S12000\nG53 G0 Z-100\n")
    c.t += 5
    drain(s)
    s.write(b"G53 G1 X-600 F3000\n")
    c.t += 1.0
    s.press_pause()
    assert status(s).startswith("<Door:2")  # decelerating, then retracting
    stop_x = None
    c.t += 0.5
    line = status(s)
    assert line.startswith("<Door:2")
    stop_x = mpos(line)[0]
    c.t += 3.2  # 5 mm pull-out at 100 mm/min takes 3 s
    assert mpos(status(s))[2] > -95.1
    c.t += 15  # then 90 mm at 500 mm/min
    line = status(s)
    assert line.startswith("<Door:0") and mpos(line)[2] == pytest.approx(-5.0)
    assert mpos(line)[0] == pytest.approx(stop_x, abs=0.05)
    s.write(b"~")
    c.t += 1
    assert status(s).startswith("<Door:3")
    c.t += 10.8 + 4 + 3.0 + 0.5  # down to the pull-out point, spindle delay, slow 5 mm plunge
    line = status(s)
    assert line.startswith("<Run") or line.startswith("<Idle")
    c.t += 30
    assert mpos(status(s)) == pytest.approx([-600.0, -1217.2, -100.0], abs=0.05)


def test_held_pause_reads_door_1_and_blocks_resume():
    c = Clock()
    s = homed(c)
    s.write(b"G53 G0 Z-50\n")
    c.t += 5
    drain(s)
    s.press_pause(held=True)
    c.t += 30
    assert status(s).startswith("<Door:1")
    s.write(b"~")
    assert status(s).startswith("<Door:1")
    s.release_pause()
    assert status(s).startswith("<Door:0")
    s.write(b"~")
    c.t += 60
    line = status(s)
    assert line.startswith("<Idle") and mpos(line)[2] == pytest.approx(-50.0)


def test_serial_feed_hold_is_still_a_plain_hold():
    c = Clock()
    s = homed(c)
    s.write(b"G53 G1 X-600 F3000\n")
    c.t += 1
    s.write(b"!")
    c.t += 1
    line = status(s)
    assert line.startswith("<Hold:0") and mpos(line)[2] == pytest.approx(-2.0)


def test_door_above_the_parking_target_does_not_move_z():
    c = Clock()
    s = homed(c)  # Z at -2, already above -5
    s.write(b"\x84")
    c.t += 1
    line = status(s)
    assert line.startswith("<Door:0") and mpos(line)[2] == pytest.approx(-2.0)


# ---------------------------------------------------------------- the 3D model (node)
@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_3d_model_contract_node():
    r = subprocess.run(["node", "--test", "twin/test/x_carve_pro_4x4.test.mjs"], cwd=HERE,
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]
