"""M2 / M30 end the program (imported G-code from other CAM ends with M30); M3-M8 stay refused."""
import pytest

from cam.gcode import GcodeRefused, parse

HEAD = "G21 G90\nG0 Z5\nG0 X0 Y0\nG1 Z-0.5 F200\nG1 X20 F600\n"


@pytest.mark.parametrize("end", ["M30", "M2", "M02", "m30", "M30 (end)", "N90 M30"])
def test_program_end_is_accepted_and_ends_the_program(end):
    segs = parse(HEAD + end + "\nG1 X99 F600\n%\n")
    assert [s.x for s in segs] == [0.0, 0.0, 20.0]  # the X99 after the end is not read


@pytest.mark.parametrize("line", ["M3 S10000", "M3", "M4", "M03", "M8", "M7", "M6 T1", "M31", "M300"])
def test_spindle_coolant_toolchange_still_refused(line):
    with pytest.raises(GcodeRefused):
        parse(HEAD + line + "\n")


def test_a_move_on_the_end_line_is_refused():
    with pytest.raises(GcodeRefused, match="program-end"):
        parse(HEAD + "G1 X5 M30\n")


def test_jobrun_streams_parsed_segments_not_the_lines_after_m30(tmp_path):
    """The runner sends lines it generates from the parsed segments (G53 G21 G94 G1 ...), never
    the job's own text: what follows M30 (a move, a spindle word) cannot reach the controller."""
    from grbl import FakeGrbl
    from jobrun import JOB_LINE, JobRunner
    from test_jobrun import finished, home_and_zero, make_svc, wait_for, write_job
    svc = make_svc(tmp_path, lambda: FakeGrbl(banner=False))
    try:
        home_and_zero(svc)
        text = HEAD + "G1 Z3 F200\nM30\nG1 X99 F600\nM3 S10000\n%\n"
        r = JobRunner(svc, tmp_path / "jobs")
        r.load(write_job(tmp_path / "jobs", "m30", text))
        plan, _ = r.plan("air")
        assert all(JOB_LINE.match(x) for x in plan.lines if x.startswith("G"))
        r.start("air", confirm=True)
        assert wait_for(lambda: finished(r), 20) and r.prog["state"] == "done", r.prog
        sent = svc.fakes[-1].received
        xs = [float(x.split("X")[1].split()[0]) for x in sent if x.startswith("G53") and " X" in x]
        assert max(xs) <= -400.0 + 20.0 + 1e-6  # work X never past 20: X99 was not read
        assert not any("M3" in x or "S1" in x or x.startswith("%") for x in sent)
    finally:
        if svc.link:
            svc.disconnect()
