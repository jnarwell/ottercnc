"""What the assistant is doing right now, announced to the page as it happens.

Every agent request passes studioapi.Router.gate(); that is where record() is called, so this is
the agent API's own request handling, not a second log. The MCP server names the tool it is
running in X-Studio-Tool (agentapi.client), so one tool call that makes several requests reads as
one line; a client without the header (the CLI, plain HTTP) is described from its route.

Each event: {id, t, agent, tool, method, path, text, target, status, code}
  target: {kind: "job" | "control" | "machine" | "setup" | "approval" | "none",
           job?, step?, feature?, machine?, plan?, approval?, action?}
  status: "running" until the reply is sent (finish()), then "ok" or "refused".
The page reads snapshot() from GET /api/status (polled every 250 ms): the corner tag shows the
latest event, and with Follow on the page goes to its target (studio/js/ui/agentfollow.js).
"""
from __future__ import annotations

import re
import threading
import time
from collections import deque
from urllib.parse import parse_qs

TOOL_HEADER = "X-Studio-Tool"
KEEP = 40            # events kept
SHOWN = 12           # events in a snapshot
ACTIVE_S = 30.0      # the tag shows while the latest event is this recent
RUNNING_S = 120.0    # or still running (a long poll, a long plan); a stream never finished stops counting
MERGE_S = 30.0       # the same tool on the same route again within this: the same line
NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
TOOL = re.compile(r"^[a-z][a-z0-9_]{0,63}$")

# requests that say nothing a person would want to watch: the MCP server's heartbeat and polls
QUIET = {("GET", "/api/agent"), ("GET", "/api/agent/status"), ("GET", "/api/twin/state"), ("GET", "/api/setup/help")}

# tool -> (the line shown, the step of the job it works on)
TOOLS = {
    "studio_next_step": ("Checking the next step", None),
    "studio_preview_action": ("Checking what an action would do", None),
    "studio_status": ("Reading the machine status", None),
    "studio_machines": ("Reading the machines", None),
    "studio_machine_model": ("Reading the machine model", None),
    "studio_capabilities": ("Reading what it may do", None),
    "studio_positions": ("Reading saved positions", None),
    "studio_positions_edit": ("Editing a saved position", None),
    "studio_fixtures": ("Reading the stock and clamps", None),
    "studio_set_work_zero": ("Asking to set work zero", None),
    "studio_jobs": ("Listing programs", None),
    "studio_load_job": ("Loading a program", None),
    "studio_unload_job": ("Unloading the program", None),
    "studio_set_air_offset": ("Setting the air cut height", None),
    "studio_job_check": ("Checking the loaded program", None),
    "studio_job_path": ("Reading the toolpath", None),
    "studio_demos": ("Reading the demos", None),
    "studio_plan_move": ("Planning a move", None),
    "studio_plan_demo": ("Planning a demo", None),
    "studio_mdi": ("Planning an MDI line", None),
    "studio_simulate_job": ("Simulating the program", None),
    "studio_simulation": ("Reading a simulation", None),
    "studio_request_motion": ("Asking you to approve motion", None),
    "studio_request_change": ("Asking you to approve a change", None),
    "studio_approval_status": ("Waiting for your decision", None),
    "studio_list_approvals": ("Reading approvals", None),
    "studio_hold": ("Feed hold", None),
    "studio_stop": ("STOP", None),
    "studio_connect": ("Connecting to the machine", None),
    "studio_stops": ("Reading the recorded stops", None),
    "studio_camera_snapshot": ("Looking through the camera", None),
    "studio_sound": ("Listening to the machine", None),
    "studio_sessions": ("Reading recorded sessions", None),
    "studio_session_events": ("Reading a session", None),
    "studio_recordings": ("Reading recordings", None),
    "studio_tools": ("Reading the tool library", None),
    "studio_tool_library": ("Working in the tool library", None),
    "studio_materials": ("Reading materials", None),
    "studio_cam_docs": ("Listing jobs", None),
    "studio_cam_doc_get": ("Reading the job", None),
    "studio_cam_doc_put": ("Editing the job", "part"),
    "studio_guide_post": ("Writing to you", None),
    "studio_guide_read": ("Reading your replies", None),
    "studio_draft_part": ("Drafting the part", "part"),
    "studio_edit_feature": ("Editing a feature", "part"),
    "studio_step_import": ("Reading a STEP model", "part"),
    "studio_gcode_import": ("Bringing in a G-code file", None),
    "studio_plan_job": ("Planning the job", "plan"),
    "studio_plan_details": ("Reading a plan", "plan"),
    "studio_write_program": ("Writing the program", "setup"),
    "studio_intent_optimize": ("Planning the job", "plan"),
    "studio_intent_solve": ("Planning the job", "plan"),
    "studio_intent_emit": ("Writing the program", "setup"),
    "studio_intent_task": ("Waiting for the planner", "plan"),
    "studio_part_check": ("Recording measured features", "check"),
    "studio_machine_page": ("Reading the machine's page", None),
    "studio_get_more": ("Looking for more from this machine", None),
    "studio_learn_state": ("Reading Learn", None),
    "studio_learn_session": ("Working in Learn", None),
    "studio_setup_status": ("Reading the setup on screen", None),
    "studio_setup_act": ("Helping with the setup on screen", None),
    "studio_setup_help_requests": ("Reading your help requests", None),
}

ACTION_TEXT = {"home": "home the machine", "unlock": "unlock the controller", "jog": "jog", "move": "a move",
               "demo": "a demo", "job.run": "run the program", "job.continue": "continue the program",
               "motion.resume": "resume", "motion.feed": "change the feed", "workzero.set": "set work zero",
               "workzero.restore": "restore work zero", "keepout.add": "add a keep-out zone",
               "keepout.remove": "remove a keep-out zone", "machine.configure": "change the machine's configuration"}


def _job(v) -> str | None:
    return v if isinstance(v, str) and NAME.match(v) else None


def target_of(method: str, path: str, query: dict, body, tool: str | None) -> dict:
    """Where on the page this request acts. Only names and ids that the route itself carries."""
    b = body if isinstance(body, dict) else {}
    step = (TOOLS.get(tool or "") or (None, None))[1]
    parts = path.strip("/").split("/")  # ["api", ...]
    t: dict = {"kind": "none"}
    if path.startswith("/api/cam/docs/") and len(parts) >= 4:
        t = {"kind": "job", "job": _job(parts[3])}
    elif path.startswith("/api/guide/") and len(parts) >= 3:
        t = {"kind": "job", "job": _job(parts[2])}
    elif path.startswith("/api/jobs/") and len(parts) >= 4:
        t = {"kind": "job", "job": _job(parts[2])}
        what = parts[3]
        if what in ("features", "draft"):
            step = "part"
            fid = b.get("id")
            if what == "features" and b.get("op") in ("update", "mark") and isinstance(fid, str):
                t["feature"] = fid[:64]
        elif what == "spec":
            step = step or "plan"
    elif path == "/api/flow/next":
        j = _job(query.get("job"))
        t = {"kind": "job", "job": j} if j else {"kind": "control"}
    elif path in ("/api/move/plan", "/api/demo/plan", "/api/mdi/plan"):
        t = {"kind": "control", "plan": True}
    elif path.startswith("/api/job/") or path in ("/api/simulate", "/api/fixtures", "/api/positions/save",
                                                   "/api/positions/delete", "/api/connect"):
        t = {"kind": "control"}
    elif path == "/api/approvals" and method == "POST":
        act = b.get("action") if isinstance(b.get("action"), str) else None
        t = {"kind": "approval", "action": act}
    elif path.startswith("/api/approvals/") and method == "GET":
        t = {"kind": "approval", "approval": parts[2][:64] if len(parts) >= 3 else None}
    elif path.startswith("/api/studio/machines/") and len(parts) >= 4:
        t = {"kind": "machine", "machine": _job(parts[3])}
    elif path.startswith(("/api/learn/", "/api/getmore/")) and len(parts) >= 3 and parts[2] != "catalog":
        t = {"kind": "machine", "machine": _job(parts[2])}
    elif path.startswith("/api/setup/"):
        t = {"kind": "setup"}
    if t.get("kind") == "job":
        if not t.get("job"):
            t = {"kind": "none"}
        elif step:
            t["step"] = step
    return t


# A client that does not name its tool (the CLI, plain HTTP): described from the route, in the
# words the page uses. Never the path itself: the person reads this, not a log.
ROUTE_WORDS = [  # (path prefix, what a GET does, what a change does)
    ("/api/jobs/*/features", "Reading the part", "Editing the part"),
    ("/api/jobs/*/draft", "Reading the part", "Drafting the part"),
    ("/api/jobs/*/spec", "Reading the plan settings", "Changing the plan settings"),
    ("/api/jobs/", "Reading the job", "Working on the job"),
    ("/api/cam/docs", "Reading the job", "Editing the job"),
    ("/api/flow/next", "Checking the next step", "Checking the next step"),
    ("/api/move/plan", "Planning a move", "Planning a move"),
    ("/api/demo/plan", "Planning a demo", "Planning a demo"),
    ("/api/mdi/plan", "Planning an MDI line", "Planning an MDI line"),
    ("/api/simulate", "Simulating the program", "Simulating the program"),
    ("/api/connect", "Reading the connection", "Connecting to the machine"),
    ("/api/approvals", "Reading approvals", "Asking you to approve"),
    ("/api/positions", "Reading saved positions", "Editing a saved position"),
    ("/api/fixtures", "Reading the stock and clamps", "Editing the stock and clamps"),
    ("/api/job/", "Reading the loaded program", "Working with the loaded program"),
    ("/api/studio/machines", "Reading the machines", "Changing a machine"),
    ("/api/learn/", "Reading the tests", "Working in a test"),
    ("/api/getmore/", "Looking for more from this machine", "Working in Get more"),
    ("/api/setup/", "Reading the setup on screen", "Helping with the setup on screen"),
    ("/api/tools", "Reading the tool library", "Working in the tool library"),
    ("/api/stops", "Reading the recorded stops", "Reading the recorded stops"),
    ("/api/status", "Reading the machine status", "Reading the machine status"),
]


def _route_text(method: str, path: str) -> str:
    """'*' in a prefix stands for one path part (the job's name)."""
    parts = path.split("/")
    for pre, read, change in ROUTE_WORDS:
        want = pre.rstrip("/").split("/")
        head = parts[:len(want)]
        if len(head) == len(want) and all(w == "*" or w == p for w, p in zip(want, head)):
            return read if method == "GET" else change
    return "Reading OtterCNC" if method == "GET" else "Making a change in OtterCNC"


def text_of(method: str, path: str, tool: str | None, target: dict, body) -> str:
    if tool in TOOLS:
        base = TOOLS[tool][0]
    elif tool:
        base = tool.removeprefix("studio_").replace("_", " ").capitalize()
    else:
        base = _route_text(method, path)
    b = body if isinstance(body, dict) else {}
    if target.get("kind") == "approval" and target.get("action"):
        base = f"Asking you to approve: {ACTION_TEXT.get(target['action'], target['action'])}"
    elif tool == "studio_load_job" and isinstance(b.get("id"), str):
        base = f"Loading {b['id'][:60]}"
    if target.get("kind") == "job" and target.get("job") and tool not in ("studio_load_job",):
        base = f"{base} · {target['job']}"
    elif target.get("kind") == "machine" and target.get("machine"):
        base = f"{base} · {target['machine']}"
    return base[:120]


def _thin(path: list, most: int = 100) -> list:
    """At most `most` points of a planned path, to 0.1 mm: enough to draw and frame it."""
    pts = [p for p in path if isinstance(p, (list, tuple)) and len(p) >= 3
           and all(isinstance(v, (int, float)) for v in p[:3])]
    if len(pts) > most:
        step = (len(pts) - 1) / (most - 1)
        pts = [pts[round(i * step)] for i in range(most)]
    return [[round(float(v), 1) for v in p[:3]] for p in pts]


class Activity:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._events: deque[dict] = deque(maxlen=KEEP)
        self._seq = 0      # every change
        self._next = 0     # event ids

    def record(self, agent: str, method: str, raw_path: str, body=None, tool: str | None = None) -> int | None:
        """An agent request, as it arrives. Returns the event id (finish() it with the reply)."""
        path, _, qs = raw_path.partition("?")
        tool = tool if isinstance(tool, str) and TOOL.match(tool) else None
        if not tool and (method, path) in QUIET:   # with a tool, the assistant asked for it: shown
            return None
        query = {k: v[0] for k, v in parse_qs(qs).items()}
        target = target_of(method, path, query, body, tool)
        text = text_of(method, path, tool, target, body)
        now = time.time()
        with self._lock:
            last = self._events[-1] if self._events else None
            if (last and tool and last["agent"] == agent and last["tool"] == tool
                    and now - last["t"] <= MERGE_S and (last["path"] == path or target["kind"] in ("none", last["target"]["kind"]))):
                # one tool call, several requests (a settings read, then the edit): keep the most specific place
                if target["kind"] != "none":
                    last["target"] = {**last["target"], **{k: v for k, v in target.items() if v is not None}}
                    last["text"] = text
                last.update(t=now, path=path, method=method, status="running", code=None)
                self._seq += 1
                return last["id"]
            self._next += 1
            self._seq += 1
            ev = {"id": self._next, "t": round(now, 3), "agent": agent, "tool": tool, "method": method, "path": path,
                  "text": text, "target": target, "status": "running", "code": None}
            self._events.append(ev)
            return ev["id"]

    def text(self, ev_id: int | None) -> str | None:
        with self._lock:
            ev = next((e for e in reversed(self._events) if e["id"] == ev_id), None) if ev_id else None
            return ev["text"] if ev else None

    def finish(self, ev_id: int, code: int, reply=None) -> None:
        """The reply went out: ok or refused, and what the reply named (a new feature, the approval)."""
        with self._lock:
            ev = next((e for e in reversed(self._events) if e["id"] == ev_id), None)
            if ev is None:
                return
            ev["code"] = int(code)
            ev["status"] = "ok" if code < 400 else "refused"
            if isinstance(reply, dict) and code < 400:
                t = ev["target"]
                f = reply.get("feature")
                if t.get("kind") == "job" and isinstance(f, dict) and isinstance(f.get("id"), str):
                    t["feature"] = f["id"][:64]
                if t.get("plan") and isinstance(reply.get("path"), list):
                    t["path"] = _thin(reply["path"])   # the page draws and frames the planned motion
                if t.get("kind") == "approval" and isinstance(reply.get("id"), str):
                    t["approval"] = reply["id"][:64]
                    if not t.get("action") and isinstance(reply.get("action"), str):
                        t["action"] = reply["action"]
            if code >= 400 and isinstance(reply, dict) and isinstance(reply.get("error"), str):
                ev["error"] = reply["error"][:200]
            self._seq += 1

    def snapshot(self) -> dict:
        now = time.time()
        with self._lock:
            evs = [dict(e, target=dict(e["target"])) for e in list(self._events)[-SHOWN:]]
            last = evs[-1] if evs else None
            return {"seq": self._seq, "events": evs,
                    "active": bool(last and (now - last["t"] <= ACTIVE_S
                                            or (last["status"] == "running" and now - last["t"] <= RUNNING_S)))}
