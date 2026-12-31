"""The next step for an assistant: GET /api/flow/next[?job=], MCP studio_next_step.

One answer to "where is this job, what is done, what blocks the next step, and what do I call
next", from the same rules the page shows:

  - the job's steps (Part, Plan, Setup, Cut, Check) from its document: flowrules.step_states, the
    rules of the page's Steps bar (flow_logic.js stepStates; one table of cases holds both equal);
  - the cut's gates (connected, not stopped, homed, pre-check, previewed, air cut, router tick):
    flowrules.cut_gates, the server's decision the page's Cut step and Control show;
  - the machine itself: a machine chosen, connected, no alarm, homed, work zero set;
  - approvals still waiting for the person.

`next` names one MCP tool with the arguments to pass, or `person` says what only the person can
do (the assistant tells them, it cannot do it). Nothing here changes anything.
"""
from __future__ import annotations

from typing import Any

import flowrules as FR

STEP_WORDS = {"part": "Part", "plan": "Plan", "setup": "Setup", "cut": "Cut", "check": "Check"}
SETUP_WORDS = {  # flow_logic.js SETUP_ITEMS: what each page of the job setup records
    "material": "the stock is on the bed and measured", "stack": "what the stock sits on and what holds it",
    "space": "the stock sits inside the machine's reach, clear of the keep-out zones",
    "stock": "the stock's position in the 3D view matches the real bed", "clamps": "it is clamped outside the cut",
    "tool": "the plan's first tool is in the spindle", "zero": "work zero is set on the stock's front-left top corner",
    "post": "the program is written for this machine and loaded",
}
PERSON_ITEMS = ("material", "stack", "space", "stock", "clamps", "tool", "zero")  # physical: the person confirms


def _is_sim(app) -> bool:
    from .simjobs import is_sim
    return is_sim(app)


def _tool(tool_name: str, why_text: str, **args: Any) -> dict:
    return {"tool": tool_name, "args": args, "why": why_text}


def _pick_doc(app, name: str | None) -> tuple[str | None, dict | None, int | None]:
    from intent import camdocs
    from . import consequences as C
    root = camdocs.root_for(app)
    if name:
        env = camdocs.get(root, name)
        return name, env.get("doc"), env.get("rev")
    linked, _ = C.linked_doc(app)
    if linked:
        env = camdocs.get(root, linked)
        return linked, env.get("doc"), env.get("rev")
    rows = camdocs.list_docs(root)  # newest save first
    try:
        from studioapi import settings as SS
        tabs = set(SS.load(app).get("open_jobs") or [])
    except Exception:  # noqa: BLE001
        tabs = set()
    rows = [r for r in rows if r["name"] in tabs] or rows  # a job open in a tab before any other
    if not rows:
        return None, None, None
    env = camdocs.get(root, rows[0]["name"])
    return rows[0]["name"], env.get("doc"), env.get("rev")


def next_step(app, job: str | None = None, approvals=None) -> dict:
    from studioapi import settings as SS
    from . import consequences as C

    bench = app.svc.status()
    jstat = app.job_status(bench) if hasattr(app, "job_status") else app.jobs.status()
    out: dict = {"machine": None, "job": None, "rev": None, "steps": None, "step": None, "done": [],
                 "blocked_by": [], "person": [], "next": None}
    st = SS.load(app) or {}
    out["machine"] = SS.default_machine(app)
    if not st.get("machines") and _is_sim(app):
        out["machine"] = None
        out["person"].append("Nothing yet: no machine is added, so planning uses this simulator's machine. To plan for a "
                             "real one, add it in OtterCNC (Machines > Add a machine)")
    elif not out["machine"]:
        out["person"].append("Add your machine in OtterCNC first (the first-run setup, or Machines > Add a machine): plans and every motion need it")
    elif not st.get("machines"):  # the page shows "Add a machine first"; the server falls back to the Learn registry
        out["person"].append(f"Add your machine in OtterCNC (Control shows 'Add a machine first'): until then plans and "
                             f"checks use {out['machine']}, the Learn registry's machine, with no keep-out zones of yours")
    m = {"connected": bool(bench.get("connected")), "homed": bool(bench.get("homed")),
         "alarm": bench.get("alarm"), "tripped": bench.get("tripped"), "busy": bench.get("busy"),
         "work_zero": bench.get("work_zero"), "program": jstat.get("id") if jstat.get("loaded") else None,
         "running": bool(jstat.get("running"))}
    out["machine_state"] = m

    def done(x: str) -> None:
        out["done"].append(x)

    def block(x: str) -> None:
        out["blocked_by"].append(x)

    # ---- approvals the person has not decided yet come first: nothing else should be asked meanwhile
    pend = approvals.list("pending") if approvals is not None else []
    if pend:
        a = pend[0]
        block(f"approval {a.id} ({a.preview.title}) waits for the person")
        out["next"] = _tool("studio_approval_status", "wait for the person's decision; ask nothing new meanwhile",
                            approval_id=a.id, wait_s=60)
        return _finish(app, out, job)

    # ---- a stopped run of the loaded program comes before the job's steps: its stop card is what the person sees
    offer = jstat.get("stop") if jstat.get("loaded") else None
    if offer and offer.get("line") and m["connected"] and not m["tripped"] and not m["running"]:
        out["machine_state"] = m
        return _stop_next(app, out, offer, job)

    # ---- the job document and its steps
    oneoff = not job and bool(jstat.get("loaded") and jstat.get("imported"))   # G-code from elsewhere has no part or plan
    try:
        name, doc, rev = (None, {"setups": []}, None) if oneoff else _pick_doc(app, job)
    except KeyError:  # a job the agent names but has not made yet: the Part step, as for no job
        name, doc, rev = job, None, None
    out["job"], out["rev"] = name, rev
    if doc is None:
        out["step"] = "part"
        block(f"there is no job {job!r} yet (studio_draft_part with new=true makes it)" if job else "there is no job yet")
        out["next"] = _tool("studio_step_import", "start a job from the part: import its STEP file (or draft it with "
                            "studio_draft_part, or bring a G-code file with studio_gcode_import)",
                            path="<the STEP file's full path>")
        return _finish(app, out, job)
    ran = None if oneoff else FR.after_run(doc.get("job"), jstat, "now")
    if ran is not None:  # the run the page records into the job when it next shows it (cutFromRun)
        doc = {**doc, "job": ran}
        out["recorded_on_open"] = {"cut": ran["cut"], "why": "this cut record goes into the job in a few seconds; "
                                                             "the steps below already count it"}
    if oneoff:
        pg = jstat.get("progress") or {}
        cut = pg.get("mode") == "real" and pg.get("state") == "done"
        states, step = {**{k: "todo" for k in FR.STEPS}, "cut": "done" if cut else "todo"}, "check" if cut else "cut"
        out["imported_program"] = jstat.get("id")
    else:
        states, step = FR.step_states(doc), FR.step_after(doc)
    out["steps"] = states
    out["step"] = step
    for k in FR.STEPS:
        if states[k] == "done":
            done(f"{STEP_WORDS[k]} is done")
    j = doc.get("job") or {}
    feats = [f for s in doc.get("setups") or [] for f in s.get("features") or []]

    if step == "part":
        if not feats:
            block("the part has no features")
            out["next"] = _tool("studio_draft_part", "draft the part's outline, holes and pockets into the job", job=name,
                                draft="<DraftPart>")
        else:
            block("the job has no stock material")
            out["next"] = _tool("studio_edit_feature", "ask the person what the stock is, then set it; "
                                "studio_materials lists the keys", job=name, op="job", params={"material": "<what they said>"})
        return _finish(app, out, job)
    wrong = None if oneoff or step == "check" or m["running"] else wrong_machine(app, doc)
    if wrong:
        out["job_machine"] = wrong["job_machine"]
        block(wrong["why"])
        out["next"] = _tool("studio_edit_feature", "ask the person which machine they mean. This moves the job to the one in "
                            "use, to be planned again; to keep the job's machine they pick it at the top of the page instead", job=name, op="machine")
        return _finish(app, out, job)
    if step == "plan":
        if states["plan"] == "stale":
            block("the part or its setup changed since the plan was made")
        elif (j.get("plan") or {}).get("ok") is False:
            block("the last plan could not hold everything: change the part or the tool library, then plan again")
        else:
            block("the part is not planned yet")
        out["next"] = _tool("studio_plan_job", "plan the part as the Plan step does and record the chosen plan",
                            job=name, priority=j.get("priority") or "balanced")
        return _finish(app, out, job)

    setup = j.get("setup") or {}
    items = setup.get("items") or {}
    ps = None if oneoff else FR.program_stale(doc)
    has_prog = bool(setup.get("job_id"))
    if ps:
        block(ps["why"])
    if step in ("setup", "cut"):
        if oneoff and step == "cut":
            out["person"].append("Fit the cutter this file was made for, clamp the stock, and know where its zero is: the file "
                                 "does not say, so check them against the CAM program it came from")
        for k in () if oneoff else PERSON_ITEMS:
            if not items.get(k):
                out["person"].append(f"Setup: confirm {SETUP_WORDS[k]} (the person, on the job's Setup pages)")
        if not oneoff and (not has_prog or (ps and ps["step"] == "setup")):
            block("the program for this plan is not written yet")
            out["next"] = _tool("studio_write_program", "write the plan as the machine's program and load it "
                                "(the Setup step's Job page)", job=name)
            return _finish(app, out, job)
    haas = None if oneoff else _haas_of(app, doc)
    if haas:   # OtterCNC never moves a Haas: each setup is planned, written and saved for its control, in order
        return _haas_next(app, out, name, doc, haas)
    # ---- the machine, in the order a person must follow
    if not out["machine"] and not _is_sim(app):
        block("there is no machine in OtterCNC")
        return _finish(app, out, job)
    if not m["connected"]:
        block("the machine is not connected")
        out["next"] = _tool("studio_connect", "connect to the machine (nothing moves)")
        return _finish(app, out, job)
    done("the machine is connected")
    if m["tripped"]:
        block(f"the machine was stopped ({m['tripped']})")
        out["person"].append("Re-arm at the machine (Control > Re-arm), then home again")
        return _finish(app, out, job)
    if m["running"]:
        block("a program is running")
        out["next"] = _tool("studio_status", "follow the run; studio_hold pauses it, studio_stop stops it")
        return _finish(app, out, job)
    if m["alarm"]:
        block(f"the controller is in alarm ({m['alarm']})")
        out["next"] = _tool("studio_request_motion", "home clears the alarm and gives the travel limits",
                            action="home", reason="clear the alarm and home")
        return _finish(app, out, job)
    if not m["homed"]:
        block("the machine is not homed: travel limits and keep-out zones are not enforced")
        out["next"] = _tool("studio_request_motion", "ask the person to approve homing", action="home",
                            reason="home before any other motion")
        return _finish(app, out, job)
    done("the machine is homed")
    prog = m["program"]
    want = setup.get("job_id")
    if want and prog != want and step in ("setup", "cut"):
        cp = FR.programs_of(j)
        nxt = next((x for x in cp if x not in FR.programs_cut(j)), want)
        block(f"the loaded program is {prog or 'none'}, not this job's {nxt}")
        out["next"] = _tool("studio_load_job", "load this job's next program", job_id=nxt)
        return _finish(app, out, job)
    missing = [a for a, v in (m["work_zero"] or {}).items() if v is None]
    if missing:
        block(f"work zero {''.join(missing)} is not set")
        out["person"].append("Jog the tool to the stock's front-left top corner (the person jogs; Control > Jog)")
        out["next"] = _tool("studio_set_work_zero", "set work zero where the tool now is, once the person has jogged "
                            "it to the corner (approval card)", axes="xyz")
        return _finish(app, out, job)
    done("work zero is set")
    if oneoff and step == "check":
        out["person"].append("The imported program has cut. Measure the part; its file has no sizes for OtterCNC to compare with")
        return _finish(app, out, job)
    if step == "check" or states.get("cut") == "done":
        why = FR.check_blocked(doc)
        if why:
            block(why)
        else:
            out["next"] = _tool("studio_part_check", "record what the person measured on the cut part",
                                machine_id=out["machine"], job=name, features="<measured features>")
        return _finish(app, out, job)
    if not jstat.get("loaded"):
        block("no program is loaded")
        out["next"] = _tool("studio_jobs", "pick a program, then studio_load_job")
        return _finish(app, out, job)
    if not jstat.get("dfm_ok") and jstat.get("dfm_errors"):   # said before the air cut, not after it
        out["check_errors"] = jstat["dfm_errors"]
        out["person"].append("OtterCNC's check of this program failed (check_errors), so a real cut will be refused: "
                             "change what they name and plan again")
    g = jstat.get("gates") or FR.cut_gates(bench, jstat)
    air, real = g.get("air"), g.get("real")
    if not g.get("air_done"):
        if air and air["code"] == "air_check" and "outside the allowed region" in (air.get("detail") or ""):
            block(air["text"])  # the zero puts the path out of reach: the zero is what to change
            out["person"].append("Jog the tool to the stock's front-left top corner (the person jogs; Control > Jog), "
                                 "or tell the assistant the corner's MPos")
            out["next"] = _tool("studio_set_work_zero", "set work zero again on the stock's corner: at this zero the "
                                "path leaves the machine's travel", axes="xyz")
            return _finish(app, out, job)
        if air and air["code"] not in ("not_previewed",):
            block(air["text"])
            return _finish(app, out, job)
        if air and air["code"] == "not_previewed":
            out["person"].append("Optional: play the path preview through on the Cut page (the approval card also "
                                 "draws the path)")
        out["next"] = _tool("studio_request_motion", "ask the person to approve the air cut: the whole program above "
                            "the stock, router off", action="job.run", params={"mode": "air"},
                            reason="air cut before the real cut")
        return _finish(app, out, job)
    done("the air cut is done at this zero")
    if real and real["code"] != "router_tick":
        block(real["text"] + (": " + "; ".join(out["check_errors"][:3]) if real["code"] == "unchecked_program" and out.get("check_errors") else ""))
        return _finish(app, out, job)
    out["person"].append("Switch the router on at speed and check the clamps; you confirm it on the approval card")
    out["next"] = _tool("studio_request_motion", "ask the person to approve the real cut", action="job.run",
                        params={"mode": "real"}, reason="real cut after the air cut")
    return _finish(app, out, job)


def _stop_next(app, out: dict, offer: dict, job: str | None) -> dict:
    """A stopped run of the loaded program, whatever job (or none) it came from: the Cut page's and Control's stop
    card (stop_logic.js stopNext): home first when the re-entry is too near a travel limit, put work zero back,
    else ask for job.resume (air cuts and tests in place; a real cut with the person's two ticks)."""
    def block(x: str) -> None:
        out["blocked_by"].append(x)
    why = offer.get("why_not") or ""
    out["stop"] = offer
    out["person"].append("Or start the program over from the beginning instead (the stop card's Start over)")
    if offer.get("clean") and offer.get("home_first") and not offer.get("homed_since"):
        block(f"resuming in place is refused: {offer['home_first']}")
        out["next"] = _tool("studio_request_motion", "home, then restore work zero, then resume", action="home",
                            reason="home before resuming after the stop")
    elif not (out.get("machine_state") or {}).get("homed"):
        block("the machine is not homed since the stop")
        out["next"] = _tool("studio_request_motion", "home, then restore work zero, then resume", action="home",
                            reason="home before resuming after the stop")
    elif "work zero" in why:
        block(f"resume: {why}")
        out["next"] = _tool("studio_request_change", "put back the work zero the stopped run used (approval card)",
                            action="workzero.restore", params={"axes": "xyz"}, reason="restore work zero after the stop")
    elif why:
        block(f"resume: {why}")
    else:
        if offer.get("mode") == "real":
            out["person"].append("Switch the router on at speed, then tick on the card that it is on and that the "
                                 "tool and stock were not touched since the stop")
        out["next"] = _tool("studio_request_motion", f"ask the person to approve resuming the stopped {offer.get('mode')} "
                            f"cut at line {offer['line']}", action="job.resume", params={},
                            reason=f"resume the {offer.get('mode')} cut at line {offer['line']} after the stop")
    return _finish(app, out, job)


def wrong_machine(app, doc: dict) -> dict | None:
    """The job was made for another machine than the one in use, so its speeds, cutters and holding are wrong
    here: {job_machine, machine, why}, else None."""
    from studioapi import settings as SS
    ms = {m["id"]: m.get("name") or m["id"] for m in (SS.load(app) or {}).get("machines") or []}
    use = SS.default_machine(app)
    mine = ((doc.get("setups") or [{}])[0]).get("machine") or doc.get("machine")
    if not mine or use not in ms or mine == use:
        return None
    return {"job_machine": mine, "machine": use,
            "why": f"this job is for {ms.get(mine, mine)}, but the machine in use is {ms[use]}: its speeds, cutters and "
                   "holding would be for the wrong machine"}


def _haas_of(app, doc: dict) -> str | None:
    """The job's machine when it is a Haas this computer has the link of (controllers/haas_api.py), else None."""
    from controllers import haas_api as HA
    from studioapi import settings as SS
    mid = ((doc.get("setups") or [{}])[0]).get("machine") or doc.get("machine") or SS.default_machine(app)
    if not mid:
        return None
    try:
        HA.load_link(str(mid), HA._root(app))
    except Exception:  # noqa: BLE001 - no Haas link: a machine OtterCNC drives
        return None
    return str(mid)


def _haas_next(app, out: dict, name: str, doc: dict, mid: str) -> dict:
    """A Haas job after setup 1's program is written: the job's Setup and Cut steps on a Haas (job_haas.js), setup by
    setup in the setup strip's order (the soft jaws before the setup they hold): plan it, write it, save it for the
    control. The person loads each file, sets the tools and work offset and proves it out at the control."""
    from studioapi import setupview as SV
    out["haas"] = mid
    rows = SV.summary(doc)
    out["setups"] = rows
    for r in rows:
        sid = r["id"] if r["n"] > 1 else None
        args = {"job": name, **({"setup": r["id"]} if sid else {})}
        if r["refused"]:
            block_txt = f"{r['name']} cannot be held: {r['refused']}"
            out["blocked_by"].append(block_txt)
            return _finish(app, out, name)
        if not r["planned"]:
            out["blocked_by"].append(f"{r['name']} is not planned yet")
            out["next"] = _tool("studio_plan_job", f"plan {r['name']} as its Plan step does", **args)
            return _finish(app, out, name)
        st = SV.job_state(doc, r["id"])
        if not r["written"] or (FR.program_stale({**doc, "job": st}) if r["n"] == 1 else None):
            out["blocked_by"].append(f"the program for {r['name']} is not written yet")
            out["next"] = _tool("studio_write_program", f"write {r['name']} as the Haas program", **args)
            return _finish(app, out, name)
        if not ((st.get("cut") or {}).get("saved") or {}).get("file"):
            out["blocked_by"].append(f"{r['name']} is not saved for the control yet")
            out["person"].append("At the Haas: load the saved file and the listed tools (under their T numbers), set the "
                                 "work offset and tool lengths, and prove it out (OtterCNC never moves a Haas)")
            out["next"] = _tool("studio_request_change", f"save {r['name']} for the control (studio_haas preview shows "
                                "it first; the person approves the card)", action="haas.save",
                                params={"machine_id": mid, "job_id": (st.get("setup") or {}).get("job_id"), **args},
                                reason=f"save {r['name']} for the Haas")
            return _finish(app, out, name)
        out["done"].append(f"{r['name']} is saved for the control ({st['cut']['saved']['file']})")
    out["person"].append("Run each saved program at the Haas in the setup order, then measure the part "
                         "(studio_part_check records what was measured)")
    return _finish(app, out, name)


def _finish(app, out: dict, job: str | None) -> dict:
    """Attach the consequences of the next tool, when it is a gated action (the same list its card shows)."""
    from . import consequences as C
    nx = out.get("next")
    if nx and nx["tool"] == "studio_request_motion":
        act = nx["args"].get("action")
        out["next"]["risks"] = C.safe(C.risks, app, act, nx["args"].get("params") or {}, None)
    elif nx and nx["tool"] == "studio_set_work_zero":
        link = getattr(app.svc, "link", None)
        pos = link.status.mpos if link is not None and link.status is not None else None
        here = {"axes": "XYZ", "after": dict(zip("XYZ", pos))} if pos is not None else None
        out["next"]["risks"] = C.safe(C.risks, app, "workzero.set", {"axes": "xyz"}, here)
    out["summary"] = _summary(out)
    return out


def _summary(out: dict) -> str:
    bits = []
    if out.get("job"):
        bits.append(f"Job {out['job']} is at {STEP_WORDS.get(out['step'], out['step'])}.")
    if out["blocked_by"]:
        bits.append("Blocked: " + "; ".join(out["blocked_by"]) + ".")
    if out["next"]:
        bits.append(f"Next: {out['next']['tool']} ({out['next']['why']}).")
    if out["person"]:
        bits.append("The person: " + "; ".join(out["person"]) + ".")
    return " ".join(bits)
