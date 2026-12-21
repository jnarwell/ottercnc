"""Updates, part 3: what the person sees and when it is safe.

The chip, bottom right of the page (bridge.js updateChip), goes through:

  offer        "Update to 0.2.0"               click: download
  downloading  "Downloading 0.2.0… 42%"
  verifying    "Checking the download…"
  waiting      "Update after this job"         a job running, held or paused, or the machine moving
  installing   "Installing 0.2.0…"             OtterCNC quits; the helper swaps and restarts it
  manual       "Downloaded 0.2.0: <one line>"  can't replace the app here: the installer was opened
  error        "Update failed: <why> · Retry"  e.g. a checksum mismatch (the file is deleted)

Busy is asked of the server (server.update_blockers) right before installing; while it is busy
the updater asks again every WAIT_POLL_S and installs at the first idle moment. Quitting while
an update is downloaded and waiting installs it on the way out (no restart). The page talks
back by queueing an action (studioDesktop.takeUpdateAction) that this module polls while the
chip is up, so it works the same on WKWebView and pywebview.
"""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

from . import about, install, update

ACTION_POLL_S = 0.4
WAIT_POLL_S = 2.0
CHIP_TRIES, CHIP_RETRY_S = 30, 2.0  # the first chip waits up to a minute for the page


class Updater:
    def __init__(self, ctl) -> None:
        self.ctl = ctl
        self.found: update.Update | None = None
        self.state = "none"
        self.text = ""
        self.pct = -1
        self.plan: install.Plan | None = None
        self.helper_started = False
        self.dismissed = False
        self.force = False  # an offer from the menu shows again after ×
        self._lock = threading.Lock()
        self._polling = False
        self._busy_thread = False

    # ---- the chip
    def chip_state(self) -> dict:
        f = self.found
        return {"kind": self.state, "version": self.label(), "page": f.page if f else "",
                "pct": self.pct, "text": self.text, "direct": bool(f and f.asset), "force": self.force}

    def label(self) -> str:
        """"0.2.0", or "0.1.0 (build 412)" when only the build number moved."""
        f = self.found
        if f is None:
            return ""
        same = str(about.version_info().get("version")) == f.version
        return f"{f.version} (build {f.build})" if same and f.build else f.version

    def render(self, tries: int = 1) -> None:
        def done(result, err):
            if (err is not None or not result) and tries > 1 and not self.ctl.quitting:
                threading.Timer(CHIP_RETRY_S, self.render, (tries - 1,)).start()
        self.ctl.run_page("return window.studioDesktop ? await window.studioDesktop.updateChip(s) : false;",
                          {"s": self.chip_state()}, done)

    def set(self, state: str, text: str = "", pct: int = -1) -> None:
        self.state, self.text, self.pct = state, text, pct
        if pct < 0:
            print(f"desktop: update {state}{': ' + text if text else ''}", flush=True)
        self.render()

    def offer(self, found: update.Update, force: bool = False) -> None:
        """A newer build: show "Update to x" (or, with no file for this computer, the page link)."""
        with self._lock:
            if self.state not in ("none", "offer", "error"):
                return  # already downloading or waiting: keep going
            self.found, self.state, self.text, self.pct, self.dismissed = found, "offer", "", -1, False
            self.force = force
        self.render(CHIP_TRIES)
        self.poll_actions()

    # ---- what the page asks for
    def poll_actions(self) -> None:
        with self._lock:
            if self._polling:
                return
            self._polling = True
        threading.Thread(target=self._poll_loop, name="update-actions", daemon=True).start()

    def _poll_loop(self) -> None:
        try:
            while not self.ctl.quitting and not self.dismissed and self.state in ("offer", "error", "manual"):
                got = threading.Event()
                box: list = []

                def done(result, err, box=box, got=got):
                    box.append(result if err is None else None)
                    got.set()
                self.ctl.run_page("return window.studioDesktop && window.studioDesktop.takeUpdateAction"
                                  " ? window.studioDesktop.takeUpdateAction() : null;", {}, done)
                got.wait(5)
                action = box[0] if box else None
                if action:
                    self.on_action(str(action))
                time.sleep(ACTION_POLL_S)
        finally:
            self._polling = False

    def on_action(self, action: str) -> None:
        if action == "dismiss":
            self.dismissed = True
        elif action == "install" and self.state in ("offer", "error"):
            self.start()

    # ---- download, verify, stage
    def start(self) -> None:
        with self._lock:
            if self.found is None or self.state not in ("offer", "error"):
                return
            self.state = "downloading"
        threading.Thread(target=self._download, name="update-download", daemon=True).start()

    def _progress(self, got: int, total: int) -> None:
        pct = int(got * 100 / total) if total else -1
        if pct != self.pct:
            self.state, self.pct = "downloading", pct
            self.render()

    def _download(self) -> None:
        f = self.found
        try:
            self.set("downloading", pct=0)
            path = update.fetch_verified(f, self.ctl.root, about.version_info(), self._progress,
                                         lambda: self.ctl.quitting)
            self.set("verifying")
            plan = install.prepare(path, self.ctl.root)
        except (update.UpdateError, install.InstallError, OSError) as exc:
            self.set("error", str(exc))
            self.poll_actions()
            return
        self.plan = plan
        if plan.kind == "fallback":
            install.open_fallback(plan)
            self.set("manual", plan.note)
            return
        self.install_when_idle()

    # ---- install, only when idle
    def install_when_idle(self) -> None:
        with self._lock:
            if self._busy_thread:
                return
            self._busy_thread = True
        threading.Thread(target=self._wait_idle, name="update-wait", daemon=True).start()

    def _wait_idle(self) -> None:
        try:
            while not self.ctl.quitting:
                why = self.ctl.update_blockers()
                if not why:
                    self.set("installing")
                    self.ctl.quit_for_update()
                    return
                if self.state != "waiting":
                    self.set("waiting", "; ".join(why))
                time.sleep(WAIT_POLL_S)
        finally:
            self._busy_thread = False

    def quit_refused(self, why: list[str]) -> None:
        """The quit for the update found the machine busy after all: wait again."""
        self.set("waiting", "; ".join(why))
        self.install_when_idle()

    def ready(self) -> bool:
        return self.plan is not None and self.plan.kind == "replace" and not self.helper_started

    def finish(self, relaunch: bool, argv: list[str] | None = None) -> bool:
        """On the way out: start the helper that installs (and restarts, for "Update now")."""
        if not self.ready():
            return False
        self.helper_started = True
        try:
            install.launch_helper(self.plan, relaunch, Path(self.ctl.root), argv)
        except OSError as exc:
            print(f"desktop: update helper failed to start: {exc!r}", file=sys.stderr, flush=True)
            return False
        return True
