"""Plain functions for the HTTP / MCP / CLI layers to mount. JSON in, JSON out. Errors raise
ValueError subclasses (ProfileError, SpecError, EmitRefused) whose message is safe to show.

    profile_get(machine_id)        -> profile dict
    optimize(job_spec)             -> sweep report (frontier, chosen, tried, wall_s, next test)
    solve(job_spec)                -> plan dict (choices, per-feature and per-segment explain,
                                      "plan_id": the plan's fingerprint)
    emit(plan, out_dir)            -> [job.json dicts + "dir"]: writes THE solved plan (held by
                                      plan_id, never re-solved); refuses a plan whose content no
                                      longer matches its plan_id, or whose profile moved

Each takes progress(fraction, stage) for background tasks (see agentapi.tasks).
"""
from __future__ import annotations

import gzip
import hashlib
import json
import sys
import threading
from collections import OrderedDict
from pathlib import Path

from intent import emit as E, optimize as O, profile as P, solve as S, spec as SP

PLAN_CACHE_MAX = 32
_PLANS: "OrderedDict[str, S.Plan]" = OrderedDict()
_PLANS_LOCK = threading.Lock()


def profile_get(machine_id: str = "shapeoko-4xl", root: Path | None = None) -> dict:
    return P.load(machine_id, root or P.MACHINES).to_dict()


def _load(job_spec: dict, root: Path | None):
    s = SP.from_dict(job_spec)
    return s, P.load(s.machine, root or P.MACHINES)


def _fingerprint(profile: P.Profile) -> str:
    return hashlib.sha256(json.dumps(profile.to_dict(), sort_keys=True).encode()).hexdigest()[:16]


def profile_moved(plan: dict, prof: P.Profile) -> list[str] | None:
    """None when the profile still answers what the plan read; else the keys that moved ([] when
    the plan predates profile_reads and only the whole-profile hash can say it moved)."""
    reads = plan.get("profile_reads")
    if reads is None or not isinstance(plan.get("profile_uses"), dict):
        return None if plan.get("profile_fingerprint") == _fingerprint(prof) else []
    now = P.uses(prof, [tuple(r) for r in reads])
    was = plan["profile_uses"]
    moved = sorted(k for k in set(now) | set(was) if now.get(k) != was.get(k))
    return moved or None


def _last_change(machine: str, root: Path | None, keys: list[str] | None = None) -> str:
    """The newest profile history line about a key that moved, in words (", by passive spindle-load
    fit at 14:02: cut_force_k_n_per_mm2"): a refused write says what moved, so a person knows why to
    plan again. Never fails the refusal."""
    try:
        from learn import profile as LP
        rows = LP.read_history(machine, root)
    except Exception:  # noqa: BLE001 - only decorates a refusal
        return ""
    if keys:
        rows = [r for r in rows if r.get("key") in keys] or [{"key": keys[0]}]
    if not rows:
        return ""
    r = rows[-1]
    ev = (r.get("evidence") or {}).get("event") or "an update"
    at = str(r.get("ts") or "")[11:16]
    key = _key_words(r.get("key"))
    return f" ({ev}{' at ' + at if at else ''}{': ' + key if key else ''})"


def _passive_note(machine: str, root: Path | None, keys: list[str] | None) -> str | None:
    """When every key that moved since the plan was solved was last changed by a passive fit (the
    machine watched itself cut; learn/haas_passive.py), the plan still writes: the program is the one
    the person reviewed, and this says a newer value is waiting. A deliberate change (a test, a
    setting, a limit) returns None and the write is refused. Haas path: a planned job could not post
    while the Haas cut another one."""
    if not keys:
        return None
    try:
        from learn import profile as LP
        rows = LP.read_history(machine, root)
    except Exception:  # noqa: BLE001 - unknown history: refuse as before
        return None
    last = {}
    for r in rows:
        if r.get("key") in keys:
            last[r["key"]] = r
    if set(last) != set(keys) or not all(str((r.get("evidence") or {}).get("event") or "").startswith("passive")
                                         for r in last.values()):
        return None
    words = ", ".join(sorted({_key_words(k) or k for k in keys}))
    return f"Written with the values you planned with; OtterCNC has since refined {words} from watching the machine cut. Plan again to use it."


# a profile key in a machinist's words (the same words as studio/js/views/flow_logic.js PARAM_WORDS)
_PARAM_WORDS = {"kn_per_mm2": "cutting force per chip area", "stiffness": "stiffness", "chatter": "chatter limit",
                "runout": "runout", "lost_motion": "lost motion"}


def _key_words(key) -> str:
    if not key:
        return ""
    q = "".join(ch for ch in str(key).lower() if ch.isalnum())
    hit = next((w for k, w in _PARAM_WORDS.items() if k.replace("_", "") in q), None)
    return hit or str(key).replace("_", " ")


def plan_fingerprint(plan: dict) -> str:
    """Hash of everything a plan dict says except its own id (what emit verifies)."""
    from agentapi.approvals import canonical  # integral floats -> int, 9 significant digits, sorted keys
    body = {k: v for k, v in plan.items() if k != "plan_id"}
    return hashlib.sha256(canonical(body).encode()).hexdigest()[:20]


def optimize(job_spec: dict, root: Path | None = None, progress=None) -> dict:
    s, prof = _load(job_spec, root)
    rep = O.sweep(s, prof, progress=(lambda k, n, st: progress(k / max(n, 1), st)) if progress else None)
    rep.pop("_chosen", None)
    return rep


def stack_get(machine: str, y, root: Path | None = None) -> dict:
    """GET /api/intent/stack?machine=&y=: the machine's kind, its default stack for a stock y mm
    deep, and the rule each case follows with its source (intent.stack.RULES)."""
    from intent import stack as STK
    kind = P.load(machine, root or P.MACHINES).kind
    try:
        yy = float(y) if y is not None else 100.0
    except ValueError:
        raise ValueError("y must be the stock's depth in mm") from None
    if not 0 < yy <= 5000:
        raise ValueError("y must be the stock's depth in mm, more than 0")
    return {"machine": machine, "machine_kind": kind, "version": STK.VERSION,
            "default": STK.to_dict(STK.default_for(kind, {"y": yy})), "rules": STK.RULES}


def _solve(s, prof, progress=None) -> tuple[S.Plan, list]:
    """The plan, and the profile reads it rests on (intent.profile.reading)."""
    with P.reading() as reads:
        plan = S.solve(s, prof, progress)
    return plan, P.reads_list(reads)


def _plan_dict(plan: S.Plan, job_spec: dict, reads: list | None = None) -> dict:
    uses = P.uses(plan.profile, reads) if reads is not None else None
    return {
        "job_spec": SP.to_dict(plan.spec), "machine": plan.profile.id,
        # what the plan read from the profile, and a hash per key of the values it read: emit refuses
        # only when one of those moved, never for a write the plan did not read (haas path gap 1)
        "profile_fingerprint": P.uses_fingerprint(uses) if uses is not None else _fingerprint(plan.profile),
        **({"profile_reads": reads, "profile_uses": uses} if uses is not None else {}),
        "ok": plan.ok, "errors": plan.errors, "warnings": plan.warnings, "no_plan": plan.no_plan,
        "choices": {fid: fx.get("chosen") for fid, fx in plan.features.items()},
        "features": plan.features,
        "next_test": plan.report.get("next_test"),
        "optimize": {"tried": plan.report["tried"], "wall_s": plan.report["wall_s"]},
        "search": _search(plan.report),
        "predicted_time_s": plan.report.get("predicted_time_s"),
        # what is under and around the part, and per through-feature one line: what its bottom does and why
        "stack": plan.stack,
        # the order the features are cut in (inside features first, the cut-out last), then the unplanned
        "cut_order": list(dict.fromkeys([q.feature.id for tj in plan.jobs for q in tj.ops]
                                        + [f.id for f in plan.spec.features])),
        "jobs": [{"name": tj.name, "tool": tj.tool.key, "dials": tj.dials, "moves": len(tj.moves()),
                  # the cutter's shape, so the page carves the stock with what will really cut it
                  "cutter": {"kind": tj.tool.kind, "dia_mm": tj.tool.dia, "angle_deg": tj.tool.angle},
                  "segments": tj.segments,
                  # tool-centre moves in work mm, aligned with segments (Studio draws and plays them)
                  "path": [[round(m[0], 3), round(m[1], 3), round(m[2], 3), round(m[3] or 0)] for m in tj.moves()],
                  "pauses": {str(k): v for k, v in tj.pauses.items()}} for tj in plan.jobs],
    }


SEARCH_KEYS = ("time_s", "pred_error_mm", "tool_wear", "tool", "dial", "strategy", "ap_mm", "ae_frac", "binding")


def _search(report: dict) -> dict:
    """Per feature, what the sweep searched and its time-vs-error Pareto front (the planner's numbers)."""
    out = {}
    for fid, fx in report.get("features", {}).items():
        pick = lambda r: {k: r[k] for k in SEARCH_KEYS if k in r} if r else None  # noqa: E731
        out[fid] = {"tried": fx["tried"], "feasible": fx["feasible"], "searched": fx.get("searched"),
                    "frontier": [pick(r) for r in fx["frontier"]], "chosen": pick(fx["chosen"]),
                    "chosen_on_frontier": fx["chosen_on_frontier"], "rejected": fx["rejected"],
                    "priority": fx["priority"], "tolerance_mm": fx["tolerance_mm"],
                    "stickout_hint": fx.get("stickout_hint"),
                    "tolerance_hint": fx.get("tolerance_hint"), "assembly": fx.get("assembly"),
                    "cut_direction": fx.get("cut_direction"), "open_theses": fx.get("open_theses"),
                    "speed": fx.get("speed")}
    return out


def _solve_apart(s, prof, progress=None) -> tuple[S.Plan, list]:
    """_solve in its own process (intent.worker says why); here if that process cannot give an answer."""
    from intent import worker
    try:
        return worker.solve(s, prof, progress)
    except worker.WorkerFailed as exc:
        print(f"intent: solving in the server's process ({exc})", file=sys.stderr)
        return _solve(s, prof, progress)


def solve(job_spec: dict, root: Path | None = None, progress=None, library: list[dict] | None = None,
          apart: bool = False) -> dict:
    """library: the shop's tool library (intent.toollib); tools the plan chose that are not in it
    come back as "not_in_library" (the person must buy, borrow or swap them)."""
    s, prof = _load(job_spec, root)
    plan, reads = (_solve_apart if apart else _solve)(s, prof, progress)
    d = json.loads(json.dumps(_plan_dict(plan, job_spec, reads), default=_plain))  # what the client will hold
    if library is not None:
        from intent import toollib as TL
        used = [c["tool"] for c in d["choices"].values() if c] + [j["tool"] for j in d["jobs"]]
        d["not_in_library"] = TL.missing(library, used)
    d["plan_id"] = plan_fingerprint(d)
    with _PLANS_LOCK:
        _PLANS[d["plan_id"]] = plan
        _PLANS.move_to_end(d["plan_id"])
        while len(_PLANS) > PLAN_CACHE_MAX:
            _PLANS.popitem(last=False)
    return d


def _stable(plan: dict) -> str:
    """The plan's content without what changes between identical solves (the sweep's wall time)."""
    from agentapi.approvals import canonical
    # not_in_library: the shop's library checked against the plan afterwards, not the planner's output
    body = {k: v for k, v in plan.items() if k not in ("plan_id", "optimize", "not_in_library")}
    body["tried"] = (plan.get("optimize") or {}).get("tried")
    return hashlib.sha256(canonical(body).encode()).hexdigest()


def _resolve_again(plan: dict, s, prof, progress=None) -> S.Plan:
    """A plan this server no longer holds (Studio restarted, A10): solve its spec again against
    the same profile and use it only if it is the same plan the person reviewed."""
    again, reads = _solve_apart(s, prof, progress)
    d = json.loads(json.dumps(_plan_dict(again, plan["job_spec"], reads if "profile_reads" in plan else None),
                              default=_plain))
    if _stable(d) != _stable(plan):
        raise E.EmitRefused("this plan cannot be rebuilt exactly as it was reviewed (the planner changed): "
                            "solve again")
    return again


# ---- plans kept on disk, so a reopened job shows its plan without solving (audit 2 A10)
PLAN_ID = __import__("re").compile(r"^[0-9a-f]{20}$")


def plans_dir(app) -> Path:
    from intent import camdocs
    return camdocs.root_for(app) / "plans"


def keep_plan(app, plan: dict) -> None:
    d = plans_dir(app)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / f"{plan['plan_id']}.json.gz.tmp"
    tmp.write_bytes(gzip.compress(json.dumps(plan).encode(), 3))   # a carved sign's plan is 45 MB as text
    tmp.replace(d / f"{plan['plan_id']}.json.gz")


def kept_plan(app, plan_id: str) -> dict:
    if not PLAN_ID.match(plan_id or ""):
        raise KeyError("no plan with that id")
    try:
        z = plans_dir(app) / f"{plan_id}.json.gz"
        return json.loads(gzip.decompress(z.read_bytes()) if z.exists() else (plans_dir(app) / f"{plan_id}.json").read_text())
    except (OSError, EOFError, ValueError) as exc:
        raise KeyError("no plan with that id") from exc


def _plain(o):
    if hasattr(o, "item"):
        return o.item()
    return str(o)


def emit(plan: dict, out_dir: str | Path, root: Path | None = None, progress=None) -> list[dict]:
    """Write the plan solve() returned. Nothing is re-solved: the server holds the solved plan
    under plan_id; the dict sent back must hash to that id (so what the user reviewed is what
    is written) and the machine profile must be the one it was solved against."""
    if not isinstance(plan, dict) or "job_spec" not in plan:
        raise E.EmitRefused("plan must be the dict solve() returned")
    s, prof = _load(plan["job_spec"], root)
    moved = profile_moved(plan, prof)
    note = _passive_note(s.machine, root, moved)
    if moved is not None and note is None:
        raise E.EmitRefused(f"the machine profile changed since this plan was solved{_last_change(s.machine, root, moved)}: "
                            "plan again so the program uses the new values")
    pid = plan.get("plan_id")
    if not pid:
        raise E.EmitRefused("plan has no plan_id: send the plan exactly as solve returned it")
    if plan_fingerprint(plan) != pid:
        raise E.EmitRefused("the plan was changed after solving (its content no longer matches plan_id): solve again")
    with _PLANS_LOCK:
        held = _PLANS.get(pid)
    if held is None:
        held = _resolve_again(plan, s, prof, progress)
    metas = E.emit(held, Path(out_dir), progress)
    return [{**{k: v for k, v in m.items() if k != "intent"}, **({"profile_note": note} if note else {})} for m in metas]


# ---- HTTP hand-off (agentapi.routes delegates /api/intent/* here) ------------------------------
from agentapi import simjobs as _simjobs  # noqa: E402
from agentapi.tasks import SHARED as _SHARED  # noqa: E402

TASKS = _SHARED


def _machines_root(app) -> Path | None:
    """--sim: the copy Learn writes (app.machines_root), so a sim Learn session moves the sim's CAM."""
    return getattr(app, "machines_root", None)


def _default_machine(app) -> str:
    """The user's active machine when a request names none (audit 2 C13); the seed id only when
    the user has none at all."""
    from studioapi.settings import default_machine
    return default_machine(app) or "shapeoko-4xl"


def _post(app, b: dict, root: Path | None, progress=None) -> dict:
    name = str(b.get("name", ""))
    if app is None or getattr(app, "jobs", None) is None:
        raise ValueError("posting needs the server's job runner")
    if "plan" not in b:
        raise KeyError("plan")
    _simjobs.refresh(app)
    out = _simjobs.post_dir(app, name, bool(b.get("overwrite")))
    existed = out.exists()
    try:
        metas = emit(b["plan"], out, root, progress)
    except Exception:
        if not existed and out.exists():  # a refused or cancelled post leaves nothing behind
            import shutil
            shutil.rmtree(out, ignore_errors=True)
        raise
    # one program per tool, in the plan's cutting order (job_ids is sorted by name): Cut runs them
    # in this order with a tool change between, and a Haas post joins them in it (programs.json)
    rootp = Path(app.jobs.root)
    programs = [{"id": "/".join(Path(m["dir"]).relative_to(rootp).parts), "name": m["name"], "tool": m["tool"],
                 "tool_name": m.get("tool_name"), "tool_dia_mm": m.get("tool_dia_mm"), "cycle_min": m.get("cycle_min")}
                for m in metas]
    (out / "programs.json").write_text(json.dumps({"order": [Path(m["dir"]).name for m in metas]}, indent=1))
    return {"jobs": metas, "dir": str(out), "name": out.name, "renamed": out.name != name,
            "job_ids": _simjobs.job_ids(app, out), "programs": programs, "sim": _simjobs.is_sim(app),
            **({"note": metas[0]["profile_note"]} if metas and metas[0].get("profile_note") else {})}


def _library(app, machine: str | None = None) -> list[dict] | None:
    """The tool library plans for this machine use (the shop's, or a Haas's control table),
    synced into the planner's tools (None without a server app)."""
    if app is None:
        return None
    from intent import toollib as TL
    from intent import toolsapi
    lib = toolsapi.library_for(app, machine)
    # the planner's tools hold the whole shop: a job for another machine still finds its own cutter
    TL.sync(lib if toolsapi._haas(app, machine) else TL.load(TL.path_for(app)))
    return lib


def handle(app, method: str, path: str, query: dict, body, agent: str | None):
    """GET  /api/intent/profile[?machine=id]
       POST /api/intent/optimize {job_spec, async?}   /api/intent/solve {job_spec, async?}
       POST /api/intent/emit {plan_id | plan, name, overwrite?, async?} -> jobs/<today>/<name>/ (sim:
            sim-runs/jobs/sim-<today>/<name>/); an existing <name> becomes <name>-2, -3 ...
            unless overwrite is true
       async: true -> 202 {"task": id}; GET /api/intent/tasks[/<id>]; POST /api/intent/tasks/<id>/cancel
       GET  /api/intent/plans/<plan_id>: a solved plan, kept on disk (cam-docs/plans/), so a reopened
            job shows its plan after a restart; emitting it re-solves and checks it is the same plan
    None of these move the machine, so agents may call them; running the emitted job still
    goes through the job runner's checks and, for agents, an approval."""
    q = {k: (v[0] if isinstance(v, list) else v) for k, v in (query or {}).items()}
    b = body if isinstance(body, dict) else {}
    route = path[len("/api/intent"):].strip("/")
    root = _machines_root(app)
    try:
        if method == "GET" and route == "profile":
            return 200, profile_get(q.get("machine") or _default_machine(app), root)
        if method == "GET" and route == "stack":
            return 200, stack_get(q.get("machine") or _default_machine(app), q.get("y"), root)
        if method == "GET" and route.startswith("plans/"):
            try:
                return 200, kept_plan(app, route[len("plans/"):])
            except KeyError:
                return 404, {"error": "no plan with that id on this server (solve the job again)"}
        if method == "GET" and route == "tasks":
            return 200, {"tasks": TASKS.list()}
        if method == "GET" and route.startswith("tasks/"):
            return 200, TASKS.get(route[len("tasks/"):]).to_dict()
        if method != "POST":
            return None
        if route.startswith("tasks/") and route.endswith("/cancel"):
            return 200, TASKS.cancel(route[len("tasks/"):-len("/cancel")]).to_dict()
        if route in ("optimize", "solve"):
            spec = b.get("job_spec", b)
            if isinstance(spec, dict) and not spec.get("machine"):
                spec = {**spec, "machine": _default_machine(app)}
        mach = spec.get("machine") if route in ("optimize", "solve") and isinstance(spec, dict) else None
        if route == "optimize":
            _library(app, mach)
            work = lambda rep: optimize(spec, root, rep)  # noqa: E731
        elif route == "solve":
            lib = _library(app, mach)

            def work(rep, spec=spec, lib=lib):
                d = solve(spec, root, rep, lib, apart=True)
                try:
                    keep_plan(app, d)
                except OSError:  # a plan that cannot be kept is still a plan
                    pass
                return d
        elif route == "emit":
            if not _simjobs.NAME.match(str(b.get("name", ""))):
                return 400, {"error": "name must be lowercase letters, digits and dashes"}
            # the plan's tools must be the planner's tools again: after a restart, a Haas plan kept on
            # disk names the control's T1..Tn, which nothing has synced in yet (haas-path)
            if "plan" not in b and b.get("plan_id"):   # the kept plan by its id: a carved sign's plan is over 10 MB to send back
                try:
                    b = {**b, "plan": kept_plan(app, str(b["plan_id"]))}
                except KeyError:
                    return 400, {"error": "no plan with that id on this server (solve the job again)"}
            pl = b.get("plan") if isinstance(b.get("plan"), dict) else {}
            js = pl.get("job_spec") if isinstance(pl.get("job_spec"), dict) else {}
            _library(app, js.get("machine") or _default_machine(app))
            work = lambda rep: _post(app, b, root, rep)  # noqa: E731
        else:
            return None
        if b.get("async") is True:
            if route != "emit":
                SP.from_dict(spec)  # a bad spec is a 400 now, not a failed task later
            t = TASKS.start(route, work, {"by": agent} if agent else None)
            return 202, {"task": t.id, "state": t.state}
        return 200, work(None)
    except KeyError as exc:
        msg = str(exc).strip("'\"")
        return (404, {"error": msg}) if msg.startswith("no task") else (400, {"error": f"missing field {exc}"})
    except ValueError as exc:
        return 400, {"error": str(exc)}
