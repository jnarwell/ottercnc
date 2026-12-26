"""The tester layer: intake, consent, the per-tester plan and the telemetry client (queue, collect,
batches, backoff, the "What we sent" log). Nothing here reaches the internet: the client posts to a
fake in-process function or a local HTTP server on 127.0.0.1."""
from __future__ import annotations

import json
import shutil
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from agentapi.testing import req, sim_app_server
from studioapi import telemetry as TM
from studioapi import tester as T
from studioapi import tester_plan as TP


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_SETTINGS", str(tmp_path / "studio" / "settings.json"))
    monkeypatch.setenv(TM.URL_ENV, "http://127.0.0.1:9/never")
    monkeypatch.setenv("OTTERCNC_BUILD", "public")  # releases ship TESTER_BUILD; tests start from public
    from learn import profile as P
    root = tmp_path / "machines"
    shutil.copytree(P.MACHINES_ROOT, root)
    return SimpleNamespace(machines_root=root, data_root=None)


def _add_machine(app, mid="shapeoko-4xl"):
    from studioapi import settings as S
    S.update(app, {"machines": [{"id": mid, "name": "Pat's machine at Acme", "connection": {"kind": "serial"}}]})


# ---------------------------------------------------------------- intake
def test_intake_validates_and_stores(app):
    out = T.update_intake(app, {"role": "machinist", "experience": "15+", "machine_type": "mill", "controller": "haas",
                                "probing": ["none", "probe"], "materials": ["aluminium", "steel"], "tolerance_mm": 0.01,
                                "problem": "  Tools wear and the bores drift.  "})
    assert out["probing"] == ["probe"] and out["problem"] == "Tools wear and the bores drift."
    assert T.load_intake(app)["role"] == "machinist" and T.answered(out) == 8
    for bad in ({"role": "pilot"}, {"tolerance_mm": 0}, {"tolerance_mm": True}, {"materials": ["unobtainium"]},
                {"shoe_size": 9}, {"problem": 4}):
        with pytest.raises(T.TesterError):
            T.update_intake(app, bad)
    assert len(T.update_intake(app, {"problem": "x" * 2000})["problem"]) == T.MAX_PROBLEM


def test_not_sure_yet_on_accuracy_is_kept(app):
    """"Not sure yet" used to live in the wizard's memory only and came back unanswered (beginner m2)."""
    out = T.update_intake(app, {"tolerance_mm": None, "tolerance_unsure": True})
    assert T.load_intake(app)["tolerance_unsure"] is True and out["tolerance_mm"] is None
    assert T.answered({"tolerance_unsure": False}) == 0 and T.answered({"tolerance_unsure": True}) == 1
    with pytest.raises(T.TesterError):
        T.update_intake(app, {"tolerance_unsure": "maybe"})


# ---------------------------------------------------------------- consent
def test_nothing_queued_or_sent_before_consent(app, monkeypatch):
    monkeypatch.setenv("OTTERCNC_BUILD", "tester")
    sh = T.load_sharing(app)
    assert sh["proposed"] is True and sh["on"] is True and sh["consent_at"] is None
    assert T.may_send(app) is False and T.install_id(app, create=False) is None
    T.update_intake(app, {"role": "hobbyist"})
    _add_machine(app)
    assert TM.usage(app, "app_open") == 0 and TM.collect(app) == 0
    assert TM.flush(app, post=lambda *_: pytest.fail("posted before consent")) == {"waiting": "sharing off"}
    assert TM.read_queue(app) == []


def test_public_build_proposes_off_and_switch_records_consent(app):
    assert T.load_sharing(app)["proposed"] is False
    s = T.set_sharing(app, True)
    assert s["on"] and s["consent_at"] and T.may_send(app)
    iid = T.install_id(app)
    assert 16 <= len(iid) <= 64 and T.install_id(app) == iid
    assert T.set_sharing(app, False)["on"] is False and not T.may_send(app)
    assert TM.usage(app, "tab", "machines") == 0
    with pytest.raises(T.TesterError):
        T.set_sharing(app, "yes")


# ---------------------------------------------------------------- collect
def _seed_history(app, mid="shapeoko-4xl"):
    d = app.machines_root / mid
    lines = [
        {"ts": "2026-12-20T10:00:00", "machine": mid, "key": "lost_motion_x_mm", "before": {"value": 0.1, "confidence": "default"},
         "after": {"value": 0.042, "unit": "mm", "confidence": "measured", "sigma": 0.003, "source": "/Users/pat/runs/1"},
         "evidence": {"test": "lost-motion-x", "session": "s1", "result": {"run_dir": "/Users/pat/runs/1"}}, "actor": "user"},
        {"ts": "2026-12-20T11:00:00", "machine": mid, "key": None, "before": None, "after": None, "actor": "studio",
         "evidence": {"event": "part-check", "job": "acme-bracket-rev-c", "title": "ACME bracket",
                      "features": [{"feature": "Customer bore A", "what": "bore", "nominal_mm": 12.0, "tolerance_mm": 0.02,
                                    "predicted_error_mm": 0.01, "measured_mm": 12.012, "error_mm": 0.012, "ok": True}]}},
    ]
    with open(d / "history.jsonl", "a") as f:
        for ln in lines:
            f.write(json.dumps(ln) + "\n")
    (d / "learn_state.json").write_text(json.dumps({"log": [{"id": "s1", "test_id": "lost-motion-x", "phase": "done",
                                                             "started": "2026-12-20T09:40:00", "ended": "2026-12-20T10:00:00"}],
                                                    "tests": {"scale-x": {"status": "failed", "session": "s2", "date": "2026-12-20",
                                                                          "error": "no dial in /Users/pat/x.mp4"}}}))


def test_collect_reads_profiles_history_sessions_once(app):
    T.set_sharing(app, True)
    _add_machine(app)
    T.update_intake(app, {"role": "machinist", "problem": "bores drift"})
    # history lines already in the file before collect are read too (the cursor starts at 0)
    _seed_history(app)
    n = TM.collect(app)
    q = TM.read_queue(app)
    kinds = [e["kind"] for e in q]
    assert n == len(q) and kinds.count("intake") == 1 and kinds.count("profile") == 1
    assert "calibration" in kinds and "outcome" in kinds and kinds.count("learn") >= 2
    prof = next(e for e in q if e["kind"] == "profile")
    assert "name" not in prof["profile"] and "id" not in prof["profile"] and prof["machine"].startswith("m-")
    assert prof["total"] > 0 and "params" in prof["profile"]
    blob = json.dumps(q)
    for secret in ("Pat's machine", "shapeoko-4xl", "/Users/pat", "acme-bracket", "ACME", "Customer bore", "12.012"):
        assert secret not in blob, secret
    cal = next(e for e in q if e["kind"] == "calibration" and e["session"] == "s1")
    assert cal["after"] == 0.042 and cal["test"] == "lost-motion-x" and cal["sigma"] == 0.003
    out = [e for e in q if e["kind"] == "outcome"][-1]
    assert out["features"][0] == {"what": "bore", "tolerance_mm": 0.02, "predicted_error_mm": 0.01, "error_mm": 0.012, "ok": True}
    failed = next(e for e in q if e["kind"] == "learn" and e["phase"] == "failed" and e["test"] == "scale-x")
    assert "~" in failed["error"] and "pat" not in failed["error"]
    assert TM.collect(app) == 0                      # nothing new: nothing queued twice
    pf = app.machines_root / "shapeoko-4xl" / "profile.json"
    p = json.loads(pf.read_text())
    pf.write_text(json.dumps({**p, "schema_version": 2}))
    assert TM.collect(app) == 1 and TM.read_queue(app)[-1]["schema_version"] == 2


def test_simulator_sends_no_profile_history_or_learn(app):
    """settings.md 9: on the simulator the machine is the bundled Shapeoko 4 XL profile (the
    owner's measurements): sharing must not send it as the tester's machine."""
    from agentapi import simjobs
    app.jobs_post_prefix = simjobs.SIM_PREFIX
    T.set_sharing(app, True)
    _add_machine(app)
    T.update_intake(app, {"role": "machinist", "problem": "bores drift"})
    _seed_history(app)
    TM.collect(app)
    kinds = [e["kind"] for e in TM.read_queue(app)]
    assert kinds == ["intake"], kinds


# ---------------------------------------------------------------- send
def test_flush_batches_logs_and_backs_off(app):
    T.set_sharing(app, True)
    for i in range(3):
        TM.usage(app, "tab", "control")
    calls = []
    assert TM.flush(app, post=lambda u, b: (_ for _ in ()).throw(OSError("no route")))["error"].startswith("offline")
    st = TM.sender_state(app)
    assert st["backoff_s"] == TM.BACKOFF_MIN_S and len(TM.read_queue(app)) == 3
    assert TM.flush(app, post=lambda *a: pytest.fail("posted during backoff")) == {"waiting": "backoff"}
    later = st["next_try"] + 1
    assert TM.flush(app, now=later, post=lambda u, b: (500, "down"))["retry_in_s"] == 2 * TM.BACKOFF_MIN_S
    r = TM.flush(app, now=later + 10_000, post=lambda u, b: (calls.append(b), (200, '{"ok":true}'))[1])
    assert r == {"sent": 3} and TM.read_queue(app) == []
    body = calls[0]
    assert body["v"] == 1 and body["install"] == T.install_id(app) and len(body["events"]) == 3
    log = TM.sent_log(app)
    assert log["batches"][0]["status"] == "sent" and log["batches"][0]["body"]["events"][0]["name"] == "tab"
    assert TM.sender_state(app)["backoff_s"] == 0
    TM.usage(app, "app_open")
    assert TM.flush(app, post=lambda u, b: (400, "bad kind"))["refused"] == 1 and TM.read_queue(app) == []
    assert TM.sent_log(app)["batches"][0]["status"] == "refused"


def test_batch_caps():
    evs = [{"id": str(i), "kind": "usage", "pad": "x" * 5000} for i in range(100)]
    b = TM.take_batch(evs)
    assert 0 < len(b) < 100 and sum(len(json.dumps(e)) for e in b) <= TM.MAX_BATCH_BYTES
    assert len(TM.take_batch([{"id": str(i), "kind": "usage"} for i in range(500)])) == TM.MAX_BATCH_EVENTS


def test_usage_names_checked(app):
    T.set_sharing(app, True)
    with pytest.raises(T.TesterError):
        TM.usage(app, "keystrokes")
    with pytest.raises(T.TesterError):
        TM.usage(app, "tab", "My Customer Job")


def test_flush_over_http_to_a_local_endpoint(app, monkeypatch):
    got = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            got.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"ok":true}')
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv(TM.URL_ENV, f"http://127.0.0.1:{srv.server_address[1]}/api/telemetry")
        T.set_sharing(app, True)
        TM.usage(app, "app_open")
        assert TM.flush(app) == {"sent": 1}
        assert got[0]["events"][0]["kind"] == "usage" and got[0]["app"]["build"] == "public"
    finally:
        srv.shutdown()


# ---------------------------------------------------------------- plan
ROUTER_TESTS = [
    {"id": "controller-settings", "title": "Read the controller's settings", "minutes": 1, "risk": "none", "cuts_metal": False,
     "blocked_by": [], "missing_equipment": [], "score": 1.0, "status": None, "equipment": ["computer"]},
    {"id": "travel-check", "title": "Measure the travel", "minutes": 6, "risk": "low", "cuts_metal": False,
     "blocked_by": ["controller-settings"], "missing_equipment": [], "score": 0.9, "status": None, "equipment": ["computer"]},
    {"id": "probe-repeatability", "title": "Probe repeatability", "minutes": 8, "risk": "low", "cuts_metal": False,
     "blocked_by": [], "missing_equipment": [], "score": 0.5, "status": None, "equipment": ["touch_plate"]},
    {"id": "chatter-map", "title": "Chatter map", "minutes": 35, "risk": "medium", "cuts_metal": True,
     "blocked_by": [], "missing_equipment": [], "score": 2.0, "status": None, "equipment": ["plate_6061"]},
    {"id": "lost-motion-x", "title": "Lost motion X", "minutes": 15, "risk": "low", "cuts_metal": False,
     "blocked_by": ["controller-settings"], "missing_equipment": [], "score": 0.4, "status": None, "equipment": ["dial_indicator"]},
]


def test_plan_router_hobbyist_reads_first_no_metal_no_probe():
    p = TP.build({"role": "hobbyist", "experience": "new", "probing": ["none"]}, {"kind": "router", "controller": "grbl", "connection": "serial"}, ROUTER_TESTS)
    ids = [s["id"] for s in p["steps"]]
    assert ids[0] == "learn:controller-settings" and ids.index("learn:controller-settings") < ids.index("learn:travel-check")
    assert "learn:chatter-map" not in ids and "learn:probe-repeatability" not in ids and ids[-1] == "job"
    assert p["steps"][0]["runs_machine"] is False and p["minutes"] == round(sum(s["minutes"] for s in p["steps"]))
    assert not p["haas"] and "Calibration points from each test" in p["want_back"]


def test_plan_machinist_with_probe_and_tight_tolerance():
    p = TP.build({"role": "machinist", "experience": "15+", "probing": ["probe"], "tolerance_mm": 0.01},
                 {"kind": "mill", "controller": "linuxcnc", "connection": "linuxcnc"}, ROUTER_TESTS)
    ids = [s["id"] for s in p["steps"]]
    assert "learn:probe-repeatability" in ids and len([i for i in ids if i.startswith("learn:")]) == TP.MAX_LEARN
    assert "learn:chatter-map" not in ids[:2]   # metal cutting comes after the reads


def test_plan_haas_connects_and_reads_first_nothing_runs_without_them():
    haas_tests = [{"id": "haas-control", "title": "Read the Haas control", "minutes": 1, "risk": "none", "cuts_metal": False,
                   "blocked_by": [], "missing_equipment": [], "score": 1, "status": None, "equipment": ["computer"]},
                  {"id": "haas-passive-load", "title": "Cutting force from spindle load", "minutes": 1, "risk": "none", "cuts_metal": False,
                   "blocked_by": ["haas-control"], "missing_equipment": [], "score": 1, "status": None, "equipment": ["computer"]}]
    p = TP.build({"role": "machinist", "controller": "haas", "machine_type": "mill"}, {"kind": "mill", "controller": "Haas NGC", "connection": None}, haas_tests)
    assert p["haas"] and p["steps"][0]["id"] == "connect" and p["steps"][0]["runs_machine"] is False
    # connecting reads the control: one step, not two, and what builds on that read still follows it
    assert [s["id"] for s in p["steps"]] == ["connect", "learn:haas-passive-load", "job"]
    assert p["steps"][-1]["title"].startswith("A program file you review") and p["steps"][-1]["note"] == "your normal prove-out"
    assert all(not s["runs_machine"] for s in p["steps"][:-1])
    assert p["want_back"][0].startswith("What the control reports")


# ---------------------------------------------------------------- routes
@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_SETTINGS", str(tmp_path / "s" / "settings.json"))
    monkeypatch.setenv(TM.URL_ENV, "off")
    with sim_app_server(tmp_path) as (port, a):
        from learn import profile as P
        a.machines_root = tmp_path / "machines"
        shutil.copytree(P.MACHINES_ROOT, a.machines_root)
        yield port, a


def test_sharing_off_drops_what_was_waiting(server):
    """settings.md 26: an event queued before Off stayed 'waiting' and went out at the next On."""
    port, a = server
    req(port, "POST", "/api/tester/sharing", {"on": True})
    assert req(port, "POST", "/api/tester/event", {"name": "settings_open"})[1] == {"queued": 1}
    req(port, "POST", "/api/tester/sharing", {"on": False})
    assert TM.read_queue(a) == []
    req(port, "POST", "/api/tester/sharing", {"on": True})
    assert TM.read_queue(a) == []


def test_routes_intake_sharing_plan_sent(server):
    port, a = server
    code, t = req(port, "GET", "/api/tester")
    assert code == 200 and t["sharing"]["consent_at"] is None and t["install_id"] is None
    assert t["notice_url"].endswith("/data.html")
    code, i = req(port, "POST", "/api/tester/intake", {"role": "machinist", "controller": "haas"})
    assert code == 200 and i["role"] == "machinist"
    assert req(port, "POST", "/api/tester/intake", {"role": "astronaut"})[0] == 400
    assert req(port, "POST", "/api/tester/event", {"name": "app_open"})[1] == {"queued": 0}
    code, s = req(port, "POST", "/api/tester/sharing", {"on": True})
    assert code == 200 and s["on"] and s["consent_at"]
    assert req(port, "POST", "/api/tester/event", {"name": "tab", "detail": "machines"})[1] == {"queued": 1}
    assert req(port, "POST", "/api/tester/event", {"name": "nope"})[0] == 400
    code, sent = req(port, "GET", "/api/tester/sent")
    assert code == 200 and sent["queued"] == 1 and sent["url"] is None and sent["batches"] == []
    code, _ = req(port, "POST", "/api/studio/machines", {"from": "this-server"})
    mid = req(port, "GET", "/api/studio/settings")[1]["machines"][0]["id"]
    code, plan = req(port, "GET", f"/api/tester/plan/{mid}")
    assert code == 200 and plan["steps"] and plan["next"] and plan["dismissed"] is False and plan["want_back"]
    assert req(port, "POST", f"/api/tester/plan/{mid}/dismiss", {"dismissed": True})[1]["dismissed"] is True
    assert req(port, "GET", f"/api/tester/plan/{mid}")[1]["dismissed"] is True
    assert req(port, "GET", "/api/tester/plan/no-such")[0] == 404


def test_agents_cannot_consent_or_answer(server):
    import urllib.error
    import urllib.request
    port, _ = server
    r = urllib.request.Request(f"http://localhost:{port}/api/tester/sharing", method="POST", data=b'{"on": true}',
                               headers={"X-Studio-Agent": "bot", "Content-Type": "application/json"})
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(r, timeout=5)
    assert e.value.code in (401, 403)


# ---------------------------------------------------------------- raw control captures
def _capture_source(app, mid="shapeoko-4xl", size=300_000):
    """A stand-in for the Haas capture source: one capture file in the machine folder."""
    import random
    d = app.machines_root / mid / "captures"
    d.mkdir(parents=True, exist_ok=True)
    rnd = random.Random(1)
    body = {"format": "haas-capture-1", "mtconnect": {"/current": "".join(rnd.choice("0123456789. <>/abc") for _ in range(size))},
            "note": "saved by /Users/pat/Studio"}
    (d / "c1.json").write_text(json.dumps(body))
    marked = []

    def pending(machine_dir):
        return [{"id": "c1", "path": machine_dir / "captures" / "c1.json", "source": "haas", "taken": "2026-12-21T10:00:00"}] \
            if (machine_dir / "captures" / "c1.json").exists() else []
    pending.mark_sent = lambda machine_dir, cid: marked.append(cid)
    TM._CAPTURE_SOURCES.clear()
    TM.register_capture_source(pending)
    return body, marked


def test_control_captures_gzip_in_parts_once_and_marked(app):
    import base64
    import gzip
    T.set_sharing(app, True)
    _add_machine(app)
    body, marked = _capture_source(app)
    try:
        TM.collect(app)
        caps = [e for e in TM.read_queue(app) if e["kind"] == "control_capture"]
        assert len(caps) > 1 and all(len(e["data"]) <= TM.CAPTURE_PART_BYTES for e in caps)
        assert [e["part"] for e in caps] == list(range(1, len(caps) + 1)) and {e["parts"] for e in caps} == {len(caps)}
        back = json.loads(gzip.decompress(base64.b64decode("".join(e["data"] for e in caps))))
        assert back["mtconnect"] == body["mtconnect"] and "/Users/pat" not in back["note"]
        assert marked == ["c1"] and caps[0]["source"] == "haas" and caps[0]["machine"].startswith("m-")
        n = len(TM.read_queue(app))
        TM.collect(app)
        assert len(TM.read_queue(app)) == n            # once per capture
    finally:
        TM._CAPTURE_SOURCES.clear()


def test_capture_too_big_is_skipped_and_a_broken_source_is_survived(app, monkeypatch):
    T.set_sharing(app, True)
    _add_machine(app)
    monkeypatch.setattr(TM, "CAPTURE_MAX_BYTES", 1000)
    _capture_source(app, size=5000)
    TM.register_capture_source(lambda d: 1 / 0)
    try:
        TM.collect(app)
        assert not [e for e in TM.read_queue(app) if e["kind"] == "control_capture"]
        assert [e for e in TM.read_queue(app) if e["kind"] == "profile"]
    finally:
        TM._CAPTURE_SOURCES.clear()


# ---------------------------------------------------------------- the client and the endpoint agree
def test_client_batches_pass_the_site_endpoint_schema(app, tmp_path):
    """A batch the app really builds (every kind) is accepted by website/functions/api/telemetry.js."""
    import subprocess
    from pathlib import Path
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not installed")
    T.set_sharing(app, True)
    _add_machine(app)
    T.update_intake(app, {"role": "machinist", "experience": "15+", "machine_type": "mill", "controller": "other",
                          "controller_other": "Okuma OSP", "probing": ["probe"], "materials": ["steel"],
                          "tolerance_mm": 0.01, "problem": "Bores drift"})
    _seed_history(app)
    TM.usage(app, "learn_start", "axis_error_map_x")
    _capture_source(app)
    TM.collect(app)
    bodies = []
    while TM.read_queue(app):
        assert TM.flush(app, post=lambda u, b: (bodies.append(b), (200, "{}"))[1]).get("sent")
    TM._CAPTURE_SOURCES.clear()
    assert {e["kind"] for b in bodies for e in b["events"]} == set(TM.KINDS)
    site = Path(__file__).resolve().parents[1] / "website" / "functions" / "api" / "telemetry.js"
    f = tmp_path / "bodies.json"
    f.write_text(json.dumps(bodies))
    js = (f"import {{ validate }} from {json.dumps(site.as_uri())};"
          f"import {{ readFileSync }} from 'node:fs';"
          f"const errs = JSON.parse(readFileSync({json.dumps(str(f))}, 'utf8')).map(b => validate(b).error).filter(Boolean);"
          "console.log(JSON.stringify(errs)); process.exit(errs.length ? 1 : 0);")
    r = subprocess.run([node, "--input-type=module", "-e", js], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr


def test_website_function_tests():
    """website/test (the telemetry endpoint and the /stats Testers query, on a fake D1)."""
    import subprocess
    from pathlib import Path
    node = shutil.which("node")
    tests = Path(__file__).resolve().parents[1] / "website" / "test"
    if node is None or not any(tests.glob("*.test.mjs")):
        pytest.skip("node or website tests not present")
    r = subprocess.run([node, "--test", *map(str, sorted(tests.glob("*.test.mjs")))], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]


# ---------------------------------------------------------------- the notice says what is sent
def _notice_lists():
    """(site sent, site never, app SENT, app KEPT): ottercnc.org/data.html and the app's own lists."""
    import html
    import re
    from pathlib import Path
    here = Path(__file__).resolve().parent
    page = (here.parent / "website" / "public" / "data.html").read_text()
    js = (here / "studio" / "js" / "views" / "firstrun_tester.js").read_text()

    def items(cls):
        block = re.search(rf'<ul class="{cls}">(.*?)</ul>', page, re.S).group(1)
        return [html.unescape(x).strip() for x in re.findall(r"<li>(.*?)</li>", block, re.S)]

    def arr(name):
        return re.findall(r"'((?:[^'\\]|\\.)*)'", re.search(rf"export const {name} = \[(.*?)\];", js, re.S).group(1))
    return items("ticks"), items("ticks no"), arr("SENT"), arr("KEPT")


def test_notice_matches_what_is_sent():
    """hunt 2: the site and the app listed "status replies from a networked control" as sent, but no
    capture source exists in this copy, so nothing of the kind leaves the computer."""
    sent, never, app_sent, app_kept = _notice_lists()
    assert never == app_kept, "the app's 'never sent' list is the site's"
    assert len(sent) == len(app_sent)
    if not TM.capture_sources():
        assert not any("control" in s.lower() for s in sent + app_sent)
    for kept in ("G-code", "Camera frames", "Audio", "Job names", "Part files and geometry"):
        assert kept in never


def test_every_tracked_name_is_accepted_by_the_app_and_the_site():
    """app.track('<name>') anywhere in the UI must be a usage name the server queues and the site
    accepts: an unknown name was a 400 on every first run (first_run_done, add_machine_step)."""
    import re
    from pathlib import Path
    from studioapi import telemetry
    here = Path(__file__).resolve().parent
    js = "".join(p.read_text() for p in (here / "studio" / "js").rglob("*.js"))
    sent = set(re.findall(r"app\.track\('([a-z_]+)'", js)) | set(re.findall(r"tracked\(app, [^,]+, '([a-z_]+)'\)", js))
    site = (here.parent / "website" / "functions" / "api" / "telemetry.js").read_text()
    site_names = set(re.findall(r'"([a-z_]+)"', re.search(r"const USAGE = new Set\(\[(.*?)\]\)", site).group(1)))
    assert sent, "found no app.track calls"
    assert sent <= set(telemetry.USAGE_NAMES), sent - set(telemetry.USAGE_NAMES)
    assert set(telemetry.USAGE_NAMES) == site_names


def test_plan_reading_the_settings_is_read_only():
    """The plan's candidates carry the catalogue's run kind, so reading the controller's settings is
    badged Read only, not At the machine (it was: candidates had no "run")."""
    from learn import catalog as CAT
    t = CAT.get("controller-settings")
    row = {"id": t.id, "title": t.title, "minutes": 1, "risk": t.risk, "moves": CAT.moves(t), "run": CAT.run_kind(t)}
    step = TP._learn_step(row)
    assert step["read_only"] is True and step["note"] == "read only" and step["runs_machine"] is False
    import inspect
    assert '"run": CAT.run_kind(t)' in inspect.getsource(TP.candidates)
