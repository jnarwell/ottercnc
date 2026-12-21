"""LinuxCNC adapter: Studio's side of studio-bridge.

Studio never imports LinuxCNC's `linuxcnc` module (GPL-2.0-only). A small program, studio-bridge
(studio-bridge/ in this repo), runs on the LinuxCNC computer, reads LinuxCNC and speaks a
documented JSON protocol (docs/linuxcnc/PROTOCOL.md, version 1) over WebSocket. This module talks
only that protocol, so Studio and LinuxCNC stay separate programs (docs/prior-art/
licences-linuxcnc.md). Every safety rule that guards the machine is enforced in the bridge, next
to the machine; the checks here repeat them early so a person gets a clear reason before a
round trip, and add Studio's own MDI policy (no persistent-state codes).

  client = BridgeClient("192.168.1.40", 7781, token); client.start()
  c = LinuxCNCController(client)          # controllers.base.Controller
  c.status()  c.caps  c.feed_override(0.9)  c.send("G0 X10")  c.realtime("feed_hold")

Integration levels (techniques.md 5.3): watch (default: the bridge never opens LinuxCNC's
command channel), override (feed override down, hold, stop), full (MDI, programs, jog, home).
The granted level is min(what Studio asks, the owner's ceiling on the LinuxCNC computer, what the
machine allows); raising it is a person's act in Studio, never an agent's.
"""
from __future__ import annotations

import collections
import itertools
import json
import re
import threading
import time
from dataclasses import dataclass
from enum import IntEnum
from types import MappingProxyType
from typing import Any, Callable

from controllers import wsock
from controllers.base import Capabilities, Controller, LineRefused, StatusReport

PROTOCOLS = (1,)
LEVELS = ("watch", "override", "full")
FERROR_BUFFER = 20_000  # telemetry frames kept for the following-error instrument


class Level(IntEnum):
    WATCH = 0
    OVERRIDE = 1
    FULL = 2

    @property
    def wire(self) -> str:
        return LEVELS[int(self)]


class LinuxCNCError(RuntimeError):
    pass


class Refused(LinuxCNCError):
    """The bridge (or Studio's own check) said no. code is machine-readable (PROTOCOL.md errors)."""

    def __init__(self, message: str, code: str = "refused", hint: str = "") -> None:
        super().__init__(message + (f" ({hint})" if hint else ""))
        self.code, self.message, self.hint = code, message, hint


@dataclass(frozen=True)
class Deployment:
    name: str
    other_ui: bool
    override_lo: float
    override_hi: float
    override_step: float
    notes: str


DEPLOYMENTS = {
    "stock": Deployment("stock", True, 0.5, 1.0, 0.1, "LinuxCNC with AXIS/QtDragon/gmoccapy/Probe Basic."),
    "pathpilot": Deployment("pathpilot", True, 0.5, 1.0, 0.1, "Tormach PathPilot: its UI owns the sliders and may "
                            "reset feed override; MAX VEL caps every move; verify on the machine."),
    "mesa-retrofit": Deployment("mesa-retrofit", True, 0.5, 1.0, 0.1, "LinuxCNC + Mesa hostmot2 retrofit."),
}

STATE_MAP = {"idle": "Idle", "running": "Run", "paused": "Hold", "jogging": "Jog", "homing": "Home",
             "estop": "Alarm", "off": "Alarm", "offline": "Alarm"}

# ---------------------------------------------------------------- Studio's MDI policy
# Words that change state LinuxCNC keeps after the line (offsets, tool table, parameters) or that
# run code Studio has not seen (O-word calls, user M-codes M100-M199). Refused from Studio at any
# level; the operator can still do them at the machine. #4918: G10 L2 P1.6 edits the wrong system.
_REFUSE = (
    (re.compile(r"\bG\s*0*10(?![\d.])", re.I), "G10 writes offsets/tool table (#4918)"),
    (re.compile(r"\bG\s*0*92(\.\d)?(?![\d])", re.I), "G92 offsets persist and hide after abort (#2908, #4096)"),
    (re.compile(r"\bG\s*0*(28|30)\.1", re.I), "G28.1/G30.1 store reference positions"),
    (re.compile(r"\bG\s*0*5[2]\b", re.I), "G52 is a local offset that persists"),
    (re.compile(r"\bM\s*0*1\d\d\b", re.I), "M100-M199 run user scripts on the LinuxCNC computer"),
    (re.compile(r"\bO\s*<?[\w-]*>?\s*call\b", re.I), "O-word calls run subroutines Studio has not seen"),
    (re.compile(r"#\s*<?[\w-]+>?\s*=", re.I), "parameter assignment changes interpreter state"),
    (re.compile(r"\bM\s*0*6[1-6]\b", re.I), "M61-M66 change tool/IO state"),
)


def check_mdi(line: str) -> str:
    s = line.strip()
    if not s or "\n" in s or "\r" in s:
        raise LineRefused("one non-empty line at a time")
    if len(s) > 254:
        raise LineRefused("over 254 characters")
    if any(ord(c) < 0x20 or ord(c) > 0x7E for c in s):
        raise LineRefused("printable ASCII only")
    for rx, why in _REFUSE:
        if rx.search(re.sub(r"\(.*?\)|;.*$", "", s)):
            raise LineRefused(f"Studio does not send this to LinuxCNC: {why}")
    return s


# ---------------------------------------------------------------- the connection
class BridgeClient:
    """One authenticated connection to one studio-bridge, kept alive in a background thread:
    reconnects with back-off (0.5 s doubling to 10 s), re-subscribes, re-asks for its level, and
    survives LinuxCNC restarts (the bridge reports them as `machine` + a new epoch)."""

    def __init__(self, host: str, port: int, token: str, *, tls: bool = False, fingerprint: str | None = None,
                 level: str = "watch", rate_hz: float = 20.0, client: str = "Studio",
                 connect: Callable[..., Any] = wsock.connect, clock: Callable[[], float] = time.monotonic) -> None:
        if level not in LEVELS:
            raise ValueError(f"level must be one of {LEVELS}")
        self.host, self.port, self.token = host, int(port), token
        self.tls, self.fingerprint = tls, fingerprint
        self.want_level = level
        self.rate_hz = rate_hz
        self.client_name = client
        self._connect = connect
        self.clock = clock
        self.state = "idle"
        self.last_error = ""
        self.welcome: dict | None = None
        self.machine: dict | None = None
        self.level = "watch"
        self.ceiling: dict | None = None
        self.telemetry: dict | None = None
        self.t_frame = 0.0
        self.clock_offset_s: float | None = None
        self.errors: collections.deque = collections.deque(maxlen=500)
        self.ferror_buf: collections.deque = collections.deque(maxlen=FERROR_BUFFER)
        self.connects = 0
        self._level_seq = 0
        self._ws: Any = None
        self._ids = itertools.count(1)
        self._wait: dict[int, list] = {}
        self._cv = threading.Condition()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ---- lifecycle
    def start(self) -> "BridgeClient":
        if self._thread is None or not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, daemon=True, name=f"lcnc-{self.host}:{self.port}")
            self._thread.start()
        return self

    def close(self) -> None:
        self._stop.set()
        ws = self._ws
        if ws is not None:
            ws.close()
        if self._thread is not None:
            self._thread.join(2.0)
        self.state = "closed"

    def wait_up(self, timeout: float = 5.0) -> bool:
        end = time.monotonic() + timeout
        with self._cv:
            while self.state != "up" and time.monotonic() < end:
                if self.state in ("auth", "version"):
                    return False
                self._cv.wait(0.05)
            return self.state == "up"

    def wait_frame(self, after: float = 0.0, timeout: float = 3.0) -> dict | None:
        end = time.monotonic() + timeout
        with self._cv:
            while (self.telemetry is None or self.t_frame <= after) and time.monotonic() < end:
                self._cv.wait(0.05)
            return self.telemetry

    def _run(self) -> None:
        backoff = 0.5
        while not self._stop.is_set():
            self._set_state("connecting")
            try:
                self._ws = self._connect(self.host, self.port, tls=self.tls, fingerprint=self.fingerprint)
                self._hello()
                backoff = 0.5
                self._read()
            except Refused as exc:  # auth or version: retrying cannot help
                self.last_error = exc.message + (f" {exc.hint}" if exc.hint else "")
                self._set_state(exc.code)
                return
            except (OSError, ValueError, wsock.WSError) as exc:
                self.last_error = f"{type(exc).__name__}: {exc}"
            finally:
                if self._ws is not None:
                    self._ws.close()
                    self._ws = None
                self._fail_waiters()
            if self._stop.is_set():
                break
            self._set_state("down")
            self._stop.wait(backoff)
            backoff = min(backoff * 2, 10.0)

    def _set_state(self, s: str) -> None:
        with self._cv:
            self.state = s
            self._cv.notify_all()

    def _send(self, obj: dict) -> None:
        ws = self._ws
        if ws is None:
            raise LinuxCNCError(f"not connected to the bridge at {self.host}:{self.port} ({self.last_error or self.state})")
        ws.send(json.dumps(obj))

    def _hello(self) -> None:
        self._send({"type": "hello", "protocol": list(PROTOCOLS), "token": self.token, "client": self.client_name,
                    "level": self.want_level})
        msg = json.loads(self._ws.recv())
        if msg.get("type") == "error":
            code = msg.get("code", "error")
            raise Refused(msg.get("message", "refused"), code if code in ("auth", "version") else "down")
        if msg.get("type") != "welcome":
            raise ValueError(f"expected welcome, got {msg.get('type')!r}")
        self.welcome = msg
        self.machine = msg.get("machine")
        self.level, self.ceiling = msg["level"], msg.get("ceiling")
        self.connects += 1
        self._send({"type": "subscribe", "rate_hz": self.rate_hz})
        self._set_state("up")

    def _read(self) -> None:
        while not self._stop.is_set():
            msg = json.loads(self._ws.recv())
            t = msg.get("type")
            if t == "telemetry":
                self._on_frame(msg)
            elif t == "reply":
                with self._cv:
                    w = self._wait.get(msg.get("id"))
                    if w is not None:
                        w.append(msg)
                        self._cv.notify_all()
            elif t == "level":
                with self._cv:
                    self.level, self.ceiling = msg["level"], msg.get("ceiling")
                    if msg.get("reason") == "epoch":  # lowered by the bridge: do not ask for more on reconnect
                        self.want_level = msg["level"]
                    self._level_seq += 1
                    self._cv.notify_all()
            elif t == "machine":
                with self._cv:
                    self.machine, self.level = msg.get("machine"), msg.get("level", self.level)
                    self._cv.notify_all()

    def _on_frame(self, f: dict) -> None:
        now = self.clock()
        if f.get("wall"):
            self.clock_offset_s = round(time.time() - float(f["wall"]), 3)
        for e in f.get("errors") or []:
            self.errors.append(e)
        if f.get("joints"):
            self.ferror_buf.append((float(f["t"]), tuple(j["pos"] for j in f["joints"]),
                                    tuple(j["ferror"] for j in f["joints"])))
        with self._cv:
            self.telemetry, self.t_frame = f, now
            self.level = f.get("level", self.level)
            self._cv.notify_all()

    def _fail_waiters(self) -> None:
        with self._cv:
            for w in self._wait.values():
                w.append({"ok": False, "error": {"code": "linuxcnc_down", "message": "connection to the bridge lost"}})
            self._cv.notify_all()

    # ---- requests
    def request(self, op: str, args: dict | None = None, timeout: float = 10.0) -> dict:
        rid = next(self._ids)
        with self._cv:
            self._wait[rid] = []
        try:
            self._send({"type": "request", "id": rid, "op": op, "args": args or {}})
            end = time.monotonic() + timeout
            with self._cv:
                while not self._wait[rid] and time.monotonic() < end:
                    self._cv.wait(0.05)
                got = self._wait[rid]
            if not got:
                raise LinuxCNCError(f"the bridge did not answer {op} within {timeout:.0f} s")
            rep = got[0]
            if not rep.get("ok"):
                e = rep.get("error") or {}
                raise Refused(e.get("message", "refused"), e.get("code", "refused"), e.get("hint", ""))
            return rep["result"]
        finally:
            with self._cv:
                self._wait.pop(rid, None)

    def set_level(self, level: str, timeout: float = 3.0) -> str:
        if level not in LEVELS:
            raise ValueError(f"level must be one of {LEVELS}")
        self.want_level = level
        if self.state != "up":
            return self.level
        seq = self._level_seq
        self._send({"type": "level", "level": level})
        end = time.monotonic() + timeout
        with self._cv:
            while self._level_seq == seq and time.monotonic() < end:
                self._cv.wait(0.05)
        return self.level

    def ferror_series(self, seconds: float | None = None) -> tuple[list[float], list[tuple], list[tuple]]:
        rows = list(self.ferror_buf)
        if seconds is not None and rows:
            t_end = rows[-1][0]
            rows = [r for r in rows if r[0] >= t_end - seconds]
        return [r[0] for r in rows], [r[1] for r in rows], [r[2] for r in rows]

    def snapshot(self) -> dict:
        """JSON-able summary for the UI and the agent API (no token)."""
        age = None if self.telemetry is None else round(self.clock() - self.t_frame, 3)
        return {"host": self.host, "port": self.port, "tls": self.tls, "state": self.state,
                "last_error": self.last_error, "level": self.level, "want_level": self.want_level,
                "ceiling": self.ceiling, "bridge_version": (self.welcome or {}).get("bridge_version"),
                "protocol": (self.welcome or {}).get("protocol"), "clock_offset_s": self.clock_offset_s,
                "telemetry_age_s": age, "connects": self.connects}


# ---------------------------------------------------------------- the Controller
class LinuxCNCController(Controller):
    """controllers.base.Controller over a BridgeClient."""

    def __init__(self, client: BridgeClient, deployment: str | None = None) -> None:
        self.client = client
        m = client.machine or {}
        dep = deployment or (m.get("deployment") or {}).get("kind", "stock")
        if dep not in DEPLOYMENTS:
            raise LinuxCNCError(f"unknown deployment {dep!r}")
        self.deployment = DEPLOYMENTS[dep]

    @property
    def level(self) -> Level:
        return Level(LEVELS.index(self.client.level))

    @property
    def caps(self) -> Capabilities:  # type: ignore[override]
        from controllers.lcnc_profile import capabilities
        if not self.client.machine:
            raise LinuxCNCError("no machine description yet: is the bridge connected?")
        t = self.client.telemetry or {}
        hi = [j.get("ferror_high", 0.0) for j in t.get("joints", [])]
        return capabilities(self.client.machine, self.client.level, hi)

    def _frame(self, timeout: float) -> dict:
        f = self.client.telemetry
        if f is None:
            f = self.client.wait_frame(timeout=timeout)
        if f is None:
            raise LinuxCNCError(f"no telemetry from the bridge ({self.client.last_error or self.client.state})")
        return f

    def status(self, timeout: float = 2.0) -> StatusReport:
        f = self._frame(timeout)
        axes = tuple((self.client.machine or {}).get("axes", {}))
        st = f.get("state", "offline")
        fields = {"machine": st, "linuxcnc": f.get("linuxcnc", "down"), "epoch": str(f.get("epoch", 0))}
        if st == "offline":
            return StatusReport("Alarm", None, None, None, None, MappingProxyType(fields), json.dumps(f))
        pos = f["pos"]
        mpos = tuple(pos["act"][a] for a in axes)
        wpos = tuple(pos["work"][a] for a in axes)
        wco = tuple(round(pos["cmd"][a] - pos["work"][a], 6) for a in axes)
        ov = f["overrides"]
        sp = f.get("spindles") or [{}]
        fields.update({"Ov": f"{ov['feed'] * 100:.0f},{ov['rapid'] * 100:.0f},{sp[0].get('override', 1.0) * 100:.0f}",
                       "Ln": str(f["program"]["motion_line"]), "FS": f"{f['velocity'] * 60:.1f},{sp[0].get('speed_cmd_rpm', 0):.0f}",
                       "MCmd": ",".join(f"{pos['cmd'][a]:.4f}" for a in axes),
                       "FE": ",".join(f"{j['ferror']:.6f}" for j in f["joints"])})
        return StatusReport(STATE_MAP.get(st, "Idle"), None, mpos, wpos, wco, MappingProxyType(fields), json.dumps(f))

    # ---- commands (the bridge re-checks every one)
    def _epoch(self) -> int | None:
        f = self.client.telemetry
        return None if f is None else f.get("epoch")

    def _need(self, lvl: Level, what: str) -> None:
        if self.level < lvl:
            raise Refused(f"{what} needs integration level {lvl.wire}; this machine is at {self.client.level}",
                          "level", "raise it in Studio (and on the LinuxCNC computer: studio-bridge allow ...)")

    def send(self, line: str, timeout: float = 15.0) -> str:
        self._need(Level.FULL, "MDI")
        s = check_mdi(line)
        self.client.request("mdi", {"line": s, "units": "mm", "epoch": self._epoch(), "timeout": min(timeout, 30)},
                            timeout=timeout + 2)
        return "ok"

    def run_program(self, name: str, text: str | None = None, start_line: int = 0) -> dict:
        self._need(Level.FULL, "running a program")
        if text is not None:
            self.client.request("program.upload", {"name": name, "text": text}, timeout=30)
        return self.client.request("program.run", {"name": name, "start_line": int(start_line), "epoch": self._epoch()})

    def realtime(self, name: str) -> None:
        ops = {"feed_hold": ("hold", Level.OVERRIDE), "cycle_start": ("resume", Level.FULL),
               "reset": ("stop", Level.OVERRIDE), "stop": ("stop", Level.OVERRIDE),
               "jog_cancel": ("jog_stop", Level.OVERRIDE), "feed_100": ("feed_100", Level.OVERRIDE)}
        if name not in ops:
            raise LineRefused(f"linuxcnc has no realtime command {name!r}")
        op, lvl = ops[name]
        self._need(lvl, name)
        args = {"epoch": self._epoch()} if op == "resume" else {"source": "Studio"}
        self.client.request(op, args)

    def feed_override(self, fraction: float) -> None:
        self._need(Level.OVERRIDE, "feed override")
        d = self.deployment
        if self.level == Level.OVERRIDE and not d.override_lo <= fraction <= d.override_hi:
            raise Refused(f"feed override {fraction:.2f} outside {d.override_lo}..{d.override_hi}", "bounds")
        self.client.request("feed_override", {"value": float(fraction)})

    def reclaim(self) -> None:
        self.client.request("reclaim", {})

    @property
    def yielded(self) -> bool:
        return bool(((self.client.telemetry or {}).get("overrides") or {}).get("yielded"))

    def jog(self, axis: str, dist: float, feed_mm_min: float) -> None:
        self._need(Level.FULL, "jog")
        self.client.request("jog", {"axis": axis, "distance_mm": float(dist), "feed_mm_min": float(feed_mm_min),
                                    "epoch": self._epoch()})

    def home(self, joint: int = -1) -> None:
        self._need(Level.FULL, "home")
        self.client.request("home", {"joint": int(joint), "epoch": self._epoch()})

    def sample_ferror(self, seconds: float, rate_hz: float = 100.0) -> dict:
        """Read-only, any level: following error polled on the LinuxCNC computer (PROTOCOL.md `sample`)."""
        return self.client.request("sample", {"seconds": seconds, "rate_hz": rate_hz}, timeout=seconds + 10)

    def close(self) -> None:
        self.client.close()
