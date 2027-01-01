"""Connect gate and motion watchdog against FakeGrbl failure modes."""
import time

import pytest

from grbl import FakeGrbl, GrblLink
from policy import Limits, Policy
from safety import SafetyAbort, Watchdog, connect_gate

LIM = Limits(max_step_mm=0.1, max_excursion_mm=0.2, max_feed=30.0, axes=frozenset("Y"))


def link(tmp_path, **kw):
    fake = FakeGrbl(banner=False, **kw)
    return fake, GrblLink(fake, tmp_path / "raw.jsonl", Policy(LIM, allow_unlock=True))


def test_gate_does_carbide_reset_sequence(tmp_path):
    fake, g = link(tmp_path)
    s = connect_gate(g, fake, mode="reset")
    g.close()
    assert fake.pulses == 1 and "\x18" in fake.received
    assert s.state in ("Alarm", "Idle")


def test_gate_aborts_when_controller_silent(tmp_path):
    fake, g = link(tmp_path, hung=True)
    with pytest.raises(SafetyAbort, match="CUT POWER"):
        connect_gate(g, fake, mode="reset")
    g.close()


def test_attach_to_running_grbl_sends_no_reset(tmp_path):
    fake, g = link(tmp_path)
    s = connect_gate(g, fake)
    g.close()
    assert fake.pulses == 0 and "\x18" not in fake.received and s.state == "Idle"


def test_boot_noise_before_banner_is_ok(tmp_path):
    fake, g = link(tmp_path, garbage=True)
    s = connect_gate(g, fake, mode="reset")
    g.close()
    assert s.state == "Alarm"


def test_stuck_boot_aborts(tmp_path):
    fake, g = link(tmp_path)
    fake.out.put(b"x8x8x8888888888x8x8\r\n")  # boot noise and never a banner
    with pytest.raises(SafetyAbort, match="still booting"):
        connect_gate(g, fake, boot_s=0.5)
    g.close()


def test_gate_aborts_on_motion_while_connecting(tmp_path):
    fake, g = link(tmp_path, drift_mm=0.5)
    with pytest.raises(SafetyAbort, match="moving"):
        connect_gate(g, fake, boot_s=0.3)
    g.close()


def test_gate_aborts_on_garbage_after_banner(tmp_path):
    fake, g = link(tmp_path)
    fake._boot()
    fake.out.put(b"x8x8x8888888888x8x8\r\n")
    with pytest.raises(SafetyAbort, match="unexpected"):
        connect_gate(g, fake, boot_s=0.5)
    g.close()


def test_watchdog_allows_commanded_move(tmp_path):
    fake, g = link(tmp_path)
    connect_gate(g, fake)
    g.send("$X")
    wd = Watchdog(g, period=0.05)
    wd.start()
    g.send("G91 G21 G94 G1 Y-0.025 F10")
    s = g.wait_idle()
    time.sleep(0.3)
    wd.stop()
    g.close()
    assert wd.tripped is None
    assert s.mpos[1] == pytest.approx(-0.025)


def test_watchdog_trips_on_uncommanded_motion(tmp_path):
    fake, g = link(tmp_path)
    connect_gate(g, fake)
    wd = Watchdog(g, period=0.05)
    wd.start()
    fake.pos[1] += 1.0  # machine moves with no command
    time.sleep(0.4)
    wd.stop()
    g.close()
    assert wd.tripped and "UNCOMMANDED" in wd.tripped
    assert fake.received[-1] == "\x18"


def test_watchdog_trips_when_replies_stop(tmp_path):
    fake, g = link(tmp_path)
    connect_gate(g, fake)
    wd = Watchdog(g, period=0.05, stale_s=0.4)
    wd.start()
    fake.hung = True
    time.sleep(1.3)  # two queries x stale_s
    wd.stop()
    g.close()
    assert wd.tripped and "NO STATUS" in wd.tripped


def test_tripped_link_refuses_sends(tmp_path):
    fake, g = link(tmp_path)
    connect_gate(g, fake)
    wd = Watchdog(g, period=0.05)
    wd.start()
    fake.pos[1] += 1.0
    time.sleep(0.4)
    with pytest.raises(SafetyAbort):
        g.send("G91 G21 G94 G1 Y0.025 F10")
    wd.stop()
    g.close()


def test_watchdog_not_fooled_by_own_stall(tmp_path, monkeypatch):
    """A long pause in the watchdog thread (e.g. GIL held by a camera grab) is not NO STATUS."""
    fake, g = link(tmp_path)
    connect_gate(g, fake)
    wd = Watchdog(g, period=0.05)
    real_sleep = time.sleep
    calls = {"n": 0}

    def stalling_sleep(dt):
        calls["n"] += 1
        real_sleep(1.5 if calls["n"] == 3 else dt)
    monkeypatch.setattr("safety.time.sleep", stalling_sleep)
    wd.start()
    real_sleep(2.2)
    wd.stop()
    g.close()
    assert wd.tripped is None


def test_watchdog_not_fooled_when_reply_beats_its_own_clock(tmp_path, monkeypatch):
    """2026-12-17 M3 trip: the reply arrived (5 ms) before the watchdog thread got back from
    sending, so the reply looked older than the query and was never accepted."""
    fake, g = link(tmp_path)
    connect_gate(g, fake)
    real_rt = g.realtime

    def slow_return(ch):
        real_rt(ch)
        time.sleep(0.03)  # thread held up after the write; the reply lands meanwhile
    monkeypatch.setattr(g, "realtime", slow_return)
    wd = Watchdog(g, period=0.05, stale_s=0.4)
    wd.start()
    time.sleep(1.0)
    wd.stop()
    g.close()
    assert wd.tripped is None, wd.tripped


def test_one_lost_reply_does_not_trip(tmp_path, monkeypatch):
    fake, g = link(tmp_path)
    connect_gate(g, fake)
    real_rt, n = g.realtime, {"q": 0}

    def drop_one(ch):
        n["q"] += 1
        if n["q"] != 4:  # the 4th query is lost on the way
            real_rt(ch)
    monkeypatch.setattr(g, "realtime", drop_one)
    wd = Watchdog(g, period=0.05, stale_s=0.3)
    wd.start()
    time.sleep(1.2)
    wd.stop()
    g.close()
    assert wd.tripped is None, wd.tripped


def test_off_step_move_does_not_trip(tmp_path):
    """2026-12-17 M4: Grbl rounds every target to a whole step, so a 0.230 mm approach
    ended 20 um from the arithmetic target and the watchdog called it a runaway."""
    fake, g = link(tmp_path)
    connect_gate(g, fake)
    g.send("$X")
    wd = Watchdog(g, period=0.05)
    wd.start()
    for d in ("0.0130", "-0.0230", "0.0180"):
        g.send(f"G91 G21 G94 G1 Y{d} F10")
        g.wait_idle()
    time.sleep(0.3)
    wd.stop()
    g.close()
    assert wd.tripped is None, wd.tripped


def test_moves_are_sent_in_whole_steps():
    from service import move_line, snap
    assert snap("Y", 0.23) == 0.225 and snap("Y", -0.205) == -0.2 and snap("Z", 0.0123) == 0.01
    assert move_line("Y", 0.23, 60) == "G91 G21 G94 G1 Y0.2250 F60"


def test_gate_takes_the_grblhal_banner_from_the_simulator_only(tmp_path):
    """Build 38: the AltMill (grblHAL) simulator failed to connect, because its banner "GrblHAL 1.1f"
    was not taken for Grbl's. A real board that says it is still refused: Jamie decides that one."""
    from controllers.firmsim import FirmwareSim, config_for
    fw = FirmwareSim(config_for("grblhal"))
    assert fw.simulated is True
    g = GrblLink(fw, tmp_path / "raw.jsonl", Policy(LIM, allow_unlock=True))
    s = connect_gate(g, fw)
    g.close()
    assert s.state in ("Alarm", "Idle")
    fw = FirmwareSim(config_for("grblhal"))
    fw.simulated = False
    g = GrblLink(fw, tmp_path / "raw2.jsonl", Policy(LIM, allow_unlock=True))
    with pytest.raises(SafetyAbort, match="CUT POWER"):
        connect_gate(g, fw)
    g.close()


def test_a_simulator_is_not_told_to_cut_power_but_a_real_controller_always_is(tmp_path):
    fake, g = link(tmp_path, hung=True)
    with pytest.raises(SafetyAbort, match="CUT POWER"):
        connect_gate(g, fake, mode="reset")
    g.close()
    fake, g = link(tmp_path, hung=True)
    fake.simulated = True
    with pytest.raises(SafetyAbort) as e:
        connect_gate(g, fake, mode="reset")
    g.close()
    assert "CUT POWER" not in str(e.value) and "simulator" in str(e.value)
    fake, g = link(tmp_path, hung=True)
    fake.simulated = "yes"   # only exactly True counts: anything else keeps the warning
    with pytest.raises(SafetyAbort, match="CUT POWER"):
        connect_gate(g, fake, mode="reset")
    g.close()


class _Clock:
    """time for the watchdog's reply wait: each sleep takes what the script says (a stalled computer)."""
    def __init__(self, stalls):
        self.t, self.stalls, self.slept = 1000.0, list(stalls), 0

    def time(self):
        return self.t

    def sleep(self, s):
        self.slept += 1
        self.t += self.stalls.pop(0) if self.stalls else s


def _wait_reply(monkeypatch, stalls, reply_after):
    """_await_reply on a scripted clock; the controller's reply is read by our side after `reply_after` waits."""
    from types import SimpleNamespace as NS
    import safety
    clock = _Clock(stalls)
    monkeypatch.setattr(safety, "time", clock)

    class Link:
        asked = 0
        @property
        def status(self):
            return NS(t=clock.t) if reply_after is not None and clock.slept >= reply_after else None
        def realtime(self, b):
            self.asked += 1
        def _record(self, *a):
            pass
    link = Link()
    wd = NS(link=link, stale_s=1.0)
    return safety.Watchdog._await_reply(wd, clock.time()), clock.t - 1000.0, link.asked


def test_a_stalled_computer_is_not_a_silent_controller(monkeypatch):
    s, took, asked = _wait_reply(monkeypatch, [2.4, 2.7, 0.9], 5)   # the 2026-12-31 stall: reply waiting to be read
    assert s is not None and took > 5


def test_a_silent_controller_still_trips_in_two_seconds(monkeypatch):
    s, took, asked = _wait_reply(monkeypatch, [], None)
    assert s is None and asked == 1 and took <= 2.1


def test_a_silent_controller_trips_on_a_stalling_computer_too(monkeypatch):
    s, took, asked = _wait_reply(monkeypatch, [5.0] * 50, None)
    assert s is None and took <= 2 * 13.1
