"""The Windows and Linux shell: pywebview (Edge WebView2 on Windows, Qt WebEngine on Linux)
around the same embedded server and the same page bridge as the macOS shell.

Same behaviours as shell_mac where pywebview allows:
  - native menu bar (pywebview menus; no key equivalents there, the page's own Ctrl shortcuts
    apply: keys.js treats Ctrl as Cmd)
  - first run asks Simulator or USB machine, in the window itself
  - files from the command line (double-click, Open With) and from a second launch (InstanceGate)
  - quit mid-motion asks first; Stop and Quit STOPs the machine (same rule as macOS and portd)
  - page storage mirrored to <data>/ui/localstorage.json (the port, so the origin, changes)
  - window size and position remembered in <data>/ui/window.json
Threads: pywebview owns the main thread; every window call here is made from a worker thread,
as pywebview expects (its calls marshal to the GUI thread themselves).
"""
from __future__ import annotations

import json
import sys
import threading
import time
import uuid
from pathlib import Path

import webview
from webview.menu import Menu, MenuAction, MenuSeparator

from . import about, core, menus, paths
from .core import LOADING_HTML, MACHINE_LABELS, STORAGE_SAVE_S, JsCall

MIN_W, MIN_H = 1280, 760  # UX-SPEC 1
JS_TIMEOUT_S = 5.0
QUIT_TIMEOUT_S = 3.0
QUIT_ASK_S = 24 * 3600.0  # the question waits for the operator; the machine keeps running meanwhile
ZOOM_KEY = "__studio_desktop_zoom"
FILE_TYPES = {
    "open": ("OtterCNC files (*.svg;*.dxf;*.nc;*.gcode;*.ngc;*.tap;*.studio)", "All files (*.*)"),
    "import": ("Designs (*.svg;*.dxf)",),
    "gcode": ("G-code (*.nc;*.gcode;*.ngc;*.tap)",),
}

FIRST_RUN_HTML = """<!DOCTYPE html><html><body style="margin:0;background:#16181d;color:#d7dae0;
font:13px 'Segoe UI',system-ui,sans-serif;display:flex;align-items:center;justify-content:center;height:100vh">
<div style="max-width:520px"><div style="font-size:17px;font-weight:600">{title}</div>
<p style="color:#9aa1ad;line-height:1.5">{text}</p>
<div style="display:flex;gap:10px;margin-top:18px">
<button autofocus onclick="window.__studioChoice='simulator';this.parentNode.textContent='Starting…'"
 style="padding:8px 16px">Simulator</button>
<button onclick="window.__studioChoice='usb';this.parentNode.textContent='Starting…'"
 style="padding:8px 16px">USB machine</button></div>
</div></body></html>"""


class WebShell:
    """core.Shell on pywebview."""

    def __init__(self, opts: dict) -> None:
        self.opts = opts
        self.root: Path = opts["data_root"]
        self.ctl = core.Controller(self.root, opts["settings"], opts, shell=self)
        self.window = None
        self.chosen = threading.Event()
        self.studio_url = ""
        self.bridged_url = ""
        self.gate = core.InstanceGate(self.root)
        self.stop_timer = threading.Event()
        self.asking = threading.Event()

    # ------------------------------------------------------------------ core.Shell
    def run_js(self, call: JsCall, done=None) -> None:
        def work():
            res, err = self.eval_js(call, call.timeout or JS_TIMEOUT_S)
            if err is not None and done is None:
                print(f"desktop: page call failed: {err} ({call.body[:60]})", file=sys.stderr, flush=True)
            if done is not None:
                done(res, err)
        threading.Thread(target=work, name="studio-js", daemon=True).start()

    def eval_js(self, call: JsCall, timeout: float = JS_TIMEOUT_S):
        """Run an async function body in the page; (result, error_text). Blocking: worker threads only.

        Studio's CSP has no 'unsafe-eval', so pywebview's evaluate_js (an eval() in the page) and its
        js_api (new Function) are refused there. run_js is the engine's own script call, which CSP
        does not govern: one call starts the function and parks its answer in the page, short
        calls collect it."""
        if self.window is None:
            return None, "no window"
        token = json.dumps(uuid.uuid4().hex)
        names = ", ".join(call.args)
        start = (f"(window.__studioAns = window.__studioAns || {{}}, (async ({{{names}}}) => {{ try {{ return {{ok: true,"
                 f" v: await (async () => {{ {call.body} }})()}}; }} catch (e) {{ return {{ok: false,"
                 f" e: String(e && e.message || e)}}; }} }})({json.dumps(call.args)})"
                 f".then(r => {{ window.__studioAns[{token}] = JSON.stringify(r === undefined ? null : r); }}), 1)")
        poll = (f"(() => {{ const a = window.__studioAns && window.__studioAns[{token}];"
                f" if (a !== undefined) delete window.__studioAns[{token}]; return a === undefined ? '' : a; }})()")
        t_end = time.time() + timeout
        try:
            self.window.run_js(start)
            raw = ""
            while not raw and time.time() < t_end:
                raw = str(self.window.run_js(poll) or "")
                if not raw:
                    time.sleep(0.03)
        except Exception as exc:  # window gone
            return None, repr(exc)
        if not raw:
            return None, "page did not answer"
        try:
            r = json.loads(raw)
        except ValueError:
            return None, f"unreadable answer {raw[:80]!r}"
        if isinstance(r, dict) and r.get("ok") is True:
            return r.get("v"), None
        err = r.get("e") if isinstance(r, dict) else repr(r)
        print(f"desktop: page call failed: {err}", file=sys.stderr, flush=True)
        return None, str(err)

    def on_ui(self, fn, *args) -> None:
        threading.Thread(target=fn, args=args, name="studio-ui", daemon=True).start()

    def show_page(self, url: str) -> None:
        self.studio_url = url.partition("?")[0]  # the page after the one-time link's redirect
        base = url.split("/studio/")[0]
        if core.load_storage(self.root):  # seed localStorage of this origin before Studio's scripts run
            try:
                self.window.load_url(base + "/api/health")
                self.window.events.loaded.wait(15)
                self.window.run_js(core.storage_seed_js(self.root))
            except Exception as exc:  # the page still works, with default layout
                print(f"desktop: storage not restored: {exc!r}", file=sys.stderr, flush=True)
        self.window.load_url(url)
        threading.Thread(target=self.storage_loop, name="studio-storage", daemon=True).start()

    def show_html(self, html: str) -> None:
        self.window.load_html(html)

    def alert(self, title: str, text: str) -> None:
        self.window.create_confirmation_dialog(title, text)

    def request_quit(self) -> None:
        if self.window is not None:
            self.window.destroy()  # closing runs on_closing: the same checks as the close box

    # ------------------------------------------------------------------ window
    def window_state(self) -> dict:
        try:
            d = json.loads((self.root / "ui" / "window.json").read_text())
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def save_window_state(self) -> None:
        w = self.window
        try:
            st = {"width": int(w.width), "height": int(w.height), "x": int(w.x), "y": int(w.y)}
        except Exception:
            return
        if st["width"] >= MIN_W // 2 and st["height"] >= MIN_H // 2:
            paths.write_json_atomic(self.root / "ui" / "window.json", st)

    def create(self) -> None:
        st = self.window_state()
        first = self.ctl.needs_first_run()
        if not first:
            if not self.opts.get("smoke"):
                self.ctl.finish_first_run(None)
            self.chosen.set()
        html = (FIRST_RUN_HTML.format(title='', text='') if first
                else LOADING_HTML.format(machine=MACHINE_LABELS[self.ctl.settings.machine]))
        self.window = webview.create_window(
            self.title(), html=html,
            width=max(int(st.get("width", 1600)), MIN_W), height=max(int(st.get("height", 1000)), MIN_H),
            x=st.get("x"), y=st.get("y"), min_size=(MIN_W, MIN_H), background_color="#16181D",
            text_select=True, menu=self.build_menus())
        self.window.events.closing += self.on_closing
        self.window.events.loaded += self.on_loaded

    def title(self) -> str:
        return f"{paths.APP_NAME}: {MACHINE_LABELS[self.ctl.settings.machine]}"

    def started(self) -> None:
        """pywebview is up (worker thread): first run, then the server."""
        while not self.chosen.is_set():  # the first-run page's buttons set window.__studioChoice
            try:
                pick = str(self.window.run_js("String(window.__studioChoice || '')") or "")
            except Exception:
                pick = ""
            if pick in paths.MACHINES:
                self.ctl.finish_first_run(pick)
                self.chosen.set()
            else:
                time.sleep(0.2)
        self.window.set_title(self.title())
        if self.ctl.needs_first_run():  # (only if the page went away without an answer)
            self.ctl.finish_first_run("simulator")
        self.window.load_html(LOADING_HTML.format(machine=MACHINE_LABELS[self.ctl.settings.machine]))
        self.ctl.start_server()

    def on_loaded(self) -> None:
        url = self.window.get_current_url() or ""
        if not self.studio_url or not url.startswith(self.studio_url) or url == self.bridged_url:
            return
        self.bridged_url = url
        self.window.run_js(core.BRIDGE_JS.read_text())
        z = self.eval_js(JsCall("return localStorage.getItem(k);", {"k": ZOOM_KEY}))[0]
        if z:
            self.set_zoom(float(z))
        self.ctl.page_loaded()

    # ------------------------------------------------------------------ menus
    def build_menus(self) -> list[Menu]:
        out = []
        for title, items in menus.portable_menubar():
            out.append(Menu(title, [self.menu_item(it) for it in items]))
        return out

    def menu_item(self, it):
        if it is menus.SEP:
            return MenuSeparator()
        if it.submenu:
            kind = it.submenu[0]
            if kind == "recent":
                rec = [p for p in core.load_recent(self.root) if Path(p).exists()]
                return Menu(it.title, [MenuAction(Path(p).name, self._later(self.open_file, Path(p))) for p in rec]
                            or [MenuAction("(none yet)", lambda: None)])
            if kind == "machines":
                return Menu(it.title, [
                    MenuAction(("✓ " if k == self.ctl.settings.machine else "   ") + MACHINE_LABELS[k],
                               self._later(self.switch_to, k)) for k in paths.MACHINES])
            return MenuSeparator()
        return MenuAction(it.title, self._later(self.menu_action, it.action))

    def _later(self, fn, *args):
        """Menu callbacks: off the GUI thread (they may wait on dialogs or the page)."""
        return lambda: self.on_ui(fn, *args)

    def menu_action(self, action: str) -> None:
        print(f"desktop: menu {action}", flush=True)
        kind, _, name = action.partition(":")
        if kind == "cmd":
            self.run_js(JsCall("return await window.studioDesktop.run(id);", {"id": name}))
        elif kind == "ws":
            self.run_js(JsCall("return await window.studioDesktop.ws(id);", {"id": name}))
        elif kind == "mcmd":
            self.run_js(JsCall("return await window.studioDesktop.machine(id);", {"id": name}))
        elif kind == "app":
            getattr(self, f"do_{name}")()

    # ------------------------------------------------------------------ app actions
    def do_about(self) -> None:
        self.window.create_confirmation_dialog(
            f"About {paths.APP_NAME}", about.about_lines(MACHINE_LABELS[self.ctl.settings.machine]))

    def do_toggle_update_check(self) -> None:
        on = not self.ctl.settings.update_check
        self.ctl.set_update_check(on)
        self.alert("Update check", "OtterCNC will check ottercnc.org for a newer version at launch."
                   if on else "OtterCNC will not check for updates at launch.")

    def do_check_updates(self) -> None:
        if self.ctl.updater.state in ("offer", "error"):
            self.ctl.updater.on_action("install")
            return
        self.ctl.check_for_update(manual=True)

    def do_restart(self) -> None:
        why = self.ctl.restart()
        if why:
            self.alert(f"{paths.APP_NAME} can't restart now", core.restart_refused_text(why))

    def do_machine_settings(self) -> None:
        other = [m for m in paths.MACHINES if m != self.ctl.settings.machine][0]
        self.switch_to(other)

    def switch_to(self, machine: str) -> None:
        if machine == self.ctl.settings.machine:
            return
        if self.window.create_confirmation_dialog(
                f"Switch to {MACHINE_LABELS[machine]}?",
                f"{paths.APP_NAME} restarts with the other machine. Your document and layout are kept."):
            if self.ctl.switch_machine(machine):
                self.request_quit()

    def pick(self, kind: str) -> None:
        got = self.window.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=True,
                                             file_types=FILE_TYPES[kind])
        for p in got or ():
            self.open_file(Path(p))

    def pick_folder(self, start: str, done) -> None:
        """A folder for Haas programs (a USB stick, the Net Share); done(path | None)."""
        try:
            got = self.window.create_file_dialog(webview.FileDialog.FOLDER,
                                                 directory=start if start and Path(start).is_dir() else "")
        except Exception as exc:  # a dialog that fails says so and the page keeps its folder
            print(f"desktop: folder chooser failed: {exc!r}", file=sys.stderr, flush=True)
            got = None
        path = got if isinstance(got, str) else (got[0] if got else None)
        done(path)

    def do_open_panel(self) -> None:
        self.pick("open")

    def do_import_panel(self) -> None:
        self.pick("import")

    def do_gcode_panel(self) -> None:
        self.pick("gcode")

    def do_save_panel(self) -> None:
        name, _ = self.eval_js(JsCall("return window.studioDesktop.docName();", {}))
        got = self.window.create_file_dialog(webview.FileDialog.SAVE, save_filename=f"{name or 'Untitled'}.studio",
                                             file_types=("OtterCNC document (*.studio)",))
        if not got:
            return
        dest = Path(got if isinstance(got, str) else got[0])
        if dest.suffix != ".studio":
            dest = dest.with_name(dest.name + ".studio")
        text, err = self.eval_js(JsCall("return window.studioDesktop.docJSON();", {}))
        if err or not text:
            self.alert("Not saved", "The page did not return the document.")
            return
        dest.write_text(str(text), encoding="utf-8")
        core.add_recent(self.root, dest)
        self.run_js(JsCall("window.studioDesktop.toast(m, 'ok', 'Saved'); return true;", {"m": f"Saved {dest.name}"}))

    def do_undo(self) -> None:
        self.run_js(JsCall("return await window.studioDesktop.undo();", {}))

    def do_redo(self) -> None:
        self.run_js(JsCall("return await window.studioDesktop.redo();", {}))

    def do_stop(self) -> None:
        self.run_js(JsCall("return await window.studioDesktop.stop();", {}))

    def _exec(self, what: str) -> None:
        self.run_js(JsCall("return document.execCommand(c);", {"c": what}))

    def do_cut(self) -> None:
        self._exec("cut")

    def do_copy(self) -> None:
        self._exec("copy")

    def do_paste(self) -> None:
        self._exec("paste")

    def do_select_all(self) -> None:
        self._exec("selectAll")

    def do_fullscreen(self) -> None:
        self.window.toggle_fullscreen()

    def do_minimize(self) -> None:
        self.window.minimize()

    def do_quit(self) -> None:
        self.request_quit()

    def zoom(self) -> float:
        z, _ = self.eval_js(JsCall("return parseFloat(document.documentElement.style.zoom || '1');", {}))
        return float(z or 1.0)

    def set_zoom(self, z: float) -> None:
        z = max(0.5, min(2.0, round(z, 2)))
        self.run_js(JsCall("document.documentElement.style.zoom = String(z); localStorage.setItem(k, String(z));"
                           " return z;", {"z": z, "k": ZOOM_KEY}))

    def do_zoom_in(self) -> None:
        self.set_zoom(self.zoom() + 0.1)

    def do_zoom_out(self) -> None:
        self.set_zoom(self.zoom() - 0.1)

    def do_zoom_reset(self) -> None:
        self.set_zoom(1.0)

    def do_help_website(self) -> None:
        core.open_with_system(core.WEBSITE)

    def do_help_agent(self) -> None:
        self._doc("docs/API.md")

    def _doc(self, rel: str) -> None:
        p = core.doc_path(rel)
        if p.exists():
            core.open_with_system(p)

    def do_show_data(self) -> None:
        core.open_with_system(self.root)

    def do_show_logs(self) -> None:
        core.open_with_system(self.root / "logs")

    def open_file(self, path: Path) -> None:
        self.ctl.open_file(path)

    # ------------------------------------------------------------------ storage and quitting
    def storage_loop(self) -> None:
        while not self.stop_timer.wait(STORAGE_SAVE_S):
            self.save_storage()

    def save_storage(self) -> None:
        if self.ctl.embedded is None:
            return
        text, err = self.eval_js(JsCall("return window.studioDesktop ? window.studioDesktop.storage() : null;", {}),
                                 timeout=QUIT_TIMEOUT_S)
        if err is None:
            try:
                self.ctl.store_page_storage(text)
            except OSError as exc:
                print(f"desktop: storage not saved: {exc!r}", file=sys.stderr, flush=True)

    def on_closing(self) -> bool:
        """GUI thread. Let the close happen once quitting is decided; before that, decide on a
        worker thread (dialogs and page calls must not block the GUI thread) and close again."""
        if self.ctl.quitting:
            return True
        threading.Thread(target=self.decide_quit, name="studio-quit", daemon=True).start()
        return False

    def decide_quit(self) -> None:
        if self.ctl.refuse_update_quit():  # the machine turned busy: the update waits, nothing quits
            return
        why = self.ctl.busy_reasons()
        if why and not self.opts.get("smoke"):
            if self.asking.is_set():  # already on screen
                return
            self.asking.set()
            t0 = time.time()
            alive, err = self.eval_js(JsCall("return !!window.studioDesktop;", {}), timeout=3)
            if alive is True:
                stop, err = self.eval_js(JsCall("return await window.studioDesktop.confirmQuit(a, b);",
                                                {"a": core.QUIT_TITLE, "b": core.quit_text(why)}), timeout=QUIT_ASK_S)
            self.asking.clear()
            if err is not None or alive is not True:  # no page to ask in: a native dialog whose default (OK) keeps running
                stop = not self.window.create_confirmation_dialog(
                    core.QUIT_TITLE, core.quit_text(why) + "\n\nOK keeps OtterCNC running. Cancel stops the "
                    "machine and quits.")
            stop = stop is True
            how, _ = self.eval_js(JsCall("return JSON.stringify(window.__studioQuitHow || null);", {}), timeout=2)
            print(f"desktop: quit answer came from {how}", flush=True)
            print(f"desktop: quit asked mid-motion ({'; '.join(why)}): "
                  f"{'stop and quit' if stop else 'cancelled'} after {time.time() - t0:.1f} s", flush=True)
            if not stop:
                return
        self.save_storage()
        self.save_window_state()
        self.stop_timer.set()
        self.ctl.quitting = True
        self.ctl.shutdown()  # STOPs the machine first if anything is in progress
        self.window.destroy()


def run(opts: dict) -> int:
    root: Path = opts["data_root"]
    gate = core.InstanceGate(root)
    if not opts.get("smoke") and gate.forward(opts.get("open", [])):
        print("desktop: handed the files to the running OtterCNC", flush=True)
        return 0
    webview.settings["ALLOW_DOWNLOADS"] = True
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
    shell = WebShell(opts)
    shell.gate = gate
    for p in opts.get("open", []):
        shell.ctl.open_file(p)  # queued until the page is up
    if not opts.get("smoke"):
        gate.listen(lambda files: [shell.open_file(p) for p in files])
    shell.create()
    gui = "qt" if sys.platform.startswith("linux") else None
    base = paths.code_dir() if paths.frozen() else Path(__file__).resolve().parents[1]
    # WinForms needs an .ico (a .png crashes the window thread); Qt takes the .png
    icon = (base / "icons" / "OtterCNC.ico") if sys.platform == "win32" else (base / "icons" / "ottercnc.png")
    try:
        webview.start(shell.started, gui=gui, debug=bool(opts.get("debug")), private_mode=True,
                      icon=str(icon) if icon.exists() else None)
    finally:
        shell.stop_timer.set()
        gate.close()
        shell.ctl.quitting = True
        shell.ctl.shutdown()  # idempotent: covers a window closed by the system
    return shell.ctl.exit_code
