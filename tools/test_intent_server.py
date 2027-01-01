"""Intent over HTTP on a simulated gserve: async tasks with progress (B4), emit without
re-solving and without overwriting (B4, C1), sim isolation of posts and profiles (C1), the
CAM document store (A3) and the tool library route (C8).

    uv run pytest -q -p no:cacheprovider test_intent_server.py
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentapi import simjobs
from agentapi.testing import AGENT, req, sim_app_server, wait_for
from intent import api, profile as P

JOB = json.loads((Path(__file__).parent / "intent" / "audit_default_job.json").read_text())
SMALL = {"name": "t", "stock": {"x": 100, "y": 80, "z": 3.01, "material": "6061"}, "tools": ["102"],
         "features": [{"id": "s", "kind": "slot", "geometry": {"a": [10, 10], "b": [40, 10]}, "depth": 1.0,
                       "intent": {"tolerance_mm": 0.1}}]}


@pytest.fixture
def server(tmp_path):
    with sim_app_server(tmp_path) as (port, app):
        machines = tmp_path / "sim-machines"
        P.save(P.seed_shapeoko_4xl(), machines)
        app.machines_root = machines
        app.cam_docs_root = tmp_path / "cam-docs"
        simjobs.setup(app, tmp_path / "jobs", tmp_path / "sim-jobs")
        yield port, app, tmp_path


def poll(port, tid, timeout=60.0):
    out = {}

    def done():
        nonlocal out
        out = req(port, "GET", f"/api/intent/tasks/{tid}", agent=AGENT)[1]
        return out["state"] != "running"
    assert wait_for(done, timeout)
    return out


def test_async_solve_reports_progress_and_result(server):
    port, app, _ = server
    code, t = req(port, "POST", "/api/intent/solve", {"job_spec": JOB, "async": True}, agent=AGENT)
    assert code == 202 and t["task"]
    seen = []
    assert wait_for(lambda: seen.append(req(port, "GET", f"/api/intent/tasks/{t['task']}")[1])
                    or seen[-1]["state"] != "running", 60)
    last = seen[-1]
    assert last["state"] == "done" and last["progress"] == 1.0 and last["result"]["ok"]
    assert last["result"]["plan_id"] and last["elapsed_s"] < 10
    assert all(0 <= s["progress"] <= 1 and "stage" in s and "eta_s" in s for s in seen)
    # sync still works
    code, plan = req(port, "POST", "/api/intent/solve", {"job_spec": SMALL}, agent=AGENT)
    assert code == 200 and plan["ok"]


def test_task_cancel_and_unknown(server):
    port, app, _ = server
    code, t = req(port, "POST", "/api/intent/solve", {"job_spec": JOB, "async": True})
    assert req(port, "POST", f"/api/intent/tasks/{t['task']}/cancel", {})[0] == 200
    out = poll(port, t["task"])
    assert out["state"] in ("cancelled", "done")  # done only if it finished before the flag was seen
    assert req(port, "GET", "/api/intent/tasks/nope")[0] == 404
    assert req(port, "POST", "/api/intent/solve", {"job_spec": {"stock": {}}, "async": True})[0] == 400


def test_emit_takes_the_solved_plan_without_resolving(server, monkeypatch):
    port, app, tmp = server
    plan = req(port, "POST", "/api/intent/solve", {"job_spec": SMALL})[1]
    from intent import solve as S

    def boom(*a, **k):
        raise AssertionError("emit re-solved")
    monkeypatch.setattr(S, "solve", boom)
    code, out = req(port, "POST", "/api/intent/emit", {"plan": plan, "name": "slot-a"}, agent=AGENT)
    assert code == 200, out
    assert out["sim"] and out["name"] == "slot-a" and not out["renamed"]
    assert out["dir"].startswith(str(tmp / "sim-jobs" / "sim-"))
    # one program per tool in the plan's cutting order, the same ids the runner lists (beginner N1)
    assert [p["id"] for p in out["programs"]] and sorted(p["id"] for p in out["programs"]) == out["job_ids"]
    assert [p["tool"] for p in out["programs"]] == [j["tool"] for j in plan["jobs"]]
    assert json.loads((Path(out["dir"]) / "programs.json").read_text())["order"] == [p["name"] for p in out["programs"]]
    # a tampered plan is refused (what was reviewed is what is written)
    bad = {**plan, "choices": {"s": None}}
    code, out = req(port, "POST", "/api/intent/emit", {"plan": bad, "name": "slot-b"})
    assert code == 400 and "changed after solving" in out["error"]
    code, out = req(port, "POST", "/api/intent/emit", {"plan": {**plan, "plan_id": "x"}, "name": "slot-b"})
    assert code == 400
    assert not (Path(out.get("dir", tmp / "none"))).exists()


def test_emit_never_overwrites_and_runner_lists_real_and_sim(server):
    port, app, tmp = server
    plan = req(port, "POST", "/api/intent/solve", {"job_spec": SMALL})[1]
    names = [req(port, "POST", "/api/intent/emit", {"plan": plan, "name": "part"})[1]["name"] for _ in range(3)]
    assert names == ["part", "part-2", "part-3"]
    out = req(port, "POST", "/api/intent/emit", {"plan": plan, "name": "part", "overwrite": True})[1]
    assert out["name"] == "part"
    ids = {j["id"] for j in req(port, "GET", "/api/jobs")[1]}
    assert "2026-12-18/tiny" in ids                     # the real repo's job, read-only through a link
    assert any(i.startswith("sim-") and "/part-3/" in i for i in ids)
    assert not any(p.name.startswith("sim-") for p in (tmp / "jobs").iterdir())   # nothing written to real jobs
    jid = next(i for i in ids if "/part-2/" in i)
    code, _ = req(port, "POST", "/api/job/load", {"id": jid})
    assert code == 200


def test_post_dir_rules(tmp_path):
    class J:
        root = tmp_path

    class A:
        jobs = J()
    (tmp_path / "2026-12-20" / "x").mkdir(parents=True)
    import datetime as dt
    day = dt.date(2026, 12, 20)
    assert simjobs.post_dir(A, "x", today=day).name == "x-2"
    assert simjobs.post_dir(A, "x", True, today=day).name == "x"
    with pytest.raises(ValueError):
        simjobs.post_dir(A, "../x", today=day)


def test_intent_reads_the_sim_machines_root(server):
    port, app, tmp = server
    prof = P.load("shapeoko-4xl", app.machines_root)
    P.save(prof.with_param("max_rate_x_mm_min", 777.0, "mm/min", "measured", 0, "sim learn", "2026-12-20"),
           app.machines_root)
    out = req(port, "GET", "/api/intent/profile")[1]
    assert out["params"]["max_rate_x_mm_min"]["value"] == 777.0
    # a plan solved before the sim profile moved is refused at post
    plan = api.solve(SMALL)  # against the repo profile
    code, out = req(port, "POST", "/api/intent/emit", {"plan": plan, "name": "stale"})
    assert code == 400 and "profile changed" in out["error"]


def test_cam_docs_crud(server):
    port, app, tmp = server
    doc = {"version": 1, "name": "Bracket", "setups": [{"id": "s1", "stock": {"x": 120, "y": 60, "z": 12},
                                                       "features": [{"id": "f1", "kind": "pocket"}]}]}
    assert req(port, "GET", "/api/cam/docs")[1] == {"docs": []}
    code, out = req(port, "PUT", "/api/cam/docs/bracket", {"doc": doc}, agent=AGENT)
    assert code == 200 and out["rev"] == 1
    code, out = req(port, "PUT", "/api/cam/docs/bracket", {"doc": doc, "base_rev": 1})
    assert code == 200 and out["rev"] == 2
    code, out = req(port, "PUT", "/api/cam/docs/bracket", {"doc": doc, "base_rev": 1})
    assert code == 409 and "rev 2" in out["error"]
    env = req(port, "GET", "/api/cam/docs/bracket")[1]
    assert env["doc"] == doc and env["schema"] == 1 and env["saved_by"] == "studio"
    lst = req(port, "GET", "/api/cam/docs")[1]["docs"]
    assert lst[0]["name"] == "bracket" and lst[0]["features"] == 1
    for bad, word in (({"version": 9, "setups": []}, "version"), ({"version": 1, "setups": "x"}, "setups"),
                      ({"version": 1, "setups": [{"stock": {}, "features": [{}]}]}, "id and a kind")):
        code, out = req(port, "PUT", "/api/cam/docs/bad", {"doc": bad})
        assert code == 400 and word in out["error"]
    assert req(port, "PUT", "/api/cam/docs/Bad..Name", {"doc": doc})[0] in (400, 404)
    assert req(port, "DELETE", "/api/cam/docs/bracket")[1] == {"deleted": "bracket"}
    assert req(port, "GET", "/api/cam/docs/bracket")[0] == 404
    assert (tmp / "cam-docs").is_dir()


def test_tools_route_is_the_library(server):
    port, app, _ = server
    tools = {t["key"]: t for t in req(port, "GET", "/api/tools")[1]["tools"]}
    assert tools["201"]["flutes"] == 3 and "3FL" in tools["201"]["label"]
    assert tools["301"]["kind"] == "vee" and "vcarve" in tools["301"]["plans"]
    assert tools["101"]["kind"] == "ball" and tools["101"]["plans"] == []
    assert req(port, "GET", "/api/tools/999")[0] == 404


def test_emit_by_plan_id_writes_the_kept_plan(server):
    """A carved sign's plan is over the body limit an assistant may send: it is written from the server's own copy."""
    port, app, tmp = server
    plan = req(port, "POST", "/api/intent/solve", {"job_spec": SMALL})[1]
    code, out = req(port, "POST", "/api/intent/emit", {"plan_id": plan["plan_id"], "name": "by-id"}, agent=AGENT)
    assert code == 200 and out["job_ids"]
    code, out = req(port, "POST", "/api/intent/emit", {"plan_id": "0" * 20, "name": "by-id"}, agent=AGENT)
    assert code == 400 and "solve the job again" in out["error"]


def test_a_plan_kept_before_they_were_packed_still_opens(tmp_path, monkeypatch):
    import json
    from intent import api
    monkeypatch.setattr(api, "plans_dir", lambda app: tmp_path)
    old, new = {"plan_id": "a" * 20, "x": 1}, {"plan_id": "b" * 20, "x": [0] * 5000}
    (tmp_path / f"{'a' * 20}.json").write_text(json.dumps(old))
    api.keep_plan(None, new)
    assert api.kept_plan(None, "a" * 20) == old and api.kept_plan(None, "b" * 20) == new
    assert sum(f.stat().st_size for f in tmp_path.glob("b*")) < 1000


def test_a_run_that_ends_while_it_is_read_is_not_done_and_running():
    from types import SimpleNamespace as NS
    from agentapi import waits
    st = {"running": True}
    def status():
        out = {"id": "j", "progress": {"state": "running" if st["running"] else "done"}}
        st["running"] = False          # it ends just after the status was read
        return out
    app = NS(job_status=status, jobs=NS(running=lambda: st["running"]), svc=NS(link=None))
    first, second = waits._job(app), waits._job(app)
    assert (first["done"], first["state"]) == (False, "running") and (second["done"], second["state"]) == (True, "done")


def test_thin_merges_tiny_steps_and_keeps_the_path():
    import math
    from cam import gcode
    R = 0.906
    ramp = [(R * math.cos(i * .025), R * math.sin(i * .025), -i * .0005, 600.0) for i in range(2000)]
    tail = [(5.0, 0.0, -1.0, 600.0), (5.0, 0.0, 3.0, 500.0), (5.05, 0.0, 3.0, 2000.0)]
    out = gcode.thin(ramp + tail)
    assert len(out) < len(ramp) / 4 and out[0] == ramp[0] and out[-3:] == tail
    assert set(out) <= set(ramp + tail)
    from shapely.geometry import LineString, Point
    import numpy as np
    pts = np.array([m[:3] for m in out])
    for p in ramp[::7]:
        a, b = pts[:-1], pts[1:]
        d = b - a
        t = np.clip(((np.array(p[:3]) - a) * d).sum(1) / np.maximum((d * d).sum(1), 1e-12), 0, 1)
        assert np.linalg.norm(a + t[:, None] * d - np.array(p[:3]), axis=1).min() <= gcode.THIN_TOL + 1e-6


def test_a_small_bored_plate_is_a_program_a_router_can_be_sent():
    from intent import api
    job = {"name": "cover", "machine": "shapeoko-4xl", "stock": {"x": 64, "y": 64, "z": 3, "material": "6061"}, "tools": ["112"],
           "features": [{"id": "h", "kind": "pocket", "depth": 0.5, "geometry": {"polygon": [
               [20 + 1.7 * __import__("math").cos(k * .0245437), 20 + 1.7 * __import__("math").sin(k * .0245437)] for k in range(256)]},
               "intent": {"tolerance_mm": 0.11}}]}
    seg = api.solve(job)["jobs"][0]["path"]
    import math
    short = sum(math.dist(a[:3], b[:3]) < 0.05 for a, b in zip(seg, seg[1:]))
    assert short < 0.15 * len(seg), (short, len(seg))
