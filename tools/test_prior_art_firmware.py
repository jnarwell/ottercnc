"""Failures the Grbl-family firmware projects hit, replayed against OUR code.

Each test names the upstream issue/commit (docs/prior-art/firmware-failures.md has the
story). Passing tests: we are not exposed, and this keeps it that way. xfail(strict=True):
we are exposed today; the reason says what breaks and the fix is in
docs/prior-art/proposed-patches.md. strict, so the day a patch lands the xfail turns into
a failure that says "remove the marker".

The controller side is FirmwareSim (tools/controllers/firmsim.py), which models what
SimGrbl does not: Hold:1 deceleration, reset-while-moving ALARM:3, critical alarms that
answer nothing, grblHAL/FluidNC status dialects.
"""
from __future__ import annotations

import gzip
import json
import re
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from controllers.firmsim import FirmwareSim, config_for
from controllers.planner import AxisLimits, Move, plan, total_time
from grbl import REALTIME, GrblError, GrblLink
from policy import Limits, Policy, Refused

FIX = Path(__file__).parent / "controllers" / "fixtures"
SHAPEOKO = (AxisLimits(40.0, 10000.0, 500.0), AxisLimits(40.0, 10000.0, 500.0), AxisLimits(200.0, 1000.0, 270.0))


def policy(feed: float = 10000.0) -> Policy:
    return Policy(Limits(500.0, 500.0, feed, frozenset("XYZ")), allow_unlock=True, allow_home=True,
                  allow_jog=True)


@pytest.fixture
def make_link(tmp_path):
    made = []

    def make(dialect: str = "grbl11", feed: float = 10000.0, **cfg):
        cfg.setdefault("homing_enabled", False)
        sim = FirmwareSim(config_for(dialect, **cfg))
        link = GrblLink(sim, tmp_path / f"log{len(made)}.jsonl", policy(feed))
        made.append(link)
        time.sleep(0.05)
        return link, sim
    yield make
    for link in made:
        link.close()


class Recorder:
    def __init__(self) -> None:
        self.out: list[bytes] = []

    def write(self, data: bytes) -> None:
        self.out.append(data)

    def readline(self) -> bytes:
        time.sleep(0.01)
        return b""

    def close(self) -> None:
        pass


# ================================================================ exposed (xfail)
def test_grblhal_alarm_substate_status_parses(make_link):
    link, _ = make_link("grblhal", homing_enabled=True)  # boots in Alarm:11
    assert link.poll(timeout=1.0).state == "Alarm"


def test_wpos_only_status_parses(make_link):
    link, _ = make_link("grbl11", report_wpos=True)
    assert link.poll(timeout=1.0).state == "Idle"


def test_hard_limit_is_reported_as_a_limit_not_a_dead_controller(make_link):
    from safety import Watchdog
    link, sim = make_link("grbl11")
    wd = Watchdog(link, period=0.05, stale_s=0.2)
    wd.start()
    try:
        sim.trigger_hard_limit()
        end = time.time() + 3
        while not wd.tripped and time.time() < end:
            time.sleep(0.02)
        assert wd.tripped and ("limit" in wd.tripped.lower() or "ALARM:1" in wd.tripped)
    finally:
        wd.stop()


def test_unlock_during_critical_alarm_refuses_at_once(make_link):
    link, sim = make_link("grbl11")
    sim.trigger_hard_limit()
    time.sleep(0.1)
    t0 = time.time()
    with pytest.raises(GrblError, match="(?i)reset"):
        link.send("$X", timeout=2.0)
    assert time.time() - t0 < 0.5


def _held_job_runner(link):
    import jobrun
    svc = SimpleNamespace(link=link, note=lambda *_: None)
    r = jobrun.JobRunner(svc, Path("."))
    r.running = lambda: True  # the stream thread is not needed for hold/resume
    return r


def test_resume_pressed_during_deceleration_resumes(make_link):
    link, sim = make_link("grbl11")
    link.send("G91 G21 G94 G1 X-200 F6000")  # 100 mm/s: 0.2 s to stop at 500 mm/s^2
    time.sleep(0.5)
    r = _held_job_runner(link)
    r.hold()
    time.sleep(0.03)
    assert link.poll().raw.startswith("<Hold:1")
    r.resume()
    time.sleep(0.5)
    assert link.poll().state == "Run"


def test_resume_after_hold_complete_works(make_link):
    """Control for the xfail above: the same resume, sent once Hold:0 is reached, works."""
    link, sim = make_link("grbl11")
    link.send("G91 G21 G94 G1 X-200 F6000")
    time.sleep(0.5)
    r = _held_job_runner(link)
    r.hold()
    time.sleep(0.4)
    assert link.poll().raw.startswith("<Hold:0")
    r.resume()
    time.sleep(0.2)
    assert link.poll().state == "Run"


def test_stop_now_from_max_rate_keeps_position(make_link):
    link, sim = make_link("grbl11")
    link.send("G91 G21 G94 G1 X-500 F10000")
    time.sleep(0.7)  # at full speed
    link.stop_now()
    time.sleep(0.2)
    assert not any(m.startswith("ALARM:3") for m in link.messages)


def test_stop_now_from_jog_speed_keeps_position(make_link):
    """At the speeds we actually stop from (jog, job feeds <= 2500 mm/min) 0.3 s is enough:
    decel from 41.7 mm/s at 500 mm/s^2 takes 0.083 s."""
    link, sim = make_link("grbl11")
    link.send("G91 G21 G94 G1 X-100 F2500")
    time.sleep(0.5)
    link.stop_now()
    time.sleep(0.2)
    assert not any(m.startswith("ALARM") for m in link.messages)
    assert link.poll().state == "Idle"


def test_simgrbl_job_time_matches_real_machine():
    from simgrbl import SimGrbl
    d = json.load(gzip.open(FIX / "job-testpart-A1-real.json.gz", "rt"))
    real = d["last_run_s"] - d["first_run_s"]
    start = [float(v) for v in re.search(r"MPos:([-\d.]+),([-\d.]+),([-\d.]+)", d["start_status"]).groups()]
    sim = SimGrbl(banner=False, clock=lambda: 0.0)
    sim.pos = list(start)
    sim.gc = list(start)
    for ln in d["lines"]:
        sim._queue(ln, False)
    t = sim.blocks[-1].t_end - sim.blocks[0].t0
    assert abs(t - real) / real < 0.03, (t, real)


def test_look_ahead_model_matches_real_machine():
    """What P5 would give SimGrbl: same job, controllers.planner, within 1 %."""
    d = json.load(gzip.open(FIX / "job-testpart-A1-real.json.gz", "rt"))
    real = d["last_run_s"] - d["first_run_s"]
    start = tuple(float(v) for v in re.search(r"MPos:([-\d.]+),([-\d.]+),([-\d.]+)", d["start_status"]).groups())
    moves = [Move(tuple(map(float, m[:3])), float(m[3])) for m in
             (re.match(r"G53 G21 (?:G94 )?G1 X(\S+) Y(\S+) Z(\S+) F(\d+)", ln).groups() for ln in d["lines"])]
    assert abs(total_time(plan(start, moves, SHAPEOKO, 0.02, lookahead=14)) - real) / real < 0.01


# ================================================================ not exposed (guards)
def test_simgrbl_planner_depth_matches_the_carbide_build():
    """Real Shapeoko (Carbide Grbl 1.1f, line numbers on): Bf:14 at idle, every report."""
    from simgrbl import SimGrbl
    s = SimGrbl(banner=False)
    s.write(b"?")
    assert "|Bf:14," in s.readline().decode()


@pytest.mark.parametrize("line", ["G91 G21 G94 G1 X1 F100 (stop!)", "G91 G21 G94 G1 X1 F100 ?",
                                  "G91 G21 G94 G1 X1~ F100", "G91 G21 G94 G1 X1 F100 (Größe)"])
def test_policy_refuses_lines_carrying_realtime_bytes(line):
    """gnea/grbl#916: '!' inside a comment holds the machine; #162: bytes >= 0x80 are
    realtime commands in 1.1. Our policy's line grammar has no room for either."""
    with pytest.raises(Refused):
        policy().check(line)


def test_job_lines_cannot_carry_comments_or_realtime_bytes():
    from jobrun import JOB_LINE
    assert JOB_LINE.match("G53 G21 G94 G1 X-1.000 Y-2.000 Z-3.000 F1200")
    for bad in ("G53 G21 G94 G1 X-1.000 Y-2.000 Z-3.000 F1200 (!)", "G53 G21 G94 G1 X-1 Y-2 Z-3 F1200?"):
        assert not JOB_LINE.match(bad)


def test_realtime_bytes_go_out_alone_without_newline(tmp_path):
    """gnea/grbl#414/#327: '?' followed by a newline makes Grbl answer an extra 'ok' that
    a send-response sender pins on the wrong line."""
    rec = Recorder()
    link = GrblLink(rec, tmp_path / "l.jsonl", policy())
    try:
        for k in REALTIME:
            link.realtime(k)
        assert all(len(b) == 1 for b in rec.out)
    finally:
        link.close()


def test_every_line_we_send_restates_its_modes():
    """gnea/grbl#793: a reset just after an 'ok' leaves the next line running under reset
    modes (G90, G21, no G53 offset intent). Our lines carry G91/G53 and G21 themselves."""
    import service
    assert re.match(r"^G91 G21 G94 G1 ", service.move_line("X", 1.0, 500))
    from jobrun import JOB_LINE
    assert JOB_LINE.pattern.startswith("^G53 G21 G94 G1")


def test_dwell_ok_arrives_after_the_dwell(make_link):
    """gnea/grbl#166, FluidNC#1065: during G4 the state reads Idle. We never infer the end of
    a dwell from status: GrblLink.send returns on the ok, which comes after it."""
    link, _ = make_link("grbl11")
    t0 = time.time()
    link.send("G4 P0.4")
    assert time.time() - t0 >= 0.38


def test_holdjog_cancels_only_after_the_last_jog_was_answered():
    """gnea/grbl#837: on Grbl 1.1 a $J= still in the RX buffer when 0x85 arrives runs after
    the cancel. holdjog sends each chunk with send() (waits for the ok) and the cancel from
    the same thread afterwards, so nothing can be in flight."""
    import inspect

    import holdjog
    src = inspect.getsource(holdjog.HoldJog._run)
    assert "link.send(" in src and src.index("link.send(") < src.index('realtime("jog_cancel")')


def test_grbllink_refuses_motion_in_alarm(make_link):
    """gnea/grbl#160/#731: Grbl boots in Alarm with homing enabled; anything but the unlock
    and queries is refused locally, not sent."""
    link, sim = make_link("grbl11", homing_enabled=True)
    link.poll()
    with pytest.raises(GrblError, match="alarm"):
        link.send("G91 G21 G94 G1 X1 F100")
