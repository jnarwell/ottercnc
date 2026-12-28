"""Pure functions for the HTTP layer to mount (gserve/twin are not touched here). Every function
takes plain values, returns JSON-able dicts, and raises ApiError (a ValueError) with a message
fit to show a user. `root` is the machines folder (default: <repo>/machines).

Motion is never started from here: session_approve records a named human's approval, and the
caller (executor / job runner, behind the safety kernel) runs the real test, then hands the
recording back with session_submit.
"""
from __future__ import annotations

from pathlib import Path

from learn import catalog as CAT
from learn import programme as PG
from learn import profile as P


class ApiError(ValueError):
    pass


def _wrap(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except (P.ProfileError, PG.LearnError, KeyError) as exc:
        raise ApiError(str(exc).strip("'\"")) from exc


# ---- machines + profile -------------------------------------------------------------------------
def list_machines(root: Path | None = None) -> list[dict]:
    return P.list_machines(root)


def create_machine(machine_id: str, name: str, kind: str, controller: str = "", root: Path | None = None) -> dict:
    return _wrap(P.create_machine, machine_id, name, kind, controller, root)


def select_machine(machine_id: str, root: Path | None = None) -> dict:
    return {"selected": _wrap(P.select_machine, machine_id, root)}


def get_profile(machine_id: str, root: Path | None = None) -> dict:
    return _wrap(P.load_profile, machine_id, root)


def get_history(machine_id: str, key: str | None = None, root: Path | None = None) -> list[dict]:
    _wrap(P.load_profile, machine_id, root)
    rows = P.read_history(machine_id, root)
    return [r for r in rows if key is None or r.get("key") == key]


# ---- catalog + programme ------------------------------------------------------------------------
def catalog(kind: str | None = None, controller: str | None = None, zone_names: tuple[str, ...] = ()) -> dict:
    """zone_names: the machine's keep-out zones, named in its keep-out steps (none: the plain words)."""
    tests = CAT.for_kind(kind, controller) if kind else [t for t in CAT.TESTS if CAT.fits(t, controller)]
    return {"tests": [CAT.to_dict(t, zone_names) for t in tests],
            "equipment": [{"id": e.id, "label": e.label, "detail": e.detail, "rank": e.rank}
                          for e in CAT.EQUIPMENT.values()]}


def programme_state(machine_id: str, root: Path | None = None) -> dict:
    return _wrap(PG.programme_state, machine_id, root)


def set_equipment(machine_id: str, owned: list[str], root: Path | None = None) -> dict:
    return {"equipment_owned": _wrap(PG.set_equipment_owned, machine_id, owned, root)["equipment_owned"]}


# ---- wizard session -----------------------------------------------------------------------------
def session_start(machine_id: str, test_id: str, context: dict | None = None, root: Path | None = None) -> dict:
    return _wrap(PG.start, machine_id, test_id, root, context)


def session_get(machine_id: str, root: Path | None = None) -> dict | None:
    return _wrap(PG.current, machine_id, root)


def session_step(machine_id: str, observations: dict | None = None, root: Path | None = None) -> dict:
    """Setup: auto checks from observations (e.g. {"homed": true, "dial_conf": 1.6, "mic_peak": 0.4,
    "state": "Idle", "setup_in_keep_out": false}). Sim: runs the plan check."""
    return _wrap(PG.step, machine_id, observations, root)


def session_confirm(machine_id: str, item: str | int | None = None, value: object = None, by: str | None = None,
                    root: Path | None = None) -> dict:
    return _wrap(PG.confirm, machine_id, item, value, by, root)


def session_approve(machine_id: str, by: str, human: bool = False, root: Path | None = None) -> dict:
    """human must be True and set by the HTTP layer from an authenticated person, never from an
    agent's request body."""
    return _wrap(PG.approve, machine_id, by, human, root)


def session_submit(machine_id: str, result: dict, source: str | None = None, root: Path | None = None) -> dict:
    return _wrap(PG.submit, machine_id, result, root, source)


def session_abort(machine_id: str, reason: str = "", root: Path | None = None) -> dict:
    return _wrap(PG.abort, machine_id, reason, root)


def propose_update(machine_id: str, root: Path | None = None) -> list[dict]:
    """The proposed profile changes of the session under review (diff with confidence)."""
    s = _wrap(PG.current, machine_id, root)
    if not s or s["phase"] != "review":
        raise ApiError("no session under review")
    return s["proposals"]


def accept_update(machine_id: str, keys: list[str] | None = None, by: str = "user", root: Path | None = None) -> dict:
    return _wrap(PG.accept, machine_id, keys, by, root)


def reject_update(machine_id: str, by: str = "user", reason: str = "", root: Path | None = None, practice: bool = False) -> dict:
    return _wrap(PG.reject, machine_id, by, reason, root, practice)


# Things a person must do or attest at the machine (audit 1, C10): an agent cannot tick them.
PHYSICAL_MSG = {
    "confirm": "a person must confirm setup steps at the machine (equipment present, pin in the collet, "
               "plunger along its axis, measured values); agents can read the session and step machine checks",
    "equipment": "a person says which measuring equipment the shop owns; agents can read it",
    "submit": "a real run's recording comes from session/run or a person; agents can't submit results",
}
PHYSICAL = [["session", "confirm"], ["equipment"], ["session", "submit"]]


def _tasks():
    from agentapi.tasks import SHARED
    return SHARED


def machine_epoch(app) -> int | None:
    """The machine connection's epoch: it moves on every connect, home, STOP / re-arm and work zero
    (service.bump_epoch). An approval holds for the epoch it was given in, nothing later."""
    svc = getattr(app, "svc", None)
    try:
        return int(svc.epoch) if svc is not None else None
    except (AttributeError, TypeError, ValueError):
        return None


def _stamp_approval(app, mid: str, s: dict, root) -> dict:
    ep = machine_epoch(app)
    if ep is None or not s.get("approval"):
        return s
    state = PG.load_state(mid, root)
    sess = {**state["session"], "approval": {**state["session"]["approval"], "epoch": ep,
                                             "boot": getattr(app, "boot_id", None)}}
    return PG.save_state({**state, "session": sess}, root)["session"]


def _box_gate(app, mid: str, s: dict, root) -> dict:
    """The plan check, against where the tool is now and the homed box (hunt M3): a test whose moves
    would leave the box fails its plan check with how far to jog, before anyone approves it."""
    from learn import run as RUN
    try:
        b = CAT.build(s["test_id"], s.get("context"))
    except (KeyError, ValueError):
        return s
    if b.get("kind") != "suite":
        return s
    try:
        why = RUN.box_problem(app.svc.status(), list(b["tests"]))
    except Exception:  # noqa: BLE001 - no position to check against: the run's own guards still apply
        return s
    if not why:
        return s
    state = PG.load_state(mid, root)
    sess = {**state["session"], "phase": "sim", "sim": {**(s.get("sim") or {}), "ok": False, "error": why}}
    return PG.save_state({**state, "session": sess}, root)["session"]


def live_run(mid: str) -> dict | None:
    """The learn run the server is doing for this machine now, so a reloaded page picks it up."""
    for t in _tasks().list("learn-run"):
        if (t.get("meta") or {}).get("machine") == mid and t["state"] == "running":
            return t
    return None


def cancel_task(app, tid: str):
    """Cancel a task. A learn run that moves the machine is stopped now, the way STOP stops it
    (learn.run.halt), not at the run's next progress check: the flag goes up first, so the run
    ends as cancelled rather than as a failed run."""
    t = _tasks().get(tid)
    _tasks().cancel(tid)
    if t.kind == "learn-run" and t.state == "running" and app is not None:
        from learn import run as RUN
        RUN.halt(app, bool(t.meta.get("moves")))
    return t


ABORT_WAIT_S = 12.0  # the run's own unwinding after the stop (learn.run joins its suite for 10 s)


def stop_live_run(app, mid: str) -> None:
    """Abort while a run is live (hunt2 learn B1): stop it as Cancel does and wait until it has let
    go of the machine, so no run carries on (or waits on a prompt no screen shows) after the session ends."""
    live = live_run(mid)
    if live is None:
        return
    cancel_task(app, live["id"])
    _tasks().wait(live["id"], ABORT_WAIT_S)


def _zone_names(app, mid: str | None) -> tuple[str, ...]:
    if not mid:
        return ()
    from studioapi import settings as S
    return tuple(z["name"] for z in S.machine_entry_rules(app, mid).get("keep_out", []))


# ---- HTTP hand-off (agentapi.routes delegates /api/learn/* here) -------------------------------
def handle(app, method: str, path: str, query: dict, body, agent: str | None):
    """Route /api/learn/* to the functions above. Returns (code, obj), or None if not ours.
    `agent` is set when the caller sent the agent header: agents may read, start and step
    sessions, but only a person (no agent header) may approve a real run or accept a profile change."""
    R = getattr(app, "machines_root", None)   # --sim: a copy, never the real machines/
    q = {k: (v[0] if isinstance(v, list) else v) for k, v in (query or {}).items()}
    b = body if isinstance(body, dict) else {}
    parts = [p for p in path.split("/") if p][2:]          # after "api", "learn"
    try:
        if method == "GET":
            if parts == ["machines"]:
                return 200, {"machines": list_machines(root=R)}
            if parts == ["catalog"]:
                return 200, catalog(q.get("kind"), q.get("controller"), _zone_names(app, q.get("machine")))
            if len(parts) == 2:
                mid, what = parts
                if what == "profile":
                    return 200, get_profile(mid, root=R)
                if what == "history":
                    return 200, {"history": get_history(mid, q.get("key"), root=R)}
                if what in ("state", "session") and app is not None and live_run(mid) is None:
                    from learn import run as RUN
                    try:
                        RUN.expire_stale_approval(app, mid, R)
                    except PG.LearnError:
                        pass
                if what == "state":
                    return 200, {**programme_state(mid, root=R), "run_task": live_run(mid)}
                if what == "session":
                    return 200, {"session": session_get(mid, root=R)}
                if what == "observations":
                    from learn import observe
                    return 200, {"observations": observe.observations(app, session_get(mid, root=R), mid),
                                 "sim": observe.sim_hint(app)}
                if what == "proposal":
                    return 200, {"changes": propose_update(mid, root=R)}
            if len(parts) == 2 and parts[0] == "tasks":
                return 200, _tasks().get(parts[1]).to_dict()
            if len(parts) == 3 and parts[1] == "tasks":  # the wizard asks under the machine: /<id>/tasks/<task>
                return 200, _tasks().get(parts[2]).to_dict()
            return None
        if method != "POST":
            return None
        if len(parts) == 3 and parts[0] == "tasks" and parts[2] == "cancel":
            return 200, cancel_task(app, parts[1]).to_dict()
        if len(parts) == 4 and parts[1] == "tasks" and parts[3] == "cancel":
            return 200, cancel_task(app, parts[2]).to_dict()
        if parts == ["machines"]:
            return 200, create_machine(b["id"], b.get("name", b["id"]), b.get("kind", "router"),
                                       b.get("controller", ""), root=R)
        if len(parts) == 3 and parts[0] == "machines" and parts[2] == "select":
            return 200, select_machine(parts[1], root=R)
        if len(parts) >= 2:
            mid, rest = parts[0], parts[1:]
            human_only = rest in (["session", "approve"], ["accept"], ["reject"])
            if human_only and agent:
                return 403, {"error": "a person must do this in Studio; agents can't approve "
                                      "real runs or accept profile changes"}
            if agent and rest in PHYSICAL:
                return 403, {"error": PHYSICAL_MSG[rest[-1]]}
            if rest == ["equipment"]:
                out = set_equipment(mid, list(b.get("owned", [])), root=R)
                if app is not None:   # the shop's one list (settings "equipment"), shared by every machine
                    try:
                        from studioapi import profiles as PR
                        PR.share_equipment(app, out["equipment_owned"], R, skip=mid)
                    except Exception:  # noqa: BLE001 - this machine's list is written; the rest catch up
                        pass
                return 200, out
            if rest == ["session", "start"]:
                return 200, session_start(mid, b["test_id"], b.get("context"), root=R)
            if rest == ["session", "step"]:
                obs = b.get("observations")
                if obs is None and app is not None:  # the wizard's default: what the machine shows now
                    from learn import observe
                    obs = observe.observations(app, session_get(mid, root=R), mid)
                cur = session_get(mid, root=R) or {}
                out = session_step(mid, obs, root=R)
                if cur.get("phase") == "sim" and out.get("phase") == "approval" and app is not None:
                    out = _box_gate(app, mid, out, R)
                return 200, out
            if rest == ["session", "run"]:
                from learn import run as RUN
                try:
                    t = RUN.start(app, _tasks(), mid, str(b.get("mode", "")), R, agent)
                except RUN.RunRefused as exc:
                    return exc.code, {"error": str(exc)}
                return 202, {"task": t.id, "state": t.state, "planned_s": t.meta.get("planned_s")}
            if rest == ["session", "confirm"]:
                return 200, session_confirm(mid, b.get("item"), b.get("value"), b.get("by"), root=R)
            if rest == ["session", "approve"]:
                s = session_approve(mid, b.get("by") or "user", human=True, root=R)
                return 200, _stamp_approval(app, mid, s, R)
            if rest == ["session", "submit"]:
                if "form" in b:  # readings a person typed on the wizard's form (catalog.FORMS)
                    s = session_get(mid, root=R) or {}
                    if not s.get("test_id"):
                        raise ApiError("no session in progress")
                    result = CAT.form_result(s["test_id"], b["form"] if isinstance(b["form"], dict) else {},
                                             job=s.get("job_meta"))
                    by = str(b.get("by") or "").strip()
                    if not by:
                        raise ApiError("type your name first: the readings are recorded with it")
                    return 200, session_submit(mid, result, f"readings entered by {by}", root=R)
                return 200, session_submit(mid, b["result"], b.get("source"), root=R)
            if rest == ["session", "abort"]:
                stop_live_run(app, mid)
                return 200, session_abort(mid, b.get("reason", ""), root=R)
            if rest == ["accept"]:
                done = accept_update(mid, b.get("keys"), b.get("by") or "user", root=R)
                if app is not None:  # a tool's own bend belongs to the tool assembly in the library
                    from intent import toollib as TL, toolsapi
                    if toolsapi.attach_from_learn(TL.path_for(app), done):
                        TL.sync(TL.load(TL.path_for(app)))
                return 200, done
            if rest == ["reject"]:
                from learn import observe
                return 200, reject_update(mid, b.get("by") or "user", b.get("reason", ""), root=R,
                                          practice=R is not None and observe.sim_hint(app) is not None)
        return None
    except (ApiError, ValueError) as exc:
        return 400, {"error": str(exc)}
    except KeyError as exc:
        msg = str(exc).strip("'\"")
        return (404, {"error": msg}) if msg.startswith("no task") else (400, {"error": f"missing field {exc}"})
