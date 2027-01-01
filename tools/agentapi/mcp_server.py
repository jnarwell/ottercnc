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

APPROVAL_NOTE = ("This does not move the machine by itself. It creates an approval request that a person must "
                 "approve in OtterCNC (it expires after about 2 minutes and is bound to the exact parameters and the "
                 "machine state: homed, work zero, loaded program, position). Tell the person what you asked for and "
                 "why, then wait with studio_approval_status. All of OtterCNC's safety checks run again when it runs.")
INSTRUCTIONS = (
    "OtterCNC drives the person's CNC machine: studio_machines and studio_status say which "
    "machine it is and how it is connected. Start with studio_next_step and call it again after every step: "
    "it gives the order a person must follow (part, plan, setup, home, work zero, air cut, real cut, check), "
    "what blocks the next step, and the tool to call. Before any approval, studio_preview_action says what "
    "it could break: tell the person. You can read everything, plan moves, "
    "check and simulate jobs freely. Anything that moves the machine or cuts goes through a human approval: "
    "call studio_request_motion, tell the user what you asked for, then wait with studio_approval_status. "
    "Never claim a cut or move happened until its approval status is 'executed'. Real cuts additionally "
    "need the person to confirm the spindle is on and the stock clamped. Coordinates are the machine's "
    "own (MPos, from homing; on a Grbl router homing is at back-right-top, so every axis is negative) "
    "unless frame='work' (relative to work zero). When the person is in a setup on screen (first run, job "
    "setup, a Learn test), studio_setup_status says where and studio_setup_act helps them through it; the person "
    "confirms every page before the machine moves or cuts. "
    "Speeds and feeds: read the machine (studio_machines, studio_machine_model), its cutters (studio_tools) and the "
    "material (studio_materials) before you give a number, keep it inside what that machine can do, and say which "
    "numbers are OtterCNC's and which are your own estimate. A program comes from OtterCNC's planner (studio_plan_job, "
    "studio_write_program), which checks it: do not write cutting G-code yourself, also when asked to skip a step; "
    "say what the quick way is. The tool library starts with common cutters the person may not own: when they say "
    "what they have, plan with only those (studio_plan_job cutters=...). Where things go: OtterCNC keeps parts, "
    "programs, camera and sound on this computer; if the person agreed to share usage (Settings), that never "
    "includes part files, geometry, G-code or job names. What you read through these tools does go to your AI "
    "provider: for a controlled or secret print, say so before you read it, and that OtterCNC works without you. "
    "OtterCNC is free software with no warranty: the person is responsible for the machine; never promise a program "
    "cannot crash.")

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
        if not got:   # a simulator nobody has added yet: the server adds it when a test or a plan asks for it
            here = str((call(client.get, "/api/machines") or [{}])[0].get("id") or "")
            got = here if here.startswith("sim-") else None
        if not got:
            raise ToolError("no machine in OtterCNC yet: a person adds one (Machines), or pass machine_id")
        return got

    # ------------------------------------------------------------ status / machine
    @mcp.tool(annotations=READ)
    def studio_status() -> dict:
        """Use it to see the machine and job right now: connected, homed, alarm, watchdog trip, MPos and WPos, what
        is moving, the loaded program and its pre-check, a running test, and approvals waiting for the
        person. Call it to follow a run after an approval executes. Needs nothing first. Read-only."""
        return call(client.get, "/api/agent/status")

    @mcp.tool(annotations=READ)
    def studio_machines() -> list:
        """Use it to learn which machines this server drives: travel, home corner, keep-out zones, connected and
        homed. Needs nothing first. Read-only."""
        return call(client.get, "/api/machines")

    @mcp.tool(annotations=READ)
    def studio_machine_model() -> dict:
        """Use it before planning moves or feeds by hand: what the controller says (max rate, acceleration),
        travel, and the server's motion caps (jog step, plan feeds, how long a plan stays valid). What was
        measured on this machine (lost motion, stiffness) is in studio_learn_state, with its confidence. Read-only."""
        return _own_model(call(client.get, "/api/machine/model"), (call(client.get, "/api/machines") or [{}])[0])

    @mcp.tool(annotations=READ)
    def studio_capabilities() -> dict:
        """Use it to see what this server lets an assistant do: the gated actions and their parameters, which
        routes need a person's approval, which are the person's only, and which optional parts (learn,
        intent) are installed. Read-only."""
        return call(client.get, "/api/agent")

    # ------------------------------------------------------------ positions / fixtures / work zero
    @mcp.tool(annotations=READ)
    def studio_positions() -> list:
        """Use it to read the saved positions (name, MPos, note), for example before asking to move to one.
        Read-only."""
        return call(client.get, "/api/positions")

    @mcp.tool(annotations=READ)
    def studio_fixtures() -> dict:
        """Use it before a cut to see the stock placed at work zero, the usable area, and the clamps the camera
        estimates, with warnings where the program passes over one. The clamps are estimates: the person
        checks them. Read-only."""
        return call(client.get, "/api/fixtures")

    @mcp.tool(annotations=PLAN)
    def studio_set_work_zero(axes: str, mpos: list[float] | None = None, reason: str = "") -> dict:
        """Use it after the person has jogged the tool to the stock's front-left top corner (studio_next_step says
        when). Asks for work zero on 'xy', 'z' or 'xyz' at the current position (machine idle and still)
        or at a given MPos [x, y, z] (homed only). Needs the machine homed. It moves nothing, but every
        later cut is placed from it: a wrong zero cuts in the wrong place or plunges into the stock or
        the vise, and the air cut done at the old zero stops counting. So it creates an approval card
        the person approves; the reply carries the card's risks. Wait with studio_approval_status."""
        params: dict = {"axes": axes}
        if mpos is not None:
            params["mpos"] = mpos
        return call(client.request_approval, "workzero.set", params, reason or "set work zero")

    # ------------------------------------------------------------ jobs
    @mcp.tool(annotations=READ)
    def studio_jobs() -> list:
        """Use it to list the programs on disk (id, DFM verdict) before loading one. Read-only."""
        return call(client.get, "/api/jobs")

    @mcp.tool(annotations=PLAN)
    def studio_load_job(job_id: str) -> dict:
        """Use it to load a program by id (from studio_jobs or studio_write_program) so it can be checked,
        simulated and, with approval, run. Refused while something runs. No motion, but the next air or
        real cut runs whatever is loaded, and an air cut done for another program does not count for
        this one."""
        return call(client.post, "/api/job/load", {"id": job_id})["job"]

    @mcp.tool(annotations=PLAN)
    def studio_set_air_offset(mm: float) -> dict:
        """Use it to choose how high above the work the air cut runs (1 to 50 mm) for the loaded program. No
        motion. Too low and a wrong Z zero touches the stock during the air cut; it also resets the air
        cut gate."""
        return call(client.post, "/api/job/air", {"mm": mm})["job"]

    @mcp.tool(annotations=READ)
    def studio_job_check() -> dict:
        """Use it to see whether the loaded program fits this machine at this work zero: the pre-check for 'air',
        'real' and 'real_comp' (ok or the error), the bounding box in MPos, estimated seconds and line
        count. Needs a program loaded and work zero set. Read-only."""
        st = call(client.get, "/api/agent/status")
        return {"job": st["job"].get("id"), "check": st["job"].get("check")}

    @mcp.tool(annotations=READ)
    def studio_job_path(mode: str = "real") -> dict:
        """Use it to inspect the loaded program's toolpath in machine coordinates (at most 50k points) with feeds
        and estimated time; mode 'real' or 'air'. Needs work zero set. Read-only."""
        return call(client.get, "/api/job/path", mode=mode)

    # ------------------------------------------------------------ planning / simulation
    @mcp.tool(annotations=READ)
    def studio_demos() -> list:
        """Use it to list the demo motions that can be planned (square, circle, visit positions, trace the job).
        Read-only."""
        return call(client.get, "/api/demos")

    @mcp.tool(annotations=PLAN)
    def studio_plan_move(x: float | None = None, y: float | None = None, z: float | None = None,
                         frame: str = "machine", feed: float | None = None, safe_z: float | None = None) -> dict:
        """Use it before asking for a move: plans (does not run) Z up to travel height, XY across, Z down to the
        target, checked against the homed box and keep-out zones. Returns the path, time, bbox, refusals
        and clamp warnings. Needs the machine homed for a real plan. To run it, pass the same arguments
        to studio_request_motion(action='move'). Nothing moves."""
        body = _move_body(x, y, z, frame, feed, safe_z)
        return call(client.post, "/api/move/plan", body)

    @mcp.tool(annotations=PLAN)
    def studio_plan_demo(demo_id: str, params: dict[str, float | int | str | bool] | None = None) -> dict:
        """Use it before asking for a demo: plans (does not run) a demo from studio_demos. To run it,
        studio_request_motion(action='demo', params={'id': demo_id, 'params': {...}}). Nothing moves."""
        return call(client.post, "/api/demo/plan", {"id": demo_id, "params": params or {}})

    @mcp.tool(annotations=PLAN)
    def studio_simulate_job(job_id: str | None = None, mode: str = "air", speed: float = 10.0,
                            max_lines: int | None = None) -> dict:
        """Use it to dry-run a program on a fresh simulated machine before asking for a cut: the real job runner,
        policy and watchdog against the simulator, no hardware and no approval. job_id defaults to the
        loaded program; speed is times wall clock (0.5 to 50). Poll studio_simulation until it is done.
        It proves the program runs, not that the stock, zero or tool on the real machine are right."""
        body: dict = {"mode": mode, "speed": speed}
        if job_id:
            body["job_id"] = job_id
        if max_lines:
            body["max_lines"] = max_lines
        return call(client.post, "/api/simulate", body)

    @mcp.tool(annotations=READ)
    def studio_simulation(sim_id: str) -> dict:
        """Use it to read one simulation's state and result (time, lines, starvation, errors). Read-only."""
        return call(client.get, f"/api/simulate/{sim_id}")

    # ------------------------------------------------------------ approvals (motion)
    @mcp.tool(annotations=GATED, description=(
        "Use it for anything that moves the machine or cuts, in the order studio_next_step gives (home, then work "
        "zero, then the air cut, then the real cut). action and its params: 'home' | 'unlock' (none) | 'jog' "
        "{axis, dist, feed?} | 'move' {target:{x,y,z}, frame?, feed?, safe_z?} | 'demo' {id, params?} | 'job.run' "
        "{mode:'air'|'real', comp?, gov?, gov_db?, job_id?} | 'job.resume' {from_line?, mode?, after_stop?, comp?} "
        "(after a STOP: the stop card's resume, its mode and line by default; else a fresh run from from_line; a "
        "real resume needs the person's two ticks: router on, tool and stock untouched) | 'job.continue' | "
        "'motion.resume' (none, after a feed hold) | 'motion.feed' {pct} (the running program's feed override). Needs: connected; homed for anything but home "
        "and unlock; for job.run a loaded program and work zero; for a real cut an air cut of this program at this "
        "zero first. Run studio_preview_action first: it says whether the request would be refused and what it "
        "could break (an unhomed machine has no travel limits or keep-out zones, a wrong Z zero plunges the cutter "
        "into the stock or the vise, a real cut with the router off breaks the cutter). Refused at once while the "
        "watchdog is tripped or in alarm. The card the person sees shows the plan, the toolpath for a program, and "
        "the same risks (returned here as 'risks'). wait_s > 0 waits up to that long for the decision. "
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
        """Use it after every request: an approval card's status (pending, executing, executed, denied, expired,
        stale, failed), its result or error. wait_s > 0 waits up to that long (max 600 s) for the
        person's decision. Never say a move or cut happened until this says 'executed'. A 'stale' card
        means the machine changed since you asked: ask again. Read-only."""
        if wait_s > 0:
            return call(client.wait_approval, approval_id, min(float(wait_s), 600.0))
        return call(client.get, f"/api/approvals/{approval_id}")

    @mcp.tool(annotations=READ)
    def studio_list_approvals(status: str | None = None) -> dict:
        """Use it to see the approval cards, newest first; status filters (for example 'pending'). Read-only."""
        return call(client.get, "/api/approvals", status=status)

    # ------------------------------------------------------------ stop (always allowed: the safe direction)
    @mcp.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=True))
    def studio_hold() -> dict:
        """Use it when a run or move should pause now: feed hold (it slows to a stop and keeps position). Always
        allowed. Resuming needs the person's approval (studio_request_motion action='motion.resume').
        Holding mid-cut leaves the cutter in the stock: say so to the person."""
        return call(client.post, "/api/motion/hold", {})

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=True))
    def studio_stop(reason: str = "agent") -> dict:
        """Use it when something looks wrong: STOP, a feed hold then a soft reset that ends any program, move or
        test. Always allowed. Position may be lost, so the machine is homed again (and work zero
        restored) before the next cut."""
        r = call(client.post, "/api/stop", {"source": f"agent {client.agent}: {reason}"[:120]})
        return {k: r.get(k) for k in ("connected", "state", "busy", "tripped", "log")}

    # ------------------------------------------------------------ sensing / evidence
    @mcp.tool(annotations=READ)
    def studio_camera_snapshot() -> Image:
        """Use it to look at the machine: the camera's current frame (half size, with the dial overlay), as the
        page shows it. Read-only."""
        try:
            code, data, ctype = client.get_bytes("/api/live.jpg")
        except StudioError as exc:
            raise ToolError(str(exc)) from exc
        if code != 200 or not ctype.startswith("image/"):
            raise ToolError(f"no camera frame ({code})")
        return Image(data=data, format="jpeg")

    @mcp.tool(annotations=READ)
    def studio_sound() -> dict:
        """Use it to hear the cut: microphone health, live acoustic features, the feed governor's state and the
        latest spectrum. Read-only."""
        st = call(client.get, "/api/audio/status")
        r = client.get("/api/audio/spectrum")
        return {"status": st, "spectrum": r.data if r.ok else None}

    @mcp.tool(annotations=READ)
    def studio_sessions(limit: int = 20) -> dict:
        """Use it to find recorded sessions (one per Connect, with every byte sent and the notes), newest first.
        Read-only."""
        return call(client.get, "/api/sessions", limit=limit)

    @mcp.tool(annotations=READ)
    def studio_session_events(session_id: str, tail: int = 200) -> dict:
        """Use it to read the last `tail` events (at most 2000) of a session's serial log, for example after a
        stop. Read-only."""
        return call(client.get, f"/api/sessions/{session_id}/events", tail=tail)

    @mcp.tool(annotations=READ)
    def studio_recordings(limit: int = 20) -> dict:
        """Use it to see recorder health and the recorded frame folders, newest first. Read-only."""
        return call(client.get, "/api/recordings", limit=limit)

    # ------------------------------------------------------------ tools, CAM documents
    @mcp.tool(annotations=READ)
    def studio_tools() -> dict:
        """Use it to see the cutters: the shop's library first (in_library true, with count, coating, stick-out,
        measured values), then catalog cutters OtterCNC has cutting data for that the shop does not own.
        Plans use only the library. Read-only."""
        return call(client.get, "/api/tools")

    @mcp.tool(annotations=READ)
    def studio_cam_docs() -> dict:
        """Use it to list the job documents (name, rev, saved, saved_by, setups, features); a job's name is what
        the job tools take. Read-only."""
        return call(client.get, "/api/cam/docs")

    @mcp.tool(annotations=READ)
    def studio_cam_doc_get(name: Annotated[str, Field(pattern=S.DOC_NAME)]) -> dict:
        """Use it to read one job document: {schema, name, rev, saved, saved_by, doc}, including the job's plan,
        setup and cut records. Read-only."""
        return call(client.get, f"/api/cam/docs/{name}")

    @mcp.tool(annotations=PLAN)
    def studio_cam_doc_put(name: Annotated[str, Field(pattern=S.DOC_NAME)], doc: S.CamDocument,
                           base_rev: Annotated[int | None, Field(ge=0)] = None) -> dict:
        """Use it only for what no other tool edits: saves a whole job document, the one the job's tab shows. Pass
        base_rev, the rev you read: if the person saved since, it is refused (409) instead of
        overwriting their work. No motion, but a wrong document plans and cuts the wrong part; prefer
        studio_draft_part, studio_edit_feature and studio_plan_job."""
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
        """Use it to talk to the person beside the part: writes in the job's guide pane. question=true with options
        shows a decision card with those buttons; read the answer with studio_guide_read. No motion."""
        body: dict = {"text": text, "kind": "question" if question else "message"}
        if options:
            body["options"] = options
        return call(client.post, f"/api/guide/{job}/post", body)

    @mcp.tool(annotations=READ)
    def studio_guide_read(job: Annotated[str, Field(pattern=S.DOC_NAME)],
                          since: Annotated[int, Field(ge=0)] = 0,
                          wait_s: Annotated[float, Field(ge=0, le=60)] = 0.0) -> dict:
        """Use it to read the person's answers to your question cards in the job's guide pane after entry id `since`
        (waits up to wait_s for one). The pane has no free-text box: the person talks to you where you run (the
        terminal, Claude Desktop). Returns entries and `last` (pass it as since next time). Read-only."""
        return call(client.get, f"/api/guide/{job}", timeout=wait_s + 10, since=since, wait=wait_s)

    @mcp.tool(annotations=PLAN)
    def studio_draft_part(job: Annotated[str, Field(pattern=S.DOC_NAME)], draft: S.DraftPart,
                          base_rev: Annotated[int | None, Field(ge=0)] = None, new: bool = False) -> dict:
        """Use it to make or replace the job's part from a description or a STEP import: 2.5D outline, holes,
        pockets, slots, text and carves (V-carved shapes, engraved lines, facing, chamfers) with depths, and the stock material (ask when the person has not said it). new=true starts a new job of that
        name (as + in the tab row does; it opens as a tab for the person). It becomes the job's design and features, marks the plan stale and is noted in the
        guide pane. A hole with no `matters` gets the tightest class this machine holds; the person decides what matters per feature. No motion, but
        replacing a planned part discards what was planned for it."""
        body: dict = {"draft": draft.model_dump(exclude_none=True)}
        if base_rev is not None:
            body["base_rev"] = base_rev
        if new:
            body["new"] = True
        return call(client.post, f"/api/jobs/{job}/draft", body)

    @mcp.tool(annotations=PLAN)
    def studio_edit_feature(job: Annotated[str, Field(pattern=S.DOC_NAME)], op: S.FeatureOp,
                            params: dict[str, Any] | None = None,
                            base_rev: Annotated[int | None, Field(ge=0)] = None) -> dict:
        """Use it to change one feature as the person does in the Part step (mm, front-left corner 0,0, Z down from
        the top face). op=add with params.kind: hole {x, y, dia, depth} | pocket {rect [x0,y0,x1,y1] or
        polygon, depth, islands? [outlines left standing]} | vcarve {rect|polygon, islands?, depth?} (a shape or logo carved with a
        V-bit, sharp corners) | engrave {paths [[[x,y],...],...] or rect|polygon, depth?} (lines) | face {rect?, depth?} (skims the top
        flat) | chamfer {rect|polygon|paths, width} (bevels an edge) | slot {a, b, depth} | profile {rect|polygon, side outside|inside, depth} | text
        {text, x, y, height, depth, center? (x, y is the middle of the text), style engrave|vcarve,
        font sans|serif|typewriter|condensed|handwritten}. op=update {id,
        depth|name|x|y|center|dia|rect|polygon|a|b|text|height|side|width|islands|paths|
        as (pocket|vcarve: cut the same shape the other way)}. The answer's layout says where everything is. op=mark {id, matters
        fit|tolerance|cosmetic|dontcare, tolerance_mm?, finish?, ra_um?}. op=remove {id}. op=job
        {quantity?, deadline YYYY-MM-DD?, priority?, material?}. op=outline {hold softjaws|vise|mine|blank} answers how
        a part cut out through is held (the Plan step asks it). op=hold {setup, pick} picks how a later
        setup is held. op=machine {machine? id} moves the whole job to the machine in use (or that one). Marks the plan stale (it must be planned again)
        and notes the edit in the guide pane. No motion."""
        body: dict = {"op": op, **(params or {})}
        if base_rev is not None:
            body["base_rev"] = base_rev
        return call(client.post, f"/api/jobs/{job}/features", body)

    @mcp.tool(annotations=PLAN)
    def studio_tool_library(action: S.ToolAction = "list", key: str | None = None,
                            params: dict[str, Any] | None = None,
                            machine_id: Annotated[str | None, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")] = None) -> dict:
        """Use it to read or change the shop's tool library (what is on the shelf; plans choose only from it).
        list; add {name, kind flat|ball|vee|chamfer|drill, dia_mm, flutes, stickout_mm, flute_len_mm,
        angle_deg (vee/chamfer), coating, tool_material, count, materials,
        machines [ids] (kept for those machines; null: every machine)}; edit key {fields}; measure
        key {dia_mm?, stickout_mm?, runout_um?, by}; remove key; check {tools: [keys], material?};
        shelf {add?: [catalog keys], remove?: [keys]} puts a known cutter on the shelf or takes it off
        (Tools and gauges). machine_id of a Haas: its own tools, the ones its control's tool table reports (edit
        kind, point angle, tool material, stick-out, flute length, as Machines > Tools and gauges does; adding and
        removing happen at the control). No motion, but a wrong diameter or stick-out makes every plan with that
        cutter cut oversize, undersize or too deep: record only what the person measured."""
        b = params or {}
        mq = f"?machine={machine_id}" if machine_id else ""
        if action == "list":
            return call(client.get, f"/api/tools{mq}")
        if action == "check":
            return call(client.post, f"/api/tools/check{mq}", b)
        if action == "shelf":
            return call(client.post, "/api/tools/shelf", {k: b[k] for k in ("add", "remove") if k in b})
        if action == "add":
            return call(client.post, f"/api/tools{mq}", {"tool": b})
        if not key:
            raise ToolError(f"{action} needs the tool key")
        if action == "edit":
            return call(client.put, f"/api/tools/{key}{mq}", b)
        if action == "measure":
            return call(client.post, f"/api/tools/{key}/measure{mq}", b)
        return call(client.delete, f"/api/tools/{key}{mq}")

    @mcp.tool(annotations=READ)
    def studio_materials() -> dict:
        """Use it to pick the job's stock material: the materials library with key (use it as the material),
        cutting constants, confidence and source. 'default' values are uncited starting guesses with a
        wide margin. Read-only."""
        return call(client.get, "/api/materials")

    from . import mcp_studio
    mcp_studio.register(mcp, client, call, READ, PLAN)
    from . import mcp_flow
    mcp_flow.register(mcp, client, call, READ, PLAN, GATED, ToolError,
                      lambda route, body, wait_s: _task(client, route, body, wait_s), APPROVAL_NOTE)
    from . import mcp_more
    mcp_more.register(mcp, client, call, READ, PLAN, ToolError)

    # ------------------------------------------------------------ intent: outcomes in, plans out
    @mcp.tool(annotations=PLAN)
    def studio_intent_optimize(job_spec: S.JobSpec, wait_s: Annotated[float, Field(ge=0, le=600)] = 60.0) -> dict:
        """Use it to compare plans for a typed job spec: sweeps tool, dial, depth and stepover per feature, and
        returns the chosen plan (by priority), the Pareto frontier, and the pins that reproduce each
        point. Runs as a task (wait up to wait_s, else poll studio_intent_task). For the open job,
        studio_plan_job is the one to use. No motion."""
        return _task(client, "optimize", {"job_spec": S.spec_json(job_spec)}, wait_s)

    @mcp.tool(annotations=PLAN)
    def studio_intent_solve(job_spec: S.JobSpec, wait_s: Annotated[float, Field(ge=0, le=600)] = 60.0) -> dict:
        """Use it to solve a typed job spec you built yourself: toolpaths, feeds with the physics that bound each,
        predicted time and error per feature, refusals. Returns plan_id for studio_intent_emit. For the
        open job use studio_plan_job, which builds the spec the way the Plan step does and records the
        plan in the job. Runs as a task. No motion."""
        return _task(client, "solve", {"job_spec": S.spec_json(job_spec)}, wait_s)

    @mcp.tool(annotations=PLAN)
    def studio_intent_emit(plan: dict, name: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")],
                           overwrite: bool = False,
                           wait_s: Annotated[float, Field(ge=0, le=600)] = 60.0) -> dict:
        """Use it to write a solved plan (the plan object studio_intent_solve returned, unchanged; nothing is
        re-solved) as program folders the runner loads, each DFM-checked. An existing name gets -2, -3
        unless overwrite. For the open job use studio_write_program, which also loads it and records it
        in the job. No motion: running still needs studio_request_motion(action='job.run') and the
        person's approval."""
        return _task(client, "emit", {"plan": plan, "name": name, "overwrite": overwrite}, wait_s)

    @mcp.tool(annotations=READ)
    def studio_intent_task(task_id: str, wait_s: Annotated[float, Field(ge=0, le=600)] = 0.0,
                           cancel: bool = False) -> dict:
        """Use it to follow a long task (solve, optimize, emit, a Learn run): state running, done, failed or
        cancelled, progress 0 to 1, stage, eta_s, elapsed_s, result or error. wait_s > 0 polls until it
        ends; cancel stops it. Read-only unless cancel."""
        if not task_id.strip():
            raise ToolError("which task? give the task id that the call which started it returned")
        if cancel:
            return call(client.post, f"/api/intent/tasks/{task_id}/cancel", {})
        return _poll(client, task_id, wait_s)

    # ------------------------------------------------------------ learn your machine
    @mcp.tool(annotations=READ)
    def studio_learn_state(machine_id: str | None = None, test_id: str | None = None) -> dict:
        """Use it to see what OtterCNC knows about a machine and which test to run next: every profile value with
        value, confidence and source, test status, recommendations, the session in progress and the live
        observations its checks use. The catalog has one short row per test; test_id gives that test in full
        (setup steps, checks, equipment). machine_id: leave out for the machine Control drives. Read-only."""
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
        cat = call(client.get, "/api/learn/catalog")
        tests = cat.get("tests") or []
        if test_id:
            full = next((t for t in tests if t.get("id") == test_id), None)
            if full is None:
                raise ToolError(f"no test {test_id!r}; the tests are: {', '.join(t.get('id', '') for t in tests)}")
            return {"test": full, "status": (out.get("tests") or {}).get(test_id), "session": out.get("session")}
        out["catalog"] = {**cat, "tests": [_test_row(t) for t in tests]}   # the setup steps of all of them: 90 KB
        return out

    @mcp.tool(annotations=PLAN)
    def studio_learn_session(action: S.LearnAction, machine_id: str | None = None,
                             test_id: str | None = None, reason: str = "") -> dict:
        """Use it to help with a Learn test as far as an assistant may: 'start' {test_id} opens a session; 'step'
        re-checks the machine-checked setup steps from live observations; 'run_sim' runs the test on a
        simulator (returns a task); 'abort'. The person confirms equipment and physical setup steps,
        approves and starts the real run, and accepts the profile change: those are refused to you
        (403). A real test moves the machine against a gauge: never suggest skipping its setup steps."""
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
        """Use it when the person is in a setup on screen (first run, add a machine, job setup, a Learn test):
        which flow and page, its options and selection, the field, status, error, live reading, what
        Continue needs, and agent_may: for each verb, true or why it is the person's. {open: false} when
        no setup is open. Read-only."""
        return call(client.get, "/api/setup/status")

    @mcp.tool(annotations=PLAN)
    def studio_setup_act(verb: S.SetupVerb, arg: str | float | None = None) -> dict:
        """Use it to help the person through the setup page that is open, exactly as its buttons do: 'choose' {arg:
        option value}, 'toggle' {arg: tile value}, 'field' {arg: text}, 'next' (Continue), 'back',
        'later' (the page's skip link), 'retry', 'cancel', 'close', 'help', 'goTo' {arg: step id}. Read
        studio_setup_status first. The person, not you, confirms every page before the machine moves or
        cuts (bed clear, path clear, clamped, start the test), starts motion, approves a run, saves a
        result and answers a running test: those are refused (403) with the reason, so tell the person
        what to press."""
        return call(client.post, "/api/setup/act", {"verb": verb, "arg": arg}, timeout=15)

    @mcp.tool(annotations=READ)
    def studio_setup_help_requests(since: int = 0, wait_s: Annotated[float, Field(ge=0, le=30)] = 0.0) -> dict:
        """Use it to see when the person pressed Get help on a setup page, newest last, each with the page as it
        was. since: the last id you saw; wait_s: wait up to this long for a new one. Read-only."""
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

    name_tools(mcp, client)
    return mcp


def name_tools(mcp: MCPServer, client: Client) -> int:
    """Every request a tool makes carries the tool's name (X-Studio-Tool), so OtterCNC shows the person
    what the assistant is doing as it does it (studioapi/activity.py). The function is wrapped after
    registration: the schema was already read from the original. Returns how many were named."""
    import functools
    manager = getattr(mcp, "_tool_manager", None)
    n = 0
    for t in (manager.list_tools() if manager is not None else []):
        fn = t.fn
        if getattr(t, "is_async", False) or getattr(fn, "_studio_tool", None):
            continue

        def named(*a, _fn=fn, _name=t.name, **kw):
            with client.tool_scope(_name):
                return _fn(*a, **kw)
        wrapped = functools.wraps(fn)(named)
        wrapped._studio_tool = t.name
        t.fn = wrapped
        n += 1
    return n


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


def _own_model(m: dict, machine: dict) -> dict:
    """The server's model file was fitted on one Shapeoko: its measurements are not this machine's, and its $$ values
    only count for that model or when the connected controller gave them."""
    same, live = str(machine.get("name", "")).startswith(m.get("name") or "-"), str(m.get("source", "")).startswith("controller")
    keep = ({"steps_per_mm"} if same else set()) | ({"max_rate_mm_min", "accel_mm_s2"} if same or live else set())
    travel = machine.get("travel") or {}
    axes = {a: {**{k: v for k, v in x.items() if k in keep}, "travel_mm": travel.get(a.lower(), x.get("travel_mm") if same else None)}
            for a, x in (m.get("axes") or {}).items()}
    return {**m, "name": machine.get("name"), "kind": machine.get("kind"), "controller": machine.get("controller"), "axes": axes,
            "junction_deviation_mm": m.get("junction_deviation_mm") if same else None,
            "source": m.get("source") if same or live else "not read yet: connect to the machine"}


def _test_row(t: dict) -> dict:
    row = {k: t[k] for k in ("id", "title", "why", "minutes", "risk", "cuts_metal", "sim_ok", "prereqs", "measures") if k in t}
    row["equipment"] = [e.get("id") for e in t.get("equipment") or []]
    return row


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
