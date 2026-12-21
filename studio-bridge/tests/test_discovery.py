"""INI reading and zero-config discovery on the five reference configs (tests/configs/README.md)."""
import os

import pytest

from studio_bridge.discover import linuxcnc_version, series
from studio_bridge.ini import Ini
from studio_bridge.machine import describe, parse_kins, units_of

HERE = os.path.dirname(__file__)
CFG = {
    "sim-mm": os.path.join(HERE, "configs/sim-mm/sim_mm.ini"),
    "sim-inch": os.path.join(HERE, "configs/sim-inch/sim_inch.ini"),
    "gantry": os.path.join(HERE, "configs/gantry/gantry.ini"),
    "mesa": os.path.join(HERE, "configs/mesa7i76e/mill.ini"),
    "pathpilot": os.path.join(HERE, "configs/tmc/configs/tormach_1100-3/tormach_mill_base.ini"),
}


def d(name):
    return describe(Ini.read(CFG[name]))


def test_ini_duplicates_comments_include_and_substitution(tmp_path):
    (tmp_path / "inc.ini").write_text("[EXTRA]\nA = 1\n")
    p = tmp_path / "m.ini"
    p.write_text("# top comment\n[HAL]\nHALFILE = a.hal\n; another\nHALFILE = b.hal # stays\n"
                 "#INCLUDE inc.ini\n[KINS]\nJOINTS = 3\n[X]\nV = [KINS]JOINTS joints and [NO]PE\n")
    ini = Ini.read(str(p))
    assert ini.getall("HAL", "HALFILE") == ["a.hal", "b.hal # stays"]
    assert ini.get("EXTRA", "A") == "1"
    assert ini.get("X", "V") == "3 joints and [NO]PE"
    assert ini.integer("KINS", "JOINTS") == 3 and ini.num("KINS", "NOPE", 7.0) == 7.0


def test_ini_junk_is_a_warning_not_a_crash(tmp_path):
    ini = Ini.parse("ORPHAN = 1\n[S\n[OK]\nnot a pair\nK = x\n", str(tmp_path / "j.ini"))
    assert ini.get("OK", "K") == "x" and ini.num("OK", "K") is None
    assert len(ini.warnings) == 3


def test_units_and_kins_parsing():
    assert units_of("inch") == ("inch", 25.4) and units_of("in") == ("inch", 25.4)
    assert units_of("mm") == ("mm", 1.0) and units_of(None) == ("mm", 1.0)
    k = parse_kins("trivkins coordinates=XYYZ kinstype=BOTH")
    assert k == {"module": "trivkins", "params": {"coordinates": "XYYZ", "kinstype": "BOTH"}}


def test_sim_mm():
    m = d("sim-mm")
    assert m["units"]["machine"] == "mm" and m["mode"]["kind"] == "sim"
    assert m["gui"]["name"] == "AXIS" and m["deployment"]["kind"] == "stock"
    assert m["kinematics"]["joint_axis"] == ["X", "Y", "Z"] and not m["kinematics"]["gantry"]
    assert m["axes"]["X"]["max_limit"] == 200.0 and m["joints"][0]["ferror"] == 1.0
    assert [t["tool"] for t in m["tool_table"]["tools"]] == [1, 2, 3]
    assert m["ferror_limits_set"] and m["kind_hint"] == "mill"


def test_inch_config_is_converted_to_mm_at_the_boundary():
    mi, mm = d("sim-inch"), d("sim-mm")
    assert mi["units"] == {"machine": "inch", "mm_per_unit": 25.4, "angular": "degree"}
    assert mi["axes"]["X"]["max_limit"] == pytest.approx(8 * 25.4)
    assert mi["axes"]["X"]["max_velocity"] == pytest.approx(3 * 25.4)
    assert mi["joints"][0]["ferror"] == pytest.approx(0.05 * 25.4)
    assert mi["tool_table"]["tools"][0]["diameter_mm"] == pytest.approx(6.35)
    assert mm["axes"]["X"]["max_limit"] == 200.0


def test_gantry_duplicate_letters():
    m = d("gantry")
    k = m["kinematics"]
    assert k["joint_axis"] == ["X", "Y", "Y", "Z"] and k["gantry"] == {"Y": [1, 2]}
    assert m["axes"]["Y"]["joints"] == [1, 2] and k["trivial"]
    assert m["gui"]["name"] == "gmoccapy" and m["mode"]["kind"] == "real" and m["hardware"]["parport"]
    assert m["joints"][1]["backlash"] == 0.05 and m["joints"][0]["scale"]["per_mm"] == 80
    assert m["probe"]["wired"]


def test_mesa_retrofit():
    m = d("mesa")
    assert m["deployment"]["kind"] == "mesa-retrofit" and "7i76e" in m["hardware"]["mesa"]["boards"]
    assert m["gui"]["name"] == "Probe Basic" and m["mode"]["kind"] == "real"
    assert m["joints"][0]["comp_file"] == "xcomp.txt" and m["joints"][0]["backlash"] == 0.012
    assert m["spindles"][0]["max_rpm"] == 6000 and m["probe"]["wired"]
    assert not m["hardware"]["encoders_in_hal"], "a spindle encoder is not joint feedback"
    assert any("not readable" in w for w in m["warnings"])  # the postgui file is missing on purpose


def test_pathpilot_style():
    m = d("pathpilot")
    assert m["deployment"]["kind"] == "pathpilot" and m["gui"]["name"] == "PathPilot"
    assert "verify" in " ".join(m["deployment"]["evidence"])
    assert m["units"]["machine"] == "inch" and m["axes"]["A"]["rotary"]
    assert m["axes"]["A"]["max_velocity"] == 60  # degrees stay degrees
    assert m["hardware"]["mesa"]["boards"] == ["5i25", "7i85s"]


def test_non_trivial_kins_and_27_style_are_flagged(tmp_path):
    p = tmp_path / "k.ini"
    p.write_text("[KINS]\nKINEMATICS = corexykins\nJOINTS = 3\n[TRAJ]\nCOORDINATES = XYZ\n")
    m = describe(Ini.read(str(p)))
    assert not m["kinematics"]["trivial"] and m["kinematics"]["joint_axis"] == [None, None, None]
    assert any("non-trivial" in f for f in m["kinematics"]["flags"])
    p.write_text("[TRAJ]\nAXES = 3\n[AXIS_0]\nMAX_VELOCITY = 1\n")
    assert any("2.7" in f for f in describe(Ini.read(str(p)))["kinematics"]["flags"])


def test_version_sources_in_order():
    class M:
        version = "2.9.4"
    assert linuxcnc_version(M())["source"] == "linuxcnc.version"
    v = linuxcnc_version(None, run=lambda c: "2.10.0~pre2" if c[0] == "linuxcnc_var" else None)
    assert v == {"version": "2.10.0~pre2", "series": "2.10", "source": "linuxcnc_var"}
    v = linuxcnc_version(None, run=lambda c: "1:2.8.4" if c[0] == "dpkg-query" else None)
    assert v["source"].startswith("dpkg") and series("2.8.4") == "2.8"
    assert linuxcnc_version(None, run=lambda c: None)["version"] is None
