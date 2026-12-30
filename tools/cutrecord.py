"""What the machine did with a job's program goes into the job document, whether or not the page has that job open.

    install(app)   record a few seconds after a run ends, unless the page already did, and always before
                   another program is loaded (its progress replaces this one's)
"""
from __future__ import annotations

import datetime as dt
import threading

import flowrules as FR

PAGE_FIRST_S = 5.0   # the page records its open job itself, within a poll or two


def record(app, js: dict | None = None) -> str | None:
    """Write the loaded program's run into the job it belongs to: the document's name, or None when nothing changed."""
    from intent import camdocs
    from studioapi import setupview as SV
    js = js or app.jobs.status()
    pid = js.get("id")
    if not js.get("loaded") or not pid or not (js.get("progress") or {}).get("state") == "done":
        return None
    root = camdocs.root_for(app)
    for row in camdocs.list_docs(root):
        for _ in range(3):   # someone saved it meanwhile: read it again
            env = camdocs.get(root, row["name"])
            doc = env.get("doc") or {}
            for s in doc.get("setups") or []:
                job = SV.job_state(doc, s.get("id"))
                if pid not in FR.programs_of(job) and (job.get("setup") or {}).get("job_id") != pid:
                    continue
                if (job.get("setup") or {}).get("job_id") != pid:   # one of several programs, loaded by hand
                    job = {**job, "setup": {**job["setup"], "job_id": pid}}
                nxt = FR.after_run(job, js, dt.datetime.now().isoformat(timespec="seconds"))
                if nxt is None:
                    return None
                try:
                    camdocs.put(root, row["name"], SV.with_job_state(doc, s.get("id"), nxt), base_rev=env.get("rev"))
                    return row["name"]
                except camdocs.Conflict:
                    break
            else:
                break
    return None


def _safe(app, js=None) -> None:
    try:
        record(app, js)
    except Exception as exc:  # noqa: BLE001 - a record that cannot be written never stops the machine's own work
        app.svc.note(f"cut record not written: {exc}")


def install(app, delay_s: float = PAGE_FIRST_S) -> None:
    def ended() -> None:
        t = threading.Timer(delay_s, _safe, (app,))
        t.daemon = True
        t.start()
    app.jobs.on_done = ended
    app.jobs.before_load = lambda: _safe(app)
