"""GET /api/agent/wait: one long poll until a job run, a simulation, a test, a task or an approval ends.

    GET /api/agent/wait?for=job|simulation|test|task|approval[&id=][&timeout_s=]

An assistant asks once and the server answers when the thing it waits for is no longer going (or
the timeout, at most MAX_WAIT_S, passes), instead of the assistant reading the status every second.
The answer is {for, id, done, state, waited_s, ...} with the same facts the status routes give:

  job         the loaded program's run (air or real cut, a resume): done when nothing runs. A run that
              waits for the person (an M0 pause, the router prompt of a resume, a feed hold) also
              answers, with done false and `waiting` saying for what: the person acts, not time.
  simulation  one dry run (id from studio_simulate_job): done when it is no longer running.
  test        a Learn test run (id: its task, else every one running) or a measurement suite.
  task        a background task (solve, optimize, emit, a Learn run): id required.
  approval    an approval card (id required): done once the person decided and it ran or failed
              (pending, approved and executing are not done).

Reads only: nothing here starts, stops or changes anything.
"""
from __future__ import annotations

import time

MAX_WAIT_S = 60.0
TICK_S = 0.25
KINDS = ("job", "simulation", "test", "task", "approval")


class WaitError(ValueError):
    pass


def _job(app) -> dict:
    running = bool(app.jobs.running())   # before the status: a run that ends between the two said done and "running"
    st = app.job_status() if hasattr(app, "job_status") else app.jobs.status()
    p = st.get("progress") or {}
    link = app.svc.link
    held = bool(link and link.status and str(link.status.state).startswith("Hold"))
    waiting = None
    if running and p.get("pause"):
        waiting = f"the program waits at a pause for the person: {p.get('pause')}"
    elif running and held:
        waiting = "the run is held: resuming needs the person's approval (studio_request_motion action='motion.resume')"
    out = {"done": not running, "state": p.get("state") or ("running" if running else "idle"),
           "job": st.get("id"), "progress": p, "stop": st.get("stop")}
    if waiting:
        out["waiting"] = waiting
    return out


def _sim(router, sid: str) -> dict:
    try:
        s = router.sims.get(sid)
    except LookupError as exc:
        raise WaitError(str(exc)) from None
    return {"done": s.get("state") not in ("running", "starting", "queued"), "state": s.get("state"), "simulation": s}


def _task(tid: str) -> dict:
    from .tasks import SHARED
    try:
        t = SHARED.get(tid).to_dict()
    except KeyError as exc:
        raise WaitError(str(exc).strip("'\"")) from None
    return {"done": t["state"] != "running", "state": t["state"], "task": t}


def _test(app, tid: str | None) -> dict:
    if tid:
        return _task(tid)
    from .tasks import SHARED
    runs = [t for t in SHARED.list("learn-run") if t["state"] == "running"]
    suite = app.ex.state.get("running")
    out = {"done": not runs and not suite, "state": "running" if runs or suite else "idle",
           "learn_runs": runs, "suite": {k: app.ex.state.get(k) for k in ("running", "suite", "test", "msg")}}
    if app.prompt:
        out["waiting"] = "the test asks the person for a reading at the machine"
        out["prompt"] = app.prompt
    return out


def _approval(router, aid: str, left: float) -> dict:
    from .approvals import NotFound
    try:
        a = router.approvals.wait(aid, left)
    except NotFound as exc:
        raise WaitError(str(exc)) from None
    card = a.card()
    return {"done": a.status in ("executed", "failed", "denied", "expired", "stale"), "state": a.status, "approval": card}


def wait(router, what: str, ident: str | None, timeout: float) -> dict:
    """Block until `what` is done (or waits for the person), or timeout; the last reading either way."""
    if what not in KINDS:
        raise WaitError(f"for: one of {', '.join(KINDS)}")
    if what in ("simulation", "task", "approval") and not ident:
        raise WaitError(f"waiting for a {what} needs its id")
    timeout = min(max(float(timeout), 0.0), MAX_WAIT_S)
    app = router.app
    t0 = time.monotonic()
    end = t0 + timeout
    while True:
        left = end - time.monotonic()
        if what == "approval":
            out = _approval(router, ident, max(0.0, left))
        elif what == "job":
            out = _job(app)
        elif what == "simulation":
            out = _sim(router, ident)
        elif what == "task":
            out = _task(ident)
        else:
            out = _test(app, ident)
        if out["done"] or out.get("waiting") or time.monotonic() >= end:
            return {"for": what, "id": ident, "waited_s": round(time.monotonic() - t0, 2),
                    "timed_out": not out["done"] and not out.get("waiting"), **out}
        time.sleep(min(TICK_S, max(0.01, end - time.monotonic())))
