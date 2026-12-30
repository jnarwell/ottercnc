"""The in-app terminal (studioapi/terminal.py): who may open it, the PTY over the WebSocket, and the
Install / Run buttons with stand-in commands (the real installer and Claude Code never run here)."""
from __future__ import annotations

import base64
import json
import os
import socket
import stat
import struct
import sys
import time

import pytest

from agentapi.testing import req, sim_app_server, wait_for

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the PTY tests drive a POSIX shell")


@pytest.fixture
def srv(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_DATA_ROOT", str(tmp_path / "data"))
    monkeypatch.setenv("SHELL", "/bin/sh")
    with sim_app_server(tmp_path) as (port, app):
        yield port, app
        app.studioapi.close_terminal()


class WS:
    """A minimal WebSocket client (masked frames, as a browser sends)."""

    def __init__(self, port: int, headers: dict | None = None) -> None:
        self.s = socket.create_connection(("127.0.0.1", port), timeout=10)
        key = base64.b64encode(os.urandom(16)).decode()
        hd = {"Host": f"localhost:{port}", "Upgrade": "websocket", "Connection": "Upgrade",
              "Sec-WebSocket-Key": key, "Sec-WebSocket-Version": "13", "Origin": f"http://localhost:{port}",
              **(headers or {})}
        hd = {k: v for k, v in hd.items() if v is not None}
        self.s.sendall(("GET /api/terminal/ws HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in hd.items())
                        + "\r\n").encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self.s.recv(1)
            if not chunk:
                break
            head += chunk
        self.status = int(head.split(b" ")[1]) if head else 0
        if self.status == 101:   # the accept value a browser checks (RFC 6455 section 1.3)
            # WebKit (the macOS window) refuses an upgrade answered as HTTP/1.0; Chromium does not
            assert head.startswith(b"HTTP/1.1 101 "), head[:40]
            import hashlib
            want = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest())
            assert b"Sec-WebSocket-Accept: " + want in head, head
        self.buf = b""

    def send(self, data: bytes, op: int = 0x2) -> None:
        mask = os.urandom(4)
        n = len(data)
        head = bytes([0x80 | op]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack("!H", n))
        self.s.sendall(head + mask + bytes(c ^ mask[i % 4] for i, c in enumerate(data)))

    def recv(self) -> tuple[int, bytes]:
        def exact(n: int) -> bytes:
            out = b""
            while len(out) < n:
                c = self.s.recv(n - len(out))
                if not c:
                    raise EOFError
                out += c
            return out
        b0, b1 = exact(2)
        n = b1 & 0x7F
        if n == 126:
            n = struct.unpack("!H", exact(2))[0]
        elif n == 127:
            n = struct.unpack("!Q", exact(8))[0]
        return b0 & 0x0F, exact(n)

    def read_until(self, needle: bytes, timeout: float = 10.0) -> bytes:
        end = time.time() + timeout
        self.s.settimeout(1.0)
        while needle not in self.buf and time.time() < end:
            try:
                op, data = self.recv()
            except socket.timeout:
                continue
            if op == 0x2:
                self.buf += data
        return self.buf

    def close(self) -> None:
        self.s.close()


def test_terminal_is_the_persons_only(srv):
    port, app = srv
    code, out = req(port, "GET", "/api/terminal")
    assert code == 200 and out["available"] and "claude" in out
    code, out = req(port, "GET", "/api/terminal", agent="pytest-agent")
    assert code == 403 and out.get("human_only")
    for path in ("/api/terminal/start", "/api/terminal/run", "/api/terminal/restart"):
        code, out = req(port, "POST", path, {"what": "install"}, agent="pytest-agent")
        assert code == 403, path
    ws = WS(port, {"X-Studio-Agent": "pytest-agent"})
    assert ws.status == 403
    ws.close()
    ws = WS(port, {"Origin": "http://evil.example"})
    assert ws.status == 403
    ws.close()
    ws = WS(port, {"Origin": None})
    assert ws.status == 403
    ws.close()
    assert app.studioapi.__dict__.get("_terminals") is None or app.studioapi._terminals.session is None


def test_terminal_needs_the_page_session(srv):
    """A program on this computer without the page's cookie is gated like an agent: refused."""
    port, app = srv
    app.require_ui_session = True
    try:
        assert req(port, "GET", "/api/terminal")[0] in (401, 403)
        ws = WS(port)
        assert ws.status in (401, 403)
        ws.close()
        cookie = app.studioapi.session_cookie().split(";")[0]
        ws = WS(port, {"Cookie": cookie})
        assert ws.status == 101
        ws.close()
    finally:
        app.require_ui_session = False


def test_pty_round_trip_resize_and_reconnect(srv):
    port, _ = srv
    ws = WS(port)
    assert ws.status == 101
    ws.send(json.dumps({"t": "resize", "cols": 91, "rows": 27}).encode(), op=0x1)
    ws.send(b"echo ott$((40+2))er; stty size\r")
    out = ws.read_until(b"27 91")
    assert b"ott42er" in out and b"27 91" in out
    ws.close()
    # Reconnect: the same shell, its scrollback replayed
    ws2 = WS(port)
    assert ws2.status == 101
    assert b"ott42er" in ws2.read_until(b"ott42er")
    ws2.close()


def test_install_and_run_with_stand_ins(srv, tmp_path, monkeypatch):
    port, app = srv
    fake = tmp_path / "fake-claude"
    fake.write_text("#!/bin/sh\necho FAKE-CLAUDE in \"$(pwd)\"\n")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("STUDIO_TERMINAL_INSTALL_CMD", "echo FAKE-$((1+1))-INSTALL")
    monkeypatch.setenv("STUDIO_TERMINAL_CLAUDE_BIN", str(tmp_path / "not-yet"))
    ws = WS(port)
    code, out = req(port, "GET", "/api/terminal")
    assert out["claude"]["installed"] is False
    # Run before install: refused with the reason
    code, out = req(port, "POST", "/api/terminal/run", {"what": "claude"})
    assert code == 409 and "not installed" in out["error"]
    code, out = req(port, "POST", "/api/terminal/run", {"what": "install"})
    assert code == 200 and out["typed"] == "echo FAKE-$((1+1))-INSTALL"
    assert b"FAKE-2-INSTALL" in ws.read_until(b"FAKE-2-INSTALL")
    monkeypatch.setenv("STUDIO_TERMINAL_CLAUDE_BIN", str(fake))
    assert req(port, "GET", "/api/terminal")[1]["claude"]["installed"] is True
    assert wait_for(lambda: not req(port, "GET", "/api/terminal")[1]["busy"], 5)
    code, out = req(port, "POST", "/api/terminal/run", {"what": "claude"})
    assert code == 200, out
    folder = tmp_path / "data" / "assistant"
    assert b"FAKE-CLAUDE in" in ws.read_until(b"FAKE-CLAUDE in")
    assert b"trust this folder" in ws.buf   # said once, before Claude Code's own question
    assert str(folder).encode() in ws.buf
    mcp = json.loads((folder / ".mcp.json").read_text())["mcpServers"]["ottercnc"]
    assert mcp["env"]["STUDIO_AGENT"] == "Claude Code"
    assert "agentapi.mcp_server" in " ".join(mcp["args"]) or "--mcp" in mcp["args"]
    assert oct((folder / ".mcp.json").stat().st_mode & 0o777) == "0o600"
    assert "studio_next_step" in (folder / "CLAUDE.md").read_text()
    # Run turned the assistant on (it is the person connecting their own Claude)
    from studioapi import settings as S
    assert S.load(app)["assistant"]["enabled"] is True
    ws.close()


def test_busy_shell_is_never_typed_into(srv, monkeypatch):
    """While a program runs in the foreground (Claude Code), a button never types into it."""
    port, _ = srv
    monkeypatch.setenv("STUDIO_TERMINAL_INSTALL_CMD", "echo SHOULD-NOT-RUN")
    ws = WS(port)
    ws.send(b"sleep 30\r")
    assert wait_for(lambda: req(port, "GET", "/api/terminal")[1]["busy"], 5)
    code, out = req(port, "POST", "/api/terminal/run", {"what": "install"})
    assert code == 409 and "still running" in out["error"]
    code, out = req(port, "POST", "/api/terminal/restart", {})
    assert code == 200 and out["running"] and not out["busy"]
    ws.close()


def test_shell_env_keeps_secrets_and_bundle_out(monkeypatch):
    from studioapi import terminal as T
    monkeypatch.setenv("STUDIO_TOKEN", "secret")
    monkeypatch.setenv("PATH", "/usr/bin")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/bundle")
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/system")
    monkeypatch.setenv("_PYI_APPLICATION_HOME_DIR", "/bundle")
    env = T.shell_env()
    assert "STUDIO_TOKEN" not in env and env["LD_LIBRARY_PATH"] == "/system"
    assert not any(k.startswith("_PYI") for k in env)
    assert env["PATH"].split(os.pathsep)[0].endswith(os.path.join(".local", "bin"))
    assert env["TERM"] == "xterm-256color"


def test_official_commands_are_the_documented_ones():
    from studioapi import terminal as T
    assert T.INSTALL_POSIX == "curl -fsSL https://claude.ai/install.sh | bash"
    assert T.INSTALL_WIN == "irm https://claude.ai/install.ps1 | iex"
    assert T.run_line("claude", T.Path("/tmp/a b")) == "cd '/tmp/a b' && claude"
