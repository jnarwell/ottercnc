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


def test_mcp_without_a_running_studio_says_so(tmp_path, monkeypatch):
    monkeypatch.delenv("STUDIO_URL", raising=False)
    monkeypatch.setenv("STUDIO_DATA_ROOT", str(tmp_path))
    with pytest.raises(SystemExit, match="not running"):
        M.main(["Studio", "--mcp", "--data-root", str(tmp_path)])


def test_mcp_uses_the_discovered_port(tmp_path, monkeypatch):
    monkeypatch.delenv("STUDIO_URL", raising=False)
    monkeypatch.setenv("STUDIO_DATA_ROOT", str(tmp_path))
    (tmp_path / "run").mkdir()
    (tmp_path / "run" / "studio-url.json").write_text(json.dumps({"port": 54321}))
    seen = []
    import agentapi.mcp_server as ms
    monkeypatch.setattr(ms, "main", lambda argv: seen.append(argv))
    M.main(["Studio", "--mcp", "--data-root", str(tmp_path)])
    assert seen == [["--url", "http://localhost:54321"]]
