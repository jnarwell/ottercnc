"""The learn programme per machine: what is done, what is missing, what to do next, and the
wizard session. State lives in machines/<id>/learn_state.json and survives restarts.

Session phases, in order (abort is possible from any phase before done):

  equipment  each item ticked                                   confirm(item=<equipment id>)
  setup      each step: auto checks from observations,          step(observations) / confirm(value=..., by=...)
             measured values typed, confirms by a named person
  sim        plan check on the simulator (preflight / G-code)   step()
  approval   a HUMAN approves the real run, by name             approve(by=..., human=True)
  real_run   the caller runs it (executor / job runner) and     submit(result)
             hands back the recording
  review     proposed profile update (diff with confidence)     accept(keys) / reject()
  done | aborted | failed

This module never moves a machine. A real run cannot be reached without the approval flag, and
the approval cannot come from a sim result or from an agent flag.
"""
from __future__ import annotations

import copy
import datetime as dt
import json
import uuid
from pathlib import Path

from learn import analyses, catalog, checks
from learn import profile as P

PHASES = ("equipment", "setup", "sim", "approval", "real_run", "review", "done", "aborted", "failed")
STATE_VERSION = 1

# how much each key matters to planning (the intent engine leans hardest on the first group)
WEIGHT = {"lost_motion": 1.0, "stiffness": 1.0, "chatter_lines": 0.9, "cut_force": 0.9, "deflection": 0.8,
          "spindle_dial": 0.8, "steps_per_mm": 0.5, "max_rate": 0.3, "accel": 0.3, "travel": 0.3,
          "spindle_flutes": 0.1}
GAP = {"default": 1.0, "estimated": 0.6, "measured": 0.0}
STALE_GAP = 0.5
RISK_COST = {"none": 0.0, "low": 0.3, "medium": 1.0, "high": 2.0}
METAL_COST = 1.5
EQUIP_COST = 0.5  # per rank of each item not declared owned


class LearnError(ValueError):
    pass


def _now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def weight(key: str) -> float:
    return next((w for p, w in WEIGHT.items() if key.startswith(p)), 0.3)


# ---- state file ---------------------------------------------------------------------------------
def _path(mid: str, root: Path | None) -> Path:
    return P.machine_dir(mid, root) / "learn_state.json"


def new_state(mid: str) -> dict:
    return {"version": STATE_VERSION, "machine": mid, "tests": {}, "equipment_owned": [], "pending": {},
            "session": None, "log": []}


def load_state(mid: str, root: Path | None = None) -> dict:
    P.load_profile(mid, root)  # the machine must exist
    path = _path(mid, root)
    if not path.exists():
        return new_state(mid)
    try:
        s = json.loads(path.read_text())
    except json.JSONDecodeError as exc:
        raise LearnError(f"{path}: not JSON ({exc})") from exc
    return {**new_state(mid), **s}


def save_state(state: dict, root: Path | None = None) -> dict:
    P.write_json(_path(state["machine"], root), state)
    return state


def set_equipment_owned(mid: str, items: list[str], root: Path | None = None) -> dict:
    bad = [i for i in items if i not in catalog.EQUIPMENT]
    if bad:
        raise LearnError(f"unknown equipment {bad}")
    return save_state({**load_state(mid, root), "equipment_owned": sorted(set(items))}, root)


# ---- status, coverage, recommendation -----------------------------------------------------------
def test_status(state: dict, test: catalog.LearnTest, today: dt.date | None = None) -> str:
    rec = state["tests"].get(test.id)
    if not rec:
        return "practised" if test.id in (state.get("practised") or {}) else "never"
    if rec.get("status") == "failed":
        return "failed"
    day = dt.date.fromisoformat(rec["date"])
    if ((today or dt.date.today()) - day).days > test.stale_days:
        return "stale"
    return "done"


def _key_gap(prof: dict, key: str, stale: bool, estimate_only: bool = False) -> float:
    """How much running the test would improve this key: from its confidence now to the best
    the test can give (measured, or estimated for keys the test can only estimate)."""
    p = prof["params"][key]
    if estimate_only:
        return GAP["default"] - GAP["estimated"] if p["confidence"] == "default" else 0.0
    g = GAP[p["confidence"]]
    if p["confidence"] == "measured" and stale:
        g = STALE_GAP
    return g


# one test standing in for another on a controller family: reading LinuxCNC's INI does what
# reading Grbl's $$ does (the controller's own limits), so tests that need one accept the other; a
# control that enforces its own travel (LinuxCNC soft limits, a Haas) is read, and that read stands in
# for the travel test, which only the Grbl family gets
EQUIVALENT = {"controller-settings": ("linuxcnc-config",), "travel-check": ("linuxcnc-config", "haas-control")}


def _prereq_ok(state: dict, t: catalog.LearnTest, today: dt.date | None) -> list[str]:
    def ok(pid: str) -> bool:
        return any(test_status(state, catalog.get(x), today) in ("done", "stale", "practised")
                   for x in (pid, *EQUIVALENT.get(pid, ())))
    out = [p for p in t.prereqs if not ok(p)]
    if any(s.check is not None and s.check.id == "probe_configured" for s in t.setup):
        from service import probe_why
        if probe_why():
            out.append(PROBE_BLOCK)
    return out


PROBE_BLOCK = "probe (not configured)"


def blocked_words(t: catalog.LearnTest, blocked: list[str]) -> str:
    """Why a test cannot start yet, in test titles (hunt2 learn M6: never "x needs y first")."""
    if PROBE_BLOCK in blocked:
        return (f"{t.title} needs a probe, and probing is off in this version of OtterCNC: "
                "this test cannot run yet")
    names = [catalog.get(b).title if b in catalog.BY_ID else b for b in blocked]
    return f"{t.title} runs after {' and '.join(names)}: run that first"


def score(prof: dict, state: dict, t: catalog.LearnTest, today: dt.date | None = None) -> dict:
    status = test_status(state, t, today)
    value = sum(weight(k) * _key_gap(prof, k, status == "stale", k in t.estimates) for k in t.measures)
    owned = set(state.get("equipment_owned") or [])
    eq = sum(catalog.EQUIPMENT[e].rank * EQUIP_COST for e in t.equipment if e not in owned)
    cost = t.minutes / 15.0 + eq + RISK_COST[t.risk] + (METAL_COST if t.cuts_metal else 0.0)
    return {"id": t.id, "title": t.title, "status": status, "value": round(value, 3), "cost": round(cost, 3),
            "score": round(value / (1.0 + cost), 4), "blocked_by": _prereq_ok(state, t, today),
            "minutes": t.minutes, "equipment": list(t.equipment), "cuts_metal": t.cuts_metal, "risk": t.risk,
            "fills": [k for k in t.measures if _key_gap(prof, k, status == "stale", k in t.estimates) > 0]}


def recommend(prof: dict, state: dict, today: dt.date | None = None) -> list[dict]:
    """Tests worth running, best first: most profile value for the least equipment, time and risk.
    Blocked tests (prerequisite not done) and tests with nothing left to fill come last / not at all."""
    tests = catalog.for_kind(prof["kind"], prof.get("controller") or "")
    rows = [score(prof, state, t, today) for t in tests]
    # a test other tests wait for stays in the list until it has run on this install, even when the
    # profile already holds its values (a bundled profile): reading the controller's settings is the
    # prerequisite of most tests and was never offered (UX inventory F14)
    needed = {p for t in tests for p in t.prereqs}
    rows = [r for r in rows if r["value"] > 0 or (r["id"] in needed and r["status"] in ("never", "failed"))]
    return sorted(rows, key=lambda r: (bool(r["blocked_by"]), -r["score"], r["id"]))


def programme_state(mid: str, root: Path | None = None, today: dt.date | None = None) -> dict:
    prof = P.load_profile(mid, root)
    state = load_state(mid, root)
    tests = {t.id: {"status": test_status(state, t, today), **(state["tests"].get(t.id) or {}),
                    "blocked_by": _prereq_ok(state, t, today)}
             for t in catalog.for_kind(prof["kind"], prof.get("controller") or "")}
    rec = recommend(prof, state, today)
    nxt = next((r for r in rec if not r["blocked_by"]), None)
    return {"machine": mid, "tests": tests, "coverage": P.coverage(prof), "pending": state["pending"],
            "recommended": rec, "next": nxt, "session": state["session"],
            "equipment_owned": state["equipment_owned"]}


# ---- session ------------------------------------------------------------------------------------
def _session(state: dict) -> dict:
    s = state.get("session")
    if not s or s["phase"] in ("done", "aborted", "failed"):
        raise LearnError("no session in progress")
    return s


def _finish(state: dict, s: dict, phase: str, root: Path | None) -> dict:
    s = {**s, "phase": phase, "ended": _now()}
    log = list(state.get("log") or []) + [{k: s[k] for k in ("id", "test_id", "phase", "started", "ended")}]
    return save_state({**state, "session": s, "log": log[-200:]}, root)


def _write(state: dict, s: dict, root: Path | None) -> dict:
    return save_state({**state, "session": s}, root)


def start(mid: str, test_id: str, root: Path | None = None, ctx: dict | None = None) -> dict:
    prof = P.load_profile(mid, root)
    state = load_state(mid, root)
    if test_id not in catalog.BY_ID:
        raise LearnError(f"no learn test {test_id!r}")
    t = catalog.get(test_id)
    if prof["kind"] not in t.kinds:
        raise LearnError(f"{test_id} is not for a {prof['kind']}")
    cur = state.get("session")
    if cur and cur["phase"] not in ("done", "aborted", "failed"):
        raise LearnError(f"session {cur['id']} ({cur['test_id']}) is still in {cur['phase']}: finish or abort it")
    blocked = _prereq_ok(state, t, None)
    if blocked:
        raise LearnError(blocked_words(t, blocked))
    s = {"id": uuid.uuid4().hex[:12], "test_id": test_id, "phase": "equipment" if t.equipment else "setup",
         "started": _now(), "equipment": {e: False for e in t.equipment},
         "steps": [{"status": "pending" if st.check else "todo", "value": None, "by": None, "at": None, "message": ""}
                   for st in t.setup],
         "context": dict(ctx or {}), "sim": None, "approval": None, "result": None, "proposals": None,
         "decision": None}
    return _write(state, s, root)["session"]


def _advance_setup(t: catalog.LearnTest, s: dict, observations: dict | None) -> dict:
    """Re-evaluate auto checks from the observations; move on when every step has passed."""
    steps = [dict(x) for x in s["steps"]]
    passed = {st.check.id for st, x in zip(t.setup, steps) if st.check is not None and x["status"] == "pass"}
    for i, st in enumerate(t.setup):
        if st.check is not None and st.check.kind == "auto":
            o = checks.evaluate(st.check, observations)
            if st.check.after and st.check.after not in passed:  # e.g. the mic level, once the gain is set
                before = next((x.text for x in t.setup if x.check is not None and x.check.id == st.check.after), "")
                o = checks.Outcome("pending", f"checked once this is done: {before.lower()}" if before else "waiting")
            if o.status != "pending" or steps[i]["status"] != "pass":
                steps[i] = {**steps[i], "status": o.status, "value": o.value, "message": o.message, "at": _now(),
                            "by": "machine" if o.status != "pending" else None}
    done = all(x["status"] == "pass" for x in steps)
    return {**s, "steps": steps, "phase": "sim" if done else "setup"}


def confirm(mid: str, item: str | int | None = None, value: object = None, by: str | None = None,
            root: Path | None = None) -> dict:
    """Equipment phase: item = equipment id. Setup phase: item = step index (default: the first
    step not passed); value for a 'measure' check, by = the person confirming."""
    state = load_state(mid, root)
    s = copy.deepcopy(_session(state))
    t = catalog.get(s["test_id"])
    if s["phase"] == "equipment":
        if item not in s["equipment"]:
            raise LearnError(f"{item!r} is not on this test's equipment list")
        s["equipment"][item] = value is not False  # value False: a mistaken tick taken back
        if all(s["equipment"].values()):
            s["phase"] = "setup"
        return _write(state, s, root)["session"]
    if s["phase"] != "setup":
        raise LearnError(f"nothing to confirm in phase {s['phase']}")
    idx = int(item) if item is not None else next(i for i, x in enumerate(s["steps"]) if x["status"] != "pass")
    if not 0 <= idx < len(t.setup):
        raise LearnError(f"no setup step {idx}")
    chk = t.setup[idx].check
    if chk is not None and chk.kind == "auto":
        raise LearnError(f"step {idx} is checked by the machine ({chk.observe}); it cannot be confirmed by hand")
    if not by or not str(by).strip():
        raise LearnError("say who confirms it (by=...)")
    if chk is None:
        s["steps"][idx] = {**s["steps"][idx], "status": "pass", "by": by, "at": _now(), "message": "done"}
    else:
        o = checks.evaluate(chk, entered=value, confirmed_by=by)
        s["steps"][idx] = {**s["steps"][idx], "status": o.status, "value": o.value, "by": by, "at": _now(),
                           "message": o.message}
        if chk.kind == "measure" and o.status == "pass":
            s["context"][chk.observe] = o.value
    if all(x["status"] == "pass" for x in s["steps"]):
        s["phase"] = "sim"
    return _write(state, s, root)["session"]


def step(mid: str, observations: dict | None = None, root: Path | None = None) -> dict:
    """Setup: evaluate auto checks from what the caller observed. Sim: run the plan check."""
    state = load_state(mid, root)
    s = copy.deepcopy(_session(state))
    t = catalog.get(s["test_id"])
    if s["phase"] == "setup":
        s = _advance_setup(t, s, observations)
    elif s["phase"] == "sim":
        if observations:  # the machine changed since setup (a STOP, an alarm): its checks must hold now
            again = _advance_setup(t, s, observations)
            if again["phase"] == "setup":
                bad = next((x["message"] for x in again["steps"] if x["status"] != "pass"), "")
                again["sim"] = {"ok": False, "error": f"a setup step no longer holds: {bad}", "at": _now()}
                return _write(state, again, root)["session"]
        try:
            res = catalog.plan_check(t.id, s["context"])
        except (ValueError, KeyError) as exc:
            res = {"ok": False, "error": str(exc)}
        s["sim"] = {**res, "at": _now(), "full_sim": t.sim_ok}
        if res.get("ok"):
            s["phase"] = "approval"
    else:
        raise LearnError(f"step does nothing in phase {s['phase']}")
    return _write(state, s, root)["session"]


def approve(mid: str, by: str, human: bool, root: Path | None = None) -> dict:
    """The only way to the real run: a named human, after a passing sim/plan check."""
    state = load_state(mid, root)
    s = copy.deepcopy(_session(state))
    if s["phase"] != "approval":
        raise LearnError(f"cannot approve in phase {s['phase']} (setup and sim must pass first)")
    if human is not True or not by or not str(by).strip():
        raise LearnError("a real run needs a named human's approval (human=True, by=<name>)")
    if not (s.get("sim") or {}).get("ok"):
        raise LearnError("the simulator/plan check has not passed")
    s["approval"] = {"by": str(by), "at": _now()}
    s["phase"] = "real_run"
    s.pop("error", None)
    return _write(state, s, root)["session"]


def submit(mid: str, result: dict, root: Path | None = None, source: str | None = None) -> dict:
    """Hand back the real run's recording; runs the analysis and proposes the profile update."""
    state = load_state(mid, root)
    s = copy.deepcopy(_session(state))
    if s["phase"] != "real_run" or not s.get("approval"):
        raise LearnError("no approved real run to submit a result for")
    if result.get("sim"):
        raise LearnError("a simulated result cannot stand in for the real run")
    prof = P.load_profile(mid, root)
    t = catalog.get(s["test_id"])
    ctx = {"profile": prof, "source": source or result.get("run_dir") or f"learn:{t.id}:{s['id']}",
           "date": P.today(), "test_id": t.id}
    s["result"] = {k: (str(v) if k == "run_dir" else v) for k, v in result.items()}
    try:
        props = analyses.run(t.analysis, result, ctx)
    except analyses.NoData as exc:
        # no dead end (audit 1, A1): the approved session stays in real_run so the person can fix the
        # setup and run again (session/run or a new submit); abort ends it
        s["proposals"] = []
        s["error"] = str(exc)
        s["attempts"] = int(s.get("attempts") or 0) + 1
        s["retryable"] = True
        st = _mark_failed(state, t.id, s["id"], str(exc))
        return _write(st, s, root)["session"]
    s["proposals"] = [proposal_diff(prof, p) for p in props]
    s["phase"] = "review"
    s.pop("error", None)
    return _write(state, s, root)["session"]


def _mark_failed(state: dict, test_id: str, session: str, error: str) -> dict:
    """A failed run: the tile says failed, unless the test was already done; then the accepted
    result stands and the failure is kept beside it (hunt2 learn minor 3)."""
    prev = state["tests"].get(test_id) or {}
    fail = {"date": P.today(), "session": session, "error": error}
    rec = {**prev, "last_failure": fail} if prev.get("status") == "done" else {"status": "failed", **fail}
    return {**state, "tests": {**state["tests"], test_id: rec}}


def record_run(mid: str, mode: str, info: dict, root: Path | None = None) -> dict:
    """Keep what a session/run did (sim or real), without changing the phase: a failed real run
    leaves the session in real_run (retryable); a sim run never stands in for the real one."""
    if mode not in ("sim", "real"):
        raise LearnError(f"mode must be sim or real, not {mode!r}")
    state = load_state(mid, root)
    s = copy.deepcopy(_session(state))
    rec = {**info, "mode": mode, "at": _now()}
    s["sim_run" if mode == "sim" else "last_run"] = rec
    if mode == "real" and not info.get("ok"):
        s["attempts"] = int(s.get("attempts") or 0) + 1
        s["retryable"] = True
        s["error"] = info.get("error") or "the run failed"
        t = catalog.get(s["test_id"])  # the tile says "failed" for every kind of test (hunt minor 9)
        state = _mark_failed(state, t.id, s["id"], s["error"])
    return _write(state, s, root)["session"]


def reapprove(mid: str, why: str, root: Path | None = None) -> dict:
    """An approval that no longer fits the machine (reconnected, re-homed or stopped since): back
    to approval, so a person approves the run again for the machine as it is now."""
    state = load_state(mid, root)
    s = copy.deepcopy(_session(state))
    if s["phase"] != "real_run":
        raise LearnError(f"nothing to re-approve in phase {s['phase']}")
    s["approval"], s["phase"], s["error"] = None, "approval", why
    return _write(state, s, root)["session"]


def proposal_diff(prof: dict, p: dict) -> dict:
    before = prof["params"][p["key"]]
    after = P.make_param(p["key"], p["value"], confidence=p["confidence"], source=p["source"],
                         sigma=p.get("sigma"), date=p.get("date"))
    return {"key": p["key"], "before": before, "after": after, "note": p.get("note", ""),
            "changes_value": before["value"] != after["value"],
            "raises_confidence": P.CONFIDENCE.index(after["confidence"]) < P.CONFIDENCE.index(before["confidence"]),
            # the same value from a weaker source (the controller's configured steps/mm after a scale
            # test measured them): writing it would only lose the measurement
            "lowers_confidence": before["value"] == after["value"]
            and P.CONFIDENCE.index(after["confidence"]) > P.CONFIDENCE.index(before["confidence"])}


def accept(mid: str, keys: list[str] | None = None, by: str = "user", root: Path | None = None) -> dict:
    """Write the accepted proposals (all when keys is None) to the profile + history."""
    state = load_state(mid, root)
    s = copy.deepcopy(_session(state))
    if s["phase"] != "review":
        raise LearnError(f"nothing to accept in phase {s['phase']}")
    chosen = [p for p in s["proposals"] if p["key"] in keys] if keys is not None else \
        [p for p in s["proposals"] if not p.get("lowers_confidence")]
    if keys is not None and len(chosen) != len(set(keys)):
        raise LearnError(f"not proposed: {sorted(set(keys) - {p['key'] for p in chosen})}")
    t = catalog.get(s["test_id"])
    if not chosen:  # nothing ticked writes nothing: the same end as Reject all, not "done" (hunt2 learn minor 9)
        s["decision"] = {"accepted": [], "rejected_by": by, "reason": "nothing ticked", "at": _now()}
        return _finish(state, s, "done", root)["session"]
    if chosen:
        P.apply_update(mid, {p["key"]: p["after"] for p in chosen},
                       {"test": t.id, "session": s["id"], "approved_by": s["approval"]["by"],
                        "result": s["result"], "notes": {p["key"]: p["note"] for p in chosen}}, by, root)
    s["decision"] = {"accepted": [p["key"] for p in chosen], "by": by, "at": _now()}
    pending = {k: v for k, v in state["pending"].items() if k not in s["decision"]["accepted"]}
    st = {**state, "pending": pending,
          "tests": {**state["tests"], t.id: {"status": "done", "date": P.today(), "session": s["id"]}}}
    return _finish(st, s, "done", root)["session"]


def reject(mid: str, by: str = "user", reason: str = "", root: Path | None = None, practice: bool = False) -> dict:
    """practice: the end of a run on the simulator. No value is kept, but the tests that wait for this
    one can be practised next. Only a simulator's own copy of machines/ is ever passed as root here."""
    state = load_state(mid, root)
    s = copy.deepcopy(_session(state))
    if s["phase"] != "review":
        raise LearnError(f"nothing to reject in phase {s['phase']}")
    s["decision"] = {"accepted": [], "rejected_by": by, "reason": reason, "at": _now()}
    if practice:
        state = {**state, "practised": {**(state.get("practised") or {}), s["test_id"]: _now()}}
    return _finish(state, s, "done", root)["session"]


def abort(mid: str, reason: str = "", root: Path | None = None) -> dict:
    state = load_state(mid, root)
    s = copy.deepcopy(_session(state))
    s["abort_reason"] = reason
    return _finish(state, s, "aborted", root)["session"]


def current(mid: str, root: Path | None = None) -> dict | None:
    return load_state(mid, root).get("session")
