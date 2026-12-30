"""Approval gate (agentapi): lifecycle create -> approve -> execute, deny, expiry, params /
state mismatch, real-cut confirm, agents refused on every motion route while the UI's own
calls keep working unchanged. Simulated machine only (SimBench), ephemeral port."""
import pytest

from agentapi import approvals as ap
from agentapi.testing import AGENT, ready_machine, req, sim_app_server, wait_for


@pytest.fixture
def server(tmp_path):
    with sim_app_server(tmp_path) as s:
        yield s


def ask(port, action, params=None, **kw):
    return req(port, "POST", "/api/approvals", {"action": action, "params": params or {}, **kw}, agent=AGENT)


# ------------------------------------------------------------ agents are refused on motion routes
MOTION_ROUTES = [("/api/home", {}), ("/api/unlock", {}), ("/api/jog", {"axis": "X", "dist": -1, "feed": 500}),
                 ("/api/move/step", {"axis": "X", "dist": -1}), ("/api/move/run", {"plan_id": "x"}),
                 ("/api/job/run", {"mode": "air"}), ("/api/job/continue", {}), ("/api/job/resume", {}),
                 ("/api/motion/resume", {}), ("/api/workzero/set", {"axes": "xyz"}), ("/api/job/zero", {"axes": "XYZ"})]
# hunt 2 blocker: a stored macro ran from an agent with no approval. Every machine route that is not
# explicitly open to agents is refused, including ones nobody listed.
NOT_FOR_AGENTS = [("/api/job/macro", {"name": "probe"}), ("/api/disconnect", {}), ("/api/workzero/restore", {}),
                  ("/api/speed/limit", {"mm_min": 5000}), ("/api/job/feed", {"op": "+10"}),
                  ("/api/job/heightmap", {"map": None}), ("/api/motion/feed", {"pct": 150}),
                  ("/api/dial/zero", {}), ("/api/some/route/added/later", {})]
HUMAN_ONLY = [("/api/jog/hold", {"axis": "X", "dir": 1, "feed": 100}), ("/api/rearm", {}),
              ("/api/suite/run", {"suite": "x", "setup": "Y-"}), ("/api/gauge/run", {}), ("/api/prompt", {"value": 1}),
              ("/api/job/checked", {"by": "me"})]


def test_agent_motion_routes_refused_without_approval(server):
    port, app = server
    ready_machine(port, app)
    before = list(app.svc.link.status.mpos)
    for path, body in MOTION_ROUTES:
        code, out = req(port, "POST", path, body, agent=AGENT)
        assert code == 403 and out["needs_approval"], (path, out)
    for path, body in HUMAN_ONLY + NOT_FOR_AGENTS:
        code, out = req(port, "POST", path, body, agent=AGENT)
        assert code == 403 and out["human_only"], (path, out)
    assert not app.jobs.running() and list(app.svc.link.status.mpos) == before
    assert app.svc.link is not None, "an agent cannot disconnect the controller"
    # read, plan and stop stay open to agents
    assert req(port, "GET", "/api/twin/state", agent=AGENT)[0] == 200
    code, plan = req(port, "POST", "/api/move/plan", {"target": {"x": -50}}, agent=AGENT)
    assert code == 200 and plan["ok"]
    assert req(port, "POST", "/api/stop", {"source": "test"}, agent=AGENT)[0] == 200


def test_work_zero_from_an_agent_waits_for_a_person(server):
    """No motion, but every later cut is placed from it: an agent asks, a person approves."""
    port, app = server
    ready_machine(port, app)
    before = dict(app.svc.work_zero)
    code, card = ask(port, "workzero.set", {"axes": "xy"}, reason="zero on the stock corner")
    assert code == 201 and card["status"] == "pending" and card["title"] == "Set work zero for X and Y"
    assert any(s.startswith("after: ") for s in card["summary"])
    assert dict(app.svc.work_zero) == before, "nothing changes until a person approves"
    code, done = req(port, "POST", f"/api/approvals/{card['id']}/approve", {"by": "jamie"})
    assert code == 200 and done["status"] == "executed"
    mp = list(app.svc.link.status.mpos)
    assert app.svc.work_zero["X"] == pytest.approx(mp[0], abs=0.01) and app.svc.work_zero["Y"] == pytest.approx(mp[1], abs=0.01)


@pytest.mark.parametrize("path", ["/api/stop", "/api/motion/abort", "/api/job/abort"])
def test_agent_stop_is_logged_as_the_agents(server, path):
    """hunt 2 minor 4: an agent may always STOP (the safe direction), but the trip and the person's
    Re-arm message name the agent, not "operator STOP"."""
    port, app = server
    ready_machine(port, app)
    assert req(port, "POST", path, {}, agent=AGENT)[0] == 200
    assert wait_for(lambda: app.svc.wd.tripped, 5)
    assert app.svc.wd.tripped == f"STOP sent by {AGENT}"
    code, out = req(port, "POST", "/api/home", {})  # the person's next Home says who stopped it
    assert code == 409 and f"STOP sent by {AGENT}" in out["error"] and "Re-arm" in out["error"]


def test_person_stop_still_reads_operator(server):
    port, app = server
    ready_machine(port, app)
    assert req(port, "POST", "/api/stop", {"source": "STOP button"})[0] == 200
    assert app.svc.wd.tripped == "operator STOP"


def test_ui_calls_unchanged(server):
    """No agent header = the page: the same routes move the machine directly, as before."""
    port, app = server
    ready_machine(port, app)
    code, st = req(port, "POST", "/api/move/step", {"axis": "x", "dist": -2})
    assert code == 200 and st["mpos"][0] == pytest.approx(-5.0, abs=0.03)
    code, plan = req(port, "POST", "/api/move/plan", {"target": {"x": -30, "y": -20, "z": -10}})
    code, run = req(port, "POST", "/api/move/run", {"plan_id": plan["plan_id"]})
    assert code == 200 and run["started"]
    assert wait_for(lambda: not app.jobs.running())
    assert req(port, "GET", "/api/approvals")[1]["approvals"] == []


# ------------------------------------------------------------ lifecycle
def test_create_approve_execute_move(server):
    port, app = server
    ready_machine(port, app)
    code, card = ask(port, "move", {"target": {"x": -60, "y": -40, "z": -10}}, reason="look at the clamp")
    assert code == 201 and card["status"] == "pending" and card["requested_by"] == AGENT
    assert card["title"].startswith("Move to MPos -60.00") and card["preview"]["path"][-1][:3] == [-60, -40, -10]
    assert card["command_id"] == "studio.control.move" and {c["id"] for c in card["checklist"]} >= {"homed", "watchdog"}
    assert 119 <= card["expires_in_s"] <= 120 and not app.jobs.running()
    code, pend = req(port, "GET", "/api/approvals?status=pending")
    assert [a["id"] for a in pend["approvals"]] == [card["id"]]
    # the agent cannot approve its own request
    code, out = req(port, "POST", f"/api/approvals/{card['id']}/approve", {}, agent=AGENT)
    assert code == 403
    code, done = req(port, "POST", f"/api/approvals/{card['id']}/approve", {"by": "jamie"})
    assert code == 200 and done["status"] == "executed" and done["decided_by"] == "jamie"
    assert done["result"]["started"]
    assert wait_for(lambda: not app.jobs.running())
    assert list(app.svc.link.status.mpos) == pytest.approx([-60, -40, -10], abs=0.03)
    # single use
    code, out = req(port, "POST", f"/api/approvals/{card['id']}/approve", {})
    assert code == 409 and "executed" in out["error"]


def test_home_and_jog_through_approvals(server):
    port, app = server
    assert req(port, "POST", "/api/connect", {}, agent=AGENT)[0] == 200  # no motion: allowed
    code, card = ask(port, "home")
    assert code == 201
    code, done = req(port, "POST", f"/api/approvals/{card['id']}/approve", {})
    assert code == 200 and done["status"] == "executed" and app.svc.box is not None
    code, card = ask(port, "jog", {"axis": "y", "dist": -1.5})
    assert code == 201 and card["preview"]["to_mpos"][1] == pytest.approx(-4.5)
    code, done = req(port, "POST", f"/api/approvals/{card['id']}/approve", {})
    assert done["status"] == "executed" and done["result"]["mpos"][1] == pytest.approx(-4.5, abs=0.03)
    assert ask(port, "jog", {"axis": "z", "dist": 6})[0] == 409  # over the Z step cap: refused up front
    assert ask(port, "jog", {"axis": "y", "dist": 4})[0] == 409  # outside the homed box


def test_job_air_then_real_needs_confirm(server):
    port, app = server
    ready_machine(port, app)
    code, card = ask(port, "job.run", {"mode": "air", "job_id": "2026-12-18/tiny"})
    assert code == 201 and not card["needs_confirm"] and card["preview"]["lines"] > 0
    assert req(port, "POST", f"/api/approvals/{card['id']}/approve", {})[1]["status"] == "executed"
    assert wait_for(lambda: not app.jobs.running(), 60) and app.jobs.prog["state"] == "done"
    code, card = ask(port, "job.run", {"mode": "real"})
    assert code == 201 and card["needs_confirm"] and card["preview"]["spindle"] is True
    router = next(c for c in card["checklist"] if c["id"] == "router")
    assert router["ok"] is False
    code, out = req(port, "POST", f"/api/approvals/{card['id']}/approve", {})
    assert code == 409 and "router" in out["error"]
    assert req(port, "GET", f"/api/approvals/{card['id']}")[1]["status"] == "pending"  # still decidable
    code, done = req(port, "POST", f"/api/approvals/{card['id']}/approve", {"confirm": True})
    assert code == 200 and done["status"] == "executed"
    assert wait_for(lambda: not app.jobs.running(), 60) and app.jobs.prog["state"] == "done"
    assert ask(port, "job.run", {"mode": "air", "job_id": "other/job"})[0] == 409  # not the loaded job


def test_deny(server):
    port, app = server
    ready_machine(port, app)
    code, card = ask(port, "move", {"target": {"x": -70}})
    code, out = req(port, "POST", f"/api/approvals/{card['id']}/deny", {"why": "not now"})
    assert code == 200 and out["status"] == "denied" and out["error"] == "not now"
    assert req(port, "POST", f"/api/approvals/{card['id']}/approve", {})[0] == 409
    assert not app.jobs.running() and app.svc.link.status.mpos[0] == pytest.approx(-3.0)
    assert req(port, "POST", f"/api/approvals/{card['id']}/deny", {}, agent=AGENT)[0] == 403


def test_expiry(server):
    port, app = server
    ready_machine(port, app)
    t = [1000.0]
    app.agentapi.approvals.clock = lambda: t[0]
    code, card = ask(port, "move", {"target": {"x": -70}}, ttl_s=30)
    assert code == 201
    t[0] += 31
    code, out = req(port, "GET", f"/api/approvals/{card['id']}")
    assert out["status"] == "expired"
    code, out = req(port, "POST", f"/api/approvals/{card['id']}/approve", {})
    assert code == 409 and "expired" in out["error"] and not app.jobs.running()
    assert ask(port, "move", {"target": {"x": -70}}, ttl_s=1)[0] == 409  # ttl below 5 s refused


def test_state_change_makes_it_stale(server):
    port, app = server
    ready_machine(port, app)
    code, card = ask(port, "job.run", {"mode": "air"})
    assert code == 201
    # the human moves work zero (and so where the job lands) after the request
    assert req(port, "POST", "/api/workzero/set", {"axes": "xy", "mpos": [-410.0, -150.0, -20.0]})[0] == 200
    code, out = req(port, "POST", f"/api/approvals/{card['id']}/approve", {})
    assert code == 409 and out["status"] == "stale" and "work_zero" in out["error"]
    assert not app.jobs.running()
    # the machine moving also invalidates it
    code, card = ask(port, "move", {"target": {"x": -80}})
    assert req(port, "POST", "/api/move/step", {"axis": "y", "dist": -1})[0] == 200
    code, out = req(port, "POST", f"/api/approvals/{card['id']}/approve", {})
    assert out["status"] == "stale" and "mpos" in out["error"]


def test_params_mismatch_rejected(server):
    """Params are bound by hash: tampering with the stored request makes it stale."""
    port, app = server
    ready_machine(port, app)
    code, card = ask(port, "move", {"target": {"x": -80}})
    store = app.agentapi.approvals
    a = store.get(card["id"])
    store._items[a.id] = ap.replace(a, params={"target": {"x": -800}})
    code, out = req(port, "POST", f"/api/approvals/{card['id']}/approve", {})
    assert code == 409 and out["status"] == "stale" and "params" in out["error"]
    assert not app.jobs.running()


def test_fingerprint_mismatch_rejected(server, monkeypatch):
    """If re-planning at approve time gives a different path, nothing runs."""
    port, app = server
    ready_machine(port, app)
    code, card = ask(port, "move", {"target": {"x": -80}})
    real_plan = app.twin.plan_move

    def other(body):
        out = real_plan(body)
        out["path"] = out["path"] + [[-81.0, -3.0, -3.0, 1500]]
        return out
    monkeypatch.setattr(app.twin, "plan_move", other)
    code, out = req(port, "POST", f"/api/approvals/{card['id']}/approve", {})
    assert out["status"] == "stale" and "not the one" in out["error"] and not app.jobs.running()


def test_refused_up_front(server):
    port, app = server
    assert ask(port, "home")[0] == 409  # not connected
    assert ask(port, "fly")[0] == 409
    ready_machine(port, app)
    from test_twin import BENCH
    app.svc.rules_fn = lambda: BENCH  # a user-defined zone across the front of Y
    app.svc.apply_rules()
    code, out = ask(port, "move", {"target": {"x": -100, "y": -400}})
    assert code == 409 and "camera bench" in out["error"]
    assert req(port, "POST", "/api/approvals", ["x"], agent=AGENT)[0] == 400


def test_long_poll_and_sse_shape(server):
    import threading

    port, app = server
    ready_machine(port, app)
    code, card = ask(port, "move", {"target": {"x": -65}})
    threading.Timer(0.3, lambda: req(port, "POST", f"/api/approvals/{card['id']}/deny", {})).start()
    code, out = req(port, "GET", f"/api/approvals/{card['id']}?wait=10", agent=AGENT)
    assert out["status"] == "denied"
    import http.client
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    c.request("GET", "/api/approvals/events", headers={"Host": f"localhost:{port}"})
    r = c.getresponse()
    assert r.getheader("Content-Type") == "text/event-stream"
    assert r.readline() == b"event: approvals\n" and r.readline().startswith(b"data: {")
    c.close()


def test_store_unit_expiry_and_cleanup():
    t = [0.0]
    s = ap.ApprovalStore(clock=lambda: t[0])
    pv = ap.Preview("t", (), {}, "fp")
    a = ap.Approval("a1", "home", {}, ap.digest({}), "h", {}, pv, "x", "", 0.0, 10.0)
    s._items["a1"] = a
    assert s.get("a1").status == "pending"
    t[0] = 10.0
    assert s.get("a1").status == "expired"
    with pytest.raises(ap.NotFound):
        s.get("nope")


def test_capabilities_and_status(server):
    port, app = server
    code, cap = req(port, "GET", "/api/agent", agent=AGENT)
    assert code == 200 and "job.run" in cap["actions"] and cap["namespaces"]["learn"] is True
    code, st = req(port, "GET", "/api/agent/status", agent=AGENT)
    assert code == 200 and st["approvals"]["pending"] == 0 and st["machine"]["connected"] is False
    code, out = req(port, "GET", "/api/learn/tests", agent=AGENT)
    assert code == 404 and out["error"] == "not available on this server"   # unknown learn route
    code, out = req(port, "GET", "/api/learn/machines", agent=AGENT)
    assert code == 200 and any(m["id"] == "shapeoko-4xl" for m in out["machines"])
    assert req(port, "GET", "/api/sessions")[0] == 200 and req(port, "GET", "/api/recordings")[0] == 200
