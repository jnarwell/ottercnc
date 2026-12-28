"""The Nomad 3 preset (studioapi/library/nomad-3.json): it loads, its `sim` block follows
docs/machines/PROCESS.md, every number carries a source, the simulator builds it, and the controller
it describes (Carbide's Grbl 1.1 board, as data for controllers/firmsim.py) behaves as described:
homing required at power-up, 14 planner blocks and a 128-byte RX buffer reported, Carbide Motion's
rates and accelerations as owners read them. Sources: docs/machines/nomad-3/SOURCES.md."""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path

import pytest

from controllers.firmsim import FirmwareSim, config_for
from controllers.planner import AxisLimits
from learn import profile as P
from studioapi import profiles as PR

ID = "nomad-3"
TOOLS = Path(__file__).resolve().parent
PRESET = json.loads((TOOLS / "studioapi" / "library" / f"{ID}.json").read_text())
SIM = PRESET["sim"]
MD = (TOOLS.parent / "docs" / "machines" / ID / "SOURCES.md").read_text()
IN = 25.4


def test_preset_loads_and_validates():
    prof = P.validate_profile(copy.deepcopy(PRESET["profile"]))
    assert prof["id"] == ID and prof["kind"] == "router"


def test_short_name_and_tile_text():
    row = next(x for x in PR.library(None) if x["key"] == ID)
    assert row["short"] == "Nomad 3" and row["sub"] == "Carbide 3D" and len(row["sub"]) <= 18
    # one size and a built-in spindle: setup asks only about the add-ons it ships with (Jamie, 2026-12-27)
    assert [a["key"] for a in PRESET["configure"]["axes"]] == ["size", "addons"]
    assert len(PRESET["configure"]["axes"][0]["options"]) == 1


def test_travel_is_the_published_cutting_area():
    p = PRESET["profile"]["params"]
    assert [p[f"travel_{a}_mm"]["value"] for a in "xyz"] == pytest.approx([8 * IN, 8 * IN, 3 * IN])
    for a in "xyz":
        assert "shop.carbide3d.com/products/nomad-3" in p[f"travel_{a}_mm"]["source"]


def test_sim_block_shape():
    assert SIM["version"] == 1 and SIM["model3d"] == ID
    assert (TOOLS / "twin" / "js" / "models" / f"{ID}.js").is_file()
    assert SIM["tool_changer"] is None and SIM["rotary"] is None
    assert SIM["bed"]["kind"] == "mdf" and SIM["bed"]["size_mm"] == pytest.approx([8 * IN, 8 * IN])
    assert "top_z_mm" not in SIM["bed"]   # not published: the simulator's default, said in sim.assumptions
    assert SIM["missing"] and SIM["assumptions"]


def test_lead_screws_with_anti_backlash_nuts_not_ball_screws():
    """Shop page: 'New anti-backlash nuts on every axis'; 883 Pro page: 'leadscrews with anti-backlash nuts'."""
    dr = SIM["drive"]
    assert (dr["X"], dr["Y"], dr["Z"]) == ("lead_screw",) * 3
    assert dr["nut"] == "anti_backlash" and dr["motors"] == "stepper_open"
    assert dr["lead_mm"] == 8 and "drive.lead_mm" in SIM["assumptions"]


def test_spindle_is_the_130_w_9000_to_24000_rpm_one():
    sp = SIM["spindle"]
    assert sp["kind"] == "spindle" and sp["rpm"] == [9000, 24000] and sp["power_w"] == 130 and sp["dial"] is None
    p = PRESET["profile"]["params"]
    assert p["spindle_max_rpm"]["value"] == 24000 and p["spindle_power_w"]["value"] == 130
    s = SIM["controller"]["settings"]
    assert (s["$30"], s["$31"]) == (24000, 9000)


def test_controller_settings_match_the_profile():
    s, p = SIM["controller"]["settings"], PRESET["profile"]["params"]
    for i, ax in enumerate("xyz"):
        assert s[f"${100 + i}"] == p[f"steps_per_mm_{ax}"]["value"]
        assert s[f"${110 + i}"] == p[f"max_rate_{ax}_mm_min"]["value"]
        assert s[f"${120 + i}"] == p[f"accel_{ax}_mm_s2"]["value"]
    # Carbide Motion's soft travel is larger than the cutting area: travel from the params
    assert SIM["controller"]["travel_from_params"] is True
    assert s["$130"] > p["travel_x_mm"]["value"] and s["$132"] > p["travel_z_mm"]["value"]


def test_every_forum_topic_cited_is_in_sources_md():
    for topic in set(re.findall(r"topic (\d+)", json.dumps(PRESET))):
        assert re.search(rf"community\.carbide3d\.com/t/[^/\s]+/{topic}\b", MD), topic


def test_no_en_or_em_dashes():
    text = json.dumps(PRESET, ensure_ascii=False) + MD + (TOOLS / "twin" / "js" / "models" / f"{ID}.js").read_text()
    assert "\u2013" not in text and "\u2014" not in text


def test_the_simulator_builds_it_on_the_grbl_path():
    from simmachine.build import bench_for
    b = bench_for(ID)
    assert b.machine.id == ID and b.machine.family == "grbl11"
    assert [round(a.travel_mm, 1) for a in b.params.axes] == [203.2, 203.2, 76.2]
    assert b.layout["bed_z"] == pytest.approx(-66.2)   # 10 mm above the bottom of Z, as the 3D model draws it


# ---------------------------------------------------------------- the dialect, run in firmsim
def sim_config():
    c, s = SIM["controller"], SIM["controller"]["settings"]
    prof = PRESET["profile"]["params"]
    axes = tuple(AxisLimits(s[f"${100 + i}"], s[f"${110 + i}"], s[f"${120 + i}"]) for i in range(3))
    travel = tuple(prof[f"travel_{a}_mm"]["value"] for a in "xyz")
    return config_for(c["family"], axes=axes, travel=travel, rx_bytes=c["rx_buffer"],
                      planner_blocks=c["planner_blocks_reported"], homing_enabled=bool(s["$22"]))


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def lines(sim):
    out = []
    while (b := sim.readline()):
        out.append(b.decode().strip())
    return out


@pytest.fixture
def fw():
    clk = Clock()
    return FirmwareSim(sim_config(), clock=clk), clk


def test_boots_as_grbl_11_in_alarm_until_homed(fw):
    sim, clk = fw
    assert lines(sim)[0].startswith("Grbl 1.1")
    sim.write(b"?")
    assert lines(sim)[0].startswith("<Alarm")
    sim.write(b"$H\n")
    clk.t += 1.0
    assert "ok" in lines(sim)
    sim.write(b"?")
    assert lines(sim)[0].startswith("<Idle|MPos:")


def test_info_reports_the_carbide_buffer_sizes(fw):
    sim, _ = fw
    lines(sim)
    sim.write(b"$I\n")
    opt = next(x for x in lines(sim) if x.startswith("[OPT:"))
    assert opt.endswith(",14,128]"), opt


def test_a_full_feed_x_move_takes_the_configured_rate_and_acceleration(fw):
    sim, clk = fw
    lines(sim)
    sim.write(b"$H\n")
    clk.t += 1.0
    lines(sim)
    sim.write(b"G1X-150F3800\n")
    lines(sim)
    t, st = 0.0, ""
    while t < 30:
        clk.t += 0.01
        t += 0.01
        sim.write(b"?")
        st = lines(sim)[-1]
        if st.startswith("<Idle"):
            break
    v = 3800 / 60
    expect = (150 - 3.0) / v + v / 270   # homing leaves X at -3 ($27 pull-off); accelerate, cruise, decelerate
    assert abs(t - expect) < 0.1, (t, expect)
    assert "MPos:-150.000" in st
