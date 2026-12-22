"""MCP tools for what the Studio page does that an agent may also do (audit 2 C12, A5): import a
G-code file (preview the transform; the import stays unreviewed until a person approves it in
Studio), STEP -> draft, record a measured part, a machine's page and profile file, plan an MDI
line. Adding or importing machines and approving G-code stay with the person (403 for agents)."""
from __future__ import annotations

from typing import Annotated, Any, Callable

from pydantic import Field

MACHINE_ID = r"^[a-z0-9][a-z0-9-]{0,63}$"


def register(mcp, client, call: Callable[..., Any], READ, PLAN) -> None:
    @mcp.tool(annotations=PLAN)
    def studio_gcode_import(name: Annotated[str, Field(max_length=200)], text: str, preview: bool = True) -> dict:
        """Imported CAM G-code. preview=true (default): what the transform rewrites for this machine,
        line by line (spindle M3/M4/S and M5 -> pauses to set the router by hand, T/M6 -> 'change to
        tool N' pauses, G20 -> mm, G28/G30 -> safe-Z retract + G53 move, refused unless homed), what it
        refuses (G10, G92, $ settings), and whether the runner can run it. preview=false saves it as a
        job: a file with rewrites needs a PERSON's approval in OtterCNC first (refused here, with the
        preview); a file with none is saved unreviewed (air cut only until a person reviews it). No motion."""
        path = "/api/studio/gcode/preview" if preview else "/api/studio/gcode"
        return call(client.post, path, {"name": name, "text": text})

    @mcp.tool(annotations=PLAN)
    def studio_step_import(name: Annotated[str, Field(max_length=200)], data_b64: str) -> dict:
        """A STEP file (base64) -> a 2.5D draft (outline, holes, pockets with depths; what does not fit
        2.5D is listed as skipped). Pass the draft to studio_draft_part. No motion."""
        return call(client.post, "/api/studio/import/step", {"name": name, "data_b64": data_b64})

    @mcp.tool(annotations=PLAN)
    def studio_part_check(machine_id: Annotated[str, Field(pattern=MACHINE_ID)], features: list[dict],
                          job: str = "", title: str = "") -> dict:
        """Record a measured part on a machine: features [{feature, what, nominal_mm, tolerance_mm,
        predicted_error_mm, measured_mm, error_mm, ok}] (measured_mm required). Written to the machine's
        history as evidence; no profile value changes. No motion."""
        return call(client.post, f"/api/studio/machines/{machine_id}/check",
                    {"job": job, "title": title, "features": features})

    @mcp.tool(annotations=READ)
    def studio_machine_page(machine_id: Annotated[str, Field(pattern=MACHINE_ID)], export: bool = False) -> dict:
        """A machine's page: every profile value with confidence, source and age, the most valuable next
        Learn tests for the user's goals, and recent history. export=true: the open profile file instead.
        Adding or importing machines is a person's, in OtterCNC. Read-only."""
        return call(client.get, f"/api/studio/machines/{machine_id}/{'export' if export else 'page'}")

    @mcp.tool(annotations=PLAN)
    def studio_mdi(line: Annotated[str, Field(max_length=120)], modal: dict | None = None) -> dict:
        """Plan ONE G-code line typed as MDI (G0/G1 moves, G4 dwell, G90/G91, G53, F): never sent as typed.
        Returns {plan (with plan_id) | null, modal (pass it back next time), note} or the reason it is
        refused. Running a plan is studio_request_motion with a person's approval."""
        return call(client.post, "/api/mdi/plan", {"line": line, "modal": modal})
