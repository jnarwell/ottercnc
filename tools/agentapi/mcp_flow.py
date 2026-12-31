"""MCP tools for the job's order and the rest of what a person does in OtterCNC (coverage audit,
docs/agent/coverage.md): the next step, the dry run of any gated action, connecting, saved positions,
unloading, stop records, planning the open job and writing its program, and the machine's safety
settings through an approval. Each tool calls the same server routes the page's buttons call."""
from __future__ import annotations

import datetime as dt
from typing import Annotated, Any, Callable, Literal

from pydantic import Field

from . import plan_view as PV
from . import schemas as S

ChangeAction = Literal["workzero.restore", "keepout.set", "keepout.remove", "machine.configure", "haas.save"]
GatedAction = Literal["home", "unlock", "jog", "move", "demo", "job.run", "job.resume", "job.continue", "motion.resume",
                      "motion.feed", "workzero.set", "workzero.restore", "keepout.set", "keepout.remove",
                      "machine.configure", "haas.save"]


def register(mcp, client, call: Callable[..., Any], READ, PLAN, GATED, ToolError, task: Callable[..., dict],
             approval_note: str) -> None:
    @mcp.tool(annotations=READ)
    def studio_next_step(job: Annotated[str | None, Field(pattern=S.DOC_NAME)] = None) -> dict:
        """Call this first, and again after every step. For the open job (or `job`, a name from studio_cam_docs)
        and the connected machine it says which step the job is on (Part, Plan, Setup, Cut, Check), what is
        done, what blocks the next step, what only the person can do, and `next`: the one tool to call with
        its arguments (and, for an approval, the risks its card will show). It reads the same rules the
        page's Steps bar and Cut gates show. Read-only: it changes nothing."""
        q = {"job": job} if job else {}
        return call(client.get, "/api/flow/next", **q)

    @mcp.tool(annotations=READ)
    def studio_preview_action(action: GatedAction, params: dict[str, Any] | None = None) -> dict:
        """Dry run of any action that needs a person's approval (motion, cuts, work zero, keep-out zones, the
        machine's configuration): runs the same checks studio_request_motion would, and returns whether it
        would be refused and why, the card's title and summary, and `risks`: what it could break, worked out
        from the live checks (homing, travel limits, keep-out zones, work zero, which tool, clamps, spindle).
        Use it before asking, and tell the person the risks in your own words. Nothing is stored or moved."""
        return call(client.post, "/api/approvals/preview", {"action": action, "params": params or {}})

    @mcp.tool(annotations=GATED, description=(
        "Use it to change the machine's set-up through the person's approval: it moves no axis but changes where or "
        "how the machine may move. 'workzero.restore' {axes} puts back the last work zero after a STOP reset and a re-home; "
        "'keepout.set' {name, why?, x?, y?, z? ([lo, hi] machine mm, or null for the whole axis), machine_id?} "
        "adds or replaces a keep-out zone; 'keepout.remove' {name, machine_id?} removes one (whatever it protected "
        "can then be hit); 'machine.configure' {key, config, machine_id?} changes size, spindle or add-ons (travel "
        "and spindle limits follow); 'haas.save' {job_id, folder?, number?, units?, work_offset?, tool_map?, rpm?, overwrite?, "
        "machine_id?, job?, setup?} saves the job's Haas program to the USB stick or Net Share and records it in the job (studio_haas preview shows it first). "
        "Run studio_preview_action first and tell the person its risks. Refused while "
        "anything runs. " + approval_note))
    def studio_request_change(action: ChangeAction, params: dict[str, Any] | None = None, reason: str | None = None,
                              wait_s: Annotated[float, Field(ge=0, le=600)] = 0.0) -> dict:
        card = call(client.request_approval, action, params or {}, reason)
        if wait_s > 0:
            card = call(client.wait_approval, card["id"], min(float(wait_s), 600.0))
        return card

    @mcp.tool(annotations=PLAN)
    def studio_connect() -> dict:
        """Use it to connect to the machine Control drives (Control's Connect button). Nothing moves, but connecting
        resets a Grbl board: position is lost, so the machine must be homed before any motion. Use it when
        studio_next_step or studio_status says the machine is not connected. Disconnecting is the person's."""
        r = call(client.post, "/api/connect", {})
        return {k: r.get(k) for k in ("connected", "state", "homed", "alarm", "busy", "log")} if isinstance(r, dict) else r

    @mcp.tool(annotations=PLAN)
    def studio_positions_edit(action: Literal["save", "delete"], name: Annotated[str, Field(min_length=1, max_length=64)],
                              mpos: list[float] | None = None, note: str | None = None) -> dict:
        """Use it to save a named position (where the machine is now, or `mpos` [x, y, z] machine mm) or delete one, as
        Control's Save position does. Needs the machine homed to save. No motion; a saved position is only
        a name until someone asks to move there (studio_request_motion action='move')."""
        if action == "delete":
            return call(client.post, "/api/positions/delete", {"name": name})
        body: dict = {"name": name}
        if mpos is not None:
            body["mpos"] = mpos
        if note:
            body["note"] = note
        return call(client.post, "/api/positions/save", body)

    @mcp.tool(annotations=PLAN)
    def studio_unload_job() -> dict:
        """Use it to unload the loaded program (the x on Control's job card). Refused while it runs. No motion; the air
        cut done for it no longer counts once another program is loaded."""
        return call(client.post, "/api/job/unload", {})

    @mcp.tool(annotations=READ)
    def studio_stops(job_only: bool = True) -> dict:
        """Use it after a stop to read the recorded stops (STOP, abort, trips): the line each stopped on, where the tool was, whether position
        was kept, and the person's note. job_only: only the loaded program's. To resume a stopped run from its
        line, ask with studio_request_motion(action='job.resume'); the person approves it and, for a real cut,
        ticks that the router is on and the tool and stock were not touched. Read-only."""
        return call(client.get, "/api/stops", job="1" if job_only else "0")

    @mcp.tool(annotations=PLAN)
    def studio_plan_job(job: Annotated[str, Field(pattern=S.DOC_NAME)],
                        priority: Literal["fastest", "balanced", "accurate"] = "balanced",
                        setup: Annotated[str | None, Field(max_length=80)] = None,
                        cutters: Annotated[list[str] | None, Field(max_length=40)] = None,
                        wait_s: Annotated[float, Field(ge=0, le=600)] = 300.0) -> dict:
        """Use it at the Plan step (studio_next_step says when): plans the job's part as the Plan step does when the person presses Plan it with this priority
        (Fastest, Balanced or Safest): the setup as the planner's spec with the tools for the material (a Haas: the
        ones in its control's tool table), solved, and the chosen plan recorded in the job (its Plan step shows it;
        Setup and Cut become due again). setup: a later setup's id (the soft jaws, setup 2: studio_cam_doc_get lists
        doc.setups), default the first. cutters: tool keys (studio_tools), when the person says what they have or
        wants a certain cutter: the plan uses those and no other. Needs the part drafted with a material. A part with what only the page
        translates (keep-out areas, the stack under the stock, pinned choices, text) is refused with the reason:
        then the person presses Plan it. No motion. Returns the plan's verdict, time and errors."""
        from studioapi import setupview as SV
        # as the page's Plan it: the setups are made again from the part as it is now (the fixtures of later
        # setups), and on a mill a part cut out through first asks how it is held (the plan waits for the answer)
        fx = call(client.post, f"/api/jobs/{job}/fixtures", {})
        ask = fx.get("ask")
        if fx.get("wrong_machine"):
            return {"planned": False, "wrong_machine": fx["wrong_machine"],
                    "note": "ask the person which machine they mean. studio_edit_feature(op='machine') moves the job to the "
                            "one in use; then plan again"}
        doc0 = call(client.get, f"/api/cam/docs/{job}")["doc"]
        if ask and not ask.get("answer") and ask.get("setup") == ((doc0.get("setups") or [{}])[0]).get("id"):
            return {"planned": False, "ask": ask,
                    "note": "the outline goes through the part: say how it is held first, as the Plan step asks. Ask the "
                            "person in the words of ask.meaning, then studio_edit_feature(op='outline', params={'hold': <one of ask.options>}) and "
                            "plan again"}
        q = {"priority": priority, **({"setup": setup} if setup else {})}
        sp = call(client.get, f"/api/jobs/{job}/spec", **q)
        if cutters:
            have = [str(t["key"]) for t in call(client.get, "/api/tools", **({"machine": doc0["machine"]} if doc0.get("machine") else {}))["tools"] if t.get("in_library")]
            if missing := [c for c in cutters if c not in have]:
                raise ToolError(f"not in the tool library: {', '.join(missing)} (it has {', '.join(have)}). Add a cutter "
                                "the person has with studio_tool_library")
            sp["spec"]["tools"] = sp["tools"] = list(cutters)
        res = task("solve", {"job_spec": sp["spec"]}, wait_s)
        if res.get("state") != "done":
            return {"planned": False, "task": res, "note": "still solving: poll studio_intent_task, then call again"}
        r = res.get("result") or {}
        env = call(client.get, f"/api/cam/docs/{job}")
        doc = env["doc"]
        sid = sp.get("setup") or setup
        j = dict(SV.job_state(doc, sid))
        stale = (set(j.get("stale") or []) | {"setup", "cut", "check"}) - {"plan"}
        j.update(priority=priority, stale=sorted(stale), plan={
            "alt": priority, "ok": bool(r.get("ok")), "plan_id": r.get("plan_id"), "time_s": r.get("predicted_time_s"),
            "errors": r.get("errors") or [], "at": dt.datetime.now().isoformat(timespec="seconds")})
        saved = call(client.put, f"/api/cam/docs/{job}", {"doc": SV.with_job_state(doc, sid, j), "base_rev": env["rev"]})
        return {"planned": True, "setup": sid, "ok": bool(r.get("ok")), "plan_id": r.get("plan_id"),
                "time_s": r.get("predicted_time_s"), "errors": r.get("errors") or [],
                "refusals": r.get("refusals") or r.get("refused") or [], "tools": sp.get("tools"), "rev": saved.get("rev"),
                "setups": SV.summary(saved.get("doc") or SV.with_job_state(doc, sid, j))}

    def _is_haas(mid: str | None) -> bool:
        if not mid:
            return False
        r = client.get(f"/api/haas/{mid}/status")
        return r.ok

    @mcp.tool(annotations=PLAN)
    def studio_write_program(job: Annotated[str, Field(pattern=S.DOC_NAME)],
                             setup: Annotated[str | None, Field(max_length=80)] = None,
                             wait_s: Annotated[float, Field(ge=0, le=600)] = 300.0) -> dict:
        """Use it at the Setup step, after the plan: writes the job's chosen plan as this machine's programs (one per tool, DFM-checked) and loads the
        first, as the Setup step's Job page does; the job then records which programs are its own. setup: a later
        setup's id (the soft jaws, setup 2), default the first. On a Haas nothing is loaded (OtterCNC never runs a
        Haas): the program is then saved for the control with studio_haas. Needs the plan recorded
        (studio_plan_job). No motion, but the loaded program is what the next air or real cut runs: the air cut
        done for an earlier program no longer counts."""
        from studioapi import setupview as SV
        env = call(client.get, f"/api/cam/docs/{job}")
        doc = env["doc"]
        try:
            _i, s0 = SV.pick(doc, setup)
        except KeyError as exc:
            raise ToolError(str(exc).strip("'\"")) from None
        sid = s0.get("id")
        j = SV.job_state(doc, sid)
        pid = (j.get("plan") or {}).get("plan_id")
        if not pid:
            raise ToolError("this setup has no plan recorded: call studio_plan_job first" + (f" with setup={sid!r}" if setup else ""))
        haas = _is_haas(s0.get("machine") or doc.get("machine"))
        plan = call(client.get, f"/api/intent/plans/{pid}")
        res = task("emit", {"plan": plan, "name": job}, wait_s)
        if res.get("state") != "done":
            return {"written": False, "task": res}
        out = res.get("result") or {}
        progs = out.get("programs") or [{"id": x} for x in out.get("job_ids") or []]
        if not progs:
            raise ToolError("the plan was written but has no program id")
        rows = {r["id"]: r for r in call(client.get, "/api/jobs")}
        programs = [{"id": p["id"], "tool": p.get("tool"), "tool_name": p.get("tool_name"), "name": p.get("name")} for p in progs]
        if not haas:
            call(client.post, "/api/job/load", {"id": programs[0]["id"]})
        env = call(client.get, f"/api/cam/docs/{job}")
        doc = env["doc"]
        j = dict(SV.job_state(doc, sid))
        st = dict(j.get("setup") or {})
        items = {**(st.get("items") or {}), "post": True}
        st.update(job_id=programs[0]["id"], programs=programs, plan_id=pid, items=items)
        st["done"] = all(items.get(k) for k in ("material", "stack", "space", "stock", "clamps", "tool", "zero", "post"))
        j.update(setup=st)
        if not haas:
            j["cut"] = None   # a new program starts a new cut record (the page does the same when it loads one)
        if st["done"]:
            j["stale"] = [x for x in j.get("stale") or [] if x != "setup"]
        saved = call(client.put, f"/api/cam/docs/{job}", {"doc": SV.with_job_state(doc, sid, j), "base_rev": env["rev"]})
        bad = {p["id"]: rows[p["id"]].get("dfm_errors") or [rows[p["id"]].get("dfm")] for p in programs
               if p["id"] in rows and not rows[p["id"]].get("dfm_ok")}
        verdict = {"check": "OK"} if not bad else {
            "check": "NOT OK", "check_errors": bad,
            "note": "OtterCNC's own check failed, so only an air cut may run. Planning again the same way gives the same "
                    "program: change what the errors name (the feature, its depth or tolerance, the tool, the stock) and "
                    "tell the person in plain words. When the errors name nothing they can change, say it is a fault in "
                    "OtterCNC and that Report a problem sends it"}
        warn = {p["id"]: rows[p["id"]]["dfm_warnings"] for p in programs if (rows.get(p["id"]) or {}).get("dfm_warnings")}
        if warn:
            verdict["check_warnings"] = warn   # passed, but tell the person these before a cut
        from studioapi.draft import layout
        return {"written": True, **verdict, "layout": layout(SV.pick(doc, sid)[1]), "setup": sid, "programs": programs, "loaded": None if haas else programs[0]["id"],
                "haas": haas, "rev": saved.get("rev")}

    @mcp.tool(annotations=READ)
    def studio_plan_details(plan_id: Annotated[str, Field(min_length=1, max_length=80)],
                            section: Literal["summary", "feature", "search", "stack", "profile"] = "summary",
                            feature: Annotated[str | None, Field(max_length=80)] = None) -> dict:
        """Use it to read what is behind a plan, as Plan details, How this plan was chosen and the plan in
        words on the Plan step show it: per feature the tool, passes, feeds and what bounds them, predicted
        time and error, and refusals. section: 'feature' (with feature=<id>: everything about one), 'search' (the
        choices it weighed), 'stack', 'profile' (the machine values it used). The moves: studio_job_path. plan_id comes from studio_plan_job or the job's plan record
        (studio_cam_doc_get). Read-only."""
        plan = call(client.get, f"/api/intent/plans/{plan_id}")
        plan = plan.get("plan") if isinstance(plan.get("plan"), dict) else plan
        if section == "summary":
            return PV.summary({"plan_id": plan_id, **plan})
        try:
            return PV.section(plan, section, feature)
        except KeyError as exc:
            raise ToolError(str(exc).strip("'\"")) from None

    @mcp.tool(annotations=READ)
    def studio_get_more(machine_id: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")]) -> dict:
        """Use it to see what the machine's controller has turned on and what more it could do (Machines > Get
        more from this machine): each setting, what OtterCNC saw, and how to turn it on at the machine.
        Changing a controller setting is done by the person at the machine. Read-only."""
        return call(client.get, f"/api/getmore/{machine_id}")
