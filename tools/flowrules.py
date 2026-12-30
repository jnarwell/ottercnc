"""The job flow's order, decided on the server so the page and an AI assistant read the same answer.

Two parts:

  cut_gates(bench, job)   which gate blocks the air cut and the real cut of the loaded program, as a
                          code plus its detail. gserve's /api/status puts it in job.gates; the Cut
                          step and Control (studio/js/ws/control_run.js jobGates) show the words for
                          the code, and studio_next_step (agentapi/flow.py) tells an assistant.
  step_states(doc)        done | needs | stale | todo for Part, Plan, Setup, Cut, Check from the job's
                          document, and check_blocked / program_stale. The page computes the same
                          states from the document it is editing (studio/js/views/flow_logic.js
                          stepStates), before that document is saved, so it keeps its own copy; the
                          two are held equal by one shared table of cases
                          (studio/test/data/flow_cases.json, run by test_flowrules.py and
                          studio/test/flowcases.test.mjs).

No I/O and no machine access: plain dicts in, plain dicts out.
"""
from __future__ import annotations

STEPS = ("part", "plan", "setup", "cut", "check")


# ---------------------------------------------------------------- the cut gates (Control, the Cut step)
def _machine_gate(bench: dict, job: dict) -> dict | None:
    if not bench.get("connected"):
        return {"code": "not_connected", "detail": None}
    if job.get("not_calibrated"):
        return {"code": "not_calibrated", "detail": job["not_calibrated"]}
    if bench.get("tripped"):
        return {"code": "tripped", "detail": bench.get("tripped")}
    if bench.get("busy"):
        return {"code": "busy", "detail": bench.get("busy")}
    if job.get("running"):
        return {"code": "running", "detail": None}
    if not bench.get("homed"):
        return {"code": "unhomed", "detail": None}
    return None


def previewed(job: dict) -> bool:
    return bool(job.get("previewed") or (job.get("carried") or {}).get("previewed"))


def air_done(job: dict) -> bool:
    return bool(job.get("air_done") or (job.get("carried") or {}).get("air_done"))


def _air_gate(bench: dict, job: dict) -> dict | None:
    g = _machine_gate(bench, job)
    if g:
        return g
    a = (job.get("check") or {}).get("air")
    if not (a and a.get("ok")):
        return {"code": "air_check", "detail": (a or {}).get("error") or None}
    if not previewed(job):
        return {"code": "not_previewed", "detail": None}
    return None


def _real_gate(bench: dict, job: dict, key: str) -> dict:
    g = _machine_gate(bench, job)
    if g:
        return g
    if not job.get("dfm_ok"):
        return {"code": "unchecked_program", "detail": None}
    r = (job.get("check") or {}).get(key)
    if not (r and r.get("ok")):
        return {"code": "real_check", "detail": (r or {}).get("error") or None}
    if not air_done(job):
        return {"code": "no_air_cut", "detail": None}
    return {"code": "router_tick", "detail": None}  # the last gate is always the person's tick


# what each code means, for an assistant (the page has its own short words for the same codes)
GATE_TEXT = {
    "not_connected": "The machine is not connected.",
    "not_calibrated": "The program is saved but cannot run: {detail}.",
    "tripped": "The machine was stopped (watchdog tripped: {detail}). A person re-arms it at the machine, then it is homed again.",
    "busy": "The machine is busy: {detail}.",
    "running": "A program is running.",
    "unhomed": "The machine is not homed, so the travel limits and keep-out zones are not known and not enforced.",
    "air_check": "The air path does not pass the pre-check: {detail}.",
    "not_previewed": "Nobody has played this program's path preview through to its end at this work zero.",
    "unchecked_program": "This program was not planned or checked in OtterCNC, so it may only air cut. If it is imported G-code, a person watches its air cut, then presses I checked this program in Control > G-code file.",
    "real_check": "The real path does not pass the pre-check: {detail}.",
    "no_air_cut": "There is no air cut of this program at this work zero yet (a STOP, re-arm, re-home or zero change resets it).",
    "router_tick": "A person must confirm that the router is on at speed and the stock is clamped.",
}
GATE_DEFAULT_DETAIL = {"air_check": "work zero is not set", "real_check": "work zero is not set"}


def gate_text(g: dict | None) -> str:
    if not g:
        return ""
    detail = g.get("detail") or GATE_DEFAULT_DETAIL.get(g["code"], "")
    return GATE_TEXT[g["code"]].format(detail=detail)


def cut_gates(bench: dict, job: dict) -> dict:
    """bench: /api/status's machine fields (connected, tripped, busy, homed); job: jobrun status.
    -> {air, real, real_comp}: the first gate that blocks each run ({code, detail, text}; air None =
    nothing blocks it), plus previewed / air_done."""
    out = {"previewed": previewed(job), "air_done": air_done(job)}
    for name, g in (("air", _air_gate(bench, job)), ("real", _real_gate(bench, job, "real")),
                    ("real_comp", _real_gate(bench, job, "real_comp"))):
        out[name] = None if g is None else {**g, "text": gate_text(g)}
    return out


# ---------------------------------------------------------------- the job's steps (the Steps bar)
def programs_of(job: dict | None) -> list[str]:
    st = (job or {}).get("setup") or {}
    progs = st.get("programs")
    if isinstance(progs, list) and progs:
        return [p if isinstance(p, str) else p.get("id") for p in progs]
    return [st["job_id"]] if st.get("job_id") else []


def cut_from_run(job: dict | None, js: dict | None, now: str) -> dict | None:
    """flow_logic.js cutFromRun: the job's cut record after what the loaded program's run did, or None
    when nothing changes. Only the program this job wrote and loaded counts."""
    id_ = ((job or {}).get("setup") or {}).get("job_id")
    if not id_ or not js or not js.get("loaded") or js.get("id") != id_:
        return None
    lst = programs_of(job)
    old = (job or {}).get("cut") or {}
    same = bool(old) and old.get("job_id") == id_
    cut = old if same else {}
    pr = js.get("progress") or {}
    done_ids = [x for x in (old.get("done_ids") or []) if x in lst]
    nxt = {**cut, "job_id": id_}
    if done_ids:
        nxt["done_ids"] = done_ids
    else:
        nxt.pop("done_ids", None)
    changed = (not same) and len(done_ids) != len(cut.get("done_ids") or [])
    if (js.get("air_done") or (pr.get("mode") == "air" and pr.get("state") == "done"
                               and pr.get("covers_start") is not False)) and not cut.get("air_done"):
        nxt["air_done"] = now
        changed = True
    if pr.get("mode") == "real" and pr.get("state") == "done" and not cut.get("real_done"):
        nxt["real_done"] = now
        nxt["air_done"] = nxt.get("air_done") or now
        changed = True
        if id_ not in done_ids:
            nxt["done_ids"] = [*done_ids, id_]
    return nxt if changed else None


def programs_cut(job: dict | None) -> list[str]:
    lst, cut = programs_of(job), (job or {}).get("cut") or {}
    ids = set(cut.get("done_ids") or [])
    if cut.get("real_done") and cut.get("job_id"):
        ids.add(cut["job_id"])
    return [x for x in lst if x in ids]


def cut_all_done(job: dict | None) -> bool:
    lst, cut = programs_of(job), (job or {}).get("cut") or {}
    if len(lst) <= 1 and cut.get("done") and (not cut.get("job_id") or not lst or cut.get("job_id") == lst[0]):
        return True
    return bool(lst) and len(programs_cut(job)) == len(lst)


def after_run(job: dict | None, js: dict | None, now: str) -> dict | None:
    """The job with what the loaded program's run did recorded in it (job.js recordRun), or None when nothing
    changes. The real cut of every program written since the last change is the cut: Setup and Cut are done then,
    not "redo", unless the plan itself is stale (the programs are an older part's)."""
    nxt = cut_from_run(job, js, now)
    if nxt is None:
        return None
    prev, after = (job or {}).get("cut") or {}, {**(job or {}), "cut": nxt}
    new_real = bool(nxt.get("real_done")) and not (prev.get("job_id") == nxt.get("job_id") and prev.get("real_done"))
    stale = list(after.get("stale") or [])
    if new_real and cut_all_done(after) and "plan" not in stale:
        after["stale"] = [x for x in stale if x not in ("setup", "cut")]
    lst = programs_of(after)
    what = "air cut done" if not new_real else (
        f"real cut done: program {lst.index(nxt['job_id']) + 1} of {len(lst)}" if len(lst) > 1 and nxt["job_id"] in lst else "real cut done")
    after["log"] = [*(after.get("log") or []), {"step": "cut", "text": what, "at": now}][-200:]
    return after


def written_for_other_plan(j: dict | None) -> bool:
    a = ((j or {}).get("setup") or {}).get("plan_id")
    b = ((j or {}).get("plan") or {}).get("plan_id")
    return bool(a and b and a != b)


def _features(doc: dict | None) -> list:
    return [f for s in ((doc or {}).get("setups") or []) for f in (s.get("features") or [])]


def step_states(doc: dict | None) -> dict:
    """done | needs | stale | todo for each step, from the document alone (flow_logic.js stepStates)."""
    j = (doc or {}).get("job") or {}
    feats = _features(doc)
    stale = set(j.get("stale") or [])
    plan, setup, cut = j.get("plan"), j.get("setup"), j.get("cut") or {}
    st: dict[str, str] = {}
    st["part"] = "done" if feats and j.get("material") else "needs"
    st["plan"] = ("stale" if "plan" in stale and plan else "done" if plan and plan.get("ok")
                  else "needs" if feats else "todo")
    begun = bool(setup and setup.get("items") and any(bool(v) for v in setup["items"].values()))
    st["setup"] = ("stale" if "setup" in stale and setup and setup.get("done") else "done" if setup and setup.get("done")
                   else "needs" if st["plan"] == "done" or begun else "todo")
    done = cut_all_done(j)
    ran = bool(done or cut.get("real_done") or cut.get("air_done"))
    ran_current = (ran and cut.get("job_id") and setup and cut.get("job_id") == setup.get("job_id")
                   and "plan" not in stale and not written_for_other_plan(j))
    if st["setup"] != "done" and (ran_current or (ran and st["setup"] != "stale" and "setup" not in stale)):
        st["setup"] = "done"
    st["cut"] = (("stale" if "cut" in stale else "done") if done
                 else "needs" if st["setup"] == "done" or cut.get("air_done") or cut.get("real_done") else "todo")
    chk = j.get("check") or {}
    st["check"] = (("stale" if "check" in stale else "done") if chk.get("submitted")
                   else "needs" if st["cut"] == "done" else "todo")
    for i in range(len(STEPS) - 2, -1, -1):  # a later step done means the earlier ones happened
        if st[STEPS[i + 1]] == "done" and st[STEPS[i]] in ("needs", "todo") and STEPS[i] != "part":
            st[STEPS[i]] = "done"
    return st


def step_after(doc: dict | None) -> str:
    """The step the job is on: the first that is not done (job.js stepAfter)."""
    s = step_states(doc)
    return next((k for k in STEPS if s[k] != "done"), "check")


def program_stale(doc: dict | None) -> dict | None:
    st = step_states(doc)
    j = (doc or {}).get("job") or {}
    has_prog = bool((j.get("setup") or {}).get("job_id"))
    if st["plan"] == "stale":
        return {"step": "plan", "why": ("The part or its setup changed since this program was written: plan it and write it again"
                                        if has_prog else "The part or its setup changed since this plan was made: plan it again")}
    if st["setup"] == "stale" or (st["plan"] == "done" and written_for_other_plan(j) and has_prog):
        return {"step": "setup", "why": "The plan changed since this program was written: write it again in Setup"}
    return None


def check_blocked(doc: dict | None) -> str:
    """Why Check cannot send yet ('' = it can) (flow_logic.js checkBlocked)."""
    j = (doc or {}).get("job") or {}
    cut = j.get("cut") or {}
    stale = set(j.get("stale") or [])
    if not j.get("plan") or not j["plan"].get("ok"):
        return "Plan the part first: Check compares the cut part with its plan"
    older = bool(cut.get("job_id") and (j.get("setup") or {}).get("job_id") and cut["job_id"] not in programs_of(j))
    if not cut_all_done(j) and not (older and (cut.get("real_done") or cut.get("done"))):
        n, k = len(programs_of(j)), len(programs_cut(j))
        return (f"Cut every tool's program first: {k} of {n} are cut" if n > 1 and k
                else "Cut the part first: Check measures a part this plan made")
    if stale & {"plan", "setup", "cut"}:
        return "The part changed since it was cut: plan, set up and cut it again before checking"
    if older:
        return "This cut ran an older program: cut the current one before checking"
    return ""


SETUP_ITEMS = ("material", "stack", "space", "stock", "clamps", "tool", "zero", "post")  # flow_logic.js SETUP_ITEMS
