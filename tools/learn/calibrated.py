"""Has this machine been calibrated against the real machine at least once?

Jamie, 2026-12-27: programs for a simulated or unconnected machine may be saved, "but should get tags
which block run if the machine has not seen the calibration".

What counts, per kind of machine:
  router  one Learn test run on the real machine whose result a person accepted (history.jsonl), or
          recordings of the machine itself read in by learn.ingest. Reading the controller's settings
          does not count (configured numbers, nothing measured), and neither does a value marked
          "measured" in the profile: a library preset can carry another machine's measurements.
  Haas    its own control was read over the network (control.json). A control on this computer
          (127.0.0.1) is the simulator. The tool table is the one the program is checked against, so
          it is the last read that counts.

A simulator keeps its own copy of machines/ (gserve --sim), so its runs never reach these files.
Read only. Each function returns "" when calibrated, else why not and what to do.
"""
from __future__ import annotations

import ipaddress
from pathlib import Path

from learn import profile as P

READ_ONLY_TESTS = frozenset({"controller-settings"})
ROUTER_WHY = ("this machine has not been calibrated yet: run one measuring test from its plan in "
              "Machines (the travel check is the quickest) and accept the result")
HAAS_UNREAD = ("OtterCNC has not read the control on this Haas, so the T numbers and length offsets are not checked")
HAAS_SIM = "the tool table came from a simulated Haas, not the real control"


def is_this_computer(host: str) -> bool:
    h = str(host or "").strip().strip("[]").lower()
    if h == "localhost" or h.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


def _real_evidence(row: dict) -> bool:
    ev = row.get("evidence") or {}
    if row.get("key") is None:
        return False
    if row.get("actor") == "ingest":
        return bool(ev.get("file"))
    return bool(ev.get("test") and ev.get("approved_by") and ev["test"] not in READ_ONLY_TESTS)


def router_why(machine_id: str | None, root: Path | None = None) -> str:
    if not machine_id:
        return ROUTER_WHY
    try:
        rows = P.read_history(machine_id, root)
    except (OSError, ValueError):  # unreadable: not shown to be calibrated, so it does not run
        rows = []
    return "" if any(_real_evidence(r) for r in rows) else ROUTER_WHY


def haas_why(control: dict | None) -> str:
    host = str((control or {}).get("host") or "")
    if not host:
        return HAAS_UNREAD
    return HAAS_SIM if is_this_computer(host) else ""
