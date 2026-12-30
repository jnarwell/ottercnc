# Driving Studio from an AI agent

Any agent can read the machine, plan, check and simulate freely. **Nothing it does moves
the machine until a person approves it in Studio.** Three ways in, all over the same HTTP
API (docs/API.md):

| | For | Start |
|---|---|---|
| MCP server | Claude Code, Claude Desktop, any MCP client | `python -m agentapi.mcp_server` (stdio) |
| CLI | shells, scripts, agents without MCP | `python -m agentapi <cmd>` |
| HTTP | anything else | send `X-Studio-Agent: <your name>` on every request |

Studio itself must be running: `uv run python gserve.py` (the real machine, port 8765)
or `uv run python gserve.py --sim --port 8796` (a simulated machine, safe to practise on; any free
port works). The CLI and MCP server print which server they talk to on stderr, and warn when
it is 8765, the live machine; the MCP server also says so in its instructions.

## Claude Code inside OtterCNC (the Terminal pane)

The bottom dock has a Terminal: a real shell on the server's PTY (pty on macOS/Linux, pywinpty
ConPTY on Windows), shown with xterm.js, opened only by the page itself (its session cookie and
same Origin; agents get 403). Its bar has one primary button:

- **Install Claude Code** types Anthropic's official installer into the shell, visibly:
  `curl -fsSL https://claude.ai/install.sh | bash` (macOS, Linux) or
  `irm https://claude.ai/install.ps1 | iex` (Windows PowerShell), from
  https://code.claude.com/docs/en/setup.
- **Run Claude Code** (once `claude` is found on PATH, `~/.local/bin` included) writes
  `<data>/assistant/.mcp.json` (the OtterCNC MCP server with the pairing token, owner-only) and
  a `CLAUDE.md` briefing, turns assistant access on, and types `cd <that folder> && claude`.
  Claude Code asks the person to approve the project's MCP server (https://code.claude.com/docs/en/mcp).

The person signs in through Claude Code's own flow with their own subscription. OtterCNC never
reads, stores or forwards Claude credentials, and never types anything into the terminal but
those two button commands (refused while a program is running in it).

## The page follows the agent

Every agent request is announced in `/api/status` under `agent` (`seq`, the last `events`, and
`active` while an agent acted in the last 30 s): who, the MCP tool (the MCP server sends
`X-Studio-Tool: <tool>` on each request it makes), a target (`job`/`step`/`feature`, `control`
with a planned move's path, `machine`, `approval`) and a short text. The title bar shows
"Claude is working: <what>" with a **Follow** toggle (default on, saved as
`assistant.follow` in settings). With Follow on, the page goes to what the agent acts on; with
it off, the tag still says what it does and a click jumps there. Approval cards always come to
the front. Following waits while the person is typing in a field.

## One-command setup

Replace `<repo>` with the absolute path of this repository.

**Claude Code**

```sh
claude mcp add studio -- uv run --directory <repo>/tools python -m agentapi.mcp_server --url http://localhost:8765
```

Add `-s user` to have it in every project. To practise first, register the simulator as a
second server:

```sh
claude mcp add studio-sim -- uv run --directory <repo>/tools python -m agentapi.mcp_server --url http://localhost:8796 --agent "claude (sim)"
```

**Claude Desktop** (`~/Library/Application Support/Claude/claude_desktop_config.json`)

```json
{
  "mcpServers": {
    "studio": {
      "command": "uv",
      "args": ["run", "--directory", "<repo>/tools", "python", "-m", "agentapi.mcp_server",
               "--url", "http://localhost:8765"]
    }
  }
}
```

Claude Desktop may not find `uv` on its PATH: use the full path from `which uv`.

**Any other MCP client**: command `uv`, args
`run --directory <repo>/tools python -m agentapi.mcp_server --url http://localhost:8765`,
transport stdio. Options: `--url` (or `$STUDIO_URL`), `--agent NAME` (or `$STUDIO_AGENT`,
the name shown on approval cards).

## What the agent gets

Tools (read-only ones are annotated `readOnlyHint`):

| Tool | Does | Moves? |
|---|---|---|
| `studio_next_step` | for the open job and the connected machine: the step it is on, what is done, what blocks the next step, what only the person can do, and the one tool to call next with its arguments and risks (agentapi/flow.py, from the same rules as the page: tools/flowrules.py) | no |
| `studio_preview_action` | dry run of any gated action: the card's title, summary, checklist and risks, or the refusal, without creating a card | no |
| `studio_status` | machine, job + pre-check and cut gates, suite, pending approvals | no |
| `studio_machines`, `studio_machine_model`, `studio_capabilities` | machine definition, fitted profile and caps, what is gated | no |
| `studio_positions`, `studio_fixtures` | saved positions; stock, usable area, estimated clamps | no |
| `studio_set_work_zero` | work zero here or at a given MPos | no (invalidates pending approvals) |
| `studio_jobs`, `studio_load_job`, `studio_set_air_offset`, `studio_job_check`, `studio_job_path` | jobs and their pre-check / toolpath | no |
| `studio_demos`, `studio_plan_move`, `studio_plan_demo` | plans with path, time, bbox, refusals | no |
| `studio_simulate_job`, `studio_simulation` | dry-run a job on a fresh simulated machine | no |
| `studio_request_motion` | **creates an approval request** (home, unlock, jog, move, demo, job.run, job.resume, job.continue, motion.resume, motion.feed). `job.resume` resumes a stopped run in place (the stop card's Resume: travel-limit margin and air gap checked; a real cut's card carries the person's two ticks, router on and tool and stock untouched) | only after a person approves |
| `studio_request_change` | **creates an approval request** for a change that moves no axis: restore the last work zero, add or remove a keep-out zone, change the machine's configuration, save a job's Haas program to the USB stick or Net Share (`haas.save`) | only after a person approves |
| `studio_connect`, `studio_unload_job`, `studio_positions_edit`, `studio_stops` | connect (disconnecting stays the person's), unload the program, save or delete a named position, the recorded stops | no |
| `studio_plan_job`, `studio_write_program`, `studio_plan_details` | the Plan step's Plan it (any setup with `setup=`, the soft jaws and setup 2 included; Fastest / Balanced / Safest, recorded in the job), the Setup step's program writing and loading (written, not loaded, on a Haas), a plan's details | no |
| `studio_part_import` | an SVG, DXF or STL file into a part (an STL of a flat part brings its holes and pockets; what is sloped or curved is named in `notes`), read by the open OtterCNC window with the Part step's own readers (agentapi/page_relay.py); `job=` posts it as the job's part | no |
| `studio_haas` | a Haas: its status, what its control reports, and the program preview a save would write (OtterCNC never moves a Haas; the control's tool table is `studio_tool_library` with `machine_id`) | no |
| `studio_wait` | waits for a job run, simulation, test, task or approval to end (long polls of GET /api/agent/wait), and answers early when the run waits for the person | no |
| `studio_get_more` | Machines > Get more from this machine | no |
| `studio_approval_status`, `studio_list_approvals` | the decision, result or error (long-poll with `wait_s`) | no |
| `studio_hold`, `studio_stop` | feed hold; STOP (always allowed: the safe direction) | stops |
| `studio_camera_snapshot`, `studio_sound` | the camera frame (image), mic features and spectrum | no |
| `studio_sessions`, `studio_session_events`, `studio_recordings` | recorded evidence | no |
| `studio_tools` | the tool library (cam/tools.py): kind, diameter, flutes, V angle, what each can cut | no |
| `studio_cam_docs`, `studio_cam_doc_get`, `studio_cam_doc_put` | the CAM documents Studio's Design/Manufacture edits (`base_rev` refuses overwriting a newer save) | no |
| `studio_intent_optimize`, `studio_intent_solve`, `studio_intent_emit`, `studio_intent_task` | typed job spec in (features, intent, pins, options), plans out; long calls run as tasks with progress, stage and ETA; emit takes the solved plan as is (never re-solves) and writes DFM-checked jobs | no (running a job is `job.run`) |
| `studio_learn_state`, `studio_learn_session` | the learn programme, profile, session and live observations; start / step / run on the simulator / abort a session | no; a person confirms physical steps, approves, runs the real test and accepts |
| `studio_setup_status`, `studio_setup_act`, `studio_setup_help_requests` | the setup on the person's screen (first run, add a machine, job setup, a Learn test): where they are, and one runner verb (choose, toggle, field, next, back, later, retry, cancel, close, help, goTo) as its button does; the pages where they pressed Get help | no; refused (403): Continue on a page before motion or a cut, landing on a page that moves or approves, retrying motion, the page's move buttons, answers to a running test, saving a result, consent to share data |

Every tool input is typed (JSON schema with enums and bounds); there are no free-form
passthroughs. `studio_request_motion` takes `action` as an enum and `params` as one typed
object whose fields depend on the action (it refuses a field the action does not take).

Resources: `studio://machine/profile` (machines + fitted model) and
`studio://status/latest`.

## The approval flow

1. The agent calls `studio_request_motion(action="job.run", params={"mode": "air"})`
   (or `request-run job --mode air` in the CLI). Studio checks it immediately with the same
   checks as the UI; a refusal comes back at once with the reason.
2. A card appears in Studio: title, summary, plan preview, the kernel checklist, the risks
   (agentapi/consequences.py: each from the check that found it, such as unhomed, near a
   travel limit or keep-out zone, below the stock top, tool or zero not recorded in the
   job's setup, no air cut yet) and who asked. It is bound to the exact params, the machine state (homed, work zero, loaded job,
   position) and the planned path, and expires after 2 minutes.
3. The person approves or denies. A real cut is refused until this job's air cut ran at this
   zero (the same gate as the Cut page), and needs them to confirm the router is on and the
   stock clamped. If anything changed since the request, the approval turns
   `stale` and nothing runs: ask again.
4. On approval the server runs it through the existing service / job runner, with every
   safety check (policy, homed box, front keep-out, watchdog, pre-check). The agent sees
   `executed` (with the result) or `failed` (with the reason) and follows the motion with
   `studio_status`.

Agents never approve: `POST /api/approvals/<id>/approve` with the agent header is refused,
and neither the CLI nor the MCP server has an approve command. A request is refused at once
(409) while the watchdog is tripped, while the controller is in alarm (except home / unlock),
or while the machine is unhomed (except home / unlock). Job cards show the toolpath.

In Learn, agents may read, start sessions, step machine-checked setup steps and run a test
on the simulator. Confirming equipment and physical setup steps, entering measured values,
submitting recordings, approving the real run, starting it and accepting the profile change
are a person's: refused with 403.

## CLI

```sh
cd <repo>/tools
uv run python -m agentapi --url http://localhost:8796 status
uv run python -m agentapi jobs
uv run python -m agentapi load 2026-12-18/coupon-301
uv run python -m agentapi check
uv run python -m agentapi plan move --x -400 --y -150 --z -20
uv run python -m agentapi simulate 2026-12-18/coupon-301 --speed 20
uv run python -m agentapi request-run job --mode air --reason "air cut before the real one"
uv run python -m agentapi --json approvals --status pending
```

`--json` on any command prints machine-readable output. `request-run` waits (default
120 s) and exits 0 if executed, 2 if denied / expired / stale / failed, 1 if refused.

## Limits of the gate (read this)

- The server is local and has no user accounts. "Agent" means "sent the
  `X-Studio-Agent` header". The MCP server and CLI always send it, so an agent working
  through them cannot move the machine or approve its own requests. An agent with a shell
  that deliberately calls the HTTP API without the header would be treated as the UI. The
  gate stops honest tools and mistakes; it is not a defence against a hostile process on
  the same computer.
- Approvals live in memory: restarting gserve drops pending ones (they would be stale
  anyway, since connecting resets the board).
- Hold-to-jog, re-arm after a trip, measurement suites (and Learn's real runs) and prompt
  answers stay with the person at the machine.
