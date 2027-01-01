"""Planner input the page and Claude send: a shape's openings stay standing under a V-bit, and a chamfer's
width is read wherever it is written."""
import pytest

from intent import api, spec as SP

RING = [[10, 10], [50, 10], [50, 50], [10, 50]]
HOLE = [[20, 20], [40, 20], [40, 40], [20, 40]]


def _job(f, tools):
    return {"name": "v", "stock": {"x": 60, "y": 60, "z": 6, "material": "mdf"}, "tools": tools, "features": [f]}


def test_vcarve_leaves_a_shapes_opening_standing():
    f = {"id": "v", "kind": "vcarve", "geometry": {"polygon": RING, "islands": [HOLE]}, "depth": 1,
         "intent": {"tolerance_mm": 0.3}}
    p = api.solve(_job(f, ["301"]))
    assert p["ok"], p["errors"]
    low = [q for j in p["jobs"] for q in j["path"] if q[2] < -0.01 and 20.05 < q[0] < 39.95 and 20.05 < q[1] < 39.95]
    assert low == []


@pytest.mark.parametrize("kind", ["profile", "face"])
def test_islands_are_refused_where_they_mean_nothing(kind):
    f = {"id": "v", "kind": kind, "geometry": {"polygon": RING, "islands": [HOLE]}, "depth": 1}
    with pytest.raises(SP.SpecError):
        SP.from_dict(_job(f, ["201"]))


def test_chamfer_width_on_the_geometry_is_read():
    f = {"id": "c", "kind": "chamfer", "geometry": {"polygon": RING, "width": 1.0}, "depth": 1.0}
    assert SP.from_dict(_job(f, ["301"])).features[0].options["width"] == 1.0
