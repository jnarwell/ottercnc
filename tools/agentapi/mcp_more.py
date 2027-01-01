"""MCP tools for the rest of what a person does that had no tool (coverage census, docs/agent/coverage.md):
waiting for a run, simulation, test, task or approval to end (one long poll, GET /api/agent/wait); importing
an SVG, DXF or STL part (read by the open OtterCNC window's own importers, agentapi/page_relay.py, then
drafted through the route the Part step uses); and a Haas: its status, what its control reports, the
program for a job. Saving that program for the control goes through the person's approval (haas.save,
studio_request_change). OtterCNC never moves a Haas."""
from __future__ import annotations

import time
from typing import Annotated, Any, Callable, Literal

from pydantic import Field

from . import files as F
from . import schemas as S

MACHINE_ID = r"^[a-z0-9][a-z0-9-]{0,63}$"
HTTP_WAIT_S = 60.0   # one long poll at most (agentapi/waits.py MAX_WAIT_S); longer waits are several polls


def register(mcp, client, call: Callable[..., Any], READ, PLAN, ToolError) -> None:
    @mcp.tool(annotations=READ)
    def studio_wait(what: Literal["job", "simulation", "test", "task", "approval"],
                    id: Annotated[str | None, Field(max_length=80)] = None,
                    timeout_s: Annotated[float, Field(ge=0, le=600)] = 120.0) -> dict:
        """Use it instead of calling studio_status again and again: waits until the thing ends and answers once.
        what: 'job' (the loaded program's air or real cut, or a resume), 'simulation' (id from studio_simulate_job),
        'test' (a Learn test run: id its task, else every one running, or a measurement suite), 'task' (solve,
        optimize, emit; id), 'approval' (id: until the person decided and it ran or failed). It also answers early
        when the run waits for the person (an M0 pause, the router prompt, a feed hold, a reading): `waiting` says
        for what. timed_out true means it is still going. Read-only."""
        end = time.monotonic() + float(timeout_s)
        while True:
            left = max(0.0, end - time.monotonic())
            q: dict = {"for": what, "timeout_s": f"{min(left, HTTP_WAIT_S):.1f}"}
            if id:
                q["id"] = id
            out = call(client.get, "/api/agent/wait", timeout=min(left, HTTP_WAIT_S) + 15, **q)
            if not out.get("timed_out") or end - time.monotonic() <= 0.05:
                return out

    @mcp.tool(annotations=PLAN)
    def studio_part_import(path: Annotated[str | None, Field(max_length=1000)] = None,
                           name: Annotated[str | None, Field(min_length=5, max_length=200)] = None,
                           data_b64: str | None = None,
                           job: Annotated[str | None, Field(pattern=S.DOC_NAME)] = None,
                           thickness_mm: Annotated[float | None, Field(ge=0.5, le=100)] = None,
                           units: Literal["mm", "in"] | None = None,
                           material: S.DraftMaterial | None = None, new: bool = False, artwork: bool = False,
                           base_rev: Annotated[int | None, Field(ge=0)] = None) -> dict:
        """Use it to bring in a part drawn as an SVG or DXF drawing, or an STL mesh (the Part step's Choose a file):
        path is the file on this computer, its full path (use this whenever the person names a file); else name (its
        extension says the format) and data_b64 (base64). A drawing has no thickness, so
        give thickness_mm (the plate it is cut from), as the Part step asks. An STL has no units: it is read as mm,
        and when every side is under an inch the answer has units_question; import it again with units='in' if it
        was drawn in inches. A DXF that does not say its units has units_question too: ask the person.
        artwork=true for lettering, a logo or a sign with no plate edge drawn: every shape is V-carved, openings kept,
        into a board around it; when shapes fall outside the biggest one, artwork_question says so. The open OtterCNC window reads the file with the Part step's own readers. With job,
        the result becomes that job's part through the route the Part step uses (new=true starts that job, as +
        does; material sets the stock), replacing the part: a planned part's plan goes stale. Without job, returns
        the draft and notes for studio_draft_part. No motion. STEP files: studio_step_import."""
        try:
            name, data_b64 = F.b64(path, data_b64, name, F.DRAWINGS)
        except F.FileError as exc:
            raise ToolError(str(exc)) from None
        body: dict = {"name": name, "data_b64": data_b64}
        if thickness_mm is not None:
            body["thickness_mm"] = thickness_mm
        if units is not None:
            body["units"] = units
        if artwork:
            body["artwork"] = True
        got = call(client.post, "/api/page/import", body, timeout=45)
        if not job:
            return got
        draft = {**got["draft"], **({"material": material} if material else {})}
        req: dict = {"draft": draft}
        if base_rev is not None:
            req["base_rev"] = base_rev
        if new:
            req["new"] = True
        saved = call(client.post, f"/api/jobs/{job}/draft", req)
        return {"imported": name, "format": got.get("format"), "notes": got.get("notes") or [],
                **({"units_question": got["units_question"]} if got.get("units_question") else {}),
                **({"artwork_question": got["artwork_question"]} if got.get("artwork_question") else {}),
                "job": job, **{k: saved.get(k) for k in ("rev", "features", "setups", "stale") if k in saved}}

    @mcp.tool(annotations=READ)
    def studio_haas(action: Literal["status", "control", "preview"],
                    machine_id: Annotated[str | None, Field(pattern=MACHINE_ID)] = None,
                    job: Annotated[str | None, Field(pattern=S.DOC_NAME)] = None,
                    setup: Annotated[str | None, Field(max_length=80)] = None,
                    job_id: Annotated[str | None, Field(max_length=200)] = None,
                    params: dict[str, Any] | None = None) -> dict:
        """Use it for a Haas (OtterCNC reads it and writes its programs; it never moves it). 'status': connected,
        the last reading (mode, program, spindle, position), the save folder and the next program number.
        'control': what the control reports, as Control shows it: the tool table (T numbers, lengths, diameters),
        work offsets, travel and limits. 'preview': the Haas program for a job's written setup (job and setup, or
        job_id), not saved, with each tool's T number and speed; params {number?, units?, work_offset?, tool_map
        {plan tool: T}, rpm {plan tool: rpm}, coolant?} as the Cut page's fields. When a speed or T number must be
        chosen it says which. To save it for the control, ask with studio_request_change(action='haas.save', the
        same fields plus folder). Edit what a tool is (kind, point angle, material) with
        studio_tool_library(machine_id=...). Read-only."""
        if not machine_id:
            st = call(client.get, "/api/studio/settings")
            machine_id = (st or {}).get("default_machine")
            if not machine_id:
                raise ToolError("no machine: pass machine_id (studio_machines lists them)")
        if action == "status":
            return call(client.get, f"/api/haas/{machine_id}/status")
        if action == "control":
            return call(client.get, f"/api/haas/{machine_id}/control")
        jid = job_id or _job_program(client, call, job, setup, ToolError)
        b = {**(params or {}), "job_id": jid}
        out = call(client.post, f"/api/haas/{machine_id}/preview", b)
        return {**out, "job_id": jid}


def _job_program(client, call, job: str | None, setup: str | None, ToolError) -> str:
    """The written program of a job's setup (what the Haas Cut page saves), or why there is none."""
    from studioapi import setupview as SV
    if not job:
        raise ToolError("give job (and setup for a later one) or job_id")
    doc = call(client.get, f"/api/cam/docs/{job}")["doc"]
    try:
        _i, s0 = SV.pick(doc, setup)
    except KeyError as exc:
        raise ToolError(str(exc).strip("'\"")) from None
    jid = ((SV.job_state(doc, s0.get("id")).get("setup") or {}).get("job_id"))
    if not jid:
        raise ToolError(f"setup {s0.get('id')} has no program written yet: studio_write_program first")
    return jid
