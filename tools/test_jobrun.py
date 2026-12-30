"""Job runner against FakeGrbl / SimGrbl only: translation, policy, pre-check, air cut,
sliding watchdog, hold/resume/abort, M0 pause, feed override, the HTTP endpoints."""
import http.client
import json
import re
import threading
import time

import pytest

import jobrun
from cam.gcode import Seg
from grbl import FakeGrbl
from jobrun import JOB_LINE, JobPolicy, JobRefused, JobRunner, Region, translate
from policy import Refused
from service import MachineService
from simgrbl import SimGrbl

ZERO = {"X": -400.0, "Y": -100.0, "Z": -60.0}
SEGS = [Seg(0, 0, 3, 2000, 1), Seg(0, 0, -0.5, 500, 2), Seg(10.01, 0, -0.5, 1200, 3),
        Seg(10, 20, -0.5, 1200, 4), Seg(10, 20, 3, 2000, 5)]


def job_text(moves, pause_after: int | None = None, z_cut: float = -0.5) -> str:
    out = ["(test job)", "G21 G90 G17 G94", "G1 X0 Y0 Z3 F2000", f"G1 Z{z_cut} F500"]
    for i, (x, y) in enumerate(moves):
        out.append(f"G1 X{x:.3f} Y{y:.3f} F1200")
        if pause_after is not None and i == pause_after:
            out.append("M0 (check the cut)")
    out += ["G1 Z3 F500", "M2"]
    return "\n".join(out) + "\n"


def write_job(root, name, text, ok=True):
    d = root / "2026-12-18" / name
    d.mkdir(parents=True)
    (d / "job.nc").write_text(text)
    (d / "dfm.txt").write_text(f"DFM: {name}: {'OK' if ok else 'NOT OK'}\n")
    (d / "job.json").write_text(json.dumps({"dfm_ok": ok}))
    (d / "preview.svg.png").write_bytes(b"\x89PNG fake")
    return f"2026-12-18/{name}"


def zigzag(n, w=4.0, step=1.0):
    return [((w if i % 2 else 0.0), i * step) for i in range(n)]


def make_svc(tmp_path, transport):
    fakes = []

    def factory():
        fakes.append(transport())
        return fakes[-1]
    s = MachineService(factory, tmp_path / "runs", watchdog_period=0.05)
    s.fakes = fakes
    return s


@pytest.fixture
def fake_svc(tmp_path):
    s = make_svc(tmp_path, lambda: FakeGrbl(banner=False))
    yield s
    if s.link:
        s.disconnect()


@pytest.fixture
def sim_svc(tmp_path):
    s = make_svc(tmp_path, lambda: SimGrbl(banner=False))
    yield s
    if s.link:
        s.disconnect()


def wait_for(cond, timeout=20.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def finished(r: JobRunner) -> bool:
    return not r.running() and r.prog.get("state") in ("done", "stopped")


def job_lines(fake):
    return [x for x in fake.received if x.startswith("G53")]


# ------------------------------------------------------------ translation
def test_translation_work_zero_and_g53_lines():
    p = translate(SEGS, ZERO, start=(-3.0, -3.0, -3.0))
    assert p.lines == [
        "G53 G21 G94 G1 X-400.000 Y-100.000 Z-3.000 F2000",  # lead-in: XY at the clear height
        "G53 G21 G94 G1 X-400.000 Y-100.000 Z-57.000 F1000",  # down to the program's first point (Z limit)
        "G53 G21 G94 G1 X-400.000 Y-100.000 Z-60.500 F500",
        "G53 G21 G94 G1 X-390.000 Y-100.000 Z-60.500 F1200",  # 10.01 snapped to a whole X step
        "G53 G21 G94 G1 X-390.000 Y-80.000 Z-60.500 F1200",
        "G53 G21 G94 G1 X-390.000 Y-80.000 Z-57.000 F1000",  # program asked F2000 on Z: Z's limit (model file)
    ]
    assert all(JOB_LINE.match(x) for x in p.lines)
    assert p.lo == (-400.0, -100.0, -60.5) and p.hi == (-390.0, -80.0, -57.0)
    assert p.clamped == 2 and p.est_s > 0


def test_lead_in_raises_z_first_and_retracts_at_the_end():
    p = translate([Seg(5, 5, -1, 300, 1)], {"X": 0.0, "Y": 0.0, "Z": 0.0}, start=(0.0, 0.0, -2.0))
    assert p.lines[0] == "G53 G21 G94 G1 X0.000 Y0.000 Z-1.000 F500"  # Z up only, no XY yet (half Z's limit)
    assert p.lines[1].startswith("G53 G21 G94 G1 X5.000 Y5.000 Z-1.000")


def test_air_cut_raises_every_z_so_its_lowest_point_clears_the_stock_by_air_mm():
    """Jamie, 2026-12-19: the air setting is the smallest gap the program ever sees. The whole
    path is lifted by air_mm plus the cut's deepest point, so a 1.5 mm deep job at 'air 5'
    passes 5 mm over the plate, not 3.5."""
    real = translate(SEGS, ZERO, start=None)
    air = translate(SEGS, ZERO, start=None, air_mm=10.0)
    rz = [s.target for s in real.steps if s.kind == "move"]
    az = [s.target for s in air.steps if s.kind == "move"]
    assert len(rz) == len(az)
    deepest = -min(s.z for s in SEGS)
    assert deepest > 0
    for a, b in zip(rz, az):
        assert b[:2] == a[:2] and b[2] == pytest.approx(a[2] + 10.0 + deepest)
    assert min(t[2] for t in az) == pytest.approx(ZERO["Z"] + 10.0)
    assert air.air_mm == 10.0


def test_air_gap_below_the_clearance_minimum_is_refused():
    with pytest.raises(JobRefused, match="at least"):
        translate(SEGS, ZERO, start=None, air_mm=1.0)


def test_work_zero_required():
    with pytest.raises(JobRefused, match="work zero"):
        translate(SEGS, {"X": 0.0, "Y": 0.0, "Z": None}, start=None)


# ------------------------------------------------------------ policy
REGION = Region((-800.0, -300.0, -90.0), (-1.0, -1.0, -1.0), "test box")
RATES = (10000.0, 10000.0, 1000.0)  # the Shapeoko's $110-$112


def test_policy_accepts_only_the_generated_lines_in_order():
    p = translate(SEGS, ZERO, start=(-3.0, -3.0, -3.0))
    pol = JobPolicy(p.lines, REGION, (-3.0, -3.0, -3.0), RATES)
    for bad in ["G0 X-1 Y-1 Z-1", "G2 X1 Y1 I1 J0 F100", "G10 L20 P1 X0", "G92 X0",
                "G91 G21 G94 G1 X1 F100", "$J=G91 G21 X1 F100", "$$=1", "M3 S10000",
                "G53 G21 G94 G1 X-400.000 Y-100.000 Z-57.000 F1000",  # right shape, wrong order
                "G53 G21 G94 G1 X-400.000 Y-100.000 Z-3.000 F2001"]:
        with pytest.raises(Refused):
            pol.check(bad)
    for line in p.lines:
        pol.check(line)
    with pytest.raises(Refused):
        pol.check(p.lines[-1])  # nothing more after the end
    pol.check("?")


def test_policy_refuses_feed_over_cap_and_out_of_region():
    start = (-10.0, -10.0, -10.0)
    over_xy = "G53 G21 G94 G1 X-100.000 Y-10.000 Z-10.000 F10001"
    over_z = "G53 G21 G94 G1 X-10.000 Y-10.000 Z-20.000 F1001"
    out = "G53 G21 G94 G1 X-10.000 Y-350.000 Z-10.000 F1000"  # into the front of Y
    for line in (over_xy, over_z, out):
        with pytest.raises(Refused):
            JobPolicy([line], REGION, start, RATES).check(line)


# ------------------------------------------------------------ service-level (FakeGrbl)
def home_and_zero(svc, zero=None):
    svc.connect()
    svc.unlock()
    svc.home()
    svc.work_zero = dict(zero or {"X": -400.0, "Y": -200.0, "Z": -60.0})


def test_precheck_fails_closed_on_a_keep_out_zone(fake_svc, tmp_path):
    from test_twin import BENCH
    fake_svc.rules = BENCH  # a user-defined zone across the front of Y
    home_and_zero(fake_svc, {"X": -400.0, "Y": -300.0, "Z": -60.0})  # box Y >= -319.2
    jid = write_job(tmp_path / "jobs", "front", job_text([(0, 0), (10, 0), (10, -30), (0, 0)]))
    r = JobRunner(fake_svc, tmp_path / "jobs")
    r.load(jid)
    assert not r.check_summary()["real"]["ok"]
    with pytest.raises(JobRefused, match=r"Y -330.000 outside.*camera bench"):
        r.start("real", confirm=True)
    assert job_lines(fake_svc.fakes[0]) == []  # nothing at all was sent
    assert fake_svc.wd.tripped is None


def test_real_cut_needs_homing_dfm_and_confirmation(fake_svc, tmp_path):
    root = tmp_path / "jobs"
    jid = write_job(root, "ok", job_text([(0, 0), (5, 5)]))
    bad = write_job(root, "dfmbad", job_text([(0, 0), (5, 5)]), ok=False)
    fake_svc.connect()
    fake_svc.unlock()
    fake_svc.set_work_zero("XY")
    fake_svc.set_work_zero("Z")
    r = JobRunner(fake_svc, root)
    r.load(jid)
    with pytest.raises(JobRefused, match="homed"):
        r.start("real", confirm=True)
    fake_svc.home()  # homing forgets the work zero
    assert fake_svc.work_zero == {"X": None, "Y": None, "Z": None}
    fake_svc.work_zero = {"X": -400.0, "Y": -200.0, "Z": -60.0}
    with pytest.raises(JobRefused, match="confirm"):
        r.start("real")
    r.load(bad)
    with pytest.raises(JobRefused, match="DFM"):
        r.start("real", confirm=True)
    assert job_lines(fake_svc.fakes[0]) == []


def test_set_work_zero_is_current_mpos_per_axis(fake_svc):
    fake_svc.connect()
    fake_svc.unlock()
    fake_svc.jog("X", 2.0, 300)
    fake_svc.set_work_zero("XY")
    assert fake_svc.work_zero == {"X": pytest.approx(2.0), "Y": 0.0, "Z": None}
    fake_svc.jog("Z", -1.0, 100)
    fake_svc.set_work_zero("z")
    assert fake_svc.work_zero["Z"] == pytest.approx(-1.0) and fake_svc.work_zero["X"] == pytest.approx(2.0)
    with pytest.raises(Exception):
        fake_svc.set_work_zero("XA")
    assert not any(x.startswith(("G10", "G92")) for x in fake_svc.fakes[0].received)


def test_unhomed_air_cut_runs_inside_the_connect_cap(fake_svc, tmp_path):
    jid = write_job(tmp_path / "jobs", "air", job_text(zigzag(12)))
    fake_svc.connect()
    fake_svc.unlock()
    fake_svc.set_work_zero("XYZ")
    r = JobRunner(fake_svc, tmp_path / "jobs")
    r.load(jid)
    r.start("air")
    assert wait_for(lambda: finished(r))
    assert r.prog["state"] == "done", r.prog
    sent = job_lines(fake_svc.fakes[0])
    assert len(sent) == r.prog["N"] and all(JOB_LINE.match(x) for x in sent)
    assert min(float(JOB_LINE.match(x).group(3)) for x in sent) == pytest.approx(10.0)  # lowest point = the air gap over the stock (2026-12-19)
    pos = fake_svc.status()["mpos"]
    assert fake_svc.jog_policy.offset["Z"] == pytest.approx(pos[2])  # cap origin kept at connect
    assert r.status()["air_done"]
    raw = (fake_svc.session_dir / "serial-raw.jsonl").read_text()
    assert all(json.dumps(x) in raw for x in sent)  # every sent line in the session log


def test_real_job_homed_completes(fake_svc, tmp_path):
    jid = write_job(tmp_path / "jobs", "real", job_text(zigzag(10)))
    home_and_zero(fake_svc)
    r = JobRunner(fake_svc, tmp_path / "jobs")
    r.load(jid)
    r.start("real", confirm=True)
    assert wait_for(lambda: finished(r))
    assert r.prog["state"] == "done" and fake_svc.wd.tripped is None
    assert fake_svc.link.policy is fake_svc.jog_policy  # jog rules back after the job


class Runaway(SimGrbl):
    """Real-time machine whose X reading jumps 5 mm once the 6th job line is in:
    a slipped belt, a bad block. Grbl's planner keeps the rest of the job queued."""
    def _status(self):
        b = super()._status()
        if sum(1 for x in self.received if x.startswith("G53")) < 6:
            return b
        head, x, rest = re.match(rb"(<[^|]+\|MPos:)(-?[\d.]+)(.*)", b, re.S).groups()
        return head + f"{float(x) + 5.0:.3f}".encode() + rest


def test_sliding_watchdog_trips_on_runaway_mid_job(tmp_path):
    svc = make_svc(tmp_path, lambda: Runaway(banner=False))
    try:
        jid = write_job(tmp_path / "jobs", "run", job_text([(0, i * 0.5) for i in range(200)]))
        svc.connect()
        svc.unlock()
        svc.set_work_zero("XYZ")
        r = JobRunner(svc, tmp_path / "jobs")
        r.load(jid)
        r.start("air")
        assert wait_for(lambda: finished(r))
        assert r.prog["state"] == "stopped" and r.prog["n"] < r.prog["N"] / 2  # mid-job
        assert "left its commanded segment" in (svc.wd.tripped or "")
        assert wait_for(lambda: "\x18" in svc.fakes[0].received, 2)  # feed hold + soft reset
        assert svc.fakes[0].received.index("!") < svc.fakes[0].received.index("\x18")
    finally:
        svc.disconnect()


# ------------------------------------------------------------ SimGrbl (real-time, 15-block planner)
def sim_job(svc, tmp_path, moves, **kw):
    jid = write_job(tmp_path / "jobs", "sim", job_text(moves, **kw))
    svc.connect()
    svc.unlock()
    svc.set_work_zero("XYZ")
    r = JobRunner(svc, tmp_path / "jobs")
    r.load(jid)
    return r


def test_normal_job_streams_without_tripping(sim_svc, tmp_path):
    r = sim_job(sim_svc, tmp_path, zigzag(40, w=3.0, step=0.5))
    r.start("air")
    seen_pending = []
    while r.running():
        seen_pending.append(len(sim_svc.fakes[0].pending))
        time.sleep(0.05)
    assert r.prog["state"] == "done", r.prog
    assert sim_svc.wd.tripped is None
    assert max(seen_pending) <= 1  # send-response: never more than one line waiting at Grbl


def test_one_line_window_would_trip(sim_svc, tmp_path, monkeypatch):
    """Negative control: the window must cover what Grbl has queued, not just the last line."""
    monkeypatch.setattr(jobrun, "WINDOW_LINES", 1)
    r = sim_job(sim_svc, tmp_path, zigzag(40, w=3.0, step=0.5))
    r.start("air")
    assert wait_for(lambda: finished(r))
    assert r.prog["state"] == "stopped" and "segment" in (sim_svc.wd.tripped or "")


def test_hold_resume_feed_override_abort(sim_svc, tmp_path):
    r = sim_job(sim_svc, tmp_path, zigzag(60, w=20.0, step=0.5))
    with pytest.raises(JobRefused):
        r.hold()  # nothing running
    r.start("air")
    sim = sim_svc.fakes[0]
    assert wait_for(lambda: r.prog.get("n", 0) >= 5)
    r.hold()
    assert wait_for(lambda: sim_svc.status()["state"] == "Hold", 3)
    time.sleep(0.3)
    p0 = sim_svc.status()["mpos"]
    n0 = r.prog["n"]
    time.sleep(0.6)
    assert sim_svc.status()["mpos"] == p0 and r.prog["n"] == n0 and r.running()
    assert sim_svc.wd.tripped is None
    r.resume()
    assert wait_for(lambda: r.prog["n"] > n0, 5)
    for op in ("-10", "-10", "+10", "-1", "+1"):
        r.feed(op)
    assert wait_for(lambda: r.status()["feed_ovr"] == 90, 2)  # read back from Grbl's Ov: field
    r.feed("100")
    assert [x for x in sim.received if x in "\x90\x91\x92\x93\x94"] == ["\x90", "\x92", "\x92", "\x91", "\x94", "\x93", "\x90"]  # 100 % at job start
    assert wait_for(lambda: r.status()["feed_ovr"] == 100, 2)
    with pytest.raises(ValueError):
        r.feed("+50")
    r.abort()
    assert wait_for(lambda: finished(r), 5)
    assert r.prog["state"] == "stopped" and r.prog["n"] < r.prog["N"]
    assert sim_svc.wd.tripped == "operator abort (job)"
    assert sim.received[-2:] == ["!", "\x18"] or "\x18" in sim.received


def test_m0_pauses_until_continue(fake_svc, tmp_path):
    moves = zigzag(8)
    jid = write_job(tmp_path / "jobs", "m0", job_text(moves, pause_after=3))
    fake_svc.connect()
    fake_svc.unlock()
    fake_svc.set_work_zero("XYZ")
    r = JobRunner(fake_svc, tmp_path / "jobs")
    r.load(jid)
    assert r.status()["pauses"] == 1
    with pytest.raises(JobRefused):
        r.continue_()
    r.start("air")
    assert wait_for(lambda: r.prog.get("state") == "paused")
    n = r.prog["n"]
    time.sleep(0.3)
    sent = job_lines(fake_svc.fakes[0])
    assert len(sent) == n and fake_svc.status()["state"] == "Idle"
    # lead-in (Z, XY), first point, plunge, then moves 0..3 before the M0
    assert sent[-1].startswith(f"G53 G21 G94 G1 X{moves[3][0] + 0.0:.3f} Y{moves[3][1]:.3f}")
    r.continue_()
    assert wait_for(lambda: finished(r))
    assert r.prog["state"] == "done" and len(job_lines(fake_svc.fakes[0])) == r.prog["N"]


# ------------------------------------------------------------ HTTP
@pytest.fixture
def server(tmp_path):
    import gserve
    from sim import SimBench
    bench = SimBench()
    svc = MachineService(lambda: bench.grbl, tmp_path, watchdog_period=0.05)
    (tmp_path / "runs").mkdir()
    app = gserve.App(svc, bench.feed, tmp_path / "runs", record=False, cal_path=None,
                     jobs_root=tmp_path / "jobs")
    srv = gserve.serve(app, port=0)
    port = srv.server_address[1]
    gserve.ALLOWED_HOSTS.add(f"localhost:{port}")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield port, app, bench
    srv.shutdown()
    if svc.link:
        svc.disconnect()


def req(port, method, path, body=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    h = {"Host": f"localhost:{port}"}
    data = None
    if body is not None:
        data, h["Content-Type"] = json.dumps(body), "application/json"
    c.request(method, path, body=data, headers=h)
    r = c.getresponse()
    return r.status, r.read()


def test_http_job_flow(server, tmp_path):
    port, app, bench = server
    st = json.loads(req(port, "GET", "/api/status")[1])
    assert st["job"] == {"loaded": False, "jobs_root": str(tmp_path / "jobs")}  # no job: as before
    jid = write_job(tmp_path / "jobs", "web", job_text(zigzag(6)))
    jobs = json.loads(req(port, "GET", "/api/jobs")[1])
    assert [j["id"] for j in jobs] == [jid] and jobs[0]["dfm_ok"] and jobs[0]["preview"]
    assert req(port, "POST", "/api/job/load", {"id": "../../etc"})[0] == 409
    assert req(port, "POST", "/api/connect", {})[0] == 200
    assert req(port, "POST", "/api/unlock", {})[0] == 200
    assert req(port, "POST", "/api/job/load", {"id": jid})[0] == 200
    assert req(port, "GET", "/api/job/preview.png")[1] == b"\x89PNG fake"
    assert req(port, "POST", "/api/job/zero", {"axes": "XY"})[0] == 200
    st = json.loads(req(port, "POST", "/api/job/zero", {"axes": "Z"})[1])
    assert st["job"]["work_zero"] == {"X": 0.0, "Y": 0.0, "Z": 0.0}
    assert st["job"]["check"]["air"]["ok"] and not st["job"]["check"]["real"]["ok"]  # not homed
    assert req(port, "POST", "/api/job/run", {"mode": "real", "confirm": True})[0] == 409
    assert req(port, "POST", "/api/job/air", {"mm": 12})[0] == 200
    assert req(port, "POST", "/api/job/run", {"mode": "air"})[0] == 200
    assert wait_for(lambda: finished(app.jobs))
    st = json.loads(req(port, "GET", "/api/status")[1])
    assert st["job"]["progress"]["state"] == "done" and st["job"]["air_done"]
    assert min(float(JOB_LINE.match(x).group(3)) for x in bench.grbl.received if x.startswith("G53")) == pytest.approx(12.0)  # gap 12 over the stock


def test_loads_a_real_cam_job_with_nested_comments(tmp_path):
    """cam.jobs writes '(router dial 1 (~10k rpm))'; cam.gcode.parse alone refuses it."""
    from cam import geom, jobs
    jobs.build(jobs.nameplate("AB", geom.Stock(60, 30, 3.175)), root=tmp_path / "jobs")
    listed = jobrun.list_jobs(tmp_path / "jobs")
    assert len(listed) == 1 and listed[0]["dfm_ok"] and listed[0]["preview"]
    r = JobRunner(MachineService(lambda: None, tmp_path), tmp_path / "jobs")
    st = r.load(listed[0]["id"])
    assert st["segments"] > 1000 and st["dfm_ok"]
    assert jobrun.strip_comments("G1 X1 (a (b) c) Y2 ; t\nM0 (x)\n") == "G1 X1  Y2 \nM0 \n"
    p = translate(list(r.job.segs), ZERO, start=(-3.0, -3.0, -3.0))
    jobrun.precheck(p, Region((-863.0, -319.2, -93.0), (-1.0, -1.0, -1.0), "homed box"), RATES)


def test_status_carries_the_jobs_stock_and_tool(tmp_path):
    """The twin's Cut tab draws the stock and names the tool from job.json; absent = None."""
    jid = write_job(tmp_path / "jobs", "withmeta", job_text([(0, 0), (10, 0)]))
    meta = tmp_path / "jobs" / jid / "job.json"
    meta.write_text(json.dumps({"dfm_ok": True, "stock": {"x": 141.5, "y": 169.9, "z": 3.01, "material": "6061"},
                                "tool": "301"}))
    r = JobRunner(MachineService(lambda: None, tmp_path), tmp_path / "jobs")
    st = r.load(jid)
    assert st["stock"] == {"x": 141.5, "y": 169.9, "z": 3.01, "material": "6061"}
    assert st["tool"]["key"] == "301" and st["tool"]["kind"] == "vee"
    assert st["tool"]["dia"] == pytest.approx(6.35) and st["tool"]["angle"] == 90.0 and "V-bit" in st["tool"]["name"]
    meta.write_text(json.dumps({"dfm_ok": True, "tool": "999", "stock": {"x": "big"}}))
    st = r.load(jid)
    assert st["tool"] == {"key": "999", "name": None, "kind": None, "dia": None, "angle": None}
    assert st["stock"] is None  # not three numbers: not drawn
    jid2 = write_job(tmp_path / "jobs", "bare", job_text([(0, 0), (10, 0)]))
    st = r.load(jid2)
    assert st["stock"] is None and st["tool"] is None


def test_pause_note_comes_from_the_comment_before_m0():
    from jobrun import pause_notes
    text = "G21 G90\nG1 Z3 F500\n(set the router to dial 4, then Continue)\nM0\nG1 X1 Y1 F600\nM0 (no note before)\n"
    notes = pause_notes(text)
    assert notes[4] == "set the router to dial 4, then Continue"
    assert notes[6] == "no note before"


def test_studio_nested_jobs_are_listed(tmp_path):
    from jobrun import list_jobs, job_dir
    for rel in ("2026-12-20/plate", "2026-12-20/bracket/t201"):
        d = tmp_path / rel; d.mkdir(parents=True)
        (d / "job.nc").write_text("G21\nG90\n")
        (d / "dfm.txt").write_text("DFM: x: OK\n")
    ids = {j["id"] for j in list_jobs(tmp_path)}
    assert ids == {"2026-12-20/plate", "2026-12-20/bracket/t201"}
    assert job_dir(tmp_path, "2026-12-20/bracket/t201").name == "t201"


# ------------------------------------------------------------ imported G-code: a person's word, after its air cut
def test_imported_program_cuts_only_after_a_person_checked_its_air_cut(sim_svc, tmp_path):
    jid = write_job(tmp_path / "jobs", "mine", job_text(zigzag(4)))
    d = tmp_path / "jobs" / jid
    (d / "dfm.txt").write_text("mine: NOT OK\n  note   imported\n")
    (d / "job.json").write_text(json.dumps({"name": "mine", "source": "imported", "dfm_ok": False}))
    r = JobRunner(sim_svc, tmp_path / "jobs")
    sim_svc.connect()
    sim_svc.unlock()
    sim_svc.home()
    sim_svc.work_zero = {"X": -20.0, "Y": -20.0, "Z": -20.0}
    r.load(jid)
    assert r.status()["imported"] is True and "I checked this program" in r.status()["dfm_errors"][0]
    with pytest.raises(JobRefused, match="air cut"):
        r.mark_checked("Sam")
    r.start("air")
    assert wait_for(lambda: finished(r)) and r.prog["state"] == "done"
    with pytest.raises(JobRefused, match="DFM"):
        r.start("real", confirm=True)
    assert r.mark_checked("Sam")["dfm_ok"] is True
    assert r.air_done(), "checking it does not undo its air cut"
    assert json.loads((d / "job.json").read_text())["reviewed_by"] == "Sam"
    r.load(jid)
    assert r.status()["dfm_ok"] is True, "kept on disk"


def test_a_program_otterCNC_planned_and_refused_is_never_signed_off(sim_svc, tmp_path):
    jid = write_job(tmp_path / "jobs", "planned", job_text(zigzag(4)))
    d = tmp_path / "jobs" / jid
    (d / "dfm.txt").write_text("planned: NOT OK\n  ERROR  plunges straight down\n")
    r = JobRunner(sim_svc, tmp_path / "jobs")
    sim_svc.connect()
    sim_svc.unlock()
    sim_svc.home()
    sim_svc.work_zero = {"X": -20.0, "Y": -20.0, "Z": -20.0}
    r.load(jid)
    with pytest.raises(JobRefused, match="plan this one again"):
        r.mark_checked("Sam")
