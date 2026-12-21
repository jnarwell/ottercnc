"""learn.api.handle: the HTTP hand-off used by agentapi.routes."""
import learn.api as A


def test_routes_read_and_refuse_agent_approval(tmp_path, monkeypatch):
    calls = {}
    monkeypatch.setattr(A, "list_machines", lambda root=None: [{"id": "m1"}])
    monkeypatch.setattr(A, "session_approve", lambda mid, by, human=False, root=None: calls.setdefault("ap", (mid, by, human)))
    assert A.handle(None, "GET", "/api/learn/machines", {}, None, None) == (200, {"machines": [{"id": "m1"}]})
    code, obj = A.handle(None, "POST", "/api/learn/m1/session/approve", {}, {"by": "x"}, "bot")
    assert code == 403 and "ap" not in calls
    code, _ = A.handle(None, "POST", "/api/learn/m1/session/approve", {}, {"by": "Jamie"}, None)
    assert code == 200 and calls["ap"] == ("m1", "Jamie", True)
    assert A.handle(None, "GET", "/api/learn/nothing/here/at/all", {}, None, None) is None


def test_real_profile_via_http():
    code, obj = A.handle(None, "GET", "/api/learn/shapeoko-4xl/profile", {}, None, None)
    assert code == 200 and "stiffness_x_n_per_mm" in obj["params"]
