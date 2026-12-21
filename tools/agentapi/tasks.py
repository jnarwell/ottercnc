"""Background tasks with real progress (solve, optimize, emit, learn runs).

A task runs fn(report) on a daemon thread. fn calls report(fraction, stage) as its actual
work proceeds (moves solved, combinations swept, suite steps done); the store derives
eta_s from the measured rate so far (elapsed * (1 - p) / p), never from a guess. Cancel sets
a flag that the next report() call turns into Cancelled inside fn, so work stops at the next
checkpoint and nothing half-done is kept.

    GET  .../tasks/<id> -> {"id", "kind", "state": running|done|failed|cancelled, "progress": 0..1,
                            "stage", "msg", "eta_s", "elapsed_s", "result" | "error"}
"""
from __future__ import annotations

import threading
import time
import uuid
from collections import OrderedDict

KEEP = 64            # finished tasks kept for polling
MIN_P_FOR_ETA = 0.02  # below this the rate is noise: eta_s is null


class Cancelled(Exception):
    pass


class Task:
    def __init__(self, kind: str, meta: dict | None = None) -> None:
        self.id = uuid.uuid4().hex[:12]
        self.kind = kind
        self.meta = dict(meta or {})
        self.state = "running"
        self.progress = 0.0
        self.stage = "starting"
        self.msg = ""
        self.result = None
        self.error: str | None = None
        self.t0 = time.monotonic()
        self.t1: float | None = None
        self.cancel_flag = threading.Event()
        self.lock = threading.Lock()

    def report(self, fraction: float, stage: str = "", eta_s: float | None = None) -> None:
        """fraction of the real work done; eta_s, when the caller knows it from a plan (a suite's
        step durations), replaces the measured-rate estimate."""
        if self.cancel_flag.is_set():
            raise Cancelled("cancelled")
        with self.lock:
            self.progress = max(self.progress, min(1.0, max(0.0, float(fraction))))
            if stage:
                self.stage = stage
            self.planned_eta = None if eta_s is None else max(0.0, float(eta_s))

    def eta_s(self) -> float | None:
        if self.state != "running":
            return None
        if getattr(self, "planned_eta", None) is not None:
            return round(self.planned_eta, 1)
        if self.progress < MIN_P_FOR_ETA:
            return None
        el = time.monotonic() - self.t0
        return round(el * (1.0 - self.progress) / self.progress, 1)

    def to_dict(self) -> dict:
        with self.lock:
            end = self.t1 if self.t1 is not None else time.monotonic()
            d = {"id": self.id, "kind": self.kind, "state": self.state, "progress": round(self.progress, 4),
                 "stage": self.stage, "msg": self.msg or self.stage, "eta_s": self.eta_s(),
                 "elapsed_s": round(end - self.t0, 2), **({"meta": self.meta} if self.meta else {})}
            if self.state == "done":
                d["result"] = self.result
            if self.state in ("failed", "cancelled"):
                d["error"] = self.error
            return d


class TaskStore:
    def __init__(self) -> None:
        self._tasks: OrderedDict[str, Task] = OrderedDict()
        self._lock = threading.Lock()

    def start(self, kind: str, fn, meta: dict | None = None) -> Task:
        """fn(report) -> result. A ValueError's message is the user-facing error."""
        t = Task(kind, meta)

        def run():
            try:
                res = fn(t.report)
                with t.lock:
                    t.result, t.state, t.progress, t.stage = res, "done", 1.0, "done"
            except Cancelled:
                with t.lock:
                    t.state, t.error, t.stage = "cancelled", "cancelled by request", "cancelled"
            except ValueError as exc:
                with t.lock:
                    t.state, t.error, t.stage = "failed", str(exc), "failed"
            except Exception as exc:  # noqa: BLE001 - reported to the poller, never kills the server
                with t.lock:
                    t.state, t.error, t.stage = "failed", f"{type(exc).__name__}: {exc}", "failed"
            finally:
                t.t1 = time.monotonic()
        with self._lock:
            self._tasks[t.id] = t
            done = [k for k, v in self._tasks.items() if v.state != "running"]
            for k in done[:-KEEP] if len(done) > KEEP else []:
                self._tasks.pop(k, None)
        threading.Thread(target=run, daemon=True, name=f"task-{kind}-{t.id}").start()
        return t

    def get(self, tid: str) -> Task:
        t = self._tasks.get(tid)
        if t is None:
            raise KeyError(f"no task {tid!r}")
        return t

    def cancel(self, tid: str) -> Task:
        t = self.get(tid)
        t.cancel_flag.set()
        return t

    def list(self, kind: str | None = None) -> list[dict]:
        return [t.to_dict() for t in reversed(self._tasks.values()) if kind is None or t.kind == kind]

    def wait(self, tid: str, timeout: float) -> Task:
        t = self.get(tid)
        end = time.monotonic() + timeout
        while t.state == "running" and time.monotonic() < end:
            time.sleep(0.02)
        return t


# one store for every long job the server runs (intent solve/optimize/emit, learn session runs):
# /api/intent/tasks/<id> and /api/learn/tasks/<id> read the same tasks
SHARED = TaskStore()
