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
RESUME_TICK = ("the person's ticks stay theirs: a real-cut resume carries two on its card (router on, tool and stock "
               "untouched since the stop), and approve refuses without both")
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
    R("studio.control.resume", "Control", "Resume the G-code file at line", "studio_request_motion", "studio_preview_action",
      added=True, note="action job.resume {from_line, mode, after_stop: false}. " + RESUME_TICK),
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
    R("studio.help.report", "Menu", "Report a problem", exempt=CONSENT),
    R("studio.help.assistant", "Menu", "AI assistant settings", exempt=CONSENT),
    R("studio.machines.next", "Machines", "Run the next test in the plan", "studio_machine_page", "studio_learn_session"),
    R("studio.machines.add", "Machines", "Add a machine", *SETUP, exempt=ADD_MACHINE),
    R("studio.machines.import", "Machines", "Import a machine profile file", exempt=ADD_MACHINE),
    R("studio.machines.importurl", "Machines", "Import a machine profile from a URL", exempt=ADD_MACHINE),
    R("studio.machines.export", "Machines", "Export this machine's profile", "studio_machine_page"),
    R("studio.machines.library", "Machines", "Machine presets", exempt=ADD_MACHINE),
    R("studio.machines.tools", "Machines", "Tools and gauges", "studio_tool_library"),
    R("studio.machines.bundle", "Machines", "Export every machine and your tools", exempt="a file the person carries to another computer; studio_machine_page(export) gives one profile"),
    R("studio.learn.abort", "Machines", "Abort this Learn session", "studio_learn_session"),
    # ------------------------------------------------------------ s1 first run
    R("fr-welcome", "1 First run", "The setup assistant starts", *SETUP),
    R("fr-units", "1 First run", "Choose units", *SETUP),
    R("fr-machine", "1 First run", "Choose your machine", *SETUP),
    R("fr-size", "1 First run", "Choose its size", *SETUP),
    R("fr-spindle", "1 First run", "Choose its spindle", *SETUP),
    R("fr-addons", "1 First run", "Choose what else is fitted", *SETUP),
    R("fr-connect", "1 First run", "How OtterCNC reaches the machine", *SETUP),
    R("fr-link", "1 First run", "It connects", *SETUP),
    R("fr-cutters", "1 First run", "Cutters you have", *SETUP),
    R("fr-shop", "1 First run", "Gauges you have", *SETUP),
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
    R("am-config", "2 Machine", "Choose its size, spindle and add-ons", *SETUP, exempt=ADD_MACHINE),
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
    R("eq-tiles", "2 Machine", "Add or take away a gauge", exempt=EQUIP),
    R("tl-open", "2 Machine", "Tools and gauges", "studio_tool_library", "studio_tools"),
    R("tl-page", "2 Machine", "See every cutter", "studio_tool_library"),
    R("tl-known", "2 Machine", "Add a cutter: one of these", "studio_tool_library"),
    R("tl-edit", "2 Machine", "Edit a cutter, record what was measured", "studio_tool_library"),
    R("tl-add", "2 Machine", "Add a cutter", "studio_tool_library"),
    R("tl-kind", "2 Machine", "Add a cutter: its kind", "studio_tool_library"),
    R("tl-size", "2 Machine", "Add a cutter: its diameter", "studio_tool_library"),
    R("tl-flutes", "2 Machine", "Add a cutter: its flutes", "studio_tool_library"),
    R("tl-length", "2 Machine", "Add a cutter: its cutting length", "studio_tool_library"),
    R("tl-made", "2 Machine", "Add a cutter: what it is made of", "studio_tool_library"),
    R("tl-review", "2 Machine", "Add a cutter: Add it", "studio_tool_library"),
    R("ex-bundle", "2 Machine", "Export bundle", exempt="a file the person carries to another computer; studio_machine_page(export) gives one profile"),
    # ------------------------------------------------------------ s3 learn
    R("lt-machines", "3 Learn", "Open the machine's page", "studio_machine_page"),
    R("lt-all", "3 Learn", "All tests", "studio_learn_state"),
    R("lt-open-*", "3 Learn", "Open a test, walk its pages", "studio_learn_session", *SETUP,
      note="the person confirms equipment and physical steps, approves and starts the real run"),
    R("lt-*", "3 Learn", "A test's pages, and its readings pages", "studio_learn_session", *SETUP,
      note="the readings are the person's (403); the assistant reads the page and says what to type"),
    R("lt-back-*", "3 Learn", "Type the measured readings", exempt="measured readings are the person's (403)"),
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
    R("af-materials", "4 Parts", "Stock material", "studio_materials", "studio_draft_part"),
    R("im-svg", "4 Parts", "Import an SVG drawing", "studio_part_import", added=True,
      note="read by the open OtterCNC window with the Part step's own reader (agentapi/page_relay.py)"),
    R("im-thick", "4 Parts", "A drawing's thickness", "studio_part_import", added=True, note="thickness_mm"),
    R("im-svg-done", "4 Parts", "The drawing as a part", "studio_part_import", added=True, note="job= posts the draft"),
    R("im-dxf", "4 Parts", "Import a DXF drawing", "studio_part_import", added=True),
    R("im-stl", "4 Parts", "Import an STL model", "studio_part_import", added=True,
      note="units 'in' when the file was drawn in inches (the answer says when a part looks like it was)"),
    R("im-step", "4 Parts", "Import a STEP model", "studio_step_import", "studio_draft_part"),
    R("im-replace", "4 Parts", "Replace the part", "studio_step_import", "studio_draft_part"),
    # ------------------------------------------------------------ s5 plan, set up, cut
    R("pn-part", "5 Cut", "Make a plate, Plan it", "studio_draft_part", "studio_plan_job", added=True),
    R("pn-bar", "5 Cut", "The Steps bar", "studio_next_step", added=True),
    R("pn-card", "5 Cut", "Suggestion cards", "studio_next_step", "studio_machine_page", added=True),
    R("pn-alts", "5 Cut", "Fastest, Balanced, Safest", "studio_plan_job", added=True),
    R("pn-words", "5 Cut", "The plan in words", "studio_plan_details", added=True),
    R("pn-watch", "5 Cut", "Watch it cut", "studio_plan_details", "studio_job_path", added=True),
    R("pn-details", "5 Cut", "Plan details", "studio_plan_details", "studio_job_path", added=True),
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
    R("rc-resume", "5 Cut", "Resume from the line it stopped on", "studio_request_motion", "studio_next_step", "studio_wait",
      added=True, note="action job.resume. " + RESUME_TICK),
    R("rc-router", "5 Cut", "It waits for the router: Continue", "studio_request_motion", note="action job.continue"),
    R("rc-lost", "5 Cut", "Position may be lost", "studio_stops", "studio_status"),
    R("rc-home", "5 Cut", "Home, as the card asks", "studio_request_motion"),
    R("rc-homeok", "5 Cut", "Path clear, hand near STOP, Home", "studio_request_motion", "studio_preview_action"),
    R("rc-zero", "5 Cut", "Restore Work Zero", "studio_request_change", added=True),
    R("rc-other", "5 Cut", "Resume at another line", "studio_request_motion", added=True,
      note="action job.resume {from_line}"),
    R("rc-again", "5 Cut", "Resume, Continue at the router", "studio_request_motion", "studio_wait", added=True,
      note="job.resume, then job.continue once the person has the router on (studio_wait answers when the run waits). "
           + RESUME_TICK),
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
    R("gc-more", "6 Control", "More: path shown, air gap, compensation", "studio_set_air_offset", "studio_job_check"),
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
    R("ai-claude", "8 Assistant", "Install or Run Claude Code; Add to Claude Desktop", exempt=CONSENT),
    R("ai-others", "8 Assistant", "The line for other assistants", exempt=CONSENT),
    R("ai-terminal", "8 Assistant", "Open the Terminal panel", exempt="the person's own shell: an assistant runs in it and is never given it as a tool"),
    R("ai-follow", "8 Assistant", "Follow the assistant", exempt="the person's choice of what their screen shows while the assistant works"),
    R("ai-approve", "8 Assistant", "Hold to approve, or Deny", exempt="approving a motion request is the person's (an assistant cannot approve its own request)"),
    # ------------------------------------------------------------ s9 haas
    R("hz-units", "9 Haas", "First run: Inches", *SETUP),
    R("hz-machine", "9 Haas", "Haas VF", *SETUP),
    R("hz-model", "9 Haas", "VF-2, standard spindle, no add-ons", *SETUP),
    R("hz-connect", "9 Haas", "A Haas on the network", *SETUP),
    R("hz-address", "9 Haas", "The control's IP address", *SETUP),
    R("hz-shop", "9 Haas", "Gauges and probes", *SETUP),
    R("hz-done", "9 Haas", "Get started", *SETUP),
    R("hz-control", "9 Haas", "Control shows what the Haas reports", "studio_haas", added=True, note="action status, control"),
    R("hz-lib", "9 Haas", "The control's tool table", "studio_tool_library", added=True, note="machine_id"),
    R("hz-t7", "9 Haas", "Set T7 as a spot drill", "studio_tool_library", added=True, note="action edit, machine_id"),
    R("hz-t8", "9 Haas", "Set T8 as a twist drill", "studio_tool_library", added=True, note="action edit, machine_id"),
    R("hz-new", "9 Haas", "New job from a STEP model", "studio_step_import", "studio_draft_part"),
    R("hz-part", "9 Haas", "The bracket as one setup", "studio_cam_doc_get"),
    R("hz-hole", "9 Haas", "A hole read as an M6 clearance hole", "studio_cam_doc_get", "studio_edit_feature"),
    R("hz-ask", "9 Haas", "Plan it", "studio_plan_job", added=True,
      note="it first asks how a part cut out through is held (the answer: studio_edit_feature op outline)"),
    R("hz-hold", "9 Haas", "How to hold it", "studio_edit_feature", added=True, note="op outline"),
    R("hz-plan", "9 Haas", "Soft jaws and setup 2 planned", "studio_plan_job", added=True,
      note="setup= each later setup; the planner gets what the page's toJobSpec sends (studioapi/setupview.py)"),
    R("hz-drill", "9 Haas", "Spot then peck drill", "studio_plan_details", added=True),
    R("hz-speed", "9 Haas", "What set each spindle speed", "studio_plan_details"),
    R("hz-setup", "9 Haas", "Set it up", "studio_write_program", "studio_next_step", added=True,
      note="written, not loaded: OtterCNC never runs a Haas"),
    R("hzs", "9 Haas", "The Haas setup pages", *SETUP),
    R("hz-folder", "9 Haas", "Folder, program number, units, work offset", "studio_haas", "studio_request_change",
      added=True, note="studio_haas action preview; action haas.save {folder, number, units, work_offset}"),
    R("hz-tools", "9 Haas", "Tool rows; Save for the machine", "studio_haas", "studio_request_change", added=True,
      note="tool_map and rpm; saving is the person's approval (action haas.save)"),
    R("hz-saved", "9 Haas", "Saved as an O number", "studio_request_change", "studio_next_step", added=True,
      note="the job records the saved file, as the page does"),
    R("hz-real", "9 Haas", "Not calibrated: read the real control, then save again", "studio_haas", "studio_request_change",
      added=True, note="studio_haas preview's hold says why; the save card says it stops before its first move"),
    R("hz-next", "9 Haas", "Next: the soft jaws", "studio_next_step", "studio_plan_job", added=True,
      note="studio_next_step walks the setups in the strip's order"),
    R("hz-jaws", "9 Haas", "The soft jaws planned; Set it up", "studio_plan_job", "studio_write_program", added=True,
      note="setup= names the soft jaws"),
    R("hzj", "9 Haas", "The soft jaws' setup pages", *SETUP),
    R("hz-jaws-save", "9 Haas", "Save the soft jaws program", "studio_request_change", added=True,
      note="action haas.save with the soft jaws setup"),
    R("hz-setup2", "9 Haas", "Next: setup 2 in the soft jaws", "studio_next_step", "studio_plan_job",
      "studio_write_program", "studio_request_change", added=True, note="setup= names setup 2"),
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
