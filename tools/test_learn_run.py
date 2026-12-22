"""Learn wizard completion (audit 1, A1/C10): live observations, session/run through the executor
with real progress and auto-submit, retry after failure, agent refusals."""
import json
import re
import threading
import time
from types import SimpleNamespace

import pytest

from agentapi.tasks import TaskStore
from learn import api as A
from learn import observe as OB
from learn import programme as PG
from learn import run as RUN
from test_learn_programme import REV, _done, _to_setup_done, router  # noqa: F401 - fixture


class FakeMeter:
    def __init__(self, conf=1.7, locked=True):
        self.geometry = object() if locked else None
        self._conf = conf

    def latest(self):
        return SimpleNamespace(conf=self._conf)


class FakeEx:
    """Runs the suite like Executor.run_suite: state.test/step/steps, results, NN-KEY/summary.json."""

    def __init__(self, root, summaries, fail_key=None, step_s=0.01):
        self.root, self.summaries, self.fail_key, self.step_s = root, summaries, fail_key, step_s
        self.cal = SimpleNamespace(settle_s=0.3, n_frames=5)
        self.state = {"results": [], "test": None, "step": 0, "steps": 0, "running": False}
        self.stopped = threading.Event()
        self.seen = []

    def stop(self):
        self.stopped.set()

    def run_suite(self, name, tests):
        out = self.root / f"run-{name}"
        out.mkdir(parents=True, exist_ok=True)
        results = []
        self.state.update(results=[], running=True)
        for i, t in enumerate(tests):
            self.state.update(test=t.key, steps=len(t.steps), step=0)
            for k in range(1, len(t.steps) + 1):
                if self.stopped.is_set():
                    raise RuntimeError("stopped by operator")
                self.state["step"] = k
                time.sleep(self.step_s)
            d = out / f"{i + 1:02d}-{t.key}"
            d.mkdir()
            ok = t.key != self.fail_key
            (d / "summary.json").write_text(json.dumps(self.summaries.get(t.key, {})))
            results.append({"key": t.key, "ok": ok, "error": None if ok else "dial lost", "dir": str(d)})
            self.state["results"] = list(results)
            if not ok:
                break
        self.state["running"] = False
        return results


def fake_app(tmp_path, ex, sim=False, homed=True, peak=0.42):
    st = {"connected": True, "state": "Idle", "homed": homed, "alarm": None, "tripped": None,
          "mpos": [-400.0, -300.0, -20.0], "box": {"X": (-860, -1), "Y": (-609, -1), "Z": (-95, -1)} if homed else None,
          "work_zero": {"X": -500.0, "Y": -250.0, "Z": -60.0}}
    app = SimpleNamespace(svc=SimpleNamespace(status=lambda: dict(st)), meter=FakeMeter(), ex=ex,
                          gauge=SimpleNamespace(n_at=None), jobs=SimpleNamespace(running=lambda: False),
                          audio_status=lambda: {"available": True, "peak": peak, "clipping": False},
                          _suite_thread=None, prompt=None, machines_root=tmp_path)
    stops = []

    def stop():  # gserve.App.stop: the executor flag, the prompt released, feed hold + reset
        stops.append(time.monotonic())
        st["tripped"] = "operator STOP"
        ex.stop()
    app.stop, app.stops = stop, stops
    if sim:
        app.jobs_post_prefix = "sim-"
    return app, st


def _approved_lost_motion(root):
    _done(root, "r1", "controller-settings")
    _to_setup_done(root, "r1", "lost-motion-y")
    s = PG.step("r1", root=root)
    assert s["phase"] == "approval", s
    return PG.approve("r1", "Jamie", True, root)


def test_observations_cover_every_auto_check(router, tmp_path):
    app, st = fake_app(router, FakeEx(tmp_path, {}))
    obs = OB.observations(app, {"context": {"plate_thickness_mm": 3.01}})
    from learn import checks as C
    autos = {c.observe for c in C.ALL.values() if c.kind == "auto"} - {"gauge_readable"}  # gauge not locked
    assert autos <= set(obs), autos - set(obs)
    assert obs["homed"] and obs["state"] == "Idle" and obs["work_zero_set"] and obs["dial_conf"] == 1.7
    assert obs["setup_in_keep_out"] is False and obs["mic_peak"] == 0.42 and obs["plate_thickness_mm"] == 3.01
    st["keep_out"] = [{"name": "camera bench", "why": "", "x": None, "y": [-456.0, -319.2], "z": None}]
    st["mpos"] = [-400.0, -400.0, -20.0]  # inside the machine's (user-defined) zone
    assert OB.observations(app)["setup_in_keep_out"] is True
    app.svc.status = lambda: {"connected": True, "homed": False, "work_zero": {"X": None, "Y": None, "Z": None}}
    o = OB.observations(app)
    assert o["homed"] is False and "setup_in_keep_out" not in o and o["work_zero_set"] is False


def test_step_without_observations_uses_the_live_machine(router, tmp_path):
    app, _ = fake_app(router, FakeEx(tmp_path, {}))
    _done(router, "r1", "controller-settings")
    s = PG.start("r1", "lost-motion-y", router)
    for e in s["equipment"]:
        PG.confirm("r1", e, root=router)
    code, obj = A.handle(app, "POST", "/api/learn/r1/session/step", {}, {}, None)
    assert code == 200
    steps = obj["steps"]
    assert steps[0]["status"] == "pass" and steps[1]["status"] == "pass"  # Idle, homed: machine-checked
    code, obj = A.handle(app, "GET", "/api/learn/r1/observations", {}, None, "bot")
    assert code == 200 and obj["observations"]["homed"] is True


def test_agents_cannot_attest_physical_steps(router, tmp_path):
    app, _ = fake_app(router, FakeEx(tmp_path, {}))
    _done(router, "r1", "controller-settings")
    PG.start("r1", "lost-motion-y", router)
    for path, body in (("session/confirm", {"item": "dial_indicator", "by": "bot"}), ("equipment", {"owned": []}),
                       ("session/submit", {"result": {"summaries": REV}})):
        code, obj = A.handle(app, "POST", f"/api/learn/r1/{path}", {}, body, "bot")
        assert code == 403 and "person" in obj["error"], path
    assert A.handle(app, "POST", "/api/learn/r1/session/confirm", {}, {"item": "dial_indicator", "by": "Jamie"}, None)[0] == 200


def _wait(store, tid, s=10.0):
    t = store.wait(tid, s)
    assert t.state != "running"
    return t


def test_real_run_progress_eta_and_auto_submit(router, tmp_path):
    _approved_lost_motion(router)
    ex = FakeEx(tmp_path, REV, step_s=0.02)
    app, _ = fake_app(router, ex)
    store = TaskStore()
    with pytest.raises(RUN.RunRefused) as e:
        RUN.start(app, store, "r1", "real", router, "bot")
    assert e.value.code == 403
    t = RUN.start(app, store, "r1", "real", router, None)
    seen = []
    while t.state == "running":
        d = t.to_dict()
        seen.append((d["progress"], d["eta_s"], d["stage"]))
        time.sleep(0.02)
    assert t.state == "done", t.to_dict()
    ps = [p for p, _, _ in seen]
    assert ps == sorted(ps) and max(ps) > 0.3
    assert any(re.search(r"step \d+ of \d+", st) for _, _, st in seen)
    assert not any("M2-reversal" in st for _, _, st in seen)  # words, not suite keys (hunt2 learn polish 2)
    etas = [e for _, e, _ in seen if e is not None]
    assert etas and etas[0] <= t.meta["planned_s"] + 1 and etas[-1] < etas[0]
    s = t.result["session"]
    assert s["phase"] == "review" and s["proposals"][0]["key"] == "lost_motion_y_um"
    assert t.result["run"]["ok"] and s["last_run"]["mode"] == "real"


def test_failed_real_run_is_retryable(router, tmp_path):
    _approved_lost_motion(router)
    store = TaskStore()
    app, _ = fake_app(router, FakeEx(tmp_path, REV, fail_key="M2-reversal"))
    t = _wait(store, RUN.start(app, store, "r1", "real", router, None).id)
    s = t.result["session"]
    assert not t.result["ok"] and s["phase"] == "real_run" and s["retryable"] and "dial lost" in s["error"]
    app.ex = FakeEx(tmp_path / "again", REV)
    t = _wait(store, RUN.start(app, store, "r1", "real", router, None).id)
    assert t.result["session"]["phase"] == "review"


def test_sim_run_needs_a_sim_server_and_never_stands_in(router, tmp_path):
    _done(router, "r1", "controller-settings")
    _to_setup_done(router, "r1", "lost-motion-y")
    PG.step("r1", root=router)  # plan check -> approval
    store = TaskStore()
    app, _ = fake_app(router, FakeEx(tmp_path, REV))
    with pytest.raises(RUN.RunRefused, match="--sim"):
        RUN.start(app, store, "r1", "sim", router, "bot")
    app.jobs_post_prefix = "sim-"
    t = _wait(store, RUN.start(app, store, "r1", "sim", router, "bot").id)  # agents may run the sim
    s = t.result["session"]
    assert s["phase"] == "approval" and s["sim_run"]["ok"] and not s.get("approval")


def test_run_refusals(router, tmp_path):
    _approved_lost_motion(router)
    store = TaskStore()
    app, st = fake_app(router, FakeEx(tmp_path, REV), homed=False)
    with pytest.raises(RUN.RunRefused, match="not homed"):
        RUN.start(app, store, "r1", "real", router, None)
    app, st = fake_app(router, FakeEx(tmp_path, REV))
    app.meter.geometry = None
    with pytest.raises(RUN.RunRefused, match="dial not found"):
        RUN.start(app, store, "r1", "real", router, None)
    with pytest.raises(RUN.RunRefused, match="mode"):
        RUN.start(app, store, "r1", "fast", router, None)
    code, obj = A.handle(app, "POST", "/api/learn/r1/session/run", {}, {"mode": "real"}, "bot")
    assert code == 403


def test_cancel_stops_the_executor(router, tmp_path):
    _approved_lost_motion(router)
    store = TaskStore()
    ex = FakeEx(tmp_path, REV, step_s=0.2)
    app, _ = fake_app(router, ex)
    t = RUN.start(app, store, "r1", "real", router, None)
    time.sleep(0.3)
    store.cancel(t.id)
    t = _wait(store, t.id)
    assert t.state == "cancelled" and ex.stopped.is_set()
    assert len(app.stops) == 1  # a run that moves the machine is stopped the STOP way (hunt2 learn M1)
