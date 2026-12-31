"""Local server for the Shapeoko: holds the port, owns the camera, runs test suites,
serves the jog/run app.

  uv run python gserve.py          real machine + iPhone camera  -> http://localhost:8765
  uv run python gserve.py --sim    simulated machine + dial (no hardware touched), moving like the
                                   fitted model; add --ideal for the old instant, perfect machine
  uv run python gserve.py --sim haas   the same, plus a simulated Haas VF-2 on the network
                                   (controllers/haas_sim.py): MTConnect on 127.0.0.1:8082, MDC on
                                   127.0.0.1:5051; --haas-mtc-port N, --haas-mdc-port N,
                                   --haas-capture FILE (replay a real control's recording), --haas-speed X
  uv run python gserve.py --sim <machine id>   the simulator built from that machine's profile
                                   (studioapi/library: haas-vf-2, longmill-mk2-30x30, ...; simmachine/):
                                   its travel, controller dialect, drive error models and instruments;
                                   a haas_ngc machine also gets the simulated Haas control on the network,
                                   a linuxcnc machine (Tormach) the simulated PathPilot control behind
                                   studio-bridge (controllers/sim_linuxcnc.py, --linuxcnc-port N, default 8886).
                                   --sim-option NAME fits an add-on or alternative the profile lists
                                   (an ATC, a rotary, another controller such as rts-ce)
  options: --camera "USB Camera, iPhone" (camera names in order of preference; default iPhone),
           --port N (default 8765), --twin-dir PATH (static twin page, default tools/twin),
           --positions PATH (default positions.json; --sim: sim-runs/positions/sim.json),
           --portd (the port lives in portd.py, which outlives this server: restarting the app
           keeps the port open, the board un-reset and homing intact; see PORTD.md. Off by default.
           With --sim the simulated machine is in portd, so the sim dial does not follow it.
           portd started from here is fully detached (parent launchd): killing this server or
           its process tree leaves it running. It can also be started on its own first:
           uv run python portd.py [--sim]); --portd-idle-close S (a portd started from here exits after
           S s with no client while the machine is idle)
           --mic "USB, iPhone, MacBook" (microphone names in order of preference; audio.DEVICE_NAME),
           --no-mic, --flutes N (tool in the router, default 2), --rpm R (dial's rpm hint).
           Audio records to <day>/rec/audio (sim: a synthetic router, sim-runs/<date>/rec/audio);
           live features at /api/audio/status, /api/audio/spectrum; acoustic feed governor per run.
  The twin page is at /twin/ (tools/twin.py: machines, fast state, positions, planned moves, demos);
  Studio (the desktop CAM + control app, tools/studio/) is at /studio/.

The camera starts with the server and stays on (live view + recording). The serial
port opens only when you press Connect. Binds 127.0.0.1 only; Host must be
localhost:PORT; POSTs must be JSON (no cross-site form posts). Result files are
served only from under the runs directory.

Data (machines/, jobs/, cam-docs/, calibration/, sim-runs/, run/, the dated session folders)
lives in the repo, or under STUDIO_DATA_ROOT when that is set (dataroot.py; the desktop app in
desktop/ sets it). start() / close() let the desktop app embed this server beside its window.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import cv2

import audio as audiomod
import dataroot
from calib import Calibration
from camera import DEVICE_NAME, CameraFeed
from recorder import Recorder
from dialmeter import DialMeter
from executor import DIAL_STEPS, Aborted, Executor
from grbl import GrblError
from policy import Refused
from program import Prompt, preflight
from safety import SafetyAbort
from gaugeread import GaugeReader
from gaugetest import GaugeTest
from governor import GovernorLoop
from jobrun import JobRunner
from service import Busy, MachineService
from suites import DEFAULT_SETUP, SETUPS, suites

PORT = 8765
HERE = Path(__file__).resolve().parent
ROOT = dataroot.data_root(HERE.parent)  # the repo, or STUDIO_DATA_ROOT (desktop app)
CAL_LATEST = ROOT / "calibration" / "latest.json"
JOBS_ROOT = ROOT / "jobs"  # jobs/<date>/<name>/job.nc from cam.jobs
POSITIONS = ROOT / "positions.json"
TWIN_DIR = HERE / "twin"
STUDIO_DIR = HERE / "studio"
MAX_POST_BYTES = 48_000_000  # a 30 MB STEP file as base64 (40 MB) plus its JSON
ALLOWED_HOSTS = {f"localhost:{PORT}", f"127.0.0.1:{PORT}"}
TYPES = {".svg": "image/svg+xml", ".jpg": "image/jpeg", ".json": "application/json",
         ".csv": "text/csv; charset=utf-8"}


def find_port() -> str:
    """The controller's USB serial device; its name changes when it is replugged.
    macOS: /dev/cu.usbmodem*. Linux: /dev/ttyACM* (USB CDC; the user must be in the dialout
    group, or uucp on Arch). Windows: the USB COM ports pyserial lists (COM3, ...)."""
    import glob

    if sys.platform.startswith("linux"):
        ports = sorted(glob.glob("/dev/ttyACM*"))
    elif sys.platform == "win32":
        from serial.tools import list_ports
        ports = sorted(p.device for p in list_ports.comports() if p.vid is not None)
    else:
        ports = sorted(glob.glob("/dev/cu.usbmodem*"))
    if not ports:
        raise SafetyAbort("machine USB not found: check the cable and that the controller is powered")
    if len(ports) > 1:
        raise SafetyAbort(f"more than one USB serial device ({', '.join(ports)}): unplug the others")
    return ports[0]


def serial_factory():
    from grbl import SerialTransport

    return SerialTransport(find_port())


def gauge_row(setup: str) -> dict:
    """The G2 catalog entry written for the setup: which way the pin pushes and where to clear."""
    t = SETUPS[setup][1]
    into = f"{t.axis}{'-' if t.toward < 0 else '+'}"
    out = f"{t.axis}{'+' if t.toward < 0 else '-'}"
    side = "X" if t.axis == "Y" else "Y"
    return {**GAUGE_ROW,
            "purpose": GAUGE_ROW["purpose"].replace("to Y.", f"to {t.axis}."),
            "setup": (f"Needs: force gauge clamped so its tip faces the pin along {t.axis}: the pin moves {into} "
                      f"into it. Pin jogged ONTO the gauge (a few N). Display in the camera view; dial NOT needed; "
                      f"~3 mm clear on the pin's {out} side and 0.5 mm either way along {side} (tip search).")}


GAUGE_ROW = {
    "key": "G2-gauge-machine", "title": "Machine pushes the force gauge: axis search (2 N touches x10), 3 load cycles to 50 N "
             "with a 30 s hold, a half-load cycle, a coarse-step cycle",
    "purpose": "Stiffness of the whole drive (motors, belts, frame) from force vs commanded travel, "
               "hysteresis on the way out, and how square the gauge sits to Y.",
    "setup": "Needs: force gauge clamped in front of the pin, its tip toward the pin, and the pin jogged "
             "ONTO the gauge (a few N); its display in the camera view; dial NOT needed; ~3 mm clear behind the pin (+Y).",
    "est_s": 720, "moves": 0, "reads": 0, "prompts": 0,
    "max_depth_mm": 2.0, "max_away_mm": 3.5, "max_lateral_mm": 0.5,
}


class App:
    def __init__(self, svc: MachineService, cam: CameraFeed, runs: Path, record: bool = True,
                 cal_path: Path | None = CAL_LATEST, jobs_root: Path = JOBS_ROOT,
                 positions_path: Path = POSITIONS, twin_dir: Path = TWIN_DIR,
                 positions_machine: str | None = None, record_frames: bool | None = None) -> None:
        self.svc, self.cam, self.runs = svc, cam, runs
        try:  # keep-out zones + home checklist: this machine's, from Studio settings (machine_rules)
            from studioapi import settings as _settings
            svc.rules_fn = lambda: _settings.machine_rules(self)
        except AttributeError:  # a portd proxy without the attribute keeps the owner's rules
            pass
        self.jobs = JobRunner(svc, jobs_root)
        import cutrecord
        cutrecord.install(self)
        self.meter = DialMeter()
        cam.subscribe(self.meter.on_frame)
        self.gauge = GaugeReader()
        cam.subscribe(self.gauge.on_frame)
        self.gauge_test: GaugeTest | None = None
        self._gauge_thread: threading.Thread | None = None
        # evidence for every frame (after the readers, so it sees this frame's verdicts). Off with
        # --no-record, and off in the simulator unless --record-frames: the sim's idle camera wrote
        # ~2 GB a day of frames nobody reads into sim-runs/rec (2026-12-25).
        self.recorder: Recorder | None = None
        if record if record_frames is None else record_frames:
            self.recorder = Recorder(runs.parent / "rec",
                                     lambda: {**self.meter.last_detail, **self.gauge.last_detail}, self._rec_context)
            cam.subscribe(self.recorder.on_frame)
        self.view_zero: float | None = None
        self.prompt: dict | None = None
        self.boot_id = f"{os.getpid()}-{time.time():.0f}"  # this server process: a Learn approval holds only within it
        self._answer: dict = {}
        self._answered = threading.Event()
        cal = Calibration.load(cal_path) if cal_path else Calibration()
        self.ex = Executor(svc, cam, self.meter, runs, cal, self.ask,
                           cal_paths=(cal_path,) if cal_path else ())
        self._suite_thread: threading.Thread | None = None
        self._last_lock_try = 0.0
        self.record = record
        from twin import Twin
        self.twin = Twin(self, positions_path, twin_dir, machine=positions_machine)
        self.audio = None
        # stop records (stoprec.py): what was running is read at the stop, the record kept with the
        # run log (runs/stops.jsonl) and with the job (its folder's stops.jsonl)
        self.stop_control: str | None = None  # the control that sent the last /api/stop (Esc, button)
        if hasattr(svc, "stop_listeners"):  # a portd proxy has none: no records there (yet)
            svc.stop_context = self._stop_context
            svc.stop_listeners.append(self._on_stop_record)

    # ---- stop records
    def _stop_context(self, ev: dict, epoch: int) -> dict:
        """On the stopping thread, before anything moves on: what was running and how."""
        ctx = {"control": self.stop_control, "simulator": hasattr(self, "sim_bench")}
        self.stop_control = None
        try:
            ctx["feed_override"] = self.jobs._ovr()
        except Exception:
            pass
        run = self.jobs.stop_context(ev.get("mpos"), epoch)
        if run is None or run.get("kind") != "job":
            # a Learn test drives the machine through plain moves too (to the test spot): the open
            # test is what was running, the move is its step
            other = run or self._other_running()
            test = self._test_running(moving=other is not None)
            run = {**test, **({"move": other} if other else {})} if test is not None else other
        if run is not None:
            ctx["running"] = run
        return ctx

    def _test_running(self, moving: bool = False) -> dict | None:
        """A Learn run the server is doing; or, when a move or jog was stopped, the Learn test a person
        has open (its moves to the test spot are plain moves). An open test with nothing moving is
        not what was running: the sheet stays open between tests' steps."""
        try:
            from agentapi.tasks import SHARED
            for t in SHARED.list("learn-run"):
                if t.get("state") == "running":
                    m = t.get("meta") or {}
                    return {"kind": "test", "mode": "test", "name": m.get("test") or m.get("test_id") or t.get("title"),
                            "machine": m.get("machine"), "task": t.get("id")}
        except Exception:
            pass
        sess = self._open_learn_session() if moving else None
        if sess is not None:
            return sess
        st = self.ex.state
        if st.get("running"):
            return {"kind": "test", "mode": "test", "name": st.get("test") or st.get("suite"),
                    "step": st.get("step"), "of_steps": st.get("steps")}
        return None

    def _open_learn_session(self) -> dict | None:
        """The Learn test a person has open on a machine of this server, if any (learn/programme.py)."""
        try:
            from learn import profile as P, programme as PG
            root = getattr(self, "machines_root", None)
            base = P._root(root)
            if not base.is_dir():
                return None
            for d in sorted(base.iterdir()):
                s = PG.current(d.name, root) if (d / "learn_state.json").exists() else None
                if s and s.get("phase") not in ("done", "aborted", "failed"):
                    return {"kind": "test", "mode": "test", "name": s.get("test_id"), "machine": d.name,
                            "session": s.get("id"), "phase": s.get("phase")}
        except Exception:
            pass
        return None

    def _other_running(self) -> dict | None:
        busy = self.svc.st.busy
        if busy:
            return {"kind": "jog" if str(busy).startswith(("jog", "hold-jog")) else "move", "name": busy}
        return None

    def stops_file(self) -> Path:
        return self.runs / "stops.jsonl"

    def _on_stop_record(self, rec: dict, ctx: dict) -> None:
        import stoprec
        stoprec.append(self.stops_file(), rec)
        j = self.jobs.job
        run = rec.get("running") or {}
        if j is not None and run.get("job") == j.id:
            stoprec.append(j.dir / "stops.jsonl", rec)
        self.jobs.on_stop_record(rec, ctx)

    def stops(self, job: bool = False, limit: int = 20) -> list[dict]:
        import stoprec
        if job:
            j = self.jobs.job
            return stoprec.read(j.dir / "stops.jsonl", limit) if j is not None else []
        return stoprec.read(self.stops_file(), limit)

    def stop_text(self, stop_id: str, text: str) -> dict:
        """The person's "What happened?" on a stop record, in every file that holds it."""
        import stoprec
        files = [self.stops_file()] + ([self.jobs.job.dir / "stops.jsonl"] if self.jobs.job is not None else [])
        out = None
        for f in files:
            out = stoprec.set_text(f, stop_id, text) or out
        if out is None:
            raise KeyError(f"no stop record {stop_id!r}")
        last = getattr(self.svc, "last_stop", None)
        if last is not None and last.get("id") == stop_id:
            self.svc.last_stop = {**last, "what_happened": out["what_happened"]}
        self.svc.note(f"STOP record {stop_id}: what happened: {out['what_happened']!r}")
        return out

    # ---- audio (audio.py, acoustic.py, governor.py)
    def attach_audio(self, feed) -> None:
        self.audio = feed
        self.jobs.governor = GovernorLoop(self.jobs, feed, self.svc.note)

    def start_audio(self, record_dir: Path | None) -> None:
        if self.audio is not None:
            self.audio.start(record_dir)

    def sim_audio_context(self) -> dict:
        link = self.svc.link
        mp = link.status.mpos if link is not None and link.status is not None else None
        bench = getattr(self, "sim_bench", None)
        return {"mpos": mp, "t": link.status.t if mp is not None else None, "zero_z": self.svc.work_zero.get("Z"),
                "spindle": self.jobs.running() and self.jobs.prog.get("mode") in ("air", "real"),
                **(bench.audio_context() if bench is not None else {})}

    def audio_status(self) -> dict:
        if self.audio is None:
            return {"available": False, "error": "no audio in this app"}
        gov = self.jobs.governor.status() if self.jobs.governor is not None else None
        return {"available": True, **self.audio.health(), "governor": gov}

    def _rec_context(self) -> dict:
        st, link = self.ex.state, self.svc.link
        mp = link.status.mpos if link is not None and link.status is not None else None
        state = link.status.state if link is not None and link.status is not None else None
        active = bool(st.get("running") or self.svc.st.busy
                      or (self.gauge_test and self.gauge_test.state.get("running"))
                      or state not in (None, "Idle", "Alarm"))
        return {"suite": st.get("suite"), "test": st.get("test"), "msg": st.get("msg"), "active": active,
                "mpos": None if mp is None else ";".join(f"{v:.3f}" for v in mp)}

    # ---- camera / meter
    def start_camera(self) -> None:
        self.cam.start(self.runs / "video" if self.record else None)

    def _aim(self, view: str) -> None:
        """--sim: the simulated person points the camera at the instrument a lock asks for (the dial
        or the force gauge's display, sim.SimBench.aim); then a frame of it is waited for."""
        bench = getattr(self, "sim_bench", None)
        if bench is not None and getattr(bench, "view", view) != view:
            bench.aim(view)
            t0 = time.time()
            while time.time() - t0 < 1.0:
                f = self.cam.latest()
                if f is not None and f.t > t0 + 0.05:
                    break
                time.sleep(0.02)

    def relock(self, body: dict) -> dict:
        if "x" not in body:
            self._aim("dial")
        f = self.cam.latest()
        if f is None:
            raise SafetyAbort("no camera frames")
        if self.ex.state.get("running"):
            raise Busy("a suite is running; stop it before re-locking the dial")
        if "x" in body and self.gauge.lock_near(f.gray, float(body["x"]), float(body["y"])):
            return {"locked": "gauge", "n_at": self.gauge.n_at, "scale": self.gauge.scale}
        try:
            if "x" in body:
                g = self.meter.lock_at(f.gray, float(body["x"]), float(body["y"]))
            else:
                g = self.meter.lock(f.gray)
        except RuntimeError as exc:
            raise SafetyAbort(str(exc)) from exc
        self.view_zero = None
        return {"tilt_ratio": g.tilt_ratio, "ellipse_ok": g.ellipse_ok, "r_px": g.R,
                "centre": self.meter.recentre_note}

    def gauge_lock(self) -> dict:
        self._aim("gauge")
        f = self.cam.latest()
        if f is None:
            raise SafetyAbort("no camera frames")
        try:
            at = self.gauge.lock(f.gray)
        except RuntimeError as exc:
            raise SafetyAbort(str(exc)) from exc
        return {"n_at": at, "scale": self.gauge.scale}

    def gauge_run(self, body: dict) -> dict:
        if self.ex.state.get("running") or (self._gauge_thread and self._gauge_thread.is_alive()):
            raise Busy("a suite or gauge test is already running")
        if self.gauge.n_at is None:
            raise SafetyAbort("lock the gauge display first")
        cap = float(body.get("cap_n", 50.0))
        if not 1.0 <= cap <= 50.0:
            raise ValueError(f"force cap {cap:g} N outside 1..50")
        setup = str(body.get("setup", ""))
        if setup not in SETUPS:
            raise ValueError(f"choose a setup ({', '.join(SETUPS)}); got {setup!r}")
        self.gauge_test = GaugeTest(self.svc, self.gauge, self.runs, cap_n=cap, spec=SETUPS[setup][1])
        self.svc.note(f"gauge test along setup {setup}: pin moves {SETUPS[setup][1].axis}"
                      f"{'-' if SETUPS[setup][1].toward < 0 else '+'} into the gauge")

        def work() -> None:
            self.ex.state.update(suite="gauge", results=[], running=True, test=GAUGE_ROW["key"])
            try:
                out = self.gauge_test.run()
            except Exception as exc:  # run() catches its own; this is a bug net
                out = {"ok": False, "error": repr(exc)}
            cyc = out.get("cycles") or []
            parts = [f"{c['name']}: {1000 * c['stiffness_N_per_um']:.0f} N/mm"
                     + (f", {c['unreturned_um']:g} um not returned" if "unreturned_um" in c else "")
                     + (f", hold drop {c['hold_drop_N']:g} N" if "hold_drop_N" in c else "")
                     for c in cyc if c.get("stiffness_N_per_um")]
            head = "; ".join(parts) if out.get("ok") and parts else out.get("error", "see summary")
            res = {"key": GAUGE_ROW["key"], "ok": bool(out.get("ok")), "headline": head,
                   "dir": str(self.gauge_test.folder) if getattr(self.gauge_test, "folder", None) else ""}
            self.ex.state.update(results=[res], running=False, test=None,
                                 msg="suite finished" if res["ok"] else "suite stopped")
        self._gauge_thread = threading.Thread(target=work, daemon=True)
        self._gauge_thread.start()
        return {"started": True, "cap_n": cap}

    def gauge_state(self) -> dict:
        s = self.gauge.latest()
        return {"locked": self.gauge.n_at is not None,
                "newton": None if s is None or s.newton != s.newton else s.newton,
                "text": s.text if s else None, "margin": round(s.margin, 1) if s else None,
                "test": dict(self.gauge_test.state) if self.gauge_test else None}

    def dial_state(self) -> dict:
        s = self.meter.latest()
        g = self.meter.geometry
        div = None if s is None or s.div != s.div else s.div
        if div is not None and self.view_zero is None:
            self.view_zero = div
        rel = None if div is None else div - self.view_zero
        return {"locked": g is not None, "div": None if rel is None else round(rel, 2),
                "um": None if rel is None else round(rel * self.ex.cal.um_per_div, 1),
                "conf": None if s is None else round(s.conf, 1), "shift_px": round(self.meter.shift_px, 1),
                "tilt_ratio": None if g is None else round(g.tilt_ratio, 3)}

    # ---- prompts (called from the suite thread)
    def ask(self, p: Prompt) -> float | None:
        self._answered.clear()
        self.prompt = {"text": p.text, "field": p.field, "unit": p.unit, "since": time.time()}
        try:
            while not self._answered.wait(0.2):
                if self.ex.abort.is_set():
                    raise Aborted("stopped while waiting for you")
                wd = self.svc.link.watchdog if self.svc.link else None
                if wd is not None and wd.tripped:
                    raise Aborted(f"stopped while waiting for you ({wd.tripped})")
            if self.ex.abort.is_set():
                raise Aborted("stopped while waiting for you")
            return self._answer.get("value")
        finally:
            self.prompt = None

    def answer(self, body: dict) -> None:
        if self.prompt is None:
            raise Busy("nothing is waiting for an answer")
        v = body.get("value")
        if self.prompt["field"]:
            if v is None or v == "":
                raise ValueError("type a number first")
            v = float(v)
        self._answer = {"value": v}
        bench = getattr(self, "sim_bench", None)
        if bench is not None:  # --sim: the simulated person does what the prompt asked
            bench.operator(self.prompt["text"], v if self.prompt["field"] else None)
        self._answered.set()

    # ---- suites
    def catalog(self, setup: str = DEFAULT_SETUP) -> dict:
        out = {}
        for name, tests in suites(setup).items():
            rows = []
            for t in tests:
                p = preflight(t, self.ex.cal.settle_s, self.ex.cal.n_frames)
                rows.append({"key": t.key, "title": t.title, "purpose": t.purpose, "setup": t.setup,
                             "est_s": round(p.est_s), "moves": p.moves, "reads": p.reads,
                             "prompts": p.prompts, "max_depth_mm": round(p.max_depth_mm, 3),
                             "max_away_mm": round(p.max_away_mm, 2), "max_lateral_mm": round(p.max_lateral_mm, 2)})
            out[name] = rows
        out["gauge"] = [gauge_row(setup)]
        return out

    def run_suite(self, body: dict) -> dict:
        name = str(body.get("suite", ""))
        setup = str(body.get("setup", ""))
        if setup not in SETUPS:  # no default: every test runs along the setup the operator chose
            raise ValueError(f"choose a setup ({', '.join(SETUPS)}); got {setup!r}")
        if name == "gauge":
            if self.gauge.n_at is None:
                self.gauge_lock()
            return self.gauge_run({**body, "setup": setup})
        all_s = suites(setup)
        if name not in all_s:
            raise ValueError(f"unknown suite {name!r}")
        keys = body.get("tests")
        tests = [t for t in all_s[name] if not keys or t.key in keys]
        if not tests:
            raise ValueError("no tests selected")
        if self._suite_thread is not None and self._suite_thread.is_alive():
            raise Busy("a suite is already running")
        if self.meter.geometry is None and any(isinstance(s, DIAL_STEPS) for t in tests for s in t.steps):
            raise SafetyAbort("dial not found in the camera view")
        for t in tests:
            preflight(t, self.ex.cal.settle_s, self.ex.cal.n_frames)  # refuse before starting

        def work() -> None:
            try:
                self.ex.run_suite(name, tests)
            except Exception as exc:
                self.ex.state.update(msg=f"suite refused/failed: {exc}", running=False)
                self.svc.note(f"suite error: {exc!r}")
        self._suite_thread = threading.Thread(target=work, daemon=True)
        self._suite_thread.start()
        return {"started": name, "setup": setup, "tests": [t.key for t in tests]}

    def stop(self, reason: str = "operator STOP") -> None:
        """reason names who pressed it: the watchdog and the person's Re-arm message carry it."""
        self.ex.stop()
        self._answered.set()
        if self.jobs.running():
            self.jobs.abort(reason)
        self.svc.stop(reason)

    def file(self, rel: str) -> tuple[bytes, str]:
        p = (self.runs / rel).resolve()
        if self.runs.resolve() not in p.parents or p.suffix not in TYPES or not p.is_file():
            raise FileNotFoundError(rel)
        return p.read_bytes(), TYPES[p.suffix]

    def status(self) -> dict:
        st = self.svc.status()
        res = [{**r, "dir": str(Path(r["dir"]).relative_to(self.runs)) if r.get("dir") else ""}
               for r in self.ex.state.get("results", [])]
        if self.gauge_test and self.gauge_test.state.get("running"):
            self.ex.state["msg"] = self.gauge_test.state.get("msg", "")
        return {**st, "camera": {**self.cam.health(), "rec": self.recorder.health() if self.recorder else {"off": True}}, "dial": self.dial_state(), "gauge": self.gauge_state(), "prompt": self.prompt,
                "suite": {**{k: v for k, v in self.ex.state.items() if k != "results"}, "results": res},
                "cal": {"settle_s": self.ex.cal.settle_s, "n_frames": self.ex.cal.n_frames,
                        "noise_div": self.ex.cal.noise_div, "um_per_div": round(self.ex.cal.um_per_div, 3),
                        "gain_source": self.ex.cal.gain_source},
                "job": self.job_status(st), "audio": self.audio_status()}

    def require_calibration(self) -> None:
        """The real machine: a job runs only once this machine has been calibrated (learn.calibrated)."""
        from learn import calibrated
        from studioapi.settings import default_machine
        self.jobs.calibration_fn = lambda: calibrated.router_why(
            default_machine(self), getattr(self, "machines_root", None))

    def job_status(self, bench: dict | None = None) -> dict:
        """jobrun's status plus the cut gates (flowrules.cut_gates): which gate blocks the air cut and
        the real cut now, decided here so the page and an assistant read the same answer."""
        import flowrules
        job = self.jobs.status()
        if job.get("loaded"):
            job["gates"] = flowrules.cut_gates(bench if bench is not None else self.svc.status(), job)
        return job

    def overlay(self, img, scale: float) -> None:
        self.meter.overlay(img, scale)
        d = self.dial_state()
        if d["div"] is not None:
            cv2.putText(img, f"{d['div']:+.2f} div  {d['um']:+.1f} um", (12, 32),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 255, 0), 2)


def _line(v) -> int | None:
    """from_line: absent / null = the whole job, else a positive whole job.nc line number."""
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != int(v) or v < 1:
        raise ValueError("from_line: a job.nc line number (1 or more)")
    return int(v)


def stop_reason(by: str | None, person: str = "operator STOP") -> str:
    """The reason a STOP carries into the watchdog log and the Re-arm message: an agent's
    (or an unidentified local program's) STOP must not read as the operator's."""
    return f"STOP sent by {by}" if by else person


def job_post(app: App, what: str, body: dict, by: str | None = None) -> None:
    """Job section of the page. Every action is the operator's button press."""
    jobs, svc = app.jobs, app.svc
    if what == "load":
        jobs.load(str(body["id"]))
    elif what == "unload":
        jobs.unload()
    elif what == "zero":
        if app.ex.state.get("running") or jobs.running():
            raise Busy("something is running")
        app.twin._remember_zero(svc.set_work_zero(str(body["axes"])))
    elif what == "air":
        jobs.set_air(float(body["mm"]))
    elif what == "macro":  # operator's button: a stored macro, machines/<id>/macros.json
        from learn import profile as P
        mid = P.selected_machine() or "shapeoko-4xl"
        jobs.run_macro(str(body["name"]), P.machine_dir(mid) / "macros.json")
    elif what == "heightmap":  # explicit opt-in: {"map": <HeightMap JSON, machine mm>} or {"map": null} = off
        from prior_art.heightmap import HeightMap, HeightMapError
        m = body.get("map")
        try:
            jobs.use_heightmap(None if m is None else HeightMap.from_json(json.dumps(m)))
        except HeightMapError as exc:
            raise ValueError(str(exc)) from exc
    elif what == "run":
        if app.ex.state.get("running"):
            raise Busy("a suite is running")
        comp = body.get("comp")  # true / false = lost-motion compensation; absent = the job's default
        if comp is not None and not isinstance(comp, bool):
            raise ValueError("comp must be true or false")
        gov = body.get("gov", False)  # the acoustic feed governor checkbox: off unless ticked
        if not isinstance(gov, bool):
            raise ValueError("gov must be true or false")
        jobs.start(str(body["mode"]), confirm=body.get("confirm") is True, comp=comp, gov=gov,
                   gov_threshold=body.get("gov_db"), require_gates=body.get("require_gates") is True,
                   from_line=_line(body.get("from_line")),
                   after_stop=str(body["after_stop"]) if body.get("after_stop") else None,
                   untouched=body.get("untouched") is True)
    elif what == "previewed":
        jobs.mark_previewed(body.get("played_s"), body.get("total_s"))
    elif what == "checked":  # a person's word on an imported program, after its air cut (never an agent's)
        jobs.mark_checked(str(body.get("by") or ""))
    elif what == "hold":
        jobs.hold()
    elif what == "resume":
        jobs.resume()
    elif what == "feed":
        jobs.feed(str(body["op"]))
    elif what == "continue":
        jobs.continue_()
    elif what == "abort":
        jobs.abort(stop_reason(by, "operator abort (job)"))
    else:
        raise KeyError(f"unknown job action {what!r}")


def static_file(root: Path, rel: str) -> tuple[bytes, str]:
    """A file under root (no escaping it, known types only), as twin.Twin.static."""
    from twin import STATIC_TYPES
    root = root.resolve()
    p = (root / (rel or "index.html")).resolve()
    if p.is_dir():
        p = p / "index.html"
    if (p != root and root not in p.parents) or p.suffix.lower() not in STATIC_TYPES or not p.is_file():
        raise FileNotFoundError(rel)
    return p.read_bytes(), STATIC_TYPES[p.suffix.lower()]


def make_handler(app: App):
    from agentapi.routes import mount
    agent_router = mount(app)  # agent access: approvals, sessions, simulate; refuses agent motion
    from studioapi import mount as studio_mount
    studio = studio_mount(app)  # Studio's own routes + the AI-assistant switch for agent requests

    class H(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' blob:; "
                             "style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; "
                             "connect-src 'self' ws://localhost:* ws://127.0.0.1:*")
            self.end_headers()
            self.wfile.write(body)
            ev = getattr(self, "_agent_ev", None)
            if ev is not None:   # an assistant's request: its line on the page says ok or refused
                self._agent_ev = None
                studio.activity.finish(ev, code, getattr(self, "_agent_reply", None))

        def _send_page(self, code: int, html: str) -> None:
            self._send(code, html.encode(), "text/html; charset=utf-8")

        def _page(self, body: bytes) -> None:
            """A page (Studio, twin, jog): only to the window that holds the person's session.
            The session comes only from the one-time link the app opens (studioapi launch_url),
            never from a plain GET, so a program on this computer cannot pick it up here."""
            if getattr(app, "require_ui_session", False) and not studio.has_session(self):
                from studioapi import NO_SESSION_HTML
                self._send_page(403, NO_SESSION_HTML.format(why="This window is not signed in."))
                return
            self._send(200, body, "text/html; charset=utf-8")

        def _json(self, code: int, obj) -> None:
            self._agent_reply = obj
            self._send(code, json.dumps(obj, default=str).encode(), "application/json")

        def _host_ok(self) -> bool:
            if self.headers.get("Host") not in ALLOWED_HOSTS:
                # read a small body first so the refusal arrives as a 403, not a reset connection
                n = self.headers.get("Content-Length") or "0"
                n = int(n) if n.isdigit() else 0
                if 0 < n <= 1_000_000:
                    self.rfile.read(n)
                self.close_connection = True
                self._json(403, {"error": "bad host"})
                return False
            return True

        def _mjpeg(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                while True:
                    jpg = app.cam.jpeg(0.5, app.overlay)
                    if jpg:
                        self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                                         + str(len(jpg)).encode() + b"\r\n\r\n" + jpg + b"\r\n")
                    time.sleep(0.15)
            except (BrokenPipeError, ConnectionResetError):
                return

        def _answered(self, fn, *args) -> bool:
            """A fault in a Studio route is answered with words: a dropped line reads as "OtterCNC is not running"."""
            try:
                return fn(self, *args)
            except (ConnectionError, TimeoutError):
                raise
            except GrblError as exc:   # the controller said no: its words, not a fault in OtterCNC
                app.svc.note(f"controller: {exc}")
                self._json(409, {"error": str(exc)})
                return True
            except Exception as exc:  # noqa: BLE001
                app.svc.note(f"error: {self.command} {self.path.partition('?')[0]}: {exc!r}")
                traceback.print_exc()
                self._json(500, {"error": f"a fault in OtterCNC ({exc!r}): look at what was saved before trying again. "
                                          "Help > Report a problem sends it"})
                return True

        def do_GET(self):
            if not self._host_ok():
                return
            path, _, query = self.path.partition("?")
            if studio.exchange_launch(self, path, query):  # the app's one-time link -> the person's session
                return
            if studio.gate(self, "GET", self.path) or self._answered(studio.get, path, query):
                return
            if agent_router.get(self, path, query):
                return
            if path.startswith("/api/sim/"):   # picking a simulated machine (simmachine/api.py)
                from simmachine import api as simapi
                got = simapi.get(app, path)
                if got is not None:
                    self._json(*got)
                    return
            if path in ("/twin", "/studio"):
                self.send_response(301)
                self.send_header("Location", path + "/")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if path.startswith("/studio/"):  # Studio (tools/studio/): static files only, same rules as /twin/
                from urllib.parse import unquote
                try:
                    rel = unquote(path[len("/studio/"):])
                    # the fonts the letters are cut from (cam/fonts), so the part view draws the same letters
                    body, ctype = (static_file(HERE / "cam" / "fonts", rel[len("fonts/"):]) if rel.startswith("fonts/")
                                   else static_file(STUDIO_DIR, rel))
                    self._page(body) if ctype.startswith("text/html") else self._send(200, body, ctype)
                except (FileNotFoundError, OSError):
                    self._json(404, {"error": "not found"})
                return
            if path.startswith("/examples/"):  # shipped example machines (CC BY 4.0), read-only
                from urllib.parse import unquote
                try:
                    body, ctype = static_file(HERE / "examples", unquote(path[len("/examples/"):]))
                    self._page(body) if ctype.startswith("text/html") else self._send(200, body, ctype)
                except (FileNotFoundError, OSError):
                    self._json(404, {"error": "not found"})
                return
            if path.startswith("/twin/"):
                from urllib.parse import unquote
                try:
                    body, ctype = app.twin.static(unquote(path[len("/twin/"):]))
                    self._page(body) if ctype.startswith("text/html") else self._send(200, body, ctype)
                except (FileNotFoundError, OSError):
                    self._json(404, {"error": "not found"})
                return
            if path.startswith("/api/") and path in TWIN_GETS:
                from urllib.parse import parse_qs
                from twin import handle_get
                code, obj = handle_get(app.twin, path, {k: v[0] for k, v in parse_qs(query).items()})
                self._json(code, obj)
                return
            if path in ("/", "/index.html"):
                self._page((HERE / "jog.html").read_bytes())
            elif path == "/api/health":  # liveness only (desktop app smoke test, launchers): no machine state
                self._json(200, {"ok": True, "app": "studio", "port": self.server.server_address[1]})
            elif path == "/api/status":   # with what the assistant is doing now (studioapi/activity.py)
                self._json(200, {**app.status(), "agent": studio.activity.snapshot()})
            elif path == "/api/suites":
                from urllib.parse import parse_qs
                setup = parse_qs(query).get("setup", [DEFAULT_SETUP])[0]
                if setup not in SETUPS:
                    self._json(400, {"error": f"unknown setup {setup!r}"})
                else:
                    self._json(200, app.catalog(setup))
            elif path == "/api/jobs":
                from jobrun import list_jobs
                self._json(200, list_jobs(app.jobs.root))
            elif path == "/api/job/nc":
                from urllib.parse import parse_qs
                from jobrun import JobRefused, job_dir
                try:
                    d = job_dir(app.jobs.root, parse_qs(query).get("id", [""])[0])
                    self._send(200, (d / "job.nc").read_bytes(), "text/plain; charset=utf-8")
                except (JobRefused, OSError) as exc:
                    self._json(404, {"error": str(exc)})
            elif path == "/api/stops":  # stop records: ?job=1 the loaded job's, else today's run log's
                from urllib.parse import parse_qs
                q = parse_qs(query)
                self._json(200, {"stops": app.stops(q.get("job", ["0"])[0] == "1")})
            elif path == "/api/job/lines":  # job.nc lines around one (the stop card's program excerpt)
                from urllib.parse import parse_qs
                q = parse_qs(query)
                j = app.jobs.job
                if j is None:
                    self._json(409, {"error": "no job loaded"})
                else:
                    try:
                        at, n = int(q.get("at", ["1"])[0]), min(10, max(0, int(q.get("n", ["3"])[0])))
                        text = (j.dir / "job.nc").read_text().splitlines()
                        lo, hi = max(1, at - n), min(len(text), at + n)
                        self._json(200, {"at": at, "of": len(text),
                                         "lines": [{"line": k, "text": text[k - 1][:160]} for k in range(lo, hi + 1)]})
                    except (ValueError, OSError) as exc:
                        self._json(400, {"error": str(exc)})
            elif path == "/api/job/ops":  # where a resume may start (resume.py)
                from jobrun import JobRefused
                try:
                    self._json(200, app.jobs.resume_points())
                except JobRefused as exc:
                    self._json(409, {"error": str(exc)})
            elif path == "/api/job/preview.png":
                try:
                    self._send(200, app.jobs.preview_png(), "image/png")
                except (FileNotFoundError, OSError):
                    self._json(404, {"error": "no preview"})
            elif path == "/api/audio/status":
                self._json(200, app.audio_status())
            elif path == "/api/audio/spectrum":
                sp = app.audio.spectrum() if app.audio is not None else None
                self._json(200, sp) if sp else self._json(503, {"error": "no audio spectrum yet"})
            elif path == "/api/setups":
                self._json(200, {k: v[0] for k, v in SETUPS.items()})
            elif path == "/api/live.mjpg":
                self._mjpeg()
            elif path == "/api/raw.jpg":  # full resolution, no overlay (for checking fits)
                f = app.cam.latest()
                ok, enc = (False, None) if f is None else cv2.imencode(".jpg", f.gray, [cv2.IMWRITE_JPEG_QUALITY, 95])
                if ok:
                    self._send(200, enc.tobytes(), "image/jpeg")
                else:
                    self._json(503, {"error": "no camera frame yet"})
            elif path == "/api/live.jpg":
                jpg = app.cam.jpeg(0.5, app.overlay)
                if jpg:
                    self._send(200, jpg, "image/jpeg")
                else:
                    self._json(503, {"error": "no camera frame yet"})
            elif path == "/api/file":
                from urllib.parse import parse_qs
                try:
                    body, ctype = app.file(parse_qs(query).get("p", [""])[0])
                    self._page(body) if ctype.startswith("text/html") else self._send(200, body, ctype)
                except FileNotFoundError:
                    self._json(404, {"error": "not found"})
            else:
                self._json(404, {"error": "not found"})

        def _body_json(self, limit: int):
            """The JSON body, or None after answering 415 / 413 / 400."""
            n = int(self.headers.get("Content-Length") or 0)
            if not (self.headers.get("Content-Type") or "").startswith("application/json"):
                if n:
                    self.rfile.read(min(n, 65536))
                self._json(415, {"error": "json only"})
                return None
            if n > limit:
                self._json(413, {"error": f"body over {limit // 1_000_000} MB"})
                return None
            try:
                return json.loads(self.rfile.read(n) or b"{}")
            except json.JSONDecodeError:
                self._json(400, {"error": "bad json"})
                return None

        def do_PUT(self):  # CAM documents (agentapi routes them; nothing else takes PUT)
            if not self._host_ok():
                return
            body = self._body_json(8_000_000)
            if body is None:
                return
            if studio.gate(self, "PUT", self.path, body):
                return
            if not agent_router.put(self, self.path, body):
                self._json(404, {"error": "not found"})

        def do_DELETE(self):
            if not self._host_ok():
                return
            if studio.gate(self, "DELETE", self.path):
                return
            if not agent_router.delete(self, self.path):
                self._json(404, {"error": "not found"})

        def do_POST(self):
            try:
                self._post()
            except (ConnectionError, TimeoutError):
                raise   # the page went away: nobody to answer
            except Exception as exc:   # an answer the page can show; without one the button looks dead
                traceback.print_exc()
                self.close_connection = True
                self._json(500, {"error": f"OtterCNC hit an internal error ({type(exc).__name__}: {exc}). "
                                          "Help > Report a problem sends the details."})

        def _post(self):
            if not self._host_ok():
                return
            if not (self.headers.get("Content-Type") or "").startswith("application/json"):
                n = min(int(self.headers.get("Content-Length") or 0), 65536)
                if n:  # drain the body so the refusal arrives instead of a connection reset
                    self.rfile.read(n)
                self._json(415, {"error": "json only"})
                return
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = -1
            if not 0 <= n <= MAX_POST_BYTES:  # the largest real body: a 30 MB STEP file as base64
                self.close_connection = True
                self._json(413, {"error": f"body over {MAX_POST_BYTES // 1_000_000} MB"})
                return
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except json.JSONDecodeError:
                self._json(400, {"error": "bad json"})
                return
            if studio.gate(self, "POST", self.path, body) or self._answered(studio.post, self.path, body):
                return
            if agent_router.post(self, self.path, body):
                return
            svc, p = app.svc, self.path
            if p in ("/api/sim/machine", "/api/sim/tool"):   # simmachine/api.py
                from simmachine import api as simapi
                return self._json(*simapi.post(app, p, body if isinstance(body, dict) else {}))
            from twin import POSTS, handle_post
            by = self.headers.get("X-Studio-Agent") or None  # set by studio.gate for unidentified programs
            if p in POSTS:
                try:
                    if p == "/api/motion/abort" and isinstance(body, dict):
                        app.twin.abort(stop_reason(by, "operator abort (motion)"))
                        code, obj = 200, app.twin.state()
                    else:
                        code, obj = handle_post(app.twin, p, body)
                except Exception as exc:
                    svc.note(f"error: {exc!r}")
                    code, obj = 500, {"error": repr(exc), "trace": traceback.format_exc()[-800:]}
                return self._json(code, obj)
            try:
                if p == "/api/stop":  # who sent it: an unexplained STOP cost a run (2026-12-18 16:14)
                    src = (body or {}).get("source") if isinstance(body, dict) else None
                    svc.note(f"STOP request from {src or 'unknown control'} on "
                             f"{self.headers.get('Referer', 'no page')} ({self.headers.get('User-Agent', '')[:40]})")
                    app.stop_control = str(src)[:80] if src else None
                    app.stop(stop_reason(by))
                elif p == "/api/stop/reason":  # the person's own words; never an agent's
                    if by:
                        return self._json(403, {"error": "what happened at a stop is the person's to say"})
                    return self._json(200, app.stop_text(str(body["id"]), str(body.get("text", ""))))
                elif p == "/api/sim/stop_decel":  # simulator only: a hold that takes this long to stop
                    bench = getattr(app, "sim_bench", None)
                    if bench is None:
                        return self._json(404, {"error": "simulator only"})
                    s_ = float(body.get("s", 0.0))
                    if not 0.0 <= s_ <= 10.0:
                        raise ValueError("s: 0 to 10 seconds")
                    bench.grbl.hold_decel_s = s_
                    svc.note(f"SIM: feed hold now takes {s_:g} s to stop (STOP after 1 s resets while moving)")
                    return self._json(200, {"hold_decel_s": s_})
                elif p == "/api/camera/restart":
                    app.cam.stop()
                    app.cam.start(app.cam.record_dir)
                    if app.cam.error:
                        raise SafetyAbort(app.cam.error)
                elif p == "/api/connect":
                    app.ex.contact_mpos.clear()  # coordinates reset with the board
                    svc.connect()
                elif p == "/api/disconnect":
                    svc.disconnect()
                elif p == "/api/rearm":
                    svc.rearm()
                elif p == "/api/unlock":
                    svc.unlock()
                elif p == "/api/home":
                    if app.ex.state.get("running"):
                        raise Busy("a suite is running")
                    app.ex.contact_mpos.clear()  # machine coordinates change at homing
                    svc.home()
                elif p == "/api/jog":
                    svc.jog(str(body["axis"]), float(body["dist"]), float(body["feed"]))
                elif p == "/api/jog/hold":  # sent every ~0.1 s while a jog button is held
                    svc.holdjog.hold(str(body["axis"]), int(body["dir"]), float(body["feed"]))
                elif p == "/api/jog/release":
                    svc.holdjog.release()
                elif p == "/api/gauge/lock":
                    return self._json(200, app.gauge_lock())
                elif p == "/api/gauge/run":
                    return self._json(200, app.gauge_run(body))
                elif p == "/api/dial/zero":
                    app.view_zero = None
                elif p == "/api/dial/lock":
                    return self._json(200, app.relock(body))
                elif p == "/api/suite/run":
                    return self._json(200, app.run_suite(body))
                elif p == "/api/audio/config":
                    if app.audio is None:
                        raise ValueError("no audio in this app")
                    audiomod.configure(app.audio, body)
                    return self._json(200, app.audio_status())
                elif p == "/api/prompt":
                    app.answer(body)
                elif p.startswith("/api/job/"):
                    job_post(app, p[len("/api/job/"):], body, by)
                else:
                    return self._json(404, {"error": "not found"})
                self._json(200, app.status())
            except (SafetyAbort, Refused, Busy, KeyError, ValueError) as exc:
                self._json(409, {"error": str(exc)})
            except GrblError as exc:   # the controller said no (alarm, error:, no reply): e.g. STOP during homing
                svc.note(f"controller: {exc}")
                self._json(409, {"error": str(exc)})
            except Exception as exc:
                svc.note(f"error: {exc!r}")
                self._json(500, {"error": repr(exc), "trace": traceback.format_exc()[-800:]})

    return H


TWIN_GETS = ("/api/machines", "/api/twin/state", "/api/machine/model", "/api/positions", "/api/demos", "/api/job/path",
             "/api/fixtures")


def serve(app: App, port: int = PORT) -> ThreadingHTTPServer:
    return ThreadingHTTPServer(("127.0.0.1", port), make_handler(app))


def _opt(argv: list[str], name: str, default: str | None = None) -> str | None:
    if name in argv:
        i = argv.index(name)
        if i + 1 >= len(argv):
            raise SystemExit(f"{name} needs a value")
        return argv[i + 1]
    return default


def controllers_describe(spec) -> dict:
    from simmachine import controllers
    return controllers.describe(spec)


def _sim_kind(argv: list[str]) -> str | None:
    """`--sim` alone is the hobby-controller simulator ("grbl", the Shapeoko 4 XL); `--sim haas` adds the
    simulated Haas control; `--sim <machine id>` builds the machine from its profile. None without --sim."""
    if "--sim" not in argv:
        return None
    i = argv.index("--sim")
    nxt = argv[i + 1] if i + 1 < len(argv) else ""
    return nxt if nxt and not nxt.startswith("-") else "grbl"


def _sim_remembered(app, argv: list[str], kind: str | None) -> None:
    """POST /api/sim/machine is remembered in Studio's settings (sim_machine), so the app, which
    always starts a bare --sim, comes back as the machine the person picked. --sim <id> (or --sim
    haas) on the command line is used as given and not remembered over."""
    from simmachine import api as simapi
    from studioapi import settings as St

    def remember(sim_id, options):
        try:
            St.update(app, {"sim_machine": {"id": sim_id, "options": list(options or [])} if sim_id else None})
        except (St.SettingsError, OSError) as exc:
            app.svc.note(f"SIM: could not remember the simulated machine: {exc}")

    app.remember_sim = remember
    if kind != "grbl":
        return
    want = (St.load(app).get("sim_machine") or None)
    if not want:
        return
    try:
        simapi.switch(app, want["id"], want.get("options") or [])
        print(f"simulator: built as {want['id']} (remembered; Machine > Add a machine picks another)")
    except (ValueError, KeyError) as exc:
        print(f"simulator: the remembered machine {want.get('id')!r} could not be built ({exc}); the Shapeoko 4 XL bench")


def _portd_service(argv: list[str], sim: bool):
    """A RemoteService on the running portd, starting one (detached) if there is none."""
    from portd import default_sock
    from portd_client import attach_or_spawn

    sock = Path(_opt(argv, "--portd-sock", str(default_sock(sim)))).expanduser()
    spawn = (["--sim"] + (["--ideal"] if "--ideal" in argv else [])) if sim else []
    idle = _opt(argv, "--portd-idle-close")  # a portd started from here exits once unattended and idle
    if idle:
        spawn += ["--idle-close", str(float(idle))]
    svc = attach_or_spawn(sock, spawn, name=f"gserve pid {__import__('os').getpid()}")
    print(f"portd: attached to {sock} (portd pid {svc.info['server_pid']}, {svc.info['label']})", flush=True)
    return svc


SIM_MACHINE_ID = "sim"


def sim_positions(sim_id: str | None = None) -> tuple[Path, str]:
    """The simulator's own saved positions (path, machine id): its own file, empty at first, never
    a copy of the real machine's (positions belong to a machine id). A machine built from another
    profile (--sim <id>) keeps its own: sim-<id>."""
    d = ROOT / "sim-runs" / "positions"
    d.mkdir(parents=True, exist_ok=True)
    mid = SIM_MACHINE_ID if not sim_id else f"{SIM_MACHINE_ID}-{sim_id}"
    return d / f"{mid}.json", mid


def start(argv: list[str]) -> tuple[App, ThreadingHTTPServer, object, str]:
    """Build the app and bind its server (not serving yet): main() below, and the desktop app
    (desktop/), which serves it from a thread beside its window. --port 0 = any free port; the
    bound port is srv.server_address[1] and is the one Host may name."""
    day = ROOT / time.strftime("%Y-%m-%d")
    port = int(_opt(argv, "--port", str(PORT)))
    twin_dir = Path(_opt(argv, "--twin-dir", str(TWIN_DIR))).expanduser()
    if "--sim" in argv:
        from simmachine import build as simbuild
        kind = _sim_kind(argv)
        sim_id = None if kind in ("grbl", "haas") else kind   # None: the Shapeoko 4 XL bench, as before
        opts = [argv[i + 1] for i, a in enumerate(argv[:-1]) if a == "--sim-option"]
        bench = simbuild.bench_for(sim_id, realistic="--ideal" not in argv, options=opts)
        simbuild.apply_process(bench)   # the homed box, positions and the twin follow the simulated travel
        runs = ROOT / "sim-runs" / time.strftime("%Y-%m-%d")
        pos, pos_machine = sim_positions(sim_id)
        if "--portd" in argv and sim_id is not None:
            raise SystemExit("--portd runs portd's own simulator (the Shapeoko 4 XL): --sim <machine id> runs in this process only")
        holder = {"bench": bench}   # simmachine.api swaps the bench in place (POST /api/sim/machine)
        svc = _portd_service(argv, True) if "--portd" in argv else MachineService(lambda: holder["bench"].grbl, runs)
        app = App(svc, bench.feed, runs, record=False, cal_path=None, record_frames="--record-frames" in argv,
                  positions_path=Path(_opt(argv, "--positions", str(pos))).expanduser(), twin_dir=twin_dir,
                  positions_machine=pos_machine)
        sim_machines = ROOT / "sim-runs" / "machines"
        if not sim_machines.exists() and (ROOT / "machines").exists():
            import shutil
            shutil.copytree(ROOT / "machines", sim_machines)   # the sim never edits the real profiles
        app.machines_root = sim_machines
        app.sim_bench = bench   # the simulated person answers prompts through it (sim.SimBench.operator)
        app.sim_id = sim_id
        app.sim_holder = holder
        from simmachine import api as simapi
        simapi.attach(app, bench)   # the twin describes the simulated machine; /api/sim/* picks another
        if "--portd" not in argv and "--ideal" not in argv:
            import service as _service   # the simulated controller's probe input is wired (sim.SimProbe)
            _service.wire_sim_probe()
        from agentapi import simjobs   # posts go to sim-runs/jobs; the real jobs are listed read-only
        simjobs.setup(app, JOBS_ROOT, ROOT / "sim-runs" / "jobs")
        if "--portd" not in argv:
            _sim_remembered(app, argv, kind)
        if "--no-mic" not in argv:
            from simaudio import SimAudio
            # the sound tests read recent sim audio; it is capped so an idle sim cannot fill the disk
            # (WAVs stay uncompressed where ffmpeg is absent, as in the packaged app: ~10 GB a day)
            app.attach_audio(SimAudio(app.sim_audio_context, flutes=int(_opt(argv, "--flutes", "2")),
                                      keep_bytes=SIM_AUDIO_KEEP_BYTES, ledger=ROOT / "sim-runs" / "audio-kept.txt"))
        audio_dir = runs / "rec" / "audio"
        app.ex.audio_dir = audio_dir   # where the sound tests' analysis finds the recording
        label = "SIMULATION (no hardware)" + (f": {bench.machine.name}" if sim_id else "")
        if kind == "haas" and sim_id is None:   # the Shapeoko bench plus the simulated Haas control, as before
            from controllers import haas_sim
            app.haas_sim = haas_sim.from_argv(argv, prefix="--haas-")
            app.sim_network = {"module": "controllers/haas_sim.py", "host": "127.0.0.1",
                               "mtconnect_port": app.haas_sim.mtc_port, "mdc_port": app.haas_sim.mdc_port}
            label += (f"; simulated Haas: MTConnect 127.0.0.1:{app.haas_sim.mtc_port}, "
                      f"MDC 127.0.0.1:{app.haas_sim.mdc_port}")
        elif sim_id is not None:   # the machine's own control on the network, when it has one (simmachine.controllers)
            label += simapi.start_network(app, bench, argv)
            if bench.machine and controllers_describe(bench.machine)["stand_in"]:
                label += f"; serial path is a stand-in: {controllers_describe(bench.machine)['stand_in_why']}"
    else:
        if "--sim" not in argv and port != PORT and "--real-port-ok" not in argv:
            raise SystemExit("the real machine runs on port 8765 only (add --sim for a simulator)")
        runs = day / "runs"
        svc = _portd_service(argv, False) if "--portd" in argv else MachineService(serial_factory, day)
        app = App(svc, CameraFeed(name=_opt(argv, "--camera", DEVICE_NAME)), runs, record="--no-record" not in argv,
                  positions_path=Path(_opt(argv, "--positions", str(POSITIONS))).expanduser(), twin_dir=twin_dir)
        if "--no-mic" not in argv:
            rpm = _opt(argv, "--rpm")
            app.attach_audio(audiomod.CoreAudioMic(name=_opt(argv, "--mic", audiomod.DEVICE_NAME),
                                                   flutes=int(_opt(argv, "--flutes", "2")),
                                                   rpm_hint=float(rpm) if rpm else None))
        audio_dir = day / "rec" / "audio" if "--no-record" not in argv else None
        app.ex.audio_dir = audio_dir
        app.require_calibration()
        label = "real machine"
    runs.mkdir(parents=True, exist_ok=True)
    # a caller that is neither an identified agent nor the Studio / twin page (its session cookie)
    # is gated like an agent: the assistant switch and pairing token apply to it (audit 2 C11)
    app.require_ui_session = True
    app.start_camera()
    app.start_audio(audio_dir)
    srv = serve(app, port)
    from studioapi import telemetry   # tester data: sends nothing until the person has consented
    telemetry.start_sender(app)
    port = srv.server_address[1]
    ALLOWED_HOSTS.update({f"localhost:{port}", f"127.0.0.1:{port}"})
    if os.environ.get(dataroot.ENV):  # the packaged app (random port): tell its MCP launcher where it is
        from agentapi.client import write_discovery
        try:
            write_discovery(ROOT, port, "--sim" in argv)
        except OSError as exc:
            print(f"could not write {ROOT / 'run' / 'studio-url.json'}: {exc}", file=sys.stderr)
    return app, srv, svc, label


def close(app: App, svc) -> None:
    """What main() does after serving: stop suites, let go of the port, camera and mic."""
    if os.environ.get(dataroot.ENV):  # an assistant started later must not find this quit Studio
        from agentapi.client import clear_discovery
        clear_discovery(ROOT)
    app.ex.stop()
    if getattr(app, "studioapi", None) is not None:
        app.studioapi.close_terminal()   # the shell and whatever runs in it (Claude Code) end with the app
    if getattr(svc, "remote", False):
        svc.close()  # detach only: portd keeps the port (and stops anything still moving)
    elif svc.link:
        svc.shutdown()  # in-process: stop anything moving first (as portd on client loss), then close
    app.cam.stop()
    if getattr(app, "haas_sim", None) is not None:
        app.haas_sim.close()
    if getattr(app, "sim_network_server", None) is not None:
        app.sim_network_server.close()
    if app.audio is not None:
        app.audio.stop()


SIM_AUDIO_KEEP_BYTES = 1e9  # newest ~35 five-minute WAVs (about 3 h); older ones this app wrote are removed

KNOWN_FLAGS = {"--record-frames", "--camera", "--flutes", "--ideal", "--idle-close", "--mic", "--no-mic", "--no-record", "--port",
               "--portd-idle-close", "--portd-sock", "--portd", "--positions", "--real-port-ok", "--rpm", "--sim",
               "--twin-dir", "--sim-option", "--linuxcnc-port"}


def check_argv(argv: list[str]) -> None:
    """--help prints the usage; an unknown flag stops here, before anything (camera, mic, serial) is opened.
    Without this, `gserve.py --help` started the real machine (2026-12-23)."""
    if "-h" in argv or "--help" in argv:
        print(__doc__)
        raise SystemExit(0)
    bad = [a for a in argv if a.startswith("-") and a not in KNOWN_FLAGS and not a.startswith("--haas-")]
    if bad:
        raise SystemExit(f"unknown option {' '.join(bad)}; nothing was started (see --help)")


def main(argv: list[str]) -> None:
    check_argv(argv)
    app, srv, svc, label = start(argv)
    port = srv.server_address[1]
    print(f"Shapeoko app ({label}): http://localhost:{port}  (twin: /twin/) - camera on, port closed until Connect",
          flush=True)
    # the person's way in: a one-time link (a plain GET of /studio/ gets no session, see studioapi)
    print(f"Open Studio: {app.studioapi.launch_url(f'http://localhost:{port}')}", flush=True)
    import signal

    def _exit(signum, _frame):  # SIGTERM (and Ctrl-Break on Windows) run the same close path
        raise SystemExit(f"signal {signum}")
    for name in ("SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), _exit)
    try:
        srv.serve_forever()
    finally:
        close(app, svc)


if __name__ == "__main__":
    main(sys.argv[1:])
