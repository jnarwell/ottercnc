"""Twin back end on FakeGrbl / SimGrbl only: plan geometry and refusals, positions, demos,
fast state, runs of plans with hold/resume/abort, job path, static files, HTTP routes."""
import http.client
import json
import math
import threading
import time

import pytest

import gserve
import moveplan
import twin as twin_mod
from grbl import FakeGrbl
from jobrun import JOB_LINE, JobPolicy, Region, default_rates
from moveplan import PlanError, plan_demo, plan_move
from positions import PositionError, Positions
import machine_rules
from service import MachineService, homed_box
from sim import SimBench
from simgrbl import SimGrbl
from test_jobrun import job_text, write_job

BOX = homed_box((-3.0, -3.0, -3.0))  # what FakeGrbl/SimGrbl home to (no keep-out zones)
# a user-defined keep-out zone across the front of Y, for the refusal tests
BENCH = machine_rules.resolve({"keep_out": [{"name": "camera bench", "why": "cameras at the front",
                                             "y": [-456.0, -319.2]}]})
ZBOX = homed_box((-3.0, -3.0, -3.0), BENCH)
ZERO = {"X": None, "Y": None, "Z": None}
START = (-400.0, -150.0, -3.0)
REAL_POSITIONS = {"frame": "Grbl machine coordinates (MPos) from homing: back-right-top = 0, all axes negative",
                  "positions": [{"name": "gauge setup", "mpos": [-596.575, -191.525, -74.985],
                                 "saved": "2026-12-18T12:27:25", "note": "keep me"}]}


def wait_for(cond, timeout=20.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def pts(p):
    return [tuple(q[:3]) for q in p.path()]


def inside(p, box=BOX):
    return all(box[a][0] - 1e-6 <= p[i] <= box[a][1] + 1e-6 for i, a in enumerate("XYZ"))


# ------------------------------------------------------------ plan geometry (pure)
def test_z_up_first_then_xy_then_down():
    start = (-50.0, -40.0, -30.0)
    p = plan_move({"target": {"x": -100, "y": -60, "z": -20}}, start, BOX, ZERO)
    assert p.ok, p.why
    assert pts(p) == [start, (-50, -40, -3), (-100, -60, -3), (-100, -60, -20)]
    feeds = [q[3] for q in p.path()[1:]]
    assert feeds == [400, 1500, 400]  # Z default 400, XY default 1500


def test_small_xy_change_is_direct_and_missing_axes_stay():
    start = (-50.0, -40.0, -30.0)
    p = plan_move({"target": {"x": -50.3}}, start, BOX, ZERO)
    assert pts(p) == [start, (-50.3, -40, -30)]
    p = plan_move({"target": {"z": -35}}, start, BOX, ZERO)
    assert pts(p) == [start, (-50, -40, -35)]


def test_feeds_capped_and_snapped_to_steps():
    start = (-50.0, -40.0, -30.0)
    p = plan_move({"target": {"x": -100.011, "y": -60}, "feed": 9000, "feed_z": 5000}, start, BOX, ZERO)
    path = p.path()
    assert path[-2][0] == pytest.approx(-100.0)  # 0.025 mm X steps
    assert max(q[3] for q in path) == 9000 and path[1][3] == 1000  # Z at its limit (model file: 1000)
    plan = p.to_job_plan()
    pol = JobPolicy(plan.lines, Region(tuple(BOX[a][0] for a in "XYZ"), tuple(BOX[a][1] for a in "XYZ"), "box"),
                    plan.start, default_rates())
    for line in plan.lines:
        assert JOB_LINE.match(line)
        pol.check(line)  # every line passes the job runner's own policy


def test_work_frame_and_safe_z():
    zero = {"X": -300.0, "Y": -100.0, "Z": -60.0}
    p = plan_move({"target": {"x": 10, "y": 5, "z": 2}, "frame": "work", "safe_z": -10}, (-250.0, -80.0, -40.0),
                  BOX, zero)
    assert pts(p)[1:] == [(-250, -80, -10), (-290, -95, -10), (-290, -95, -58)]
    with pytest.raises(PlanError, match="work zero for X"):
        plan_move({"target": {"x": 1}, "frame": "work"}, START, BOX, ZERO)


def test_travel_never_lower_than_where_we_are():
    p = plan_move({"target": {"x": -100, "y": -60, "z": -50}, "safe_z": -40}, (-50.0, -40.0, -20.0), BOX, ZERO)
    assert pts(p)[1:] == [(-100, -60, -20), (-100, -60, -50)]


def test_approach_stops_short_and_steps_in():
    start = (-50.0, -40.0, -3.0)
    p = plan_move({"target": {"x": -100, "y": -60, "z": -20},
                   "approach": {"dist": 5, "step": 1, "feed": 100, "dwell_s": 0.5}}, start, BOX, ZERO)
    assert p.ok, p.why
    path = p.path()
    moves = [tuple(q[:3]) for q in path if len(q) == 4][1:]
    assert moves[:2] == [(-100, -60, -3), (-100, -60, -15)]  # fast down to 5 mm short
    assert moves[2:] == [(-100, -60, -16 - k) for k in range(5)]
    dwells = [q for q in path if len(q) == 5]
    assert len(dwells) == 5 and all(q[4] == 0.5 for q in dwells)
    assert all(q[3] == 100 for q in path if len(q) == 4 and q[2] < -15)
    assert p.est_s() >= 2.5
    bad = plan_move({"target": {"z": -5}, "approach": {"dist": 5, "step": 1}}, start, BOX, ZERO)
    assert not bad.ok and "longer than the final leg" in bad.why[0]
    with pytest.raises(PlanError):
        plan_move({"target": {"z": -5}, "approach": {"dist": 5, "step": 0}}, start, BOX, ZERO)


def test_refusals_front_out_of_box_not_homed():
    p = plan_move({"target": {"x": -100, "y": -400}}, START, ZBOX, ZERO)
    assert not p.ok and "camera bench" in p.why[0]
    p = plan_move({"target": {"x": -900}}, START, BOX, ZERO)
    assert not p.ok and "X -900.000 outside" in p.why[0]
    p = plan_move({"target": {"z": -0.5}}, START, BOX, ZERO)
    assert not p.ok
    p = plan_move({"target": {"x": -100}}, START, None, ZERO)
    assert not p.ok and "not homed" in p.why[0]
    p = plan_move({"target": {"x": -100}, "safe_z": 5}, START, BOX, ZERO)
    assert not p.ok and "safe_z" in p.why[0]
    with pytest.raises(PlanError):
        plan_move({"target": {"x": "nan"}}, START, BOX, ZERO)
    with pytest.raises(PlanError):
        plan_move({"target": {}}, START, BOX, ZERO)


# ------------------------------------------------------------ demos (pure)
@pytest.mark.parametrize("demo", [d["id"] for d in moveplan.DEMOS if d["id"] not in ("trace-job", "trace-box")])
def test_demo_plans_stay_in_the_box_in_the_air(demo):
    p = plan_demo(demo, {}, START, BOX, REAL_POSITIONS["positions"])
    assert p.ok, p.why
    assert all(inside(q) for q in pts(p))
    zs = [q[2] for q in pts(p)[1:]]
    if demo in ("square", "circle", "diamond-in-square"):
        assert set(zs) == {-3.0}  # all at travel height
        xy = [(q[0], q[1]) for q in pts(p)[2:]]
        assert min(q[0] for q in xy) == pytest.approx(-450, abs=0.03)
        assert max(q[0] for q in xy) == pytest.approx(-350, abs=0.03)
    if demo == "circle":
        r = [math.hypot(q[0] + 400, q[1] + 150) for q in pts(p)[2:-1]]
        assert all(abs(v - 50) < 0.03 for v in r) and len(r) == 72
    if demo == "z-steps":
        assert sorted(set(zs)) == [-3.0 - k for k in range(10, -1, -1)]
        assert sum(1 for q in p.path() if len(q) == 5) == 10
    if demo == "visit-positions":
        assert (-596.575, -191.525, -69.985) in [tuple(round(v, 3) for v in q) for q in pts(p)]
        assert min(zs) == pytest.approx(-69.985, abs=0.01)


def test_demo_refusals():
    p = plan_demo("square", {"cy": -300}, START, ZBOX, [])
    assert not p.ok and "camera bench" in p.why[0]
    assert not plan_demo("visit-positions", {}, START, BOX, []).ok
    with pytest.raises(PlanError):
        plan_demo("nope", {}, START, BOX, [])
    with pytest.raises(PlanError):
        plan_demo("square", {"size": 5000}, START, BOX, [])


# ------------------------------------------------------------ positions
def test_positions_crud_and_persistence(tmp_path):
    f = tmp_path / "positions.json"
    f.write_text(json.dumps(REAL_POSITIONS, indent=2))
    pos = Positions(f)
    assert pos.list() == REAL_POSITIONS["positions"]
    e = pos.save("over gauge", [-596.5, -191.5, -60.0], note="hi")
    assert e["mpos"] == [-596.5, -191.5, -60.0] and e["note"] == "hi"
    again = Positions(f).list()  # from disk
    assert [p["name"] for p in again] == ["gauge setup", "over gauge"]
    assert again[0]["note"] == "keep me"
    assert json.loads(f.read_text())["frame"] == REAL_POSITIONS["frame"]
    pos.save("over gauge", [-1, -1, -1])  # same name replaces
    assert [p["mpos"] for p in pos.list() if p["name"] == "over gauge"] == [[-1, -1, -1]]
    pos.delete("over gauge")
    assert Positions(f).list() == REAL_POSITIONS["positions"]
    with pytest.raises(PositionError):
        pos.delete("over gauge")
    for bad in ([1, 2, 3], [-1, -1], [-1, -1, -200], "x"):
        with pytest.raises(PositionError):
            pos.save("bad", bad)
    with pytest.raises(PositionError):
        pos.save("  ", [-1, -1, -1])


# ------------------------------------------------------------ twin on a service
class StubApp:
    def __init__(self, svc, tmp_path):
        from jobrun import JobRunner
        self.svc, self.jobs = svc, JobRunner(svc, tmp_path / "jobs")
        self.ex = type("Ex", (), {"state": {}})()
        self.meter = self.gauge = None
        self.stopped = 0

    def stop(self, reason="operator STOP"):
        self.stopped += 1
        self.svc.stop(reason)


def make(tmp_path, transport):
    fakes = []

    def factory():
        fakes.append(transport())
        return fakes[-1]
    svc = MachineService(factory, tmp_path / "runs", watchdog_period=0.05)
    svc.fakes = fakes
    f = tmp_path / "positions.json"
    f.write_text(json.dumps(REAL_POSITIONS))
    app = StubApp(svc, tmp_path)
    app.twin = twin_mod.Twin(app, f, tmp_path / "twin")
    return svc, app.twin


@pytest.fixture
def fake(tmp_path):
    svc, tw = make(tmp_path, lambda: FakeGrbl(banner=False))
    yield svc, tw
    if svc.link:
        svc.disconnect()


@pytest.fixture
def sim(tmp_path):
    svc, tw = make(tmp_path, lambda: SimGrbl(banner=False))
    yield svc, tw
    if svc.link:
        svc.disconnect()


def homed(svc):
    svc.connect()
    svc.unlock()
    svc.home()


def test_save_position_needs_homing_and_uses_current(fake):
    svc, tw = fake
    svc.connect()
    svc.unlock()
    with pytest.raises(twin_mod.TwinError, match="homed"):
        tw.save_position({"name": "here"})
    svc.home()
    svc.jog("X", -5, 500)
    e = tw.save_position({"name": "here"})
    assert e["mpos"] == [-8.0, -3.0, -3.0]
    assert "here" in [p["name"] for p in tw.list_positions()]


def test_plan_refused_when_not_homed_and_has_no_id(fake):
    svc, tw = fake
    svc.connect()
    svc.unlock()
    out = tw.plan_move({"target": {"x": -50}})
    assert out["ok"] is False and out["plan_id"] is None and "not homed" in out["why"][0]


def test_stale_plans_refused(fake, monkeypatch):
    svc, tw = fake
    homed(svc)
    out = tw.plan_move({"target": {"x": -50, "y": -40}})
    svc.jog("X", -1, 500)
    with pytest.raises(twin_mod.TwinError, match="moved since planning"):
        tw.run({"plan_id": out["plan_id"]})
    with pytest.raises(twin_mod.TwinError, match="unknown or expired"):
        tw.run({"plan_id": out["plan_id"]})  # dropped
    out = tw.plan_move({"target": {"x": -50, "y": -40}})
    monkeypatch.setattr(twin_mod, "PLAN_TTL_S", 0.0)
    with pytest.raises(twin_mod.TwinError, match="older than"):
        tw.run({"plan_id": out["plan_id"]})
    with pytest.raises(twin_mod.TwinError):
        tw.run({"plan_id": "nope"})


def test_state_shape_and_speed(sim):
    svc, tw = sim
    st = tw.state()
    assert st["mpos"] is None and st["homed"] is False and st["motion"] is None
    homed(svc)
    svc.set_work_zero("XY")
    st = tw.state()
    keys = {"t", "state", "mpos", "wpos", "work_zero", "homed", "box", "feed_override", "busy", "motion",
            "tripped", "dial", "gauge"}
    assert keys <= set(st)
    assert st["state"] == "Idle" and st["homed"] and st["mpos"] == [-3.0, -3.0, -3.0]
    assert st["wpos"] == [0.0, 0.0, None] and st["work_zero"] == {"x": -3.0, "y": -3.0, "z": None}
    assert st["box"]["y"][0] == pytest.approx(-454.0) and st["feed_override"] == 100  # no zones
    json.dumps(st)
    t0 = time.perf_counter()
    for _ in range(200):
        tw.state()
    assert (time.perf_counter() - t0) / 200 < 0.005


def test_run_plan_on_sim_ends_at_target(sim):
    svc, tw = sim
    homed(svc)
    out = tw.plan_move({"target": {"x": -60.01, "y": -40, "z": -12}, "feed": 2500, "feed_z": 600})
    assert out["ok"], out["why"]
    tw.run({"plan_id": out["plan_id"]})
    seen = []
    assert wait_for(lambda: (seen.append(tw.state()["motion"]) or not tw.jobs.running()), 30)
    assert any(m and m["kind"] == "move" and m["of"] == 2 for m in seen)
    ats = [m["at"] for m in seen if m]
    assert ats == sorted(ats) and ats[0] == 1 and ats[-1] == 2  # executing line, not lines sent
    assert any(m["line"] == 2 and m["at"] == 1 for m in seen if m)  # the sender runs ahead
    assert tw.jobs.prog["state"] == "done", tw.jobs.prog
    assert svc.wd.tripped is None
    mpos = svc.status()["mpos"]
    for got, want in zip(mpos, (-60.0, -40.0, -12.0)):
        assert abs(got - want) <= 0.025 + 1e-9
    st = tw.state()
    assert st["motion"] is None and st["last_motion"]["state"] == "done"
    sent = [x for x in svc.fakes[0].received if x.startswith("G53")]
    assert len(sent) == 2 and all(JOB_LINE.match(x) for x in sent)
    assert not any(x.startswith(("G10", "G92", "M3", "M4", "S")) for x in svc.fakes[0].received)
    assert svc.link.policy is svc.jog_policy
    with pytest.raises(twin_mod.TwinError):
        tw.run({"plan_id": out["plan_id"]})  # one run per plan


def test_demo_with_dwells_runs_on_sim(sim):
    svc, tw = sim
    homed(svc)
    out = tw.plan_demo({"id": "z-steps", "params": {"depth": 2, "step": 1, "dwell_s": 0.3}})
    assert out["ok"], out["why"]
    t0 = time.time()
    tw.run({"plan_id": out["plan_id"]})
    assert wait_for(lambda: not tw.jobs.running(), 30)
    assert tw.jobs.prog["state"] == "done", tw.jobs.prog
    assert time.time() - t0 >= 0.6  # two dwells waited out
    assert svc.status()["mpos"] == [-3.0, -3.0, -3.0]


def test_hold_resume_feed_abort_during_move(sim):
    svc, tw = sim
    homed(svc)
    out = tw.plan_move({"target": {"x": -300, "y": -3}, "feed": 1500})
    tw.run({"plan_id": out["plan_id"]})
    assert wait_for(lambda: tw.state()["state"] == "Run", 5)
    time.sleep(0.3)
    tw.hold()
    assert wait_for(lambda: tw.state()["state"] == "Hold", 3)
    time.sleep(0.3)
    p0 = tw.state()["mpos"]
    time.sleep(0.5)
    assert tw.state()["mpos"] == p0 and svc.wd.tripped is None
    assert tw.state()["motion"]["kind"] == "move"
    tw.resume()
    assert wait_for(lambda: tw.state()["mpos"][0] < p0[0] - 1, 5)
    assert tw.feed({"pct": 70})["feed_req"] == 70
    assert wait_for(lambda: tw.state()["feed_override"] == 70, 2)
    with pytest.raises(twin_mod.TwinError):
        tw.feed({"pct": 210})  # above Grbl's 200 %
    assert tw.feed({"delta": 10})["feed_req"] == 80
    assert tw.state()["feed_override_max"] == 200  # XY 1500 and Z 400 are far under the limits
    assert tw.feed({"pct": 150})["feed_req"] == 150
    tw.abort()
    assert wait_for(lambda: not tw.jobs.running(), 5)
    assert tw.jobs.prog["state"] == "stopped" and svc.wd.tripped == "operator abort (motion)"
    with pytest.raises(Exception, match="tripped"):
        svc.jog("X", 1, 500)  # nothing moves until Re-arm (which un-homes)
    assert "\x18" in svc.fakes[0].received
    assert -300 < svc.status()["mpos"][0] < -3


def test_workzero_set_given_and_current(fake):
    svc, tw = fake
    svc.connect()
    svc.unlock()
    with pytest.raises(Exception, match="homed"):
        tw.set_work_zero({"axes": "xy", "mpos": [-100, -100, -10]})
    assert tw.set_work_zero({"axes": "z"}) == {"x": None, "y": None, "z": 0.0}
    svc.home()
    assert tw.set_work_zero({"axes": "xy", "mpos": [-100, -110, -10]}) == {"x": -100.0, "y": -110.0, "z": None}
    with pytest.raises(twin_mod.TwinError):
        tw.set_work_zero({"axes": "q"})


def test_job_path(fake, tmp_path):
    svc, tw = fake
    with pytest.raises(LookupError):
        tw.job_path({})
    jid = write_job(tmp_path / "jobs", "p", job_text([(0, 0), (10, 0), (10, 10)]))
    homed(svc)
    tw.jobs.load(jid)
    with pytest.raises(LookupError, match="work zero"):
        tw.job_path({})
    svc.work_zero = {"X": -400.0, "Y": -200.0, "Z": -60.0}
    out = tw.job_path({})
    assert out["path"][0] == [-400.0, -200.0, -57.0] and [-390.0, -190.0, -60.5] in out["path"]
    assert len(out["line_index_map"]) == len(out["path"]) and out["line_index_map"][0] == 3
    assert len(out["feeds"]) == len(out["path"]) and all(f > 0 for f in out["feeds"])  # for timed previews
    air = tw.job_path({"mode": "air"})
    assert air["path"][0][2] == pytest.approx(-46.5) and air["air_mm"] == 10.0  # lifted gap 10 + 0.5 deep


def test_path_decimated(fake, tmp_path, monkeypatch):
    svc, tw = fake
    monkeypatch.setattr(twin_mod, "MAX_PATH_POINTS", 10)
    jid = write_job(tmp_path / "jobs", "big", job_text([(i * 0.1, 0) for i in range(100)]))
    homed(svc)
    tw.jobs.load(jid)
    svc.work_zero = {"X": -400.0, "Y": -200.0, "Z": -60.0}
    out = tw.job_path({})
    assert len(out["path"]) <= 11 and out["decimated_every"] > 1


# ------------------------------------------------------------ HTTP
@pytest.fixture
def server(tmp_path):
    bench = SimBench(realistic=True)
    svc = MachineService(lambda: bench.grbl, tmp_path, watchdog_period=0.05)
    (tmp_path / "runs").mkdir()
    (tmp_path / "twin" / "js").mkdir(parents=True)
    (tmp_path / "twin" / "index.html").write_text("<html>twin</html>")
    (tmp_path / "twin" / "js" / "app.js").write_text("1")
    (tmp_path / "twin" / "m.glb").write_bytes(b"glTF")
    (tmp_path / "secret.txt").write_text("no")
    pos = tmp_path / "positions.json"
    pos.write_text(json.dumps(REAL_POSITIONS))
    app = gserve.App(svc, bench.feed, tmp_path / "runs", record=False, cal_path=None,
                     jobs_root=tmp_path / "jobs", positions_path=pos, twin_dir=tmp_path / "twin")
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
    return r.status, r.read(), r.getheader("Content-Type")


def jreq(port, method, path, body=None):
    code, data, _ = req(port, method, path, body)
    return code, json.loads(data)


def test_http_static(server):
    port, _, _ = server
    assert req(port, "GET", "/twin/")[:2] == (200, b"<html>twin</html>")
    assert req(port, "GET", "/twin/js/app.js")[2].startswith("text/javascript")
    assert req(port, "GET", "/twin/m.glb")[2] == "model/gltf-binary"
    assert req(port, "GET", "/twin")[0] == 301
    assert req(port, "GET", "/twin/../secret.txt")[0] == 404
    assert req(port, "GET", "/twin/%2e%2e/secret.txt")[0] == 404
    assert req(port, "GET", "/")[0] == 200  # the existing page is still there


def test_http_flow(server):
    port, app, bench = server
    code, m = jreq(port, "GET", "/api/machines")
    assert code == 200 and m[0]["id"] == "shapeoko4xl" and m[0]["keep_out"] == []  # no zones by default
    assert m[0]["connected"] is False
    assert jreq(port, "GET", "/api/twin/state")[1]["mpos"] is None
    assert [d["id"] for d in jreq(port, "GET", "/api/demos")[1]][0] == "square"
    assert jreq(port, "GET", "/api/positions")[1][0]["name"] == "gauge setup"
    assert jreq(port, "GET", "/api/job/path")[0] == 409
    assert jreq(port, "POST", "/api/move/plan", {"target": {"x": -10}})[0] == 409  # not connected
    for p in ("/api/connect", "/api/unlock"):
        assert req(port, "POST", p, {})[0] == 200
    code, out = jreq(port, "POST", "/api/positions/save", {"name": "x"})
    assert code == 409 and "homed" in out["error"]
    assert req(port, "POST", "/api/home", {})[0] == 200
    code, out = jreq(port, "POST", "/api/positions/save", {"name": "home-ish"})
    assert code == 200 and out["mpos"] == [-3.0, -3.0, -3.0]
    app.svc.rules = BENCH  # the user adds a zone across the front of Y
    app.svc.rules_fn = None
    app.svc.apply_rules()
    code, out = jreq(port, "POST", "/api/move/plan", {"target": {"x": -20, "y": -400}})
    assert code == 200 and out["ok"] is False and out["plan_id"] is None and "camera bench" in out["why"][0]
    code, out = jreq(port, "POST", "/api/move/plan", {"target": {"x": -20, "y": -15, "z": -8}, "feed": 2500})
    assert code == 200 and out["ok"] and out["path"][0] == [-3.0, -3.0, -3.0, 0]
    code, run = jreq(port, "POST", "/api/move/run", {"plan_id": out["plan_id"]})
    assert code == 200 and run["started"]
    assert jreq(port, "POST", "/api/move/run", {"plan_id": out["plan_id"]})[0] == 409
    assert wait_for(lambda: not app.jobs.running(), 20)
    st = jreq(port, "GET", "/api/twin/state")[1]
    assert st["mpos"] == pytest.approx([-20.0, -15.0, -8.0], abs=0.026) and st["last_motion"]["state"] == "done"
    code, st = jreq(port, "POST", "/api/move/step", {"axis": "z", "dist": 1})
    assert code == 200 and st["mpos"][2] == pytest.approx(-7.0, abs=0.006)
    code, out = jreq(port, "POST", "/api/workzero/set", {"axes": "xyz"})
    assert code == 200 and out["work_zero"]["z"] == pytest.approx(-7.0, abs=0.006)
    code, out = jreq(port, "POST", "/api/demo/plan", {"id": "square", "params": {"size": 10}})
    assert code == 200 and out["ok"] and out["est_s"] > 0
    assert jreq(port, "POST", "/api/motion/hold", {})[0] == 409  # nothing running
    assert jreq(port, "POST", "/api/positions/delete", {"name": "home-ish"})[0] == 200
    assert [p["name"] for p in jreq(port, "GET", "/api/positions")[1]] == ["gauge setup"]
    assert jreq(port, "POST", "/api/motion/abort", {})[0] == 200
    assert app.svc.wd.tripped  # abort is a STOP: Re-arm (which un-homes) before anything else moves


# ------------------------------------------------------------ sequences (pure): the twin's Sequence regime
from moveplan import plan_sequence  # noqa: E402


def seq(steps, start=(-50.0, -40.0, -10.0), box=BOX, zero=ZERO, **kw):
    return plan_sequence({"steps": steps, **kw}, start, box, zero)


def test_sequence_points_in_order_with_step_marks():
    p = seq([{"kind": "lift", "z": -5}, {"kind": "xy", "x": -100, "y": -60}, {"kind": "to", "x": -120, "y": -70, "z": -12},
             {"kind": "wait", "s": 0.5}, {"kind": "by", "dx": 5, "dz": 2}, {"kind": "down", "z": -20}])
    assert p.ok, p.why
    assert pts(p) == [(-50, -40, -10), (-50, -40, -5), (-100, -60, -5), (-120, -70, -12), (-120, -70, -12),
                      (-115, -70, -10), (-115, -70, -20)]
    assert len(p.path()[4]) == 5 and p.path()[4][4] == 0.5  # the wait is a dwell
    assert p.step_of == (0, 1, 2, 3, 4, 5)  # path leg -> step index (for the page)
    assert p.kind == "move" and p.name == "sequence"


def test_sequence_feeds_default_capped_and_per_step():
    p = seq([{"kind": "xy", "x": -100, "y": -60}, {"kind": "down", "z": -20, "feed": 9000},
             {"kind": "to", "x": -90, "y": -60, "z": -15, "feed": 300}], feed=9000, feed_z=200)
    f = [q[3] for q in p.path()[1:]]
    assert f[0] == 9000  # sequence feed: under the XY limit (10000), not lowered
    assert f[1] == 1000  # a step's own feed, capped at Z's limit
    assert f[2] <= 300
    plan = p.to_job_plan()
    pol = JobPolicy(plan.lines, Region(tuple(BOX[a][0] for a in "XYZ"), tuple(BOX[a][1] for a in "XYZ"), "box"),
                    plan.start, default_rates())
    for line in plan.lines:
        assert JOB_LINE.match(line)
        pol.check(line)


def test_sequence_work_frame_and_relative_from_previous_end():
    zero = {"X": -300.0, "Y": -100.0, "Z": -60.0}
    p = seq([{"kind": "to", "x": 10, "y": 5, "z": 30}, {"kind": "back", "dx": -2.5}], frame="work", zero=zero)
    assert pts(p)[1:] == [(-290, -95, -30), (-292.5, -95, -30)]
    with pytest.raises(PlanError, match="work zero for X"):
        seq([{"kind": "xy", "x": 1, "y": 1}], frame="work")


def test_sequence_approach_on_a_step():
    p = seq([{"kind": "xy", "x": -100, "y": -60},
             {"kind": "down", "z": -20, "approach": {"dist": 2, "step": 0.5, "feed": 50, "dwell_s": 0.2}}])
    assert p.ok, p.why
    moves = [tuple(q[:3]) for q in p.path() if len(q) == 4][1:]
    assert moves == [(-100, -60, -10), (-100, -60, -18), (-100, -60, -18.5), (-100, -60, -19),
                     (-100, -60, -19.5), (-100, -60, -20)]
    assert sum(1 for q in p.path() if len(q) == 5) == 4
    assert set(p.step_of) == {0, 1}
    bad = seq([{"kind": "down", "z": -11, "approach": {"dist": 5, "step": 1}}])
    assert not bad.ok and "longer than the final leg" in bad.why[0]


def test_sequence_refusals_keep_every_check():
    assert "camera bench" in seq([{"kind": "xy", "x": -100, "y": -400}], box=ZBOX).why[0]
    assert "X -900.000 outside" in seq([{"kind": "by", "dx": -850}]).why[0]
    p = seq([{"kind": "lift", "z": -20}])
    assert not p.ok and "step 1" in p.why[0] and "raise" in p.why[0]
    p = seq([{"kind": "down", "z": -5}])
    assert not p.ok and "lower" in p.why[0]
    assert "not homed" in seq([{"kind": "xy", "x": -60, "y": -40}], box=None).why[0]
    assert not seq([{"kind": "wait", "s": 1}]).ok  # no motion at all is not a plan
    for bad in ([], [{"kind": "fly", "x": 1}], [{"kind": "xy", "x": "nan", "y": 1}], [{"kind": "wait", "s": 60}],
                [{"kind": "to"}], ["x"], [{"kind": "by", "dx": 1, "dq": 2}]):
        with pytest.raises(PlanError):
            seq(bad)
    with pytest.raises(PlanError):
        plan_sequence({"steps": [{"kind": "xy", "x": -60, "y": -40}], "target": {"x": 1}}, START, BOX, ZERO)
    with pytest.raises(PlanError):
        seq([{"kind": "wait", "s": 0.1}] * (moveplan.MAX_POINTS + 1))


def test_twin_plans_and_runs_a_sequence_on_sim(sim):
    svc, tw = sim
    homed(svc)
    out = tw.plan_move({"name": "three points", "steps": [
        {"kind": "xy", "x": -40, "y": -30}, {"kind": "to", "x": -60, "y": -30, "z": -8},
        {"kind": "to", "x": -60, "y": -50, "z": -10, "approach": {"dist": 1, "step": 0.5, "feed": 100}}]})
    assert out["ok"], out["why"]
    assert out["name"] == "three points" and out["step_of"][0] == 0 and out["step_of"][-1] == 2
    tw.run({"plan_id": out["plan_id"]})
    assert wait_for(lambda: not tw.jobs.running(), 30)
    assert tw.jobs.prog["state"] == "done", tw.jobs.prog
    assert svc.wd.tripped is None
    assert svc.status()["mpos"] == pytest.approx([-60.0, -50.0, -10.0], abs=0.026)
    svc.rules = BENCH  # the user adds a zone across the front of Y
    svc.apply_rules()
    bad = tw.plan_move({"steps": [{"kind": "xy", "x": -40, "y": -400}]})
    assert bad["ok"] is False and bad["plan_id"] is None and "camera bench" in bad["why"][0]


def test_machine_model_endpoint_reads_the_model_file(fake):
    _, tw = fake
    m = tw.model()
    assert m["name"] == "Shapeoko 4 XL" and m["junction_deviation_mm"] == pytest.approx(0.02)
    assert m["axes"]["X"]["accel_mm_s2"] == 500 and m["axes"]["Z"]["max_rate_mm_min"] == 1000
    assert m["axes"]["Y"]["lost_motion_um"] == pytest.approx(3.33) and m["axes"]["Y"]["travel_mm"] == 456
    assert "$$" in m["source"]
    lim = m["limits"]
    assert lim["known"] is False and lim["jog_feed_xy"] is None  # not connected: no motion, no caps
    assert lim["step_cap_mm"] == {"X": 10, "Y": 10, "Z": 5} and lim["max_dwell_s"] == 10
    json.dumps(m)
    svc, _ = fake
    svc.connect()
    svc.unlock()
    lim = tw.model()["limits"]
    assert lim["known"] and lim["source"].startswith("controller $$")
    assert lim["jog_feed_xy"] == 1000 and lim["jog_feed_z"] == 300  # not homed: the old caps
    assert lim["plan_feed_xy"] == 10000 and lim["plan_feed_z"] == 1000
    svc.home()
    lim = tw.state()["limits"]
    # homed hold-to-jog: Jamie's caps (2500 XY, 600 Z), never the machine's full rate; steps use it
    assert lim["jog_feed_xy"] == 2500 and lim["jog_feed_z"] == 600 and lim["step_feed"]["Z"] == 1000
    svc.set_speed_limit(4000, 500)
    lim = tw.state()["limits"]
    assert lim["jog_feed_xy"] == 2500 and lim["jog_feed_z"] == 500 and lim["plan_feed_z"] == 500 and lim["session"] == {"xy": 4000, "z": 500}
    json.dumps(tw.state())


def test_http_sequence_and_model(server):
    port, app, _ = server
    code, m = jreq(port, "GET", "/api/machine/model")
    assert code == 200 and m["axes"]["X"]["travel_mm"] == 865
    for p in ("/api/connect", "/api/unlock", "/api/home"):
        assert req(port, "POST", p, {})[0] == 200
    code, out = jreq(port, "POST", "/api/move/plan", {"steps": [{"kind": "to", "x": -20, "y": -15, "z": -8}]})
    assert code == 200 and out["ok"] and out["plan_id"]
    code, out = jreq(port, "POST", "/api/move/plan", {"steps": [{"kind": "nope"}]})
    assert code == 409 and "kind" in out["error"]


def test_http_session_speed_limit(server):
    port, app, _ = server
    assert jreq(port, "POST", "/api/speed/limit", {"xy": 3000})[0] == 409  # not connected yet
    for p in ("/api/connect", "/api/unlock", "/api/home"):
        assert req(port, "POST", p, {})[0] == 200
    code, st = jreq(port, "GET", "/api/status")
    assert code == 200 and st["speeds"]["known"] and st["speeds"]["machine"]["X"] == 10000  # the sim's $$
    code, out = jreq(port, "POST", "/api/speed/limit", {"xy": 3000})
    assert code == 200 and out["session"] == {"xy": 3000, "z": 1000} and out["effective"]["X"] == 3000
    assert jreq(port, "POST", "/api/speed/limit", {"xy": 20000})[0] == 409  # never above the machine's
    code, tw = jreq(port, "GET", "/api/twin/state")
    assert tw["limits"]["jog_feed_xy"] == 2500  # hold-jog cap stays under a session limit above it
    assert jreq(port, "POST", "/api/jog", {"axis": "X", "dist": -1, "feed": 3001})[0] == 409
    assert jreq(port, "POST", "/api/jog", {"axis": "X", "dist": -1, "feed": 3000})[0] == 200
    code, out = jreq(port, "POST", "/api/speed/limit", {"clear": True})
    assert code == 200 and out["session"] is None and out["effective"]["X"] == 10000
    assert not any(x.startswith("$1") for x in app.svc.link.t.received)  # no $ setting ever written


def test_last_work_zero_survives_a_rehome_and_restores_on_request(fake, tmp_path):
    """2026-12-18: an Abort reset the board, homing came back but the zero was gone and had to be
    typed back from the log. The last zero set is kept on disk; restoring it is a button, never
    automatic (a tool change moves Z), and only once homed again."""
    svc, tw = fake
    assert tw.last_work_zero() is None
    homed(svc)
    tw.set_work_zero({"axes": "xy", "mpos": [-381.425, -280.15, -10]})
    tw.set_work_zero({"axes": "z", "mpos": [-381.425, -280.15, -88.93]})
    kept = tw.last_work_zero()
    assert (kept["X"], kept["Y"], kept["Z"]) == (-381.425, -280.15, -88.93) and kept["t"] > 0
    svc._unhome("test: board reset")
    assert all(v is None for v in svc.work_zero.values())
    with pytest.raises(Exception, match="homed"):
        tw.restore_work_zero({"axes": "xyz"})
    assert all(v is None for v in svc.work_zero.values())  # nothing restored while unhomed
    svc.home()
    assert tw.restore_work_zero({"axes": "xy"}) == {"x": -381.425, "y": -280.15, "z": None}
    assert tw.restore_work_zero({"axes": "xyz"}) == {"x": -381.425, "y": -280.15, "z": -88.93}
    # a fresh Twin (app restart) still knows it
    again = twin_mod.Twin(tw.app, tmp_path / "positions.json", tmp_path / "twin")
    assert again.last_work_zero()["Z"] == -88.93



# ------------------------------------------------------------ trace the job outline
def _segs(text):
    from cam import gcode
    return gcode.parse(text)


TRACE_ZERO = {"X": -400.0, "Y": -250.0, "Z": -80.0}
TRACE_JOB = "G21 G90\nG1 Z3 F500\nG1 X10 Y20 F2000\nG1 Z-1 F150\nG1 X60 Y20 F600\nG1 X60 Y50\nG1 Z3\nG1 X200 Y200 Z10 F2000\n"


def test_trace_job_follows_the_cut_outline_plus_tool_radius_above_the_work_top():
    outline = moveplan.job_outline(_segs(TRACE_JOB), 6.35, TRACE_ZERO, 1.0)
    p = plan_demo("trace-job", {}, START, BOX, [], outline)
    assert p.ok, p.why
    r = 3.175 + 1.0
    trace = [q for q in pts(p) if q[2] == pytest.approx(-75.0)]  # work top -80 + 5
    xs, ys = [q[0] for q in trace], [q[1] for q in trace]
    assert min(xs) == pytest.approx(-400 + 10 - r, abs=0.03) and max(xs) == pytest.approx(-400 + 60 + r, abs=0.03)
    assert min(ys) == pytest.approx(-250 + 20 - r, abs=0.03) and max(ys) == pytest.approx(-250 + 50 + r, abs=0.03)
    assert pts(p)[-1][2] > -75.0  # ends back up at travel height
    assert sum(1 for leg in p.legs if leg.dwell_s) == 4  # a pause at each corner


def test_trace_job_refuses_without_a_job_a_cut_or_a_zero():
    with pytest.raises(PlanError):
        plan_demo("trace-job", {}, START, BOX, [], None)
    with pytest.raises(PlanError):
        moveplan.job_outline(_segs("G21\nG1 Z3 F500\nG1 X10 Y10 F2000\n"), 6.35, TRACE_ZERO, 1.0)
    with pytest.raises(PlanError):
        moveplan.job_outline(_segs(TRACE_JOB), 6.35, {"X": None, "Y": -250.0, "Z": -80.0}, 1.0)



def test_trace_box_goes_round_the_two_saved_corners_at_the_set_height():
    pos = [{"name": "area corner 1", "mpos": [-430.0, -200.0, -40.0]},
           {"name": "area corner 2", "mpos": [-300.0, -260.0, -40.0]}]
    p = plan_demo("trace-box", {"above": 3}, START, BOX, pos, (None, -80.0))
    assert p.ok, p.why
    trace = [q for q in pts(p) if q[2] == pytest.approx(-77.0)]
    assert {round(q[0]) for q in trace} == {-430, -300} and {round(q[1]) for q in trace} == {-260, -200}
    assert sum(1 for leg in p.legs if leg.dwell_s) == 4
    with pytest.raises(PlanError):
        plan_demo("trace-box", {}, START, BOX, pos[:1], (None, -80.0))
    with pytest.raises(PlanError):
        plan_demo("trace-box", {}, START, BOX, pos, (None, None))


# ------------------------------------------------------------ fixtures (stock, usable area, clamps)
def test_http_fixtures_read_only_and_plan_warnings(server):
    port, app, bench = server
    code, fx = jreq(port, "GET", "/api/fixtures")
    assert code == 200
    assert fx["stock"] is None and fx["stock_why"] == "no job loaded"
    assert fx["area"] is None and "area corner" in fx["area_why"]
    assert fx["clamps"]["clamps"] == []
    assert fx["clamps"]["status"] in ("no-colour", "no-frame")  # the sim camera is grey, like the real one
    assert "stale" in fx["clamps"]["calibration"]
    # a plan carries the clamp warnings list (empty: no estimates)
    for p in ("/api/connect", "/api/unlock", "/api/home"):
        assert req(port, "POST", p, {})[0] == 200
    assert wait_for(lambda: jreq(port, "GET", "/api/twin/state")[1]["homed"], 60)
    code, plan = jreq(port, "POST", "/api/move/plan", {"target": {"x": -50, "y": -50}})
    assert code == 200 and plan["clamp_warnings"] == []


def test_plan_warns_when_the_path_crosses_a_clamp_estimate(server):
    port, app, bench = server
    for p in ("/api/connect", "/api/unlock", "/api/home"):
        assert req(port, "POST", p, {})[0] == 200
    assert wait_for(lambda: jreq(port, "GET", "/api/twin/state")[1]["homed"], 60)
    app.svc.set_work_zero_at("XYZ", (-300.0, -150.0, -60.0))
    m = app.svc.link.status.mpos
    # the plan goes up, across at safe Z, then down at the target: put the clamp at the target
    clamp = {"poly": [[m[0] - 70, m[1] - 10], [m[0] - 50, m[1] - 10], [m[0] - 50, m[1] + 10], [m[0] - 70, m[1] + 10]],
             "height_mm": 20.0, "conf": 0.7}
    app.twin.fixtures.clamps = lambda plate_z: {"status": "ok", "plate_z": -60.0, "calibration": {"stale": False},
                                                "clamps": [clamp]}
    code, plan = jreq(port, "POST", "/api/move/plan", {"target": {"x": m[0] - 60, "z": -55}})
    assert code == 200 and plan["ok"]
    assert len(plan["clamp_warnings"]) == 1 and "estimated clamp 1" in plan["clamp_warnings"][0]["text"]


def test_a_real_machine_is_never_drawn_from_a_simulated_carriage(fake):
    """sim_physical (the simulator's real carriage, drawn by the page) is never in a real machine's
    state: a real machine is always drawn at MPos."""
    svc, tw = fake
    homed(svc)
    svc.jog("X", -5, 500)
    assert "sim_physical" not in tw.state()


def test_the_simulators_carriage_is_drawn_but_mpos_still_rules(sim):
    from types import SimpleNamespace
    from controllers.firmsim import FirmwareSim, config_for
    svc, tw = sim
    homed(svc)
    fw = FirmwareSim(config_for("grbl11", homing_enabled=False))
    fw.phys = [-1.0, -2.0, -3.0]; fw._phys_from = list(fw.pos)
    tw.app.sim_bench = SimpleNamespace(grbl=fw)
    st = tw.state()
    assert st["sim_physical"] == [-1.0, -2.0, -3.0]
    assert st["mpos"] == [-3.0, -3.0, -3.0], "the readout stays MPos"
    assert st["box"]["y"][0] == pytest.approx(-454.0), "limits stay on MPos"
