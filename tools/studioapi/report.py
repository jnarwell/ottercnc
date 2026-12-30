"""Report a problem: what happened, as text the person reads before any of it leaves this computer.

Nothing is sent from here. The page shows the text; the person opens a GitHub issue with it, or copies it. It names
the build, the machine model, the job's step, why a program failed its check, what the assistant just did (which
tools, what was refused) and the last notes. It never carries the pairing token, this computer's or the person's
name, folders, or the part (its shape goes in only when they tick it)."""
from __future__ import annotations

import getpass
import json
import os
import platform
import re
import socket
import time
from pathlib import Path
from urllib.parse import urlencode

ISSUES = "https://github.com/jnarwell/ottercnc/issues/new"
URL_MAX = 7000        # GitHub refuses a longer address; the text is cut there and the copy has it all
STEPS, NOTES = 25, 25


def scrub(text: str, secrets: tuple[str, ...] = ()) -> str:
    """Out: secrets, home folders, this computer's and this person's names, long random strings."""
    home = str(Path.home())
    for s in sorted({x for x in secrets if x and len(x) >= 6}, key=len, reverse=True):
        text = text.replace(s, "<removed>")
    text = text.replace(home, "~")
    text = re.sub(r"(?:/Users|/home)/[^/\s\"']+", "~", text)
    text = re.sub(r"[A-Za-z]:\\+Users\\+[^\\\s\"']+", "~", text)
    for name in {getpass.getuser() if os.environ.get("USER") or os.environ.get("USERNAME") else "", home.rsplit(os.sep, 1)[-1],
                 socket.gethostname(), socket.gethostname().split(".")[0]}:
        if len(name) >= 3:
            text = re.sub(rf"(?<![A-Za-z0-9]){re.escape(name)}(?![A-Za-z0-9])", "<name>", text, flags=re.I)
    text = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "<email>", text)
    return re.sub(r"(?i)((?:token|launch|session)[\"'=: ]+)[A-Za-z0-9_\-]{16,}", r"\1<removed>", text)


def _try(fn, default=None):
    try:
        return fn()
    except Exception:  # noqa: BLE001 - a report is made when things are broken: leave out what cannot be read
        return default


def _version(app) -> str:
    d = getattr(app, "desktop", None) or {}
    up = _try(lambda: d["updates"]()) or {}
    return str(up.get("version") or up.get("build") or "from source")


def build(app, activity, said: str, job: str | None = None, with_part: bool = False) -> dict:
    from agentapi import flow
    from . import settings as S
    st = _try(lambda: S.load(app), {}) or {}
    bench = _try(lambda: app.svc.status(), {}) or {}
    nx = _try(lambda: flow.next_step(app, job), {}) or {}
    js = _try(lambda: app.jobs.status(), {}) or {}
    m = next((x for x in st.get("machines") or [] if x["id"] == S.default_machine(app)), None)
    said = (said or "").strip()[:4000]
    L = ["### What happened", said or "(nothing written)", "", "### Where",
         f"- OtterCNC {_version(app)}, {platform.system()} {platform.release()} {platform.machine()}",
         f"- Machine: {m['name'] if m else 'none added'}; connected {bool(bench.get('connected'))}, homed {bool(bench.get('homed'))}"
         + (f", alarm {bench['alarm']}" if bench.get("alarm") else "") + (f", stopped: {bench['tripped']}" if bench.get("tripped") else ""),
         f"- {nx.get('summary') or 'no job open'}"]
    if js.get("loaded"):
        p = js.get("progress") or {}
        L.append(f"- Program: check {'OK' if js.get('dfm_ok') else 'NOT OK'}; last run {p.get('mode') or 'none'} {p.get('state') or ''} {p.get('error') or ''}".rstrip())
        L += [f"  - {e}" for e in js.get("dfm_errors") or []]
    ev = _try(lambda: list(activity._events)[-STEPS:], [])
    if ev:
        L += ["", "### What the assistant did, oldest first"] + [
            f"- {time.strftime('%H:%M:%S', time.localtime(e['t']))} {e.get('tool') or e['path']}: {e['status']}"
            + (f" ({e['code']}) {e['error']}" if e.get("error") else "") for e in ev]
    log = (bench.get("log") or [])[-NOTES:]
    if log:
        L += ["", "### Last notes", "```", *map(str, log), "```"]
    if with_part and nx.get("job"):
        def part():
            from intent import camdocs
            doc = camdocs.get(camdocs.root_for(app), nx["job"])["doc"]
            return [{"stock": s.get("stock"), "features": [{k: f.get(k) for k in ("kind", "geometry", "depth", "intent")} for f in s.get("features") or []]}
                    for s in doc.get("setups") or []]
        got = _try(part)
        if got:
            L += ["", "### The part", "```json", json.dumps(got)[:20000], "```"]
    text = scrub("\n".join(L), (str((st.get("assistant") or {}).get("token") or ""),))
    title = scrub(said.splitlines()[0][:80]) if said else "Problem in OtterCNC"
    note = "\n\n(cut short: press Copy in OtterCNC and paste the rest here)"
    body = text
    while len(url := f"{ISSUES}?{urlencode({'title': title, 'body': body if body == text else body + note})}") > URL_MAX:
        body = body[:int(len(body) * .9)]
    return {"title": title, "text": text, "url": url, "cut": body != text}
