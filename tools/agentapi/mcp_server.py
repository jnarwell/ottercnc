"""MCP stdio server for Studio: the same capabilities as the CLI, as tools for any MCP client.

    uv run --directory <repo>/tools python -m agentapi.mcp_server --url http://localhost:8765

It talks to a running Studio server (gserve.py) over HTTP and identifies itself as an agent
(X-Studio-Agent), so the server refuses any direct motion: tools that would move the machine
only CREATE AN APPROVAL REQUEST, which a person approves or denies in Studio. Reading,
planning and simulating need no approval.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Annotated, Any

from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from . import schemas as S

from .client import DEFAULT_URL, Client, Reply, StudioError, target_note

APPROVAL_NOTE = ("SAFETY: this does NOT move the machine. It creates an approval request that a person must "
                 "approve in OtterCNC (it expires after ~2 minutes and is bound to the exact parameters and the "
                 "machine state: homed, work zero, loaded job, position). Use studio_approval_status to wait "
                 "for the decision. All of OtterCNC's safety checks run again at execution.")
INSTRUCTIONS = (
    "OtterCNC drives the person's CNC machine: studio_machines and studio_status say which "
    "machine it is and how it is connected. You can read everything, plan moves, "
    "check and simulate jobs freely. Anything that moves the machine or cuts goes through a human approval: "
    "call studio_request_motion, tell the user what you asked for, then wait with studio_approval_status. "
    "Never claim a cut or move happened until its approval status is 'executed'. Real cuts additionally "
    "need the person to confirm the spindle is on and the stock clamped. Coordinates are the machine's "
    "own (MPos, from homing; on a Grbl router homing is at back-right-top, so every axis is negative) "
    "unless frame='work' (relative to work zero). When the person is in a setup on screen (first run, job "
    "setup, a Learn test), studio_setup_status says where and studio_setup_act helps them through it; the person "
    "confirms every page before the machine moves or cuts.")

READ = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
PLAN = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False)
GATED = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=True)


def _data(r: Reply) -> Any:
    if not r.ok:
        msg = r.data.get("error") if isinstance(r.data, dict) else str(r.data)
        raise ToolError(f"OtterCNC refused ({r.code}): {msg}")
    return r.data


def build(client: Client) -> MCPServer:
    mcp = MCPServer("studio", instructions=f"{INSTRUCTIONS} This server talks to {target_note(client.url)}.")

    def call(fn, *a, **kw) -> Any:
        try:
            return _data(fn(*a, **kw))
        except StudioError as exc:
            raise ToolError(str(exc)) from exc

    def _machine(mid: str | None) -> str:
        """The named machine, else the one Studio's Control drives (the user's, never a built-in id)."""
        if mid:
            return mid
        st = call(client.get, "/api/studio/settings")
        got = (st or {}).get("default_machine")
        if not got:
            raise ToolError("no machine in OtterCNC yet: a person adds one (Machines), or pass machine_id")
        return got

    # ------------------------------------------------------------ status / machine
    @mcp.tool(annotations=READ)
    def studio_status() -> dict:
        """Current machine state (connected, homed, MPos/WPos, motion, watchdog), the loaded job and its
        pre-check, the running suite, and pending approvals. Read-only."""
        return call(client.get, "/api/agent/status")

    @mcp.tool(annotations=READ)
    def studio_machines() -> list:
        """Machines this server controls: travel, home corner, keep-out zones, connected/homed. Read-only."""
        return call(client.get, "/api/machines")

    @mcp.tool(annotations=READ)
    def studio_machine_model() -> dict:
        """The machine profile: per-axis steps/mm, max rate, acceleration, travel, measured lost motion and
        repeatability, plus the server's motion caps (jog, plan feeds, plan TTL). Read-only."""
        return call(client.get, "/api/machine/model")

    @mcp.tool(annotations=READ)
    def studio_capabilities() -> dict:
        """What this server offers agents: gated actions and their params, which HTTP routes need approval,
        which are human-only, and whether the learn/intent namespaces are installed. Read-only."""
        return call(client.get, "/api/agent")

    # ------------------------------------------------------------ positions / fixtures / work zero
    @mcp.tool(annotations=READ)
    def studio_positions() -> list:
        """Saved positions (name, MPos, note). Read-only."""
        return call(client.get, "/api/positions")

    @mcp.tool(annotations=READ)
    def studio_fixtures() -> dict:
        """Stock at work zero, usable area, and camera-estimated clamps with warnings. Read-only."""
        return call(client.get, "/api/fixtures")

    @mcp.tool(annotations=PLAN)
    def studio_set_work_zero(axes: str, mpos: list[float] | None = None, reason: str = "") -> dict:
        """Ask to set work zero on 'xy', 'z' or 'xyz' at the current position (machine Idle and still) or
        at a given MPos [x, y, z] (homed only). No motion, but every later cut is placed from it, so this
        creates an approval card a person approves in OtterCNC; wait on it with studio_approval_status."""
        params: dict = {"axes": axes}
        if mpos is not None:
            params["mpos"] = mpos
        return call(client.request_approval, "workzero.set", params, reason or "set work zero")

    # ------------------------------------------------------------ jobs
    @mcp.tool(annotations=READ)
    def studio_jobs() -> list:
        """Jobs on disk (id, DFM verdict). Read-only."""
        return call(client.get, "/api/jobs")

    @mcp.tool(annotations=PLAN)
    def studio_load_job(job_id: str) -> dict:
        """Load a job by id (from studio_jobs) for checking, simulating and (with approval) running. No motion."""
        return call(client.post, "/api/job/load", {"id": job_id})["job"]

    @mcp.tool(annotations=PLAN)
    def studio_set_air_offset(mm: float) -> dict:
        """Air-cut height above the work (1..50 mm) for air runs of the loaded job. No motion."""
        return call(client.post, "/api/job/air", {"mm": mm})["job"]

    @mcp.tool(annotations=READ)
    def studio_job_check() -> dict:
        """The loaded job's pre-check for 'air', 'real' and 'real_comp': ok/error, bounding box in MPos,
        estimated seconds, line count. Needs a job loaded and work zero set. Read-only."""
        st = call(client.get, "/api/agent/status")
        return {"job": st["job"].get("id"), "check": st["job"].get("check")}

    @mcp.tool(annotations=READ)
    def studio_job_path(mode: str = "real") -> dict:
        """The loaded job's toolpath in machine coordinates (decimated to <= 50k points), with feeds and
        estimated time; mode 'real' or 'air'. Read-only."""
        return call(client.get, "/api/job/path", mode=mode)

    # ------------------------------------------------------------ planning / simulation
    @mcp.tool(annotations=READ)
    def studio_demos() -> list:
        """Demo motions that can be planned (square, circle, visit-positions, trace-job ...). Read-only."""
        return call(client.get, "/api/demos")

    @mcp.tool(annotations=PLAN)
    def studio_plan_move(x: float | None = None, y: float | None = None, z: float | None = None,
                         frame: str = "machine", feed: float | None = None, safe_z: float | None = None) -> dict:
        """Plan (do not run) a move to a target: Z up to travel height, XY across, Z down; checked against
        the homed box and the machine's keep-out zones. Returns the path, time, bbox, refusals and clamp warnings.
        To execute, pass the same arguments to studio_request_motion(action='move')."""
        body = _move_body(x, y, z, frame, feed, safe_z)
        return call(client.post, "/api/move/plan", body)

    @mcp.tool(annotations=PLAN)
    def studio_plan_demo(demo_id: str, params: dict[str, float | int | str | bool] | None = None) -> dict:
        """Plan (do not run) a demo from studio_demos. To execute, use
        studio_request_motion(action='demo', params={'id': demo_id, 'params': {...}})."""
        return call(client.post, "/api/demo/plan", {"id": demo_id, "params": params or {}})

    @mcp.tool(annotations=PLAN)
    def studio_simulate_job(job_id: str | None = None, mode: str = "air", speed: float = 10.0,
                            max_lines: int | None = None) -> dict:
        """Dry-run a job on a fresh simulated machine (no hardware, no approval): runs the real job runner,
        policy and watchdog against the simulator. Returns a simulation record; poll studio_simulation
        until state is 'done'. speed = times wall clock (0.5..50). job_id defaults to the loaded job."""
        body: dict = {"mode": mode, "speed": speed}
        if job_id:
            body["job_id"] = job_id
        if max_lines:
            body["max_lines"] = max_lines
        return call(client.post, "/api/simulate", body)

    @mcp.tool(annotations=READ)
    def studio_simulation(sim_id: str) -> dict:
        """One simulation's state and result (time, lines, starvation, errors). Read-only."""
        return call(client.get, f"/api/simulate/{sim_id}")

    # ------------------------------------------------------------ approvals (motion)
    @mcp.tool(annotations=GATED, description=(
        "Ask a person to approve a motion. action (enum) and its params: 'home' | 'unlock' (none) | "
        "'jog' {axis, dist, feed?} | 'move' {target:{x,y,z}, frame?, feed?, safe_z?} | 'demo' {id, params?} | "
        "'job.run' {mode:'air'|'real', comp?, gov?, gov_db?, job_id?} | 'job.continue' | 'motion.resume' (none). "
        "Refused at once while the watchdog is tripped, in alarm, or (except home/unlock) unhomed. "
        "OtterCNC checks it now (refusals come back immediately) and shows the human a card with the plan "
        "preview (job cards include the toolpath). wait_s > 0 waits up to that long for the decision. "
        + APPROVAL_NOTE))
    def studio_request_motion(action: S.MotionAction, params: S.MotionParams | None = None,
                              reason: str | None = None,
                              wait_s: Annotated[float, Field(ge=0, le=600)] = 0.0) -> dict:
        try:
            body = S.motion_body(action, params)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        card = call(client.request_approval, action, body, reason)
        if wait_s > 0:
            card = call(client.wait_approval, card["id"], min(float(wait_s), 600.0))
        return card

    @mcp.tool(annotations=READ)
    def studio_approval_status(approval_id: str, wait_s: float = 0.0) -> dict:
        """An approval card: status pending | executing | executed | denied | expired | stale | failed, the
        result or error. wait_s > 0 long-polls (max 600 s) until it leaves pending. Read-only."""
        if wait_s > 0:
            return call(client.wait_approval, approval_id, min(float(wait_s), 600.0))
        return call(client.get, f"/api/approvals/{approval_id}")

    @mcp.tool(annotations=READ)
    def studio_list_approvals(status: str | None = None) -> dict:
        """Approval cards, newest first; status filters (e.g. 'pending'). Read-only."""
        return call(client.get, "/api/approvals", status=status)

    # ------------------------------------------------------------ stop (always allowed: the safe direction)
    @mcp.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=True))
    def studio_hold() -> dict:
        """Feed hold on the running job or move (decelerates and pauses; position kept). Always allowed.
        Resuming needs approval (studio_request_motion action='motion.resume')."""
        return call(client.post, "/api/motion/hold", {})

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=True))
    def studio_stop(reason: str = "agent") -> dict:
        """STOP: feed hold + soft reset; ends any job, move or suite. Position is lost (home again before
        cutting). Always allowed. Use when something looks wrong."""
        r = call(client.post, "/api/stop", {"source": f"agent {client.agent}: {reason}"[:120]})
        return {k: r.get(k) for k in ("connected", "state", "busy", "tripped", "log")}

    # ------------------------------------------------------------ sensing / evidence
    @mcp.tool(annotations=READ)
    def studio_camera_snapshot() -> Image:
        """The machine camera's current frame (half size, with the dial overlay), as the page shows it."""
        try:
            code, data, ctype = client.get_bytes("/api/live.jpg")
        except StudioError as exc:
            raise ToolError(str(exc)) from exc
        if code != 200 or not ctype.startswith("image/"):
            raise ToolError(f"no camera frame ({code})")
        return Image(data=data, format="jpeg")

    @mcp.tool(annotations=READ)
    def studio_sound() -> dict:
        """Microphone health, live acoustic features and the feed governor's state, plus the latest
        spectrum when there is one. Read-only."""
        st = call(client.get, "/api/audio/status")
        r = client.get("/api/audio/spectrum")
        return {"status": st, "spectrum": r.data if r.ok else None}

    @mcp.tool(annotations=READ)
    def studio_sessions(limit: int = 20) -> dict:
        """Recorded sessions (one per Connect: serial log of every byte, notes), newest first. Read-only."""
        return call(client.get, "/api/sessions", limit=limit)

    @mcp.tool(annotations=READ)
    def studio_session_events(session_id: str, tail: int = 200) -> dict:
        """The last `tail` events (<= 2000) of a session's serial log. Read-only."""
        return call(client.get, f"/api/sessions/{session_id}/events", tail=tail)

    @mcp.tool(annotations=READ)
    def studio_recordings(limit: int = 20) -> dict:
        """Recorder health and the recorded frame folders, newest first. Read-only."""
        return call(client.get, "/api/recordings", limit=limit)

    # ------------------------------------------------------------ tools, CAM documents
    @mcp.tool(annotations=READ)
    def studio_tools() -> dict:
        """Tools: the shop's library first (in_library: true, with count, coating, stick-out, measured values),
        then catalog tools OtterCNC has cutting data for but the shop does not own (in_library: false). Key, label,
        kind, diameter, flutes, V angle, chip chart and which feature kinds each can cut. Read-only."""
        return call(client.get, "/api/tools")

    @mcp.tool(annotations=READ)
    def studio_cam_docs() -> dict:
        """Saved CAM documents (name, rev, saved, saved_by, setups, features). Read-only."""
        return call(client.get, "/api/cam/docs")

    @mcp.tool(annotations=READ)
    def studio_cam_doc_get(name: Annotated[str, Field(pattern=S.DOC_NAME)]) -> dict:
        """One CAM document: {schema, name, rev, saved, saved_by, doc}. Read-only."""
        return call(client.get, f"/api/cam/docs/{name}")

    @mcp.tool(annotations=PLAN)
    def studio_cam_doc_put(name: Annotated[str, Field(pattern=S.DOC_NAME)], doc: S.CamDocument,
                           base_rev: Annotated[int | None, Field(ge=0)] = None) -> dict:
        """Save a CAM document (the same document the job's tab edits). base_rev = the rev you
        read: if someone saved since, the save is refused (409) instead of overwriting their work. Returns the
        new rev. No motion."""
        body: dict = {"doc": doc.model_dump(exclude_none=True)}
        if base_rev is not None:
            body["base_rev"] = base_rev
        return call(client.put, f"/api/cam/docs/{name}", body)

    # ------------------------------------------------------------ the job's guide pane (talk to the person)
    @mcp.tool(annotations=PLAN)
    def studio_guide_post(job: Annotated[str, Field(pattern=S.DOC_NAME)],
                          text: Annotated[str, Field(min_length=1, max_length=4000)],
                          options: Annotated[list[str] | None, Field(max_length=6)] = None,
                          question: bool = False) -> dict:
        """Write in the job's guide pane in OtterCNC (the person sees it beside the part). question=true with
        options shows a decision card with those buttons; read the answer with studio_guide_read. No motion."""
        body: dict = {"text": text, "kind": "question" if question else "message"}
        if options:
            body["options"] = options
        return call(client.post, f"/api/guide/{job}/post", body)

    @mcp.tool(annotations=READ)
    def studio_guide_read(job: Annotated[str, Field(pattern=S.DOC_NAME)],
                          since: Annotated[int, Field(ge=0)] = 0,
                          wait_s: Annotated[float, Field(ge=0, le=60)] = 0.0) -> dict:
        """The person's replies and answers in the job's guide pane after entry id `since` (wait up to
        wait_s seconds for one). Returns entries and `last` (pass it as since next time). Read-only."""
        return call(client.get, f"/api/guide/{job}", timeout=wait_s + 10, since=since, wait=wait_s)

    @mcp.tool(annotations=PLAN)
    def studio_draft_part(job: Annotated[str, Field(pattern=S.DOC_NAME)], draft: S.DraftPart,
                          base_rev: Annotated[int | None, Field(ge=0)] = None) -> dict:
        """Draft the job's part as 2.5D geometry (outline, holes, pockets, slots, text with depths). It becomes
        the job's design and features in OtterCNC, marks the plan stale, and is noted in the guide pane. Holes
        default to 'fit'; the person can change what matters per feature. No motion."""
        body: dict = {"draft": draft.model_dump(exclude_none=True)}
        if base_rev is not None:
            body["base_rev"] = base_rev
        return call(client.post, f"/api/jobs/{job}/draft", body)

    @mcp.tool(annotations=PLAN)
    def studio_edit_feature(job: Annotated[str, Field(pattern=S.DOC_NAME)], op: S.FeatureOp,
                            params: dict[str, Any] | None = None,
                            base_rev: Annotated[int | None, Field(ge=0)] = None) -> dict:
        """Edit one feature of the job's part, as the person does in the Part step (mm, front-left corner 0,0,
        Z down from the top face). op=add with params.kind: hole {x, y, dia, depth} | pocket {rect [x0,y0,x1,y1]
        or polygon, depth} | slot {a, b, depth} | profile {rect|polygon, side outside|inside, depth} | text
        {text, x, y, height, depth, style engrave|vcarve}. op=update {id, depth|name|x|y|dia|rect|polygon|a|b|
        text|height|side}. op=mark {id, matters fit|tolerance|cosmetic|dontcare, tolerance_mm?, finish?,
        ra_um?}. op=remove {id}. op=job {quantity?, deadline YYYY-MM-DD?, priority?}. Marks the plan stale
        and notes the edit in the guide pane. No motion."""
        body: dict = {"op": op, **(params or {})}
        if base_rev is not None:
            body["base_rev"] = base_rev
        return call(client.post, f"/api/jobs/{job}/features", body)

    @mcp.tool(annotations=PLAN)
    def studio_tool_library(action: S.ToolAction = "list", key: str | None = None,
                            params: dict[str, Any] | None = None) -> dict:
        """The shop's tool library (what is on the shelf; plans choose from it). list; add {name, kind
        flat|ball|vee|chamfer|drill, dia_mm, flutes, stickout_mm, angle_deg (vee/chamfer), coating,
        tool_material, count, materials}; edit key {fields}; measure key {dia_mm?, stickout_mm?, runout_um?,
        by}; remove key; check {tools: [keys], material?} -> the keys not in the library and the ones a plan
        may use for that material. No motion."""
        b = params or {}
        if action == "list":
            return call(client.get, "/api/tools")
        if action == "check":
            return call(client.post, "/api/tools/check", b)
        if action == "add":
            return call(client.post, "/api/tools", {"tool": b})
        if not key:
            raise ToolError(f"{action} needs the tool key")
        if action == "edit":
            return call(client.put, f"/api/tools/{key}", b)
        if action == "measure":
            return call(client.post, f"/api/tools/{key}/measure", b)
        return call(client.delete, f"/api/tools/{key}")

    @mcp.tool(annotations=READ)
    def studio_materials() -> dict:
        """The materials library: key (use it as the job's stock material), cutting constants (Kt, surface-
        speed ceiling, chip scale, minimum chip), confidence and source. 'default' values are uncited starting
        guesses with a wide margin. Read-only."""
        return call(client.get, "/api/materials")

    from . import mcp_studio
    mcp_studio.register(mcp, client, call, READ, PLAN)

    # ------------------------------------------------------------ intent: outcomes in, plans out
    @mcp.tool(annotations=PLAN)
    def studio_intent_optimize(job_spec: S.JobSpec, wait_s: Annotated[float, Field(ge=0, le=600)] = 60.0) -> dict:
        """Sweep tool x dial x depth x stepover per feature: the chosen plan (by priority), the Pareto
        frontier, and for each point the 'pins' that reproduce it (send them back as features[i].pin).
        Runs as a task; waits up to wait_s, else returns the task to poll with studio_intent_task. No motion."""
        return _task(client, "optimize", {"job_spec": S.spec_json(job_spec)}, wait_s)

    @mcp.tool(annotations=PLAN)
    def studio_intent_solve(job_spec: S.JobSpec, wait_s: Annotated[float, Field(ge=0, le=600)] = 60.0) -> dict:
        """Solve the job: toolpaths, per-segment feeds with the physics that bound each, predicted time and
        error per feature, pin costs/refusals. Returns plan_id (give it to studio_intent_emit). Runs as a task
        (progress, stage, eta_s); waits up to wait_s. No motion."""
        return _task(client, "solve", {"job_spec": S.spec_json(job_spec)}, wait_s)

    @mcp.tool(annotations=PLAN)
    def studio_intent_emit(plan: dict, name: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")],
                           overwrite: bool = False,
                           wait_s: Annotated[float, Field(ge=0, le=600)] = 60.0) -> dict:
        """Write the solved plan (the 'plan' object studio_intent_solve returned, unchanged: its plan_id is
        checked, nothing is re-solved) as job folders the runner loads, each DFM-checked. An existing name
        gets -2, -3... unless overwrite. On a --sim server the jobs go to the simulator's jobs folder. No motion:
        running a job still needs studio_request_motion(action='job.run') and a person's approval."""
        return _task(client, "emit", {"plan": plan, "name": name, "overwrite": overwrite}, wait_s)

    @mcp.tool(annotations=READ)
    def studio_intent_task(task_id: str, wait_s: Annotated[float, Field(ge=0, le=600)] = 0.0,
                           cancel: bool = False) -> dict:
        """A solve/optimize/emit or learn run task: {state running|done|failed|cancelled, progress 0..1 (real
        work done), stage, eta_s, elapsed_s, result|error}. wait_s > 0 polls until it ends; cancel stops it."""
        if cancel:
            return call(client.post, f"/api/intent/tasks/{task_id}/cancel", {})
        return _poll(client, task_id, wait_s)

    # ------------------------------------------------------------ learn your machine
    @mcp.tool(annotations=READ)
    def studio_learn_state(machine_id: str | None = None) -> dict:
        """The learn programme for a machine: the profile (every parameter with value, confidence, source),
        test status, recommendations, the session in progress and the live observations its machine checks
        use. Read-only. machine_id: omit for the machine OtterCNC's Control drives."""
        machine_id = _machine(machine_id)
        out: dict = {}
        for key, path in (("profile", "profile"), ("programme", "state"), ("session", "session"),
                          ("observations", "observations")):
            r = client.get(f"/api/learn/{machine_id}/{path}")
            if r.code == 404 and isinstance(r.data, dict) and "not available" in str(r.data.get("error")):
                return {"available": False, "message": "learn: not available on this server"}
            d = _data(r)
            if isinstance(d, dict) and key in d:   # {"session": …} -> …; extras ride along ("sim": where the simulator's dials are)
                out[key] = d[key]
                out.update({k: v for k, v in d.items() if k != key and k not in out})
            else:
                out[key] = d
        out["catalog"] = call(client.get, "/api/learn/catalog")
        return out

    @mcp.tool(annotations=PLAN)
    def studio_learn_session(action: S.LearnAction, machine_id: str | None = None,
                             test_id: str | None = None, reason: str = "") -> dict:
        """Drive the learn wizard as far as an agent may: 'start' {test_id} a session; 'step' re-checks the
        machine-checked setup steps from live observations (and runs the plan check once setup is done);
        'run_sim' runs the test's suite on a --sim server (returns a task for studio_intent_task); 'abort'.
        A PERSON must confirm equipment and physical setup steps, approve the real run, start it and accept
        the profile change: those are refused to agents (403)."""
        base = f"/api/learn/{_machine(machine_id)}/session"
        if action == "start":
            if not test_id:
                raise ToolError("start needs test_id (see studio_learn_state catalog)")
            return call(client.post, f"{base}/start", {"test_id": test_id})
        if action == "step":
            return call(client.post, f"{base}/step", {})
        if action == "run_sim":
            return call(client.post, f"{base}/run", {"mode": "sim"})
        return call(client.post, f"{base}/abort", {"reason": reason or "agent"})

    # ------------------------------------------------------------ the setup assistant (setup_relay.py)
    @mcp.tool(annotations=READ)
    def studio_setup_status() -> dict:
        """Where the person is in a setup on screen (first run, add a machine, job setup, a Learn test):
        flow, step, the page's title and line, its options (value, title) and what is selected, the field,
        status (idle/running/waiting/done/met/error/stopped), error, live reading, what Continue needs
        (continue_needs) and its label, and agent_may: for each verb, true or the reason it is the
        person's. {open: false} when no setup is open. Read-only."""
        return call(client.get, "/api/setup/status")

    @mcp.tool(annotations=PLAN)
    def studio_setup_act(verb: S.SetupVerb, arg: str | float | None = None) -> dict:
        """Do one thing on the person's open setup page, exactly as its button does: 'choose' {arg: option
        value}, 'toggle' {arg: tile value}, 'field' {arg: the text to type}, 'next' (Continue), 'back',
        'later' (the page's skip link, e.g. Skip this test), 'retry' (Try again), 'cancel', 'close', 'help',
        'goTo' {arg: step id}. Returns the new status. SAFETY: the person, not an assistant, confirms every
        page before the machine moves or cuts (bed clear, path clear, clamped, start the test), starts
        motion, approves a run, saves a result and answers a running test's questions: those are refused
        (403) with the reason; tell the person what to press. Read studio_setup_status first."""
        return call(client.post, "/api/setup/act", {"verb": verb, "arg": arg}, timeout=15)

    @mcp.tool(annotations=READ)
    def studio_setup_help_requests(since: int = 0, wait_s: Annotated[float, Field(ge=0, le=30)] = 0.0) -> dict:
        """The times the person pressed Get help on a setup page, newest last, each with the page as it was
        (the same fields as studio_setup_status). since: the last id you saw; wait_s: wait up to this long
        for a new one. Read-only."""
        return call(client.get, "/api/setup/help", timeout=wait_s + 10, since=since, wait=wait_s)

    # ------------------------------------------------------------ resources
    @mcp.resource("studio://machine/profile", name="machine-profile", mime_type="application/json",
                  description="The machine definition and fitted model (axes, limits, keep-outs, lost motion).")
    def machine_profile() -> str:
        return json.dumps({"machines": call(client.get, "/api/machines"),
                           "model": call(client.get, "/api/machine/model")}, default=str)

    @mcp.resource("studio://status/latest", name="latest-status", mime_type="application/json",
                  description="The latest machine/job/approvals status (same as studio_status).")
    def latest_status() -> str:
        return json.dumps(call(client.get, "/api/agent/status"), default=str)

    return mcp


def _move_body(x, y, z, frame, feed, safe_z) -> dict:
    t = {k: v for k, v in (("x", x), ("y", y), ("z", z)) if v is not None}
    if not t:
        raise ToolError("give at least one of x, y, z")
    body: dict = {"target": t, "frame": frame}
    if feed is not None:
        body["feed"] = feed
    if safe_z is not None:
        body["safe_z"] = safe_z
    return body


def _poll(client: Client, task_id: str, wait_s: float) -> dict:
    import time
    end = time.monotonic() + wait_s
    while True:
        r = client.get(f"/api/intent/tasks/{task_id}")
        d = _data(r)
        if d.get("state") != "running" or time.monotonic() >= end:
            return d
        time.sleep(min(0.5, max(0.05, end - time.monotonic())))


def _task(client: Client, route: str, body: dict, wait_s: float) -> dict:
    try:
        r = client.post(f"/api/intent/{route}", {**body, "async": True})
        if r.code == 404 and isinstance(r.data, dict) and "not available" in str(r.data.get("error")):
            return {"available": False, "message": "intent: not available on this server"}
        d = _data(r)
        return _poll(client, d["task"], wait_s) if wait_s > 0 else d
    except StudioError as exc:
        raise ToolError(str(exc)) from exc


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="agentapi.mcp_server", description="Studio MCP server (stdio)")
    p.add_argument("--url", default=DEFAULT_URL, help="Studio server (default $STUDIO_URL or http://localhost:8765)")
    p.add_argument("--agent", default=os.environ.get("STUDIO_AGENT", "AI assistant"),
                   help="name shown in Studio and on approval cards (the setup Studio gives sets it per client)")
    p.add_argument("--data-root", default=None, help="find Studio's address there at each launch of Studio")
    a = p.parse_args(argv)
    try:
        client = Client(a.url, a.agent, data_root=Path(a.data_root) if a.data_root else None)
    except StudioError as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    print(target_note(client.url), file=sys.stderr)  # stdio carries MCP on stdout; the note goes to stderr
    start_heartbeat(client)
    build(client).run("stdio")


def start_heartbeat(client: Client, every_s: float | None = None) -> threading.Thread:
    """Check in with Studio while this server runs, so Studio shows the assistant as connected
    and stops showing it within studioapi.guide.CONNECTED_S once its client quits (and this process with it).
    A refused check-in (assistant off, no token) is not counted by Studio."""
    from .client import HEARTBEAT_S
    period = every_s or HEARTBEAT_S

    def beat():
        while True:
            try:
                client.get("/api/agent", timeout=5)
            except StudioError:
                pass
            time.sleep(period)
    t = threading.Thread(target=beat, name="studio-heartbeat", daemon=True)
    t.start()
    return t


if __name__ == "__main__":
    main()
