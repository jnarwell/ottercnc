"""The V-bit's exact sweep over the stock against the slow one it replaced: the cone stamped along the move."""
import math

import numpy as np
import pytest

from cam import stocksim as SS
from cam.geom import Stock
from cam.tools import TOOLS

V = TOOLS["301"]


def _stamped(moves, tool, stock, res, step):
    hm = SS.Heightmap(stock, res=res)
    flat = hm.h.ravel()
    for (xa, ya, za), (xb, yb, zb) in zip(moves, moves[1:]):
        k = max(1, int(math.ceil(max(math.hypot(xb - xa, yb - ya), abs(zb - za)) / step)))
        for t in np.arange(0, k + 1) / k:
            x, y, z = xa + (xb - xa) * t, ya + (yb - ya) * t, za + (zb - za) * t
            if z >= 0:
                continue
            idx, d = hm._cells(x, y, SS._radius(tool, z))
            flat[idx] = np.minimum(flat[idx], SS._surface(tool, z, d))
    return hm.h


@pytest.mark.parametrize("seed", range(6))
def test_the_exact_sweep_is_the_stamped_one(seed):
    rng = np.random.default_rng(seed)
    stock = Stock(24, 20, 12)
    p = np.column_stack([rng.uniform(-2, 26, 14), rng.uniform(-2, 22, 14), rng.uniform(-6, 1, 14)])
    p[4, :2] = p[3, :2]                     # a plunge
    p[7, 2] = p[6, 2]                       # a level move
    p[10] = p[9] + [0.004, 0.0, -0.5]       # steeper than the cone
    moves = [tuple(map(float, m)) for m in p]
    _, hm = SS.check(moves, V, stock, res=0.2)
    ref = _stamped(moves, V, stock, 0.2, 0.01)
    on = np.isfinite(ref)
    e = hm.h[on] - ref[on]
    assert ref[on].min() < -2 and (ref[on] < 0).mean() > 0.2      # it cut something
    assert e.max() < 1e-6, "material left that the cutter took"
    assert e.min() > -0.02, "material gone that the cutter never reached"


def test_a_plunge_into_stock_is_still_caught():
    stock = Stock(24, 20, 12)
    bad, _ = SS.check([(5., 5., 2.), (5., 5., -1.), (12., 5., -1.)], V, stock)
    assert [b.index for b in bad] == [1] and bad[0].engaged == pytest.approx(1.0, abs=0.06)
    ok, _ = SS.check([(5., 5., 2.), (5., 5., 0.), (12., 5., -0.3), (5., 5., -0.3), (5., 5., 1.), (5., 5., -0.3)], V, stock)
    assert ok == []
