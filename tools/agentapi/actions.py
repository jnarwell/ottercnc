"""The gated actions: each previews with the same checks the UI path makes, and executes
through the same calls the UI's buttons make (service, twin, jobrun). Nothing here talks
to the controller itself.

  home         $H (Z up, then X/Y to the back-right switches)
  unlock       $X (clear the boot/alarm lock)
  jog          one step on one axis (twin.step -> service.jog: jog policy, caps)
  move         a planned move or sequence (twin.plan_move -> twin.run -> JobRunner.start_generated)
  demo         a planned demo (twin.plan_demo -> twin.run)
  job.run      run the loaded job, air or real (JobRunner.start: pre-check, policy, watchdog;
               real needs the human's confirm that the router is on and the plate clamped)
  job.continue continue after an M0 pause in the job
  motion.resume resume after a feed hold
  job.resume   resume the loaded job at a line: after a STOP (the Cut page's stop card) or at a chosen
               line (Control's Resume at line); the same re-entry, margins and confirmations
"""
from __future__ import annotations

import time

from .approvals import Action, ApprovalError, Preview, digest, machine_state, register_action

REAL_CONFIRM = "Confirm the router is ON at speed and the plate is clamped (real cut)."


class ActionRefused(ValueError):
    pass


def _busy_guard(app) -> None:
    if app.ex.state.get("running"):
        raise ActionRefused("a suite is running")


def _mpos(app):
    link = app.svc.link
    if link is None or link.status is None:
        raise ActionRefused("not connected")
    return [round(v, 3) for v in link.status.mpos]


# ---------------------------------------------------------------- home / unlock
def _home_preview(app, params: dict) -> Preview:
    if not app.svc.st.connected:
        raise ActionRefused("not connected: connect first (POST /api/connect)")
    _busy_guard(app)
    return Preview("Home the machine", ("Z up first, then X and Y to the back-right switches ($H)",
                                        "work zero is cleared by homing"),
                   {"from_mpos": _mpos(app)}, digest(["home"]))


def _home_execute(app, params: dict, body: dict) -> dict:
    _busy_guard(app)
    app.ex.contact_mpos.clear()  # machine coordinates change at homing (as /api/home)
    out = app.svc.home()
    return {"mpos": list(out["mpos"]), "box": out["box"]}


def _unlock_preview(app, params: dict) -> Preview:
    if not app.svc.st.connected:
        raise ActionRefused("not connected")
    return Preview("Unlock ($X)", ("clears the controller's alarm lock; no motion",),
                   {"alarm": app.svc.link.alarm if app.svc.link else None}, digest(["unlock"]))


def _unlock_execute(app, params: dict, body: dict) -> dict:
    app.svc.unlock()
    return {"unlocked": True}


# ---------------------------------------------------------------- jog (one step)
def _jog_args(app, params: dict) -> tuple[str, float, float]:
    from service import JOG_LIMITS, Z_MAX_STEP_MM
    from twin import STEP_FEED

    axis = str(params.get("axis", "")).upper()
    if axis not in ("X", "Y", "Z"):
        raise ActionRefused("axis: X, Y or Z")
    try:
        dist = float(params["dist"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ActionRefused("dist: mm, signed") from exc
    cap = Z_MAX_STEP_MM if axis == "Z" else JOG_LIMITS.max_step_mm
    if not 0 < abs(dist) <= cap:
        raise ActionRefused(f"dist: 0 < |dist| <= {cap:g} mm for {axis}")
    feed = float(params["feed"]) if params.get("feed") is not None else STEP_FEED[axis]
    if not 0 < feed <= JOG_LIMITS.max_feed:
        raise ActionRefused(f"feed: 0..{JOG_LIMITS.max_feed:g} mm/min")
    return axis, dist, feed


def _jog_preview(app, params: dict) -> Preview:
    axis, dist, feed = _jog_args(app, params)
    if app.jobs.running():
        raise ActionRefused("a job or move is running")
    start = _mpos(app)
    end = list(start)
    end["XYZ".index(axis)] = round(end["XYZ".index(axis)] + dist, 3)
    box = app.svc.box
    if box is not None:
        lo, hi = box[axis]
        if not lo - 1e-6 <= end["XYZ".index(axis)] <= hi + 1e-6:
            raise ActionRefused(f"{axis} {end['XYZ'.index(axis)]:.3f} outside the homed box {lo:.0f}..{hi:.0f}")
    return Preview(f"Jog {axis}{dist:+g} mm", (f"one step on {axis}: {dist:+g} mm at F{feed:g}",
                                              f"from MPos {start} to {end}"),
                   {"axis": axis, "dist": dist, "feed": feed, "from_mpos": start, "to_mpos": end},
                   digest([axis, dist, feed, start]))


def _jog_execute(app, params: dict, body: dict) -> dict:
    axis, dist, feed = _jog_args(app, params)
    app.twin.step({"axis": axis, "dist": dist, "feed": feed})
    return {"mpos": _mpos(app)}


# ---------------------------------------------------------------- planned moves and demos
def _plan_summary(kind: str, plan: dict) -> tuple[str, ...]:
    bb = plan.get("bbox") or {}
    lines = [f"{kind} '{plan.get('name')}': {len(plan.get('path') or [])} points, ~{plan.get('est_s', 0):.0f} s"]
    if bb:
        lines.append(f"stays inside MPos {bb}")
    for w in plan.get("clamp_warnings") or []:
        lines.append(f"warning: {w.get('msg') or w}")
    return tuple(lines)


def _planned(kind: str, plan: dict) -> Preview:
    if not plan.get("ok"):
        raise ActionRefused("; ".join(plan.get("why") or ["plan refused"]))
    detail = {k: plan.get(k) for k in ("kind", "name", "path", "est_s", "bbox", "why", "clamp_warnings", "step_of")}
    path = plan.get("path") or []
    detail["max_feed"] = max((q[3] for q in path if len(q) >= 4), default=0)
    detail["spindle"] = False
    end = path[-1][:3] if path else None
    title = (f"Move to MPos {', '.join(f'{v:.2f}' for v in end)}" if kind == "move" and end
             else f"Run {kind}: {plan.get('name')}")
    return Preview(title, _plan_summary(kind, plan), detail,
                   digest([plan.get("kind"), plan.get("path")]))


def _move_body(params: dict) -> dict:
    if "target" not in params and "steps" not in params:
        raise ActionRefused("move params: 'target' {x,y,z} or 'steps' [...] (as POST /api/move/plan)")
    return dict(params)


def _move_preview(app, params: dict) -> Preview:
    _busy_guard(app)
    return _planned("move", app.twin.plan_move(_move_body(params)))


def _move_execute(app, params: dict, body: dict) -> dict:
    plan = app.twin.plan_move(_move_body(params))
    if not plan.get("plan_id"):
        raise ActionRefused("; ".join(plan.get("why") or ["plan refused"]))
    return app.twin.run({"plan_id": plan["plan_id"]})


def _demo_body(params: dict) -> dict:
    if not isinstance(params.get("id"), str):
        raise ActionRefused("demo params: 'id' from GET /api/demos, optional 'params'")
    return {"id": params["id"], "params": params.get("params") or {}}


def _demo_preview(app, params: dict) -> Preview:
    _busy_guard(app)
    return _planned("demo", app.twin.plan_demo(_demo_body(params)))


def _demo_execute(app, params: dict, body: dict) -> dict:
    plan = app.twin.plan_demo(_demo_body(params))
    if not plan.get("plan_id"):
        raise ActionRefused("; ".join(plan.get("why") or ["plan refused"]))
    return app.twin.run({"plan_id": plan["plan_id"]})


# ---------------------------------------------------------------- jobs
def _job_args(app, params: dict) -> dict:
    mode = params.get("mode")
    if mode not in ("air", "real"):
        raise ActionRefused("mode: 'air' or 'real'")
    job = app.jobs.job
    if job is None:
        raise ActionRefused("no job loaded: POST /api/job/load {id} first")
    want = params.get("job_id")
    if want is not None and want != job.id:
        raise ActionRefused(f"loaded job is {job.id!r}, not {want!r}")
    comp = params.get("comp")
    if comp is not None and not isinstance(comp, bool):
        raise ActionRefused("comp: true, false or absent (the job's default)")
    gov = params.get("gov", False)
    if not isinstance(gov, bool):
        raise ActionRefused("gov: true or false")
    return {"mode": mode, "job_id": job.id, "comp": comp, "gov": gov, "gov_db": params.get("gov_db")}


PREVIEW_POINTS = 600  # the approval card's polyline is at most this many points


def job_path_preview(plan) -> list[list[float]]:
    """The job's tool path in MPos as [x, y, z, feed] points, downsampled to PREVIEW_POINTS
    (every k-th move plus every move that changes Z, so plunges and lifts stay visible).
    The card draws it in the twin like a move plan's path."""
    pts = [[round(st.target[0], 3), round(st.target[1], 3), round(st.target[2], 3), st.feed]
           for st in plan.steps if st.kind == "move" and st.target is not None]
    if len(pts) <= PREVIEW_POINTS:
        return pts
    zs = {i for i in range(1, len(pts)) if abs(pts[i][2] - pts[i - 1][2]) > 1e-6}
    keep = sorted({0, len(pts) - 1} | zs)
    if len(keep) < PREVIEW_POINTS:
        k = max(1, len(pts) // (PREVIEW_POINTS - len(keep)))
        keep = sorted(set(keep) | set(range(0, len(pts), k)))
    if len(keep) > PREVIEW_POINTS:
        step = len(keep) / PREVIEW_POINTS
        keep = sorted({keep[int(i * step)] for i in range(PREVIEW_POINTS)} | {len(pts) - 1})
    return [pts[i] for i in keep]


def _job_preview(app, params: dict) -> Preview:
    a = _job_args(app, params)
    _busy_guard(app)
    jobs = app.jobs
    if jobs.running():
        raise ActionRefused("a job or move is running")
    if why := jobs.not_calibrated():
        raise ActionRefused(why)
    use_comp = jobs.want_comp(a["comp"])
    plan, region = jobs.plan(a["mode"], use_comp)  # the runner's own full pre-check; raises to refuse
    real = a["mode"] == "real"
    summary = [f"{'REAL CUT' if real else 'air cut'} of {a['job_id']}: {len(plan.lines)} lines, ~{plan.est_s:.0f} s",
               f"MPos X {plan.lo[0]:.2f}..{plan.hi[0]:.2f}  Y {plan.lo[1]:.2f}..{plan.hi[1]:.2f}  "
               f"Z {plan.lo[2]:.2f}..{plan.hi[2]:.2f} (allowed: {region.why})",
               f"work zero {dict(app.svc.work_zero)}"]
    if not real:
        summary.append(f"{jobs.air_mm:g} mm above the work")
    if use_comp:
        summary.append(f"lost-motion compensation {dict(plan.comp)}")
    if real and a["gov"]:
        summary.append("acoustic feed governor on")
    status = jobs.status()
    air_ok = bool(status.get("air_done") or (status.get("carried") or {}).get("air_done"))
    if real and not air_ok:
        # the same gate the page's real cut has (jobrun require_gates): air cut first, this job, this zero
        raise ActionRefused("air cut first: there is no air cut of this program at this work zero yet (a STOP, "
                            "re-arm, re-home or zero change since resets it)")
    detail = {"job_id": a["job_id"], "mode": a["mode"], "lines": len(plan.lines), "est_s": round(plan.est_s),
              "path": job_path_preview(plan), "bbox": {"lo": list(plan.lo), "hi": list(plan.hi)},
              "lo": list(plan.lo), "hi": list(plan.hi), "region": region.why, "comp": dict(plan.comp),
              "air_mm": jobs.air_mm if not real else None, "dfm_ok": jobs.job.dfm_ok,
              "air_done": status.get("air_done"), "gov": a["gov"],
              "max_feed": max((st.feed for st in plan.steps if st.kind == "move"), default=0),
              "spindle": real}
    return Preview(f"{'REAL CUT' if real else 'Air cut'}: {a['job_id']}", tuple(summary), detail,
                   digest([a, plan.lines]), needs_confirm=real, confirm_text=REAL_CONFIRM if real else None)


def _job_execute(app, params: dict, body: dict) -> dict:
    a = _job_args(app, params)
    _busy_guard(app)
    out = app.jobs.start(a["mode"], confirm=body.get("confirm") is True, comp=a["comp"], gov=a["gov"],
                         gov_threshold=a["gov_db"])
    return {"started": True, "mode": a["mode"], "job_id": a["job_id"], "progress": out.get("progress")}


def _continue_preview(app, params: dict) -> Preview:
    p = app.jobs.prog or {}
    if not app.jobs.running() or not p.get("pause"):
        raise ActionRefused("nothing is waiting at an M0 pause")
    return Preview("Continue after the M0 pause", (f"pause: {p.get('pause')}",), {"pause": p.get("pause")},
                   digest(["continue", p.get("pause"), p.get("n")]))


def _continue_execute(app, params: dict, body: dict) -> dict:
    app.jobs.continue_()
    return {"continued": True}


def _resume_preview(app, params: dict) -> Preview:
    if not app.jobs.running():
        raise ActionRefused("nothing running")
    link = app.svc.link
    if not (link and link.status and link.status.state.startswith("Hold")):
        raise ActionRefused("not held")
    return Preview("Resume after the feed hold", ("the run continues where it held",), {},
                   digest(["resume", (app.jobs.prog or {}).get("n")]))


def _resume_execute(app, params: dict, body: dict) -> dict:
    app.jobs.resume()
    return {"resumed": True, "at": time.time()}


# ---------------------------------------------------------------- resume at a line (after a STOP, or a chosen line)
UNTOUCHED_CONFIRM = "The tool and the stock were not touched since the stop (real cut resume)."


def _resume_line_args(app, params: dict) -> dict:
    """{mode, from_line, after_stop, comp}: the stop card's offer when one stands for the loaded job
    (its mode and line unless given), else Control's Resume at line (mode and from_line needed)."""
    jobs = app.jobs
    if jobs.job is None:
        raise ActionRefused("no job loaded")
    offer = jobs.stop_offer()
    mode, line = params.get("mode"), params.get("from_line")
    if line is not None and (isinstance(line, bool) or not isinstance(line, (int, float)) or line != int(line) or line < 1):
        raise ActionRefused("from_line: a job.nc line number (1 or more)")
    comp = params.get("comp")
    if comp is not None and not isinstance(comp, bool):
        raise ActionRefused("comp: true, false or absent (the job's default)")
    if offer is not None and params.get("after_stop", True) is not False:
        if mode is not None and mode != offer["mode"]:
            raise ActionRefused(f"the stop was in the {offer['mode']} cut: resume it as {offer['mode']}, or pass "
                                f"after_stop false to start a fresh run at a line")
        line = int(line) if line is not None else offer["line"]
        if not line:
            raise ActionRefused("it stopped before the first line of the program: run it from the beginning (job.run)")
        return {"mode": offer["mode"], "from_line": line, "after_stop": offer["stop_id"], "comp": comp}
    if mode not in ("air", "real"):
        raise ActionRefused("mode: 'air' or 'real' (no stop to resume: this resumes the program at from_line)")
    if line is None:
        raise ActionRefused("from_line: which job.nc line to resume at (studio_job_path, or the ops list)")
    return {"mode": mode, "from_line": int(line), "after_stop": None, "comp": comp}


def _job_resume_state(app, params: dict) -> dict:
    st = machine_state(app)
    offer = app.jobs.stop_offer()
    return st | {"stop": None if offer is None else offer["stop_id"]}


def _job_resume_preview(app, params: dict) -> Preview:
    from jobrun import JobRefused
    a = _resume_line_args(app, params)
    _busy_guard(app)
    jobs = app.jobs
    if jobs.running():
        raise ActionRefused("a job or move is running")
    mode, line, stop = a["mode"], a["from_line"], a["after_stop"]
    real = mode == "real"
    carried = None
    try:
        if stop is not None:  # the stop's own rules (jobrun._resume_after): same job, position, zero, air gap
            carried = jobs._resume_after(stop, mode, line, untouched=True)  # untouched: the person ticks it on the card
        use_comp = jobs.want_comp(a["comp"])
        plan, region = jobs.plan(mode, use_comp, line)  # the runner's resume plan: retract, XY, (router), plunge
        if carried is not None:
            jobs._resume_edge(carried, line, mode)  # in place (no home since): travel-limit and air-gap margins
    except JobRefused as exc:
        raise ActionRefused(str(exc)) from None
    if real:
        status = jobs.status()
        if not (status.get("air_done") or (status.get("carried") or {}).get("air_done")):
            raise ActionRefused("air cut first: there is no air cut of this program at this work zero yet")
    summary = [f"{'REAL CUT' if real else 'air cut'} of {jobs.job.id} resumed at line {line}: {len(plan.lines)} lines, "
               f"~{plan.est_s:.0f} s",
               "Z up to the job's clear height, XY over the entry point, "
               + ("a pause until the person says the router is on, " if real else "")
               + "then down at the job's plunge feed and on from that line",
               f"MPos X {plan.lo[0]:.2f}..{plan.hi[0]:.2f}  Y {plan.lo[1]:.2f}..{plan.hi[1]:.2f}  "
               f"Z {plan.lo[2]:.2f}..{plan.hi[2]:.2f} (allowed: {region.why})"]
    if stop is not None:
        summary.append(f"after the stop {stop}" + ("" if real else f", {jobs.air_mm:g} mm above the work"))
    confirms = (("confirm", REAL_CONFIRM),) + ((("untouched", UNTOUCHED_CONFIRM),) if stop is not None else ()) if real else ()
    detail = {"job_id": jobs.job.id, "mode": mode, "from_line": line, "after_stop": stop, "lines": len(plan.lines),
              "est_s": round(plan.est_s), "path": job_path_preview(plan), "bbox": {"lo": list(plan.lo), "hi": list(plan.hi)},
              "region": region.why, "air_mm": jobs.air_mm if not real else None, "spindle": real,
              "max_feed": max((st.feed for st in plan.steps if st.kind == "move"), default=0)}
    return Preview(f"Resume {'the REAL CUT' if real else 'the air cut'} of {jobs.job.id} at line {line}", tuple(summary),
                   detail, digest([a, stop, plan.lines]), needs_confirm=real,
                   confirm_text=" ".join(t for _, t in confirms) if real else None, confirms=confirms)


def _job_resume_execute(app, params: dict, body: dict) -> dict:
    a = _resume_line_args(app, params)
    _busy_guard(app)
    real = a["mode"] == "real"
    out = app.jobs.start(a["mode"], confirm=body.get("confirm") is True, comp=a["comp"], require_gates=real,
                         from_line=a["from_line"], after_stop=a["after_stop"], untouched=body.get("untouched") is True)
    return {"started": True, "mode": a["mode"], "from_line": a["from_line"], "after_stop": a["after_stop"],
            "progress": out.get("progress")}


# ---------------------------------------------------------------- work zero (no motion, but it moves every later cut)
def _wz_args(params: dict) -> tuple[str, list | None]:
    axes = str(params.get("axes", "")).upper()
    if axes not in ("XY", "Z", "XYZ"):
        raise ActionRefused("axes: 'xy', 'z' or 'xyz'")
    mp = params.get("mpos")
    if mp is not None and (not isinstance(mp, list) or len(mp) != 3):
        raise ActionRefused("mpos: [x, y, z] in machine mm, or leave it out for the current position")
    return axes, mp


def _wz_preview(app, params: dict) -> Preview:
    axes, mp = _wz_args(params)
    _busy_guard(app)
    at = [round(float(v), 3) for v in mp] if mp is not None else _mpos(app)
    cur = {a: app.svc.work_zero.get(a) for a in "XYZ"}
    new = {a: (at["XYZ".index(a)] if a in axes else cur[a]) for a in "XYZ"}
    fmt = lambda z: ", ".join(f"{a} {'unset' if z[a] is None else f'{z[a]:.3f}'}" for a in "XYZ")
    ax = list(axes.upper())
    return Preview(f"Set work zero for {', '.join(ax[:-1]) + ' and ' + ax[-1] if len(ax) > 1 else ax[0]}",
                   (f"now: {fmt(cur)}", f"after: {fmt(new)}", "no motion; every later cut is placed from this zero"),
                   {"axes": axes, "at_mpos": at, "before": cur, "after": new},
                   digest(["workzero", axes, at, cur]))


def _wz_execute(app, params: dict, body: dict) -> dict:
    axes, mp = _wz_args(params)
    body = {"axes": axes} if mp is None else {"axes": axes, "mpos": mp}
    return {"work_zero": app.twin.set_work_zero(body)}


register_action(Action("home", "Home the machine ($H). Needs: connected.", _home_preview, _home_execute, {}))
register_action(Action("unlock", "Clear the controller's alarm lock ($X); no motion.", _unlock_preview,
                       _unlock_execute, {}))
register_action(Action("jog", "One step on one axis.", _jog_preview, _jog_execute,
                       {"axis": "X|Y|Z", "dist": "mm, signed (|dist| <= 10, Z <= 5)",
                        "feed": "mm/min, optional (default X/Y 600, Z 200; max 1000)"}))
register_action(Action("move", "A planned move: same body as POST /api/move/plan (target or steps).",
                       _move_preview, _move_execute,
                       {"target": "{x,y,z} (frame machine|work)", "steps": "[...] sequence", "frame": "machine|work",
                        "feed": "mm/min", "feed_z": "mm/min", "safe_z": "mm", "approach": "{dist, step, feed, dwell_s}"}))
register_action(Action("demo", "A planned demo from GET /api/demos.", _demo_preview, _demo_execute,
                       {"id": "demo id", "params": "{...} demo params"}))
register_action(Action("job.run", "Run the loaded job: air or real (real needs the human's confirm).",
                       _job_preview, _job_execute,
                       {"mode": "air|real", "job_id": "optional: must be the loaded job", "comp": "bool, optional",
                        "gov": "bool, optional (real only)", "gov_db": "number, optional"}))
register_action(Action("job.continue", "Continue a job waiting at an M0 pause.", _continue_preview,
                       _continue_execute, {}))
register_action(Action("motion.resume", "Resume a held job or move.", _resume_preview, _resume_execute, {}))
register_action(Action("job.resume", "Resume the loaded job at a line: after a STOP (the stop card's offer: its mode "
                       "and line) or at a chosen line. Retract, XY over the entry point, the router prompt on a real "
                       "cut, then the plunge. A real resume needs the person's two ticks.", _job_resume_preview,
                       _job_resume_execute,
                       {"from_line": "job.nc line (default: where it stopped)", "mode": "air|real (default: the stopped run's)",
                        "after_stop": "bool, default true: resume the stopped run; false = a fresh run from from_line",
                        "comp": "bool, optional"}, state=_job_resume_state))
register_action(Action("workzero.set", "Set work zero at the current position or a given MPos. No motion, but every "
                       "later cut is placed from it, so a person approves it.", _wz_preview, _wz_execute,
                       {"axes": "xy|z|xyz", "mpos": "[x, y, z] machine mm, optional (default: where the machine is)"}))


# ---------------------------------------------------------------- work zero restore, feed override
def _restore_args(params: dict) -> str:
    axes = str(params.get("axes", "xyz")).upper()
    if axes not in ("XY", "Z", "XYZ"):
        raise ActionRefused("axes: 'xy', 'z' or 'xyz'")
    return axes


def _restore_preview(app, params: dict) -> Preview:
    axes = _restore_args(params)
    _busy_guard(app)
    if app.jobs.running():
        raise ActionRefused("something is running")
    kept = app.twin.last_work_zero()
    if kept is None or any(not isinstance(kept.get(a), (int, float)) for a in axes):
        raise ActionRefused(f"no saved work zero for {axes}")
    cur = {a: app.svc.work_zero.get(a) for a in "XYZ"}
    new = {a: (round(float(kept[a]), 3) if a in axes else cur[a]) for a in "XYZ"}
    when = time.strftime("%H:%M:%S", time.localtime(kept.get("t", 0)))
    return Preview(f"Restore work zero ({axes.lower()}) from {when}",
                   (f"now: {cur}", f"after: {new}", "no motion; every later cut is placed from this zero"),
                   {"axes": axes, "before": cur, "after": new, "saved_at": kept.get("t")},
                   digest(["wzrestore", axes, new, cur]))


def _restore_execute(app, params: dict, body: dict) -> dict:
    return {"work_zero": app.twin.restore_work_zero({"axes": _restore_args(params)})}


def _feed_state(app, params: dict) -> dict:
    """A feed change binds to the run it changes (its job, running, the requested override), not to
    MPos: the machine moves while the card waits."""
    st = machine_state(app)
    return {k: st[k] for k in ("connected", "homed", "tripped", "alarm", "job")} | {
        "running": bool(app.jobs.running()), "feed_req": app.jobs.feed_req}


def _feed_pct(params: dict) -> int:
    try:
        pct = int(round(float(params["pct"])))
    except (KeyError, TypeError, ValueError) as exc:
        raise ActionRefused("pct: the feed override in percent") from exc
    return pct


def _feed_preview(app, params: dict) -> Preview:
    pct = _feed_pct(params)
    if not app.jobs.running():
        raise ActionRefused("nothing running")
    why = app.jobs.override_refusal(pct)
    if why is not None:
        raise ActionRefused(why)
    cur = app.jobs.feed_req
    return Preview(f"Feed override {cur}% -> {pct}%", (f"the running program's feed goes from {cur}% to {pct}%",),
                   {"pct": pct, "from_pct": cur}, digest(["feed", pct, cur]))


def _feed_execute(app, params: dict, body: dict) -> dict:
    return app.twin.feed({"pct": _feed_pct(params)})


register_action(Action("workzero.restore", "Put the last saved work zero back (after a STOP reset and a re-home). "
                       "No motion, but every later cut is placed from it.", _restore_preview, _restore_execute,
                       {"axes": "xy|z|xyz (default xyz)"}))
register_action(Action("motion.feed", "Change the running program's feed override (percent).", _feed_preview,
                       _feed_execute, {"pct": "10..the run's maximum"}, state=_feed_state))


# ---------------------------------------------------------------- machine safety configuration (a person's
# settings in OtterCNC: keep-out zones and the machine's configuration). Through an approval only.
def _machine_id(app, params: dict) -> str:
    mid = params.get("machine_id")
    if not mid:
        from studioapi import settings as SS
        mid = SS.default_machine(app)
    if not mid or not isinstance(mid, str):
        raise ActionRefused("no machine: pass machine_id")
    return mid


def _settings_state(app, params: dict) -> dict:
    """Configuration changes bind to the machine's rules and configuration, and are refused while
    anything runs; they need neither homing nor a connection."""
    import machine_rules as MR
    from studioapi import settings as SS
    from studioapi import configure as CF
    mid = _machine_id(app, params)
    root = getattr(app.studioapi, "mroot", None) if getattr(app, "studioapi", None) else None
    try:
        conf = CF.load(mid, root)
    except Exception:  # noqa: BLE001
        conf = None
    return {"machine": mid, "rules": MR.resolve(SS.machine_entry_rules(app, mid)).public(), "configuration": conf,
            "running": bool(app.jobs.running() or app.ex.state.get("running")),
            "tripped": app.svc.wd.tripped if app.svc.wd else None}


def _settings_ready(action: str, state: dict) -> None:
    if state.get("running"):
        raise ApprovalError("a program or test is running: change the machine's settings after it ends")


def _studio(app):
    r = getattr(app, "studioapi", None)
    if r is None:
        raise ActionRefused("this server has no Studio routes")
    return r


def _keepout_body(params: dict) -> dict:
    return {k: params[k] for k in ("name", "why", "x", "y", "z") if params.get(k) is not None}


def _keepout_set_preview(app, params: dict) -> Preview:
    import machine_rules as MR
    from studioapi import settings as SS
    mid = _machine_id(app, params)
    cur = SS.machine_entry_rules(app, mid)
    try:
        nxt = MR.with_zone(cur, _keepout_body(params))
    except MR.RulesError as exc:
        raise ActionRefused(str(exc)) from None
    zone = next(z for z in nxt["keep_out"] if z["name"] == params.get("name"))
    replaces = any(z["name"] == zone["name"] for z in (cur or {}).get("keep_out", []))
    return Preview(f"{'Replace' if replaces else 'Add'} keep-out zone '{zone['name']}' on {mid}",
                   (f"X {zone.get('x') or 'all'}, Y {zone.get('y') or 'all'}, Z {zone.get('z') or 'all'} (machine mm)",
                    "moves and cuts that cross it are refused"),
                   {"machine_id": mid, "zone": zone, "replaces": replaces}, digest(["keepout", mid, zone, cur]))


def _keepout_set_execute(app, params: dict, body: dict) -> dict:
    mid = _machine_id(app, params)
    return _studio(app).edit_rules(f"{mid}/keep-out", _keepout_body(params))


def _keepout_remove_preview(app, params: dict) -> Preview:
    from studioapi import settings as SS
    mid = _machine_id(app, params)
    name = params.get("name")
    cur = SS.machine_entry_rules(app, mid) or {}
    zone = next((z for z in cur.get("keep_out", []) if z["name"] == name), None)
    if zone is None:
        raise ActionRefused(f"no keep-out zone named {name!r} on {mid}")
    return Preview(f"Remove keep-out zone '{name}' from {mid}", (f"X {zone.get('x') or 'all'}, Y {zone.get('y') or 'all'}, "
                                                              f"Z {zone.get('z') or 'all'} opens to motion",),
                   {"machine_id": mid, "zone": zone}, digest(["keepout-rm", mid, zone]))


def _keepout_remove_execute(app, params: dict, body: dict) -> dict:
    from urllib.parse import quote
    mid = _machine_id(app, params)
    return _studio(app).edit_rules(f"{mid}/keep-out/{quote(str(params['name']), safe='')}/remove", {})


def _configure_preview(app, params: dict) -> Preview:
    from studioapi import configure as CF
    mid = _machine_id(app, params)
    key = params.get("key")
    if not isinstance(key, str) or not key:
        raise ActionRefused("key: the model's library key (studio_machine_page shows the configurable model)")
    config = params.get("config") or {}
    if not isinstance(config, dict):
        raise ActionRefused("config: {axis: option}")
    try:
        _data, res, new, kept, prof = CF.plan_apply(mid, key, config, _studio(app).mroot)
    except Exception as exc:  # noqa: BLE001 - ConfigError, ProfileError: the refusal
        raise ActionRefused(str(exc)) from None
    changes = [{"key": k, "before": prof["params"][k]["value"], "after": p["value"]} for k, p in sorted(new.items())]
    lines = [f"{c['key']}: {c['before']} -> {c['after']}" for c in changes] or ["no profile value changes"]
    if kept:
        lines.append(f"kept (measured on this machine): {', '.join(kept)}")
    return Preview(f"Change {mid}'s configuration", tuple(lines),
                   {"machine_id": mid, "key": key, "config": res["choice"], "changes": changes, "kept": kept},
                   digest(["configure", mid, key, res["choice"], changes]))


def _configure_execute(app, params: dict, body: dict) -> dict:
    mid = _machine_id(app, params)
    return _studio(app).configure_machine(mid, {"key": params.get("key"), "config": params.get("config") or {}})


register_action(Action("keepout.set", "Add a keep-out zone to the machine, or replace the one of that name.",
                       _keepout_set_preview, _keepout_set_execute,
                       {"machine_id": "optional (default: the machine Control drives)", "name": "zone name",
                        "why": "what it protects", "x": "[lo, hi] machine mm or null", "y": "[lo, hi] or null",
                        "z": "[lo, hi] or null"}, state=_settings_state, ready=_settings_ready))
register_action(Action("keepout.remove", "Remove a keep-out zone from the machine.", _keepout_remove_preview,
                       _keepout_remove_execute, {"machine_id": "optional", "name": "zone name"},
                       state=_settings_state, ready=_settings_ready))
register_action(Action("machine.configure", "Change the machine's configuration (size, spindle, add-ons): its travel "
                       "and spindle limits follow.", _configure_preview, _configure_execute,
                       {"machine_id": "optional", "key": "library model key", "config": "{axis: option}"},
                       state=_settings_state, ready=_settings_ready))


# ---------------------------------------------------------------- a Haas program saved for the control (no motion:
# OtterCNC never moves a Haas; the machinist loads the file and proves it out). Saving is the person's (haas_api
# PERSON_ONLY), so an assistant asks for it through an approval, like the machine's other settings.
HAAS_KEYS = ("job_id", "name", "folder", "number", "units", "work_offset", "tool_map", "rpm", "coolant", "overwrite")


def _haas_body(app, params: dict) -> tuple[str, dict]:
    from controllers import haas_api as HA
    mid = _machine_id(app, params)
    if not isinstance(params.get("job_id"), str) or not params["job_id"]:
        raise ActionRefused("job_id: the job's written program (studio_write_program returns it)")
    try:
        ln = HA.load_link(mid, HA._root(app))
    except Exception as exc:  # noqa: BLE001 - not a Haas: the refusal
        raise ActionRefused(str(exc)) from None
    b = {k: params[k] for k in HAAS_KEYS if params.get(k) is not None}
    b.setdefault("folder", ln.get("save_folder") or "")
    if not str(b["folder"]).strip():
        raise ActionRefused("folder: where to save it (the USB stick or the Net Share, a folder this computer can write to)")
    return mid, b


def _haas_state(app, params: dict) -> dict:
    """A save binds to the machine's link (folder, next program number) and the program's files, not to a router's
    position: a Haas has none here."""
    from controllers import haas_api as HA
    mid = _machine_id(app, params)
    try:
        ln = HA.load_link(mid, HA._root(app))
    except Exception:  # noqa: BLE001
        ln = {}
    return {"machine": mid, "next_program": ln.get("next_program"), "save_folder": ln.get("save_folder")}


def _haas_ready(action: str, state: dict) -> None:
    return None  # nothing moves: no homing, connection or watchdog to wait for


def _haas_save_preview(app, params: dict) -> Preview:
    from controllers import haas_api as HA
    mid, b = _haas_body(app, params)
    pv = HA.preview(app, mid, b)
    if not pv.get("ok"):
        raise ActionRefused(pv.get("error") or "the program cannot be written as it stands")
    from pathlib import Path
    target = Path(str(b["folder"])).expanduser() / pv["filename"]
    lines = [f"writes {pv['filename']} ({pv['lines']} lines, {pv['units']}) to {b['folder']}",
             "tools: " + ", ".join(f"T{t['number']} {t.get('name') or t['plan_tool']} at {t.get('rpm') or '?'} rpm"
                                    for t in pv.get("tools") or []),
             "nothing moves: the machinist loads it at the control and proves it out"]
    if pv.get("hold"):
        lines[-1] = f"NOT CALIBRATED: the program stops before its first move, because {pv['hold']}. Read the real control, then save it again"
    if target.exists():
        lines.append(f"{pv['filename']} is already there: " + ("it is replaced" if b.get("overwrite") else "refused unless overwrite"))
    return Preview(f"Save {pv['filename']} for {mid}", tuple(lines),
                   {"machine_id": mid, "filename": pv["filename"], "folder": b["folder"], "text": pv["text"],
                    "tools": pv.get("tools"), "units": pv["units"], "not_calibrated": pv.get("hold") or "", "exists": target.exists()},
                   digest(["haas.save", mid, b, pv["text"]]))


def _haas_save_execute(app, params: dict, body: dict) -> dict:
    from controllers import haas_api as HA
    mid, b = _haas_body(app, params)
    out = HA.save(app, mid, b)
    if params.get("job") and out.get("filename"):   # the job records it, as the page's Save for the machine does
        out["recorded"] = _haas_record(app, str(params["job"]), params.get("setup"), out["filename"])
    return out


def _haas_record(app, job: str, setup: str | None, filename: str) -> str | None:
    """The saved file into the job's cut record of that setup (job_haas.js save: cut.saved {file, at}); the reason
    when it cannot be recorded (the file is saved either way)."""
    import datetime as _dt
    from intent import camdocs
    from studioapi import setupview as SV
    root = camdocs.root_for(app)
    try:
        env = camdocs.get(root, job)
        sid = SV.pick(env["doc"], setup)[1].get("id")
        j = dict(SV.job_state(env["doc"], sid))
        at = _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")
        j["cut"] = {**(j.get("cut") or {}), "saved": {"file": filename, "at": at}}
        camdocs.put(root, job, SV.with_job_state(env["doc"], sid, j), base_rev=env["rev"], by="studio")
        return None
    except (KeyError, FileNotFoundError, camdocs.DocError, camdocs.Conflict) as exc:
        return f"saved, but not recorded in job {job!r}: {str(exc).strip(chr(39))}"


register_action(Action("haas.save", "Save the job's Haas program (O#####.nc) to the USB stick or Net Share folder. No "
                       "motion: the machinist loads it and proves it out at the control.", _haas_save_preview,
                       _haas_save_execute,
                       {"machine_id": "the Haas (default: the machine Control drives)", "job_id": "the written program",
                        "folder": "where to save (default: the last folder)", "number": "program number (default: the next)",
                        "units": "inch|mm", "work_offset": "G54..G59", "tool_map": "{plan tool: T number}",
                        "rpm": "{plan tool: rpm}", "coolant": "flood|...", "overwrite": "bool",
                        "job": "the job to record the saved file in (its Cut step shows it)",
                        "setup": "that job's setup (default the first)"},
                       state=_haas_state, ready=_haas_ready))
