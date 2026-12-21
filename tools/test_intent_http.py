"""intent.api.handle: the HTTP hand-off used by agentapi.routes."""
import intent.api as A


def test_profile_route_and_unknown():
    code, obj = A.handle(None, "GET", "/api/intent/profile", {}, None, None)
    assert code == 200 and "params" in obj
    assert A.handle(None, "GET", "/api/intent/nope", {}, None, None) is None


def test_emit_refuses_bad_names():
    code, obj = A.handle(None, "POST", "/api/intent/emit", {}, {"name": "../x", "plan": {}}, "bot")
    assert code == 400
