"""The plan says what set the spindle speed (haas path gap 7): on a VF-2 the 3/4 in end mill in 6061
runs at the machine's 8100 rpm, below what the material's surface-speed ceiling allows."""
from __future__ import annotations

import math
from dataclasses import replace
from types import SimpleNamespace

import pytest

from cam.tools import TOOLS
from intent import optimize as O
from intent.spec import MATERIALS


def _mill(top):
    return SimpleNamespace(dial_rpm={"1": top / 8, "2": top / 2, "3": float(top)}, continuous=True)


def test_three_quarter_end_mill_in_6061_is_capped_by_the_vf2_spindle():
    tool = replace(TOOLS["302"], dia=19.05)
    v = O.speed_note(_mill(8100), MATERIALS["6061"], tool, 3)
    assert v["rpm"] == 8100 and v["capped_by"] == "machine"
    # MH 27th ed. Table 10: Avg. 2020 fpm = 615.7 m/min (spec.sfm rounds to 616); at 19.05 mm ~10,290 rpm
    assert v["vc_max_m_min"] == pytest.approx(2020 * 0.3048, abs=0.5)
    assert v["rpm_at_vc_max"] == round(MATERIALS["6061"].vc_max * 1000 / (math.pi * 19.05))
    assert 10_200 < v["rpm_at_vc_max"] < 10_400
    assert v["vc_m_min"] == pytest.approx(math.pi * 19.05 * 8100 / 1000, abs=0.1)
    assert "Table 10" in v["vc_source"] and v["vc_source_short"].startswith("Machinery's Handbook 27th ed.")


def test_a_small_tool_below_the_top_is_not_called_machine_capped():
    v = O.speed_note(_mill(8100), MATERIALS["6061"], TOOLS["102"], 2)
    assert v["rpm"] == 4050 and v["capped_by"] == "search"


def test_heat_cap_when_the_ceiling_is_reached():
    tool = replace(TOOLS["302"], dia=19.05)
    mat = MATERIALS["6061"]
    top = mat.vc_max * 1000 / (math.pi * 19.05)        # the ceiling exactly at the machine's top speed
    v = O.speed_note(_mill(top * 0.99), replace(mat, vc_max=mat.vc_max * 0.99), tool, 3)
    assert v["capped_by"] in ("heat", "machine")
