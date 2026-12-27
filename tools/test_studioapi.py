"""Studio's own routes (studioapi): settings, the AI-assistant switch and token, discovery against
fakes (a pty that answers like Grbl; a pty held by a process named like Studio's port holder),
profile files, goal-ranked next tests, imported G-code, agent-drafted parts, the guide pane.
Never opens a real serial port: discovery runs on a --sim app (physical ports listed, not opened)
and probes only the ptys in STUDIO_DISCOVER_EXTRA.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time

import pytest

from agentapi.testing import req, sim_app_server
from studioapi import discover as D
from studioapi import draft as DR
from studioapi import settings as S


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_SETTINGS", str(tmp_path / "settings.json"))
    with sim_app_server(tmp_path) as (port, app):
        app.machines_root = tmp_path / "machines"
        import shutil
        from learn import profile as P
        shutil.copytree(P.MACHINES_ROOT, app.machines_root)
        yield port, app


def _agent(port, method, path, body=None, token=None):
    import urllib.request
    h = {"X-Studio-Agent": "test-agent", "Content-Type": "application/json"}
    if token:
        h["X-Studio-Token"] = token
    r = urllib.request.Request(f"http://localhost:{port}{path}", method=method, headers=h,
                               data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(r, timeout=10) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


# ---------------------------------------------------------------- settings + assistant gate
def test_settings_default_and_patch(server):
    port, _ = server
    code, s = req(port, "GET", "/api/studio/settings")
    assert code == 200 and s["first_run_done"] is False and s["assistant"]["enabled"] is False
    code, s = req(port, "POST", "/api/studio/settings", {"goals": ["aluminium", "signs"], "first_run_done": True})
    assert code == 200 and s["goals"] == ["aluminium", "signs"]
    code, e = req(port, "POST", "/api/studio/settings", {"goals": ["rockets"]})
    assert code == 400 and "rockets" in e["error"]
    code, e = req(port, "POST", "/api/studio/settings", {"bogus": 1})
    assert code == 400


def test_assistant_off_refuses_agents_then_token(server):
    port, _ = server
    code, e = _agent(port, "GET", "/api/agent")
    assert code == 403 and e["assistant"] == "off"
    code, s = req(port, "POST", "/api/studio/settings", {"assistant": {"enabled": True}})
    tok = s["assistant"]["token"]
    assert code == 200 and tok and len(tok) > 16
    code, e = _agent(port, "GET", "/api/agent")
    assert code == 401 and e["assistant"] == "token"
    code, _ = _agent(port, "GET", "/api/agent", token=tok)
    assert code == 200
    code, a = req(port, "GET", "/api/assistant")
    assert any(x["name"] == "test-agent" for x in a["agents"])
    # agents may not change settings or make tokens
    code, e = _agent(port, "POST", "/api/studio/settings", {"assistant": {"enabled": False}}, token=tok)
    assert code == 403
    code, a2 = req(port, "POST", "/api/assistant/token", {})
    assert a2["token"] != tok
    code, _ = _agent(port, "GET", "/api/agent", token=tok)
    assert code == 401


def test_settings_validation_unit():
    with pytest.raises(S.SettingsError):
        S.validate_patch({"machines": [{"id": "Bad Id", "connection": {"kind": "serial"}}]})
    with pytest.raises(S.SettingsError):
        S.validate_patch({"machines": [{"id": "a", "connection": {"kind": "teleport"}}]})
    ok = S.validate_patch({"machines": [{"id": "a", "name": "A", "connection": {"kind": "linuxcnc", "host": "h", "port_number": 7790}}]})
    assert ok["machines"][0]["connection"]["port_number"] == 7790


def test_units_setting_survives_and_is_checked():
    """Units: in used to live only in the page's storage, new at every browser launch."""
    assert S.DEFAULTS["units"] == "mm"
    assert S.validate_patch({"units": "in"}) == {"units": "in"}
    with pytest.raises(S.SettingsError, match="units"):
        S.validate_patch({"units": "furlong"})


def test_open_jobs_limit_says_what_is_wrong():
    """45 open tabs used to come back as "a list of short strings" (the names were fine)."""
    assert S.validate_patch({"open_jobs": [f"job-{i}" for i in range(S.MAX_OPEN_JOBS)]})
    with pytest.raises(S.SettingsError, match=r"at most 40 \(got 45\)"):
        S.validate_patch({"open_jobs": [f"job-{i}" for i in range(45)]})


# ---------------------------------------------------------------- discovery against fakes
class FakeGrbl:
    """A pty that answers "$I" like Grbl 1.1 and records everything written to it."""

    def __init__(self, reply=b"[VER:1.1f.20170801:]\r\n[OPT:V,15,128]\r\nok\r\n"):
        import pty
        self.master, slave = pty.openpty()
        self.path = os.ttyname(slave)
        os.close(slave)
        self.reply = reply
        self.got = b""
        self.alive = True
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        import select
        while self.alive:
            r, _, _ = select.select([self.master], [], [], 0.05)
            if not r:
                continue
            try:
                b = os.read(self.master, 1024)
            except OSError:
                return
            self.got += b
            if b"$I" in b:
                os.write(self.master, self.reply)

    def close(self):
        self.alive = False
        os.close(self.master)


def _only_extra(monkeypatch):
    """This test app is not a --sim server, so keep it off every physical port: list only the fakes."""
    real = D.list_serial
    monkeypatch.setattr(D, "list_serial", lambda: [p for p in real() if p.extra])


def test_parse_info_families():
    assert D.parse_info("Grbl 1.1f ['$' for help]\r\n[VER:1.1f.20170801:]\r\nok")["family"] == "grbl11"
    assert D.parse_info("GrblHAL 1.1f ['$' or '$HELP' for help]\r\n[VER:1.1f.20230610:]")["family"] == "grblhal"
    assert D.parse_info("[VER:3.7.8 FluidNC v3.7.8:]\r\nok")["family"] == "fluidnc"
    assert D.parse_info("hello")["family"] is None


@pytest.mark.skipif(sys.platform == "win32", reason="pty fakes are POSIX")
def test_discover_probes_fake_read_only(server, monkeypatch):
    port, _ = server
    fake = FakeGrbl()
    try:
        monkeypatch.setenv("STUDIO_DISCOVER_EXTRA", fake.path)
        _only_extra(monkeypatch)
        code, d = req(port, "GET", "/api/discover")
        assert code == 200
        row = next(r for r in d["serial"] if r["device"] == fake.path)
        assert row["status"] == "found" and row["family"] == "grbl11" and row["version"].startswith("1.1f")
        # read-only: only "$I" was sent (no reset, no homing, no motion word)
        assert fake.got.strip() == b"$I"
        assert all(r["status"] != "found" or r["device"] == fake.path for r in d["serial"])
    finally:
        fake.close()


@pytest.mark.skipif(not D.shutil.which("lsof"), reason="needs lsof to see who holds a port")
def test_discover_reports_port_held_by_studio(server, monkeypatch):
    port, _ = server
    fake = FakeGrbl()
    holder = subprocess.Popen([sys.executable, "-c",
                               f"import time; f = open({fake.path!r}, 'rb', buffering=0); time.sleep(30)", "portd.py"])
    try:
        time.sleep(0.6)
        monkeypatch.setenv("STUDIO_DISCOVER_EXTRA", fake.path)
        _only_extra(monkeypatch)
        code, d = req(port, "GET", "/api/discover")
        row = next(r for r in d["serial"] if r["device"] == fake.path)
        assert row["status"] == "in-use" and "Studio's port holder" in row["why"]
        assert fake.got == b""  # never opened, never written
    finally:
        holder.kill()
        holder.wait()
        fake.close()


def test_sim_server_never_opens_physical_ports(monkeypatch):
    opened = []
    monkeypatch.setattr(D, "list_serial", lambda: [D.Port("/dev/cu.usbmodemFAKE", "USB", True)])
    monkeypatch.setattr(D, "holders", lambda dev: [])
    monkeypatch.setattr(D, "probe_serial", lambda *a, **k: opened.append(a) or {"ok": True})
    rows = D.discover_serial(object(), sim=True)
    assert rows[0]["status"] == "not-probed" and opened == []


def test_bridge_probe_refuses_bad_host():
    assert D.probe_bridge("bad host!", 80)["ok"] is False
    assert D.probe_bridge("127.0.0.1", 1, timeout=0.3)["ok"] is False


# ---------------------------------------------------------------- machines, profile files, next tests
def test_add_this_server_machine_and_page(server):
    port, _ = server
    req(port, "POST", "/api/studio/settings", {"goals": ["aluminium"], "equipment": ["dial_indicator", "calipers"]})
    code, s = req(port, "POST", "/api/studio/machines", {"from": "this-server"})
    assert code == 200 and s["active_machine"] == s["added"]
    mid = s["added"]
    code, page = req(port, "GET", f"/api/studio/machines/{mid}/page")
    assert code == 200
    assert page["capabilities"]["params"] and all("age_days" in p for p in page["capabilities"]["params"])
    tests = page["next"]["tests"]
    assert tests and all("why" in t and "for_goals" in t for t in tests)
    unblocked = [t for t in tests if not t["blocked_by"] and not t["missing_equipment"]]
    assert unblocked == tests[:len(unblocked)]


def test_export_import_roundtrip_and_library(server):
    port, app = server
    _, s = req(port, "POST", "/api/studio/machines", {"from": "this-server"})
    code, f = req(port, "GET", f"/api/studio/machines/{s['added']}/export")
    assert code == 200 and f["format"] == "studio-machine-profile"
    code, s2 = req(port, "POST", "/api/studio/machines", {"from": "file", "file": f})
    # the same file again finds the machine instead of adding a copy (round 2, N6)
    assert code == 200 and s2["added"] == s["added"] and s2["already_here"] == [s["added"]]
    code, e = req(port, "POST", "/api/studio/machines", {"from": "file", "file": {"format": "nope"}})
    assert code == 400
    code, lib = req(port, "GET", "/api/studio/library")
    assert any(x["source"] == "template" for x in lib["profiles"])
    key = next(x["key"] for x in lib["profiles"] if x["key"] == "template-mill")
    code, s3 = req(port, "POST", "/api/studio/machines", {"from": "library", "key": key})
    assert code == 200 and len(s3["machines"]) == 2
    # hunt 2 (beginner P5): a preset reads "Started from the stock profile", not "imported"
    events = lambda mid: [((r.get("evidence") or {}).get("event")) for r in req(port, "GET", f"/api/studio/machines/{mid}/page")[1]["history"]]
    assert "example" in events(s3["added"]) and "imported" not in events(s3["added"])
    # a Haas VF preset gets the servo-VMC values a connected Haas gets, not the template's 2 N/um
    code, s4 = req(port, "POST", "/api/studio/machines", {"from": "library", "key": "haas-vf-2"})
    assert code == 200
    # a preset added without a name is called by its short name, as on the setup grid
    code, s5 = req(port, "POST", "/api/studio/machines", {"from": "library", "key": "shapeoko-4-xl"})
    assert code == 200 and next(m["name"] for m in s5["machines"] if m["id"] == s5["added"]) == "Shapeoko 4 XL"
    from learn import profile as LP
    params = LP.load_profile(s4["added"], app.machines_root)["params"]
    assert (params["stiffness_x_n_per_mm"]["value"], params["stiffness_y_n_per_mm"]["value"]) == (14800.0, 18400.0)
    assert "Rosjordet" in params["stiffness_x_n_per_mm"]["source"]
    # added once, each typical value is one history line: no second, unchanged copy that the page
    # words "Read 9 settings, no changes" on a Haas nobody has connected (build 29 review)
    same = [r["key"] for r in LP.read_history(s4["added"], app.machines_root)
            if r.get("key") and (r.get("before") or {}).get("value") == (r.get("after") or {}).get("value")]
    assert same == []
    # not connected, still a Haas: the page reads its family from the profile, and the Haas routes
    # (status, the Cut step's program) take it without polling an address it does not have
    st = req(port, "GET", "/api/studio/settings")[1]
    fam = {m["id"]: m.get("family") for m in st["machines"]}
    assert fam[s4["added"]] == "haas" and fam[s3["added"]] is None
    assert "family" not in next(m for m in st["machines"] if m["id"] == s3["added"])
    code, hs = req(port, "GET", f"/api/haas/{s4['added']}/status")
    assert code == 200 and hs["connected"] is False and hs["host"] == "" and hs["snapshot"] is None
    assert s4["added"] not in getattr(app, "_haas_watches", {})
    code, r = req(port, "POST", f"/api/haas/{s4['added']}/relearn", {})
    assert code >= 400 and "not connected" in r["error"] and "Press Connect" in r["error"]  # it is added already
    code, r = req(port, "GET", f"/api/haas/{s3['added']}/status")
    assert code >= 400  # a template mill is not a Haas


# ---------------------------------------------------------------- imported G-code
def test_gcode_import_dfm(server):
    port, _ = server
    code, r = req(port, "POST", "/api/studio/gcode", {"name": "Quick Test.nc", "text": "G21 G90\nG0 Z5\nG0 X1 Y1\nG1 Z-0.5 F100\nG1 X5 F300\nG0 Z5\n"})
    assert code == 200 and r["dfm_ok"] is False and r["id"]
    code, r2 = req(port, "POST", "/api/studio/gcode", {"name": "quick-test.nc", "text": "G21 G90\nG0 Z5\nG0 X1\n", "reviewed_by": "Jamie"})
    assert code == 200 and r2["dfm_ok"] is True and r2["id"] != r["id"]
    code, e = req(port, "POST", "/api/studio/gcode", {"name": "x", "text": ""})
    assert code == 409
    code, e = _agent(port, "POST", "/api/studio/gcode", {"name": "x", "text": "G0 Z5\nG0 X1\n", "reviewed_by": "bot"})
    assert code in (403,)  # assistant off -> 403 too; either way an agent cannot vouch


# ---------------------------------------------------------------- drafts + the guide pane
def _blank_doc():
    return {"version": 1, "name": "Bracket", "units": "mm", "machine": "shapeoko4xl",
            "setups": [{"id": "s1", "name": "Setup 1", "stock": {"x": 100, "y": 60, "z": 6, "material": "6061"},
                        "features": []}], "design": {"sketches": [], "regions": [], "history": []}}


def test_draft_unit():
    doc = DR.apply(_blank_doc(), {"thickness": 6, "outline": {"rect": [80, 40]},
                                  "holes": [{"x": 10, "y": 10, "dia": 5}], "text": [{"text": "HI", "x": 30, "y": 15, "height": 8}]})
    fs = doc["setups"][0]["features"]
    assert [f["kind"] for f in fs] == ["profile", "hole", "engrave"]
    assert fs[1]["matters"] == "fit" and doc["job"]["stale"]
    assert _blank_doc()["setups"][0]["features"] == []  # input untouched
    with pytest.raises(DR.DraftError):
        DR.build({"thickness": 6})
    with pytest.raises(DR.DraftError):
        DR.build({"thickness": -1, "holes": [{"x": 0, "y": 0, "dia": 3}]})


def test_agent_drafts_and_talks_in_guide(server):
    port, _ = server
    req(port, "POST", "/api/studio/settings", {"assistant": {"enabled": True, "require_token": False}})
    code, _ = req(port, "PUT", "/api/cam/docs/job-bracket", {"doc": _blank_doc()})
    assert code == 200
    code, r = _agent(port, "POST", "/api/jobs/job-bracket/draft",
                     {"draft": {"thickness": 6, "outline": {"rect": [80, 40]}, "holes": [{"x": 10, "y": 10, "dia": 5}]}})
    assert code == 200 and [f["kind"] for f in r["features"]] == ["profile", "hole"]
    code, q = _agent(port, "POST", "/api/guide/job-bracket/post",
                     {"text": "Which side faces up?", "kind": "question", "options": ["Holes up", "Flat up"]})
    assert code == 200
    code, mine = req(port, "POST", "/api/guide/job-bracket/post", {"text": "Holes up", "answer_to": q["id"]})
    assert code == 200 and mine["from"] == "user"
    # the person sees the agent's messages and its actions; the agent reads only the person's replies
    code, ui = req(port, "GET", "/api/guide/job-bracket")
    kinds = {(e["from"], e["kind"]) for e in ui["entries"]}
    assert ("agent", "question") in kinds and ("studio", "action") in kinds and ("user", "message") in kinds
    acts = [e["text"] for e in ui["entries"] if e["kind"] == "action"]
    assert acts and not any("/api/" in t or t.startswith(("GET ", "POST ", "PUT ")) for t in acts), acts  # words, never a route
    assert "Drafting the part" in acts and all(a != b for a, b in zip(acts, acts[1:])), acts  # a repeat is one line
    code, ag = _agent(port, "GET", f"/api/guide/job-bracket?since={q['id']}")
    assert [e["text"] for e in ag["entries"]] == ["Holes up"]
    code, e = req(port, "POST", "/api/guide/job-bracket/post", {"text": "x", "kind": "question"})
    assert code == 400  # only an assistant asks question cards
