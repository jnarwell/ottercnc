"""The Sienci AltMill preset (sizes 2x4, 4x4, 4x8) as a simulator input (docs/machines/PROCESS.md): the
preset loads, its sim block is complete and sourced, its controller settings agree with the profile and
with the published drive (ball screw leads, microstepping), and grblHAL on the SLB-EXT behaves as those
settings say when the existing dialect simulator (controllers/firmsim.py) runs them. The 3D model's own
test is twin/test/altmill_4x4.test.mjs; it runs here too when node is installed."""
import copy
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from controllers.firmsim import FirmwareSim, config_for
from controllers.planner import AxisLimits
from learn import profile as P
from simmachine import spec as SP
from studioapi import configure as CF
from studioapi import profiles as PR

ID = "altmill-4x4"
HERE = Path(__file__).parent
D = json.loads((PR.LIBRARY / f"{ID}.json").read_text())
SIM = D["sim"]
SIZES = {o["value"]: o for a in D["configure"]["axes"] if a["key"] == "size" for o in a["options"]}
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
    """The dialect simulator's config from a sim.controller block, by the $-settings' meanings in grblHAL
    ($100-$102 steps/mm, $110-$112 rate, $120-$122 accel, $130-$132 travel, $11 junction deviation,
    $10 bit 0 = report MPos, $20 soft limits, $22 bit 0 homing)."""
    s = block["settings"]
    axes = tuple(AxisLimits(float(s[f"${100 + i}"]), float(s[f"${110 + i}"]), float(s[f"${120 + i}"])) for i in range(3))
    return config_for(block["family"], axes=axes, travel=tuple(float(s[f"${130 + i}"]) for i in range(3)),
                      junction_deviation_mm=float(s["$11"]), planner_blocks=block["planner_blocks"],
                      rx_bytes=block["rx_buffer"], homing_enabled=bool(int(s["$22"]) & 1),
                      soft_limits=bool(int(s["$20"])), report_wpos=not (int(s["$10"]) & 1))


# ---------------------------------------------------------------- the preset
def test_preset_loads_and_is_listed_by_its_short_names():
    prof = P.validate_profile(copy.deepcopy(D["profile"]))
    assert prof["id"] == ID and prof["kind"] == "router" and prof["name"] == "AltMill 4x4"
    row = next(x for x in PR.library(None) if x["key"] == ID)
    assert row["short"] == "AltMill 4x4" and row["sub"] == "Sienci"
    assert [o["short"] for o in SIZES.values()] == ["AltMill 2x4", "AltMill 4x4", "AltMill 4x8"]
    assert SIZES["4x4"]["id"] == ID and SIZES["4x4"]["short"] == D["profile"]["name"]


def test_sim_block_is_complete():
    assert SIM["version"] == 1 and SIM["model3d"] == ID
    dr = SIM["drive"]
    assert {dr["X"], dr["Y"], dr["Z"]} == {"ball_screw"} and dr["motors"] == "stepper_closed"
    assert dr["lead_mm"] == {"X": 10.0, "Y": 10.0, "Z": 4.0}
    assert SIM["controller"]["family"] == "grblhal"
    assert SIM["spindle"]["kind"] == "spindle" and SIM["spindle"]["rpm"] == [7500, 24000]
    assert SIM["tool_changer"] is None and SIM["rotary"] is None  # the ATC is an add-on: sim.options.atc
    assert SIM["bed"]["kind"] == "mdf" and "top_z_mm" not in SIM["bed"]
    assert "bed_z" in SIM["assumptions"] and SIM["missing"]


def test_every_sim_value_carries_a_source():
    for part in ("controller", "spindle", "bed"):
        assert "https://" in SIM[part]["source"], part
    for k in ("screw", "motor_detail"):
        assert "https://" in SIM["drive"][k]["source"], k
    tc = SIM["options"]["atc"]["tool_changer"]
    assert "https://" in tc["source"] and "https://" in tc["requires_spindle"]["source"]
    assert tc["pockets"] == 6 and tc["change_s"] is None
    for o in SIZES.values():
        for name, term in ((o.get("sim") or {}).get("errors") or {}).items():
            assert term["kind"] in KINDS and "https://" in term["source"], name


def test_controller_settings_agree_with_the_profile_and_the_drive():
    s, p, dr = SIM["controller"]["settings"], D["profile"]["params"], SIM["drive"]
    for i, ax in enumerate("xyz"):
        assert s[f"${100 + i}"] == p[f"steps_per_mm_{ax}"]["value"]
        assert s[f"${110 + i}"] == p[f"max_rate_{ax}_mm_min"]["value"]
        assert s[f"${120 + i}"] == p[f"accel_{ax}_mm_s2"]["value"]
        assert s[f"${130 + i}"] == p[f"travel_{ax}_mm"]["value"]
        # 320 = 200 x 16 / 10 (X, Y); 200 = 200 x 4 / 4 (Z)
        A = ax.upper()
        assert s[f"${100 + i}"] == dr["motor_steps_per_rev"] * dr["microstep"][A] / dr["lead_mm"][A]
    assert s["$398"] == SIM["controller"]["planner_blocks"]


def test_sizes_carry_gsenders_travel_and_the_4x8_its_rack_drive():
    assert SIZES["2x4"]["footprint_mm"] == [1260.0, 648.0]
    assert SIZES["4x4"]["footprint_mm"] == [1260.0, 1248.0]
    assert SIZES["4x8"]["footprint_mm"] == [1260.0, 2661.0]
    big = SIZES["4x8"]["sim"]
    assert big["drive"]["Y"] == "rack_pinion" and "Y" not in big["drive"]["lead_mm"]
    hs, base = big["controller"]["settings"], SIM["controller"]["settings"]
    own = {"$8": 2, "$101": 214.4403444, "$111": 25000.0, "$131": 2661.0, "$132": 220.0}  # gSender DEFAULT_4X8
    assert {k: hs[k] for k in own} == own
    assert {k: v for k, v in hs.items() if k not in own} == {k: v for k, v in base.items() if k not in own}


def test_the_simulator_builds_every_size():
    for size, (tx, ty, tz) in {"2x4": (1260, 648, 170), "4x4": (1260, 1248, 170), "4x8": (1260, 2661, 220)}.items():
        sp = SP.spec_for(f"altmill-{size}")
        assert (sp.travel["X"], sp.travel["Y"], sp.travel["Z"]) == (tx, ty, tz), size
        assert sp.family == "grblhal" and sp.model3d == ID
    assert SP.spec_for("altmill-4x8").drive["Y"] == "rack_pinion"
    atc = SP.spec_for(ID, ["atc"])
    assert atc.tool_changer["pockets"] == 6 and atc.spindle["power_w"] == 2200  # the ATC brings its own spindle


def test_every_configuration_resolves():
    for size in SIZES:
        for sp in ("spindle15", "spindle22"):
            r = CF.resolve(D, {"size": size, "spindle": sp})
            P.validate_profile(copy.deepcopy(r["file"]["profile"]))


# ---------------------------------------------------------------- the controller dialect
def test_slb_ext_boots_in_alarm_until_homed_and_reports_its_buffers():
    c = Clock()
    s = FirmwareSim(sim_config(SIM["controller"]), clock=c)
    out = drain(s)
    assert out[0].startswith("GrblHAL")
    s.write(b"?")
    st = drain(s)[-1]
    assert st.startswith("<Alarm"), st  # $22=79: homing on, the machine must home first
    assert "|Bf:128,1024" in st, st
    s.write(b"G53 G0 X-10\n")
    assert "error:9" in drain(s), "no motion before homing"


def test_slb_ext_moves_at_the_altmill_rates_after_homing():
    c = Clock()
    s = FirmwareSim(sim_config(SIM["controller"]), clock=c)
    drain(s)
    s.write(b"$H\n")
    c.t += 60.0
    drain(s)
    s.write(b"?")
    assert drain(s)[-1].startswith("<Idle")
    t0 = c.t
    s.write(b"G53 G1 X-603 F15000\n")  # homing leaves X at -3: a 600 mm move
    v, a = 15000 / 60, 1500.0  # 250 mm/s at 1500 mm/s^2: 600 mm in 600/250 + 250/1500 = 2.57 s
    t = 600 / v + v / a
    c.t = t0 + t - 0.3
    s.write(b"?")
    assert drain(s)[-1].startswith("<Run")
    c.t = t0 + t + 0.3
    s.write(b"?")
    st = drain(s)[-1]
    assert st.startswith("<Idle") and "MPos:-603.000" in st, st
    s.write(b"G53 G0 Z-300\n")  # past 170 mm of Z: soft limits are on ($20=1)
    assert "ALARM:2" in drain(s)


def test_slb_ext_reports_its_options():
    s = FirmwareSim(sim_config(SIM["controller"]), clock=Clock())
    drain(s)
    s.write(b"$I\n")
    assert any(x.startswith("[OPT:") and ",128,1024" in x for x in drain(s))


# ---------------------------------------------------------------- the 3D model (node)
@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_the_3d_model_builds_and_meets_the_contract():
    r = subprocess.run(["node", "--test", "twin/test/altmill_4x4.test.mjs"], cwd=HERE,
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]


def test_vendor_numbers_match_the_published_values():
    """The rates quote Sienci's spec page (read 2026-12-27) beside gSender's settings."""
    p = D["profile"]["params"]
    assert p["max_rate_x_mm_min"]["value"] == 15000.0 and p["max_rate_z_mm_min"]["value"] == 6000.0
    assert "15000 mm/min" in p["max_rate_x_mm_min"]["source"]
