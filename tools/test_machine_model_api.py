"""GET /api/studio/machines/<id>/model: which 3D model the viewport draws (studioapi machine_model)."""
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
        app.jobs_post_prefix = simjobs.SIM_PREFIX
        bench = build.bench_for(None)
        app.sim_bench, app.sim_id, app.sim_holder = bench, None, {"bench": bench}
        simapi.attach(app, bench)
        yield port, app
        simapi.stop_network(app)


def test_the_simulator_entry_names_the_simulated_machine(sim):
    port, _ = sim
    _, s = req(port, "POST", "/api/studio/machines", {"from": "this-server"})
    req(port, "POST", "/api/sim/machine", {"id": "x-carve-pro-4x4"})
    _, st = req(port, "GET", "/api/studio/settings")   # the entry follows the simulator
    code, m = req(port, "GET", f"/api/studio/machines/{st['active_machine']}/model")
    assert code == 200 and m["model3d"] == "x-carve-pro-4x4" and m["from"] == "simulator", m


def test_a_library_size_draws_its_models_file(sim):
    port, _ = sim
    code, s = req(port, "POST", "/api/studio/machines", {"from": "library", "key": "longmill-mk2-30x30", "config": {"size": "48x30", "spindle": "makita", "addons": ["none"]}})
    assert code == 200, s
    code, m = req(port, "GET", f"/api/studio/machines/{s['added']}/model")
    assert code == 200 and m["model3d"] == "longmill-mk2-30x30", m
    assert m["preset"] == "longmill-mk2-48x30", "the size's own machine"


def test_a_machine_with_no_preset_has_no_model(sim):
    port, _ = sim
    code, s = req(port, "POST", "/api/studio/machines", {"from": "library", "key": "template-router"})
    assert code == 200, s
    code, m = req(port, "GET", f"/api/studio/machines/{s['added']}/model")
    assert code == 200 and m == {}, m
