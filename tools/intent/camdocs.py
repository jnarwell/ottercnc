"""Studio's CAM documents, held by the server so the UI and agents work on the same thing.

The document is tools/studio/js/ws/doc.js's own format (version 1: name, units, machine,
setups [{stock, wcs, fixtures, keepouts, post, tools, features [{kind, geometry, depth,
intent, pins, ...}]}], design), stored untouched inside an envelope:

    REPO/cam-docs/<name>.json  (--sim: sim-runs/cam-docs/)
    {"schema": 1, "name", "rev", "saved", "saved_by", "doc": {...doc.js document...}}

    GET    /api/cam/docs                -> {"docs": [{name, title, rev, saved, saved_by, bytes, setups, features}]}
    GET    /api/cam/docs/<name>         -> the envelope
    PUT    /api/cam/docs/<name>         {"doc": {...}, "base_rev"?: n} -> {name, rev, saved}
                                        (base_rev given and not the stored rev -> 409: someone else saved)
    DELETE /api/cam/docs/<name>         -> {"deleted": name}

Names: lowercase letters, digits, '-' and '_' (1-64). Documents over MAX_BYTES, or that are
not a version-1 document with setups and features, are refused with the reason.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import tempfile
import threading
from pathlib import Path

from intent.profile import REPO

SCHEMA = 1
DOC_VERSIONS = (1,)
MAX_BYTES = 4_000_000
MAX_SETUPS = 50
MAX_FEATURES = 5000
NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_LOCK = threading.Lock()


class DocError(ValueError):
    pass


class Conflict(DocError):
    pass


def root_for(app) -> Path:
    from agentapi import simjobs
    r = getattr(app, "cam_docs_root", None)
    if r:
        return Path(r)
    return REPO / ("sim-runs/cam-docs" if app is not None and simjobs.is_sim(app) else "cam-docs")


def _path(root: Path, name: str) -> Path:
    if not NAME.match(name or ""):
        raise DocError("document name: lowercase letters, digits, '-' and '_' (1-64 characters)")
    return Path(root) / f"{name}.json"


def validate(doc) -> None:
    if not isinstance(doc, dict):
        raise DocError("doc must be the document object")
    if doc.get("version") not in DOC_VERSIONS:
        raise DocError(f"doc.version {doc.get('version')!r} is not a known document version {DOC_VERSIONS}")
    setups = doc.get("setups")
    if not isinstance(setups, list) or not 0 < len(setups) <= MAX_SETUPS:
        raise DocError(f"doc.setups must be a list of 1..{MAX_SETUPS} setups")
    n = 0
    for i, s in enumerate(setups):
        if not isinstance(s, dict) or not isinstance(s.get("features"), list):
            raise DocError(f"setup {i}: needs a features list")
        if not isinstance(s.get("stock"), dict):
            raise DocError(f"setup {i}: needs a stock object")
        for f in s["features"]:
            if not isinstance(f, dict) or not isinstance(f.get("kind"), str) or not isinstance(f.get("id"), str):
                raise DocError(f"setup {i}: every feature needs an id and a kind")
        n += len(s["features"])
    if n > MAX_FEATURES:
        raise DocError(f"{n} features: at most {MAX_FEATURES}")
    if "name" in doc and (not isinstance(doc["name"], str) or len(doc["name"]) > 200):
        raise DocError("doc.name must be text of at most 200 characters")


def _read(p: Path) -> dict:
    try:
        return json.loads(p.read_text())
    except FileNotFoundError:
        raise KeyError(f"no document {p.stem!r}") from None
    except ValueError as exc:
        raise DocError(f"{p.name}: not JSON ({exc})") from exc


def list_docs(root: Path) -> list[dict]:
    out = []
    for p in sorted(Path(root).glob("*.json")) if Path(root).is_dir() else []:
        try:
            e = json.loads(p.read_text())
        except ValueError:
            continue
        d = e.get("doc") or {}
        setups = d.get("setups") or []
        out.append({"name": p.stem, "title": d.get("name"), "rev": e.get("rev"), "saved": e.get("saved"),
                    "saved_by": e.get("saved_by"), "bytes": p.stat().st_size, "setups": len(setups),
                    "features": sum(len(s.get("features") or []) for s in setups)})
    return sorted(out, key=lambda r: r["saved"] or "", reverse=True)


def get(root: Path, name: str) -> dict:
    return _read(_path(root, name))


def put(root: Path, name: str, doc, base_rev=None, by: str = "studio") -> dict:
    validate(doc)
    raw = json.dumps(doc, separators=(",", ":"))
    if len(raw) > MAX_BYTES:
        raise DocError(f"document is {len(raw):,} bytes: at most {MAX_BYTES:,}")
    p = _path(root, name)
    with _LOCK:
        cur = _read(p) if p.exists() else None
        rev = (cur or {}).get("rev", 0)
        if base_rev is not None and base_rev != rev:
            raise Conflict(f"{name} is at rev {rev}, not {base_rev}: someone else saved it; reload and re-apply")
        env = {"schema": SCHEMA, "name": name, "rev": rev + 1, "saved": dt.datetime.now().isoformat(timespec="seconds"),
               "saved_by": by, "doc": doc}
        p.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=f".{name}.", suffix=".tmp")
        with os.fdopen(fd, "w") as fh:
            json.dump(env, fh)
        os.replace(tmp, p)
    return {"name": name, "rev": env["rev"], "saved": env["saved"]}


def delete(root: Path, name: str) -> dict:
    p = _path(root, name)
    with _LOCK:
        if not p.exists():
            raise KeyError(f"no document {name!r}")
        p.unlink()
    return {"deleted": name}


def handle(app, method: str, path: str, query: dict, body, agent: str | None):
    """/api/cam/docs[/<name>]: see the module doc. Documents are plans, never motion."""
    parts = [x for x in path.split("/") if x][2:]  # after "api", "cam"
    if not parts or parts[0] != "docs" or len(parts) > 2:
        return None
    root = root_for(app)
    try:
        if len(parts) == 1:
            return (200, {"docs": list_docs(root)}) if method == "GET" else None
        name = parts[1]
        if method == "GET":
            return 200, get(root, name)
        if method == "PUT":
            b = body if isinstance(body, dict) else {}
            if "doc" not in b:
                return 400, {"error": "body: {\"doc\": <the document>, \"base_rev\"?: n}"}
            return 200, put(root, name, b["doc"], b.get("base_rev"), by=agent or "studio")
        if method == "DELETE":
            return 200, delete(root, name)
        return None
    except Conflict as exc:
        return 409, {"error": str(exc)}
    except KeyError as exc:
        return 404, {"error": str(exc).strip("'\"")}
    except DocError as exc:
        return 400, {"error": str(exc)}
