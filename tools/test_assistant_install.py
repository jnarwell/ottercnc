import json

from studioapi import claude_desktop_config, install_claude_desktop


def test_install_adds_ottercnc_and_keeps_other_servers(tmp_path):
    p = tmp_path / "Claude" / "claude_desktop_config.json"
    p.parent.mkdir()
    p.write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}, "theme": "dark"}))
    out = install_claude_desktop({"command": "/Applications/OtterCNC.app/Contents/MacOS/OtterCNC", "args": ["--mcp"], "env": {}}, p)
    cfg = json.loads(p.read_text())
    assert out["server"] == "ottercnc" and cfg["theme"] == "dark" and "other" in cfg["mcpServers"]
    assert cfg["mcpServers"]["ottercnc"] == {"command": "/Applications/OtterCNC.app/Contents/MacOS/OtterCNC", "args": ["--mcp"]}
    assert (p.parent / "claude_desktop_config.json.bak").exists()


def test_install_creates_the_file_and_refuses_broken_json(tmp_path):
    p = tmp_path / "Claude" / "claude_desktop_config.json"
    install_claude_desktop({"command": "c", "args": [], "env": {"STUDIO_TOKEN": "t"}}, p)
    assert json.loads(p.read_text())["mcpServers"]["ottercnc"]["env"] == {"STUDIO_TOKEN": "t"}
    p.write_text("{not json")
    try:
        install_claude_desktop({"command": "c", "args": []}, p)
    except ValueError as e:
        assert "not valid JSON" in str(e)
    else:
        raise AssertionError("broken JSON was overwritten")


def test_config_paths():
    from pathlib import Path
    assert claude_desktop_config("darwin", Path("/h")) == Path("/h/Library/Application Support/Claude/claude_desktop_config.json")
    assert claude_desktop_config("linux", Path("/h")) == Path("/h/.config/Claude/claude_desktop_config.json")
