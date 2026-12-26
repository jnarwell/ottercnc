"""The Shapeoko 5 Pro 4x4 preset (studioapi/library/shapeoko-5-pro-4x4.json): it loads, its `sim` block
follows docs/machines/PROCESS.md, every number in it carries a source, and the controller it describes
(Carbide's Grbl 1.1h build, as data for controllers/firmsim.py) behaves as that build does: 128-byte
RX buffer, 14 planner blocks reported, homing required at power-up, Carbide Motion's rates and
accelerations. Sources: docs/machines/shapeoko-5-pro-4x4/SOURCES.md."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from controllers.firmsim import FirmwareSim, config_for
from controllers.planner import AxisLimits
from learn import profile as P

ID = "shapeoko-5-pro-4x4"
TOOLS = Path(__file__).resolve().parent
PRESET = json.loads((TOOLS / "studioapi" / "library" / f"{ID}.json").read_text())
SIM = PRESET["sim"]
DRIVES = {"belt", "lead_screw", "ball_screw", "rack_pinion"}
MOTORS = {"stepper_open", "stepper_closed", "servo"}
KINDS = {"vendor", "paper", "measured_public", "typical"}


def test_preset_loads_and_validates():
    prof = P.validate_profile(copy.deepcopy(PRESET["profile"]))
    assert prof["id"] == ID and prof["kind"] == "router"


def test_sim_block_shape():
    assert SIM["version"] == 1 and SIM["model3d"] == ID
    assert (TOOLS / "twin" / "js" / "models" / f"{ID}.js").is_file()
    dr = SIM["drive"]
    assert {dr["X"], dr["Y"], dr["Z"]} <= DRIVES and dr["motors"] in MOTORS
    assert SIM["controller"]["family"] in {"grbl11", "grblhal", "fluidnc"}   # dialects firmsim knows
    assert SIM["tool_changer"] is None and SIM["rotary"] is None
    assert SIM["bed"]["kind"] in {"slats", "t_slot_table", "mdf"} and len(SIM["bed"]["size_mm"]) == 2
    assert SIM["spindle"]["kind"] in {"router", "spindle"} and SIM["spindle"]["rpm"][0] < SIM["spindle"]["rpm"][1]


def test_ball_screws_on_every_axis_not_belts():
    """Carbide: 'Shapeoko 5 Pro uses ballscrews on every axis' (blog, 2022-10-31)."""
    assert (SIM["drive"]["X"], SIM["drive"]["Y"], SIM["drive"]["Z"]) == ("ball_screw",) * 3
    assert SIM["drive"]["lead_mm"] == {"X": 20, "Y": 20, "Z": 10}


def test_every_error_term_has_a_value_unit_source_and_kind():
    for name, e in SIM["errors"].items():
        assert e["value"] is not None and e["unit"] and cited(e["source"]), name
        assert e["kind"] in KINDS, name


def cited(s: str) -> bool:
    """A URL, or a Carbide 3D forum topic by number (library files carry no forum URLs: the library's
    naming test forbids the word in them; the URLs are in SOURCES.md)."""
    return "https://" in s or "forum topic " in s


def test_every_quirk_and_the_controller_cite_a_source():
    c = SIM["controller"]
    assert "https://" in c["source"] and cited(c["settings_source"])
    for q in c["quirks"]:
        assert q["what"] and cited(q["source"])


def test_forum_topics_cited_in_the_preset_are_listed_in_sources_md():
    import re
    md = (TOOLS.parent / "docs" / "machines" / ID / "SOURCES.md").read_text()
    for topic in set(re.findall(r"forum topic (\d+)", json.dumps(PRESET))):
        assert f"community.carbide3d.com/t/{topic}" in md, topic


def test_controller_settings_match_the_profile():
    s, p = SIM["controller"]["settings"], PRESET["profile"]["params"]
    for i, ax in enumerate("xyz"):
        assert s[f"${100 + i}"] == p[f"steps_per_mm_{ax}"]["value"]
        assert s[f"${110 + i}"] == p[f"max_rate_{ax}_mm_min"]["value"]
        assert s[f"${120 + i}"] == p[f"accel_{ax}_mm_s2"]["value"]
    # steps/mm agree with the spec page's step length (.012 mm X/Y, .006 mm Z, rounded down)
    assert round(1 / s["$100"], 3) in (0.012, 0.013) and round(1 / s["$102"], 4) in (0.0062, 0.0063)


# ---------------------------------------------------------------- the dialect, run in firmsim
def sim_config():
    """The sim block's controller as a firmsim configuration (what the core simulator builds)."""
    c, s = SIM["controller"], SIM["controller"]["settings"]
    prof = PRESET["profile"]["params"]
    axes = tuple(AxisLimits(s[f"${100 + i}"], s[f"${110 + i}"], s[f"${120 + i}"]) for i in range(3))
    travel = tuple(prof[f"travel_{a}_mm"]["value"] for a in "xyz")
    return config_for(c["family"], axes=axes, travel=travel, rx_bytes=c["rx_buffer"],
                      planner_blocks=c["planner_blocks_reported"], line_chars=c["line_chars"],
                      homing_enabled=bool(s["$22"]), soft_limits=bool(s["$20"]),
                      junction_deviation_mm=s["$11"], report_wpos=not (s["$10"] & 1))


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
    out = lines(sim)
    assert out[0].startswith("Grbl 1.1")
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
    assert opt.endswith(",14,128]"), opt   # a real 5 Pro: [OPT:VN2,14,128]


def test_rx_buffer_is_128_bytes(fw):
    sim, _ = fw
    lines(sim)
    sim.write(b"$X\n")
    lines(sim)
    sim.write(b"G4P5\n")   # a dwell holds the parser, so later lines wait in the RX buffer
    sim.write(b"G1X-1F100\n" * 20)   # 200 bytes behind it
    assert sim.rx_lost > 0 and len(sim.rx) <= 128


def _time_x_move(fw, line: bytes) -> tuple[float, str]:
    sim, clk = fw
    lines(sim)
    sim.write(b"$H\n")
    clk.t += 1.0
    lines(sim)
    sim.write(line)
    lines(sim)
    t, step, st = 0.0, 0.01, ""
    while t < 30:
        clk.t += step
        t += step
        sim.write(b"?")
        st = lines(sim)[-1]
        if st.startswith("<Idle"):
            break
    return t, st


def _trapezoid(d: float, rate_mm_min: float, accel: float) -> float:
    v = rate_mm_min / 60
    return d / v + v / accel   # accelerate, cruise, decelerate (long move: reaches v)


def test_a_full_feed_x_move_takes_carbide_motions_rate_and_acceleration(fw):
    t, st = _time_x_move(fw, b"G1X-600F5000\n")
    assert abs(t - _trapezoid(600 - 3.0, 5000, 500)) < 0.1, t   # homing leaves X at -3 (pull-off)
    assert "MPos:-600.000" in st


def test_an_x_only_rapid_runs_at_the_x_max_rate(fw):
    """Grbl limits a rapid per moving axis (firmsim.rapid_rate), so an X-only G0 runs at $110=5000,
    not $112=3000 (was an expected failure before the core's rapid fix)."""
    t, _ = _time_x_move(fw, b"G0X-600\n")
    assert abs(t - _trapezoid(600 - 3.0, 5000, 500)) < 0.1, t
