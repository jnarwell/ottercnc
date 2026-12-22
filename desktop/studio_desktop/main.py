"""Entry point of OtterCNC.app (and of `uv run python studio_main.py` from source).

  Studio [--machine simulator|usb] [--data-root PATH] [--portd] [--ideal] [--debug]
         [--smoke-test] [FILE ...]

FILE: designs, G-code or Studio documents to open (Windows and Linux pass double-clicked files
this way; macOS sends an open event instead). --smoke-test (CI): start, check /api/health and the
page, quit; exit 0 on success (result in <data root>/logs/smoke.json). STUDIO_SHELL=web uses the
pywebview shell on macOS too (the Windows/Linux shell; for trying it here).

The bundled executable is also the Python that portd runs on: portd_client starts portd as
`<sys.executable> -c <launcher> ...` and then `<sys.executable> .../portd.py ...`. A frozen app
has no python, so those two forms are handled here before anything else.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from . import paths


def _python_c(argv: list[str]) -> None:
    """`Studio -c CODE args...` behaves as `python -c CODE args...` (portd's detaching launcher)."""
    sys.argv = ["-c", *argv[3:]]
    exec(compile(argv[2], "<string>", "exec"), {"__name__": "__main__"})


def _portd(argv: list[str]) -> None:
    """`Studio .../portd.py args...` runs portd (the port holder) in this executable."""
    code = str(paths.code_dir())
    if code not in sys.path:  # (frozen: already there; a duplicate entry breaks cv2's loader)
        sys.path.insert(0, code)
    import portd
    portd.main(argv[2:])


def _opt(argv: list[str], name: str) -> str | None:
    if name in argv:
        i = argv.index(name)
        if i + 1 < len(argv):
            return argv[i + 1]
        raise SystemExit(f"{name} needs a value")
    return None


def _log_to_file(root: Path) -> Path:
    """The app has no terminal: stdout and stderr go to logs/ottercnc-<date>.log."""
    log = root / "logs" / f"ottercnc-{time.strftime('%Y-%m-%d')}.log"
    f = open(log, "a", buffering=1)
    os.dup2(f.fileno(), 1)
    os.dup2(f.fileno(), 2)
    sys.stdout = sys.stderr = f
    print(f"\n=== OtterCNC start {time.strftime('%Y-%m-%d %H:%M:%S')} pid {os.getpid()} ===", flush=True)
    return log


def _mcp(args: list[str]) -> None:
    """`Studio --mcp`: Studio's MCP server on stdio, for an assistant to launch (no uv, no source
    checkout). It finds the running Studio's port in <data root>/run/studio-url.json, written at
    each launch, so the URL never goes stale (audit 2 C10). STUDIO_URL still overrides."""
    root_opt = _opt(args, "--data-root")
    root = Path(root_opt).expanduser().resolve() if root_opt else paths.default_data_root()
    os.environ.setdefault("STUDIO_DATA_ROOT", str(root))
    code = str(paths.code_dir())
    if code not in sys.path:
        sys.path.insert(0, code)
    from agentapi import client as CL
    from agentapi import mcp_server
    url = os.environ.get("STUDIO_URL")
    if url:
        return mcp_server.main(["--url", url])
    # the running Studio's address is looked up again whenever it cannot be reached, so an
    # assistant started before OtterCNC (or kept across a relaunch) still finds it; until then
    # every tool answers "OtterCNC is not running"
    url = CL.discovered_url(root) or CL.NO_STUDIO_URL
    if url == CL.NO_STUDIO_URL:
        print(f"{CL.NOT_RUNNING} (no Studio found under {root})", file=sys.stderr, flush=True)
    mcp_server.main(["--url", url, "--data-root", str(root)])


VALUE_OPTS = ("--machine", "--data-root")
FLAG_OPTS = ("--portd", "--ideal", "--debug", "--smoke-test", "--log-file")


USAGE = ("usage: OtterCNC [--machine simulator|usb] [--data-root PATH] [--portd] [--ideal] [--debug]\n"
         "                [--smoke-test] [--log-file] [FILE ...]\n"
         "       OtterCNC --mcp [--data-root PATH]   the AI assistant's server on stdio")


def _unknown_options(args: list[str]) -> list[str]:
    """Options this app does not know (their values skipped)."""
    out, skip = [], False
    for a in args:
        if skip:
            skip = False
        elif a in VALUE_OPTS:
            skip = True
        elif a.startswith("-") and a not in FLAG_OPTS and a not in ("--help", "-h"):
            out.append(a)
    return out


def _files(args: list[str]) -> list[Path]:
    """Positional arguments that are files (skips options and their values)."""
    out, skip = [], False
    for a in args:
        if skip:
            skip = False
        elif a in VALUE_OPTS:
            skip = True
        elif not a.startswith("-") and Path(a).is_file():
            out.append(Path(a).resolve())
    return out


def shell_module(platform: str = sys.platform, env: dict | None = None) -> str:
    env = os.environ if env is None else env
    if platform == "darwin" and env.get("STUDIO_SHELL", "") != "web":
        return "shell_mac"
    return "shell_web"


def trust_store() -> None:
    """A frozen app's Python has no system CA path, so HTTPS (update feed, downloads, data sharing,
    community profiles) fails certificate checks. Point it at certifi's bundle, shipped in the app."""
    if os.environ.get("SSL_CERT_FILE"):
        return
    try:
        import certifi
    except ImportError:
        return
    os.environ["SSL_CERT_FILE"] = certifi.where()


def main(argv: list[str] | None = None) -> None:
    argv = list(sys.argv if argv is None else argv)
    trust_store()
    if len(argv) > 2 and argv[1] == "-c":
        return _python_c(argv)
    if len(argv) > 1 and argv[1].endswith("portd.py"):
        return _portd(argv)
    if len(argv) > 1 and argv[1] == "--mcp":
        return _mcp(argv[2:])
    if paths.frozen():  # portd and its launcher are this executable again: start them as fresh instances
        os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    args = [a for a in argv[1:] if not a.startswith("-psn_")]  # old Finder process serial number
    bad = _unknown_options(args)
    if "--help" in args or "-h" in args or bad:
        # never start on a guess: an unknown option (or --help) used to open the person's own data
        print(USAGE, file=sys.stderr if bad else sys.stdout)
        raise SystemExit(f"unknown option: {' '.join(bad)}" if bad else 0)
    machine = _opt(args, "--machine")
    if machine is not None and machine not in paths.MACHINES:
        raise SystemExit(f"--machine: one of {', '.join(paths.MACHINES)}")
    root_opt = _opt(args, "--data-root")
    root = Path(root_opt).expanduser().resolve() if root_opt else paths.default_data_root()
    paths.prepare_data_root(root, paths.seed_dir())
    smoke = "--smoke-test" in args
    if paths.frozen() or "--log-file" in args:
        _log_to_file(root)
    settings = paths.Settings.load(root)
    if machine:
        settings = settings.with_(machine=machine)
    opts = {"data_root": root, "settings": settings, "machine_given": machine is not None,
            "portd": True if "--portd" in args else None, "ideal": "--ideal" in args,
            "debug": "--debug" in args, "smoke": smoke, "open": _files(args)}
    if smoke:
        from .core import SMOKE_TIMEOUT_S, smoke_watchdog
        opts["machine_given"] = True  # no first-run question in CI
        opts["settings"] = settings.with_(machine=machine or "simulator")
        smoke_watchdog(SMOKE_TIMEOUT_S + 60)
    import importlib  # the GUI toolkit loads only in the window process, not for portd
    shell = importlib.import_module(f".{shell_module()}", __package__)
    raise SystemExit(shell.run(opts) or 0)
