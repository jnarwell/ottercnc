"""Imported holes the size of a standard screw clearance hole come in as clearance holes (haas path gap 8)."""
from __future__ import annotations

import pytest

from studioapi import clearance as CL
from studioapi import draft as D
from studioapi import features as F


@pytest.mark.parametrize("dia,label,std", [
    (5.5, "M5 clearance, normal fit", "ISO 273"),
    (6.6, "M6 clearance, normal fit", "ISO 273"),
    (6.604, "M6 clearance, normal fit", "ISO 273"),      # 0.260 in, the bracket's holes
    (3.4, "M3 clearance, normal fit", "ISO 273"),
    (9.0, "M8 clearance, normal fit", "ISO 273"),
    (0.281 * 25.4, "1/4 in clearance, normal fit", "ASME B18.2.8"),
    (0.266 * 25.4, "1/4 in clearance, close fit", "ASME B18.2.8"),
    (0.221 * 25.4, "#10 clearance, normal fit", "ASME B18.2.8"),
])
def test_standard_clearance_sizes_are_recognised(dia, label, std):
    r = CL.recognise(dia)
    assert r and r["label"] == label and r["standard"] == std


@pytest.mark.parametrize("dia", [6.0, 6.2, 10.2, 7.5, 25.5])
def test_other_sizes_are_not(dia):
    assert CL.recognise(dia) is None


def test_tolerance_is_half_the_iso_286_band():
    r = CL.recognise(6.6)          # medium series: H13; IT13 for 6 to 10 mm is 0.22 mm
    assert r["tolerance_mm"] == pytest.approx(0.11)
    r = CL.recognise(6.4)          # fine: H12, IT12 0.15
    assert r["tolerance_mm"] == pytest.approx(0.075)


def _spec(dia, **hole):
    return {"thickness": 10, "material": "6061", "outline": {"rect": [60, 40]},
            "holes": [{"x": 20, "y": 20, "dia": dia, "depth": 10, **hole}]}


def _hole(spec):
    return [f for f in D.build(spec, floor_mm=0.03)[1] if f["kind"] == "hole"][0]


def test_draft_imports_a_clearance_hole_with_its_tolerance_and_label():
    h = _hole(_spec(6.604))
    assert h["matters"] == "tolerance"
    assert h["intent"]["tolerance_mm"] == pytest.approx(0.11)
    assert h["recognised"]["label"] == "M6 clearance, normal fit"


def test_draft_keeps_todays_default_for_other_holes_and_for_marked_ones():
    plain = _hole(_spec(6.2))
    assert "recognised" not in plain and plain["matters"] == D.plannable("fit", 0.03)
    marked = _hole(_spec(6.6, matters="fit"))
    assert marked["matters"] == "fit" and "recognised" not in marked


def test_choosing_another_class_or_size_drops_the_label():
    h = _hole(_spec(6.6))
    assert "recognised" not in F._marked(h, {"matters": "fit"})
    assert F._marked(h, {"matters": "tolerance", "tolerance_mm": 0.05})["recognised"]
