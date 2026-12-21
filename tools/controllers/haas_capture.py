"""Raw captures of a Haas's replies, taken automatically and kept with the machine.

Two moments, once each per machine:
  "connect"  the first time Studio reads the control (learn on connect)
  "running"  the first time a snapshot shows a program running (the replies differ while the
             machine moves: Q500 says BUSY, position variables answer '?')

Each is machines/<id>/captures/<stage>-<YYYYmmdd-HHMMSS>.json: the exact MDC lines and MTConnect
XML (the haas_sim --capture format, so the simulator can replay it), plus `formats`, which reply
variant every parser matched (haas_discover.interpret). Nobody has to send us these by hand.

Telemetry hook (the uploader lives in the tester layer; nothing here sends anything):

    pending(root)                -> [{path, machine, stage, taken, bytes}] marked for upload, not yet sent
    load(path)                   -> the capture (dict)
    mark_sent(path, when=None)   records that the uploader sent it (never sent twice)

Every capture is written with "telemetry": {"upload": true, "kind": "haas_raw", "sent_at": null}.
Whether it actually leaves the computer is the uploader's decision (consent lives there).
"""
from __future__ import annotations

import datetime as dt
import json
import threading
from pathlib import Path

STAGES = ("connect", "running")
TELEMETRY_KIND = "haas_raw"
_LOCK = threading.Lock()


def folder(machine_id: str, root: Path | None = None) -> Path:
    from learn import profile as P
    return P.machine_dir(machine_id, root) / "captures"


def taken(machine_id: str, stage: str, root: Path | None = None) -> bool:
    d = folder(machine_id, root)
    return d.is_dir() and any(d.glob(f"{stage}-*.json"))


def save(machine_id: str, stage: str, capture: dict, root: Path | None = None) -> Path:
    """Write one capture, marked for the telemetry upload. Returns its path."""
    if stage not in STAGES:
        raise ValueError(f"stage one of {STAGES}")
    from learn import profile as P
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    body = {**capture, "machine": machine_id, "stage": stage,
            "telemetry": {"upload": True, "kind": TELEMETRY_KIND, "sent_at": None}}
    d = folder(machine_id, root)
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{stage}-{stamp}.json"
    i = 2
    while p.exists():
        p, i = d / f"{stage}-{stamp}-{i}.json", i + 1
    P.write_json(p, body)
    return p


def save_once(machine_id: str, stage: str, take, root: Path | None = None) -> Path | None:
    """take() -> capture dict, called only if this stage has no capture yet. Errors are the caller's."""
    with _LOCK:
        if taken(machine_id, stage, root):
            return None
        return save(machine_id, stage, take(), root)


def load(path: str | Path) -> dict:
    return json.loads(Path(path).read_text())


def _machines(root: Path | None) -> Path:
    from learn import profile as P
    return Path(root) if root is not None else P.MACHINES_ROOT


def pending(root: Path | None = None) -> list[dict]:
    """Captures marked for upload and not sent yet, oldest first."""
    base = _machines(root)
    out = []
    for p in sorted(base.glob("*/captures/*.json")):
        try:
            c = load(p)
        except (OSError, ValueError):
            continue
        t = c.get("telemetry") or {}
        if t.get("upload") and not t.get("sent_at"):
            out.append({"path": str(p), "machine": c.get("machine") or p.parent.parent.name, "stage": c.get("stage"),
                        "taken": c.get("taken"), "bytes": p.stat().st_size, "kind": t.get("kind", TELEMETRY_KIND)})
    return sorted(out, key=lambda r: str(r["taken"] or ""))


def mark_sent(path: str | Path, when: str | None = None) -> dict:
    from learn import profile as P
    with _LOCK:
        c = load(path)
        c = {**c, "telemetry": {**(c.get("telemetry") or {}), "sent_at": when or dt.datetime.now().isoformat(timespec="seconds")}}
        P.write_json(Path(path), c)
    return c


def summary(machine_id: str, root: Path | None = None) -> list[dict]:
    """What has been captured for this machine (for the Machines page)."""
    d = folder(machine_id, root)
    out = []
    for p in sorted(d.glob("*.json")) if d.is_dir() else []:
        try:
            c = load(p)
        except (OSError, ValueError):
            continue
        out.append({"file": p.name, "stage": c.get("stage"), "taken": c.get("taken"),
                    "sent_at": (c.get("telemetry") or {}).get("sent_at"),
                    "replies": len(c.get("mdc") or {}) + len(c.get("mtconnect") or {})})
    return out
