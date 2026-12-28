"""A3: the tool library. Seeded from the shop's real cutters (cam/tools.py: one #102, three
uncoated #201 ...), editable (add, edit, measure, remove), with kinds flat / ball / V / chamfer /
drill. Plans choose from it, and a plan that would use a tool not in it is flagged."""
from __future__ import annotations

import pytest

from intent import toollib as TL

SHOP = {"101", "102", "201", "251", "302", "501", "502"}


def test_seed_is_the_shops_real_tools():
    lib = TL.seed()
    by = {t["key"]: t for t in lib}
    assert set(by) == SHOP
    assert by["102"]["count"] == 1
    assert by["201"]["count"] == 3 and by["201"]["coating"] == "uncoated"
    assert by["251"]["materials"] == ["Wood"]  # downcut, wood only
    for t in lib:
        assert t["source"]
        TL.validate(t)


def test_load_seeds_once_then_reads_the_file(tmp_path):
    p = tmp_path / "toollib.json"
    assert {t["key"] for t in TL.load(p)} == SHOP
    assert not p.exists()  # nothing written until the person changes something
    TL.update(p, "102", {"stickout_mm": 14.0})
    assert p.exists()
    assert next(t for t in TL.load(p) if t["key"] == "102")["stickout_mm"] == 14.0


def test_add_edit_measure_remove(tmp_path):
    p = tmp_path / "toollib.json"
    lib = TL.add(p, {"name": "1/4in chamfer mill", "kind": "chamfer", "dia_mm": 6.35, "flutes": 2,
                     "angle_deg": 90, "stickout_mm": 15, "coating": "TiN", "tool_material": "carbide"})
    new = lib[-1]
    assert new["key"] and new["key"] not in SHOP
    lib = TL.update(p, new["key"], {"flutes": 4})
    assert next(t for t in lib if t["key"] == new["key"])["flutes"] == 4
    lib = TL.measure(p, "102", {"dia_mm": 3.162, "runout_um": 8, "by": "jamie"})
    t = next(t for t in lib if t["key"] == "102")
    assert t["measured"]["dia_mm"] == 3.162 and t["measured"]["by"] == "jamie"
    assert TL.to_cam(t).dia == pytest.approx(3.162)  # the measured diameter is what plans use
    lib = TL.remove(p, new["key"])
    assert new["key"] not in {t["key"] for t in lib}


@pytest.mark.parametrize("bad", [
    {"kind": "router", "dia_mm": 3, "flutes": 2},
    {"kind": "flat", "dia_mm": -1, "flutes": 2},
    {"kind": "flat", "dia_mm": 3, "flutes": 0},
    {"kind": "vee", "dia_mm": 6, "flutes": 2},          # a V needs its angle
    {"kind": "flat", "dia_mm": 3, "flutes": 2, "coating": "unicorn"},
])
def test_bad_tools_are_refused_with_the_reason(tmp_path, bad):
    with pytest.raises(TL.ToolLibError):
        TL.add(tmp_path / "t.json", {"name": "x", **bad})


def test_plans_choose_from_the_library_for_the_material():
    lib = TL.seed()
    alu = TL.for_material(lib, "6061")
    assert "251" not in alu          # wood only
    assert {"102", "201"} <= set(alu)
    assert "251" in TL.for_material(lib, "pine")
    gone = [{**t, "count": 0} if t["key"] == "201" else t for t in lib]
    assert "201" not in TL.for_material(gone, "6061")  # none on the shelf


def test_missing_flags_tools_not_in_the_library():
    assert TL.missing(TL.seed(), ["102", "112", "201"]) == ["112"]


def test_library_tools_are_plannable(tmp_path):
    from cam.tools import TOOLS
    p = tmp_path / "toollib.json"
    lib = TL.add(p, {"key": "u-8mm", "name": "8 mm 3-flute", "kind": "flat", "dia_mm": 8.0, "flutes": 3,
                     "stickout_mm": 25})
    TL.sync(lib)
    assert TOOLS["u-8mm"].dia == 8.0 and TOOLS["u-8mm"].kind == "flat"


def test_http_library_and_the_solve_flag(tmp_path):
    from agentapi.testing import req, sim_app_server
    with sim_app_server(tmp_path) as (port, _app):
        code, out = req(port, "GET", "/api/tools")
        assert code == 200
        by = {t["key"]: t for t in out["tools"]}
        assert by["102"]["in_library"] and by["102"]["count"] == 1
        assert not by["112"]["in_library"]          # catalog, not on the shelf
        code, out = req(port, "POST", "/api/tools", {"tool": {"name": "1/8 drill", "kind": "drill", "dia_mm": 3.175,
                                                               "flutes": 2, "stickout_mm": 20}})
        assert code == 400 and "flute length" in out["error"]  # the reach check needs it (round 2, N3)
        code, out = req(port, "POST", "/api/tools", {"tool": {"name": "1/8 drill", "kind": "drill", "dia_mm": 3.175,
                                                               "flutes": 2, "stickout_mm": 20, "flute_len_mm": 15}})
        assert code == 200, out
        key = out["tool"]["key"]
        code, out = req(port, "PUT", f"/api/tools/{key}", {"coating": "TiN"})
        assert code == 200 and out["tool"]["coating"] == "TiN"
        code, out = req(port, "POST", "/api/tools/102/measure", {"dia_mm": 3.17, "by": "pytest"})
        assert code == 200 and out["tool"]["measured"]["dia_mm"] == 3.17
        code, out = req(port, "POST", "/api/tools/check", {"tools": ["102", "112"], "material": "6061"})
        assert code == 200 and out["missing"] == ["112"]
        assert "102" in out["for_material"]
        assert req(port, "DELETE", f"/api/tools/{key}")[0] == 200
        spec = {"name": "t", "machine": "shapeoko-4xl", "tools": ["112"],
                "stock": {"x": 40, "y": 30, "z": 4, "material": "6061"},
                "features": [{"id": "h", "kind": "pocket", "geometry": {"rect": [5, 5, 20, 15]}, "depth": 0.5,
                              "intent": {"tolerance_mm": 0.2, "finish": "rough"}}]}
        code, plan = req(port, "POST", "/api/intent/solve", {"job_spec": spec})
        assert code == 200, plan
        assert plan["not_in_library"] == ["112"]


@pytest.fixture(autouse=True)
def _catalog_back():
    yield
    TL.sync([])  # library tools and measured diameters out of the shared catalog


def test_a_tool_kept_for_one_machine(tmp_path):
    """General or per machine is a mark on the one list: a tool kept for a router is not offered to
    another, and is the shop's again when that machine is gone."""
    p = tmp_path / "t.json"
    TL.update(p, "102", {"machines": ["shapeoko"]})
    lib = TL.load(p)
    keys = lambda m, known: {t["key"] for t in TL.for_machine(lib, m, known)}  # noqa: E731
    assert "102" in keys("shapeoko", {"shapeoko", "nomad"})
    assert "102" not in keys("nomad", {"shapeoko", "nomad"})
    assert "102" in keys("nomad", {"nomad"})
    assert "102" in {t["key"] for t in TL.for_machine(lib, None)}
    with pytest.raises(TL.ToolLibError):
        TL.update(p, "102", {"machines": "shapeoko"})
