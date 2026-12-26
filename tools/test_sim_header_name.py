"""The header's machine chip names the machine being simulated (studioapi follow_simulator).

The settings' this-server machine was stored when it was added, so after gserve --sim <other id>
or POST /api/sim/machine the header read "Shapeoko 4 XL (simulator)" while /api/machines listed
sim-shapeoko-5-pro-4x4 (found by the release session, 2026-12-26).
"""
from __future__ import annotations

import pytest

import service
from agentapi import simjobs
from agentapi.testing import req, sim_app_server
from simmachine import api as simapi, build


@pytest.fixture(autouse=True)
def keep_process_constants():
    t, st = dict(service.TRAVEL_MM), dict(service.STEP_MM)
    yield
    service.TRAVEL_MM.clear(); service.TRAVEL_MM.update(t)
    service.STEP_MM.clear(); service.STEP_MM.update(st)


@pytest.fixture
def sim(tmp_path, monkeypatch):
    import gserve
    monkeypatch.setattr(gserve, "ROOT", tmp_path)
    monkeypatch.setenv("STUDIO_SETTINGS", str(tmp_path / "settings.json"))
    with sim_app_server(tmp_path) as (port, app):
        app.machines_root = tmp_path / "machines"
        app.machines_root.mkdir()
        app.jobs_post_prefix = simjobs.SIM_PREFIX   # what simjobs.setup marks a --sim server with
        bench = build.bench_for(None)
        app.sim_bench, app.sim_id, app.sim_holder = bench, None, {"bench": bench}
        simapi.attach(app, bench)
        yield port, app
        simapi.stop_network(app)


def _here(port):
    _, st = req(port, "GET", "/api/studio/settings")
    ms = [m for m in st["machines"] if m["connection"]["kind"] == "this-server"]
    return st, ms


def _own(port):
    _, ms = req(port, "GET", "/api/machines")
    return ms[0]


def test_header_names_the_machine_being_simulated(sim):
    port, app = sim
    code, s = req(port, "POST", "/api/studio/machines", {"from": "this-server"})
    assert code == 200
    st, here = _here(port)
    assert [m["name"] for m in here] == ["Shapeoko 4 XL (simulator)"]
    code, cur = req(port, "POST", "/api/sim/machine", {"id": "shapeoko-5-pro-4x4"})
    assert code == 200, cur
    own = _own(port)
    assert own["id"] == "sim-shapeoko-5-pro-4x4"
    st, here = _here(port)
    assert len(here) == 1, "one machine is what this server drives"
    assert here[0]["name"] == "Shapeoko 5 Pro 4x4 (simulator)"
    assert st["active_machine"] == here[0]["id"], "the header shows the active machine"
    # and back: the chip follows again, without a second this-server entry
    code, _ = req(port, "POST", "/api/sim/machine", {"id": "haas-vf-2"})
    assert code == 200
    st, here = _here(port)
    assert [m["name"] for m in here] == ["Haas VF-2 (simulator)"]


def test_a_real_machine_entry_is_left_alone(sim):
    port, app = sim
    req(port, "POST", "/api/studio/machines", {"from": "this-server"})
    code, s = req(port, "POST", "/api/studio/machines", {"from": "library", "key": "longmill-mk2-30x30"})
    assert code == 200, s
    added = s["added"]
    req(port, "POST", "/api/sim/machine", {"id": "x-carve-pro-4x4"})
    st, here = _here(port)
    assert added in [m["id"] for m in st["machines"]], "a profile-only machine is not the simulator's"
    assert len(here) == 1


def test_a_size_is_named_by_its_size(sim):
    port, app = sim
    req(port, "POST", "/api/studio/machines", {"from": "this-server"})
    code, cur = req(port, "POST", "/api/sim/machine", {"preset": "shapeoko-5-pro-4x4", "config": {"size": "2x2"}})
    assert code == 200 and cur["id"] == "shapeoko-5-pro-2x2", cur
    _, here = _here(port)
    assert [m["name"] for m in here] == ["Shapeoko 5 Pro 2x2 (simulator)"]


def test_the_pick_is_remembered_for_the_next_bare_sim(sim, tmp_path):
    import gserve
    port, app = sim
    gserve._sim_remembered(app, ["--sim"], "x")   # wires remember only; not a bare --sim
    req(port, "POST", "/api/sim/machine", {"id": "x-carve-pro-4x4"})
    from studioapi import settings as St
    assert St.load(app)["sim_machine"] == {"id": "x-carve-pro-4x4", "options": []}
    req(port, "POST", "/api/sim/machine", {"id": "shapeoko-4-xl"})
    assert St.load(app)["sim_machine"] is None, "back to the default bench"
