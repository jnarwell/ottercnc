"""Grbl 1.1 link: one line at a time, wait for ok, every byte logged.

Every non-realtime line goes through Policy.check first. Realtime bytes are
limited to status (?), feed hold (!), resume (~) and soft reset (0x18).
"""
from __future__ import annotations

import json
import os
import queue
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from policy import Policy

REALTIME = {"?": b"?", "!": b"!", "~": b"~", "reset": b"\x18",
            "jog_cancel": b"\x85",  # Grbl 1.1: decelerate, flush jogs, stay Idle, keep position
            # Grbl 1.1 feed override (10..200 %): takes effect on the motion already planned
            "feed_100": b"\x90", "feed_plus10": b"\x91", "feed_minus10": b"\x92",
            "feed_plus1": b"\x93", "feed_minus1": b"\x94"}
OVERRIDE_BYTES = tuple(REALTIME[k] for k in ("feed_100", "feed_plus10", "feed_minus10",
                                             "feed_plus1", "feed_minus1"))
# substate: Hold:0/1, Door:0-3, and grblHAL's Alarm:<code> (e.g. Alarm:11 homing required).
# MPos, or WPos when $10=0 (MPos = WPos + the last WCO the controller reported).
STATUS = re.compile(r"^<([A-Za-z]+)(?::\d+)?\|(MPos|WPos):(-?[\d.]+),(-?[\d.]+),(-?[\d.]+)")
WCO = re.compile(r"\|WCO:(-?[\d.]+),(-?[\d.]+),(-?[\d.]+)")
CRITICAL_ALARMS = ("ALARM:1", "ALARM:2")  # hard/soft limit: Grbl 1.1 answers nothing until a reset
CRITICAL_MSG = "[MSG:Reset to continue]"
STOP_WAIT_S = 1.0  # stop_now: longest wait for the hold to finish decelerating before the reset
RESET_ECHO_S = 3.0  # a banner this soon after our own reset is its answer
STOP_QUERY_S = 0.3  # stop_now: a controller silent this long after a query is reset at once


class Transport(Protocol):
    def write(self, data: bytes) -> None: ...
    def readline(self) -> bytes: ...
    def close(self) -> None: ...


@dataclass(frozen=True)
class Status:
    state: str
    mpos: tuple[float, float, float]
    raw: str
    t: float


class GrblError(RuntimeError):
    pass


class GrblLink:
    def __init__(self, transport: Transport, log_path: Path, policy: Policy) -> None:
        self.t = transport
        self.policy = policy
        self.log_path = log_path
        log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log = log_path.open("a")
        self._resp: queue.Queue[str] = queue.Queue()
        self._lock = threading.Lock()
        self.status: Status | None = None
        self.messages: list[str] = []
        self.alarm: str | None = None
        self.restarted: str | None = None  # a banner nobody asked for: power blip, reset button, brownout
        self._reset_t = 0.0  # when we last sent a reset (its banner is expected)
        self.critical: str | None = None  # ALARM:1/2: only a soft reset is answered (gnea/grbl#224)
        self._wco: tuple[float, float, float] | None = None  # $10=0: MPos = WPos + WCO
        self.hazards: list = []  # prior_art.modal.Hazard list from the connect gate ($G / $$)
        self.last_tx_t = 0.0  # when the last line went out (a status older than this is stale)
        self.watchdog = None  # safety.Watchdog sets itself here
        # the last stop_now: how its wait ended and where the machine was (stoprec.py classifies it)
        self.last_stop: dict | None = None
        self.on_stop = None  # called (on the stopping thread) with last_stop once the reset is sent
        self._stop = threading.Event()
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

    def _record(self, direction: str, data: str) -> None:
        with self._lock:
            if self._log.closed:  # after close: nothing left to record to
                return
            self._log.write(json.dumps({"t": time.time(), "dir": direction, "data": data}) + "\n")
            self._log.flush()

    def _read_loop(self) -> None:
        while not self._stop.is_set():
            try:
                raw = self.t.readline()
            except Exception as exc:  # port gone: record it and stop reading
                self._record("err", repr(exc))
                return
            if not raw:
                continue
            line = raw.decode(errors="replace").strip()
            if not line:
                continue
            self._record("rx", line)
            if line.startswith("<"):
                m = STATUS.match(line)
                w = WCO.search(line)
                if w:
                    self._wco = (float(w.group(1)), float(w.group(2)), float(w.group(3)))
                pos = None
                if m:
                    pos = (float(m.group(3)), float(m.group(4)), float(m.group(5)))
                    if m.group(2) == "WPos":  # unknown until a WCO arrives: never passed off as MPos
                        pos = None if self._wco is None else tuple(p + o for p, o in zip(pos, self._wco))
                if pos is not None:
                    self.status = Status(m.group(1), pos, line, time.time())
                    if m.group(1) == "Alarm" and self.alarm is None:
                        self.alarm = "Alarm state"
            elif line == "ok" or line.startswith("error:"):
                self._resp.put(line)
            else:
                if line.startswith("ALARM:"):
                    self.alarm = line
                if line in CRITICAL_ALARMS or line == CRITICAL_MSG:
                    self.critical = self.critical or line
                if line.startswith("Grbl "):  # banner: the reset happened, the lock and offsets are gone
                    self.critical, self._wco = None, None
                    if time.time() - self._reset_t > RESET_ECHO_S:
                        self.restarted = line
                self.messages.append(line)

    def realtime(self, key: str) -> None:
        self._record("tx_rt", key)
        if key == "reset":
            self._reset_t = time.time()
        self.t.write(REALTIME[key])

    def send(self, line: str, timeout: float = 15.0, track: bool = True, busy_ok: bool = False) -> str:
        """Check against policy, send, and wait for ok. Raises on error or refusal.
        track=False: the caller has already told the watchdog the whole path.
        busy_ok=True (streaming): Grbl holds back the ok while its planner is full, so the
        wait is only overdue after `timeout` s with the machine NOT visibly running or held."""
        wd = self.watchdog
        if wd is not None and wd.tripped:
            from safety import SafetyAbort
            raise SafetyAbort(f"watchdog tripped ({wd.tripped}); nothing more is sent")
        if wd is not None and self.restarted:  # the watchdog is about to trip on it
            raise GrblError(f"the controller restarted; refusing {line!r}")
        before = dict(self.policy.offset)
        self.policy.check(line)
        delta = {k: self.policy.offset[k] - before[k] for k in before}
        if track and wd is not None and any(abs(v) > 0 for v in delta.values()):
            try:
                wd.begin_move(delta)  # refuses a move that would leave the allowed region
            except Exception:
                self.policy.offset = before  # it was never sent
                raise
        if self.critical:
            raise GrblError(f"controller in alarm, locked by {self.critical} (limit): it answers nothing "
                            f"until a soft reset; refusing {line!r}")
        if self.alarm and line.strip().upper() not in ("$X", "$H", "$I", "$G", "$$", "$#"):
            raise GrblError(f"controller in alarm ({self.alarm}); refusing {line!r}")
        while not self._resp.empty():
            self._resp.get_nowait()
        self._record("tx", line)
        self.last_tx_t = time.time()
        self.t.write((line.strip() + "\n").encode())
        reply = self._await_ok(line, timeout, busy_ok)
        if reply != "ok":
            raise GrblError(f"{line!r} -> {reply}")
        if line.strip().upper() in ("$X", "$H"):
            self.alarm = None
        return reply

    def _await_ok(self, line: str, timeout: float, busy_ok: bool) -> str:
        """The reply to `line`. A watchdog trip while waiting ends the wait at once (after a
        soft reset Grbl never answers the line)."""
        deadline = time.time() + timeout
        while True:
            try:
                return self._resp.get(timeout=0.05)
            except queue.Empty:
                pass
            wd = self.watchdog
            if wd is not None and wd.tripped:
                from safety import SafetyAbort
                raise SafetyAbort(f"watchdog tripped ({wd.tripped}) while waiting for ok to {line!r}")
            now = time.time()
            s = self.status
            if busy_ok and s is not None and now - s.t < 1.0 and s.state not in ("Idle", "Alarm"):
                deadline = now + timeout  # planner full (Run) or feed hold: the ok is coming
            if now > deadline:
                raise GrblError(f"no reply to {line!r} within {timeout}s")

    def poll(self, timeout: float = 2.0) -> Status:
        before = self.status.t if self.status else 0.0
        asked = False
        end = time.time() + timeout
        while time.time() < end:
            if self.status and self.status.t > before:
                return self.status
            # ask ourselves unless the watchdog is polling, checked on every pass: a watchdog
            # that trips while we wait stops polling, and its next query never comes
            if not asked and (self.watchdog is None or not self.watchdog.is_alive()):
                self.realtime("?")
                asked = True
            time.sleep(0.02)
        raise GrblError("no status reply")

    idle_period = 0.1  # wait_idle's poll interval; tests on FakeGrbl (instant moves) set it lower

    def wait_idle(self, timeout: float = 30.0, period: float | None = None) -> Status:
        """Poll until Idle with the same position on two consecutive reports."""
        period = self.idle_period if period is None else period
        end, last = time.time() + timeout, None
        while time.time() < end:
            s = self.poll()
            if s.state == "Alarm":
                raise GrblError(f"alarm while waiting: {s.raw}")
            if s.state == "Idle" and last is not None and last.mpos == s.mpos:
                if self.watchdog is not None:
                    self.watchdog.end_move(s.mpos)
                return s
            last = s if s.state == "Idle" else None
            time.sleep(period)
        raise GrblError("machine did not settle to Idle")

    def stop_now(self, max_wait: float = STOP_WAIT_S) -> str:
        """Feed hold, wait until the deceleration is over (Hold:0 / Idle / Alarm), then soft reset.
        A reset during the deceleration is ALARM:3 and lost position (gnea/grbl#413, #1176); a fixed
        0.3 s was too short from max rate (10000 mm/min at 500 mm/s^2 stops in 0.33 s). Waits at most
        max_wait; a controller that does not answer a query within STOP_QUERY_S, or a critical alarm
        (already stopped, answers nothing), is reset at once. Runs on the watchdog thread (trip), so
        it asks for status itself and reads self.status rather than calling poll().
        Returns how the wait ended: "decelerated" (Hold:0), "idle", "alarm" (already stopped),
        "critical" (limit alarm: reset at once), "silent" (no reply: reset at once) or "timeout"
        (still decelerating after max_wait: reset anyway, position may be lost)."""
        t0, before, n_msgs = time.time(), self.status, len(self.messages)
        self.realtime("!")
        end = time.time() + max_wait
        outcome, seen = ("critical" if self.critical else "timeout"), None
        restarted, self.restarted = self.restarted, None
        while not self.critical and time.time() < end:
            asked = time.time()
            self.realtime("?")
            s = None
            while time.time() - asked < STOP_QUERY_S:
                s = self.status
                if s is not None and s.t >= asked:
                    break
                s = None
                time.sleep(0.01)
            if s is None:
                outcome = "silent"
                break  # silent: nothing to wait for
            seen = s
            if s.raw.startswith("<Hold:0") or s.state in ("Idle", "Alarm"):
                outcome = "decelerated" if s.raw.startswith("<Hold:0") else s.state.lower()
                break
            time.sleep(0.02)
        self.realtime("reset")
        outcome = "restarted" if restarted else outcome  # its position means nothing now
        # bookkeeping only (the stop above is unchanged): how the wait ended, and the last position
        # the controller reported before the reset, for the stop record (stoprec.py)
        last = seen or before
        self.last_stop = {"t": t0, "t_reset": time.time(), "outcome": outcome, "n_msgs": n_msgs,
                          "state": None if last is None else last.state,
                          "raw": None if last is None else last.raw,
                          "mpos": None if last is None else tuple(last.mpos),
                          "before_raw": None if before is None else before.raw}
        cb = self.on_stop
        if cb is not None:
            try:
                cb(dict(self.last_stop))
            except Exception as exc:  # a record must never get in the way of a stop
                self._record("err", f"on_stop failed: {exc!r}")
        return outcome

    def close(self) -> None:
        self._stop.set()
        self.t.close()
        self._reader.join(timeout=1)
        self._log.close()


class SerialTransport:
    def __init__(self, port: str, baud: int = 115200) -> None:
        import serial

        s = serial.Serial()
        s.port, s.baudrate, s.timeout = port, baud, 0.1
        if os.name == "posix":
            s.exclusive = True  # flock; Windows opens a COM port exclusively by itself
        s.open()  # 115200 8N1, no flow control, DTR/RTS left as the OS opens them
        self.s = s
        self._keep_dtr_on_close()

    def _keep_dtr_on_close(self) -> None:
        """Clear HUPCL so closing the port does not drop DTR. With DTR left high,
        the next open has no DTR edge and the board does not reset (and twitch).
        POSIX only: Windows has no termios, and its driver drops DTR on close, so there the
        board resets on every reopen (homing and work zero are cleared on connect anyway)."""
        if os.name != "posix":
            return
        try:
            import termios
        except ImportError:
            return

        attrs = termios.tcgetattr(self.s.fd)
        attrs[2] &= ~termios.HUPCL
        termios.tcsetattr(self.s.fd, termios.TCSANOW, attrs)

    def pulse_reset(self) -> None:
        """Carbide Motion's sequence: DTR low, 100 ms, DTR high (left high)."""
        self.s.dtr = False
        time.sleep(0.1)
        self.s.dtr = True

    def write(self, data: bytes) -> None:
        self.s.write(data)

    def readline(self) -> bytes:
        return self.s.readline()

    def close(self) -> None:
        self.s.close()


# FakeGrbl's $$ answer unless told otherwise. Steps/mm, max rate (mm/min) and acceleration (mm/s^2) are
# the Shapeoko 4 XL's own (the 2026-12-13 dump). Travel ($130-$132, mm) is NOT the controller's: it is
# Carbide Motion's profile for that machine (865 / 456 / 95, 2026-12-17); the dump says 845 / 850 / 95.
SHAPEOKO_SETTINGS = {100: 40.0, 101: 40.0, 102: 200.0, 110: 10000.0, 111: 10000.0, 112: 1000.0,
                     120: 500.0, 121: 500.0, 122: 270.0, 130: 865.0, 131: 456.0, 132: 95.0}


class FakeGrbl:
    """Minimal Grbl 1.1 stand-in for tests: relative G1, queries ($$ included), alarm, status.
    settings: what $$ reports ({} = nothing but ok; "error" = error:3)."""

    def __init__(self, alarm: bool = False, banner: bool = True, hung: bool = False,
                 drift_mm: float = 0.0, garbage: bool = False, settings=None) -> None:
        self.hung, self.drift_mm, self.garbage = hung, drift_mm, garbage
        self.settings = dict(SHAPEOKO_SETTINGS) if settings is None else settings
        self.pulses = 0
        self.out: queue.Queue[bytes] = queue.Queue()
        self.pos = [0.0, 0.0, 0.0]
        self.gc = [0.0, 0.0, 0.0]  # Grbl's target in mm (pos is whole steps)
        self.state = "Alarm" if alarm else "Idle"
        self.run_polls = 0
        self.received: list[str] = []
        self.closed = False
        if banner:
            self.out.put(b"Grbl 1.1f ['$' for help]\r\n")
        if alarm:
            self.out.put(b"[MSG:'$H'|'$X' to unlock]\r\n")

    def pulse_reset(self) -> None:
        self.pulses += 1

    def _boot(self) -> None:
        if self.hung:
            return
        if self.garbage:
            self.out.put(b"x8x8x8888888888x8x8\r\n")
        self.state = "Alarm"
        self.out.put(b"Grbl 1.1f ['$' for help]\r\n")
        self.out.put(b"[MSG:'$H'|'$X' to unlock]\r\n")

    def _status(self) -> bytes:
        self.pos[1] += self.drift_mm
        state = "Run" if self.run_polls > 0 else self.state
        self.run_polls = max(0, self.run_polls - 1)
        x, y, z = self.pos
        return f"<{state}|MPos:{x:.3f},{y:.3f},{z:.3f}|FS:0,0>\r\n".encode()

    def write(self, data: bytes) -> None:
        if data in (b"?", b"!", b"~", b"\x18", b"\x85") + OVERRIDE_BYTES:
            self.received.append(data.decode("latin-1"))
            if self.hung:
                return
            if data == b"\x18":
                self._boot()
            if data == b"?":
                self.out.put(self._status())
            return
        line = data.decode().strip().upper()
        self.received.append(line)
        if self.hung:
            return
        if line == "$$":  # read-only settings report; Grbl answers it in Alarm too
            self._report_settings()
            return
        if line in ("$X", "$H"):
            if line == "$H":  # Grbl 1.1 homing toward +: machine position = -pull-off
                self.pos, self.gc = [-3.0, -3.0, -3.0], [-3.0, -3.0, -3.0]
            self.state = "Idle"
            self.out.put(b"ok\r\n")
        elif self.state == "Alarm":
            self.out.put(b"error:9\r\n")
        elif line.startswith(("G53 G21 G1", "G53 G21 G94 G1")):  # absolute machine coordinates (job lines)
            for axis, val in re.findall(r"([XYZ])(-?[\d.]+)", line):
                i, spm = "XYZ".index(axis), (40.0, 40.0, 200.0)["XYZ".index(axis)]
                self.gc[i] = float(val)
                self.pos[i] = round(self.gc[i] * spm) / spm
            self.run_polls = 2
            self.out.put(b"ok\r\n")
        elif line.startswith(("G91 G21 G1", "G91 G21 G94 G1", "$J=G91 G21")):
            for axis, val in re.findall(r"([XYZ])(-?[\d.]+)", line):
                # like Grbl: the target is kept in mm, the motors move whole steps
                i, spm = "XYZ".index(axis), (40.0, 40.0, 200.0)["XYZ".index(axis)]
                old_gc = self.gc[i]
                self.gc[i] += float(val)
                self.pos[i] += (round(self.gc[i] * spm) - round(old_gc * spm)) / spm
            self.run_polls = 2
            self.out.put(b"ok\r\n")
        elif line.startswith("$") or line.startswith("G4"):
            self.out.put(b"ok\r\n")
        else:
            self.out.put(b"error:20\r\n")

    def _report_settings(self) -> None:
        if self.settings == "error":
            self.out.put(b"error:3\r\n")
            return
        for k in sorted(self.settings):
            self.out.put(f"${k}={self.settings[k]:.3f}\r\n".encode())
        self.out.put(b"ok\r\n")

    def readline(self) -> bytes:
        try:
            return self.out.get(timeout=0.05)
        except queue.Empty:
            return b""

    def close(self) -> None:
        self.closed = True
