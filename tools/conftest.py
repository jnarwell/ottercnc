"""Shared test helpers: ports for servers the tests start, safe under pytest-xdist.

Servers started by tests use their own fixed ranges and never 8765 (the live app):
gserve --sim on 8830-8839, controllers.simserver on 8800-8809. Each xdist worker starts its
search at its own offset and takes the first port nothing is listening on, so workers do not
collide; a port is re-checked by the caller binding it (SimServer) or by the server failing to
start (gserve), never assumed.
"""
from __future__ import annotations

import os
import socket

GSERVE_SIM_PORTS = tuple(range(8830, 8840))


def worker_index() -> int:
    w = os.environ.get("PYTEST_XDIST_WORKER", "gw0")
    try:
        return int(w.removeprefix("gw"))
    except ValueError:
        return 0


def _in_use(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.2)
        if s.connect_ex(("127.0.0.1", port)) == 0:
            return True
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            return True
    return False


def ports_for_worker(ports: tuple[int, ...]) -> list[int]:
    """This worker's own ports first (no other worker's), then the rest: with a plain rotation, one
    busy port sent two workers to the same next one (Address already in use, 2026-12-27)."""
    n = max(1, int(os.environ.get("PYTEST_XDIST_WORKER_COUNT", "1") or 1))
    k = worker_index() % len(ports)
    own = [p for i, p in enumerate(ports) if i % n == k % n]
    return own + [p for p in ports[k:] + ports[:k] if p not in own]


def free_port(ports: tuple[int, ...] = GSERVE_SIM_PORTS) -> int:
    for p in ports_for_worker(ports):
        assert p != 8765
        if not _in_use(p):
            return p
    raise RuntimeError(f"no free port in {ports[0]}-{ports[-1]}")


# ---- added by the release export: tests that need the owner's private data are skipped here
import pytest as _pytest
from pathlib import Path as _Path

_PRIVATE = {line.split("#")[0].strip() for line in
            (_Path(__file__).with_name("private_data_tests.txt")).read_text().splitlines()
            if line.split("#")[0].strip()}


def pytest_collection_modifyitems(config, items):
    for item in items:
        if item.nodeid.split("/")[-1] in _PRIVATE:
            item.add_marker(_pytest.mark.skip(reason="needs private measurement data, not in the public tree"))
