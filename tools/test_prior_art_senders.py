"""Regression tests: failures users reported in other CNC senders, replayed against OUR sender.

Every test names the report (gSender = Sienci-Labs/gsender, bCNC = vlachoudis/bCNC, CNCjs =
cncjs/cncjs; #n = issue/PR, hex = commit). docs/prior-art/sender-failures.md has the full table.
Passing = we are not exposed (and must stay so). xfail = we ARE exposed today; the reason says
how, and docs/prior-art/proposed-patches-senders.md has the patch (the files involved belong to
other agents right now). FakeGrbl / SimGrbl / prior_art.simmodal.ModalSim only: no ports.
"""
import re
import threading
import time
from pathlib import Path

import pytest

import moveplan
import service
from cam import gcode
from cam.gcode import Seg
from grbl import FakeGrbl, GrblError
from jobrun import JOB_LINE, JobRefused, JobRunner, Region, default_rates, fmt_line, precheck, strip_comments, translate
import resume as recovery  # the one resume implementation (prior_art/recovery.py was merged into it)
from prior_art import estimate, modal
from prior_art.simmodal import ModalSim
from safety import SafetyAbort
from service import Busy, homed_box
from simgrbl import SimGrbl
from test_jobrun import finished, home_and_zero, job_lines, job_text, make_svc, wait_for, write_job, zigzag

GRBL_LINE_BUFFER = 80  # grbl protocol.h LINE_BUFFER_SIZE (a fact of the firmware, not code)
STUDIO = Path(__file__).parent / "studio"


@pytest.fixture
def fake_svc(tmp_path):
    s = make_svc(tmp_path, lambda: FakeGrbl(banner=False))
    yield s
    wait_for(lambda: s.st.busy is None, 10)  # a stopped run lets go of the machine first
    if s.link:
        s.disconnect()


@pytest.fixture
def sim_svc(tmp_path):
    s = make_svc(tmp_path, lambda: SimGrbl(banner=False))
    yield s
    wait_for(lambda: s.st.busy is None, 10)  # a stopped run lets go of the machine first
    if s.link:
        s.disconnect()


def air_runner(svc, tmp_path, text, name="j"):
    jid = write_job(tmp_path / "jobs", name, text)
    svc.connect()
    svc.unlock()
    svc.set_work_zero("XYZ")
    r = JobRunner(svc, tmp_path / "jobs")
    r.load(jid)
    return r


# ============================================================ streaming and buffers
def test_no_line_can_overflow_grbls_line_buffer_cncjs_133_bcnc_4ad057a():
    """CNCjs #133 (status bytes counted into the RX buffer), bCNC 4ad057a (a line longer than the
    controller's buffer blocked the stream). We send one line at a time and every line is ours:
    the longest possible one still fits Grbl's 80-byte line buffer."""
    worst = fmt_line((-865.0, -456.0, -95.0), 99999)
    assert len(worst) + 1 < GRBL_LINE_BUFFER
    assert len(service.move_line("Z", -5.0, 1000.0)) + 1 < GRBL_LINE_BUFFER


def test_send_response_never_has_two_lines_outstanding_cncjs_252(sim_svc, tmp_path):
    """Character-counting senders keep ~15 lines ahead (CNCjs #252 asks for send-response for
    exactly that reason, #1098/#1099 are its side effects). Ours waits for each ok."""
    r = air_runner(sim_svc, tmp_path, job_text(zigzag(30, w=3.0, step=0.5)))
    sim = sim_svc.fakes[0]
    outstanding = []
    orig = sim.write

    def spy(data):
        if not data.startswith((b"?", b"!", b"~")) and len(data) > 1:
            outstanding.append(len(sim.pending))
        orig(data)
    sim.write = spy
    r.start("air")
    assert wait_for(lambda: finished(r), 60)
    assert r.prog["state"] == "done" and max(outstanding) <= 0


def test_long_comment_and_comment_last_line_cncjs_650_gsender_1017(fake_svc, tmp_path):
    """CNCjs #650: a 300-character Fusion comment hung the stream. gSender #1017: a comment as the
    last line raised a bogus error at job end. Comments never reach the controller here."""
    text = "(" + "x" * 300 + ")\n" + job_text(zigzag(4)) + "(the end)\n"
    r = air_runner(fake_svc, tmp_path, text)
    r.start("air")
    assert wait_for(lambda: finished(r))
    assert r.prog["state"] == "done" and r.prog["error"] is None
    assert not any("(" in x or len(x) >= GRBL_LINE_BUFFER for x in fake_svc.fakes[0].received)


def test_source_line_numbers_survive_comments_and_blank_lines_gsender_588_cncjs_1095():
    """gSender #588 and CNCjs #1095: errors and progress pointed at the wrong line."""
    text = "(a (nested) header)\n\n; note\nG21 G90\nG0 Z3\n\nG0 X1 Y1 (go)\n(x)\nG1 Z-1 F300\n"
    segs = gcode.parse(strip_comments(text))
    assert [s.line for s in segs] == [7, 9]


@pytest.mark.parametrize("src,pause", [("M0", True), ("M00", True), ("M01", True), ("m1", True),
                                       ("M2", False), ("M30", False)])
def test_pause_words_with_leading_zeros_gsender_825(src, pause):
    import jobrun
    assert (jobrun.pause_lines(f"G0 Z3\n{src}\n") == [2]) is pause


@pytest.mark.parametrize("line,why", [("G2 X10 Y0 R5 F300", "word R"), ("G18", "G18"), ("G20", "G20"),
                                      ("T2 M6", "T2"), ("M06", "M06"), ("G92 X0", "G92"), ("G10 L20 X0", "G10"),
                                      ("G38.2 Z-10 F50", "G38")])
def test_unsupported_codes_refused_at_load_not_mid_job_cncjs_175_bcnc_1962(line, why):
    """CNCjs #175 (error on an R arc, streaming went on), bCNC #1962 (G19 arc error 33 mid-job),
    CNCjs #140 / gSender 03cb60821 (inch state), gSender #757 / #819 (M6 handling): our parser
    refuses these at load with the line, before anything moves."""
    with pytest.raises(gcode.GcodeRefused, match=why):
        gcode.parse(f"G21 G90\nG0 Z3\nG0 X0 Y0\n{line}\n")


def test_lowercase_and_packed_words_parse_cncjs_226():
    segs = gcode.parse("g21g90\ng0z3\ng0x1.5y-2\ng01 z-.5 f300\n")
    assert (segs[-1].x, segs[-1].y, segs[-1].z, segs[-1].f) == (1.5, -2.0, -0.5, 300.0)


def test_full_circle_arc_is_a_full_circle():
    segs = gcode.parse("G21 G90\nG0 Z1\nG0 X10 Y0\nG2 X10 Y0 I-10 J0 F600\n")
    arc = [s for s in segs if s.line == 4]
    length = sum(((b.x - a.x) ** 2 + (b.y - a.y) ** 2) ** 0.5 for a, b in zip(segs[-len(arc) - 1:], arc))
    assert length == pytest.approx(2 * 3.14159265 * 10, rel=1e-3)


# ============================================================ errors, alarms, stop
class ErrorAt(SimGrbl):
    """Answers error:33 to the n-th job line (Grbl rejecting a block mid-program)."""
    def __init__(self, n, **kw):
        super().__init__(**kw)
        self.n = n

    def _write(self, data):
        line = data.decode(errors="replace").strip().upper()
        if line.startswith("G53") and sum(1 for x in self.received if x.startswith("G53")) + 1 == self.n:
            self.received.append(line)
            self.out.put(b"error:33\r\n")
            return
        super()._write(data)


def test_error_mid_job_stops_the_machine_too_cncjs_1098_175(tmp_path):
    """CNCjs #1098: on an error only the sender paused; Grbl ran the 15+ lines already streamed.
    Here an error ends the job and, the machine still moving, it is stopped (hold + reset)."""
    svc = make_svc(tmp_path, lambda: ErrorAt(20, banner=False))
    try:
        r = air_runner(svc, tmp_path, job_text(zigzag(80, w=20.0, step=0.5)))
        r.start("air")
        assert wait_for(lambda: finished(r), 30)
        assert r.prog["state"] == "stopped" and "error:33" in r.prog["error"]
        sim = svc.fakes[0]
        assert wait_for(lambda: not sim.blocks, 3)  # nothing left running in the planner
        assert sum(1 for x in sim.received if x.startswith("G53")) == 20  # nothing sent after it
    finally:
        svc.disconnect()


def test_alarm_line_with_idle_status_blocks_motion_cncjs_596(fake_svc):
    """CNCjs #596: a soft-limit ALARM line was missed because status still said Idle."""
    fake_svc.connect()
    fake_svc.unlock()
    fake_svc.fakes[0].out.put(b"ALARM:2\r\n")
    assert wait_for(lambda: fake_svc.link.alarm == "ALARM:2", 2)
    with pytest.raises(GrblError, match="alarm"):
        fake_svc.jog("X", 1.0, 300.0)


def test_check_mode_controller_refused_at_connect_gsender_504(tmp_path):
    class InCheck(FakeGrbl):
        def _status(self):
            return super()._status().replace(b"<Idle", b"<Check")
    svc = make_svc(tmp_path, lambda: InCheck(banner=False))
    with pytest.raises(SafetyAbort, match="Check"):
        svc.connect()


def test_normal_end_of_job_sends_no_reset_cncjs_137(fake_svc, tmp_path):
    """CNCjs #137: a Ctrl-X at the end of every job sometimes landed mid-move (ALARM:3)."""
    r = air_runner(fake_svc, tmp_path, job_text(zigzag(6)))
    r.start("air")
    assert wait_for(lambda: finished(r))
    assert r.prog["state"] == "done" and "\x18" not in fake_svc.fakes[0].received


def test_stop_flushes_buffered_lines_bcnc_1469(sim_svc, tmp_path):
    """bCNC #1469: STOP went to Hold, and the buffered lines ran on after the next press."""
    r = air_runner(sim_svc, tmp_path, job_text(zigzag(60, w=20.0, step=0.5)))
    r.start("air")
    assert wait_for(lambda: r.prog.get("n", 0) >= 10, 10)
    r.abort()
    assert wait_for(lambda: finished(r), 5)
    sim = sim_svc.fakes[0]
    assert not sim.blocks and not sim.pending
    p = sim_svc.status()["mpos"]
    time.sleep(0.4)
    assert sim_svc.status()["mpos"] == p


def test_stop_during_m0_pause_cannot_be_continued_cncjs_1096(fake_svc, tmp_path):
    r = air_runner(fake_svc, tmp_path, job_text(zigzag(6), pause_after=2))
    r.start("air")
    assert wait_for(lambda: r.prog.get("state") == "paused")
    r.abort()
    assert wait_for(lambda: finished(r))
    with pytest.raises(JobRefused):
        r.continue_()


def test_m0_pauses_once_after_the_machine_reaches_it_cncjs_1097_1099(sim_svc, tmp_path):
    """CNCjs #1099/#1097: the pause fired when the M0 was SENT (machine still running the moves
    before it), and sometimes needed two resumes. Here: paused only once the machine is still at
    the move before the M0, and one Continue finishes the job."""
    moves = zigzag(12, w=10.0, step=1.0)
    r = air_runner(sim_svc, tmp_path, job_text(moves, pause_after=8))
    r.start("air")
    assert wait_for(lambda: r.prog.get("state") == "paused", 30)
    sim = sim_svc.fakes[0]
    assert not sim.blocks  # nothing still executing
    assert sim_svc.status()["state"] == "Idle"
    r.continue_()
    assert wait_for(lambda: finished(r), 30)
    assert r.prog["state"] == "done"


def test_controls_refused_while_a_job_is_paused_cncjs_1090(fake_svc, tmp_path):
    """CNCjs #1090: console/spindle/macro commands sent during a paused job ran inside the
    program after resume. Here the job holds the machine: other actions are refused."""
    r = air_runner(fake_svc, tmp_path, job_text(zigzag(6), pause_after=2))
    r.start("air")
    assert wait_for(lambda: r.prog.get("state") == "paused")
    for act in (lambda: fake_svc.jog("X", 1.0, 300.0), fake_svc.unlock, lambda: fake_svc.set_work_zero("Z")):
        with pytest.raises(Busy):
            act()
    r.continue_()
    assert wait_for(lambda: finished(r))


def test_feed_override_bytes_never_corrupt_lines_gsender_377(sim_svc, tmp_path):
    """gSender #377: using feed override mid-job produced error 24/2/33 at random lines."""
    r = air_runner(sim_svc, tmp_path, job_text(zigzag(60, w=10.0, step=0.5)))
    r.start("air")
    assert wait_for(lambda: r.prog.get("n", 0) >= 5, 10)
    for op in ("-10", "-1", "+1", "-10", "100") * 4:
        r.feed(op)
        time.sleep(0.02)
    assert wait_for(lambda: finished(r), 60)
    assert r.prog["state"] == "done"
    assert all(JOB_LINE.match(x) for x in job_lines(sim_svc.fakes[0]))


def test_disconnect_mid_job_stops_and_says_so_bcnc_629_1808(tmp_path):
    """bCNC #629/#1808: a lost USB link was not noticed. Here the watchdog trips and the job ends."""
    class Unplugged(SimGrbl):
        def readline(self):
            if sum(1 for x in self.received if x.startswith("G53")) >= 8:
                raise OSError(6, "Device not configured")
            return super().readline()
    svc = make_svc(tmp_path, lambda: Unplugged(banner=False))
    try:
        r = air_runner(svc, tmp_path, job_text(zigzag(60, w=10.0, step=0.5)))
        r.start("air")
        assert wait_for(lambda: finished(r), 25)
        assert r.prog["state"] == "stopped" and svc.wd.tripped
    finally:
        svc.wd and svc.wd.stop()
        svc.link = None


def test_work_zero_forgotten_after_stop_so_no_job_runs_on_a_stale_zero_bcnc_1035_1208(fake_svc, tmp_path):
    """bCNC #1035/#1208, gSender #118: after a stop the WCS changed or reverted to G54 and the
    next run cut in the wrong place. Ours forgets the zero after a STOP: nothing runs until set."""
    r = air_runner(fake_svc, tmp_path, job_text(zigzag(4)))
    fake_svc.stop("test")
    time.sleep(0.4)
    fake_svc.rearm()
    assert fake_svc.work_zero == {"X": None, "Y": None, "Z": None}
    with pytest.raises(JobRefused, match="work zero"):
        r.plan("air")


# ============================================================ modal state left by others
def test_job_lines_carry_their_own_frame_units_and_feed_bcnc_1208_cncjs_469():
    """G53 ignores G91, G54-59, G92 and the tool-length offset (grbl gcode.c, absolute override);
    G21 and F are on every line. So G91/G92/G55/inch leftovers cannot move our tool elsewhere."""
    p = translate([Seg(0, 0, 3, 1000, 1), Seg(10, 0, -1, 300, 2), Seg(10, 10, -1, 600, 3)],
                  {"X": -400.0, "Y": -200.0, "Z": -60.0}, start=(-3.0, -3.0, -3.0))
    assert p.lines and all(re.match(r"^G53 G21 G94 G1 X\S+ Y\S+ Z\S+ F\d+$", x) for x in p.lines)


def test_g93_left_by_another_program_cannot_speed_up_our_moves(tmp_path):
    svc = make_svc(tmp_path, lambda: ModalSim(feed_mode="G93", banner=False))
    try:
        r = air_runner(svc, tmp_path, job_text([(0, 0), (40, 0), (40, 30)]))
        r.start("air")
        assert wait_for(lambda: finished(r), 60)
        rates = [f for line, f in svc.fakes[0].rates if line.startswith("G53")]
        assert max(rates) <= 2500.0 + 1e-6, f"planned up to {max(rates):.0f} mm/min"
    finally:
        svc.disconnect()


def test_inch_reports_refused_at_connect_cncjs_206(tmp_path):
    svc = make_svc(tmp_path, lambda: ModalSim(settings={13: 1}, banner=False))
    try:
        with pytest.raises(SafetyAbort, match=r"\$13"):
            svc.connect()
    finally:
        if svc.link:
            svc.disconnect()


def test_step_jog_leaves_parser_state_alone_cncjs_469(tmp_path):
    svc = make_svc(tmp_path, lambda: ModalSim(banner=False))
    try:
        svc.connect()
        svc.unlock()
        svc.jog("X", 1.0, 300.0)
        assert svc.fakes[0].distance == "G90"
    finally:
        svc.disconnect()


def test_modal_hazards_name_what_to_fix():
    hz = modal.hazards(modal.parse_gc("[GC:G1 G54 G17 G21 G90 G93 M5 M9 T0 F0 S0]"), {13: 1, 10: 1})
    assert [h.code for h in hz] == ["G93", "$13"]


# ============================================================ jog
def test_repeated_step_jogs_do_not_queue_bcnc_1458(tmp_path):
    """bCNC #1458: keyboard auto-repeat queued step jogs and ran into the end stops.
    Ours: a step jog holds the machine until it is done; presses meanwhile are refused."""
    svc = make_svc(tmp_path, lambda: SimGrbl(banner=False))
    try:
        svc.connect()
        svc.unlock()
        t = threading.Thread(target=lambda: svc.jog("X", 10.0, 300.0))
        t.start()
        time.sleep(0.3)
        refused = 0
        for _ in range(10):
            try:
                svc.jog("X", 10.0, 300.0)
            except Busy:
                refused += 1
        t.join(10)
        assert refused == 10
        assert svc.status()["mpos"][0] == pytest.approx(10.0, abs=0.03)
    finally:
        svc.disconnect()


def test_hold_jog_stops_when_beats_stop_even_with_autorepeat_cncjs_167_gsender_489(tmp_path):
    """CNCjs #167, gSender #489/#423: jogging went on after key-up / joystick release.
    Beats at auto-repeat rate (30 Hz) for 0.5 s, then nothing: the axis stops within
    HEARTBEAT_S + LOOKAHEAD_S of the last beat."""
    from holdjog import HEARTBEAT_S, LOOKAHEAD_S
    svc = make_svc(tmp_path, lambda: SimGrbl(banner=False))
    try:
        svc.connect()
        svc.unlock()
        end = time.time() + 0.5
        while time.time() < end:
            svc.holdjog.hold("X", 1, 600.0)
            time.sleep(1 / 30)
        last = time.time()
        svc.holdjog.wait(5)
        moved = svc.status()["mpos"][0]
        assert time.time() - last < HEARTBEAT_S + LOOKAHEAD_S + 1.0
        assert moved <= 600.0 / 60.0 * (0.5 + HEARTBEAT_S + LOOKAHEAD_S) + 0.5
    finally:
        svc.disconnect()


def test_keyboard_hold_stops_when_meta_is_pressed_macos_lost_keyup():
    src = (STUDIO / "js" / "ws" / "control_jog.js").read_text()
    assert re.search(r"(Meta|metaKey)[^\n]*stopHold|stopHold[^\n]*(Meta|metaKey)", src)


def test_space_feed_holds_during_a_real_run_whatever_has_focus_gsender_208():
    keys = (STUDIO / "js" / "keys.js").read_text()
    # the hold must be decided in a capture-phase listener, before any focused control sees Space
    assert re.search(r"addEventListener\('keydown',[^\n]*,\s*true\)", keys) and "realRun" in keys.split("closest('button")[0]


def test_go_to_lifts_before_crossing_gsender_813():
    """gSender #813: Go to XY zero after a stop dragged the bit straight across at cut depth."""
    box = homed_box((-3.0, -3.0, -3.0))
    p = moveplan.plan_move({"target": {"x": -300.0, "y": -150.0}}, (-500.0, -250.0, -80.0), box, {})
    assert p.ok
    first = p.legs[0].p
    assert first[:2] == (-500.0, -250.0) and first[2] > -80.0


# ============================================================ tool change / soft limits
def test_job_above_machine_top_after_a_zero_change_refused_before_motion_gsender_673_870():
    """gSender #673/#870, bCNC #1029: after a tool change (longer tool, zero moved up) the job's
    top went past the soft limit: ALARM 2 mid-job. Ours: refused by the pre-check, nothing sent."""
    box = homed_box((-3.0, -3.0, -3.0))
    region = Region(tuple(box[a][0] for a in "XYZ"), tuple(box[a][1] for a in "XYZ"), "homed box")
    zero = {"X": -400.0, "Y": -200.0, "Z": -6.0}  # stock top 6 mm under the box top
    segs = [Seg(0, 0, 8, 1000, 1), Seg(0, 0, -1, 300, 2), Seg(10, 0, -1, 600, 3), Seg(10, 0, 8, 1000, 4)]
    plan = translate(segs, zero, start=(-400.0, -200.0, -3.0))
    with pytest.raises(JobRefused, match="outside"):
        precheck(plan, region, default_rates())


@pytest.mark.xfail(strict=True, reason="FUTURE ADAPTER: homed_box lets Z go 2 mm above the post-homing position. "
                   "Grbl 1.1 allows it; grblHAL and FluidNC count the pull-off out of travel, so there it is a "
                   "soft-limit alarm (gSender #911, #820). Patch P6 (box top = homed position on those adapters)")
def test_box_top_is_inside_travel_on_grblhal_style_limits_gsender_911():
    home = (-3.0, -3.0, -3.0)
    assert homed_box(home)["Z"][1] <= home[2] + 1e-9


# ============================================================ recovery and estimates
def test_progress_line_is_the_line_the_machine_is_on_gsender_781(sim_svc, tmp_path):
    moves = [(0.0, i * 0.5) for i in range(120)]
    r = air_runner(sim_svc, tmp_path, job_text(moves))
    r.start("air")
    assert wait_for(lambda: r.prog.get("n", 0) >= 40, 30)
    r.hold()
    assert wait_for(lambda: sim_svc.status()["state"] == "Hold", 3)
    time.sleep(0.2)
    prog = r.status()["progress"] or {}
    shown = prog.get("src_exec", r.prog["src"])  # Patch P5 adds src_exec
    where = recovery.locate(r.run_targets, r.run_srcs, tuple(sim_svc.status()["mpos"]), r.prog["n"])
    r.abort()
    assert abs(shown - where.src) <= 1, f"page shows line {shown}, machine is on line {where.src}"


def test_recovery_locate_on_the_simulator_finds_the_real_line(sim_svc, tmp_path):
    """The fix for the test above, run end to end on SimGrbl: after a hold, locate() names a line
    within one move of where the machine really is (its MPos lies on that line's move)."""
    moves = [(0.0, i * 0.5) for i in range(120)]
    r = air_runner(sim_svc, tmp_path, job_text(moves))
    r.start("air")
    assert wait_for(lambda: r.prog.get("n", 0) >= 40, 30)
    r.hold()
    assert wait_for(lambda: sim_svc.status()["state"] == "Hold", 3)
    time.sleep(0.2)
    mpos = tuple(sim_svc.status()["mpos"])
    where = recovery.locate(r.run_targets, r.run_srcs, mpos, r.prog["n"])
    r.abort()
    assert where.certain and where.index < r.prog["n"]


def test_resume_plan_runs_on_the_simulator_and_starts_where_the_cut_was(sim_svc, tmp_path):
    """Resume-at-line built by resume.resume, run as a generated plan through the real runner
    (pre-check, policy, sliding watchdog). Its first program point is the start of the resumed move."""
    segs = gcode.parse(job_text([(0.0, 0.0), (5.0, 0.0), (5.0, 5.0), (0.0, 5.0)]))
    sim_svc.connect()
    sim_svc.unlock()
    sim_svc.home()
    sim_svc.work_zero = {"X": -20.0, "Y": -20.0, "Z": -40.0}
    line = segs[3].line
    rp = recovery.resume(segs, line)
    start = tuple(sim_svc.status()["mpos"])
    plan = translate(list(rp.segs), sim_svc.work_zero, start)
    r = JobRunner(sim_svc, tmp_path / "jobs")
    r.start_generated(plan, "resume", "t1", f"resume at line {line}")
    try:
        assert wait_for(lambda: not r.running(), 60)
    finally:
        if r.running():
            r.abort()
    assert r.prog["state"] == "done", r.prog
    end = sim_svc.status()["mpos"]
    first_cut = next(st.target for st in plan.steps if st.kind == "move" and st.target[2] < -40.0)
    assert first_cut[:2] == pytest.approx((-20.0 + segs[2].x, -20.0 + segs[2].y), abs=0.03)
    assert end[0] == pytest.approx(-20.0, abs=0.03) and end[1] == pytest.approx(-15.0, abs=0.03)


def test_sim_time_matches_a_junction_blending_planner_on_short_collinear_moves():
    sim = SimGrbl(banner=False)
    pts = [(0.0, i * 0.2, 0.0) for i in range(101)]
    for a, b in zip(pts, pts[1:]):
        sim._queue(f"G53 G21 G94 G1 X{b[0]:.3f} Y{b[1]:.3f} Z{b[2]:.3f} F1200", jog=False)
    t_sim = sim.blocks[-1].t_end - sim.blocks[0].t0
    t_est = estimate.estimate(pts, [1200.0] * 100)
    assert t_sim == pytest.approx(t_est, rel=0.25)


def test_dwell_in_a_job_is_kept_or_refused_gsender_715():
    text = "G21 G90\nG0 Z3\nG0 X0 Y0\nG4 P2\nG0 X5\n"
    try:
        segs = gcode.parse(text)
    except gcode.GcodeRefused:
        return
    assert any(getattr(s, "dwell", 0) for s in segs), "G4 P2 vanished"


# ============================================================ height map wired into the runner (P10)
def test_heightmap_is_opt_in_with_its_own_preview_and_resets_the_air_gate(fake_svc, tmp_path):
    from prior_art import heightmap
    home_and_zero(fake_svc)
    fake_svc.zref_mxy = (-400.0, -200.0)
    jid = write_job(tmp_path / "jobs", "hm", job_text([(0, 0), (40, 0), (40, 20), (0, 20)]))
    r = JobRunner(fake_svc, tmp_path / "jobs")
    r.load(jid)
    flat, _ = r.plan("real")
    assert r.status()["heightmap"] is None  # off unless turned on
    grid = heightmap.plan_grid(-410, -210, -350, -170, 10)
    hm = heightmap.from_function(grid, lambda x, y: 0.01 * (x + 400))  # 0.4 mm rise over 40 mm of X
    r.air_done_key = (jid, r._zero_key(), r.air_mm, (), fake_svc.epoch)
    assert r.air_done()
    pv = r.use_heightmap(hm)
    assert pv["on"] and pv["error"] is None and pv["max_dz"] == pytest.approx(0.4, abs=1e-6)
    assert not r.air_done()  # a new map resets "air cut done"
    bent, _ = r.plan("real")
    def cut_z(plan):  # Z of the lines at cutting depth (below the stock top, -60)
        return [z for ln in plan.lines if (m := re.search(r"Z(-?[\d.]+)", ln)) and (z := float(m.group(1))) < -60]
    assert max(cut_z(flat)) == pytest.approx(-60.5) and max(cut_z(bent)) == pytest.approx(-60.1, abs=1e-3)
    assert all(JOB_LINE.match(ln) for ln in bent.lines if ln.startswith("G53"))  # same policy shape
    assert r.status()["check"]["heightmap"]["max_dz"] == pytest.approx(0.4, abs=1e-6)
    with pytest.raises(JobRefused, match="height map"):
        r.plan("real", from_line=6)  # resume is refused while a map is on
    far = heightmap.from_function(heightmap.plan_grid(-200, -100, -150, -50, 10), lambda x, y: 0.0)
    r.use_heightmap(far)
    with pytest.raises(JobRefused, match="height map"):
        r.plan("real")  # the job is off the map: refused, not guessed
    r.use_heightmap(None)
    assert r.plan("real")[0].lines == flat.lines


# ============================================================ macros wired in (P12)
def test_macro_runs_as_a_generated_plan_under_the_same_gates(fake_svc, tmp_path):
    from prior_art import macros
    path = tmp_path / "macros.json"
    macros.save(path, [macros.Macro("square", "G91 G1 X-5 F600\nG1 Y-5\nG1 X5\nG1 Y5\nG90"),
                       macros.Macro("out", "G91 G1 X5 F600\nG90"),
                       macros.Macro("spin", "M3 S10000\nG1 X1 F100")])
    fake_svc.connect()
    fake_svc.unlock()
    r = JobRunner(fake_svc, tmp_path / "jobs")
    with pytest.raises(JobRefused, match="work zero"):
        r.run_macro("square", path)
    fake_svc.set_work_zero("XYZ")
    with pytest.raises(JobRefused, match="homed"):
        r.run_macro("square", path)  # start_generated: homed only
    fake_svc.home()
    fake_svc.work_zero = {"X": -400.0, "Y": -200.0, "Z": -60.0}
    with pytest.raises(JobRefused, match="macro"):
        r.run_macro("spin", path)  # spindle words are refused by the parser: spindle stays manual
    with pytest.raises(JobRefused, match="no macro"):
        r.run_macro("nope", path)
    with pytest.raises(JobRefused, match="outside"):
        r.run_macro("out", path)  # past the homed box: the same pre-check as a job
    n0 = len(fake_svc.fakes[-1].received)
    r.run_macro("square", path)
    assert wait_for(lambda: finished(r), 10) and r.prog["state"] == "done", r.prog
    sent = [x for x in fake_svc.fakes[-1].received[n0:] if x.startswith("G")]
    assert sent and all(JOB_LINE.match(x) for x in sent)
    assert not any(re.search(r"\b(M3|M4|S\d|G10|G92)\b", x) for x in fake_svc.fakes[-1].received)


# ============================================================ joblint as a pre-run check (P14)
def test_joblint_refuses_a_real_cut_with_a_rapid_inside_the_stock(fake_svc, tmp_path):
    home_and_zero(fake_svc)
    bad = "G21 G90 G94\nG0 X0 Y0 Z3\nG1 Z-1 F300\nG0 X10 Y0\nG1 Z3 F300\nM2\n"
    jid = write_job(tmp_path / "jobs", "lint", bad)
    r = JobRunner(fake_svc, tmp_path / "jobs")
    r.load(jid)
    codes = {f["code"] for f in r.status()["lint"]}
    assert "rapid-in-stock" in codes
    with pytest.raises(JobRefused, match="job lint"):
        r.plan("real")
    r.plan("air")  # an air cut is lifted over the stock: allowed, so the path can be watched
    good = write_job(tmp_path / "jobs", "ok", job_text([(0, 0), (10, 0)]))
    r.load(good)
    assert not [f for f in r.lint() if f["blocks"]]
    r.plan("real")


def test_check_shows_the_look_ahead_estimate_beside_the_old_one(fake_svc, tmp_path):
    home_and_zero(fake_svc)
    jid = write_job(tmp_path / "jobs", "est", job_text(zigzag(30, w=20.0, step=0.5)))
    r = JobRunner(fake_svc, tmp_path / "jobs")
    r.load(jid)
    c = r.check_summary()["real"]
    assert 0 < c["est_planner_s"] <= c["est_s"]  # look-ahead keeps speed through shallow corners
