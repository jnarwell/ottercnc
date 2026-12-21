"""The policy decides what may reach the controller. Default is refuse."""
import pytest

from policy import Limits, Policy, Refused

LIM = Limits(max_step_mm=1.0, max_excursion_mm=2.0, max_feed=300.0, axes=frozenset("XY"))


def pol() -> Policy:
    return Policy(LIM)


@pytest.mark.parametrize("line", ["?", "$I", "$G", "$$", "$#"])
def test_queries_allowed(line):
    pol().check(line)


@pytest.mark.parametrize("line", [
    "$100=40", "$RST=*", "$SLP", "$C", "$N0=G0X0", "$X", "$H", "$J=G91X1F100",
    "M3 S10000", "M4", "S1000", "G38.2 Z-5 F50", "G28", "G30", "G10 L2 P1 X0",
    "G92 X0", "G0 X0.1", "G20", "G53 G1 X1 F100", "G1 X0.1 F100",  # absolute mode not set
    "G91 G21 G94 G1 Z-0.1 F30",  # Z not in run axes
    "G91 G21 G94 G1 Y0.1",  # no feed
    "G91 G21 G94 G1 Y0.1 F1000",  # feed over limit
    "G91 G21 G94 G1 Y1.5 F30",  # step over limit
    "G91 G21 G94 G1 Y0.1 F30 M3", "", "   ", "G91 G21 G94 G1 Y0.1 F30\nM3",
])
def test_refused(line):
    with pytest.raises(Refused):
        pol().check(line)


def test_relative_move_allowed_and_tracked():
    p = pol()
    p.check("G91 G21 G94 G1 Y-0.100 F30")
    p.check("G91 G21 G94 G1 Y-0.100 F30")
    assert p.offset == pytest.approx({"X": 0.0, "Y": -0.2, "Z": 0.0})


def test_excursion_limit():
    p = pol()
    for _ in range(20):
        p.check("G91 G21 G94 G1 Y0.1 F30")
    with pytest.raises(Refused):
        p.check("G91 G21 G94 G1 Y0.1 F30")


def test_refused_move_does_not_change_offset():
    p = pol()
    with pytest.raises(Refused):
        p.check("G91 G21 G94 G1 Y5 F30")
    assert p.offset["Y"] == 0.0


def test_dwell_allowed():
    pol().check("G4 P0.5")


def test_unlock_and_home_need_explicit_grant():
    p = Policy(LIM, allow_unlock=True, allow_home=True)
    p.check("$X")
    p.check("$H")
