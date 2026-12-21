"""SimGrbl: real-time moves, Run while moving, hold/resume/cancel, model applied at rest."""
import pytest

from machine_model import Trapezoid, shapeoko4xl
from simgrbl import SimGrbl


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def status(g):
    g.write(b"?")
    return g.out.get_nowait().decode()


def drain(g):
    while not g.out.empty():
        g.out.get_nowait()


@pytest.fixture
def g():
    c = Clock()
    s = SimGrbl(banner=False, clock=c)
    s.write(b"$X\n")
    drain(s)
    return s, c


def test_move_takes_planned_time_and_reports_run(g):
    s, c = g
    s.write(b"G91 G21 G1 Y10 F600\n")
    assert s.out.get_nowait() == b"ok\r\n"
    dur = Trapezoid.plan(10, 600, 500, 10000).duration
    c.t = dur / 2
    st = status(s)
    assert st.startswith("<Run") and "MPos:0.000,5.000" in st
    c.t = dur + 0.01
    assert status(s).startswith("<Idle") and s.pos[1] == pytest.approx(10.0)


def test_feed_hold_freezes_and_resume_continues(g):
    s, c = g
    s.write(b"G91 G21 G1 Y10 F600\n")
    drain(s)
    c.t = 0.4
    s.write(b"!")
    y_hold = s.pos[1]
    c.t = 5.0
    assert status(s).startswith("<Hold") and s.pos[1] == y_hold
    s.write(b"~")
    c.t = 5.0 + Trapezoid.plan(10, 600, 500, 10000).duration
    assert status(s).startswith("<Idle") and s.pos[1] == pytest.approx(10.0)


def test_jog_cancel_stops_on_a_step(g):
    s, c = g
    s.write(b"$J=G91 G21 Y20.0000 F600\n")
    drain(s)
    c.t = 0.7
    assert status(s).startswith("<Jog")
    s.write(b"\x85")
    st = status(s)
    assert st.startswith("<Idle")
    assert (s.pos[1] * 40) == pytest.approx(round(s.pos[1] * 40))


def test_carriage_trails_motor_by_the_model_at_rest(g):
    s, c = g
    s.write(b"G91 G21 G1 Y-0.1 F30\n")
    drain(s)
    c.t = 10.0
    status(s)
    lag_um = 1000 * (s.carriage("Y") - s.pos[1])
    half = shapeoko4xl().axis("Y").lost_motion_um / 2
    assert lag_um == pytest.approx(half, abs=2.0)  # moving -Y: the carriage sits on the + side
