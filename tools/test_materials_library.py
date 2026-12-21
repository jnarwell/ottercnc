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
    # vc_max 1200 -> 616: owner's MH basis 2026-12-21, MH 27 Table 10 p. 1044 uncoated carbide Avg. 2020 fpm
    assert (m.kt, m.vc_max, m.fz_scale, m.h_min) == (750.0, 616, 1.0, 0.004)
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


# ---------------------------------------------------------------- cited values (2026-12-21)

ADDED = ("6082", "7075", "2024", "5052", "mic-6", "bronze 932", "copper c110", "12l14 steel", "1045 steel",
         "4140 annealed", "4140 prehard", "a2 annealed", "d2 annealed", "o1 annealed", "grey cast iron",
         "303 stainless", "316 stainless", "ti-6al-4v", "black cherry", "white ash", "beech", "yellow-poplar",
         "basswood", "ptfe")
CITED = ("Machinery's Handbook", "ISCAR", "Harvey Tool", "AXYZ", "Goli et al.", "Curti et al.")
# sane ranges per group: kt N/mm^2, vc_max m/min, fz_scale, h_min mm
RANGES = {"Aluminium": ((400, 1000), (200, 2000), (0.5, 1.5), (0.001, 0.01)),
          "Copper alloys": ((400, 2500), (100, 1000), (0.3, 1.5), (0.001, 0.01)),
          "Steel": ((800, 3000), (30, 300), (0.1, 1.2), (0.002, 0.02)),
          "Metals": ((1000, 3000), (30, 200), (0.1, 1.0), (0.002, 0.02)),
          "Wood": ((10, 200), (500, 3000), (1.0, 4.0), (0.005, 0.05)),
          "Plastics": ((10, 300), (100, 1000), (0.5, 4.0), (0.005, 0.05)),
          "Composites": ((100, 600), (50, 500), (0.2, 2.0), (0.001, 0.02))}


def test_the_added_materials_are_in_the_library():
    for k in ADDED:
        assert k in SP.MATERIALS, k
        assert SP.MATERIALS[k].key == k


def test_every_estimated_material_cites_a_real_source_for_kt():
    for m in SP.MATERIALS.values():
        assert m.source.strip(), m.key
        if m.confidence == "estimated":
            assert SP.NO_CITE not in m.source and "no citation" not in m.source, m.key
            assert any(c in m.source for c in CITED), m.key
        else:
            assert m.confidence == "default" and SP.NO_CITE in m.source and m.margin >= SP.DEFAULT_MARGIN, m.key


def test_values_sit_in_sane_ranges_per_group():
    for m in SP.MATERIALS.values():
        assert m.group in RANGES, (m.key, m.group)
        (k0, k1), (v0, v1), (f0, f1), (h0, h1) = RANGES[m.group]
        assert k0 <= m.kt <= k1, (m.key, m.kt)
        assert v0 <= m.vc_max <= v1, (m.key, m.vc_max)
        assert f0 <= m.fz_scale <= f1, (m.key, m.fz_scale)
        assert h0 <= m.h_min <= h1, (m.key, m.h_min)
        assert 0.0 < m.margin <= 1.0, m.key


def test_conversions_reproduce_the_documented_figures():
    # MH Kp ratio to 'Aluminum, rolled (hard)' 0.33 -> 6061's 750
    assert SP.kt_mh(0.33) == 750 and SP.MATERIALS["1018 steel"].kt == SP.kt_mh(0.69) == 1568
    # ISCAR ratio to 'wrought, hardenable' 800 / 0.25 at H_REF; inside aluminium mc is equal
    assert SP.kt_iscar(800, 0.25) == 750 and SP.kt_iscar(700, 0.25) == 656
    assert SP.kt_iscar(2150, 0.20) == pytest.approx(1735, abs=1)
    # Harvey chip-load ratio: the 6061 row over itself is 1
    assert SP.fz_harvey(SP._HARVEY_AL) == 1.0
    assert SP.sfm(300) == 91
    # wood scales with density (Curti 2021): maple and oak share SG 0.63
    assert SP.MATERIALS["hard maple"].kt == SP.MATERIALS["red oak"].kt
    assert SP.MATERIALS["pine"].kt < SP.MATERIALS["walnut"].kt < SP.MATERIALS["hard maple"].kt


def test_the_harder_steels_need_more_force_than_the_softer():
    kt = {k: SP.MATERIALS[k].kt for k in ("12l14 steel", "1018 steel", "1045 steel", "4140 prehard", "a2 annealed")}
    assert kt["12l14 steel"] < kt["1018 steel"] < kt["1045 steel"] < kt["4140 prehard"] <= kt["a2 annealed"]


def test_machinerys_handbook_is_the_basis_and_every_exception_says_so():
    metals = [m for m in SP.MATERIALS.values() if m.group in ("Aluminium", "Copper alloys", "Steel", "Metals")]
    for m in metals:
        kt_part = m.source.split("vc_max")[0]
        assert "Machinery's Handbook" in kt_part or "MH has no row" in kt_part or m.key == "6061", m.key
        if "Harvey Tool" in m.source:   # the speed / chip-load fallback is always explained
            assert "MH has no row" in m.source or "no end-milling data" in m.source, m.key
    # the MH milling rule: vc = Avg. speed, fz = Opt. feed / aluminium's 15
    assert SP.sfm(735) == SP.MATERIALS["1018 steel"].vc_max == 224
    assert SP.MATERIALS["1018 steel"].fz_scale == SP.fz_mh(7) == 0.47
    assert SP.MATERIALS["7075"].vc_max == SP.MATERIALS["6061"].vc_max


def test_edge_model_and_learn_read_the_library():
    import edge_model
    for k, kt in edge_model.KT.items():
        assert kt == SP.MATERIALS[k].kt, k
