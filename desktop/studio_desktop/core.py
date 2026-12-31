"""What every shell shares: the server's life, first run, files opened from outside, page
storage, recent files, the quit-mid-motion rule, machine switch, and the smoke test.

A shell (shell_mac.py: PyObjC + WKWebView; shell_web.py: pywebview on Windows and Linux) owns
the window, the menus and the dialogs, and implements the small Shell protocol below. The
page side of every call is bridge.js; calls are JsCall(body, args) so each shell can run them
its own way (WKWebView callAsyncJavaScript with arguments; pywebview evaluate_js of
js_expr(call)).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple, Protocol

from . import about, fileopen, paths, server, update, updater

SEEDED_FLAG = "__studio_desktop_seeded"
STORAGE_SAVE_S = 15.0
MAX_RECENT = 10
MACHINE_LABELS = {"simulator": "Simulator", "usb": "USB machine"}  # any Grbl, grblHAL or FluidNC over USB
OPEN_TYPES = ["svg", "dxf", "nc", "gcode", "ngc", "tap", "studio"]
SMOKE_TIMEOUT_S = 90.0
PICK_FOLDER_WAIT_S = 600.0  # the folder chooser waits for the person (a server thread holds the request)
BRIDGE_JS = Path(__file__).with_name("bridge.js")
WEBSITE = "https://ottercnc.org"

NAVY, CREAM = "#0A3042", "#FFF4E0"  # brand/BRAND.md
LOADING_HTML = """<!DOCTYPE html><html><body style="margin:0;background:#0A3042;color:#FFF4E0;
font:13px -apple-system,'Segoe UI',system-ui,sans-serif;display:flex;align-items:center;justify-content:center;height:100vh">
<div style="text-align:center"><div style="font-size:17px;font-weight:600;letter-spacing:.02em">OtterCNC</div>
<div style="margin-top:8px;opacity:.75">Starting the {machine}…</div></div></body></html>"""
ERROR_HTML = """<!DOCTYPE html><html><body style="margin:0;background:#0A3042;color:#FFF4E0;
font:13px -apple-system,'Segoe UI',system-ui,sans-serif;padding:40px"><h2 style="font-size:15px">OtterCNC could
not start its server</h2><pre style="white-space:pre-wrap;color:#ffb4a8">{error}</pre>
<p style="opacity:.75">Log: {log}. Machine &gt; Machine lets you pick another machine.</p></body></html>"""
MACHINE_TEXT = "The app restarts with the other machine. Your document and layout are kept."
QUIT_TITLE = "Quit and STOP the machine?"


def quit_text(why: list[str]) -> str:
    return (f"In progress: {'; '.join(why)}.\n\nQuitting stops the machine now (feed hold, then reset). "
            "Homing is lost and the job does not resume by itself.")


def restart_refused_text(why: list[str]) -> str:
    return (f"In progress: {'; '.join(why)}.\n\nOtterCNC restarts only when no job is running, held or "
            "paused and the machine is still. Finish or stop the job first.")


UPDATE_RECHECK_S = 6 * 3600.0  # while the app is open, the feed is asked again this often


class JsCall(NamedTuple):
    body: str  # an async function body; `await` allowed; names in args are in scope
    args: dict
    timeout: float | None = None  # seconds a shell that polls for the answer waits (None: its default)


def js_expr(call: JsCall) -> str:
    """One expression running the call (for shells that can only evaluate a string)."""
    names = ", ".join(call.args)
    return f"(async ({{{names}}}) => {{ {call.body} }})({json.dumps(call.args)})"


class Shell(Protocol):
    def run_js(self, call: JsCall, done=None) -> None: ...  # done(result, error_text | None)
    def on_ui(self, fn, *args) -> None: ...                 # run fn on the UI thread
    def show_page(self, url: str) -> None: ...
    def show_html(self, html: str) -> None: ...
    def alert(self, title: str, text: str) -> None: ...
    def request_quit(self) -> None: ...                     # the normal quit path (asks if busy)
    def pick_folder(self, start: str, done) -> None: ...    # the system folder chooser; done(path | None)


def _html(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# ------------------------------------------------------------------ files kept in the data root
def load_storage(root: Path) -> dict:
    try:
        d = json.loads((root / "ui" / "localstorage.json").read_text())
        return {str(k): str(v) for k, v in d.items()} if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def storage_seed_js(root: Path) -> str:
    """Put the saved page storage back before the page's scripts run (once per web view)."""
    snap = load_storage(root)
    return ("(()=>{try{if(localStorage.getItem(%s))return;const s=%s;for(const k in s)"
            "localStorage.setItem(k,s[k]);localStorage.setItem(%s,'1');}catch(e){}})();"
            % (json.dumps(SEEDED_FLAG), json.dumps(snap), json.dumps(SEEDED_FLAG)))


def save_storage(root: Path, text) -> bool:
    if not text:
        return False
    try:
        data = json.loads(str(text))
    except ValueError:
        return False
    if not isinstance(data, dict):
        return False
    data.pop(SEEDED_FLAG, None)
    paths.write_json_atomic(root / "ui" / "localstorage.json", data)
    return True


def load_recent(root: Path) -> list[str]:
    try:
        d = json.loads((root / "recent.json").read_text())
        return [str(x) for x in d if isinstance(x, str)][:MAX_RECENT] if isinstance(d, list) else []
    except (OSError, ValueError):
        return []


def add_recent(root: Path, path: Path) -> None:
    p = str(Path(path).resolve())
    rec = [p] + [x for x in load_recent(root) if x != p]
    paths.write_json_atomic(root / "recent.json", rec[:MAX_RECENT])


def clear_recent(root: Path) -> None:
    paths.write_json_atomic(root / "recent.json", [])


def relaunch_command(pid: int, frozen: bool, executable: str, argv: list[str],
                     platform: str = sys.platform) -> list[str]:
    """The command that starts a new copy once `pid` has exited (machine switch)."""
    keep, skip = [], False
    for a in argv:  # the machine comes from settings.json on the next start
        if skip or a == "--machine":
            skip = a == "--machine"
            continue
        keep.append(a)
    if platform == "win32":
        return ["powershell", "-NoProfile", "-Command",
                f"Wait-Process -Id {pid} -ErrorAction SilentlyContinue; Start-Process -FilePath "
                f"{json.dumps(executable)}" + (f" -ArgumentList {json.dumps(subprocess.list2cmdline(keep))}"
                                               if keep else "")]
    if frozen and platform == "darwin":
        bundle = Path(executable).resolve().parents[2]  # Studio.app/Contents/MacOS/Studio
        from .install import keep_args  # data root, debug…: the same options again (not files)
        extra = keep_args(keep)
        tail = f'open -n "{bundle}"' + (" --args " + " ".join(f'"{a}"' for a in extra) if extra else "")
    else:
        target = os.environ.get("APPIMAGE") or executable  # an AppImage relaunches itself
        tail = " ".join(f'"{a}"' for a in [target, *keep])
    return ["/bin/sh", "-c", f"while kill -0 {pid} 2>/dev/null; do sleep 0.2; done; {tail}"]


def relaunch() -> None:
    cmd = relaunch_command(os.getpid(), paths.frozen(), sys.executable,
                           sys.argv[1:] if paths.frozen() else sys.argv)
    flags = {"creationflags": 0x00000008} if sys.platform == "win32" else {"start_new_session": True}
    subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     close_fds=True, **flags)


# ------------------------------------------------------------------ the controller
@dataclass
class Controller:
    root: Path
    settings: paths.Settings
    opts: dict
    shell: object = None
    embedded: server.Embedded | None = None
    pending: list = field(default_factory=list)
    quitting: bool = False
    relaunch_after_quit: bool = False
    exit_code: int = 0
    last_storage: str | None = None
    update_quit: bool = False  # this quit is "Update now": install, then start the new build
    _update_loop_started: bool = False
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def __post_init__(self) -> None:
        self.updater = updater.Updater(self)

    def run_page(self, body: str, args: dict, done=None) -> None:
        """An async function body in the page, on the UI thread; done(result, error_text)."""
        self.shell.on_ui(self.shell.run_js, JsCall(body, args), done)

    @property
    def machine_label(self) -> str:
        return MACHINE_LABELS[self.settings.machine]

    # ---- first run and machine choice
    def needs_first_run(self) -> bool:
        """Never asks before the window opens: the app starts on the Simulator and its own setup
        wizard (in the page) adds the real machine, switching to USB through /api/desktop."""
        return False

    def finish_first_run(self, machine: str | None) -> None:
        if machine in paths.MACHINES:
            self.settings = self.settings.with_(machine=machine)
        self.settings = self.settings.with_(first_run_done=True)
        self.settings.save(self.root)

    def switch_machine(self, machine: str) -> bool:
        """Save the choice and quit for a relaunch; False when nothing changes."""
        if machine == self.settings.machine or machine not in paths.MACHINES:
            return False
        self.settings = self.settings.with_(machine=machine)
        self.settings.save(self.root)
        self.relaunch_after_quit = True
        return True

    def pick_folder(self, start: str = "", timeout_s: float = PICK_FOLDER_WAIT_S) -> str | None:
        """The system's folder chooser, from a server thread: the shell shows it on the UI thread and
        this waits for the answer (None: cancelled, or no answer in timeout_s)."""
        got: dict = {}
        done = threading.Event()

        def answer(path) -> None:
            got["path"] = str(path) if path else None
            done.set()
        self.shell.on_ui(self.shell.pick_folder, start, answer)
        done.wait(timeout_s)
        return got.get("path")

    def set_update_check(self, on: bool) -> None:
        """The one switch behind the menu's "Check for Updates at Launch" and Settings > Updates
        "Check automatically". Turned on while the app runs, the checks start now, not at the next launch."""
        self.settings = self.settings.with_(update_check=bool(on))
        self.settings.save(self.root)
        if on and self.embedded is not None and not self.opts.get("smoke"):
            self.start_update_loop()

    # ---- server
    def start_server(self) -> None:
        """Blocking (call from a worker thread); tells the shell when the page can load."""
        t0 = time.time()
        try:
            argv = paths.server_argv(self.settings, ideal=self.opts.get("ideal", False),
                                     portd=self.opts.get("portd"))
            emb = server.start(self.root, argv)
        except BaseException as exc:  # SystemExit from gserve's argument checks too
            err = "".join(traceback.format_exception_only(type(exc), exc)).strip()
            print(f"desktop: server failed: {err}\n{traceback.format_exc()}", file=sys.stderr, flush=True)
            self.exit_code = 1
            self.shell.on_ui(self.shell.show_html, ERROR_HTML.format(error=_html(err), log=_html(
                str(self.root / "logs"))))
            if self.opts.get("smoke"):
                self.smoke_result(False, f"server failed: {err}")
            return
        print(f"desktop: server up in {time.time() - t0:.2f} s", flush=True)
        self.embedded = emb
        # the page's setup wizard can ask for the other machine (the shell confirms, then relaunches)
        emb.app.desktop = {"machine": self.settings.machine,
                           "switch": lambda m: self.shell.on_ui(self.shell.switch_to, m),
                           "pick_folder": self.pick_folder,
                           "updates": self.update_info, "check_updates": self.check_now,
                           "set_update_check": self.set_update_check}
        self.shell.on_ui(self.shell.show_page, emb.launch_url())
        if self.opts.get("smoke"):
            threading.Thread(target=self.smoke, name="studio-smoke", daemon=True).start()
        else:
            update.clear_downloads(self.root)  # an update installed last time leaves its file behind
            if self.settings.update_check:
                self.start_update_loop()

    # ---- updates (update.py, install.py, updater.py; settings.json "update_check", default on)
    def start_update_loop(self) -> None:
        with self._lock:
            if self._update_loop_started:
                return
            self._update_loop_started = True
        threading.Thread(target=self.update_loop, name="update-check", daemon=True).start()

    def update_loop(self, every_s: float = UPDATE_RECHECK_S) -> None:
        """At launch, then every few hours while the app stays open (people leave it running for
        days). A later check offers only a build newer than the last one offered, so an update the
        person dismissed does not come back until there is a newer one."""
        offered = 0
        while not self.quitting:
            if self.settings.update_check and self.updater.state in ("none", "offer", "error"):
                cur = about.version_info()
                found, _err = update.fetch(cur, None)
                if found is not None and found.build > offered:
                    offered = found.build
                    self.updater.offer(found)
            t_end = time.time() + every_s
            while not self.quitting and time.time() < t_end:
                time.sleep(min(30.0, max(0.0, t_end - time.time())))

    def _check(self, url: str | None, manual: bool) -> tuple[update.Update | None, dict]:
        """One GET of the release feed; a newer build puts the update chip in the page (shown again
        after × when the person asked). The answer: result offer | current | error | source."""
        cur = about.version_info()
        found, err = update.fetch(cur, url)
        if found is not None:
            self.updater.offer(found, force=manual)
            return found, {"result": "offer", "version": self.updater.label() or found.version}
        if err is not None:
            return None, {"result": "error", "title": "Couldn't check for updates",
                          "text": "ottercnc.org could not be reached. Check your internet connection, then try again."}
        if not update._VERSION.match(str(cur.get("version"))):
            return None, {"result": "source", "title": "Run from source",
                          "text": "This copy of OtterCNC runs from source: update it with git."}
        return None, {"result": "current", "title": "OtterCNC is up to date",
                      "text": f"Version {cur.get('version')} (build {cur.get('build', '?')}) is the newest."}

    def check_for_update(self, url: str | None = None, manual: bool = False) -> update.Update | None:
        """From the menu (manual), "up to date" and failures are said in a dialog too."""
        found, said = self._check(url, manual)
        if found is None and manual:
            self.shell.on_ui(self.shell.alert, said["title"], said["text"])
        return found

    def update_info(self) -> dict:
        """Settings > Updates: this build, the switch, and what the update notice is doing."""
        v = about.version_info()
        return {"version": str(v.get("version")), "build": v.get("build"), "text": about.version_text(v),
                "check": bool(self.settings.update_check), "state": self.updater.state,
                "offered": self.updater.label()}

    def check_now(self, url: str | None = None) -> dict:
        """Settings > Updates > Check now: the menu's check, answered in the page instead of a dialog.
        While an update downloads or waits, nothing is asked again."""
        if self.updater.state not in ("none", "offer", "error"):
            return {"result": "updating", "version": self.updater.label(),
                    "text": f"Updating to {self.updater.label()}: the update notice says how far."}
        _found, said = self._check(url, True)
        said.pop("title", None)
        return said

    def update_blockers(self) -> list[str]:
        """Asked of the server right before installing or restarting."""
        emb = self.embedded
        return emb.update_blockers() if emb is not None else []

    def quit_for_update(self) -> None:
        self.update_quit = True
        self.shell.on_ui(self.shell.request_quit)

    def refuse_update_quit(self) -> bool:
        """Called by the shell's quit path: True (and back to waiting) when this is the update's
        quit and the machine turned busy since the check. The quit is then cancelled quietly."""
        if not self.update_quit:
            return False
        why = self.update_blockers()
        if not why:
            return False
        self.update_quit = False
        self.updater.quit_refused(why)
        return True

    def restart(self) -> list[str]:
        """OtterCNC > Restart: refused (reasons returned) while a job runs or the machine moves."""
        why = self.update_blockers()
        if why:
            return why
        self.relaunch_after_quit = True
        self.shell.on_ui(self.shell.request_quit)
        return []

    def page_loaded(self) -> None:
        """The Studio page (not the loading page) finished loading: hand it the queued files."""
        with self._lock:
            pending, self.pending = self.pending, []
        for p in pending:
            self.open_file(p)

    # ---- files from outside
    def open_file(self, path: Path) -> None:
        if self.embedded is None:  # before the server is up: after the page loads
            with self._lock:
                self.pending.append(Path(path))
            return
        app = self.embedded.app
        try:
            o = fileopen.open_path(Path(path), Path(app.jobs.root), getattr(app, "jobs_post_prefix", ""))
        except fileopen.OpenRefused as exc:
            self.shell.on_ui(self.shell.alert, "OtterCNC can't open this file", str(exc))
            return
        add_recent(self.root, Path(path))
        if o.kind == "design":
            call = JsCall("return await window.studioDesktop.importDesign(n, t);", {"n": o.name, "t": o.text})
        elif o.kind == "doc":
            call = JsCall("return await window.studioDesktop.openDoc(t, n);", {"n": o.name, "t": o.text})
        else:
            call = JsCall("return await window.studioDesktop.loadJob(id, n);", {"id": o.job_id, "n": o.name})
        self.shell.on_ui(self.shell.run_js, call)

    # ---- quitting
    def busy_reasons(self) -> list[str]:
        return self.embedded.busy_reasons() if self.embedded is not None else []

    def store_page_storage(self, text) -> None:
        if text and text != self.last_storage and save_storage(self.root, text):
            self.last_storage = str(text)

    def shutdown(self) -> None:
        """Stop the machine if anything is in progress, close the server; relaunch if asked.
        Safe to call more than once."""
        with self._lock:
            emb, self.embedded = self.embedded, None
        if emb is not None:
            why = emb.shutdown("Studio quit")
            if why:
                print(f"desktop: quit mid-motion, machine stopped ({'; '.join(why)})", flush=True)
        if self.updater.finish(relaunch=self.update_quit or self.relaunch_after_quit):
            self.relaunch_after_quit = False  # the update's helper starts the new build
        if self.relaunch_after_quit:
            self.relaunch_after_quit = False
            relaunch()

    # ---- smoke test (CI: --smoke-test)
    def smoke(self) -> None:
        """Health and page checks on the running app, then the normal quit path."""
        if getattr(sys, "frozen", False) and not sys.flags.utf8_mode:
            self.smoke_result(False, "the packaged Python is not in UTF-8 mode (desktop/studio.spec)")
            return
        emb, t0 = self.embedded, time.time()
        try:
            base = f"http://127.0.0.1:{emb.port}"
            h = json.loads(urllib.request.urlopen(base + "/api/health", timeout=10).read())
            assert h.get("ok") is True, f"/api/health said {h}"
            import http.cookiejar
            plain = urllib.request.Request(emb.url)
            try:
                urllib.request.urlopen(plain, timeout=10)
                raise AssertionError("/studio/ opened without the app's launch link")
            except urllib.error.HTTPError as exc:
                assert exc.code == 403, f"/studio/ without a session: {exc.code}"
            jar = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
            html = jar.open(emb.launch_url(), timeout=10).read()
            assert b"<title>OtterCNC</title>" in html, "/studio/ is not the OtterCNC page"
            import ssl  # HTTPS (update feed, data sharing) needs CA certificates the frozen app carries
            cas = ssl.create_default_context().cert_store_stats().get("x509_ca", 0)
            assert cas > 0, "no CA certificates: HTTPS to ottercnc.org would fail (SSL_CERT_FILE)"
            ready = threading.Event()
            state: dict = {}

            def got(result, err):
                if result:
                    try:
                        state.update(json.loads(str(result)))
                    except ValueError:
                        pass
                if state.get("ready"):
                    ready.set()
            while not ready.is_set() and time.time() - t0 < SMOKE_TIMEOUT_S:
                self.shell.on_ui(self.shell.run_js, JsCall(
                    "return window.studioDesktop ? window.studioDesktop.state() : null;", {}), got)
                ready.wait(1.0)
            assert ready.is_set(), "the page never reported ready"
            t_page = time.time() - t0
            # the window itself is the person (the launch link's cookie): a person-only read answers
            seen: dict = {}
            done = threading.Event()
            self.shell.on_ui(self.shell.run_js, JsCall(
                "const r = await fetch('/api/studio/settings'); return String(r.status);", {}),
                lambda res, err: (seen.update(status=res, err=err), done.set()))
            done.wait(15)
            assert str(seen.get("status")) == "200", f"the window has no person session: {seen}"
            term = self.smoke_terminal()
            picked = self.smoke_picked_sim()
            stays = self.smoke_awake()
            solver = self.smoke_solver()
            self.smoke_result(True, f"health ok, page ready in {t_page:.1f} s, ws {state.get('ws')}, "
                                    f"terminal {term}, {picked}, {stays}, {solver}")
        except Exception as exc:
            self.smoke_result(False, repr(exc))
        self.shell.on_ui(self.shell.request_quit)

    def smoke_awake(self) -> str:
        """The packaged app can keep this computer awake for a job (tools/awake.py). macOS and
        Windows must accept it; a Linux without systemd-inhibit has nothing to ask."""
        import awake
        a = awake.Awake()
        a.on()
        held = a.held
        a.off()
        assert held or sys.platform not in ("darwin", "win32"), "could not keep the computer awake"
        return "stays awake for a job" if held else "no way to stay awake here"

    def smoke_solver(self) -> str:
        """A plan solved in its own process by this executable (tools/intent/worker.py). The app falls back
        to the server's process without a word on screen, only slower, so nobody would report it."""
        from intent import api, worker
        spec, prof = api._load({
            "name": "smoke", "stock": {"x": 60, "y": 40, "z": 6, "material": "6061"}, "tools": ["201"],
            "machine": "shapeoko-4xl", "features": [
                {"id": "a", "kind": "pocket", "geometry": {"rect": [15, 10, 45, 30]}, "depth": 2,
                 "intent": {"tolerance_mm": 0.11}}]}, None)
        t0 = time.time()
        plan, _ = worker.solve(spec, prof)   # WorkerFailed here fails the smoke test
        assert plan.jobs, "the solver's process returned a plan with no jobs"
        return f"planned in its own process in {time.time() - t0:.1f} s"

    def smoke_picked_sim(self) -> str:
        """The setup picker's path in the packaged app: the simulator built as the X-Carve Pro 4x4,
        connected and homed, must home front-left with its whole travel allowed. Build 29 homed it
        back-right: its controller simulator (controllers/sim_grbl_xcp) was not found in the app."""
        seen: dict = {}
        done = threading.Event()
        js = """
            const t0 = performance.now(), at = window.__pickedAt = [];   // how far it got, if it stalls
            const mark = n => at.push(n + ' ' + ((performance.now() - t0) / 1000).toFixed(1) + ' s');
            const post = async (u, d) => { const r = await fetch(u, {method: 'POST',
                headers: {'Content-Type': 'application/json'}, body: JSON.stringify(d || {})});
                return [r.status, await r.json()]; };
            const sw = await post('/api/sim/machine', {preset: 'x-carve-pro-4x4', config: {size: '4x4'}});
            if (sw[0] !== 200) return JSON.stringify({error: 'switch ' + sw[0] + ' ' + JSON.stringify(sw[1])});
            mark('switched');
            await post('/api/connect'); mark('connected');
            await post('/api/home'); mark('home sent');
            let s = {};
            for (let i = 0; i < 120; i++) {
                s = await (await fetch('/api/status')).json();
                if (s.homed && String(s.state || '').startsWith('Idle')) break;
                await new Promise(r => setTimeout(r, 250));
            }
            mark('homed');
            await post('/api/disconnect'); mark('disconnected');
            // every machine the grid offers must build here: up to build 41 the Tormach's controller was not in the app
            const list = await (await fetch('/api/sim/machines')).json(), bad = [];
            for (const m of list.machines) {
                const r = m.simulatable ? await post('/api/sim/machine', {id: m.id}) : [0, m];
                if (r[0] !== 200) bad.push(m.id + ': ' + JSON.stringify(r[1]));
            }
            mark(list.machines.length + ' machines built');
            if (bad.length || list.machines.length < 10) return JSON.stringify({error: 'machines: ' + (bad.join('; ') || list.machines.length)});
            return JSON.stringify({at, controller: sw[1].controller_sim, mpos: s.mpos, box: s.box});
        """
        # longer than the web shell's 5 s default: build 31 got no answer in that time on Windows
        self.shell.on_ui(self.shell.run_js, JsCall(js, {}, timeout=55),
                         lambda res, err: (seen.update(res=res, err=err), done.set()))
        done.wait(60)
        if not seen.get("res"):
            back = threading.Event()
            self.shell.on_ui(self.shell.run_js, JsCall("return JSON.stringify(window.__pickedAt || null);", {}),
                             lambda res, err: (seen.update(reached=res or err), back.set()))
            back.wait(10)
        got = json.loads(str(seen.get("res") or "{}") or "{}")
        assert not got.get("error") and got.get("mpos"), f"picked simulator: {seen}"
        x, box = got["mpos"][0], got.get("box") or {}
        assert got.get("controller") == "controllers/sim_grbl_xcp.py", f"X-Carve controller: {got}"
        assert x < -1000, f"the X-Carve homed at X {x}, not front-left: {got}"
        bx = box.get("X") or [0, 0]
        assert bx[1] - bx[0] > 1000, f"the X-Carve's allowed X box is {bx}: {got}"
        return f"picked X-Carve homed X {x:.1f}, box X {bx[0]:.1f} to {bx[1]:.1f} ({', '.join(got['at'])})"

    def smoke_terminal(self) -> str:
        """The Terminal pane's path from the window: its WebSocket (CSP connect-src, the page's
        session) to a shell on the frozen server's PTY (pywinpty's ConPTY on Windows), a command typed,
        its output read back. Proves the bundle carries what the terminal needs on this OS."""
        line = 'echo ("OTTER" + 6*7)' if sys.platform == "win32" else "echo OTTER$((6*7))"
        js = ("const ws = new WebSocket(`ws://${location.host}/api/terminal/ws`); ws.binaryType = 'arraybuffer';"
              "let out = ''; const dec = new TextDecoder();"
              "const r = await new Promise(res => {"
              " const t = setTimeout(() => res('timeout: ' + out.slice(-300)), 30000);"
              f" ws.onopen = () => setTimeout(() => ws.send(new TextEncoder().encode({json.dumps(line + chr(13))})), 1500);"
              " ws.onmessage = e => { if (typeof e.data === 'string') { out += e.data; return; }"
              "   out += dec.decode(e.data, {stream: true}); if (out.includes('OTTER42')) { clearTimeout(t); res('ok'); } };"
              " ws.onerror = () => { clearTimeout(t); res('websocket error'); }; });"
              "ws.close(); return r;")
        seen: dict = {}
        done = threading.Event()
        self.shell.on_ui(self.shell.run_js, JsCall(js, {}, 40.0), lambda res, err: (seen.update(r=res, err=err), done.set()))
        done.wait(45)
        assert str(seen.get("r")) == "ok", f"the terminal did not run a command: {seen}"
        return "ok"

    def smoke_result(self, ok: bool, msg: str) -> None:
        self.exit_code = 0 if ok else 1
        out = {"ok": ok, "msg": msg, "platform": sys.platform, "shell": type(self.shell).__name__,
               "t": time.strftime("%Y-%m-%dT%H:%M:%S")}
        paths.write_json_atomic(self.root / "logs" / "smoke.json", out)
        print(f"desktop: smoke {'PASS' if ok else 'FAIL'}: {msg}", flush=True)
        if not ok:
            self.shell.on_ui(self.shell.request_quit)


def smoke_watchdog(seconds: float) -> None:
    """A smoke test that hangs must still end (CI): hard exit 2."""
    def bite():
        time.sleep(seconds)
        print("desktop: smoke test timed out", flush=True)
        os._exit(2)
    threading.Thread(target=bite, name="smoke-watchdog", daemon=True).start()


# ------------------------------------------------------------------ one instance (Windows, Linux)
class InstanceGate:
    """Windows and Linux start a new process for each double-clicked file. The first OtterCNC
    listens on 127.0.0.1 (port and a random token in run/instance.json, owner-only); a later
    one hands its files over and exits, so one server owns the machine. macOS needs none of
    this: LaunchServices sends open events to the running app."""

    def __init__(self, root: Path) -> None:
        self.file = root / "run" / "instance.json"
        self.sock = None
        self.token = ""

    def forward(self, files: list[Path]) -> bool:
        import socket
        try:
            d = json.loads(self.file.read_text())
            with socket.create_connection(("127.0.0.1", int(d["port"])), timeout=2) as s:
                s.sendall((json.dumps({"token": d["token"], "open": [str(p) for p in files]}) + "\n").encode())
                return s.makefile().readline().strip() == "ok"
        except (OSError, ValueError, KeyError, TypeError):
            return False

    def listen(self, on_open) -> None:
        import secrets
        import socket
        self.token = secrets.token_hex(16)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(4)
        paths.write_json_atomic(self.file, {"port": self.sock.getsockname()[1], "token": self.token,
                                            "pid": os.getpid()})
        try:
            os.chmod(self.file, 0o600)
        except OSError:
            pass
        threading.Thread(target=self._serve, args=(on_open,), name="studio-instance", daemon=True).start()

    def _serve(self, on_open) -> None:
        while self.sock is not None:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn:
                try:
                    conn.settimeout(2)
                    msg = json.loads(conn.makefile().readline())
                    ok = isinstance(msg, dict) and msg.get("token") == self.token
                    files = [Path(p) for p in msg.get("open", []) if isinstance(p, str)] if ok else []
                    conn.sendall(b"ok\n" if ok else b"no\n")
                except (OSError, ValueError):
                    continue
            if ok:
                on_open(files)

    def close(self) -> None:
        s, self.sock = self.sock, None
        if s is not None:
            s.close()
            try:
                if json.loads(self.file.read_text()).get("token") == self.token:
                    self.file.unlink()
            except (OSError, ValueError):
                pass


def open_with_system(path: Path | str, platform: str = sys.platform) -> None:
    """A document, folder or https URL in the system's own app (Explorer, the file manager, a
    text viewer, the browser)."""
    if platform == "win32":
        os.startfile(str(path))  # noqa: S606 - a local path we chose
    else:
        subprocess.Popen(["open" if platform == "darwin" else "xdg-open", str(path)],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def doc_path(rel: str) -> Path:
    """A repo document: bundled flat in <bundle>/docs, or read from the repo from source."""
    return paths.code_dir() / "docs" / Path(rel).name if paths.frozen() else paths.REPO / rel
