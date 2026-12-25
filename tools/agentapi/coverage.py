"""What a person can do in OtterCNC, and the MCP tool an assistant does it with.

Every human-facing control and flow, from the two lists that name them: the commands the page
registers (ids studio.<ws>.<verb>, studio/js: menus, palette, keys and ribbons run them) and the
steps of the user guide (studio/qa/manual/s1..s9: every button the guide shows a person). Each
row maps to the tools that do it, or records why an assistant does not (`exempt`: the person's on
purpose) or cannot yet (`gap`). test_agent_coverage.py fails when the page or the guide gains a
control with no row here, or a row names a tool the MCP server does not have.

`added`: the row needed a tool, an action or a parameter that this audit added (2026-12-24); the
others were already reachable. docs/agent/coverage.md is rendered from this table:

    uv run python -m agentapi.coverage > ../docs/agent/coverage.md
"""
from __future__ import annotations

from dataclasses import dataclass

# the MCP tools that existed before the audit (2026-12-24): coverage "before" counts rows reachable with these
BEFORE_TOOLS = frozenset("""
studio_status studio_machines studio_machine_model studio_capabilities studio_positions studio_fixtures
studio_set_work_zero studio_jobs studio_load_job studio_set_air_offset studio_job_check studio_job_path
studio_demos studio_plan_move studio_plan_demo studio_simulate_job studio_simulation studio_request_motion
studio_approval_status studio_list_approvals studio_hold studio_stop studio_camera_snapshot studio_sound
studio_sessions studio_session_events studio_recordings studio_tools studio_cam_docs studio_cam_doc_get
studio_cam_doc_put studio_guide_post studio_guide_read studio_draft_part studio_edit_feature studio_tool_library
studio_materials studio_gcode_import studio_step_import studio_part_check studio_machine_page studio_mdi
studio_intent_optimize studio_intent_solve studio_intent_emit studio_intent_task studio_learn_state
studio_learn_session studio_setup_status studio_setup_act studio_setup_help_requests
""".split())

NAV = "page navigation or display only: nothing on the server changes, and an assistant calls the tools directly"
CONSENT = "the person's own consent or pairing: an assistant cannot consent for them or pair itself"
ADD_MACHINE = ("adding, importing or removing a machine is the person's (403): it decides the travel limits and "
               "safety rules OtterCNC enforces; the assistant can help on the setup pages with studio_setup_act")
STOP_WORDS = "what happened at a stop is the person's to say (the server refuses an assistant, 403)"
REARM = "re-arming after a trip is a person's call at the machine (human-only route)"
HOLD_JOG = "hold-to-jog needs a held button: an assistant asks for one step at a time (jog) instead"
RESUME_AT = ("resuming at a line after a stop needs the person's tick that the tool and stock were not touched; "
             "the approval card has no such tick yet, so job.run does not take from_line / after_stop. The "
             "assistant tells the person to press Resume on the Cut page")
IMPORT_2D = ("SVG, DXF and STL are read in the browser (studio/js/ws/importers.js) and the server has no reader: "
             "an assistant drafts the geometry with studio_draft_part or imports STEP. A server copy would be a "
             "second implementation")
HAAS = ("the Haas routes (/api/haas/*: read its control, write and save its program) have no assistant tools yet; "
        "OtterCNC never moves a Haas, so nothing here is a motion gap")
PREVIEW = ("playing the path preview is the person watching it: the assistant's own check is studio_simulate_job "
           "and studio_job_path, and the approval card draws the path for the person")
TICK = "the router-on, stock-clamped tick is the person's, on the approval card of the real cut"
FINISHED = "'Finished: the part is off the machine' is the person saying a physical fact"
EQUIP = "the gauges and probes the person owns are their answers; Learn tests rely on them being true"


@dataclass(frozen=True)
class Row:
    id: str
    where: str
    control: str
    tools: tuple[str, ...] = ()
    added: bool = False
    exempt: str = ""   # the person's on purpose
    gap: str = ""      # not reachable yet, and why
    note: str = ""


def R(id_, where, control, *tools, added=False, exempt="", gap="", note=""):
    return Row(id_, where, control, tuple(tools), added, exempt, gap, note)


SETUP = ("studio_setup_status", "studio_setup_act")
ROWS: tuple[Row, ...] = (
    # ------------------------------------------------------------ commands (studio/js core/commands.js registry)
    R("studio.control.connect", "Control", "Connect / Disconnect", "studio_connect", added=True,
      note="connect only; disconnecting is the person's (it drops the machine; connecting again resets the board)"),
    R("studio.control.home", "Control", "Home", "studio_request_motion", "studio_preview_action"),
    R("studio.control.unlock", "Control", "Unlock ($X)", "studio_request_motion"),
    R("studio.control.rearm", "Control", "Re-arm after a STOP", exempt=REARM),
    R("studio.control.zeroxy", "Control", "Zero XY here", "studio_set_work_zero"),
    R("studio.control.zeroz", "Control", "Zero Z here", "studio_set_work_zero"),
    R("studio.control.zerobelow", "Control", "Zero Z on paper or a shim", "studio_set_work_zero",
      note="pass mpos with Z = the tip's MPos Z minus the shim"),
    R("studio.control.restorezero", "Control", "Restore last work zero", "studio_request_change", added=True),
    R("studio.control.savepos", "Control", "Save position here", "studio_positions_edit", added=True),
    R("studio.control.goto", "Control", "Go to", "studio_plan_move", "studio_request_motion"),
    R("studio.control.gcode", "Control", "Run a G-code file", "studio_gcode_import", "studio_load_job"),
    R("studio.control.resume", "Control", "Resume the G-code file at line", gap=RESUME_AT),
    R("studio.control.follow", "Control", "Follow machine (3D view)", exempt=NAV),
    R("studio.control.jog.*", "Control", "Jog X/Y/Z one step", "studio_request_motion"),
    R("studio.control.abort", "Control", "Abort job (= STOP)", "studio_stop"),
    R("studio.machine.stop", "Title bar", "STOP", "studio_stop"),
    R("studio.edit.undo", "Menu", "Undo", exempt="the page's own edit history: an assistant edits with base_rev and studio_cam_doc_put restores a version it read"),
    R("studio.edit.redo", "Menu", "Redo", exempt="the page's own edit history (as Undo)"),
    R("studio.file.new", "Menu", "New job", "studio_draft_part", added=True, note="draft with new=true"),
    R("studio.file.open", "Menu", "Open job / document", "studio_cam_docs", "studio_cam_doc_get"),
    R("studio.file.save", "Menu", "Save job", exempt="every assistant edit is saved by the tool that makes it"),
    R("studio.file.close", "Menu", "Close tab", exempt=NAV),
    R("studio.tab.control", "Menu", "Go to Control", exempt=NAV),
    R("studio.tab.machines", "Menu", "Go to Machines", exempt=NAV),
    R("studio.view.browser", "Menu", "Toggle left panel", exempt=NAV),
    R("studio.view.inspector", "Menu", "Toggle right panel", exempt=NAV),
    R("studio.view.dock", "Menu", "Toggle bottom panel", exempt=NAV),
    R("studio.view.fit", "Menu", "Fit view", exempt=NAV),
    R("studio.view.*", "Menu", "View top, front, right, back, left, bottom, iso", exempt=NAV),
    R("studio.view.home", "Menu", "Home view", exempt=NAV),
    R("studio.view.theme", "Menu", "Light / dark theme", exempt=NAV),
    R("studio.view.units", "Menu", "Units mm / in", exempt=NAV + "; every tool takes and returns mm"),
    R("studio.view.settings", "Menu", "Settings", exempt=NAV),
    R("studio.view.palette", "Menu", "Command palette", exempt=NAV),
    R("studio.help.shortcuts", "Menu", "Keyboard shortcuts", exempt=NAV),
    R("studio.help.firstrun", "Menu", "First-time setup", *SETUP, note="the person opens it; the assistant helps on its pages"),
    R("studio.help.assistant", "Menu", "AI assistant settings", exempt=CONSENT),
    R("studio.machines.next", "Machines", "Run the next test in the plan", "studio_machine_page", "studio_learn_session"),
    R("studio.machines.add", "Machines", "Add a machine", *SETUP, exempt=ADD_MACHINE),
    R("studio.machines.import", "Machines", "Import a machine profile file", exempt=ADD_MACHINE),
    R("studio.machines.importurl", "Machines", "Import a machine profile from a URL", exempt=ADD_MACHINE),
    R("studio.machines.export", "Machines", "Export this machine's profile", "studio_machine_page"),
    R("studio.machines.library", "Machines", "Machine presets", exempt=ADD_MACHINE),
    R("studio.machines.tools", "Machines", "Tool library", "studio_tool_library"),
    R("studio.machines.bundle", "Machines", "Export every machine and the tool library", exempt="a file the person carries to another computer; studio_machine_page(export) gives one profile"),
    R("studio.learn.abort", "Machines", "Abort this Learn session", "studio_learn_session"),
    # ------------------------------------------------------------ s1 first run
    R("fr-welcome", "1 First run", "The setup assistant starts", *SETUP),
    R("fr-units", "1 First run", "Choose units", *SETUP),
    R("fr-machine", "1 First run", "Choose your machine", *SETUP),
    R("fr-connect", "1 First run", "How OtterCNC reaches the machine", *SETUP),
    R("fr-link", "1 First run", "It connects", *SETUP),
    R("fr-shop", "1 First run", "Cutters and gauges you have", *SETUP),
    R("fr-material", "1 First run", "Material you cut most", *SETUP),
    R("fr-assistant", "1 First run", "Use your own AI assistant", exempt=CONSENT),
    R("fr-data", "1 First run", "Share anonymous measurements", exempt=CONSENT),
    R("fr-done", "1 First run", "Get started", *SETUP),
    R("fr-landing", "1 First run", "Control with the machine connected", "studio_status", "studio_next_step"),
    # ------------------------------------------------------------ s2 machine
    R("cx-disconnect", "2 Machine", "Disconnect", exempt="disconnecting lets go of the machine mid-anything; the person's"),
    R("cx-connect", "2 Machine", "Connect", "studio_connect", added=True),
    R("am-open", "2 Machine", "Add a machine", *SETUP, exempt=ADD_MACHINE),
    R("am-machine", "2 Machine", "Choose the machine", *SETUP, exempt=ADD_MACHINE),
    R("am-connect", "2 Machine", "Not connected yet", *SETUP, exempt=ADD_MACHINE),
    R("am-done", "2 Machine", "Done", *SETUP, exempt=ADD_MACHINE),
    R("am-list", "2 Machine", "The machine list", "studio_machines", "studio_machine_page"),
    R("am-switch", "2 Machine", "Which machine Control drives", exempt="the person chooses which machine the app drives (person-only route)"),
    R("mp-plan", "2 Machine", "The machine's plan of tests; Start", "studio_machine_page", "studio_learn_session"),
    R("mp-page", "2 Machine", "The machine's page", "studio_machine_page"),
    R("mp-more", "2 Machine", "Export the profile, remove the machine", "studio_machine_page", note="remove: " + ADD_MACHINE),
    R("mp-cando", "2 Machine", "What it can do now", "studio_machine_page"),
    R("mp-values", "2 Machine", "All values", "studio_machine_page", "studio_learn_state"),
    R("mp-history", "2 Machine", "History", "studio_machine_page"),
    R("mp-alltests", "2 Machine", "All tests", "studio_learn_state"),
    R("mp-getmore", "2 Machine", "Get more from this machine", "studio_get_more", added=True),
    R("gm-intro", "2 Machine", "Get more: Start", "studio_get_more", added=True),
    R("gm-item", "2 Machine", "Get more: each setting", "studio_get_more", added=True,
      note="changing a controller setting is done at the machine by the person"),
    R("eq-open", "2 Machine", "Equipment on hand", "studio_tool_library", exempt=EQUIP, note="cutters: shelf; gauges: the person's"),
    R("eq-tiles", "2 Machine", "Add or take away a cutter", "studio_tool_library", added=True, note="action shelf"),
    R("tl-open", "2 Machine", "Tool library", "studio_tool_library", "studio_tools"),
    R("tl-known", "2 Machine", "I have this one", "studio_tool_library"),
    R("tl-edit", "2 Machine", "Edit a cutter", "studio_tool_library"),
    R("tl-measure", "2 Machine", "Record what was measured", "studio_tool_library"),
    R("tl-add", "2 Machine", "Add a tool", "studio_tool_library"),
    R("tl-addform", "2 Machine", "Add to the library", "studio_tool_library"),
    R("ex-bundle", "2 Machine", "Export bundle", exempt="a file the person carries to another computer; studio_machine_page(export) gives one profile"),
    # ------------------------------------------------------------ s3 learn
    R("lt-machines", "3 Learn", "Open the machine's page", "studio_machine_page"),
    R("lt-all", "3 Learn", "All tests", "studio_learn_state"),
    R("lt-open-*", "3 Learn", "Open a test, walk its pages", "studio_learn_session", *SETUP,
      note="the person confirms equipment and physical steps, approves and starts the real run"),
    R("lt-*", "3 Learn", "A test's pages, and its readings pages", "studio_learn_session", *SETUP,
      note="the readings are the person's (403); the assistant reads the page and says what to type"),
    R("lt-back-*", "3 Learn", "Type the measured readings", exempt="measured readings are the person's (403)"),
    R("lt-probe", "3 Learn", "Tests that need a probe", "studio_learn_state"),
    # ------------------------------------------------------------ s4 parts
    R("pj-new", "4 Parts", "+ for a new job", "studio_draft_part", added=True, note="new=true"),
    R("pj-empty", "4 Parts", "Choose a file, or start from a plate", "studio_step_import", "studio_draft_part"),
    R("pj-tab", "4 Parts", "A job's tab; x closes it", exempt=NAV),
    R("pl-size", "4 Parts", "Plate width, depth, thickness", "studio_draft_part"),
    R("pl-make", "4 Parts", "Make the plate", "studio_draft_part"),
    R("pl-done", "4 Parts", "The plate and its features", "studio_cam_doc_get"),
    R("af-menu", "4 Parts", "Add a feature", "studio_edit_feature"),
    R("af-hole", "4 Parts", "A hole's place, diameter, depth", "studio_edit_feature"),
    R("af-matters", "4 Parts", "What matters: fit, tolerance, looks, nothing", "studio_edit_feature"),
    R("af-tol", "4 Parts", "The tolerance", "studio_edit_feature"),
    R("af-finish", "4 Parts", "Surface finish", "studio_edit_feature"),
    R("af-close", "4 Parts", "Close the feature; the bin removes it", "studio_edit_feature"),
    R("af-pocket", "4 Parts", "Add a pocket", "studio_edit_feature"),
    R("af-text", "4 Parts", "Text", "studio_edit_feature"),
    R("af-textdone", "4 Parts", "Text place, height, depth", "studio_edit_feature"),
    R("af-list", "4 Parts", "Edit a feature again", "studio_edit_feature", "studio_cam_doc_get"),
    R("af-material", "4 Parts", "Stock material", "studio_materials", "studio_draft_part"),
    R("im-svg", "4 Parts", "Import an SVG drawing", gap=IMPORT_2D),
    R("im-thick", "4 Parts", "A drawing's thickness", gap=IMPORT_2D),
    R("im-svg-done", "4 Parts", "The drawing as a part", gap=IMPORT_2D),
    R("im-dxf", "4 Parts", "Import a DXF drawing", gap=IMPORT_2D),
    R("im-stl", "4 Parts", "Import an STL model", gap=IMPORT_2D),
    R("im-step", "4 Parts", "Import a STEP model", "studio_step_import", "studio_draft_part"),
    R("im-replace", "4 Parts", "Replace the part", "studio_step_import", "studio_draft_part"),
    # ------------------------------------------------------------ s5 plan, set up, cut
    R("pn-part", "5 Cut", "Make a plate, Plan it", "studio_draft_part", "studio_plan_job", added=True),
    R("pn-bar", "5 Cut", "The Steps bar", "studio_next_step", added=True),
    R("pn-card", "5 Cut", "Suggestion cards", "studio_next_step", "studio_machine_page", added=True),
    R("pn-alts", "5 Cut", "Fastest, Balanced, Safest", "studio_plan_job", added=True),
    R("pn-words", "5 Cut", "The plan in words", "studio_plan_details", added=True),
    R("pn-details", "5 Cut", "Plan details, Watch the toolpath", "studio_plan_details", "studio_job_path", added=True),
    R("pn-search", "5 Cut", "How this plan was chosen", "studio_plan_details", added=True),
    R("pn-removal", "5 Cut", "Show stock removal", "studio_plan_details", added=True),
    R("pn-again", "5 Cut", "Plan again", "studio_plan_job", added=True),
    R("pn-setup", "5 Cut", "Set it up", "studio_next_step", "studio_write_program", added=True),
    R("su", "5 Cut", "The job setup pages (blank, holding, tool, homing, zero, job)", *SETUP, "studio_write_program",
      added=True, note="the person confirms the physical pages; the assistant writes and loads the program"),
    R("ct-screen", "5 Cut", "The Cut step: path, checks, next button", "studio_next_step", "studio_job_check"),
    R("ct-play", "5 Cut", "Play the path preview", "studio_simulate_job", "studio_job_path", note=PREVIEW),
    R("ct-air", "5 Cut", "Hold for air cut", "studio_request_motion", "studio_preview_action"),
    R("ct-airrun", "5 Cut", "Hold, Abort, feed override while it runs", "studio_hold", "studio_stop", "studio_request_motion",
      added=True, note="feed: action motion.feed"),
    R("ct-hold", "5 Cut", "Hold and go on", "studio_hold", "studio_request_motion", note="resume: action motion.resume"),
    R("ct-real", "5 Cut", "Router on, stock clamped; start the real cut", "studio_request_motion", "studio_preview_action",
      note=TICK),
    R("ct-stop", "5 Cut", "STOP", "studio_stop"),
    R("rc-card", "5 Cut", "The stop card", "studio_stops", added=True),
    R("rc-why", "5 Cut", "What happened (saved with the stop)", exempt=STOP_WORDS),
    R("rc-resume", "5 Cut", "Resume from the line it stopped on", gap=RESUME_AT),
    R("rc-router", "5 Cut", "It waits for the router: Continue", "studio_request_motion", note="action job.continue"),
    R("rc-lost", "5 Cut", "Position may be lost", "studio_stops", "studio_status"),
    R("rc-home", "5 Cut", "Home, as the card asks", "studio_request_motion"),
    R("rc-homeok", "5 Cut", "Path clear, hand near STOP, Home", "studio_request_motion", "studio_preview_action"),
    R("rc-zero", "5 Cut", "Restore Work Zero", "studio_request_change", added=True),
    R("rc-other", "5 Cut", "Resume at another line", gap=RESUME_AT),
    R("rc-again", "5 Cut", "Resume, Continue at the router", gap=RESUME_AT),
    R("ck-finish", "5 Cut", "Finished: the part is off the machine", exempt=FINISHED),
    R("ck-view", "5 Cut", "What Check measures", "studio_cam_doc_get", "studio_next_step"),
    R("ck-send", "5 Cut", "Send to the machine's profile", "studio_part_check"),
    # ------------------------------------------------------------ s6 control
    R("co-screen", "6 Control", "Control: machine, position, tools", "studio_status"),
    R("co-coords", "6 Control", "Work or machine coordinates shown", exempt=NAV),
    R("jg-cont", "6 Control", "Continuous jog (hold an arrow)", exempt=HOLD_JOG),
    R("jg-step", "6 Control", "Step jog", "studio_request_motion"),
    R("jg-goto", "6 Control", "Go to a position", "studio_plan_move", "studio_request_motion"),
    R("wz-set", "6 Control", "Zero XY here, Zero Z here", "studio_set_work_zero"),
    R("wz-done", "6 Control", "The zero on the stock", "studio_fixtures", "studio_status"),
    R("ko-open", "6 Control", "Keep-out zones: see, add, remove", "studio_machines", "studio_request_change", added=True,
      note="add and remove through an approval (keepout.set, keepout.remove)"),
    R("gc-open", "6 Control", "Run a G-code file", "studio_gcode_import", "studio_load_job"),
    R("gc-loaded", "6 Control", "The file checked; air and real cut", "studio_job_check", "studio_request_motion"),
    R("cn-console", "6 Control", "Console: what is sent, type a line", "studio_session_events", "studio_mdi",
      note="a typed line is planned by studio_mdi; running it is a move: pass its target to studio_request_motion"),
    R("cn-camera", "6 Control", "Camera", "studio_camera_snapshot"),
    R("st-stop", "6 Control", "STOP or Esc", "studio_stop"),
    R("st-rearm", "6 Control", "Re-arm", exempt=REARM),
    R("st-ready", "6 Control", "Ready again, or Home", "studio_next_step", "studio_status"),
    # ------------------------------------------------------------ s7 settings
    R("mn-open", "7 Settings", "The menu", exempt=NAV),
    R("se-open", "7 Settings", "Settings", exempt=NAV),
    R("se-view", "7 Settings", "What the 3D view draws", exempt=NAV),
    R("se-data", "7 Settings", "Sharing and the data notice", exempt=CONSENT),
    R("cp-open", "7 Settings", "Command palette", exempt=NAV),
    R("ks-open", "7 Settings", "Keyboard shortcuts", exempt=NAV),
    # ------------------------------------------------------------ s8 assistant
    R("ai-open", "8 Assistant", "Settings > AI assistant", exempt=CONSENT),
    R("ai-on", "8 Assistant", "Turn on", exempt=CONSENT),
    R("ai-desktop", "8 Assistant", "Add to Claude Desktop", exempt=CONSENT),
    R("ai-others", "8 Assistant", "The line for other assistants", exempt=CONSENT),
    R("ai-close", "8 Assistant", "Close", exempt=NAV),
    # ------------------------------------------------------------ s9 haas
    R("hz-units", "9 Haas", "First run: Inches", *SETUP),
    R("hz-machine", "9 Haas", "Haas VF-2", *SETUP),
    R("hz-connect", "9 Haas", "A Haas on the network", *SETUP),
    R("hz-address", "9 Haas", "The control's IP address", *SETUP),
    R("hz-shop", "9 Haas", "Gauges and probes", *SETUP),
    R("hz-done", "9 Haas", "Get started", *SETUP),
    R("hz-control", "9 Haas", "Control shows what the Haas reports", gap=HAAS),
    R("hz-lib", "9 Haas", "The control's tool table", gap=HAAS + "; studio_tool_library has no machine= yet"),
    R("hz-t7", "9 Haas", "Set T7 as a spot drill", gap=HAAS),
    R("hz-t8", "9 Haas", "Set T8 as a twist drill", gap=HAAS),
    R("hz-new", "9 Haas", "New job from a STEP model", "studio_step_import", "studio_draft_part"),
    R("hz-part", "9 Haas", "The bracket as one setup", "studio_cam_doc_get"),
    R("hz-hole", "9 Haas", "Each hole to a tolerance", "studio_edit_feature"),
    R("hz-ask", "9 Haas", "Plan it", "studio_plan_job", added=True,
      note="a part with more than one setup or soft jaws is planned on the page (studio_plan_job plans setup 1)"),
    R("hz-hold", "9 Haas", "How to hold it", "studio_edit_feature", added=True, note="op outline"),
    R("hz-plan", "9 Haas", "Soft jaws and setup 2 planned", gap=HAAS + "; later setups are planned on the page"),
    R("hz-drill", "9 Haas", "Spot then peck drill", "studio_plan_details", added=True),
    R("hz-setup", "9 Haas", "Set it up", gap=HAAS),
    R("hzs", "9 Haas", "The Haas setup pages", *SETUP),
    R("hz-folder", "9 Haas", "Folder, program number, units, work offset", gap=HAAS),
    R("hz-tools", "9 Haas", "Tool rows; Save for the machine", gap=HAAS),
    R("hz-saved", "9 Haas", "Saved as an O number", gap=HAAS),
    R("hz-next", "9 Haas", "The soft jaws and setup 2", gap=HAAS),
)

BY_ID = {r.id: r for r in ROWS}


def lookup(control_id: str) -> Row | None:
    """The row for a command or guide step id; '*' rows match by prefix (lt-open-<test>)."""
    if control_id in BY_ID:
        return BY_ID[control_id]
    for r in ROWS:
        if r.id.endswith("*") and control_id.startswith(r.id[:-1]):
            return r
    return None


def status(r: Row) -> str:
    if r.gap:
        return "gap"
    if r.exempt and not r.tools:
        return "exempt"
    return "tool"


def counts() -> dict:
    tool_rows = [r for r in ROWS if status(r) == "tool" or (r.exempt and r.tools)]
    before = [r for r in tool_rows if not r.added and set(r.tools) & BEFORE_TOOLS]
    return {"rows": len(ROWS), "with_tool_after": len(tool_rows), "with_tool_before": len(before),
            "exempt": sum(1 for r in ROWS if status(r) == "exempt"), "gap": sum(1 for r in ROWS if r.gap),
            "added": sum(1 for r in ROWS if r.added)}


def render() -> str:
    c = counts()
    out = ["# What a person does in OtterCNC, and the assistant's tool for it", "",
           "Rendered from tools/agentapi/coverage.py (`uv run python -m agentapi.coverage`); "
           "tools/test_agent_coverage.py fails when the page registers a command, or the user guide "
           "shows a step, that has no row here. Rows come from the page's command registry (ids "
           "`studio.*`) and the guide's steps (studio/qa/manual s1 to s9).", "",
           f"{c['rows']} controls. Reachable by an assistant: {c['with_tool_before']} before this audit, "
           f"{c['with_tool_after']} after ({c['added']} rows needed a new tool, action or parameter). "
           f"The person's on purpose: {c['exempt']}. Not reachable yet: {c['gap']}.", "",
           "| Control | Where | Id | Tools | Status | Why / note |", "|---|---|---|---|---|---|"]
    for r in ROWS:
        st = status(r) + (" (added)" if r.added else "")
        why = r.gap or r.exempt
        if r.note:
            why = f"{why}. {r.note}" if why else r.note
        tools = ", ".join(f"`{t}`" for t in r.tools) or "-"
        out.append(f"| {r.control} | {r.where} | `{r.id}` | {tools} | {st} | {why} |")
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    print(render(), end="")
