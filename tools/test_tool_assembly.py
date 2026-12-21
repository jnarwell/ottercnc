"""Machinist review 3: the tool assembly. A tool in the library is held by something (router
collet, ER collet, shrink fit, other) at a stick-out, with a runout; Learn results and measurements
attach to that assembly. Records written before this keep working (holder: the machine's collet).
Review 4: the helix angle is recorded only."""
from __future__ import annotations

import json

import pytest

from cam.tools import TOOLS
from intent import model as M
from intent import toollib as TL
from intent import toolsapi
from intent.profile import seed_shapeoko_4xl


@pytest.fixture(autouse=True)
def _restore_tools():
    yield
    TL.sync([])


def test_old_records_load_with_the_machines_collet(tmp_path):
    p = tmp_path / "toollib.json"
    old = [{k: v for k, v in e.items() if k not in ("holder", "helix_deg", "learn")} for e in TL.seed()]
    p.write_text(json.dumps({"version": 1, "tools": old}))
    lib = TL.load(p)
    assert all(e["holder"] == "router-collet" and e["helix_deg"] is None and e["learn"] == {} for e in lib)


def test_holder_and_helix_are_validated(tmp_path):
    p = tmp_path / "toollib.json"
    lib = TL.update(p, "201", {"holder": "er-collet", "helix_deg": 35})
    e = next(t for t in lib if t["key"] == "201")
    assert e["holder"] == "er-collet" and e["helix_deg"] == 35.0
    with pytest.raises(TL.ToolLibError, match="holder"):
        TL.update(p, "201", {"holder": "vise"})
    with pytest.raises(TL.ToolLibError, match="helix"):
        TL.update(p, "201", {"helix_deg": 80})


def test_helix_has_no_effect_on_the_plan(tmp_path):
    p = tmp_path / "toollib.json"
    m = M.Machine.of(seed_shapeoko_4xl())
    TL.sync(TL.load(p))
    before = M.tool_compliance(m, "201").value, M.fz_max(TOOLS["201"], _mat())
    TL.sync(TL.update(p, "201", {"helix_deg": 45}))
    assert TOOLS["201"].helix_deg == 45.0
    assert (M.tool_compliance(m, "201").value, M.fz_max(TOOLS["201"], _mat())) == before


def _mat():
    from intent import spec as SP
    return SP.from_dict({"name": "s", "machine": "shapeoko-4xl", "tools": ["201"],
                         "stock": {"x": 10, "y": 10, "z": 3, "material": "6061"},
                         "features": [{"id": "p", "kind": "pocket", "geometry": {"rect": [1, 1, 5, 5]},
                                       "depth": 1.0}]}).material


def test_measurements_accumulate_on_the_assembly(tmp_path):
    p = tmp_path / "toollib.json"
    TL.measure(p, "201", {"runout_um": 12})
    lib = TL.measure(p, "201", {"stickout_mm": 22})
    meas = next(t for t in lib if t["key"] == "201")["measured"]
    assert meas["runout_um"] == 12.0 and meas["stickout_mm"] == 22.0  # the second does not erase the first
    TL.sync(lib)
    assert TOOLS["201"].runout_um == 12.0 and TOOLS["201"].stickout_mm == 22.0


def test_a_learn_result_attaches_at_the_stickout_it_was_measured_at(tmp_path):
    p = tmp_path / "toollib.json"
    TL.sync(TL.attach_learn(p, "201", "deflection_tool_mm_per_n", 2.5e-4, 19.0, "learn:deflection-tool s1"))
    info = M.tool_compliance(M.Machine.of(seed_shapeoko_4xl()), "201")
    assert info.value == pytest.approx(2.5e-4) and info.confidence == "measured"
    # move the tool in the collet: the measurement no longer describes it, so the estimate is back
    TL.sync(TL.update(p, "201", {"stickout_mm": 30.0}))
    info = M.tool_compliance(M.Machine.of(seed_shapeoko_4xl()), "201")
    assert info.confidence == "estimated" and info.value == pytest.approx(1.4e-4 * (30 / 20) ** 3)


def test_learn_is_not_writable_through_a_plain_edit(tmp_path):
    p = tmp_path / "toollib.json"
    lib = TL.update(p, "201", {"learn": {"deflection_tool_mm_per_n": {"value": 1e-9, "stickout_mm": 19}}})
    assert next(t for t in lib if t["key"] == "201")["learn"] == {}


def test_an_accepted_deflection_test_attaches_to_the_tool_in_the_library(tmp_path):
    p = tmp_path / "toollib.json"
    session = {"id": "s7", "test_id": "deflection-tool", "context": {"tool": "201"},
               "decision": {"accepted": ["deflection_tool_mm_per_n"]},
               "proposals": [{"key": "deflection_tool_mm_per_n",
                              "after": {"value": {"102": 9.2e-4, "201": 2.1e-4}, "confidence": "measured"}}]}
    toolsapi.attach_from_learn(p, session)
    e = next(t for t in TL.load(p) if t["key"] == "201")
    rec = e["learn"]["deflection_tool_mm_per_n"]
    assert rec["value"] == pytest.approx(2.1e-4) and rec["stickout_mm"] == 19.0 and "s7" in rec["source"]
    assert next(t for t in TL.load(p) if t["key"] == "102")["learn"] == {}


def test_the_listing_carries_the_assembly():
    row = toolsapi._lib_row(TL.validate({**next(t for t in TL.seed() if t["key"] == "201"), "holder": "shrink-fit"}))
    assert row["holder"] == "shrink-fit" and "helix_deg" in row and "learn" in row
