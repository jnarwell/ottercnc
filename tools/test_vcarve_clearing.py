"""A wide V-carve: a flat cutter clears the floor, the V-bit does the walls and what the flat cutter cannot reach, and
together they make the shape the V-bit alone would."""
import numpy as np
import pytest
from shapely.geometry import Polygon
import shapely

from cam.tools import TOOLS
from intent import api

SHAPE = [[10, 10], [90, 10], [90, 60], [62, 60], [62, 57], [40, 57], [40, 60], [10, 60]]
STAR = [[40, 25], [55, 32], [68, 24], [60, 42], [45, 45]]
D = 1.0


def _plan(tools, **kw):
    return api.solve({"name": "v", "stock": {"x": 100, "y": 70, "z": 6, "material": "mdf"}, "tools": tools,
                      "features": [{"id": "v", "kind": "vcarve", "geometry": {"polygon": SHAPE, "islands": [STAR]}, "depth": D,
                                    "intent": {"tolerance_mm": 0.3}, **kw}]})


def _heights(p, q):
    """The surface left at points q, each cutter with its own shape."""
    h = np.zeros(len(q))
    pts = shapely.points(q)
    for j in p["jobs"]:
        t = TOOLS[j["tool"]]
        path = np.array([m[:3] for m in j["path"]], float)
        for a, b in zip(path, path[1:]):
            if min(a[2], b[2]) >= 0:
                continue
            L = np.hypot(*(b - a)[:2])
            u = np.clip(((q - a[:2]) @ (b - a)[:2]) / L**2, 0, 1) if L > 1e-9 else np.zeros(len(q))
            d = np.hypot(*(q - (a[:2] + u[:, None] * (b - a)[:2])).T)
            z = a[2] + u * (b[2] - a[2]) + (d / t.vee_k() if t.kind == "vee" else 0)
            h = np.where(d <= t.r, np.minimum(h, z), h)
    return h


@pytest.fixture(scope="module")
def both():
    return _plan(["102", "301"]), _plan(["301"])


def test_the_flat_cutter_clears_and_the_v_bit_finishes(both):
    two, one = both
    assert two["ok"] and one["ok"]
    assert {j["tool"] for j in two["jobs"]} == {"102", "301"} and {j["tool"] for j in one["jobs"]} == {"301"}
    assert two["features"]["v"]["clearing"]["tool"] == "102"
    n = lambda p: sum(len(j["path"]) for j in p["jobs"] if j["tool"] == "301")  # noqa: E731
    length = lambda p: sum(np.hypot(a[0] - b[0], a[1] - b[1]) for j in p["jobs"] if j["tool"] == "301"  # noqa: E731
                           for a, b in zip(j["path"], j["path"][1:]))
    assert length(two) < 0.35 * length(one), (n(two), n(one))


def test_the_shape_is_the_one_asked_for(both):
    rng = np.random.default_rng(3)
    q = np.column_stack([rng.uniform(8, 92, 2500), rng.uniform(8, 62, 2500)])
    area = Polygon(SHAPE).difference(Polygon(STAR))
    d = shapely.distance(area.boundary, shapely.points(q))
    want = np.where(shapely.contains_xy(area, q[:, 0], q[:, 1]), -np.minimum(d / TOOLS["301"].vee_k(), D), 0.0)
    for p in both:
        e = _heights(p, q) - want
        assert e.min() > -0.03, "cut too deep"
        assert e.max() < 0.12, "left standing"


def test_a_small_carve_stays_one_tool():
    p = api.solve({"name": "v", "stock": {"x": 60, "y": 40, "z": 6, "material": "mdf"}, "tools": ["102", "301"],
                   "features": [{"id": "v", "kind": "vcarve", "geometry": {"rect": [10, 10, 24, 22]}, "depth": 1, "intent": {"tolerance_mm": 0.3}}]})
    assert p["ok"] and [j["tool"] for j in p["jobs"]] == ["301"]


def test_a_v_bit_alone_on_a_wide_floor_says_a_flat_cutter_would_help(both):
    two, one = both
    assert any("flat end mill" in w for w in one["warnings"]) and not any("flat end mill" in w for w in two["warnings"])
