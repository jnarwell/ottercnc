"""The SainSmart Genmitsu 3018-PROVer preset as a simulator input (docs/machines/PROCESS.md): the preset loads,
its sim block is complete and sourced, it claims no controller setting SainSmart has not published (the V2's
$$ list is not public: its axes come from the manual's spec table), both versions build their own machine,
and the Grbl 1.1 controller the registry builds for it reports and moves as the profile says. The 3D model's
own test is twin/test/model_genmitsu_3018_prover.test.mjs; it runs here too when node is installed."""
import copy
import json
import math
import shutil
import subprocess
from pathlib import Path

import pytest

from learn import profile as P
from simmachine import build as SB
from simmachine import controllers as C
from simmachine import spec as S
from studioapi import configure as CF
from studioapi import profiles as PR

ID = "genmitsu-3018-prover"
HERE = Path(__file__).parent
D = json.loads((PR.LIBRARY / f"{ID}.json").read_text())
SIM = D["sim"]
KINDS = {"vendor", "paper", "measured_public", "typical"}


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def drain(t) -> list[str]:
    out = []
    while (b := t.readline()):
        out.append(b.decode().strip())
    return out


def controller(mid=ID):
    spec = S.spec_for(mid)
    params, _, _ = SB.params_for(spec)
    t, how = C.make(spec, params, seed=0)
    t.clock = Clock()
    drain(t)
    return t, how


# ---------------------------------------------------------------- the preset
def test_preset_loads_with_its_short_name():
    prof = P.validate_profile(copy.deepcopy(D["profile"]))
    assert prof["id"] == ID and prof["kind"] == "router"
    row = next(x for x in PR.library(None) if x["key"] == ID)
    assert row["short"] == "3018-PROVer V2" and row["sub"] == "SainSmart"


def test_sim_block_is_complete():
    assert SIM["version"] == 1 and SIM["model3d"] == ID
    dr = SIM["drive"]
    assert {dr["X"], dr["Y"], dr["Z"]} == {"lead_screw"} and dr["motors"] == "stepper_open"
    s = dr["screw"]  # manual p.3: ACME T8, pitch 2 mm, lead 4 mm
    assert s["diameter_mm"] == 8 and s["lead_mm"] == s["pitch_mm"] * s["starts"] == dr["lead_mm"] == 4
    assert math.isclose(dr["full_step_mm"], dr["lead_mm"] / dr["motor_steps_per_rev"])
    assert dr["moving_table"] == "Y"
    ctl = SIM["controller"]
    assert ctl["family"] == "grbl11" and ctl["version"] == "1.1h"
    assert ctl["rx_buffer"] == 128 and ctl["planner_blocks"] == 15
    assert SIM["spindle"]["kind"] == "router" and SIM["spindle"]["rpm"] == [0, 9000]
    assert SIM["tool_changer"] is None and SIM["rotary"] is None
    assert SIM["bed"]["size_mm"] == [284, 180] and "top_z_mm" not in SIM["bed"]
    assert SIM["missing"] and SIM["assumptions"]["homing"]


def test_no_unpublished_controller_settings_are_claimed():
    """SainSmart publishes no $$ list for the V2: the block carries none, the axes come from the profile."""
    assert SIM["controller"]["settings"] == {}
    assert any("$$" in m for m in SIM["missing"])
    p = D["profile"]["params"]
    dr = SIM["drive"]
    for ax in "xyz":  # 800 steps/mm = 200 steps/rev x 16 microsteps / 4 mm lead
        assert p[f"steps_per_mm_{ax}"]["value"] == dr["motor_steps_per_rev"] * dr["microstep"] / dr["lead_mm"]
        assert p[f"max_rate_{ax}_mm_min"]["value"] == 2000.0
        assert "assumed" in p[f"steps_per_mm_{ax}"]["source"]


def test_every_sim_value_carries_a_source():
    for part in ("controller", "spindle", "bed"):
        assert "https://" in SIM[part]["source"], part
    assert "https://" in SIM["drive"]["screw"]["source"]
    assert "https://" in SIM["controller"]["homing"]["source"]
    for name, term in SIM["errors"].items():
        assert term["kind"] in KINDS, name
        assert term["unit"] and isinstance(term["value"], (int, float)), name
        assert "https://" in term["source"] or term["source"].startswith("as "), name
    params = D["profile"]["params"]
    extra = {"full_step_mm", "screw_period_mm", "pitch_error_y_um_per_m", "pitch_error_z_um_per_m"}
    for name in SIM["errors"]:
        assert name in params or name in extra, name


def test_both_versions_build_their_own_machine_and_spindle():
    v2, v1 = S.spec_for(ID), S.spec_for("genmitsu-3018-prover-v1")
    assert (v2.travel["X"], v2.travel["Y"], v2.travel["Z"]) == (284.0, 180.0, 40.0)
    assert (v1.travel["X"], v1.travel["Y"], v1.travel["Z"]) == (260.0, 155.0, 35.0)
    assert CF.resolve(D, {"size": "v1"})["params"]["spindle_max_rpm"]["value"] == 10000.0
    assert CF.resolve(D, {"size": "v2"})["params"]["spindle_max_rpm"]["value"] == 9000.0


# ---------------------------------------------------------------- the controller the registry builds
def test_controller_reports_grbl_1_1h_its_buffers_and_the_profile_axes():
    t, how = controller()
    assert how == "builtin"
    t.write(b"$I\n")
    assert "[VER:1.1h:]" in drain(t)
    t.write(b"?")
    st = drain(t)[-1]
    assert st.startswith("<Idle|MPos:") and "|Bf:15,128" in st, st
    t.write(b"$$\n")
    out = drain(t)
    for k, v in (("$100", 800.0), ("$110", 2000.0), ("$120", 30.0), ("$130", 284.0), ("$132", 40.0)):
        assert f"{k}={v:.3f}" in out, (k, out)


def test_a_move_takes_the_time_its_rate_and_acceleration_give():
    t, _ = controller()
    t.write(b"$H\n")
    drain(t)
    start = [float(v) for v in t._status().decode().split("MPos:")[1].split("|")[0].split(",")]
    t.write(f"G53 G21 G1 Y{start[1] - 100:.3f} F2000\n".encode())
    assert "ok" in drain(t)
    v, a = 2000 / 60, 30.0  # 1.11 s up and down (18.5 mm each), 63 mm at speed
    total = 2 * v / a + (100 - v * v / a) / v
    t.clock.t = total - 0.3
    t.write(b"?")
    assert drain(t)[-1].startswith("<Run")
    t.clock.t = total + 0.3
    t.write(b"?")
    st = drain(t)[-1]
    assert st.startswith("<Idle") and f",{start[1] - 100:.3f}," in st, st


# ---------------------------------------------------------------- the 3D model (node)
@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_the_3d_model_builds_and_meets_the_contract():
    r = subprocess.run(["node", "--test", "twin/test/model_genmitsu_3018_prover.test.mjs"], cwd=HERE,
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]
