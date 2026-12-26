"""The macOS shell: NSApplication, one window with a WKWebView on the embedded server, native
menus, Finder open events, open/save panels, downloads, and an orderly quit. What is not
Cocoa (server, files, storage, quit rule, smoke test) is core.Controller.

Threads: Cocoa owns the main thread. The server is started on a worker thread (the window shows
"Starting…" meanwhile) and serves from its own threads. Anything that touches AppKit or the web
view is sent back to the main thread with AppHelper.callAfter.
"""
from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

import objc
from AppKit import (
    NSURL,
    NSAlert,
    NSAlertFirstButtonReturn,
    NSAlertSecondButtonReturn,
    NSApp,
    NSApplication,
    NSApplicationActivationPolicyRegular,
    NSAttributedString,
    NSBackingStoreBuffered,
    NSFont,
    NSFontAttributeName,
    NSMakeRect,
    NSMenu,
    NSMenuItem,
    NSModalResponseOK,
    NSObject,
    NSOpenPanel,
    NSSavePanel,
    NSScreen,
    NSTimer,
    NSUserDefaults,
    NSWindow,
    NSWorkspace,
)
from Foundation import NSURLRequest
from PyObjCTools import AppHelper
from WebKit import (
    WKContentWorld,
    WKUserScript,
    WKUserScriptInjectionTimeAtDocumentEnd,
    WKUserScriptInjectionTimeAtDocumentStart,
    WKWebsiteDataStore,
    WKWebView,
    WKWebViewConfiguration,
)

from . import about, core, menus, paths
from .core import LOADING_HTML, MACHINE_LABELS, OPEN_TYPES, STORAGE_SAVE_S, JsCall

STYLE = (1 << 0) | (1 << 1) | (1 << 2) | (1 << 3)  # titled, closable, miniaturizable, resizable
MIN_W, MIN_H = 1280, 760  # UX-SPEC 1: fixed desktop frame, min window 1280 x 760
NS_TERMINATE_CANCEL, NS_TERMINATE_NOW, NS_TERMINATE_LATER = 0, 1, 2
POLICY_CANCEL, POLICY_ALLOW, POLICY_DOWNLOAD = 0, 1, 2
QUIT_TIMEOUT_S = 3.0


def _alert(title: str, text: str, buttons: list[str], style: int = 1) -> int:
    """Modal alert; returns the index of the button pressed."""
    a = NSAlert.alloc().init()
    a.setMessageText_(title)
    a.setInformativeText_(text)
    a.setAlertStyle_(style)
    for b in buttons:
        a.addButtonWithTitle_(b)
    NSApp.activateIgnoringOtherApps_(True)
    return int(a.runModal()) - NSAlertFirstButtonReturn


def choose_machine(current: str, first_run: bool) -> str | None:
    text = core.MACHINE_TEXT
    title = f"Which machine should {paths.APP_NAME} use?"
    buttons = ["Simulator", core.MACHINE_LABELS["usb"]] + ([] if first_run else ["Cancel"])
    i = _alert(title, text, buttons)
    return {0: "simulator", 1: "usb"}.get(i)


class Shell(NSObject):
    """App delegate, window delegate, web view UI/navigation delegate and download delegate;
    implements core.Shell for the controller."""

    def initWithOptions_(self, opts):
        self = objc.super(Shell, self).init()
        if self is None:
            return None
        self.opts = opts
        self.root: Path = opts["data_root"]
        self.ctl = core.Controller(self.root, opts["settings"], opts, shell=self)
        self.window = None
        self.web = None
        self.recent_menu = None
        self.machine_menu = None
        self.update_item = None
        self.storage_timer = None
        for p in opts.get("open", []):
            self.ctl.open_file(p)
        return self

    @property
    def settings(self) -> paths.Settings:
        return self.ctl.settings

    # ------------------------------------------------------------------ core.Shell
    @objc.python_method
    def run_js(self, call: JsCall, done=None):
        """Run an async function body in the page (await allowed); done(result, error_text)."""
        if self.web is None:
            if done is not None:
                done(None, "no web view")
            return

        def handler(result, error):
            err = None if error is None else str(error.localizedDescription())
            if err is not None:
                print(f"desktop: page call failed: {err}", file=sys.stderr, flush=True)
            if done is not None:
                done(result, err)
        self.web.callAsyncJavaScript_arguments_inFrame_inContentWorld_completionHandler_(
            call.body, call.args, None, WKContentWorld.pageWorld(), handler)

    @objc.python_method
    def on_ui(self, fn, *args):
        AppHelper.callAfter(fn, *args)

    @objc.python_method
    def show_page(self, url: str):
        self.web.loadRequest_(NSURLRequest.requestWithURL_(NSURL.URLWithString_(url)))
        self.ctl.page_loaded()  # bridge.js waits for the app itself, so files can be handed over now
        if self.storage_timer is None:
            self.storage_timer = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
                STORAGE_SAVE_S, self, "saveStorageTick:", None, True)

    @objc.python_method
    def show_html(self, html: str):
        self.web.loadHTMLString_baseURL_(html, None)

    @objc.python_method
    def alert(self, title: str, text: str):
        _alert(title, text, ["OK"], 2)

    @objc.python_method
    def request_quit(self):
        NSApp.terminate_(None)

    # ------------------------------------------------------------------ launch
    def applicationWillFinishLaunching_(self, note):
        self.build_menus()

    def applicationDidFinishLaunching_(self, note):
        if self.ctl.needs_first_run():
            self.ctl.finish_first_run(choose_machine(self.settings.machine, first_run=True) or "simulator")
        elif not self.opts.get("smoke"):
            self.ctl.finish_first_run(None)
        self.make_window()
        self.refresh_machine_menu()
        threading.Thread(target=self.ctl.start_server, name="studio-start", daemon=True).start()

    # ------------------------------------------------------------------ window and web view
    @objc.python_method
    def make_window(self):
        frame = NSScreen.mainScreen().visibleFrame()
        w, h = min(1600, frame.size.width), min(1000, frame.size.height)
        win = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, max(w, MIN_W), max(h, MIN_H)), STYLE, NSBackingStoreBuffered, False)
        win.setTitle_(f"{paths.APP_NAME}: {MACHINE_LABELS[self.settings.machine]}")
        win.setContentMinSize_((MIN_W, MIN_H))
        win.setReleasedWhenClosed_(False)
        win.setDelegate_(self)
        win.setTabbingMode_(2)  # NSWindowTabbingModeDisallowed: one window, no tab bar items
        win.center()
        win.setFrameAutosaveName_("StudioMain")  # restores the last frame when one was saved

        cfg = WKWebViewConfiguration.alloc().init()
        cfg.setWebsiteDataStore_(WKWebsiteDataStore.nonPersistentDataStore())  # storage: our file
        ucc = cfg.userContentController()
        ucc.addUserScript_(WKUserScript.alloc().initWithSource_injectionTime_forMainFrameOnly_(
            core.storage_seed_js(self.root), WKUserScriptInjectionTimeAtDocumentStart, True))
        bridge = core.BRIDGE_JS.read_text()
        ucc.addUserScript_(WKUserScript.alloc().initWithSource_injectionTime_forMainFrameOnly_(
            bridge, WKUserScriptInjectionTimeAtDocumentEnd, True))
        prefs = cfg.preferences()
        if self.opts.get("debug"):
            prefs.setValue_forKey_(True, "developerExtrasEnabled")
        web = WKWebView.alloc().initWithFrame_configuration_(win.contentView().bounds(), cfg)
        web.setAutoresizingMask_(18)  # width + height sizable
        web.setUIDelegate_(self)
        web.setNavigationDelegate_(self)
        try:
            web.setInspectable_(bool(self.opts.get("debug")))
        except AttributeError:
            pass
        zoom = NSUserDefaults.standardUserDefaults().floatForKey_("StudioZoom") or 1.0
        web.setPageZoom_(zoom)
        web.loadHTMLString_baseURL_(LOADING_HTML.format(machine=MACHINE_LABELS[self.settings.machine]), None)
        win.contentView().addSubview_(web)
        self.window, self.web = win, web
        win.makeKeyAndOrderFront_(None)
        NSApp.activateIgnoringOtherApps_(True)

    # ------------------------------------------------------------------ calling the page
    @objc.python_method
    def js(self, body: str, args: dict | None = None, done=None):
        self.run_js(JsCall(body, args or {}), done)

    @objc.python_method
    def run_command(self, cid: str):
        self.js("return await window.studioDesktop.run(id);", {"id": cid})

    # ------------------------------------------------------------------ menus
    @objc.python_method
    def build_menus(self):
        bar = NSMenu.alloc().initWithTitle_("MainMenu")
        for title, items in menus.menubar():
            top = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, None, "")
            sub = NSMenu.alloc().initWithTitle_(title)
            for it in items:
                sub.addItem_(self.menu_item(it))
            top.setSubmenu_(sub)
            bar.addItem_(top)
            if title == "Window":
                NSApp.setWindowsMenu_(sub)
            elif title == "Help":
                NSApp.setHelpMenu_(sub)
        NSApp.setMainMenu_(bar)

    @objc.python_method
    def menu_item(self, it):
        if it is menus.SEP:
            return NSMenuItem.separatorItem()
        if it.submenu:
            mi = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(it.title, None, "")
            sub = NSMenu.alloc().initWithTitle_(it.title)
            kind = it.submenu[0]
            if kind == "services":
                NSApp.setServicesMenu_(sub)
            elif kind == "recent":
                sub.setDelegate_(self)
                self.recent_menu = sub
            elif kind == "machines":
                self.machine_menu = sub
            mi.setSubmenu_(sub)
            return mi
        kind, _, name = it.action.partition(":")
        if kind == "sel":
            mi = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(it.title, name, it.key)
        else:
            mi = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(it.title, "menuAction:", it.key)
            mi.setTarget_(self)
            mi.setRepresentedObject_(it.action)
            if it.action == "app:toggle_update_check":
                mi.setState_(1 if self.settings.update_check else 0)
                self.update_item = mi
            if it.action == "app:check_updates":
                self.check_item = mi
        if it.key:
            mi.setKeyEquivalentModifierMask_(it.mods)
        return mi

    def menuAction_(self, sender):
        action = str(sender.representedObject())
        kind, _, name = action.partition(":")
        if kind == "cmd":
            self.run_command(name)
        elif kind == "ws":
            self.js("return await window.studioDesktop.ws(id);", {"id": name})
        elif kind == "mcmd":
            self.js("return await window.studioDesktop.machine(id);", {"id": name})
        elif kind == "app":
            getattr(self, f"do_{name}")()

    def menuNeedsUpdate_(self, menu):
        if menu is not self.recent_menu:
            return
        menu.removeAllItems()
        rec = [p for p in core.load_recent(self.root) if Path(p).exists()]
        for p in rec:
            mi = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(Path(p).name, "openRecent:", "")
            mi.setTarget_(self)
            mi.setRepresentedObject_(p)
            mi.setToolTip_(p)
            menu.addItem_(mi)
        if rec:
            menu.addItem_(NSMenuItem.separatorItem())
        clear = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("Clear Menu", "clearRecent:", "")
        clear.setTarget_(self)
        clear.setEnabled_(bool(rec))
        menu.addItem_(clear)

    def openRecent_(self, sender):
        self.open_file(Path(str(sender.representedObject())))

    def clearRecent_(self, sender):
        core.clear_recent(self.root)

    @objc.python_method
    def refresh_machine_menu(self):
        m = self.machine_menu
        if m is None:
            return
        m.removeAllItems()
        for key in paths.MACHINES:
            mi = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(MACHINE_LABELS[key], "switchMachine:", "")
            mi.setTarget_(self)
            mi.setRepresentedObject_(key)
            mi.setState_(1 if key == self.settings.machine else 0)
            m.addItem_(mi)

    def switchMachine_(self, sender):
        self.switch_to(str(sender.representedObject()))

    # ------------------------------------------------------------------ app: actions
    @objc.python_method
    def do_about(self):
        v = about.version_info()
        built = f"Built {v['built']}. " if v.get("built") else ""
        credits = NSAttributedString.alloc().initWithString_attributes_(
            f"{built}Machine: {MACHINE_LABELS[self.settings.machine]}\n\n{about.THIRD_PARTY}",
            {NSFontAttributeName: NSFont.systemFontOfSize_(10)})
        NSApp.orderFrontStandardAboutPanelWithOptions_({
            "ApplicationName": paths.APP_NAME, "ApplicationVersion": str(v.get("version")),
            "Version": about.about_box_version(v), "Credits": credits, "Copyright": about.COPYRIGHT})

    @objc.python_method
    def do_toggle_update_check(self):
        self.ctl.set_update_check(not self.settings.update_check)
        if self.update_item is not None:
            self.update_item.setState_(1 if self.settings.update_check else 0)

    def validateMenuItem_(self, item):
        # the app menu's update item says what the chip says: a waiting build installs from here too
        if item is getattr(self, "check_item", None):
            title, enabled = menus.update_item_title(self.ctl.updater.state, self.ctl.updater.label())
            item.setTitle_(title)
            return enabled
        if item is getattr(self, "update_item", None):  # Settings > Updates in the page flips the same switch
            item.setState_(1 if self.settings.update_check else 0)
        return True

    @objc.python_method
    def do_check_updates(self):
        if self.ctl.updater.state in ("offer", "error"):
            self.ctl.updater.on_action("install")
            return
        threading.Thread(target=self.ctl.check_for_update, kwargs={"manual": True}, name="update-check",
                         daemon=True).start()

    @objc.python_method
    def do_restart(self):
        why = self.ctl.restart()
        if why:
            _alert(f"{paths.APP_NAME} can't restart now", core.restart_refused_text(why), ["OK"], 2)

    @objc.python_method
    def do_machine_settings(self):
        choice = choose_machine(self.settings.machine, first_run=False)
        if choice:
            self.switch_to(choice)

    @objc.python_method
    def switch_to(self, machine: str):
        if machine == self.settings.machine:
            return
        i = _alert(f"Switch to {MACHINE_LABELS[machine]}?",
                   f"{paths.APP_NAME} restarts with the other machine. Your document and layout are kept.",
                   ["Restart", "Cancel"])
        if i == 0 and self.ctl.switch_machine(machine):
            NSApp.terminate_(None)

    @objc.python_method
    def pick_folder(self, start: str, done):
        """A folder for Haas programs (a USB stick, the Net Share): the page asks through
        /api/desktop/pick-folder; done(path | None)."""
        p = NSOpenPanel.openPanel()
        p.setCanChooseDirectories_(True)
        p.setCanChooseFiles_(False)
        p.setCanCreateDirectories_(True)
        p.setAllowsMultipleSelection_(False)
        p.setPrompt_("Choose")
        p.setMessage_("Choose the folder OtterCNC saves programs to: a USB stick or the Net Share")
        if start and Path(start).expanduser().is_dir():
            p.setDirectoryURL_(NSURL.fileURLWithPath_(str(Path(start).expanduser())))
        NSApp.activateIgnoringOtherApps_(True)
        done(p.URLs()[0].path() if p.runModal() == NSModalResponseOK and p.URLs() else None)

    @objc.python_method
    def do_open_panel(self):
        self.run_open_panel(OPEN_TYPES, "Open a drawing, a G-code file or a saved job")

    @objc.python_method
    def do_import_panel(self):
        self.run_open_panel(["svg", "dxf"], "Import an SVG or DXF drawing")

    @objc.python_method
    def do_gcode_panel(self):
        self.run_open_panel(["nc", "gcode", "ngc", "tap"], "Load a G-code file as a job")

    @objc.python_method
    def run_open_panel(self, types: list[str], msg: str):
        p = NSOpenPanel.openPanel()
        p.setAllowsMultipleSelection_(True)
        p.setCanChooseDirectories_(False)
        p.setMessage_(msg)
        p.setAllowedFileTypes_(types)
        if p.runModal() == NSModalResponseOK:
            for u in p.URLs():
                self.open_file(Path(u.path()))

    @objc.python_method
    def do_save_panel(self):
        def got(name, _err):
            p = NSSavePanel.savePanel()
            p.setAllowedFileTypes_(["studio"])
            p.setNameFieldStringValue_(f"{name or 'Untitled'}.studio")
            p.setMessage_("Save the Studio document (setups, features, intent) as a file")
            if p.runModal() != NSModalResponseOK:
                return
            dest = Path(p.URL().path())

            def write(text, err):
                if err is not None or not text:
                    _alert("Not saved", "The page did not return the document.", ["OK"], 2)
                    return
                dest.write_text(str(text))
                core.add_recent(self.root, dest)
                note_recent(dest)
                self.js("window.studioDesktop.toast(m, 'ok', 'Saved'); return true;",
                        {"m": f"Saved {dest.name}"})
            self.js("return window.studioDesktop.docJSON();", None, write)
        self.js("return window.studioDesktop.docName();", None, got)

    @objc.python_method
    def do_undo(self):
        self.js("return await window.studioDesktop.undo();")

    @objc.python_method
    def do_redo(self):
        self.js("return await window.studioDesktop.redo();")

    @objc.python_method
    def do_stop(self):
        self.js("return await window.studioDesktop.stop();")

    @objc.python_method
    def set_zoom(self, z: float):
        z = max(0.5, min(2.0, round(z, 2)))
        self.web.setPageZoom_(z)
        NSUserDefaults.standardUserDefaults().setFloat_forKey_(z, "StudioZoom")

    @objc.python_method
    def do_zoom_in(self):
        self.set_zoom(self.web.pageZoom() + 0.1)

    @objc.python_method
    def do_zoom_out(self):
        self.set_zoom(self.web.pageZoom() - 0.1)

    @objc.python_method
    def do_zoom_reset(self):
        self.set_zoom(1.0)

    @objc.python_method
    def open_doc_file(self, rel: str):
        """A repo document: bundled flat in <bundle>/docs, or read from the repo from source."""
        p = paths.code_dir() / "docs" / Path(rel).name if paths.frozen() else paths.REPO / rel
        if p.exists():
            NSWorkspace.sharedWorkspace().openURL_(NSURL.fileURLWithPath_(str(p)))

    @objc.python_method
    def do_help_website(self):
        NSWorkspace.sharedWorkspace().openURL_(NSURL.URLWithString_(core.WEBSITE))

    @objc.python_method
    def do_help_agent(self):
        self.open_doc_file("docs/API.md")

    @objc.python_method
    def do_show_data(self):
        NSWorkspace.sharedWorkspace().openURL_(NSURL.fileURLWithPath_(str(self.root)))

    @objc.python_method
    def do_show_logs(self):
        NSWorkspace.sharedWorkspace().openURL_(NSURL.fileURLWithPath_(str(self.root / "logs")))

    # ------------------------------------------------------------------ opening files
    def application_openURLs_(self, app, urls):
        for u in urls:
            if u.isFileURL():
                self.open_file(Path(u.path()))

    @objc.python_method
    def open_file(self, path: Path):
        NSApp.activateIgnoringOtherApps_(True)
        self.ctl.open_file(path)
        note_recent(path)

    # ------------------------------------------------------------------ WKUIDelegate
    def webView_runOpenPanelWithParameters_initiatedByFrame_completionHandler_(self, wv, params, frame, done):
        p = NSOpenPanel.openPanel()
        p.setAllowsMultipleSelection_(bool(params.allowsMultipleSelection()))
        p.setCanChooseDirectories_(False)
        done(p.URLs() if p.runModal() == NSModalResponseOK else None)

    def webView_createWebViewWithConfiguration_forNavigationAction_windowFeatures_(self, wv, cfg, action, feats):
        """target=_blank links (the update chip, links out): the system browser, no second window."""
        url = action.request().URL()
        if url is not None and str(url.scheme() or "") in ("http", "https"):
            NSWorkspace.sharedWorkspace().openURL_(url)
        return None

    def webView_runJavaScriptAlertPanelWithMessage_initiatedByFrame_completionHandler_(self, wv, msg, frame, done):
        _alert(paths.APP_NAME, str(msg), ["OK"])
        done()

    def webView_runJavaScriptConfirmPanelWithMessage_initiatedByFrame_completionHandler_(self, wv, msg, frame, done):
        done(_alert(paths.APP_NAME, str(msg), ["OK", "Cancel"]) == 0)

    # ------------------------------------------------------------------ WKNavigationDelegate
    def webView_decidePolicyForNavigationAction_decisionHandler_(self, wv, action, done):
        if action.shouldPerformDownload():
            done(POLICY_DOWNLOAD)
            return
        url = action.request().URL()
        scheme = str(url.scheme() or "")
        if scheme in ("http", "https") and str(url.host() or "") not in ("127.0.0.1", "localhost"):
            NSWorkspace.sharedWorkspace().openURL_(url)  # links out open in the browser
            done(POLICY_CANCEL)
            return
        done(POLICY_ALLOW)

    def webView_decidePolicyForNavigationResponse_decisionHandler_(self, wv, resp, done):
        done(POLICY_ALLOW if resp.canShowMIMEType() else POLICY_DOWNLOAD)

    def webView_navigationAction_didBecomeDownload_(self, wv, action, download):
        download.setDelegate_(self)

    def webView_navigationResponse_didBecomeDownload_(self, wv, resp, download):
        download.setDelegate_(self)

    def webViewWebContentProcessDidTerminate_(self, wv):
        print("desktop: web content process ended; reloading", file=sys.stderr, flush=True)
        wv.reload()

    # ------------------------------------------------------------------ WKDownloadDelegate
    def download_decideDestinationUsingResponse_suggestedFilename_completionHandler_(self, dl, resp, name, done):
        p = NSSavePanel.savePanel()
        p.setNameFieldStringValue_(str(name))
        if p.runModal() != NSModalResponseOK:
            done(None)
            return
        dest = Path(p.URL().path())
        if dest.exists():
            dest.unlink()  # the panel already asked to replace it; WebKit refuses an existing file
        done(p.URL())

    # ------------------------------------------------------------------ quitting
    def applicationShouldTerminateAfterLastWindowClosed_(self, app):
        return True

    def windowShouldClose_(self, win):
        NSApp.terminate_(None)  # one window: closing it is quitting (with the same checks)
        return False

    def applicationShouldTerminate_(self, app):
        if self.ctl.quitting:
            return NS_TERMINATE_NOW
        if self.ctl.refuse_update_quit():  # the machine turned busy: the update waits, nothing quits
            return NS_TERMINATE_CANCEL
        why = self.ctl.busy_reasons()
        if not why or self.opts.get("smoke"):
            self.begin_quit(app)
            return NS_TERMINATE_LATER
        # mid-motion: ask on a sheet (no nested modal loop); Cancel is the default button
        a = NSAlert.alloc().init()
        a.setMessageText_(core.QUIT_TITLE)
        a.setInformativeText_(core.quit_text(why))
        a.setAlertStyle_(2)
        cancel = a.addButtonWithTitle_("Cancel")
        cancel.setKeyEquivalent_("\r")  # Return and Esc keep the app running; stopping takes a click
        stop_btn = a.addButtonWithTitle_("Stop and Quit")
        stop_btn.setKeyEquivalent_("")
        try:
            stop_btn.setHasDestructiveAction_(True)
        except AttributeError:
            pass
        t_asked = time.time()

        def answered(code):
            stop = int(code) == NSAlertSecondButtonReturn
            print(f"desktop: quit asked mid-motion ({'; '.join(why)}): {'stop and quit' if stop else 'cancelled'} "
                  f"after {time.time() - t_asked:.1f} s",
                  flush=True)
            if stop:
                self.begin_quit(app)
            else:
                app.replyToApplicationShouldTerminate_(False)
        a.beginSheetModalForWindow_completionHandler_(self.window, answered)
        return NS_TERMINATE_LATER

    @objc.python_method
    def begin_quit(self, app):
        """Save the page's storage, stop and close the server, then let the app terminate."""
        self.ctl.quitting = True
        finished = threading.Event()

        def finish(*_):
            if finished.is_set():
                return
            finished.set()
            self.ctl.shutdown()
            app.replyToApplicationShouldTerminate_(True)
        self.save_storage(finish)
        AppHelper.callLater(QUIT_TIMEOUT_S, finish)  # a hung page must not keep the app alive

    def applicationWillTerminate_(self, note):
        self.ctl.shutdown()
        if self.ctl.exit_code:  # AppKit exits 0 after this; a failed smoke test must not
            sys.stdout.flush()
            os._exit(self.ctl.exit_code)

    # ------------------------------------------------------------------ storage
    def saveStorageTick_(self, timer):
        self.save_storage(None)

    @objc.python_method
    def save_storage(self, done):
        def got(text, err):
            if err is None:
                try:
                    self.ctl.store_page_storage(text)
                except OSError as exc:
                    print(f"desktop: storage not saved: {exc!r}", file=sys.stderr, flush=True)
            if done is not None:
                done()
        if self.web is None or self.ctl.embedded is None:
            if done is not None:
                done()
            return
        self.js("return window.studioDesktop ? window.studioDesktop.storage() : null;", None, got)


def note_recent(path: Path) -> None:
    """Also in the Dock menu and File > Open Recent of macOS itself."""
    try:
        from AppKit import NSDocumentController
        NSDocumentController.sharedDocumentController().noteNewRecentDocumentURL_(
            NSURL.fileURLWithPath_(str(Path(path).resolve())))
    except Exception:
        pass


def run(opts: dict) -> None:
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyRegular)
    if not paths.frozen():  # the bundle's icns is the Dock icon; from source, draw the brand mark
        from AppKit import NSImage
        mark = paths.REPO / "brand" / "OtterCNC-A3-Navy-Cream.svg"
        img = NSImage.alloc().initWithContentsOfFile_(str(mark)) if mark.exists() else None
        if img is not None:
            app.setApplicationIconImage_(img)
    shell = Shell.alloc().initWithOptions_(opts)
    app.setDelegate_(shell)
    opts["_shell"] = shell  # keep the delegate alive (NSApplication holds it weakly)
    AppHelper.runEventLoop(installInterrupt=not paths.frozen())
    return shell.ctl.exit_code
