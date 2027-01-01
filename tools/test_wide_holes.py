"""A hole wider than twice the cutter is cleared to its floor. Until build 42 one helix went round the wall:
a blind hole kept a full-height core, the finishing move drove through it, and the plan said OK."""
import math
from dataclasses import replace

import numpy as np
import pytest

from cam import dfm, geom, ops, stocksim
from cam.tools import TOOLS
from intent import api


def _spec(dia, tools, tol=0.2):
    return {"name": "b", "stock": {"x": 60, "y": 60, "z": 6, "material": "mdf"}, "tools": tools,
            "features": [{"id": "h", "kind": "bore", "geometry": {"cx": 30, "cy": 30, "dia": dia}, "depth": 3,
                          "intent": {"tolerance_mm": tol}}]}


@pytest.mark.parametrize("dia,tool", [(6, "102"), (6.4, "102"), (8, "102"), (12, "102"), (20, "102"), (30, "201")])
def test_blind_hole_is_cut_to_its_floor(dia, tool):
    p = api.solve(_spec(dia, [tool]))
    assert p["ok"], p["errors"]
    hm = stocksim.Heightmap(geom.Stock(60, 60, 6), res=0.1)
    for j in p["jobs"]:
        for a, b in zip(j["path"], j["path"][1:]):
            hm.sweep_flat(a[:3], b[:3], TOOLS[j["tool"]].dia / 2)
    X, Y = np.meshgrid(hm.cx, hm.cy, indexing="ij")
    d = np.hypot(X - 30, Y - 30)
    assert hm.h[d < dia / 2 - 0.2].max() <= -2.95
    stock = (X > 0.1) & (X < 59.9) & (Y > 0.1) & (Y < 59.9)
    assert hm.h[stock & (d > dia / 2 + 0.2)].min() >= -1e-6      # and nothing outside the hole


def test_a_helix_that_would_leave_a_core_is_refused():
    with pytest.raises(ValueError, match="clear it as a pocket"):
        ops.bore("h", 30, 30, 12, TOOLS["102"], 3)


def test_check_catches_material_left_standing():
    t = replace(TOOLS["102"], doc=1.0)
    st = geom.Stock(60, 60, 6)
    op = ops.bore("h", 30, 30, 6, t, 3)
    _, hm = stocksim.check(op.moves, t, st)
    assert dfm.left_standing(op, hm) == 0
    wide = replace(op, area=op.area.centroid.buffer(8))     # the same ring, called a 16 mm hole
    assert dfm.left_standing(wide, hm) == pytest.approx(math.pi * (7.8 ** 2 - 3 ** 2), rel=0.05)
