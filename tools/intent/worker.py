"""One solve in its own process.

The planner makes tens of thousands of short numpy calls, and each one gives Python's global
lock away. In the server's process every other thread (status, streaming, the other two plans)
takes it in turn, so a solve that needs 1 s alone took 18 to 32 s (2026-12-28, build 38 notes).
Here it has a process to itself; the plan comes back whole, the same object the server would
have made. The child is this same Python, or the packaged app run as `-c`, as the STEP reader is.

Frames both ways: 8 bytes of length, then a pickle. Child to parent: ("p", fraction, stage),
then ("ok", (plan, reads)) or ("err", exception).
"""
from __future__ import annotations

import copyreg
import os
import pickle
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import MappingProxyType

PROGRESS_EVERY_S = 0.1   # the page asks every 0.4 s
_SLOTS = threading.BoundedSemaphore(3)   # the three ways a job is planned, at once



def _frozen(d: dict) -> MappingProxyType:
    return MappingProxyType(d)


# profiles hold their values in read-only maps, which pickle does not know (nor their class by name)
copyreg.pickle(MappingProxyType, lambda m: (_frozen, (dict(m),)))


class WorkerFailed(RuntimeError):
    """The child ended without an answer (it could not start, or it crashed)."""


def _write(fh, obj) -> None:
    b = pickle.dumps(obj, protocol=pickle.HIGHEST_PROTOCOL)
    fh.write(struct.pack("<Q", len(b)) + b)
    fh.flush()


def _read(fh):
    head = fh.read(8)
    if len(head) < 8:
        return None
    n = struct.unpack("<Q", head)[0]
    b = fh.read(n)
    return pickle.loads(b) if len(b) == n else None


def main() -> None:
    """The child: one request on stdin, frames on stdout (anything printed goes to stderr)."""
    if sys.platform == "win32":   # bytes, not text: the windowed app has no sys.stdin, so use the handles
        import msvcrt
        for fd in (0, 1):
            msvcrt.setmode(fd, os.O_BINARY)
    out = os.fdopen(os.dup(1), "wb")
    try:
        os.dup2(2, 1)
    except OSError:   # a windowed app started with no stderr
        os.dup2(os.open(os.devnull, os.O_WRONLY), 1)
    spec, prof, tools = _read(os.fdopen(0, "rb", closefd=False))
    from cam.tools import TOOLS
    from intent import api
    TOOLS.clear()
    TOOLS.update(tools)   # the shop's cutters, as the server has them now
    last = [0.0]

    def progress(fraction, stage=""):
        now = time.monotonic()
        if now - last[0] >= PROGRESS_EVERY_S:
            last[0] = now
            _write(out, ("p", fraction, stage))
    try:
        ans = ("ok", api._solve(spec, prof, progress))
    except Exception as exc:  # noqa: BLE001 - raised again in the server
        ans = ("err", exc)
    try:
        _write(out, ans)
    except (pickle.PicklingError, TypeError, AttributeError) as exc:
        _write(out, ("err", RuntimeError(f"{exc}" if ans[0] == "ok" else f"{type(ans[1]).__name__}: {ans[1]}")))


def solve(spec, prof, progress=None):
    """api._solve(spec, prof, progress) in a child process. progress may raise (Cancelled): the
    child is ended. WorkerFailed when the child gave no answer."""
    from cam.tools import TOOLS
    code = f"import sys; sys.path.insert(0, {str(Path(__file__).resolve().parent.parent)!r}); from intent.worker import main; main()"
    with _SLOTS:
        try:
            p = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as exc:
            raise WorkerFailed(str(exc)) from exc
        try:
            try:
                _write(p.stdin, (spec, prof, dict(TOOLS)))
                p.stdin.close()
            except (OSError, pickle.PicklingError, TypeError, AttributeError) as exc:
                raise WorkerFailed(f"the solver did not start: {exc}") from exc
            while True:
                m = _read(p.stdout)
                if m is None:
                    raise WorkerFailed(f"the solver ended without an answer (exit {p.wait()})")
                if m[0] == "p":
                    if progress:
                        progress(m[1], m[2])
                elif m[0] == "ok":
                    return m[1]
                else:
                    raise m[1]
        finally:
            if p.poll() is None:
                p.kill()
            p.stdout.close()
            p.wait()
