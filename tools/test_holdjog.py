"""Hold-to-jog over FakeGrbl: moves while held, stops on release or a silent page."""
import time

import pytest

from grbl import FakeGrbl
from holdjog import HEARTBEAT_S
from policy import Limits, Policy, Refused
from service import Busy, MachineService


@pytest.fixture
def svc(tmp_path):
    fakes = []

    def factory():
        f = FakeGrbl(banner=False)
        fakes.append(f)
        return f
    s = MachineService(factory, tmp_path, watchdog_period=0.05)
    s.fakes = fakes
    s.connect()
    s.unlock()
    yield s
    s.holdjog.release()
    s.holdjog.wait()
    if s.link:
        s.disconnect()


def _hold_for(svc, seconds, axis="X", sign=1, feed=300.0):
    end = time.time() + seconds
    while time.time() < end:
        svc.holdjog.hold(axis, sign, feed)
        time.sleep(0.1)


def test_moves_while_held_and_stops_on_release(svc):
    _hold_for(svc, 0.6)
    svc.holdjog.release()
    svc.holdjog.wait()
    x = svc.status()["mpos"][0]
    assert x > 0.2
    assert "\x85" in svc.fakes[0].received  # jog-cancel, not a reset
    assert svc.wd.tripped is None and svc.st.busy is None
    assert svc.jog_policy.offset["X"] == pytest.approx(x)  # cap counts real travel
    time.sleep(0.3)
    assert svc.status()["mpos"][0] == pytest.approx(x)  # nothing more after release


def test_stops_by_itself_when_the_page_goes_quiet(svc):
    svc.holdjog.hold("Y", -1, 300.0)  # one beat, then silence (browser closed, network gone)
    t0 = time.time()
    svc.holdjog.wait(timeout=5)
    assert time.time() - t0 < HEARTBEAT_S + 1.0
    assert svc.st.busy is None and svc.wd.tripped is None


def test_step_jog_refused_while_holding(svc):
    svc.holdjog.hold("X", 1, 60.0)
    with pytest.raises(Busy):
        svc.jog("X", 1.0, 300)


def test_bad_requests_refused(svc):
    with pytest.raises(ValueError):
        svc.holdjog.hold("Z", -1, 1000.0)  # Z hold capped at 300 mm/min
    with pytest.raises(ValueError):
        svc.holdjog.hold("A", 1, 100.0)


def test_test_programs_cannot_send_jog_commands():
    pol = Policy(Limits(1.0, 1.0, 100.0, frozenset("Y")))
    with pytest.raises(Refused):
        pol.check("$J=G91 G21 Y0.1000 F60")
    Policy(Limits(1.0, 1.0, 100.0, frozenset("Y")), allow_jog=True).check("$J=G91 G21 Y0.1000 F60")
