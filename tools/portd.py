"""portd: the one process that holds the Shapeoko's serial port. See PORTD.md.

It owns a MachineService (serial port, GrblLink, Watchdog, policy checks, homed box, work
zero) and serves it on a Unix socket, so the web app (gserve --portd) can restart without the
port closing, the board resetting, or homing being lost.

  uv run python portd.py                  real machine, socket ../run/portd.sock
  uv run python portd.py --sim [--ideal]  simulated machine, socket ../run/portd-sim.sock
  options: --sock PATH, --run-root PATH (session logs; default ../YYYY-MM-DD or
           ../sim-runs/YYYY-MM-DD), --idle-close S (no client for S s and machine idle: close the port and
           exit; default 0 = never)

Safety stays below the clients: the watchdog runs here whether or not anyone is attached; one
client controls, others are read-only (STOP works from any of them); if the controlling client
goes away during a job, move, test or jog, portd feed-holds and stops (no unattended motion);
a controller reset or alarm seen on the link clears homed and work zero.
"""
from __future__ import annotations

import fcntl
import json
import os
import queue
import secrets
import signal
import socket
import sys
import threading
import time
from pathlib import Path

import dataroot
from grbl import REALTIME
from portd_proto import (MAX_LINE, NotController, dec_limits, dec_point, dec_policy, enc_status,
                         policy_kind)
from safety import SafetyAbort
from service import MachineService

HERE = Path(__file__).resolve().parent
ROOT = dataroot.data_root(HERE.parent)  # the repo, or STUDIO_DATA_ROOT (desktop app)
RUN_DIR = ROOT / "run"
TICK_S = 0.01  # state push: checked this often, sent only when something changed
EVENT_BACKLOG = 50  # a client this far behind gets no more state events until it catches up
RESET_MARKS = ("Grbl ", "[MSG:'$H'|'$X' to unlock]", "ALARM:")
CLIENT_RT = frozenset(k for k in REALTIME if k != "reset")  # reset only through stop
OPEN_OPS = frozenset({"hello", "ping", "state", "stop"})  # any client, control or not
# ops that move the machine or wait on motion: in flight when the controller vanishes = mid-motion
MOTION_OPS = frozenset({"home", "jog", "hold", "drv_move", "drv_path", "send", "wait_idle",
                        "program_open"})


def default_sock(sim: bool) -> Path:
    return RUN_DIR / ("portd-sim.sock" if sim else "portd.sock")


class Conn:
    """One client connection: a reader thread, a writer thread, its open programs."""

    def __init__(self, sock: socket.socket) -> None:
        self.sock = sock
        self.out: queue.Queue[bytes | None] = queue.Queue()
        self.lock = threading.Lock()
        self.alive = True
        self.role: str | None = None
        self.name, self.pid = "?", None
        self.inflight: dict[object, str] = {}
        self.programs: dict[str, tuple] = {}
        self.begun = 0
        threading.Thread(target=self._write_loop, daemon=True).start()

    def put(self, obj: dict, event: bool = False) -> None:
        if event and self.out.qsize() > EVENT_BACKLOG:
            return  # snapshots are idempotent: a slow reader gets the next one
        self.out.put((json.dumps(obj, default=str) + "\n").encode())

    def _write_loop(self) -> None:
        while True:
            data = self.out.get()
            if data is None:
                return
            try:
                self.sock.sendall(data)
            except OSError:
                return

    def close(self) -> None:
        self.out.put(None)
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()


class PortD:
    def __init__(self, svc: MachineService, sock_path: Path, idle_close_s: float = 0.0,
                 label: str = "") -> None:
        self.svc, self.sock_path = svc, Path(sock_path)
        self.idle_close_s, self.label = idle_close_s, label
        self.conns: list[Conn] = []
        self.controller: Conn | None = None
        self._ctl = threading.Lock()
        self._seq_lock = threading.Lock()
        self._seq = 0
        self._halt = threading.Event()
        self.done = threading.Event()  # set when portd has shut itself down
        self.resets_seen = 0
        self.started = time.time()
        self._lockf = None
        self._srv: socket.socket | None = None

    # ------------------------------------------------------------ lifecycle
    def start(self) -> "PortD":
        d = self.sock_path.parent
        d.mkdir(parents=True, exist_ok=True)
        os.chmod(d, 0o700)
        self._lockf = open(str(self.sock_path) + ".lock", "w")
        try:
            fcntl.flock(self._lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self._lockf.close()
            raise SystemExit(f"portd already running for {self.sock_path}")
        if self.sock_path.exists():
            self.sock_path.unlink()  # stale: we hold the lock, so nobody serves it
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        old = os.umask(0o177)
        try:
            srv.bind(str(self.sock_path))
        finally:
            os.umask(old)
        os.chmod(self.sock_path, 0o600)
        srv.listen(8)
        self._srv = srv
        for fn in (self._accept_loop, self._push_loop, self._reset_loop, self._idle_loop):
            threading.Thread(target=fn, daemon=True).start()
        return self

    def close(self, disconnect: bool = False) -> None:
        """Stop serving. disconnect=True also closes the serial port (the board may reset on
        the next open); the default leaves the MachineService as it is."""
        self._halt.set()
        if self._srv is not None:
            self._srv.close()
        for c in list(self.conns):
            c.close()
        try:
            self.sock_path.unlink()
        except OSError:
            pass
        if disconnect:
            self._disconnect()
        if self._lockf is not None:
            self._lockf.close()
        self.done.set()

    def _disconnect(self, wait_s: float = 5.0) -> None:
        """Close the port. A request thread may still be unwinding (its client just went away)
        and hold the service for a moment: wait for it, then stop anything moving and close."""
        from service import Busy
        svc = self.svc
        end = time.time() + wait_s
        while svc.link is not None:
            try:
                svc.disconnect()
                return
            except Busy:
                if time.time() > end:
                    break
                time.sleep(0.05)
        if svc.link is not None:
            if self._moving():
                svc.stop(f"portd shutting down while busy ({svc.st.busy})")
            if svc.wd is not None:
                svc.wd.stop()
            svc.link.close()
            svc.link, svc.wd, svc.st.connected = None, None, False
            svc.box, svc.work_zero = None, {"X": None, "Y": None, "Z": None}

    # ------------------------------------------------------------ state
    def _snapshot(self) -> dict:
        svc = self.svc
        link, wd = svc.link, svc.wd
        st = svc.status()
        ctl = self.controller
        return {
            "status": st,
            "link": None if link is None else {
                "status": enc_status(link.status), "alarm": link.alarm,
                "policy": policy_kind(link.policy, svc.jog_policy)},
            "wd": None if wd is None else {
                "alive": wd.is_alive(), "tripped": wd.tripped, "anchor": list(wd.anchor),
                "box": wd.box, "homing": wd.homing},
            "jog_offset": dict(svc.jog_policy.offset) if svc.jog_policy is not None else None,
            "holdjog_error": svc.holdjog.last_error,
            "portd": {"pid": os.getpid(), "label": self.label, "clients": len(self.conns),
                      "controller": None if ctl is None else f"{ctl.name} (pid {ctl.pid})",
                      "resets_seen": self.resets_seen, "up_s": int(time.time() - self.started)},
        }

    def stamped(self) -> tuple[int, dict]:
        with self._seq_lock:  # snapshot and seq together: a higher seq is never older
            self._seq += 1
            return self._seq, self._snapshot()

    @staticmethod
    def _key(snap: dict) -> str:
        st = dict(snap["status"])
        st.pop("status_age_s", None)
        p = dict(snap["portd"])
        p.pop("up_s", None)
        return json.dumps({**snap, "status": st, "portd": p}, sort_keys=True, default=str)

    def _push_loop(self) -> None:
        last = None
        while not self._halt.wait(TICK_S):
            if not self.conns:
                last = None
                continue
            try:
                seq, snap = self.stamped()
                key = self._key(snap)
            except Exception as exc:  # a half-built service mid-connect: try next tick
                self.svc.note(f"portd: snapshot failed: {exc!r}")
                continue
            if key == last:
                continue
            last = key
            ev = {"ev": "state", "seq": seq, "state": snap}
            for c in list(self.conns):
                c.put(ev, event=True)

    # ------------------------------------------------------------ reset detection
    def _reset_loop(self) -> None:
        """A controller reset (banner, unlock prompt, ALARM line, or Alarm state while homed)
        means machine coordinates no longer name the same place: forget homing and work zero."""
        link, idx = None, 0
        while not self._halt.wait(0.05):
            cur = self.svc.link
            if cur is None:
                link = None
                continue
            if cur is not link:
                link, idx = cur, len(cur.messages)  # what the connect gate saw is not news
                continue
            msgs = cur.messages
            new, idx = msgs[idx:], len(msgs)
            hit = next((m for m in new if m.startswith(RESET_MARKS)), None)
            s = cur.status
            if hit is None and s is not None and s.state == "Alarm" and self.svc.box is not None:
                hit = f"status {s.raw}"
            if hit is not None:
                self.resets_seen += 1
                self.forget_homing(f"controller reset/alarm seen on the link: {hit[:60]!r}")

    def forget_homing(self, why: str) -> None:
        svc = self.svc
        if svc.box is None and all(v is None for v in svc.work_zero.values()):
            svc.note(f"portd: {why}")
            return
        link = svc.link
        keep = link.policy if (link is not None and svc.st.busy) else None
        svc._unhome(why)
        if keep is not None:  # a running program keeps its own policy; the alarm stops it anyway
            link.policy = keep

    # ------------------------------------------------------------ idle close
    def _idle_loop(self) -> None:
        if self.idle_close_s <= 0:
            return
        since = time.time()
        while not self._halt.wait(0.5):
            if self.conns:
                since = time.time()
                continue
            if time.time() - since < self.idle_close_s or self.svc.st.busy or self._moving():
                continue
            self.svc.note(f"portd: no client for {self.idle_close_s:g} s, machine idle: closing")
            self.close(disconnect=True)
            return

    def _state_now(self) -> str | None:
        """The controller's state from a report received now, not the last one held (which
        can predate a line the client sent just before it went away)."""
        link = self.svc.link
        if link is None:
            return None
        try:
            return link.poll(timeout=1.0).state
        except Exception:
            s = link.status
            return None if s is None else s.state

    def _moving(self) -> bool:
        link = self.svc.link
        s = link.status if link is not None else None
        return s is not None and s.state not in ("Idle", "Alarm")

    # ------------------------------------------------------------ connections
    def _accept_loop(self) -> None:
        while not self._halt.is_set():
            try:
                sock, _ = self._srv.accept()
            except OSError:
                return
            c = Conn(sock)
            self.conns.append(c)
            threading.Thread(target=self._read_loop, args=(c,), daemon=True).start()

    def _read_loop(self, c: Conn) -> None:
        f = c.sock.makefile("rb")
        try:
            while True:
                line = f.readline(MAX_LINE + 1)
                if not line or len(line) > MAX_LINE:
                    return
                try:
                    req = json.loads(line)
                    if not isinstance(req, dict):
                        raise ValueError("request must be an object")
                except ValueError as exc:
                    c.put({"id": None, "ok": False, "error": {"type": "ValueError", "msg": str(exc)}})
                    continue
                threading.Thread(target=self._handle, args=(c, req), daemon=True).start()
        except OSError:
            return
        finally:
            self._drop(c)

    def _handle(self, c: Conn, req: dict) -> None:
        rid, op, args = req.get("id"), str(req.get("op")), req.get("args") or {}
        fn = getattr(self, f"op_{op}", None)
        out: dict = {"id": rid}
        try:
            if fn is None or not isinstance(args, dict):
                raise ValueError(f"unknown op {op!r}")
            if op not in OPEN_OPS and c is not self.controller:
                raise NotController("this client is read-only: another client controls the machine"
                                    if c.role else "say hello first")
            with c.lock:
                if not c.alive:
                    return
                c.inflight[rid] = op
            try:
                out.update(ok=True, result=fn(c, **args))
            finally:
                with c.lock:
                    c.inflight.pop(rid, None)
        except Exception as exc:
            out.update(ok=False, error={"type": type(exc).__name__, "msg": str(exc)})
        seq, snap = self.stamped()
        out.update(seq=seq, state=snap)
        c.put(out)

    def _drop(self, c: Conn) -> None:
        """The client is gone (closed, crashed, killed). If it controlled the machine and
        anything was in motion or in progress, feed hold + stop: no unattended motion."""
        with c.lock:
            c.alive = False
            inflight = set(c.inflight.values())
        if c in self.conns:
            self.conns.remove(c)
        c.close()
        with self._ctl:
            was_ctl = self.controller is c
            if was_ctl:
                self.controller = None
        if not was_ctl:
            return
        svc = self.svc
        why = []
        if inflight & MOTION_OPS:
            why.append("in flight: " + ", ".join(sorted(inflight & MOTION_OPS)))
        if c.programs:
            why.append("program open: " + ", ".join(str(p[2]) for p in c.programs.values()))
        if svc.st.busy:
            why.append(f"busy: {svc.st.busy}")
        state = self._state_now()
        if state is not None and state not in ("Idle", "Alarm"):
            why.append(f"machine {state}")
        if why:
            reason = f"control client {c.name} went away mid-motion ({'; '.join(why)})"
            try:
                svc.stop(reason)
            except Exception as exc:
                svc.note(f"portd: STOP after client loss failed: {exc!r}")
        svc.holdjog.release()
        for h, (cm, _drv, _name) in list(c.programs.items()):
            c.programs.pop(h, None)
            self._exit_program(cm, "control client went away")
        for _ in range(c.begun):
            svc._end()
        c.begun = 0
        svc.note(f"portd: control client {c.name} detached" + (" - STOPPED" if why else ""))

    @staticmethod
    def _exit_program(cm, error: str | None) -> None:
        if error is None:
            cm.__exit__(None, None, None)
            return
        exc = SafetyAbort(error)
        try:
            cm.__exit__(SafetyAbort, exc, None)  # the program's own abort path: stop if moving
        except SafetyAbort as e:
            if e is not exc:
                raise

    # ------------------------------------------------------------ ops: anyone
    def op_hello(self, c: Conn, role: str = "control", name: str = "?", pid=None) -> dict:
        if role not in ("control", "observe"):
            raise ValueError("role: control or observe")
        with self._ctl:
            if role == "control":
                if self.controller is not None and self.controller is not c:
                    o = self.controller
                    raise NotController(f"the machine is controlled by {o.name} (pid {o.pid}); "
                                        "attach read-only, or stop that client first")
                self.controller = c
            elif self.controller is c:
                self.controller = None
            c.role, c.name, c.pid = role, str(name)[:80], pid
        self.svc.note(f"portd: {c.name} (pid {pid}) attached ({role})")
        return {"role": role, "server_pid": os.getpid(), "label": self.label, "sock": str(self.sock_path)}

    def op_ping(self, c: Conn) -> float:
        return time.time()

    def op_state(self, c: Conn) -> None:
        return None  # the reply carries the state

    def op_stop(self, c: Conn, reason: str = "operator STOP") -> None:
        reason = str(reason)[:200]
        if c is not self.controller:
            reason = f"{reason} (from read-only client {c.name})"
        self.svc.stop(reason)

    # ------------------------------------------------------------ ops: the service
    def op_connect(self, c: Conn) -> None:
        self.svc.connect()

    def op_disconnect(self, c: Conn) -> None:
        self.svc.disconnect()

    def op_rearm(self, c: Conn) -> None:
        self.svc.rearm()

    def op_home(self, c: Conn) -> dict:
        return self.svc.home()

    def op_unlock(self, c: Conn) -> None:
        self.svc.unlock()

    def op_read_settings(self, c: Conn, timeout: float = 5.0) -> str:
        return self.svc.read_settings(timeout=float(timeout))  # $$: a read, never a write

    def op_jog(self, c: Conn, axis: str, dist: float, feed: float) -> None:
        self.svc.jog(str(axis), float(dist), float(feed))

    def op_set_speed_limit(self, c: Conn, xy=None, z=None) -> dict:
        num = lambda v: None if v is None else float(v)  # noqa: E731  (checked in speeds.check_session)
        return self.svc.set_speed_limit(num(xy), num(z))

    def op_set_work_zero(self, c: Conn, axes: str, approach=None) -> dict:
        if approach is not None:
            if not isinstance(approach, dict) or any(
                    k not in "XYZ" or len(k) != 1 or v not in (-1, 1) for k, v in approach.items()):
                raise ValueError("approach: {axis: -1|1} for axes X, Y, Z")
            approach = {str(k): int(v) for k, v in approach.items()}
        return self.svc.set_work_zero(str(axes), approach)

    def op_set_work_zero_at(self, c: Conn, axes: str, mpos) -> dict:
        return self.svc.set_work_zero_at(str(axes), dec_point(mpos, "mpos"))

    def op_note(self, c: Conn, msg: str) -> None:
        self.svc.note(str(msg)[:500])

    def op_hold(self, c: Conn, axis: str, sign: int, feed: float) -> None:
        self.svc.holdjog.hold(str(axis), int(sign), float(feed))

    def op_release(self, c: Conn) -> None:
        self.svc.holdjog.release()

    def op_begin(self, c: Conn, what: str) -> None:
        self.svc._begin(str(what)[:80])
        c.begun += 1

    def op_end(self, c: Conn) -> None:
        if c.begun <= 0:
            raise ValueError("end without begin")
        c.begun -= 1
        self.svc._end()

    def op_set_jog_offset(self, c: Conn, offset: dict) -> None:
        from portd_proto import _offset
        self.svc.jog_policy.offset = _offset(offset)

    # ------------------------------------------------------------ ops: programs (svc.program())
    def op_program_open(self, c: Conn, limits: dict, name: str = "program") -> dict:
        cm = self.svc.program(dec_limits(limits), str(name)[:80])
        drv = cm.__enter__()
        h = secrets.token_hex(6)
        c.programs[h] = (cm, drv, name)
        return {"handle": h}

    def op_program_close(self, c: Conn, handle: str, error: str | None = None) -> None:
        cm, _drv, _ = c.programs.pop(str(handle))
        self._exit_program(cm, None if error is None else str(error)[:300])

    def _drv(self, c: Conn, handle: str):
        try:
            return c.programs[str(handle)][1]
        except KeyError:
            raise SafetyAbort("no such program (closed or never opened)") from None

    def op_drv_move(self, c: Conn, handle: str, axis: str, dist: float, feed: float) -> dict:
        return enc_status(self._drv(c, handle).move(str(axis), float(dist), float(feed)))

    def op_drv_path(self, c: Conn, handle: str, moves: list, timeout: float = 120.0) -> dict:
        mv = [(str(a), float(d), float(f)) for a, d, f in moves]
        return enc_status(self._drv(c, handle).path(mv, timeout=float(timeout)))

    def op_drv_pos(self, c: Conn, handle: str) -> list:
        return list(self._drv(c, handle).pos())

    # ------------------------------------------------------------ ops: the link (GrblLink)
    def _link(self):
        if self.svc.link is None:
            raise SafetyAbort("not connected")
        return self.svc.link

    def _wd(self):
        if self.svc.wd is None:
            raise SafetyAbort("watchdog not running")
        return self.svc.wd

    def op_send(self, c: Conn, line: str, timeout: float = 15.0, track: bool = True,
                busy_ok: bool = False) -> str:
        return self._link().send(str(line), timeout=float(timeout), track=bool(track), busy_ok=bool(busy_ok))

    def op_poll(self, c: Conn, timeout: float = 2.0) -> dict:
        return enc_status(self._link().poll(timeout=float(timeout)))

    def op_wait_idle(self, c: Conn, timeout: float = 30.0, period: float = 0.1) -> dict:
        return enc_status(self._link().wait_idle(timeout=float(timeout), period=float(period)))

    def op_realtime(self, c: Conn, key: str) -> None:
        if key not in CLIENT_RT:
            raise ValueError(f"realtime {key!r} not allowed (soft reset only through stop)")
        self._link().realtime(key)

    def op_set_policy(self, c: Conn, spec: dict) -> None:
        self._link().policy = dec_policy(spec, self.svc.jog_policy, self.svc.rates_or_none())

    def op_wd_begin_window(self, c: Conn, points: list) -> None:
        self._wd().begin_window([dec_point(p) for p in points])

    def op_wd_begin_path(self, c: Conn, waypoints: list, start=None) -> None:
        self._wd().begin_path([dec_point(p) for p in waypoints],
                              start=None if start is None else dec_point(start, "start"))

    def op_wd_start_position(self, c: Conn) -> list:
        return list(self._wd().start_position())

    def op_wd_end_move(self, c: Conn, pos) -> None:
        self._wd().end_move(dec_point(pos))


# ------------------------------------------------------------------ main
def _opt(argv: list[str], name: str, default: str | None = None) -> str | None:
    if name in argv:
        i = argv.index(name)
        if i + 1 >= len(argv):
            raise SystemExit(f"{name} needs a value")
        return argv[i + 1]
    return default


def main(argv: list[str]) -> None:
    sim = "--sim" in argv
    sock = Path(_opt(argv, "--sock", str(default_sock(sim)))).expanduser()
    idle = float(_opt(argv, "--idle-close", "0"))
    day = time.strftime("%Y-%m-%d")
    root = _opt(argv, "--run-root")
    if sim:
        from sim import SimBench
        bench = SimBench(realistic="--ideal" not in argv)
        svc = MachineService(lambda: bench.grbl, Path(root) if root else ROOT / "sim-runs" / day)
        label = "SIMULATION"
    else:
        from gserve import serial_factory
        svc = MachineService(serial_factory, Path(root) if root else ROOT / day)
        label = "real machine"
    pd = PortD(svc, sock, idle_close_s=idle, label=label).start()
    signal.signal(signal.SIGTERM, lambda *_: pd.done.set())
    print(f"portd ({label}) pid {os.getpid()} on {sock}; port opens on the first Connect", flush=True)
    try:
        pd.done.wait()
    except KeyboardInterrupt:
        pass
    finally:
        pd.close(disconnect=True)


if __name__ == "__main__":
    main(sys.argv[1:])
