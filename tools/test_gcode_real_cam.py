"""What CAM programs and older posts really write (arcs by radius, drilling cycles, dwells, length offsets, one work
offset): rewritten and listed, and the rewritten program cuts the path the file described. The path is read by
studio/qa/aigate/corpus.py's own small reader, which shares no code with the importer."""
from __future__ import annotations

import importlib.util
import math
from pathlib import Path

import pytest

from cam import gcode
from studioapi import gcode_transform as T

BOX = {"X": (-845.0, -5.0), "Y": (-850.0, -5.0), "Z": (-95.0, -5.0)}
REF = Path(__file__).parent / "studio/qa/aigate/corpus.py"


@pytest.fixture(scope="module")
def corpus():
    if not REF.exists():
        pytest.skip("the corpus reader is not in the public source")
    spec = importlib.util.spec_from_file_location("corpus", REF)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


SAME = {
    "standing arcs, both planes": "G21 G90\nG0 Z5\nG0 X0 Y0\nG1 Z0 F200\nG18 G3 X10 Z0 I5 K0\nG2 X20 Z0 I5 K0\nG19 G2 Y8 Z-2 J4 K-1\nG17\nG1 X30\nM30\n",
    "Fusion's numbers: a point with nothing after it, a plus sign": "G21 G90\nG0 X+5. Y0.\nG0 Z15.\nG1 Z-1. F48.\nG1 X20.\nM30\n",
    "FreeCAD's arcs carry K0": "G17 G90 G21\nG0 Z5.000\nG0 X0.000 Y0.000\nG1 Z-1.000 F120.000\nG2 X10.000 Y0.000 Z-1.000 I5.000 J0.000 K0.000 F200.000\nM30\n",
    "pcb2gcode and Mach3: G64 P, G40.1, G50, G97, A0": "G21 G90 G64 P0.01 G40.1 G50 G97\nG0 Z5 A0.\nG0 X0 Y0\nG1 Z-1 F200\nG1 X10\nM30\n",
    "a program named with letters": "%\nOPart Operation.1\nG21 G90\nG0 Z5\nG0 X0 Y0\nG1 Z-1 F200\nG1 X9\nM30\n%\n",
    "arcs by radius, both ways round, short and long": "G21 G90\nG0 Z5\nG0 X0 Y0\nG1 Z-1 F200\nG2 X10 Y10 R10\nG3 X20 Y0 R12\nG2 X30 Y0 R-8\nG3 X40 Y5 R-9\nM30\n",
    "arcs by radius in inches, relative": "G20 G90\nG0 Z.2\nG0 X0 Y0\nG1 Z-.05 F10\nG91\nG2 X.5 Y.5 R.5\nG3 X.25 Y-.25 R.3\nG90\nM2\n",
    "G81 at a list of holes, G99": "G21 G90 G17 G40 G49 G80\nG0 Z10\nG0 X0 Y0\nG99 G81 X5 Y5 Z-3 R1 F100\nX15\nX25 Y15\nG80\nG0 Z10\nM30\n",
    "G83 pecks, inch, G98": "G20 G90\nG0 Z1.\nG98 G83 X1. Y1. Z-.5 R.1 Q.125 F5.\nX2.\nG80\nM30\n",
    "G82 with a dwell": "G21 G90\nG0 Z5\nG82 X5 Y5 Z-2 R1 P500 F80\nX9\nG80\nM2\n",
    "Easel: a dwell after the spindle starts": "G21\nG90\nM3 S12000\nG4 P1.8\nG0 Z5\nG0 X1 Y1\nG1 Z-1 F100\nG1 X9\nM5\n",
    "a mill post: length offset, G55, G91.1": "%\nO1001 (PART)\nG21 G90 G94 G91.1 G40 G49 G17\nT1 M6\nS9000 M3\nG55\nG0 G43 Z15 H1\nG0 X0 Y0\nG1 Z-1 F200\nG2 X10 Y0 I5 J0\nM9\nM5\nM30\n%\n",
    "Vectric: X and Y before any height": "G21 G90\nG0X0.000Y0.000Z5.000\nG0X10Y10\nG1Z-1F200\nG1X30\nM30\n",
}


@pytest.mark.parametrize("name", SAME)
def test_the_rewritten_program_cuts_the_same_path(corpus, name):
    text = SAME[name]
    t, got, err = corpus.ours(text)
    assert err is None, err
    ref = corpus.reference(text)
    if ref["cycles"] == 0:
        assert got["feed_mm"] == pytest.approx(ref["feed_mm"], rel=2e-3)
    assert got["lo"] + got["hi"] == pytest.approx(ref["lo"] + ref["hi"], abs=0.02)
    for c in t.changes:
        assert c["why"] and isinstance(c["after"], list)


def test_every_peck_of_a_g83_goes_deeper_and_clears_the_hole():
    t = T.transform("G21 G90\nG0 Z10\nG99 G83 X5 Y5 Z-6 R1 Q2 F100\nG80\nM30\n", BOX)
    segs = gcode.parse(T.runnable(t.text))
    cuts = [s.z for s in segs if not s.rapid]
    assert cuts == [-1, -3, -5, -6]
    assert all((s.x, s.y) == (5, 5) for s in segs if s.z < 1)
    assert [s.z for s in segs if s.rapid].count(1) >= 4      # back to R between pecks


def test_rapids_of_a_cycle_never_go_sideways_below_its_start():
    t = T.transform("G21 G90\nG0 Z8\nG99 G81 X0 Y0 Z-4 R2 F100\nX30\nY30\nG80\nM30\n", BOX)
    last = None
    for s in gcode.parse(T.runnable(t.text)):
        if last and (s.x, s.y) != (last.x, last.y):
            assert min(s.z, last.z) >= 2
        last = s


def test_sideways_before_any_height_goes_high_first():
    t = T.transform("G21 G90\nG0 X10 Y10\nG0 Z5\nG1 Z-1 F100\nG1 X20\nM2\n", BOX)
    segs = gcode.parse(T.runnable(t.text))
    assert segs[0].machine and segs[0].z == BOX["Z"][1] and (segs[1].x, segs[1].y) == (10, 10) and math.isnan(segs[1].z)
    assert T.transform("G21 G90\nG0 X10 Y10\nG0 Z5\n", None).refused[0]["line"] == 2


@pytest.mark.parametrize("text,words", [
    ("G21 G90\nG0 Z5\nG54\nG1 X1 F100\nG55\nG1 X2\n", "two work"),
    ("G21 G90\nG0 Z5\nG0 X0 Y0\nG2 X10 Y0 R2 F100\n", "cannot reach"),
    ("G21 G90\nG0 Z5\nG0 X0 Y0\nG2 X0 Y0 R2 F100\n", "full circle"),
    ("G21 G90\nG0 Z5\nG81 X1 Y1 R1 F100\n", "depth"),
    ("G21 G91\nG0 Z5\nG81 X1 Y1 Z-3 R1 F100\n", "G91"),
    ("G21 G90\nG0 Z5\nG81 X1 Y1 Z3 R1 F100\n", "above its start"),
    ("G21\n" + "".join(f"G1 X{i} Y0 E{i}.5 F900\n" for i in range(20)), "3D printer"),
    ("G21\nM4\n" + "".join(f"G1 X{i} S{i * 10} F900\n" for i in range(20)), "laser"),
])
def test_what_is_still_refused_says_why(text, words):
    r = T.transform(text, BOX).refused
    assert r and words in r[0]["why"], r


def test_a_cycle_straight_after_home_is_refused_not_guessed():
    t = T.transform("G21 G90\nG28\nG0 X1 Y1\nG81 X5 Y5 Z-3 R1 F100\nG80\nM2\n", BOX)
    assert "before any Z height" in t.refused[0]["why"]


@pytest.mark.parametrize("src, centre, ends", [
    ("G18 G2 X10 Z0 I5 K0", (5, 0), "down"), ("G18 G3 X10 Z0 I5 K0", (5, 0), "up"),
    ("G18 G2 X10 Z0 R5", (5, 0), "down"), ("G18 G3 X10 Z0 R5", (5, 0), "up"),
    ("G19 G3 Y10 Z0 J5 K0", (5, 0), "down"), ("G19 G2 Y10 Z0 J5 K0", (5, 0), "up")])
def test_a_standing_arc_goes_the_right_way(src, centre, ends):
    """Fusion's lead-ins are G18/G19 arcs. Grbl (gcode.c) takes G18's axes as Z then X, so its G2 from left to right
    dips, which is the reverse of what a drawing with X to the right suggests. G19 is Y then Z."""
    t = T.transform(f"G21 G90\nG0 Z5\nG0 X0 Y0\nG1 Z0 F200\n{src}\nG17\nG1 X20 Y20\nM30\n", BOX)
    assert not t.refused, t.refused
    segs = gcode.parse(T.runnable(t.text))
    u = (lambda s: s.y) if "G19" in src else (lambda s: s.x)
    arc = [s for s in segs if not s.rapid and 0.01 < u(s) < 9.99]
    assert len(arc) > 20 and all(abs(math.hypot(u(s) - centre[0], s.z) - 5) < .01 for s in arc)
    assert all((s.z > 0) == (ends == "up") for s in arc)


@pytest.mark.parametrize("src, why", [
    ("G21 G90\n#1 = 5\nG0 Z5\n", "calculates as it runs"), ("G21\nO100 sub\nG0 Z5\n", "calculates as it runs"),
    ("G21 G90\nG0 Z5\nG0 A45.\n", "three axes"),
    ("G21 G90\nM3 S1000\n" + "".join(f"G1 X{i} Y{i} F500\n" for i in range(20)), "never sets a height")])
def test_what_cannot_be_cut_here_is_said_in_words(src, why):
    t = T.transform(src, BOX)
    assert t.refused and why in t.refused[0]["why"]
