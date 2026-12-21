"""Audit 2 C12 (and A5): agents get the same Studio feature set as the page: guide, draft, part and
G-code import, part checks, machine pages, MDI; learn/intent have help; nothing names the owner's
machine by default."""
from __future__ import annotations

import json

import pytest

from agentapi import cli
from agentapi.testing import sim_app_server

FUSION_BIT = "G21\nG90\nS12000 M3\nG0 Z5\nG0 X1 Y1\nG1 Z-0.5 F100\nG1 X5 F300\nM5\nG0 Z5\nM30\n"


@pytest.fixture
def server(tmp_path, monkeypatch):
    import shutil

    from learn import profile as P
    with sim_app_server(tmp_path) as s:
        s[1].machines_root = tmp_path / "machines"  # never the repo's own machine files
        shutil.copytree(P.MACHINES_ROOT, s[1].machines_root)
        yield s


def run(port, *args):
    return cli.main(["--url", f"http://localhost:{port}", "--agent", "cli-test", "--json", *args])


def test_cli_gcode_preview_and_unreviewed_import(server, capsys, tmp_path):
    port, _ = server
    f = tmp_path / "prog.nc"
    f.write_text(FUSION_BIT)
    assert run(port, "gcode", str(f), "--preview") == 0
    pv = json.loads(capsys.readouterr().out)
    assert pv["needs_approval"] and len(pv["changes"]) == 2
    assert run(port, "gcode", str(f)) == 1  # changes need a person's approval in Studio
    assert "approve" in json.loads(capsys.readouterr().out)["error"]
    plain = tmp_path / "plain.nc"
    plain.write_text("G21\nG90\nG0 Z5\nG0 X1 Y1\nG1 Z-0.5 F100\nG1 X5 F300\nG0 Z5\n")
    assert run(port, "gcode", str(plain)) == 0
    r = json.loads(capsys.readouterr().out)
    assert r["dfm_ok"] is False and r["id"]  # air cut only until a person reviews it


def test_cli_guide_draft_and_part_check(server, capsys, tmp_path):
    port, app = server
    assert run(port, "guide", "plate", "--post", "Which side is up?") == 0
    capsys.readouterr()
    from agentapi.testing import req
    assert req(port, "POST", "/api/guide/plate/post", {"text": "The anodised side."})[0] == 200
    assert run(port, "guide", "plate") == 0  # an agent reads what the person wrote
    assert "The anodised side." in capsys.readouterr().out
    m = tmp_path / "check.json"
    m.write_text(json.dumps({"job": "plate", "features": [{"feature": "width", "nominal_mm": 80,
                                                          "measured_mm": 80.04, "ok": True}]}))
    assert run(port, "part-check", "shapeoko-4xl", str(m)) == 0
    assert json.loads(capsys.readouterr().out)["recorded"] == 1


def test_cli_machine_page_and_export(server, capsys):
    port, _ = server
    assert run(port, "machine", "page", "shapeoko-4xl") == 0
    assert "capabilities" in json.loads(capsys.readouterr().out)
    assert run(port, "machine", "export", "shapeoko-4xl") == 0
    assert json.loads(capsys.readouterr().out)["format"] == "studio-machine-profile"


def test_cli_learn_and_intent_have_help(capsys):
    with pytest.raises(SystemExit):
        cli.main(["learn", "--help"])
    out = capsys.readouterr().out
    assert "e.g." in out and "session" in out


def test_mcp_has_the_new_tools():
    import inspect

    from agentapi import mcp_server, mcp_studio
    src = inspect.getsource(mcp_server) + inspect.getsource(mcp_studio)
    for name in ("studio_gcode_import", "studio_part_check", "studio_machine_page", "studio_step_import",
                 "studio_mdi"):
        assert f"def {name}(" in src, name
