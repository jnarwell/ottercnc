"""POST /api/learn/<id>/session/run: run a learn test's mapped suite through the EXISTING executor
(audit 1, A1), as a background task with real progress, then hand the recording to the session.

mode "sim"  - only on a `gserve --sim` server (its machine, camera and dial are the simulator);
              agents may ask; needs the session's plan check passed. The result is kept as the
              session's sim_run and never stands in for the real run.
mode "real" - a person only (no agent header: the HTTP layer refuses agents with 403), only after
              the session's named-human approval (phase real_run). Same path as the Suites tab:
              App guards (one suite at a time, dial in view for dial steps), program.preflight of
              every test before motion, Executor.run_suite inside the safety kernel's program
              limits. When the run finishes the recording folder is submitted to the session
              (analysis + proposals); a failed run or a failed analysis leaves the session in
              real_run so the person can fix the setup and run again.

Progress = planned seconds of the finished steps / planned seconds of the whole run (each test's
preflight est_s spread over its steps); eta_s = planned seconds still to go. While the executor
waits on an operator prompt the stage says so.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

from learn import catalog as CAT
from learn import programme as PG

POLL_S = 0.2


class RunRefused(ValueError):
    """The run cannot start; the message says why (shown to the person)."""

    def __init__(self, msg: str, code: int = 409) -> None:
        super().__init__(msg)
        self.code = code


def _is_sim(app) -> bool:
    from agentapi import simjobs
    return simjobs.is_sim(app)


def suite_tests(test_id: str, ctx: dict) -> list:
    """The learn test's suite (program.Test list); refuses non-suite tests with where to run them."""
    b = CAT.build(test_id, ctx)
    if b["kind"] != "suite":
        where = {"job": "load the job in Control and run it there (air first), then submit its run folder",
                 "jobs": "run the matrix jobs from Control, then submit the run folders",
                 "gaugetest": "run it from the Gauge panel in Control, then submit its summary",
                 "query": "read the controller settings from Control ($$), then submit the reply",
                 "operator": "do the listed steps at the machine, then submit the readings"}.get(b["kind"], "")
        raise RunRefused(f"{test_id} is a {b['kind']} test, not a suite: {where}", 409)
    return list(b["tests"])


def _preflights(app, tests: list) -> list:
    from policy import Refused
    from program import preflight
    out = []
    for t in tests:
        try:
            out.append(preflight(t, app.ex.cal.settle_s, app.ex.cal.n_frames))
        except Refused as exc:
            raise RunRefused(f"{t.key}: {exc}", 409) from exc
    return out


def _guard(app, tests: list) -> None:
    """The App.run_suite guards, plus the approval card's machine-ready rules."""
    from executor import DIAL_STEPS
    from program import MOVING
    st = app.svc.status()
    if st.get("tripped"):
        raise RunRefused(f"the watchdog is tripped ({st['tripped']}): re-arm at the machine first")
    moving = any(isinstance(s, MOVING) for t in tests for s in t.steps)
    if moving and st.get("alarm"):
        raise RunRefused(f"the controller is in alarm ({st['alarm']}): unlock or home first")
    if moving and not st.get("homed"):
        raise RunRefused("the machine is not homed: home it first")
    th = getattr(app, "_suite_thread", None)
    if th is not None and th.is_alive():
        raise RunRefused("a suite is already running")
    if app.jobs.running():
        raise RunRefused("a job is running")
    if app.meter.geometry is None and any(isinstance(s, DIAL_STEPS) for t in tests for s in t.steps):
        raise RunRefused("dial not found in the camera view: aim the camera and lock the dial first")


def _progress(st: dict, plans: list, waiting: str | None) -> tuple[float, str, float]:
    """(fraction, stage, planned seconds left) from the executor's state."""
    est = [max(p.est_s, 0.1) for p in plans]
    total = sum(est)
    done_n = len(st.get("results") or [])
    i = min(done_n, len(plans) - 1)
    steps = max(int(st.get("steps") or 0), 1)
    step = int(st.get("step") or 0) if st.get("test") == plans[i].test.key else 0
    done = sum(est[:done_n]) + (est[i] * min(step, steps) / steps if done_n < len(plans) else 0.0)
    frac = min(done / total, 0.999)
    stage = f"test {min(done_n + 1, len(plans))}/{len(plans)} {plans[i].test.key}: step {step}/{steps}"
    if waiting:
        stage += f" - waiting for you: {waiting[:80]}"
    return frac, stage, max(total - done, 0.0)


def start(app, tasks, mid: str, mode: str, root: Path | None, agent: str | None):
    """Validate now (refusals are immediate 4xx), then run as a task. Returns the Task."""
    if mode not in ("sim", "real"):
        raise RunRefused("mode must be 'sim' or 'real'", 400)
    s = PG.current(mid, root)
    if not s or s["phase"] in ("done", "aborted", "failed"):
        raise RunRefused("no learn session in progress: start one first", 409)
    t = CAT.get(s["test_id"])
    if t.builder.startswith("linuxcnc."):  # watch-level recording over studio-bridge, no motion from Studio
        from controllers import lcnc_api
        return lcnc_api.learn_run(app, tasks, mid, mode, root, agent, s, t)
    from learn import profile as P
    if "linuxcnc" in str(P.load_profile(mid, root).get("controller") or "").lower():
        raise RunRefused(f"{t.id} runs through this server's executor, which drives this server's own machine, not "
                         f"the LinuxCNC machine {mid}: run its steps at the machine and submit the readings", 409)
    if mode == "real":
        if agent:
            raise RunRefused("only a person may start the real run (agents may run mode 'sim')", 403)
        if s["phase"] != "real_run" or not s.get("approval"):
            raise RunRefused(f"the real run needs the session's approval first (phase is {s['phase']})", 409)
    else:
        if not _is_sim(app):
            raise RunRefused("mode 'sim' runs on a Studio started with --sim; on this server the plan "
                             "check (session/step) is the simulator gate", 409)
        if s["phase"] not in ("approval", "real_run"):
            raise RunRefused(f"setup and the plan check must pass first (phase is {s['phase']})", 409)
        if not t.sim_ok:
            raise RunRefused(f"{t.id} cannot run on the simulator (it needs real hardware)", 409)
    try:
        tests = suite_tests(t.id, s["context"])
    except (KeyError, ValueError) as exc:
        if isinstance(exc, RunRefused):
            raise
        raise RunRefused(str(exc).strip("'\""), 409) from exc
    plans = _preflights(app, tests)
    _guard(app, tests)
    return tasks.start("learn-run", lambda rep: _work(app, mid, mode, root, tests, plans, rep),
                       {"machine": mid, "test": t.id, "mode": mode, "session": s["id"],
                        "planned_s": round(sum(p.est_s for p in plans), 1), **({"by": agent} if agent else {})})


def _work(app, mid: str, mode: str, root, tests: list, plans: list, report) -> dict:
    out: dict = {}

    def body() -> None:
        try:
            out["results"] = app.ex.run_suite(f"learn-{mode}", tests)
        except Exception as exc:  # noqa: BLE001 - the session records it; the server keeps going
            out["error"] = str(exc)
            app.ex.state.update(msg=f"suite refused/failed: {exc}", running=False)
    th = threading.Thread(target=body, daemon=True, name=f"learn-run-{mid}")
    app._suite_thread = th  # the app sees a suite running: Suites tab, other runs and stop all agree
    th.start()
    try:
        while th.is_alive():
            prompt = getattr(app, "prompt", None)
            frac, stage, left = _progress(dict(app.ex.state), plans, prompt and prompt.get("text"))
            report(frac, stage, left)
            time.sleep(POLL_S)
    except BaseException:
        app.ex.stop()  # cancelled: stop the executor the same way STOP does, then let it unwind
        th.join(10.0)
        raise
    th.join()
    report(0.999, "submitting the recording", 0.0)
    return _finish(mid, mode, root, out)


def _finish(mid: str, mode: str, root, out: dict) -> dict:
    results = out.get("results") or []
    ok = bool(results) and all(r.get("ok") for r in results) and "error" not in out
    run_dir = str(Path(results[0]["dir"]).parent) if results else None
    info = {"ok": ok, "run_dir": run_dir, "error": out.get("error") or next(
        (f"{r['key']}: {r['error']}" for r in results if not r.get("ok")), None),
            "tests": [{k: r.get(k) for k in ("key", "ok", "error", "headline", "flags")} for r in results]}
    if mode == "sim" or not ok:
        sess = PG.record_run(mid, mode, info, root)
        return {"ok": ok, "mode": mode, "run": info, "session": sess}
    PG.record_run(mid, mode, info, root)
    sess = PG.submit(mid, {"run_dir": run_dir}, root, source=f"learn:{run_dir}")
    return {"ok": sess["phase"] == "review", "mode": mode, "run": info, "session": sess}
