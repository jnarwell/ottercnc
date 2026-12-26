"""The Haas VF-2 machine model (docs/machines/PROCESS.md): the preset and its sim block, and the
simulated control behaving as Haas's documents say: umbrella tool changer timing, MDC queries, E
command ranges, modes, E-stop and alarms, overtravel, the A axis option, Setting 143."""
from __future__ import annotations

import json
import socket
from pathlib import Path

import pytest

from controllers import haas_proto as HP
from controllers.haas_model import ALARMS, HaasMachine, MachineSpec, ProgramError, read_program
from controllers.haas_sim import HaasSim, demo_program, mdc_reply

PRESET = Path(__file__).parent / "studioapi" / "library" / "haas-vf-2.json"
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


# ---------------------------------------------------------------- the preset
def test_preset_loads_and_keeps_its_profile():
    d = json.loads(PRESET.read_text())
    p = d["profile"]
    assert p["id"] == "haas-vf-2" and p["kind"] == "mill"
    assert p["params"]["travel_x_mm"]["value"] == 762.0 and p["params"]["spindle_max_rpm"]["value"] == 8100.0
    assert d["configure"]["axes"][0]["key"] == "size"  # the configure block is untouched
    for k in ("accel_x_mm_s2", "accel_z_mm_s2"):  # template replaced by a cited vendor value
        assert p["params"][k]["source"] != "template" and "96-8100" in p["params"][k]["source"]


def test_sim_block_is_valid_and_every_value_has_a_source():
    s = json.loads(PRESET.read_text())["sim"]
    assert s["version"] == 1 and s["model3d"] == "haas-vf-2"
    assert s["drive"]["motors"] == "servo" and {s["drive"][a] for a in "XYZ"} == {"ball_screw"}
    assert s["controller"]["family"] == "haas_ngc" and s["controller"]["source"]
    assert s["spindle"]["rpm"] == [0, 8100] and s["spindle"]["power_w"] == 22400
    tc = s["tool_changer"]
    assert (tc["kind"], tc["pockets"], tc["change_s"], tc["chip_to_chip_s"]) == ("umbrella", 20, 4.2, 4.5)
    r = s["options"]["hrt160"]["rotary"]  # an add-on: --sim-option hrt160
    assert s["rotary"] is None and r["axis"] == "A" and r["option"] == "HRT160" and "haas.co.uk" in r["source"]
    assert r["max_rate_deg_min"] == r["max_dps"] * 60
    for name, e in s["axes"].items():  # axis limits with their sources (a Haas has no $110-$122)
        assert e["source"] and e["kind"] in KINDS and "unit" in e, name
    assert s["bed"]["kind"] == "t_slot_table" and s["bed"]["size_mm"] == [914, 356] and s["bed"]["slot_pitch_mm"] == 125.0
    for name, e in s["errors"].items():
        assert e["source"] and e["kind"] in KINDS, name
        assert "unit" in e, name


# ---------------------------------------------------------------- the umbrella tool changer
def test_tool_change_takes_the_published_time_and_counts():
    m = HaasMachine(clock=Clock(), load_noise_pct=0.0)
    m.load(*demo_program())
    tc = [mo for mo in m._program[1] if mo.tc]
    assert [x.tc for x in tc] == [(0, 1), (1, 5)]
    # first change from an empty spindle (spindle off): tool-to-tool 4.2 s; the second follows a
    # running spindle (M05 is before it in the program, so it is also 4.2 s)
    assert [x.dwell_s for x in tc] == [pytest.approx(4.2), pytest.approx(4.2)]
    before = int(mdc_reply(m, "?Q200").split(",")[1])
    m.cycle_start()
    st = run_until(m, lambda s: s["changer"]["phase"] == "index")
    assert st["rpm"] == 0.0 and st["machine"][2] == pytest.approx(0.0)  # Z at the change position, spindle stopped
    run_until(m, lambda s: s["execution"] != "ACTIVE")
    assert int(mdc_reply(m, "?Q200").split(",")[1]) == before + 2
    assert mdc_reply(m, "?Q201") == "USING TOOL, 5"


def test_chip_to_chip_when_the_spindle_is_still_on():
    prog = "%\nO00002\nG21\nT1 M06\nS3000 M03\nG00 G90 G54 X0 Y0 Z10.\nG01 X5. F500.\nT2 M06\nS3000 M03\nG01 X10. F500.\nM30\n%\n"
    _, mo = read_program(prog)
    m = HaasMachine(clock=Clock())
    m.load(prog)
    assert [x.dwell_s for x in m._program[1] if x.tc] == [pytest.approx(4.2), pytest.approx(4.5)]
    assert mo


def test_carousel_turns_the_short_way():
    m = HaasMachine(clock=Clock())
    m.carousel = 1
    mid = m._changer_at((1, 20), 0.30 + 0.20)  # halfway through the index phase
    assert mid["phase"] == "index"
    assert mid["pocket"] == pytest.approx(20.5)  # 1 -> 20 backwards through 0.5, not forwards through 10
    assert m._changer_at((3, 7), 0.10)["phase"] == "slide_in"
    assert m._changer_at((3, 7), 0.99)["phase"] == "slide_out"


def test_a_tool_beyond_the_pockets_is_alarm_328():
    with pytest.raises(ProgramError, match="328"):
        read_program("%\nO00003\nT21 M06\nG00 X1.\nM30\n%\n", pockets=20)


# ---------------------------------------------------------------- MDC
def test_mdc_counters_and_timers_follow_table_t9_1():
    m = HaasMachine(clock=Clock())
    m.load(*demo_program())
    assert mdc_reply(m, "?Q300").startswith("P.O. TIME, 01234:")
    assert mdc_reply(m, "?Q301").startswith("C.S. TIME, 00456:")
    assert mdc_reply(m, "?Q303") == "LAST CYCLE, 000:00:00"
    m.cycle_start()
    m.clock.t += 5
    assert mdc_reply(m, "?Q403").endswith("STATUS, BUSY")
    run_until(m, lambda s: s["execution"] == "PROGRAM_COMPLETED")
    last = mdc_reply(m, "?Q303")
    assert last != "LAST CYCLE, 000:00:00" and mdc_reply(m, "?Q402") == "M30 #1, 1" and mdc_reply(m, "?Q403") == "M30 #2, 1"
    assert HP.parse_macro(HP.parse(mdc_reply(m, "?Q600 3901"))) == 1


def test_e_commands_write_only_the_documented_ranges():
    m = HaasMachine(clock=Clock(), spec=MachineSpec(probe="WIPS"))
    m.load(*demo_program())
    assert mdc_reply(m, "E100 2.5") == "!" and mdc_reply(m, "?Q600 10100").endswith("2.500000")  # #100 is #10100
    assert mdc_reply(m, "?E2001 4.0") == "!" and m.tools[1]["length_mm"] == pytest.approx(101.6)  # inches
    assert mdc_reply(m, "?E200 1") == "?"  # #200-499 are not writable
    assert mdc_reply(m, "?E555 1") == "?"  # probe calibration, refused with a probe fitted
    assert mdc_reply(m, "?E5221 0") == "?"  # work offsets are not in the E list
    assert HaasMachine(clock=Clock()).writable(555)  # without a probe, #550-580 are general purpose


def test_macro_variables_for_probing_and_offsets():
    m = HaasMachine(clock=Clock(), units="mm")
    m.load(*demo_program())
    m.probe_hit((12.5, -3.25, -7.0))
    assert [m.read_var(v) for v in (5061, 5062, 5063)] == [12.5, -3.25, -7.0]
    assert m.read_var(5201) == 0.0 and m.read_var(14001) == 0.0 and m.read_var(15961) == 0.0  # G52, G154 P1, P99
    assert m.read_var(1601) == 3.0  # T1 flutes
    assert m.read_var(32014) == 1234567.0
    assert m.read_var(20143) == 5051.0  # Setting 143


def test_modes_and_mtconnect_mode():
    m = HaasMachine(clock=Clock())
    m.load(*demo_program())
    m.set_mode("MDI")
    assert mdc_reply(m, "?Q104") == "MODE, MDI" and mdc_reply(m, "?Q104", style="manual") == "MODE, (MDI)"
    with pytest.raises(ProgramError, match="MEM"):
        m.cycle_start()
    with pytest.raises(ValueError):
        m.set_mode("AUTO")


def test_estop_raises_107_and_102_and_reset_clears_one_at_a_time():
    m = HaasMachine(clock=Clock())
    m.load(*demo_program())
    m.cycle_start()
    m.clock.t += 2
    m.press_estop()
    st = m.state()
    assert [a["code"] for a in st["alarms"]] == [107, 102] and st["estop"] and st["execution"] == "STOPPED"
    m.reset()
    assert [a["code"] for a in m.state()["alarms"]] == [107]  # E-stop still pressed
    m.release_estop()
    m.reset()
    assert m.state()["alarms"] == []
    assert ALARMS[103] == "X SERVO ERROR TOO LARGE"


def test_overtravel_stops_with_316():
    prog = "%\nO00004\nG21\nT1 M06\nS1000 M03\nG00 G90 G54 X0 Y0 Z10.\nG01 X-500. F2000.\nM30\n%\n"
    m = HaasMachine(clock=Clock())
    m.load(prog)
    m.cycle_start()
    st = run_until(m, lambda s: s["alarms"])
    assert st["alarms"][0]["code"] == 316 and st["execution"] == "STOPPED"


def test_a_axis_needs_the_rotary_and_obeys_its_rate():
    prog = "%\nO00005\nG21\nT1 M06\nS1000 M03\nG00 G90 G54 X0 Y0 Z10. A0.\nG00 A260.\nM30\n%\n"
    with pytest.raises(ProgramError, match="336"):
        HaasMachine(clock=Clock()).load(prog)
    m = HaasMachine(clock=Clock(), spec=MachineSpec(rotary="HRT160"), units="mm")
    m.load(prog)
    spin = [p for p in m._plan if p[1].ab == 260.0 and p[1].aa == 0.0][0]
    i = m._plan.index(spin)
    end = m._plan[i + 1][0] if i + 1 < len(m._plan) else m._total
    assert end - spin[0] == pytest.approx(2.0)  # 260 deg at 130 deg/s [HRT160]
    m.cycle_start()
    st = run_until(m, lambda s: s["execution"] == "PROGRAM_COMPLETED")
    assert st["a"] == 260.0 and m.read_var(5024) == 260.0


def test_lost_motion_shows_in_the_actual_position():
    m = HaasMachine(clock=Clock(), spec=MachineSpec(lost_motion_um=(5.08, 5.08, 0.0)))
    m.load(*demo_program())
    m.cycle_start()
    st = run_until(m, lambda s: s["execution"] == "ACTIVE" and s["cut"] is not None)
    assert st["actual"][0] == pytest.approx(st["machine"][0] - 0.00254, abs=1e-4)  # moving +X: 2.54 um behind


# ---------------------------------------------------------------- Setting 143 and the servers
def test_setting_143_follows_the_mdc_server():
    s = HaasSim(HaasMachine(clock=Clock()), mtc_port=0, mdc_port=0)
    try:
        assert s.machine.settings[143] == s.mdc_port
        s.set_services(mdc=False)
        assert s.machine.settings[143] == 0
        s.set_services(mdc=True)
        assert s.machine.settings[143] == s.mdc_port
        with socket.create_connection(("127.0.0.1", s.mdc_port), timeout=3) as c:
            c.sendall(b"?Q200\r\n")
            assert c.makefile("rb").readline().startswith(b">TOOL CHANGES, ")
    finally:
        s.close()


def test_mtconnect_shows_estop_and_options():
    import urllib.request
    s = HaasSim(HaasMachine(spec=MachineSpec(rotary="HRT160"), clock=Clock()), mtc_port=0, mdc_port=0)
    try:
        s.machine.press_estop()
        cur = urllib.request.urlopen(f"http://127.0.0.1:{s.mtc_port}/current").read().decode()
        assert ">TRIGGERED<" in cur and 'name="FourthAxis"' in cur and ">107     EMERGENCY STOP<" in cur
    finally:
        s.close()
