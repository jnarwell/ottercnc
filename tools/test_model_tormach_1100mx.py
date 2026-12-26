"""Tormach 1100MX in the simulator (docs/machines/PROCESS.md): the preset loads, its sim block is
valid and sourced, and the PathPilot-style LinuxCNC simulator (controllers/sim_linuxcnc.py)
behaves as UM10586 describes, end to end through studio-bridge and Studio's LinuxCNC adapter."""
import copy
import json
import math
import time

import pytest

from controllers import sim_linuxcnc as S
from controllers.linuxcnc import BridgeClient, LinuxCNCController
from learn import profile as P
from studioapi import profiles as PR

PRESET = PR.LIBRARY / "tormach-1100mx.json"
DOC = json.loads(PRESET.read_text())
SIM = DOC["sim"]
IN = 25.4


# ---------------------------------------------------------------- the preset and its sim block
def test_preset_loads_and_keeps_its_profile():
    prof = P.validate_profile(copy.deepcopy(DOC["profile"]))
    assert prof["id"] == "tormach-1100mx" and prof["kind"] == "mill"
    assert prof["params"]["travel_x_mm"]["value"] == 457.0  # an existing value, unchanged


def test_sim_block_has_the_contract_fields():
    assert SIM["version"] == 1 and SIM["model3d"] == "tormach-1100mx"
    assert set(SIM) >= {"drive", "controller", "spindle", "tool_changer", "rotary", "bed", "errors", "options"}
    assert SIM["tool_changer"] is None and SIM["rotary"] is None  # the ATC and the rotary tables are add-ons
    for a in "XYZ":
        assert SIM["drive"][a] in ("belt", "lead_screw", "ball_screw", "rack_pinion")
    assert SIM["drive"]["motors"] in ("stepper_open", "stepper_closed", "servo")
    assert SIM["controller"]["family"] == "linuxcnc"
    assert SIM["spindle"]["kind"] == "spindle" and SIM["spindle"]["rpm"] == [70, 10000]
    tc = SIM["options"]["atc"]["tool_changer"]
    assert tc["kind"] == "umbrella" and tc["pockets"] == 12
    assert SIM["options"]["rotary-8in"]["rotary"]["axis"] == SIM["options"]["microarc-4"]["rotary"]["axis"] == "A"
    assert SIM["bed"]["kind"] == "t_slot_table" and SIM["bed"]["size_mm"] == [864, 241]


def test_every_number_carries_a_source():
    for k, e in SIM["errors"].items():
        assert e["kind"] in ("vendor", "paper", "measured_public", "typical"), k
        assert "https://" in e["source"], k
        assert isinstance(e["value"], (int, float)), k
    for k in ("controller", "spindle", "bed"):
        assert "https://" in SIM[k]["source"], k
    for name, o in SIM["options"].items():
        for part in o.values():
            assert "https://" in part["source"], name


def test_unpublished_values_are_left_out_not_invented():
    assert SIM["options"]["atc"]["tool_changer"]["change_s"] is None
    assert SIM["options"]["rotary-8in"]["rotary"]["max_vel_deg_s"] is None
    assert "ferror_limit_mm" not in SIM["errors"] and "servo_lag_s" not in SIM["errors"]


def test_unit_conversions_in_the_block():
    e = SIM["errors"]
    assert math.isclose(e["pitch_error_x_um_per_m"]["value"], 0.0006 * IN / 0.3048 * 1000, rel_tol=1e-3)
    assert math.isclose(e["positional_accuracy_um_per_m"]["value"], 0.0013 * IN / 0.3048 * 1000, rel_tol=1e-3)
    st = SIM["controller"]["settings"]
    assert math.isclose(st["max_velocity_x_in_s"], 300 / 60) and math.isclose(st["max_velocity_z_in_s"], 230 / 60, rel_tol=1e-4)
    pr = DOC["profile"]["params"]
    assert math.isclose(pr["accel_x_mm_s2"]["value"], 30 * IN) and math.isclose(pr["accel_z_mm_s2"]["value"], 19.1 * IN)


# ---------------------------------------------------------------- the spec and the config
def test_spec_from_the_preset():
    s = S.PathPilotSpec.from_preset()
    assert s.axes == "XYZA" and s.pockets == 12
    assert s.travel_in == (18.0, 11.0, 16.25)
    assert s.accel_in_s2 == (30.0, 30.0, 19.1)
    assert set(s.assumptions) >= {"servo.c_v_s", "tool_changer.tray_s", "rotary.max_vel_deg_s"}
    bare = S.PathPilotSpec.from_preset(atc=False, rotary=False)
    assert bare.axes == "XYZ" and bare.pockets is None and "tool_changer.tray_s" not in bare.assumptions


def test_config_is_a_pathpilot_style_sim(tmp_path):
    from studio_bridge.ini import Ini
    from studio_bridge.machine import describe
    ini = S.write_config(S.PathPilotSpec.from_preset(), tmp_path / "tormach-pathpilot")
    m = describe(Ini.read(str(ini)))
    assert m["deployment"]["kind"] == "pathpilot" and m["mode"]["kind"] == "sim"
    assert m["units"]["machine"] == "inch" and m["kinematics"]["coordinates"] == "XYZA"
    assert math.isclose(m["axes"]["X"]["min_limit"], -457.2) and math.isclose(m["axes"]["Z"]["max_velocity"], 230 / 60 * IN, rel_tol=1e-5)
    assert len(m["tool_table"]["tools"]) == 12


def test_forbidden_ports_are_refused():
    for p in S.FORBIDDEN_PORTS:
        with pytest.raises(ValueError):
            S.LinuxCNCSim(port=p)


# ---------------------------------------------------------------- the world, on a fake clock
class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def _world(tmp_path, **kw):
    spec = S.PathPilotSpec.from_preset(**kw)
    ini = S.write_config(spec, tmp_path / "tormach-pathpilot")
    clk = Clock()
    w = S.PathPilotWorld(str(ini), spec, clock=clk)
    w.power_on_and_home()
    w.task_mode = S.FL.MODE_MDI
    return w, clk


def _run(w, clk, until, dt=0.001, limit=60.0):
    t_end = clk.t + limit
    while not until() and clk.t < t_end:
        clk.t += dt
        w.advance()
    return clk.t


def test_acceleration_limits_a_short_move(tmp_path):
    w, clk = _world(tmp_path)
    assert w.parse_line("G20 G1 X-1 F300", 1) is None
    w.interp_state = S.FL.INTERP_READING
    t = _run(w, clk, lambda: not w.queue)
    # 1 in at 30 in/s^2 cannot reach 5 in/s: triangle, t = 2 sqrt(d / a)
    assert math.isclose(t, 2 * math.sqrt(1 / 30), rel_tol=0.03), t
    assert math.isclose(w.pos["X"], -1.0, abs_tol=1e-9)


def test_servo_ferror_follows_velocity_and_a_is_open_loop(tmp_path):
    w, clk = _world(tmp_path)
    w.parse_line("G20 G1 X-6 A90 F200", 1)
    w.interp_state = S.FL.INTERP_READING
    _run(w, clk, lambda: clk.t > 0.6)
    v = w.vel["X"]
    assert v < 0 and math.isclose(w.ferror[0], 0.0004 * v - 0.0006 / IN, rel_tol=1e-6)
    assert w.ferror[3] == 0.0


def test_atc_tool_change_goes_to_tc_z_and_loads_the_tool(tmp_path):
    w, clk = _world(tmp_path)
    w.parse_line("G20 G0 Z-5", 1)
    w.interp_state = S.FL.INTERP_READING
    _run(w, clk, lambda: not w.queue)
    w.parse_line("T5 M6 G43 H5", 2)
    w.interp_state = S.FL.INTERP_READING
    seen = []
    _run(w, clk, lambda: (seen.append(w.hal[S.ATC_PINS["atc_tray_in"]]) or not w.queue))
    assert w.tool_in_spindle == 5 and w.pos["Z"] == 0.0 and w.tool_changes == 1
    assert w.hal[S.ATC_PINS["atc_pocket"]] == 5.0 and max(seen) == 1.0
    assert not w.paused


def test_tool_not_in_the_carousel_asks_the_operator(tmp_path):
    w, clk = _world(tmp_path)
    w.spindle.update(speed=3000, direction=1, enabled=1)
    w.parse_line("T40 M6", 1)
    w.interp_state = S.FL.INTERP_READING
    _run(w, clk, lambda: w.paused, limit=1)
    assert w.paused and w.spindle["direction"] == 0  # stops the spindle, pauses
    assert w.hal[S.ATC_PINS["tool_change_request"]] == 1.0
    assert any("T40" in text for _, text in w.errors)
    w.paused, w.interp_state = False, S.FL.INTERP_READING  # Cycle Start (AUTO_RESUME)
    _run(w, clk, lambda: not w.queue, limit=1)
    assert w.tool_in_spindle == 40 and w.hal[S.ATC_PINS["tool_change_request"]] == 0.0


def test_no_atc_every_m6_is_manual_and_m61_sets_the_tool(tmp_path):
    w, clk = _world(tmp_path, atc=False)
    w.parse_line("T2 M6", 1)
    w.interp_state = S.FL.INTERP_READING
    _run(w, clk, lambda: w.paused, limit=1)
    assert w.paused and w.pos["Z"] == 0.0
    w.stop_motion()
    assert w.parse_line("M61 Q7", 2) is None and w.tool_in_spindle == 7
    assert "Q" in w.parse_line("M61", 3)


def test_g43_applies_the_tool_length(tmp_path):
    spec = S.PathPilotSpec.from_preset()
    spec.tools = [{"tool": 1, "pocket": 1, "z_in": 2.5}]
    ini = S.write_config(spec, tmp_path / "tormach-pathpilot")
    w = S.PathPilotWorld(str(ini), spec, clock=Clock())
    w.parse_line("M61 Q1", 1)
    w.parse_line("G43 H1", 2)
    assert math.isclose(w.tool_offset["Z"], 2.5)
    w.parse_line("G49", 3)
    assert w.tool_offset["Z"] == 0.0


# ---------------------------------------------------------------- end to end through the bridge
@pytest.fixture
def sim(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_BRIDGE_HOME", str(tmp_path / "bridge-home"))
    s = S.LinuxCNCSim.from_preset(port=0, root=tmp_path)  # tests take a free port; the CLI default is 8886
    yield s
    s.close()


def _client(sim):
    c = BridgeClient("127.0.0.1", sim.port, sim.token(), level="full").start()
    assert c.wait_up(5)
    return c


def _frame(c):
    return c.wait_frame(after=time.monotonic(), timeout=3)


def test_studio_adapter_sees_a_pathpilot_mill(sim):
    c = _client(sim)
    try:
        ctl = LinuxCNCController(c)
        assert ctl.deployment.name == "pathpilot" and c.level == "full"
        assert ctl.caps.axes == ("X", "Y", "Z", "A") and ctl.caps.extras["mode"] == "sim"
        assert set(S.ATC_PINS) <= set(_frame(c)["hal"])
    finally:
        c.close()


def test_mdi_move_atc_change_and_manual_change_over_the_wire(sim):
    c = _client(sim)
    try:
        ctl = LinuxCNCController(c)
        ctl.send("G21 G90 G1 X-100 Y-50 F3000")
        end = time.monotonic() + 10
        while time.monotonic() < end:
            f = _frame(c)
            if f["state"] == "idle" and abs(f["pos"]["cmd"]["X"] + 100) < 1e-3:
                break
        assert abs(f["pos"]["cmd"]["Y"] + 50) < 1e-3
        ctl.send("G21 T3 M6")
        end = time.monotonic() + 5
        while time.monotonic() < end and _frame(c)["tool"] != 3:
            pass
        assert _frame(c)["tool"] == 3
        ctl.send("G21 T30 M6")  # not in the 12-pocket carousel
        end = time.monotonic() + 3
        while time.monotonic() < end:  # the bridge reads HAL pins at most twice a second
            f = _frame(c)
            if f["state"] == "paused" and f["hal"].get("tool_change_request") == 1.0:
                break
        assert f["state"] == "paused" and f["hal"]["tool_change_request"] == 1.0
        ctl.realtime("cycle_start")
        end = time.monotonic() + 3
        while time.monotonic() < end and _frame(c)["tool"] != 30:
            pass
        assert _frame(c)["tool"] == 30
    finally:
        c.close()
