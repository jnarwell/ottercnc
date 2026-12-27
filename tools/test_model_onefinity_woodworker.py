"""Onefinity original series (Woodworker X-35 and its sizes): the preset and its sim block against
the controller's own defaults (OneFinityCNC/onefinity-firmware v1.6.6), and the controller simulator
(controllers/sim_bbctrl.py) against what that source says the control does."""
import json
import math
import socket
import base64
import os
import time
import urllib.request

import pytest

from controllers import sim_bbctrl as B
from simmachine import controllers as C
from simmachine import spec as S
from studioapi import profiles as PR

ID = "onefinity-woodworker"
PRESET = json.loads((PR.LIBRARY / f"{ID}.json").read_text())
SIM = PRESET["sim"]
FW = "https://github.com/OneFinityCNC/onefinity-firmware"


# ---------------------------------------------------------------- the preset and its sim block
def test_short_name_and_model():
    assert PR.SHORT_NAMES[ID] == ("Onefinity Woodworker", "Original series")
    assert SIM["version"] == 1 and SIM["model3d"] == ID


def test_sizes_are_the_controllers_own_reset_choices():
    sizes = {o["value"]: o for o in PRESET["configure"]["axes"][0]["options"]}
    want = {"machinist-x35": (410, 410), "woodworker-x35": (816, 816), "woodworker-x50": (816, 816),
            "journeyman-x50": (1220, 816), "foreman-pro": (1220, 1225)}
    assert {k: tuple(v["footprint_mm"]) for k, v in sizes.items()} == want
    for o in sizes.values():
        assert o["id"].startswith("onefinity-") and FW in o["params"]["travel_x_mm"]["source"]
        assert "travel_z_mm" not in o["params"]  # Z comes from the slider (sim.axes / the z20 option)
    # the X-50 rails carry a 16 mm lead on X; the Foreman Pro on X and Y
    assert sizes["woodworker-x50"]["params"]["steps_per_mm_x"]["value"] == 200.0
    assert sizes["journeyman-x50"]["params"]["steps_per_mm_x"]["value"] == 200.0
    assert sizes["foreman-pro"]["params"]["steps_per_mm_y"]["value"] == 200.0
    assert "steps_per_mm_x" not in sizes["woodworker-x35"]["params"]


def test_axes_follow_the_firmware_defaults():
    p = PRESET["profile"]["params"]
    assert p["steps_per_mm_x"]["value"] == p["steps_per_mm_y"]["value"] == 200 * 16 / 10
    assert p["steps_per_mm_z"]["value"] == 200 * 16 / 4
    assert p["max_rate_x_mm_min"]["value"] == 10000.0 and p["max_rate_z_mm_min"]["value"] == 3000.0
    assert p["travel_z_mm"]["value"] == 133.0
    # the trapezoid equivalent of a jerk-limited ramp to full speed: sqrt(v j) / 2
    v, j = 10000 / 60, 1000e6 / 216000
    assert p["accel_x_mm_s2"]["value"] == pytest.approx(math.sqrt(v * j) / 2, abs=0.1)
    for k in ("travel_x_mm", "steps_per_mm_x", "max_rate_x_mm_min", "accel_x_mm_s2"):
        assert FW in p[k]["source"] and p[k]["confidence"] == "estimated"


def test_sim_block_controller_is_bbctrl_with_its_settings():
    c = SIM["controller"]
    assert c["family"] == "bbctrl" and c["simulator"] == "controllers/sim_bbctrl.py"
    st = c["settings"]
    assert st["homing_mode"] == {"X": "stall-min", "Y": "stall-min", "Z": "stall-max"}
    assert st["max_jerk_km_min3"] == {"X": 1000.0, "Y": 1000.0, "Z": 1000.0}
    assert st["max_accel_km_min2"]["X"] == 750.0 and st["junction_accel_mm_min2"] == 200000.0
    assert st["mpos_offset_mm"] == [816.0, 816.0, 0.0]
    assert c["rx_buffer"] is None and c["planner_blocks"] is None
    assert FW in c["source"]


def test_sim_block_parts_sourced_or_absent():
    assert SIM["tool_changer"] is None and SIM["rotary"] is None
    for k in ("spindle", "bed", "drive"):
        assert "https://" in SIM[k]["source"], k
    assert SIM["errors"] == {} and SIM["missing"]
    assert set(SIM["assumptions"]) == set(B.SIM_ASSUMPTIONS)
    assert "https://" in SIM["options"]["a-axis"]["rotary"]["source"]


def test_spec_for_every_size_and_the_z20_slider():
    sp = S.spec_for("onefinity-journeyman")
    assert sp.travel == {"X": 1220.0, "Y": 816.0, "Z": 133.0} and sp.axes["X"]["steps_per_mm"] == 200.0
    z20 = S.spec_for(ID, options=["z20"])
    assert z20.travel["Z"] == 160.0 and z20.axes["Z"]["steps_per_mm"] == 320.0
    assert z20.axes["Z"]["max_rate_mm_min"] == 7000.0
    fm = S.spec_for("onefinity-foreman", options=["z20"])
    assert fm.travel == {"X": 1220.0, "Y": 1225.0, "Z": 160.0}


def test_registry_runs_the_network_control_beside_a_stand_in():
    d = C.describe(S.spec_for(ID))
    assert d["family"] == "bbctrl" and d["controller_sim"] == "stand-in" and d["network"] == "controllers/sim_bbctrl.py"
    assert "network control" in d["stand_in_why"]


# ---------------------------------------------------------------- the controller simulator
class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t

    def run(self, sim, seconds: float, step: float = 0.02) -> dict:
        end = self.t + seconds
        st = sim.status()
        while self.t < end:
            self.t += step
            st = sim.status()
        return st


@pytest.fixture
def rig():
    clk = Clock()
    sim = B.BbctrlSim(B.config_from_preset(ID), clock=clk)
    return sim, clk


def homed(rig):
    sim, clk = rig
    sim.home()
    clk.run(sim, 120, step=0.05)
    assert all(sim.status()["homed"].values()), sim.log
    return sim, clk


def test_config_from_spec_keeps_the_controllers_units():
    cfg = B.config_from_preset(ID)
    x, z = cfg.motors["x"], cfg.motors["z"]
    assert x.travel_per_rev == pytest.approx(10.0) and z.travel_per_rev == pytest.approx(4.0)
    assert (x.max_velocity, x.max_accel, x.max_jerk) == (10.0, 750.0, 1000.0)
    assert (z.min_soft_limit, z.max_soft_limit, z.homing_mode) == (-133.0, 0.0, "stall-max")
    assert (x.min_soft_limit, x.max_soft_limit) == (0.0, 816.0)
    assert B.config_from_preset("onefinity-journeyman").motors["x"].travel_per_rev == pytest.approx(16.0)


def test_scurve_covers_the_distance_and_respects_jerk():
    ph = B.scurve(500.0, 166.67, 208333.0, 4629.6)
    s, v = B.run_phases(ph, B.duration(ph))
    assert s == pytest.approx(500.0, abs=1e-6) and v == pytest.approx(0.0, abs=1e-6)
    assert all(abs(j) <= 4629.6 + 1e-9 for _, j in ph)
    short = B.scurve(2.0, 166.67, 208333.0, 4629.6)  # too short to reach full speed
    assert B.run_phases(short, B.duration(short))[0] == pytest.approx(2.0, abs=1e-6)


def test_a_600_mm_rapid_takes_the_jerk_limited_time(rig):
    sim, clk = homed(rig)
    sim.mdi("G0 X600")
    t0 = clk.t
    while sim.status()["cycle"] != "idle":
        clk.t += 0.005
    took = clk.t - t0
    # 166.7 mm/s is reached in 2 sqrt(v/j) = 0.379 s over 31.6 mm; the rest of the 600 mm at 166.7 mm/s
    v, j = 10000 / 60, 1000e6 / 216000
    ta = 2 * math.sqrt(v / j)
    want = 2 * ta + (600 - 2 * v * ta / 2) / v
    assert took == pytest.approx(want, abs=0.02)


def test_homing_order_z_x_y_and_positions(rig):
    sim, clk = rig
    sim.home()
    order = []
    for _ in range(4000):
        clk.t += 0.05
        sim.status()
        for a in "zxy":
            if sim.homed(a) and a not in order:
                order.append(a)
        if len(order) == 3:
            break
    assert order == ["z", "x", "y"]
    st = sim.status()
    assert st["mpos"] == [0.0, 0.0, 0.0] and st["cycle"] == "idle" and st["state"] == "READY"


def test_unhomed_start_runs_and_soft_limits_apply_only_once_homed(rig):
    sim, clk = rig
    sim.upload("far.nc", "G21 G90\nG0 X900\n")
    assert sim.start()  # Mach.start needs a selected file, not homing
    clk.run(sim, 30)
    assert sim.status()["mpos"][0] == pytest.approx(900.0)
    homed(rig)
    sim.upload("far.nc", "G21 G90\nG0 X900\n")
    sim.start()
    clk.run(sim, 5)
    assert sim.log[-1]["msg"] == "X axis position 900mm is greater than maximum soft limit 816mm"
    assert sim.status()["mpos"][0] == 0.0 and sim.status()["cycle"] == "idle"


def test_start_needs_a_selected_file(rig):
    sim, _ = rig
    assert not sim.start()


def test_stall_homing_that_finds_nothing_estops(rig):
    sim, clk = rig
    sim.stall_miss.add("x")
    sim.home()
    clk.run(sim, 60, step=0.05)
    assert any(r["msg"] == "Switch not found" for r in sim.log)
    assert sim.status()["state"] == "ESTOPPED"


def test_an_axis_without_soft_range_cannot_be_homed(rig):
    sim, clk = rig
    sim.cfg.motors["y"].max_soft_limit = 0.5
    sim.home("y")
    assert sim.log[-1]["msg"] == "Cannot home Y axis: max-soft-limit must be at least 1mm greater than min-soft-limit"
    assert sim.status()["cycle"] == "idle"


def test_estop_unhomes_and_zeroes_and_clear_returns_ready(rig):
    sim, clk = homed(rig)
    sim.mdi("G0 X300 Y200")
    clk.run(sim, 0.5)
    sim.estop()
    st = sim.status()
    assert st["state"] == "ESTOPPED" and not any(st["homed"].values()) and st["mpos"] == [0.0, 0.0, 0.0]
    sim.mdi("G0 X10")
    assert sim.status()["cycle"] == "idle"  # nothing runs in e-stop
    sim.clear()
    assert sim.status()["state"] == "READY"


def test_pause_decelerates_then_unpause_finishes(rig):
    sim, clk = homed(rig)
    sim.upload("long.nc", "G1 X700 F6000\n")
    sim.start()
    clk.run(sim, 2.0)
    x0 = sim.status()["mpos"][0]
    sim.pause()
    st = clk.run(sim, 1.0)
    assert st["state"] == "HOLDING" and st["pr"] == "User pause"
    assert x0 < st["mpos"][0] < 700
    sim.unpause()
    st = clk.run(sim, 15)
    assert st["cycle"] == "idle" and st["mpos"][0] == pytest.approx(700.0)


def test_stop_ends_the_program(rig):
    sim, clk = homed(rig)
    sim.upload("two.nc", "G1 X400 F3000\nG1 Y400\n")
    sim.start()
    clk.run(sim, 1.0)
    sim.stop()
    st = clk.run(sim, 2.0)
    assert st["cycle"] == "idle" and st["state"] == "READY" and st["mpos"][1] == 0.0 and st["line"] == 0


def test_m0_pauses_with_its_message_and_unpause_continues(rig):
    sim, clk = homed(rig)
    sim.upload("m0.nc", "G0 X10\nM0 (MSG, flip the part)\nG0 X20\n")
    sim.start()
    st = clk.run(sim, 2)
    assert st["pr"] == "Program pause" and sim.vars["messages"][-1]["text"] == "flip the part"
    sim.unpause()
    assert clk.run(sim, 2)["mpos"][0] == pytest.approx(20.0)


def test_m6_runs_onefinitys_tool_change_and_probe(rig):
    sim, clk = homed(rig)
    # work Z zero on the stock top at machine Z -112 (a rough zero); the 15.4 mm probe block on the
    # stock really sits on -110, so the probe touches at -110 + 15.4; the macro probes to work Z -10
    sim.probe_contact_z = -110.0 + 15.4
    sim.upload("tc.nc", "G0 X100 Y100\nG0 Z-112\nG10 L20 P1 Z0\nG0 Z32\nT2 M6\nG0 X150\n")
    sim.start()
    st = clk.run(sim, 5)
    assert st["pr"] == "Program pause" and sim.vars["messages"][-1]["text"] == B.TC_MSG_ATTACH and st["tool"] == 2
    sim.unpause()
    st = clk.run(sim, 60)
    assert st["pr"] == "Program pause" and sim.vars["messages"][-1]["text"] == B.TC_MSG_REMOVE
    # touched at -94.6, G92 Z15.4 there (work zero now -110), then G0 Z30 (work): machine Z -80
    assert st["mpos"][2] == pytest.approx(-80.0, abs=1e-3) and st["wpos"][2] == pytest.approx(30.0, abs=1e-3)
    sim.unpause()
    st = clk.run(sim, 5)
    assert st["cycle"] == "idle" and st["mpos"][0] == pytest.approx(150.0)


def test_probe_that_misses_estops(rig):
    sim, clk = homed(rig)
    sim.mdi("G38.2 Z-20 F100")
    clk.run(sim, 30)
    assert any(r["msg"] == "Switch not found" for r in sim.log) and sim.status()["state"] == "ESTOPPED"


def test_feed_override_is_stored_not_applied_and_speed_override_scales(rig):
    sim, clk = homed(rig)
    sim.override_feed(0.5)
    sim.mdi("G1 X100 F6000")
    t0 = clk.t
    while sim.status()["cycle"] != "idle":
        clk.t += 0.005
    full = clk.t - t0
    sim.override_feed(1.0)
    sim.mdi("G1 X0 F6000")
    t0 = clk.t
    while sim.status()["cycle"] != "idle":
        clk.t += 0.005
    assert full == pytest.approx(clk.t - t0, abs=0.01) and sim.vars["fo"] == 1000
    sim.mdi("M3 S20000")
    clk.run(sim, 0.1)
    sim.override_speed(0.5)
    assert sim.status()["spindle_rpm"] == 10000.0
    sim.mdi("S30000")
    clk.run(sim, 0.1)
    assert sim.status()["spindle_rpm"] == 12000.0  # max-spin 24000, then the override


def test_unknown_codes_warn_and_the_program_goes_on(rig):
    sim, clk = homed(rig)
    sim.upload("w.nc", "G41 D1\nG0 X5\nM98 P1\nG0 X6\n")
    sim.start()
    clk.run(sim, 3)
    msgs = [r["msg"] for r in sim.log if r["level"] == "warning"]
    assert "Cutter radius compensation not implemented" in msgs and "Not implemented: M98" in msgs
    assert sim.status()["mpos"][0] == pytest.approx(6.0)


def test_jog_runs_at_a_fraction_of_max_velocity_and_stops_at_the_soft_limit(rig):
    sim, clk = homed(rig)
    sim.jog({"x": 0.5})
    assert sim.status()["state"] == "JOGGING"
    clk.run(sim, 1.0)
    assert sim.cfg.motors["x"].v * 0.5 == pytest.approx(sim.jog_v["x"])
    sim.jog({"x": -1.0})
    clk.run(sim, 3.0)
    st = sim.status()
    assert st["mpos"][0] == pytest.approx(0.0, abs=1e-6)
    sim.jog({"x": 0})
    assert clk.run(sim, 1.0)["state"] == "READY"


def test_arc_and_inch_and_work_offsets(rig):
    sim, clk = homed(rig)
    sim.upload("arc.nc", "G21 G90\nG0 X100 Y100\nG10 L20 P1 X0 Y0\nG2 X20 Y0 I10 J0 F1200\nG20\nG0 X1\n")
    sim.start()
    st = clk.run(sim, 20)
    assert st["cycle"] == "idle", sim.log
    assert st["mpos"][:2] == [pytest.approx(125.4), pytest.approx(100.0)]
    assert st["wpos"][0] == pytest.approx(25.4)


def test_frames_convert():
    assert B.to_otter((0.0, 0.0, 0.0)) == (-816.0, -816.0, 0.0)
    assert B.from_otter(B.to_otter((12.0, 400.0, -30.0))) == (12.0, 400.0, -30.0)


# ---------------------------------------------------------------- the network server, real clock
def _put(base, path, body=b"", js=None):
    data = json.dumps(js).encode() if js is not None else body
    req = urllib.request.Request(base + path, data=data, method="PUT")
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.loads(r.read())


def _ws_connect(host, port):
    s = socket.create_connection((host, port), timeout=5)
    key = base64.b64encode(os.urandom(16)).decode()
    s.sendall((f"GET /websocket HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
    buf = b""
    while b"\r\n\r\n" not in buf:
        buf += s.recv(1)
    assert b"101" in buf.split(b"\r\n")[0]
    return s


def _ws_send(s, text):
    data = text.encode()
    mask = os.urandom(4)
    s.sendall(bytes([0x81, 0x80 | len(data)]) + mask + bytes(c ^ mask[i % 4] for i, c in enumerate(data)))


def test_server_speaks_the_http_api_and_websocket():
    sp = S.spec_for(ID)
    srv, info = B.serve(sp, [])
    try:
        assert srv.port not in B.FORBIDDEN_PORTS and info["module"] == "controllers/sim_bbctrl.py"
        base = f"http://{srv.host}:{srv.port}/api"
        with urllib.request.urlopen(base + "/config/load", timeout=5) as r:
            cfg = json.loads(r.read())
        assert [m["axis"] for m in cfg["motors"]] == ["X", "Y", "Y", "Z"] and cfg["motors"][0]["max-soft-limit"] == 816.0
        ws = _ws_connect(srv.host, srv.port)
        first = json.loads(B._ws_read(ws)[1])
        assert first["xx"] == "READY" and first["cycle"] == "idle"
        assert _put(base, "/file/job.nc", b"G0 X5\nG0 X7\n") == "ok"
        assert _put(base, "/start") == "ok"
        srv.sim.wait_until_idle(10)
        assert srv.sim.status()["mpos"][0] == pytest.approx(7.0)
        _ws_send(ws, "G0 Y3")
        deadline = time.time() + 10
        seen = {}
        while time.time() < deadline and seen.get("yp") != 3.0:
            op, data = B._ws_read(ws)
            seen.update(json.loads(data))
        assert seen.get("yp") == 3.0
        _put(base, "/estop")
        assert srv.sim.status()["state"] == "ESTOPPED"
        _put(base, "/clear")
        assert srv.sim.status()["state"] == "READY"
        ws.close()
    finally:
        srv.close()


def test_forbidden_ports_refused():
    with pytest.raises(ValueError):
        B.BbctrlServer(B.BbctrlSim(), port=8765)


def test_gserve_starts_the_network_control_beside_the_bench():
    """simmachine.api.start_network labels a control with no pairing code (bbctrl has none)."""
    from types import SimpleNamespace
    from simmachine import api as simapi
    app = SimpleNamespace()
    label = simapi.start_network(app, SimpleNamespace(machine=S.spec_for(ID)), [])
    try:
        assert label.startswith("; simulated control controllers/sim_bbctrl.py on 127.0.0.1:") and "pairing" not in label
        assert app.sim_network["module"] == "controllers/sim_bbctrl.py"
    finally:
        simapi.stop_network(app)


def test_arcs_slow_for_their_radius_when_acceleration_binds():
    """v <= sqrt(a r) on an arc: a half circle of r = 20 mm against a line of the same length. At the
    stock 750 km/min^2 it never binds (the two take the same time); at 1 km/min^2 (277.8 mm/s^2) the
    arc is held to sqrt(277.8 x 20) = 74.5 mm/s where the line reaches F6000 = 100 mm/s."""
    def timed(sim, clk, line):
        sim.mdi("G0 X100 Y100")
        clk.run(sim, 5)
        sim.mdi(line)
        t0 = clk.t
        while sim.status()["cycle"] != "idle":
            clk.t += 0.001
        return clk.t - t0
    out = {}
    for accel_km in (750.0, 1.0):
        clk = Clock()
        cfg = B.config_from_preset(ID)
        for m in cfg.motors.values():
            m.max_accel = accel_km
        sim = B.BbctrlSim(cfg, clock=clk)
        homed((sim, clk))
        arc = timed(sim, clk, "G2 X140 Y100 I20 J0 F6000")
        line = timed(sim, clk, f"G1 X{100 + 20 * math.pi:.4f} Y100 F6000")
        out[accel_km] = (arc, line)
    assert out[750.0][0] == pytest.approx(out[750.0][1], abs=0.01)
    assert out[1.0][0] > out[1.0][1] + 0.05
