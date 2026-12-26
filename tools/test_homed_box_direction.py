"""The homed box handles an axis that homes to its negative end (service.homed_box, home_end).

Before 2026-12-26 the box assumed every axis homes to its positive end (the Shapeoko's
back-right-top), so the X-Carve Pro, which homes front-left (Grbl $23=3), got an X and Y box
2 mm wide. Approved by Jamie 2026-12-26 with the condition that the Shapeoko's box is unchanged.
"""
from __future__ import annotations

import pytest

import service
from service import homed_box, home_end


@pytest.fixture
def travel():
    t = dict(service.TRAVEL_MM)
    yield service.TRAVEL_MM
    service.TRAVEL_MM.clear()
    service.TRAVEL_MM.update(t)


def test_shapeoko_box_is_unchanged(travel):
    travel.update({"X": 865.0, "Y": 456.0, "Z": 95.0})
    # the formula before this change, written out: (-travel + 2, min(home + 2, -1))
    for home in [(-3.0, -3.0, -3.0), (-1.0, -1.5, -2.0), (-0.2, -0.2, -0.2)]:
        want = {a: (-travel[a] + 2.0, min(home[i] + 2.0, -1.0)) for i, a in enumerate("XYZ")}
        assert homed_box(home) == want


def test_front_left_homing_gets_its_whole_travel(travel):
    travel.update({"X": 1219.2, "Y": 1219.2, "Z": 130.0})
    home = (-1217.2, -1217.2, -2.0)   # the X-Carve Pro's MPos after $H (its sim block, homing.mpos_after)
    assert [home_end(a, home[i]) for i, a in enumerate("XYZ")] == ["negative", "negative", "positive"]
    box = homed_box(home)
    assert box["X"] == pytest.approx((-1218.2, -2.0))
    assert box["Y"] == pytest.approx((-1218.2, -2.0))
    assert box["Z"] == pytest.approx((-128.0, -1.0))
    assert box["X"][1] - box["X"][0] > 1200, "the whole travel, not 2 mm"
    # never back into the switch: the home side's bound stays within 2 mm of where homing stopped
    assert box["X"][0] >= home[0] - 2.0
