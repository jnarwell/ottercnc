"""A solve in its own process gives the same plan as one in the server's, and can be stopped."""
import time

import pytest

from agentapi.tasks import Cancelled
from cam.tools import TOOLS
from intent import api, worker

SPEC = {"name": "w", "stock": {"x": 90, "y": 60, "z": 6, "material": "6061"}, "tools": ["102", "201"],
        "machine": "shapeoko-4xl", "features": [
            {"id": "a", "kind": "profile", "geometry": {"rect": [5, 5, 85, 55]}, "depth": 6,
             "intent": {"tolerance_mm": 0.11}, "options": {"side": "outside", "tabs": {"count": 4, "width": 6, "height": 1.5}}},
            {"id": "b", "kind": "pocket", "geometry": {"rect": [35, 25, 55, 40]}, "depth": 2, "intent": {"tolerance_mm": 0.11}}]}


@pytest.fixture
def no_fallback(monkeypatch):
    """A plan made in this process after all would pass every other check here."""

    def here(*a, **k):
        raise AssertionError("solved in the server's process")
    monkeypatch.setattr(api, "_solve", here)


def test_the_same_plan_and_its_progress(monkeypatch):
    seen = []
    here = api.solve(SPEC)
    monkeypatch.setattr(api, "_solve", None)   # the fallback would now fail
    apart = api.solve(SPEC, progress=lambda f, s="": seen.append(f), apart=True)
    assert here["jobs"] and api._stable(here) == api._stable(apart)
    assert here["profile_reads"] == apart["profile_reads"]
    assert seen and seen == sorted(seen)
    assert apart["plan_id"] in api._PLANS, "emit finds the plan without solving again"


def test_the_child_plans_with_the_shops_tools(monkeypatch, no_fallback):
    from dataclasses import replace
    monkeypatch.setitem(TOOLS, "zz9", replace(TOOLS["201"], key="zz9"))
    d = api.solve({**SPEC, "tools": ["zz9"]}, apart=True)
    assert {j["tool"] for j in d["jobs"]} == {"zz9"}


def test_cancel_ends_the_child(monkeypatch, no_fallback):
    procs = []
    popen = worker.subprocess.Popen
    monkeypatch.setattr(worker.subprocess, "Popen", lambda *a, **k: procs.append(popen(*a, **k)) or procs[-1])

    def stop(*_):
        raise Cancelled("cancelled")
    t = time.monotonic()
    with pytest.raises(Cancelled):
        api.solve(SPEC, progress=stop, apart=True)
    assert procs[0].poll() is not None and time.monotonic() - t < 20


def test_a_refusal_crosses_and_a_dead_child_falls_back(monkeypatch, capfd):
    monkeypatch.setattr(worker.sys, "executable", "/usr/bin/false")
    assert api.solve(SPEC, apart=True)["jobs"]
    assert "in the server's process" in capfd.readouterr().err
