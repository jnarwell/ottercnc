"""Tests for the plate CAM (tools/cam). Fast: small art, coarse where it does not matter.

    uv run pytest -q test_cam.py
"""
from __future__ import annotations

import json
import math

import numpy as np
import pytest
from shapely.geometry import LineString, Point, box

from cam import dfm, gcode, geom, jobs, ops, stocksim
from cam.tools import RAPID_XY, SAFE_Z, TOOLS

VEE, FLAT = TOOLS["301"], TOOLS["102"]
SMALL = geom.Stock(60, 25, 3.175)


@pytest.fixture(scope="module")
def plate():
    return jobs.nameplate("AB 3", SMALL, sub="CNC")


@pytest.fixture(scope="module")
def part():
    return jobs.testpart(geom.Stock(100, 60, 6.35))


@pytest.fixture(scope="module")
def cutout():
    st = geom.Stock(120, 50, 3.175)
    parts = [box(8, 8, 56, 42), box(64, 8, 112, 42)]
    return jobs.Job("cut", st, FLAT, [ops.profile("profile", parts, FLAT, st.z + 0.1, tabs=4)])


def _segs(job):
    return gcode.parse(gcode.write(job.name, job.moves(), ["test (nested) header; x"]))


# ------------------------------------------------------------------ G-code

def test_gcode_round_trip_same_points(plate, part):
    for job in (plate, part):
        segs = _segs(job)
        want, last = [], None
        for x, y, z, f in job.moves():
            p = (round(x, 3), round(y, 3), round(z, 3))
            if p != last:
                want.append(p)
                last = p
        got = [(round(s.x, 3), round(s.y, 3), round(s.z, 3)) for s in segs]  # the Z-only start is no segment
        assert got == want


def test_gcode_subset_only(plate):
    text = gcode.write(plate.name, plate.moves(), ["hdr"])
    body = [ln for ln in text.splitlines() if not ln.startswith("(")]
    assert body[0] == "G21 G90 G17 G94"
    assert body[1].startswith("G1 Z") and "X" not in body[1] and "Y" not in body[1]
    assert body[-1] == "M2"
    for ln in body[1:-1]:
        assert ln.startswith("G1 "), ln
        assert not any(w in ln for w in ("G0", "S", "T", "M3", "G54", "G92")), ln


def test_gcode_refuses_spindle_and_offsets():
    for bad in ("G1 Z1 F100\nM3 S10000", "G92 X0", "G1 Z1 F100\nT1 M6", "G55"):
        with pytest.raises(gcode.GcodeRefused):
            gcode.parse(bad)


# ------------------------------------------------------------------ gouge check

def test_gouge_check_passes_on_generated(plate, part, cutout):
    for job in (plate, part, cutout):
        for op in job.ops:
            assert dfm.gouges(op) == 0, op.name


def _shifted(op, dx):
    moved = [(x + dx, y, z, f) for x, y, z, f in op.moves]
    return ops.Op(op.name, op.tool, op.area, op.depth, moved, meta=op.meta)


def test_gouge_check_catches_bad_paths(plate, part, cutout):
    assert dfm.gouges(_shifted(plate.ops[0], 0.3)) > 100  # V-carve off the letters
    pocket = [op for op in part.ops if op.meta["kind"] == "pocket"][0]
    assert dfm.gouges(_shifted(pocket, 0.5)) > 10  # into the pocket wall / boss
    bore = part.ops[0]
    assert dfm.gouges(_shifted(bore, 0.2)) > 10
    assert dfm.gouges(_shifted(cutout.ops[0], 1.0)) > 10  # profile into the part


def test_gouge_check_catches_one_deep_sample():
    area = box(10, 10, 20, 12)  # 2 mm wide bar: centre may be 1 mm deep at most
    op = ops.Op("v", VEE, area, 0.4, [(15, 11, 1, 500), (15, 11, -0.2, 100), (16, 11, -1.2, 100)],
                meta={"kind": "vcarve"})
    assert dfm.gouges(op) > 0


# ------------------------------------------------------------------ bounds

def test_depth_and_stock_bounds(plate, part, cutout):
    for job in (plate, part, cutout):
        st = job.stock
        segs = _segs(job)
        assert min(s.z for s in segs) >= -(st.z + 0.3) - 1e-9
        assert max(s.z for s in segs) <= SAFE_Z + 1e-9
        for op in job.ops:
            if op.meta["kind"] == "profile":
                continue
            for x, y, z, _ in op.moves:
                if z < 0:
                    r = -z * VEE.vee_k() if op.tool.kind == "vee" else op.tool.r
                    assert r - 1e-6 <= x <= st.x - r + 1e-6 and r - 1e-6 <= y <= st.y - r + 1e-6


def test_no_rapid_feed_below_top(plate, part, cutout):
    for job in (plate, part, cutout):
        for a, b in zip(job.moves(), job.moves()[1:]):
            if b[2] < 0 and b[2] <= a[2]:
                assert b[3] <= job.tool.feed, (a, b)


def test_dfm_reports_ok(plate, part, cutout):
    for job in (plate, part, cutout):
        rep = dfm.check(job)
        assert rep.ok, rep.text()
        assert rep.cycle_s > 0


# ------------------------------------------------------------------ ramp rule

def test_ramp_rule_on_parsed_gcode(plate, part, cutout):
    """Every descent into material <= 3 deg, judged on a heightmap of the real G-code."""
    for job in (plate, part, cutout):
        bad, _ = stocksim.check(_segs(job), job.tool, job.stock)
        assert bad == [], bad[:3]


def test_ramp_moves_are_shallow(plate, part, cutout):
    """Every descending move longer than a Z step that ends below Z0 either ramps at
    <= 3 deg or is a vertical move ending at or above the floor already cut there."""
    tan3 = math.tan(math.radians(3.0))
    for job in (plate, part, cutout):
        m = job.moves()
        for a, b in zip(m, m[1:]):
            dz, run = a[2] - b[2], math.hypot(b[0] - a[0], b[1] - a[1])
            if b[2] < 0 and dz > 0.005 and run > 1e-6:
                assert dz <= run * tan3 + 0.002, (a, b)


def test_stocksim_catches_plunges():
    st = geom.Stock(60, 40, 3.175)
    bad, _ = stocksim.check([(20, 20, 3, 2000), (20, 20, -1, 120), (30, 20, -1, 600)], FLAT, st)
    assert len(bad) == 1 and bad[0].engaged == pytest.approx(1.0)
    # 10 deg ramp: caught
    bad, _ = stocksim.check([(5, 20, 1, 2000), (5, 20, 0, 500), (15, 20, -1.76, 120)], FLAT, st)
    assert bad
    # vertical drop into a slot already cut deeper: fine
    ok = [(5, 20, 1, 2000), (5, 20, 0, 500), (40, 20, -1.5, 120), (5, 20, -1.5, 600), (5, 20, 1, 500),
          (20, 20, 1, 2000), (20, 20, -1.0, 120)]
    assert stocksim.check(ok, FLAT, st)[0] == []
    # V-bit plunge
    bad, _ = stocksim.check([(20, 20, 1, 2000), (20, 20, -0.3, 100)], VEE, st)
    assert bad


# ------------------------------------------------------------------ V-carve levels

def test_vcarve_levels_cut_each_ring_once_per_needed_depth(monkeypatch):
    seen = []
    real = ops._vee_level

    def spy(p, todo, prev, allowed):
        seen.append((prev, [(d, id(r)) for d, r in todo]))
        return real(p, todo, prev, allowed)

    monkeypatch.setattr(ops, "_vee_level", spy)
    area = box(5, 5, 25, 8).union(box(5, 12, 25, 12.3))  # a 3 mm bar (flat floor) and a 0.3 mm line
    op = ops.vcarve("v", area, VEE, 0.4)
    rings = ops.vee_rings(area, VEE, 0.4, 0.1)
    targets = sorted(d for d, _ in rings)
    assert len(seen) == 2  # 0.4 deep with doc 0.25: passes at 0.2 and 0.4
    (p1, t1), (p2, t2) = seen
    assert p1 == 0 and p2 == pytest.approx(0.2)
    assert sorted(d for d, _ in t1) == sorted(min(d, 0.2) for d in targets)  # everything, capped
    assert sorted(d for d, _ in t2) == sorted(d for d in targets if d > 0.2 + 1e-9)  # only unfinished
    assert all(d > 0.2 for d, _ in t2)
    assert min(m[2] for m in op.moves) == pytest.approx(-0.4)
    shallow = [d for d in targets if d <= 0.2]
    assert shallow and max(shallow) <= 0.2  # the 0.3 mm line is done in pass 1, never recut


def test_vcarve_walls_meet_outline_at_surface(plate):
    """Simulated part: inside the letters (0.1 mm in) is cut, outside (0.15 mm out) is not."""
    _, hm = stocksim.check(plate.moves(), plate.tool, plate.stock, res=0.05)
    area = plate.ops[0].area
    X, Y = np.meshgrid(hm.cx, hm.cy, indexing="ij")
    import shapely
    inside = shapely.contains_xy(area.buffer(-0.1), X, Y)
    outside = ~shapely.contains_xy(area.buffer(0.15), X, Y) & np.isfinite(hm.h)
    assert (hm.h[inside] < -0.01).mean() > 0.97
    assert (hm.h[outside] == 0).all()


def test_vcarve_links_stay_inside_and_hops_stay_low(plate):
    for a, b in zip(plate.moves(), plate.moves()[1:]):
        if a[2] == b[2] and b[2] >= 0 and math.dist(a[:2], b[:2]) > 0.05:  # sideways in air
            assert b[2] in (ops.VEE_CLEAR_Z, SAFE_Z)


# ------------------------------------------------------------------ pocket, profile, bore

def test_pocket_links_retract_over_island(part):
    """A link below SAFE_Z never crosses the boss or leaves the reachable pocket."""
    pocket = [op for op in part.ops if op.meta["kind"] == "pocket"][0]
    reach = pocket.area.buffer(-FLAT.r + 0.02)
    for a, b in zip(pocket.moves, pocket.moves[1:]):
        if b[2] < SAFE_Z and (a[0], a[1]) != (b[0], b[1]) and min(a[2], b[2]) < 1:
            assert reach.contains(LineString([a[:2], b[:2]])), (a, b)


def test_pocket_clears_floor(part):
    _, hm = stocksim.check(part.moves(), FLAT, part.stock, res=0.1)
    pocket = [op for op in part.ops if op.meta["kind"] == "pocket"][0]
    import shapely
    X, Y = np.meshgrid(hm.cx, hm.cy, indexing="ij")
    inner = shapely.contains_xy(pocket.area.buffer(-FLAT.r), X, Y)
    assert np.allclose(hm.h[inner], -2.0, atol=1e-6)


def test_profile_tabs_and_through_cut(cutout):
    op = cutout.ops[0]
    _, hm = stocksim.check(op.moves, FLAT, cutout.stock, res=0.1)
    depth = cutout.stock.z + 0.1
    z_tab = -depth + 0.6

    def h(x, y):
        return hm.h[int(round((x - hm.x0) / hm.res)), int(round((y - hm.y0) / hm.res))]

    p = box(8, 8, 56, 42)
    for x, y in [(32, 8 - FLAT.r), (32, 42 + FLAT.r), (8 - FLAT.r, 25), (56 + FLAT.r, 25)]:  # mid-edge tabs
        assert h(x, y) == pytest.approx(z_tab, abs=1e-6)
    for x, y in [(20, 8 - FLAT.r), (45, 42 + FLAT.r), (8 - FLAT.r, 14), (56 + FLAT.r, 36)]:
        assert h(x, y) <= -cutout.stock.z, (x, y)
    # web between the two plates survives
    assert h(60, 25) == 0
    for a, b in zip(op.moves, op.moves[1:]):
        if min(a[2], b[2]) < 0:
            assert not p.buffer(FLAT.r - 0.02).intersects(LineString([a[:2], b[:2]]))


def test_bore_helix_ramp_angle(part):
    tan3 = math.tan(math.radians(3.0))
    for op in part.ops:
        if op.meta["kind"] != "bore":
            continue
        for a, b in zip(op.moves, op.moves[1:]):
            run, dz = math.hypot(b[0] - a[0], b[1] - a[1]), a[2] - b[2]
            if b[2] < 0 and dz > 0:
                assert run > 0 and dz <= run * tan3 + 1e-4


def test_ramp_loop_never_ends_in_a_plunge():
    """Tiny ring: the old 200-lap guard could stop short and drop straight down."""
    p = ops._Path(FLAT)
    ring = ops._Ring(Point(0, 0).buffer(0.3, quad_segs=4).exterior.coords)
    p.to(0.3, 0, 1, RAPID_XY)
    p.ramp_loop(ring, 0.0, 0.2, -2.0)
    tan3 = math.tan(math.radians(3.0))
    for a, b in zip(p.m[1:], p.m[2:]):
        if b[2] < a[2]:
            assert a[2] - b[2] <= math.hypot(b[0] - a[0], b[1] - a[1]) * tan3 + 1e-4
    assert p.m[-1][2] == pytest.approx(-2.0)


# ------------------------------------------------------------------ batch

def test_layout_grid():
    spots = jobs.layout(6, (100, 30), geom.Stock(220, 150, 3.175), gap=8, margin=5)
    assert len(spots) == 6
    boxes = [box(x, y, x + 100, y + 30) for x, y in spots]
    for i, a in enumerate(boxes):
        assert geom.Stock(220, 150, 3.175).outline().buffer(-5 + 1e-9).contains(a)
        for b in boxes[i + 1:]:
            assert a.distance(b) >= 8 - 1e-9


def test_nameplates_rejects_gap_too_small_for_cutout():
    with pytest.raises(ValueError, match="too small"):
        jobs.nameplates(["A"], (60, 20), geom.Stock(200, 100, 3.175), gap=3, margin=5, cutout="102")


def test_nameplates_batch_splits_sheets_and_builds(tmp_path):
    names = ["AB", "CD", "EF"]
    js = jobs.nameplates(names, (40, 20), geom.Stock(100, 35, 3.175), gap=8, margin=5, cutout="102")
    # 2 plates per sheet -> 2 sheets x (engrave + cutout)
    assert [j.name.split("-")[-1] for j in js] == ["engrave", "cutout"] * 2
    assert js[0].meta["names"] == ["AB", "CD"] and js[2].meta["names"] == ["EF"]
    res = jobs.build(js[2], root=tmp_path, png=False)
    d = tmp_path / res["dir"].split(str(tmp_path) + "/")[1]
    assert {"job.nc", "preview.svg", "dfm.txt", "job.json", "result.png"} <= {f.name for f in d.iterdir()}
    assert json.loads((d / "job.json").read_text())["dfm_ok"] is True
    gcode.parse((d / "job.nc").read_text())


def test_plate_text_shrinks_to_fit_and_refuses_tiny():
    area, _ = jobs.plate_art("JAMIE MARWELL", 60, 20)
    x0, y0, x1, y1 = area.bounds
    assert x0 >= jobs.TEXT_MARGIN - 1e-6 and x1 <= 60 - jobs.TEXT_MARGIN + 1e-6
    assert y0 >= jobs.TEXT_MARGIN - 1e-6 and y1 <= 20 - jobs.TEXT_MARGIN + 1e-6
    with pytest.raises(ValueError, match="too small"):
        jobs.plate_art("NAME", 80, 12)


def test_cli_parses_stock_and_rejects_bad():
    import argparse
    assert jobs._dims("150x40x3.175", 3) == (150, 40, 3.175)
    with pytest.raises(argparse.ArgumentTypeError):
        jobs._dims("150x40", 3)


# ------------------------------------------------------------------ first-cuts coupon

COUPON_STOCK = geom.Stock(80, 60, 3.01)


@pytest.mark.parametrize("tool", ["501", "301"])
def test_coupon_passes_dfm_and_has_the_four_depths(tool):
    job = jobs.coupon(COUPON_STOCK, tool=tool, origin=(10, 8))
    for op in job.ops:
        op.moves = gcode.simplify(op.moves)
    rep = dfm.check(job)
    assert rep.ok, rep.text()
    assert rep.cycle_s < 6 * 60
    lines = [op for op in job.ops if op.name.startswith("line")]
    depths = sorted(round(-min(m[2] for m in op.moves), 3) for op in lines
                    if "half" not in op.name)
    assert depths == [0.05, 0.10, 0.15, 0.20]
    half = [op for op in lines if "half" in op.name]
    assert len(half) == 1 and half[0].tool.feed == TOOLS[tool].feed / 2
    assert round(-min(m[2] for m in half[0].moves), 3) == 0.15
    # every line is 20 mm along X, ladder rows bottom->top in depth order, same rows for both tools
    ys = [op.moves[1][1] for op in lines]
    assert ys == sorted(ys) and ys[0] == 8 + jobs.COUPON_LADDER[0][1]
    for op in lines:
        xs = [m[0] for m in op.moves if m[2] < 0]
        assert max(xs) - min(xs) == pytest.approx(jobs.COUPON_LINE)
    # the whole job sits inside the coupon footprint
    x0, y0, x1, y1 = ops.union(*[op.area for op in job.ops]).bounds
    assert x0 >= 10 and y0 >= 8 and x1 <= 10 + jobs.COUPON_W and y1 <= 8 + jobs.COUPON_H
    assert jobs.COUPON_W <= 70 and jobs.COUPON_H <= 45


def test_coupon_columns_do_not_overlap_and_refuse_off_stock():
    a = ops.union(*[op.area for op in jobs.coupon(COUPON_STOCK, "501").ops])
    b = ops.union(*[op.area for op in jobs.coupon(COUPON_STOCK, "301").ops])
    assert a.distance(b) > 2.0
    with pytest.raises(ValueError, match="does not fit"):
        jobs.coupon(COUPON_STOCK, "501", origin=(40, 30))
    with pytest.raises(ValueError, match="columns"):
        jobs.coupon(COUPON_STOCK, "102")


def test_vline_ramps_then_returns_at_depth():
    t = TOOLS["501"]
    op = ops.vline("l", (0, 0), (20, 0), t, 0.2)
    below = [m for m in op.moves if m[2] < 0]
    assert min(m[2] for m in below) == pytest.approx(-0.2)
    for a, b in zip(op.moves, op.moves[1:]):
        if b[2] < 0 and b[2] < a[2]:  # every descent below the top face is a ramp
            assert (a[2] - b[2]) / math.hypot(b[0] - a[0], b[1] - a[1]) <= math.tan(math.radians(3))
    with pytest.raises(ValueError, match="too short"):
        ops.vline("l", (0, 0), (2, 0), t, 0.2)


def test_coupon_build_writes_map(tmp_path):
    res = jobs.build(jobs.coupon(COUPON_STOCK, "301"), root=tmp_path, png=False)
    d = tmp_path / res["dir"].split(str(tmp_path) + "/")[1]
    md = (d / "coupon.md").read_text()
    assert "HALF feed" in md and "Air cut" in md
    assert json.loads((d / "job.json").read_text())["dfm_ok"] is True


def test_slot_is_tool_wide_ramped_and_slow():
    """Witness slot (2026-12-19): a straight full-width slot whose width IS the tool's cutting
    diameter, ramped in (never plunged), out and back each pass, at the bore's slot feed."""
    t = TOOLS["102"]
    op = ops.slot("w", (0, 0), (15, 0), t, 1.5)
    below = [m for m in op.moves if m[2] < 0]
    assert min(m[2] for m in below) == pytest.approx(-1.5)
    assert max(m[1] for m in op.moves) == pytest.approx(0) == min(m[1] for m in op.moves)  # never leaves the line
    for a, b in zip(op.moves, op.moves[1:]):
        if b[2] < 0 and b[2] < a[2] - 1e-9:  # every descent into metal is a ramp
            assert (a[2] - b[2]) / math.hypot(b[0] - a[0], b[1] - a[1]) <= math.tan(math.radians(3))
        if b[2] < 0:
            assert b[3] <= t.feed * 0.6 + 1e-9  # full engagement: slot feed
    assert op.area.equals_exact(LineString([(0, 0), (15, 0)]).buffer(t.dia / 2), 1e-6)
    with pytest.raises(ValueError, match="too short"):
        ops.slot("w", (0, 0), (3, 0), t, 1.5)


def test_abba_layout_whole_steps_and_diagonal(tmp_path):
    """A1 B1 B2 A2 with A and B on opposite diagonals; every copy the same path shifted by
    whole 0.025 mm steps; witness slots start/end; nothing overlaps the 2026-12-18 cuts."""
    stock = geom.Stock(141.5, 169.9, 3.01, "6061")
    js = jobs.abba(stock)
    names = [j.name for j in js]
    assert names == ["witness-start", "testpart-A1-nocomp", "testpart-B1-comp",
                     "testpart-B2-comp", "testpart-A2-nocomp", "witness-end"]
    comp = {j.name: j.meta.get("comp") for j in js}
    assert comp["testpart-A1-nocomp"] is False and comp["testpart-B2-comp"] is True
    o = {j.name: j.meta["origin"] for j in js if j.name.startswith("testpart")}
    for k, v in o.items():
        for c in v:
            assert abs(round((c - 0.01) / 0.025) * 0.025 - (c - 0.01)) < 1e-9, (k, c)
    used = [box(6, 6, 50, 37), box(14, 55, 46, 85)]  # coupons + logo mark, 2026-12-18
    from shapely.ops import unary_union
    per_job = [unary_union([op.area for op in j.ops]) for j in js]
    for a in per_job:
        assert a.within(box(3, 3, 141.5 - 3, 169.9 - 3))
        assert all(a.distance(u) > 3 for u in used)
    for i, a in enumerate(per_job):
        for b in per_job[i + 1:]:
            assert a.distance(b) > 2


def test_dfm_gouge_check_knows_slots():
    t = TOOLS["102"]
    op = ops.slot("w", (5, 5), (20, 5), t, 1.0)
    assert dfm.gouges(op) == 0
    op.moves = op.moves + [(12, 5.3, -0.5, t.feed * 0.6)]  # off the centre line in metal
    assert dfm.gouges(op) >= 1


def test_leading_z_only_line_does_not_send_the_tool_to_work_x0_y0():
    """2026-12-19: every job's first point was work X0 Y0 at the safe Z (the writer's Z-only
    first line), so the lead-in crossed the work corner 3 mm above the plate."""
    from cam import gcode
    text = "G21 G90\nG1 Z3 F500\nG1 X40 Y50 F2000\nG1 Z-0.5 F120\n"
    segs = gcode.parse(text)
    assert (segs[0].x, segs[0].y, segs[0].z) == (40.0, 50.0, 3.0)
    assert all((s.x, s.y) != (0.0, 0.0) for s in segs)
    old = gcode.parse(text, phantom_origin=True)
    assert (old[0].x, old[0].y) == (0.0, 0.0) and len(old) == len(segs) + 1
