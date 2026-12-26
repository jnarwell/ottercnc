"""Haas post: golden files, the post interface, the job-folder adapter and the hand-off gates.

Golden files live in cam/posts/golden/. To regenerate after a deliberate format change:
    HAAS_GOLDEN_UPDATE=1 uv run pytest test_haas_post.py   (then read the diff line by line)
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path

import pytest

from cam import gcode, posts
from cam.posts import Drill, Move, PostError, Program, ToolBlock
from cam.posts import fromjob as FJ
from cam.posts import handoff as HO
from cam.tools import RAPID_XY, RAPID_Z

GOLDEN = Path(__file__).parent / "cam" / "posts" / "golden"


def golden(name: str, text: str) -> None:
    p = GOLDEN / name
    if os.environ.get("HAAS_GOLDEN_UPDATE"):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    assert text == p.read_text(), f"{name} differs from the golden file"


def _mill_prog(units: str = "mm", wo: str = "G54") -> Program:
    t1 = ToolBlock(3, 6.35, 8000, (Move(10, 10, 5, rapid=True), Move(10, 10, -2, 150), Move(40, 10, -2, 600),
                                   Move(40, 30, -2, 600), Move(40, 30, 5, rapid=True), Move(0, 0, 5, rapid=True)),
                   "flood", "1/4 flat", "201")
    t2 = ToolBlock(7, 5.0, 3000, (Drill("G81", ((20, 20), (30, 20), (30, 30)), -8, 2, 120),
                                  Drill("G83", ((50, 50),), -20, 2, 100, peck=3, retract="r"),
                                  Drill("G73", ((60, 60),), -12, 2, 100, peck=1.5), Move(60, 60, 10, rapid=True)),
                   "mist", "5mm drill", "d5")
    return Program("Bracket (test)", 1234, (t1, t2), units, wo, max_rpm=8100)


@pytest.mark.parametrize("units", ["mm", "inch"])
def test_golden_mill_program(units):
    golden(f"bracket_{units}.nc", posts.get("haas").write(_mill_prog(units)))


def test_structure_of_every_program():
    text = posts.get("haas").write(_mill_prog("inch", "G57"))
    lines = text.splitlines()
    assert lines[0] == "%" and lines[-1] == "%" and lines[-2] == "M30"
    assert lines[1].startswith("O01234 ")
    assert "G00 G17 G40 G49 G80 G90" in lines and "G20" in lines
    assert lines.count("G28 G91 Z0.") == 2  # one Z return per tool
    for n in (3, 7):
        i = lines.index(f"T{n} M06")
        assert lines[i + 1].startswith("G00 G90 G57 X")
        assert lines[i + 2].startswith("S") and lines[i + 2].endswith("M03")
        assert lines[i + 3].startswith(f"G43 H{n:02d} Z")
    assert any(ln.startswith("G98 G81") for ln in lines) and any(" G83 " in f" {ln} " for ln in lines)
    assert any("G73" in ln and " Q" in ln for ln in lines)
    assert lines.count("G80") == 3


def test_every_number_has_a_decimal_point():
    import re
    text = posts.get("haas").write(_mill_prog("mm"))
    for ln in text.splitlines():
        if ln.startswith("(") or ln in ("%",):
            continue
        for w in re.findall(r"\b([XYZRQF])(-?[\d.]+)", ln):
            assert "." in w[1], f"{w} in {ln!r}"


def test_rapids_never_dive_diagonally():
    p = Program("d", 1, (ToolBlock(1, 6, 5000, (Move(0, 0, 10, rapid=True), Move(50, 50, 1, rapid=True),
                                                Move(50, 50, -1, 100), Move(0, 0, 20, rapid=True))),))
    lines = posts.get("haas").write(p).splitlines()
    i = lines.index("G43 H01 Z25.000 M08")
    body = lines[i + 1:lines.index("M09")]
    assert body[:3] == ["Z10.000", "X50.000 Y50.000", "Z1.000"]  # down: XY first, then Z
    assert body[-2:] == ["G00 Z20.000", "X0.000 Y0.000"] or body[-3:-1] == ["G00 Z20.000", "X0.000 Y0.000"]


@pytest.mark.parametrize("bad,msg", [
    (dict(number=0), "program number"), (dict(units="cm"), "units"), (dict(work_offset="G60"), "work offset"),
    (dict(tools=()), "no tools"), (dict(max_rpm=5000), "over this machine"),
])
def test_refuses_bad_programs(bad, msg):
    p = _mill_prog()
    kw = {**p.__dict__, **bad}
    with pytest.raises(PostError, match=msg):
        posts.get("haas").write(Program(**kw))


def test_refuses_bad_cycles():
    for d, msg in [(Drill("G83", ((0, 0),), -5, 2, 100), "peck"), (Drill("G81", ((0, 0),), 3, 2, 100), "below the R"),
                   (Drill("G85", ((0, 0),), -5, 2, 100), "cycle"), (Drill("G81", ((0, 0),), -5, 2, 100, peck=1), "does not peck")]:
        with pytest.raises(PostError, match=msg):
            posts.get("haas").write(Program("x", 1, (ToolBlock(1, 5, 3000, (d,)),)))
    with pytest.raises(PostError, match="spindle speed"):
        posts.get("haas").write(Program("x", 1, (ToolBlock(1, 5, 0, (Move(0, 0, 1, rapid=True),)),)))


def test_grbl_post_is_the_router_writer_unchanged():
    moves = [(0, 0, 3, RAPID_Z), (10, 0, 3, RAPID_XY), (10, 0, -1, 100), (20, 0, -1, 400)]
    p = Program("r", 1, (ToolBlock(1, 3.175, 10000, tuple(Move(x, y, z, f) for x, y, z, f in moves)),))
    assert posts.get("grbl").write(p) == gcode.write("r", moves, [])
    with pytest.raises(PostError, match="no tool change"):
        posts.get("grbl").write(_mill_prog())
    with pytest.raises(PostError):
        posts.get("nope")


# ---------------------------------------------------------------- job folder -> program
def _job(tmp: Path, name: str, tool: str, moves: list, explain: list | None = None) -> Path:
    d = tmp / name
    d.mkdir()
    (d / "job.nc").write_text(gcode.write(name, moves, []))
    (d / "job.json").write_text(json.dumps({"name": name, "tool": tool, "stock": {"x": 50, "y": 50, "z": 6, "material": "6061"}}))
    if explain is not None:
        (d / "explain.json").write_text(json.dumps({"segments": explain}))
    return d


def _drill_moves():
    out = []
    for x in (10.0, 20.0):
        out += [(x, 10.0, 3.0, RAPID_XY), (x, 10.0, -4.0, 120.0), (x, 10.0, 3.0, RAPID_Z)]
    return out


def test_job_folder_golden(tmp_path):
    pocket = [(5, 5, 3, RAPID_XY), (5, 5, -1, 150), (25, 5, -1, 600), (25, 25, -1, 600), (5, 5, -1, 600), (5, 5, 3, RAPID_Z)]
    ex = [{"kind": "air", "rpm": 8000}, {"kind": "ramp", "rpm": 8000}] + [{"kind": "cut", "rpm": 8000, "ap_mm": 1.0, "ae": 0.5, "feed": 600}] * 3 + [{"kind": "lift", "rpm": 8000}]
    a = _job(tmp_path, "a-201", "201", pocket, ex)
    b = _job(tmp_path, "b-102", "102", _drill_moves())
    ctl = {"1": {"diameter_mm": 6.35}, "4": {"diameter_mm": 3.175}, "9": {"diameter_mm": 12.7}}
    prog = FJ.build_program([a, b], name="plate", number=42, units="mm", tool_map={}, rpm={"102": 6000},
                            control_tools=ctl, max_rpm=8100)
    assert [t.number for t in prog.tools] == [1, 4]
    assert isinstance(prog.tools[1].ops[0], Drill) and prog.tools[1].ops[0].points == ((10.0, 10.0), (20.0, 10.0))
    golden("plate_from_jobs_mm.nc", posts.get("haas").write(prog))
    cm = FJ.cut_map([a], {"201": 1})
    assert len(cm) == 3 and cm[0]["tool"] == 1 and cm[0]["material"] == "6061"


def test_feed_moves_into_material_never_become_rapids(tmp_path):
    d = _job(tmp_path, "j", "201", [(0, 0, 3, RAPID_XY), (0, 0, -1, RAPID_Z), (10, 0, -1, RAPID_XY), (10, 0, 3, RAPID_Z)])
    ops = FJ.read_job(d).segs
    moves = FJ.ops_from_segs(ops)
    # down into the work and sideways inside it stay G01; the straight retract at the end is a G00
    assert [m.rapid for m in moves] == [True, False, False, True]


def test_end_of_pass_retract_is_g0(tmp_path):
    d = _job(tmp_path, "j", "201", [(5, 5, 3, RAPID_XY), (5, 5, -1, 150), (25, 5, -1, 600), (25, 5, 3, RAPID_Z),
                                    (40, 5, 3, RAPID_XY), (40, 5, -1, 150), (45, 8, 2, RAPID_Z)])
    moves = FJ.ops_from_segs(FJ.read_job(d).segs)
    # a diagonal exit goes straight up first (G00), then across fed: it ends below the clearance plane
    assert [m.rapid for m in moves] == [True, False, False, True, True, False, True, False]
    assert (moves[6].x, moves[6].y, moves[6].z) == (40, 5, 2) and (moves[7].x, moves[7].y) == (45, 8)
    prog = FJ.build_program([d], name="p", number=1, tool_map={"201": 1}, rpm={"201": 8000})
    text = posts.get("haas").write(prog)
    assert "G00 Z3.000" in text and "Z3.000 F500" not in text


def test_tool_mapping_refuses_ambiguity(tmp_path):
    a = _job(tmp_path, "a", "201", [(0, 0, 3, RAPID_XY), (1, 0, -1, 100)])
    parts = [FJ.read_job(a)]
    with pytest.raises(PostError, match="T1, T2"):
        FJ.map_tools(parts, {}, {"1": {"diameter_mm": 6.35}, "2": {"diameter_mm": 6.36}})
    with pytest.raises(PostError, match="no tool"):
        FJ.map_tools(parts, {}, {})
    assert FJ.map_tools(parts, {"201": 12}, {}) == {"201": 12}
    with pytest.raises(PostError, match="speed unknown"):
        FJ.tool_rpm(parts[0], {})


# ---------------------------------------------------------------- hand-off
def test_save_writes_crlf_and_refuses_overwrite(tmp_path):
    text = posts.get("haas").write(_mill_prog())
    out = HO.save(text, tmp_path, "O01234.nc")
    assert out.read_bytes().startswith(b"%\r\nO01234")
    with pytest.raises(HO.HandoffError, match="already there"):
        HO.save(text, tmp_path, "O01234.nc")
    HO.save(text, tmp_path, "O01234.nc", overwrite=True)
    with pytest.raises(HO.HandoffError, match="folder not found"):
        HO.save(text, tmp_path / "unplugged", "O01234.nc")
    with pytest.raises(HO.HandoffError, match="file name"):
        HO.save(text, tmp_path, "../x.nc")
    with pytest.raises(HO.HandoffError, match="complete program"):
        HO.save("G0 X0\n", tmp_path, "O00001.nc")


class _Sink:
    def __init__(self, incoming=b""):
        self.data, self.incoming = b"", incoming

    def write(self, b):
        self.data += b

    def read(self, n):
        out, self.incoming = self.incoming[:n], self.incoming[n:]
        return out


def test_dnc_refuses_while_off():
    sink = _Sink()
    text = posts.get("haas").write(_mill_prog())
    with pytest.raises(HO.DncDisabled):
        HO.DncSender(sink, enabled=False).send(text)
    assert sink.data == b""  # not one byte went out
    with pytest.raises(HO.DncDisabled):
        HO.DncSender(None, enabled=False).send(text)


def test_dnc_sends_when_turned_on_and_honours_xoff():
    sink = _Sink()
    text = posts.get("haas").write(_mill_prog())
    n = HO.DncSender(sink, enabled=True).send(text)
    assert n == len(text.splitlines()) and sink.data.startswith(b"%\r\nO01234")
    t = [0.0]
    held = _Sink(HO.XOFF)
    with pytest.raises(HO.HandoffError, match="XOFF"):
        HO.DncSender(held, enabled=True, xoff_timeout_s=1, clock=lambda: t[0],
                     sleep=lambda s: t.__setitem__(0, t[0] + s)).send(text)


# ---------------------------------------------------------------- what a machinist checks in the program
def _words(line: str) -> dict:
    import re
    return {k: float(v) for k, v in re.findall(r"([A-Z])(-?\d*\.?\d+)", line.split("(")[0])}


def run_program(text: str, clear_z: float) -> dict:
    """A small Haas mill reader: walks the program in work coordinates, modal G00/G01/G02/G03,
    and fails on what a machinist would reject. clear_z: the clearance plane, in program units.
    Returns counts."""
    import re
    lines = [ln.strip() for ln in text.splitlines()]
    assert lines[0] == "%" and lines[-1] == "%" and lines[-2] == "M30", "program must end M30 then %"
    mode, pos, tool, h_on = None, [None, None, None], None, False
    arcs = rapids = feeds = holes = 0
    cycle = None   # a canned drilling cycle in effect: each X/Y line until G80 is one more hole
    eps = 1e-4
    for n, ln in enumerate(lines[1:-1], 2):
        body = ln.split("(")[0].strip()
        if not body:
            continue
        w = _words(body)
        gs = [int(g) for g in re.findall(r"G(\d+)", body)]
        if "M" in w and int(w["M"]) == 6:
            assert cycle is None, f"line {n}: tool change with G{cycle} still in effect (no G80)"
            tool, h_on = int(w["T"]), False
            continue
        if 43 in gs:
            assert int(w["H"]) == tool, f"line {n}: G43 H{int(w['H'])} with T{tool} in the spindle"
            h_on = True
        if 28 in gs or 91 in gs:
            continue  # the Z return through G91: not a work move
        for g in gs:
            if g in (0, 1, 2, 3):
                mode = g
        if 80 in gs:
            cycle, mode = None, None
            continue
        if any(g in (81, 83, 73) for g in gs):
            cycle = next(g for g in gs if g in (81, 83, 73))
            assert h_on, f"line {n}: a drilling cycle with no length offset (G43)"
            assert all(a in w for a in "XYZRF"), f"line {n}: G{cycle} needs X Y Z R F: {ln}"
            assert cycle == 81 or "Q" in w, f"line {n}: G{cycle} needs its peck Q: {ln}"
            assert w["R"] > w["Z"], f"line {n}: R below the hole bottom: {ln}"
            assert 98 in gs or 99 in gs, f"line {n}: say G98 or G99 with the cycle: {ln}"
            holes += 1
            pos = [w["X"], w["Y"], pos[2]]
            continue
        if cycle is not None:
            assert not ({"Z", "R"} & set(w)) and ({"X", "Y"} & set(w)), f"line {n}: in G{cycle}, a hole is X/Y only: {ln}"
            holes += 1
            pos = [w.get("X", pos[0]), w.get("Y", pos[1]), pos[2]]
            continue
        new = [w.get(a, pos[i]) for i, a in enumerate("XYZ")]
        if not any(a in w for a in "XYZ"):
            continue
        if "Z" in w and new[2] is not None and new[2] < clear_z + 1:
            assert h_on, f"line {n}: down toward the work with no length offset (G43)"
        if mode == 0:
            rapids += 1
            moved_xy = pos[0] is not None and (abs(new[0] - pos[0]) > eps or abs(new[1] - pos[1]) > eps)
            down = pos[2] is not None and new[2] < pos[2] - eps
            if moved_xy or down:  # only a straight retract may rapid below the clearance plane
                assert new[2] >= clear_z - eps and (pos[2] is None or pos[2] >= clear_z - eps), \
                    f"line {n}: G00 below the clearance plane: {ln}"
            assert not (moved_xy and pos[2] is not None and abs(new[2] - pos[2]) > eps), f"line {n}: diagonal rapid {ln}"
        elif mode in (2, 3):
            arcs += 1
            cx, cy = pos[0] + w["I"], pos[1] + w["J"]
            r0, r1 = math.hypot(pos[0] - cx, pos[1] - cy), math.hypot(new[0] - cx, new[1] - cy)
            assert abs(r0 - r1) < 0.0005 * (25.4 if clear_z > 1 else 1), f"line {n}: arc radius {r0} vs {r1}"
        elif mode == 1:
            feeds += 1
        else:
            raise AssertionError(f"line {n}: a move with no motion code: {ln}")
        pos = new
    assert cycle is None, "program ends with a drilling cycle in effect (no G80)"
    return {"arcs": arcs, "rapids": rapids, "feeds": feeds, "holes": holes, "min_z": None}


def test_arcs_replace_chords_and_polygons_stay_straight():
    import math as m
    ring = [Move(10 + 5 * m.cos(a), 10 + 5 * m.sin(a), -1 - a / (2 * m.pi), 300.0)
            for a in [k * 2 * m.pi / 72 for k in range(1, 73)]]
    ops = FJ.fit_arcs([Move(15, 10, 3, rapid=True), Move(15, 10, -1, 100)] + ring)
    arcs = [o for o in ops if isinstance(o, posts.Arc)]
    assert len(arcs) == 2 and all(not a.cw for a in arcs)  # one turn, two half-turn helical G03s
    assert arcs[-1].z == pytest.approx(-2.0) and (arcs[0].cx, arcs[0].cy) == pytest.approx((10, 10))
    square = [Move(20, 0, -1, 300), Move(20, 20, -1, 300), Move(0, 20, -1, 300), Move(0, 0, -1, 300)]
    assert FJ.fit_arcs([Move(0, 0, -1, 100)] + square)[1:] == square  # corners are corners


def test_an_arc_survives_the_planners_corner_slowdown():
    """A deflection-bound plan slows the feed a few percent segment by segment around a corner;
    those segments are still one arc, fed at the slowest of them, never faster."""
    import math as m
    feeds = [1500.0, 1450.0, 1400.0, 1380.0, 1400.0, 1450.0, 1500.0, 1480.0, 1420.0] * 2
    quarter = [Move(10 + 5 * m.cos(a), 10 + 5 * m.sin(a), -1, f)
               for a, f in zip([k * (m.pi / 2) / 18 for k in range(1, 19)], feeds)]
    ops = FJ.fit_arcs([Move(15, 10, -1, 1500.0)] + quarter)
    arcs = [o for o in ops if isinstance(o, posts.Arc)]
    assert len(arcs) == 1 and len(ops) == 2 and arcs[0].feed == min(feeds)
    far = [Move(o.x, o.y, o.z, 1500.0 if i % 2 else 600.0) for i, o in enumerate(quarter)]
    assert not any(isinstance(o, posts.Arc) for o in FJ.fit_arcs([Move(15, 10, -1, 1500.0)] + far))


def test_speed_changes_become_s_words(tmp_path):
    mv = [(5, 5, 3, RAPID_XY), (5, 5, -1, 150), (25, 5, -1, 600), (25, 5, 3, RAPID_Z), (40, 5, 3, RAPID_XY), (40, 5, -1, 150), (40, 25, -1, 600), (40, 25, 3, RAPID_Z)]
    ex = [{"rpm": 6000}] * 4 + [{"rpm": 8000}] * 4
    d = _job(tmp_path, "j", "201", mv, ex)
    prog = FJ.build_program([d], name="p", number=1, tool_map={"201": 1}, max_rpm=8100)
    text = posts.get("haas").write(prog)
    assert "S6000 M03" in text and "\nS8000\n" in text
    with pytest.raises(PostError, match="over this machine"):  # the S change is checked too, not only the first S
        posts.get("haas").write(FJ.build_program([d], name="p", number=1, tool_map={"201": 1}, max_rpm=7000))


@pytest.fixture(scope="module")
def haas_bracket(tmp_path_factory):
    """A small bracket (60 x 40 x 10 mm: pocket, 8 mm bore, outside profile), planned for a
    Haas VF-2 profile as Studio builds it, emitted, and posted in inch for T2 (1/4 in)."""
    from intent import emit as E
    from intent import profile as IP
    from intent import solve as S
    from intent import spec as SP
    from learn import haas_learn as HL
    root = tmp_path_factory.mktemp("haas")
    HL.create_haas_machine("vf2", "Haas VF-2", "VF-2", "100.24.000.1012", root, generation="NGC")
    spec = SP.from_dict({"name": "Steel bracket", "machine": "vf2", "tools": ["201"],
                         "stock": {"x": 60, "y": 40, "z": 10, "material": "6061"},
                         "features": [{"id": "p", "kind": "pocket", "geometry": {"rect": [6, 8, 39, 29]}, "depth": 4},
                                      {"id": "h", "kind": "bore", "geometry": {"cx": 50, "cy": 20, "dia": 8.0}, "depth": 10},
                                      {"id": "o", "kind": "profile", "geometry": {"rect": [0, 0, 60, 40]}, "depth": 10,
                                       "options": {"side": "outside"}}]})
    plan = S.solve(spec, IP.load("vf2", root))
    assert plan.ok, plan.errors
    metas = E.emit(plan, root / "jobs")
    dirs = [Path(m["dir"]) for m in metas]
    prog = FJ.build_program(dirs, name=FJ.plan_meta(dirs)["name"], number=1001, units="inch",
                            control_tools={"2": {"diameter_mm": 6.35}}, max_rpm=8100)
    return plan, metas, posts.get("haas").write(prog)


def test_haas_plan_program_reads_like_a_machinists(haas_bracket):
    plan, metas, text = haas_bracket
    got = run_program(text, clear_z=FJ.CLEAR_Z / 25.4)
    router_lines = sum(m["lines"] for m in metas)
    assert got["arcs"] >= 20  # the bore's helix and the profile's corners are G02/G03
    assert text.count("\n") < router_lines / 3
    assert text.splitlines()[1] == "O01001 (STEEL BRACKET)"  # the job's name, not its folder
    assert "T2 M06" in text and "G43 H02" in text
    # the profile breaks through the bottom by the conventional 0.25 mm (.010 in)
    zs = [float(z) for z in __import__("re").findall(r"Z(-\d+\.\d+)", text)]
    assert min(zs) == pytest.approx(-(10 + 0.25) / 25.4, abs=1e-4)


def test_haas_plan_is_a_mill_plan(haas_bracket):
    plan, metas, _ = haas_bracket
    assert all(not tj.pauses for tj in plan.jobs)  # no "set the router to DIAL" stops
    rpms = {q.rpm for tj in plan.jobs for q in tj.ops}
    assert rpms and all(500 < r <= 8100 for r in rpms)
    assert all(m["machine"] == "vf2" and m["machine_kind"] == "mill" for m in metas)
    assert not any("spindle_dial_rpm" in w for w in plan.warnings)
    nt = plan.report.get("next_test") or {}
    assert nt.get("test") is None or nt["test"].startswith("learn:haas-")  # only a test Learn offers a Haas


def test_optional_stop_before_each_tool_change_and_off_when_asked():
    from dataclasses import replace
    lines = posts.get("haas").write(_mill_prog()).splitlines()
    assert lines.count("M01") == 1 and lines.index("M01") < lines.index("T7 M06") and lines.index("M01") > lines.index("T3 M06")
    off = posts.get("haas").write(replace(_mill_prog(), optional_stop=False)).splitlines()
    assert "M01" not in off
