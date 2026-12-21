"""A2: the materials library. Wood, sheet goods, plastics and FR4 next to the metals, each with
its constants and their source; uncited values are confidence "default" with a wide margin; the
measured 6061 values stay as they were."""
from __future__ import annotations

import pytest

from intent import spec as SP

NEW = ("hard maple", "red oak", "walnut", "pine", "mdf", "birch plywood", "acrylic", "hdpe", "delrin", "fr4",
       "brass 360")


def test_every_asked_material_is_in_the_library():
    for k in NEW:
        assert k in SP.MATERIALS, k


def test_6061_is_unchanged():
    m = SP.MATERIALS["6061"]
    assert (m.kt, m.vc_max, m.fz_scale, m.h_min) == (750.0, 1200.0, 1.0, 0.004)
    assert m.confidence != "default"


def test_every_material_names_its_source_and_uncited_ones_are_default_and_wide():
    for m in SP.MATERIALS.values():
        assert m.source and m.label and m.group
        assert m.confidence in ("measured", "estimated", "default")
        if "no citation" in m.source:
            assert m.confidence == "default"
            assert m.margin >= 0.5


def test_a_default_material_widens_the_force_model_and_says_so():
    from intent import model as M
    from intent.profile import MACHINES, load
    from cam.tools import TOOLS
    m = M.Machine.of(load("shapeoko-4xl", MACHINES))
    k = M.cut_k(m, SP.MATERIALS["hdpe"], TOOLS["102"])
    assert k.confidence == "default"
    assert k.rel_sigma >= SP.MATERIALS["hdpe"].margin
    k61 = M.cut_k(m, SP.MATERIALS["6061"], TOOLS["102"])
    assert k61.confidence != "default"


def test_the_draft_accepts_every_library_material():
    from studioapi import draft
    for k in SP.MATERIALS:
        draft.build({"thickness": 6, "material": k, "outline": {"rect": [40, 30]}})
    with pytest.raises(draft.DraftError):
        draft.build({"thickness": 6, "material": "unobtainium", "outline": {"rect": [40, 30]}})


def test_materials_route_lists_them(tmp_path):
    from agentapi.testing import req, sim_app_server
    with sim_app_server(tmp_path) as (port, _app):
        code, out = req(port, "GET", "/api/materials")
        assert code == 200
        keys = {m["key"] for m in out["materials"]}
        assert set(NEW) <= keys
        row = next(m for m in out["materials"] if m["key"] == "acrylic")
        assert row["confidence"] == "default" and "no citation" in row["source"]


def test_a_wood_job_plans_on_the_owners_profile():
    from intent import api
    spec = {"name": "w", "machine": "shapeoko-4xl", "tools": ["201"],
            "stock": {"x": 60, "y": 40, "z": 6, "material": "pine"},
            "features": [{"id": "p", "kind": "pocket", "geometry": {"rect": [10, 10, 40, 30]}, "depth": 2,
                          "intent": {"tolerance_mm": 0.2, "finish": "rough"}}]}
    out = api.optimize(spec)
    assert out["features"]["p"]["tried"] > 0
