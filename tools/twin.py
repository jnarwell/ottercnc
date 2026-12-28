"""Server side of the live digital twin: machine list, fast state, saved positions, planned
moves and demos, the loaded job's path, and the static twin page (tools/twin/).

Motion only ever on an operator's POST. A plan is made first (geometry checked against the
homed box, refused rather than clipped), then run by id while it is fresh (120 s, machine not
moved). Runs go through JobRunner.start_generated: the job runner's pre-check, line-by-line
policy, sliding watchdog window, hold/resume/feed override/abort. No G10/G92, no spindle.
"""
from __future__ import annotations

import json
import math
import secrets
import threading
import time
from pathlib import Path

import fixtures as fixtures_mod
from jobrun import MAX_FEED_OVR, JobRefused, translate
from moveplan import DEMOS, MAX_DWELL_S, Planned, PlanError, job_outline, plan_demo, plan_move, plan_sequence
from positions import Positions, PositionError, check_mpos
from policy import Refused
from safety import SafetyAbort
import machine_rules
from service import JOG_LIMITS, TRAVEL_MM, Z_MAX_STEP_MM, Busy, probe_why

PLAN_TTL_S = 120.0
PLAN_MOVED_MM = 0.03  # as the job runner's "machine moved since the check"
MAX_PLANS = 32
MAX_PATH_POINTS = 50_000
STEP_FEED = {"X": 600.0, "Y": 600.0, "Z": 200.0}  # /api/move/step default feed (caps: speed limits)
STATIC_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                ".mjs": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
                ".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg",
                ".glb": "model/gltf-binary", ".gltf": "model/gltf+json", ".json": "application/json",
                ".wasm": "application/wasm", ".bin": "application/octet-stream",
                ".ico": "image/x-icon", ".woff2": "font/woff2", ".ttf": "font/ttf", ".txt": "text/plain; charset=utf-8"}
FEED_DELTA_OPS = {10: "+10", -10: "-10", 1: "+1", -1: "-1"}
MODEL_PATH = Path(__file__).resolve().parent / "models" / "shapeoko4xl.json"
MODEL_AXIS_KEYS = ("steps_per_mm", "max_rate_mm_min", "accel_mm_s2", "travel_mm", "lost_motion_um",
                   "repeat_sigma_um")


def _axis_keep_out(rules) -> list[dict]:
    """{axis, from, to, why} for each zone that closes a range of one axis across the others."""
    out = []
    for z in rules.keep_out:
        open_axes = [i for i in range(3) if z.lo[i] == -math.inf and z.hi[i] == math.inf]
        if len(open_axes) == 2:
            i = ({0, 1, 2} - set(open_axes)).pop()
            out.append({"axis": "xyz"[i], "from": z.lo[i], "to": z.hi[i],
                        "why": f"{z.name}: {z.why}" if z.why else z.name})
    return out


class TwinError(ValueError):
    """Refusal with a message for the operator (HTTP 409)."""


class Twin:
    def __init__(self, app, positions_path: Path, static_dir: Path, model_path: Path = MODEL_PATH,
                 machine: str | None = None) -> None:
        self.app, self.svc, self.jobs = app, app.svc, app.jobs
        self.model_path = model_path
        self.positions = Positions(positions_path, machine=machine)
        self.zero_file = positions_path.with_name("last_work_zero.json")
        self._zero_kept = self.last_work_zero() is not None   # state() reads no files: kept in memory
        self.static_dir = static_dir
        self.plans: dict[str, tuple[Planned, float]] = {}
        self._lock = threading.Lock()
        self._path_cache: tuple | None = None
        self.last_motion: dict | None = None
        self._at_run: tuple | None = None
        self._at = 0
        cam = getattr(app, "cam", None)
        self.fixtures = fixtures_mod.ClampEstimator(lambda: cam.latest() if cam is not None else None)

    # ------------------------------------------------------------ reads
    def machines(self) -> list[dict]:
        y_lo = -TRAVEL_MM["Y"]
        try:
            rules = self.svc.current_rules() if hasattr(self.svc, "current_rules") else machine_rules.GENERIC
            rules_error = None
        except Exception as exc:  # noqa: BLE001 - shown, and homing refuses until it is fixed
            rules, rules_error = machine_rules.GENERIC, f"keep-out settings unreadable: {exc}"
        sm = getattr(self.app, "sim_machine", None)  # gserve --sim <id>: the machine built from that profile
        ident = {"id": "shapeoko4xl", "name": "Shapeoko 4 XL", "kind": "router", "controller": "grbl-1.1f"} if not sm else \
            {"id": f"sim-{sm['id']}", "name": sm["name"], "kind": sm["kind"], "controller": sm["controller"] or sm["family"],
             "preset": sm["id"], "model3d": sm["model3d"], "tool_changer": sm["tool_changer"], "rotary": sm["rotary"]}
        if not sm and getattr(self.app, "sim_bench", None) is not None:
            ident["model3d"] = "shapeoko-4-xl"  # the simulated Shapeoko's own 3D model (twin/js/models/), when there is one
        return [{**ident,
                 "travel": {"x": TRAVEL_MM["X"], "y": TRAVEL_MM["Y"], "z": TRAVEL_MM["Z"]},
                 "home": "back-right-top",
                 "keep_out": _axis_keep_out(rules),       # the page's older form: whole-axis slabs only
                 "keep_out_zones": [z.public() for z in rules.keep_out],
                 "home_checklist": list(rules.home_checklist),
                 "rules_error": rules_error,
                 "bed": {"x0": -TRAVEL_MM["X"], "y0": y_lo, "x1": 0.0, "y1": 0.0},
                 "connected": self.svc.st.connected, "homed": self.svc.box is not None}]

    def model(self) -> dict:
        """The machine model the page times its previews with: the controller's planner settings
        (from its $$ dump, kept in the model file; the live $$ read at connect replaces the max
        rates and accelerations when there is one), measured lost motion, and the server's own
        motion caps right now, so the page never has to guess them."""
        m = json.loads(self.model_path.read_text())
        axes = {a["name"]: {k: a[k] for k in MODEL_AXIS_KEYS if k in a} for a in m["axes"]}
        sp = self.svc.speed_status()
        if sp.get("known") and str(sp.get("source", "")).startswith("controller"):
            for a in "XYZ":
                axes[a] = {**axes[a], "max_rate_mm_min": sp["machine"][a],
                           **({"accel_mm_s2": sp["accel"][a]} if sp.get("accel") else {})}
        return {"name": m["name"], "kind": m.get("kind"), "controller": m.get("controller"),
                "junction_deviation_mm": m["junction_deviation_mm"], "axes": axes,
                "source": sp["source"] if sp.get("known") else (m.get("sources") or {}).get("controller", ""),
                "limits": self.limits(sp)}

    def limits(self, sp: dict | None = None) -> dict:
        """The motion caps in force now (they change with homing and the session limit).
        Feeds None while the speed limits are unknown: the server refuses motion then."""
        sp = sp or self.svc.speed_status()
        hold, step, eff = sp.get("hold_feed"), sp.get("step_feed"), sp.get("effective")
        return {"jog_feed_xy": hold and min(hold["X"], hold["Y"]), "jog_feed_z": hold and hold["Z"],
                "step_cap_mm": {"X": JOG_LIMITS.max_step_mm, "Y": JOG_LIMITS.max_step_mm, "Z": Z_MAX_STEP_MM},
                "step_feed_max": step and max(step.values()), "step_feed": step,
                "plan_feed_xy": eff and min(eff["X"], eff["Y"]), "plan_feed_z": eff and eff["Z"],
                "feed_override_max": MAX_FEED_OVR, "max_dwell_s": MAX_DWELL_S, "plan_ttl_s": PLAN_TTL_S,
                "homed": sp.get("homed"), "known": sp.get("known"), "source": sp.get("source"),
                "machine": sp.get("machine"), "session": sp.get("session"), "error": sp.get("error")}

    def state(self) -> dict:
        """Cheap: in-memory fields only, no file or serial I/O."""
        svc, link = self.svc, self.svc.link
        s = link.status if link is not None else None
        busy = svc.st.busy
        st = None if s is None else s.state.split(":")[0]
        if busy == "homing":
            st = "Home"
        mpos = list(s.mpos) if s is not None else None
        wz = svc.work_zero
        wpos = None
        if mpos is not None and any(v is not None for v in wz.values()):
            wpos = [None if wz[a] is None else round(mpos[i] - wz[a], 3) for i, a in enumerate("XYZ")]
        box = svc.box
        return {"t": time.time(), "state": st, "mpos": mpos, "wpos": wpos,
                "work_zero": None if all(v is None for v in wz.values())
                else {a.lower(): wz[a] for a in "XYZ"},
                "homed": box is not None, "connected": svc.st.connected,
                "box": None if box is None else {a.lower(): list(box[a]) for a in "XYZ"},
                "feed_override": self.jobs._ovr(), "feed_override_max": self.jobs.max_override()
                if self.jobs.running() else MAX_FEED_OVR,
                "limits": self.limits(), "busy": busy, "motion": self._motion(busy),
                "last_motion": self.last_motion, "tripped": svc.wd.tripped if svc.wd else None,
                "alarm": link.alarm if link is not None else None,
                "status_age_s": None if s is None else round(time.time() - s.t, 3),
                "dial": self._dial(), "gauge": self._gauge(), "probe_why": probe_why(),
                "zero_kept": self._zero_kept, **self._sim_physical(), **self._jog_bounds()}

    def _sim_physical(self) -> dict:
        """On the simulator only: where the carriage really is (controllers/firmsim.py physical()),
        which the page draws. A real machine never sends it, so it is always drawn from MPos; and
        nothing but the drawing uses it (readout, limits, jog room and safety stay on MPos)."""
        bench = getattr(self.app, "sim_bench", None)
        g = getattr(bench, "grbl", None) if bench is not None else None
        if g is None or not hasattr(g, "physical") or not self.svc.st.connected:
            return {}
        try:
            return {"sim_physical": [round(v, 3) for v in g.physical()]}
        except Exception:  # noqa: BLE001 - a drawing aid: the page falls back to MPos
            return {}

    def _jog_bounds(self) -> dict:
        """Room left per axis (to the homed box / keep-out zones / excursion cap) and the hold-jog
        in progress, for the jog pad; the same numbers the server stops at."""
        st = self.svc.status()
        room = st.get("jog_room")
        return {"jog_room": None if room is None else {a.lower(): [round(v, 3) for v in room[a]] for a in "XYZ"},
                "hold_jog": st.get("hold_jog")}

    def _motion(self, busy: str | None) -> dict | None:
        p = self.jobs.prog
        if self.jobs.running() and p:
            at = self._executing(p.get("n", 0))
            m = {"kind": p.get("kind", "job"), "mode": p.get("mode"), "line": p.get("n", 0), "of": p.get("N"),
                 "at": at, "at_src": self.jobs.run_srcs[at] if 0 < at < len(self.jobs.run_srcs) else None,
                 "plan_id": p.get("plan_id"), "state": p.get("state"), "src": p.get("src"),
                 "pause": p.get("pause"), "est_s": round(p.get("est_s", 0.0), 1),
                 "elapsed_s": round(time.time() - p["t0"], 1)}
            return m
        if p and p.get("state") in ("done", "stopped"):
            self.last_motion = {"kind": p.get("kind", "job"), "plan_id": p.get("plan_id"),
                                "state": p["state"], "error": p.get("error"), "line": p.get("n"), "of": p.get("N")}
        if busy and (busy.startswith("jog") or busy.startswith("hold-jog")):
            return {"kind": "jog", "line": 0, "of": 0, "plan_id": None}
        return None

    def _executing(self, sent: int) -> int:
        """Index (1-based, into the run's move lines) of the line the machine is on now, from
        MPos: the first line from the last one found whose segment box holds MPos. `line` counts
        lines SENT, which run up to ~15 ahead of the machine (Grbl's planner)."""
        tg, link = self.jobs.run_targets, self.svc.link
        s = link.status if link is not None else None
        if not tg or s is None:
            return 0
        if self._at_run is not tg:
            self._at_run, self._at = tg, 1
        tol = 0.03
        for i in range(max(1, self._at), min(sent, len(tg) - 1) + 1):
            a, b = tg[i - 1], tg[i]
            if all(min(a[k], b[k]) - tol <= s.mpos[k] <= max(a[k], b[k]) + tol for k in range(3)):
                self._at = i
                break
        return self._at

    def _dial(self) -> dict | None:
        m = getattr(self.app, "meter", None)
        if m is None or m.geometry is None:
            return None
        try:
            d = self.app.dial_state()
        except Exception:  # a reader mid-update must not break the fast poll
            return None
        return {"um": d.get("um"), "locked": d.get("locked")}

    def _gauge(self) -> dict | None:
        g = getattr(self.app, "gauge", None)
        if g is None or g.n_at is None:
            return None
        s = g.latest()
        n = None if s is None or s.newton != s.newton else s.newton
        return {"newton": n}

    # ------------------------------------------------------------ positions
    def list_positions(self) -> list[dict]:
        return self.positions.list()

    def save_position(self, body: dict) -> dict:
        if self.svc.box is None:
            raise TwinError("saving a position needs the machine homed")
        mpos = body.get("mpos")
        if mpos is None:
            mpos = self._mpos_now()
        return self.positions.save(body.get("name"), mpos, body.get("setup"), body.get("note"))

    def delete_position(self, body: dict) -> None:
        self.positions.delete(body.get("name"))

    # ------------------------------------------------------------ planning
    def _rates(self):
        try:
            return self.svc.rates()
        except SafetyAbort as exc:
            raise TwinError(str(exc)) from exc

    def _mpos_now(self) -> tuple[float, float, float]:
        link = self.svc.link
        if link is None or link.status is None:
            raise TwinError("not connected")
        return tuple(link.status.mpos)

    def _publish(self, p: Planned) -> dict:
        pid = None
        if p.ok:
            pid = secrets.token_hex(6)
            with self._lock:
                now = time.time()
                self.plans = {k: v for k, v in self.plans.items() if now - v[1] < PLAN_TTL_S}
                if len(self.plans) >= MAX_PLANS:
                    oldest = min(self.plans, key=lambda k: self.plans[k][1])
                    self.plans.pop(oldest)
                self.plans[pid] = (p, now)
        out = {"plan_id": pid, "kind": p.kind, "name": p.name, "path": p.path(), "est_s": p.est_s(),
               "ok": p.ok, "why": list(p.why), "bbox": p.bbox(), "ttl_s": PLAN_TTL_S if pid else None}
        if p.step_of:
            out["step_of"] = list(p.step_of)
        out["clamp_warnings"] = self._clamp_warnings(out["path"]) if p.ok else []
        return out

    def _tool_r(self) -> float:
        dia = ((self.jobs.job.tool or {}).get("dia") if self.jobs.job is not None else None)
        return dia / 2 if dia else fixtures_mod.DEFAULT_TOOL_R

    def _clamp_warnings(self, path: list) -> list[dict]:
        """Warnings only (estimates): a planned path that passes over an estimated clamp."""
        try:
            return fixtures_mod.plan_warnings(path, self._tool_r(), self.fixtures.clamps(self.svc.work_zero.get("Z")))
        except Exception as exc:  # a vision failure must never block planning
            self.svc.note(f"clamp check skipped: {exc!r}")
            return []

    def fixtures_snapshot(self) -> dict:
        """GET /api/fixtures: stock at work zero, usable area, estimated clamps, warnings."""
        zero = dict(self.svc.work_zero)
        try:
            positions = self.positions.list()
        except PositionError:
            positions = []
        return fixtures_mod.snapshot(self.jobs.job, zero, positions, self.fixtures.clamps(zero.get("Z")))

    def plan_move(self, body: dict) -> dict:
        """One target ("target") or a sequence of steps ("steps"); both through Builder.done."""
        try:
            fn = plan_sequence if "steps" in body else plan_move
            return self._publish(fn(body, self._mpos_now(), self.svc.box, dict(self.svc.work_zero),
                                    self._rates()))
        except PlanError as exc:
            raise TwinError(str(exc)) from exc

    def plan_mdi(self, body: dict) -> dict:
        """POST /api/mdi/plan {line, modal}: one typed G-code line -> a plan (preview, then run by id
        like any planned move) or a refusal saying why (mdi.py). Never sent as typed."""
        import mdi
        try:
            modal = mdi.Modal.from_dict(body.get("modal"))
            seq, modal, note = mdi.parse(body.get("line"), modal)
        except mdi.MdiRefused as exc:
            raise TwinError(f"MDI: {exc}") from exc
        out = {"modal": modal.as_dict(), "note": note, "line": str(body.get("line")).strip()}
        if seq is None:
            return {**out, "plan": None}
        self.svc.note(f"MDI line planned: {out['line']}")
        try:
            plan = self._publish(plan_sequence(seq, self._mpos_now(), self.svc.box, dict(self.svc.work_zero),
                                               self._rates()))
        except PlanError as exc:
            raise TwinError(f"MDI: {exc}") from exc
        return {**out, "plan": plan}

    def plan_demo(self, body: dict) -> dict:
        demo_id = body.get("id")
        if not isinstance(demo_id, str):
            raise TwinError("id: a demo id from GET /api/demos")
        positions = self.positions.list() if demo_id in ("visit-positions", "trace-box") else []
        try:
            outline = None
            if demo_id == "trace-job" and self.jobs.job is not None:
                params = body.get("params") or {}
                margin = float(params.get("margin", 1.0)) if isinstance(params, dict) else 1.0
                if not 0 <= margin <= 20:
                    raise PlanError("margin: 0..20 mm")
                dia = (self.jobs.job.tool or {}).get("dia")
                outline = job_outline(self.jobs.job.segs, dia, dict(self.svc.work_zero), margin)
            elif demo_id == "trace-box":
                outline = (None, self.svc.work_zero.get("Z"))
            return self._publish(plan_demo(demo_id, body.get("params") or {}, self._mpos_now(),
                                           self.svc.box, positions, outline, self._rates()))
        except PlanError as exc:
            raise TwinError(str(exc)) from exc

    def run(self, body: dict) -> dict:
        pid = body.get("plan_id")
        with self._lock:
            got = self.plans.get(pid) if isinstance(pid, str) else None
        if got is None:
            raise TwinError("unknown or expired plan: plan again")
        p, made = got
        if time.time() - made > PLAN_TTL_S:
            self._drop(pid)
            raise TwinError(f"plan older than {PLAN_TTL_S:.0f} s: plan again")
        if self.svc.box is None:
            raise TwinError("planned moves need the machine homed")
        if self.app.ex.state.get("running"):
            raise Busy("a suite is running")
        now = self._mpos_now()
        if max(abs(a - b) for a, b in zip(now, p.start)) > PLAN_MOVED_MM:
            self._drop(pid)
            raise TwinError("machine moved since planning: plan again")
        out = self.jobs.start_generated(p.to_job_plan(), p.kind, pid, p.name)
        self._drop(pid)  # one run per plan
        self.last_motion = None
        return {"started": True, "plan_id": pid, "kind": p.kind, "N": out["N"], "est_s": round(out["est_s"], 1)}

    def _drop(self, pid: str) -> None:
        with self._lock:
            self.plans.pop(pid, None)

    def step(self, body: dict) -> None:
        axis = str(body.get("axis", "")).upper()
        if axis not in ("X", "Y", "Z"):
            raise TwinError("axis: X, Y or Z")
        dist = float(body["dist"])
        feed = float(body["feed"]) if body.get("feed") is not None else STEP_FEED[axis]
        if self.jobs.running():
            raise Busy("a job or move is running")
        self.svc.jog(axis, dist, feed)

    # ------------------------------------------------------------ motion controls (jobs, moves, demos)
    def hold(self) -> None:
        self.jobs.hold()

    def resume(self) -> None:
        self.jobs.resume()

    def abort(self, reason: str = "operator abort (motion)") -> None:
        """Always stops (feed hold + soft reset), running or not: the safe direction. reason names
        who asked (an agent's abort must not be logged as the operator's)."""
        if self.jobs.running():
            self.jobs.abort(reason)
        else:
            self.app.stop(reason)

    def feed(self, body: dict) -> dict:
        if not self.jobs.running():
            raise JobRefused("nothing running")
        if body.get("pct") is not None:
            want = int(round(float(body["pct"])))
            if not 10 <= want <= MAX_FEED_OVR:
                raise TwinError(f"pct: 10..{MAX_FEED_OVR}")
            d = want - 100
            sign = 1 if d > 0 else -1
            ops = ["100"] + [FEED_DELTA_OPS[10 * sign]] * (abs(d) // 10) + [FEED_DELTA_OPS[sign]] * (abs(d) % 10)
        elif body.get("delta") is not None:
            d = int(round(float(body["delta"])))
            if d == 0 or abs(d) > MAX_FEED_OVR - 10:
                raise TwinError(f"delta: -{MAX_FEED_OVR - 10}..{MAX_FEED_OVR - 10}, not 0")
            sign = 1 if d > 0 else -1
            ops = [FEED_DELTA_OPS[10 * sign]] * (abs(d) // 10) + [FEED_DELTA_OPS[sign]] * (abs(d) % 10)
            want = max(10, self.jobs.feed_req + d)
        else:
            raise TwinError("feed: give pct or delta")
        if (why := self.jobs.override_refusal(want)) is not None:  # all or nothing: refused before any byte
            raise TwinError(why)
        for op in ops:
            self.jobs.feed(op)
        return {"feed_req": self.jobs.feed_req}

    # ------------------------------------------------------------ speed limit
    def set_speed_limit(self, body: dict) -> dict:
        """{"xy": mm/min, "z": mm/min} = a session limit (either may be left out: that axis keeps
        the machine's own); {"clear": true} or neither = back to the machine's own limits."""
        if body.get("clear") is True or (body.get("xy") is None and body.get("z") is None):
            return self.svc.set_speed_limit(None, None)
        machine = self.svc.speed_status().get("machine")
        if machine is None:
            raise TwinError("the machine's own speed limits are not known yet: connect first")
        xy = body.get("xy") if body.get("xy") is not None else min(machine["X"], machine["Y"])
        z = body.get("z") if body.get("z") is not None else machine["Z"]
        return self.svc.set_speed_limit(xy, z)

    # ------------------------------------------------------------ work zero
    def set_work_zero(self, body: dict) -> dict:
        axes = str(body.get("axes", "")).upper()
        if axes not in ("XY", "Z", "XYZ"):
            raise TwinError("axes: 'xy', 'z' or 'xyz'")
        if self.app.ex.state.get("running") or self.jobs.running():
            raise Busy("something is running")
        if body.get("mpos") is None:
            z = self.svc.set_work_zero(axes)
        else:
            try:
                mp = check_mpos(body["mpos"])
            except PositionError as exc:
                raise TwinError(str(exc)) from exc
            z = self.svc.set_work_zero_at(axes, tuple(mp))
        self._remember_zero(z)
        return {a.lower(): z[a] for a in "XYZ"}

    def _remember_zero(self, z: dict) -> None:
        """Keep the last zero set on disk: a STOP or Abort resets the board and forgets it."""
        kept = self.last_work_zero() or {}
        new = {a: (z[a] if z.get(a) is not None else kept.get(a)) for a in "XYZ"}
        new["t"] = time.time()
        tmp = self.zero_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(new))
        tmp.replace(self.zero_file)
        self._zero_kept = True

    def last_work_zero(self) -> dict | None:
        try:
            d = json.loads(self.zero_file.read_text())
        except (OSError, ValueError):
            return None
        ok = isinstance(d, dict) and any(isinstance(d.get(a), (int, float)) for a in "XYZ")
        return d if ok else None

    def restore_work_zero(self, body: dict) -> dict:
        """Put the last zero back, on request only: homed again, and never while running."""
        axes = str(body.get("axes", "")).upper()
        if axes not in ("XY", "Z", "XYZ"):
            raise TwinError("axes: 'xy', 'z' or 'xyz'")
        if self.app.ex.state.get("running") or self.jobs.running():
            raise Busy("something is running")
        kept = self.last_work_zero()
        if kept is None or any(not isinstance(kept.get(a), (int, float)) for a in axes):
            raise TwinError(f"no saved work zero for {axes}")
        if self.svc.box is None:
            raise TwinError("restoring work zero needs the machine homed")
        mp = tuple(float(kept[a]) if a in axes else 0.0 for a in "XYZ")
        z = self.svc.set_work_zero_at(axes, mp)
        self.svc.note(f"work zero restored from {time.strftime('%H:%M:%S', time.localtime(kept['t']))} ({axes})")
        return {a.lower(): z[a] for a in "XYZ"}

    # ------------------------------------------------------------ job path
    def job_path(self, query: dict) -> dict:
        j = self.jobs.job
        zero = dict(self.svc.work_zero)
        if j is None:
            raise LookupError("no job loaded")
        if any(v is None for v in zero.values()):
            raise LookupError("work zero not set (XY and Z)")
        air = query.get("mode") == "air"
        rates = self.jobs._view_rates()
        key = (j.id, tuple(zero.values()), self.jobs.air_mm if air else None, rates)
        if self._path_cache and self._path_cache[0] == key:
            return self._path_cache[1]
        plan = translate(list(j.segs), zero, None, self.jobs.air_mm if air else None, [], rates=rates)
        moves = [s for s in plan.steps if s.kind == "move"]
        k = max(1, math.ceil(len(moves) / MAX_PATH_POINTS))
        keep = moves[::k]
        if keep[-1] is not moves[-1]:
            keep.append(moves[-1])
        out = {"id": j.id, "path": [list(s.target) for s in keep], "line_index_map": [s.src for s in keep],
               "feeds": [s.feed for s in keep],
               "decimated_every": k, "n_lines": len(moves), "air_mm": self.jobs.air_mm if air else None,
               "mode": "air" if air else "real", "bbox": {"lo": list(plan.lo), "hi": list(plan.hi)},
               "est_s": round(plan.est_s)}
        self._path_cache = (key, out)
        return out

    # ------------------------------------------------------------ static
    def static(self, rel: str) -> tuple[bytes, str]:
        root = self.static_dir.resolve()
        p = (root / (rel or "index.html")).resolve()
        if p.is_dir():
            p = p / "index.html"
        if (p != root and root not in p.parents) or p.suffix.lower() not in STATIC_TYPES or not p.is_file():
            raise FileNotFoundError(rel)
        return p.read_bytes(), STATIC_TYPES[p.suffix.lower()]


# ---------------------------------------------------------------- HTTP dispatch
def handle_get(twin: Twin, path: str, query: dict):
    """(code, obj) for a twin GET path, or None if not ours."""
    if path == "/api/machines":
        return 200, twin.machines()
    if path == "/api/twin/state":
        return 200, twin.state()
    if path == "/api/machine/model":
        try:
            return 200, twin.model()
        except (OSError, ValueError, KeyError) as exc:
            return 500, {"error": f"machine model: {exc}"}
    if path == "/api/positions":
        try:
            return 200, twin.list_positions()
        except PositionError as exc:
            return 500, {"error": str(exc)}
    if path == "/api/demos":
        return 200, [{k: d[k] for k in ("id", "name", "desc", "params")} for d in DEMOS]
    if path == "/api/fixtures":
        return 200, twin.fixtures_snapshot()
    if path == "/api/job/path":
        try:
            return 200, twin.job_path(query)
        except LookupError as exc:
            return 409, {"error": str(exc)}
        except SafetyAbort as exc:
            return 409, {"error": str(exc)}
    return None


POSTS = {
    "/api/positions/save": lambda t, b: t.save_position(b),
    "/api/positions/delete": lambda t, b: (t.delete_position(b), {"ok": True})[1],
    "/api/move/plan": lambda t, b: t.plan_move(b),
    "/api/demo/plan": lambda t, b: t.plan_demo(b),
    "/api/mdi/plan": lambda t, b: t.plan_mdi(b),
    "/api/move/run": lambda t, b: t.run(b),
    "/api/move/step": lambda t, b: (t.step(b), t.state())[1],
    "/api/motion/hold": lambda t, b: (t.hold(), t.state())[1],
    "/api/motion/resume": lambda t, b: (t.resume(), t.state())[1],
    "/api/motion/abort": lambda t, b: (t.abort(), t.state())[1],
    "/api/motion/feed": lambda t, b: t.feed(b),
    "/api/workzero/set": lambda t, b: {"work_zero": t.set_work_zero(b)},
    "/api/speed/limit": lambda t, b: t.set_speed_limit(b),
    "/api/workzero/restore": lambda t, b: {"work_zero": t.restore_work_zero(b)},
}
REFUSALS = (Refused, TwinError, PositionError, PlanError, SafetyAbort, Busy, KeyError, ValueError, TypeError)


def handle_post(twin: Twin, path: str, body: dict):
    fn = POSTS.get(path)
    if fn is None:
        return None
    if not isinstance(body, dict):
        return 400, {"error": "body: a JSON object"}
    try:
        return 200, fn(twin, body)
    except REFUSALS as exc:
        return 409, {"error": str(exc)}
