"""The Haas Toolroom Mills (docs/machines/PROCESS.md): the haas-tm preset with its TM-1, TM-1P, TM-2 and
TM-2P sizes, its sim block, and the simulated Haas control (controllers/haas_sim.py, the VF-2's code)
answering with each one's numbers: no tool changer on the TM-1 / TM-2 (the operator's change), a
10-pocket umbrella at 5.7 s / 6.5 s on the P models, 20 pockets as a TM-2P option."""
from __future__ import annotations

import json
import socket
import urllib.request
from pathlib import Path

import pytest

from controllers import haas_sim as H
from controllers.haas_model import HaasMachine, MachineSpec, ProgramError
from simmachine import controllers as SC
from simmachine import spec as S

PRESET = Path(__file__).parent / "studioapi" / "library" / "haas-tm.json"
KINDS = {"vendor", "paper", "measured_public", "typical"}


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def ms(mid: str = "haas-tm", options: list[str] | None = None) -> MachineSpec:
    return H.spec_from_sim(S.spec_for(mid, options))


def run_until(m: HaasMachine, pred, dt: float = 0.05, limit: float = 600.0) -> dict:
    t0 = m.clock.t
    while m.clock.t - t0 < limit:
        m.clock.t += dt
        st = m.state()
        if pred(st):
            return st
    raise AssertionError("condition never met")


def test_preset_profile_and_sizes():
    d = json.loads(PRESET.read_text())
    p = d["profile"]
    assert (p["id"], p["name"], p["kind"]) == ("haas-tm", "Haas TM-1", "mill")
    assert [p["params"][f"travel_{a}_mm"]["value"] for a in "xyz"] == [762.0, 406.0, 406.0]
    assert p["params"]["spindle_max_rpm"]["value"] == 4000.0
    assert "haas.co.uk/machines/tm-1/" in p["params"]["travel_x_mm"]["source"]
    assert p["params"]["accel_x_mm_s2"]["source"] == "template"  # nothing public: the template's, said so
    size = next(a for a in d["configure"]["axes"] if a["key"] == "size")
    assert [o["id"] for o in size["options"]] == ["haas-tm", "haas-tm-1p", "haas-tm-2", "haas-tm-2p"]
    assert [o["short"] for o in size["options"]] == ["Haas TM-1", "Haas TM-1P", "Haas TM-2", "Haas TM-2P"]
    from studioapi.profiles import SHORT_NAMES
    assert SHORT_NAMES["haas-tm"] == ("Haas TM-1", "Toolroom mill")


def test_sim_block_is_valid_and_every_value_has_a_source():
    s = json.loads(PRESET.read_text())["sim"]
    assert s["version"] == 1 and s["model3d"] == "haas-tm"
    assert s["controller"]["family"] == "haas_ngc" and s["controller"]["source"]
    assert s["spindle"]["rpm"] == [0, 4000] and s["spindle"]["power_w"] == 5600
    assert s["tool_changer"]["kind"] == "manual" and s["rotary"] is None
    assert s["bed"]["size_mm"] == [1213, 267] and s["bed"]["slot_pitch_mm"] == 101.6
    for name, e in {**s["axes"], **s["errors"]}.items():
        assert e["source"] and e["kind"] in KINDS and "unit" in e, name
    assert "acceleration" in " ".join(s["missing"]).lower()
    assert "M06" in " ".join(s["missing"])


def test_the_four_sizes_build_as_sim_specs():
    want = {"haas-tm": (762.0, 4000, "manual", 1213), "haas-tm-1p": (762.0, 6000, "umbrella", 1213),
            "haas-tm-2": (1016.0, 4000, "manual", 1467), "haas-tm-2p": (1016.0, 6000, "umbrella", 1467)}
    for mid, (x, rpm, kind, tl) in want.items():
        sp = S.spec_for(mid)
        assert sp.family == "haas_ngc" and sp.model3d == "haas-tm", mid
        assert sp.travel == {"X": x, "Y": 406.0, "Z": 406.0}, mid
        assert sp.spindle["rpm"][-1] == rpm and sp.tool_changer["kind"] == kind and sp.bed["size_mm"][0] == tl, mid
    assert S.sim_options("haas-tm-2p") == {"tc20": json.loads(PRESET.read_text())["configure"]["axes"][0]["options"][3]["sim"]["options"]["tc20"]}
    assert S.sim_options("haas-tm") == {}


def test_spec_from_sim_is_each_tm():
    t1 = ms()
    assert (t1.model, t1.travel_mm, t1.max_rpm, t1.rapid_mm_min, t1.max_cut_mm_min) == ("TM-1", (762.0, 406.0, 406.0), 4000.0, 5080.0, 5080.0)
    assert (t1.changer, t1.tool_pockets, t1.tool_to_tool_s) == ("manual", 0, 0.0)
    p1 = ms("haas-tm-1p")
    assert (p1.changer, p1.tool_pockets, p1.tool_to_tool_s, p1.chip_to_chip_s) == ("umbrella", 10, 5.7, 6.5)
    assert (p1.max_rpm, p1.rapid_mm_min) == (6000.0, 10160.0)
    assert ms("haas-tm-2").travel_mm == (1016.0, 406.0, 406.0)
    assert ms("haas-tm-2p", ["tc20"]).tool_pockets == 20
    assert ms("haas-vf-2") == MachineSpec()  # the VF-2 is unchanged


def test_tm1_takes_any_tool_by_hand_and_the_tm1p_has_ten_pockets():
    prog = "%\nO00002\nG21\nT1 M06\nS3000 M03\nG00 G90 G54 X0 Y0 Z10.\nG01 X5. F500.\nT12 M06\nS3000 M03\nG01 X10. F500.\nM30\n%\n"
    m = HaasMachine(ms(), clock=Clock(), load_noise_pct=0.0)
    m.load(prog)  # no pocket count on a manual machine: T12 is fine
    assert [x.dwell_s for x in m._program[1] if x.tc] == [0.0, 0.0]
    assert m.state()["changer"]["kind"] == "manual"
    m.cycle_start()
    st = run_until(m, lambda s: s["execution"] != "ACTIVE")
    assert st["alarms"] == [] and st["execution"] == "PROGRAM_COMPLETED"
    with pytest.raises(ProgramError, match="328"):
        HaasMachine(ms("haas-tm-1p"), clock=Clock()).load(prog)  # T12 on a 10-pocket umbrella
    p = HaasMachine(ms("haas-tm-1p"), clock=Clock())
    p.load(prog.replace("T12", "T2"))
    assert [x.dwell_s for x in p._program[1] if x.tc] == [pytest.approx(5.7), pytest.approx(6.5)]


def test_start_network_answers_as_the_tm2p():
    hs, info = SC.start_network(S.spec_for("haas-tm-2p"), ["--haas-mtc-port", "0", "--haas-mdc-port", "0"])
    try:
        with socket.create_connection(("127.0.0.1", hs.mdc_port), timeout=3) as c:
            c.sendall(b"?Q102\r\n")
            assert c.makefile("rb").readline() == b">MODEL, TM2PD\r\n"  # as the manual's "VF2D"
        cur = urllib.request.urlopen(f"http://127.0.0.1:{hs.mtc_port}/current", timeout=5).read().decode()
        assert 'name="ToolChangerPockets">10<' in cur
        assert 'name="MaxPurchSpindleSpeed">6000<' in cur
        assert 'name="LinearNegativeLimit">-1016.0,-406.0,-406.0,' in cur
    finally:
        hs.close()


def test_x_past_the_tm1_travel_is_overtravel_316():
    # G54 X is -381: X-400 is machine -781, just past the TM-1's -762
    prog = "%\nO00004\nG21\nT1 M06\nS1000 M03\nG00 G90 G54 X0 Y0 Z10.\nG01 X-400. F2000.\nM30\n%\n"
    m = HaasMachine(ms(), clock=Clock())
    m.load(prog)
    m.cycle_start()
    st = run_until(m, lambda s: s["alarms"] or s["execution"] != "ACTIVE")
    assert st["alarms"] and st["alarms"][0]["code"] == 316
