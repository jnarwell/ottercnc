"""Audit 2 C10: `Studio --mcp` runs the MCP server for an assistant, finding the running Studio
from its data root (no uv, no source checkout, no stale STUDIO_URL)."""
import json
import sys
from pathlib import Path

import pytest

DESK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DESK))
sys.path.insert(0, str(DESK.parent / "tools"))
from studio_desktop import main as M  # noqa: E402


def test_mcp_without_a_running_studio_starts_and_says_so(tmp_path, monkeypatch, capsys):
    """settings.md 19: it starts anyway, so the assistant gets "OtterCNC is not running" from
    each tool (and finds Studio once it opens), instead of a server that will not start."""
    monkeypatch.delenv("STUDIO_URL", raising=False)
    monkeypatch.setenv("STUDIO_DATA_ROOT", str(tmp_path))
    seen = []
    import agentapi.mcp_server as ms
    monkeypatch.setattr(ms, "main", lambda argv: seen.append(argv))
    M.main(["Studio", "--mcp", "--data-root", str(tmp_path)])
    from agentapi import client as CL
    assert seen == [["--url", CL.NO_STUDIO_URL, "--data-root", str(tmp_path)]]
    assert "not running" in capsys.readouterr().err
    c = CL.Client(CL.NO_STUDIO_URL, "t", data_root=tmp_path)
    with pytest.raises(CL.StudioError, match="OtterCNC is not running"):
        c.get("/api/status")


def test_a_studio_that_quit_is_not_found(tmp_path):
    """settings.md 19: a studio-url.json left by a Studio that quit or crashed is not used."""
    import subprocess
    from agentapi import client as CL
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    (tmp_path / "run").mkdir()
    (tmp_path / "run" / "studio-url.json").write_text(json.dumps({"port": 54321, "pid": p.pid}))
    assert CL.discovered_url(tmp_path) is None
    import os
    (tmp_path / "run" / "studio-url.json").write_text(json.dumps({"port": 54321, "pid": os.getpid()}))
    assert CL.discovered_url(tmp_path) == "http://localhost:54321"
    CL.clear_discovery(tmp_path)
    assert not (tmp_path / "run" / "studio-url.json").exists()


def test_client_follows_studio_to_its_new_port(tmp_path):
    """Studio relaunched on another port: the MCP server looks it up again instead of failing."""
    import os
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from agentapi import client as CL

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"ok": true}')

        def log_message(self, *a):
            pass
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        (tmp_path / "run").mkdir()
        (tmp_path / "run" / "studio-url.json").write_text(
            json.dumps({"port": srv.server_address[1], "pid": os.getpid()}))
        c = CL.Client(CL.NO_STUDIO_URL, "t", data_root=tmp_path)
        assert c.get("/api/status").data == {"ok": True}
    finally:
        srv.shutdown()


def test_mcp_uses_the_discovered_port(tmp_path, monkeypatch):
    monkeypatch.delenv("STUDIO_URL", raising=False)
    monkeypatch.setenv("STUDIO_DATA_ROOT", str(tmp_path))
    (tmp_path / "run").mkdir()
    (tmp_path / "run" / "studio-url.json").write_text(json.dumps({"port": 54321}))
    seen = []
    import agentapi.mcp_server as ms
    monkeypatch.setattr(ms, "main", lambda argv: seen.append(argv))
    M.main(["Studio", "--mcp", "--data-root", str(tmp_path)])
    assert seen == [["--url", "http://localhost:54321", "--data-root", str(tmp_path)]]
