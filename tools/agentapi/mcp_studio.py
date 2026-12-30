"""MCP tools for what the Studio page does that an agent may also do (audit 2 C12, A5): import a
G-code file (preview the transform; the import stays unreviewed until a person approves it in
Studio), STEP -> draft, record a measured part, a machine's page and profile file, plan an MDI
line. Adding or importing machines and approving G-code stay with the person (403 for agents)."""
from __future__ import annotations

from typing import Annotated, Any, Callable

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from . import files as F

MACHINE_ID = r"^[a-z0-9][a-z0-9-]{0,63}$"


def register(mcp, client, call: Callable[..., Any], READ, PLAN) -> None:
    @mcp.tool(annotations=PLAN)
    def studio_gcode_import(path: Annotated[str | None, Field(max_length=1000)] = None,
                            name: Annotated[str | None, Field(max_length=200)] = None, text: str | None = None,
                            preview: bool = True) -> dict:
        """Use it to bring in G-code made by other CAM software. path: the file on this computer, its full path;
        else name and text. preview=true (default) shows what the transform
        rewrites for this machine line by line (spindle M3/M4/S and M5 become pauses to set the router
        by hand, T/M6 become 'change to tool N' pauses, G20 becomes mm, G28/G30 become a safe-Z retract
        and G53 move, refused unless homed), what it refuses (G10, G92, $ settings) and whether the
        runner can run it. preview=false saves it as a program: a file with rewrites needs the person's
        approval in OtterCNC first (refused here, with the preview); a file with none is saved
        unreviewed and may only air cut until the person reviews it. No motion. OtterCNC cannot tell
        which tool such a file expects or whether Z zero was set with it."""
        if bool(path) == bool(text):
            raise ToolError("give path (the file on this computer) or name and text")
        if path:
            try:
                got, raw = F.read(path, F.GCODE)
            except F.FileError as exc:
                raise ToolError(str(exc)) from None
            name, text = name or got, raw.decode("utf-8", errors="replace")
        elif not name:
            raise ToolError("name: the file's name, with text")
        route = "/api/studio/gcode/preview" if preview else "/api/studio/gcode"
        return call(client.post, route, {"name": name, "text": text})

    @mcp.tool(annotations=PLAN)
    def studio_step_import(path: Annotated[str | None, Field(max_length=1000)] = None,
                           name: Annotated[str | None, Field(max_length=200)] = None,
                           data_b64: str | None = None) -> dict:
        """Use it to start a job from a STEP model. path: the file on this computer, its full path (use this whenever
        the person names a file; never open the STEP file yourself). Else name and data_b64 (base64). Returns a 2.5D draft (outline, holes, pockets with
        depths; what is not 2.5D is listed as skipped). Pass the draft to studio_draft_part with a job
        name and a material. No motion."""
        try:
            name, data_b64 = F.b64(path, data_b64, name, F.STEP)
        except F.FileError as exc:
            raise ToolError(str(exc)) from None
        return call(client.post, "/api/studio/import/step", {"name": name, "data_b64": data_b64}, timeout=150)

    @mcp.tool(annotations=PLAN)
    def studio_part_check(machine_id: Annotated[str, Field(pattern=MACHINE_ID)], features: list[dict],
                          job: str = "", title: str = "") -> dict:
        """Use it after a real cut, when the person has measured the part: records the measured features [{feature,
        what, nominal_mm, tolerance_mm, predicted_error_mm, measured_mm, error_mm, ok}] (measured_mm
        required) in the machine's history as evidence next to the plan's prediction. Only numbers the
        person measured: a made-up number teaches the next plan the wrong thing. No profile value
        changes. No motion."""
        return call(client.post, f"/api/studio/machines/{machine_id}/check",
                    {"job": job, "title": title, "features": features})

    @mcp.tool(annotations=READ)
    def studio_machine_page(machine_id: Annotated[str, Field(pattern=MACHINE_ID)], export: bool = False) -> dict:
        """Use it to read a machine's page: every profile value with confidence, source and age, the most valuable
        next Learn tests for the user's goals, recent history, and its configuration (size, spindle,
        add-ons). export=true returns the open profile file instead. Adding, importing and removing
        machines are the person's. Read-only."""
        return call(client.get, f"/api/studio/machines/{machine_id}/{'export' if export else 'page'}")

    @mcp.tool(annotations=PLAN)
    def studio_mdi(line: Annotated[str, Field(max_length=120)], modal: dict | None = None) -> dict:
        """Use it to plan ONE G-code line typed as MDI (G0/G1 moves, G4 dwell, G90/G91, G53, F), never sent as
        typed. Returns {plan (with plan_id) or null, modal (pass it back next time), note} or why it is
        refused. Running a planned line is a move: studio_request_motion with the person's approval.
        Nothing moves."""
        return call(client.post, "/api/mdi/plan", {"line": line, "modal": modal})
