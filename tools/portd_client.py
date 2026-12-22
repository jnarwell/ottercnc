"""Client side of portd: proxies with the same surface as MachineService, GrblLink, Watchdog
and Driver, so gserve, Executor, JobRunner, GaugeTest and Twin run unchanged. See PORTD.md.

Reads (link.status, svc.box, wd.tripped, ...) come from the last state snapshot portd pushed
(on every change, and with every reply), so they cost no round trip. Everything that acts goes
to portd and is checked there.
"""
from __future__ import annotations

import itertools
import json
import os
import socket
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

from grbl import Status
from portd_proto import (MAX_LINE, PortdError, PortdLost, dec_status, enc_limits, enc_policy,
                         error_class)
from policy import Limits
from safety import SafetyAbort

HERE = Path(__file__).resolve().parent
QUICK_S = 10.0  # replies that never wait on the machine


class RemoteService:
    """MachineService through portd. role="observe" attaches read-only (STOP still works)."""

    remote = True

    def __init__(self, sock_path: Path, role: str = "control", name: str = "client",
                 connect_timeout: float = 2.0) -> None:
        self.sock_path = Path(sock_path)
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(connect_timeout)
        s.connect(str(self.sock_path))
        s.settimeout(None)
        self._sock = s
        self._wlock = threading.Lock()
        self._slock = threading.Lock()
        self._pending: dict[int, list] = {}
        self._ids = itertools.count(1)
        self._seq, self._state = -1, {}
        self._status_seq, self._status_obj = -2, None
        self.lost: str | None = None
        self._closing = False
        threading.Thread(target=self._read_loop, daemon=True).start()
        self._link = RemoteLink(self)
        self._wd = RemoteWatchdog(self)
        self.jog_policy = RemoteJogPolicy(self)
        self.holdjog = RemoteHoldJog(self)
        try:
            self.info = self._call("hello", QUICK_S, role=role, name=name, pid=os.getpid())
        except Exception:
            self.close()
            raise
        self.role = role

    # ------------------------------------------------------------ plumbing
    def _read_loop(self) -> None:
        f = self._sock.makefile("rb")
        try:
            while True:
                line = f.readline(MAX_LINE + 1)
                if not line:
                    break
                msg = json.loads(line)
                if "state" in msg:
                    self._apply(msg.get("seq", -1), msg["state"])
                if msg.get("ev") is None and msg.get("id") in self._pending:
                    slot = self._pending[msg["id"]]
                    slot[1] = msg
                    slot[0].set()
        except (OSError, ValueError) as exc:
            self.lost = f"portd connection lost: {exc!r}"
        self.lost = self.lost or ("closed" if self._closing else "portd connection lost")
        for slot in list(self._pending.values()):
            slot[0].set()

    def _apply(self, seq: int, state: dict) -> None:
        with self._slock:
            if seq > self._seq:
                self._seq, self._state = seq, state

    def _call(self, op: str, rpc_timeout: float | None = None, /, **args):
        """Run `op` in portd with `args`. rpc_timeout (positional only, so it can never take an
        op's own argument such as send's or poll's `timeout`): how long to wait for the reply."""
        if self.lost:
            raise PortdLost(self.lost)
        rid = next(self._ids)
        slot = [threading.Event(), None]
        self._pending[rid] = slot
        data = (json.dumps({"id": rid, "op": op, "args": args}) + "\n").encode()
        try:
            with self._wlock:
                self._sock.sendall(data)
            end = None if rpc_timeout is None else time.time() + rpc_timeout
            while not slot[0].wait(0.5):
                if end is not None and time.time() > end:
                    raise PortdError(f"portd did not answer {op!r} within {rpc_timeout:g} s")
        except OSError as exc:
            raise PortdLost(f"portd connection lost: {exc!r}") from exc
        finally:
            self._pending.pop(rid, None)
        msg = slot[1]
        if msg is None:
            raise PortdLost(self.lost or "portd connection lost")
        if msg.get("ok"):
            return msg.get("result")
        err = msg.get("error") or {}
        raise error_class(str(err.get("type")))(str(err.get("msg")))

    def close(self) -> None:
        """Detach. portd keeps the port open; if this client was moving the machine, portd stops it."""
        self._closing = True
        try:
            self._sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self._sock.close()

    def ping_ms(self) -> float:
        t0 = time.perf_counter()
        self._call("ping", QUICK_S)
        return (time.perf_counter() - t0) * 1000.0

    def refresh(self) -> None:
        self._call("state", QUICK_S)

    # ------------------------------------------------------------ cached state
    def _s(self, *path, default=None):
        d = self._state
        for k in path:
            if not isinstance(d, dict) or d.get(k) is None:
                return default
            d = d[k]
        return d

    def link_status(self) -> Status | None:
        with self._slock:
            if self._status_seq != self._seq:
                d = self._s("link", "status")
                new = dec_status(d)
                old = self._status_obj
                # same report -> same object, as GrblLink.status is between reports
                self._status_obj = old if (old is not None and new is not None and old.t == new.t) else new
                self._status_seq = self._seq
            return self._status_obj

    @property
    def link(self) -> "RemoteLink | None":
        return None if self.lost or self._s("link") is None else self._link

    @property
    def wd(self) -> "RemoteWatchdog | None":
        return None if self.lost or self._s("wd") is None else self._wd

    @property
    def box(self) -> dict[str, tuple[float, float]] | None:
        b = self._s("status", "box")
        return None if b is None else {a: tuple(v) for a, v in b.items()}

    @property
    def work_zero(self) -> dict[str, float | None]:
        return dict(self._s("status", "work_zero", default={"X": None, "Y": None, "Z": None}))

    @property
    def st(self) -> SimpleNamespace:
        s = self._s("status", default={})
        return SimpleNamespace(connected=bool(s.get("connected")) and not self.lost, busy=s.get("busy"),
                               last_error=self.lost or s.get("last_error"), log=list(s.get("log", [])))

    @property
    def epoch(self) -> int:
        """portd's reset counter (service.MachineService.epoch): air-cut and preview records
        expire when it moves. -1 while the link to portd is lost (nothing proven then)."""
        return -1 if self.lost else int(self._s("status", "epoch", default=0))

    @property
    def epoch_why(self) -> str:
        return self.lost or str(self._s("status", "epoch_why", default=""))

    def jog_room(self, pos=None):
        r = self._s("status", "jog_room")
        return None if r is None else {a: tuple(v) for a, v in r.items()}

    @property
    def session_dir(self) -> Path | None:
        d = self._s("status", "session_dir")
        return None if d is None else Path(d)

    def status(self) -> dict:
        out = dict(self._s("status", default={}))
        s = self.link_status()
        out["status_age_s"] = round(time.time() - s.t, 2) if s else None
        out["portd"] = {**self._s("portd", default={}), "role": getattr(self, "role", None),
                        "lost": self.lost}
        if self.lost:
            out.update(connected=False, last_error=self.lost)
        return out

    # ------------------------------------------------------------ speed limits (portd holds them)
    def speed_status(self) -> dict:
        return dict(self._s("status", "speeds", default={"known": False, "error": "not connected"}))

    def rates_or_none(self):
        e = self._s("status", "speeds", "effective")
        return None if e is None else tuple(float(e[a]) for a in "XYZ")

    def rates(self):
        r = self.rates_or_none()
        if r is None:
            raise SafetyAbort("machine speed limits unknown (no $110-$112 from the controller and no "
                              "model file): motion refused")
        return r

    def set_speed_limit(self, xy, z) -> dict:
        return self._call("set_speed_limit", QUICK_S, xy=xy, z=z)

    # ------------------------------------------------------------ MachineService surface
    def note(self, msg: str) -> None:
        """Best effort, as in MachineService: a log line must never be what fails a run."""
        try:
            self._call("note", QUICK_S, msg=str(msg))
        except (PortdLost, PortdError):
            pass

    def connect(self) -> None:
        self._call("connect", 60.0)

    def disconnect(self) -> None:
        self._call("disconnect", 30.0)

    def stop(self, reason: str = "operator STOP") -> None:
        self._call("stop", QUICK_S, reason=reason)

    def rearm(self) -> None:
        self._call("rearm", 30.0)

    def home(self) -> dict:
        out = self._call("home")
        return {"mpos": tuple(out["mpos"]), "box": {a: tuple(v) for a, v in out["box"].items()}}

    def unlock(self) -> None:
        self._call("unlock", 60.0)

    def read_settings(self, timeout: float = 5.0) -> str:
        return self._call("read_settings", timeout + QUICK_S, timeout=timeout)

    def jog(self, axis: str, dist_mm: float, feed: float) -> None:
        self._call("jog", axis=axis, dist=dist_mm, feed=feed)

    def set_work_zero(self, axes: str, approach: dict[str, int] | None = None) -> dict:
        return self._call("set_work_zero", 30.0, axes=axes, approach=approach)

    def set_work_zero_at(self, axes: str, mpos) -> dict:
        return self._call("set_work_zero_at", QUICK_S, axes=axes, mpos=list(mpos))

    def _begin(self, what: str) -> None:
        self._call("begin", QUICK_S, what=what)

    def _end(self) -> None:
        self._call("end", QUICK_S)

    def _need_link(self) -> "RemoteLink":
        link = self.link
        if link is None:
            raise SafetyAbort(self.lost or "not connected")
        wd = self.wd
        if wd is not None and wd.tripped:
            raise SafetyAbort(f"watchdog tripped ({wd.tripped}); press Re-arm when the machine is still")
        return link

    @contextmanager
    def program(self, limits: Limits, name: str = "program"):
        h = self._call("program_open", limits=enc_limits(limits), name=name)["handle"]
        try:
            yield RemoteDriver(self, h)
        except BaseException as exc:
            try:
                self._call("program_close", handle=h, error=str(exc) or type(exc).__name__)
            except Exception:
                pass  # portd lost: it stops the machine itself
            raise
        self._call("program_close", handle=h)

    def run_plan(self, *a, **kw):
        raise NotImplementedError("run_plan is not served by portd (no caller in gserve)")


class RemoteDriver:
    def __init__(self, svc: RemoteService, handle: str) -> None:
        self.svc, self.handle = svc, handle

    @property
    def link(self) -> "RemoteLink":
        return self.svc._link

    def pos(self) -> tuple[float, float, float]:
        return tuple(self.svc._call("drv_pos", QUICK_S, handle=self.handle))

    def move(self, axis: str, dist: float, feed: float) -> Status:
        return dec_status(self.svc._call("drv_move", handle=self.handle, axis=axis, dist=dist, feed=feed))

    def path(self, moves: list[tuple[str, float, float]], timeout: float = 120.0) -> Status:
        return dec_status(self.svc._call("drv_path", None, handle=self.handle,
                                         moves=[list(m) for m in moves], timeout=timeout))


class RemoteLink:
    """GrblLink through portd: policy check, watchdog and serial log all happen in portd."""

    def __init__(self, svc: RemoteService) -> None:
        self.svc = svc
        self._policy = svc.jog_policy if hasattr(svc, "jog_policy") else None
        self.messages: list[str] = []  # the controller's messages stay in portd's serial log

    @property
    def status(self) -> Status | None:
        return self.svc.link_status()

    @property
    def alarm(self) -> str | None:
        return self.svc._s("link", "alarm")

    @property
    def watchdog(self) -> "RemoteWatchdog | None":
        return self.svc.wd

    @property
    def policy(self):
        """What portd has on the link: svc.jog_policy, or the last policy this client set if
        portd still reports one of that kind (portd puts the jog policy back after a program)."""
        kind = self.svc._s("link", "policy")
        if kind == "jog" or self._policy is None:
            return self.svc.jog_policy
        return self._policy

    @policy.setter
    def policy(self, p) -> None:
        self.svc._call("set_policy", QUICK_S, spec=enc_policy(p))
        self._policy = p

    def send(self, line: str, timeout: float = 15.0, track: bool = True, busy_ok: bool = False) -> str:
        # busy_ok: Grbl may hold the ok back as long as the machine runs, so no RPC deadline
        rpc = None if busy_ok else timeout + QUICK_S
        return self.svc._call("send", rpc, line=line, timeout=timeout, track=track, busy_ok=busy_ok)

    def poll(self, timeout: float = 2.0) -> Status:
        return dec_status(self.svc._call("poll", timeout + QUICK_S, timeout=timeout))

    def wait_idle(self, timeout: float = 30.0, period: float = 0.1) -> Status:
        return dec_status(self.svc._call("wait_idle", timeout + QUICK_S, timeout=timeout, period=period))

    def realtime(self, key: str) -> None:
        if key == "reset":
            self.svc.stop("soft reset requested by client")
            return
        self.svc._call("realtime", QUICK_S, key=key)

    def stop_now(self, max_wait: float | None = None) -> None:
        """The daemon's own stop runs GrblLink.stop_now (Hold:0 wait, then reset) with its
        default wait; max_wait is accepted for signature parity and not forwarded."""
        self.svc.stop("stop_now from client")


class RemoteWatchdog:
    def __init__(self, svc: RemoteService) -> None:
        self.svc = svc

    def _w(self, k: str, default=None):
        return self.svc._s("wd", k, default=default)

    @property
    def tripped(self) -> str | None:
        return self._w("tripped")

    @property
    def anchor(self) -> tuple[float, float, float]:
        return tuple(self._w("anchor", default=(0.0, 0.0, 0.0)))

    @property
    def box(self):
        b = self._w("box")
        return None if b is None else {a: tuple(v) for a, v in b.items()}

    @property
    def homing(self) -> str | None:
        return self._w("homing")

    def is_alive(self) -> bool:
        return bool(self._w("alive", default=False))

    def begin_window(self, points) -> None:
        self.svc._call("wd_begin_window", QUICK_S, points=[list(p) for p in points])

    def begin_path(self, waypoints, start=None) -> None:
        self.svc._call("wd_begin_path", QUICK_S, waypoints=[list(p) for p in waypoints],
                       start=None if start is None else list(start))

    def start_position(self) -> tuple[float, float, float]:
        """Fresh and settled, decided in portd (Watchdog.start_position)."""
        return tuple(self.svc._call("wd_start_position", QUICK_S + 5.0))

    def end_move(self, pos) -> None:
        self.svc._call("wd_end_move", QUICK_S, pos=list(pos))

    def trip(self, why: str) -> None:
        self.svc.stop(why)


class RemoteJogPolicy:
    """svc.jog_policy: its offset (the un-homed 150 mm cap's running sum) lives in portd."""

    remote_jog_policy = True

    def __init__(self, svc: RemoteService) -> None:
        self.svc = svc

    @property
    def offset(self) -> dict[str, float]:
        return dict(self.svc._s("jog_offset", default={"X": 0.0, "Y": 0.0, "Z": 0.0}))

    @offset.setter
    def offset(self, value: dict[str, float]) -> None:
        self.svc._call("set_jog_offset", QUICK_S, offset={a: float(value[a]) for a in "XYZ"})


class RemoteHoldJog:
    def __init__(self, svc: RemoteService) -> None:
        self.svc = svc

    @property
    def last_error(self) -> str | None:
        return self.svc._s("holdjog_error")

    def hold(self, axis: str, sign: int, feed: float) -> None:
        self.svc._call("hold", QUICK_S, axis=axis, sign=sign, feed=feed)

    def release(self) -> None:
        self.svc._call("release", QUICK_S)

    def wait(self, timeout: float = 10.0) -> None:
        end = time.time() + timeout
        while time.time() < end and str(self.svc.st.busy or "").startswith("hold-jog"):
            time.sleep(0.02)


# ------------------------------------------------------------------ attach or start
# Started by a short-lived middle process that exits at once, so portd's parent is launchd/init,
# not gserve: tools that kill a process tree (gserve and its children, its process group or
# session) do not reach it. Its own session (setsid) keeps it out of the terminal's Ctrl-C too.
_LAUNCHER = ("import subprocess, sys\n"
             "log = open(sys.argv[1], 'ab')\n"
             "p = subprocess.Popen(sys.argv[2:], stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,\n"
             "                     start_new_session=True, close_fds=True)\n"
             "print(p.pid, flush=True)\n")


def spawn_detached(argv: list[str], log_path: Path) -> int:
    """Start argv fully detached (double fork via a middle process that exits at once), its
    output appended to log_path; returns its pid."""
    with open(log_path, "ab") as log:
        mid = subprocess.run([sys.executable, "-c", _LAUNCHER, str(log_path), *argv], cwd=str(HERE),
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=log,
                             start_new_session=True, close_fds=True, timeout=30, text=True)
    if mid.returncode != 0 or not mid.stdout.strip():
        raise PortdError(f"could not start {' '.join(argv[1:2]) or argv[0]} (see {log_path})")
    return int(mid.stdout.split()[0])


def attach_or_spawn(sock_path: Path, spawn_args: list[str], name: str = "gserve",
                    wait_s: float = 15.0) -> RemoteService:
    """Attach to the portd on sock_path; if none answers, start one fully detached (parent
    launchd, its own session: it outlives this process, a Ctrl-C here and a kill of this
    process's tree) and attach to that."""
    sock_path = Path(sock_path)
    try:
        return RemoteService(sock_path, name=name)
    except (FileNotFoundError, ConnectionRefusedError):
        pass
    sock_path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(sock_path.parent, 0o700)
    spawn_detached([sys.executable, str(HERE / "portd.py"), "--sock", str(sock_path), *spawn_args],
                   sock_path.with_suffix(".log"))
    end = time.time() + wait_s
    while True:
        try:
            return RemoteService(sock_path, name=name)
        except (FileNotFoundError, ConnectionRefusedError):
            if time.time() > end:
                raise PortdError(f"portd did not come up on {sock_path} (see {sock_path.with_suffix('.log')})")
            time.sleep(0.1)
