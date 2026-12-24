"""The setup assistant relay: a person's open setup page (tools/studio/js/ui/setup.js) and an agent.

Every setup in OtterCNC (first run, add a machine, job setup, every Learn test) runs on one runner
in the page. The page reports its snapshot here on every change and takes the agent's commands
from here; it runs each command by calling the same runner verb its buttons call (app.setup.*).
Nothing here implements a step.

  page (the person's window, no agent header; agents are refused):
    POST /api/setup/state   {snapshot, open}        the runner's snapshot, pushed on every change
    GET  /api/setup/commands[?wait=s]               the next agent command (long poll)
    POST /api/setup/result  {id, ok, refused?, snapshot}
    POST /api/setup/help    {snapshot}              the person pressed Get help
  agent:
    GET  /api/setup/status                          where the person is, and what the agent may do
    POST /api/setup/act     {verb, arg?}            one runner verb; waits for the page to run it
    GET  /api/setup/help[?since=&wait=]             Get help presses, each with the page's snapshot

THE RULE (refusal(), below): an agent may read, choose, fill a field, go back, retry, skip, cancel,
close and ask for help. It may NOT make the step that moves the machine, cuts, approves or records
a person's word happen: the same line agentapi.routes and learn.api draw for direct routes (motion
needs a person's approval; session/approve, accept, reject, physical confirms and operator readings
are a person's). The page supplies the facts (which pages move, approve or record the person's
word, and where each verb lands, through the pages that go on by themselves); this module decides.
The page runs a command only while those facts are still the ones checked here.
"""
from __future__ import annotations

import itertools
import threading
import time
from collections import deque

VERBS = ("next", "back", "choose", "toggle", "field", "later", "retry", "cancel", "help", "goTo", "close",
         "press", "answer")
PAGE_GONE_S = 45.0       # no command poll from the page for this long: no OtterCNC window has it open
ACT_WAIT_S = 8.0         # how long an agent's act waits for the page to run it
MAX_WAIT_S = 30.0
MAX_HELP = 20
MAX_SNAPSHOT_BYTES = 400_000

ASK_PERSON = "the person presses it in OtterCNC"
WHY = {
    "moves": "this starts machine motion (homing, a move, the test run): only the person at the machine "
             "starts it, " + ASK_PERSON,
    "approves": "this approves the test run as the person: approvals are a person's, " + ASK_PERSON,
    "confirm": "this page is the person's confirmation at the machine before it moves or cuts (bed clear, "
               "path clear, clamped, tool in): an assistant cannot see the machine, " + ASK_PERSON,
    "attests": "this records what the person checked or measured at the machine: " + ASK_PERSON,
    "measured": "this is a reading the person takes off an instrument; an assistant must not type it: " + ASK_PERSON,
    "answer": "answers to a running test are the operator's readings at the machine: " + ASK_PERSON,
    "press": "these buttons move the machine: " + ASK_PERSON,
}


def _human_reason(h) -> str:
    return h if isinstance(h, str) and h else "this page records the person's own word: " + ASK_PERSON


def _landing(facts: dict | None, verb: str) -> str | None:
    """Refusal for landing somewhere (and on through the pages that go on by themselves)."""
    if not facts:
        return f"{verb} is not possible on this page now"
    if facts.get("moves"):
        return WHY["moves"]
    if facts.get("approves"):
        return WHY["approves"]
    return None


def refusal(verb: str, arg, snap: dict | None) -> str | None:
    """None when an agent may do `verb` on the page in `snap`, else the reason (shown to the agent).
    Pure: tested in test_setup_relay.py."""
    if verb not in VERBS:
        return f"unknown verb {verb!r}: one of {', '.join(VERBS)}"
    if not snap or snap.get("finished") or snap.get("closed") or not snap.get("step"):
        return "no setup is open in OtterCNC"
    g = snap.get("agent") or {}
    cur = g.get("cur") or {}
    if verb in ("choose", "toggle", "field") and cur.get("measured"):
        return WHY["measured"]           # a measured value comes off the person's instrument, never an assistant
    if verb in ("choose", "toggle", "field", "cancel", "close", "help"):
        return None                      # answers, stopping and asking never move anything by themselves
    if verb == "answer":
        return WHY["answer"]
    if verb == "press":
        return WHY["press"] if cur.get("moves", True) else None
    if verb == "next":
        if cur.get("human"):
            return _human_reason(cur["human"])
        if cur.get("confirm") and cur.get("leads_to_motion"):
            return WHY["confirm"]
        if cur.get("attests"):
            return WHY["attests"]
        if not g.get("next") and snap.get("reason"):
            return f"Continue is off on this page: {snap['reason']}"
        return _landing(g.get("next"), verb)
    if verb == "later":
        if cur.get("human"):
            return _human_reason(cur["human"])
        return _landing(g.get("later"), verb)
    if verb == "back":
        return _landing(g.get("back"), verb)
    if verb == "retry":
        f = g.get("retry")
        if not f:
            return "nothing to try again on this page"
        return WHY["moves"] if f.get("moves") else None   # the person started it; again is the same thing
    if verb == "goTo":
        return _landing((g.get("goTo") or {}).get(str(arg)), verb)
    return "not allowed"


def checked_facts(verb: str, arg, snap: dict) -> dict:
    """The part of the snapshot a decision on `verb` rests on: the page acts only while it is unchanged."""
    g = snap.get("agent") or {}
    f = {"cur": g.get("cur")}
    if verb in ("next", "later", "back", "retry"):
        f[verb] = g.get(verb)
    elif verb == "goTo":
        f["goTo"] = (g.get("goTo") or {}).get(str(arg))
    return f


def compact(snap: dict | None, age_s: float | None) -> dict:
    """What an agent reads: where the person is, what the page asks, what Continue needs."""
    if not snap:
        return {"open": False}
    out = {"open": not (snap.get("finished") or snap.get("closed")),
           "flow": snap.get("flow"), "flow_title": snap.get("title"), "step": snap.get("step"),
           "title": snap.get("heading"), "line": snap.get("line"), "page": snap.get("page"),
           "body": snap.get("body"), "action": snap.get("action"),
           "options": snap.get("choices"), "selected": snap.get("selected"),
           "field": snap.get("field"), "status": snap.get("status"), "message": snap.get("message"),
           "error": snap.get("error"), "field_error": snap.get("fieldError"), "reading": snap.get("reading"),
           "prompt": snap.get("prompt"), "can_continue": snap.get("canContinue"),
           "continue_needs": snap.get("reason") or None,
           "continue_label": snap.get("nextLabel"), "later_label": snap.get("laterLabel"),
           "can": snap.get("can"), "finished": snap.get("finished"), "closed": snap.get("closed")}
    if age_s is not None:
        out["age_s"] = round(age_s, 2)
    return out


class SetupRelay:
    def __init__(self) -> None:
        self._cv = threading.Condition()
        self.snap: dict | None = None
        self.at = 0.0
        self.stamp = 0.0      # the page's time for the snapshot held: an older one arriving late is dropped
        self.version = 0
        self.page_poll = 0.0
        self._cmds: deque = deque()
        self._results: dict[str, dict] = {}
        self._ids = itertools.count(1)
        self._help: list[dict] = []
        self._help_ids = itertools.count(1)

    # ------------------------------------------------------------ the page
    def _newer(self, stamp) -> bool:
        try:
            st = float(stamp)
        except (TypeError, ValueError):
            return True     # a client without stamps: the last one in wins
        if st < self.stamp:
            return False
        self.stamp = st
        return True

    def report(self, snap, is_open: bool = True, stamp=None) -> dict:
        if snap is not None and not isinstance(snap, dict):
            raise ValueError("snapshot: an object")
        with self._cv:
            if not self._newer(stamp):
                return {"version": self.version, "stale": True}
            self.snap = snap or None
            if self.snap is not None and not is_open:
                self.snap = {**self.snap, "closed": self.snap.get("closed") or not self.snap.get("finished")}
            self.at = time.time()
            self.version += 1
            self._cv.notify_all()
        return {"version": self.version}

    def take(self, wait: float) -> dict | None:
        end = time.monotonic() + min(max(wait, 0.0), MAX_WAIT_S)
        with self._cv:
            self.page_poll = time.time()
            while not self._cmds:
                left = end - time.monotonic()
                if left <= 0:
                    return None
                self._cv.wait(left)
                self.page_poll = time.time()
            return self._cmds.popleft()

    def result(self, cid: str, body: dict) -> None:
        with self._cv:
            self._results[str(cid)] = body
            snap = body.get("snapshot")
            if isinstance(snap, dict) and self._newer(body.get("stamp")):
                self.snap, self.at = snap, time.time()
                self.version += 1
            self._cv.notify_all()

    def add_help(self, snap: dict) -> dict:
        with self._cv:
            item = {"id": next(self._help_ids), "t": time.time(), "status": compact(snap, 0.0)}
            self._help.append(item)
            del self._help[:-MAX_HELP]
            self._cv.notify_all()
        return item

    # ------------------------------------------------------------ the agent
    def page_open(self) -> bool:
        return time.time() - self.page_poll < PAGE_GONE_S

    def status(self) -> dict:
        with self._cv:
            snap, at = self.snap, self.at
        out = compact(snap, time.time() - at if snap else None)
        out["window"] = self.page_open()
        if out.get("open"):
            out["agent_may"] = {v: (refusal(v, None, snap) or True) for v in
                                ("next", "back", "choose", "toggle", "field", "later", "retry", "cancel", "help",
                                 "close", "press", "answer")}
        return out

    def act(self, verb: str, arg, agent: str | None) -> tuple[int, dict]:
        with self._cv:
            snap = self.snap
        if not self.page_open():
            return 409, {"error": "no OtterCNC window is open to act in", "status": self.status()}
        why = refusal(verb, arg, snap)
        if why:
            return 403, {"error": why, "human_only": True, "verb": verb, "status": self.status()}
        cid = str(next(self._ids))
        cmd = {"id": cid, "verb": verb, "arg": arg, "by": agent or "agent",
               "checked": {"step": snap.get("step"), "facts": checked_facts(verb, arg, snap)}}
        end = time.monotonic() + ACT_WAIT_S
        with self._cv:
            self._cmds.append(cmd)
            self._cv.notify_all()
            while cid not in self._results:
                left = end - time.monotonic()
                if left <= 0:
                    try:
                        self._cmds.remove(cmd)   # never run late, on a page the agent no longer sees
                    except ValueError:
                        pass
                    break
                self._cv.wait(left)
            res = self._results.pop(cid, None)
        if res is None:
            return 504, {"error": "the OtterCNC window did not answer in time", "status": self.status()}
        if res.get("refused"):
            return 409, {"error": res["refused"], "status": self.status()}
        return 200, {"ok": bool(res.get("ok")), "verb": verb, "status": self.status()}

    def help_since(self, since: int, wait: float) -> dict:
        end = time.monotonic() + min(max(wait, 0.0), MAX_WAIT_S)
        with self._cv:
            while True:
                items = [x for x in self._help if x["id"] > since]
                left = end - time.monotonic()
                if items or left <= 0:
                    return {"requests": items, "last": self._help[-1]["id"] if self._help else 0}
                self._cv.wait(left)


# ---------------------------------------------------------------- HTTP (agentapi.routes calls these)
QUIET = {"choose", "toggle", "field", "help"}
PAGE_ONLY = "the setup page reports here; an assistant reads /api/setup/status and acts with /api/setup/act"


def handle_get(relay: SetupRelay, h, path: str, q: dict, agent: str | None) -> bool:
    if path == "/api/setup/status":
        h._json(200, relay.status())
    elif path == "/api/setup/help":
        h._json(200, relay.help_since(int(q.get("since", 0)), float(q.get("wait", 0))))
    elif path == "/api/setup/commands":
        if agent:
            h._json(403, {"error": PAGE_ONLY, "human_only": True})
        else:
            h._json(200, {"command": relay.take(float(q.get("wait", 20)))})
    else:
        return False
    return True


def handle_post(relay: SetupRelay, app, h, path: str, body, agent: str | None) -> bool:
    b = body if isinstance(body, dict) else {}
    if path == "/api/setup/act":
        verb = str(b.get("verb") or "")
        code, out = relay.act(verb, b.get("arg"), agent)
        note = getattr(getattr(app, "svc", None), "note", None)
        if callable(note) and (code != 200 or verb not in QUIET):   # answers typed or picked stay out of the log
            note(f"setup assistant: {agent or 'a client'} {verb}"
                 f"{'' if b.get('arg') is None else ' ' + repr(b.get('arg'))[:40]} -> "
                 f"{'done' if code == 200 else 'refused: ' + str(out.get('error'))[:80]}")
        h._json(code, out)
    elif path in ("/api/setup/state", "/api/setup/result", "/api/setup/help"):
        if agent:
            h._json(403, {"error": PAGE_ONLY, "human_only": True})
            return True
        snap = b.get("snapshot")
        if snap is not None and (not isinstance(snap, dict) or len(repr(snap)) > MAX_SNAPSHOT_BYTES):
            h._json(400, {"error": "snapshot: an object under 400 kB"})
            return True
        if path == "/api/setup/state":
            h._json(200, relay.report(snap, bool(b.get("open", True)), b.get("stamp")))
        elif path == "/api/setup/result":
            relay.result(str(b.get("id")), b)
            h._json(200, {"ok": True})
        else:
            h._json(200, relay.add_help(snap or {}))
    else:
        return False
    return True
