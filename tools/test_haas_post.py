"""Haas post: golden files, the post interface, the job-folder adapter and the hand-off gates.

Golden files live in cam/posts/golden/. To regenerate after a deliberate format change:
    HAAS_GOLDEN_UPDATE=1 uv run pytest test_haas_post.py   (then read the diff line by line)
"""
from __future__ import annotations

import json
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
    assert [m.rapid for m in moves] == [True, False, False, True, True, False, False]  # a diagonal exit stays fed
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
