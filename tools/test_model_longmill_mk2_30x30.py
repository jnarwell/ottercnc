"""The Sienci LongMill MK2 30x30 preset as a simulator input (docs/machines/PROCESS.md): the preset loads,
its sim block is complete and sourced, its controller settings agree with the profile, and the controller
it names (Grbl 1.1 on the LongBoard; grblHAL on the SuperLongBoard as the alternate) behaves as those
settings say when the existing dialect simulator (controllers/firmsim.py) runs them. The 3D model's own
test is twin/test/longmill_mk2_30x30.test.mjs; it runs here too when node is installed."""
import copy
import json
import math
import shutil
import subprocess
from pathlib import Path

import pytest

from controllers.firmsim import FirmwareSim, config_for
from controllers.planner import AxisLimits
from learn import profile as P
from studioapi import profiles as PR

ID = "longmill-mk2-30x30"
HERE = Path(__file__).parent
PRESET = PR.LIBRARY / f"{ID}.json"
D = json.loads(PRESET.read_text())
SIM = D["sim"]
DRIVES = {"belt", "lead_screw", "ball_screw", "rack_pinion"}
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


def sim_config(block: dict):
    """The dialect simulator's config from a sim.controller block, by the $-settings' meanings in
    Grbl 1.1 and grblHAL ($100-$102 steps/mm, $110-$112 rate, $120-$122 accel, $130-$132 travel,
    $11 junction deviation, $10 bit 0 = report MPos, $20 soft limits, $22 bit 0 homing)."""
    s = block["settings"]
    axes = tuple(AxisLimits(float(s[f"${100 + i}"]), float(s[f"${110 + i}"]), float(s[f"${120 + i}"])) for i in range(3))
    extra = {"line_chars": block["line_chars"]} if "line_chars" in block else {}
    return config_for(block["family"], axes=axes, travel=tuple(float(s[f"${130 + i}"]) for i in range(3)),
                      junction_deviation_mm=float(s["$11"]), planner_blocks=block["planner_blocks"],
                      rx_bytes=block["rx_buffer"], homing_enabled=bool(int(s["$22"]) & 1),
                      soft_limits=bool(int(s["$20"])), report_wpos=not (int(s["$10"]) & 1), **extra)


# ---------------------------------------------------------------- the preset
def test_preset_loads_and_validates():
    prof = P.validate_profile(copy.deepcopy(D["profile"]))
    assert prof["id"] == ID and prof["kind"] == "router"
    assert ID in {x["key"] for x in PR.library(None)}


def test_sim_block_is_complete():
    assert SIM["version"] == 1 and SIM["model3d"] == ID
    dr = SIM["drive"]
    assert {dr["X"], dr["Y"], dr["Z"]} == {"lead_screw"}, "the LongMill is lead-screw driven on every axis"
    assert dr["motors"] == "stepper_open"
    assert dr["screw"]["lead_mm"] == dr["screw"]["pitch_mm"] * dr["screw"]["starts"] == 8
    assert math.isclose(dr["full_step_mm"], dr["screw"]["lead_mm"] / dr["motor_steps_per_rev"])
    assert SIM["controller"]["family"] in {"grbl11", "grblhal", "fluidnc"}
    assert SIM["options"]["slb"]["controller"]["family"] == "grblhal"
    assert SIM["spindle"]["kind"] == "router" and SIM["spindle"]["rpm"][0] < SIM["spindle"]["rpm"][1]
    assert SIM["tool_changer"] is None
    assert SIM["bed"]["kind"] == "mdf" and len(SIM["bed"]["size_mm"]) == 2


def test_every_sim_value_carries_a_source():
    assert SIM["rotary"] is None  # the Vortex is an add-on: sim.options.vortex
    for part in ("controller", "spindle", "bed"):
        assert "https://" in SIM[part]["source"], part
    assert "https://" in SIM["options"]["vortex"]["rotary"]["source"]
    assert "https://" in SIM["options"]["slb"]["controller"]["source"]
    for k in ("screw", "nut_detail"):
        assert "https://" in SIM["drive"][k]["source"], k
    assert SIM["drive"]["nut"] == "anti_backlash" and SIM["drive"]["lead_mm"] == SIM["drive"]["screw"]["lead_mm"]
    for name, term in SIM["errors"].items():
        assert term["kind"] in KINDS, name
        assert term["unit"] and isinstance(term["value"], (int, float)), name
        assert "https://" in term["source"] or term["source"].startswith("as "), name


def test_error_terms_use_the_profile_names():
    """Terms the profile already has keep its names; the rest are the drive model's words."""
    params = D["profile"]["params"]
    extra = {"full_step_mm", "screw_period_mm", "pitch_error_y_um_per_m", "pitch_error_z_um_per_m"}
    for name in SIM["errors"]:
        assert name in params or name in extra, name


def test_stiffness_in_the_profile_matches_the_sim_block():
    for ax in "xy":
        k = f"stiffness_{ax}_n_per_mm"
        assert D["profile"]["params"][k]["value"] == SIM["errors"][k]["value"]
        f, dmm = SIM["errors"][k]["points_n_mm"][0]
        assert math.isclose(SIM["errors"][k]["value"], f / dmm, rel_tol=0.01)


def test_controller_settings_agree_with_the_profile():
    s, p = SIM["controller"]["settings"], D["profile"]["params"]
    for i, ax in enumerate("xyz"):
        assert s[f"${100 + i}"] == p[f"steps_per_mm_{ax}"]["value"]
        assert s[f"${110 + i}"] == p[f"max_rate_{ax}_mm_min"]["value"]
        assert s[f"${120 + i}"] == p[f"accel_{ax}_mm_s2"]["value"]
        assert s[f"${130 + i}"] == p[f"travel_{ax}_mm"]["value"]
    # 200 steps/mm = 200 steps/rev x 8 microsteps / 8 mm lead
    dr = SIM["drive"]
    assert s["$100"] == dr["motor_steps_per_rev"] * dr["microstep"] / dr["screw"]["lead_mm"]
    # the SLB: 800 steps/mm = 200 x 32 / 8
    h = SIM["options"]["slb"]["controller"]["settings"]
    assert h["$100"] == dr["motor_steps_per_rev"] * h["$150"] / dr["screw"]["lead_mm"]


# ---------------------------------------------------------------- the controller dialect
def test_longboard_grbl_boots_idle_without_homing_and_reports_its_buffers():
    c = Clock()
    s = FirmwareSim(sim_config(SIM["controller"]), clock=c)
    out = drain(s)
    assert out[0].startswith("Grbl 1.1")
    assert "[MSG:'$H'|'$X' to unlock]" not in out, "$22=0: no homing, no alarm at power-up"
    s.write(b"?")
    st = drain(s)[-1]
    assert st.startswith("<Idle|MPos:"), st  # $10=1 reports machine position
    assert "|Bf:15,128" in st
    s.write(b"$H\n")
    assert "error:5" in drain(s), "homing is off until limit switches are fitted"


def test_longboard_grbl_moves_with_the_longmill_rates():
    c = Clock()
    s = FirmwareSim(sim_config(SIM["controller"]), clock=c)
    drain(s)
    s.write(b"G53 G1 X-400 F4000\n")
    # 4000 mm/min = 66.7 mm/s at 750 mm/s^2: 0.089 s to speed, 400 mm in about 6.09 s
    v, a = 4000 / 60, 750.0
    t = 400 / v + v / a
    c.t = t - 0.3
    s.write(b"?")
    assert drain(s)[-1].startswith("<Run")
    c.t = t + 0.3
    s.write(b"?")
    st = drain(s)[-1]
    assert st.startswith("<Idle") and "MPos:-400.000" in st, st
    s.write(b"G53 G0 Z-200\n")  # past the 120 mm Z travel: soft limits are off ($20=0), so it is accepted
    out = drain(s)
    assert "ok" in out and not any(x.startswith("ALARM") for x in out), out


def test_longboard_planner_holds_ok_after_15_blocks():
    c = Clock()
    s = FirmwareSim(sim_config(SIM["controller"]), clock=c)
    drain(s)
    for i in range(1, 25):
        s.write(f"G53 G1 X-{i} F600\n".encode())
    assert drain(s).count("ok") == 15


def test_superlongboard_grblhal_alternate():
    c = Clock()
    alt = SIM["options"]["slb"]["controller"]
    s = FirmwareSim(sim_config(alt), clock=c)
    out = drain(s)
    assert out[0].startswith("GrblHAL")
    s.write(b"?")
    st = drain(s)[-1]
    assert st.startswith("<Idle") and "|Bf:128,1024" in st, st
    s.write(b"$I\n")
    assert any(x.startswith("[OPT:") and ",128,1024" in x for x in drain(s))


# ---------------------------------------------------------------- the 3D model (node)
@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_the_3d_model_builds_and_meets_the_contract():
    r = subprocess.run(["node", "--test", "twin/test/longmill_mk2_30x30.test.mjs"], cwd=HERE,
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]
