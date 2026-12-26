"""The first outside tester's path on a Haas (docs/ux/cuts/haas-path.md): a STEP part imported,
asked how it is held (its outline goes through it), held in a vise with its bottom faced off in
soft jaws, planned with the control's own tool table (its four holes spotted and drilled), and
posted as a Haas program he reviews and loads himself.

The sample part is studio/qa/samples/haas_bracket.step (make_haas_bracket.py): a 6061 block
76.2 x 50.8 x 19.05 mm with a pocket, four through holes and a step. haas_bracket.job_spec.json
is the job spec Studio built for it on the Haas VF-2 (2026-12-23 walk) and haas_bracket.tools.json
the library read from the simulated control's tool table (T5 set to 30 mm stick-out, 22 mm flutes
so it reaches through the holes; T7 a 3/8 in 142 deg carbide spot drill and T8 a 6.6 mm 135 deg
cobalt jobber drill, both set by the person in the tool library)."""
from __future__ import annotations

import base64
import json
import math
import re
from pathlib import Path

import pytest

SAMPLES = Path(__file__).parent / "studio" / "qa" / "samples"
pytest.importorskip("build123d")  # STEP import: the app's step extra (uv sync --extra step)


def _draft():
    from studioapi.stepimport import step_to_draft
    return step_to_draft(base64.b64encode((SAMPLES / "haas_bracket.step").read_bytes()).decode(), "haas_bracket.step")


def test_the_bracket_imports_as_one_setup():
    """The step along the back edge is reached from the top: no second setup is made for it."""
    r = _draft()
    assert len(r["setups"]) == 1 and not r["unreached"]
    s = r["setups"][0]
    assert len(s["holes"]) == 4 and all(h["dia"] == pytest.approx(6.6) for h in s["holes"])
    assert sorted(p["depth"] for p in s["pockets"]) == [6.0, 6.0]
    assert r["bbox"] == pytest.approx([76.2, 50.8, 19.05])


def _doc():
    from studioapi.draft import apply
    doc = {"machine": "haas-vf-2", "job": {},
           "setups": [{"id": "s1", "name": "Setup 1", "features": [], "post": {"program": "1001"},
                       "stock": {"mode": "model", "x": 0, "y": 0, "z": 1, "material": "6061"}}]}
    return apply(doc, _draft()["draft"])


def _answer(doc, hold):
    from studioapi.features import apply as edit
    return edit(doc, {"op": "outline", "hold": hold})[0]   # the Plan step's question, answered


def test_a_part_cut_out_through_asks_how_it_is_held_and_waits():
    """Nothing is added until the person answers: no stock under it, no second setup."""
    from intent import fixture as FX
    doc = _doc()
    q = FX.hold_question(doc, "mill")
    assert q and q["answer"] is None and q["options"] == ["softjaws", "vise", "mine", "blank"]
    d, _ = FX.design(doc, "mill", 0.01)
    assert [s["name"] for s in d["setups"]] == ["Setup 1"] and not d["setups"][0]["stock"].get("bottom")
    assert FX.hold_question(doc, "router") is None  # a router holds a cut-out part on its spoilboard


@pytest.mark.parametrize("hold, names, jaws", [
    ("vise", ["Setup 1", "Setup 2 (bottom face up)"], 0),
    ("mine", ["Setup 1"], 0),
    ("blank", ["Setup 1"], 0),
])
def test_each_answer_gives_its_setups(hold, names, jaws):
    from intent import fixture as FX
    d, _ = FX.design(_answer(_doc(), hold), "mill", 0.01)
    part = [s for s in d["setups"] if s.get("role") != "fixture"]
    assert [s["name"] for s in part] == names
    assert sum(1 for s in d["setups"] if s.get("role") == "fixture") == jaws
    assert part[0]["outline_hold"] == hold  # kept with the job
    bottom = part[0]["stock"].get("bottom") or 0
    assert bottom == pytest.approx(0 if hold == "blank" else FX.FACEOFF_MM)
    if hold == "vise":
        assert part[1]["stack"]["hold"] == "vise" and part[1]["stack"]["under"] == "parallels"
        assert "held" not in part[1]
    # answered again the other way: the setups follow the new answer
    back, _ = FX.design(_answer(d, "softjaws"), "mill", 0.01)
    assert [s["name"] for s in back["setups"] if s.get("role") != "fixture"] == ["Setup 1", "Setup 2 (bottom face up)"]
    assert sum(1 for s in back["setups"] if s.get("role") == "fixture") == 1


def test_a_mill_part_cut_through_in_a_vise_gets_its_bottom_faced_in_soft_jaws():
    from intent import fixture as FX
    d, _ = FX.design(_answer(_doc(), "softjaws"), "mill", 0.01)
    part = [s for s in d["setups"] if s.get("role") != "fixture"]
    jaws = [s for s in d["setups"] if s.get("role") == "fixture"]
    assert [s["name"] for s in part] == ["Setup 1", "Setup 2 (bottom face up)"]
    s1, s2 = part
    assert s1["stock"]["bottom"] == pytest.approx(FX.FACEOFF_MM)  # 0.250 in under the part
    assert s1["stack"]["hold"] == "vise" and s1["stack"]["above_jaws_mm"] == pytest.approx(19.05 + FX.FACEOFF_MM - FX.VISE_GRIP_MM)
    assert s2.get("faceoff") and [f["kind"] for f in s2["features"]] == ["face"]
    assert s2["features"][0]["depth"] == pytest.approx(FX.FACEOFF_MM)
    assert len(jaws) == 1 and jaws[0]["serves"] == s2["id"]
    # stable: designing again changes nothing; a router is left as it was
    again, _ = FX.design(d, "mill", 0.01)
    assert json.dumps(again["setups"], sort_keys=True) == json.dumps(d["setups"], sort_keys=True)
    r, _ = FX.design(_doc(), "router", 0.01)
    assert len(r["setups"]) == 1


@pytest.fixture(scope="module")
def program(tmp_path_factory):
    from cam import posts
    from cam.posts import fromjob as FJ
    from intent import emit as E
    from intent import profile as IP
    from intent import solve as S
    from intent import spec as SP
    from intent import toollib as TL
    from learn import haas_learn as HL
    root = tmp_path_factory.mktemp("haas-path")
    lib = [TL.validate(e) for e in json.loads((SAMPLES / "haas_bracket.tools.json").read_text())]
    TL.sync(lib)
    try:
        HL.create_haas_machine("haas-vf-2", "Haas VF-2", "VF-2", "100.24.000.1012", root, generation="NGC")
        spec = SP.from_dict(json.loads((SAMPLES / "haas_bracket.job_spec.json").read_text()))
        plan = S.solve(spec, IP.load("haas-vf-2", root))
        assert plan.ok, plan.errors
        dirs = [Path(m["dir"]) for m in E.emit(plan, root / "jobs")]
        ctl = {str(e["control"]["number"]): {"diameter_mm": e["dia_mm"], "length_mm": e["control"]["length_mm"]} for e in lib}
        prog = FJ.build_program(dirs, name="Haas bracket", number=1001, units="inch", control_tools=ctl, max_rpm=8100)
        return plan, dirs, posts.get("haas").write(prog)
    finally:
        TL.sync(TL.seed())  # the next test plans with the shop's tools again


def _blocks(text: str) -> list[list[str]]:
    """The program split at each tool change: the comment line before T# M06 starts a block."""
    lines = text.splitlines()
    starts = [i - 1 for i, ln in enumerate(lines) if re.fullmatch(r"T\d+ M06", ln)]
    return [lines[a:b] for a, b in zip(starts, starts[1:] + [lines.index("M30")])]


def test_every_moves_row_lines_up_with_the_program(program):
    """explain.json has a row per move job.nc makes (a repeated point is dropped from both), so the
    post knows the plan's spindle speed for every tool (it said "speed unknown" for the pocket)."""
    from cam.posts import fromjob as FJ
    for d in program[1]:
        p = FJ.read_job(d)
        assert p.rpms() is not None, d.name


def test_the_haas_program_reads_as_a_machinist_expects(program):
    plan, _, text = program
    lines = text.splitlines()
    assert lines[0] == "%" and lines[-1] == "%" and lines[-2] == "M30"
    assert lines[1] == "O01001 (HAAS BRACKET)"
    head = lines[:lines.index("G00 G17 G40 G49 G80 G90")]
    assert "(UNITS INCH WORK OFFSET G54)" in head
    assert "(STOCK 3.394 X 2.394 X 1.000 6061)" in head  # 86.2 x 60.8 x 25.4 mm: the part, margins, face-off stock
    assert "(G54 X0 Y0 STOCK FRONT LEFT CORNER, Z0 STOCK TOP)" in head
    assert lines[lines.index("G00 G17 G40 G49 G80 G90") + 1] == "G20"
    planned = {f"T{n}" for n in (tj.tool.key[1:] for tj in plan.jobs)}
    blocks = _blocks(text)
    assert {b[1].split()[0] for b in blocks} == planned  # the control's own T numbers, as planned
    for b in blocks:
        n = int(b[1].split()[0][1:])
        assert b[0].startswith(f"(T{n} ") and " - " in b[0], b[0]  # what the tool cuts, in words
        assert b[1] == f"T{n} M06"
        assert re.fullmatch(r"G00 G90 G54 X-?\d+\.\d{4} Y-?\d+\.\d{4}", b[2]), b[2]
        assert re.fullmatch(r"S\d+ M03", b[3]) and 0 < int(b[3][1:].split()[0]) <= 8100
        assert re.fullmatch(rf"G43 H{n:02d} Z\d+\.\d{{4}} M08", b[4]), b[4]  # H matches T
        end = b[:-1] if b is not blocks[-1] else b   # an optional stop (M01) before every tool change
        assert end[-4:] == ["M09", "M05", "G28 G91 Z0.", "G90"] and (b is blocks[-1] or b[-1] == "M01")
        assert not any(re.search(r"\bG4[12]\b", ln) for ln in b)  # tool-centre paths: no D offsets to set
    # the holes: spotted, then drilled, each with a canned cycle (no helix milling for them)
    assert "(T7 3/8 IN - SPOT DRILL 4 HOLES)" in lines and "(T8 6.6 MM - DRILL 4 HOLES)" in lines
    assert not any(ln.startswith("(T5 ") for ln in lines)
    spot, drill = (next(b for b in blocks if b[1] == f"{t} M06") for t in ("T7", "T8"))
    assert blocks.index(spot) < blocks.index(drill) < 2  # first, before any milling
    for b, cyc in ((spot, "G81"), (drill, "G73")):
        i = next(k for k, ln in enumerate(b) if cyc in ln)
        first = b[i].split()
        assert first[:2] == ["G99", cyc]  # back to R between holes: a vise, nothing standing by the stock
        words = {w[0]: w for w in first[2:]}
        assert set(words) == ({"X", "Y", "Z", "R", "F", "Q"} if cyc == "G73" else {"X", "Y", "Z", "R", "F"})
        assert words["R"] == "R0.1181"  # 3 mm over the stock top, the plane every cut travels at
        pts = b[i + 1:b.index("G80")]
        assert len(pts) == 3 and all(re.fullmatch(r"(X-?\d+\.\d{4} ?)?(Y-?\d+\.\d{4})?", p) for p in pts), pts
        assert b[b.index("G80") + 1].startswith("G00 Z")
    g73 = next(ln for ln in drill if "G73" in ln).split()
    assert g73[6] == "Q0.2598"  # one drill diameter per peck
    assert float(g73[4][1:]) == pytest.approx(-(19.05 + 3.3 / math.tan(math.radians(67.5))) / 25.4, abs=1e-4)
    assert g73[7] == "F14.79"   # 0.0047 in/rev x 3146 rpm (Haas cobalt jobber chart, 6061)
    assert drill[3] == "S3146 M03"


def test_the_program_moves_as_a_haas_would_accept(program):
    from test_haas_post import run_program
    from cam.posts import fromjob as FJ
    got = run_program(program[2], clear_z=FJ.CLEAR_Z / 25.4)
    assert got["holes"] == 8  # four spotted, the same four drilled: canned cycles, not helical G03
