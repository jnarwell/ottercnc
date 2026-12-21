"""Run-time side of the steps added for M5b (Trip), G3 (GaugeDial) and H1 (MarkStart, GoToStart).

Kept out of executor.py so that file stays the core loop. Every function here gets the
Executor (its primitives: _move, _read, _row, _check, _say, ask), the test's TestData and the
program's Driver.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from dialmeter import Unreadable
from program import (GOTO_MAX_MM, GaugeDial, GoToStart, MarkStart, Move, Prompt, Read, Trip, away, into,
                     trip_legs, trip_prep)

if TYPE_CHECKING:
    from executor import Executor, TestData

AXES = "XYZ"
TRAVEL_MARGIN_MM = 2.0  # a trip must leave this much before the homed box edge
CLEAR_MAX_MM = 300.0  # largest clear travel the operator may type when not homed
G3_CONTACT_N = 0.3  # above the free reading
G3_START_N = 0.5  # the pin counts as ON the gauge at this
G3_JUMP_N = 10.0  # a jump bigger than this in one 0.025 mm step: something slipped
G3_PAIR_FRAMES = 3
GOTO_Z_SLOW_MM, GOTO_Z_SLOW_FEED = 2.0, 100.0


def run(ex: "Executor", td: "TestData", drv, s) -> None:
    if isinstance(s, Trip):
        trip(ex, td, drv, s)
    elif isinstance(s, GaugeDial):
        GaugeDialRun(ex, td, drv, s).run()
    elif isinstance(s, MarkStart):
        mark_start(ex, td, drv, s)
    elif isinstance(s, GoToStart):
        goto_start(ex, td, drv, s)


def _aborted(msg: str) -> Exception:
    from executor import Aborted
    return Aborted(msg)


def _sign(td: "TestData") -> str:
    t = td.test.touch
    return f"{t.axis}{'+' if t.toward > 0 else '-'}"


# ---- M5b: trips away and back ------------------------------------------------------------------
def available_away_mm(ex: "Executor", td: "TestData", drv) -> float:
    """Travel available moving AWAY from the tip from where the pin is now. Homed: from the
    homed box (keep-out zones cut off, ends kept off). Not homed: what the operator typed."""
    t = td.test.touch
    box = ex.svc.box
    if box is not None:
        here = drv.pos()["XYZ".index(t.axis)]
        lo, hi = box[t.axis]
        room = (here - lo) if t.toward > 0 else (hi - here)  # away = -toward
        return max(0.0, room - TRAVEL_MARGIN_MM)
    if "clear_mm" not in td.extra:
        p = Prompt(f"The machine is not homed, so the test cannot check the travel itself. Look behind "
                   f"the pin (moving it AWAY from the indicator, {t.axis}{'+' if t.toward < 0 else '-'}) "
                   f"and type how many mm are clear. Trips longer than that are skipped.",
                   "clear_mm", "mm", 0.0, CLEAR_MAX_MM)
        ex._prompt(td, p)
        td.extra["clear_mm"] = float(td.rows[-1]["value"])
    return float(td.extra["clear_mm"]) - TRAVEL_MARGIN_MM


def trip(ex: "Executor", td: "TestData", drv, s: Trip) -> None:
    room = available_away_mm(ex, td, drv)
    if s.dist > room + 1e-9:
        td.marks.append((time.time(), "trip_skipped", f"{s.label}: needs {s.dist:g} mm, {room:.1f} mm available"))
        td.extra.setdefault("skipped", []).append({"trip": s.label, "dist": s.dist, "available_mm": round(room, 1)})
        ex._row(td, "skip", f"trip {s.label}", value=round(room, 2))
        ex._say(f"{td.test.key}: trip {s.label} skipped ({room:.1f} mm available)")
        return
    out, back = trip_legs(td.test.touch, s)
    ex._move(td, drv, trip_prep(td.test.touch))
    ex._read_step(td, Read(f"pre {s.label}"))
    ex._say(f"{td.test.key}: trip {s.label}")
    ex._move(td, drv, out)
    if s.wait_s:
        end = time.time() + s.wait_s
        while time.time() < end:
            ex._check()
            ex.state["hold"] = {"label": f"waiting at {s.dist:g} mm", "left_s": round(end - time.time(), 1)}
            time.sleep(0.2)
        ex.state["hold"] = None
    ex._move(td, drv, back)
    ex._read_step(td, Read(f"return {s.label}"))


class _ReadNow:
    """A Read with the calibrated settle and frame count (the executor's Read, built here)."""

    def __init__(self, label: str) -> None:
        self.label, self.settle, self.n = label, None, None


# ---- H1: homing series start point -------------------------------------------------------------
def _start_file(ex: "Executor", td: "TestData") -> Path:
    return Path(ex.root) / f"h1-start-{_sign(td)}.json"


def _need_homed(ex: "Executor", what: str) -> dict:
    if ex.svc.box is None:
        raise _aborted(f"{what} needs the machine homed: press Home first")
    return ex.svc.box


def mark_start(ex: "Executor", td: "TestData", drv, s: MarkStart) -> None:
    _need_homed(ex, "the homing reference")
    t = td.test.touch
    ax = AXES.index(t.axis)
    here = drv.pos()
    p0 = [here[i] - td.pos[a] for i, a in enumerate(AXES)]  # P0 in machine coordinates
    start = list(p0)
    start[ax] -= t.toward * s.away_mm
    rec = {"series": f"{td.dir.parent.name}/{td.dir.name}", "t": round(time.time(), 3),
           "p0_mpos": [round(v, 4) for v in p0], "start_mpos": [round(v, 4) for v in start],
           "away_mm": s.away_mm, "axis": t.axis, "toward": t.toward, "box": ex.svc.box}
    _start_file(ex, td).write_text(json.dumps(rec, indent=2))
    td.extra["h1_start"] = rec
    ex._say(f"{td.test.key}: start point stored at {start}")


def goto_start(ex: "Executor", td: "TestData", drv, s: GoToStart) -> None:
    box = _need_homed(ex, "driving to the stored start point")
    f = _start_file(ex, td)
    if not f.exists():
        raise _aborted("no homing reference yet: run the H1 reference test first")
    rec = json.loads(f.read_text())
    t = td.test.touch
    target = list(rec["start_mpos"])
    target[AXES.index(t.axis)] -= t.toward * s.extra_away_mm
    for i, a in enumerate(AXES):
        lo, hi = box[a]
        if not lo <= target[i] <= hi:
            raise _aborted(f"stored start {a}{target[i]:.3f} is outside the homed box {lo:.1f}..{hi:.1f}")
    here = drv.pos()
    if max(abs(target[i] - here[i]) for i in range(3)) > GOTO_MAX_MM:
        raise _aborted(f"stored start is more than {GOTO_MAX_MM:g} mm away: refusing")
    td.extra["h1_start"] = rec
    td.extra["goto_from"] = list(here)
    ex._say(f"{td.test.key}: driving to the stored start {target}")
    dz = target[2] - here[2]
    if dz > 0:  # the pin is below the start height: up first
        ex._move(td, drv, _chunks("Z", dz, s.z_feed))
    xy = _chunks("X", target[0] - here[0], s.xy_feed) + _chunks("Y", target[1] - here[1], s.xy_feed)
    if xy:
        ex._move(td, drv, xy)
    if dz < 0:  # down onto the start height, the last part slowly
        fast = min(0.0, dz + GOTO_Z_SLOW_MM)
        ex._move(td, drv, _chunks("Z", fast, s.z_feed) + _chunks("Z", dz - fast, GOTO_Z_SLOW_FEED))
    td.extra["goto_to"] = list(drv.pos())
    td.pos = {a: 0.0 for a in AXES}


def _chunks(axis: str, d: float, feed: float, cap: float = 10.0) -> list[Move]:
    out, left = [], round(d, 4)
    while abs(left) > 1e-9:
        part = max(-cap, min(cap, left))
        out.append(Move(axis, round(part, 4), feed))
        left = round(left - part, 4)
    return out


# ---- G3: force gauge + dial on the spindle -----------------------------------------------------
def find_gauge(ex: "Executor"):
    """The server's gauge reader. Passed in as Executor(gauge=...) when the server does that;
    until then, the reader subscribed to the same camera is found among its listeners."""
    if ex.gauge is not None:
        return ex.gauge
    from gaugeread import GaugeReader
    for cb in getattr(ex.cam, "_listeners", []):
        owner = getattr(cb, "__self__", None)
        if isinstance(owner, GaugeReader):
            ex.gauge = owner
            return owner
    return None


class GaugeDialRun:
    def __init__(self, ex: "Executor", td: "TestData", drv, s: GaugeDial) -> None:
        self.ex, self.td, self.drv, self.s = ex, td, drv, s
        self.t = td.test.touch
        self.g = None
        self.dial0: float | None = None
        self.log = td.dir / "g3-steps.jsonl"

    # -- instruments
    def _pair(self, after: float, n: int = G3_PAIR_FRAMES, timeout: float = 5.0) -> tuple[float, float, list[int]]:
        """(force N, dial div) as medians over the first n camera frames after `after` that BOTH
        readers read. Same frame index = same picture, so the two numbers are simultaneous."""
        end = time.time() + timeout
        buf = self.ex.meter.tap()
        try:
            while True:
                dial = {x.idx: x.div for x in list(buf) if x.t > after and x.div == x.div}  # after >= now
                gauge = {x.idx: x.newton for x in self.g.series[-200:] if x.t > after and x.newton == x.newton}
                both = sorted(set(dial) & set(gauge))
                if len(both) >= n:
                    both = both[:n]
                    f = float(np.median([gauge[i] for i in both]))
                    d = float(np.median([dial[i] for i in both]))
                    self.ex.meter.set_center(d)  # the window follows the spindle: no half-turn wrap
                    return f, d, both
                if time.time() > end:
                    raise Unreadable(f"gauge and dial not both readable: {len(both)}/{n} shared frames, "
                                     f"{len(gauge)} gauge / {len(dial)} dial frames in {timeout:g}s")
                self.ex._check()
                time.sleep(0.03)
        finally:
            self.ex.meter.untap(buf)

    def _step(self, dist_into: float, phase: str) -> tuple[float, float]:
        self.ex._move(self.td, self.drv, [into(self.t, dist_into, self.s.feed)] if dist_into > 0
                      else [away(self.t, -dist_into, self.s.feed)])
        f, d, idx = self._pair(time.time() + self.s.wait_s)
        self._record(phase, f, d, idx)
        return f, d

    def _record(self, phase: str, f: float, d: float, idx: list[int]) -> None:
        ex, td = self.ex, self.td
        row = ex._row(td, "gauge", phase, value=round(f, 2), div=d)
        ex._snapshot(td, row["seq"])
        rec = {"seq": row["seq"], "t": row["t"], "phase": phase, "depth_mm": row["depth_mm"],
               "force_N": round(f, 2), "dial_div": round(d, 3), "frames": idx,
               "mpos": [row["mpos_x"], row["mpos_y"], row["mpos_z"]]}
        with self.log.open("a") as fh:  # on disk as it happens: a STOP keeps every step
            fh.write(json.dumps(rec) + "\n")
        if self.dial0 is not None and abs(d - self.dial0) > self.s.dial_max_div + 5:
            raise _aborted(f"dial moved {d - self.dial0:+.1f} div from the start: past its safe range")

    def _dial_moved(self, d: float) -> float:
        return abs(d - self.dial0)

    # -- parts
    def seat(self) -> float:
        """From ON the gauge, step out until it reads free twice. Returns the free force."""
        f, d, idx = self._pair(time.time())
        self.dial0 = d
        self._record("start", f, d, idx)
        if f < G3_START_N:
            raise _aborted(f"gauge reads {f:.1f} N: jog the pin ONTO the gauge (a few N) before starting, "
                           "so the spindle never drags the dial through a free approach")
        zeros, moved = [], 0.0
        while len(zeros) < 2:
            if moved + 0.025 > self.s.max_backoff_mm + 1e-9:
                raise _aborted(f"still loaded after backing off {self.s.max_backoff_mm} mm")
            f2, _ = self._step(-0.025, "back off")
            moved += 0.025
            zeros = zeros + [f2] if f2 < G3_START_N * 0.5 and f2 <= f + 0.05 else []
            f = f2
        free = float(np.median(zeros))
        self.td.extra["g3"] = {"free_N": free, "backoff_mm": moved, "dial_start_div": self.dial0,
                               "cycles": []}
        return free

    def cycle(self, free: float, name: str, frac: float, step: float, hold_s: float) -> dict:
        s = self.s
        cap = s.cap_n * frac
        jump = G3_JUMP_N * max(1.0, step / 0.025)
        start = self.td.depth()
        contact, prev, stop = None, None, "cap"
        self.ex._say(f"{self.td.test.key}: {name}: stepping in to {cap:g} N in {1000 * step:.0f} um steps")
        while True:
            depth = self.td.depth() - start
            limit = s.max_approach_mm if contact is None else contact + s.max_past_mm
            if depth + step > limit + 1e-9:
                stop = (f"no contact within {s.max_approach_mm} mm" if contact is None
                        else f"{s.max_past_mm} mm past contact without reaching the cap")
                break
            f, d = self._step(step, f"{name} in")
            if contact is None and f - free >= G3_CONTACT_N:
                contact = self.td.depth() - start
            if prev is not None and f - prev > jump:
                stop = f"force jumped {f - prev:.1f} N in one step"
                break
            if self._dial_moved(d) >= s.dial_max_div:
                stop = f"dial moved {self._dial_moved(d):.0f} div (its safe range)"
                break
            if f >= cap or (prev is not None and f + max(0.0, f - prev) > cap):
                break
            prev = f
        if hold_s and stop == "cap":
            end = time.time() + hold_s
            while time.time() < end:
                self.ex._check()
                self.ex.state["hold"] = {"label": f"{name} hold", "left_s": round(end - time.time(), 1)}
                f, d, idx = self._pair(time.time() + 0.5)
                self._record(f"{name} hold", f, d, idx)
            self.ex.state["hold"] = None
        self.ex._say(f"{self.td.test.key}: {name}: stepping out ({stop})")
        while self.td.depth() - start >= 0.0125:  # back to where the cycle started (whole steps)
            self._step(-min(step, round(self.td.depth() - start, 4)), f"{name} out")
        res = {"name": name, "cap_N": cap, "step_mm": step, "stop": stop, "contact_mm": contact}
        self.td.extra["g3"]["cycles"].append(res)
        return res

    def run(self) -> None:
        self.g = find_gauge(self.ex)
        if self.g is None:
            raise _aborted("no force-gauge reader on this camera: the server has to hand it to the executor")
        if self.g.n_at is None:
            frame = self.ex.cam.latest()
            try:
                self.g.lock(frame.gray)
            except (RuntimeError, AttributeError) as exc:
                raise _aborted(f"gauge display not found ({exc}): lock the gauge first") from exc
        free = self.seat()
        for name, frac, step, hold_s in self.s.cycles:
            c = self.cycle(free, name, frac, step, hold_s)
            if c["stop"] != "cap" and not c["stop"].startswith("dial moved"):
                break
