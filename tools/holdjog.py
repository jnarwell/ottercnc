"""Hold-to-jog: the axis moves at the chosen speed while a button is held, and stops when
it is let go.

Grbl 1.1 jog commands ($J=) are used because they can be cancelled cleanly: the
jog-cancel byte (0x85) decelerates, flushes what is queued and leaves the controller
Idle with its position intact (a feed hold + reset would lose position).

Safety: the page must keep saying "still held" (a heartbeat every ~0.1 s). Motion is
queued at most LOOKAHEAD_S ahead, so if the page, browser or network goes quiet the
axis stops within HEARTBEAT_S + LOOKAHEAD_S (plus the controller's deceleration). The jog
policy's caps (excursion, step, feed) and the watchdog (motion outside the queued path) still
apply; STOP still works.

Feed caps (svc.hold_feed_cap): homed, the machine's speed limits (speeds.py: the controller's
$110-$112, or a lower session limit); un-homed, the old 1000 mm/min (Z 300).
"""
from __future__ import annotations

import math
import threading
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from service import MachineService

HEARTBEAT_S = 0.35  # no "still held" for this long = released
LOOKAHEAD_S = 0.25  # at most this much motion queued ahead of the axis
TICK_S = 0.05
# The last SLOW_ZONE_MM before a limit (homed box edge, keep-out zone, excursion cap) go at no more
# than SLOW_FEED, so a held key never runs into the edge at full speed; the jog stops at the edge.
# Z down also slows from SLOW_ZONE_MM above the work-zero top (the stock) and stays slow below it.
SLOW_ZONE_MM = {"X": 5.0, "Y": 5.0, "Z": 3.0}
SLOW_FEED = {"X": 300.0, "Y": 300.0, "Z": 150.0}


def floor_steps(axis: str, dist: float) -> float:
    """`dist` rounded DOWN to whole motor steps (never past a limit); 0 if negative."""
    from service import STEP_MM
    q = STEP_MM[axis]
    return round(max(0, math.floor(dist / q + 1e-9)) * q, 4)


class HoldJog:
    def __init__(self, svc: "MachineService") -> None:
        self.svc = svc
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._beat = 0.0
        self._release = threading.Event()
        self.key: tuple[str, int, float] | None = None
        self.last_error: str | None = None
        self.feed_now: float | None = None  # the feed of the last chunk sent (slower near a limit)
        self.at_limit: str | None = None  # "X+" etc. once the held jog has reached a limit

    def status(self) -> dict | None:
        t = self._thread
        if t is None or not t.is_alive() or self.key is None:
            return None
        a, sign, feed = self.key
        return {"axis": a, "dir": sign, "feed": feed, "feed_now": self.feed_now, "at_limit": self.at_limit,
                "slow_zone_mm": SLOW_ZONE_MM[a]}

    def hold(self, axis: str, sign: int, feed: float) -> None:
        """Start, or keep going (heartbeat). Raises if the machine is busy or the request is bad."""
        axis = axis.upper()
        if axis not in ("X", "Y", "Z") or sign not in (1, -1):
            raise ValueError(f"bad hold-jog {axis!r} {sign!r}")
        cap = self.svc.hold_feed_cap(axis)  # refuses if the speed limits are unknown
        if not 0 < feed <= cap:
            raise ValueError(f"hold-jog feed {feed:g} mm/min outside 0..{cap:g} for {axis}")
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                if self.key == (axis, sign, feed):
                    self._beat = time.time()
                return  # a different button while one is held: ignored until release
            self.svc._begin(f"hold-jog {axis}{'+' if sign > 0 else '-'} F{feed:g}")
            self.key, self._beat = (axis, sign, feed), time.time()
            self._release.clear()
            self.last_error = None
            self._thread = threading.Thread(target=self._run, args=(axis, sign, feed), daemon=True)
            self._thread.start()

    def release(self) -> None:
        self._release.set()

    def wait(self, timeout: float = 10.0) -> None:
        t = self._thread
        if t is not None:
            t.join(timeout)

    def _held(self) -> bool:
        return not self._release.is_set() and time.time() - self._beat < HEARTBEAT_S

    def _run(self, axis: str, sign: int, feed: float) -> None:
        from service import JOG_LIMITS, STEP_MM, snap
        svc, i = self.svc, "XYZ".index(axis)
        sent, link = 0.0, None
        self.feed_now, self.at_limit = None, None
        try:
            link = svc._need_link()
            link.policy = svc.jog_policy
            start = link.poll().mpos
            wd = svc.wd
            room = svc.jog_room(start)[axis][0 if sign < 0 else 1]  # to the box edge / excursion cap
            slow, zone = min(feed, SLOW_FEED[axis]), SLOW_ZONE_MM[axis]
            # full speed only until `fast` mm from the start: the slow zone before the edge, and
            # for Z down also before the work-zero top
            fast = room - zone
            wz = svc.work_zero.get("Z") if axis == "Z" and sign < 0 else None
            if wz is not None:
                fast = min(fast, start[i] - (wz + zone))
            waypoints: list[tuple[float, float, float]] = []
            while self._held():
                left = room - sent
                f = feed if fast - sent >= STEP_MM[axis] else slow
                # >= 1 step, <= the jog policy's step cap (at 10000 mm/min two ticks are 16.7 mm)
                chunk = min(max(abs(snap(axis, f / 60.0 * 2 * TICK_S)), STEP_MM[axis]),
                            snap(axis, JOG_LIMITS.max_step_mm))
                if f == feed and sent + chunk > fast:  # full speed only up to the slow zone
                    chunk = max(STEP_MM[axis], floor_steps(axis, fast - sent))
                chunk = min(chunk, floor_steps(axis, left))  # never past the edge
                if chunk < STEP_MM[axis] - 1e-9:
                    if self.at_limit is None:
                        self.at_limit = f"{axis}{'+' if sign > 0 else '-'}"
                        svc.note(f"hold-jog {self.at_limit}: at the limit ({room:.3f} mm from the start)")
                    time.sleep(TICK_S)
                    continue
                pos = link.status.mpos if link.status else start
                ahead = f / 60.0 * LOOKAHEAD_S
                if sent - abs(pos[i] - start[i]) < ahead:
                    target = list(start)
                    target[i] = start[i] + sign * (sent + chunk)
                    waypoints.append(tuple(target))
                    if wd is not None:
                        wd.begin_path(waypoints, start=start)  # the whole queued path, from start
                    link.send(f"$J=G91 G21 {axis}{sign * chunk:.4f} F{f:g}", track=False)
                    sent += chunk
                    self.feed_now = f
                time.sleep(TICK_S)
        except Exception as exc:  # refused (excursion cap), STOP, port error: stop jogging
            self.last_error = str(exc)
            svc.note(f"hold-jog stopped: {exc}")
        finally:
            try:
                if link is not None and sent > 0:
                    link.realtime("jog_cancel")
                    s = link.wait_idle(timeout=10.0)
                    moved = s.mpos[i] - start[i]
                    pol = svc.jog_policy  # credit back what was queued but never travelled
                    pol.offset = {**pol.offset, axis: pol.offset[axis] - (sign * sent - moved)}
                    svc.note(f"hold-jog {axis}{moved:+.3f} mm at F{feed:g} -> MPos {s.mpos}")
            except Exception as exc:
                self.last_error = self.last_error or str(exc)
                svc.note(f"hold-jog: could not confirm the stop: {exc}")
            svc._end()
