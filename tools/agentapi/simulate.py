"""Dry-run a job on a fresh simulated machine (simjob.run): no hardware, no approval needed.

One simulation at a time, in a background thread; results kept in memory (last 20).
"""
from __future__ import annotations

import secrets
import threading
import time

MAX_SPEED = 50.0
MAX_KEPT = 20


class SimRefused(ValueError):
    pass


def timing(res: dict) -> dict:
    """The three times a simulation can report, kept apart (audit 1, C11):

    model_s      - machine time on the simulator's motion model (trapezoids with the fitted per-axis
                   acceleration and max rate). At speed > 1 the host (sending lines, Python) still runs
                   in wall time while the machine clock runs speed x faster, so the planner starves on
                   host latency that a real run would not see: that idle time is removed here.
    runner_est_s - the runner's own estimate (jobrun.plan: constant feed per move + a stop-start
                   penalty at sharp corners). It is what Control's progress bar and ETA use; it runs
                   ~10-15 % under model_s on short-segment jobs, where acceleration dominates.
    wall_s       - how long the playback took on the clock (depends on speed; not a machine time).
    """
    speed = float(res.get("speed") or 1.0)
    idle = float(res.get("starved_idle_s") or 0.0)
    counted = speed <= 1.0
    model = float(res.get("sim_s") or 0.0) - (0.0 if counted else idle)
    est = res.get("est_s_runner")
    return {"model_s": round(model, 1), "runner_est_s": est, "wall_s": res.get("wall_s"),
            "starved_idle_s": idle, "starvation_counted": counted,
            "model_vs_runner": round(model / est, 2) if est else None,
            "note": "model_s = simulator machine time (accel-limited); runner_est_s = runner ETA model "
                    "(constant feed + corner stops); wall_s = playback clock"
                    + ("" if counted else "; host starvation at accelerated playback not counted")}


class Simulations:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: dict[str, dict] = {}
        self._thread: threading.Thread | None = None

    def start(self, app, body: dict) -> dict:
        from jobrun import job_dir

        job_id = body.get("job_id") or (app.jobs.job.id if app.jobs.job is not None else None)
        if not isinstance(job_id, str):
            raise SimRefused("job_id: an id from GET /api/jobs (or load a job first)")
        try:
            d = job_dir(app.jobs.root, job_id)
        except Exception as exc:  # noqa: BLE001 - job_dir refuses bad ids with its own message
            raise SimRefused(str(exc)) from exc
        if not (d / "job.nc").is_file():
            raise SimRefused(f"no job.nc in {job_id}")
        mode = body.get("mode", "air")
        if mode not in ("air", "real"):
            raise SimRefused("mode: air or real (both are simulated; nothing moves)")
        speed = float(body.get("speed", 10.0))
        if not 0.5 <= speed <= MAX_SPEED:
            raise SimRefused(f"speed: 0.5..{MAX_SPEED:g} (times wall clock)")
        max_lines = body.get("max_lines")
        if max_lines is not None:
            max_lines = int(max_lines)
            if max_lines < 1:
                raise SimRefused("max_lines: >= 1")
        comp = body.get("comp")
        if comp is not None and not isinstance(comp, bool):
            raise SimRefused("comp: true, false or absent")
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                raise SimRefused("a simulation is already running: GET /api/simulate")
            sid = secrets.token_hex(5)
            rec = {"id": sid, "job_id": job_id, "mode": mode, "speed": speed, "max_lines": max_lines,
                   "state": "running", "started_at": time.time(), "result": None, "error": None}
            self._items[sid] = rec
            if len(self._items) > MAX_KEPT:
                for k in sorted(self._items, key=lambda k: self._items[k]["started_at"])[:-MAX_KEPT]:
                    self._items.pop(k, None)

        def work() -> None:
            import simjob

            try:
                out = simjob.run(d, mode=mode, speed=speed, max_lines=max_lines, comp=comp)
                out = {**out, "time": timing(out)}
                self._set(sid, state="done", result=out)
            except Exception as exc:  # noqa: BLE001 - reported on the record
                self._set(sid, state="failed", error=f"{type(exc).__name__}: {exc}")

        self._thread = threading.Thread(target=work, daemon=True, name=f"simulate-{sid}")
        self._thread.start()
        return dict(rec)

    def _set(self, sid: str, **kw) -> None:
        with self._lock:
            self._items[sid] = {**self._items[sid], **kw, "finished_at": time.time()}

    def get(self, sid: str) -> dict:
        with self._lock:
            rec = self._items.get(sid)
        if rec is None:
            raise LookupError(f"no simulation {sid!r}")
        return dict(rec)

    def list(self) -> list[dict]:
        with self._lock:
            return sorted((dict(v) for v in self._items.values()), key=lambda r: r["started_at"], reverse=True)
