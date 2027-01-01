"""Connect gate and motion watchdog for GrblLink.

connect_gate: Carbide Motion's own open sequence (DTR low 100 ms -> high, then
soft reset 0x18, wait 1 s), then insist on a clean banner and a controller that
answers status with a position that is not changing. Anything else aborts.

Watchdog: polls status every `period` s for the whole session. Trips (feed hold
+ soft reset, all further sends refused) on: position change with nothing
commanded, position outside the commanded segment, or status replies stopping.
A controller that has stopped answering cannot be stopped over serial: the trip
message says to cut power.
"""
from __future__ import annotations

import re
import threading
import time

from grbl import GrblLink, Status

KNOWN = re.compile(r"^(Grbl \d|\[MSG:|\[VER:|\[OPT:|\[GC:|\[HLP:|\[PRB:|\[G\d|ALARM:|ok$|error:|<)")
CUT_POWER = "CUT POWER at the machine if anything is moving"


class SafetyAbort(RuntimeError):
    pass


SIM_NOTE = "This is the simulator: nothing real is moving"
SIM_BANNER = re.compile(r"^GrblHAL \d")   # taken as a banner from the simulator only: letting a real board that
# says it through this gate is Jamie's decision (asked 2026-12-28)


def _fail(link: GrblLink, why: str, simulated: bool = False) -> None:
    try:
        link.stop_now()
    except Exception as exc:  # port may be gone; the message below still stands
        link._record("err", f"stop_now failed: {exc!r}")
    # a real controller always gets the power warning; only a simulated one (its transport says so) does not
    raise SafetyAbort(f"{why}. {SIM_NOTE if simulated else CUT_POWER}.")


def _banner_index(link: GrblLink, simulated: bool = False) -> int | None:
    return next((i for i, m in enumerate(link.messages)
                 if m.startswith("Grbl ") or (simulated and SIM_BANNER.match(m))), None)


def connect_gate(link: GrblLink, transport, mode: str = "attach", boot_s: float = 3.0,
                 polls: int = 3) -> Status:
    """Prove the controller is running Grbl, answering, and still.

    attach: no reset of our own. If the open itself reset the board, its boot
            output and banner arrive within boot_s; otherwise Grbl was already running.
    reset:  Carbide Motion's sequence (DTR pulse + 0x18) first. The board twitches
            its motors while it boots, so this is not the default.
    Output before the banner is boot noise (logged). Output after it must be Grbl's.
    A board still booting after boot_s is the Run 2 failure: abort.
    """
    sim = getattr(transport, "simulated", False) is True
    if mode == "reset":
        link._record("note", "gate: DTR pulse + 0x18 (Carbide Motion sequence)")
        transport.pulse_reset()
        link.realtime("reset")
    else:
        link._record("note", "gate: attach (no reset)")
    end = time.time() + boot_s
    while time.time() < end:
        if _banner_index(link, sim) is not None:
            time.sleep(0.2)
            break
        time.sleep(0.05)
    b = _banner_index(link, sim)
    if b is None and (link.messages or mode == "reset"):
        _fail(link, f"controller still booting after {boot_s:.0f} s (no Grbl banner)", sim)
    seen: list[Status] = []
    for _ in range(polls):
        try:
            seen.append(link.poll(timeout=1.0))
        except Exception:
            _fail(link, "controller did not answer a status query", sim)
        time.sleep(0.2)
    after = link.messages[(b + 1):] if b is not None else link.messages
    odd = [m for m in after if not KNOWN.match(m) and not (sim and SIM_BANNER.match(m))]
    if odd:
        _fail(link, f"unexpected output from controller: {odd[0][:40]!r}", sim)
    if any(s.state not in ("Alarm", "Idle") for s in seen):
        _fail(link, f"controller state {seen[-1].state} at connect: it is moving", sim)
    if len({s.mpos for s in seen}) != 1:
        _fail(link, "position changed during connect: machine is moving", sim)
    controller_state(link)
    return seen[-1]


def controller_state(link: GrblLink) -> list:
    """The controller's parser state ($G) and settings ($$), read-only, checked against our line
    shapes (prior_art.modal.hazards). Refuses the connection on a "block" hazard: $13=1 reports
    positions in inches (CNCjs #206), $10 without bit 0 reports no MPos. Nothing is moving (the
    polls just proved it), so a plain refusal, no stop. "fix" hazards (G93, an override left on)
    are noted: every line we send restates G21/G94 and a run resets the override first.
    Sets link.hazards for the page (Machine section)."""
    from prior_art import modal
    gc = settings = None
    try:
        start = len(link.messages)
        link.send("$G", timeout=3.0)
        gc = next((modal.parse_gc(m) for m in link.messages[start:] if m.startswith("[GC:")), None)
    except Exception as exc:  # not every controller answers $G: no parser state, no hazard from it
        link._record("note", f"gate: $G not read ({exc})")
    try:
        start = len(link.messages)
        link.send("$$", timeout=3.0)
        lines = list(link.messages[start:])
        link.settings_lines = lines  # speeds.resolve reads these instead of a second $$
        settings = modal.parse_settings(lines)
    except Exception as exc:  # speeds.resolve says what that means for the speed limits
        link._record("note", f"gate: $$ not read ({exc})")
    hz = modal.hazards(gc, settings or None)
    link.hazards = hz
    for h in hz:
        link._record("note", f"gate: {h.severity} {h.code}: {h.text}")
    block = [h for h in hz if h.severity == "block"]
    if block:
        raise SafetyAbort(f"refused at connect: {block[0].text}")
    return hz


SEGMENT_STEP_MM = 0.025  # one X/Y step: Grbl rounds every target to the step grid
STALL_TICK_S = 0.1  # a 20 ms wait that took longer than this was this computer stalling, not the controller
STALL_MAX_S = 8.0   # but never wait longer than this for one reply, stalled or not
SETTLE_WAIT_S = 2.0  # a relative move waits this long for the machine to be still before it starts


def settled_position(link: GrblLink, timeout: float = SETTLE_WAIT_S,
                     moving_is_final: bool = False) -> tuple[float, float, float] | None:
    """Where the controller says the machine is now: two consecutive Idle reports at the same
    MPos, both received after this call (as wait_idle). None if it is not still within
    `timeout` s, or (moving_is_final) as soon as a fresh report shows it moving. Never a report
    from before the call: the last one may predate a move that was just sent."""
    after = time.time()
    end, last = after + timeout, None
    while time.time() < end:
        try:
            s = link.poll(timeout=max(0.05, min(2.0, end - time.time())))
        except Exception:
            return None
        if s.t <= after:
            continue
        if s.state != "Idle":
            if moving_is_final:
                return None
            last = None
            continue
        if last is not None and last.mpos == s.mpos:
            return s.mpos
        last = s
    return None


class Watchdog(threading.Thread):
    def __init__(self, link: GrblLink, period: float = 0.2, tol_mm: float = 0.01,
                 stale_s: float = 1.0) -> None:
        super().__init__(daemon=True)
        self.link, self.period, self.tol, self.stale_s = link, period, tol_mm, stale_s
        self.tripped: str | None = None
        self._halt = threading.Event()
        s = link.poll()
        self.anchor = s.mpos
        self.segment: tuple[tuple[float, ...], tuple[float, ...]] | None = None
        self.box: dict[str, tuple[float, float]] | None = None  # machine coords, once homed
        # $H: "silent" while it runs (Grbl sends no status; the move is its own), then
        # "settling" (status again, position not yet known) until end_move()
        self.homing: str | None = None
        # job windows: bounding box of every window in force since the last status query.
        # A report shows where the machine was when Grbl wrote it, and the window may have
        # slid on by the time it is checked; anything in force since the query is fair.
        self._span: tuple[tuple[float, ...], tuple[float, ...]] | None = None
        link.restarted = None  # banners from before the watch are not news
        link.watchdog = self

    def _check_box(self, pts) -> None:
        """Refuse, before it is sent, any move whose end leaves the allowed region."""
        if self.box is None:
            return
        for p in pts:
            for i, a in enumerate("XYZ"):
                lo, hi = self.box.get(a, (-1e9, 1e9))
                if not lo - 1e-6 <= p[i] <= hi + 1e-6:
                    closed = getattr(self.box, "closed", {}).get(a)  # machine_rules.HomedBox
                    raise SafetyAbort(f"{a} would go to {p[i]:.3f}: outside the allowed "
                                      f"{lo:.1f}..{hi:.1f} mm (machine coords)"
                                      + (f"; keep-out zone {closed}" if closed else ""))

    def start_position(self) -> tuple[float, float, float]:
        """Where a relative move sent now starts: the controller's own report, fresh and settled.
        Not self.anchor, which only moves on end_move: a move whose wait_idle never ran (its
        program crashed, 2026-12-18 session-153728) leaves the anchor where the machine was
        before it, and the next move's segment then starts in the wrong place and trips."""
        pos = settled_position(self.link)
        if pos is None:
            raise SafetyAbort("machine not still: a relative move starts only from a settled position")
        if self.segment is not None or any(abs(p - a) > self.tol for p, a in zip(pos, self.anchor)):
            self.link._record("note", f"watchdog: move starts at MPos {pos} (last settled {tuple(self.anchor)})")
        return pos

    def begin_move(self, delta: dict[str, float]) -> None:
        start = self.start_position()
        target = tuple(start[i] + delta.get(a, 0.0) for i, a in enumerate("XYZ"))
        self._check_box([target])
        self.segment = (start, target)  # segment first: the run loop checks it before the anchor
        self.anchor = start

    def begin_path(self, waypoints: list[tuple[float, float, float]],
                   start: tuple[float, float, float] | None = None) -> None:
        """Several queued moves: the allowed region is the box around all their corners.
        start: where the first one starts, if the caller has a fresh position (else the anchor)."""
        self._check_box(waypoints)
        first = tuple(self.anchor) if start is None else tuple(start)
        pts = [first] + [tuple(w) for w in waypoints]
        lo = tuple(min(p[i] for p in pts) for i in range(3))
        hi = tuple(max(p[i] for p in pts) for i in range(3))
        self.segment = (lo, hi)

    def begin_window(self, points: list[tuple[float, float, float]]) -> None:
        """Job streaming (absolute targets): `points` = the start of the oldest line Grbl may
        still be executing, then every target sent since, newest last. The allowed region is
        their bounding box; the newest target must be inside the allowed region (homed box).
        Call it BEFORE sending the newest line, so the region already covers that motion."""
        self._check_box(points[-1:])
        lo = tuple(min(p[i] for p in points) for i in range(3))
        hi = tuple(max(p[i] for p in points) for i in range(3))
        base = self._span or self._region_now()
        self.segment = (lo, hi)
        self._span = (tuple(map(min, base[0], lo)), tuple(map(max, base[1], hi)))

    def _region_now(self) -> tuple[tuple[float, ...], tuple[float, ...]]:
        if self.segment is None:
            return tuple(self.anchor), tuple(self.anchor)
        a, b = self.segment
        return tuple(map(min, a, b)), tuple(map(max, a, b))

    def end_move(self, pos: tuple[float, float, float]) -> None:
        self.anchor, self.segment, self.homing = pos, None, None

    def _inside(self, pos: tuple[float, ...]) -> bool:
        span = self._span
        if span is not None:
            tol = self.tol + SEGMENT_STEP_MM
            if all(lo - tol <= p <= hi + tol for p, lo, hi in zip(pos, *span)):
                return True
        if self.segment is None:
            return all(abs(p - a) <= self.tol for p, a in zip(pos, self.anchor))
        tol = self.tol + SEGMENT_STEP_MM  # Grbl rounds targets to whole steps
        lo_hi = [(min(a, b) - tol, max(a, b) + tol) for a, b in zip(*self.segment)]
        return all(lo <= p <= hi for p, (lo, hi) in zip(pos, lo_hi))

    def trip(self, why: str) -> None:
        if self.tripped:
            return
        self.tripped = why
        self.link._record("trip", why)
        try:
            self.link.stop_now()
        except Exception as exc:
            self.link._record("err", f"stop_now failed: {exc!r}")
        print(f"\n*** WATCHDOG TRIP: {why}. {CUT_POWER}. ***\n", flush=True)

    def run(self) -> None:
        while not self._halt.is_set() and not self.tripped:
            if getattr(self.link, "restarted", None):  # it may come back Idle at a position that looks right: never trust it
                self.trip("the CONTROLLER RESTARTED by itself (power blip, reset button or cable): position is lost, home again")
                return
            if self.homing == "silent":  # Grbl answers no status during $H; the operator
                time.sleep(self.period)  # and Grbl's own homing alarms guard it, as in CM
                continue
            # the clock is read BEFORE the write: the reply can arrive (~5 ms) before this
            # thread gets back from the write, and must still count as the answer
            sent = time.time()
            self._span = None  # windows from here on count for this query's reply
            try:
                self.link.realtime("?")
            except Exception as exc:
                self.trip(f"PORT ERROR {exc!r}")
                return
            time.sleep(self.period)
            # Stale = no reply to THIS query within stale_s of sending it. Measured
            # from the send, so a stall in our own thread is not blamed on the controller.
            s = self._await_reply(sent)
            if s is None and self.link.critical:  # Grbl 1.1 is silent by design after a limit
                self.trip(f"LIMIT ALARM ({self.link.critical}): Grbl stopped the machine and answers "
                          f"nothing until reset; position is lost, home again")
                return
            if s is None:  # asked once more, still nothing: the controller really is silent
                self.trip("NO STATUS reply from controller (2 queries)")
                return
            if self.homing is None and not self._inside(s.mpos):
                kind = "UNCOMMANDED motion" if self.segment is None else "move left its commanded segment"
                self.trip(f"{kind}: MPos {s.mpos} vs expected {self.segment or self.anchor}")
                return

    def _await_reply(self, sent: float):
        """The status reply to the query sent at `sent`. If it is overdue, ask once more
        before giving up: one late reply (a stall on our side, a dropped byte) must not
        stop a run, while a silent controller still trips within 2 x stale_s. Time in which this
        computer did not run us is not the controller's silence (2026-12-31: a Mac that stalled for
        5 s stopped two good cuts), up to STALL_MAX_S per query."""
        for attempt in range(2):
            waited, last = 0.0, time.time()
            while True:
                overdue = waited > self.stale_s or last - sent > STALL_MAX_S
                s = self.link.status  # read after the clock: a reply that came during a stall counts
                if s is not None and s.t >= sent:
                    return s
                if overdue:
                    break
                time.sleep(0.02)
                now = time.time()
                waited, last = waited + min(now - last, STALL_TICK_S), now
            if attempt == 0:
                self.link._record("note", "watchdog: status overdue, asking again")
                sent = time.time()
                try:
                    self.link.realtime("?")
                except Exception:
                    return None
        return None

    def stop(self) -> None:
        self._halt.set()
        self.join(timeout=2)
