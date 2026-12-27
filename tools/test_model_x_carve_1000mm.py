"""The original (belt) X-Carve preset (studioapi/library/x-carve-1000mm.json): it loads, its sizes are
Inventables' published work areas, its sim block is complete and sourced, its short names cannot be
taken for the X-Carve Pro's, and its controller (Inventables' Grbl 1.1g on the X-Controller,
controllers/sim_grbl_xcarve.py) behaves as that firmware source says. The 3D model's own test is
twin/test/x_carve_1000mm.test.mjs."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from controllers.sim_grbl_xcarve import BAUD, PARKING, SETTINGS, XCarveSim
from learn import profile as P
from studioapi import configure as CF
from studioapi import profiles as PR

HERE = Path(__file__).parent
PRESET = HERE / "studioapi" / "library" / "x-carve-1000mm.json"
PRO = HERE / "studioapi" / "library" / "x-carve-pro-4x4.json"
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


def booted(c: Clock, homing: bool = True) -> XCarveSim:
    s = XCarveSim(clock=c, settings={22: 1} if homing else None)
    drain(s)
    return s


def homed(c: Clock) -> XCarveSim:
    s = booted(c)
    s.write(b"$H\n")
    c.t += 1.0
    drain(s)
    return s


def status(s) -> str:
    s.write(b"?")
    return drain(s)[-1]


def mpos(line: str) -> list[float]:
    return [float(v) for v in line.split("MPos:")[1].split("|")[0].rstrip(">").split(",")]


# ---------------------------------------------------------------- the preset
def test_preset_profile_is_valid_and_is_the_1000mm_machine(preset):
    pr = P.validate_profile(preset["profile"])
    assert pr["id"] == "x-carve-1000mm" and pr["kind"] == "router"
    p = pr["params"]
    assert [p[f"travel_{a}_mm"]["value"] for a in "xyz"] == [750.0, 750.0, 65.0]
    assert [p[f"steps_per_mm_{a}"]["value"] for a in "xy"] == [40.0, 40.0]
    assert p["steps_per_mm_z"]["value"] == pytest.approx(400 / 2.117, abs=1e-4)
    assert [p[f"max_rate_{a}_mm_min"]["value"] for a in "xyz"] == [8000.0, 8000.0, 500.0]
    assert [p[f"accel_{a}_mm_s2"]["value"] for a in "xyz"] == [500.0, 500.0, 50.0]
    for k in ("travel_x_mm", "steps_per_mm_z", "accel_z_mm_s2"):
        assert p[k]["confidence"] == "estimated" and "inventables" in p[k]["source"].lower()


def test_sizes_are_inventables_published_work_areas(preset):
    size = next(a for a in preset["configure"]["axes"] if a["key"] == "size")
    got = {o["value"]: o for o in size["options"]}
    assert set(got) == {"500mm", "750mm", "1000mm"}
    for rails, area in (("500mm", 250.0), ("750mm", 500.0), ("1000mm", 750.0)):
        o = got[rails]
        assert o["footprint_mm"] == [area, area]
        assert o["params"]["travel_z_mm"]["value"] == 65.0
        assert f"X-axis: {area:.0f}mm" in o["params"]["travel_x_mm"]["source"]
    for ch in ({"size": "500mm", "spindle": "dw611"}, {"size": "750mm", "spindle": "makita"}):
        r = CF.resolve(preset, ch)
        P.validate_profile(r["file"]["profile"])


def test_short_names_are_unique_and_not_the_pros():
    pro = json.loads(PRO.read_text())
    pro_names = {o["short"] for a in pro["configure"]["axes"] if a["key"] == "size" for o in a["options"]}
    mine = json.loads(PRESET.read_text())
    names = [o["short"] for a in mine["configure"]["axes"] if a["key"] == "size" for o in a["options"]]
    assert names == ["X-Carve 500", "X-Carve 750", "X-Carve 1000"]
    assert not any("Pro" in n for n in names) and not set(names) & pro_names
    assert PR.SHORT_NAMES["x-carve-1000mm"][0] == "X-Carve 1000"
    assert len(mine["configure"]["sub"]) <= 18
    ids = [o["id"] for a in mine["configure"]["axes"] if a["key"] == "size" for o in a["options"]]
    assert all(i.startswith("x-carve-") and "pro" not in i for i in ids)


def test_sim_block_is_complete_and_every_number_has_a_source(preset):
    sim = preset["sim"]
    assert sim["version"] == 1 and sim["model3d"] == "x-carve-1000mm"
    d = sim["drive"]
    assert d["X"] == d["Y"] == "belt" and d["Z"] == "lead_screw" and d["motors"] == "stepper_open"
    assert d["rev_mm"] == {"X": 40.0, "Y": 40.0, "Z": 2.117} and d["notes"] and d["sources"]  # one key: build.py reads lead_mm or rev_mm, not both
    c = sim["controller"]
    assert c["family"] == "grbl11" and c["sim_class"] == "controllers.sim_grbl_xcarve.XCarveSim"
    assert c["rx_buffer"] == 128 and c["planner_blocks"] == 15 and c["baud"] == BAUD == 115200 and c["source"]
    assert sim["spindle"]["kind"] == "router" and sim["spindle"]["rpm"] == [16000, 27000]
    assert sim["tool_changer"] is None and sim["rotary"] is None
    for name, e in sim["errors"].items():
        assert e["source"] and e["kind"] in KINDS and e["unit"], name
        assert isinstance(e["value"], (int, float)), name
    assert sim["missing"] and "$22" in sim["assumptions"]


def test_preset_settings_and_the_sim_agree(preset):
    data = {int(k[1:]): v for k, v in preset["sim"]["controller"]["settings"].items()}
    assert set(data) == set(SETTINGS)
    for k, v in SETTINGS.items():
        if k == 22:  # the one assumption: Easel turns homing on when the switch kit is fitted
            assert v == 0 and data[k] == 1
            continue
        assert data[k] == pytest.approx(v, abs=1e-4), f"${k}"
    park = preset["sim"]["controller"]["safety_door"]["parking"]
    assert park["target_mpos_mm"] == PARKING["target_mm"] and park["spindle_restart_delay_s"] == PARKING["spindle_delay_s"]


def test_no_long_hex_strings_for_the_release_scanner():
    import re
    text = PRESET.read_text()
    assert not re.search(r"[0-9a-f]{20,}", text)


# ---------------------------------------------------------------- the dialect
def test_banner_build_info_and_settings_dump():
    s = XCarveSim(clock=Clock())
    assert drain(s)[0] == "Grbl 1.1g ['$' for help]"
    s.write(b"$I\n")
    assert drain(s) == ["[VER:1.1g.20170629-Inventables:]", "[OPT:VMP+,15,128]", "ok"]
    s.write(b"$$\n")
    out = drain(s)
    assert "$100=40.000" in out and "$102=188.947" in out and "$30=12000" in out and "$22=0" in out
    assert "$130=740.000" in out and "$131=790.000" in out and "$132=100.000" in out
    assert not any(x.startswith("$40=") for x in out)
    assert out.index("$32=0") + 1 == out.index("$100=40.000")


def test_no_echo_setting_40():
    s = booted(Clock(), homing=False)  # with homing on, HOMING_INIT_LOCK boots in Alarm
    s.write(b"$40=1\n")
    assert drain(s) == ["error:3"]
    s.write(b"G0 X-1\n")
    assert drain(s) == ["ok"]


def test_homing_is_off_in_the_firmware_defaults():
    s = booted(Clock(), homing=False)
    s.write(b"$H\n")
    assert drain(s) == ["error:5"]


def test_homing_lands_front_left_at_minus_travel_plus_pulloff():
    s = homed(Clock())
    assert mpos(status(s)) == pytest.approx([-739.0, -789.0, -1.0], abs=0.03)


def test_status_mask_10_keeps_the_whole_value():
    c = Clock()
    s = homed(c)
    assert "|Bf:" not in status(s)
    s.write(b"$10=255\n")
    assert drain(s) == ["ok"]
    assert s.settings[10] == 255  # stock 1.1g settings.c, unlike the XCP build's & 3
    assert "|Bf:15,128" in status(s)


def test_planner_holds_fifteen_blocks():
    s = homed(Clock())
    for i in range(1, 21):
        s.write(f"G53 G1 X-{700 - i} F600\n".encode())
    assert drain(s).count("ok") == 15


def test_safety_door_parks_z_and_resumes_after_a_one_second_spindle_delay():
    c = Clock()
    s = homed(c)
    s.write(b"M3 S12000\nG53 G1 Z-60 F500\n")
    c.t += 10
    drain(s)
    s.write(b"G53 G1 X-600 F3000\n")
    c.t += 1.0
    s.write(b"\x84")
    c.t += 0.5
    line = status(s)
    assert line.startswith("<Door:2")
    stop_x = mpos(line)[0]
    c.t += 3.2 + 6.1  # 5 mm pull-out at 100 mm/min, then 50 mm at 500 mm/min
    line = status(s)
    assert line.startswith("<Door:0") and mpos(line)[2] == pytest.approx(-5.0)
    assert mpos(line)[0] == pytest.approx(stop_x, abs=0.05)
    s.write(b"~")
    c.t += 6.0 + 1.0 + 3.0 + 0.3  # down to the pull-out point, 1 s spindle delay, slow 5 mm plunge
    line = status(s)
    assert line.startswith("<Run") or line.startswith("<Idle"), line
    c.t += 30
    assert mpos(status(s)) == pytest.approx([-600.0, -789.0, -60.0], abs=0.05)


def test_serial_feed_hold_is_still_a_plain_hold():
    c = Clock()
    s = homed(c)
    s.write(b"G53 G1 X-600 F3000\n")
    c.t += 1
    s.write(b"!")
    c.t += 1
    line = status(s)
    assert line.startswith("<Hold:0") and mpos(line)[2] == pytest.approx(-1.0)


# ---------------------------------------------------------------- through the core simulator
def test_bench_runs_the_x_controller_build():
    from simmachine import build
    from simmachine.firmmech import MechFirmware
    b = build.bench_for("x-carve-1000mm")
    t = b.grbl
    try:
        assert isinstance(t, XCarveSim) and isinstance(t, MechFirmware)
        assert b.controller_how == "controllers/sim_grbl_xcarve.py", b.controller_how
    finally:
        t.close()


def test_a_smaller_size_runs_with_its_own_travel():
    from simmachine import build
    b = build.bench_for("x-carve-500mm")
    t = b.grbl
    try:
        assert tuple(t.cfg.travel[:2]) == (250.0, 250.0)
    finally:
        t.close()


# ---------------------------------------------------------------- the 3D model (node)
@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_3d_model_contract_node():
    r = subprocess.run(["node", "--test", "twin/test/x_carve_1000mm.test.mjs"], cwd=HERE,
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]
