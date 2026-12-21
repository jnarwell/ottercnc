"""Offsets, tool length and probing: semantics (tools/offsets.py) and regression tests of OUR
parser and sender against failures mined from LinuxCNC's history (issue/commit per test)."""
import time

import pytest

import offsets as O
from cam import gcode
from grbl import FakeGrbl
from service import MachineService

M = (-400.0, -200.0, -60.0)  # a machine position


def base():
    st = O.State(tools=(O.Tool(1, 25.0, 3.175), O.Tool(2, 0.0, 6.35)))
    return O.g10_l2(st, 1, {"X": -380.0, "Y": -280.0, "Z": -85.0})


# ---------------------------------------------------------------- semantics
def test_g10_l2_sets_origin_and_l20_makes_here_read_the_value():
    st = base()
    assert st.to_work((-380.0, -280.0, -85.0)) == pytest.approx((0, 0, 0))
    st = O.g10_l20(st, 1, {"X": 10.0}, M)
    assert st.to_work(M)[0] == pytest.approx(10.0)


def test_l20_goes_through_g92_and_tlo_in_force():
    st = O.g43(O.m6(base(), 1))
    st = O.g92(st, {"Z": 5.0}, M)
    st = O.g10_l20(st, 0, {"X": 1.5, "Z": 2.0}, M)
    w = st.to_work(M)
    assert w[0] == pytest.approx(1.5) and w[2] == pytest.approx(2.0)


@pytest.mark.parametrize("p", [1.6, 0.7, -0.3, 1.5, 9.4999, 10, -1])
def test_g10_p_must_be_an_integer_in_range_4918(p):
    with pytest.raises(O.OffsetError):
        O.g10_l2(base(), p, {"X": 0.0})


def test_g10_p_tolerates_float_noise():
    st = O.g10_l2(base(), 2.00001, {"X": 7.0})
    assert st.systems[1][0] == 7.0


def test_m6_loads_but_does_not_apply_offset_725231f34():
    st = O.m6(base(), 1)
    assert not st.tlo_on and st.tlo == O.ZERO
    st = O.g43(st)
    assert st.tlo == (0.0, 0.0, 25.0)


def test_g43_on_a_zero_length_tool_is_still_active_3816():
    st = O.g43(O.m6(base(), 2))
    assert st.tlo_on and st.tlo == O.ZERO


def test_g10_l1_changes_table_not_applied_offset():
    st = O.g43(O.m6(base(), 1))
    st = O.g10_l1(st, 1, 30.0)
    assert st.tlo[2] == 25.0 and st.tool(1).z_offset == 30.0


def test_probe_result_same_machine_point_with_or_without_tlo_4159():
    trip = (-390.0, -270.0, -80.0)
    a = O.probe(base(), trip)
    b = O.probe(O.g43(O.m6(base(), 1)), trip)
    assert a.probe_machine == b.probe_machine == trip
    assert a.probe_in_work()[2] - b.probe_in_work()[2] == pytest.approx(25.0)


def test_probe_result_is_trip_not_stop_point():
    """The machine stops v^2/2a past the trip (Grbl and LinuxCNC alike); #2926 is what a
    bouncing probe does in that stretch."""
    assert O.probe_overtravel(150, 500) == pytest.approx((150 / 60) ** 2 / 1000)
    assert O.probe(base(), None).probe_ok is False


def test_g53_ignores_every_offset_30():
    st = O.g43(O.m6(O.g92(O.g10_l2(base(), 1, {}, r=45.0), {"X": 1.0}, M), 1))
    assert O.g53_target({"X": 0.0, "Y": 0.0}, M) == (0.0, 0.0, M[2])
    assert st.to_machine((0, 0, 0)) != (0.0, 0.0, M[2])


def test_abort_leaves_display_and_motion_agreeing_2908():
    st = O.g92(base(), {"X": 100.0}, M)
    for keep in (True, False):
        after = O.abort(st, keep_g92=keep)
        d = O.display(after, M)
        assert d.g92_on == after.g92_on
        assert after.to_work(M) == d.work  # what is shown is what the next move uses


def test_rotation_round_trip():
    st = O.g10_l2(base(), 1, {}, r=30.0)
    p = (12.0, -4.0, 1.0)
    assert st.to_work(st.to_machine(p)) == pytest.approx(p)


# ---------------------------------------------------------------- OUR parser (cam.gcode)
@pytest.mark.parametrize("line", [
    "G10 L2 P1.6 X10",  # #4918
    "G10L20P1X0", "g10 l2 p1 x0", "G38.2 Z-10 F100", "G38.3 Z-10", "G43.1 Z0.25", "G43 H1",
    "G92 X0", "G92.1", "G52 X10", "G53 G2 X0 I1", "G28.1", "G30", "G90.1", "G91.1", "G41 D1", "G42",
    "G55", "G59.3", "G010 L2 P1 X0", "T1 M6", "M3 S10000",
])
def test_parser_refuses_state_changing_codes(line):
    """Work zero and tool length live in our sender, not in the controller: any program line
    that would change them (or probe) must be refused, in every spelling."""
    with pytest.raises(gcode.GcodeRefused):
        gcode.parse(f"G21 G90\nG1 Z1 F300\n{line}\nG1 X1 Y1 F300\n")


def test_parser_reads_g53_as_a_machine_move_not_state():
    """G53 writes nothing into the controller (non-modal, one line in machine coordinates): it
    is how an imported G28 is rewritten (audit 2 A6). The runner needs homing to run it."""
    segs = gcode.parse("G21 G90\nG1 Z1 F300\nG53 G0 X0\nG1 X1 Y1 F300\n")
    assert [s.machine for s in segs] == [True, False]


def test_parser_accepts_the_harmless_modal_codes():
    segs = gcode.parse("G21 G90 G17 G94 G40 G49 G80 G61 G64\nG1 Z1 F300\nG1 X1 Y1\n")
    assert segs[-1].x == 1.0


def test_parser_keeps_or_refuses_dwell():
    try:
        segs = gcode.parse("G21 G90\nG1 Z1 F300\nG1 X1 Y1\nG4 P2\nG1 X2\n")
    except gcode.GcodeRefused:
        return
    assert any(getattr(s, "dwell_s", 0) == 2 for s in segs)


def test_parser_arc_centres_incremental_only():
    """G91.1 (incremental IJ) is LinuxCNC's default; G90.1 must be refused (above), and an
    arc whose end is not on the circle refused, not bent."""
    with pytest.raises(gcode.GcodeRefused):
        gcode.parse("G21 G90\nG1 Z1 F300\nG1 X0 Y0\nG2 X10 Y0 I4 J0 F300\n")


# ---------------------------------------------------------------- OUR sender: abort leaves no hidden offset
def test_stop_forgets_work_zero_instead_of_hiding_it(tmp_path):
    """LinuxCNC #2908/#2745: after an abort the display and the active offsets disagreed.
    Ours: STOP + re-arm forgets homing and work zero together; no stale zero can move the tool."""
    s = MachineService(lambda: FakeGrbl(banner=False), tmp_path, watchdog_period=0.05)
    try:
        s.connect()
        s.unlock()
        s.home()
        s.set_work_zero("XYZ")
        assert all(v is not None for v in s.work_zero.values())
        s.stop("test")
        time.sleep(0.2)
        s.rearm()
        assert all(v is None for v in s.work_zero.values())
        assert s.status()["work_zero"] == s.work_zero
    finally:
        if s.link:
            s.disconnect()


# ---------------------------------------------------------------- arcs that bulge past the limits
def test_arc_bulging_past_the_box_is_refused_111_3839():
    """LinuxCNC #111/#3839: only arc END points were checked against soft limits, so an arc
    whose middle leaves the box ran into it at feed. Ours linearises arcs before the box check,
    so every point of the curve is checked."""
    import jobrun
    from jobrun import Region
    prog = "G21 G90\nG0 Z5\nG0 X0 Y0\nG1 Z-1 F300\nG3 X0 Y20 I0 J10 F600\nG0 Z5\n"
    segs = gcode.parse(prog)
    zero = {"X": -20.0, "Y": -100.0, "Z": -50.0}
    start = (-20.0, -100.0, -40.0)
    plan = jobrun.translate(segs, zero, start)
    # box ends 5 mm right of work X0: the arc's ends (X0) are inside, its middle (X+10) is not
    tight = Region((-300.0, -300.0, -90.0), (-15.0, -1.0, -1.0), "box")
    assert tight.contains((zero["X"], zero["Y"], -45.0)) and tight.contains((zero["X"], zero["Y"] + 20, -45.0))
    with pytest.raises(jobrun.JobRefused):
        jobrun.precheck(plan, tight, jobrun.default_rates())
    jobrun.precheck(plan, Region((-300.0, -300.0, -90.0), (-1.0, -1.0, -1.0), "box"), jobrun.default_rates())
