"""MachineService: one persistent connection to the Shapeoko for the whole session.

The board resets (and twitches its motors) every time the port opens, so the
port is opened once, on the operator's Connect, and held. Jog, unlock, stop and
plan runs all share that connection. One action at a time; STOP never waits.
"""
from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import awake
import machine_rules
import speeds
import stoprec
from grbl import GrblLink
from policy import Limits, Policy
from safety import SafetyAbort, Watchdog, connect_gate, settled_position

# Un-homed jogs (position unknown): 10 mm a move, 150 mm from where we connected, and the old
# 1000 mm/min (speeds.UNHOMED_*). Homed, the feed caps are the machine's own (speeds.py).
JOG_LIMITS = Limits(max_step_mm=10.0, max_excursion_mm=150.0, max_feed=speeds.UNHOMED_STEP_FEED,
                    axes=frozenset("XYZ"))
Z_MAX_STEP_MM = 5.0
# Machine travel from home (Carbide Motion profile, ~/Library/Preferences/Carbide 3D/
# CarbideMotion6/shapeoko.json, 2026-12-17). Home = back-right-top, all axes negative.
TRAVEL_MM = {"X": 865.0, "Y": 456.0, "Z": 95.0}
END_MARGIN_MM = 2.0  # stay this far off the far ends
HOME_TIMEOUT_S = 120.0  # 865 mm at the 2000 mm/min seek is ~26 s; Grbl alarms if a switch is missing
HOMED_EXCURSION_MM = 1000.0  # once homed the region below, not the 150 mm cap, governs


def home_end(axis: str, at: float) -> str:
    """Which end an axis homed to, from where homing left it. Machine coordinates run from -travel
    to 0 either way (Grbl without HOMING_FORCE_SET_ORIGIN): homing to the positive end (the
    Shapeoko's back-right-top, $23=0) leaves the axis a pull-off below 0; homing to the negative
    end leaves it a pull-off above -travel. Read from the position itself, so a real machine
    over USB needs no setting read first."""
    return "negative" if at < -TRAVEL_MM[axis] / 2.0 else "positive"


def homed_box(home: tuple[float, float, float], rules=None) -> dict[str, tuple[float, float]]:
    """Where the machine may go after homing, in machine coordinates: the travel (ends kept off,
    never back into the switches) with the machine's slab keep-out zones cut off. rules: a
    machine_rules.Rules; None = no zones (machine_rules.GENERIC)."""
    box = {}
    for i, a in enumerate("XYZ"):
        if home_end(a, home[i]) == "negative":
            # an axis that homes to its negative end (Grbl $23 bit set: the X-Carve Pro's X and Y,
            # front-left): Grbl puts its home near -travel, so the switch side is the low bound
            box[a] = (max(home[i] - 2.0, -TRAVEL_MM[a] + 1.0), -END_MARGIN_MM)
        else:
            box[a] = (-TRAVEL_MM[a] + END_MARGIN_MM, min(home[i] + 2.0, -1.0))
    out, _rest = machine_rules.homed(box, machine_rules.GENERIC if rules is None else rules)
    return out


# ---- STOP and position: the single switch point (docs/prior-art/proposed-patches-senders.md P13).
# STOP waits for the hold to finish before the soft reset (grbl.GrblLink.stop_now, firmware P4), so
# after a clean stop Grbl keeps MPos, and homing and work zero survive it (CNCjs #137). Decided by
# Jamie 2026-12-23: "capture place and carry it forward". Only a stop the record calls clean
# (stoprec.classify: the hold finished, no alarm, same position after the reset) keeps them; any
# other stop forgets both and re-arm leaves the machine un-homed, as before. False = forget always.
KEEP_POSITION_AFTER_STOP = True


def stop_keeps_position(link, record: dict | None = None) -> bool:
    """Whether a re-arm after STOP may keep homing and work zero: the last stop's record says clean,
    and no alarm is in force now (ALARM:3 = reset while moving, ALARM:1/2 = limit)."""
    if not KEEP_POSITION_AFTER_STOP or record is None or record.get("clean") is not True:
        return False
    return link is not None and link.alarm is None and getattr(link, "critical", None) is None


# ---- probing (prior_art/probing.py, P-C3). No probe is configured on a real machine, so probing
# stays refused there with this reason (the UI shows it on the Probe button). The one exception is
# the simulator (gserve --sim): its simulated controller has a simulated probe wired to its probe
# input (sim.SimProbe), and gserve calls wire_sim_probe() so the probe tests run there end to end
# through the probe routine (probetest.py: policy.allow_probe, the same connect / box / watchdog
# gates as any move). Configuring a real one means a probe entry in the machine profile and the
# owner's decision to turn probing on; nothing here does that.
PROBE_CONFIGURED = False
PROBE_WHY = ("Probing is off in this version of OtterCNC: it never sends probe moves (G38.2). Zero Z by paper "
             "or with Zero Z here meanwhile.")
_SIM_PROBE = False


def wire_sim_probe() -> None:
    """gserve --sim only: the simulated controller's probe input is wired (sim.SimProbe)."""
    global _SIM_PROBE
    _SIM_PROBE = True


def probe_why() -> str:
    """Empty when probing may run; otherwise why not."""
    return "" if PROBE_CONFIGURED or _SIM_PROBE else PROBE_WHY


STEPS_MM = (0.025, 0.1, 0.5, 1.0, 5.0, 10.0)
NO_ZERO: dict[str, float | None] = {"X": None, "Y": None, "Z": None}


class Busy(RuntimeError):
    pass


STEP_MM = {"X": 0.025, "Y": 0.025, "Z": 0.005}  # 40/40/200 steps/mm ($100-$102)


def snap(axis: str, dist: float) -> float:
    """`dist` rounded to whole motor steps. Grbl rounds every target to a step anyway;
    sending only whole steps keeps its position, ours and the logged command identical
    (2026-12-17: a 0.230 mm move landed 20 um short and tripped the watchdog)."""
    q = STEP_MM[axis.upper()]
    return round(round(dist / q) * q, 4)


def move_line(axis: str, dist: float, feed: float) -> str:
    return f"G91 G21 G94 G1 {axis}{snap(axis, dist):.4f} F{feed:g}"


def jog_line(axis: str, dist: float, feed: float) -> str:
    """A step jog: Grbl's jog block (always mm/min, parser state untouched)."""
    return f"$J=G91 G21 {axis}{snap(axis, dist):.4f} F{feed:g}"


class Driver:
    """Motion for a running program, on the held connection, under the program's policy."""

    def __init__(self, link: GrblLink, policy: Policy) -> None:
        self.link, self.policy = link, policy
        link.policy = policy

    def _ok(self) -> None:
        wd = self.link.watchdog
        if wd is not None and wd.tripped:
            raise SafetyAbort(f"watchdog tripped ({wd.tripped})")

    def pos(self) -> tuple[float, float, float]:
        return self.link.poll().mpos

    def move(self, axis: str, dist: float, feed: float):
        self._ok()
        self.link.send(move_line(axis, dist, feed))
        return self.link.wait_idle()

    def path(self, moves: list[tuple[str, float, float]], timeout: float = 120.0):
        """Queue several moves back to back so the machine flows through them."""
        self._ok()
        wd = self.link.watchdog
        if wd is not None:
            start = wd.start_position()  # fresh, not the anchor (see Watchdog.start_position)
            p, pts = list(start), []
            for axis, dist, _ in moves:
                p["XYZ".index(axis)] += dist
                pts.append(tuple(p))
            wd.begin_path(pts, start=start)
        for axis, dist, feed in moves:
            self.link.send(move_line(axis, dist, feed), track=wd is None)
        return self.link.wait_idle(timeout=timeout)


@dataclass
class ServiceState:
    connected: bool = False
    busy: str | None = None
    last_error: str | None = None
    log: list[str] = field(default_factory=list)


def jog_limits(rates: speeds.Rates | None, homed: bool) -> Limits:
    """The jog policy's limits. Homed: the speed limits per axis; un-homed: the old caps (and
    lower if the speed limits are lower). Speed limits unknown: every move refused (F > 0)."""
    if rates is None:
        return Limits(JOG_LIMITS.max_step_mm, JOG_LIMITS.max_excursion_mm, 0.0, JOG_LIMITS.axes,
                      axis_feed=(0.0, 0.0, 0.0))
    caps = tuple(max(a, b) for a, b in zip(speeds.step_feed_caps(rates, homed), speeds.hold_feed_caps(rates, homed)))
    return Limits(JOG_LIMITS.max_step_mm, HOMED_EXCURSION_MM if homed else JOG_LIMITS.max_excursion_mm,
                  max(caps), JOG_LIMITS.axes, axis_feed=caps)


class MachineService:
    def __init__(self, transport_factory: Callable[[], object], run_root: Path,
                 watchdog_period: float = 0.1, model_path: Path = speeds.MODEL_PATH) -> None:
        self.factory = transport_factory
        self.model_path = model_path
        # the machine's own limits ($$ at connect, else the model file); None = unknown, no motion
        self.speeds: speeds.MachineSpeeds | None = None
        self.session_rate: speeds.Rates | None = None  # the operator's lower limit (X, Y, Z)
        self.run_root = run_root
        self.period = watchdog_period
        self.link: GrblLink | None = None
        self.wd: Watchdog | None = None
        self.jog_policy: Policy | None = None
        from holdjog import HoldJog
        self.holdjog = HoldJog(self)
        self.session_dir: Path | None = None
        self.box: dict[str, tuple[float, float]] | None = None  # set by home(), machine coords
        self.rules = None  # machine_rules.Rules; None = no zones, generic checklist. rules_fn wins when set
        self.rules_fn: Callable[[], object] | None = None
        self.keep_zones: tuple = ()  # keep-out zones left as boxes (machine_rules.segment_hits)
        self.zones_at_home: tuple = ()  # every keep-out zone in force (set at $H, apply_rules)
        self.raw_box: dict | None = None  # the homed box before any zone cut it
        # Work zero for jobs, machine coords, held HERE (never written to Grbl: no G10/G92).
        # Forgotten whenever machine coordinates stop meaning the same place.
        self.work_zero: dict[str, float | None] = dict(NO_ZERO)
        # The side each zero was approached from, as (the MPos it was set at, +1 / -1 / None =
        # unknown): the lost-motion band (P-C2). A compensated run takes a zero approached in - as
        # motor + b (the tool position), and only while the zero is still that MPos.
        self.work_zero_side: dict[str, tuple | None] = dict(NO_ZERO)
        self.zref_mxy: tuple[float, float] | None = None  # machine XY where work Z zero was set
        self.st = ServiceState()
        self.awake = awake.Awake()
        self._lock = threading.Lock()
        # Bumped whenever what an air cut proved may no longer hold: STOP / trip, re-arm, homing,
        # un-homing, a work-zero change or restore, connect / disconnect. The job runner keys its
        # "air cut done" and "preview watched" records on it, so they expire then.
        self.epoch = 0
        self.epoch_why = "start"
        # stop records (stoprec.py): the last one, the app's context for a new one, who wants them
        self.last_stop: dict | None = None
        self.stop_context: Callable[[dict, int], dict] | None = None  # (stop event, epoch): on the stopping thread
        self.stop_listeners: list[Callable[[dict, dict], None]] = []  # (record, context) once classified
        self._stop_reason: str | None = None
        self._stop_epoch: int | None = None  # the epoch before STOP bumped it: what the gates were keyed on
        self._stop_done = threading.Event()
        self._stop_done.set()
        self.lost_since_home = False  # a stop that was not clean, and no $H since: nothing may keep position
        self.homes = 0  # successful $H so far: a resume after a stop that lost position needs one more

    def bump_epoch(self, why: str) -> None:
        self.epoch += 1
        self.epoch_why = why

    # ---- bookkeeping
    def note(self, msg: str) -> None:
        line = f"{time.strftime('%H:%M:%S')} {msg}"
        self.st.log = (self.st.log + [line])[-200:]
        if self.link is not None:
            self.link._record("note", msg)

    def _begin(self, what: str) -> None:
        if not self._lock.acquire(blocking=False):
            raise Busy(f"busy: {self.st.busy}")
        self.st.busy = what
        self.awake.on()  # a computer that sleeps now leaves the tool standing in the stock

    def _end(self) -> None:
        self.awake.off()
        self.st.busy = None
        self._lock.release()

    def _need_link(self) -> GrblLink:
        if self.link is None:
            raise SafetyAbort("not connected")
        if self.wd is not None and self.wd.tripped:
            raise SafetyAbort(f"watchdog tripped ({self.wd.tripped}); press Re-arm when the machine is still")
        return self.link

    # ---- connection
    def connect(self) -> None:
        if self.link is not None and self.st.connected:
            return   # already connected: there is nothing to open (every caller wants "be connected"; a 409 here was noise)
        self._begin("connect")
        try:
            if self.link is not None:
                raise SafetyAbort("already connected")
            self.session_dir = self.run_root / time.strftime("session-%H%M%S")
            self.speeds = None  # read again from this controller below
            self.jog_policy = self._jog_policy(False)
            self.box = None  # the board resets on open: never homed after a connect
            self.work_zero, self.work_zero_side = dict(NO_ZERO), dict(NO_ZERO)
            t = self.factory()
            link = GrblLink(t, self.session_dir / "serial-raw.jsonl", self.jog_policy)
            try:
                connect_gate(link, t)
                self.speeds, why = speeds.resolve(link, self.model_path)  # $$: read only
            except Exception:
                link.close()
                raise
            self.jog_policy = self._jog_policy(False)
            link.policy = self.jog_policy
            self.link = link
            link.on_stop = self._on_stop
            self.wd = Watchdog(link, period=self.period)
            self.wd.start()
            self.st.connected, self.st.last_error = True, None
            self.bump_epoch("connect")
            self.note("connected (gate passed)")
            self.note(why)
        except Exception as exc:
            self.st.last_error = str(exc)
            raise
        finally:
            self._end()

    def disconnect(self) -> None:
        self._begin("disconnect")
        try:
            if self.wd is not None:
                self.wd.stop()
            if self.link is not None:
                self.link.close()
            self.link, self.wd, self.st.connected = None, None, False
            self.box = None
            self.speeds = None
            self.work_zero, self.work_zero_side = dict(NO_ZERO), dict(NO_ZERO)
            self.bump_epoch("disconnect")
            self.note("disconnected")
        finally:
            self._end()

    def shutdown(self, reason: str = "server shutting down", wait_s: float = 5.0) -> None:
        """The in-process server is going away (window closed, Ctrl-C, SIGTERM). The same rule as
        portd's client loss (portd._drop): if anything is moving or in progress, feed hold + stop
        first, so no motion runs on unattended; then let go of the port. Without this, a job
        still streaming kept the port busy (disconnect refused) and, with HUPCL cleared, the
        board ran out its planner buffer after the process died."""
        link = self.link
        if link is None:
            return
        why = []
        if self.st.busy:
            why.append(f"busy: {self.st.busy}")
        if self.holdjog.status() is not None:
            why.append("hold-jog")
        s = link.status
        if s is not None and s.state.split(":")[0] not in ("Idle", "Alarm"):
            why.append(f"machine {s.state}")
        if why:
            try:
                self.stop(f"{reason} mid-motion ({'; '.join(why)})")
            except Exception as exc:  # the port may already be gone: nothing more to send
                self.note(f"STOP at shutdown failed: {exc!r}")
        self.holdjog.release()
        end = time.time() + wait_s
        while self.st.busy and time.time() < end:  # the stopped run lets go of the machine
            time.sleep(0.05)
        try:
            self.disconnect()
        except Exception as exc:  # still busy after the wait: close the port anyway
            self.note(f"shutdown: {exc!r}; closing the port")
            if self.wd is not None:
                self.wd.stop()
            link.close()
            self.link, self.wd, self.st.connected = None, None, False

    # ---- operator actions
    def stop(self, reason: str = "operator STOP") -> None:
        """Feed hold + soft reset now, whatever else is happening."""
        if self.link is None or self.link.t is None:
            return
        self._stop_epoch, self._stop_reason = self.epoch, reason
        self.bump_epoch("STOP")
        if self.wd is not None and self.wd.is_alive():
            self.wd.trip(reason)
        else:
            self.link.stop_now()
        self.note(f"STOP: {reason}")

    def _on_stop(self, ev: dict) -> None:
        """grbl.stop_now has sent the reset: capture what was running now (on the stopping thread,
        before anything moves on), then classify and record it on a thread of its own."""
        link = self.link
        if not self._stop_done.is_set():  # a second reset while the first is being recorded (STOP pressed
            self.note(f"STOP again ({ev.get('outcome')}) while the last stop is being recorded")  # twice, abort + STOP)
            return
        reason = (self.wd.tripped if self.wd is not None and self.wd.tripped else None) or self._stop_reason or "STOP"
        self._stop_reason = None
        epoch = self._stop_epoch if self._stop_epoch is not None else self.epoch
        self._stop_epoch = None
        ctx: dict = {"work_zero": dict(self.work_zero), "homed": self.box is not None, "epoch": epoch,
                     "homes": self.homes}
        if self.stop_context is not None:
            try:
                ctx.update(self.stop_context(ev, epoch) or {})
            except Exception as exc:  # the record is never in the way of the stop
                self.note(f"stop record: context failed: {exc!r}")
        self._stop_done.clear()

        def work() -> None:
            try:
                after = stoprec.settle(link, ev) if link is not None else None
                since = list(link.messages[ev.get("n_msgs", 0):]) if link is not None else []
                clean, why = stoprec.classify(ev, after, since, getattr(link, "critical", None))
                if clean and self.lost_since_home:
                    clean, why = False, "an earlier stop lost position and the machine has not been homed since"
                rec = stoprec.build(ev, reason, ctx, clean, why, after)
                if not clean:
                    self.lost_since_home = True
                self.last_stop = rec
                self.note(f"STOP record {rec['id']}: {'clean' if clean else 'NOT clean (' + why + ')'}; "
                          f"{stoprec.words(rec)}; by {rec['by']} ({reason})")
                for fn in list(self.stop_listeners):
                    try:
                        fn(rec, ctx)
                    except Exception as exc:
                        self.note(f"stop record: listener failed: {exc!r}")
            finally:
                self._stop_done.set()
        threading.Thread(target=work, daemon=True, name="stop-record").start()

    def rearm(self) -> None:
        """After a STOP or trip: prove the machine is still, then watch again."""
        self._begin("rearm")
        try:
            if self.link is None:
                raise SafetyAbort("not connected")
            seen = []
            for _ in range(3):
                self.link.realtime("?")
                time.sleep(0.2)
                seen.append(self.link.status)
            if any(s is None for s in seen) or len({s.mpos for s in seen}) != 1:
                raise SafetyAbort("machine not still; not re-arming")
            self._stop_done.wait(stoprec.SETTLE_S + 1.0)  # the last stop's record is classified first
            keep = stop_keeps_position(self.link, self.last_stop) and not self.lost_since_home  # the STOP decision lives in this one place
            if not keep:
                self._unhome("STOP or watchdog trip reset the controller" if self.last_stop is None
                             else f"the stop may have lost position: {self.last_stop.get('why_not_clean') or 'not known'}")
            self.wd = Watchdog(self.link, period=self.period)
            if keep:
                self.wd.box = self.box  # the homed box still names the same places
                self.note("clean stop: homing and work zero kept")
            self.wd.start()
            self.bump_epoch("re-arm")
            self.note(f"re-armed at MPos {seen[-1].mpos}")
        finally:
            self._end()

    def _unhome(self, why: str) -> None:
        """Position no longer trusted: back to the relative 150 mm cap from here."""
        # work zero and the watchdog's box go first, homed last: a reader (portd's state push)
        # that sees "not homed" then never sees a work zero or box left over from before
        was_homed = self.box is not None
        self.bump_epoch(f"un-homed ({why})")
        if any(v is not None for v in self.work_zero.values()):
            self.note(f"work zero forgotten ({why})")
        self.work_zero, self.work_zero_side = dict(NO_ZERO), dict(NO_ZERO)
        if self.wd is not None:
            self.wd.box = None
        if was_homed:
            self.note(f"not homed any more ({why}): jog capped at 150 mm from here")
        self.box = None
        self.jog_policy = self._jog_policy(False)
        if self.link is not None:
            self.link.policy = self.jog_policy

    def current_rules(self):
        """This machine's keep-out zones and home checklist (machine_rules.Rules). Settings that
        cannot be read raise: a machine whose zones are unknown does not move as if it had none."""
        if self.rules_fn is not None:
            return self.rules_fn()
        return self.rules if self.rules is not None else machine_rules.GENERIC

    def apply_rules(self) -> dict | None:
        """The machine's keep-out zones changed: cut the homed box again (no re-home). Planning
        uses the new box at once; the watchdog takes it when the machine is inside it (a zone
        drawn around where the tool stands must not trip a STOP), else at the next $H."""
        if self.box is None or self.raw_box is None:
            return None
        rules = self.current_rules()
        box, rest = machine_rules.homed(self.raw_box, rules)
        self.box, self.keep_zones, self.zones_at_home = box, rest, rules.keep_out
        link, wd = self.link, self.wd
        pos = link.status.mpos if link is not None and link.status is not None else None
        inside = pos is not None and all(box[a][0] - 1e-6 <= pos[i] <= box[a][1] + 1e-6 for i, a in enumerate("XYZ"))
        if wd is not None and inside:
            wd.box = box
        self.note(f"keep-out zones now: {rules.label()}"
                  + ("" if inside or wd is None else "; the watchdog keeps the old box until the next home"))
        return box

    def home(self) -> dict:
        """Grbl homing ($H, what Carbide Motion's Initialize sends): the controller's own cycle (the
        Shapeoko: Z up, then X and Y to the back-right switches; the X-Carve Pro: X and Y front-left).
        Then every move is held inside homed_box()."""
        self._begin("homing")
        try:
            link = self._need_link()
            link.policy = self.jog_policy
            wd = self.wd
            self.work_zero, self.work_zero_side = dict(NO_ZERO), dict(NO_ZERO)  # machine coordinates are about to change
            self.bump_epoch("homing")
            self.note("HOMING ($H): to the machine's home switches (the controller's homing cycle)")
            if wd is not None:
                wd.homing = "silent"
            try:
                link.send("$H", timeout=HOME_TIMEOUT_S)  # "ok" comes when homing is done
            finally:
                if wd is not None:
                    wd.homing = "settling"  # status again; wait_idle -> end_move ends it
            s = link.wait_idle(timeout=10.0)
            if wd is not None:
                wd.end_move(s.mpos)
            rules = self.current_rules()
            raw = homed_box(s.mpos, machine_rules.GENERIC)
            self.raw_box = raw
            self.box, self.keep_zones = machine_rules.homed(raw, rules)
            self.zones_at_home = rules.keep_out
            if wd is not None:
                wd.box = self.box
            self.jog_policy = self._jog_policy(True)
            link.policy = self.jog_policy
            self.homes += 1
            self.lost_since_home = False
            ends = ", ".join(f"{a} {home_end(a, s.mpos[i])} end" for i, a in enumerate("XYZ"))
            self.note(f"homed ({ends}): MPos {s.mpos}; allowed X {self.box['X'][0]:.0f}..{self.box['X'][1]:.0f}, "
                      f"Y {self.box['Y'][0]:.0f}..{self.box['Y'][1]:.0f} ({rules.label()}), "
                      f"Z {self.box['Z'][0]:.0f}..{self.box['Z'][1]:.0f}")
            return {"mpos": s.mpos, "box": self.box}
        except Exception:
            self._unhome("homing did not finish")
            raise
        finally:
            self._end()

    def set_work_zero(self, axes: str, approach: dict[str, int] | None = None) -> dict[str, float | None]:
        """Work zero on `axes` (e.g. "XY" or "Z") = the current machine position. Ours only:
        nothing is sent to the controller. The machine must be connected, Idle and still.

        approach: {axis: +1 / -1}, the direction the tool last travelled onto the zero; default the
        jog policy's last move on each axis (unknown after homing or reconnect). MPos is the MOTOR:
        after travel in - the tool sits b (lost motion) above it, so a compensated run takes such a
        zero as motor + b (LinuxCNC removes comp from feedback before any zero; P-C2). The side is
        recorded here and in the session log; the stored MPos stays the controller's own reading."""
        want = axes.upper()
        if not want or set(want) - set("XYZ"):
            raise SafetyAbort(f"work zero: axes must be X, Y and/or Z, not {axes!r}")
        axes = "".join(a for a in "XYZ" if a in want)
        self._begin(f"set work zero {axes}")
        try:
            link = self._need_link()
            s0 = link.poll()
            time.sleep(0.15)
            s1 = link.poll()
            if s0.state != "Idle" or s1.state != "Idle" or s0.mpos != s1.mpos:
                raise SafetyAbort(f"work zero: machine must be Idle and still (state {s1.state})")
            new = dict(self.work_zero)
            side = dict(self.work_zero_side)
            last = dict(getattr(self.jog_policy, "last_dir", {}) or {})
            for a in axes:
                new[a] = s1.mpos["XYZ".index(a)]
                d = (approach or {}).get(a, last.get(a))
                if d not in (1, -1, None):
                    raise SafetyAbort(f"work zero: approach for {a} must be +1 or -1, not {d!r}")
                side[a] = (new[a], d)
            self.work_zero, self.work_zero_side = new, side
            if "Z" in axes:  # where Z zero was taken: the height map's reference (senders P10)
                self.zref_mxy = (s1.mpos[0], s1.mpos[1])
            self.bump_epoch(f"work zero {axes} set")
            self.note("work zero " + ", ".join(
                f"{a} = MPos {new[a]:.3f} (approached {'+' if side[a][1] == 1 else '-' if side[a][1] == -1 else 'side unknown'})"
                for a in axes))
            return dict(new)
        finally:
            self._end()

    def set_work_zero_at(self, axes: str, mpos: tuple[float, float, float]) -> dict[str, float | None]:
        """Work zero on `axes` = a given machine position (e.g. a saved one), without moving.
        Ours only, as set_work_zero. Homed only: an un-homed machine coordinate names no place."""
        want = axes.upper()
        if not want or set(want) - set("XYZ"):
            raise SafetyAbort(f"work zero: axes must be X, Y and/or Z, not {axes!r}")
        if self.box is None:
            raise SafetyAbort("work zero at a given position needs the machine homed")
        for i, a in enumerate("XYZ"):
            if a in want and not -TRAVEL_MM[a] <= mpos[i] <= 0.0:
                raise SafetyAbort(f"work zero: {a} {mpos[i]:.3f} outside machine travel")
        new = dict(self.work_zero)
        for i, a in enumerate("XYZ"):
            if a in want:
                new[a] = float(mpos[i])
        self.work_zero = new
        self.work_zero_side = {a: (None if a in want else v) for a, v in self.work_zero_side.items()}
        if "Z" in want:
            self.zref_mxy = (float(mpos[0]), float(mpos[1]))
        self.bump_epoch(f"work zero {want} set at a given position")
        self.note("work zero " + ", ".join(f"{a} = MPos {new[a]:.3f}" for a in "XYZ" if a in want)
                  + " (given position)")
        return dict(new)

    def read_settings(self, timeout: float = 5.0) -> str:
        """The controller's settings report ($$): a read (policy.QUERIES), never a write. Refused while
        anything else drives the controller (the busy lock) or while it runs."""
        self._begin("read settings")
        try:
            link = self._need_link()
            st = link.status.state if link.status is not None else None
            if st not in (None, "Idle", "Alarm"):
                raise SafetyAbort(f"the machine is {st}: settings are read only while it is Idle")
            start = len(link.messages)
            link.send("$$", timeout=timeout)
            lines = [str(m) for m in link.messages[start:] if str(m).startswith("$")]
            if not lines:
                raise SafetyAbort("the controller sent no settings for $$")
            self.note(f"read the controller's settings ($$): {len(lines)} lines")
            return "\n".join(lines)
        finally:
            self._end()

    def unlock(self) -> None:
        self._begin("unlock")
        try:
            link = self._need_link()
            link.policy = self.jog_policy
            link.send("$X")
            self.note("unlocked ($X)")
        finally:
            self._end()

    # ---- speed limits
    def rates_or_none(self) -> speeds.Rates | None:
        """The speed limits in force (X, Y, Z mm/min): the machine's, lowered by the session
        limit. None if the machine's are unknown."""
        if self.speeds is None:
            return None
        return speeds.effective(self.speeds.rate, self.session_rate)

    def rates(self) -> speeds.Rates:
        r = self.rates_or_none()
        if r is None:
            raise SafetyAbort("machine speed limits unknown (no $110-$112 from the controller and no "
                              "model file): motion refused")
        return r

    def hold_feed_cap(self, axis: str) -> float:
        return speeds.hold_feed_caps(self.rates(), self.box is not None)["XYZ".index(axis)]

    def _jog_policy(self, homed: bool, offset: dict[str, float] | None = None) -> Policy:
        p = Policy(jog_limits(self.rates_or_none(), homed), allow_unlock=True, allow_jog=True, allow_home=True)
        if offset is not None:
            p.offset = dict(offset)
        return p

    def set_speed_limit(self, xy: float | None, z: float | None) -> dict:
        """The operator's session limit (mm/min, XY and Z), at most the machine's own; both None
        clears it. Between motions only: a running job keeps the limits it was checked with."""
        self._begin("speed limit")
        try:
            if xy is None and z is None:
                self.session_rate = None
                self.note("session speed limit cleared: the machine's own limits apply")
            else:
                if self.speeds is None:
                    raise SafetyAbort("connect first: the machine's own limits are not known yet")
                self.session_rate = speeds.check_session(xy, z, self.speeds.rate)
                self.note(f"session speed limit XY {self.session_rate[0]:g} / Z {self.session_rate[2]:g} mm/min")
            if self.jog_policy is not None:
                old = self.jog_policy
                self.jog_policy = self._jog_policy(self.box is not None, old.offset)
                if self.link is not None and self.link.policy is old:
                    self.link.policy = self.jog_policy
            return self.speed_status()
        finally:
            self._end()

    def speed_status(self) -> dict:
        r, homed = self.rates_or_none(), self.box is not None
        m = self.speeds
        ax = lambda v: None if v is None else dict(zip("XYZ", v))  # noqa: E731
        return {"known": m is not None, "source": m.source if m else None,
                "machine": ax(m.rate) if m else None, "accel": ax(m.accel) if m else None,
                "session": None if self.session_rate is None
                else {"xy": self.session_rate[0], "z": self.session_rate[2]},
                "effective": ax(r), "homed": homed,
                "step_feed": ax(None if r is None else speeds.step_feed_caps(r, homed)),
                "hold_feed": ax(None if r is None else speeds.hold_feed_caps(r, homed)),
                "error": None if m is not None else (
                    "machine speed limits unknown: motion refused" if self.st.connected else "not connected")}

    def jog_room(self, pos: tuple[float, float, float] | None = None) -> dict[str, tuple[float, float]] | None:
        """How far each axis may still jog from `pos` (default: now), (towards -, towards +) in mm:
        the homed box (keep-out zones included) once homed, and the jog policy's excursion cap
        from where we connected. The same limits the watchdog and policy enforce; display and
        hold-jog slow-down only, never a check in their place. None if not connected."""
        link = self.link
        if pos is None:
            if link is None or link.status is None:
                return None
            pos = link.status.mpos
        pol = self.jog_policy
        out = {}
        for i, a in enumerate("XYZ"):
            lo, hi = -1e9, 1e9
            if self.box is not None:
                lo, hi = self.box[a]
            minus, plus = pos[i] - lo, hi - pos[i]
            if self.box is not None and self.keep_zones:
                zm, zp = machine_rules.room_along(pos, i, self.keep_zones)
                minus, plus = min(minus, zm), min(plus, zp)
            if pol is not None:
                cap, off = pol.limits.max_excursion_mm, pol.offset.get(a, 0.0)
                minus, plus = min(minus, cap + off), min(plus, cap - off)
            out[a] = (max(0.0, minus), max(0.0, plus))
        return out

    def jog(self, axis: str, dist_mm: float, feed: float) -> None:
        axis = axis.upper()
        if axis not in "XYZ" or len(axis) != 1:
            raise SafetyAbort(f"bad axis {axis!r}")
        self.rates()  # refuses if the speed limits are unknown
        if axis == "Z" and abs(dist_mm) > Z_MAX_STEP_MM:
            raise SafetyAbort(f"Z jog over {Z_MAX_STEP_MM} mm refused")
        self._begin(f"jog {axis}{dist_mm:+g}")
        try:
            link = self._need_link()
            if self.box is not None and self.keep_zones and link.status is not None:
                k = "XYZ".index(axis)
                p0 = tuple(link.status.mpos)
                p1 = tuple(v + dist_mm if i == k else v for i, v in enumerate(p0))
                if (z := machine_rules.segment_hits(p0, p1, self.keep_zones)) is not None:
                    raise SafetyAbort(f"jog {axis}{dist_mm:+g} refused: it enters the keep-out zone {z.name!r}")
            link.policy = self.jog_policy
            # $J= (not G91 G1): a jog block leaves Grbl's parser state alone, so whatever talks to the
            # port next does not inherit G91 (CNCjs #469); Grbl refuses it in Alarm and checks soft
            # limits before moving (error:15, not ALARM:2). The jog policy advances its offset the same.
            link.send(jog_line(axis, dist_mm, feed))
            s = link.wait_idle()
            self.note(f"jog {axis}{dist_mm:+.3f} F{feed:g} -> MPos {s.mpos}")
        finally:
            self._end()

    def run_plan(self, plan: list[str], limits: Limits, step_fn=None, settle: float = 0.5,
                 axis: str = "Y", touch: Callable[[GrblLink], object] | None = None) -> dict:
        """Run a checked plan on the held connection; step_fn(seq, offset, line) after each move."""
        self._begin("plan")
        try:
            link = self._need_link()
            dry = Policy(limits, allow_unlock=False)
            for i, line in enumerate(plan, 1):
                dry.check(line)  # whole plan must pass before anything moves
            if touch is not None:
                res = touch(link)
                self.note(f"touch-off: {res}")
                if getattr(res, "stopped_because", "") != "preload reached":
                    return {"ok": False, "touch": str(res)}
            policy = Policy(limits)
            link.policy = policy
            if step_fn:
                step_fn(0, 0.0, "(none - start reference)")
            for i, line in enumerate(plan, 1):
                link.send(line)
                s = link.wait_idle()
                time.sleep(settle)
                off = policy.offset[axis]
                self.note(f"[{i}/{len(plan)}] {line} MPos {s.mpos}")
                if step_fn:
                    step_fn(i, off, line)
            return {"ok": True, "moves": len(plan)}
        except Exception as exc:
            self._abort(exc)
            raise
        finally:
            self._sync_after_program()
            self._end()

    def _abort(self, exc: BaseException) -> None:
        """A program or plan failed: stop the machine if it is moving, and only then (a stop
        resets the controller and loses homing). Decided on status reports received after the
        failure: the last report may be from before the move that was just sent."""
        self.st.last_error = str(exc)
        link = self.link
        if link is None:
            return
        wd = self.wd
        if wd is not None and wd.tripped:
            return  # already stopped
        pos = settled_position(link, timeout=1.0, moving_is_final=True)
        if pos is None:
            self.stop(f"program aborted while moving: {exc}")  # only stop what is moving
        elif wd is not None:
            wd.end_move(pos)  # still: whatever the program sent has finished, here

    @contextmanager
    def program(self, limits: Limits, name: str = "program"):
        """Hold the machine for a program: one at a time, its own policy, STOP still works."""
        self._begin(name)
        try:
            link = self._need_link()
            if link.alarm:
                raise SafetyAbort(f"controller in alarm ({link.alarm}); press Unlock first")
            yield Driver(link, Policy(limits))
        except Exception as exc:
            self._abort(exc)
            raise
        finally:
            self._sync_after_program()
            self._end()

    def _sync_after_program(self) -> None:
        """Every program ends with the watchdog's start point where the machine really is
        (Idle and still on two reports), so the next move is checked from the right place.
        A machine that will not settle is stopped."""
        link, wd = self.link, self.wd
        if link is None:
            return
        link.policy = self.jog_policy
        if wd is None or wd.tripped or not wd.is_alive():
            return
        try:
            link.wait_idle(timeout=10.0)  # end_move(): anchor = this position
        except Exception as exc:
            self.stop(f"program ended but the machine did not settle: {exc}")

    def probe(self, axis: str, direction: int, report: str | None = None,
              comp: dict[str, float] | None = None) -> float:
        """Probe on `axis` toward `direction`; returns the TOOL's machine coordinate at the trip.
        Refused while no probe is configured (probe_why), and under the same gates as any move
        (connected, homed, not tripped, idle). The [PRB:] report is the motor's trip point: it is
        converted to the tool with the lost-motion side of the approach (comp = the run's
        lostmotion amounts), as LinuxCNC removes comp from probe feedback."""
        why = probe_why()
        if why:
            raise SafetyAbort(why)
        if not self.st.connected or (self.wd is not None and self.wd.tripped):
            raise SafetyAbort("probe: connect, and re-arm after a STOP")
        if self.box is None:
            raise SafetyAbort("probe: home first (a probe result in an un-homed frame names no place)")
        if report is None:
            raise SafetyAbort("probe: no probe executor in this build")
        from prior_art import probing
        b = (comp or {}).get(axis.upper(), 0.0) if axis.upper() in "XY" else 0.0
        return probing.trip_to_tool(probing.parse_report(report), axis, direction, b)

    def status(self) -> dict:
        s = self.link.status if self.link else None
        return {
            "connected": self.st.connected,
            "state": s.state if s else None,
            "mpos": list(s.mpos) if s else None,
            "status_age_s": round(time.time() - s.t, 2) if s else None,
            "alarm": self.link.alarm if self.link else None,
            # what the connect gate found in $G / $$ (prior_art.modal.hazards); [] = our lines mean
            # what they say
            "controller_hazards": [{"code": h.code, "severity": h.severity, "text": h.text}
                                   for h in (getattr(self.link, "hazards", None) or [])],
            "tripped": self.wd.tripped if self.wd else None,
            "busy": self.st.busy,
            "last_error": self.st.last_error,
            "log": self.st.log[-12:],
            "steps_mm": STEPS_MM,
            "homed": self.box is not None,
            "probe_why": probe_why(),
            "work_zero": dict(self.work_zero),
            "box": self.box,
            "keep_out": [z.public() for z in self.zones_at_home] if self.box is not None else [],
            "speeds": self.speed_status(),
            "hold_jog": self.holdjog.status(),
            "jog_room": self.jog_room(),
            "epoch": self.epoch, "epoch_why": self.epoch_why, "homes": self.homes,
            "last_stop": self.last_stop,
            "session_dir": str(self.session_dir) if self.session_dir else None,
        }
