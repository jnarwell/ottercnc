"""Acoustic feed governor: opt-in, per run. It can only ever LOWER the feed override.

The rule (FeedGovernor.decide, evaluated every PERIOD_S while a real cut is running and not held):
  * metric = the live acoustic feature it watches: "chatter_db" (default: strong non-harmonic
    peaks vs tooth-pass harmonics, acoustic.py) or "broadband_db" (engagement / overload).
  * threshold = learned from THIS job's air cut (router ON at the cut's dial): the 99th
    percentile of the metric during the air cut + MARGIN_DB, never below MIN_THRESHOLD; or a
    value the operator sets for the run.
  * DOWN: metric > threshold on TRIGGER_N consecutive evaluations, and at least DOWN_EVERY_S
    since the last change -> feed override -10 % (to the floor exactly if closer). Floor
    FLOOR_PCT; an operator already at or below the floor is never lowered.
  * UP: metric < threshold - HYST_DB continuously for QUIET_S, and QUIET_S since the last
    change -> +10 % toward the operator's setting, never above it.
  * otherwise nothing. No audio, stale audio (> STALE_S), no spindle heard or no threshold:
    nothing, and the reason is shown. A held or paused job: nothing.

It acts only through JobRunner.feed(op, source="governor"), the same realtime override bytes
the operator's buttons send, and JobRunner refuses any governor step that would end above the
operator's setting or is not a relative step. It never sends motion, hold, resume or stop.
Every change is a note in the session log (the serial log) with the value, threshold and why.
"""
from __future__ import annotations

import threading
import time
from typing import Callable

import numpy as np

STEP_PCT = 10
FLOOR_PCT = 50
TRIGGER_N = 3
DOWN_EVERY_S = 1.0
QUIET_S = 3.0
HYST_DB = 3.0
STALE_S = 0.5
PERIOD_S = 0.1
METRICS = ("chatter_db", "broadband_db")
MARGIN_DB = {"chatter_db": 6.0, "broadband_db": 10.0}
MIN_THRESHOLD = {"chatter_db": -20.0, "broadband_db": -200.0}
BASELINE_MIN_FRAMES = 40
BASELINE_HEARD_FRAC = 0.8  # the spindle must be heard in most air-cut frames, not now and then
SPEED_TOL = 0.05  # a detection more than 5 % off the air cut's spindle speed is not the spindle
# (2026-12-19 idle recording, router off: the detector fired on 12 % of frames at 7.4-11.6k rpm)
OPS = {"-10": -10, "-1": -1, "+10": 10, "+1": 1}


def apply_ops(pct: int, ops: list[str]) -> int:
    return pct + sum(OPS[o] for o in ops)


def ops_for(delta: int) -> list[str]:
    """Relative override steps for a change of delta %: tens first, then ones."""
    s = "+" if delta > 0 else "-"
    d = abs(delta)
    return [f"{s}10"] * (d // 10) + [f"{s}1"] * (d % 10)


class FeedGovernor:
    def __init__(self, threshold: float | None, metric: str = "chatter_db", source: str = "",
                 spindle_hz: float | None = None) -> None:
        if metric not in METRICS:
            raise ValueError(f"metric: one of {', '.join(METRICS)}")
        self.threshold, self.metric, self.source = threshold, metric, source
        self.spindle_hz = spindle_hz  # learned from the air cut; None = any detection counts
        self.over_n = 0
        self.quiet_since: float | None = None
        self.last_change = -1e9

    def decide(self, now: float, feat: dict | None, current: int, operator: int) -> tuple[list[str], str]:
        """(ops, why). ops is [] or a list of relative steps that moves current toward
        [min(floor, operator), operator]; never beyond either end."""
        if feat is None:
            self._reset()
            return [], "no audio: governor idle, feed left as it is"
        if now - float(feat.get("t", 0.0)) > STALE_S:
            self._reset()
            return [], f"audio stale ({now - float(feat.get('t', 0.0)):.1f} s): governor idle"
        if self.threshold is None:
            self._reset()
            return [], "no threshold (no air-cut baseline with the router on, none set): governor idle"
        v = feat.get(self.metric)
        if v is None or (self.metric == "chatter_db" and feat.get("spindle_hz") is None):
            self._reset()
            return [], "spindle not heard: governor idle"
        hz = feat.get("spindle_hz")
        if self.spindle_hz and (hz is None or abs(float(hz) - self.spindle_hz) > SPEED_TOL * self.spindle_hz):
            self._reset()
            return [], (f"spindle not at the air cut's speed ({self.spindle_hz * 60:.0f} rpm): governor idle")
        v = float(v)
        name = "chatter" if self.metric == "chatter_db" else "engagement"
        th = self.threshold
        if v > th:
            self.over_n += 1
            self.quiet_since = None
        else:
            self.over_n = 0
            if v < th - HYST_DB:
                self.quiet_since = now if self.quiet_since is None else self.quiet_since
            else:
                self.quiet_since = None
        floor = min(FLOOR_PCT, operator)
        if self.over_n >= TRIGGER_N:
            if current <= floor:
                return [], f"{name} {v:.1f} dB > {th:.1f} dB but already at the floor ({current}%)"
            if now - self.last_change < DOWN_EVERY_S:
                return [], f"{name} {v:.1f} dB > {th:.1f} dB: waiting {DOWN_EVERY_S:g} s between steps"
            target = max(floor, current - STEP_PCT)
            self.last_change = now
            return ops_for(target - current), (f"{name} {v:.1f} dB > threshold {th:.1f} dB for "
                                               f"{self.over_n} frames")
        if self.quiet_since is not None and current < operator:
            quiet = now - self.quiet_since
            if quiet >= QUIET_S and now - self.last_change >= QUIET_S:
                target = min(operator, current + STEP_PCT)
                self.last_change = now
                return ops_for(target - current), (f"{name} {v:.1f} dB < {th - HYST_DB:.1f} dB for "
                                                   f"{quiet:.1f} s: back toward your {operator}%")
            return [], f"{name} {v:.1f} dB quiet {quiet:.1f} s (needs {QUIET_S:g} s)"
        return [], f"{name} {v:.1f} dB (threshold {th:.1f} dB)"

    def _reset(self) -> None:
        self.over_n = 0
        self.quiet_since = None


class Baseline:
    """Metric values heard during an air cut (router on, no contact)."""

    def __init__(self) -> None:
        self.frames: list[dict] = []

    def add(self, feat: dict) -> None:
        self.frames.append(feat)

    def threshold(self, metric: str = "chatter_db") -> tuple[float | None, str]:
        heard = self._heard(metric)
        need = max(BASELINE_MIN_FRAMES, int(BASELINE_HEARD_FRAC * len(self.frames)))
        if len(heard) < need:
            return None, (f"air cut: spindle heard steadily in {len(heard)} of {len(self.frames)} frames "
                          f"(need {need}): run the air cut with the router ON at the cut's dial")
        p99 = float(np.percentile([float(f[metric]) for f in heard], 99))
        th = max(p99 + MARGIN_DB[metric], MIN_THRESHOLD[metric])
        return th, (f"air cut: {metric} p99 {p99:.1f} dB over {len(heard)} frames + {MARGIN_DB[metric]:g} dB"
                    + (f", raised to the minimum {MIN_THRESHOLD[metric]:g} dB" if th > p99 + MARGIN_DB[metric] else ""))


    def spindle_hz(self) -> float | None:
        """The air cut's spindle frequency: the median of the detections."""
        hz = [float(f["spindle_hz"]) for f in self.frames if f.get("spindle_hz") is not None]
        return float(np.median(hz)) if hz else None

    def _heard(self, metric: str) -> list[dict]:
        """Frames with the spindle detected near the run's median speed (stray hits are not)."""
        med = self.spindle_hz()
        if med is None:
            return []
        return [f for f in self.frames if f.get(metric) is not None and f.get("spindle_hz") is not None
                and abs(float(f["spindle_hz"]) - med) <= SPEED_TOL * med]


class GovernorLoop:
    """Wires FeedGovernor to a JobRunner and an audio feed. JobRunner calls begin() when a run
    starts and end() when it ends; a thread evaluates the rule every period_s in between."""

    def __init__(self, jobs, audio, note: Callable[[str], None], period_s: float = PERIOD_S,
                 metric: str = "chatter_db") -> None:
        self.jobs, self.audio, self.note, self.period_s, self.metric = jobs, audio, note, period_s, metric
        self.baselines: dict[str, dict] = {}
        self.events: list[dict] = []
        self._gov: FeedGovernor | None = None
        self._base: Baseline | None = None
        self._job_id: str | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.why = "off"
        self.enabled = False

    # ---- run lifecycle (called by JobRunner)
    def begin(self, mode: str, job_id: str | None, enabled: bool, threshold: float | None = None) -> None:
        self.end()
        self.events, self._job_id, self.enabled = [], job_id, bool(enabled and mode == "real")
        self._gov, self._base = None, None
        if mode == "air" and job_id is not None:
            self._base = Baseline()
            self.why = "air cut: listening for the baseline"
        elif self.enabled:
            src, hz = "set for this run", None
            if job_id in self.baselines:
                hz = self.baselines[job_id].get("spindle_hz")
                if threshold is None:
                    threshold, src = self.baselines[job_id]["threshold"], self.baselines[job_id]["why"]
            self._gov = FeedGovernor(threshold, self.metric, src, spindle_hz=hz)
            self.why = (f"on: threshold {threshold:.1f} dB ({src})" if threshold is not None else
                        "on, but no threshold (no air-cut baseline with the router on, none set): idle")
            self.note(f"GOVERNOR on for {job_id}: {self.why}")
        else:
            self.why = "off for this run"
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def end(self) -> None:
        self._stop.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=2)
        self._thread = None
        if self._base is not None and self._job_id is not None:
            th, why = self._base.threshold(self.metric)
            if th is not None:
                self.baselines[self._job_id] = {"threshold": th, "why": why, "t": time.time(),
                                                "spindle_hz": self._base.spindle_hz()}
            self.why = why if th is None else f"baseline learned: {th:.1f} dB ({why})"
            self.note(f"GOVERNOR {self._job_id}: {self.why}")
            self._base = None
        if self._gov is not None:
            self.note(f"GOVERNOR off: {len(self.events)} change(s) this run")
            self._gov = None

    # ---- loop
    def _latest(self) -> dict | None:
        try:
            return self.audio.latest() if self.audio is not None else None
        except Exception:
            return None

    def _loop(self) -> None:
        while not self._stop.wait(self.period_s):
            try:
                self._tick()
            except Exception as exc:  # a governor bug must never touch the run
                self.why = f"governor error, idle: {exc!r}"

    def _tick(self) -> None:
        prog = self.jobs.prog
        link = self.jobs.svc.link
        held = bool(link and link.status and link.status.state.startswith("Hold"))
        f = self._latest()
        if self._base is not None:
            if prog.get("state") == "running" and f is not None and time.time() - f.get("t", 0) <= STALE_S:
                self._base.add(f)
            return
        g = self._gov
        if g is None:
            return
        if prog.get("state") != "running" or held:
            self.why = "job not running (held, paused or starting): idle"
            return
        cur, op_pct = self.jobs.feed_req, self.jobs.feed_operator
        ops, why = g.decide(time.time(), f, cur, op_pct)
        self.why = why
        if not ops:
            return
        try:
            for o in ops:
                self.jobs.feed(o, source="governor")
        except Exception as exc:  # refused (job ended, operator changed it): log, do nothing else
            self.note(f"GOVERNOR step refused: {exc}")
            return
        ev = {"t": time.time(), "from": cur, "to": self.jobs.feed_req, "operator": op_pct, "why": why,
              "line": prog.get("src")}
        self.events.append(ev)
        self.note(f"GOVERNOR feed {cur}% -> {ev['to']}% (operator {op_pct}%): {why}")

    def status(self) -> dict:
        g = self._gov
        return {"enabled": self.enabled, "active": g is not None, "metric": self.metric,
                "threshold": None if g is None else g.threshold, "why": self.why,
                "audio": self.audio is not None, "events": self.events[-20:],
                "baselines": {k: {kk: vv for kk, vv in v.items()} for k, v in self.baselines.items()},
                "rule": {"step_pct": STEP_PCT, "floor_pct": FLOOR_PCT, "trigger_n": TRIGGER_N,
                         "down_every_s": DOWN_EVERY_S, "quiet_s": QUIET_S, "hyst_db": HYST_DB,
                         "stale_s": STALE_S, "margin_db": MARGIN_DB[self.metric],
                         "min_threshold_db": MIN_THRESHOLD[self.metric]}}
