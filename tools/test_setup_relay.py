"""The setup assistant relay (agentapi/setup_relay.py): an agent reads and drives the person's open
setup page through the page's own runner verbs, and is refused, on the server, every step that moves
the machine, cuts, approves or records the person's word. A fake page (a thread speaking as the UI,
no agent header) stands in for tools/studio/js/ui/setup_relay.js. Simulated machine only."""
import threading
import time

import pytest

from agentapi import setup_relay as R
from agentapi.testing import AGENT, req, sim_app_server


def facts(cur=None, **kw):
    base = {"step": "p", "confirm": False, "attests": False, "human": False, "moves": False, "leads_to_motion": False}
    g = {"cur": {**base, **(cur or {})}, "next": {"to": "q", "moves": False, "approves": False},
         "later": None, "back": None, "retry": None, "goTo": {}}
    g.update(kw)
    return g


def snap(**kw):
    s = {"flow": "learn-lost-motion-y", "title": "Lost motion on Y", "step": "p", "heading": "Is the bed clear?",
         "line": "The machine moves next.", "status": "idle", "canContinue": True, "reason": "",
         "can": {"next": True}, "finished": False, "closed": False, "agent": facts()}
    s.update(kw)
    return s


# ------------------------------------------------------------ the rule (pure)
def test_bed_clear_path_clear_and_start_are_the_persons():
    for step in ("bed", "path", "start"):
        s = snap(step=step, agent=facts({"step": step, "confirm": True, "leads_to_motion": True}))
        assert "person" in R.refusal("next", None, s), step
    # Is the path clear? also records the person's path checks: the motion reason comes first
    s = snap(step="start", agent=facts({"step": "start", "confirm": True, "attests": True, "leads_to_motion": True}))
    assert R.refusal("next", None, s) == R.WHY["confirm"]
    # Continue off: the page's own reason
    assert R.refusal("next", None, snap(reason="Type a number.", agent=facts(next=None))) == "Continue is off on this page: Type a number."
    # a confirm that leads nowhere that moves (Read settings: nothing moves) is the agent's to press
    s = snap(step="read", agent=facts({"step": "read", "confirm": True}))
    assert R.refusal("next", None, s) is None


def test_landing_on_motion_or_an_approval_is_refused():
    assert R.refusal("next", None, snap(agent=facts(next={"to": "ready", "moves": True, "approves": False}))) == R.WHY["moves"]
    assert R.refusal("next", None, snap(agent=facts(next={"to": "run", "moves": False, "approves": True}))) == R.WHY["approves"]
    assert R.refusal("back", None, snap(agent=facts(back={"to": "move", "moves": True, "approves": False}))) == R.WHY["moves"]
    assert R.refusal("goTo", "home", snap(agent=facts(goTo={"home": {"to": "home", "moves": True, "approves": False}}))) == R.WHY["moves"]
    assert R.refusal("goTo", "units", snap(agent=facts(goTo={"units": {"to": "units", "moves": False, "approves": False}}))) is None
    assert "not possible" in R.refusal("goTo", "nowhere", snap())
    assert R.refusal("later", None, snap(agent=facts(later={"to": "finish", "moves": False, "approves": False}))) is None


def test_retry_attest_human_press_and_answer():
    assert R.refusal("retry", None, snap(agent=facts(retry={"to": "move", "moves": True, "approves": False}))) == R.WHY["moves"]
    assert R.refusal("retry", None, snap(agent=facts(retry={"to": "run", "moves": False, "approves": True}))) is None
    assert "nothing to try again" in R.refusal("retry", None, snap())
    assert R.refusal("next", None, snap(agent=facts({"attests": True}))) == R.WHY["attests"]
    s = snap(agent=facts({"human": "consent to share data is the person's own"}))
    assert R.refusal("next", None, s) == "consent to share data is the person's own"
    assert R.refusal("later", None, s) == "consent to share data is the person's own"
    assert R.refusal("answer", 0.02, snap()) == R.WHY["answer"]
    assert R.refusal("press", 0, snap(agent=facts({"moves": True}))) == R.WHY["press"]
    assert R.refusal("press", 0, snap(agent={})) == R.WHY["press"], "no facts: buttons count as moving"
    for v in ("choose", "toggle", "field", "cancel", "close", "help"):
        assert R.refusal(v, "x", snap(agent=facts({"confirm": True, "leads_to_motion": True, "moves": True}))) is None, v
    assert "no setup" in R.refusal("next", None, None)
    assert "no setup" in R.refusal("next", None, snap(closed=True))
    assert "unknown verb" in R.refusal("approve", None, snap())


# ------------------------------------------------------------ over HTTP, with a fake page
class FakePage:
    """The page: reports its snapshot, takes commands, runs the verb on a tiny 'runner'."""

    def __init__(self, port):
        self.port, self.ran, self.alive = port, [], True
        self.snap = snap(step="units", heading="Choose your units", body="choice", selected=None,
                         choices=[{"value": "mm", "title": "Millimetres"}, {"value": "in", "title": "Inches"}],
                         agent=facts({"step": "units"}))
        self.t = threading.Thread(target=self.loop, daemon=True)

    def report(self):
        assert req(self.port, "POST", "/api/setup/state", {"snapshot": self.snap, "open": True, "stamp": time.time()})[0] == 200

    def loop(self):
        while self.alive:
            code, out = req(self.port, "GET", "/api/setup/commands?wait=1")
            cmd = out.get("command") if code == 200 else None
            if not cmd:
                continue
            self.ran.append((cmd["verb"], cmd["arg"]))
            if cmd["verb"] == "choose":
                self.snap = {**self.snap, "selected": cmd["arg"]}
            elif cmd["verb"] == "next":
                self.snap = snap(step="bed", heading="Is the bed clear?",
                                 agent=facts({"step": "bed", "confirm": True, "leads_to_motion": True},
                                             next={"to": "ready", "moves": True, "approves": False}))
            req(self.port, "POST", "/api/setup/result", {"id": cmd["id"], "ok": True, "snapshot": self.snap,
                                                         "stamp": time.time()})


@pytest.fixture
def page(tmp_path):
    with sim_app_server(tmp_path) as (port, app):
        p = FakePage(port)
        p.report()
        p.t.start()
        time.sleep(0.2)   # the page is polling
        yield port, app, p
        p.alive = False
        p.t.join(3)


def test_agent_reads_chooses_goes_on_and_is_refused_at_bed_clear(page):
    port, app, p = page
    code, st = req(port, "GET", "/api/setup/status", agent=AGENT)
    assert code == 200 and st["open"] and st["step"] == "units" and st["title"] == "Choose your units"
    assert [o["value"] for o in st["options"]] == ["mm", "in"] and st["agent_may"]["choose"] is True
    code, out = req(port, "POST", "/api/setup/act", {"verb": "choose", "arg": "in"}, agent=AGENT)
    assert code == 200 and out["ok"] and out["status"]["selected"] == "in"
    code, out = req(port, "POST", "/api/setup/act", {"verb": "next"}, agent=AGENT)
    assert code == 200 and out["status"]["step"] == "bed"
    assert "person" in out["status"]["agent_may"]["next"]
    n = len(p.ran)
    code, out = req(port, "POST", "/api/setup/act", {"verb": "next"}, agent=AGENT)
    assert code == 403 and out["human_only"] and "bed clear" in out["error"]
    time.sleep(0.3)
    assert len(p.ran) == n, "a refused verb never reaches the page"
    assert p.ran == [("choose", "in"), ("next", None)]
    assert any("setup assistant" in line and "refused" in line for line in app.svc.st.log), "the refusal is logged"


def test_page_routes_are_the_pages_and_help_reaches_the_agent(page):
    port, _, p = page
    for path in ("/api/setup/state", "/api/setup/result", "/api/setup/help"):
        code, out = req(port, "POST", path, {"snapshot": {}}, agent=AGENT)
        assert code == 403 and out["human_only"], path
    code, out = req(port, "GET", "/api/setup/commands?wait=0", agent=AGENT)
    assert code == 403, "an agent cannot take the page's commands"
    got = {}
    th = threading.Thread(target=lambda: got.update(req(port, "GET", "/api/setup/help?since=0&wait=5", agent=AGENT)[1]))
    th.start()
    time.sleep(0.2)
    assert req(port, "POST", "/api/setup/help", {"snapshot": p.snap})[0] == 200
    th.join(6)
    assert got["requests"][0]["status"]["step"] == "units" and got["last"] == 1


def test_late_snapshot_is_dropped_and_closed_page_refuses(page):
    port, _, p = page
    old = time.time() - 60
    req(port, "POST", "/api/setup/state", {"snapshot": {**p.snap, "closed": True}, "open": False, "stamp": old})
    assert req(port, "GET", "/api/setup/status", agent=AGENT)[1]["open"] is True, "an older snapshot never wins"
    req(port, "POST", "/api/setup/state", {"snapshot": {**p.snap, "closed": True}, "open": False, "stamp": time.time()})
    code, out = req(port, "POST", "/api/setup/act", {"verb": "choose", "arg": "mm"}, agent=AGENT)
    assert code == 403 and "no setup" in out["error"]


def test_assistant_off_refuses_the_setup_tools(tmp_path):
    import json
    with sim_app_server(tmp_path) as (port, app):
        (tmp_path / "studio" / "settings.json").write_text(json.dumps({"assistant": {"enabled": False}}))
        code, out = req(port, "GET", "/api/setup/status", agent=AGENT)
        assert code == 403 and out.get("assistant") == "off"
        code, out = req(port, "POST", "/api/setup/act", {"verb": "next"}, agent=AGENT)
        assert code == 403 and out.get("assistant") == "off"


def test_measured_readings_are_the_persons() -> None:
    """A reading page (a Learn form field, a setup measurement) refuses an agent's typing or choosing."""
    from agentapi.setup_relay import refusal
    snap = {"step": "r-x", "agent": {"cur": {"step": "r-x", "measured": True}}}
    for verb in ("field", "choose", "toggle"):
        assert refusal(verb, "0.02", snap) and "instrument" in refusal(verb, "0.02", snap)
    assert refusal("cancel", None, snap) is None
    plain = {"step": "units", "agent": {"cur": {"step": "units"}}}
    assert refusal("field", "3", plain) is None
