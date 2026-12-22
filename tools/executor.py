"""Run test programs on the held machine connection with the live dial meter.

  run_suite(name, tests)  preflight EVERY test first, then run them back to back;
                          the first failure ends the suite (data so far is kept).

Per test directory:
  readings.csv   every reading / frame / prompt answer, with commanded position
  touch.csv      the touch-off approach curve(s)
  capture-*.csv  every-frame series + controller status during Capture windows
  marks.csv      move start/end times (latency, settling)
  frames/        a tilt-corrected dial snapshot per reading (evidence)
  summary.json   analysis result
Session-wide: touchoffs.csv (contact drift across tests), calibration.json.
"""
from __future__ import annotations

import csv
import json
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import cv2

import analyze
import exec_steps
from calib import Calibration
from camera import CameraFeed
from dialmeter import DIV_PER_REV, DialMeter, Reading, Unreadable, rectify
from grbl import GrblError
from policy import Limits, Refused
from program import (GOTO_MAX_MM, MOVING, Capture, GaugeDial, GoToStart, Hold, Listen, MarkStart, Move,
                     Path as PPath, Prompt, Read, Test, TickCal, TouchOff, TouchSpec, Trip, preflight)
from safety import SafetyAbort
from service import MachineService, snap

OVER_RANGE_DIV = 27.0  # past P0 into the tip: the indicator is near the end of its travel
AXES = "XYZ"


class Aborted(RuntimeError):
    pass


DIAL_STEPS = (Read, Hold, TouchOff, TickCal, Trip, GaugeDial)  # steps that read the dial


@dataclass
class TestData:
    test: Test
    dir: Path
    rows: list[dict] = field(default_factory=list)
    marks: list[tuple[float, str, str]] = field(default_factory=list)
    captures: dict[str, list[dict]] = field(default_factory=dict)
    touches: list[dict] = field(default_factory=list)
    extra: dict = field(default_factory=dict)
    p0_div: float | None = None
    sign: int = 1
    pos: dict[str, float] = field(default_factory=lambda: {a: 0.0 for a in AXES})
    reseeds0: int = 0  # the meter's re-seed count when the test started

    def depth(self) -> float:
        t = self.test.touch
        return self.pos[t.axis] * t.toward

    def into_div(self, div: float) -> float | None:
        return None if self.p0_div is None else self.sign * (div - self.p0_div)


class Executor:
    def __init__(self, svc: MachineService, cam: CameraFeed, meter: DialMeter, root: Path,
                 cal: Calibration, ask: Callable[[Prompt], float | None],
                 cal_paths: tuple[Path, ...] = (), gauge=None) -> None:
        self.svc, self.cam, self.meter, self.root = svc, cam, meter, root
        self.gauge = gauge  # the force-gauge display reader (G3); found on the camera if not given
        self.cal, self.ask, self.cal_paths = cal, ask, cal_paths
        self.abort = threading.Event()
        self.contact_mpos: dict[str, float] = {}
        self.state: dict = {"suite": None, "test": None, "step": 0, "steps": 0, "msg": "idle",
                            "hold": None, "results": [], "running": False}

    # ---- bookkeeping
    def _say(self, msg: str, **kw) -> None:
        self.state.update(msg=msg, **kw)
        self.svc.note(msg)

    def _check(self) -> None:
        if self.abort.is_set():
            raise Aborted("stopped by operator")
        link = self.svc.link
        if link is not None and link.watchdog is not None and link.watchdog.tripped:
            raise SafetyAbort(f"watchdog tripped ({link.watchdog.tripped})")
        g = self.meter.geometry
        if g is not None and self.meter.shift_px > 0.5 * g.R:
            raise Aborted(f"dial moved {self.meter.shift_px:.0f} px in the image (lost it): "
                          "re-aim the camera and click the dial")

    def stop(self) -> None:
        self.abort.set()

    # ---- suite
    def run_suite(self, name: str, tests: list[Test]) -> list[dict]:
        plans = [preflight(t, self.cal.settle_s, self.cal.n_frames) for t in tests]  # all, before motion
        self.abort.clear()
        if any(isinstance(s, DIAL_STEPS) for t in tests for s in t.steps):  # sound-only suites need no dial
            f = self.cam.latest()
            if f is None:
                raise Aborted("no camera frames: start the camera")
            if self.meter.geometry is None:
                self.meter.lock(f.gray)
        out = self.root / f"{time.strftime('%H%M%S')}-{name}"
        out.mkdir(parents=True, exist_ok=True)
        (out / "plan.json").write_text(json.dumps(
            [{"key": p.test.key, "moves": p.moves, "reads": p.reads, "prompts": p.prompts,
              "est_s": round(p.est_s), "max_depth_mm": p.max_depth_mm, "max_away_mm": p.max_away_mm,
              "max_lateral_mm": p.max_lateral_mm} for p in plans], indent=2))
        self.state.update(suite=name, results=[], running=True)
        results: list[dict] = []
        try:
            for i, t in enumerate(tests):
                res = self.run_test(t, out / f"{i + 1:02d}-{t.key}")
                results.append(res)
                self.state["results"] = results
                if not res["ok"]:
                    break
        finally:
            self.state.update(running=False, test=None, hold=None,
                              msg="suite finished" if all(r["ok"] for r in results) else "suite stopped")
        return results

    # ---- one test
    def _limits(self, t: Test) -> Limits:
        f, ts = t.fence, t.touch
        goto = [s for s in t.steps if isinstance(s, GoToStart)]
        if goto:  # an absolute drive across the homed box: the box (watchdog) is the real limit
            return Limits(10.0, GOTO_MAX_MM, max(f.max_feed, ts.fast_feed, *(g.xy_feed for g in goto)),
                          frozenset("XYZ"))
        axes = {ts.axis}
        if f.max_lateral_mm > 0 or f.max_lateral_clear_mm > 0:
            axes |= set(AXES) - {ts.axis, "Z"}
        if f.allow_z:
            axes.add("Z")
        span = f.max_out_mm + ts.backoff_mm + ts.max_travel_mm + 2.0
        return Limits(max(f.max_step_mm, ts.backoff_mm, ts.max_travel_mm), span,
                      max(f.max_feed, ts.fast_feed), frozenset(axes))

    def run_test(self, test: Test, d: Path) -> dict:
        d.mkdir(parents=True, exist_ok=True)
        (d / "frames").mkdir(exist_ok=True)
        td = TestData(test, d, reseeds0=self.meter.reseeds)
        td.extra.update(homed=self.svc.box is not None, box=self.svc.box, root=str(self.root),
                        audio_dir=str(self.audio_dir) if getattr(self, "audio_dir", None) else None)
        self.state.update(test=test.key, step=0, steps=len(test.steps), hold=None)
        self._say(f"{test.key}: {test.title}")
        ok, err = True, None
        moves = any(isinstance(s, MOVING) for s in test.steps)
        try:
            if moves:
                with self.svc.program(self._limits(test), test.key) as drv:
                    self._steps(td, drv)
            else:
                self._steps(td, None)
        except (Aborted, SafetyAbort, GrblError, Refused, RuntimeError) as exc:
            ok, err = False, str(exc)
            wd = self.svc.link.watchdog if self.svc.link else None
            if wd is not None and wd.tripped and wd.tripped not in err:
                err = f"{wd.tripped} ({err})"
            self._say(f"{test.key} FAILED: {exc}")
        self._write(td)
        try:
            summary = analyze.run(test.analysis, td, self.cal)
        except Exception as exc:  # analysis must not lose the data
            summary = {"headline": f"analysis failed: {exc!r}", "flags": ["ANALYSIS_ERROR"]}
        if ok and summary.get("calibration"):
            self.cal = self.cal.update(test.key, **summary["calibration"])
            self.cal.save(self.root / "calibration.json", *self.cal_paths)
        summary.update(ok=ok, error=err, key=test.key, title=test.title)
        (d / "summary.json").write_text(json.dumps(summary, indent=2, default=str))
        return {"key": test.key, "ok": ok, "error": err, "dir": str(d),
                "headline": summary.get("headline", ""), "flags": summary.get("flags", []),
                "plots": summary.get("plots", [])}

    def _steps(self, td: TestData, drv) -> None:
        t = td.test
        for i, s in enumerate(t.steps, 1):
            self._check()
            self.state["step"] = i
            if isinstance(s, TouchOff):
                self._touch(td, drv)
            elif isinstance(s, Move):
                self._move(td, drv, [s])
            elif isinstance(s, PPath):
                self._move(td, drv, list(s.moves))
            elif isinstance(s, Read):
                self._read_step(td, s)
            elif isinstance(s, Hold):
                self._hold(td, s)
            elif isinstance(s, Capture):
                self._capture(td, s)
            elif isinstance(s, Prompt):
                self._prompt(td, s)
            elif isinstance(s, Listen):
                self._listen(td, s)
            elif isinstance(s, TickCal):
                self._ticks(td)
            elif isinstance(s, (Trip, GaugeDial, MarkStart, GoToStart)):
                exec_steps.run(self, td, drv, s)
        for label in list(td.extra.get("_open_caps", {})):
            self._capture(td, Capture(label, False))

    # ---- primitives
    def _move(self, td: TestData, drv, moves: list[Move]) -> None:
        self._say(f"{td.test.key}: move " + ", ".join(f"{m.axis}{m.dist:+.3f}@F{m.feed:g}" for m in moves))
        td.marks.append((time.time(), "move_start", ";".join(f"{m.axis}{m.dist:+.4f}F{m.feed:g}" for m in moves)))
        if len(moves) == 1:
            drv.move(moves[0].axis, moves[0].dist, moves[0].feed)
        else:
            drv.path([(m.axis, m.dist, m.feed) for m in moves])
        td.marks.append((time.time(), "move_end", ""))
        for m in moves:
            td.pos[m.axis] += m.dist
        self._guard(td)

    def _read_step(self, td: TestData, s: Read) -> None:
        """A test reading. If the reader has nothing, the reading goes missing and the run
        goes on: every frame is in rec/, so it can be re-measured afterwards."""
        try:
            r = self._read(s.settle, s.n)
        except Unreadable as exc:
            td.marks.append((time.time(), "unreadable", f"{s.label}: {exc}"))
            self._say(f"{td.test.key}: {s.label} missing ({exc}) - continuing, frames are recorded")
            self._row(td, "read", s.label)
            return
        self._row(td, "read", s.label, r)

    def _guard(self, td: TestData) -> None:
        if self.meter.reseeds != td.reseeds0:  # not fatal: mark it, re-measure from rec/ afterwards
            td.marks.append((time.time(), "reader_reseed", "reader switched needle ends: ~30 div step"))
            td.reseeds0 = self.meter.reseeds
        s = self.meter.latest()
        if td.p0_div is not None and s is not None and s.div == s.div:
            v = td.into_div(s.div)
            if v is not None and v > OVER_RANGE_DIV:
                raise Aborted(f"indicator {v:.0f} div past P0: near the end of its travel")

    def _read(self, settle: float | None, n: int | None) -> Reading:
        wait = self.cal.settle_s if settle is None else settle
        return self.meter.read(after=time.time() + wait, n=n or self.cal.n_frames,
                               timeout=wait + 5.0)

    def _mpos(self) -> tuple[float, float, float] | tuple[None, None, None]:
        st = self.svc.link.status if self.svc.link else None
        return st.mpos if st else (None, None, None)

    def _row(self, td: TestData, kind: str, label: str, r: Reading | None = None,
             value: float | None = None, t: float | None = None, div: float | None = None,
             conf: float | None = None) -> dict:
        mx, my, mz = self._mpos()
        dv = r.div if r is not None else div
        row = {"seq": len(td.rows), "kind": kind, "label": label,
               "t": round(r.t1 if r is not None else (t or time.time()), 3),
               "rel_x": round(td.pos["X"], 4), "rel_y": round(td.pos["Y"], 4), "rel_z": round(td.pos["Z"], 4),
               "depth_mm": round(td.depth(), 4), "mpos_x": mx, "mpos_y": my, "mpos_z": mz,
               "div": None if dv is None else round(dv, 3),
               "into_div": None if dv is None or td.p0_div is None else round(td.into_div(dv), 3),
               "std_div": round(r.std, 3) if r is not None else None,
               "n": r.n if r is not None else (1 if dv is not None else 0),
               "conf": round(r.conf_min if r is not None else (conf or 0), 2),
               "value": value, "shift_px": round(self.meter.shift_px, 1)}
        td.rows.append(row)
        if kind == "read":
            self._snapshot(td, row["seq"])
            self._guard(td)
        return row

    def _snapshot(self, td: TestData, seq: int) -> None:
        f, g = self.cam.latest(), self.meter.geometry
        if f is None or g is None:
            return
        img = rectify(f.gray, g)
        img = cv2.resize(img, (400, 400)) if img.shape[0] > 400 else img
        cv2.imwrite(str(td.dir / "frames" / f"{seq:04d}.jpg"), img, [cv2.IMWRITE_JPEG_QUALITY, 85])

    def _hold(self, td: TestData, h: Hold) -> None:
        end = time.time() + h.seconds
        if h.every <= 0:
            buf = self.meter.tap()
            try:
                while time.time() < end:
                    self._check()
                    self.state["hold"] = {"label": h.label, "left_s": round(end - time.time(), 1)}
                    self._guard(td)
                    time.sleep(0.1)
            finally:
                self.meter.untap(buf)
                self.state["hold"] = None
                for s in buf:  # kept even when the hold is cut short
                    self._row(td, "frame", h.label, t=s.t, div=None if s.div != s.div else s.div,
                              conf=s.conf)
            return
        while time.time() < end:
            self._check()
            self.state["hold"] = {"label": h.label, "left_s": round(end - time.time(), 1)}
            r = self._read(0.0, min(self.cal.n_frames, 5))
            self._row(td, "read", h.label, r)
            time.sleep(max(0.0, h.every - (time.time() - r.t0)))
        self.state["hold"] = None

    def _capture(self, td: TestData, c: Capture) -> None:
        caps = td.extra.setdefault("_open_caps", {})
        if c.on:
            buf, status, stop = self.meter.tap(), [], threading.Event()

            def sample() -> None:
                while not stop.is_set():
                    st = self.svc.link.status if self.svc.link else None
                    if st is not None and (not status or status[-1]["t"] != st.t):
                        status.append({"t": round(st.t, 3), "state": st.state, "mx": st.mpos[0],
                                       "my": st.mpos[1], "mz": st.mpos[2]})
                    time.sleep(0.03)
            th = threading.Thread(target=sample, daemon=True)
            th.start()
            caps[c.label] = (buf, status, stop, th)
            return
        if c.label not in caps:
            return
        buf, status, stop, th = caps.pop(c.label)
        self.meter.untap(buf)
        stop.set()
        th.join(timeout=1)
        rows = [{"t": round(s.t, 3), "kind": "frame", "div": None if s.div != s.div else round(s.div, 3),
                 "into_div": None if s.div != s.div or td.p0_div is None else round(td.into_div(s.div), 3),
                 "conf": round(s.conf, 2)} for s in buf]
        rows += [{**s, "kind": "status"} for s in status]
        td.captures[c.label] = sorted(rows, key=lambda r: r["t"])

    def _prompt(self, td: TestData, p: Prompt) -> None:
        self._say(f"{td.test.key}: waiting for you - {p.text}")
        val = self.ask(p)
        self._check()
        self._row(td, "prompt", p.field or "continue", value=val)
        if p.field and (p.lo is not None or p.hi is not None):
            if val is None or (p.lo is not None and val < p.lo) or (p.hi is not None and val > p.hi):
                raise Aborted(f"{p.field} = {val} {p.unit} is outside {p.lo}..{p.hi} {p.unit}: stopped before moving")

    def _listen(self, td: TestData, s: Listen) -> None:
        self._say(f"{td.test.key}: listening {s.seconds:g} s - {s.label}")
        td.marks.append((time.time(), "listen_start", s.label))
        self.svc.note(f"SOUND start: {s.label}")
        end = time.time() + s.seconds
        while time.time() < end:
            self._check()
            self.state["hold"] = {"label": s.label, "left_s": round(end - time.time(), 1)}
            time.sleep(0.2)
        self.state["hold"] = None
        td.marks.append((time.time(), "listen_end", s.label))
        self.svc.note(f"SOUND end: {s.label}")

    def _ticks(self, td: TestData) -> None:
        f = self.cam.latest()
        if f is None:
            raise Aborted("no camera frame for the tick calibration")
        tc = self.meter.calibrate_ticks(f.gray)
        g = self.meter.geometry
        td.extra["ticks"] = {"found": tc.found, "spacing_deg": tc.spacing_deg,
                             "residual_div_rms": tc.residual_div_rms, "ok": tc.ok,
                             "hidden_by_needle": tc.hidden, "visible": DIV_PER_REV - tc.hidden,
                             "once_per_turn_div": tc.ecc_div, "once_per_turn_phase_deg": tc.ecc_phase_deg,
                             "raw_residual_div_rms": tc.raw_rms,
                             "tilt_ratio": g.tilt_ratio, "tilt_deg": g.tilt_deg,
                             "ellipse_ok": g.ellipse_ok, "angles": list(tc.angles)}
        img = cv2.cvtColor(rectify(f.gray, g), cv2.COLOR_GRAY2BGR)
        c = img.shape[0] / 2
        import math
        for a in tc.angles:
            r = math.radians(a)
            cv2.line(img, (int(c + 0.7 * g.R * math.sin(r)), int(c - 0.7 * g.R * math.cos(r))),
                     (int(c + 1.0 * g.R * math.sin(r)), int(c - 1.0 * g.R * math.cos(r))), (0, 0, 255), 1)
        cv2.imwrite(str(td.dir / "ticks.jpg"), img)

    # ---- the standard touch-off
    def _touch(self, td: TestData, drv) -> None:
        t: TouchSpec = td.test.touch
        ax, d = AXES.index(t.axis), t.toward
        self._say(f"{td.test.key}: touch-off - backing off {t.backoff_mm} mm")
        self._read(0.2, 3)  # needle must be readable before anything moves
        drv.move(t.axis, -d * t.backoff_mm, t.fast_feed)
        f1 = self._read(0.4, 5)
        f2 = self._read(0.1, 5)
        if abs(f1.div - f2.div) > 0.5:
            raise Aborted("needle not steady after backing off (tip loaded or camera unstable)")
        free = (f1.div + f2.div) / 2
        self.meter.set_center(free)  # the search moves at most a preload (<= 25 div) from here
        travel, fast = 0.0, 0.0
        curve: list[dict] = []
        last = self.contact_mpos.get(t.axis)
        if last is not None:
            togo = snap(t.axis, (last - drv.pos()[ax]) * d - t.approach_gap_mm)
            if 0 < togo <= t.max_travel_mm:
                self._say(f"{td.test.key}: touch-off - fast approach {togo:.3f} mm")
                drv.move(t.axis, d * togo, t.fast_feed)
                r = self._read(0.3, 3)
                if abs(r.div - free) >= t.contact_div:  # contact came toward us: start over slowly
                    drv.move(t.axis, -d * togo, t.fast_feed)
                    td.marks.append((time.time(), "touch_warn", "contact before fast approach end"))
                else:
                    travel = fast = togo
        contact_at = contact_mpos = None
        self._say(f"{td.test.key}: touch-off - seeking contact")
        td.extra["touch_partial"] = curve  # written out if the touch-off is cut short
        while True:
            self._check()
            step = t.step_mm if contact_at is not None else t.seek_step_mm
            if travel + step > t.max_travel_mm + 1e-9:
                raise Aborted(f"no contact within {t.max_travel_mm} mm: jog the pin closer to what it touches (the dial tip, or the block)")
            drv.move(t.axis, d * step, t.feed if contact_at is not None else t.fast_feed / 2)
            travel += step
            r = self._read(0.15, 3)
            rise = r.div - free
            mp = drv.pos()
            curve.append({"travel_mm": round(travel, 4), "rise_div": round(rise, 3),
                          "conf": round(r.conf_min, 2), "mpos": mp[ax]})
            if contact_at is None and abs(rise) >= t.contact_div:
                if fast == 0 and travel <= step + 1e-9:
                    raise Aborted("contact on the very first step: the tip was still loaded "
                                  "after backing off - back off further by hand")
                contact_at, contact_mpos = travel, mp[ax]
            if contact_at is not None and abs(rise) >= t.preload_div:
                break
        td.extra.pop("touch_partial", None)
        td.sign = 1 if rise > 0 else -1
        p0 = self._read(None, None)
        self.meter.set_center(p0.div)  # every later reading in this test is within a half-turn of P0
        td.p0_div = p0.div
        td.pos = {a: 0.0 for a in AXES}
        p0_mpos = drv.pos()[ax]
        self.contact_mpos[t.axis] = contact_mpos
        rec = {"test": td.test.key, "t": round(time.time(), 3), "axis": t.axis, "free_div": round(free, 3),
               "contact_mpos": contact_mpos, "p0_mpos": p0_mpos,
               "contact_to_p0_mm": round(abs(p0_mpos - contact_mpos), 4),
               "p0_div": round(p0.div, 3), "p0_std": round(p0.std, 3), "sign": td.sign,
               "fast_mm": round(fast, 4), "steps": len(curve), "curve": curve}
        td.touches.append(rec)
        self._row(td, "touch", "P0", p0)
        path = self.root / "touchoffs.csv"
        new = not path.exists()
        with path.open("a", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=[k for k in rec if k != "curve"])
            if new:
                w.writeheader()
            w.writerow({k: v for k, v in rec.items() if k != "curve"})
        self._say(f"{td.test.key}: P0 set - contact at {contact_mpos:.3f}, preload {abs(rise):.1f} div")

    # ---- files
    def _write(self, td: TestData) -> None:
        if td.rows:
            with (td.dir / "readings.csv").open("w", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=list(td.rows[0]))
                w.writeheader()
                w.writerows(td.rows)
        if td.touches:
            with (td.dir / "touch.csv").open("w", newline="") as fh:
                w = csv.writer(fh)
                w.writerow(["touch", "travel_mm", "rise_div", "conf", "mpos"])
                for k, rec in enumerate(td.touches):
                    for c in rec["curve"]:
                        w.writerow([k, c["travel_mm"], c["rise_div"], c["conf"], c["mpos"]])
        if td.extra.get("touch_partial"):
            with (td.dir / "touch-partial.csv").open("w", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=["travel_mm", "rise_div", "conf", "mpos"])
                w.writeheader()
                w.writerows(td.extra["touch_partial"])
        for label, rows in td.captures.items():
            keys = ["t", "kind", "div", "into_div", "conf", "state", "mx", "my", "mz"]
            with (td.dir / f"capture-{label.replace(' ', '_')}.csv").open("w", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=keys, extrasaction="ignore")
                w.writeheader()
                w.writerows(rows)
        with (td.dir / "marks.csv").open("w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["t", "kind", "detail"])
            w.writerows(td.marks)
