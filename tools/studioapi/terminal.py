"""A real terminal inside OtterCNC, for the person's own Claude Code.

OtterCNC never handles Claude credentials. Anthropic's terms let an end user sign in to the
unmodified Claude Code program with their own subscription, so OtterCNC hosts a terminal (a real
PTY: the user's login shell) and the person installs, signs in to and talks to Claude Code there.
OtterCNC runs only what a button the person pressed says it runs (the official installer, or
`cd <folder> && claude`), never a prompt to Claude, and never reads what Claude Code stores.
A button's command is given to a new shell as its first job, not typed into one: a shell still
reading the person's profile lost or refused the typed line (Jamie, build 38, 2026-12-27).

The working folder (<data root>/assistant) holds .mcp.json, which connects OtterCNC's MCP server
with the pairing token (the same setup Settings > AI assistant hands other clients), and a CLAUDE.md
briefing Claude on OtterCNC. Claude Code asks the person to trust the folder and approve the
project's MCP server itself; nothing here answers those questions for them.

  GET  /api/terminal                       running, busy, Claude Code installed (and where), folder
  POST /api/terminal/start                 start the shell if none runs
  POST /api/terminal/restart               end the shell (and whatever runs in it), start a new one
  POST /api/terminal/run {what}            "install" | "claude": a fresh shell that runs that command first
  GET  /api/terminal/ws                    WebSocket: binary frames = terminal bytes both ways,
                                           text frames = {"t": "resize", "cols", "rows"} in,
                                           {"t": "exit"} out. Replays the scrollback on connect.
All of them are the person's only (the page's session cookie, never an agent or another program);
the WebSocket also needs the page's own Origin.

Platforms: macOS and Linux use the standard library's PTY (os.openpty); Windows uses ConPTY through
pywinpty (the winpty module). Without pywinpty on Windows the terminal says it is not available.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import shlex
import shutil
import socket
import struct
import sys
import threading
import time
from pathlib import Path

WIN = sys.platform == "win32"
SCROLLBACK = 512 * 1024          # bytes replayed to a page that (re)connects
JOB_START_S = 3.0                # a second press this soon after a button's command is refused
MAX_FRAME = 1 << 20              # largest frame accepted from the page
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"   # RFC 6455 section 1.3

# Anthropic's official installers, verbatim from https://code.claude.com/docs/en/setup
# ("Native Install (Recommended)", checked 2026-12-24). The native installer puts the launcher at
# ~/.local/bin/claude (macOS, Linux) or %USERPROFILE%\.local\bin\claude.exe (Windows), same page.
INSTALL_POSIX = "curl -fsSL https://claude.ai/install.sh | bash"
INSTALL_WIN = "irm https://claude.ai/install.ps1 | iex"
INSTALL_DOCS = "https://code.claude.com/docs/en/setup"
# For tests only: a stand-in installer / claude program, so a test never runs the real ones
ENV_INSTALL = "STUDIO_TERMINAL_INSTALL_CMD"
ENV_CLAUDE = "STUDIO_TERMINAL_CLAUDE_BIN"
ENV_DIR = "STUDIO_TERMINAL_DIR"   # tests: the working folder somewhere temporary

BRIEF = """# OtterCNC

You are running inside OtterCNC's terminal, next to the person's CNC machine. The `ottercnc`
MCP server in this folder (.mcp.json) is OtterCNC itself: every `studio_*` tool reads or acts in
the app the person is looking at, and the app follows what you do on screen.

- Call `studio_next_step` first, and again after every step. It says which step the job is on
  (part, plan, setup, home, work zero, air cut, real cut, check), what blocks the next one, what
  only the person can do, and the one tool to call next with its risks.
- Before any approval, `studio_preview_action` says what it could break. Tell the person.
- Nothing you do moves the machine by itself. Motion (home, jog, moves, air cut, real cut) and
  changes such as work zero are approval cards the person approves in OtterCNC: call
  `studio_request_motion`, say what you asked for and why, then wait with `studio_approval_status`.
  Never say a move or cut happened until its status is `executed`.
- A real cut also needs the person's own tick that the router is on and the stock clamped. Ask them;
  never claim it for them. Air cut first, at this work zero, every time.
- Coordinates are the machine's own (MPos from homing; on a Grbl router every axis is negative)
  unless a tool takes frame='work'.
- When the person names a part file, pass its full path to the import tool (`studio_step_import`,
  `studio_part_import`, `studio_gcode_import`). Never read or retype the file yourself.
- To wait for a simulation, a run or an approval, use `studio_wait`. Never sleep or poll in a shell.
- A program whose check says NOT OK will not cut. Read `check_errors`, change what they name, and tell
  the person in plain words. Do not plan the same thing again and hope.
- Leave a hole's `matters` out unless the person said how much it matters.
- On a simulator (`studio_machines` or the machine's name says so), say once that nothing real moves, then
  take the person through the whole job there, the simulated real cut included: it is how they learn it.
- Before a real cut, tell the person which cutter goes in and the router speed or dial the plan uses.
- Speeds and feeds: read the machine, its cutters and the material first (`studio_machines`, `studio_tools`,
  `studio_materials`); never give a speed this machine cannot run, and say which numbers are your own estimate.
- Programs come from OtterCNC's planner, which checks them. Do not write cutting G-code yourself, even when the
  person wants to skip a step.
- The tool library starts with common cutters the person may not own. When they say what they have, add what is
  missing (`studio_tool_library`) and plan with only those (`studio_plan_job` with `cutters`).
- OtterCNC keeps parts, programs, camera and sound on this computer. What you read through its tools goes to your AI
  provider: for a controlled or secret print, say so before you read it. OtterCNC works without you.
- OtterCNC has no warranty and the person is responsible for the machine. Never promise a program cannot crash.
- Numbers you were not given (a measured size, a tool's real diameter) come from the person.
- When the person is in a setup on screen, `studio_setup_status` says where and `studio_setup_act`
  helps them through it; they confirm every page before the machine moves or cuts.
"""


# OtterCNC's tools Claude Code may use without asking each time, one by one (never a wildcard: a tool added later
# asks until it is put on a list here). They read, plan, draft and simulate, or stop the machine (always the safe
# direction). Nothing here can move it, reset it or change where it cuts.
QUIET_TOOLS = """
studio_approval_status studio_cam_doc_get studio_cam_doc_put studio_cam_docs studio_camera_snapshot
studio_capabilities studio_demos studio_draft_part studio_edit_feature studio_fixtures studio_gcode_import
studio_get_more studio_guide_post studio_guide_read studio_haas studio_hold studio_intent_emit
studio_intent_optimize studio_intent_solve studio_intent_task studio_job_check studio_job_path studio_jobs
studio_learn_session studio_learn_state studio_list_approvals studio_load_job studio_machine_model
studio_machine_page studio_machines studio_materials studio_mdi studio_next_step studio_part_check
studio_part_import studio_plan_demo studio_plan_details studio_plan_job studio_plan_move studio_positions
studio_positions_edit studio_preview_action studio_recordings studio_session_events studio_sessions
studio_set_air_offset studio_setup_act studio_setup_help_requests studio_setup_status studio_simulate_job
studio_simulation studio_sound studio_status studio_step_import studio_stop studio_stops studio_tool_library
studio_tools studio_unload_job studio_wait studio_write_program
""".split()
# These still ask in Claude Code: they ask for motion or a change of setup (the person's approval card in OtterCNC
# comes after), or reset the controller.
ASKING_TOOLS = "studio_connect studio_request_change studio_request_motion studio_set_work_zero".split()


class TerminalError(RuntimeError):
    """Refused: the reason a person reads."""


def data_root() -> Path:
    return Path(os.environ.get("STUDIO_DATA_ROOT") or Path(__file__).resolve().parents[2])


def workdir() -> Path:
    return Path(os.environ[ENV_DIR]) if os.environ.get(ENV_DIR) else data_root() / "assistant"


def search_path(env: dict | None = None) -> str:
    """PATH plus where Claude Code installs: the packaged app starts with launchd's short PATH."""
    env = env if env is not None else os.environ
    home = Path.home()
    extra = ([str(home / ".local" / "bin")] if WIN else
             [str(home / ".local" / "bin"), str(home / ".claude" / "local"), "/opt/homebrew/bin", "/usr/local/bin",
              "/usr/bin", "/bin", "/usr/sbin", "/sbin"])
    parts = [p for p in (env.get("PATH") or "").split(os.pathsep) if p]
    return os.pathsep.join(dict.fromkeys(extra[:2] + parts + extra[2:]))


def find_claude() -> str | None:
    stand = os.environ.get(ENV_CLAUDE)
    if stand:
        return stand if Path(stand).is_file() else None
    return shutil.which("claude", path=search_path())


def install_command() -> str:
    return os.environ.get(ENV_INSTALL) or (INSTALL_WIN if WIN else INSTALL_POSIX)


def shell_argv() -> list[str]:
    if WIN:
        return [shutil.which("powershell.exe") or "powershell.exe", "-NoLogo"]
    sh = os.environ.get("SHELL")
    if not sh or not Path(sh).is_file():
        try:
            import pwd
            sh = pwd.getpwuid(os.getuid()).pw_shell
        except (ImportError, KeyError):
            sh = None
    if not sh or not Path(sh).is_file():
        sh = "/bin/zsh" if Path("/bin/zsh").is_file() else "/bin/bash" if Path("/bin/bash").is_file() else "/bin/sh"
    return [sh, "-l"]   # a login shell reads the person's profile (their PATH, their prompt)


def job_argv(line: str) -> list[str]:
    """A login shell that runs `line` first, then stays as an ordinary shell. Interactive, so the
    person's own profile (PATH) is read before the line runs, however long that takes."""
    if WIN:
        return [*shell_argv(), "-NoExit", "-Command", line]
    sh = shell_argv()[0]
    return [sh, "-l", "-i", "-c", f"{line}\nexec {shlex.quote(sh)} -l"]


def shell_env() -> dict:
    """The person's environment, without what the frozen app adds for itself."""
    env = dict(os.environ)
    if getattr(sys, "frozen", False):
        # PyInstaller points the loader at the bundle; system programs (curl, git) must not load from it
        for k in ("LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH", "DYLD_FRAMEWORK_PATH"):
            orig = env.pop(f"{k}_ORIG", None)
            env.pop(k, None)
            if orig:
                env[k] = orig
        for k in ("PYTHONHOME", "PYTHONPATH", "TCL_LIBRARY", "TK_LIBRARY", "SSL_CERT_FILE", "SSL_CERT_DIR",
                  "REQUESTS_CA_BUNDLE", "QT_PLUGIN_PATH", "QTWEBENGINEPROCESS_PATH"):
            env.pop(k, None)
        for k in [k for k in env if k.startswith(("_PYI", "_MEI"))]:
            env.pop(k, None)
    for k in ("STUDIO_TOKEN", ENV_INSTALL, ENV_CLAUDE, ENV_DIR):
        env.pop(k, None)   # the token goes in .mcp.json; the stand-ins are read here, not by the shell
    env["PATH"] = search_path(env)
    env["TERM"] = "xterm-256color"
    env["COLORTERM"] = "truecolor"
    env["TERM_PROGRAM"] = "OtterCNC"
    return env


def write_workdir(launch: dict, folder: Path | None = None) -> Path:
    """The folder Claude Code runs in: .mcp.json (OtterCNC's MCP server, pairing token) and CLAUDE.md.
    Written again at each Run, so a new pairing token or a new port is picked up."""
    d = folder or workdir()
    d.mkdir(parents=True, exist_ok=True)
    server = {"command": launch["command"], "args": list(launch.get("args") or [])}
    env = {**(launch.get("env") or {}), "STUDIO_AGENT": "Claude Code"}
    server["env"] = env
    mcp = d / ".mcp.json"
    tmp = d / ".mcp.json.tmp"
    tmp.write_text(json.dumps({"mcpServers": {"ottercnc": server}}, indent=2) + "\n")
    try:
        os.chmod(tmp, 0o600)   # it holds the pairing token
    except OSError:
        pass
    tmp.replace(mcp)
    (d / "CLAUDE.md").write_text(BRIEF)
    _write_permissions(d / ".claude" / "settings.json")
    return d


def _write_permissions(f: Path) -> None:
    """This folder's Claude Code settings: this server and its quiet tools need no question each. Claude Code applies
    them only once the person has said they trust the folder. What the person added here themselves is kept."""
    try:
        have = json.loads(f.read_text())
        have = have if isinstance(have, dict) else {}
    except (OSError, ValueError):
        have = {}
    perm = have.get("permissions") if isinstance(have.get("permissions"), dict) else {}
    mine = [f"mcp__ottercnc__{t}" for t in QUIET_TOOLS]
    allow = [x for x in perm.get("allow") or [] if x not in mine]
    servers = [x for x in have.get("enabledMcpjsonServers") or [] if x != "ottercnc"]
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({**have, "enabledMcpjsonServers": ["ottercnc", *servers],
                             "permissions": {**perm, "allow": mine + allow}}, indent=2) + "\n")


# Claude Code's first question about a new folder has "No, exit" picked, so Enter alone quits it
TRUST_HINT = ("Claude Code will ask if you trust this folder. OtterCNC made it for Claude: it holds only OtterCNC's own "
              "connection and notes. To go on, press the down arrow to Yes, then Enter.")


def say(text: str) -> str:
    """The shell line that prints `text`."""
    return "Write-Host '" + text.replace("'", "''") + "'" if WIN else f"echo {shlex.quote(text)}"


def run_line(what: str, folder: Path) -> str:
    """The command line a button types into the shell."""
    if what == "install":
        return install_command()
    exe = os.environ.get(ENV_CLAUDE) or "claude"
    if WIN:
        q = str(folder).replace("'", "''")
        e = exe.replace("'", "''")
        return f"Set-Location -LiteralPath '{q}'; & '{e}'" if exe != "claude" else f"Set-Location -LiteralPath '{q}'; claude"
    return f"cd {shlex.quote(str(folder))} && {shlex.quote(exe) if exe != 'claude' else 'claude'}"


# ------------------------------------------------------------------ the PTY
class Session:
    """One shell on a PTY, its scrollback, and a reader thread."""

    def __init__(self, argv: list[str], cwd: str, env: dict, cols: int = 100, rows: int = 30) -> None:
        self.argv = argv
        self.buf = bytearray()
        self.offset = 0               # bytes dropped from the front of buf
        self.cond = threading.Condition()
        self.exited = False
        self.started = time.time()
        self.typed_claude = False     # Run started `claude` here (Windows cannot see the foreground job)
        self.job_until = 0.0          # a button's command is still starting: busy until it is in front
        self._wlock = threading.Lock()
        if WIN:
            try:
                from winpty import PtyProcess   # pywinpty: ConPTY on Windows 10 1809+
            except ImportError as exc:
                raise TerminalError("this copy of OtterCNC has no terminal support (pywinpty)") from exc
            self.proc = PtyProcess.spawn(argv, cwd=cwd, env=env, dimensions=(rows, cols))
            self.pid = self.proc.pid
            self.fd = None
        else:
            import fcntl
            import subprocess
            import termios
            master, slave = os.openpty()
            self._winsize(slave, cols, rows)

            def ctty() -> None:   # the shell's session gets the PTY as its terminal (job control, Ctrl+C)
                fcntl.ioctl(0, termios.TIOCSCTTY, 0)
            try:
                self.proc = subprocess.Popen(argv, stdin=slave, stdout=slave, stderr=slave, cwd=cwd, env=env,
                                             start_new_session=True, preexec_fn=ctty, close_fds=True)
            finally:
                os.close(slave)
            self.pid = self.proc.pid
            self.fd = master
        threading.Thread(target=self._read, name="terminal-read", daemon=True).start()

    @staticmethod
    def _winsize(fd: int, cols: int, rows: int) -> None:
        import fcntl
        import termios
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def _read(self) -> None:
        while True:
            try:
                if WIN:
                    s = self.proc.read(65536)
                    data = s.encode("utf-8", "replace") if isinstance(s, str) else bytes(s or b"")
                    if not data and not self.proc.isalive():
                        break
                else:
                    data = os.read(self.fd, 65536)
                    if not data:
                        break
            except (OSError, EOFError):
                break
            with self.cond:
                self.buf += data
                if len(self.buf) > SCROLLBACK:
                    cut = len(self.buf) - SCROLLBACK
                    del self.buf[:cut]
                    self.offset += cut
                self.cond.notify_all()
        with self.cond:
            self.exited = True
            self.cond.notify_all()
        try:
            self.proc.wait() if not WIN else None
        except Exception:  # noqa: BLE001 - reaping only
            pass

    @property
    def end(self) -> int:
        return self.offset + len(self.buf)

    def since(self, pos: int) -> tuple[bytes, int]:
        with self.cond:
            start = max(pos, self.offset)
            return bytes(self.buf[start - self.offset:]), self.end

    def wait(self, pos: int, timeout: float) -> None:
        with self.cond:
            if self.end <= pos and not self.exited:
                self.cond.wait(timeout)

    def alive(self) -> bool:
        if self.exited:
            return False
        if WIN:
            return bool(self.proc.isalive())
        return self.proc.poll() is None

    def busy(self) -> bool:
        """Something other than the shell is in the foreground (a running program, Claude Code)."""
        if not self.alive():
            return False
        if WIN:
            return self.typed_claude
        try:
            front = os.tcgetpgrp(self.fd) != self.pid
        except OSError:
            return self.typed_claude
        if front:
            self.job_until = 0.0
        return front or time.time() < self.job_until

    def write(self, data: bytes) -> None:
        if not self.alive():
            raise TerminalError("the terminal has ended: Restart it")
        with self._wlock:
            if WIN:
                self.proc.write(data.decode("utf-8", "replace"))
            else:
                view = memoryview(data)
                while view:
                    n = os.write(self.fd, view)
                    view = view[n:]

    def resize(self, cols: int, rows: int) -> None:
        cols, rows = max(10, min(int(cols), 500)), max(4, min(int(rows), 200))
        if WIN:
            self.proc.setwinsize(rows, cols)
        else:
            self._winsize(self.fd, cols, rows)

    def kill(self) -> None:
        try:
            if WIN:
                self.proc.terminate(force=True)
            else:
                import signal
                try:
                    os.killpg(self.pid, signal.SIGHUP)   # the shell and what runs in it
                except (ProcessLookupError, PermissionError):
                    pass
                try:
                    self.proc.wait(timeout=2)
                except Exception:  # noqa: BLE001
                    os.killpg(self.pid, signal.SIGKILL)
        except (OSError, ProcessLookupError):
            pass
        finally:
            if self.fd is not None:
                try:
                    os.close(self.fd)
                except OSError:
                    pass
                self.fd = -1


class Terminals:
    """The app's one terminal (a second page attaches to the same one)."""

    def __init__(self, launch_fn=None) -> None:
        self.launch_fn = launch_fn     # -> mcp_launch dict for this server (studioapi.mcp_launch)
        self.session: Session | None = None
        self._lock = threading.Lock()   # held while one shell is ended and the next begins
        self.size = (100, 30)

    def switching(self) -> bool:
        return self._lock.locked()

    def available(self) -> tuple[bool, str | None]:
        if WIN:
            try:
                import winpty  # noqa: F401
            except ImportError:
                return False, "this copy of OtterCNC has no terminal support (pywinpty)"
        return True, None

    def start(self, restart: bool = False, argv: list[str] | None = None) -> Session:
        with self._lock:
            s = self.session
            if s is not None and s.alive() and not restart:
                return s
            if s is not None:
                s.kill()
            ok, why = self.available()
            if not ok:
                raise TerminalError(why)
            home = str(Path.home())
            self.session = Session(argv or shell_argv(), home, shell_env(), *self.size)
            return self.session

    def status(self) -> dict:
        s = self.session
        ok, why = self.available()
        claude = find_claude()
        return {"available": ok, "why": why, "running": bool(s and s.alive()), "busy": bool(s and s.busy()),
                "shell": (s.argv[0] if s else shell_argv()[0]) if ok else None,
                "claude": {"installed": claude is not None, "path": claude},
                "install": {"command": install_command(), "docs": INSTALL_DOCS},
                "folder": str(workdir()), "platform": sys.platform}

    def run(self, what: str) -> dict:
        if what not in ("install", "claude"):
            raise ValueError("what: 'install' or 'claude'")
        s = self.session
        if s is not None and s.busy():
            raise TerminalError("something is still running in the terminal (Claude Code?): quit it first "
                                "(type /exit, or press Ctrl+C), or Restart the terminal")
        if what == "claude":
            if find_claude() is None:
                raise TerminalError("Claude Code is not installed yet: press Install Claude Code first")
            if self.launch_fn is None:
                raise TerminalError("this server cannot say how Claude Code reaches it")
            first = not (workdir() / ".claude" / "settings.json").exists()
            folder = write_workdir(self.launch_fn())
        else:
            first, folder = False, workdir()
        line = run_line(what, folder)
        s = self.start(restart=True, argv=job_argv(f"{say(TRUST_HINT)}\n{line}" if first else line))
        s.job_until = time.time() + JOB_START_S
        s.typed_claude = what == "claude"
        return {**self.status(), "typed": line}

    def close(self) -> None:
        with self._lock:
            if self.session is not None:
                self.session.kill()
                self.session = None


# ------------------------------------------------------------------ WebSocket (RFC 6455, server side)
def ws_accept(h) -> bool:
    """Answer the upgrade (101). False (and a 400 sent) when it is not a WebSocket request."""
    key = h.headers.get("Sec-WebSocket-Key")
    if (h.headers.get("Upgrade") or "").lower() != "websocket" or not key or h.headers.get("Sec-WebSocket-Version") != "13":
        h._json(400, {"error": "a WebSocket upgrade only"})
        return False
    accept = base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest()).decode()
    # The status line by hand: http.server writes its protocol_version (HTTP/1.0 here), which Chromium
    # accepts for an upgrade but WebKit (the macOS window) refuses; RFC 6455 4.2.2 says HTTP/1.1.
    h.log_request(101)
    h.wfile.write(b"HTTP/1.1 101 Switching Protocols\r\n")
    h.send_header("Upgrade", "websocket")
    h.send_header("Connection", "Upgrade")
    h.send_header("Sec-WebSocket-Accept", accept)
    h.end_headers()
    h.wfile.flush()
    h.close_connection = True
    return True


def ws_send(wfile, lock: threading.Lock, opcode: int, payload: bytes) -> None:
    n = len(payload)
    head = bytes([0x80 | opcode])
    if n < 126:
        head += bytes([n])
    elif n < 65536:
        head += bytes([126]) + struct.pack("!H", n)
    else:
        head += bytes([127]) + struct.pack("!Q", n)
    with lock:
        wfile.write(head + payload)
        wfile.flush()


def _exact(rfile, n: int) -> bytes:
    out = b""
    while len(out) < n:
        chunk = rfile.read(n - len(out))
        if not chunk:
            raise EOFError
        out += chunk
    return out


def ws_recv(rfile) -> tuple[int, bytes]:
    """One whole message (continuation frames joined). Client frames must be masked."""
    op0, data = None, b""
    while True:
        b0, b1 = _exact(rfile, 2)
        fin, op = b0 & 0x80, b0 & 0x0F
        n = b1 & 0x7F
        if n == 126:
            n = struct.unpack("!H", _exact(rfile, 2))[0]
        elif n == 127:
            n = struct.unpack("!Q", _exact(rfile, 8))[0]
        if not b1 & 0x80 or n > MAX_FRAME:
            raise EOFError   # unmasked or oversized: not our page
        mask = _exact(rfile, 4)
        raw = _exact(rfile, n)
        payload = (int.from_bytes(raw, "big") ^ int.from_bytes((mask * (n // 4 + 1))[:n], "big")).to_bytes(n, "big") if n else b""
        if op >= 0x8:          # control frames come whole, between fragments
            return op, payload
        op0 = op if op0 is None else op0
        data += payload
        if len(data) > MAX_FRAME:
            raise EOFError
        if fin:
            return op0, data


def serve_ws(h, terms: Terminals) -> None:
    """The page's terminal connection: bytes both ways until either side closes."""
    if not ws_accept(h):
        return
    try:
        s = terms.start()
    except TerminalError as exc:
        lock = threading.Lock()
        ws_send(h.wfile, lock, 0x1, json.dumps({"t": "error", "error": str(exc)}).encode())
        ws_send(h.wfile, lock, 0x8, struct.pack("!H", 1011))
        return
    lock = threading.Lock()
    done = threading.Event()

    def pump() -> None:   # terminal -> page
        cur, pos = s, 0
        try:
            while not done.is_set():
                new = terms.session
                if new is not None and new is not cur:   # Restart, or a button's command: follow to the new shell
                    cur, pos = new, 0
                    ws_send(h.wfile, lock, 0x1, b'{"t": "new"}')
                data, pos = cur.since(pos)
                if data:
                    ws_send(h.wfile, lock, 0x2, data)
                elif not cur.alive():
                    if terms.switching():   # the old shell was ended to start the next one
                        time.sleep(0.05)
                        continue
                    ws_send(h.wfile, lock, 0x1, b'{"t": "exit"}')
                    break
                else:
                    cur.wait(pos, 15.0)
                    if cur.end <= pos and cur.alive() and not done.is_set():
                        ws_send(h.wfile, lock, 0x9, b"")   # ping: a dead page is noticed
        except (OSError, ValueError):
            pass
        finally:
            done.set()
    def live() -> Session:
        return terms.session or s
    threading.Thread(target=pump, name="terminal-pump", daemon=True).start()
    try:
        h.connection.settimeout(None)
        while not done.is_set():
            op, data = ws_recv(h.rfile)
            if op == 0x8:
                try:
                    ws_send(h.wfile, lock, 0x8, data[:2])
                except OSError:
                    pass
                break
            if op == 0x9:
                ws_send(h.wfile, lock, 0xA, data)
            elif op == 0x2:
                live().write(data)
            elif op == 0x1:
                try:
                    msg = json.loads(data)
                except ValueError:
                    continue
                if isinstance(msg, dict) and msg.get("t") == "resize":
                    try:
                        cols, rows = int(msg["cols"]), int(msg["rows"])
                        terms.size = (cols, rows)
                        live().resize(cols, rows)
                    except (KeyError, TypeError, ValueError, OSError):
                        pass
                elif isinstance(msg, dict) and msg.get("t") == "in" and isinstance(msg.get("d"), str):
                    live().write(msg["d"].encode())
    except (EOFError, OSError, socket.timeout, TerminalError):
        pass
    finally:
        done.set()
