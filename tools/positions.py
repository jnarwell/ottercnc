"""Saved machine positions (positions.json at the repo root): load, save, delete.

Positions belong to a machine id (the file's "machine"; a file without one is the owner's
Shapeoko's, LEGACY_MACHINE). A Positions opened for another machine lists none and refuses to
write, so one machine's places never show up on another (the simulator has its own file).

The file keeps its header ("frame") and every entry's extra fields; writes are atomic
(temp file + rename). Machine coordinates only mean a place while the controller keeps its
homed position, so saving needs the machine homed (checked by the caller).
"""
from __future__ import annotations

import json
import math
import os
import threading
import time
from pathlib import Path

from service import TRAVEL_MM

FRAME = "Grbl machine coordinates (MPos) from homing: back-right-top = 0, all axes negative"
MAX_NAME = 120
MAX_POSITIONS = 500


class PositionError(ValueError):
    pass


LEGACY_MACHINE = "shapeoko4xl"


class Positions:
    def __init__(self, path: Path, machine: str | None = None) -> None:
        self.path = path
        self.machine = machine  # None: whatever the file holds (tools, tests)
        self._lock = threading.Lock()

    def _mine(self, doc: dict) -> bool:
        return self.machine is None or (doc.get("machine") or LEGACY_MACHINE) == self.machine

    def _read(self) -> dict:
        try:
            doc = json.loads(self.path.read_text())
        except FileNotFoundError:
            return {"frame": FRAME, **({"machine": self.machine} if self.machine else {}), "positions": []}
        except (OSError, ValueError) as exc:
            raise PositionError(f"{self.path.name} unreadable: {exc}") from exc
        if not isinstance(doc, dict) or not isinstance(doc.get("positions"), list):
            raise PositionError(f"{self.path.name}: no positions list")
        return doc

    def _writable(self) -> dict:
        doc = self._read()
        if not self._mine(doc):
            raise PositionError(f"{self.path.name} belongs to machine {doc.get('machine') or LEGACY_MACHINE!r}, "
                                f"not {self.machine!r}: its positions are not this machine's")
        return doc

    def _write(self, doc: dict) -> None:
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(doc, indent=2) + "\n")
        os.replace(tmp, self.path)

    def list(self) -> list[dict]:
        with self._lock:
            doc = self._read()
            if not self._mine(doc):
                return []
            return [dict(p) for p in doc["positions"]
                    if isinstance(p, dict) and isinstance(p.get("mpos"), list) and len(p["mpos"]) == 3]

    def save(self, name: str, mpos, setup: str | None = None, note: str | None = None) -> dict:
        name = clean_name(name)
        mp = check_mpos(mpos)
        entry = {"name": name, "mpos": mp, "saved": time.strftime("%Y-%m-%dT%H:%M:%S")}
        if setup:
            entry["setup"] = str(setup)[:MAX_NAME]
        if note:
            entry["note"] = str(note)[:500]
        with self._lock:
            doc = self._writable()
            rest = [p for p in doc["positions"] if p.get("name") != name]
            if len(rest) >= MAX_POSITIONS:
                raise PositionError(f"more than {MAX_POSITIONS} positions")
            self._write({**doc, "positions": rest + [entry]})
        return entry

    def delete(self, name: str) -> None:
        name = clean_name(name)
        with self._lock:
            doc = self._writable()
            rest = [p for p in doc["positions"] if p.get("name") != name]
            if len(rest) == len(doc["positions"]):
                raise PositionError(f"no position named {name!r}")
            self._write({**doc, "positions": rest})


def clean_name(name) -> str:
    if not isinstance(name, str) or not name.strip():
        raise PositionError("name: a non-empty string")
    name = name.strip()
    if len(name) > MAX_NAME:
        raise PositionError(f"name longer than {MAX_NAME} characters")
    return name


def check_mpos(mpos) -> list[float]:
    if not isinstance(mpos, (list, tuple)) or len(mpos) != 3:
        raise PositionError("mpos: [x, y, z]")
    out = []
    for a, v in zip("XYZ", mpos):
        try:
            f = float(v)
        except (TypeError, ValueError):
            raise PositionError(f"mpos {a}: not a number") from None
        if not math.isfinite(f) or not -TRAVEL_MM[a] <= f <= 0.0:
            raise PositionError(f"mpos {a} {f}: outside machine travel -{TRAVEL_MM[a]:g}..0")
        out.append(round(f, 3))
    return out
