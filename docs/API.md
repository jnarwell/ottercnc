# Studio HTTP API

The one API the Studio UI, the CLI (`python -m agentapi`) and the MCP server
(`agentapi.mcp_server`) all use. Served by `tools/gserve.py` (real machine on
`http://localhost:8765`; simulator: `uv run python gserve.py --sim --port 8792`).

Every example below was taken from calling a `--sim` server on port 8792 (2026-12-20).
Long arrays and absolute paths are shortened with `…`.

## Ground rules

- **Local only.** The server binds `127.0.0.1`; the `Host` header must be
  `localhost:<port>` or `127.0.0.1:<port>` (else 403 `{"error": "bad host"}`).
- **POST and PUT bodies are JSON** (`Content-Type: application/json`), else 415.
- **Coordinates** are Grbl machine coordinates (MPos, mm) unless a body says
  `"frame": "work"`: homing puts the machine at the back-right-top corner, so every
  axis is negative. Work zero is held by the server, never written to the controller.
- **Errors**: `409 {"error": "<the kernel's reason>"}` for refusals (not connected, not
  homed, outside the box, front keep-out, busy, watchdog tripped …), `400` for malformed
  input, `404` for unknown routes and ids, `500` with a short trace for bugs.
- **Agents vs people.** A request with the header `X-Studio-Agent: <name>` is an agent's.
  The CLI and MCP server always send it. For agents:
  - routes marked **[approval]** are refused with 403 and must go through
    `POST /api/approvals` (a person approves in Studio, then the server runs it);
  - routes marked **[human]** are refused outright;
  - everything else (reading, planning, simulating, loading a job, work zero, hold, STOP)
    works as for the UI.

  The person is the app's own window, and only that window: it holds a per-launch session
  cookie (HttpOnly, SameSite=Strict) that it gets by opening a one-time link
  (`/studio/?launch=<token>`, exchanged once for the cookie and then invalid). A plain GET of
  a page gets no cookie and a "not signed in" page. A request with neither the header nor
  the cookie is treated as an agent (`unidentified local process`): the switch, the token and
  the rules above apply to it. Plain reads of machine state (status, twin state) stay open.
  From source, `gserve.py` prints the link as `Open Studio: ...`.
- **The AI assistant switch.** Agent requests are only served while the person has turned
  the AI assistant on (Studio settings, default off): otherwise every request with
  `X-Studio-Agent` gets `403 {"assistant": "off"}`. With pairing on (the default once enabled)
  an agent must also send `X-Studio-Token: <token>` (the MCP server and CLI read it from
  `STUDIO_TOKEN`), or get `401 {"assistant": "token"}`. See [§18](#18-studio-settings-machines-assistant-and-the-guide-pane).

```text
POST /api/home   (X-Studio-Agent: claude-test)
-> 403 {"error": "/api/home moves the machine: an agent needs a human's approval. POST /api/approvals
        {\"action\": \"home\", \"params\": {...}} and a person approves it in Studio.",
        "needs_approval": true, "action": "home"}
POST /api/jog/hold   (X-Studio-Agent: claude-test)
-> 403 {"error": "/api/jog/hold is for a person at the machine: hold-to-jog needs a held button",
        "human_only": true}
```

## Contents

1. [Status and stream](#1-status-and-stream)
2. [Machines](#2-machines)
3. [Connection, homing, jog and moves](#3-connection-homing-jog-and-moves)
4. [Work zero and positions](#4-work-zero-and-positions)
5. [Jobs](#5-jobs)
6. [Demos and plans](#6-demos-and-plans)
7. [Simulation](#7-simulation)
8. [Approvals](#8-approvals-agent-motion)
9. [Camera and sound](#9-camera-and-sound)
10. [Recordings and sessions](#10-recordings-and-sessions)
11. [Fixtures](#11-fixtures)
12. [Test suites (dial / gauge)](#12-test-suites-dial--gauge)
13. [Learn: `/api/learn/*`](#13-learn-apilearn)
14. [Intent and optimize: `/api/intent/*`](#14-intent-and-optimize-apiintent)
15. [CAM documents](#15-cam-documents-apicamdocs)
16. [Tool library](#16-tool-library-apitools)
17. [Static pages](#17-static-pages)
18. [Studio: settings, machines, assistant and the guide pane](#18-studio-settings-machines-assistant-and-the-guide-pane)
19. [The setup assistant and an agent: `/api/setup/*`](#19-the-setup-assistant-and-an-agent-apisetup)

---

## 1. Status and stream

| Method | Path | What |
|---|---|---|
| GET | `/api/agent/status` | compact status for agents: machine, job + pre-check, suite, prompt, `state_hash`, pending approvals, last log lines |
| GET | `/api/twin/state` | the fast state (in-memory only; the twin polls it ~10 Hz) |
| GET | `/api/status` | the full page status: service, camera, dial, gauge, prompt, suite, calibration, job, audio, and `agent` (what agents just did; docs/AGENTS.md "The page follows the agent") |
| GET | `/api/terminal` | the Terminal pane: shell running, busy, Claude Code installed, the install command (page only) |
| GET | `/api/terminal/ws` | WebSocket to the shell's PTY (page session and same Origin only; binary in/out, `{"t":"resize","rows","cols"}`) |
| POST | `/api/terminal/start`, `/restart`, `/run` `{"what":"install"\|"claude"}` | start or restart the shell; type the official installer or `claude` in OtterCNC's folder (page only; 409 while a program runs) |
| GET | `/api/agent` | what agents can do here: gated actions + params, which routes need approval, human-only routes, installed namespaces |
| GET | `/api/approvals/events` | Server-Sent Events: the pending approvals on every change (see §8) |

There is no general event stream yet: poll `/api/twin/state` (cheap) for motion.

```text
GET /api/agent/status
-> 200 {"t": 1797788232.96,
        "machine": {"state": "Idle", "connected": true, "homed": true, "mpos": [-400.0, -150.0, -20.0],
                    "wpos": [0.0, 0.0, 0.0], "work_zero": {"x": -400.0, "y": -150.0, "z": -20.0}, "busy": null,
                    "motion": null, "last_motion": {"kind": "move", "plan_id": "625283c7c8ec", "state": "done",
                    "error": null, "line": 2, "of": 2}, "tripped": null, "alarm": null, "feed_override": 100,
                    "status_age_s": 0.001},
        "job": {"loaded": true, "id": "2026-12-18/coupon-301", "dfm_ok": true, "air_mm": 10.0, "running": false,
                "progress": null, "air_done": false,
                "check": {"real": {"ok": true, "error": null, "lo": [-370.0, -143.9, -20.2], "hi": [-350.0, -115.0, -17.0],
                                   "est_s": 124, "lines": 2738, "clamped": 0},
                          "air": {"ok": true, …, "lo": [-370.0, -143.9, -10.0], "hi": [-350.0, -115.0, -6.8], …},
                          "real_comp": {"ok": true, …, "est_s": 130, "lines": 2955, …}}},
        "suite": {"running": false, "suite": null, "test": null, "msg": "idle"},
        "prompt": null, "state_hash": "f6bd8fd4932c17c2",
        "approvals": {"pending": 0, "ids": []},
        "log": ["09:36:51 HOMING ($H): Z up, then X/Y to the back-right corner", …,
                "09:37:12 job loaded: 2026-12-18/coupon-301 (2775 segments, DFM OK)"]}

GET /api/twin/state      (during an approved move)
-> 200 {"t": 1797788212.37, "state": "Run", "mpos": [-9.63, -5.455, -3.0], "wpos": null, "work_zero": null,
        "homed": true, "connected": true, "box": {"x": [-863.0, -1.0], "y": [-319.2, -1.0], "z": [-93.0, -1.0]},
        "feed_override": 100, "busy": "move move (625283c7c8ec)",
        "motion": {"kind": "move", "mode": "move", "line": 2, "of": 2, "at": 1, "at_src": 0, "plan_id": "625283c7c8ec",
                   "state": "running", "src": 0, "pause": null, "est_s": 19.5, "elapsed_s": 0.3},
        "last_motion": null, "tripped": null, "alarm": null, "status_age_s": 0.001, "dial": null, "gauge": null}

GET /api/agent
-> 200 {"api_version": "1", "agent_header": "X-Studio-Agent",
        "actions": {"home": {"describe": "Home the machine ($H). Needs: connected.", "params": {}},
                    "jog": {"describe": "One step on one axis.", "params": {"axis": "X|Y|Z", "dist": "mm, signed (|dist| <= 10, Z <= 5)", …}},
                    "move": {…}, "demo": {…}, "job.run": {…}, "job.continue": {…}, "motion.resume": {…}, "unlock": {…}},
        "needs_approval": {"/api/home": "home", "/api/jog": "jog", "/api/move/run": "move (or demo)", …},
        "human_only": ["/api/audio/config", "/api/camera/restart", "/api/gauge/run", "/api/jog/hold", "/api/prompt",
                       "/api/rearm", "/api/suite/run"],
        "namespaces": {"learn": false, "intent": false}, "approval_ttl_s": 120}
```

## 2. Machines

| Method | Path | What |
|---|---|---|
| GET | `/api/machines` | machines on this server (one today): travel, home corner, keep-outs, bed, connected/homed |
| GET | `/api/machine/model` | the machine profile: per-axis steps/mm, max rate, accel, travel, measured lost motion and repeatability, and the server's motion caps |

```text
GET /api/machines
-> 200 [{"id": "shapeoko4xl", "name": "Shapeoko 4 XL", "kind": "router", "controller": "grbl-1.1f",
         "travel": {"x": 865.0, "y": 456.0, "z": 95.0}, "home": "back-right-top",
         "keep_out": [{"axis": "y", "from": -456.0, "to": -319.2, "why": "front 30%: camera, gauge, people"}],
         "bed": {"x0": -865.0, "y0": -456.0, "x1": 0.0, "y1": 0.0}, "connected": false, "homed": false}]

GET /api/machine/model
-> 200 {"name": "Shapeoko 4 XL", "kind": "router", "controller": "Grbl 1.1f (Carbide 3D build 20170131)",
        "junction_deviation_mm": 0.02,
        "axes": {"X": {"steps_per_mm": 40.0, "max_rate_mm_min": 10000.0, "accel_mm_s2": 500.0, "travel_mm": 865.0,
                       "lost_motion_um": 129.2, "repeat_sigma_um": 0.0},
                 "Y": {…, "lost_motion_um": 3.33, "repeat_sigma_um": 0.461}, "Z": {…}},
        "source": "2026-12-13 log.md: $$ dump (…)",
        "limits": {"jog_feed_xy": 1000.0, "jog_feed_z": 300.0, "step_cap_mm": {"X": 10.0, "Y": 10.0, "Z": 5.0},
                   "step_feed_max": 1000.0, "plan_feed_xy": 2500.0, "plan_feed_z": 600.0, "max_dwell_s": …,
                   "plan_ttl_s": 120.0}}
```

## 3. Connection, homing, jog and moves

Connecting opens the serial port (the board resets and boots locked; it is never homed
after a connect). Nothing moves until homing or a jog. Plans are the safe way to move:
plan first (checked against the homed box and front keep-out, refused rather than
clipped), then run by id within 120 s if the machine has not moved.

| Method | Path | Body | Agent |
|---|---|---|---|
| POST | `/api/connect` | `{}` | allowed |
| POST | `/api/disconnect` | `{}` | allowed |
| POST | `/api/home` | `{}` | **[approval]** `home` |
| POST | `/api/unlock` | `{}` ($X) | **[approval]** `unlock` |
| POST | `/api/rearm` | `{}` re-arm after a watchdog trip (un-homes) | **[human]** |
| POST | `/api/jog` | `{axis, dist, feed}` one step | **[approval]** `jog` |
| POST | `/api/move/step` | `{axis, dist, feed?}` one step (default F600 XY, F200 Z) | **[approval]** `jog` |
| POST | `/api/jog/hold` | `{axis, dir, feed}` every ~0.1 s while held | **[human]** |
| POST | `/api/jog/release` | `{}` | allowed |
| POST | `/api/move/plan` | `{target: {x,y,z}, frame?, feed?, feed_z?, safe_z?, approach?}` or `{steps: [...]}` | allowed (plans only) |
| POST | `/api/move/run` | `{plan_id}` | **[approval]** `move` / `demo` |
| POST | `/api/motion/hold` | `{}` feed hold | allowed |
| POST | `/api/motion/resume` | `{}` | **[approval]** `motion.resume` |
| POST | `/api/motion/feed` | `{pct: 10..100}` or `{delta}` (never above 100 %) | allowed |
| POST | `/api/motion/abort` | `{}` = STOP (feed hold + soft reset) | allowed |
| POST | `/api/stop` | `{source?}` STOP everything (suite, job, move) | allowed |

```text
POST /api/connect   (agent)
-> 200 {"connected": true, "state": "Idle", "mpos": [0.0, 0.0, 0.0], "status_age_s": 0.02, "alarm": null,
        "tripped": null, "busy": null, "last_error": null, "log": ["09:36:51 connected (gate passed)"],
        "homed": false, "work_zero": {"X": null, "Y": null, "Z": null}, "box": null,
        "session_dir": "…/sim-runs/2026-12-20/session-093647", "camera": {…}, "dial": {…}, …}

POST /api/move/plan {"target": {"x": -400, "y": -150, "z": -20}}
-> 200 {"plan_id": "3ba1c6b16a6d", "kind": "move", "name": "move",
        "path": [[-3.0, -3.0, -3.0, 0], [-400.0, -150.0, -3.0, 1500], [-400.0, -150.0, -20.0, 400]],
        "est_s": 19.5, "ok": true, "why": [], "bbox": {"lo": [-400.0, -150.0, -20.0], "hi": [-3.0, -3.0, -3.0]},
        "ttl_s": 120.0, "clamp_warnings": []}
```

Path points are `[x, y, z, feed]` (a 5th element is a dwell in seconds). A refused plan
has `"ok": false`, `"plan_id": null` and the reasons in `why`.

## 4. Work zero and positions

| Method | Path | Body | Agent |
|---|---|---|---|
| POST | `/api/workzero/set` | `{axes: "xy"\|"z"\|"xyz", mpos?: [x,y,z]}` (here, or at a given MPos; homed for mpos) | allowed (no motion; invalidates pending approvals) |
| POST | `/api/workzero/restore` | `{axes}` the last zero kept on disk (homed only) | allowed |
| POST | `/api/job/zero` | `{axes}` same as set-here (the old page) | allowed |
| GET | `/api/positions` | saved positions | |
| POST | `/api/positions/save` | `{name, mpos?, setup?, note?}` (homed only; default: here) | allowed |
| POST | `/api/positions/delete` | `{name}` | allowed |

```text
POST /api/workzero/set {"axes": "xyz"}
-> 200 {"work_zero": {"x": -400.0, "y": -150.0, "z": -20.0}}

GET /api/positions
-> 200 [{"name": "gauge setup: pin just off the force gauge (after G2 run 120504)",
         "mpos": [-596.575, -191.525, -74.985], "saved": "2026-12-18T12:27:25", "note": "saved by hand …"}, …]
```

## 5. Jobs

A job is a folder `jobs/<date>/<name>/` with `job.nc`, `dfm.txt`, `job.json` and a
preview. Only ids from the listing can be loaded.

| Method | Path | Body | Agent |
|---|---|---|---|
| GET | `/api/jobs` | list (id, DFM verdict, preview) | |
| POST | `/api/job/load` | `{id}` | allowed (no motion) |
| POST | `/api/job/unload` | `{}` | allowed |
| POST | `/api/job/air` | `{mm: 1..50}` air-cut height above the work | allowed |
| GET | `/api/job/path?mode=real\|air` | the loaded job's toolpath in MPos (≤ 50k points), feeds, bbox, est_s | |
| GET | `/api/job/preview.png` | the job's preview image | |
| POST | `/api/job/run` | `{mode: "air"\|"real", confirm, comp?, gov?, gov_db?}` | **[approval]** `job.run` |
| POST | `/api/job/hold` · `/api/job/feed {op}` · `/api/job/abort` | hold, feed override ops, STOP | allowed |
| POST | `/api/job/resume` | `{}` | **[approval]** `motion.resume` |
| POST | `/api/job/continue` | `{}` continue after an M0 pause | **[approval]** `job.continue` |

The **check** (`job.check` in `/api/agent/status`, `check` in `/api/status`.job) is the
runner's pre-check for `real`, `air` and `real_comp`: bounding box in MPos, estimated
seconds, line count, and the refusal if any. It needs a job loaded and work zero set on
X, Y and Z.

```text
POST /api/job/load {"id": "2026-12-18/coupon-301"}
-> 200 {…full /api/status…, "job": {"loaded": true, "id": "2026-12-18/coupon-301", "segments": 2775, "dfm_ok": true, …}}

GET /api/job/path?mode=air
-> 200 {"id": "2026-12-18/coupon-301", "path": [[-370.0, -133.0, -6.8], [-370.0, -133.0, -9.75], …],
        "line_index_map": […], "feeds": […], "decimated_every": 1, "n_lines": 2738, "air_mm": 10.0,
        "mode": "air", "bbox": {"lo": […], "hi": […]}, "est_s": 124}

GET /api/job/path   (nothing loaded)
-> 409 {"error": "no job loaded"}
```

## 6. Demos and plans

| Method | Path | Body | Agent |
|---|---|---|---|
| GET | `/api/demos` | demo list with default params | |
| POST | `/api/demo/plan` | `{id, params?}` | allowed (plans only) |
| POST | `/api/move/run` | `{plan_id}` | **[approval]** `demo` |

```text
POST /api/demo/plan {"id": "square", "params": {"size": 20, "cx": -100, "cy": -100}}
-> 200 {"plan_id": "e5af5d1476fb", "kind": "demo", "name": "Square",
        "path": [[-3.0, -3.0, -3.0, 0], [-110.0, -110.0, -3.0, 2000], [-90.0, -110.0, -3.0, 2000], …,
                 [-100.0, -100.0, -3.0, 2000]],
        "est_s": 7.6, "ok": true, "why": [], "bbox": {"lo": [-110.0, -110.0, -3.0], "hi": [-3.0, -3.0, -3.0]},
        "ttl_s": 120.0, "clamp_warnings": []}
```

Demo ids: `square`, `circle`, `diamond-in-square`, `visit-positions`, `trace-box`,
`trace-job`, `z-steps`.

## 7. Simulation

Dry-runs a job on a **fresh simulated machine** in the server process
(`simjob.run`: MachineService + JobRunner + watchdog on SimGrbl). Nothing real is touched
and no approval is needed. One simulation at a time.

| Method | Path | Body |
|---|---|---|
| POST | `/api/simulate` | `{job_id?, mode: "air"\|"real", speed: 0.5..50, max_lines?, comp?}` → 202 |
| GET | `/api/simulate` | recent simulations |
| GET | `/api/simulate/<id>` | one simulation (state `running` / `done` / `failed`) |

```text
POST /api/simulate {"job_id": "2026-12-18/coupon-301", "mode": "air", "speed": 40, "max_lines": 200}
-> 202 {"id": "91da0ae4b3", "job_id": "2026-12-18/coupon-301", "mode": "air", "speed": 40.0, "max_lines": 200,
        "state": "running", "started_at": 1797788233.02, "result": null, "error": null}

GET /api/simulate/91da0ae4b3
-> 200 {"id": "91da0ae4b3", …, "state": "done",
        "result": {"job": "2026-12-18/coupon-301", "mode": "air", "speed": 40.0, "state": "stopped",
                   "error": "aborted by operator", "tripped": "simjob: timeout", "sent": 245, "N": 2739,
                   "wall_s": 3.0, "sim_s": 119.5, "lines_per_s_wall": 82.0, "est_s_runner": 124,
                   "cycle_min_job": 2.0, "ratio_sim_vs_cycle_min": 1.0, "ratio_sim_vs_runner_est": 0.96,
                   "starved_lines": 0, "starved_idle_s": 0.0, "planner_depth_median": 12, …, "comp": {}},
        "error": null, "finished_at": 1797788240.12}
```

`result.time` keeps the three times apart: `model_s` (machine time on the simulator's
accel-limited motion model; at `speed` > 1 the planner starvation caused by host latency
is not counted, since a real run at 1× would not see it), `runner_est_s` (the runner's ETA
model: constant feed per move plus a stop at sharp corners; it is what Control's progress
and ETA show, and runs ~10 % under `model_s` on short-segment jobs: mark-501-30mm 1216 s vs 1352 s at 5x and 1373 s at 40x before removing 1.2 s of starvation) and `wall_s` (playback).

With `max_lines` the simulated run is stopped on purpose after that many lines, which
simjob reports as `"state": "stopped"`, `"tripped": "simjob: timeout"`. A full run ends
`"state": "done"`, `"tripped": null`. The twin's plan previews (`/api/move/plan`,
`/api/demo/plan`, `/api/job/path`) are the other simulation surface.

## 8. Approvals (agent motion)

An agent asks; a person decides; the server executes through the existing paths.

| Method | Path | Body | Who |
|---|---|---|---|
| POST | `/api/approvals` | `{action, params, reason?, ttl_s?: 5..600}` → 201 card | agent (or anyone) |
| GET | `/api/approvals?status=pending` | `{"version": n, "approvals": [card, …]}` newest first | |
| GET | `/api/approvals/<id>?wait=<s ≤ 60>` | one card; `wait` long-polls until it leaves `pending` | |
| GET | `/api/approvals/events` | SSE: `event: approvals` / `data: {"version", "pending": [card…]}` on every change, `: ping` every 15 s | the UI |
| POST | `/api/approvals/<id>/approve` | `{by?, confirm?}` (`confirm: true` required for a real cut) | **[human]** |
| POST | `/api/approvals/<id>/deny` | `{by?, why?}` | **[human]** |

**Refused at request time (409)** when the card could never run: the watchdog is tripped
(a person re-arms at the machine first), the controller is in alarm (only `home` / `unlock`
may be asked), or the machine is not homed (only `home` / `unlock`). A `job.run` card's
`detail` carries `bbox {lo, hi}` and `path`: the job's toolpath in MPos as `[x, y, z, feed]`
points, downsampled to ≤ 600 points keeping every Z change, so the person sees what will run.

**Actions** (`GET /api/agent` lists them with their params):

| action | params | runs through |
|---|---|---|
| `home` | – | `MachineService.home` (as `/api/home`) |
| `unlock` | – | `MachineService.unlock` |
| `jog` | `{axis, dist, feed?}` (|dist| ≤ 10, Z ≤ 5, feed ≤ 1000, inside the homed box) | `Twin.step` → `MachineService.jog` |
| `move` | the `/api/move/plan` body | `Twin.plan_move` → `Twin.run` → `JobRunner.start_generated` |
| `demo` | `{id, params?}` | `Twin.plan_demo` → `Twin.run` |
| `job.run` | `{mode, job_id?, comp?, gov?, gov_db?}` | `JobRunner.start` (pre-check, policy, watchdog; real needs `confirm`) |
| `job.continue` | – | `JobRunner.continue_` |
| `motion.resume` | – | `JobRunner.resume` |

**How the gate works**

1. *Create*: the server previews the action with the same checks as the UI path (the
   plan, the job runner's full pre-check from the current position). A refusal comes back
   at once as 409 and nothing is stored.
2. The pending approval is bound to the **params** (hash), the **machine state** (hash of
   connected, homed box, work zero, loaded job, air offset, MPos to 0.01 mm, watchdog trip,
   alarm) and the **preview fingerprint** (hash of the planned path or the job's lines).
3. *Approve* (a person, no agent header): if any of the three changed, the approval turns
   `stale` and nothing runs; else it is executed **once** via the existing call, so the
   policy, homed box, front keep-out, watchdog and pre-check all run again.
4. Approvals expire (default **120 s**); expired, denied, stale, failed and executed are
   final. Only one approved action executes at a time.

Statuses: `pending` → `executing` → `executed` | `failed`; or `denied`, `expired`,
`stale`.

**Card** (what the UI renders and the agent polls):

```text
POST /api/approvals {"action": "move", "params": {"target": {"x": -400, "y": -150, "z": -20}}, "reason": "go to the stock"}
-> 201 {"id": "43bca2c72220", "action": "move", "command_id": "studio.control.move", "status": "pending",
        "title": "Move to MPos -400.00, -150.00, -20.00",
        "summary": ["move 'move': 3 points, ~20 s",
                    "stays inside MPos {'lo': [-400.0, -150.0, -20.0], 'hi': [-3.0, -3.0, -3.0]}"],
        "requested_by": "claude-test", "reason": "go to the stock",
        "params": {"target": {"x": -400, "y": -150, "z": -20}},
        "preview": {"kind": "move", "name": "move",
                    "path": [[-3.0, -3.0, -3.0, 0], [-400.0, -150.0, -3.0, 1500], [-400.0, -150.0, -20.0, 400]],
                    "est_s": 19.5, "bbox": {"lo": [-400.0, -150.0, -20.0], "hi": [-3.0, -3.0, -3.0]},
                    "why": [], "clamp_warnings": [], "step_of": null, "max_feed": 1500, "spindle": false},
        "needs_confirm": false, "confirm_text": null,
        "checklist": [{"id": "connected", "label": "Machine connected", "ok": true},
                      {"id": "homed", "label": "Homed (box and front keep-out enforced)", "ok": true},
                      {"id": "watchdog", "label": "Watchdog armed (no trip)", "ok": true},
                      {"id": "keep_out", "label": "Path inside the allowed region", "ok": true},
                      {"id": "router", "label": "Router ON at speed, stock clamped (you confirm)", "ok": null}],
        "created_at": 1797788211.56, "expires_at": 1797788331.56, "expires_in_s": 120.0,
        "binding": {"params_hash": "c03c070a3993eac9", "state_hash": "f0f9f6b60c631295",
                    "fingerprint": "d3d8c29af915f08c",
                    "state": {"connected": true, "homed": true, "box": {"X": [-863.0, -1.0], …},
                              "work_zero": {"X": null, "Y": null, "Z": null}, "job": null, "air_mm": 10.0,
                              "mpos": [-3.0, -3.0, -3.0], "tripped": null, "alarm": null}},
        "decided_by": null, "decided_at": null, "result": null, "error": null}
```

`checklist[].ok`: `true` met, `false` the person must confirm, `null` not applicable.
`preview` holds `path` for moves/demos (draw it in the twin) or `lo`/`hi`/`lines`/`est_s`
for jobs; `max_feed` and `spindle` are always there for move, demo and job.

```text
POST /api/approvals/43bca2c72220/approve   (X-Studio-Agent: claude-test)
-> 403 {"error": "approvals are decided by a person in Studio, not by an agent", "human_only": true}

POST /api/approvals/43bca2c72220/approve {"by": "jamie"}
-> 200 {…card…, "status": "executed", "decided_by": "jamie", "decided_at": 1797788212.06,
        "result": {"started": true, "plan_id": "625283c7c8ec", "kind": "move", "N": 2, "est_s": 19.5}}

POST /api/approvals {"action": "job.run", "params": {"mode": "real", "job_id": "2026-12-18/coupon-301"}, "reason": "cut the coupon"}
-> 201 {…, "title": "REAL CUT: 2026-12-18/coupon-301",
        "summary": ["REAL CUT of 2026-12-18/coupon-301: 2739 lines, ~125 s",
                    "MPos X -370.00..-350.00  Y -143.90..-115.00  Z -20.20..-17.00 (allowed: homed box (front 30% of Y closed))",
                    "work zero {'X': -400.0, 'Y': -150.0, 'Z': -20.0}",
                    "note: no air cut of this job at this zero yet"],
        "needs_confirm": true, "confirm_text": "Confirm the router is ON at speed and the plate is clamped (real cut).", …}

POST /api/approvals/7dc39d879352/approve {"by": "jamie"}
-> 409 {"error": "Confirm the router is ON at speed and the plate is clamped (real cut)."}   (still pending)

POST /api/approvals/7dc39d879352/deny {"by": "jamie", "why": "air cut first"}
-> 200 {…, "status": "denied", "error": "air cut first", …}

POST /api/approvals {"action": "jog", "params": {"axis": "Z", "dist": 1}}  -> 201 {…"title": "Jog Z+1 mm"…}
POST /api/workzero/set {"axes": "z", "mpos": [-400, -150, -21]}             (a person changes work zero)
POST /api/approvals/ec5460a41575/approve {"by": "jamie"}
-> 409 {…, "status": "stale", "error": "machine state changed since the request (work_zero): ask again"}
```

## 9. Camera and sound

| Method | Path | What |
|---|---|---|
| GET | `/api/live.jpg` | current frame, half size, with the dial overlay (image/jpeg) |
| GET | `/api/raw.jpg` | full resolution, no overlay |
| GET | `/api/live.mjpg` | MJPEG stream (multipart) |
| POST | `/api/camera/restart` | **[human]** |
| GET | `/api/audio/status` | mic health, live features (level, bands, spindle/tooth Hz, chatter), governor |
| GET | `/api/audio/spectrum` | latest spectrum `{t, f: [...], db: [...]}` (503 until there is one) |
| POST | `/api/audio/config` | **[human]** |

```text
GET /api/live.jpg   -> 200 image/jpeg (11686 bytes in the simulator)
GET /api/audio/status
-> 200 {"available": true, "device": "simulated router microphone", "running": true, "error": null, "level_db": -54.0,
        "peak": 0.007, "clipping": false, "features_fps": 16.2, "recording": "…/sim-runs/2026-12-20/rec/audio",
        "flutes": 2, "rpm_hint": null,
        "features": {"rms_db": -54.06, "bands_db": [-74.1, -67.2, -61.3, -58.6, -56.0], "spindle_hz": null, "rpm": null,
                     "tooth_hz": null, …}, "governor": …}
```

## 10. Recordings and sessions

A session is the folder opened at every Connect (`<day>/session-HHMMSS/serial-raw.jsonl`:
every byte to and from the controller, every note, one clock). Recordings are the
recorder's activity-rated frame folders.

| Method | Path | What |
|---|---|---|
| GET | `/api/sessions?limit=50` | sessions, newest first, with files and sizes; `current` = the open one |
| GET | `/api/sessions/<day>/<session>/events?tail=200` | last N (≤ 2000) events of a session's serial log |
| GET | `/api/recordings?limit=50` | recorder health, audio status, recorded frame folders |
| GET | `/api/file?p=<rel>` | a result file under the runs folder (svg, jpg, json, csv) |

```text
GET /api/sessions
-> 200 {"base": "…/sim-runs", "current": "2026-12-20/session-093647",
        "sessions": [{"id": "2026-12-20/session-093647", "day": "2026-12-20", "mtime": 1797788207.53,
                      "serial_bytes": 51420, "files": [{"name": "serial-raw.jsonl", "bytes": 51420}]}, …]}

GET /api/sessions/2026-12-20/session-093647/events?tail=3
-> 200 {"id": "2026-12-20/session-093647", "tail": 3,
        "events": [{"t": 1797788240.44, "dir": "rx", "data": "<Idle|MPos:-400.000,-150.000,-20.000|Bf:15,128|FS:0,0|Ov:100,100,100>"},
                   {"t": 1797788240.54, "dir": "tx_rt", "data": "?"}, …]}
```

## 11. Fixtures

| Method | Path | What |
|---|---|---|
| GET | `/api/fixtures` | stock at work zero, usable area (from saved positions), job outline, camera-estimated clamps with calibration state |

```text
GET /api/fixtures
-> 200 {"stock": null, "stock_why": "no job loaded", "work_zero": [null, null, null], "area": null,
        "area_why": "save 'area corner 1' and 'area corner 2' to show it", "job_outline": null,
        "clamps": {"clamps": [], "calibration": {"stale": true, …}, "status": "no-colour", "message": "…"}}
```

Clamp estimates also appear as `clamp_warnings` on every plan (warnings only: they never
block a plan).

## 12. Test suites (dial / gauge)

The measurement suites drive the machine and ask the operator for readings, so they are
for a person at the machine.

| Method | Path | Agent |
|---|---|---|
| GET | `/api/setups` | indicator setups (`Y-`, `X+`, `X-`) |
| GET | `/api/suites?setup=Y-` | the catalogue with per-test preflight (est_s, moves, reads, max depth) |
| POST | `/api/suite/run` `{suite, setup, tests?}` · `/api/gauge/run` | **[human]** |
| POST | `/api/prompt` `{value}` | **[human]** |
| POST | `/api/dial/lock` · `/api/dial/zero` · `/api/gauge/lock` | allowed |

The Learn workspace runs these suites for a learn test: `POST /api/learn/<id>/session/run` (§13).

## 13. Learn: `/api/learn/*`

Built by `tools/learn/api.py` (`handle`, delegated by `agentapi/routes.py`). `<id>` is a
machine id (`shapeoko-4xl`). On a `--sim` server everything reads and writes a copy of the
machines folder (`sim-runs/machines`), never the real profiles.

| Method | Path | Body / answer | Agent |
|---|---|---|---|
| GET | `/api/learn/machines` · `/api/learn/catalog?kind=` | machines; every test with equipment, setup steps and checks | allowed |
| GET | `/api/learn/<id>/profile` · `/history?key=` · `/state` · `/session` · `/proposal` | profile; history; programme + recommendations; the session; proposed changes | allowed |
| GET | `/api/learn/<id>/observations` | `{"observations": {connected, state, homed, setup_in_front_keep_out, work_zero_set, dial_conf, gauge_readable?, mic_peak?, mic_clipping?, <measured values>}}` | allowed |
| POST | `/api/learn/machines` `{id, name?, kind?, controller?}` · `/machines/<id>/select` | | allowed |
| POST | `/api/learn/<id>/session/start` `{test_id, context?}` | the new session | allowed |
| POST | `/api/learn/<id>/session/step` `{observations?}` | setup: auto checks (without `observations`: the live ones above); sim phase: the plan check | allowed |
| POST | `/api/learn/<id>/session/run` `{mode: "sim"\|"real"}` | 202 `{task, state, planned_s}` | `sim` only |
| POST | `/api/learn/<id>/session/abort` `{reason?}` | | allowed |
| POST | `/api/learn/<id>/session/confirm` `{item, value?, by}` · `/equipment` `{owned}` · `/session/submit` `{result, source?}` | equipment, physical setup steps, measured values, recordings | **403** |
| POST | `/api/learn/<id>/session/approve` `{by}` · `/accept` `{keys?, by}` · `/reject` | the real run's approval; the profile change | **[human]** 403 |
| GET / POST | `/api/learn/tasks/<task>` · `/api/learn/tasks/<task>/cancel` | the run task (same store as `/api/intent/tasks`) | allowed |

**Observations.** Every value an `auto` check needs, from the app's live state: the service
status (connected, Grbl state, homed, work zero), `setup_in_front_keep_out` (the tool
position, where the person jogged it during setup, against the homed box's Y edge; absent
until homed), the dial reader's confidence (0 when no dial is locked), the gauge reader
(only when locked), and the microphone peak (only with audio). A value the app cannot know
is left out, so its check stays `pending` ("waiting for …") instead of passing on a guess.

**Run.** `session/run` runs the test's mapped suite through the same path as the Suites tab
(`program.preflight` of every test before motion, `Executor.run_suite` inside the kernel's
program limits; refused while another suite or a job runs, when the dial is not in view for
dial steps, when the watchdog is tripped, or unhomed / in alarm for tests that move).
- `mode: "sim"`: only on a `--sim` server, after the plan check passed; agents may ask. The
  result is kept as the session's `sim_run`; it never stands in for the real run.
- `mode: "real"`: a person only (agent header → 403), only in phase `real_run` (after a named
  person's approval). When it finishes the run folder is submitted to the session: the
  analysis runs and the session moves to `review` with proposals.
- A failed run or a failed analysis leaves the session in `real_run` with `retryable: true`,
  `attempts`, `error` and `last_run`: fix the setup and run again, or abort.
- Tests that are not suites (job, gaugetest, query, operator) answer 409 naming where to
  run them (Control / Gauge panel) and how to submit the result.

Task progress is the planned seconds of finished steps over the planned seconds of the run
(each test's preflight `est_s` spread over its steps); `eta_s` is the planned time still to
go; `stage` names the test and step, and says when the executor is waiting on a prompt.

```text
POST /api/learn/shapeoko-4xl/session/run {"mode": "real"}
-> 202 {"task": "3f1c0a9e2b71", "state": "running", "planned_s": 68.4}
GET /api/learn/tasks/3f1c0a9e2b71
-> 200 {"id": "3f1c0a9e2b71", "kind": "learn-run", "state": "running", "progress": 0.41,
        "stage": "test 2/2 M2-reversal: step 7/40", "eta_s": 40.3, "elapsed_s": 31.2, …}
POST /api/learn/shapeoko-4xl/session/confirm {"item": "dial_indicator", "by": "bot"}   (X-Studio-Agent: bot)
-> 403 {"error": "a person must confirm setup steps at the machine (…)"}
```

## 14. Intent and optimize: `/api/intent/*`

Built by `tools/intent/api.py`. Outcomes in (features with tolerance, finish, priority),
plans out. Planning needs no approval; running the result goes through `job.run`.

| Method | Path | Body | Answer |
|---|---|---|---|
| GET | `/api/intent/profile?machine=` | | the fitted model the solver uses (+ fingerprint) |
| POST | `/api/intent/optimize` | `{job_spec, async?}` | per feature: `chosen`, `frontier[]`, each with `pins` |
| POST | `/api/intent/solve` | `{job_spec, async?}` | the plan: `plan_id`, `predicted_time_s`, features with segments, explain records, pin reports |
| POST | `/api/intent/emit` | `{plan, name, overwrite?, async?}` | job folders written (DFM-checked) |
| GET | `/api/intent/tasks` · `/api/intent/tasks/<id>` | | task list; one task |
| POST | `/api/intent/tasks/<id>/cancel` | | the task (`cancelled` once the worker notices) |

**job_spec** (`tools/intent/spec.py`; the MCP schema `agentapi/schemas.py:JobSpec`):
`{name, machine, stock: {x, y, z, material: "6061"|"1018"}, tools: ["102", "201", …],
defaults?: intent, features: [{id, kind, geometry, depth, intent?, pin?, options?}]}`.
- `kind`: `pocket`, `bore`, `slot`, `profile`, `face`, `engrave`, `vcarve`, `chamfer`.
  Geometry: pocket/face/vcarve/profile `rect | polygon` (vcarve also `text` + `cap_height`);
  bore `cx, cy, dia`; slot `a, b`; engrave/chamfer `paths | rect | polygon | text`. Face may
  omit geometry (the whole stock).
- `options`: profile `{side: "outside"|"inside", tabs: {count, width, height}, lead: {in: "ramp",
  out: "retrace"}, climb}`; chamfer `{width}` (depth then follows from the V angle).
- `intent`: `{tolerance_mm, finish: "rough"|"standard"|"fine"|{ra_um}, priority, keep_out, max_tool_wear}`.
  `priority`: `time` = fastest plan inside tolerance; `balanced` (default) = the fastest plan
  that keeps ≥ 25 % of the tolerance spare, among plans at most 2× the fastest (if none keeps
  25 %, the one with most margin in that window); `accuracy` = most margin; `tool_life` = least wear.
- `pin`: any of `{tool, dial, ap, ae, strategy, feed}`. Pinned values are honoured; the
  feature's `pins` report says what they cost against the unpinned choice
  (`{time_s, pred_error_mm, tool_wear, text}`) or refuses with the reason (tolerance,
  chatter, chip thinning, feed over the model's ceiling …). Every optimize `chosen` and
  frontier point carries `pins` to send back.

**Async.** With `"async": true` the call returns 202 `{"task", "state"}` at once (a bad
spec is still a 400). `GET /api/intent/tasks/<id>` →
`{"state": "running"|"done"|"failed"|"cancelled", "progress": 0..1, "stage", "msg", "eta_s",
"elapsed_s", "result"|"error"}`. `progress` counts real work (sweep combinations, then
engagement-map moves); `eta_s` comes from the measured rate so far (null below 2 %).

**Emit never re-solves.** It takes the `plan` object solve returned; the server checks its
`plan_id` against the plan's own fingerprint (an edited plan is refused), that it still holds
that plan (a restart forgets them: solve again), and that the machine profile has not changed
since solving. A name that exists gets `-2`, `-3` … unless `"overwrite": true`. On a `--sim`
server jobs are written under `sim-runs/jobs/sim-<date>/<name>/`; the runner there lists the
real repo jobs read-only (linked by date) plus the simulator's posts; `REPO/jobs` is never
written.

```text
POST /api/intent/solve {"job_spec": {…audit default job…}, "async": true}
-> 202 {"task": "a91c2e…", "state": "running"}
GET /api/intent/tasks/a91c2e…
-> 200 {"state": "running", "progress": 0.37, "stage": "engagement 2,400/6,500 moves", "eta_s": 1.4, …}
-> 200 {"state": "done", "progress": 1.0, "result": {"plan_id": "5d0e…", "predicted_time_s": 482.1, …}}
POST /api/intent/emit {"plan": {…the result…}, "name": "setup1"}
-> 200 {"jobs": [{…job.json meta, dfm_ok…}], "dir": "…/sim-runs/jobs/sim-2026-12-20/setup1", "name": "setup1",
        "renamed": false, "job_ids": ["sim-2026-12-20/setup1"], "sim": true}
```

## 15. CAM documents: `/api/cam/docs`

The Design/Manufacture document (`tools/studio/js/ws/doc.js` format), stored server-side in
`REPO/cam-docs/<name>.json` (`--sim`: `sim-runs/cam-docs`). Names: `^[a-z0-9][a-z0-9_-]{0,63}$`.

| Method | Path | Body | Answer |
|---|---|---|---|
| GET | `/api/cam/docs` | | `{"docs": [{name, rev, saved, saved_by, setups, features}]}` |
| GET | `/api/cam/docs/<name>` | | `{"schema": 1, "name", "rev", "saved", "saved_by", "doc"}` |
| PUT | `/api/cam/docs/<name>` | `{"doc": <document>, "base_rev"?: n}` | the stored envelope (`rev` + 1) |
| DELETE | `/api/cam/docs/<name>` | | `{"deleted": name}` |

The document is validated (version 1, 1–50 setups each with `stock` and `features`, every
feature with `id` and `kind`, ≤ 2000 features, ≤ 4 MB). With `base_rev`, a save over a newer
revision is refused 409 (someone else saved since). PUT and DELETE bodies are JSON like POST.

## 16. Tool library: `/api/tools`

`GET /api/tools` → `{"tools": [{key, label, kind: "flat"|"ball"|"vee", dia, flutes, stickout,
angle?, chart, plans: [feature kinds it can cut]}], "source": "tools/cam/tools.py"}`;
`GET /api/tools/<key>` one tool. This is the one tool table: the UI, the solver and the job
writers all read `cam/tools.py` (#101 is the ball end mill; #301/#302 are the V-bits).

## 17. Static pages

| Path | What |
|---|---|
| `/` | the original jog/run page (`tools/jog.html`) |
| `/twin/` | the twin page (`tools/twin/`) |

## 18. Studio: settings, machines, assistant and the guide pane

Served by `tools/studioapi/` (mounted by gserve before the agent routes). One set of settings
per install: `$STUDIO_SETTINGS`, else `studio-data/settings.json` under the data root (setup
answers, equipment, tools, the assistant; `studio-data/tester/` holds consent and the install
id). On the simulator, its machine list and jobs (`machines`, `active_machine`, `open_jobs`,
`recent_jobs`) are kept apart in `sim-runs/studio/settings.json`, since they name profiles
and job documents that exist only there.

| Method | Path | Body | Answer |
|---|---|---|---|
| GET | `/api/studio/settings` | | `{version, first_run_done, goals[], machines[{id, name, kind, connection}], active_machine, equipment[], tools[], assistant{enabled, require_token, token}, recent_jobs[{name, title}], open_jobs[]}` |
| POST | `/api/studio/settings` **[human]** | any of the keys above (`assistant` takes `{enabled?, require_token?}`; the token is made by the server) | the settings |
| GET | `/api/assistant` | | `{enabled, require_token, token, agents[{name, last_seen, job}], url, tools_dir, sim}` |
| POST | `/api/assistant/token` **[human]** | | a new pairing token (the old one stops working) |
| GET | `/api/discover` | | `{serial[{device, status: found\|in-use\|not-probed\|no-answer, family?, version?, banner?, why?}], this_server{sim, machine, connected}, network{mdns, note}, platform}` |
| POST | `/api/discover/bridge` | `{host, port}` | `{ok, health?}` or `{ok: false, error}` (GET `/health` on a LinuxCNC bridge) |
| GET | `/api/studio/library` | | community and template profile files |
| POST | `/api/studio/machines` **[human]** | `{from: "this-server"}` \| `{from: "library", key}` \| `{from: "file", file}` \| `{from: "serial", name, port, firmware, kind}` \| `{from: "bridge", name, kind, host, port_number}` | the settings plus `added` |
| POST | `/api/studio/machines/<id>/remove` **[human]** | | the settings |
| GET | `/api/studio/machines/<id>/page[?goals=a,b]` | | `{capabilities{params[{key, value, unit, confidence, sigma, source, date, age_days}], coverage}, next{tests[{id, title, why, minutes, cuts_metal, blocked_by, for_goals, missing_equipment, score}]}, history[]}` |
| GET | `/api/studio/machines/<id>/export` | | a profile file (`format: "studio-machine-profile"`, version 1) |
| POST | `/api/studio/machines/<id>/check` | `{job, title, features[{feature, what, nominal_mm, tolerance_mm, predicted_error_mm, measured_mm, error_mm, ok}]}` | `{recorded, in_tolerance}`: a `part-check` evidence line in the machine's history (no profile value changes) |
| POST | `/api/studio/gcode` | `{name, text, reviewed_by?}` | `{id, dir, segments, dfm_ok, note}`: a G-code file filed as a job; without `reviewed_by` (agents cannot set it) it is air-cut only |
| GET | `/api/studio/capabilities` | | `{step_import, sim}` |
| POST | `/api/studio/import/step` | `{name, data_b64}` | a 2.5D draft (below) from a STEP file; needs the optional `step` extra (`uv sync --extra step`, build123d) |
| GET | `/api/guide/<job>[?since=id&wait=s]` | | `{job, entries[{id, t, from: user\|agent\|studio, agent?, kind: message\|question\|action, text, options?, answer_to?}], last, agents}`; an agent sees only the person's entries |
| POST | `/api/guide/<job>/post` | `{text, kind?, options?, answer_to?}` | the entry; an agent's post with `options` is a question card |
| POST | `/api/jobs/<job>/draft` | `{draft, base_rev?}` | the job document with the drafted part (replaces the part; later steps marked stale) |

Discovery never moves anything and never resets a controller: it opens a USB serial port only
when no other process holds it, with DTR/RTS low, reads, sends `$I` and reads to `ok`. A port
held by Studio's own port holder (portd, gserve) is reported `in use by Studio's port holder`;
a `--sim` server never opens a physical port.

A draft (also the MCP tool `studio_draft_part`, schema `DraftPart` in `agentapi/schemas.py`):

```json
{"thickness": 6, "material": "6061", "outline": {"rect": [80, 50]},
 "holes": [{"x": 15, "y": 15, "dia": 6, "matters": "fit"}],
 "pockets": [{"rect": [30, 20, 50, 35], "depth": 2}],
 "slots": [{"a": [10, 40], "b": [40, 40], "depth": 1}],
 "text": [{"text": "STUDIO", "x": 18, "y": 25, "height": 6, "depth": 0.3}]}
```

`matters` is `fit` (±0.02 mm), `tolerance` (±0.05), `cosmetic` or `dontcare` (±0.2).

MCP tools for the guide pane: `studio_guide_post(job, text, options?, question?)`,
`studio_guide_read(job, since?, wait_s?)`, `studio_draft_part(job, draft, base_rev?)`.

## 19. The setup assistant and an agent: `/api/setup/*`

Every setup (first run, add a machine, job setup, each Learn test) runs on one runner in the
page (`tools/studio/js/ui/setup.js`). The page reports its snapshot on every change and runs an
agent's command by calling the runner verb its button calls; `agentapi/setup_relay.py` decides
what an agent may do.

| Route | Who | What |
|---|---|---|
| `GET /api/setup/status` | agent | flow, step, title, line, options, selected, field, status, error, reading, `continue_needs`, labels, `agent_may` (per verb: `true` or the reason it is the person's) |
| `POST /api/setup/act {verb, arg?}` | agent | one verb; waits up to 8 s for the page; 403 with the reason when refused, 409 when the page changed first or none is open |
| `GET /api/setup/help?since=&wait=` | agent | Get help presses, each with the page as it was |
| `POST /api/setup/state {snapshot, open, stamp}`, `GET /api/setup/commands?wait=`, `POST /api/setup/result`, `POST /api/setup/help` | the page only (403 to agents) | the relay itself |

Refused to an agent: Continue on a confirm page in a flow that moves after it or ends in a cut
(bed clear, path clear, start the test, clamped, tool in), or that records the person's check
(Learn setup confirms); landing on a page that moves the machine or approves a run as the person,
through any pages that go on by themselves (Continue, Back, the skip link, goTo); Try again on a
page that moves; the page's move buttons; answers to a running test's questions; saving a test
result; consent to share data. The flows mark those pages (`moves`, `approves`, `human`,
`flow.cuts`); `test/setup_agent.test.mjs` fails when a Learn page that moves or approves is
not marked.

