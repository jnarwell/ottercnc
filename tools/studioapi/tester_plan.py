"""A plan made for this tester: from the intake and the machine, a short ordered list of what to run
first (Learn tests or read-only steps, each with rough minutes) and what we would like back.

build() is pure: intake + machine summary + the candidate tests (profiles.next_tests rows, with the
catalog's risk and equipment ids added) in, plan out. for_machine() picks the plan once per machine
and keeps it (tester/plans/<id>.json) so it does not reshuffle as tests finish; it is made again
when the intake changes. Step state (done / next) is read fresh on every call.

Honest by construction: on a Haas (or any VMC on a network) the first step is connect-and-read, the
machine runs only the person's own program files, and a step that would move the machine says so.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from . import tester as T

MAX_LEARN = 4
DONE = ("done", "practised")   # practised: run to the end on the simulator, nothing kept
PLAN_VERSION = 3  # a stored plan is made again when this changes (2: the prerequisite read comes first;
                  # 3: a Haas is read by its connect step, not by a second step)
FIRST = ("controller-settings", "linuxcnc-config", "haas-control")  # the read every other test builds on
RISK_RANK = {"none": 0, "low": 1, "medium": 2, "high": 3}
PROBE_TESTS = {"probe-repeatability", "tool-length-sensor", "surface-map"}
PROBE_EQUIP = {"touch_plate": "probe", "tool_sensor": "tool_setter"}
ACCURACY_TESTS = ("lost-motion", "scale-", "axis_error_map", "xy-squareness", "spindle-tram")
TIGHT_MM = 0.02


def is_haas(machine: dict, intake: dict) -> bool:
    c = f"{machine.get('controller') or ''} {machine.get('connection') or ''}".lower()
    return "haas" in c or (intake.get("controller") == "haas" and machine.get("kind") in ("mill", None))


def _order_key(t: dict, intake: dict) -> tuple:
    tight = (intake.get("tolerance_mm") or 1) <= TIGHT_MM
    boost = 0
    if tight and t["id"].startswith(ACCURACY_TESTS):
        boost -= 1
    if t["id"] in PROBE_TESTS and set(intake.get("probing") or []) & {"probe", "tool_setter"}:
        boost -= 1
    return (bool(t.get("cuts_metal")), RISK_RANK.get(t.get("risk"), 1), bool(t.get("missing_equipment")), boost,
            -float(t.get("score") or 0), t["id"])


def _allowed(t: dict, intake: dict) -> bool:
    have = set(intake.get("probing") or [])
    for eq, what in PROBE_EQUIP.items():
        if eq in (t.get("equipment") or []) and intake.get("probing") is not None and what not in have:
            return False                     # they said they have no probe / setter: do not plan one
    careful = intake.get("experience") == "new" or intake.get("role") in ("hobbyist", "student")
    if careful and (t.get("cuts_metal") or t.get("risk") == "high"):
        return False
    return True


def pick_tests(tests: list[dict], intake: dict, limit: int = MAX_LEARN) -> list[dict]:
    """Greedy: the best test whose prerequisites are done or already in the plan, until limit."""
    done = {t["id"] for t in tests if t.get("status") in DONE}
    pool = sorted([t for t in tests if t.get("status") not in DONE and _allowed(t, intake)], key=lambda t: _order_key(t, intake))
    chosen: list[dict] = [t for t in pool if t["id"] in FIRST and not t.get("blocked_by")][:1]
    while len(chosen) < limit:
        have = done | {t["id"] for t in chosen}
        nxt = next((t for t in pool if t not in chosen and set(t.get("blocked_by") or []) <= have), None)
        if nxt is None:
            break
        chosen.append(nxt)
    return chosen


def _learn_step(t: dict) -> dict:
    # the catalogue says whether Studio moves the axes (learn.catalog.moves): a test you do by hand
    # (tram, squareness) or a sound test that only spins the router does not
    moves = t["moves"] if "moves" in t else t.get("risk") not in (None, "none")
    moves = bool(moves or t.get("cuts_metal"))
    return {"id": f"learn:{t['id']}", "kind": "learn", "test_id": t["id"], "title": t["title"],
            "minutes": float(t.get("minutes") or 0), "runs_machine": bool(moves),
            "note": "cuts metal" if t.get("cuts_metal") else "you start each move" if moves
            else "read only" if t.get("run") == "read" else "you work at the machine",  # e.g. the router at six speeds (hunt2 learn minor 14)
            "read_only": not moves and t.get("run") == "read"}


def want_back(haas: bool) -> list[str]:
    first = "What the control reports: model, travels, offsets" if haas else "Calibration points from each test"
    return [first, "Learn results you keep or turn down", "Planned vs measured on your first checked part",
            "Where a Learn test stopped"]


def build(intake: dict, machine: dict, tests: list[dict]) -> dict:
    """The ordered steps and what we would like back. machine: {kind, controller, connection}."""
    haas = is_haas(machine, intake)
    steps: list[dict] = []
    if haas:
        connected = machine.get("connection") == "haas"
        steps.append({"id": "connect", "kind": "connect", "title": "Connect and read the control", "minutes": 10.0,
                      "runs_machine": False, "note": "read only", "done": connected})
        # connecting is the read (learn.haas_learn marks haas-control done), so it is not a step of its own
        tests = [{**t, "status": "done"} if t["id"] == "haas-control" else t for t in tests]
    elif machine.get("connection") in (None, "profile-only"):
        steps.append({"id": "connect", "kind": "connect", "title": "Connect the machine", "minutes": 5.0,
                      "runs_machine": False, "note": "read only", "done": False})
    steps.extend(_learn_step(t) for t in pick_tests(tests, intake))
    if haas:
        steps.append({"id": "job", "kind": "job", "title": "A program file you review and load yourself",
                      "minutes": 30.0, "runs_machine": True, "note": "your normal prove-out"})
    else:
        steps.append({"id": "job", "kind": "job", "title": "A first job: air cut, then a real cut", "minutes": 45.0,
                      "runs_machine": True, "note": "you start each run"})
    return {"steps": steps, "minutes": round(sum(s["minutes"] for s in steps)), "want_back": want_back(haas),
            "haas": haas, "read_only_first": haas}


# ---------------------------------------------------------------- stored per machine
def _path(app, mid: str) -> Path:
    return T.folder(app) / "plans" / f"{mid}.json"


def _intake_sha(intake: dict) -> str:
    keyed = {**{k: intake.get(k) for k in T.INTAKE_FIELDS}, "plan_version": PLAN_VERSION}
    return hashlib.sha256(json.dumps(keyed, sort_keys=True).encode()).hexdigest()[:12]


def candidates(app, mid: str, goals: list[str], root) -> tuple[dict, list[dict]]:
    """(machine summary, candidate tests with risk + equipment ids) from the profile and catalog."""
    from learn import catalog as CAT
    from learn import profile as P
    from . import profiles as PR
    from . import settings as S
    prof = P.load_profile(mid, root)
    conn = next((m["connection"]["kind"] for m in S.load(app)["machines"] if m["id"] == mid), None)
    rows = PR.next_tests(mid, goals, root, limit=40)["tests"]
    out = []
    for r in rows:
        t = CAT.get(r["id"])
        out.append({**r, "risk": t.risk, "equipment": list(t.equipment), "moves": CAT.moves(t), "run": CAT.run_kind(t)})
    return {"kind": prof["kind"], "controller": prof["controller"], "connection": conn}, out


def for_machine(app, mid: str, goals: list[str], root) -> dict:
    intake = T.load_intake(app)
    machine, tests = candidates(app, mid, goals, root)
    stored = T._read_json(_path(app, mid), {})
    sha = _intake_sha(intake)
    if stored.get("intake") != sha or not stored.get("plan"):
        plan = build(intake, machine, tests)
        stored = {"intake": sha, "plan": plan, "dismissed": bool(stored.get("dismissed"))}
        T.write_json(_path(app, mid), stored)
    plan = stored["plan"]
    status = {t["id"]: t.get("status") for t in tests}
    words = {t["id"]: _learn_step(t) for t in tests}  # a stored plan keeps today's words (moves, note, read only)
    steps = []
    for s in plan["steps"]:
        done = s.get("done", False)
        if s["kind"] == "learn":
            done = status.get(s["test_id"]) in DONE or (s["test_id"] not in status)  # gone from the list: nothing left
            if s["test_id"] in words:
                w = words[s["test_id"]]
                s = {**s, "runs_machine": w["runs_machine"], "note": w["note"], "read_only": w["read_only"]}
        elif s["kind"] == "connect":
            done = machine["connection"] not in (None, "profile-only")
        steps.append({**s, "done": bool(done)})
    nxt = next((s["id"] for s in steps if not s["done"]), None)
    return {**plan, "steps": steps, "next": nxt, "machine": mid, "dismissed": stored.get("dismissed", False),
            "intake_answered": T.answered(intake)}


def set_dismissed(app, mid: str, dismissed: bool) -> dict:
    p = _path(app, mid)
    stored = T._read_json(p, {})
    T.write_json(p, {**stored, "dismissed": bool(dismissed)})
    return {"machine": mid, "dismissed": bool(dismissed)}
