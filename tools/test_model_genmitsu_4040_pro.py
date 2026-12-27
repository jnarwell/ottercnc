"""The SainSmart Genmitsu 4040-PRO preset as a simulator input (docs/machines/PROCESS.md): the preset loads,
its sim block is complete and sourced, its controller settings are SainSmart's published factory defaults and
agree with the profile, every size (the extension kits) builds its own machine, and the Grbl 1.1 controller the
registry builds for it (simmachine.controllers, SimGrbl) reports and moves as those settings say. The 3D model's
own test is twin/test/model_genmitsu_4040_pro.test.mjs; it runs here too when node is installed."""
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
from studioapi import profiles as PR

ID = "genmitsu-4040-pro"
HERE = Path(__file__).parent
D = json.loads((PR.LIBRARY / f"{ID}.json").read_text())
SIM = D["sim"]
KINDS = {"vendor", "paper", "measured_public", "typical"}
SIZES = {"genmitsu-4040-pro": (400, 400), "genmitsu-4040-pro-4060": (400, 600),
         "genmitsu-4040-pro-6040": (600, 400), "genmitsu-4040-pro-6060": (600, 600)}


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


def controller(mid=ID, options=None):
    spec = S.spec_for(mid, options=options)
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
    assert row["short"] == "Genmitsu 4040-PRO" and row["sub"] == "SainSmart"
    assert len(D["configure"]["sub"]) <= 18


def test_sim_block_is_complete():
    assert SIM["version"] == 1 and SIM["model3d"] == ID
    dr = SIM["drive"]
    assert {dr["X"], dr["Y"], dr["Z"]} == {"lead_screw"} and dr["motors"] == "stepper_open"
    for a, dia in (("X", 10), ("Y", 10), ("Z", 8)):  # manual p.3: X and Y ACME T10, Z ACME T8, all 4 mm lead
        s = dr["screw"][a]
        assert s["diameter_mm"] == dia and s["lead_mm"] == s["pitch_mm"] * s["starts"] == dr["lead_mm"] == 4
    assert dr["dual_y"] is True
    assert math.isclose(dr["full_step_mm"], dr["lead_mm"] / 200)
    assert dr["microsteps_per_rev"] == SIM["controller"]["settings"]["$100"] * dr["lead_mm"]
    ctl = SIM["controller"]
    assert ctl["family"] == "grbl11" and ctl["version"] == "1.1h"
    assert ctl["rx_buffer"] == 128 and ctl["planner_blocks"] == 15
    assert SIM["spindle"]["kind"] == "router" and SIM["spindle"]["rpm"] == [0, 9000]
    assert SIM["tool_changer"] is None and SIM["rotary"] is None  # the rotary is an add-on: sim.options
    assert SIM["bed"]["kind"] == "mdf" and SIM["bed"]["size_mm"] == [400, 400]
    assert "top_z_mm" not in SIM["bed"], "no bed height is published"
    assert SIM["missing"] and SIM["assumptions"]["homing"]


def test_every_sim_value_carries_a_source():
    for part in ("controller", "spindle", "bed"):
        assert "https://" in SIM[part]["source"], part
    assert "https://" in SIM["drive"]["screw"]["source"]
    assert "https://" in SIM["controller"]["homing"]["source"]
    assert "https://" in SIM["options"]["a-axis"]["rotary"]["source"]
    for name, term in SIM["errors"].items():
        assert term["kind"] in KINDS, name
        assert term["unit"] and isinstance(term["value"], (int, float)), name
        assert "https://" in term["source"] or term["source"].startswith("as "), name


def test_error_terms_use_the_profile_names():
    params = D["profile"]["params"]
    extra = {"full_step_mm", "screw_period_mm", "pitch_error_y_um_per_m", "pitch_error_z_um_per_m", "running_accuracy_mm"}
    for name in SIM["errors"]:
        assert name in params or name in extra, name


def test_controller_settings_are_the_published_defaults_and_agree_with_the_profile():
    s, p = SIM["controller"]["settings"], D["profile"]["params"]
    # SainSmart's blog table, Default column: homing on to front-left-top, hard limits on, soft off
    assert (s["$21"], s["$22"], s["$23"], s["$20"], s["$27"]) == (1, 1, 3, 0, 2.0)
    assert (s["$103"], s["$113"], s["$123"], s["$133"]) == (177.777, 1000.0, 20.0, 9999.0)
    for i, ax in enumerate("xyz"):
        assert s[f"${100 + i}"] == p[f"steps_per_mm_{ax}"]["value"] == 800.0
        assert s[f"${110 + i}"] == p[f"max_rate_{ax}_mm_min"]["value"] == 2000.0
        assert s[f"${120 + i}"] == p[f"accel_{ax}_mm_s2"]["value"] == 20.0
        assert s[f"${130 + i}"] == p[f"travel_{ax}_mm"]["value"]
    assert SIM["controller"]["homing"]["mpos_after"] == [0.0, 0.0, 0.0]


def test_every_size_builds_its_own_machine():
    for mid, (x, y) in SIZES.items():
        spec = S.spec_for(mid)
        assert (spec.travel["X"], spec.travel["Y"], spec.travel["Z"]) == (x, y, 80.0), mid
        assert spec.family == "grbl11" and spec.axes["X"]["accel_mm_s2"] == 20.0
    opts = next(a for a in D["configure"]["axes"] if a["key"] == "size")["options"]
    assert {o["id"] for o in opts} == set(SIZES)


def test_the_a_axis_option_fits_the_rotary():
    spec = S.spec_for(ID, options=["a-axis"])
    assert spec.rotary["axis"] == "A" and spec.rotary["max_rate_deg_min"] == 1000.0
    assert S.spec_for(ID).rotary is None


# ---------------------------------------------------------------- the controller the registry builds
def test_controller_reports_grbl_1_1h_its_buffers_and_the_factory_settings():
    t, how = controller()
    assert how == "builtin"
    t.write(b"$I\n")
    assert "[VER:1.1h:]" in drain(t)
    t.write(b"?")
    st = drain(t)[-1]
    assert st.startswith("<Idle|MPos:") and "|Bf:15,128" in st, st
    t.write(b"$$\n")
    out = drain(t)
    for k, v in (("$120", 20.0), ("$110", 2000.0), ("$100", 800.0), ("$23", 3.0), ("$103", 177.777)):
        assert f"{k}={v:.3f}" in out, (k, out)


def test_a_move_takes_the_time_its_rate_and_acceleration_give():
    t, _ = controller()
    t.write(b"$H\n")
    drain(t)
    start = [float(v) for v in t._status().decode().split("MPos:")[1].split("|")[0].split(",")]
    t.write(f"G53 G21 G1 X{start[0] - 100:.3f} F2000\n".encode())
    assert "ok" in drain(t)
    # 2000 mm/min = 33.3 mm/s at 20 mm/s^2: 1.67 s up, 1.67 s down (27.8 mm each), 44.4 mm at speed
    v, a = 2000 / 60, 20.0
    total = 2 * v / a + (100 - v * v / a) / v
    t.clock.t = total - 0.4
    t.write(b"?")
    assert drain(t)[-1].startswith("<Run")
    t.clock.t = total + 0.4
    t.write(b"?")
    st = drain(t)[-1]
    assert st.startswith("<Idle") and f"MPos:{start[0] - 100:.3f}" in st, st


def test_a_size_option_reports_its_own_travel():
    t, _ = controller("genmitsu-4040-pro-6060")
    t.write(b"$$\n")
    out = drain(t)
    assert "$130=600.000" in out and "$131=600.000" in out


# ---------------------------------------------------------------- the 3D model (node)
@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_the_3d_model_builds_and_meets_the_contract():
    r = subprocess.run(["node", "--test", "twin/test/model_genmitsu_4040_pro.test.mjs"], cwd=HERE,
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]
