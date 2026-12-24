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


def _launch(port, app):
    """The app's own window: it opens the one-time link and keeps the cookie from the redirect."""
    url = app.studioapi.launch_url(f"http://localhost:{port}")
    code, _, cookie = _raw(port, "GET", url.split(str(port), 1)[1])
    assert code == 303 and cookie and "HttpOnly" in cookie and "SameSite=Strict" in cookie
    return cookie.split(";")[0]


def test_c11_the_studio_page_session_passes(gated):
    port, app = gated
    sess = _launch(port, app)
    code, raw, _ = _raw(port, "GET", "/studio/", cookie=sess)
    assert code == 200 and b"<title>OtterCNC</title>" in raw
    code, raw, _ = _raw(port, "GET", "/api/agent/status", cookie=sess)
    assert code != 403
    code, raw, _ = _raw(port, "GET", "/api/status")  # plain status reads stay open (recorders, sidecars)
    assert code == 200


def test_plain_local_client_gets_no_person_session(gated):
    """settings.md 5: any program on the computer could GET /studio/ and take the person's cookie."""
    port, app = gated
    for page in ("/studio/", "/studio/index.html", "/", "/twin/"):
        code, raw, cookie = _raw(port, "GET", page)
        assert cookie is None, page
        assert code == 403 and b"Open OtterCNC from the app" in raw, page
    code, raw, cookie = _raw(port, "GET", "/studio/js/app.js")  # scripts hold no secret and set nothing
    assert code == 200 and cookie is None


def test_plain_local_client_is_refused_person_and_motion_routes(gated):
    port, app = gated
    (Path(app.data_root) / "studio" / "settings.json").write_text(json.dumps({"assistant": {"enabled": False}}))
    _raw(port, "GET", "/studio/")
    for method, path, body in (("GET", "/api/assistant", None), ("GET", "/api/tester", None),
                               ("POST", "/api/studio/settings", {"assistant": {"enabled": True}}),
                               ("POST", "/api/assistant/token", {}), ("POST", "/api/connect", {}),
                               ("POST", "/api/home", {}), ("POST", "/api/jog", {"axis": "X", "dist": 1}),
                               ("POST", "/api/job/run", {"mode": "air"})):
        code, raw, _ = _raw(port, method, path, body)
        assert code == 403, (method, path, code, raw[:200])
    assert S.load(app)["assistant"]["enabled"] is False


def test_plain_local_client_with_access_on_is_an_agent_not_the_person(gated):
    """Access on and no token required: a local program is an assistant, so motion needs approval."""
    port, app = gated
    (Path(app.data_root) / "studio" / "settings.json").write_text(
        json.dumps({"assistant": {"enabled": True, "require_token": False}}))
    code, raw, _ = _raw(port, "POST", "/api/job/run", {"mode": "air"})
    assert code == 403 and b"approval" in raw
    code, raw, _ = _raw(port, "POST", "/api/studio/settings", {"assistant": {"require_token": False}})
    assert code == 403 and b"human_only" in raw


def test_launch_link_works_once(gated):
    port, app = gated
    url = app.studioapi.launch_url(f"http://localhost:{port}")
    rel = url.split(str(port), 1)[1]
    code, _, cookie = _raw(port, "GET", rel)
    assert code == 303 and cookie
    code, raw, cookie = _raw(port, "GET", rel)
    assert code == 403 and cookie is None and b"already used" in raw
    code, _, cookie = _raw(port, "GET", "/studio/?launch=guessed")
    assert code == 403 and cookie is None


def test_c17_refusal_names_the_real_menu_item(gated):
    port, _ = gated
    code, raw, _ = _raw(port, "GET", "/api/agent/status")
    assert b"Settings > AI assistant" in raw and b"Connect an assistant" not in raw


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


# ---------------------------------------------------------------- settings.md 7: one set per install
def test_one_settings_set_per_install_sim_and_real(tmp_path, monkeypatch):
    """The setup answers, consent, install id and assistant token are the same on the simulator
    and on a real machine; only the machine list and the jobs are kept per side."""
    from studioapi import tester as T
    monkeypatch.delenv("STUDIO_SETTINGS", raising=False)
    monkeypatch.setenv("STUDIO_DATA_ROOT", str(tmp_path))
    from agentapi import simjobs
    sim, real = SimpleNamespace(jobs=None), SimpleNamespace(jobs=None)
    monkeypatch.setattr(simjobs, "is_sim", lambda app: app is sim)
    S.update(sim, {"first_run_done": True, "goals": ["steel"], "assistant": {"enabled": True},
                   "machines": [{"id": "sim-box", "name": "Sim", "connection": {"kind": "this-server"}}],
                   "open_jobs": ["job-1"]})
    T.set_sharing(sim, True)
    iid = T.public(sim)["install_id"]
    r = S.load(real)
    assert r["first_run_done"] and r["goals"] == ["steel"]
    assert r["assistant"]["token"] == S.load(sim)["assistant"]["token"] and r["assistant"]["enabled"]
    assert r["machines"] == [] and r["open_jobs"] == []  # the simulator's machine and jobs stay there
    assert T.public(real)["install_id"] == iid and T.public(real)["sharing"]["on"] is True
    S.update(real, {"goals": ["wood"], "open_jobs": ["real-1"]})
    assert S.load(sim)["goals"] == ["wood"] and S.load(sim)["open_jobs"] == ["job-1"]


def test_old_simulator_only_settings_carry_over(tmp_path, monkeypatch):
    """Before this, the simulator kept its own settings and tester folder: they become the install's."""
    from studioapi import tester as T
    monkeypatch.delenv("STUDIO_SETTINGS", raising=False)
    monkeypatch.setenv("STUDIO_DATA_ROOT", str(tmp_path))
    from agentapi import simjobs
    sim, real = SimpleNamespace(jobs=None), SimpleNamespace(jobs=None)
    monkeypatch.setattr(simjobs, "is_sim", lambda app: app is sim)
    old = tmp_path / "sim-runs" / "studio"
    (old / "tester").mkdir(parents=True)
    (old / "settings.json").write_text(json.dumps({"first_run_done": True, "goals": ["pcb"],
                                                   "assistant": {"enabled": False, "token": "tok"}}))
    (old / "tester" / "install_id").write_text("abc123abc123abc123\n")
    assert S.load(real)["first_run_done"] and S.load(real)["assistant"]["token"] == "tok"
    assert T.folder(real) == tmp_path / "studio-data" / "tester"
    assert (tmp_path / "studio-data" / "tester" / "install_id").read_text().strip() == "abc123abc123abc123"


# ---------------------------------------------------------------- settings.md 3, 4, 15, 20: the assistant dialog
def _agent_call(port, path, token=None, name="Claude Code"):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    h = {"Host": f"localhost:{port}", "X-Studio-Agent": name}
    if token is not None:
        h["X-Studio-Token"] = token
    c.request("GET", path, headers=h)
    r = c.getresponse()
    return r.status, json.loads(r.read() or b"{}")


def test_first_setup_already_has_the_token_and_access_turns_on_from_the_dialog(gated):
    port, app = gated
    (Path(app.data_root) / "studio" / "settings.json").write_text(json.dumps({}))  # a fresh install
    sess = _launch(port, app)
    code, raw, _ = _raw(port, "GET", "/api/assistant", cookie=sess)
    a = json.loads(raw)
    assert code == 200 and a["require_token"] and a["token"] and not a["enabled"]
    assert a["mcp_launch"]["env"]["STUDIO_TOKEN"] == a["token"]
    code, raw, _ = _raw(port, "POST", "/api/studio/settings", {"assistant": {"enabled": True}}, cookie=sess)
    assert code == 200 and json.loads(raw)["assistant"]["token"] == a["token"], "turning on keeps the copied token"
    assert _agent_call(port, "/api/agent", a["token"])[0] == 200


def test_wrong_token_is_told_apart_from_a_missing_one(gated):
    port, app = gated
    S.update(app, {"assistant": {"enabled": True, "require_token": True}})
    code, e = _agent_call(port, "/api/agent")
    assert code == 401 and "set STUDIO_TOKEN" in e["error"]
    code, e = _agent_call(port, "/api/agent", "old-token")
    assert code == 401 and "wrong or out of date" in e["error"]


def test_connected_assistants_expire_and_go_when_access_is_off(gated, monkeypatch):
    port, app = gated
    tok = S.update(app, {"assistant": {"enabled": True}})["assistant"]["token"]
    sess = _launch(port, app)
    assert _agent_call(port, "/api/agent", tok)[0] == 200
    names = lambda: [x["name"] for x in json.loads(_raw(port, "GET", "/api/assistant", cookie=sess)[1])["agents"]]
    assert names() == ["Claude Code"]
    from studioapi import guide as G
    real = G.time.time
    monkeypatch.setattr(G.time, "time", lambda: real() + G.CONNECTED_S + 1)
    assert names() == [], "an assistant that stopped checking in is not connected"
    monkeypatch.setattr(G.time, "time", real)
    assert _agent_call(port, "/api/agent", tok)[0] == 200 and names() == ["Claude Code"]
    _raw(port, "POST", "/api/studio/settings", {"assistant": {"enabled": False}}, cookie=sess)
    S.update(app, {"assistant": {"enabled": True}})
    assert names() == [], "turning access off forgets who was connected"


def test_mcp_heartbeat_checks_in(gated):
    port, app = gated
    tok = S.update(app, {"assistant": {"enabled": True}})["assistant"]["token"]
    import os
    from agentapi import client as CL
    from agentapi.mcp_server import start_heartbeat
    os.environ["STUDIO_TOKEN"] = tok
    try:
        c = CL.Client(f"http://localhost:{port}", "Cursor")
    finally:
        del os.environ["STUDIO_TOKEN"]
    start_heartbeat(c, every_s=0.1)
    import time
    for _ in range(50):
        if any(a["name"] == "Cursor" for a in app.studioapi.guide.connected()):
            break
        time.sleep(0.05)
    assert any(a["name"] == "Cursor" for a in app.studioapi.guide.connected())


def test_mcp_instructions_name_no_particular_machine():
    """settings.md 17: a Haas user was told the machine is a Shapeoko 4 XL router."""
    from agentapi.mcp_server import INSTRUCTIONS
    assert "Shapeoko" not in INSTRUCTIONS and "studio_machines" in INSTRUCTIONS


def test_packaged_launch_carries_its_data_root(monkeypatch, tmp_path):
    """settings.md 18: the assistant must find this Studio, not the default data root's."""
    import sys
    from studioapi import mcp_launch
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("STUDIO_DATA_ROOT", str(tmp_path))
    out = mcp_launch("http://localhost:1234", "tok")
    assert out["args"] == ["--mcp", "--data-root", str(tmp_path)] and out["env"] == {"STUDIO_TOKEN": "tok"}
