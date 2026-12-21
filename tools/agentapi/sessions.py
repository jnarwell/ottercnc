"""Read-only views of recorded sessions and recordings, for agents.

A session is the folder MachineService opens at every Connect (<day>/session-HHMMSS/, with
serial-raw.jsonl: every byte to/from the controller, notes, one clock). Recordings are the
recorder's activity-rated frame folders (<day>/rec/<stamp>/). Paths are always resolved and
kept under the base folder; nothing here writes.
"""
from __future__ import annotations

import json
import re
from collections import deque
from pathlib import Path

SESSION_ID = re.compile(r"^[\w.-]{1,40}/session-\d{6}$")
MAX_TAIL = 2000
MAX_LIST = 200
MAX_FILES = 50


def base_dir(app) -> Path:
    """The folder holding the per-day folders: ROOT for the real machine, sim-runs for --sim."""
    root = getattr(app.svc, "run_root", None)
    if root is not None:
        return Path(root).resolve().parent
    sd = getattr(app.svc, "session_dir", None)
    if sd:
        return Path(sd).resolve().parent.parent
    return Path(app.runs).resolve().parent


def _files(d: Path) -> list[dict]:
    out = []
    for p in sorted(d.iterdir())[:MAX_FILES]:
        if p.is_file():
            out.append({"name": p.name, "bytes": p.stat().st_size})
        elif p.is_dir():
            out.append({"name": p.name + "/", "bytes": None})
    return out


def list_sessions(app, limit: int = 50) -> dict:
    base = base_dir(app)
    limit = max(1, min(int(limit), MAX_LIST))
    found = sorted(base.glob("*/session-*"), key=lambda p: (p.parent.name, p.name), reverse=True)
    rows = []
    for d in found[:limit]:
        if not d.is_dir():
            continue
        raw = d / "serial-raw.jsonl"
        rows.append({"id": f"{d.parent.name}/{d.name}", "day": d.parent.name, "mtime": d.stat().st_mtime,
                     "serial_bytes": raw.stat().st_size if raw.is_file() else None, "files": _files(d)})
    cur = getattr(app.svc, "session_dir", None)
    return {"base": str(base), "current": None if not cur else f"{Path(cur).parent.name}/{Path(cur).name}",
            "sessions": rows}


def session_events(app, sid: str, tail: int = 200) -> dict:
    if not SESSION_ID.match(sid or ""):
        raise ValueError("session id: <day>/session-HHMMSS (from GET /api/sessions)")
    base = base_dir(app)
    d = (base / sid).resolve()
    if base not in d.parents or not d.is_dir():
        raise FileNotFoundError(sid)
    raw = d / "serial-raw.jsonl"
    tail = max(1, min(int(tail), MAX_TAIL))
    rows: deque = deque(maxlen=tail)
    if raw.is_file():
        with raw.open() as fh:
            for line in fh:
                rows.append(line)
    events = []
    for line in rows:
        try:
            events.append(json.loads(line))
        except ValueError:
            events.append({"raw": line.rstrip()[:500]})
    return {"id": sid, "tail": tail, "events": events}


def list_recordings(app, limit: int = 50) -> dict:
    base = base_dir(app)
    limit = max(1, min(int(limit), MAX_LIST))
    found = sorted((p for p in base.glob("*/rec/*") if p.is_dir()), key=lambda p: p.stat().st_mtime, reverse=True)
    rows = [{"id": f"{p.parent.parent.name}/rec/{p.name}", "mtime": p.stat().st_mtime,
             "n_files": sum(1 for _ in p.iterdir())} for p in found[:limit]]
    rec = getattr(app, "recorder", None)
    return {"base": str(base), "recorder": rec.health() if rec is not None else None,
            "audio": app.audio_status() if hasattr(app, "audio_status") else None, "recordings": rows}
