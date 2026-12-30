"""MCP server and CLI as subprocesses against a real `gserve.py --sim` on a free port in
8830-8839 (conftest.free_port) that this test starts (and stops) itself. Never touches 8765."""
import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import anyio
import pytest

from conftest import free_port

HERE = Path(__file__).resolve().parent

def _port_open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.2)
        return s.connect_ex(("127.0.0.1", port)) == 0


@pytest.fixture(scope="module")
def sim_server(tmp_path_factory):
    PORT = free_port()  # 8830-8839 (gserve --sim test range), a different start per xdist worker
    URL = f"http://localhost:{PORT}"
    settings = tmp_path_factory.mktemp("studio") / "settings.json"  # the AI assistant on, no token
    settings.write_text('{"assistant": {"enabled": true, "require_token": false}}')
    proc = subprocess.Popen(["uv", "run", "python", "gserve.py", "--sim", "--port", str(PORT), "--no-record"],
                            cwd=HERE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                            env={**os.environ, "STUDIO_SETTINGS": str(settings)})
    try:
        end = time.time() + 60
        while not _port_open(PORT):
            if proc.poll() is not None or time.time() > end:
                pytest.fail("sim server did not start")
            time.sleep(0.2)
        yield URL
    finally:
        os.killpg(proc.pid, signal.SIGTERM)  # only the process group this fixture started
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)


def _text(result) -> str:
    return "".join(getattr(c, "text", "") for c in result.content)


def test_mcp_lists_tools_and_reads(sim_server):
    from mcp import Client, StdioServerParameters

    params = StdioServerParameters(command=sys.executable, args=["-m", "agentapi.mcp_server", "--url", sim_server,
                                                                 "--agent", "mcp-test"], cwd=str(HERE))

    async def go():
        async with Client(params) as c:
            tools = {t.name: t for t in (await c.list_tools()).tools}
            assert {"studio_status", "studio_request_motion", "studio_plan_move", "studio_simulate_job",
                    "studio_approval_status", "studio_camera_snapshot", "studio_learn_state", "studio_learn_session",
                    "studio_intent_solve", "studio_intent_optimize", "studio_intent_emit", "studio_intent_task",
                    "studio_cam_docs", "studio_cam_doc_get", "studio_cam_doc_put", "studio_tools"} <= set(tools)
            assert not {"studio_learn", "studio_intent"} & set(tools)  # no untyped passthroughs (audit 1, C10)
            rm = tools["studio_request_motion"].input_schema
            assert rm["properties"]["action"]["enum"][0] == "home" and "MotionParams" in rm["$defs"]
            assert "a person must approve" in tools["studio_request_motion"].description.lower()
            assert tools["studio_status"].annotations.read_only_hint is True
            r = await c.call_tool("studio_status", {})
            st = json.loads(_text(r))
            assert st["machine"]["connected"] is False and "approvals" in st
            r = await c.call_tool("studio_machine_model", {})
            assert json.loads(_text(r))["axes"]["X"]["steps_per_mm"] == 40.0
            r = await c.call_tool("studio_learn_state", {})
            ls = json.loads(_text(r))
            assert "params" in ls["profile"] and "homed" in ls["observations"]
            assert len(_text(r)) < 60_000 and all("setup" not in t for t in ls["catalog"]["tests"])
            r = await c.call_tool("studio_learn_state", {"test_id": "controller-settings"})
            assert json.loads(_text(r))["test"]["setup"]
            r = await c.call_tool("studio_intent_task", {"task_id": ""})
            assert r.is_error and "which task" in _text(r)
            r = await c.call_tool("studio_learn_session", {"action": "start", "test_id": "controller-settings"})
            assert json.loads(_text(r))["test_id"] == "controller-settings"
            r = await c.call_tool("studio_learn_session", {"action": "abort", "reason": "test"})
            assert not r.is_error
            r = await c.call_tool("studio_request_motion", {"action": "jog", "params": {"axis": "X"}})
            assert r.is_error and "jog needs dist" in _text(r)
            r = await c.call_tool("studio_tools", {})
            assert any(t["key"] == "301" and t["kind"] == "vee" for t in json.loads(_text(r))["tools"])
            r = await c.call_tool("studio_request_motion", {"action": "home"})
            assert r.is_error and "not connected" in _text(r)
            res = {str(x.uri) for x in (await c.list_resources()).resources}
            assert {"studio://machine/profile", "studio://status/latest"} <= res
            prof = await c.read_resource("studio://machine/profile")
            assert json.loads(prof.contents[0].text)["machines"][0]["id"] == "shapeoko4xl"

    anyio.run(go)


def test_cli_subprocess(sim_server):
    out = subprocess.run([sys.executable, "-m", "agentapi", "--url", sim_server, "--json", "status"],
                         cwd=HERE, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout)["machine"]["connected"] is False
    out = subprocess.run([sys.executable, "-m", "agentapi", "--url", sim_server, "request-run", "home"],
                         cwd=HERE, capture_output=True, text=True, timeout=60)
    assert out.returncode == 1 and "not connected" in out.stdout
