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
    """The learn test's suite (program.Test list). Tests that are not a program say where, in the
    wizard, they are run instead (hunt B3: never a dead end)."""
    b = CAT.build(test_id, ctx)
    if b["kind"] != "suite":
        where = {"job": "write the test job from this screen, cut it from the job page (air cut first), "
                        "then enter the measurements here",
                 "jobs": "write the test jobs from this screen, cut them from the job page (air cut first), "
                         "then enter the measurements here",
                 "operator": "do the steps at the machine, then enter the readings on this screen",
                 "refused": b.get("why", "")}.get(b["kind"], "it does not run as a program here")
        raise RunRefused(f"{CAT.get(test_id).title}: {where}", 409)
    return list(b["tests"])


def _extent(tests: list) -> dict[str, tuple[float, float]]:
    """How far each axis may go from where the tool is now (mm, relative), over the whole run: moves
    exactly, a touch-off as far as it may seek. Absolute moves (GoToStart) are left to the kernel."""
    from program import Move, Path as PPath, TouchOff, Trip, trip_moves
    lo = {a: 0.0 for a in "XYZ"}
    hi = dict(lo)
    cur = {a: (0.0, 0.0) for a in "XYZ"}   # possible position interval per axis

    def go(axis: str, d: float) -> None:
        a, b = cur[axis]
        cur[axis] = (a + d, b + d)
        lo[axis], hi[axis] = min(lo[axis], a + d), max(hi[axis], b + d)
    for t in tests:
        ts = t.touch
        for s in t.steps:
            if isinstance(s, Move):
                go(s.axis, s.dist)
            elif isinstance(s, PPath):
                for m in s.moves:
                    go(m.axis, m.dist)
            elif isinstance(s, Trip):
                for m in trip_moves(ts, s):
                    go(m.axis, m.dist)
            elif isinstance(s, TouchOff):
                go(ts.axis, -ts.toward * ts.backoff_mm)
                a, b = cur[ts.axis]
                reach = ts.toward * (ts.backoff_mm + ts.max_travel_mm)
                cur[ts.axis] = (min(a, a + reach), max(b, b + reach))
                lo[ts.axis], hi[ts.axis] = min(lo[ts.axis], cur[ts.axis][0]), max(hi[ts.axis], cur[ts.axis][1])
    return {a: (lo[a], hi[a]) for a in "XYZ"}


def box_problem(st: dict, tests: list) -> str | None:
    """The plan check against where the tool is now and the homed box (hunt M3): a sentence saying
    which axis would leave the box and how far to jog first, or None. Unhomed: nothing to check
    against (the run refuses an unhomed machine anyway)."""
    box, mp = st.get("box"), st.get("mpos")
    if not box or not mp:
        return None
    ext = _extent(tests)
    for i, a in enumerate("XYZ"):
        if a not in box or box[a] is None:
            continue
        b_lo, b_hi = box[a]
        d_lo, d_hi = ext[a]
        if mp[i] + d_hi > b_hi + 1e-6:
            need = mp[i] + d_hi - b_hi
            return (f"the test moves {a} up to {d_hi:+.1f} mm from here: from {a} {mp[i]:.1f} that is past the "
                    f"end of travel ({b_hi:.1f}). Jog {a} at least {need:.1f} mm toward -{a} first")
        if mp[i] + d_lo < b_lo - 1e-6:
            need = b_lo - (mp[i] + d_lo)
            return (f"the test moves {a} down to {d_lo:+.1f} mm from here: from {a} {mp[i]:.1f} that is past the "
                    f"end of travel ({b_lo:.1f}). Jog {a} at least {need:.1f} mm toward +{a} first")
    return None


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
    keys = [p.test.key for p in plans]
    if st.get("test") not in keys:  # the executor still shows the last run's state: this one has not begun
        return 0.0, f"test 1/{len(plans)} {keys[0]}: starting", total
    done_n = len([r for r in st.get("results") or [] if r.get("key") in keys])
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
    if "haas" in t.controllers:  # a Haas is only read: the "run" reads the control or the watch's spindle-load fit
        from controllers import haas_api
        return haas_api.learn_run(app, tasks, mid, mode, root, agent, s, t)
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
        _approval_current(app, mid, root, s)
    else:
        if not _is_sim(app):
            raise RunRefused("mode 'sim' runs on a Studio started with --sim; on this server the plan "
                             "check (session/step) is the simulator gate", 409)
        if s["phase"] not in ("approval", "real_run"):
            raise RunRefused(f"setup and the plan check must pass first (phase is {s['phase']})", 409)
        if not t.sim_ok:
            raise RunRefused(f"{t.title} cannot run on the simulator: it needs the real instrument", 409)
    meta = {"machine": mid, "test": t.id, "mode": mode, "session": s["id"], **({"by": agent} if agent else {})}
    kind = CAT.run_kind(t)
    if kind == "read":
        _guard_idle(app)
        return tasks.start("learn-run", lambda rep: _read_settings(app, mid, mode, root, rep), {**meta, "planned_s": 2.0})
    if kind == "gauge":
        return _start_gauge(app, tasks, mid, mode, root, t, meta)
    if kind == "job":
        if mode != "real":
            raise RunRefused(f"{t.title} writes a job to cut on the machine: the simulator has no plate to measure", 409)
        return tasks.start("learn-run", lambda rep: _write_jobs(app, mid, root, t, s, rep), {**meta, "planned_s": 5.0})
    try:
        tests = suite_tests(t.id, s["context"])
    except (KeyError, ValueError) as exc:
        if isinstance(exc, RunRefused):
            raise
        raise RunRefused(str(exc).strip("'\""), 409) from exc
    plans = _preflights(app, tests)
    _guard(app, tests)
    why = box_problem(app.svc.status(), tests)
    if why:
        raise RunRefused(f"Not started: {why}.", 409)
    return tasks.start("learn-run", lambda rep: _work(app, mid, mode, root, tests, plans, rep),
                       {**meta, "planned_s": round(sum(p.est_s for p in plans), 1)})


def _approval_current(app, mid: str, root, s: dict) -> None:
    """An approval is for the machine as it was when the person gave it (hunt minor 12): a server
    restart, a reconnect, a re-home, a STOP or a new work zero since then sends the session back to
    approval."""
    from learn import api as A
    ap = s.get("approval") or {}
    ep, boot = A.machine_epoch(app), getattr(app, "boot_id", None)
    if ep is None:
        return
    if ap.get("epoch") != ep or ap.get("boot") != boot:
        PG.reapprove(mid, "the machine changed since the approval (restarted, reconnected, homed or stopped): "
                          "approve the run again", root)
        raise RunRefused("The machine changed since the approval (restarted, reconnected, homed or stopped). "
                         "Approve the run again.", 409)


def _guard_idle(app) -> None:
    """Nothing else is driving the controller, and it is connected and answering."""
    st = app.svc.status()
    if not st.get("connected"):
        raise RunRefused("the machine is not connected: press Connect in Control")
    if st.get("tripped"):
        raise RunRefused(f"the watchdog is tripped ({st['tripped']}): re-arm at the machine first")
    th = getattr(app, "_suite_thread", None)
    if (th is not None and th.is_alive()) or app.jobs.running():
        raise RunRefused("a test or a job is running")
    if st.get("state") not in ("Idle", "Alarm"):
        raise RunRefused(f"the machine is {st.get('state')}: wait until it is Idle")


def _read_settings(app, mid: str, mode: str, root, report) -> dict:
    """controller-settings: Studio sends $$ itself (a read: policy.QUERIES; nothing is written to the
    controller) and hands the reply to the session like any recording."""
    report(0.2, "reading the controller's settings ($$)")
    read = getattr(app.svc, "read_settings", None)
    if read is None:
        raise ValueError("this server's machine connection cannot read the controller's settings")
    text = read()
    report(0.9, "checking the reply")
    info = {"ok": True, "run_dir": None, "error": None, "tests": [], "lines": len(text.splitlines())}
    if mode == "sim":
        sess = PG.record_run(mid, mode, info, root)
        return {"ok": True, "mode": mode, "run": info, "session": sess}
    PG.record_run(mid, mode, info, root)
    sess = PG.submit(mid, {"text": text}, root, source=f"controller $$ read {time.strftime('%Y-%m-%d %H:%M')}")
    return {"ok": sess["phase"] == "review", "mode": mode, "run": {**info, "error": sess.get("error")}, "session": sess}


def _write_jobs(app, mid: str, root, t, s: dict, report) -> dict:
    """The cutting tests (hunt B4): write the test's job to the jobs folder, where Control loads and
    runs it with its own air cut, keep-outs and approval. Nothing moves here; the person cuts it,
    then enters the measurements on the wizard's form."""
    from learn import profile as P
    jobs_root = Path(getattr(app.jobs, "root", None) or (root or Path(".")) / "jobs")
    day = time.strftime("%Y-%m-%d")
    report(0.2, "writing the job")
    ctx = dict(s.get("context") or {})
    if t.id == "blind-matrix":
        from cam import jobs as J
        b = CAT.build(t.id, {**ctx, "out": str(jobs_root / day)})
        written = []
        for job in b["runs"]:
            job.name = f"learn-{t.id}-{job.name}"
            m = J.build(job, root=jobs_root, png=False)
            written.append({"id": f"{day}/{job.name}", "name": job.name, "run": m.get("run")})
        job_meta = {"runs": [w["run"] for w in written]}
    else:
        name = f"learn-{t.id}-{time.strftime('%H%M%S')}"
        b = CAT.build(t.id, {**ctx, "out": str(jobs_root / day / name)})
        written = [{"id": f"{day}/{name}", "name": name, "run": b["meta"].get("run")}]
        rpm = (P.load_profile(mid, root).get("params", {}).get("spindle_dial_rpm") or {}).get("value") or {}
        job_meta = {k: b["meta"].get(k) for k in ("slots", "feed", "depth", "length", "cells", "dial")}
        job_meta["rpm_by_dial"] = rpm
    report(0.9, "saving the job on the session")
    state = PG.load_state(mid, root)
    sess = {**state["session"], "jobs": written, "job_meta": job_meta}
    sess = PG.save_state({**state, "session": sess}, root)["session"]
    return {"ok": True, "mode": "real", "run": {"ok": True, "jobs": written, "error": None, "tests": []}, "session": sess}


GAUGE_SETUP = {"stiffness-y": "Y-", "stiffness-x": "X+"}


def _start_gauge(app, tasks, mid: str, mode: str, root, t, meta: dict):
    """stiffness-y / -x: the machine pushes the pin into the force gauge (gaugetest.GaugeTest, the
    Gauge panel's own run, its 50 N cap and checks), then the summary goes to the session."""
    st = app.svc.status()
    if st.get("tripped"):
        raise RunRefused(f"the watchdog is tripped ({st['tripped']}): re-arm at the machine first")
    if not st.get("homed"):
        raise RunRefused("the machine is not homed: home it first")
    if app.gauge.n_at is None:
        raise RunRefused("the camera has not found the gauge display: aim it at the display, then press Lock gauge")
    th = getattr(app, "_suite_thread", None)
    if (th is not None and th.is_alive()) or app.jobs.running():
        raise RunRefused("a test or a job is running")
    try:
        app.gauge_run({"setup": GAUGE_SETUP[t.id], "cap_n": 50.0})
    except Exception as exc:  # noqa: BLE001 - Busy / SafetyAbort / ValueError: the reason, as words
        raise RunRefused(str(exc), 409) from exc
    return tasks.start("learn-run", lambda rep: _gauge_work(app, mid, mode, root, rep), {**meta, "planned_s": 720.0})


def _gauge_work(app, mid: str, mode: str, root, report) -> dict:
    th = app._gauge_thread
    t0 = time.monotonic()
    try:
        while th is not None and th.is_alive():
            gs = dict(app.gauge_test.state) if app.gauge_test else {}
            el = time.monotonic() - t0
            report(min(el / 720.0, 0.99), f"pushing the gauge: {gs.get('msg') or 'starting'}", max(720.0 - el, 0.0))
            time.sleep(POLL_S)
    except BaseException:
        app.stop()  # cancelled: the same stop as STOP
        raise
    res = (app.ex.state.get("results") or [{}])[0]
    folder = getattr(app.gauge_test, "folder", None)
    summ = None
    if folder is not None and (Path(folder) / "summary.json").exists():
        import json
        summ = json.loads((Path(folder) / "summary.json").read_text())
    ok = bool(res.get("ok")) and summ is not None
    info = {"ok": ok, "run_dir": str(folder) if folder else None, "error": None if ok else res.get("headline") or "the gauge test stopped",
            "tests": [res]}
    if mode == "sim" or not ok:
        return {"ok": ok, "mode": mode, "run": info, "session": PG.record_run(mid, mode, info, root)}
    PG.record_run(mid, mode, info, root)
    sess = PG.submit(mid, {"summary": summ}, root, source=f"learn:{folder}")
    return {"ok": sess["phase"] == "review", "mode": mode, "run": {**info, "error": sess.get("error")}, "session": sess}


def _work(app, mid: str, mode: str, root, tests: list, plans: list, report) -> dict:
    out: dict = {}
    bench = getattr(app, "sim_bench", None)
    if bench is not None:
        bench.reset_person()
    t_start = time.time()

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
    log = (app.svc.status() or {}).get("session_dir")
    if log and (Path(log) / "serial-raw.jsonl").exists():  # the controller's own timing (motion timing)
        out["serial"] = {"serial_log": str(Path(log) / "serial-raw.jsonl"), "t0": t_start, "t1": time.time()}
    return _finish(mid, mode, root, out)


def _finish(mid: str, mode: str, root, out: dict) -> dict:
    results = out.get("results") or []
    ok = bool(results) and all(r.get("ok") for r in results) and "error" not in out
    run_dir = str(Path(results[0]["dir"]).parent) if results else None
    info = {"ok": ok, "run_dir": run_dir, "error": out.get("error") or next(
        (f"{r['key']}: {r['error']}" for r in results if not r.get("ok")), None),
            "tests": [{k: r.get(k) for k in ("key", "ok", "error", "headline", "flags")} for r in results]}
    rec = {"run_dir": run_dir, **(out.get("serial") or {})}
    if mode == "sim" and ok:
        info["analysis"] = _try_analysis(mid, root, rec)
    if mode == "sim" or not ok:
        sess = PG.record_run(mid, mode, info, root)
        return {"ok": ok, "mode": mode, "run": info, "session": sess}
    PG.record_run(mid, mode, info, root)
    sess = PG.submit(mid, rec, root, source=f"learn:{run_dir}")
    # the recording ran but the analysis found nothing to use: that is the run's result, in words
    return {"ok": sess["phase"] == "review", "mode": mode, "run": {**info, "error": sess.get("error")}, "session": sess}


def _try_analysis(mid: str, root, result: dict) -> dict:
    """What the analysis would make of a simulator run, written nowhere: a simulated recording
    never stands in for the real run (programme.submit refuses it)."""
    from learn import analyses
    from learn import profile as P
    s = PG.current(mid, root)
    t = CAT.get(s["test_id"])
    try:
        props = analyses.run(t.analysis, result, {"profile": P.load_profile(mid, root), "source": "simulator",
                                                   "date": P.today(), "test_id": t.id, "sim": True})
    except analyses.NoData as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True, "keys": [p["key"] for p in props]}
