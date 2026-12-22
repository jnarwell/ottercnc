"""The server, embedded: gserve.start() in this process, served from a thread.

Quitting follows portd's rule for a controlling client that goes away (portd.PortD._drop): if
anything was moving or in progress at that moment (a job or suite running, the service busy,
Grbl not Idle/Alarm: a jog or hold-jog shows as Jog), the machine gets STOP (feed hold + soft reset) before
the port is let go. With portd (real machine by default) portd applies the same rule itself when
this process's socket closes, including on a crash or kill -9.
"""
from __future__ import annotations

import os
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

from . import paths


def import_server(data_root: Path):
    """Point the server's modules at data_root, then import gserve (order matters: the modules
    read STUDIO_DATA_ROOT once, at import)."""
    root = str(Path(data_root).resolve())
    if "gserve" in sys.modules and os.environ.get("STUDIO_DATA_ROOT") != root:
        raise RuntimeError("the server's modules were already imported for another data root")
    os.environ["STUDIO_DATA_ROOT"] = root
    code = str(paths.code_dir())
    if code not in sys.path:
        sys.path.insert(0, code)
    import gserve  # noqa: E402  (after the environment is set)
    return gserve


def in_progress(app, svc) -> list[str]:
    """Why quitting now must stop the machine; [] when nothing is moving or in progress."""
    why = []
    try:
        if app.jobs.running():
            why.append("job running")
        if app.ex.state.get("running"):
            why.append(f"suite running ({app.ex.state.get('suite')})")
        gt = getattr(app, "gauge_test", None)
        if gt is not None and gt.state.get("running"):
            why.append("gauge test running")
        if svc.st.busy:
            why.append(f"busy: {svc.st.busy}")
        link = svc.link
        state = link.status.state if link is not None and link.status is not None else None
        if state is not None and state not in ("Idle", "Alarm"):
            why.append(f"machine {state}")
    except Exception as exc:  # unknown state is not "safe to walk away": stop
        why.append(f"state unreadable ({exc!r})")
    return why


PAUSED_JOB_STATES = ("paused",)  # a job held at M0/M1 still owns the machine (running: jobs.running())


def update_blockers(app, svc) -> list[str]:
    """Why an update must not install or restart now: everything quitting would STOP for, plus
    a job paused at M0/M1 (and Grbl Hold, which in_progress reports as machine Hold)."""
    why = in_progress(app, svc)
    try:
        st = (getattr(app.jobs, "prog", None) or {}).get("state")
        if st in PAUSED_JOB_STATES and not any(w.startswith("job") for w in why):
            why.append(f"job {st}")
    except Exception as exc:
        why.append(f"job state unreadable ({exc!r})")
    return why


@dataclass
class Embedded:
    gserve: object
    app: object
    srv: object
    svc: object
    label: str
    thread: threading.Thread

    @property
    def port(self) -> int:
        return self.srv.server_address[1]

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/studio/"

    def launch_url(self) -> str:
        """A one-time link for this app's own window: opening it signs the window in as the person
        (an HttpOnly cookie). A plain GET of url gets no session, so other programs cannot."""
        return self.app.studioapi.launch_url(f"http://127.0.0.1:{self.port}")

    @property
    def simulated(self) -> bool:
        return self.label.startswith("SIMULATION")

    def busy_reasons(self) -> list[str]:
        return in_progress(self.app, self.svc)

    def update_blockers(self) -> list[str]:
        return update_blockers(self.app, self.svc)

    def shutdown(self, reason: str = "Studio quit") -> list[str]:
        """Stop the machine if anything is in progress, then let go of everything. Returns
        the reasons it stopped ([] = nothing was moving). Safe to call twice."""
        if getattr(self, "_closed", False):
            return []
        self._closed = True
        why = self.busy_reasons()
        if why:
            msg = f"{reason} mid-motion ({'; '.join(why)})"
            try:
                self.app.stop()  # suites, job and service: feed hold + soft reset
                self.svc.note(f"desktop: {msg} - STOPPED")
            except Exception as exc:
                print(f"desktop: STOP on quit failed: {exc!r}", file=sys.stderr, flush=True)
        self.srv.shutdown()
        self.srv.server_close()
        try:
            self.gserve.close(self.app, self.svc)
        except Exception as exc:
            print(f"desktop: server close: {exc!r}", file=sys.stderr, flush=True)
        self.thread.join(timeout=5)
        return why


def start(data_root: Path, argv: list[str]) -> Embedded:
    gserve = import_server(data_root)
    app, srv, svc, label = gserve.start(argv)
    t = threading.Thread(target=srv.serve_forever, name="gserve", daemon=True)
    t.start()
    print(f"Studio server ({label}) on http://127.0.0.1:{srv.server_address[1]}/studio/ data {data_root}",
          flush=True)
    return Embedded(gserve, app, srv, svc, label, t)
