"""Drilling (intent/drilling.py): which cycle a hole gets, what the drill maker's chart gives it, when
a hole stays helix-milled, and how a router runs a cycle Grbl 1.1 does not have."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from cam.posts.base import Drill, Program, ToolBlock
from cam.tools import RAPID_XY, RAPID_Z, SAFE_Z, TOOLS, Tool
from intent import drilling as D

SAMPLES = Path(__file__).parent / "studio" / "qa" / "samples"


# --- the cycle, by depth over diameter ------------------------------------------------------------

@pytest.mark.parametrize("depth, group, want", [
    (6.0, "Aluminium", ("G81", None)),          # under 1 D: one feed
    (13.2, "Aluminium", ("G81", None)),         # exactly 2 D: still G81
    (13.3, "Steel", ("G81", None)),             # 2 to 3 D in steel: G81 (CNCCookbook's <= 3 D)
    (19.05, "Aluminium", ("G73", 6.6)),         # 2.9 D in 6061: chip-breaking high-speed peck
    (19.8, "Aluminium", ("G73", 6.6)),          # exactly 3 D
    (19.9, "Steel", ("G83", 6.6)),              # past 3 D: full-retract peck, any material
    (40.0, "Aluminium", ("G83", 6.6)),
])
def test_the_cycle_follows_depth_over_diameter(depth, group, want):
    assert D.cycle_for(depth, 6.6, group) == want


def test_g99_unless_clamps_stand_by_the_stock():
    from intent.stack import Stack
    assert D.retract_for(None) == "r"
    assert D.retract_for(Stack(under="parallels", hold="vise")) == "r"
    assert D.retract_for(Stack(under="spoilboard", hold="clamps")) == "initial"


# --- the expanded cycle (what the router program carries) -----------------------------------------

def _c(cycle, peck=None, retract="r"):
    return D.Cycle(cycle, 10.0, 20.0, -12.0, SAFE_Z, 150.0, peck, retract)


def test_g81_expands_to_one_feed_and_a_rapid_back_to_r():
    mv = D.expand(_c("G81"))
    assert mv == [(10.0, 20.0, SAFE_Z, RAPID_XY), (10.0, 20.0, -12.0, 150.0), (10.0, 20.0, SAFE_Z, RAPID_Z)]


def test_g83_goes_back_to_r_after_every_peck_and_g73_only_backs_off():
    g83 = D.expand(_c("G83", 5.0))
    feeds = [m[2] for m in g83 if m[3] == 150.0]
    assert feeds == [-5.0, -10.0, -12.0]
    ups = [m[2] for m in g83 if m[3] == RAPID_Z]
    assert ups.count(SAFE_Z) == 3  # out of the hole after each peck (the last one is the final retract)
    assert (10.0, 20.0, -5.0 + D.RETRACT_CLEAR_MM, RAPID_Z) in g83  # back in to just above the last depth
    g73 = D.expand(_c("G73", 5.0))
    assert [m[2] for m in g73 if m[3] == 150.0] == [-5.0, -10.0, -12.0]
    assert [m[2] for m in g73 if m[3] == RAPID_Z].count(SAFE_Z) == 1  # only the final retract
    assert all(m[2] >= -12.0 for m in g73)


def test_g98_ends_at_the_clearance_plane():
    mv = D.expand(_c("G81", retract="initial"), clear=10.0)
    assert mv[-1][2] == 10.0


# --- the Grbl post: no canned cycles in Grbl 1.1, so the cycle is written as moves -----------------

def test_the_grbl_post_writes_a_cycle_as_straight_pecks():
    from cam.posts import get
    prog = Program("hole", 1, (ToolBlock(1, 3.0, 10000, (Drill("G83", ((5.0, 5.0), (15.0, 5.0)), -9.0, SAFE_Z,
                                                                 100.0, 3.0, "r"),)),))
    text = get("grbl").write(prog)
    assert "G83" not in text and "G80" not in text and "G81" not in text
    rows = [ln for ln in text.splitlines() if ln.startswith("G1")]
    zs = [float(w[1:]) for ln in rows for w in ln.split() if w.startswith("Z")]
    assert min(zs) == pytest.approx(-9.0)
    assert sum(1 for z in zs if z == pytest.approx(-9.0)) == 2  # both holes to full depth
    assert any("F100" in ln and "Z-3" in ln for ln in rows)    # the first peck at the drill's feed


# --- speeds from the chart, and the holes a drill may not make ------------------------------------

@pytest.fixture(scope="module")
def haas(tmp_path_factory):
    from intent import model as M
    from intent import profile as IP
    from intent import toollib as TL
    from learn import haas_learn as HL
    root = tmp_path_factory.mktemp("drill")
    lib = [TL.validate(e) for e in json.loads((SAMPLES / "haas_bracket.tools.json").read_text())]
    TL.sync(lib)
    HL.create_haas_machine("haas-vf-2", "Haas VF-2", "VF-2", "100.24.000.1012", root, generation="NGC")
    yield M.Machine.of(IP.load("haas-vf-2", root))
    TL.sync(TL.seed())


def _spec(**feat):
    from intent import spec as SP
    d = json.loads((SAMPLES / "haas_bracket.job_spec.json").read_text())
    f = next(x for x in d["features"] if x["kind"] == "bore")
    f.update({k: v for k, v in feat.items() if k != "tol"})
    if "tol" in feat:
        f["intent"]["tolerance_mm"] = feat["tol"]
    d["features"] = [f]
    s = SP.from_dict(d)
    return s, s.features[0]


def test_the_jobber_chart_gives_the_bracket_drill_its_speed_and_feed(haas):
    s = D.speeds(TOOLS["T8"], "6061", haas)
    # 214 SFM at 6.6 mm: 214 * 12 / (pi * 0.2598 in) = 3146 rpm; 0.0047 in/rev (the 6 mm row, low end)
    assert s.rpm == pytest.approx(3146, abs=2) and s.row.startswith("N22")
    assert s.fpr_mm == pytest.approx(0.0047 * 25.4)
    assert s.feed == pytest.approx(0.0047 * 25.4 * s.rpm, rel=1e-3)  # rpm shown rounded
    assert "Cobalt Jobber" in s.source
    assert D.speeds(TOOLS["T8"], "brass 360", haas).why.startswith("no drill data")


def test_a_through_hole_in_its_band_is_drilled_with_a_spot_first(haas):
    s, f = _spec()
    p = D.plan_hole(f, TOOLS["T8"], s, haas)
    assert not p["why"]
    assert p["cycle"] == "G73" and p["cyc"].peck == pytest.approx(6.6)
    assert p["spot"] == "T7" and p["spot_cyc"].cycle == "G81"
    assert p["cyc"].z == pytest.approx(-(19.05 + D.point_len(6.6, 135.0)))  # full diameter to the part's bottom


def test_a_tighter_hole_stays_milled(haas):
    s, f = _spec(tol=0.02)
    assert D.plan_hole(f, TOOLS["T8"], s, haas)["why"].startswith("tolerance")


def test_a_blind_hole_stays_milled(haas):
    s, f = _spec(depth=10.0)
    assert D.plan_hole(f, TOOLS["T8"], s, haas)["why"].startswith("blind hole")


def test_a_router_too_fast_for_the_drill_keeps_helix_milling():
    from intent import model as M
    from intent import profile as IP
    m = M.Machine.of(IP.seed_shapeoko_4xl())
    t = Tool("D66", "6.6 mm", "drill", 6.6, 2, 63.0,
             angle=135.0, tool_material="cobalt")
    s = D.speeds(t, "6061", m)
    assert s.why.startswith("spindle:") and "burn" in s.why
