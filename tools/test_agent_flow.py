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


def test_spec_refuses_what_only_the_page_translates(srv):
    port, _ = srv
    req(port, "POST", "/api/jobs/plate2/draft", {"draft": PLATE, "new": True}, agent=AGENT)
    env = req(port, "GET", "/api/cam/docs/plate2", agent=AGENT)[1]
    doc = env["doc"]
    doc["setups"][0]["keepouts"] = [{"x0": 0, "y0": 0, "x1": 5, "y1": 5}]
    put_doc(port, "plate2", doc)
    code, out = req(port, "GET", "/api/jobs/plate2/spec", agent=AGENT)
    assert code == 409 and "keep-out" in out["error"]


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
