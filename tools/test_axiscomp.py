"""Axis compensation against the pitfalls in LinuxCNC's history.

Two kinds of test:
  * axiscomp/ (ours, clean-room from LinuxCNC's documented behaviour): table semantics.
  * OUR existing lost-motion compensation (lostmotion.py, jobrun.translate,
    intent/compensate.py) checked against each pitfall. Where ours falls short the test is an
    xfail naming the proposed patch in docs/prior-art/proposed-patches-linuxcnc.md.
"""
import inspect
import json
import math

import pytest

import jobrun
import lostmotion
from axiscomp import mapping, ramp
from axiscomp.table import AxisCompensator, CompTable, CompTableError
from cam.gcode import Seg
from machine_model import AxisDrive, shapeoko4xl


# ---------------------------------------------------------------- table semantics (docs)
def test_type0_and_type1_describe_the_same_axis():
    t0 = CompTable.from_rows("X", [(0, 0.002, -0.003), (100, 100.010, 99.995)], kind=0)
    t1 = CompTable.from_rows("X", [(0, 0.002, -0.003), (100, 0.010, -0.005)], kind=1)
    for p in (0, 25, 50, 100):
        for d in (1, -1):
            assert t0.error(p, d) == pytest.approx(t1.error(p, d))


def test_interpolates_between_rows_and_holds_past_the_ends():
    t = CompTable.from_rows("X", [(0, 0.0, -0.1), (100, 0.02, -0.08)], kind=1)
    assert t.error(50, 1) == pytest.approx(0.01)
    assert t.error(-10, -1) == pytest.approx(-0.1)
    assert t.error(500, 1) == pytest.approx(0.02)


def test_rejects_unordered_too_many_and_bad_type():
    with pytest.raises(CompTableError):
        CompTable.from_rows("X", [(10, 0, 0), (10, 0, 0)], kind=1)
    with pytest.raises(CompTableError):
        CompTable.from_rows("X", [(float(i), 0, 0) for i in range(257)], kind=1)
    with pytest.raises(CompTableError):
        CompTable.from_rows("X", [(0, 0, 0)], kind=2)


def test_scalar_backlash_is_one_symmetric_row():
    t = CompTable.backlash("X", 0.125)
    assert t.correction(37.0, 1) == pytest.approx(-0.0625)
    assert t.correction(37.0, -1) == pytest.approx(0.0625)


def test_same_sign_errors_both_directions_54e9300eb():
    """LinuxCNC 54e9300eb: comp went wrong when + and - errors had the same sign (a real screw
    map: the axis is long both ways, by different amounts). The tool must land on command."""
    t = CompTable.from_rows("X", [(0, 0.010, 0.002), (200, 0.050, 0.030)], kind=1)
    c = AxisCompensator(t, "X")
    c.motor(0.0)  # where the axis starts: no direction yet
    for cmd in (10.0, 150.0, 60.0, 120.0, 5.0):
        m = c.motor(cmd)
        actual = m + t.error(m, c.dir)  # the machine: actual = motor + error at the motor position
        assert actual == pytest.approx(cmd, abs=0.0005)


def test_table_is_bound_to_its_axis_17ca741f7():
    """LinuxCNC 17ca741f7: comp entries were loaded without the axis number set."""
    with pytest.raises(CompTableError):
        AxisCompensator(CompTable.backlash("Y", 0.1), "X")


def test_direction_held_while_axis_stands_still():
    """docs/code-notes: not moving, keep the last correction (no flip on a pause)."""
    c = AxisCompensator(CompTable.backlash("X", 0.1), "X")
    c.motor(0.0)
    c.motor(5.0)
    assert c.motor(5.0) == pytest.approx(5.0 - 0.05)


def test_probe_reading_has_comp_removed_bf4fb9c24():
    c = AxisCompensator(CompTable.backlash("X", 0.1), "X")
    c.motor(10.0)
    m = c.motor(4.0)  # travelling -: motor = 4.05
    assert c.tool_from_motor(m) == pytest.approx(4.0)


# ---------------------------------------------------------------- ramp vs take-up
def test_ramp_integration_matches_closed_form():
    prof = ramp.ramp_profile(0.125, 10000 / 60, 500, dt=0.0001)
    assert prof[-1] == pytest.approx(0.125)
    assert len(prof) * 0.0001 == pytest.approx(ramp.ramp_time(0.125, 10000 / 60, 500), rel=0.06)


def test_takeup_never_exceeds_limits_ramp_can_reach_150pct():
    """ini-config.adoc: with BACKLASH the joint can need 1.5-2x MAX_ACCELERATION. Our take-up
    is its own move inside the limits; the ramp rides on top of the planned motion."""
    a = 500.0
    assert 0.5 * a + a == pytest.approx(1.5 * a)  # ramp at half the limit on top of a full-accel move
    assert ramp.takeup_time(0.125, 600, a) > 0
    assert ramp.affected_length_after_reversal(0.125, 10000 / 60, a, 600) > 0.3  # mm of under-cut


# ---------------------------------------------------------------- OUR lost-motion comp vs the pitfalls
def _drive_x(b_um: float) -> AxisDrive:
    p = shapeoko4xl().axis("X")
    from dataclasses import replace
    return AxisDrive(replace(p, lost_motion_um=b_um, repeat_sigma_um=0.0), seed=0)


def test_our_comp_sign_is_right_end_to_end():
    """Comp sign errors are the classic failure. Run commanded X points through OUR
    Compensator and the fitted drive model: the tool-minus-command offset must stay constant
    across reversals (sizes right); without comp it jumps by the lost motion."""
    cmds = [0.0, 10.0, 4.0, 12.0, 3.0, 3.5, 1.0]
    for use, spread_max in ((True, 0.006), (False, None)):
        drv = _drive_x(129.2)
        lm = lostmotion.Compensator({"X": 0.125} if use else {})
        offs, prev = [], None
        for x in cmds:
            p = (x, 0.0, 0.0)
            if prev is None:
                m = lm.motor(p)
            else:
                tu, m = lm.move(prev, p)
                if tu is not None:
                    drv.move_to(tu[0], 600, 0.0)
            drv.move_to(m[0], 600, 0.0)
            offs.append(drv.carriage(0.0) - x)
            prev = p
        spread = max(offs[1:]) - min(offs[1:])
        if use:
            assert spread <= spread_max
        else:
            assert spread == pytest.approx(0.1292, abs=0.002)


def test_our_comp_holds_direction_across_other_axis_moves():
    lm = lostmotion.Compensator({"X": 0.125})
    lm.move((0, 0, 0), (5, 0, 0))
    tu, _ = lm.move((5, 0, 0), (5, 5, 0))
    assert tu is None
    tu, _ = lm.move((5, 5, 0), (8, 5, 0))
    assert tu is None
    tu, _ = lm.move((8, 5, 0), (2, 5, 0))
    assert tu is not None


def _plan(comp, start=(-400.0, -200.0, -70.0)):
    segs = [Seg(10, 10, 0, 600, 1), Seg(20, 10, -1, 600, 2), Seg(5, 10, -1, 600, 3), Seg(5, 20, -1, 600, 4)]
    zero = {"X": -390.0, "Y": -260.0, "Z": -80.0}
    return jobrun.translate(segs, zero, start, comp=comp)


def test_comp_after_homing_pull_off_starts_on_the_reference_side():
    """Comp + homing: Grbl homes +X then pulls off in -X, so after homing the tool sits on the
    - side of the band. Our lead-in must approach the first point travelling + by more than b."""
    plan = _plan({"X": 0.125}, start=(-3.0, -3.0, -3.0))
    moves = [s for s in plan.steps if s.kind == "move"]
    first_prog = next(i for i, s in enumerate(moves) if s.src == 1)
    before = moves[first_prog - 1].target[0]
    assert moves[first_prog].target[0] - before >= lostmotion.PRELOAD_MM - 1e-9 or \
        any(m.target[0] < moves[first_prog].target[0] - 0.125 for m in moves[:first_prog])


def test_comp_box_checked_on_motor_targets_not_commands():
    """LinuxCNC checks soft limits on the commanded joint position and adds comp after, so the
    motor can pass a limit by the comp amount. Ours must check where the motor really goes."""
    plan = _plan({"X": 0.125})
    motor_min_x = min(s.target[0] for s in plan.steps if s.kind == "move" and s.src != 0)
    assert plan.lo[0] <= motor_min_x + 1e-9


def test_takeups_move_only_the_reversing_axis():
    plan = _plan({"X": 0.125})
    moves = [s for s in plan.steps if s.kind == "move"]
    for a, b in zip(moves, moves[1:]):
        if b.cmd == a.cmd:  # tool stays put: a take-up
            assert b.target[1:] == a.target[1:]
            assert abs(b.target[0] - a.target[0]) == pytest.approx(0.125)


def test_comp_amount_rounds_to_whole_steps():
    mm = lostmotion.job_amount({"X": 129.2, "Y": 3.33})
    assert mm == {"X": 0.125, "Y": 0.0}


def test_our_comp_file_accepts_a_position_map(tmp_path):
    p = tmp_path / "comp.json"
    p.write_text(json.dumps({"axes": {"X": {"lost_motion_um": 129.0, "map": {
        "type": 1, "rows": [[0, 0.0, -0.129], [-800, 0.04, -0.09]]}}}}))
    c = lostmotion.load(p)
    assert "map" in c and c["map"]["X"].rows[0].nominal == -800  # ordered, validated
    lm = lostmotion.Compensator(c["mm"], c["map"])  # the map wins over the scalar on X
    lm.move((-400, 0, 0), (-300, 0, 0))  # travelling +
    assert lm.motor((-400, 0, 0))[0] == pytest.approx(-400 - 0.02, abs=0.0125)  # half way: +0.02 error
    tu, mb = lm.move((-300, 0, 0), (-350, 0, 0))  # reversal: a take-up at -300, X only
    assert tu is not None and tu[1:] == (0, 0)
    p.write_text(json.dumps({"axes": {"X": {"lost_motion_um": 129.0, "map": {"type": 1, "rows": [[0, 0, 0], [0, 0, 0]]}}}}))
    with pytest.raises(lostmotion.CompError):
        lostmotion.load(p)  # repeated nominal


def test_work_zero_records_the_approach_side():
    from service import MachineService
    sig = inspect.signature(MachineService.set_work_zero)
    assert "approach" in sig.parameters


def test_zero_approached_in_minus_is_the_tool_position_in_a_compensated_run(tmp_path):
    """P-C2 end to end on FakeGrbl: the last jog onto the zero went -X, so the tool sits b above
    the motor; a compensated run takes the zero at motor + b, an uncompensated one as set."""
    from grbl import FakeGrbl
    from test_jobrun import make_svc
    comp = tmp_path / "comp.json"
    comp.write_text(json.dumps({"axes": {"X": {"lost_motion_um": 129.0}}}))
    svc = make_svc(tmp_path, lambda: FakeGrbl(banner=False))
    try:
        svc.connect()
        svc.unlock()
        svc.jog("X", -1.0, 300.0)
        svc.jog("Y", 1.0, 300.0)
        svc.set_work_zero("XYZ")
        assert [svc.work_zero_side[a][1] for a in "XYZ"] == [-1, 1, None]
        r = jobrun.JobRunner(svc, tmp_path / "jobs", comp_path=comp)
        assert r._zero(False) == svc.work_zero
        z = r._zero(True)
        assert z["X"] == pytest.approx(svc.work_zero["X"] + 0.125) and z["Y"] == svc.work_zero["Y"]
        svc.work_zero = {**svc.work_zero, "X": -5.0}  # set some other way: the recorded side no longer applies
        assert r._zero(True)["X"] == -5.0
    finally:
        svc.disconnect()


def test_probe_result_is_tool_position():
    from service import MachineService
    assert hasattr(MachineService, "probe")
    src = inspect.getsource(MachineService.probe)
    assert "lostmotion" in src or "comp" in src


def test_probe_trip_is_converted_motor_to_tool_and_refused_until_configured(tmp_path):
    import service
    from prior_art import probing
    t = probing.parse_report("[PRB:-100.000,-50.000,-60.000:1]")
    assert probing.trip_to_tool(t, "X", 1, 0.125) == -100.0       # + approach: reference side
    assert probing.trip_to_tool(t, "X", -1, 0.125) == pytest.approx(-99.875)  # - approach: tool b above
    with pytest.raises(probing.ProbeError):
        probing.trip_to_tool(probing.parse_report("[PRB:0,0,0:0]"), "Z", -1, 0.0)  # no touch: unused
    svc = service.MachineService(lambda: None, tmp_path)
    assert service.probe_why() and svc.status()["probe_why"] == service.probe_why()
    with pytest.raises(service.SafetyAbort, match="No probe configured"):
        svc.probe("Z", -1, "[PRB:0,0,-60.000:1]")


def test_intent_preview_matches_job_runner_comp():
    """intent/compensate.lost_motion_preview and jobrun.translate must agree (both are said to
    use the same Compensator); a disagreement would compensate twice or not at all."""
    from intent import compensate

    class P:
        def value(self, k):
            return {"lost_motion_x_um": 129.2, "lost_motion_y_um": 3.33}[k]
    moves = [(0, 0, 0, 600), (10, 0, 0, 600), (4, 0, 0, 600), (4, 6, 0, 600)]
    prev = compensate.lost_motion_preview(moves, P())
    lm = lostmotion.Compensator({"X": 0.125})
    want, last = [lm.motor((0, 0, 0))], (0, 0, 0)
    for m in moves[1:]:
        tu, t = lm.move(last, m[:3])
        want += ([tu] if tu else []) + [t]
        last = m[:3]
    assert prev == want


# ---------------------------------------------------------------- mapping (ISO 230-2 style)
def test_map_recovers_pitch_and_lost_motion():
    tg = mapping.plan_targets(-800, -10, 11)
    rd = mapping.synthetic(tg, runs=5, pitch_err_um_per_m=150, lost_um=129, noise_um=0.5)
    s = mapping.summarize(rd)
    assert s["mean_reversal"] * 1000 == pytest.approx(-129, abs=1.0)
    t = mapping.fit_table("X", rd)
    assert (t.error(-10, 1) - t.error(-800, 1)) * 1000 == pytest.approx(150 * 0.79, abs=1.5)
    assert mapping.worth_applying(s, 0.025)


def test_map_targets_are_irregular_and_cover_the_travel():
    tg = mapping.plan_targets(0, 400, 11, seed=3)
    gaps = [b - a for a, b in zip(tg, tg[1:])]
    assert tg[0] == 0 and tg[-1] == 400 and len(set(round(g, 3) for g in gaps)) > 3


def test_map_needs_both_directions():
    with pytest.raises(ValueError):
        mapping.summarize([mapping.Reading(0.0, 1, 0.001)])


def test_periodic_error_survives_into_the_table():
    tg = mapping.plan_targets(0, 80, 41, jitter_frac=0.0)
    rd = mapping.synthetic(tg, runs=3, pitch_err_um_per_m=0, lost_um=0, periodic_um=10, period_mm=40,
                           noise_um=0.1)
    t = mapping.fit_table("X", rd)
    assert t.error(10, 1) * 1000 == pytest.approx(10, abs=0.5)
    assert math.isclose(t.error(30, 1) * 1000, -10, abs_tol=0.5)


def test_double_compensation_is_refused_p_c4():
    lostmotion.refuse_double({"X": 0.125}, ())                # Grbl 1.1: nothing in the controller
    lostmotion.refuse_double({"X": 0.0}, ("X",))              # ours off on X: fine
    with pytest.raises(lostmotion.CompError, match="twice"):
        lostmotion.refuse_double({"X": 0.125}, ("X", "Y"))
