"""Lost-motion compensation in the job runner (lostmotion.py + jobrun.translate), simulator only.

Take-up moves on reversals only, the right size and axis; nothing changes with comp off; the
lead-in approaches in + so the first cut is on the reference side; the pre-check and the
watchdog see the compensated (motor) path; the job's / the run's switch; and the A/B test
parts streamed on SimGrbl with the measured X lost motion in its drive model: the tool lands
on the commanded points (to one step) with comp, and misses by the lost motion without.
"""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import gserve
import jobrun
import lostmotion
import simjob
from cam.gcode import Seg
from grbl import FakeGrbl
from jobrun import JOB_LINE, JobRefused, JobRunner, Region, default_rates, precheck, translate
from machine_model import shapeoko4xl
from test_jobrun import finished, make_svc, wait_for

STEP = 0.025
B_X = 0.125  # 129.2 um -> 5 whole steps
ZERO = {"X": -400.0, "Y": -100.0, "Z": -60.0}
JOBS = Path(__file__).resolve().parent.parent / "jobs" / "2026-12-18"
PART_A, PART_B = JOBS / "testpart-A-nocomp", JOBS / "testpart-B-comp"


def comp_file(tmp_path, axes=None):
    p = tmp_path / "comp.json"
    p.write_text(json.dumps({"axes": axes or {"X": {"lost_motion_um": 129.2, "source": "test"},
                                              "Y": {"lost_motion_um": 3.3, "source": "test"}}}))
    return p


def moves(plan):
    return [s for s in plan.steps if s.kind == "move"]


# ------------------------------------------------------------ the calibration file
def test_load_rounds_to_whole_steps(tmp_path):
    c = lostmotion.load(comp_file(tmp_path))
    assert c["mm"] == {"X": B_X, "Y": 0.0}  # 3.3 um is under one step: no Y correction possible
    assert c["um"] == {"X": 129.2, "Y": 3.3}
    assert lostmotion.active(c["mm"]) == {"X": B_X}


def test_repo_calibration_file_loads():
    c = lostmotion.load()
    assert c["mm"]["X"] == B_X and c["source"]["X"]


@pytest.mark.parametrize("axes", [{"Z": {"lost_motion_um": 10}}, {"X": {"lost_motion_um": -1}},
                                  {"X": {"lost_motion_um": 900}}, {"X": {}}, {}])
def test_load_refuses_bad_files(tmp_path, axes):
    with pytest.raises(lostmotion.CompError):
        lostmotion.load(comp_file(tmp_path, axes) if axes else tmp_path / "missing.json")


def test_compensator_refuses_fractional_steps():
    with pytest.raises(lostmotion.CompError):
        lostmotion.Compensator({"X": 0.129})


# ------------------------------------------------------------ translate
SQUARE = [Seg(0, 0, 3, 2000, 1), Seg(0, 0, -0.5, 500, 2),
          Seg(10, 0, -0.5, 600, 3),  # +X
          Seg(10, 10, -0.5, 600, 4),  # +Y, X unchanged
          Seg(0, 10, -0.5, 600, 5),  # -X: reversal
          Seg(0, 0, -0.5, 600, 6),  # -Y: Y reversal (Y not compensated)
          Seg(5, 5, -0.5, 600, 7),  # +X +Y: X reversal
          Seg(10, 5, -0.5, 600, 8),  # +X: no reversal
          Seg(10, 5, 3, 500, 9)]


def test_comp_off_is_unchanged():
    for start in (None, (-3.0, -3.0, -3.0)):
        a = translate(SQUARE, ZERO, start)
        assert translate(SQUARE, ZERO, start, comp=None).lines == a.lines
        assert translate(SQUARE, ZERO, start, comp={"Y": 0.0}).lines == a.lines  # rounds to nothing
        assert a.comp == () and all(s.cmd == s.target for s in moves(a))


def test_takeup_only_on_x_reversals():
    p = translate(SQUARE, ZERO, None, comp={"X": B_X})
    ms = moves(p)
    takeups = [(i, s) for i, s in enumerate(ms) if i and s.cmd == ms[i - 1].cmd]
    assert [s.src for _, s in takeups] == [5, 7]  # before line 5 (+X -> -X) and line 7 (-X -> +X)
    for i, s in takeups:
        d = [s.target[k] - ms[i - 1].target[k] for k in range(3)]
        assert d[1] == d[2] == 0.0  # X only
        assert abs(abs(d[0]) - B_X) < 1e-9
        assert (d[0] < 0) == (s.src == 5)  # going into -X travel: motor b further in -X
    assert len(p.lines) == len(translate(SQUARE, ZERO, None).lines) + 2
    # motor = commanded on X after + travel, commanded - b after - travel; Y, Z never shifted
    for s in ms:
        off = round(s.target[0] - s.cmd[0], 6)
        assert off in (0.0, -B_X) and s.target[1:] == s.cmd[1:]
    by_src = {s.src: s for s in ms}  # the last step of each source line
    assert round(by_src[5].target[0] - by_src[5].cmd[0], 6) == -B_X
    assert round(by_src[6].target[0] - by_src[6].cmd[0], 6) == -B_X  # pure -Y keeps the X offset
    assert round(by_src[7].target[0] - by_src[7].cmd[0], 6) == 0.0
    assert round(by_src[8].target[0] - by_src[8].cmd[0], 6) == 0.0


def test_every_line_whole_steps_and_job_shaped():
    p = translate(SQUARE, ZERO, (-3.0, -3.0, -3.0), comp={"X": B_X})
    for line in p.lines:
        m = JOB_LINE.match(line)
        assert m, line
        for v in (float(m.group(1)), float(m.group(2))):
            assert abs(v / STEP - round(v / STEP)) < 1e-6


def test_lead_in_approaches_the_first_point_in_plus():
    start = (-3.0, -3.0, -3.0)
    p = translate(SQUARE, ZERO, start, comp={"X": B_X})
    ms = moves(p)
    first = (ZERO["X"], ZERO["Y"], -3.0)  # program point 1 (0, 0, 3 -> clear Z is the start's)
    i = next(k for k, s in enumerate(ms) if s.cmd == first)
    assert ms[i - 1].cmd == (first[0] - lostmotion.PRELOAD_MM, first[1], -3.0)
    assert ms[i].target == first  # reached moving +X: offset 0, the reference side
    plain = translate(SQUARE, ZERO, start)
    # + the approach point, a take-up there (start -> approach was -X travel) and the two
    # program reversals
    assert len(p.lines) == len(plain.lines) + 1 + 1 + 2


def test_box_covers_the_motor_path():
    p = translate(SQUARE, ZERO, None, comp={"X": B_X})
    assert abs(p.lo[0] - (ZERO["X"] - B_X)) < 1e-9  # -X travel ends 0.125 below the commanded 0
    assert translate(SQUARE, ZERO, None).lo[0] == ZERO["X"]


def test_precheck_runs_on_the_compensated_path():
    """Region edge 0.05 mm below the program's lowest X: fine uncompensated, refused with
    comp (the motor goes 0.125 below the commanded X 0 after -X travel)."""
    segs = [Seg(5, 0, 3, 2000, 1), Seg(5, 0, -0.5, 500, 2), Seg(10, 0, -0.5, 600, 3),
            Seg(0, 0, -0.5, 600, 4), Seg(0, 0, 3, 500, 5)]
    start = (ZERO["X"] + 5.0, ZERO["Y"] + 0.0, -3.0)
    region = Region((ZERO["X"] - 0.05, ZERO["Y"] - 5, -100.0), (ZERO["X"] + 20, ZERO["Y"] + 5, 0.0), "test box")
    precheck(translate(segs, ZERO, start), region, default_rates())
    with pytest.raises(JobRefused, match="X .* outside"):
        precheck(translate(segs, ZERO, start, comp={"X": B_X}), region, default_rates())


# ------------------------------------------------------------ runner switch
def job_dir(root, comp):
    d = root / "2026-12-18" / "sq"
    d.mkdir(parents=True)
    lines = ["G21 G90", "G1 X0 Y0 Z3 F2000", "G1 Z-0.5 F500", "G1 X10 F600", "G1 Y10", "G1 X0",
             "G1 Y0", "G1 Z3 F500", "M2"]
    (d / "job.nc").write_text("\n".join(lines) + "\n")
    (d / "dfm.txt").write_text("DFM: sq: OK\n")
    (d / "job.json").write_text(json.dumps({"dfm_ok": True, "comp": comp}))
    (d / "preview.svg.png").write_bytes(b"\x89PNG fake")
    return "2026-12-18/sq"


@pytest.mark.parametrize("job_default,ask,want", [(True, None, True), (True, False, False),
                                                  (False, None, False), (False, True, True)])
def test_run_flag_and_job_default(tmp_path, job_default, ask, want):
    svc = make_svc(tmp_path, lambda: FakeGrbl(banner=False))
    try:
        jid = job_dir(tmp_path / "jobs", job_default)
        svc.connect()
        svc.unlock()
        svc.home()
        svc.work_zero = {"X": -400.0, "Y": -200.0, "Z": -60.0}
        r = JobRunner(svc, tmp_path / "jobs", comp_path=comp_file(tmp_path))
        r.load(jid)
        st = r.status()
        assert st["comp"]["available"] and st["comp"]["job_default"] is job_default
        assert st["check"]["real_comp"]["ok"] and st["check"]["real"]["ok"]
        r.start("real", confirm=True, comp=ask)
        assert wait_for(lambda: finished(r)) and r.prog["state"] == "done", r.prog
        assert r.prog["comp"] == ({"X": B_X} if want else {})
        sent = [x for x in svc.fakes[0].received if x.startswith("G53")]
        plan = translate(list(r.job.segs), svc.work_zero, r.run_targets[0], None, [],
                         {"X": B_X} if want else None)
        assert sent == plan.lines  # exactly the compensated (or plain) lines, nothing else
    finally:
        if svc.link:
            svc.disconnect()


def test_comp_requested_without_a_file_is_refused(tmp_path):
    svc = make_svc(tmp_path, lambda: FakeGrbl(banner=False))
    try:
        jid = job_dir(tmp_path / "jobs", False)
        svc.connect()
        svc.unlock()
        svc.home()
        svc.work_zero = {"X": -400.0, "Y": -200.0, "Z": -60.0}
        r = JobRunner(svc, tmp_path / "jobs", comp_path=tmp_path / "none.json")
        r.load(jid)
        assert not r.status()["comp"]["available"]
        with pytest.raises(JobRefused, match="compensation unavailable"):
            r.start("real", confirm=True, comp=True)
        with pytest.raises(ValueError):
            r.start("real", confirm=True, comp="yes")
    finally:
        if svc.link:
            svc.disconnect()


def test_http_run_passes_the_comp_flag():
    calls = []
    jobs = SimpleNamespace(start=lambda mode, confirm=False, comp=None, gov=None, gov_threshold=None, **_: calls.append((mode, confirm, comp)))
    app = SimpleNamespace(jobs=jobs, svc=None, ex=SimpleNamespace(state={}))
    gserve.job_post(app, "run", {"mode": "real", "confirm": True, "comp": True})
    gserve.job_post(app, "run", {"mode": "air", "comp": False})
    gserve.job_post(app, "run", {"mode": "air"})
    assert calls == [("real", True, True), ("air", False, False), ("air", False, None)]
    with pytest.raises(ValueError):
        gserve.job_post(app, "run", {"mode": "real", "confirm": True, "comp": "true"})


# ------------------------------------------------------------ the A/B parts on the simulator
def need(d: Path) -> Path:
    if not (d / "job.nc").is_file():
        pytest.skip(f"{d.name} not in this checkout")
    return d


def test_pair_is_one_part_40_mm_apart_and_marked():
    a, b = need(PART_A), need(PART_B)
    ja, jb = (json.loads((d / "job.json").read_text()) for d in (a, b))
    assert ja["comp"] is False and jb["comp"] is True and ja["dfm_ok"] and jb["dfm_ok"]
    sa, sb = (jobrun.gcode.parse(jobrun.strip_comments((d / "job.nc").read_text())) for d in (a, b))
    pa, pb = (translate(s[1:], ZERO, None) for s in (sa, sb))  # [0] is the Z-only first line at X0 Y0
    assert len(pa.steps) == len(pb.steps)
    for u, v in zip(moves(pa), moves(pb)):  # same snapped path, B 1600 X steps to the right
        assert abs(v.target[0] - u.target[0] - 40.0) < 1e-9 and v.target[1:] == u.target[1:]
    for p in (pa, pb):  # inside X 55-138, Y 45-125 of the box (tool edge included), 1.5 deep
        assert p.lo[0] - ZERO["X"] - 1.5875 >= 55.0 and p.hi[0] - ZERO["X"] + 1.5875 <= 138.0
        assert p.lo[1] - ZERO["Y"] - 1.5875 >= 45.0 and p.hi[1] - ZERO["Y"] + 1.5875 <= 125.0
        assert abs(p.lo[2] - ZERO["Z"] + 1.5) < 1e-9


def tool_errors(r):
    """X (tool - commanded) after each program line, from the simulator's carriage."""
    n = len(r["cmds"]) - 1
    tr = [t for t in r["trace"] if t[0].startswith("G53")][-n:]
    assert len(tr) == n
    return [c[0] - cmd[0] for (_, _, c), cmd, src in zip(tr, r["cmds"][1:], r["srcs"][1:]) if src]


@pytest.mark.parametrize("job,comp", [(PART_B, True), (PART_A, False)])
def test_part_streams_on_the_sim_with_lost_motion(job, comp):
    """The whole part, real mode, watchdog live, the drive with X lost motion 129.2 um.
    Comp: no trip (the watchdog expects the motor's take-up moves) and the tool's X is the
    commanded X to within one step (plus the constant half-band of the model's reference).
    No comp: the tool misses by up to the full lost motion."""
    lm = shapeoko4xl().axis("X").lost_motion_um / 1000.0
    assert lm > 0.1
    r = simjob.run(need(job), "real", speed=40.0, zero={"X": -500.0, "Y": -250.0, "Z": -60.0},
                   comp=comp, trace=True)
    assert r["state"] == "done" and r["tripped"] is None and r["error"] is None, r
    assert r["sent"] == r["N"] and r["non_job_lines"] == []
    assert r["comp"] == ({"X": B_X} if comp else {})
    err = tool_errors(r)
    spread = max(err) - min(err)
    if comp:
        # the model's band is centred on the motor: tool = cmd - lm/2 after + travel and
        # cmd - 0.125 + lm/2 after - travel; both within one step of -lm/2
        assert all(abs(e + lm / 2) <= STEP for e in err), (min(err), max(err))
        assert spread <= lm - B_X + 1e-6
    else:
        assert abs(spread - lm) < 1e-6


# ------------------------------------------------------------ per-job amount (test matrix, 2026-12-19)
def job_with_amount(root, comp_um):
    jid = job_dir(root, True)
    p = root / jid / "job.json"
    p.write_text(json.dumps({"dfm_ok": True, "comp": True, "comp_um": comp_um}))
    return jid


@pytest.mark.parametrize("comp_um,want", [({"X": 75.0}, {"X": 0.075}), ({"X": 175.0}, {"X": 0.175}),
                                          ({"X": 0.0}, {})])
def test_job_may_name_its_own_compensation_amount(tmp_path, comp_um, want):
    svc = make_svc(tmp_path, lambda: FakeGrbl(banner=False))
    try:
        jid = job_with_amount(tmp_path / "jobs", comp_um)
        svc.connect()
        svc.unlock()
        svc.home()
        svc.work_zero = {"X": -400.0, "Y": -200.0, "Z": -60.0}
        r = JobRunner(svc, tmp_path / "jobs", comp_path=comp_file(tmp_path))
        r.load(jid)
        assert r.status()["comp"]["mm"] == {**want} or (not want and r.status()["comp"]["mm"].get("X", 0) == 0)
        r.start("real", confirm=True, comp=True)
        assert wait_for(lambda: finished(r)) and r.prog["state"] == "done", r.prog
        assert r.prog["comp"] == want
        sent = [x for x in svc.fakes[0].received if x.startswith("G53")]
        plan = translate(list(r.job.segs), svc.work_zero, r.run_targets[0], None, [], want or None)
        assert sent == plan.lines
    finally:
        if svc.link:
            svc.disconnect()


@pytest.mark.parametrize("comp_um", [{"X": -5.0}, {"X": 900.0}, {"Q": 50.0}, {"X": "lots"}, [50.0]])
def test_bad_per_job_amount_refuses_the_compensated_run(tmp_path, comp_um):
    svc = make_svc(tmp_path, lambda: FakeGrbl(banner=False))
    try:
        jid = job_with_amount(tmp_path / "jobs", comp_um)
        svc.connect()
        svc.unlock()
        svc.home()
        svc.work_zero = {"X": -400.0, "Y": -200.0, "Z": -60.0}
        r = JobRunner(svc, tmp_path / "jobs", comp_path=comp_file(tmp_path))
        r.load(jid)
        with pytest.raises(JobRefused, match="comp_um"):
            r.start("real", confirm=True, comp=True)
    finally:
        if svc.link:
            svc.disconnect()
