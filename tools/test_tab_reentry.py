"""A tabbed cut-out's own toolpath passes the ramp check: a pass that goes back to where the pass above
started may land 0.1 um off (moves are written to 0.0001 mm), which is not a plunge. A real one still is."""
from dataclasses import replace

import pytest
from shapely.geometry import box

from cam import ops, stocksim, tools
from cam.geom import Stock

T112 = tools.TOOLS["112"]


def _bad(w, h, d, doc, last=0.5, th=1.5):
    tool, part, th = replace(T112, doc=doc), box(5, 5, 5 + w, 5 + h), min(th, d / 2)
    rough = ops.profile("r", part, tool, d - last, tabs=4 if th > last else 0, tab_h=th - last, tab_w=6)
    final = ops.profile("f", part, tool, d, tabs=4, tab_h=th, tab_w=6, start=d - last)
    return stocksim.check(rough.moves + final.moves, tool, Stock(w + 10, h + 10, d))[0]


@pytest.mark.parametrize("w,h,d,doc", [(100, 40, 6, .5), (34, 34, 3, .5), (34, 34, 3, .2), (87.75, 84, 5.75, .2),
                                       (135, 84.56, 3, .1), (49, 52.15, 5.75, .15)])
def test_tabbed_outline_passes_its_own_ramp_check(w, h, d, doc):
    assert _bad(w, h, d, doc) == []


@pytest.mark.parametrize("overlap,caught", [(0.0, False), (0.015, False), (0.05, True), (0.1, True), (1.0, True)])
def test_a_real_plunge_beside_a_slot_is_still_caught(overlap, caught):
    slot = [(5, 20, 3, 0), (5, 20, .2, 0), (35, 20, -.99, 0), (5, 20, -.99, 0), (35, 20, -.99, 0)]
    down = [(35, 20, 1, 0), (20, 20 + overlap, 1, 0), (20, 20 + overlap, -.95, 0)]
    st = Stock(40, 40, 6)
    base = len(stocksim.check(slot, T112, st)[0])
    assert (len(stocksim.check(slot + down, T112, st)[0]) > base) is caught


def test_the_rim_allowed_is_the_planners_own_shift():
    from intent.model import COMP_MAX_MM
    assert COMP_MAX_MM < stocksim.EDGE_MM < 0.02


def test_a_lift_over_a_tab_follows_the_corner_back():
    """The retrace ended 1 mm back round a corner and the next move cut straight across it into the part."""
    from cam import dfm
    from intent.solve import lift_exits
    tool, part = replace(tools.TOOLS["201"], doc=1.0), box(5, 5, 80.71, 96)
    for w in (30, 33, 36, 39, 42, 75.71):
        op = ops.profile("p", box(5, 5, 5 + w, 96), tool, 9, tabs=4, tab_h=1.5, tab_w=w - 8 if w < 75 else 6)
        op.moves = lift_exits(op.moves)
        assert dfm.gouges(op) == 0, w


def test_a_lift_inside_the_slot_returns_to_where_it_started():
    from intent.solve import lift_exits
    path = [(0, 0, -2, 9), (3, 0, -2, 9), (3, .5, -2, 9), (3, .5, -1.5, 9), (3, 5, -1.5, 9)]
    out = lift_exits(path)
    i = max(k for k, m in enumerate(out) if m[2] <= -1.5 and m[:2] == (3, .5))
    assert out[i][2] == -1.5 and out[i + 1][:2] == (3, 5) and (3, 0) in [m[:2] for m in out[3:i]]
