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
"""
from __future__ import annotations

import time

from .approvals import Action, Preview, digest, register_action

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
    detail = {"job_id": a["job_id"], "mode": a["mode"], "lines": len(plan.lines), "est_s": round(plan.est_s),
              "path": job_path_preview(plan), "bbox": {"lo": list(plan.lo), "hi": list(plan.hi)},
              "lo": list(plan.lo), "hi": list(plan.hi), "region": region.why, "comp": dict(plan.comp),
              "air_mm": jobs.air_mm if not real else None, "dfm_ok": jobs.job.dfm_ok,
              "air_done": status.get("air_done"), "gov": a["gov"],
              "max_feed": max((st.feed for st in plan.steps if st.kind == "move"), default=0),
              "spindle": real}
    if real and not status.get("air_done"):
        summary.append("note: no air cut of this job at this zero yet")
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
    return Preview(f"Set work zero ({axes.lower()})",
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
register_action(Action("workzero.set", "Set work zero at the current position or a given MPos. No motion, but every "
                       "later cut is placed from it, so a person approves it.", _wz_preview, _wz_execute,
                       {"axes": "xy|z|xyz", "mpos": "[x, y, z] machine mm, optional (default: where the machine is)"}))
