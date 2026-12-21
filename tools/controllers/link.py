"""FamilyLink: our own Grbl-family link for the new adapters (grblHAL, FluidNC, and Grbl 1.1
when not wrapping grbl.GrblLink). Every byte is logged; each guard below names the failure in
another project's tracker that it prevents.

What it does differently from grbl.GrblLink (which stays as it is, see proposed-patches.md):
  - parses any Grbl-family status (grblHAL "Alarm:11", WPos-only + cached WCO, N axes);
  - knows critical alarms: refuses every line until a reset instead of waiting 15 s for an
    "ok" that never comes, and does not mistake the silence for a dead controller;
  - resume waits for Hold:0 (a '~' during Hold:1 is dropped by Grbl 1.1, so the job stays held);
  - jog cancel re-sends 0x85 after a $J= that was still waiting for its ok (gnea/grbl#837);
  - stop = feed hold, wait for Hold:0, then reset: position kept, no ALARM:3 (gnea/grbl#1176, #810);
  - char-counting streaming with in-order error attribution (streaming.py).
"""
from __future__ import annotations

import json
import queue
import threading
import time
from pathlib import Path
from typing import Callable, Iterable

from controllers.base import (Capabilities, Controller, Incoming, LineRefused, StatusReport,
                              StatusTracker, classify, sanitize)
from controllers.codes import loses_position
from controllers.streaming import CharCounter, StreamResult


class ControllerError(RuntimeError):
    pass


class CriticalAlarm(ControllerError):
    """The controller is locked in a critical alarm: only a reset is acted on."""


class FamilyLink(Controller):
    def __init__(self, transport, caps: Capabilities, log_path: Path | None = None,
                 clock: Callable[[], float] = time.time) -> None:
        self.t, self.caps, self.clock = transport, caps, clock
        self.tracker = StatusTracker()
        self.status_report: StatusReport | None = None
        self.status_t = 0.0
        self.alarm: int | None = None
        self.critical = False
        self.position_lost = False
        self.messages: list[str] = []
        self.banners = 0
        self._resp: queue.Queue[Incoming] = queue.Queue()
        self._log = log_path.open("a") if log_path else None
        self._lock = threading.Lock()
        self._send_lock = threading.Lock()
        self.inflight: list[str] = []  # lines sent, not yet answered (oldest first)
        self._stop = threading.Event()
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

    # ------------------------------------------------------------ log + reader
    def _record(self, direction: str, data: str) -> None:
        if self._log is None:
            return
        with self._lock:
            if not self._log.closed:
                self._log.write(json.dumps({"t": self.clock(), "dir": direction, "data": data}) + "\n")
                self._log.flush()

    def _read_loop(self) -> None:
        while not self._stop.is_set():
            try:
                raw = self.t.readline()
            except Exception as exc:
                self._record("err", repr(exc))
                return
            if not raw:
                continue
            line = raw.decode(errors="replace").strip()
            if not line:
                continue
            self._record("rx", line)
            self._on_line(classify(line))

    def _on_line(self, inc: Incoming) -> None:
        if inc.kind == "status":
            rep = self.tracker.feed(inc.status)
            self.status_report, self.status_t = rep, self.clock()
            if rep.state == "Alarm" and rep.sub is not None and self.caps.family == "grblhal":
                self.alarm = rep.sub
        elif inc.kind in ("ok", "error"):
            self._resp.put(inc)
        elif inc.kind == "alarm":
            self.alarm = inc.code
            if inc.code in self.caps.critical_alarms:
                self.critical = True
            if loses_position(self.caps.family, inc.code):
                self.position_lost = True
            self.messages.append(inc.text)
        elif inc.kind == "banner":
            # a reset happened (ours or not): nothing sent before it will be answered
            self.banners += 1
            self.critical = False
            self.tracker.forget_offsets()
            with self._lock:
                stale = list(self.inflight)
                self.inflight.clear()
            for _ in stale:
                self._resp.put(Incoming("error", -1, "reset before reply"))
            self.messages.append(inc.text)
        else:
            if "Reset to continue" in inc.text:
                self.critical = True
            self.messages.append(inc.text)

    # ------------------------------------------------------------ Controller
    def realtime(self, name: str) -> None:
        b = self.caps.rt(name)
        self._record("tx_rt", name)
        self.t.write(b)

    def status(self, timeout: float = 2.0) -> StatusReport:
        if self.critical and not self.caps.status_in_critical_alarm:
            raise CriticalAlarm(f"ALARM:{self.alarm} locks {self.caps.family}: it answers nothing "
                                "but a reset (status included)")
        before = self.status_t
        self.realtime("status")
        end = time.time() + timeout
        while time.time() < end:
            if self.status_t > before and self.status_report is not None:
                return self.status_report
            time.sleep(0.005)
        raise ControllerError("no status reply")

    def send(self, line: str, timeout: float = 15.0) -> str:
        s = sanitize(line, self.caps)
        if self.critical:
            raise CriticalAlarm(f"ALARM:{self.alarm}: {self.describe_alarm(self.alarm or 0)}; "
                                "reset first (nothing else is answered)")
        up = s.upper()
        if self.alarm is not None and (not up.startswith("$") or up.startswith("$J=")):
            raise ControllerError(f"in alarm {self.alarm} ({self.describe_alarm(self.alarm)}); "
                                  f"refusing {s!r} until $X or $H")
        with self._send_lock:
            with self._lock:
                self.inflight.append(s)
            self._record("tx", s)
            self.t.write((s + "\n").encode())
            reply = self._await(timeout)
            with self._lock:
                if self.inflight and self.inflight[0] == s:
                    self.inflight.pop(0)
        if reply.kind == "error":
            raise ControllerError(f"{s!r} -> {reply.text}"
                                  + (f" ({self.describe_error(reply.code)})" if reply.code and reply.code > 0 else ""))
        if up == "$X" or up.startswith("$H"):
            self.alarm = None
            if up.startswith("$H"):
                self.position_lost = False  # $X unlocks; only homing finds the machine again
        return reply.text

    def _await(self, timeout: float) -> Incoming:
        end = time.time() + timeout
        while True:
            try:
                return self._resp.get(timeout=0.02)
            except queue.Empty:
                pass
            if self.critical:
                return Incoming("error", -2, f"critical alarm {self.alarm}: line not executed")
            r = self.status_report
            if r is not None and self.clock() - self.status_t < 1.0 and r.state in ("Run", "Jog", "Hold", "Home", "Tool"):
                end = time.time() + timeout  # planner full or held: the ok is coming
            if time.time() > end:
                raise ControllerError(f"no reply within {timeout}s")

    def close(self) -> None:
        self._stop.set()
        try:
            self.t.close()
        finally:
            self._reader.join(timeout=1)
            if self._log is not None:
                self._log.close()

    # ------------------------------------------------------------ verbs with their quirks
    def wait_state(self, ok: Iterable[str], timeout: float = 10.0, period: float = 0.02,
                   pred: Callable[[StatusReport], bool] | None = None) -> StatusReport:
        want = set(ok)
        end = time.time() + timeout
        while time.time() < end:
            r = self.status(timeout=1.0)
            if r.state in want and (pred is None or pred(r)):
                return r
            time.sleep(period)
        raise ControllerError(f"state not in {sorted(want)} within {timeout}s")

    def resume(self, timeout: float = 5.0) -> None:
        """'~' once the hold is complete. Sent during Hold:1 it is dropped (Grbl 1.1
        protocol: cycle start acts only on a completed hold) and the job stays held."""
        r = self.status()
        if r.state == "Hold" and r.sub == 1 and not self.caps.resume_in_hold_decel:
            self.wait_state(("Hold", "Idle"), timeout, pred=lambda s: s.state != "Hold" or s.sub == 0)
        self.realtime("cycle_start")

    def jog_cancel(self) -> None:
        """0x85, and again once any $J= still waiting for its ok has been answered: on
        firmware whose cancel does not flush the RX buffer that jog would run after the
        cancel (gnea/grbl#837, #423)."""
        super().jog_cancel()
        if self.caps.jog_cancel_flushes_rx:
            return
        with self._lock:
            pending = any(x.upper().startswith("$J=") for x in self.inflight)
        if pending:
            with self._send_lock:  # the sender has had its ok (or gave up) once this is free
                pass
            self.realtime("jog_cancel")

    def stop(self, decel_timeout: float = 5.0) -> bool:
        """Feed hold, wait until the hold is complete (Hold:0) or the machine is Idle, then
        reset. True: the reset came with the machine still, so position was kept. A reset
        while still decelerating raises ALARM:3 and loses position: what a fixed 0.3-0.5 s
        wait did in gnea/grbl#1176 and #810."""
        self.realtime("feed_hold")
        still = True
        try:
            self.wait_state(("Hold", "Idle", "Alarm"), decel_timeout,
                            pred=lambda s: s.state != "Hold" or s.sub == 0)
        except (ControllerError, CriticalAlarm):
            still = False
        self.realtime("reset")
        return still

    def stream(self, lines: list[str], timeout: float = 60.0) -> StreamResult:
        """Char-counting streaming (interface.md "character counting"): keep the RX buffer as
        full as allowed, attribute each ok/error to the oldest unanswered line. Stops sending
        at the first error; reports which later lines were already in the controller (Grbl
        executes them anyway)."""
        cc = CharCounter(self.caps.rx_buffer_bytes)
        clean = [sanitize(x, self.caps) for x in lines]
        sent = 0
        end = time.time() + timeout
        while cc.outstanding or sent < len(clean):
            if self.critical:
                return cc.result(clean, sent, f"critical alarm {self.alarm}")
            if cc.error is None and sent < len(clean) and cc.fits(clean[sent]):
                cc.push(clean[sent])
                self._record("tx", clean[sent])
                self.t.write((clean[sent] + "\n").encode())
                sent += 1
                continue
            try:
                inc = self._resp.get(timeout=0.02)
            except queue.Empty:
                if time.time() > end:
                    return cc.result(clean, sent, "timeout")
                continue
            end = time.time() + timeout
            cc.answer(inc)
            if cc.error is not None and not cc.outstanding:
                break
        return cc.result(clean, sent, None)


def make_caps(base: Capabilities, **kw) -> Capabilities:
    return base.with_(**kw)


__all__ = ["FamilyLink", "ControllerError", "CriticalAlarm", "LineRefused"]
