"""studio_next_step (agentapi/flow.py), the consequences an approval and its dry run carry
(agentapi/consequences.py), the gated settings actions, and the job tools' server routes, against an
in-process simulated machine. No hardware."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from agentapi.testing import AGENT, req, sim_app_server, wait_for

PLATE = {"thickness": 6, "material": "6061", "outline": {"rect": [40, 30]},
         "holes": [{"x": 10, "y": 10, "dia": 6, "depth": 3}]}


@pytest.fixture
def srv(tmp_path):
    with sim_app_server(tmp_path) as (port, app):
        from studioapi import settings as S   # the person has added their machine: without one nothing is planned
        S.update(app, {"machines": [{"id": "shapeoko-4xl", "name": "Shapeoko", "connection": {"kind": "profile-only"}}]})
        yield port, app


def nxt(port, job=None):
    code, out = req(port, "GET", "/api/flow/next" + (f"?job={job}" if job else ""), agent=AGENT)
    assert code == 200, out
    return out


def dry(port, action, params=None):
    code, out = req(port, "POST", "/api/approvals/preview", {"action": action, "params": params or {}}, agent=AGENT)
    assert code == 200, out
    return out


def checks(out, level=None):
    return {r["check"] for r in out["risks"] if level is None or r["level"] == level}


def put_doc(port, name, doc):
    code, out = req(port, "PUT", f"/api/cam/docs/{name}", {"doc": doc}, agent=AGENT)
    assert code == 200, out
    return out


def test_no_job_points_at_an_import(srv):
    port, _ = srv
    out = nxt(port)
    assert out["step"] == "part" and out["next"]["tool"] == "studio_step_import"


def test_a_new_job_is_drafted_then_planned(srv):
    port, app = srv
    code, out = req(port, "POST", "/api/jobs/plate1/draft", {"draft": PLATE}, agent=AGENT)
    assert code == 404 and "new: true" in out["error"]
    code, out = req(port, "POST", "/api/jobs/plate1/draft", {"draft": PLATE, "new": True}, agent=AGENT)
    assert code == 200, out
    from studioapi import settings as S
    assert "plate1" in S.load(app)["open_jobs"]  # the person sees it as a tab
    out = nxt(port)
    assert out["job"] == "plate1" and out["step"] == "plan" and out["next"]["tool"] == "studio_plan_job"
    assert "Part is done" in out["done"]
    code, sp = req(port, "GET", "/api/jobs/plate1/spec?priority=accurate", agent=AGENT)
    assert code == 200, sp
    kinds = sorted(f["kind"] for f in sp["spec"]["features"])
    assert "bore" in kinds and all(f["intent"]["priority"] == "accuracy" for f in sp["spec"]["features"])
    assert sp["tools"], "the shop's tools for the material"


def test_spec_sends_keepouts_as_the_page_does(srv):
    port, _ = srv
    req(port, "POST", "/api/jobs/plate2/draft", {"draft": PLATE, "new": True}, agent=AGENT)
    env = req(port, "GET", "/api/cam/docs/plate2", agent=AGENT)[1]
    doc = env["doc"]
    doc["setups"][0]["keepouts"] = [{"x0": 0, "y0": 0, "x1": 5, "y1": 5}]
    put_doc(port, "plate2", doc)
    code, out = req(port, "GET", "/api/jobs/plate2/spec", agent=AGENT)
    assert code == 200, out
    assert all(f["intent"]["keep_out"] for f in out["spec"]["features"]), "the keep-out goes to the planner, as toJobSpec sends it"
    code, out = req(port, "GET", "/api/jobs/plate2/spec?setup=nope", agent=AGENT)
    assert code == 404, out


def _ready_doc(port, name="plate3", job_id="2026-12-18/tiny"):
    req(port, "POST", f"/api/jobs/{name}/draft", {"draft": PLATE, "new": True}, agent=AGENT)
    env = req(port, "GET", f"/api/cam/docs/{name}", agent=AGENT)[1]
    doc = env["doc"]
    doc["job"]["plan"] = {"alt": "balanced", "ok": True, "plan_id": "p-test", "time_s": 60}
    doc["job"]["stale"] = []  # as studio_plan_job leaves it
    doc["job"]["setup"] = {"job_id": job_id, "programs": [{"id": job_id}], "plan_id": "p-test", "items": {"post": True}}
    put_doc(port, name, doc)


def test_next_step_walks_the_machine_order(srv):
    port, app = srv
    _ready_doc(port)
    out = nxt(port, "plate3")
    assert out["step"] == "setup" and out["next"]["tool"] == "studio_connect"
    assert any("in the spindle" in p for p in out["person"]), "the physical setup pages are the person's"
    assert req(port, "POST", "/api/connect", {})[0] == 200
    out = nxt(port, "plate3")
    assert out["next"]["tool"] == "studio_request_motion" and out["next"]["args"]["action"] == "home"
    assert "homing" in {r["check"] for r in out["next"]["risks"]}
    assert req(port, "POST", "/api/home", {})[0] == 200
    out = nxt(port, "plate3")
    assert out["next"] == {**out["next"], "tool": "studio_load_job"} and out["next"]["args"]["job_id"] == "2026-12-18/tiny"
    assert req(port, "POST", "/api/job/load", {"id": "2026-12-18/tiny"})[0] == 200
    out = nxt(port, "plate3")
    assert out["next"]["tool"] == "studio_set_work_zero"
    assert req(port, "POST", "/api/workzero/set", {"axes": "xyz", "mpos": [-400.0, -150.0, -20.0]})[0] == 200
    out = nxt(port, "plate3")
    assert out["next"]["tool"] == "studio_request_motion" and out["next"]["args"]["params"] == {"mode": "air"}
    rc = checks({"risks": out["next"]["risks"]})
    assert {"spindle", "tool_length", "clamps"} <= rc, rc  # the setup does not record tool, zero or clamps
    # the server's gates are in /api/status for the page, and say the same
    st = req(port, "GET", "/api/status")[1]
    assert st["job"]["gates"]["air"]["code"] == "not_previewed" and st["job"]["gates"]["real"]["code"] == "no_air_cut"


def test_unhomed_motion_says_what_it_could_hit(srv):
    port, app = srv
    assert req(port, "POST", "/api/connect", {})[0] == 200
    from studioapi import settings as S
    mid = S.default_machine(app)
    code, out = req(port, "POST", f"/api/studio/machines/{mid}/keep-out",
                    {"name": "vise", "why": "the vise jaws", "x": [-300, -200], "y": [-200, -100], "z": None})
    assert code == 200, out
    out = dry(port, "jog", {"axis": "Z", "dist": -2})
    assert out["ok"] is False and "not homed" in out["refused"]
    homed = [r for r in out["risks"] if r["check"] == "homed"]
    assert homed and homed[0]["level"] == "stop" and "'vise' (the vise jaws)" in homed[0]["text"]
    assert req(port, "GET", "/api/approvals?status=pending", agent=AGENT)[1]["approvals"] == [], "a dry run stores no card"


def test_real_cut_needs_the_air_cut_and_cards_carry_risks(srv):
    port, app = srv
    from agentapi.testing import ready_machine
    ready_machine(port, app)
    out = dry(port, "job.run", {"mode": "real"})
    assert out["ok"] is False and "air cut first" in out["refused"]
    assert "gate_no_air_cut" in checks(out, "stop")
    code, card = req(port, "POST", "/api/approvals", {"action": "job.run", "params": {"mode": "air"}}, agent=AGENT)
    assert code == 201, card
    assert card["risks"] and {"spindle", "tool_length"} <= {r["check"] for r in card["risks"]}
    # the card's line is short; the full reason is what the assistant is told
    assert all(r.get("short") and len(r["short"]) <= 80 for r in card["risks"] if r["level"] != "info"), card["risks"]
    out = dry(port, "jog", {"axis": "Z", "dist": -5})
    # 5 mm down from MPos Z under the stock top at work Z0? only when it goes below; from where it stands now
    assert out["ok"] is True and out["title"].startswith("Jog Z")


def test_jog_below_the_stock_top_is_called_out(srv):
    port, app = srv
    from agentapi.testing import ready_machine
    ready_machine(port, app)
    z = app.svc.link.status.mpos[2]
    assert req(port, "POST", "/api/workzero/set", {"axes": "z", "mpos": [0, 0, z - 1.0]})[0] == 200
    out = dry(port, "jog", {"axis": "Z", "dist": -3})
    st = [r for r in out["risks"] if r["check"] == "stock_top"]
    assert st and "2.00 mm below the stock top" in st[0]["text"], out["risks"]


def test_settings_changes_go_through_an_approval(srv):
    port, app = srv
    from studioapi import settings as S
    mid = S.default_machine(app)
    code, out = req(port, "POST", f"/api/studio/machines/{mid}/keep-out", {"name": "x", "x": [-10, -5]}, agent=AGENT)
    assert code == 403, "the direct route stays the person's"
    out = dry(port, "keepout.set", {"name": "clamp", "why": "front clamp", "x": [-100, -50], "y": None, "z": None})
    assert out["ok"], out
    code, card = req(port, "POST", "/api/approvals", {"action": "keepout.set", "params": {
        "name": "clamp", "why": "front clamp", "x": [-100, -50]}}, agent=AGENT)
    assert code == 201, card
    assert req(port, "POST", f"/api/approvals/{card['id']}/approve", {}, agent=AGENT)[0] == 403, "agents never approve"
    code, done = req(port, "POST", f"/api/approvals/{card['id']}/approve", {})
    assert code == 200 and done["status"] == "executed", done
    zones = [z["name"] for z in S.machine_entry_rules(app, mid).get("keep_out", [])]
    assert "clamp" in zones
    out = dry(port, "keepout.remove", {"name": "clamp"})
    assert out["ok"] and any("front clamp" in r["text"] for r in out["risks"] if r["check"] == "keep_out")


def test_feed_change_needs_a_run(srv):
    port, _ = srv
    out = dry(port, "motion.feed", {"pct": 150})
    assert out["ok"] is False


@pytest.mark.skipif(shutil.which("node") is None, reason="node")
def test_blank_doc_is_the_pages_new_doc():
    from studioapi.draft import blank_doc
    js = Path(__file__).parent / "studio" / "js" / "ws" / "doc.js"
    src = f"import {{ newDoc }} from '{js.as_uri()}'; console.log(JSON.stringify(newDoc({{ title: 'T', machine: 'm1' }})));"
    r = subprocess.run(["node", "--input-type=module", "-e", src], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    page = json.loads(r.stdout)
    mine = blank_doc("T", "m1")
    for d in (page, mine):
        d["setups"][0].pop("id")
    page["setups"][0]["stock"]["material"] = mine["setups"][0]["stock"]["material"]  # the page's default material is a setting
    assert mine == page


def test_a_zero_that_puts_the_job_out_of_reach_is_called_out(srv):
    port, app = srv
    from agentapi.testing import ready_machine
    ready_machine(port, app)
    good = dry(port, "workzero.set", {"axes": "xyz", "mpos": [-400.0, -150.0, -20.0]})
    assert not {"zero_air_check", "zero_real_check"} & checks(good)
    bad = dry(port, "workzero.set", {"axes": "xyz", "mpos": [-2.0, -2.0, -2.0]})
    w = [r for r in bad["risks"] if r["check"] == "zero_air_check"]
    assert w and "outside the allowed region" in w[0]["text"], bad["risks"]


def test_after_the_air_cut_next_is_the_real_cut_and_the_page_record_is_counted(srv):
    port, app = srv
    from agentapi.testing import ready_machine
    _ready_doc(port, "plate4")
    ready_machine(port, app)
    code, card = req(port, "POST", "/api/approvals", {"action": "job.run", "params": {"mode": "air"}}, agent=AGENT)
    assert code == 201, card
    assert req(port, "POST", f"/api/approvals/{card['id']}/approve", {})[1]["status"] == "executed"
    assert wait_for(lambda: app.jobs.air_done(), 120)
    out = nxt(port, "plate4")
    assert out["recorded_on_open"]["cut"]["air_done"] == "now"
    assert out["steps"]["setup"] == "done" and out["steps"]["cut"] == "needs"
    assert out["next"]["args"] == {"action": "job.run", "params": {"mode": "real"}, "reason": "real cut after the air cut"}
    assert any("router on" in p.lower() for p in out["person"])
    assert dry(port, "job.run", {"mode": "real"})["ok"], "the air cut opens the real cut's gate"


# ---------------------------------------------------------------- every setup planned as the page plans it

def _page_specs(doc: dict) -> list[dict]:
    T = Path(__file__).parent / "studio" / "js" / "ws"
    src = (f"import {{ toJobSpec, normalizeDoc }} from '{(T / 'doc.js').as_uri()}';"
           f"import {{ viewDoc }} from '{(T / 'setups.js').as_uri()}';"
           "let s = ''; process.stdin.on('data', d => { s += d; }); process.stdin.on('end', () => {"
           " const doc = normalizeDoc(JSON.parse(s));"
           " console.log(JSON.stringify(doc.setups.map(x => toJobSpec(viewDoc(doc, x.id).setups[0], null, { tools: ['102', '201'] }).spec))); });")
    r = subprocess.run(["node", "--input-type=module", "-e", src], input=json.dumps(doc), capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def _rounded(x):
    return json.loads(json.dumps(x), parse_float=lambda v: round(float(v), 6))


@pytest.mark.skipif(shutil.which("node") is None, reason="node")
def test_every_setup_spec_is_the_pages_to_job_spec():
    """setupview.page_spec against the page's own toJobSpec on the soft-jaws job (the Haas locating block:
    parallels, soft jaws, stock left under the part, a face-off setup), plus keep-outs, a pinned choice and a
    feature with its own heights: the assistant's plan of any setup is the plan the Plan step makes."""
    from studioapi import setupview as SV
    doc = json.loads((Path(__file__).parent / "studio" / "test" / "data" / "fixture_doc.json").read_text())["doc"]
    s0 = doc["setups"][0]
    s0["keepouts"] = [{"x0": 1, "y0": 2, "x1": 6, "y1": 7}]
    s0["features"][0]["pins"] = {"tool": "201"}
    s0["features"][0]["heights"] = {"clearance": 9, "retract": None}
    s0["stock"]["bottom"] = 3.0
    page = _page_specs(doc)
    assert any((sp.get("stack") or {}).get("fixture") for sp in page), "the job has soft jaws"
    for s, want in zip(doc["setups"], page):
        mine, skipped = SV.page_spec(s, ["102", "201"], s.get("machine"))
        assert _rounded(mine) == _rounded(want), s["name"]


# ---------------------------------------------------------------- waiting, resuming after a STOP, the page's readers

LOW_ZERO = (-400.0, -150.0, -60.0)   # far enough below the Z travel limit for the resume margin (RESUME_EDGE_MM)


def _long_job(app, name: str = "long", n: int = 120) -> str:
    from agentapi.testing import job_text
    d = Path(app.jobs.root) / "2026-12-18" / name
    d.mkdir(parents=True)
    (d / "job.nc").write_text(job_text(n))
    (d / "dfm.txt").write_text(f"DFM: {name}: OK\n")
    (d / "job.json").write_text(json.dumps({"dfm_ok": True}))
    return f"2026-12-18/{name}"


def _approve(port, aid, **ticks):
    code, out = req(port, "POST", f"/api/approvals/{aid}/approve", {"by": "pytest person", **ticks})
    return code, out


def test_wait_answers_when_the_approval_and_the_run_end(srv):
    port, app = srv
    from agentapi.testing import ready_machine
    ready_machine(port, app)
    assert req(port, "GET", "/api/agent/wait?for=nope", agent=AGENT)[0] == 400
    assert req(port, "GET", "/api/agent/wait?for=approval", agent=AGENT)[0] == 400, "an approval needs its id"
    assert req(port, "GET", "/api/agent/wait?for=approval&id=zzz&timeout_s=0", agent=AGENT)[0] == 404
    code, card = req(port, "POST", "/api/approvals", {"action": "job.run", "params": {"mode": "air"}}, agent=AGENT)
    assert code == 201, card
    code, w = req(port, "GET", f"/api/agent/wait?for=approval&id={card['id']}&timeout_s=0.3", agent=AGENT)
    assert code == 200 and w["timed_out"] and w["state"] == "pending" and w["waited_s"] >= 0.25
    import threading
    threading.Timer(0.4, lambda: _approve(port, card["id"])).start()
    code, w = req(port, "GET", f"/api/agent/wait?for=approval&id={card['id']}&timeout_s=10", agent=AGENT)
    assert code == 200 and w["done"] and w["state"] == "executed" and not w["timed_out"], w
    code, w = req(port, "GET", "/api/agent/wait?for=job&timeout_s=30", agent=AGENT)
    assert code == 200 and w["done"] and w["state"] == "done", w


def _stopped_run(port, app, mode: str) -> dict:
    """A run of a long program stopped part way (the person presses STOP), re-armed: the stop card's offer."""
    jid = _long_job(app)
    assert req(port, "POST", "/api/job/load", {"id": jid})[0] == 200
    if mode == "real":
        code, card = req(port, "POST", "/api/approvals", {"action": "job.run", "params": {"mode": "air"}}, agent=AGENT)
        assert _approve(port, card["id"])[1]["status"] == "executed"
        assert wait_for(lambda: app.jobs.air_done(), 240)
    code, card = req(port, "POST", "/api/approvals", {"action": "job.run", "params": {"mode": mode}}, agent=AGENT)
    assert code == 201, card
    assert _approve(port, card["id"], confirm=True)[1]["status"] == "executed"
    assert wait_for(lambda: ((app.jobs.status().get("progress") or {}).get("n") or 0) > 30, 60)
    assert req(port, "POST", "/api/stop", {"source": "pytest"})[0] == 200
    assert wait_for(lambda: not app.jobs.running(), 20)
    assert req(port, "POST", "/api/rearm", {})[0] == 200
    offer = app.jobs.stop_offer()
    assert offer and offer["line"] and offer["mode"] == mode, offer
    return offer


def test_an_air_cut_stopped_part_way_resumes_in_place_through_the_card(srv):
    port, app = srv
    from agentapi.testing import ready_machine
    ready_machine(port, app, zero=LOW_ZERO)
    offer = _stopped_run(port, app, "air")
    out = nxt(port)
    assert out["stop"]["line"] == offer["line"]
    assert out["next"]["tool"] == "studio_request_motion" and out["next"]["args"]["action"] == "job.resume", out
    assert "reentry" in {r["check"] for r in out["next"]["risks"]}
    assert req(port, "POST", "/api/job/start", {"mode": "air", "from_line": offer["line"]}, agent=AGENT)[0] in (403, 409), \
        "an agent never starts it directly"
    d = dry(port, "job.resume")
    assert d["ok"], d
    assert f"line {offer['line']}" in d["title"] and any("Z up to the job's clear height" in x for x in d["summary"])
    code, card = req(port, "POST", "/api/approvals", {"action": "job.resume", "params": {}}, agent=AGENT)
    assert code == 201 and card["confirms"] == [], "an air resume needs no tick"
    code, done = _approve(port, card["id"])
    assert code == 200 and done["status"] == "executed", done
    assert done["result"]["from_line"] == offer["line"] and done["result"]["after_stop"] == offer["stop_id"]
    code, w = req(port, "GET", "/api/agent/wait?for=job&timeout_s=60", agent=AGENT)
    assert w["done"] or w.get("waiting"), w


def test_a_stop_near_the_travel_limit_asks_for_home_first(srv):
    port, app = srv
    from agentapi.testing import ready_machine
    ready_machine(port, app)   # work zero Z -20: the re-entry sits within 12.7 mm of the Z limit
    offer = _stopped_run(port, app, "air")
    assert offer["home_first"]
    out = nxt(port)
    assert out["next"]["args"]["action"] == "home" and "resuming in place is refused" in out["blocked_by"][0], out


def test_a_real_resume_needs_both_of_the_persons_ticks(srv):
    port, app = srv
    from agentapi.testing import ready_machine
    ready_machine(port, app, zero=LOW_ZERO)
    _stopped_run(port, app, "real")
    code, card = req(port, "POST", "/api/approvals", {"action": "job.resume", "params": {}}, agent=AGENT)
    assert code == 201, card
    assert [c["key"] for c in card["confirms"]] == ["confirm", "untouched"], "both ticks are on the card"
    assert {"reentry", "untouched", "spindle"} <= {r["check"] for r in card["risks"]}
    code, out = req(port, "POST", f"/api/approvals/{card['id']}/approve", {"confirm": True, "untouched": True}, agent=AGENT)
    assert code == 403, "only the person ticks"
    code, out = _approve(port, card["id"], confirm=True)
    assert code == 409 and "untouched: true" in out["error"], out
    code, out = _approve(port, card["id"], untouched=True)
    assert code == 409 and "confirm: true" in out["error"], out
    code, out = _approve(port, card["id"], confirm=True, untouched=True)
    assert code == 200 and out["status"] == "executed" and out["result"]["mode"] == "real", out
    app.jobs.abort("pytest")
    assert wait_for(lambda: not app.jobs.running() and not app.svc.st.busy, 30)


def test_drawings_are_read_by_the_open_page(srv):
    port, app = srv
    import base64
    import threading
    svg = base64.b64encode(b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect width="10" height="10"/></svg>').decode()
    body = {"name": "a.svg", "data_b64": svg, "thickness_mm": 6}
    code, out = req(port, "POST", "/api/page/import", body, agent=AGENT)
    assert code == 409 and "no OtterCNC window" in out["error"]
    assert req(port, "GET", "/api/page/work?wait=0", agent=AGENT)[0] == 403, "only the page takes work"
    assert req(port, "POST", "/api/page/result", {"id": "x", "ok": True}, agent=AGENT)[0] == 403
    for bad, why in (({**body, "thickness_mm": None}, "thickness_mm"), ({**body, "name": "a.stl"}, "leave it out"),
                     ({**body, "name": "a.step"}, "studio_step_import"), ({**body, "data_b64": "!!"}, "empty"),
                     ({**body, "units": "in"}, "only for an STL")):
        code, out = req(port, "POST", "/api/page/import", bad, agent=AGENT)
        assert code == 400 and why in out["error"], (bad, out)
    assert req(port, "GET", "/api/page/work?wait=0")[1]["work"] is None   # the page polls: it is open now
    seen = {}

    def page():   # the page's work loop (js/ui/page_work.js), answering what doWork would
        w = req(port, "GET", "/api/page/work?wait=10")[1]["work"]
        seen.update(w)
        req(port, "POST", "/api/page/result", {"id": w["id"], "ok": True, "result": {
            "format": "svg", "draft": {"thickness": w["thickness"], "outline": {"rect": [10, 10]}}, "notes": []}})
    t = threading.Thread(target=page)
    t.start()
    code, out = req(port, "POST", "/api/page/import", body, agent=AGENT)
    t.join(5)
    assert code == 200 and out["draft"] == {"thickness": 6.0, "outline": {"rect": [10, 10]}}, out
    assert seen["format"] == "svg" and seen["data_b64"] == svg

    def broken_page():
        w = req(port, "GET", "/api/page/work?wait=10")[1]["work"]
        req(port, "POST", "/api/page/result", {"id": w["id"], "ok": False, "error": "no closed outline in the drawing"})
    t = threading.Thread(target=broken_page)
    t.start()
    code, out = req(port, "POST", "/api/page/import", body, agent=AGENT)
    t.join(5)
    assert code == 422 and "no closed outline" in out["error"]


# ---------------------------------------------------------------- a Haas: plan, write and save each setup, never move it

@pytest.fixture
def haas_srv(tmp_path, monkeypatch):
    from controllers.haas_model import HaasMachine
    from controllers.haas_sim import HaasSim
    sim = HaasSim(HaasMachine(), mtc_port=0, mdc_port=0)
    with sim_app_server(tmp_path) as (port, app):
        app.machines_root = tmp_path / "machines"
        app.haas_sim = sim
        code, out = req(port, "POST", "/api/haas/add", {"host": "127.0.0.1", "mtc_port": sim.mtc_port, "mdc_port": sim.mdc_port})
        assert code == 200, out
        yield port, app, out["machine"], tmp_path
        from controllers import haas_api as HA
        for w in HA.watches(app).values():
            w.close()
    sim.close()


def test_a_haas_job_is_saved_setup_by_setup_through_the_card(haas_srv):
    port, app, mid, tmp = haas_srv
    from studioapi import setupview as SV
    code, out = req(port, "POST", "/api/jobs/hplate/draft", {"draft": PLATE, "new": True}, agent=AGENT)
    assert code == 200, out
    from agentapi.testing import job_text
    d = Path(app.jobs.root) / "2026-12-18" / "hplate" / "hplate-201"   # one folder per job, a program per tool in it
    d.mkdir(parents=True)
    (d / "job.nc").write_text(job_text(8))
    (d / "job.json").write_text(json.dumps({"tool": "201", "stock": {"material": "6061"}}))
    jid = "2026-12-18/hplate/hplate-201"
    env = req(port, "GET", "/api/cam/docs/hplate", agent=AGENT)[1]
    doc = env["doc"]
    doc["setups"][0]["machine"] = mid
    doc["job"]["plan"] = {"alt": "balanced", "ok": True, "plan_id": "p-test", "time_s": 60}
    doc["job"]["stale"] = []
    doc["job"]["setup"] = {"job_id": jid, "programs": [{"id": jid}], "plan_id": "p-test", "items": {"post": True}}
    put_doc(port, "hplate", doc)
    out = nxt(port, "hplate")
    assert out["haas"] == mid and out["next"]["tool"] == "studio_request_change", out
    args = out["next"]["args"]
    assert args["action"] == "haas.save" and args["params"]["job_id"] == jid and args["params"]["job"] == "hplate"
    assert "connect" not in json.dumps(out["next"]), "a Haas is never connected or moved by OtterCNC"
    usb = tmp / "usb"
    usb.mkdir()
    params = {**args["params"], "folder": str(usb), "rpm": {"201": 8000}}   # the Save page asks a speed it cannot read
    assert req(port, "POST", f"/api/haas/{mid}/save", {"job_id": jid, "folder": str(usb)}, agent=AGENT)[0] == 403, \
        "the direct save stays the person's"
    d = dry(port, "haas.save", params)
    assert d["ok"] and d["title"].startswith("Save O"), d
    code, card = req(port, "POST", "/api/approvals", {"action": "haas.save", "params": params}, agent=AGENT)
    assert code == 201, card
    code, done = _approve(port, card["id"])
    assert code == 200 and done["status"] == "executed", done
    name = done["result"]["filename"]
    assert (usb / name).exists() and done["result"].get("recorded") is None
    doc = req(port, "GET", "/api/cam/docs/hplate", agent=AGENT)[1]["doc"]
    assert SV.job_state(doc, None)["cut"]["saved"]["file"] == name
    out = nxt(port, "hplate")
    assert out["next"] is None and any(name in x for x in out["done"]), out
    # the control's tool table is the library for a Haas job, as the page asks for it
    code, sp = req(port, "GET", "/api/jobs/hplate/spec", agent=AGENT)
    assert code == 200 and all(t.startswith("T") for t in sp["tools"]), sp["tools"]


def test_an_imported_program_is_walked_to_its_cut(srv):
    """Real-Claude gate, 2026-12-30: with a G-code file loaded this said there was no job, and nothing could mark it checked."""
    port, app = srv
    text = "G21 G90\nG0 Z5\nG0 X0 Y0\nG1 Z-0.5 F600\nG1 X10 F1200\nG1 Y10\nG0 Z5\n"
    code, saved = req(port, "POST", "/api/studio/gcode", {"name": "square", "text": text}, agent=AGENT)
    assert code == 200, saved
    assert req(port, "POST", "/api/job/load", {"id": saved["id"]}, agent=AGENT)[0] == 200
    out = nxt(port)
    assert out["step"] == "cut" and out["next"]["tool"] == "studio_connect" and out["imported_program"] == saved["id"]
    app.svc.connect(); app.svc.unlock(); app.svc.home()
    assert nxt(port)["next"]["tool"] == "studio_set_work_zero"
    app.svc.work_zero = {"X": -40.0, "Y": -40.0, "Z": -20.0}
    out = nxt(port)
    assert out["next"]["args"]["params"] == {"mode": "air"}, out["summary"]
    app.jobs.start("air")
    wait_for(lambda: not app.jobs.running())
    out = nxt(port)
    assert "I checked this program" in out["summary"] and not out["next"]
    assert req(port, "POST", "/api/job/checked", {"by": "me"}, agent=AGENT)[0] == 403, "never the assistant's word"
    assert req(port, "POST", "/api/job/checked", {"by": "Sam"})[0] == 200
    out = nxt(port)
    assert out["next"]["args"]["params"]["mode"] == "real", out["summary"]
    assert nxt(port, "other")["step"] == "part", "a job asked for by name is still that job"


# ---- a job left on the machine that was in use before (build 41, first outside-the-gate session, 2026-12-31)
THROUGH = {"thickness": 3, "material": "6061", "outline": {"rect": [34, 34]}, "holes": [{"x": 17, "y": 17, "dia": 18, "depth": 3}]}


@pytest.fixture
def two(tmp_path):
    from learn import profile as P
    with sim_app_server(tmp_path) as (port, app):
        from studioapi import settings as S
        app.machines_root = tmp_path / "machines"
        for lib in ("haas-vf-2", "shapeoko-3"):
            code, out = req(port, "POST", "/api/studio/machines", {"from": "library", "key": lib, "name": lib})
            assert code == 200, out
        ids = [m["id"] for m in S.load(app)["machines"]]
        yield port, app, next(i for i in ids if "haas" in i), next(i for i in ids if "shapeoko" in i), S


def _doc_of(port, name):
    return req(port, "GET", f"/api/cam/docs/{name}", agent=AGENT)[1]["doc"]


def test_an_empty_job_takes_the_machine_in_use_when_its_part_arrives(two):
    from studioapi.draft import blank_doc
    port, app, haas, router, S = two
    put_doc(port, "job-1", blank_doc("Job 1", haas))
    S.update(app, {"active_machine": router})
    code, out = req(port, "POST", "/api/jobs/job-1/draft", {"draft": THROUGH}, agent=AGENT)
    assert code == 200, out
    d = _doc_of(port, "job-1")
    assert d["machine"] == router and {s["machine"] for s in d["setups"]} == {router}
    assert nxt(port, "job-1")["next"]["tool"] == "studio_plan_job"
    assert req(port, "POST", "/api/jobs/job-1/fixtures", {}, agent=AGENT)[1]["ask"] is None   # no vise on a router


def test_a_job_for_another_machine_is_named_before_anything_is_planned_and_can_move(two):
    port, app, haas, router, S = two
    S.update(app, {"active_machine": haas})
    assert req(port, "POST", "/api/jobs/j/draft", {"draft": THROUGH, "new": True}, agent=AGENT)[0] == 200
    fx = req(port, "POST", "/api/jobs/j/fixtures", {}, agent=AGENT)[1]
    assert fx["wrong_machine"] is None and set(fx["ask"]["meaning"]) == set(fx["ask"]["options"])
    assert "removes the 6.35 mm themselves" in fx["ask"]["meaning"]["mine"] and "No extra stock" in fx["ask"]["meaning"]["blank"]
    assert req(port, "POST", "/api/jobs/j/features", {"op": "outline", "hold": "vise"}, agent=AGENT)[0] == 200
    assert len(_doc_of(port, "j")["setups"]) == 2
    S.update(app, {"active_machine": router})
    out = nxt(port, "j")
    assert out["job_machine"] == haas and "wrong machine" in out["blocked_by"][0]
    assert out["next"]["tool"] == "studio_edit_feature" and out["next"]["args"]["op"] == "machine"
    assert req(port, "POST", "/api/jobs/j/fixtures", {}, agent=AGENT)[1]["wrong_machine"]["machine"] == router
    code, r = req(port, "POST", "/api/jobs/j/features", {"op": "machine"}, agent=AGENT)
    assert code == 200, r
    d = _doc_of(port, "j")
    s0 = d["setups"][0]
    assert d["machine"] == router and len(d["setups"]) == 1 and s0["stock"]["bottom"] == 0
    assert s0["stack"]["under"] == "auto" and "outline_hold" not in s0
    assert nxt(port, "j")["next"]["tool"] == "studio_plan_job"
    assert req(port, "GET", "/api/jobs/j/spec?priority=balanced", agent=AGENT)[0] == 200


def test_a_job_moves_only_to_a_machine_that_is_there(two):
    port, app, haas, router, S = two
    req(port, "POST", "/api/jobs/k/draft", {"draft": THROUGH, "new": True}, agent=AGENT)
    code, out = req(port, "POST", "/api/jobs/k/features", {"op": "machine", "machine": "nope"}, agent=AGENT)
    assert code == 400 and "nope" in out["error"]


def test_a_job_for_a_machine_since_removed_is_named_too(two):
    port, app, haas, router, S = two
    S.update(app, {"active_machine": haas})
    req(port, "POST", "/api/jobs/g/draft", {"draft": THROUGH, "new": True}, agent=AGENT)
    S.update(app, {"machines": [m for m in S.load(app)["machines"] if m["id"] == router], "active_machine": router})
    assert nxt(port, "g")["job_machine"] == haas
