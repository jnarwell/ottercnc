"""A G-code file the software didn't write ("quick test cuts"), saved as a job folder the runner
loads like any other: job.nc, job.json, dfm.txt (and source.nc + transform.json when rewritten).

First the file goes through gcode_transform: spindle, tool, inch and home lines become explicit
rewrites (pauses "set the spindle to N rpm by hand", "change to tool N", mm, a safe-Z retract and
a G53 move), every one listed. preview() returns that list; nothing is written. save() writes the
job: a file that needed changes is saved only when a named person approves the transform of this
exact file (approved_by + its source_sha256, once per file); that approval is also the review
("reviewed_by") that makes the job DFM OK for a real cut. A file that needed no changes may be
approved the same way, or saved unreviewed (air cut only). The runner's pre-check (homed box,
keep-outs, rates), the air-cut gate and the real-cut confirmation still apply. Nothing is
overwritten (name, name-2, ...).
"""
from __future__ import annotations

import datetime as dt
import json
import re

from agentapi import simjobs
from cam import gcode
from studioapi import gcode_transform as T

MAX_BYTES = 20_000_000   # what the runner loads (jobrun.MAX_JOB_BYTES); a carved relief is often over 4 MB


class ImportRefused(ValueError):
    def __init__(self, msg: str, preview: dict | None = None) -> None:
        super().__init__(msg)
        self.preview = preview


def slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9-]+", "-", str(name or "").lower().rsplit(".", 1)[0]).strip("-")[:56]
    if re.fullmatch(r"con|prn|aux|nul|(com|lpt)\d", s):   # Windows keeps these names for itself: no folder can have them
        s += "-file"
    return s or "imported"


def _homed_box(app) -> dict | None:
    svc = getattr(app, "svc", None)
    return getattr(svc, "box", None)


def preview(app, name: str, text) -> dict:
    """What importing this file would do: every rewritten line, every refused one, and whether
    the result parses for the runner. Writes nothing."""
    if not isinstance(text, str) or not text.strip():
        raise ImportRefused("the file is empty")
    if len(text.encode()) > MAX_BYTES:
        raise ImportRefused(f"G-code over {MAX_BYTES // 1_000_000} MB")
    box = _homed_box(app)
    t = T.transform(text, box)
    segs, err = None, None
    if not t.refused:
        try:
            segs = len(gcode.parse(T.runnable(t.text)))
            if not segs:
                err = "no motion in this file"
        except gcode.GcodeRefused as exc:
            err = f"the runner would refuse this file: {exc}"
    return {"name": str(name)[:200], "source_sha256": t.source_sha256, "homed": box is not None,
            "changes": list(t.changes), "refused": list(t.refused), "needs_approval": bool(t.changes),
            "runnable": not t.refused and err is None, "error": err, "segments": segs,
            "_text": t.text}


def save(app, name: str, text: str, reviewed_by: str | None = None, source_sha256: str | None = None) -> dict:
    """reviewed_by: the person approving (the transform, if any, and the file). A file with
    changes needs it together with the previewed source_sha256."""
    pv = preview(app, name, text)
    out_text = pv.pop("_text")
    if pv["refused"]:
        raise ImportRefused("; ".join(f"line {r['line']}: {r['why']}" for r in pv["refused"]), pv)
    if pv["error"]:
        raise ImportRefused(pv["error"], pv)
    who = (reviewed_by or "").strip()[:80]
    if source_sha256 is not None and source_sha256 != pv["source_sha256"]:
        raise ImportRefused("the file changed since it was previewed: preview it again and approve that", pv)
    if pv["changes"] and not (who and source_sha256):
        raise ImportRefused(f"this file needs {len(pv['changes'])} changed line(s) before it can run here: "
                            f"preview them and approve the transform by name", pv)
    now = dt.datetime.now().isoformat(timespec="seconds")
    d = simjobs.post_dir(app, slug(name))
    d.mkdir(parents=True, exist_ok=False)
    (d / "job.nc").write_text(out_text if out_text.endswith("\n") else out_text + "\n")
    tr = None
    if pv["changes"]:
        (d / "source.nc").write_text(text)
        (d / "transform.json").write_text(json.dumps({"approved_by": who, "approved_at": now,
                                                      "source_sha256": pv["source_sha256"],
                                                      "changes": pv["changes"]}, indent=1))
        tr = {"approved_by": who, "approved_at": now, "source_sha256": pv["source_sha256"],
              "changes": len(pv["changes"])}
    head = (f"{d.name}: OK" if who else f"{d.name}: NOT OK")
    why = (f"imported G-code, checked by {who} on {dt.date.today().isoformat()} (not planned by Studio)"
           + (f"; {len(pv['changes'])} line(s) rewritten for this machine, approved by {who}" if tr else "")
           if who else "imported G-code: not planned or checked by Studio; air cut only until a person says they checked it")
    (d / "dfm.txt").write_text(f"{head}\n  note   {why}\n  segments {pv['segments']}\n")
    (d / "job.json").write_text(json.dumps({"name": d.name, "source": "imported", "file": str(name)[:200],
                                            "dfm_ok": bool(who), "reviewed_by": who or None, "transform": tr,
                                            "imported": now}, indent=1))
    ids = simjobs.job_ids(app, d)
    return {"id": ids[0] if ids else None, "dir": str(d), "segments": pv["segments"], "dfm_ok": bool(who),
            "note": why, "transform": tr, "changes": pv["changes"]}
