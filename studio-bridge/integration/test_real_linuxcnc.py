"""studio-bridge against REAL LinuxCNC (the stock AXIS simulator in a container: integration/run.sh).
Skipped unless STUDIO_BRIDGE_REAL=1 and `import linuxcnc` works. The test plays the operator for
the steps Studio never does (E-stop reset, machine on, home) by using linuxcnc.command directly."""
import os
import time

import pytest

linuxcnc = pytest.importorskip("linuxcnc")
pytestmark = pytest.mark.skipif(os.environ.get("STUDIO_BRIDGE_REAL") != "1", reason="needs a running LinuxCNC")

from studio_bridge.control import Bridge, Refused  # noqa: E402


def _operator_on_and_home():
    c, s = linuxcnc.command(), linuxcnc.stat()
    c.state(linuxcnc.STATE_ESTOP_RESET)
    c.wait_complete()
    c.state(linuxcnc.STATE_ON)
    c.wait_complete()
    c.mode(linuxcnc.MODE_MANUAL)
    c.wait_complete()
    c.home(-1)
    end = time.time() + 60
    while time.time() < end:
        s.poll()
        if all(s.homed[: s.joints]):
            return
        time.sleep(0.2)
    raise AssertionError("homing did not finish")


def _bridge(level):
    b = Bridge(lambda: linuxcnc, config={"max_level": level, "hal_pins": {}})
    assert b.poll(), b.down_reason
    return b


def test_discovery_reads_the_real_ini():
    b = _bridge("watch")
    m = b.machine
    assert m["kinematics"]["trivial"] and set(m["axes"]) >= {"X", "Y", "Z"}
    assert m["gui"]["name"] == "AXIS" and m["mode"]["kind"] == "sim"
    assert b.version["version"], b.version


def test_watch_never_opens_the_command_channel():
    b = _bridge("full")
    for _ in range(20):
        b.poll()
        b.telemetry(0)
    with pytest.raises(Refused):
        b.do("mdi", {"line": "G0 X1"}, "watch")
    assert b.cmd is None


def test_full_mdi_moves_the_real_simulator():
    _operator_on_and_home()
    b = _bridge("full")
    b.do("mdi", {"line": "G21 G90 G0 X5 Y3", "units": "mm", "epoch": b.epoch, "timeout": 20}, "full")
    end = time.time() + 20
    while time.time() < end:
        b.poll()
        f = b.telemetry(0)
        if f["state"] == "idle" and abs(f["pos"]["cmd"]["X"] - 5.0) < 1e-6:
            break
        time.sleep(0.1)
    assert f["pos"]["cmd"]["X"] == pytest.approx(5.0, abs=1e-6)
    with pytest.raises(Refused):
        b.do("machine_on", {}, "full")


def test_estop_bumps_the_epoch_and_stale_requests_are_refused():
    b = _bridge("full")
    e0 = b.epoch
    c = linuxcnc.command()
    c.state(linuxcnc.STATE_ESTOP)
    c.wait_complete()
    time.sleep(0.3)
    b.poll()
    assert b.epoch > e0
    with pytest.raises(Refused):
        b.do("mdi", {"line": "G0 X0", "epoch": e0}, "full")
