"""HTTP routes for agent access, mounted into gserve's handler (gserve.make_handler calls
mount(app) once and hands each GET/POST to the router first).

Who is an agent: any request carrying the header `X-Studio-Agent: <name>` (the CLI and the
MCP server always send it). For such requests every route that moves the machine is refused
with 403 and a pointer to POST /api/approvals; a few human-only routes (hold-to-jog, re-arm,
suite runs that ask the operator for readings, approving) are refused outright. Requests
without the header are the UI's and pass through untouched: the page keeps working exactly
as before.

New routes (see docs/API.md):
  GET  /api/agent                      capabilities: gated actions, routes, namespaces
  GET  /api/agent/status               compact status (twin state + job + pending approvals)
  GET  /api/agent/wait?for=&id=&timeout_s=  one long poll until a job, simulation, test, task or approval ends (waits.py)
  GET  /api/approvals[?status=]        approval cards, newest first
  GET  /api/approvals/events           SSE stream: the pending list on every change
  GET  /api/approvals/<id>[?wait=s]    one card; wait = long-poll until it leaves pending
  POST /api/approvals                  {action, params, reason?, ttl_s?} -> 201 card
  POST /api/approvals/<id>/approve     human only; {confirm: true} for a real cut
  POST /api/approvals/<id>/deny        {why?}
  POST /api/approvals/preview          {action, params}: the dry run (checks + consequences), no card
  GET  /api/flow/next[?job=]           the job's step, what is done, what blocks the next, the tool to call
  GET  /api/sessions, /api/sessions/<day>/<session>/events?tail=N, /api/recordings
  POST /api/simulate {job_id?, mode, speed, max_lines?}; GET /api/simulate[/<id>]
  *    /api/learn/*, /api/intent/*     delegated to learn.api / intent.api when installed
  *    /api/cam/docs[/<name>]           CAM documents (intent.camdocs): GET, PUT, DELETE
  GET  /api/tools                       the tool library (intent.toolsapi, from cam/tools.py)
  POST /api/page/import                {name, data_b64, thickness_mm?, units?}: an SVG, DXF or STL read by the
                                       open OtterCNC window's own importers (page_relay.py); /api/page/work and
                                       /api/page/result are the page's side
  *    /api/setup/*                     the open setup page and an agent (setup_relay.py): status, act, help;
                                       an agent never starts motion, approves or confirms for the person there
"""
from __future__ import annotations

import importlib
import json
import time
from urllib.parse import parse_qs

from . import actions as _actions  # noqa: F401 - registers the gated actions
from . import sessions
from . import page_relay, setup_relay
from .approvals import ApprovalError, ApprovalStore, NotFound, PENDING, actions, state_hash
from .simulate import SimRefused, Simulations

AGENT_HEADER = "X-Studio-Agent"
API_VERSION = "1"
MAX_WAIT_S = 60.0
SSE_HEARTBEAT_S = 15.0
SSE_MAX_S = 3600.0

# agent POSTs that move the machine: refused, pointing at the approval action that does it
NEEDS_APPROVAL = {
    "/api/home": "home", "/api/unlock": "unlock", "/api/jog": "jog", "/api/move/step": "jog",
    "/api/move/run": "move (or demo)", "/api/job/run": "job.run", "/api/job/continue": "job.continue",
    "/api/job/resume": "motion.resume", "/api/motion/resume": "motion.resume",
    "/api/workzero/set": "workzero.set", "/api/job/zero": "workzero.set",
}
# The machine routes an agent may POST directly: stopping, planning (nothing moves) and loading a
# job. Every other machine route is refused for an agent, so a route added later is closed to
# agents until someone decides otherwise (hunt 2: /api/job/macro was missing from a deny-list).
AGENT_DIRECT = {
    "/api/stop", "/api/motion/hold", "/api/motion/abort", "/api/job/hold", "/api/job/abort", "/api/connect",
    "/api/move/plan", "/api/demo/plan", "/api/mdi/plan", "/api/job/load", "/api/job/unload", "/api/job/air",
    "/api/positions/save", "/api/positions/delete",
}
# agent POSTs that only a person at the machine may make
HUMAN_ONLY = {
    "/api/jog/hold": "hold-to-jog needs a held button",
    "/api/rearm": "re-arming after a trip is a person's call at the machine",
    "/api/suite/run": "suites prompt the operator for readings",
    "/api/gauge/run": "the gauge test pushes on a clamped gauge",
    "/api/job/checked": "only a person can say they checked an imported program (Control > G-code file)",
    "/api/prompt": "prompt answers are the operator's readings",
    "/api/camera/restart": "the camera belongs to the operator",
    "/api/audio/config": "the microphone belongs to the operator",
}
NAMESPACES = {"learn": "learn.api", "intent": "intent.api", "cam": "intent.camdocs", "tools": "intent.toolsapi",
              "materials": "intent.materialsapi", "linuxcnc": "controllers.lcnc_api",
              "haas": "controllers.haas_api", "getmore": "controllers.machine_guide"}


def agent_name(handler) -> str | None:
    v = (handler.headers.get(AGENT_HEADER) or "").strip()
    return v[:80] or None


class Router:
    def __init__(self, app) -> None:
        self.app = app
        self.approvals = ApprovalStore()
        self.sims = Simulations()
        self.setup = setup_relay.SetupRelay()
        self.page = page_relay.PageRelay()

    def get(self, h, path: str, query: str) -> bool:
        """True if the route was ours (and answered)."""
        try:
            return self._get(h, path, query)
        except (ValueError, TypeError) as exc:
            h._json(400, {"error": str(exc)})
            return True

    def post(self, h, raw_path: str, body) -> bool:
        try:
            return self._post(h, raw_path, body)
        except (ValueError, TypeError) as exc:
            h._json(400, {"error": str(exc)})
            return True

    def put(self, h, raw_path: str, body) -> bool:
        return self._other(h, "PUT", raw_path, body)

    def delete(self, h, raw_path: str) -> bool:
        return self._other(h, "DELETE", raw_path, None)

    def _other(self, h, method: str, raw_path: str, body) -> bool:
        """PUT / DELETE exist only for the namespaces (CAM documents)."""
        path, _, query = raw_path.partition("?")
        if not self._namespace(path):
            return False
        # the query too: /api/tools/<key>?machine=<id> edits a Haas's own tool (it was dropped, so
        # every edit of a Haas's tool said "no tool 'T5' in the library": Haas walk, 2026-12-23)
        self._delegate(h, method, path, {k: v[0] for k, v in parse_qs(query).items()}, body)
        return True

    # ------------------------------------------------------------ GET
    def _get(self, h, path: str, query: str) -> bool:
        q = {k: v[0] for k, v in parse_qs(query).items()}
        if path == "/api/agent":
            h._json(200, self.capabilities())
        elif path == "/api/agent/status":
            h._json(200, self.status())
        elif path == "/api/agent/wait":
            from . import waits
            try:
                h._json(200, waits.wait(self, q.get("for", ""), q.get("id") or None, float(q.get("timeout_s", 30))))
            except waits.WaitError as exc:
                h._json(404 if str(exc).startswith("no ") else 400, {"error": str(exc)})
        elif path == "/api/approvals":
            st = q.get("status")
            h._json(200, {"version": self.approvals.version,
                          "approvals": [a.card() for a in self.approvals.list(st)]})
        elif path == "/api/flow/next":
            from . import flow
            h._json(200, flow.next_step(self.app, q.get("job") or None, self.approvals))
        elif path == "/api/approvals/events":
            self._sse(h)
        elif path.startswith("/api/approvals/"):
            aid = path[len("/api/approvals/"):]
            try:
                wait = min(max(float(q.get("wait", 0)), 0.0), MAX_WAIT_S)
                a = self.approvals.wait(aid, wait) if wait else self.approvals.get(aid)
                h._json(200, a.card())
            except NotFound as exc:
                h._json(404, {"error": str(exc)})
            except ValueError:
                h._json(400, {"error": "wait: seconds"})
        elif path == "/api/sessions":
            h._json(200, sessions.list_sessions(self.app, int(q.get("limit", 50))))
        elif path.startswith("/api/sessions/") and path.endswith("/events"):
            sid = path[len("/api/sessions/"):-len("/events")]
            try:
                h._json(200, sessions.session_events(self.app, sid, int(q.get("tail", 200))))
            except FileNotFoundError:
                h._json(404, {"error": f"no session {sid!r}"})
            except ValueError as exc:
                h._json(400, {"error": str(exc)})
        elif path == "/api/recordings":
            h._json(200, sessions.list_recordings(self.app, int(q.get("limit", 50))))
        elif path.startswith("/api/setup/"):
            if not setup_relay.handle_get(self.setup, h, path, q, agent_name(h)):
                h._json(404, {"error": "not found"})
        elif path.startswith("/api/page/"):
            if not page_relay.handle_get(self.page, h, path, q, agent_name(h)):
                h._json(404, {"error": "not found"})
        elif path == "/api/simulate":
            h._json(200, {"simulations": self.sims.list()})
        elif path.startswith("/api/simulate/"):
            try:
                h._json(200, self.sims.get(path[len("/api/simulate/"):]))
            except LookupError as exc:
                h._json(404, {"error": str(exc)})
        elif self._namespace(path):
            self._delegate(h, "GET", path, q, None)
        else:
            return False
        return True

    # ------------------------------------------------------------ POST
    def _post(self, h, raw_path: str, body) -> bool:
        path = raw_path.partition("?")[0]
        agent = agent_name(h)
        if path == "/api/approvals":
            self._create(h, agent, body)
        elif path == "/api/approvals/preview":
            b = body if isinstance(body, dict) else {}
            try:
                h._json(200, self.approvals.dry_run(self.app, b.get("action"), b.get("params")))
            except ApprovalError as exc:
                h._json(409, {"error": str(exc)})
        elif path.startswith("/api/approvals/") and path.endswith(("/approve", "/deny")):
            aid, _, verb = path[len("/api/approvals/"):].rpartition("/")
            self._decide(h, agent, aid, verb, body if isinstance(body, dict) else {})
        elif path.startswith("/api/setup/"):
            if not setup_relay.handle_post(self.setup, self.app, h, path, body, agent):
                h._json(404, {"error": "not found"})
        elif path.startswith("/api/page/"):
            if not page_relay.handle_post(self.page, h, path, body, agent):
                h._json(404, {"error": "not found"})
        elif path == "/api/simulate":
            try:
                h._json(202, self.sims.start(self.app, body if isinstance(body, dict) else {}))
            except (SimRefused, ValueError, TypeError) as exc:
                h._json(409, {"error": str(exc)})
        elif self._namespace(path):
            self._delegate(h, "POST", path, {k: v[0] for k, v in parse_qs(raw_path.partition("?")[2]).items()}, body)
        elif agent and path in NEEDS_APPROVAL:
            act = NEEDS_APPROVAL[path]
            h._json(403, {"error": f"{path} moves the machine: an agent needs a human's approval. "
                                   f"POST /api/approvals {{\"action\": \"{act.split()[0]}\", \"params\": {{...}}}} "
                                   f"and a person approves it in OtterCNC.",
                          "needs_approval": True, "action": act})
        elif agent and path in HUMAN_ONLY:
            h._json(403, {"error": f"{path} is for a person at the machine: {HUMAN_ONLY[path]}",
                          "human_only": True})
        elif agent and path.startswith("/api/") and path not in AGENT_DIRECT:
            h._json(403, {"error": f"{path} changes the machine and is for a person in OtterCNC, not an assistant",
                          "human_only": True})
        else:
            return False
        return True

    def _create(self, h, agent: str | None, body) -> None:
        if not isinstance(body, dict):
            h._json(400, {"error": "body: {action, params, reason?, ttl_s?}"})
            return
        who = agent or body.get("requested_by") or "unnamed client"
        try:
            a = self.approvals.create(self.app, body.get("action"), body.get("params"), who,
                                      body.get("reason"), body.get("ttl_s"))
        except (ApprovalError, ValueError, TypeError, KeyError, RuntimeError) as exc:
            # RuntimeError covers Busy/SafetyAbort refusals raised while previewing
            h._json(409, {"error": str(exc)})
            return
        h._json(201, a.card())

    def _decide(self, h, agent: str | None, aid: str, verb: str, body: dict) -> None:
        if agent:
            h._json(403, {"error": "approvals are decided by a person in OtterCNC, not by an agent",
                          "human_only": True})
            return
        who = str(body.get("by") or "studio user")
        try:
            if verb == "deny":
                a = self.approvals.deny(aid, who, body.get("why"))
            else:
                a = self.approvals.approve(self.app, aid, who, body)
        except NotFound as exc:
            h._json(404, {"error": str(exc)})
            return
        except ApprovalError as exc:
            h._json(409, {"error": str(exc)})
            return
        h._json(200 if a.status in ("executed", "denied") else 409, a.card())

    # ------------------------------------------------------------ helpers
    def capabilities(self) -> dict:
        return {"api_version": API_VERSION, "agent_header": AGENT_HEADER,
                "actions": {k: {"describe": a.describe, "params": a.params_schema} for k, a in actions().items()},
                "needs_approval": NEEDS_APPROVAL, "human_only": sorted(HUMAN_ONLY), "direct": sorted(AGENT_DIRECT),
                "namespaces": {ns: self._ns_available(ns) for ns in NAMESPACES},
                "approval_ttl_s": 120,
                "setup": {"status": "GET /api/setup/status", "act": "POST /api/setup/act {verb, arg?}",
                          "help": "GET /api/setup/help?since=&wait=", "verbs": list(setup_relay.VERBS)}}

    def status(self) -> dict:
        app = self.app
        tw = app.twin.state()
        job = app.job_status() if hasattr(app, "job_status") else app.jobs.status()  # with the Cut page's gates
        pend = self.approvals.list(PENDING)
        return {"t": time.time(), "machine": {k: tw.get(k) for k in (
                    "state", "connected", "homed", "mpos", "wpos", "work_zero", "busy", "motion", "last_motion",
                    "tripped", "alarm", "feed_override", "status_age_s")},
                "job": {k: job.get(k) for k in ("loaded", "id", "dfm_ok", "imported", "air_mm", "running", "progress",
                                                "air_done", "check", "gates")},
                "suite": {k: app.ex.state.get(k) for k in ("running", "suite", "test", "msg")},
                "prompt": app.prompt, "state_hash": state_hash(app),
                "approvals": {"pending": len(pend), "ids": [a.id for a in pend]},
                "log": app.svc.st.log[-8:]}

    def _sse(self, h) -> None:
        h.send_response(200)
        h.send_header("Content-Type", "text/event-stream")
        h.send_header("Cache-Control", "no-store")
        h.end_headers()
        end = time.monotonic() + SSE_MAX_S
        ver = -1
        try:
            while time.monotonic() < end:
                if ver != self.approvals.version:
                    ver = self.approvals.version
                    data = json.dumps({"version": ver, "pending": [a.card() for a in self.approvals.list(PENDING)]},
                                      default=str)
                    h.wfile.write(f"event: approvals\ndata: {data}\n\n".encode())
                else:
                    h.wfile.write(b": ping\n\n")
                h.wfile.flush()
                self.approvals.wait_change(ver, SSE_HEARTBEAT_S)
        except (BrokenPipeError, ConnectionResetError):
            return

    @staticmethod
    def _namespace(path: str) -> str | None:
        for ns in NAMESPACES:
            if path == f"/api/{ns}" or path.startswith(f"/api/{ns}/"):
                return ns
        return None

    @staticmethod
    def _module(ns: str):
        try:
            return importlib.import_module(NAMESPACES[ns])
        except ImportError:
            return None

    def _ns_available(self, ns: str) -> bool:
        mod = self._module(ns)
        return mod is not None and callable(getattr(mod, "handle", None))

    def _delegate(self, h, method: str, path: str, query: dict, body) -> None:
        """learn.api / intent.api: handle(app, method, path, query, body, agent) -> (code, obj)
        or None (not theirs). Their motion must go through approvals (register_action)."""
        ns = self._namespace(path)
        mod = self._module(ns)
        fn = getattr(mod, "handle", None) if mod is not None else None
        out = None
        if callable(fn):
            try:
                out = fn(self.app, method, path, query, body, agent_name(h))
            except Exception as exc:  # noqa: BLE001 - their bug must not take the server down
                h._json(500, {"error": f"{ns}: {exc!r}"})
                return
        if out is None:
            h._json(404, {"error": "not available on this server", "namespace": ns})
            return
        code, obj = out
        h._json(code, obj)


def mount(app) -> Router:
    """Attach (once) and return the router for this app."""
    r = getattr(app, "agentapi", None)
    if r is None:
        r = Router(app)
        app.agentapi = r
    return r
