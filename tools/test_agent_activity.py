"""What the assistant is doing, announced live (studioapi/activity.py): derived from the agent
requests themselves, carried by GET /api/status, named by the MCP tool; and the Follow preference."""
from __future__ import annotations

import http.client
import json

from agentapi.testing import AGENT, req, sim_app_server
from studioapi.activity import Activity, target_of


def areq(port, method, path, body=None, tool=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    h = {"Host": f"localhost:{port}", "X-Studio-Agent": AGENT}
    if tool:
        h["X-Studio-Tool"] = tool
    data = None
    if body is not None:
        data, h["Content-Type"] = json.dumps(body), "application/json"
    c.request(method, path, body=data, headers=h)
    r = c.getresponse()
    return r.status, json.loads(r.read() or b"null")


def agent_feed(port):
    code, st = req(port, "GET", "/api/status")
    assert code == 200
    return st["agent"]


def test_status_carries_each_agent_action_as_it_happens(tmp_path):
    with sim_app_server(tmp_path) as (port, app):
        assert agent_feed(port)["events"] == [] and agent_feed(port)["active"] is False
        areq(port, "GET", "/api/agent")                     # the MCP heartbeat: not shown
        assert agent_feed(port)["events"] == []
        code, _ = areq(port, "PUT", "/api/cam/docs/bracket", {"doc": {"version": 1, "name": "Bracket"}},
                       tool="studio_cam_doc_put")
        feed = agent_feed(port)
        ev = feed["events"][-1]
        assert feed["active"] is True
        assert ev["agent"] == AGENT and ev["tool"] == "studio_cam_doc_put"
        assert ev["target"]["kind"] == "job" and ev["target"]["job"] == "bracket" and ev["target"]["step"] == "part"
        assert "bracket" in ev["text"] and ev["status"] in ("ok", "refused") and ev["code"] == code
        # the same tool's next request is the same line, not a new one
        n = len(feed["events"])
        areq(port, "GET", "/api/cam/docs/bracket", tool="studio_cam_doc_put")
        assert len(agent_feed(port)["events"]) == n
        # a planned move: Control, framed
        areq(port, "POST", "/api/move/plan", {"target": {"x": -10}, "frame": "machine"}, tool="studio_plan_move")
        ev = agent_feed(port)["events"][-1]
        assert ev["target"]["kind"] == "control" and ev["target"]["plan"] and ev["text"] == "Planning a move"
        assert len(ev["target"].get("path") or []) >= 2 or ev["status"] == "refused"
        # a refusal says so
        code, _ = areq(port, "POST", "/api/home", {})
        ev = agent_feed(port)["events"][-1]
        assert code == 403 and ev["status"] == "refused" and ev["error"]


def test_approval_requests_name_the_card(tmp_path):
    with sim_app_server(tmp_path) as (port, app):
        assert req(port, "POST", "/api/connect", {})[0] == 200
        assert req(port, "POST", "/api/home", {})[0] == 200
        code, card = areq(port, "POST", "/api/approvals", {"action": "jog", "params": {"axis": "X", "dist": -1, "feed": 300}},
                          tool="studio_request_motion")
        assert code == 201, card
        ev = agent_feed(port)["events"][-1]
        assert ev["target"]["kind"] == "approval" and ev["target"]["approval"] == card["id"]
        assert ev["text"] == "Asking you to approve: jog"


def test_feature_edits_name_the_feature():
    a = Activity()
    i = a.record("claude", "POST", "/api/jobs/bracket/features", {"op": "add", "kind": "hole"}, "studio_edit_feature")
    a.finish(i, 200, {"feature": {"id": "f3", "name": "Hole 3"}})
    ev = a.snapshot()["events"][-1]
    assert ev["target"] == {"kind": "job", "job": "bracket", "step": "part", "feature": "f3"}
    t = target_of("POST", "/api/jobs/bracket/features", {}, {"op": "update", "id": "f1"}, None)
    assert t["feature"] == "f1"
    assert target_of("GET", "/api/flow/next", {"job": "bracket"}, None, "studio_next_step") == {"kind": "job", "job": "bracket"}
    assert target_of("GET", "/api/studio/machines/shapeoko-5/page", {}, None, None)["machine"] == "shapeoko-5"
    assert target_of("GET", "/api/cam/docs/../x", {}, None, None)["kind"] == "none"   # names only as the route allows


def test_mcp_tools_name_themselves_on_every_request(tmp_path):
    from agentapi import client as C
    from agentapi import mcp_server
    with sim_app_server(tmp_path) as (port, app):
        cl = C.Client(f"http://localhost:{port}", "Claude Code")
        m = mcp_server.build(cl)
        tools = {t.name: t for t in m._tool_manager.list_tools()}
        assert all(getattr(t.fn, "_studio_tool", None) == name for name, t in tools.items())
        tools["studio_positions"].fn()
        ev = agent_feed(port)["events"][-1]
        assert ev["tool"] == "studio_positions" and ev["agent"] == "Claude Code"
        cl.get("/api/agent")           # outside a tool (the heartbeat thread): no tool header, not shown
        assert agent_feed(port)["events"][-1]["tool"] == "studio_positions"


def test_follow_is_remembered_and_defaults_on(tmp_path):
    with sim_app_server(tmp_path) as (port, app):
        code, st = req(port, "GET", "/api/studio/settings")
        assert st["assistant"]["follow"] is True
        assert req(port, "POST", "/api/studio/settings", {"assistant": {"follow": False}})[0] == 200
        assert req(port, "GET", "/api/studio/settings")[1]["assistant"]["follow"] is False
        from studioapi import settings as S
        assert json.loads(S.path_for(app).read_text())["assistant"]["follow"] is False
        assert req(port, "POST", "/api/studio/settings", {"assistant": {"follow": "yes"}})[0] == 400
        assert areq(port, "POST", "/api/studio/settings", {"assistant": {"follow": True}})[0] == 403
