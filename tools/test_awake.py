"""The computer stays awake while the machine is busy (awake.py, held by MachineService)."""
import os
import subprocess
import sys
import time

import pytest

import awake
from service import Busy
from simgrbl import SimGrbl
from test_jobrun import make_svc


class Spy:
    def __init__(self):
        self.log = []

    def on(self):
        self.log.append("on")
        return True

    def off(self):
        self.log.append("off")


def test_held_from_begin_to_end_and_not_after_a_refusal(tmp_path):
    spy = Spy()
    svc = make_svc(tmp_path, lambda: SimGrbl(banner=False))
    svc.awake = awake.Awake(lambda: spy)
    svc._begin("job")
    assert svc.awake.held and spy.log == ["on"]
    with pytest.raises(Busy):
        svc._begin("jog")               # refused: must not let go of the job's hold
    assert svc.awake.held and spy.log == ["on"]
    svc._end()
    assert not svc.awake.held and spy.log == ["on", "off"]


def test_a_failed_move_lets_go(tmp_path):
    spy = Spy()

    def broken():
        assert spy.log == ["on"]
        raise OSError("no port")
    svc = make_svc(tmp_path, broken)
    svc.awake = awake.Awake(lambda: spy)
    with pytest.raises(OSError):
        svc.connect()
    assert spy.log == ["on", "off"] and svc.st.busy is None


def test_failing_to_stay_awake_never_stops_a_move(tmp_path):
    def none():
        raise OSError("no such thing here")
    svc = make_svc(tmp_path, lambda: SimGrbl(banner=False))
    svc.awake = awake.Awake(none)
    svc.connect()
    svc.unlock()
    assert svc.st.connected and not svc.awake.held
    svc.disconnect()


@pytest.mark.skipif(sys.platform != "darwin", reason="reads macOS's own list")
def test_macos_lists_it_while_held():
    def listed():
        out = subprocess.run(["pmset", "-g", "assertions"], capture_output=True, text=True).stdout
        return [ln for ln in out.splitlines() if f"pid {os.getpid()}(" in ln and awake.NAME in ln]
    a = awake.Awake()
    a.on()
    assert a.held and any("PreventUserIdleSystemSleep" in ln for ln in listed())
    assert any("PreventSystemSleep" in ln for ln in listed())
    a.off()
    time.sleep(0.2)
    assert not listed()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows's own call")
def test_windows_accepts_it():
    a = awake.Awake()
    a.on()
    assert a.held
    a.off()
