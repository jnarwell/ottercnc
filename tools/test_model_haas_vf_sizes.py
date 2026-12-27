"""The Haas VF sizes beside the VF-2 (docs/machines/PROCESS.md): VF-1, VF-2SS, VF-2YT, VF-3 and VF-4 as
configure options of the haas-vf-2 preset, each with its own table, spindle and changer from its own
haas.co.uk page and layout drawing, built by the simulator and answered by the simulated Haas control
(controllers/haas_sim.py, the VF-2's code) with that size's numbers. The VF-2 itself is unchanged."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from controllers import haas_sim as H
from controllers.haas_model import HaasMachine, MachineSpec, ProgramError
from simmachine import spec as S

PRESET = Path(__file__).parent / "studioapi" / "library" / "haas-vf-2.json"
SIZES = ["haas-vf-1", "haas-vf-2", "haas-vf-2ss", "haas-vf-2yt", "haas-vf-3", "haas-vf-4"]


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def ms(mid: str) -> MachineSpec:
    return H.spec_from_sim(S.spec_for(mid))


def size_opts() -> dict:
    d = json.loads(PRESET.read_text())
    return {o["id"]: o for o in next(a for a in d["configure"]["axes"] if a["key"] == "size")["options"]}


def test_every_size_is_listed_with_a_unique_short_name():
    o = size_opts()
    assert list(o) == SIZES
    for mid, opt in o.items():
        assert opt["short"] == opt["name"] and len(opt["short"]) <= 20, mid
    yt = o["haas-vf-2yt"]
    assert [yt["params"][f"travel_{a}_mm"]["value"] for a in "xyz"] == [762.0, 508.0, 508.0]
    assert "haas.co.uk/machines/vf-2yt" in yt["params"]["travel_y_mm"]["source"]


def test_each_size_has_its_own_sourced_table():
    want = {"haas-vf-1": ([660, 356], 3, 125.0, -609.6), "haas-vf-2ss": ([914, 356], 3, 125.0, -609.6),
            "haas-vf-2yt": ([914, 457], 3, 125.0, -609.6), "haas-vf-3": ([1219, 457], 5, 80.0, -741.7),
            "haas-vf-4": ([1321, 457], 5, 80.0, -741.7)}
    o = size_opts()
    for mid, (size, slots, pitch, top) in want.items():
        b = o[mid]["sim"]["bed"]
        assert (b["size_mm"], b["slots"], b["slot_pitch_mm"], b["nose_top_z_mm"]) == (size, slots, pitch, top), mid
        assert f"haas.co.uk/machines/{mid[5:]}/" in b["source"], mid
        sp = S.spec_for(mid)
        assert sp.bed["size_mm"] == size and sp.model3d == "haas-vf-2" and sp.family == "haas_ngc"
    assert S.spec_for("haas-vf-2").bed["size_mm"] == [914, 356]


def test_the_vf2ss_is_a_side_mount_12k_machine_with_its_own_rapids():
    sp = S.spec_for("haas-vf-2ss")
    tc = sp.tool_changer
    assert (tc["kind"], tc["pockets"], tc["change_s"], tc["chip_to_chip_s"]) == ("side_mount", 30, 1.6, 2.2)
    assert tc["arm_tool_circle_mm"] == 530 and tc["arm_hub_from_spindle_mm"] == [-256, 69]
    assert "super mini mill" in tc["source"].lower()  # the borrowed pocket circle says where it is from
    assert sp.spindle["rpm"] == [0, 12000]
    assert all(sp.axes[a]["max_rate_mm_min"] == 35600.0 for a in "XYZ")
    # its errors keep the VF series' acceptance limits and take its own cutting feed
    assert sp.errors["max_cut_mm_min"]["value"] == 21158
    assert sp.errors["lost_motion_x_um"]["value"] == 5.08


def test_the_simulated_control_answers_as_each_size():
    got = {m: ms(m) for m in SIZES}
    assert got["haas-vf-2"] == MachineSpec()  # the VF-2 is unchanged
    assert (got["haas-vf-1"].model, got["haas-vf-1"].travel_mm) == ("VF-1", (508.0, 406.0, 508.0))
    assert (got["haas-vf-2yt"].model, got["haas-vf-2yt"].travel_mm) == ("VF-2YT", (762.0, 508.0, 508.0))
    assert got["haas-vf-3"].travel_mm == (1016.0, 508.0, 635.0)
    assert got["haas-vf-4"].travel_mm == (1270.0, 508.0, 635.0)
    ss = got["haas-vf-2ss"]
    assert (ss.changer, ss.tool_pockets, ss.tool_to_tool_s, ss.chip_to_chip_s) == ("side_mount", 30, 1.6, 2.2)
    assert (ss.max_rpm, ss.rapid_mm_min, ss.max_cut_mm_min) == (12000.0, 35600.0, 21158.0)
    for m in ("haas-vf-1", "haas-vf-2yt", "haas-vf-3", "haas-vf-4"):
        g = got[m]
        assert (g.changer, g.tool_pockets, g.tool_to_tool_s, g.max_rpm) == ("umbrella", 20, 4.2, 8100.0), m


def test_travel_limits_follow_the_size():
    # G54 X is the middle of X: X-300 is machine -808 on a VF-3 (inside its -1016) but past a VF-2's -762
    prog = "%\nO00004\nG21\nT1 M06\nS1000 M03\nG00 G90 G54 X0 Y0 Z10.\nG01 X-300. F2000.\nM30\n%\n"
    for mid, alarm in (("haas-vf-3", False), ("haas-vf-1", True)):
        m = HaasMachine(ms(mid), clock=Clock(), load_noise_pct=0.0)
        m.load(prog)
        m.cycle_start()
        for _ in range(8000):
            m.clock.t += 0.05
            st = m.state()
            if st["alarms"] or st["execution"] != "ACTIVE":
                break
        assert bool(st["alarms"]) is alarm, (mid, st["alarms"])


def test_the_vf2ss_takes_t30_and_refuses_t31():
    HaasMachine(ms("haas-vf-2ss"), clock=Clock()).load("%\nO00003\nT30 M06\nG00 X1.\nM30\n%\n")
    with pytest.raises(ProgramError, match="328"):
        HaasMachine(ms("haas-vf-2ss"), clock=Clock()).load("%\nO00003\nT31 M06\nG00 X1.\nM30\n%\n")
