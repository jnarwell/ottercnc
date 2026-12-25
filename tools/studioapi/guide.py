"""The job's guide pane: a conversation between the person in Studio and THEIR OWN assistant,
connected through the MCP server (or any client sending X-Studio-Agent). Studio runs no model.

Per job (a CAM document name) an append-only list of entries:
    {id, t, from: "user" | "agent" | "studio", agent?, kind: "message" | "question" | "action",
     text, options?: [str], answer_to?: id}
- the agent posts messages and question cards (POST /api/guide/<job>/post with its agent header);
- the person replies in the pane (same route, no agent header); the agent reads replies with
  GET /api/guide/<job>?since=<id>;
- every request an agent makes is recorded as an "action" entry in the job it last worked on, in
  plain words (the activity line's text), so the pane shows what the assistant did. Approval cards for motion come from /api/approvals.
Kept in memory and appended to <cam-docs root>/<job>.guide.jsonl so a restart keeps the history.
"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

LEGACY_ACTION = re.compile(r"^(GET|POST|PUT|PATCH|DELETE) (/api/\S*)$")
NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
MAX_TEXT = 4000
MAX_OPTIONS = 6
MAX_ENTRIES = 2000
CONNECTED_S = 40.0   # no request for this long: not connected (the MCP server checks in every
                     # agentapi.client.HEARTBEAT_S while its client runs)
REPEAT_S = 30.0     # the same action line again within this: still one entry
QUIET_PATHS = ("/api/guide/", "/api/agent/status", "/api/approvals/")


class GuideError(ValueError):
    pass


class Guide:
    def __init__(self, root_fn) -> None:
        self._root_fn = root_fn  # -> Path of the cam-docs folder
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._jobs: dict[str, list[dict]] = {}
        self._seq = 0
        self.agents: dict[str, dict] = {}  # name -> {last_seen, job}

    def _file(self, job: str) -> Path:
        return Path(self._root_fn()) / f"{job}.guide.jsonl"

    def _load(self, job: str) -> list[dict]:
        if job in self._jobs:
            return self._jobs[job]
        rows: list[dict] = []
        try:
            for line in self._file(job).read_text().splitlines():
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
        except OSError:
            pass
        for r in rows:   # history from before action lines were words (build 24 and earlier): "POST /api/..."
            m = LEGACY_ACTION.match(r.get("text") or "") if r.get("kind") == "action" else None
            if m:
                from .activity import _route_text
                r["text"] = _route_text(m[1], m[2])
        self._seq = max([self._seq] + [r.get("id", 0) for r in rows])
        self._jobs[job] = rows[-MAX_ENTRIES:]
        return self._jobs[job]

    def _append(self, job: str, entry: dict) -> dict:
        rows = self._load(job)
        self._seq += 1
        e = {"id": self._seq, "t": round(time.time(), 3), **entry}
        rows.append(e)
        del rows[:-MAX_ENTRIES]
        try:
            f = self._file(job)
            f.parent.mkdir(parents=True, exist_ok=True)
            with open(f, "a") as fh:
                fh.write(json.dumps(e) + "\n")
        except OSError:
            pass
        self._cond.notify_all()
        return e

    @staticmethod
    def check_job(job: str) -> str:
        if not NAME.match(job or ""):
            raise GuideError("job: a document name (lowercase letters, digits, '-', '_')")
        return job

    def post(self, job: str, body: dict, agent: str | None) -> dict:
        self.check_job(job)
        if not isinstance(body, dict):
            raise GuideError("body: {text, kind?, options?, answer_to?}")
        text = body.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
            raise GuideError(f"text: 1 to {MAX_TEXT} characters")
        kind = body.get("kind", "message")
        if kind not in ("message", "question") or (kind == "question" and not agent):
            raise GuideError("kind: 'message', or 'question' (from an assistant)")
        opts = body.get("options")
        if opts is not None and (not isinstance(opts, list) or len(opts) > MAX_OPTIONS
                                 or not all(isinstance(o, str) and 0 < len(o) <= 80 for o in opts)):
            raise GuideError(f"options: up to {MAX_OPTIONS} short strings")
        ans = body.get("answer_to")
        if ans is not None and not isinstance(ans, int):
            raise GuideError("answer_to: an entry id")
        entry = {"from": "agent" if agent else "user", "kind": kind, "text": text.strip()}
        if agent:
            entry["agent"] = agent
        if opts:
            entry["options"] = opts
            if agent:
                entry["kind"] = "question"  # options are only ever a question to the person
        if ans is not None:
            entry["answer_to"] = ans
        with self._lock:
            if agent:
                self.agents[agent] = {"last_seen": time.time(), "job": job}
            return self._append(job, entry)

    def read(self, job: str, since: int = 0, wait_s: float = 0.0, agent: str | None = None) -> dict:
        self.check_job(job)
        end = time.monotonic() + max(0.0, min(wait_s, 60.0))
        with self._lock:
            if agent:
                self.agents[agent] = {"last_seen": time.time(), "job": job}
            while True:
                rows = [r for r in self._load(job) if r["id"] > since]
                if agent:
                    rows_for = [r for r in rows if r["from"] != "agent" and r["kind"] != "action"]
                else:
                    rows_for = rows
                left = end - time.monotonic()
                if rows_for or left <= 0:
                    break
                self._cond.wait(left)
            last = self._jobs[job][-1]["id"] if self._jobs[job] else 0
            return {"job": job, "entries": rows_for, "last": last, "agents": self.connected()}

    def record_action(self, agent: str, method: str, path: str, job_hint: str | None = None,
                      text: str | None = None) -> None:
        """An agent request, as an action entry in the job it is working on, in the activity line's
        words (studioapi.activity), never the route. A request the activity line keeps quiet (a
        poll, the heartbeat) is not shown here either; the same line again soon is one entry."""
        if any(path.startswith(q) for q in QUIET_PATHS) or method == "GET" and path in ("/api/agent", "/api/twin/state"):
            with self._lock:
                a = self.agents.get(agent) or {}
                self.agents[agent] = {**a, "last_seen": time.time()}
            return
        with self._lock:
            a = self.agents.get(agent) or {}
            job = job_hint or a.get("job")
            self.agents[agent] = {"last_seen": time.time(), "job": job}
            if not (job and NAME.match(job) and text):
                return
            text = text.removesuffix(f" · {job}")   # this pane is that job's
            rows = self._load(job)
            last = rows[-1] if rows else None
            if (last and last.get("kind") == "action" and last.get("agent") == agent and last.get("text") == text
                    and time.time() - last.get("t", 0) <= REPEAT_S):
                return
            self._append(job, {"from": "studio", "kind": "action", "agent": agent, "text": text})

    def forget_agents(self) -> None:
        with self._lock:
            self.agents.clear()

    def connected(self, within_s: float = CONNECTED_S) -> list[dict]:
        """Assistants heard from lately. The MCP server checks in every few seconds while its
        client runs, so one that quit drops off within CONNECTED_S."""
        now = time.time()
        return [{"name": k, "last_seen": round(v["last_seen"], 1), "job": v.get("job")}
                for k, v in self.agents.items() if now - v["last_seen"] <= within_s]
