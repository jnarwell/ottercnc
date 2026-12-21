"""Resume-at-line (safe re-entry) and MDI (typed lines become plans or refusals)."""
import pytest

import mdi
import resume
from cam.gcode import Seg
from jobrun import JOB_LINE, JobRefused, JobRunner
from test_jobrun import fake_svc, finished, home_and_zero, job_lines, wait_for, write_job  # noqa: F401


def text_ops():
    return "\n".join([
        "(resume test)", "G21 G90 G17 G94", "(Pocket A)", "G1 X0 Y0 Z3 F2000", "G1 Z-0.5 F300",
        "G1 X10 Y0 F1200", "G1 X10 Y10 F1200", "G1 Z3 F500", "(Pocket B)", "G1 X20 Y0 F2000",
        "G1 Z-0.5 F300", "G1 X30 Y0 F1200", "G1 X30 Y10 F1200", "G1 Z3 F500", "M2"]) + "\n"


# ---------------------------------------------------------------- resume: pure
def test_entry_is_where_the_tool_was_before_the_line():
    segs = [Seg(0, 0, 3, 2000, 4), Seg(0, 0, -0.5, 300, 5), Seg(10, 0, -0.5, 1200, 6), Seg(10, 10, -0.5, 1200, 7)]
    e = resume.entry_for(segs, 7)
    assert e.point == (10, 0, -0.5) and e.clear_z == 3 and e.plunge_f == 300 and e.line == 7
    rest = resume.resume_segs(segs, e)
    assert [(s.x, s.y, s.z) for s in rest[:3]] == [(10, 0, 3), (10, 0, -0.5), (10, 10, -0.5)]


def test_entry_refuses_the_ends():
    segs = [Seg(0, 0, 3, 2000, 4), Seg(0, 0, -0.5, 300, 5)]
    with pytest.raises(resume.ResumeRefused, match="whole job"):
        resume.entry_for(segs, 1)
    with pytest.raises(resume.ResumeRefused, match="after the job's last move"):
        resume.entry_for(segs, 99)
    with pytest.raises(resume.ResumeRefused):
        resume.entry_for(segs, True)


def test_operations_from_comments():
    from cam import gcode
    from jobrun import strip_comments
    t = text_ops()
    ops = resume.operations(t, gcode.parse(strip_comments(t)))
    assert [o["label"] for o in ops] == ["Pocket B"] and ops[0]["line"] == 10


# ---------------------------------------------------------------- resume: runner
@pytest.fixture
def loaded(fake_svc, tmp_path):
    jid = write_job(tmp_path / "jobs", "res", text_ops())
    home_and_zero(fake_svc)
    r = JobRunner(fake_svc, tmp_path / "jobs")
    r.load(jid)
    return fake_svc, r


def test_resume_air_retracts_then_xy_then_plunges(loaded):
    svc, r = loaded
    for _ in range(9):
        svc.jog("Z", -5.0, 1000)  # Z -48: below the clear height, so the retract shows
    r.start("air", from_line=12)
    assert wait_for(lambda: finished(r))
    assert r.prog["state"] == "done", r.prog
    pts = [tuple(float(v) for v in JOB_LINE.match(x).groups()[:3]) for x in job_lines(svc.fakes[0])]
    z = svc.work_zero
    clear = z["Z"] + 3 + r.air_mm + 0.5  # job top + the air lift
    assert pts[0][2] == pytest.approx(clear)  # 1: retract first, XY unchanged
    assert pts[0][:2] == pytest.approx((-3.0, -3.0)) and svc.status()["mpos"][2] != -48.0
    assert pts[1] == pytest.approx((z["X"] + 20, z["Y"] + 0, clear))  # 2: over the entry point
    assert pts[2] == pytest.approx((z["X"] + 20, z["Y"] + 0, z["Z"] - 0.5 + r.air_mm + 0.5))  # 3: plunge
    assert all(p[0] >= z["X"] + 20 - 1e-6 for p in pts)  # nothing of Pocket A


def test_resume_real_pauses_for_the_spindle_before_the_plunge(loaded):
    svc, r = loaded
    r.start("real", confirm=True, from_line=12)
    assert wait_for(lambda: r.prog.get("state") == "paused")
    assert resume.SPINDLE_PROMPT in r.prog["pause"]
    pts = [tuple(float(v) for v in JOB_LINE.match(x).groups()[:3]) for x in job_lines(svc.fakes[0])]
    assert min(p[2] for p in pts) > svc.work_zero["Z"] + 2.9  # nothing below the clear height yet
    r.continue_()
    assert wait_for(lambda: finished(r))
    assert r.prog["state"] == "done"


def test_resume_needs_the_air_cut_when_gated(loaded):
    svc, r = loaded
    with pytest.raises(JobRefused, match="air cut first"):
        r.start("real", confirm=True, from_line=12, require_gates=True)
    with pytest.raises(JobRefused, match="resume"):
        r.start("air", from_line=1)


def test_resume_points(loaded):
    svc, r = loaded
    got = r.resume_points()
    assert got["ops"][0]["label"] == "Pocket B" and got["first_line"] == 4


# ---------------------------------------------------------------- MDI
def test_mdi_motion_becomes_a_one_step_sequence():
    body, m, _ = mdi.parse("G1 X10 Y-5 F600")
    assert body["steps"] == [{"kind": "to", "x": 10, "y": -5, "feed": 600}] and body["frame"] == "work"
    body, m, _ = mdi.parse("G91 G0 Z2", m)
    assert body["steps"] == [{"kind": "by", "dz": 2}] and body["frame"] == "machine" and m.relative
    body, _, _ = mdi.parse("G53 G90 X-400 (to the middle)")
    assert body["frame"] == "machine" and body["steps"][0] == {"kind": "to", "x": -400}
    body, _, _ = mdi.parse("G4 P1.5")
    assert body["steps"] == [{"kind": "wait", "s": 1.5}]
    assert mdi.parse("G91")[0] is None


@pytest.mark.parametrize("line,why", [
    ("M3 S10000", "spindle"), ("G92 X0", "Work zero"), ("G10 L20 P1 X0", "work zero"), ("$H", "settings are never written"),
    ("$110=50000", "settings are never written"), ("G38.2 Z-10 F50", "probing"), ("G2 X10 Y0 I5", "arcs"), ("G20", "inches"),
    ("G1 X10", "needs a feed"), ("G28", "G28"), ("M6 T2", "tool changes"), ("X1 X2", "twice"), ("hello", "not understood"),
    ("G53 G91 X1", "G53"), ("", "line"), ("G4 P100", "0..60"),
])
def test_mdi_refuses_with_a_reason(line, why):
    with pytest.raises(mdi.MdiRefused, match=why):
        mdi.parse(line)
