"""Unit tests for tools/prior_art (behaviour reimplemented from other senders' reports).
Each test names the report it guards against. No machine, no ports."""
import json
import math

import pytest

from cam.gcode import Seg, parse
from jobrun import translate
import resume as recovery  # the one resume implementation (prior_art/recovery.py was merged into it)
from prior_art import calib, estimate, heightmap, joblint, macros, modal, probing
from prior_art.heightmap import Grid, HeightMap, HeightMapError

ZERO = {"X": -400.0, "Y": -200.0, "Z": -60.0}


def tilted(grid, a=0.0, bx=0.002, cy=-0.001):
    """A plate 0.3-0.6 mm out of flat across a job, like 2026-12-19's."""
    return heightmap.from_function(grid, lambda x, y: a + bx * (x - grid.x0) + cy * (y - grid.y0))


# ------------------------------------------------------------------ heightmap
def test_grid_covers_the_rectangle_with_corners_and_serpentine_order():
    g = heightmap.plan_grid(-400, -200, -250, -100, 50)
    assert (g.nx, g.ny) == (4, 3)
    assert g.node(0, 0) == (-400, -200) and g.node(3, 2) == (-250, -100)
    order = g.order()
    assert order[:4] == [(0, 0), (1, 0), (2, 0), (3, 0)] and order[4:8] == [(3, 1), (2, 1), (1, 1), (0, 1)]


@pytest.mark.parametrize("args", [(0, 0, 10, 10, 0), (0, 0, 10, 10, -1)])
def test_bad_spacing_refused(args):
    with pytest.raises(HeightMapError):
        heightmap.plan_grid(*args)


def test_too_many_nodes_refused():
    with pytest.raises(HeightMapError, match="limit"):
        heightmap.plan_grid(0, 0, 1000, 1000, 10)


def test_bilinear_is_exact_on_a_plane_and_clamped_outside_bcnc_954():
    g = heightmap.plan_grid(-400, -200, -300, -100, 25)
    hm = tilted(g)
    for x, y in [(-400, -200), (-333.3, -150.1), (-300, -100), (-371.2, -188.8)]:
        assert hm.height(x, y) == pytest.approx(0.002 * (x + 400) - 0.001 * (y + 200), abs=1e-12)
    # far outside: the edge height, not the slope carried on (bCNC #954)
    assert hm.height(-100, -150) == pytest.approx(hm.height(-300, -150))
    assert hm.height(-1000, -1000) == pytest.approx(hm.height(-400, -200))


def test_negative_coordinates_and_zero_column_bcnc_599_1233():
    g = Grid(-10, -10, 10, 10, 3, 3)
    hm = HeightMap(g, ((0.1, 0.2, 0.3), (0.4, 0.5, 0.6), (0.7, 0.8, 0.9)))
    assert hm.height(0, 0) == pytest.approx(0.5)  # the X=0 column keeps its sign
    assert hm.height(-10, -10) == pytest.approx(0.1) and hm.height(10, 10) == pytest.approx(0.9)


def test_wild_map_refused_as_a_bad_probe():
    g = Grid(0, 0, 10, 10, 2, 2)
    with pytest.raises(HeightMapError, match="re-probe"):
        HeightMap(g, ((0.0, 0.0), (0.0, -4.0)))
    with pytest.raises(HeightMapError, match="non-finite"):
        HeightMap(g, ((0.0, 0.0), (0.0, math.nan)))


def test_reports_parse_and_refuse_a_miss_bcnc_1813_and_wrong_node_cncjs_78b682():
    g = Grid(0, 0, 10, 10, 2, 2)
    reps = [f"[PRB:{x:.3f},{y:.3f},{-5 - 0.01 * x:.3f}:1]" for x, y in (g.node(i, j) for i, j in g.order())]
    hm = heightmap.from_reports(g, reps)
    assert hm.z[0][1] == pytest.approx(-5.1)
    miss = list(reps)
    miss[2] = "[PRB:10.000,10.000,-15.000:0]"
    with pytest.raises(HeightMapError, match="found no surface"):
        heightmap.from_reports(g, miss)
    off = list(reps)
    off[1] = "[PRB:9.000,0.000,-5.100:1]"
    with pytest.raises(HeightMapError, match="touched at"):
        heightmap.from_reports(g, off)
    with pytest.raises(HeightMapError, match="mm only"):
        heightmap.from_reports(g, reps, units="in")  # CNCjs #1070


def test_map_round_trips_through_json_and_refuses_inches():
    g = Grid(-5, -5, 5, 5, 2, 3)
    hm = tilted(g)
    back = HeightMap.from_json(hm.to_json())
    assert back == hm
    bad = json.loads(hm.to_json())
    bad["units"] = "in"
    with pytest.raises(HeightMapError):
        HeightMap.from_json(json.dumps(bad))


def test_plane_fit_reports_tilt_and_residual():
    g = Grid(0, 0, 200, 100, 5, 3)
    hm = tilted(g, bx=0.0015, cy=0.0)  # 0.3 mm over 200 mm
    p = hm.plane()
    assert p["tilt_mm_per_m"] == pytest.approx(1.5, abs=1e-9)
    assert p["range_mm"] == pytest.approx(0.3) and p["residual_range_mm"] == pytest.approx(0.0, abs=1e-9)


def _job_segs():
    return parse("G21 G90\nG0 Z3\nG0 X0 Y0\nG1 Z-0.2 F300\nG1 X100 F1200\nG1 Y80\nG1 X0\nG0 Z3\n")


def test_apply_follows_the_surface_and_splits_long_moves():
    g = heightmap.plan_grid(-410, -210, -290, -110, 20)
    hm = tilted(g)
    segs = _job_segs()
    out = heightmap.apply(segs, hm, ZERO, max_seg_mm=2.0)
    ref = hm.height(ZERO["X"], ZERO["Y"])
    assert {s.line for s in out.segs} == {s.line for s in segs}  # every piece keeps its source line
    cut = [s for s in out.segs if s.line in (5, 6, 7)]
    assert len(cut) >= 50 + 40 + 50  # 100/2 + 80/2 + 100/2 pieces
    for s in cut:
        want = -0.2 + hm.height(s.x + ZERO["X"], s.y + ZERO["Y"]) - ref
        assert s.z == pytest.approx(want, abs=1e-9)
        assert max(abs(s.x), abs(s.y)) <= 100 + 1e-9
    assert out.added > 0 and out.max_dz > 0 > out.min_dz


def test_apply_never_starts_from_an_uncommanded_origin_bcnc_603():
    g = Grid(-450, -250, -250, -50, 3, 3)
    hm = tilted(g)
    segs = [Seg(50, 50, 3, 2000, 2, rapid=True), Seg(60, 50, 3, 2000, 3, rapid=True)]
    out = heightmap.apply(segs, hm, ZERO, max_seg_mm=1.0)
    assert (out.segs[0].x, out.segs[0].y) == (50, 50)  # no pieces from X0 Y0 to the first point


def test_apply_corrects_pure_plunges_bcnc_953():
    g = Grid(-450, -250, -250, -50, 3, 3)
    hm = tilted(g)
    segs = [Seg(50, 50, 3, 2000, 2, True), Seg(50, 50, -1, 300, 3), Seg(50, 50, -1, 300, 4)]
    out = heightmap.apply(segs, hm, ZERO)
    d = hm.height(-350, -150) - hm.height(-400, -200)
    assert [s.z for s in out.segs] == pytest.approx([3 + d, -1 + d, -1 + d])


def test_relative_job_is_corrected_in_absolute_terms_bcnc_551_1475():
    rel = parse("G21 G90 G0 Z3\nG0 X0 Y0\nG91\nG1 Z-4 F300\nG1 X10 F600\nG1 X10\n")
    hm = tilted(Grid(-450, -250, -250, -50, 3, 3))
    out = heightmap.apply(rel, hm, ZERO, max_seg_mm=5.0)
    assert out.segs[-1].x == pytest.approx(20.0)  # not 5 + 10 + ... (bCNC split relative moves)


def test_job_far_outside_the_map_refused_and_zero_off_map_refused():
    hm = tilted(Grid(-410, -210, -380, -190, 2, 2))
    with pytest.raises(HeightMapError, match="outside the height map"):
        heightmap.apply(_job_segs(), hm, ZERO)
    with pytest.raises(HeightMapError, match="outside the map"):
        heightmap.apply(_job_segs(), hm, ZERO, ref_mxy=(0.0, 0.0))


def test_corrected_job_goes_through_the_runner_translation_unchanged_in_shape():
    """Integration: the corrected segments are an ordinary job for jobrun.translate (G53 lines,
    whole steps, caps), and the machine Z of each cut point carries the surface."""
    g = heightmap.plan_grid(-410, -210, -290, -110, 20)
    hm = tilted(g)
    out = heightmap.apply(_job_segs(), hm, ZERO)
    plan = translate(list(out.segs), ZERO, start=(-3.0, -3.0, -3.0))
    ref = hm.height(ZERO["X"], ZERO["Y"])
    for st in plan.steps:
        if st.kind == "move" and st.src in (5, 6, 7):
            x, y, z = st.target
            assert z == pytest.approx(ZERO["Z"] - 0.2 + hm.height(x, y) - ref, abs=0.0051)  # whole Z steps (0.005 mm)


def test_probe_plan_hops_and_uses_g38_3():
    g = Grid(0, 0, 10, 10, 2, 2)
    steps = heightmap.probe_plan(g, clear_z=-5, depth_mm=10)
    probes = [s for s in steps if s["kind"] == "probe"]
    assert len(probes) == 4 and all("G38.3" in s["line"] for s in probes)
    assert steps[0] == {"kind": "move", "z": -5, "feed": 1000.0} and steps[-1]["z"] == -5


# ------------------------------------------------------------------ probing
def test_plate_zero_subtracts_thickness_once_gsender_466_64():
    t = probing.parse_report("[PRB:-100.000,-100.000,-40.250:1]")
    assert probing.z_zero_from_plate(t, 15.0) == pytest.approx(-55.25)
    with pytest.raises(probing.ProbeError):
        probing.z_zero_from_plate(probing.parse_report("[PRB:0,0,-40:0]"), 15.0)
    with pytest.raises(probing.ProbeError):
        probing.z_zero_from_plate(t, 0.0)


def test_corner_uses_tool_radius_and_plate_walls_gsender_411_723():
    tx = probing.Touch(-305.0, -150.0, -50.0, True)
    ty = probing.Touch(-290.0, -165.0, -50.0, True)
    tz = probing.Touch(-290.0, -150.0, -45.0, True)
    z = probing.corner_zero(tx, ty, tz, probing.CornerPlate(10.0, 5.0, 5.0), 6.35)
    assert z["X"] == pytest.approx(-305.0 + 3.175 - 5.0)
    assert z["Y"] == pytest.approx(-165.0 + 3.175 - 5.0)
    assert z["Z"] == pytest.approx(-55.0)
    assert probing.edge_from_touch(10.0, -1, 6.0) == pytest.approx(7.0)


def test_two_stage_probe_plan_is_relative_and_alarms_on_miss():
    lines = probing.probe_plan("Z", -1, 20)
    assert lines[0] == "G91 G21 G94 G38.2 Z-20.000 F150" and "G38.2" in lines[2] and "F25" in lines[2]
    with pytest.raises(probing.ProbeError):
        probing.probe_plan("Z", -1, 100)


def test_tool_change_shifts_zero_by_length_and_refuses_overtravel_gsender_673_bcnc_1029():
    ts = probing.ToolSetter(ref_z=-80.0, session="s1")
    longer = probing.Touch(-500.0, -10.0, -70.0, True)  # spindle stopped 10 mm higher: 10 mm longer
    assert ts.offset(longer, "s1") == pytest.approx(10.0)
    new = probing.after_tool_change(ZERO, ts, longer, "s1", job_top_work_z=5.0, box_z_hi=-1.0)
    assert new == {**ZERO, "Z": -50.0}
    with pytest.raises(probing.ProbeError, match="above the machine"):
        probing.after_tool_change({**ZERO, "Z": -12.0}, ts, longer, "s1", job_top_work_z=5.0, box_z_hi=-1.0)
    with pytest.raises(probing.ProbeError, match="another session"):
        ts.offset(longer, "s2")


# ------------------------------------------------------------------ macros
def test_macro_variables_expressions_and_comments_cncjs_944():
    m = macros.Macro("outline", "G0 X[xmin] Y[ymin] (go [nowhere])\nG1 X[xmax] F[min(800, 1000)] ; c\nG1 Y[ymax - 1]\n")
    ctx = macros.context((0.0, 0.0, 5.0), parse("G0 Z5\nG0 X2 Y3\nG1 X20 Y30 F500\n"))
    segs = macros.compile_macro(m, (0.0, 0.0, 5.0), ctx)
    assert [(s.x, s.y) for s in segs] == [(2, 3), (20, 3), (20, 29)]
    assert segs[1].f == 800


def test_macro_refused_while_a_job_runs_or_is_paused_cncjs_1090():
    m = macros.Macro("m", "G0 X1\n")
    for st in ("running", "paused", "starting"):
        with pytest.raises(macros.MacroError, match="inside the program"):
            macros.compile_macro(m, (0, 0, 5), {}, runner_state=st)


@pytest.mark.parametrize("text,why", [("G53 G0 Z-1\n", "not allowed"), ("G10 L20 X0\n", "not allowed"),
                                      ("M3 S10000\n", "not allowed"), ("G0 X[__import__('os')]\n", "not allowed"),
                                      ("G0 X[nope]\n", "unknown"), ("G0 X[1/0]\n", "division")])
def test_macro_refuses_controller_state_and_code_gsender_911(text, why):
    with pytest.raises(macros.MacroError, match=why):
        macros.compile_macro(macros.Macro("m", text), (0, 0, 5), {"posx": 0.0})


def test_macro_relative_moves_start_from_the_machine():
    segs = macros.compile_macro(macros.Macro("nudge", "G91 G1 X5 F300\n"), (10.0, 20.0, 3.0), {})
    assert (segs[0].x, segs[0].y, segs[0].z) == (15.0, 20.0, 3.0)


def test_macro_file_round_trip_and_duplicates(tmp_path):
    p = tmp_path / "m.json"
    macros.save(p, [macros.Macro("a", "G0 X1\n"), macros.Macro("b", "G0 Y1\n", "d")])
    assert [m.name for m in macros.load(p)] == ["a", "b"]
    p.write_text(json.dumps([{"name": "a", "text": ""}, {"name": "a", "text": ""}]))
    with pytest.raises(macros.MacroError, match="same name"):
        macros.load(p)


# ------------------------------------------------------------------ estimate
def test_single_move_is_one_trapezoid():
    pts, f = [(0, 0, 0), (100, 0, 0)], [1200.0]
    p = estimate.shapeoko4xl()
    a = p.axis("X").accel_mm_s2
    v = 20.0
    want = 100 / v + v / a  # cruise + one accel/decel allowance
    assert estimate.estimate(pts, f) == pytest.approx(want, rel=1e-6)


def test_collinear_short_segments_blend_but_reversals_stop():
    straight = [(i * 0.2, 0, 0) for i in range(501)]
    zig = [((i % 2) * 0.2, i * 0.0, 0) for i in range(501)]
    t_s = estimate.estimate(straight, [1200.0] * 500)
    t_z = estimate.estimate(zig, [1200.0] * 500)
    assert t_s == pytest.approx(estimate.estimate([(0, 0, 0), (100, 0, 0)], [1200.0]), rel=0.02)
    assert t_z > 3 * t_s  # every reversal is a full stop


def test_feed_override_slows_cutting_but_not_past_the_rate_cap_gsender_611():
    pts = [(0, 0, 0), (300, 0, 0)]
    t100 = estimate.estimate(pts, [1000.0])
    t50 = estimate.estimate(pts, [1000.0], feed_ovr_pct=50)
    assert t50 == pytest.approx(2 * t100, rel=0.05)


def test_remaining_counts_from_the_executing_line_gsender_715():
    times = [1.0, 2.0, 3.0]
    assert estimate.remaining(times, 0) == 6.0
    assert estimate.remaining(times, 2, 0.5) == pytest.approx(4.0)


# ------------------------------------------------------------------ recovery
def test_locate_finds_the_executing_line_not_the_last_sent_gsender_781():
    targets = ((0, 0, 0),) + tuple((float(i), 0.0, 0.0) for i in range(1, 41))
    srcs = (0,) + tuple(range(10, 50))
    w = recovery.locate(targets, srcs, (12.4, 0.0, 0.0), sent=36)
    assert w.index == 13 and w.src == 22 and w.certain and w.fraction == pytest.approx(0.4)
    off = recovery.locate(targets, srcs, (12.4, 3.0, 0.0), sent=36)
    assert not off.certain


def test_locate_tie_on_a_corner_goes_to_the_earlier_move():
    targets = ((0, 0, 0), (10, 0, 0), (10, 10, 0))
    assert recovery.locate(targets, (0, 5, 6), (10, 0, 0), sent=2).index == 1


def test_resume_enters_at_the_start_of_the_line_at_plunge_feed_gsender_155():
    segs = parse("G21 G90\nG0 Z3\nG0 X0 Y0\nG1 Z-1 F200\nG1 X10 F900\n(c)\nG1 Y10\nG1 X0\nG0 Z3\n")
    r = recovery.resume(segs, 6)  # a comment line: resumes at the next motion (line 7)
    assert r.from_line == 7 and r.entry.point == (10.0, 0.0, -1.0) and r.entry.plunge_f == 200
    assert r.segs[0] == Seg(10.0, 0.0, 3.0, 900.0, 7)  # over the entry at the job's clear height
    assert r.segs[1] == Seg(10.0, 0.0, -1.0, 200, 7) and r.segs[2].line == 7
    plan = translate(list(r.segs), ZERO, start=(-3.0, -3.0, -3.0))
    lines = plan.lines
    assert lines[0] == "G53 G21 G94 G1 X-390.000 Y-200.000 Z-3.000 F900"  # XY over the entry, at the current Z
    assert lines[1] == "G53 G21 G94 G1 X-390.000 Y-200.000 Z-57.000 F900"  # down to the job's clearance
    assert lines[2] == "G53 G21 G94 G1 X-390.000 Y-200.000 Z-61.000 F200"  # then into the cut at the plunge feed
    assert lines[3].startswith("G53 G21 G94 G1 X-390.000 Y-190.000 Z-61.000")  # then line 7 itself


def test_resume_inside_an_arc_restarts_the_arc_and_keeps_later_pauses():
    segs = parse("G21 G90\nG0 Z3\nG0 X10 Y0\nG1 Z-1 F200\nG3 X-10 Y0 I-10 J0 F600\nG1 X-20\n")
    r = recovery.resume(segs, 5, pauses=[3, 6], notes={3: "dial 4"})
    assert r.entry.point == (10.0, 0.0, -1.0) and r.pauses == (6,) and r.note_before == "dial 4"
    assert r.segs[1].z == -1.0 and r.segs[2].line == 5  # the arc's first piece follows the entry
    with pytest.raises(recovery.ResumeRefused):
        recovery.resume(segs, 99)


# ------------------------------------------------------------------ modal
def test_gc_report_and_hazards():
    m = modal.parse_gc("[GC:G1 G54 G17 G21 G91 G93 M3 M9 T1 F200 S8000]")
    assert (m.motion, m.distance, m.feed_mode, m.spindle, m.tool, m.feed) == ("G1", "G91", "G93", "M3", 1, 200.0)
    codes = {h.code for h in modal.hazards(m, {10: 0, 13: 1}, feed_ovr=120, state="Check")}
    assert codes == {"G93", "spindle", "$13", "$10", "feed-ovr", "state"}
    assert modal.hazards(modal.parse_gc("[GC:G0 G54 G17 G21 G90 G94 M5 M9 T0 F0 S0]"), {10: 1, 13: 0}, 100, "Idle") == []


def test_offsets_and_settings_parse():
    off = modal.parse_offsets(["[G54:-400.000,-200.000,-60.000]", "[G92:0.000,0.000,0.000]", "[TLO:0.000]",
                               "[PRB:0.000,0.000,0.000:0]"])
    assert off["G54"] == (-400.0, -200.0, -60.0) and off["TLO"] == (0.0,)
    assert modal.parse_settings(["$10=1", "$13=0", "$110=5000.000", "junk"]) == {10: 1.0, 13: 0.0, 110: 5000.0}


# ------------------------------------------------------------------ joblint, calib
def test_lint_catches_surfacing_bugs_gsender_9422b6e():
    bad = [Seg(0, 0, -1, 2000, 1, True), Seg(50, 50, -1, 2000, 2, True), Seg(50, 50, -9, 300, 3)]
    codes = {f.code for f in joblint.lint(bad, max_depth=5)}
    assert codes >= {"first-move-low", "rapid-in-stock", "rapid-xy-low", "too-deep", "ends-low"}
    good = parse("G0 Z5\nG0 X0 Y0\nG1 Z-1 F300\nG1 X10 F800\nG0 Z5\n")
    assert joblint.lint(good, max_depth=5, clear_z=1.0) == []


def test_squareness_and_scale():
    s = calib.squareness(300.0, 300.0, math.hypot(300, 300))
    assert s["error_deg"] == pytest.approx(0.0, abs=1e-9)
    skew = calib.squareness(300.0, 300.0, math.hypot(300, 300) + 1.0)
    assert skew["error_deg"] > 0 and skew["shift_mm_over_y_leg"] > 0
    assert calib.scale_steps(40.0, 500.0, 498.0)["new_steps_per_mm"] == pytest.approx(40.0 * 500 / 498)
    with pytest.raises(ValueError):
        calib.scale_steps(40.0, 500.0, 400.0)
    with pytest.raises(ValueError):
        calib.corner_angle_deg(1, 1, 3)
