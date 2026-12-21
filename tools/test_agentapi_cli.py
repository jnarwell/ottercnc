"""CLI (python -m agentapi) against an in-process simulated server: read, plan, simulate,
request-run waiting for a person (approved / denied), learn/intent placeholders."""
import json
import threading

import pytest

from agentapi import cli
from agentapi.testing import ready_machine, req, sim_app_server, wait_for


@pytest.fixture
def server(tmp_path):
    with sim_app_server(tmp_path) as s:
        yield s


def run(port, *args):
    return cli.main(["--url", f"http://localhost:{port}", "--agent", "cli-test", *args])


def decide_when_pending(port, verb: str, body=None):
    def work():
        def pending():
            return req(port, "GET", "/api/approvals?status=pending")[1]["approvals"]
        if wait_for(lambda: bool(pending()), 20):
            req(port, "POST", f"/api/approvals/{pending()[0]['id']}/{verb}", body or {})
    t = threading.Thread(target=work, daemon=True)
    t.start()
    return t


def test_read_commands(server, capsys):
    port, app = server
    assert run(port, "status") == 0
    assert "not connected" in capsys.readouterr().out
    assert run(port, "--json", "status") == 0
    assert json.loads(capsys.readouterr().out)["machine"]["connected"] is False
    assert run(port, "jobs") == 0 and "2026-12-18/tiny" in capsys.readouterr().out
    for cmd in ("machines", "positions", "demos", "sessions", "approvals"):
        assert run(port, cmd) == 0, cmd
    capsys.readouterr()
    assert run(port, "learn", "tests") == 1 and "not available on this server" in capsys.readouterr().out
    assert run(port, "--json", "intent") == 1
    assert json.loads(capsys.readouterr().out) == {"available": False, "namespace": "intent"}
    assert run(port, "watch", "--count", "2", "--interval", "0.05") == 0


def test_unreachable_server(capsys):
    assert cli.main(["--url", "http://localhost:1", "status"]) == 1
    assert "cannot reach Studio" in capsys.readouterr().out


def test_load_check_plan_and_refusals(server, capsys):
    port, app = server
    ready_machine(port, app)
    capsys.readouterr()
    assert run(port, "load", "2026-12-18/tiny") == 0 and "DFM OK" in capsys.readouterr().out
    assert run(port, "check") == 0
    out = capsys.readouterr().out
    assert "real" in out and "OK" in out
    assert run(port, "plan", "move", "--x", "-50", "--y", "-30") == 0
    assert "OK move" in capsys.readouterr().out
    assert run(port, "plan", "move", "--y", "-400") == 0  # no keep-out zones: anywhere in the homed box
    capsys.readouterr()
    from test_twin import BENCH
    app.svc.rules_fn = lambda: BENCH  # the user adds a zone across the front of Y
    app.svc.apply_rules()
    assert run(port, "plan", "move", "--y", "-400") == 1 and "camera bench" in capsys.readouterr().out
    assert run(port, "plan", "demo", "square", "--param", "size=10", "--param", "cx=-100", "--param", "cy=-100") == 0
    capsys.readouterr()
    assert not app.jobs.running()  # planning never moves


def test_request_run_approved_and_denied(server, capsys):
    port, app = server
    ready_machine(port, app)
    t = decide_when_pending(port, "approve")
    assert run(port, "request-run", "move", "--x", "-40", "--y", "-20", "--timeout", "30") == 0
    t.join(5)
    assert "[executed]" in capsys.readouterr().out
    assert wait_for(lambda: not app.jobs.running())
    t = decide_when_pending(port, "deny", {"why": "no"})
    assert run(port, "--json", "request-run", "job", "--mode", "air", "--timeout", "30") == 2
    t.join(5)
    card = json.loads(capsys.readouterr().out)
    assert card["status"] == "denied" and card["action"] == "job.run" and not app.jobs.running()
    assert run(port, "request-run", "job", "--mode", "air", "--no-wait") == 0  # left pending
    assert run(port, "request-run", "jog", "--axis", "z", "--dist", "9") == 1  # refused up front


def test_simulate(server, capsys):
    port, app = server
    assert run(port, "--json", "simulate", "2026-12-18/tiny", "--speed", "50", "--timeout", "60") == 0
    rec = json.loads(capsys.readouterr().out)
    assert rec["state"] == "done" and rec["result"]["state"] == "done" and rec["result"]["tripped"] is None
    assert app.svc.link is None  # the app's own machine was never touched
