"""A1 / A3 for agents: the same feature edits and tool library through the agent CLI and MCP."""
from __future__ import annotations

import json
import sys

import anyio

from test_agentapi_mcp import HERE, _text, sim_server  # noqa: F401  (module-scoped sim gserve fixture)
from test_feature_ops import plate


def test_cli_feature_and_tools(sim_server, capsys):  # noqa: F811
    from agentapi import cli
    from agentapi.client import Client
    Client(sim_server, None).put("/api/cam/docs/clifeat", {"doc": plate()})
    base = ["--url", sim_server, "--agent", "cli-test", "--json"]
    assert cli.main([*base, "feature", "clifeat", "add", "--set", "kind=hole", "--set", "x=10", "--set", "y=12",
                     "--set", "dia=5", "--set", "depth=2"]) == 0
    out = json.loads(capsys.readouterr().out)
    fid = out["feature"]["id"]
    assert out["feature"]["geometry"]["dia"] == 5
    assert cli.main([*base, "feature", "clifeat", "mark", "--set", f"id={fid}", "--set", "matters=fit",
                     "--set", "tolerance_mm=0.015"]) == 0
    assert json.loads(capsys.readouterr().out)["feature"]["intent"]["tolerance_mm"] == 0.015
    assert cli.main([*base, "feature", "clifeat", "add", "--set", "kind=gear"]) == 1
    capsys.readouterr()
    assert cli.main([*base, "tools"]) == 0
    tools = json.loads(capsys.readouterr().out)["tools"]
    assert any(t["key"] == "102" and t["in_library"] for t in tools)


def test_mcp_edit_feature_and_tool_library(sim_server):  # noqa: F811
    from agentapi.client import Client
    from mcp import Client as MC, StdioServerParameters
    Client(sim_server, None).put("/api/cam/docs/mcpfeat", {"doc": plate()})
    params = StdioServerParameters(command=sys.executable, args=["-m", "agentapi.mcp_server", "--url", sim_server,
                                                                 "--agent", "mcp-test"], cwd=str(HERE))

    async def go():
        async with MC(params) as c:
            names = {t.name for t in (await c.list_tools()).tools}
            assert {"studio_edit_feature", "studio_tool_library", "studio_materials"} <= names
            r = await c.call_tool("studio_edit_feature", {"job": "mcpfeat", "op": "add",
                                                          "params": {"kind": "pocket", "rect": [10, 10, 30, 25],
                                                                     "depth": 1.5}})
            assert not r.is_error, _text(r)
            fid = json.loads(_text(r))["feature"]["id"]
            r = await c.call_tool("studio_edit_feature", {"job": "mcpfeat", "op": "update",
                                                          "params": {"id": fid, "depth": 2.5}})
            assert json.loads(_text(r))["feature"]["depth"] == 2.5
            r = await c.call_tool("studio_tool_library", {"action": "check", "params": {"tools": ["102", "112"]}})
            assert json.loads(_text(r))["missing"] == ["112"]
            r = await c.call_tool("studio_materials", {})
            assert any(m["key"] == "mdf" for m in json.loads(_text(r))["materials"])

    anyio.run(go)
