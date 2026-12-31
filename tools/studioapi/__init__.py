"""Studio's own routes (the new flow: first run, machines, jobs, the assistant integration).
Mounted by gserve.make_handler before agentapi's router: each GET/POST/PUT/DELETE is offered to
gate() first (the AI assistant switch and pairing token for agent requests), then to get()/post().

  GET  /api/studio/settings                    the user's settings (studioapi/settings.py)
  POST /api/studio/settings {field: value}     validated patch
  GET  /api/assistant                          switch, pairing token, connected assistants, how to connect
  POST /api/studio/launch                      a one-time link that signs another window in (person only)
  POST /api/assistant/token                    a new pairing token (the old one stops working)
  GET  /api/terminal, POST /api/terminal/{start,restart,run}, GET /api/terminal/ws
                                               the terminal for the person's own Claude Code (terminal.py;
                                               the person only: never an agent or another program)
  GET  /api/desktop                            inside the app? and which machine it runs (simulator or usb)
  POST /api/assistant/install                  add OtterCNC to Claude Desktop's MCP servers (person only)
  POST /api/desktop/machine {machine}          ask the app to restart on the other machine (person only)
  POST /api/desktop/pick-folder {start?}       the app's native folder chooser (person only): {path}, null if cancelled
  POST /api/report {said, job?, part?}         a problem report as text and a GitHub link (person only; sends nothing)
  GET  /api/desktop/updates                    this build's version and the update switch (person only)
  POST /api/desktop/updates/check              the app's "Check for Updates" (person only): {result, version?, text?}
  POST /api/desktop/updates/auto {on}          the "Check for Updates at Launch" switch (person only)
  GET  /api/discover                           serial controllers (read-only probe), this server's machine
  POST /api/discover/bridge {host, port}       a LinuxCNC studio-bridge at that address?
  GET  /api/studio/library                     starting templates (a template per kind + shipped files)
  GET  /api/studio/bundle                      every machine's profile file + the tool library, one file
  POST /api/studio/machines {from, ...}        add a machine (this-server | library | file | url | serial | bridge)
  GET|POST /api/studio/machines/<id>/configuration   its model's size, spindle and add-ons; POST {key, config}
                                               re-applies the values they set (a measured value is kept)
  GET|POST /api/studio/machines/<id>/probe     the probe entry (none | bitsetter | touch-plate); probing stays off
  POST /api/studio/machines/<id>/remove        take it off the user's list (the profile stays)
  GET  /api/studio/machines/<id>/page          capabilities, next tests for the user's goals, history
  GET  /api/studio/machines/<id>/export        the profile file
  POST /api/studio/machines/<id>/check {job, title, features[]}  measured vs predicted -> profile history
  GET  /api/studio/machines/<id>/rules         its keep-out zones and home checklist (none / generic by default)
  POST /api/studio/machines/<id>/keep-out {name, why?, x?, y?, z?}   add a zone, or replace the one of that name
  POST /api/studio/machines/<id>/keep-out/<name>/remove
  POST /api/studio/machines/<id>/home-checklist {items: [..]}   ([] = the generic list)
  POST /api/studio/gcode/preview {name, text}  the transform (spindle/tool/inch/home lines rewritten), nothing written
  POST /api/studio/gcode {name, text, approved_by?|reviewed_by?, source_sha256?}   a G-code file as a runnable job
       (a file with changes needs a person's approved_by + the previewed source_sha256; that is its review)
  GET  /api/studio/capabilities                optional features this server has (STEP import)
  POST /api/studio/import/step {name, data_b64}       STEP -> 2.5D draft (needs build123d)
  GET  /api/guide/<job>[?since=&wait=]         the job's guide entries
  POST /api/guide/<job>/post {text, kind?, options?, answer_to?}
  POST /api/jobs/<job>/draft {draft, base_rev?}       agent-drafted part into the job document
  GET  /api/jobs/<job>/spec[?priority=&setup=]        a setup (default the first) as the planner's job_spec (as the Plan step builds it)
  GET  /api/tester                             build, intake answers, sharing + consent, install id
  POST /api/tester/intake {field: value}       first-run intake answers (tester.py)
  POST /api/tester/sharing {on}                the person's data-sharing choice (records consent)
  POST /api/tester/event {name, detail?}       an app usage event (queued only when sharing is on)
  GET  /api/tester/plan/<id>                   the plan made for this tester on this machine
  POST /api/tester/plan/<id>/dismiss {dismissed}   the plan stops being the machine's first screen
  GET  /api/tester/sent                        "What we sent": each batch with its time and contents
  POST /api/jobs/<job>/features {op, ..., base_rev?}  add / update / mark / remove a feature (features.py)
"""
from __future__ import annotations

import json
import secrets
import threading
import time
from http.cookies import CookieError, SimpleCookie
from pathlib import Path
from urllib.parse import parse_qs

from . import settings as S

AGENT_HEADER = "X-Studio-Agent"
SESSION_COOKIE = "studio_ui"
UNIDENTIFIED = "unidentified local process"
STEP_MISSING = ("This copy of OtterCNC runs from source without STEP support (the downloaded app has it): "
                "use a DXF, SVG or STL here.")
GATED_READS = ("/api/agent", "/api/assistant", "/api/approvals", "/api/studio/settings", "/api/guide", "/api/tester",
               "/api/setup", "/api/terminal")
TOKEN_HEADER = "X-Studio-Token"
LAUNCH_PARAM = "launch"
MAX_LAUNCH_TOKENS = 16
# a page asked for without the person's session (a program, or an old or copied link)
NO_SESSION_HTML = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>OtterCNC</title>
<style>body{{font:15px -apple-system,system-ui,sans-serif;margin:15vh auto;max-width:34em;padding:0 1em;color:#222}}
h1{{font-size:20px}}</style></head><body><h1>Open OtterCNC from the app</h1>
<p>{why} This page only opens from the window OtterCNC opens itself.</p>
<p>Quit OtterCNC and open it again.</p></body></html>"""


def _agent(h) -> str | None:
    v = (h.headers.get(AGENT_HEADER) or "").strip()
    return v[:80] or None



def _sim_short(own: dict) -> str:
    """The header's name for a simulated machine: its size's short name ("Shapeoko 5 Pro 2x2"),
    else the preset's ("Haas VF-2"), else the machine's own name."""
    from . import profiles as PR
    pid = own.get("preset") or ""
    try:
        from simmachine import spec as SS
        d, o, _f = SS._find(pid)
        if o and o.get("short"):
            return o["short"]
        key = (d.get("profile") or {}).get("id") or ""
        size = next((x for ax in (d.get("configure") or {}).get("axes") or [] if ax.get("key") == "size"
                     for x in ax.get("options") or [] if x.get("id") == key or x.get("value") == ax.get("default")), None)
        if size and size.get("short"):
            return size["short"]
    except Exception:  # noqa: BLE001 - a name; the machine works without it
        pass
    return PR.SHORT_NAMES.get(pid, (own["name"],))[0]

class Router:
    def __init__(self, app) -> None:
        self.app = app
        from intent import camdocs
        from .guide import Guide
        self.guide = Guide(lambda: camdocs.root_for(app))
        from .activity import Activity
        self.activity = Activity()   # what the assistant is doing now: GET /api/status carries it to the page
        # The person's credential: a per-launch secret held as an HttpOnly SameSite=Strict cookie.
        # It is never handed to a plain GET of a page. The app's own window (or the browser tab it
        # opens) loads launch_url(), whose one-time token is exchanged for the cookie and then
        # forgotten, so another program that only talks HTTP to this port never gets it.
        self.ui_session = secrets.token_urlsafe(32)
        self._launch: dict[str, float] = {}  # unused one-time links, oldest first
        self._launch_lock = threading.Lock()

    def session_cookie(self) -> str:
        return f"{SESSION_COOKIE}={self.ui_session}; Path=/; HttpOnly; SameSite=Strict"

    def launch_url(self, base: str, page: str = "/studio/") -> str:
        """A one-time link that signs the window that opens it in as the person (base: http://host:port)."""
        tok = secrets.token_urlsafe(32)
        with self._launch_lock:
            if len(self._launch) >= MAX_LAUNCH_TOKENS:  # unused links from earlier windows: oldest go
                self._launch.pop(next(iter(self._launch)))
            self._launch[tok] = time.time()
        return f"{base.rstrip('/')}{page}?{LAUNCH_PARAM}={tok}"

    def exchange_launch(self, h, path: str, query: str) -> bool:
        """GET <page>?launch=<token>: a valid unused token becomes the session cookie (303 to the
        page without the token); any other token is refused. True when answered."""
        vals = parse_qs(query).get(LAUNCH_PARAM)
        if not vals:
            return False
        tok = vals[0]
        with self._launch_lock:
            ok = self._launch.pop(tok, None) is not None
        if not ok:
            h._send_page(403, NO_SESSION_HTML.format(why="This link was already used or is from an earlier launch."))
            return True
        h.send_response(303)
        h.send_header("Location", path or "/studio/")
        h.send_header("Set-Cookie", self.session_cookie())
        h.send_header("Cache-Control", "no-store")
        h.send_header("Referrer-Policy", "no-referrer")
        h.send_header("Content-Length", "0")
        h.end_headers()
        return True

    def has_session(self, h) -> bool:
        return self._has_session(h)

    def _has_session(self, h) -> bool:
        jar = SimpleCookie()
        try:
            jar.load(h.headers.get("Cookie") or "")
        except CookieError:
            return False
        m = jar.get(SESSION_COOKIE)
        return m is not None and secrets.compare_digest(m.value, self.ui_session)

    def _unidentified(self, h, method: str, path: str) -> bool:
        """No agent header and no page session, on a server that asks for one: a local process.
        It is treated as an agent (the switch, the token, agent rules downstream), except for plain
        reads of machine state, which recorders and sidecars use."""
        if not getattr(self.app, "require_ui_session", False) or self._has_session(h):
            return False
        if method == "GET" and not path.startswith(GATED_READS):
            return False
        return True

    # ------------------------------------------------------------ helpers
    @property
    def sim(self) -> bool:
        from agentapi import simjobs
        return simjobs.is_sim(self.app)

    @property
    def mroot(self) -> Path | None:
        return getattr(self.app, "machines_root", None)

    def gate(self, h, method: str, raw_path: str, body=None) -> bool:
        """True (and answered) when an agent request must be refused: assistant off, or no token.
        A request let through is announced to the page (activity.py) with the tool that sent it."""
        agent = _agent(h)
        path = raw_path.partition("?")[0]
        if not agent and self._unidentified(h, method, path):
            agent = UNIDENTIFIED
            h.headers[AGENT_HEADER] = agent  # every router downstream applies the agent rules
        if not agent:
            return False
        st = S.load(self.app)
        a = st["assistant"]
        if not a["enabled"]:
            h._json(403, {"error": "the AI assistant is off in OtterCNC (a person turns it on there: "
                                   "Settings > AI assistant)", "assistant": "off"})
            return True
        if a["require_token"]:
            sent, want = h.headers.get(TOKEN_HEADER) or "", a.get("token") or ""
            if not want or not secrets.compare_digest(sent.encode(), want.encode()):
                why = ("OtterCNC needs the pairing token: set STUDIO_TOKEN for the MCP server"
                       if not sent else "the pairing token is wrong or out of date (a new token was made): "
                                        "copy the setup again")
                h._json(401, {"error": f"{why} (in OtterCNC: Settings > AI assistant)", "assistant": "token"})
                return True
        if self.sim and (path.startswith("/api/learn/") or path == "/api/connect"):
            self.no_machine()   # measuring or connecting a simulator nobody has added yet: as for a plan (else Control stays hidden)
        hint = None
        for pre in ("/api/cam/docs/", "/api/guide/", "/api/jobs/"):
            if path.startswith(pre):
                hint = path[len(pre):].split("/")[0] or None
        from .activity import TOOL_HEADER
        h._agent_ev = self.activity.record(agent, method, raw_path, body, h.headers.get(TOOL_HEADER))
        self.guide.record_action(agent, method, path, hint, self.activity.text(h._agent_ev))
        return False

    def get(self, h, path: str, query: str) -> bool:
        try:
            return self._get(h, path, {k: v[0] for k, v in parse_qs(query).items()})
        except (ValueError, KeyError, TypeError) as exc:
            h._json(400, {"error": str(exc).strip("'\"")})
            return True

    def post(self, h, raw_path: str, body) -> bool:
        path = raw_path.partition("?")[0]
        try:
            return self._post(h, path, body if isinstance(body, dict) else {})
        except (ValueError, KeyError, TypeError) as exc:
            h._json(400 if not isinstance(exc, FileExistsError) else 409, {"error": str(exc).strip("'\"")})
            return True

    # ------------------------------------------------------------ GET
    def _get(self, h, path: str, q: dict) -> bool:
        app = self.app
        if path == "/api/studio/settings":
            self.follow_simulator()
            h._json(200, {**S.public(S.load(app)), "default_machine": S.default_machine(app)})
        elif path == "/api/assistant":
            h._json(200, self.assistant(h))
        elif path in ("/api/terminal", "/api/terminal/ws"):
            if _agent(h):
                return self._human(h, "the terminal is the person's: an assistant or another program never opens it")
            if path == "/api/terminal":
                h._json(200, self.terminals(h).status())
            elif not self._same_origin(h):
                h._json(403, {"error": "the terminal opens only from OtterCNC's own page"})
            else:
                from .terminal import serve_ws
                serve_ws(h, self.terminals(h))
        elif path == "/api/desktop":
            d = getattr(app, "desktop", None)
            h._json(200, {"desktop": bool(d), "machine": d["machine"] if d else None,
                          "pick_folder": bool(d and callable(d.get("pick_folder"))),
                          "updates": bool(d and callable(d.get("updates")))})
        elif path == "/api/desktop/updates":
            if _agent(h):
                return self._human(h, "updating OtterCNC is the person's")
            d = getattr(app, "desktop", None)
            if not d or not callable(d.get("updates")):
                raise ValueError("updates are the OtterCNC app's: this server runs without it")
            h._json(200, d["updates"]())
        elif path == "/api/discover":
            from .discover import discover
            h._json(200, discover(app, self.sim))
        elif path == "/api/studio/library":
            from .profiles import library
            h._json(200, {"title": "Starting templates", "profiles": library(self.mroot)})
        elif path == "/api/studio/bundle":
            from intent import toollib as TL
            from . import profiles as PR
            st = S.load(app)
            h._json(200, PR.export_bundle([m["id"] for m in st["machines"]], self.mroot, st["equipment"],
                                          TL.load(TL.path_for(app))))
        elif path.startswith("/api/studio/machines/") and path.endswith("/model"):
            from learn import profile as P
            mid = P.check_id(path[len("/api/studio/machines/"):-len("/model")])
            h._json(200, self.machine_model(mid))
        elif path.startswith("/api/studio/machines/") and path.endswith("/configuration"):
            from learn import profile as P
            from . import configure as CF
            try:
                mid = P.check_id(path[len("/api/studio/machines/"):-len("/configuration")])
                kind = P.load_profile(mid, self.mroot)["kind"]
                key, choice = CF.model_of(mid, self.mroot)
                lib = CF.library_files()
                rec = CF.load(mid, self.mroot)
                rows = []
                if key and rec:
                    try:
                        rows = CF.summary(lib[key], choice)
                    except CF.ConfigError:
                        rows = []
                h._json(200, {"machine": mid, "kind": kind, "key": key, "choice": choice, "record": rec,
                              "summary": rows, "configurable": [k for k, d in lib.items()
                                                                if CF.axes_of(d) and d["profile"]["kind"] == kind]})
            except P.ProfileError as exc:
                h._json(404, {"error": str(exc)})
        elif path.startswith("/api/studio/machines/") and path.endswith("/probe"):
            from learn import profile as P
            from . import probe as PB
            try:
                mid = path[len("/api/studio/machines/"):-len("/probe")]
                h._json(200, PB.public(PB.get(mid, self.mroot), PB.kinds_for(mid, self.mroot)))
            except P.ProfileError as exc:
                h._json(404, {"error": str(exc)})
        elif path == "/api/studio/capabilities":
            step = _has_build123d()
            h._json(200, {"step_import": step, "sim": self.sim,
                          "step_import_why": None if step else STEP_MISSING})
        elif path.startswith("/api/studio/machines/") and path.endswith("/rules"):
            import machine_rules as MR
            mid = path[len("/api/studio/machines/"):-len("/rules")]
            h._json(200, {"machine": mid, **MR.resolve(S.machine_entry_rules(app, mid)).public()})
        elif path.startswith("/api/studio/machines/") and path.endswith(("/page", "/export")):
            mid, _, what = path[len("/api/studio/machines/"):].rpartition("/")
            from learn import profile as P
            from . import profiles as PR
            st = S.load(app)
            try:
                if what == "export":
                    h._json(200, PR.export_file(mid, self.mroot, st["equipment"]))
                else:
                    goals = [g for g in (q.get("goals") or ",".join(st["goals"])).split(",") if g in S.GOALS]
                    hist = P.read_history(mid, self.mroot)[-40:]
                    h._json(200, {"capabilities": PR.capabilities(mid, self.mroot),
                                  "next": PR.next_tests(mid, goals, self.mroot),
                                  "history": list(reversed(hist))})
            except P.ProfileError as exc:
                h._json(404, {"error": str(exc)})
        elif path == "/api/tester":
            from . import tester as T
            h._json(200, T.public(app))
        elif path == "/api/tester/sent":
            from . import telemetry
            h._json(200, telemetry.sent_log(app))
        elif path.startswith("/api/tester/plan/"):
            from learn import profile as P
            from . import tester_plan
            st = S.load(app)
            try:
                h._json(200, tester_plan.for_machine(app, P.check_id(path[len("/api/tester/plan/"):]), st["goals"], self.mroot))
            except P.ProfileError as exc:
                h._json(404, {"error": str(exc)})
        elif path.startswith("/api/jobs/") and path.endswith("/spec"):
            h._json(*self.job_spec(path[len("/api/jobs/"):-len("/spec")], q))
        elif path.startswith("/api/guide/"):
            job = path[len("/api/guide/"):].strip("/")
            from .guide import GuideError
            try:
                h._json(200, self.guide.read(job, int(q.get("since", 0)), float(q.get("wait", 0)), _agent(h)))
            except GuideError as exc:
                h._json(400, {"error": str(exc)})
        else:
            return False
        return True

    # ------------------------------------------------------------ POST
    def _post(self, h, path: str, b: dict) -> bool:
        app, agent = self.app, _agent(h)
        if path == "/api/studio/settings":
            if agent:
                return self._human(h, "settings belong to the person at this computer")
            out = S.update(app, b)
            if isinstance(b, dict) and "equipment" in b:   # one shop list: every machine's Learn state reads the same one
                from . import profiles as PR
                PR.share_equipment(app, out["equipment"], self.mroot)
                out = S.load(app)
            if not out["assistant"]["enabled"]:
                self.guide.forget_agents()  # off: nothing is connected any more
            h._json(200, out)
        elif path == "/api/studio/launch":   # another one-time link, for a second window (the person only)
            if agent:
                return self._human(h, "only the person's own window opens another window")
            port = h.server.server_address[1] if getattr(h, "server", None) else 0
            h._json(200, {"url": self.launch_url(f"http://localhost:{port}")})
        elif path in ("/api/terminal/start", "/api/terminal/restart", "/api/terminal/run"):
            if agent:
                return self._human(h, "the terminal is the person's: an assistant or another program never types in it")
            from .terminal import TerminalError
            t = self.terminals(h)
            try:
                if path == "/api/terminal/run":
                    h._json(200, t.run(str(b.get("what") or "")))
                else:
                    t.start(restart=path.endswith("restart"))
                    h._json(200, t.status())
            except TerminalError as exc:
                h._json(409, {"error": str(exc)})
        elif path == "/api/report":   # text only: nothing is sent (studioapi/report.py)
            if agent:
                return self._human(h, "a problem report is the person's to read and send")
            from . import report
            h._json(200, report.build(app, self.activity, str(b.get("said") or ""), b.get("job"), b.get("part") is True))
        elif path == "/api/assistant/token":
            if agent:
                return self._human(h, "only a person makes a new pairing token")
            S.new_token(app)
            h._json(200, self.assistant(h))
        elif path.startswith("/api/tester/"):
            if agent:
                return self._human(h, "the intake and data sharing belong to the person at this computer")
            return self._tester_post(h, path, b)
        elif path == "/api/assistant/install":
            if agent:
                return self._human(h, "a person connects an assistant")
            S.update(app, {"assistant": {"enabled": True}})
            a = S.ensure_token(app)["assistant"]
            port = h.server.server_address[1] if getattr(h, "server", None) else None
            launch = mcp_launch(f"http://localhost:{port}" if port else None, a.get("token") if a["require_token"] else None)
            launch = {**launch, "env": {**launch.get("env", {}), "STUDIO_AGENT": "Claude Desktop"}}
            h._json(200, install_claude_desktop(launch))
        elif path == "/api/desktop/machine":
            if agent:
                return self._human(h, "a person chooses which machine the app drives")
            d = getattr(app, "desktop", None)
            m = str(b.get("machine", ""))
            if not d:
                raise ValueError("this server is not running inside the OtterCNC app")
            if m not in ("simulator", "usb"):
                raise ValueError("machine is simulator or usb")
            d["switch"](m)  # the app confirms, then restarts on that machine
            h._json(200, {"asked": m})
        elif path == "/api/desktop/pick-folder":
            if agent:
                return self._human(h, "a person chooses where programs are saved")
            d = getattr(app, "desktop", None)
            if not d or not callable(d.get("pick_folder")):
                raise ValueError("a folder chooser needs the OtterCNC app: type the folder instead")
            h._json(200, {"path": d["pick_folder"](str(b.get("start") or ""))})
        elif path in ("/api/desktop/updates/check", "/api/desktop/updates/auto"):
            if agent:
                return self._human(h, "updating OtterCNC is the person's")
            d = getattr(app, "desktop", None)
            if not d or not callable(d.get("updates")):
                raise ValueError("updates are the OtterCNC app's: this server runs without it")
            if path.endswith("/check"):
                h._json(200, d["check_updates"]())
            else:
                if not isinstance(b.get("on"), bool):
                    raise ValueError("on is true or false")
                d["set_update_check"](b["on"])
                h._json(200, d["updates"]())
        elif path == "/api/discover/bridge":
            from .discover import probe_bridge
            h._json(200, probe_bridge(str(b.get("host", "")), int(b.get("port", 0) or 0)))
        elif path == "/api/studio/machines":
            if agent:
                return self._human(h, "a person adds machines")
            h._json(200, self.add_machine(b))
        elif path.startswith("/api/studio/machines/") and ("/keep-out" in path or path.endswith("/home-checklist")):
            if agent:
                return self._human(h, "keep-out zones and the home checklist belong to the person at the machine")
            h._json(200, self.edit_rules(path[len("/api/studio/machines/"):], b))
        elif path.startswith("/api/studio/machines/") and path.endswith("/remove"):
            if agent:
                return self._human(h, "a person removes machines")
            mid = path[len("/api/studio/machines/"):-len("/remove")]
            st = S.load(app)
            h._json(200, S.update(app, {"machines": [m for m in st["machines"] if m["id"] != mid]}))
        elif path.startswith("/api/studio/machines/") and path.endswith("/configuration"):
            if agent:
                return self._human(h, "a person changes the machine's configuration")
            from learn import profile as P
            try:
                mid = P.check_id(path[len("/api/studio/machines/"):-len("/configuration")])
                h._json(200, self.configure_machine(mid, b))
            except P.ProfileError as exc:
                h._json(404, {"error": str(exc)})
        elif path.startswith("/api/studio/machines/") and path.endswith("/probe"):
            if agent:
                return self._human(h, "a person records the machine's probe")
            from learn import profile as P
            from . import probe as PB
            try:
                mid = path[len("/api/studio/machines/"):-len("/probe")]
                e = PB.put(mid, b, self.mroot)
            except P.ProfileError as exc:
                h._json(404, {"error": str(exc)})
                return True
            h._json(200, PB.public(e, PB.kinds_for(mid, self.mroot)))
        elif path.startswith("/api/studio/machines/") and path.endswith("/check"):
            mid = path[len("/api/studio/machines/"):-len("/check")]
            from .profiles import record_check
            h._json(200, record_check(mid, b, self.mroot, agent or "studio"))
        elif path == "/api/studio/gcode/preview":
            from .gcode import ImportRefused, preview
            try:
                pv = preview(app, str(b.get("name") or "imported"), b.get("text"))
                pv.pop("_text")
                h._json(200, pv)
            except ImportRefused as exc:
                h._json(409, {"error": str(exc)})
        elif path == "/api/studio/gcode":
            from .gcode import ImportRefused, save
            who = b.get("approved_by") or b.get("reviewed_by")
            if agent and who:
                return self._human(h, "only a person can approve or say they checked a G-code file")
            try:
                h._json(200, save(app, str(b.get("name") or "imported"), b.get("text"), who,
                                  b.get("source_sha256")))
            except ImportRefused as exc:
                pv = {k: v for k, v in (exc.preview or {}).items() if k != "_text"}
                h._json(409, {**pv, "error": str(exc)})
        elif path == "/api/studio/import/step":
            from .stepimport import StepError, step_to_draft_isolated
            try:
                h._json(200, step_to_draft_isolated(b.get("data_b64"), str(b.get("name") or "part.step")))
            except StepError as exc:
                h._json(409, {"error": str(exc)})
        elif path.startswith("/api/guide/") and path.endswith("/post"):
            from .guide import GuideError
            job = path[len("/api/guide/"):-len("/post")]
            try:
                h._json(200, self.guide.post(job, b, agent))
            except GuideError as exc:
                h._json(400, {"error": str(exc)})
        elif path.startswith("/api/jobs/") and path.endswith("/draft"):
            h._json(*self.draft(path[len("/api/jobs/"):-len("/draft")], b, agent))
        elif path.startswith("/api/jobs/") and path.endswith("/fixtures"):
            h._json(*self.fixtures(path[len("/api/jobs/"):-len("/fixtures")], b, agent))
        elif path.startswith("/api/jobs/") and path.endswith("/features"):
            h._json(*self.edit_feature(path[len("/api/jobs/"):-len("/features")], b, agent))
        else:
            return False
        return True

    def _tester_post(self, h, path: str, b: dict) -> bool:
        from . import telemetry
        from . import tester as T
        from . import tester_plan
        app = self.app
        try:
            if path == "/api/tester/intake":
                h._json(200, T.update_intake(app, b))
            elif path == "/api/tester/sharing":
                out = T.set_sharing(app, b.get("on"))
                if not out["on"]:
                    telemetry.drop_queue(app)  # off means nothing waiting goes out later either
                telemetry.wake(app)
                h._json(200, out)
            elif path == "/api/tester/event":
                h._json(200, {"queued": telemetry.usage(app, b.get("name"), b.get("detail"))})
            elif path.startswith("/api/tester/plan/") and path.endswith("/dismiss"):
                from learn import profile as P
                mid = P.check_id(path[len("/api/tester/plan/"):-len("/dismiss")])
                h._json(200, tester_plan.set_dismissed(app, mid, bool(b.get("dismissed", True))))
            else:
                return False
        except T.TesterError as exc:
            h._json(400, {"error": str(exc)})
        return True

    @staticmethod
    def _human(h, why: str) -> bool:
        h._json(403, {"error": why, "human_only": True})
        return True

    # ------------------------------------------------------------ the terminal
    def terminals(self, h):
        """The app's terminal; its Run button connects Claude Code to this server (turning access on)."""
        t = getattr(self, "_terminals", None)
        if t is None:
            from .terminal import Terminals
            port = h.server.server_address[1] if getattr(h, "server", None) else None

            def launch() -> dict:
                S.update(self.app, {"assistant": {"enabled": True}})   # Run is the person connecting their assistant
                a = S.ensure_token(self.app)["assistant"]
                return mcp_launch(f"http://localhost:{port}" if port else None,
                                  a.get("token") if a["require_token"] else None)
            t = self._terminals = Terminals(launch)
        return t

    def close_terminal(self) -> None:
        t = getattr(self, "_terminals", None)
        if t is not None:
            t.close()

    @staticmethod
    def _same_origin(h) -> bool:
        """A WebSocket carries no CORS: the page's own origin, or refused (another site in a browser)."""
        origin, host = h.headers.get("Origin") or "", h.headers.get("Host") or ""
        return bool(host) and origin in (f"http://{host}",)

    # ------------------------------------------------------------ actions
    def assistant(self, h) -> dict:
        st = S.ensure_token(self.app)  # the first setup a person copies already carries it
        a = st["assistant"]
        port = h.server.server_address[1] if getattr(h, "server", None) else None
        url = f"http://localhost:{port}" if port else None
        return {"enabled": a["enabled"], "require_token": a["require_token"], "token": a.get("token"),
                "agents": self.guide.connected() if a["enabled"] else [], "url": url,
                "tools_dir": str(Path(__file__).resolve().parents[1]), "sim": self.sim,
                "mcp_launch": mcp_launch(url, a.get("token") if a["require_token"] else None)}

    def edit_rules(self, rest: str, b: dict) -> dict:
        """rest: '<id>/keep-out', '<id>/keep-out/<name>/remove' or '<id>/home-checklist'."""
        import machine_rules as MR
        from urllib.parse import unquote
        mid, _, what = rest.partition("/")
        cur = S.machine_entry_rules(self.app, mid)
        try:
            if what == "keep-out":
                nxt = MR.with_zone(cur, b)
            elif what.startswith("keep-out/") and what.endswith("/remove"):
                nxt = MR.without_zone(cur, unquote(what[len("keep-out/"):-len("/remove")]))
            elif what == "home-checklist":
                items = b.get("items")
                nxt = {k: v for k, v in cur.items() if k != "home_checklist"}
                if items:
                    nxt = {**nxt, "home_checklist": items}
            else:
                raise ValueError(f"unknown rules route {what!r}")
        except MR.RulesError as exc:
            raise ValueError(str(exc)) from None
        S.set_machine_rules(self.app, mid, nxt)
        svc = getattr(self.app, "svc", None)
        if svc is not None and hasattr(svc, "apply_rules"):
            svc.apply_rules()
        return {"machine": mid, **MR.resolve(S.machine_entry_rules(self.app, mid)).public()}

    @staticmethod
    def _vmc_typical(key: str, mid: str, root) -> None:
        """A Haas VF preset added from the library gets the servo-VMC values (stiffness, lost motion,
        resolution, feed cap) a Haas gets when it connects (learn.haas_learn.create_haas_machine): the
        preset file holds spec-sheet values only, and without these the mill template's 2 N/um
        stiffness and 25 um lost motion plan a VMC like a hobby router."""
        from learn import haas_learn as HL, profile as P
        model = HL.model_key(str(key).removeprefix("haas-"))
        if model is None:
            return
        # only the keys this changes: a value already there (migrate_template may have run on load) would
        # add a history line that reads like a control read that found nothing new
        have = P.load_profile(mid, root)["params"]
        new = {k: v for k, v in HL.vmc_typical(model).items() if (have.get(k) or {}).get("value") != v["value"]}
        if new:
            P.apply_update(mid, new, {"event": "servo-VMC typical values", "model": model,
                                      "source": "learn.haas_learn.VMC_TYPICAL"}, "studio", root)

    @staticmethod
    def _configured(data: dict, config) -> dict:
        """The library file for the configuration chosen in setup (size, spindle, add-ons); a model
        with no options, or no answers, is its reference configuration with the axes' defaults."""
        from . import configure as CF
        if config is not None and not isinstance(config, dict):
            raise ValueError("config: {axis: value} (a list for add-ons)")
        try:
            return CF.resolve(data, config or {})
        except CF.ConfigError as exc:
            if config:
                raise ValueError(f"configuration: {exc}") from None
            # no answers and an axis with no default: the reference configuration, as before
            return {"file": {k: v for k, v in data.items() if k != "configure"}, "choice": {}, "probe": None,
                    "equipment": [], "short": None, "facts": [], "params": {}}

    def _keep_configuration(self, mid: str, conf: dict, st: dict) -> None:
        """The configuration's record beside the profile, its probe entry and its equipment (the shop's
        one list)."""
        from . import configure as CF, probe as PB, profiles as PR
        rec = conf["file"].get("configuration")
        if rec:
            CF.save(mid, rec, self.mroot)
        if conf.get("probe"):
            try:
                PB.put(mid, {"kind": conf["probe"]}, self.mroot)
            except PB.ProbeError:
                pass
        if conf.get("equipment"):
            PR.share_equipment(self.app, list(st["equipment"]) + conf["equipment"], self.mroot)
            st["equipment"] = S.load(self.app)["equipment"]

    def configure_machine(self, mid: str, b: dict) -> dict:
        """Change a machine's configuration later (Machines > Change configuration)."""
        from . import configure as CF, profiles as PR
        key = str(b.get("key") or "")
        old_rec = CF.load(mid, self.mroot)
        try:
            out = CF.apply(mid, key, b.get("config") or {}, self.mroot, "studio")
        except CF.ConfigError as exc:
            raise ValueError(str(exc)) from None
        st = S.load(self.app)
        if out["equipment"]:
            PR.share_equipment(self.app, list(st["equipment"]) + out["equipment"], self.mroot)
        # the machine's name follows the configuration while it is still the name a preset gave it
        lib = CF.library_files()
        auto = {PR.SHORT_NAMES.get(k, (None,))[0] for k in lib} | {o.get("short") for d in lib.values()
                                                                   for a in CF.axes_of(d) for o in a["options"]}
        ms, name = [], None
        for m in st["machines"]:
            if m["id"] == mid and out["short"] and (m["name"] in auto or S.short_name(m["name"]) in auto):
                m = {**m, "name": out["short"]}
            if m["id"] == mid:
                name = m["name"]
            ms.append(m)
        settings = S.update(self.app, {"machines": ms})
        return {**out, "name": name, "settings": settings, "before": old_rec}

    def add_machine(self, b: dict) -> dict:
        from learn import profile as P
        from . import profiles as PR
        src = b.get("from")
        root = self.mroot
        st = S.load(self.app)
        if src == "this-server":
            mid, name, conn = self._this_server()
        elif src in ("library", "file", "url"):
            if src == "library":
                lib = {x["key"]: x for x in PR.library(root)}
                if b.get("key") not in lib:
                    raise ValueError(f"no starting template {b.get('key')!r}")
                conf = self._configured(lib[b["key"]]["file"], b.get("config"))
                data = conf["file"]
            elif src == "url":
                data = PR.fetch_url(b.get("url"))
            else:
                data = b.get("file")
            if isinstance(data, dict) and data.get("format") == PR.BUNDLE:
                return self._add_bundle(data, st)
            # the same profile file twice finds the machine instead of adding a copy (as a bundle does)
            have = PR.already_here(data, root) if src != "library" else None
            if have and have in {m["id"] for m in st["machines"]}:
                nm = next(m["name"] for m in st["machines"] if m["id"] == have)
                return {**S.load(self.app), "added": have, "added_all": [], "already_here": [have], "names": {have: nm}}
            prof = PR.import_file(data, root, event="example" if src == "library" else "imported") if not have else {"id": have, "name": data["profile"]["name"]}
            mid, name = prof["id"], prof["name"]
            conn = {"kind": "profile-only"}
            if src == "library":
                self._vmc_typical(mid, mid, root)
                self._keep_configuration(mid, conf, st)
                # the short name the person picked on the setup grid, else the configuration's or the preset's
                name = str(b.get("name") or conf["short"] or PR.SHORT_NAMES.get(b["key"], (name,))[0])[:80]
        elif src == "bridge":   # LinuxCNC: pair with studio-bridge (controllers.lcnc_api), then remember it here
            from controllers import lcnc_api
            host, port = str(b.get("host") or ""), int(b.get("port_number") or 0) or lcnc_api.D.DEFAULT_PORT
            if not str(b.get("code") or "").strip():
                raise ValueError("pairing code: studio-bridge prints a 6-digit code on the LinuxCNC computer "
                                 "(`studio-bridge pair` makes a new one)")
            try:
                got = lcnc_api.pair(self.app, host, port, str(b["code"]), b.get("name"), b.get("kind"))
            except (lcnc_api.D.PairError, lcnc_api.M.MachineError, lcnc_api.LinuxCNCError) as exc:
                raise ValueError(str(exc)) from exc
            mid, name = got["machine"], got["name"]
            conn = {"kind": "linuxcnc", "host": host, "port_number": port}
        elif src == "serial":
            name = str(b.get("name") or ("LinuxCNC machine" if src == "bridge" else "Grbl machine"))[:80]
            kind = b.get("kind") or ("mill" if src == "bridge" else "router")
            base = "-".join(x for x in "".join(c if c.isalnum() else " " for c in name.lower()).split())[:50] or "machine"
            fw = str(b.get("firmware") or ("linuxcnc" if src == "bridge" else ""))
            lib = {x["key"]: x for x in PR.library(root)} if b.get("key") else {}
            if b.get("key") in lib:   # the model chosen in setup: its published specs, on this port
                conf = self._configured(lib[b["key"]]["file"], b.get("config"))
                prof = PR.import_file(conf["file"], root, event="example")
                mid = prof["id"]
                name = str(b.get("name") or conf["short"] or PR.SHORT_NAMES.get(b["key"], (prof["name"],))[0])[:80]
                self._vmc_typical(mid, mid, root)
                self._keep_configuration(mid, conf, st)
            else:
                mid = PR.create(base, name, kind, fw, root)["id"]
            conn = ({"kind": "serial", "port": str(b.get("port") or ""), "firmware": fw} if src == "serial"
                    else {"kind": "linuxcnc", "host": str(b.get("host") or ""), "port_number": int(b.get("port_number") or 0) or 7781})
        else:
            raise ValueError("from: this-server | library | file | url | serial | bridge")
        ms = [m for m in st["machines"] if m["id"] != mid] + [{"id": mid, "name": name, "connection": conn}]
        out = S.update(self.app, {"machines": ms})
        if st["equipment"]:
            try:
                PR.ensure_equipment(mid, st["equipment"], root)
            except Exception:  # noqa: BLE001 - equipment is a convenience; the machine is added
                pass
        return {**out, "added": mid, "names": {mid: name}}

    def _own_machine(self) -> dict:
        from twin import handle_get
        code, ms = handle_get(self.app.twin, "/api/machines", {})
        return ms[0] if code == 200 and ms else {"id": "machine", "name": "Machine", "kind": "router", "controller": ""}

    def _this_server(self) -> tuple[str, str, dict]:
        """(profile id, name, connection) of the machine this server drives: on a simulator, the
        machine being simulated (gserve --sim <id>, POST /api/sim/machine)."""
        from learn import profile as P
        from . import profiles as PR
        root = self.mroot
        own = self._own_machine()
        known = {m["id"].replace("-", ""): m["id"] for m in P.list_machines(root)}
        mid = known.get(own["id"].replace("-", ""))
        if mid and self._example_only(mid):
            self._start_empty(mid)   # the shipped example's measurements were made on another machine
        if not mid:
            mid = PR.create(P.check_id(own["id"].lower()), own["name"], own.get("kind") or "router",
                            own.get("controller") or "", root)["id"]
            self._seed_from_model(mid)
        short = _sim_short(own)
        name = f"{short} (simulator)" if self.sim else own["name"]
        conn = {"kind": "this-server", "label": "simulator in this Studio" if self.sim else "this Studio's machine port",
                **({"sim": own["id"]} if self.sim else {})}
        return mid, name, conn

    def follow_simulator(self) -> None:
        """On a simulator, the settings' this-server machine is the machine being simulated now. It was
        stored when it was added, so after gserve --sim <other id> or POST /api/sim/machine it named the
        old machine (the header read "Shapeoko 4 XL (simulator)" on a 5 Pro). The old machine's profile
        stays on disk; only the entry that says what this server drives moves."""
        if not self.sim:
            return
        st = S.load(self.app)
        here = [m for m in st["machines"] if (m.get("connection") or {}).get("kind") == "this-server"]
        if not here:
            return
        own = self._own_machine()
        if all((m["connection"].get("sim") == own["id"]) for m in here):
            return
        mid, name, conn = self._this_server()
        old = {m["id"] for m in here}
        ms = [m for m in st["machines"] if m["id"] not in old and m["id"] != mid] + [{"id": mid, "name": name, "connection": conn}]
        patch = {"machines": ms}
        if st.get("active_machine") in old:
            patch["active_machine"] = mid
        S.update(self.app, patch)

    def machine_model(self, mid: str) -> dict:
        """Which 3D model the viewport draws for a machine (twin/js/machines3d.js loadModel): the
        simulator's own machine for the this-server entry on a simulator; else the machine the
        profile was made from (its configuration's library key and size, else its id, without the
        simulator's "sim-" prefix), with that machine's travel, so each machine is drawn at its own
        size (the page's travel is read once at start, from whichever simulator ran then). {} when
        none is known: the viewport draws its generic model."""
        from simmachine import api as simapi, spec as SS
        from . import configure as CF
        st = S.load(self.app)
        m = next((x for x in st["machines"] if x["id"] == mid), None)
        if m is not None and (m.get("connection") or {}).get("kind") == "this-server" and self.sim:
            own = self._own_machine()
            sim_of = (m.get("connection") or {}).get("sim")
            # an entry made for another simulated machine is drawn as that machine (by its id below),
            # not as whichever simulator is running now
            if own.get("model3d") and (not sim_of or sim_of == own["id"]):
                out = {k: own.get(k) for k in ("model3d", "preset", "tool_changer", "rotary")} | {"from": "simulator"}
                try:
                    out["travel"] = SS.spec_for(own["preset"]).travel
                except Exception:  # noqa: BLE001 - the simulator's own machine always has a spec; kept safe
                    pass
                return out
        ids = []
        try:
            key, choice = CF.model_of(mid, self.mroot)
            if key:
                ids.append(simapi.machine_for(key, choice or {}))
        except Exception:  # noqa: BLE001 - a profile with no configuration
            pass
        ids += [mid, mid[4:] if mid.startswith("sim-") else None]
        for i in ids:
            if not i:
                continue
            try:
                sp = SS.spec_for(i)
            except Exception:  # noqa: BLE001 - not a machine the library knows
                continue
            return {"model3d": sp.model3d, "preset": i, "tool_changer": sp.tool_changer, "rotary": sp.rotary,
                    "travel": sp.travel, "from": "profile"}
        return {}

    def _add_bundle(self, data: dict, st: dict) -> dict:
        """Every machine in a bundle file becomes a machine (profile only), unless the same machine
        is already here (importing a bundle twice adds nothing), and its tools join the library
        (a tool already here is kept, a number taken by another tool gets the next free one)."""
        from . import profiles as PR
        from intent import toollib as TL
        if data.get("version") != PR.VERSION or not isinstance(data.get("machines"), list) or not data["machines"]:
            raise PR.ProfileFileError("bundle: version 1 with a machines list")
        added, known, ms = [], [], list(st["machines"])
        names = {m["id"]: m["name"] for m in ms}
        listed = {m["id"] for m in ms}
        for f in data["machines"][:50]:
            have = PR.already_here(f, self.mroot)
            if have and have in listed:
                known.append(have)
                continue
            prof = PR.import_file(f, self.mroot) if not have else {"id": have, "name": f["profile"]["name"]}
            added.append(prof["id"])
            names[prof["id"]] = prof["name"]
            ms = [m for m in ms if m["id"] != prof["id"]] + [{"id": prof["id"], "name": prof["name"],
                                                               "connection": {"kind": "profile-only"}}]
        tools = PR.merge_tools(TL.path_for(self.app), data.get("tools"))
        TL.sync(TL.load(TL.path_for(self.app)))
        out = S.update(self.app, {"machines": ms})
        return {**out, "added": (added or known)[0], "added_all": added, "already_here": known,
                "names": {k: names.get(k, k) for k in added + known},
                "tools_added": [b for _, b in tools["added"]], "tools_renumbered": [list(x) for x in tools["added"] if x[0] != x[1]],
                "tools_same": tools["same"]}

    # controller settings the server's machine model holds -> profile keys (audit 2 C14)
    MODEL_KEYS = {"travel_mm": "travel_{a}_mm", "steps_per_mm": "steps_per_mm_{a}",
                  "max_rate_mm_min": "max_rate_{a}_mm_min", "accel_mm_s2": "accel_{a}_mm_s2"}

    def _example_only(self, mid: str) -> bool:
        """This profile is the shipped example (examples/machines, measured in its owner's shop) and
        nothing has been measured or changed on it in this install."""
        from learn import profile as P
        try:
            rows = P.read_history(mid, self.mroot)
        except P.ProfileError:
            return False
        ev = [r.get("evidence") or {} for r in rows]
        return bool(ev) and all(e.get("event") == "example" for e in ev) \
            and any(str(e.get("file") or "").startswith("examples/machines/") for e in ev)

    def _start_empty(self, mid: str) -> None:
        """The machine this server drives starts from typical values and its own controller settings,
        never from measurements this install did not make (a fresh simulator used to show "Lost
        motion X 131.5 um, measured 4 d ago" from the example)."""
        from learn import profile as P
        prof = P.load_profile(mid, self.mroot)
        P.save_profile({**prof, "params": P.template(prof["kind"])}, self.mroot)
        P.append_history(mid, {"key": None, "before": None, "after": None, "actor": "studio",
                               "evidence": {"event": "created", "note": "started from typical values: the "
                                            "example's measurements belong to the machine they were made on"}},
                         self.mroot)
        self._seed_from_model(mid)

    def _seed_from_model(self, mid: str) -> None:
        """A machine added from this server starts from the machine the server drives (its model
        file: the controller's travel, steps, rates and accelerations), not the generic router
        template. Confidence 'estimated': the settings are read, nothing about this machine's
        stiffness or lost motion is claimed."""
        from learn import profile as P
        twin = getattr(self.app, "twin", None)
        try:
            model = twin.model()
        except Exception:  # noqa: BLE001 - no model file: the template stands
            return
        name = Path(str(getattr(twin, "model_path", "model"))).name
        src = f"machine model {name} (the controller settings this server drives)"
        new = {}
        for a, ax in (model.get("axes") or {}).items():
            for mk, pk in self.MODEL_KEYS.items():
                key = pk.format(a=a.lower())
                v = ax.get(mk)
                if key in P.KEYS and isinstance(v, (int, float)) and v > 0:
                    new[key] = P.make_param(key, float(v), confidence="estimated", source=src)
        if new:
            P.apply_update(mid, new, {"event": "seeded from the server's machine model", "file": name},
                           "studio", self.mroot)

    def no_machine(self) -> str | None:
        """Why nothing can be planned yet, or None. With no machine added, a plan used the shipped example's
        numbers, measured on its owner's machine, as if they were the person's. On a simulator the simulated
        machine is added (Control's Use the simulator), which starts it from typical values; a real one is the
        person's to add."""
        if S.load(self.app).get("machines"):
            return None
        if self.sim:
            self.add_machine({"from": "this-server"})
            return None
        return ("no machine is added in OtterCNC, so nothing can be planned: the person adds theirs first "
                "(Machines > Add a machine)")

    def draft(self, job: str, b: dict, agent: str | None) -> tuple[int, dict]:
        from intent import camdocs
        from .draft import DraftError, apply, layout
        root = camdocs.root_for(self.app)
        created = False
        try:
            env = camdocs.get(root, job)
        except KeyError as exc:
            if b.get("new") is not True:
                return 404, {"error": f"no job document {job!r}: pass new: true to start one ({str(exc).strip(chr(39))})"}
            why = self.no_machine()
            if why:
                return 409, {"error": why}
            from .draft import blank_doc
            env = {"rev": 0, "doc": blank_doc(str(b.get("title") or job), S.default_machine(self.app),
                                              S.load(self.app).get("material"))}
            created = True
        except (FileNotFoundError, camdocs.DocError) as exc:
            return 404, {"error": f"no job document {job!r} ({exc})"}
        base = b.get("base_rev", env["rev"])
        use = S.default_machine(self.app)   # an empty job made for an earlier machine is for the one in use now
        if use and env["doc"].get("machine") != use and not any(s.get("features") for s in env["doc"].get("setups") or []):
            env = {**env, "doc": {**env["doc"], "machine": use,
                                  "setups": [{**s, "machine": use} for s in env["doc"].get("setups") or []]}}
        try:
            doc = self.with_fixtures(apply(env["doc"], b.get("draft"), self.machine_floor(env["doc"])))
            r = camdocs.put(root, job, doc, base_rev=base, by=agent or "studio")
            if created:  # the person sees the new job as a tab, as one they made with +
                tabs = list(S.load(self.app).get("open_jobs") or [])
                if job not in tabs:
                    S.update(self.app, {"open_jobs": tabs + [job]})
        except camdocs.Conflict as exc:
            return 409, {"error": str(exc)}
        except (DraftError, camdocs.DocError) as exc:
            return 400, {"error": str(exc)}
        feats = doc["setups"][0]["features"]
        if agent:
            self.guide.post(job, {"text": f"Drafted the part: {', '.join(f['name'] for f in feats)[:600]}"}, agent)
        return 200, {**r, "features": [{"id": f["id"], "name": f["name"], "kind": f["kind"]} for f in feats],
                     "layout": layout(doc["setups"][0]), "t": time.time()}


    def machine_kind(self, doc: dict) -> str:
        from intent import profile as P
        try:
            return P.load(str((doc or {}).get("machine")), self.mroot or P.MACHINES).kind
        except (OSError, ValueError, KeyError):
            return "router"

    def with_fixtures(self, doc: dict) -> dict:
        """The document with its fixtures designed again (intent/fixture.py) for its machine and
        tolerances as they are now; a one-setup job comes back unchanged."""
        from intent import fixture as FX
        return FX.design(doc, self.machine_kind(doc), self.machine_floor(doc))[0]

    # what toJobSpec (studio/js/ws/doc.js) has that the server's setup_spec does not translate: a job
    # with any of these is planned on the page, not here (a plan that ignored them would not be the same plan)

    def job_spec(self, job: str, q: dict) -> tuple[int, dict]:
        """GET /api/jobs/<job>/spec[?priority=fastest|balanced|accurate][&setup=<id>]: one setup of the job (setup 1
        by default) as the planner's job_spec, as the Plan step builds it (setupview.page_spec, the page's toJobSpec,
        held equal to it by test_agent_flow.py), with the shop's tools that suit the material (toollib.for_material, the
        page's forMaterial). {spec, skipped, tools} or 409 with why it must be planned on the page."""
        from intent import camdocs, fixture as FX, toollib as TL
        why = self.no_machine()
        if why:
            return 409, {"error": why}
        root = camdocs.root_for(self.app)
        try:
            env = camdocs.get(root, job)
        except (KeyError, FileNotFoundError, camdocs.DocError) as exc:
            return 404, {"error": f"no job document {job!r} ({str(exc).strip(chr(39))})"}
        doc = env["doc"]
        from . import setupview as SV
        try:   # ?setup=<id>: a later setup (the soft jaws, setup 2) as the page's setup strip picks it
            _i, setup = SV.pick(doc, q.get("setup"))
        except KeyError as exc:
            return 404, {"error": str(exc).strip("'\"")}
        view = SV.job_state(doc, setup.get("id"))
        if (setup.get("fixture") or {}).get("refused"):
            return 409, {"error": f"this setup cannot be held: {setup['fixture']['refused']}"}
        job_doc = doc.get("job") or {}
        material = view.get("material") or (None if "material" in job_doc and job_doc["material"] is None
                                            else setup.get("stock", {}).get("material"))   # not chosen yet is not aluminium
        if not material:
            return 409, {"error": "the job has no stock material yet: ask the person what the stock is, then set it (edit op=job, material)"}
        mid = setup.get("machine") or S.default_machine(self.app)
        from intent import toolsapi as TA
        lib = TA.library_for(self.app, setup.get("machine"))  # a Haas: its control's tools (the page asks /api/tools?machine=)
        tools = TL.for_material(lib, material)
        if not tools:
            return 409, {"error": f"nothing in Tools and gauges can cut {material}: add a cutter (studio_tool_library)"}
        alt = str(q.get("priority") or (doc.get("job") or {}).get("priority") or "balanced")
        api = {"fastest": "time", "balanced": "balanced", "accurate": "accuracy"}.get(alt)
        if api is None:
            return 400, {"error": "priority: fastest, balanced or accurate"}
        setup = {**setup, "stock": {**setup["stock"], "material": material}}
        # as the page's toJobSpec sends it: the stack (parallels, a sheet, the soft jaws OtterCNC designed),
        # stock left under the part, keep-out areas, faces, each feature's heights and linking, the work offset
        spec, skipped = SV.page_spec(setup, tools, mid)
        if not spec["features"]:
            return 409, {"error": "this setup has nothing the planner can cut" + (
                ": " + ", ".join(str(x["name"] or x["id"]) for x in skipped) if skipped else ""), "skipped": skipped}
        for f in spec["features"]:
            f["intent"]["priority"] = api
        return 200, {"name": job, "rev": env["rev"], "priority": alt, "setup": setup.get("id"), "spec": spec,
                     "tools": tools, "skipped": skipped}

    def fixtures(self, job: str, b: dict, agent: str | None) -> tuple[int, dict]:
        """POST /api/jobs/<job>/fixtures: design the workholding of every setup after the first again."""
        from intent import camdocs, fixture as FX
        root = camdocs.root_for(self.app)
        try:
            env = camdocs.get(root, job)
        except (KeyError, FileNotFoundError, camdocs.DocError) as exc:
            return 404, {"error": f"no job document {job!r} ({str(exc).strip(chr(39))})"}
        kind = self.machine_kind(env["doc"])
        doc, notes = FX.design(env["doc"], kind, self.machine_floor(env["doc"]))
        from agentapi.flow import wrong_machine
        wrong = wrong_machine(self.app, env["doc"])
        ask = FX.hold_question(doc, kind)   # a mill part cut out through: how it is held (the plan waits)
        # designed again to the same document: nothing is saved, so the page keeps its plan (a new
        # revision for every Plan press made the page take the job again and drop the plans running)
        if doc is env["doc"] or json.dumps(doc, sort_keys=True) == json.dumps(env["doc"], sort_keys=True):
            return 200, {"name": job, "rev": env["rev"], "changed": False, "refused": notes, "setups": len(doc["setups"]),
                         "ask": ask, "wrong_machine": wrong}
        try:
            r = camdocs.put(root, job, doc, base_rev=b.get("base_rev", env["rev"]), by=agent or "studio")
        except camdocs.Conflict as exc:
            return 409, {"error": str(exc)}
        except camdocs.DocError as exc:
            return 400, {"error": str(exc)}
        return 200, {**r, "changed": True, "refused": notes, "setups": len(doc["setups"]), "ask": ask,
                     "wrong_machine": wrong}

    def machine_floor(self, doc: dict) -> float | None:
        """The job machine's floor in mm (None when its profile cannot be read)."""
        from intent import model as M, profile as P
        mid = (doc or {}).get("machine")
        if not mid:
            return None
        try:
            return M.floor_mm(M.Machine.of(P.load(str(mid), self.mroot or P.MACHINES)))
        except (OSError, ValueError, KeyError):
            return None

    def edit_feature(self, job: str, b: dict, agent: str | None) -> tuple[int, dict]:
        """One feature edit (studioapi.features) on the server's job document."""
        from intent import camdocs
        from .draft import layout
        from .features import FeatureError, apply
        root = camdocs.root_for(self.app)
        try:
            env = camdocs.get(root, job)
        except (KeyError, FileNotFoundError, camdocs.DocError) as exc:
            return 404, {"error": f"no job document {job!r} ({str(exc).strip(chr(39))})"}
        edit = {k: v for k, v in b.items() if k != "base_rev"}
        if edit.get("op") == "machine":
            have = [m["id"] for m in S.load(self.app).get("machines") or []]
            edit["machine"] = edit.get("machine") or S.default_machine(self.app)
            if edit["machine"] not in have:
                return 400, {"error": f"no machine {edit['machine']!r} in OtterCNC (it has {', '.join(have) or 'none'})"}
        try:
            doc, changed = apply(env["doc"], edit, "agent" if agent else "studio", self.machine_floor(env["doc"]))
            doc = self.with_fixtures(doc)
            r = camdocs.put(root, job, doc, base_rev=b.get("base_rev", env["rev"]), by=agent or "studio")
        except camdocs.Conflict as exc:
            return 409, {"error": str(exc)}
        except (FeatureError, camdocs.DocError) as exc:
            return 400, {"error": str(exc)}
        if agent:
            what = changed.get("name") or changed.get("machine") or "the job"
            self.guide.post(job, {"text": f"{edit.get('op', 'edit').capitalize()}: {what}"[:600]}, agent)
        key = "job" if edit.get("op") == "job" else "feature"
        return 200, {**r, key: changed, "features": [{"id": f["id"], "name": f["name"], "kind": f["kind"]}
                                                     for f in doc["setups"][0]["features"]],
                     "layout": layout(doc["setups"][0])}


def mcp_launch(url: str | None, token: str | None) -> dict:
    """How an assistant starts Studio's MCP server (audit 2 C10). Packaged: the app itself with
    --mcp, which finds the running Studio's port at each launch (no uv, no checkout, no stale
    URL). From source: uv run in tools/, with this server's URL."""
    import os
    import sys
    env = {"STUDIO_TOKEN": token} if token else {}
    if getattr(sys, "frozen", False):
        # the data root this Studio runs on, so an assistant finds this Studio and not the one of
        # the default data root (settings.md 18)
        root = os.environ.get("STUDIO_DATA_ROOT")
        return {"command": sys.executable, "args": ["--mcp", *(["--data-root", root] if root else [])], "env": env}
    tools = str(Path(__file__).resolve().parents[1])
    return {"command": "uv", "args": ["run", "--directory", tools, "python", "-m", "agentapi.mcp_server"],
            "env": {**({"STUDIO_URL": url} if url else {}), **env}}


def claude_desktop_config(platform: str | None = None, home: Path | None = None) -> Path:
    """Where Claude Desktop keeps its settings (Settings > Developer > Edit Config opens this file)."""
    import os
    import sys
    plat, home = platform or sys.platform, home or Path.home()
    if plat == "darwin":
        return home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    if plat.startswith("win"):
        return Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming") / "Claude" / "claude_desktop_config.json"
    return home / ".config" / "Claude" / "claude_desktop_config.json"


def install_claude_desktop(launch: dict, path: Path | None = None) -> dict:
    """Add OtterCNC to Claude Desktop's MCP servers ("ottercnc"), keeping everything else in the
    file. The old file is kept next to it as .bak. Claude Desktop reads it when it starts."""
    import json
    import shutil
    path = path or claude_desktop_config()
    cfg: dict = {}
    if path.exists():
        try:
            cfg = json.loads(path.read_text() or "{}")
        except ValueError:
            raise ValueError(f"{path} is not valid JSON: fix or remove it, then try again") from None
        if not isinstance(cfg, dict):
            raise ValueError(f"{path} is not a settings object")
        shutil.copy2(path, path.with_suffix(".json.bak"))
    servers = cfg.get("mcpServers") if isinstance(cfg.get("mcpServers"), dict) else {}
    servers["ottercnc"] = {k: v for k, v in launch.items() if v or k != "env"}
    cfg["mcpServers"] = servers
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, indent=2) + "\n")
    tmp.replace(path)
    return {"client": "claude-desktop", "path": str(path), "server": "ottercnc"}


def _has_build123d() -> bool:
    import importlib.util
    return importlib.util.find_spec("build123d") is not None


def mount(app) -> Router:
    r = getattr(app, "studioapi", None)
    if r is None:
        r = Router(app)
        app.studioapi = r
    return r
