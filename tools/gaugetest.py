"""Machine-driven force test against the force gauge (read from its LCD by the camera).

The pin pushes the gauge's tip along the setup's axis (Y-, X- or X+): every in/out move below is
along that axis ("u", + = out), and the tip search steps along the other horizontal axis. Parts:
  1. Back off until the gauge reads its free value (it may start pressed), and measure the
     display's delay: time from a step finishing to the reading changing.
  2. Axis search: touch-offs at small side offsets. Contact vs side offset: a straight line is a
     tilted flat tip (slope = tilt), a curve is a round/point tip (its peak = the gauge axis).
  3. Load: at the chosen X, 0.025 mm steps in up to the force cap, then out again.
     Force vs commanded travel = stiffness of everything from motors to gauge; out vs in
     = hysteresis.

Stops stepping in on: force at the cap, a jump over JUMP_N in one step, the display
unreadable, or travel past contact over MAX_PAST_MM. Everything is written to the run
folder (readings.csv, summary.json); the camera recorder keeps every frame as well.
"""
from __future__ import annotations

import csv
import json
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from gaugeread import GaugeReader
from program import TouchSpec
from policy import Limits, Policy
from service import MachineService, move_line, snap

STEP_MM = 0.025
FEED = 30.0  # mm/min for the small steps
MOVE_FEED = 120.0  # clearance and X moves
CONTACT_N = 0.3  # above the free reading
MIN_RISE_N_PER_MM = 5.0  # contact fit: the force must rise at least this fast going in (the loop is ~75 N/mm)
FIT_REACH_MM = 0.1  # contact fit: its zero no further short of the first loaded point than this
SEARCH_MAX_N = 2.0  # axis search stops each touch here (5 N pushed the gauge around)
JUMP_N = 10.0
MAX_PAST_MM = 2.0
CLEAR_MM = 0.1  # back-off between touches (Jamie: it backed off far too far)
START_N = 0.5  # in contact at the start if the gauge reads at least this
APPROACH_MAX_MM = 3.0
MAX_BACKOFF_MM = 3.0
# each X twice, mixed order, so settling shows up as scatter rather than as a fake tilt
X_OFFSETS = (0.0, 0.5, -0.25, 0.25, -0.5, 0.0, -0.5, 0.25, -0.25, 0.5)
# (name, cap fraction, step mm, hold s at the peak): repeats show seating vs machine,
# the hold shows creep/slip, half load shows hysteresis vs amplitude, coarse shows rate/step
CYCLES = (("cycle 1", 1.0, 0.025, 0.0), ("cycle 2", 1.0, 0.025, 0.0), ("cycle 3 + hold", 1.0, 0.025, 30.0),
          ("half load", 0.5, 0.025, 0.0), ("coarse 0.1 mm", 1.0, 0.1, 0.0))
HOLD_EVERY_S = 0.5
LIMITS = Limits(max_step_mm=1.0, max_excursion_mm=5.0, max_feed=MOVE_FEED, axes=frozenset("XY"))


# Centering (Jamie's hand method, 2026-12-18): engaged at ~0.8 N, one side step either way; the
# side that drops the force is downhill toward the tip's seat; slide that way until it reads 0,
# step in one to re-engage, repeat; the seat is where neither side step drops it.
ENGAGE_N = 0.3  # above free: engaged
ZERO_N = 0.1  # above free: let go
DROP_N = 0.15  # a side step must drop the force at least this much to count as downhill
CENTER_MAX_SIDE_MM = 2.0  # total sideways travel allowed while centering
CENTER_MAX_IN_MM = 2.0  # total travel into the gauge allowed while centering
CENTER_MAX_N = 5.0  # never press harder than this while centering
# The backlight goes off a while after the load comes off, and a dark display can be
# unreadable (2026-12-18). Stepping OUT is always safe: an unreadable frame there counts as
# let go, if the last reading before it was low. Stepping IN while unreadable is allowed only
# up to DARK_PAST_MM past where contact was measured (~3 N at ~60 N/mm): the backlight comes
# on under load, so the reading returns as it engages; still unreadable past that = stop.
DARK_LOW_N = 5.0
# Loaded and unreadable (2026-12-18 16:07: '3?.5' at ~37 N): keep stepping on a force
# PREDICTED from the last readable steps (straight line; the loop softens with load, so this
# over-predicts) -- at most BLIND_MAX steps in a row, never a step predicted past
# BLIND_CAP_FRAC of the cap. Every frame is recorded; real forces are read afterwards.
BLIND_MAX = 8
BLIND_CAP_FRAC = 0.95
DARK_PAST_MM = 0.05


def contact_from(pts: list[tuple[float, float]], free: float) -> float:
    """Contact (rel, along the push) from the first loaded points (u, force), u falling as the pin goes
    in: the zero of a line fit f - free = k*u + c. The fit is used only when the force really rises
    in (k at least MIN_RISE_N_PER_MM) and its zero lands between the first loaded point and FIT_REACH_MM
    short of it; otherwise one step short of the first loaded point. A flat run of readings (the pin
    not moving, e.g. while the drive takes up its play) gives k ~ -1e-16 and a zero 1e15 mm away
    (2026-12-25 manual build: the back-off then ran 5.6 mm away from the gauge)."""
    first = float(pts[0][0] + STEP_MM)
    if len(pts) < 2:
        return first
    y, f = np.array(pts).T
    k, c = np.polyfit(y, f - free, 1)  # f - free = k*y + c, zero at y0 = -c/k
    if not k <= -MIN_RISE_N_PER_MM:
        return first
    y0 = float(-c / k)
    return y0 if pts[0][0] <= y0 <= pts[0][0] + FIT_REACH_MM else first


class GaugeAbort(RuntimeError):
    pass


@dataclass
class GaugeTest:
    svc: MachineService
    gauge: GaugeReader
    out_root: Path
    cap_n: float = 50.0
    spec: TouchSpec = field(default_factory=TouchSpec)
    method: str = "center"  # "center": walk into the tip's seat; "axis": 10 touches at side offsets  # the setup: axis + the way the pin goes in
    settle_s: float = 1.0  # wait before a "free"/back-off reading
    min_wait_s: float = 0.5  # floor on the per-step wait (2 x display delay)
    delay_margin_s: float = 0.25  # per-step wait = measured display delay + this
    change_grace_s: float = 1.0  # a step whose display never changes is waited out this long past wait_s
    state: dict = field(default_factory=lambda: {"running": False, "msg": ""})
    folder: Path | None = None

    # ---- plumbing
    def _say(self, msg: str) -> None:
        self.state["msg"] = msg
        self.svc.note(f"gauge: {msg}")

    def _move(self, axis: str, d: float, feed: float = FEED) -> None:
        d = snap(axis, d)
        while d != 0:  # in pieces no longer than the per-move cap
            part = max(-LIMITS.max_step_mm, min(LIMITS.max_step_mm, d))
            self.link.send(move_line(axis, part, feed))
            self.link.wait_idle()
            self.pos[axis] += part
            d = snap(axis, d - part)

    # The test is written in u: distance along the setup axis, + = out of the gauge. Y- setup:
    # u = Y; X- setup: u = X; X+ setup: u = -X. The side axis (tip search) is the other one.
    @property
    def ax(self) -> str:
        return self.spec.axis

    @property
    def side(self) -> str:
        return "X" if self.spec.axis == "Y" else "Y"

    @property
    def out(self) -> int:
        return -self.spec.toward

    def _u(self) -> float:
        return self.pos[self.ax] * self.out

    def _mv_u(self, d: float, feed: float = FEED) -> None:
        self._move(self.ax, d * self.out, feed)

    def _force(self, n: int = 3) -> tuple[float, float]:
        """(newton, seconds waited for the display) after a move."""
        t0 = time.time()
        f = self.gauge.read(after=t0 + self.wait_s, n=n, timeout=self.wait_s + 4.0)
        return f, time.time() - t0

    def _force_in(self, limit_u: float) -> tuple[float | None, float]:
        """Force after a step IN; None if unreadable while still short of limit_u (see DARK_PAST_MM)."""
        try:
            return self._force()
        except RuntimeError as exc:
            if self._u() >= limit_u - 1e-9:
                return None, 0.0
            raise GaugeAbort(f"display unreadable {1000 * (limit_u - self._u()):.0f} um past the dark limit "
                             f"(contact was measured there): {exc}") from exc

    def _row(self, phase: str, f: float | None, **kw) -> None:
        s = self.link.status
        r = {"t": round(time.time(), 3), "phase": phase, "axis": self.ax, "into": self.spec.toward,
             "side_rel": round(self.pos[self.side], 4), "u_rel": round(self._u(), 4),
             "x_rel": round(self.pos["X"], 4), "y_rel": round(self.pos["Y"], 4), "force_N": f,
             "mpos": ";".join(f"{v:.3f}" for v in s.mpos) if s else "", **kw}
        self.rows.append(r)
        if self.folder is not None:  # on disk as it happens: a crash or STOP keeps every step
            path = self.folder / "steps.jsonl"
            with path.open("a") as fh:
                fh.write(json.dumps(r, default=float) + "\n")

    # ---- parts
    def _step_timed(self, d: float, prev: float) -> tuple[float, float | None]:
        """One step; (force after it, seconds until the display changed or None)."""
        self._mv_u(d)
        t0, changed = time.time(), None
        while time.time() - t0 < self.wait_s + self.change_grace_s:
            smp = self.gauge.latest()
            if smp and smp.t > t0 and smp.newton == smp.newton and abs(smp.newton - prev) >= 0.1:
                changed = smp.t - t0
                break
            time.sleep(0.01)
        if changed is not None:  # the display has shown this step: no need to wait it out again
            return self.gauge.read(after=time.time() + 0.1, n=3, timeout=4.0), changed
        f, _ = self._force()
        return f, changed

    def _approach(self) -> float:
        """If the pin is not already on the gauge, step in until it is. Returns the force."""
        f = self.gauge.read(after=time.time(), n=5)
        start = self._u()
        while f < START_N:
            if start - self._u() > APPROACH_MAX_MM:
                raise GaugeAbort(f"no contact within {APPROACH_MAX_MM} mm: jog the pin onto the gauge first")
            self._say(f"approaching: {f:.1f} N, {1000 * (start - self._u()):.0f} um in")
            self._mv_u(-STEP_MM)
            f, _ = self._force()
            self._row("approach", f)
        return f

    def _back_off_from_contact(self) -> tuple[float, float, float]:
        """From contact, step out (away from the gauge along the setup axis) until the gauge reads free twice. Each step times the
        display. Returns (free reading, contact Y by line fit, display delay s)."""
        f = self._approach()
        self._say(f"in contact at {f:.1f} N: stepping out to find where contact ends")
        pts, delays, zeros, moved = [(self._u(), f)], [], [], 0.0
        while len(zeros) < 2:
            if moved > MAX_BACKOFF_MM:
                raise GaugeAbort(f"still loaded after backing off {MAX_BACKOFF_MM} mm")
            try:
                f2, ch = self._step_timed(STEP_MM, f)
            except RuntimeError:
                f2, ch = None, None  # stepping out is always safe: keep going
            moved += STEP_MM
            self._row("back off", f2, delay_s=ch, dark=f2 is None)
            if f2 is None:
                if f <= DARK_LOW_N:  # dark after a low reading (f = last readable): let go
                    zeros.append(None)
                continue
            if ch is not None and f2 > 0.1:
                delays.append(ch)
            if f2 < START_N * 0.5 and f2 <= f + 0.05:
                zeros.append(f2)
            else:
                zeros = []
                pts.append((self._u(), f2))
            f = f2
        seen = [z for z in zeros if z is not None]
        free = float(np.median(seen)) if seen else 0.0
        if not seen:
            self._say("free reading not visible (display dark): taking free = 0.0 N, the gauge was zeroed free")
        loaded = [(y, v - free) for y, v in pts if CONTACT_N <= v - free <= SEARCH_MAX_N * 4]
        if len(loaded) >= 2:
            y, v = np.array(loaded).T
            k, c = np.polyfit(y, v, 1)
            y0 = float(-c / k) if k < 0 else float(pts[-1][0] + STEP_MM)
        else:
            y0 = float(pts[-1][0] + STEP_MM)
        delay = float(np.median(delays)) if delays else 0.5
        return free, y0, delay

    def _touch(self, phase: str, free: float, guess_y: float | None) -> float:
        """-Y in single steps to contact; return contact Y (rel) by line fit of the first
        loaded points (force = k * (y0 - y))."""
        if guess_y is not None and self._u() - guess_y > 0.075:
            self._mv_u((guess_y + 0.075) - self._u(), MOVE_FEED)
        pts, start = [], self._u()
        limit = (guess_y if guess_y is not None else self.contact_u) - DARK_PAST_MM
        while start - self._u() < 1.5:
            self._mv_u(-STEP_MM)
            f, w = self._force_in(limit)
            self._row(phase, f, wait_s=round(w, 2), dark=f is None)
            if f is None:
                continue
            if f - free >= CONTACT_N:
                pts.append((self._u(), f))
                if len(pts) >= 3 or f >= SEARCH_MAX_N:
                    break
        if not pts:
            raise GaugeAbort("no contact within 1.5 mm")
        return contact_from(pts, free)

    def _axis_search(self, free: float) -> dict:
        res, guess = [], None
        for dx in X_OFFSETS:
            self._say(f"axis search: {self.side} {dx:+.2f} mm")
            self._move(self.side, dx - self.pos[self.side], MOVE_FEED)
            y0 = self._touch(f"search x{dx:+.2f}", free, guess)
            res.append((dx, y0))
            guess = y0
            self._mv_u(CLEAR_MM + (y0 - self._u()), MOVE_FEED)
        x, y = np.array(res).T
        pairs = {}
        for dx, yy in res:
            pairs.setdefault(dx, []).append(yy)
        repeat = [abs(v[0] - v[1]) for v in pairs.values() if len(v) == 2]
        lin = np.polyfit(x, y, 1)
        quad = np.polyfit(x, y, 2)
        lin_rms = float(np.sqrt(np.mean((np.polyval(lin, x) - y) ** 2)))
        quad_rms = float(np.sqrt(np.mean((np.polyval(quad, x) - y) ** 2)))
        out = {"points": res, "tilt_deg": float(np.degrees(np.arctan(lin[0]))),
               "line_rms_mm": lin_rms, "curve_rms_mm": quad_rms,
               "repeat_mm_max": float(max(repeat)) if repeat else None}
        best_x = 0.0
        if quad[0] > 0 and quad_rms < 0.6 * lin_rms:  # contact furthest +Y at the axis: a peak
            out["kind"] = "round/point tip: peak marks the gauge axis"
            apex = float(-quad[1] / (2 * quad[0]))
            out["axis_x_mm"] = apex
            best_x = float(np.clip(apex, min(X_OFFSETS), max(X_OFFSETS)))
        else:
            out["kind"] = "flat tip: contact along a line, slope = tilt of the gauge face"
        out["load_x_mm"] = round(snap(self.side, best_x), 3)
        return out

    def _load(self, free: float, contact_y: float, name: str = "load", cap: float | None = None,
              step: float = STEP_MM, hold_s: float = 0.0) -> dict:
        cap = self.cap_n if cap is None else cap
        jump = JUMP_N * max(1.0, step / STEP_MM)
        self._say(f"{name}: stepping in to {cap:g} N in {1000 * step:.0f} um steps")
        self._mv_u((contact_y + 0.05) - self._u(), MOVE_FEED)
        ins, outs, prev, stop, hold = [], [], None, "cap", []
        blind, seen = 0, []  # seen: (u, force) of readable steps this cycle
        while True:
            self._mv_u(-step)
            try:
                f, w = self._force_in(contact_y - DARK_PAST_MM)
            except GaugeAbort as exc:
                if len(seen) < 3:
                    stop = f"display unreadable before 3 readable loaded steps: {exc}"
                    break
                (u1, f1), (u2, f2) = seen[-3], seen[-1]
                rate = max(0.0, (f2 - f1) / max(u1 - u2, 1e-9))  # N per mm in
                blind += 1
                pred = f2 + rate * (u2 - self._u())
                self._row(f"{name} in", None, blind=blind, predicted_N=round(pred, 2))
                self.state["msg"] = f"{name}: display unreadable, predicted {pred:.1f} N (blind step {blind})"
                if blind >= BLIND_MAX:
                    stop = f"display unreadable for {blind} steps (predicted {pred:.1f} N)"
                    break
                if pred + rate * step > BLIND_CAP_FRAC * cap:
                    break  # stop = "cap": the next step is predicted past it
                continue
            self._row(f"{name} in", f, wait_s=round(w, 2), dark=f is None)
            if f is None:
                continue
            blind = 0
            seen.append((self._u(), f))
            ins.append((contact_y - self._u(), f - free))
            if prev is not None and f - prev > jump:
                stop = f"force jumped {f - prev:.1f} N in one step"
                break
            # stop BEFORE a step that would pass the cap, judged by the last step's rise
            if f >= cap or (prev is not None and f + max(0.0, f - prev) > cap):
                break
            prev = f
            if contact_y - self._u() > MAX_PAST_MM:
                stop = f"{MAX_PAST_MM} mm past contact without reaching the cap"
                break
            self.state["msg"] = f"{name}: {f:.1f} N at {1000 * (contact_y - self._u()):.0f} um past contact"
        if hold_s and stop == "cap":
            t0 = time.time()
            while time.time() - t0 < hold_s:
                self.state["msg"] = f"{name}: holding still, {hold_s - (time.time() - t0):.0f} s left"
                time.sleep(HOLD_EVERY_S)
                try:
                    fh = self.gauge.read(after=time.time(), n=3)
                except RuntimeError:
                    continue
                hold.append((round(time.time() - t0, 2), fh - free))
                self._row(f"{name} hold", fh)
        self._say(f"{name}: stepping out ({stop})")
        while self._u() < contact_y + 0.05:
            self._mv_u(step)
            try:
                f, w = self._force()
            except RuntimeError:
                continue
            self._row(f"{name} out", f, wait_s=round(w, 2))
            outs.append((contact_y - self._u(), f - free))
        res = {"name": name, "cap_N": cap, "step_mm": step, "stop": stop, "in": ins, "out": outs}
        loaded = [(d, f) for d, f in ins if f > 1.0]
        if len(loaded) >= 3:
            d, f = np.array(loaded).T
            k = float(np.polyfit(d * 1000.0, f, 1)[0])  # N per um of commanded travel
            res.update(stiffness_N_per_um=k, compliance_um_per_N=1.0 / k if k else None)
        zero_out = [d for d, f in sorted(outs) if f <= 0.05]
        first_in = [d for d, f in sorted(ins) if f > 0.05]
        if zero_out and first_in:  # travel that did not come back
            res["unreturned_um"] = round(1000 * (max(zero_out) - (first_in[0] - step)), 1)
        if ins and outs:
            peak = max(f for _, f in ins)
            res["peak_N"] = peak
        if hold:
            res["hold"] = hold
            res["hold_drop_N"] = round(hold[0][1] - hold[-1][1], 2)
        return res

    def _engage(self, free: float, u_limit: float) -> float:
        """Step in until engaged (force > free + ENGAGE_N); never past u_limit."""
        dark = self.contact_u - DARK_PAST_MM
        f, _ = self._force_in(dark)
        while f is None or f < free + ENGAGE_N:
            if self._u() - STEP_MM < u_limit - 1e-9:
                raise GaugeAbort(f"centering: {CENTER_MAX_IN_MM} mm in without engaging")
            self._mv_u(-STEP_MM)
            f, _ = self._force_in(dark)
            self._row("center-in", f, dark=f is None)
        if f > free + CENTER_MAX_N:
            raise GaugeAbort(f"centering: {f:.1f} N on engaging (> {CENTER_MAX_N} N)")
        return f

    def _side(self, d: float, s0: float) -> float:
        if abs(self.pos[self.side] + d - s0) > CENTER_MAX_SIDE_MM + 1e-9:
            raise GaugeAbort(f"centering: more than {CENTER_MAX_SIDE_MM} mm sideways without finding the seat")
        self._move(self.side, d)
        f, _ = self._force()
        self._row("center-side", f)
        if f > CENTER_MAX_N:
            raise GaugeAbort(f"centering: {f:.1f} N on a side step (> {CENTER_MAX_N} N)")
        return f

    def _center(self, free: float, contact_u: float) -> dict:
        """Walk down into the tip's seat (see ENGAGE_N): returns where the seat is."""
        s0, u_limit = self.pos[self.side], contact_u - CENTER_MAX_IN_MM
        self._mv_u((contact_u + 0.05) - self._u(), MOVE_FEED)
        f = self._engage(free, u_limit)
        u_start, path, rounds = self._u(), [], 0
        while True:
            self._say(f"centering: {f:.1f} N at {self.side} {self.pos[self.side] - s0:+.3f} mm")
            way = None
            for d in (STEP_MM, -STEP_MM):
                f2 = self._side(d, s0)
                if f2 <= f - DROP_N:
                    way = d
                    break
                # back where it was; the force there now, not before the step: stepping back unloads
                # along the loop's hysteresis, so the old reading would make the other side look like a drop
                f = self._side(-d, s0)
            if way is None:
                break  # neither side lets go: seated
            rounds += 1
            path.append((round(self.pos[self.side] - s0, 4), round(u_start - self._u(), 4)))
            while f2 > free + ZERO_N:  # downhill until it lets go
                prev = f2
                f2 = self._side(way, s0)
                if f2 > prev + DROP_N:  # rising again: past the bottom of the seat, so one step back and stop
                    f2 = self._side(-way, s0)
                    break
            f = self._engage(free, u_limit)
        seat_side, seat_in = self.pos[self.side] - s0, u_start - self._u()
        out = {"seat_side_mm": round(seat_side, 4), "seat_in_mm": round(seat_in, 4), "rounds": rounds,
               "path": path, "side_axis": self.side, "force_at_seat_N": f}
        if abs(seat_side) > 1e-6:
            out["flank_deg"] = round(float(np.degrees(np.arctan2(seat_in, abs(seat_side)))), 1)
        self._mv_u(CLEAR_MM, MOVE_FEED)
        return out

    # ---- run
    def run(self) -> dict:
        svc = self.svc
        svc._begin("gauge test")
        self.state.update(running=True, msg="starting")
        folder = self.folder = self.out_root / time.strftime("%H%M%S-gauge")
        folder.mkdir(parents=True, exist_ok=True)
        self.rows, self.pos, self.wait_s, self.link = [], {"X": 0.0, "Y": 0.0}, self.min_wait_s * 2, None
        summary: dict = {"cap_N": self.cap_n, "step_mm": STEP_MM, "feed": FEED}
        try:
            self.link = svc._need_link()
            self.link.policy = Policy(LIMITS)
            if self.gauge.n_at is None:
                raise GaugeAbort("lock the gauge display first")
            free, y0, delay = self._back_off_from_contact()
            self.contact_u = y0
            self.wait_s = max(self.min_wait_s, delay + self.delay_margin_s)
            summary.update(free_N=free, first_contact_y=y0, display_delay_s=delay, wait_s=self.wait_s)
            self._mv_u((y0 + CLEAR_MM) - self._u(), MOVE_FEED)
            if self.method == "center":
                center = self._center(free, y0)
                summary["center"] = center
                self._say(f"seated at {self.side} {center['seat_side_mm']:+.3f} mm after {center['rounds']} rounds")
            else:
                axis = self._axis_search(free)
                summary["axis"] = axis
                self._move(self.side, axis["load_x_mm"] - self.pos[self.side], MOVE_FEED)
            y0 = self._touch("contact", free, None)
            self.contact_u = y0
            self._mv_u(CLEAR_MM + (y0 - self._u()), MOVE_FEED)
            cycles = []
            for name, frac, step, hold_s in CYCLES:
                c = self._load(free, y0, name, cap=self.cap_n * frac, step=step, hold_s=hold_s)
                cycles.append(c)
                summary["cycles"] = cycles  # in the summary as each finishes
                if c["stop"] != "cap":
                    break
            summary["load"] = cycles[0]
            summary["ok"] = True
        except Exception as exc:  # STOP, refusal, abort: leave the pin backed off if we can
            summary.update(ok=False, error=str(exc))
            self._say(f"stopped: {exc}")
            try:
                if not (svc.wd and svc.wd.tripped):
                    self._mv_u(CLEAR_MM, MOVE_FEED)
            except Exception:
                pass
        finally:
            if self.link is not None:
                self.link.policy = svc.jog_policy
            self._write(folder, summary)
            self.state.update(running=False)
            svc._end()
        k = summary.get("load", {}).get("stiffness_N_per_um")
        self._say("done: " + (f"stiffness {k:.3f} N/um" if k else summary.get("error", "see summary")))
        return summary

    def _write(self, folder: Path, summary: dict) -> None:
        if self.rows:
            with (folder / "readings.csv").open("w", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=sorted({k for r in self.rows for k in r}))
                w.writeheader()
                w.writerows(self.rows)
        (folder / "summary.json").write_text(json.dumps(summary, indent=2, default=float))
