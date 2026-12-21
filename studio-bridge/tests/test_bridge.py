"""The bridge core against the fake `linuxcnc` module: levels, refusals, telemetry, restarts."""
import os

import pytest

from studio_bridge.control import Bridge, Refused
from studio_bridge.fake_linuxcnc import FakeLinuxCNC, World

from test_discovery import CFG


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def make(name="sim-mm", max_level="full", on=True, **kw):
    clock = Clock()
    world = World(CFG[name], clock=clock, **kw)
    if on:
        world.power_on_and_home()
    mod = FakeLinuxCNC(world)
    b = Bridge(lambda: mod, config={"max_level": max_level, "hal_pins": {}}, clock=clock)
    assert b.poll()
    return b, mod, world, clock


def run(b, clock, s=1.0, dt=0.02):
    for _ in range(int(s / dt)):
        clock.t += dt
        b.poll()


def test_watch_never_opens_the_command_channel():
    b, mod, world, clock = make(max_level="watch")
    assert b.grant("full") == "watch"
    b.do("status", {}, "watch")
    b.do("describe", {}, "watch")
    for op, args in (("hold", {}), ("stop", {}), ("feed_override", {"value": 0.9}), ("mdi", {"line": "G0 X1"})):
        with pytest.raises(Refused) as e:
            b.do(op, args, "watch")
        assert e.value.code == "level"
    assert mod.command_opened == 0 and b.cmd is None


def test_override_level_bounds_steps_and_yield():
    b, mod, world, clock = make()
    assert b.do("feed_override", {"value": 0.9}, "override") == {"feed": 0.9}
    with pytest.raises(Refused, match="outside"):
        b.do("feed_override", {"value": 1.1}, "override")
    with pytest.raises(Refused, match="step"):
        b.do("feed_override", {"value": 0.6}, "override")
    with pytest.raises(Refused) as e:
        b.do("mdi", {"line": "G0 X1"}, "override")
    assert e.value.code == "level"
    world.operator_sets_feed(0.7)  # the operator moves the slider
    b.poll()
    assert b.yielded
    with pytest.raises(Refused) as e:
        b.do("feed_override", {"value": 0.8}, "override")
    assert e.value.code == "yielded"
    assert b.telemetry()["overrides"]["yielded"] is True
    b.do("reclaim", {}, "override")
    assert b.do("feed_override", {"value": 0.8}, "override") == {"feed": 0.8}


def test_hold_and_stop_are_allowed_at_override_and_stop_bumps_epoch():
    b, mod, world, clock = make()
    e0 = b.epoch
    b.do("hold", {}, "override")
    r = b.do("stop", {"source": "test"}, "override")
    assert r["aborted"] and b.epoch == e0 + 1
    assert ("abort", ()) in mod.calls


def test_never_resets_estop_or_turns_the_machine_on():
    b, mod, world, clock = make()
    for op in ("machine_on", "estop_reset"):
        with pytest.raises(Refused) as e:
            b.do(op, {}, "full")
        assert e.value.code == "never"


def test_mdi_refusals_estop_unhomed_busy_units():
    b, mod, world, clock = make(on=False)
    with pytest.raises(Refused, match="E-stop"):
        b.do("mdi", {"line": "G0 X1"}, "full")
    world.estop, world.task_state = False, world_on(world)
    b.poll()
    with pytest.raises(Refused, match="homed"):
        b.do("mdi", {"line": "G0 X1"}, "full")
    world.power_on_and_home()
    b.poll()
    r = b.do("mdi", {"line": "G0 X10"}, "full")
    assert r["sent"] == "G0 X10"
    with pytest.raises(Refused) as e:  # #5004: never queue behind motion
        b.do("mdi", {"line": "G0 X20"}, "full")
    assert e.value.code == "busy"
    run(b, clock, 2.0)
    assert b.telemetry()["pos"]["cmd"]["X"] == pytest.approx(10.0)
    with pytest.raises(Refused) as e:
        b.do("mdi", {"line": "G0 X1", "units": "inch"}, "full")
    assert e.value.code == "units"
    b.do("mdi", {"line": "G20 G0 X1", "units": "inch"}, "full")


def world_on(world):
    from studio_bridge import fake_linuxcnc as F
    return F.STATE_ON


def test_estop_between_plan_and_command_is_refused_not_carried():
    b, mod, world, clock = make()
    epoch = b.telemetry()["epoch"]
    world.press_estop()
    b.poll()
    world.power_on_and_home()
    b.poll()
    with pytest.raises(Refused) as e:
        b.do("mdi", {"line": "G0 X5", "epoch": epoch}, "full")
    assert e.value.code == "stale"
    b.do("mdi", {"line": "G0 X5", "epoch": b.epoch}, "full")


def test_inch_machine_reports_mm():
    b, mod, world, clock = make("sim-inch")
    world.pos["X"] = 1.0  # one inch, machine units
    b.poll()
    t = b.telemetry()
    assert t["pos"]["cmd"]["X"] == pytest.approx(25.4)
    assert b.machine["axes"]["X"]["max_limit"] == pytest.approx(203.2)
    b.do("jog", {"axis": "X", "distance_mm": 25.4, "feed_mm_min": 1524}, "full")
    run(b, clock, 2.0)
    assert b.telemetry()["pos"]["cmd"]["X"] == pytest.approx(50.8, abs=1e-6)


def test_gantry_unhomed_jog_is_refused_homed_is_teleop():
    b, mod, world, clock = make("gantry")
    world.homed = [0, 0, 0, 0]
    b.poll()
    with pytest.raises(Refused, match="racks"):
        b.do("jog", {"axis": "Y", "distance_mm": 1, "feed_mm_min": 600}, "full")
    r = b.do("jog", {"axis": "X", "distance_mm": 1, "feed_mm_min": 600}, "full")
    assert r["joint_mode"] is True
    run(b, clock, 0.5)
    world.homed = [1, 1, 1, 1]
    b.poll()
    r = b.do("jog", {"axis": "Y", "distance_mm": 5, "feed_mm_min": 600}, "full")
    assert r["joint_mode"] is False and ("teleop_enable", (1,)) in mod.calls
    run(b, clock, 1.0)
    j = b.telemetry()["joints"]
    assert j[1]["axis"] == j[2]["axis"] == "Y" and j[1]["pos"] == pytest.approx(j[2]["pos"])


def test_real_hardware_without_ferror_stays_watch(tmp_path):
    src = open(CFG["gantry"]).read().replace("FERROR = 2.0", "FERROR = 9.0")
    p = tmp_path / "gantry.ini"
    p.write_text(src)
    (tmp_path / "gantry.hal").write_text(open(os.path.join(os.path.dirname(CFG["gantry"]), "gantry.hal")).read())
    world = World(str(p))
    mod = FakeLinuxCNC(world)
    b = Bridge(lambda: mod, config={"max_level": "full", "hal_pins": {}})
    b.poll()
    c = b.ceiling()
    assert c["level"] == "watch" and "FERROR" in " ".join(c["why"])
    assert b.grant("full") == "watch"


def test_sim_honours_owner_ceiling():
    b, *_ = make(max_level="override")
    assert b.grant("full") == "override" and b.grant("watch") == "watch"


def test_linuxcnc_restart_is_survived_and_bumps_epoch():
    b, mod, world, clock = make()
    e0 = b.epoch
    world.running = False
    assert not b.poll()
    assert b.telemetry()["state"] == "offline" and "LinuxCNC" in b.down_reason
    with pytest.raises(Refused) as e:
        b.do("hold", {}, "override")
    assert e.value.code == "linuxcnc_down"
    world.running = True
    clock.t += 10  # past the reconnect back-off
    assert b.poll()
    assert b.up and b.epoch > e0
    assert any("re" in x["text"] for x in b.errors)


def test_errors_are_readable_and_numbered():
    b, mod, world, clock = make(on=False)
    world.errors.append((mod.OPERATOR_ERROR, "joint 0 following error"))
    b.poll()
    t = b.telemetry()
    assert t["errors"][-1]["text"] == "joint 0 following error" and t["errors"][-1]["kind"] == "error"
    assert b.telemetry(since_err=t["errors"][-1]["seq"])["errors"] == []
    assert t["state"] == "estop"


def test_following_error_telemetry_and_sample():
    b, mod, world, clock = make("mesa", closed_loop=True)
    b.do("jog", {"axis": "X", "direction": 1, "feed_mm_min": 3000}, "full")
    run(b, clock, 0.3)
    j = b.telemetry()["joints"][0]
    assert j["ferror"] > 0 and j["ferror_high"] >= j["ferror"]

    import threading
    import time as _t
    stop = threading.Event()

    def tick():  # sample() polls in real time; drive the fake clock alongside
        while not stop.is_set():
            clock.t += 0.002
            _t.sleep(0.001)
    th = threading.Thread(target=tick, daemon=True)
    th.start()
    try:
        r = b.do("sample", {"seconds": 0.2, "rate_hz": 200}, "watch")
    finally:
        stop.set()
    assert len(r["t"]) > 5 and len(r["ferror"][0]) == 3 and r["joint_axis"] == ["X", "Y", "Z"]


def test_program_upload_and_run(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    b, mod, world, clock = make()
    up = b.do("program.upload", {"name": "square.ngc", "text": "G21 G90\nG1 X10 F600\nG1 Y10\nM2\n"}, "full")
    assert up["path"].startswith(str(tmp_path))
    with pytest.raises(Refused):
        b.do("program.upload", {"name": "../evil.ngc", "text": "M2"}, "full")
    b.do("program.run", {"name": "square.ngc"}, "full")
    run(b, clock, 4.0)
    t = b.telemetry()
    assert t["pos"]["cmd"]["X"] == pytest.approx(10) and t["pos"]["cmd"]["Y"] == pytest.approx(10)
    assert t["state"] == "idle"
