"""A job whose material nobody chose is never planned as aluminium: it uses the person's usual one, or asks."""
from __future__ import annotations

import pytest

from agentapi.testing import AGENT, req, sim_app_server
from studioapi import features as FE
from studioapi.draft import apply, blank_doc

PART = {"thickness": 6, "outline": {"rect": [60, 40]}}


@pytest.fixture
def server(tmp_path, monkeypatch):
    import gserve
    monkeypatch.setattr(gserve, "ROOT", tmp_path)
    with sim_app_server(tmp_path) as (port, app):
        app.machines_root = tmp_path / "machines"
        app.machines_root.mkdir(exist_ok=True)
        req(port, "POST", "/api/studio/machines", {"from": "this-server"})
        yield port, app


def test_no_material_is_asked_for_not_guessed(server):
    port, _ = server
    assert req(port, "POST", "/api/jobs/p/draft", {"new": True, "draft": PART}, agent=AGENT)[0] == 200
    code, out = req(port, "GET", "/api/jobs/p/spec")
    assert code == 409 and "ask the person" in out["error"]
    code, _ = req(port, "POST", "/api/jobs/p/features", {"op": "job", "material": "mdf"}, agent=AGENT)
    assert code == 200
    code, out = req(port, "GET", "/api/jobs/p/spec")
    assert code == 200 and out["spec"]["stock"]["material"] == "mdf"


def test_the_usual_material_is_used_when_none_is_said(server):
    from studioapi import settings as SS
    port, app = server
    SS.update(app, {"material": "mdf"})
    assert req(port, "POST", "/api/jobs/p/draft", {"new": True, "draft": PART}, agent=AGENT)[0] == 200
    assert req(port, "GET", "/api/jobs/p/spec")[1]["spec"]["stock"]["material"] == "mdf"


def test_a_change_of_material_needs_a_new_plan():
    doc = apply(blank_doc("p", material="mdf"), PART)
    doc["job"]["stale"] = []
    out, job = FE.apply(doc, {"op": "job", "material": "walnut"})
    assert out["setups"][0]["stock"]["material"] == "walnut" and "plan" in job["stale"]
    with pytest.raises(ValueError):
        FE.apply(doc, {"op": "job", "material": "unobtainium"})
