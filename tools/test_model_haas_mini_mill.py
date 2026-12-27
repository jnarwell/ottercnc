"""The Haas Mini Mill machine model (docs/machines/PROCESS.md): the preset with its Super Mini Mill size,
its sim block, and the simulated Haas control (controllers/haas_sim.py, the same code as the VF-2's)
building and answering with the Mini Mill's own numbers: 10-pocket umbrella at 4.2 s / 5.0 s, the
Super Mini Mill's 30+1 side-mount at 2.8 s / 4.2 s, travel 406 x 356 x 381 mm, 8000 rpm."""
from __future__ import annotations

import json
import socket
import urllib.request
from pathlib import Path

import pytest

from controllers import haas_sim as H
from controllers.haas_model import HaasMachine, MachineSpec, ProgramError, read_program
from controllers.haas_sim import demo_program, mdc_reply
from simmachine import controllers as SC
from simmachine import spec as S

PRESET = Path(__file__).parent / "studioapi" / "library" / "haas-mini-mill.json"
KINDS = {"vendor", "paper", "measured_public", "typical"}


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def run_until(m: HaasMachine, pred, dt: float = 0.05, limit: float = 400.0) -> dict:
    t0 = m.clock.t
    while m.clock.t - t0 < limit:
        m.clock.t += dt
        st = m.state()
        if pred(st):
            return st
    raise AssertionError("condition never met")


def mm_spec(mid: str = "haas-mini-mill", options: list[str] | None = None) -> MachineSpec:
    return H.spec_from_sim(S.spec_for(mid, options))


# ---------------------------------------------------------------- the preset
def test_preset_profile_and_sizes():
    d = json.loads(PRESET.read_text())
    p = d["profile"]
    assert p["id"] == "haas-mini-mill" and p["kind"] == "mill"
    assert [p["params"][k]["value"] for k in ("travel_x_mm", "travel_y_mm", "travel_z_mm")] == [406.0, 356.0, 381.0]
    assert p["params"]["spindle_max_rpm"]["value"] == 8000.0
    for k in ("travel_x_mm", "spindle_max_rpm"):
        assert "haascnc.com" in p["params"][k]["source"], k
    # acceleration has no public source: it stays the template's value, said so
    assert p["params"]["accel_x_mm_s2"]["source"] == "template"
    size = next(a for a in d["configure"]["axes"] if a["key"] == "size")
    assert [o["id"] for o in size["options"]] == ["haas-mini-mill", "haas-super-mini-mill"]
    from studioapi.profiles import SHORT_NAMES
    assert SHORT_NAMES["haas-mini-mill"][0] == "Haas Mini Mill"


def test_sim_block_is_valid_and_every_value_has_a_source():
    s = json.loads(PRESET.read_text())["sim"]
    assert s["version"] == 1 and s["model3d"] == "haas-mini-mill"
    assert s["controller"]["family"] == "haas_ngc" and s["controller"]["source"]
    assert s["spindle"]["rpm"] == [0, 8000] and s["spindle"]["power_w"] == 7500
    tc = s["tool_changer"]
    assert (tc["kind"], tc["pockets"], tc["change_s"], tc["chip_to_chip_s"]) == ("umbrella", 10, 4.2, 5.0)
    assert s["options"]["tc20"]["tool_changer"]["pockets"] == 20
    r = s["options"]["hrt160"]["rotary"]
    assert s["rotary"] is None and r["axis"] == "A" and r["max_rate_deg_min"] == r["max_dps"] * 60
    assert s["bed"]["size_mm"] == [914, 305] and s["bed"]["slot_pitch_mm"] == 110.0
    for name, e in {**s["axes"], **s["errors"]}.items():
        assert e["source"] and e["kind"] in KINDS and "unit" in e, name
    assert s["missing"] and all(isinstance(m, str) and m for m in s["missing"])
    assert "acceleration" in " ".join(s["missing"]).lower()


def test_both_sizes_build_as_sim_specs():
    mm = S.spec_for("haas-mini-mill")
    smm = S.spec_for("haas-super-mini-mill")
    for sp in (mm, smm):
        assert sp.family == "haas_ngc" and sp.model3d == "haas-mini-mill"
        assert sp.travel == {"X": 406.0, "Y": 356.0, "Z": 381.0}
    assert mm.tool_changer["kind"] == "umbrella" and smm.tool_changer["kind"] == "side_mount"
    assert smm.spindle["rpm"][-1] == 10000


# ---------------------------------------------------------------- the control built from the preset
def test_spec_from_sim_is_the_mini_mill_not_the_vf2():
    ms = mm_spec()
    assert (ms.model, ms.travel_mm, ms.max_rpm, ms.rapid_mm_min) == ("Mini Mill", (406.0, 356.0, 381.0), 8000.0, 20320.0)
    assert (ms.changer, ms.tool_pockets, ms.tool_to_tool_s, ms.chip_to_chip_s) == ("umbrella", 10, 4.2, 5.0)
    smm = mm_spec("haas-super-mini-mill")
    assert (smm.changer, smm.tool_pockets, smm.tool_to_tool_s, smm.chip_to_chip_s) == ("side_mount", 30, 2.8, 4.2)
    assert (smm.max_rpm, smm.rapid_mm_min) == (10000.0, 30480.0)
    assert mm_spec(options=["tc20"]).tool_pockets == 20
    assert mm_spec("haas-vf-2") == MachineSpec()  # the VF-2 is unchanged: its preset gives MachineSpec's values


def test_start_network_answers_as_the_mini_mill():
    hs, info = SC.start_network(S.spec_for("haas-mini-mill"), ["--haas-mtc-port", "0", "--haas-mdc-port", "0"])
    try:
        assert info["mdc_port"] == hs.mdc_port
        with socket.create_connection(("127.0.0.1", hs.mdc_port), timeout=3) as c:
            c.sendall(b"?Q102\r\n")
            assert b"Mini Mill" in c.makefile("rb").readline()
        cur = urllib.request.urlopen(f"http://127.0.0.1:{hs.mtc_port}/current", timeout=5).read().decode()
        assert 'name="ToolChangerPockets">10<' in cur
        assert 'name="MaxPurchSpindleSpeed">8000<' in cur
        assert 'name="LinearNegativeLimit">-406.0,-356.0,-381.0,' in cur
    finally:
        hs.close()


def test_the_demo_program_fits_the_mini_mill_travel():
    m = HaasMachine(mm_spec(), clock=Clock(), load_noise_pct=0.0)
    g54 = m.offsets["G54"]
    assert g54[:3] == (-203.0, -178.0, -304.8)  # middle of X and Y, 0.8 of Z
    for v, t in zip(g54[:3], m.spec.travel_mm):
        assert -t <= v <= 0
    m.load(*demo_program())
    m.cycle_start()
    st = run_until(m, lambda s: s["execution"] != "ACTIVE")
    assert st["alarms"] == [] and st["execution"] == "PROGRAM_COMPLETED"
    # the VF-2's offsets are unchanged
    assert HaasMachine(clock=Clock()).offsets["G54"][:3] == (-381.0, -203.0, -406.4)


def test_tool_changes_take_the_mini_mill_times():
    prog = "%\nO00002\nG21\nT1 M06\nS3000 M03\nG00 G90 G54 X0 Y0 Z10.\nG01 X5. F500.\nT2 M06\nS3000 M03\nG01 X10. F500.\nM30\n%\n"
    m = HaasMachine(mm_spec(), clock=Clock())
    m.load(prog)
    assert [x.dwell_s for x in m._program[1] if x.tc] == [pytest.approx(4.2), pytest.approx(5.0)]
    s = HaasMachine(mm_spec("haas-super-mini-mill"), clock=Clock())
    s.load(prog)
    assert [x.dwell_s for x in s._program[1] if x.tc] == [pytest.approx(2.8), pytest.approx(4.2)]


def test_ten_pockets_refuse_t11_and_the_changer_reports_its_kind():
    with pytest.raises(ProgramError, match="328"):
        HaasMachine(mm_spec(), clock=Clock()).load("%\nO00003\nT11 M06\nG00 X1.\nM30\n%\n")
    HaasMachine(mm_spec(options=["tc20"]), clock=Clock()).load("%\nO00003\nT11 M06\nG00 X1.\nM30\n%\n")
    read_program("%\nO00003\nT30 M06\nG00 X1.\nM30\n%\n", pockets=30)
    m = HaasMachine(mm_spec(), clock=Clock())
    assert m.state()["changer"]["kind"] == "umbrella" and m.state()["changer"]["pockets"] == 10
    s = HaasMachine(mm_spec("haas-super-mini-mill"), clock=Clock())
    assert s.state()["changer"]["kind"] == "side_mount" and s.state()["changer"]["pockets"] == 30
    assert s._changer_at((1, 7), 0.5)["kind"] == "side_mount"


def test_x_past_the_mini_mill_travel_is_overtravel_316():
    # G54 X is -203: X-250 is machine -453, past the Mini Mill's -406 but well inside a VF-2's -762
    prog = "%\nO00004\nG21\nT1 M06\nS1000 M03\nG00 G90 G54 X0 Y0 Z10.\nG01 X-250. F2000.\nM30\n%\n"
    m = HaasMachine(mm_spec(), clock=Clock())
    m.load(prog)
    m.cycle_start()
    st = run_until(m, lambda s: s["alarms"] or s["execution"] != "ACTIVE")
    assert st["alarms"] and st["alarms"][0]["code"] == 316 and st["execution"] == "STOPPED"
