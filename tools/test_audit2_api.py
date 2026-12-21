"""Audit 2 server findings: settings root (C9), the assistant gate (C11, C17), machine ids (C13),
the simulator profile (C14), Learn with no mic (C16), plans kept with the job (A10), agent parity
(C10, C12), MDI (A5), STEP capability (A7)."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from studioapi import settings as S


def test_c9_settings_follow_studio_data_root(tmp_path, monkeypatch):
    monkeypatch.delenv("STUDIO_SETTINGS", raising=False)
    monkeypatch.setenv("STUDIO_DATA_ROOT", str(tmp_path))
    real = SimpleNamespace(jobs=None)
    assert S.path_for(real) == tmp_path.resolve() / "studio-data" / "settings.json"


# ---------------------------------------------------------------- C11, C17: the assistant gate
import http.client  # noqa: E402

from agentapi.testing import req, sim_app_server  # noqa: E402


def _raw(port, method, path, body=None, cookie=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    h = {"Host": f"localhost:{port}"}
    if cookie:
        h["Cookie"] = cookie
    data = None
    if body is not None:
        data, h["Content-Type"] = json.dumps(body), "application/json"
    c.request(method, path, body=data, headers=h)
    r = c.getresponse()
    raw = r.read()
    return r.status, raw, r.getheader("Set-Cookie")


@pytest.fixture
def gated(tmp_path):
    with sim_app_server(tmp_path) as (port, app):
        app.require_ui_session = True
        (tmp_path / "studio" / "settings.json").write_text(json.dumps({"assistant": {"enabled": False}}))
        yield port, app


def test_c11_unidentified_caller_is_gated_like_an_agent(gated):
    port, _ = gated
    code, raw, _ = _raw(port, "GET", "/api/agent/status")
    assert code == 403 and b"assistant" in raw
    code, raw, _ = _raw(port, "POST", "/api/job/run", {"mode": "air"})
    assert code == 403


def test_c11_the_studio_page_session_passes(gated):
    port, _ = gated
    code, _, cookie = _raw(port, "GET", "/studio/")
    assert code == 200 and cookie and "HttpOnly" in cookie and "SameSite=Strict" in cookie
    sess = cookie.split(";")[0]
    code, raw, _ = _raw(port, "GET", "/api/agent/status", cookie=sess)
    assert code != 403
    code, raw, _ = _raw(port, "GET", "/api/status")  # plain status reads stay open (recorders, sidecars)
    assert code == 200


def test_c17_refusal_names_the_real_menu_item(gated):
    port, _ = gated
    code, raw, _ = _raw(port, "GET", "/api/agent/status")
    assert b"Help > AI assistant" in raw and b"Connect an assistant" not in raw


# ---------------------------------------------------------------- C13: no owner's machine id by default
def _app_with_machine(tmp_path, monkeypatch, mid="shapeoko4xl"):
    from learn import profile as LP
    monkeypatch.setenv("STUDIO_SETTINGS", str(tmp_path / "settings.json"))
    LP.create_machine(mid, "Shapeoko 4 XL (simulator)", "router", "Grbl", tmp_path / "machines")
    app = SimpleNamespace(machines_root=tmp_path / "machines", cam_docs_root=tmp_path / "docs", jobs=None)
    S.update(app, {"machines": [{"id": mid, "name": "S4XL", "connection": {"kind": "this-server"}}]})
    return app


def test_c13_default_machine_is_the_users(tmp_path, monkeypatch):
    app = _app_with_machine(tmp_path, monkeypatch)
    assert S.default_machine(app) == "shapeoko4xl"


def test_c13_intent_profile_and_spec_default_to_the_active_machine(tmp_path, monkeypatch):
    from intent import api
    from test_audit2_plan import OUTLINE
    app = _app_with_machine(tmp_path, monkeypatch)
    code, prof = api.handle(app, "GET", "/api/intent/profile", {}, None, None)
    assert code == 200 and prof["id"] == "shapeoko4xl"
    spec = {k: v for k, v in OUTLINE.items() if k != "machine"}
    code, plan = api.handle(app, "POST", "/api/intent/solve", {}, {"job_spec": spec}, None)
    assert code == 200 and plan["machine"] == "shapeoko4xl"


def test_c13_agent_schemas_do_not_name_the_owners_machine():
    import inspect

    from agentapi import mcp_server, schemas
    assert schemas.JobSpec.model_fields["machine"].default is None
    src = inspect.getsource(mcp_server)
    assert 'machine_id: str = "shapeoko-4xl"' not in src


# ---------------------------------------------------------------- C14: the simulator's own numbers
def test_c14_added_simulator_profile_matches_the_simulated_machine(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_SETTINGS", str(tmp_path / "settings.json"))
    with sim_app_server(tmp_path) as (port, app):
        app.machines_root = tmp_path / "machines"
        from learn import profile as LP0
        LP0.create_machine("other", "Other", "router", "", app.machines_root)  # not a fresh root: no example
        code, r = req(port, "POST", "/api/studio/machines", {"from": "this-server"})
        assert code == 200, r
        from learn import profile as LP
        p = LP.load_profile(r["added"], app.machines_root)["params"]
        assert p["travel_x_mm"]["value"] == 865.0 and p["travel_y_mm"]["value"] == 456.0
        assert p["steps_per_mm_z"]["value"] == 200.0 and p["max_rate_x_mm_min"]["value"] == 10000.0
        assert p["travel_x_mm"]["confidence"] == "estimated" and "model" in p["travel_x_mm"]["source"]
        assert p["stiffness_x_n_per_mm"]["confidence"] == "default"  # nothing else is claimed


# ---------------------------------------------------------------- C16: no mic says so
def test_c16_no_mic_fails_the_mic_check_with_the_reason():
    from learn import checks as C
    from learn import observe as O
    app = SimpleNamespace(svc=None, audio_status=lambda: {"available": False, "peak": None})
    obs = O.observations(app)
    out = C.evaluate(C.MIC_NOT_CLIPPING, obs)
    assert out.status == "fail" and "no microphone" in out.message
    assert C.evaluate(C.MIC_NOT_CLIPPING, {}).status == "pending"  # unknown is still pending


def test_c16_no_audio_at_all_is_also_a_reason():
    from learn import checks as C
    from learn import observe as O
    out = C.evaluate(C.MIC_NOT_CLIPPING, O.observations(SimpleNamespace(svc=None)))
    assert out.status == "fail" and "microphone" in out.message


# ---------------------------------------------------------------- C10: bring your own agent, packaged
def test_c10_running_studio_is_discoverable(tmp_path):
    from agentapi import client as CL
    assert CL.discovered_url(tmp_path) is None
    CL.write_discovery(tmp_path, 54321, sim=True)
    assert CL.discovered_url(tmp_path) == "http://localhost:54321"
    d = json.loads((tmp_path / "run" / "studio-url.json").read_text())
    assert d["port"] == 54321 and d["sim"] is True


def test_c10_assistant_gives_a_launch_that_needs_no_checkout(tmp_path, monkeypatch):
    import sys as _sys
    monkeypatch.setenv("STUDIO_SETTINGS", str(tmp_path / "settings.json"))
    with sim_app_server(tmp_path) as (port, app):
        code, a = req(port, "GET", "/api/assistant")
        assert code == 200 and a["mcp_launch"]["command"] == "uv"  # a source checkout: uv run
        monkeypatch.setattr(_sys, "frozen", True, raising=False)
        code, a = req(port, "GET", "/api/assistant")
        launch = a["mcp_launch"]
        assert launch["command"] == _sys.executable and launch["args"] == ["--mcp"]
        assert "STUDIO_URL" not in launch["env"]  # found at each launch, never a stale port


# ---------------------------------------------------------------- A7: STEP support says what it needs
def test_a7_capabilities_explain_missing_step_support_in_user_words(tmp_path, monkeypatch):
    import studioapi
    monkeypatch.setenv("STUDIO_SETTINGS", str(tmp_path / "settings.json"))
    with sim_app_server(tmp_path) as (port, _):
        monkeypatch.setattr(studioapi, "_has_build123d", lambda: False)
        code, c = req(port, "GET", "/api/studio/capabilities")
        assert code == 200 and c["step_import"] is False and "uv sync" not in c["step_import_why"]
        assert "STEP" in c["step_import_why"]
        monkeypatch.setattr(studioapi, "_has_build123d", lambda: True)
        code, c = req(port, "GET", "/api/studio/capabilities")
        assert c["step_import"] is True and c["step_import_why"] is None


def test_a7_desktop_app_ships_step_support():
    desk = Path(__file__).resolve().parents[1] / "desktop"
    assert '"build123d' in (desk / "pyproject.toml").read_text()
    assert "build123d" in (desk / "studio.spec").read_text()
