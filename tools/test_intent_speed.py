"""Solve speed (audit 1, B4): the default Studio document solved in 150 s; the engagement
heightmap is now closed-form per window and the whole job solves in a few seconds.

    uv run pytest -q -p no:cacheprovider test_intent_speed.py
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np

from intent import api
from intent.engage import CELL, Heightmap

DEFAULT_JOB = json.loads((Path(__file__).parent / "intent" / "audit_default_job.json").read_text())


def test_default_job_solves_under_10_s():
    t = time.perf_counter()
    plan = api.solve(DEFAULT_JOB)
    assert plan["ok"], plan["errors"]
    assert time.perf_counter() - t < 10.0


def test_heightmap_full_slot_and_side_cut():
    hm = Heightmap((0, 0), (20, 10), 4.0)
    ae, ap = hm.move((2, 5, -1.0), (18, 5, -1.0))
    assert abs(ae - 1.0) < 0.05 and abs(ap - 1.0) < 1e-6
    # a parallel pass 1 mm over takes about a quarter of the diameter (new material only)
    ae2, _ = hm.move((2, 6, -1.0), (18, 6, -1.0))
    assert 0.2 < ae2 < 0.32
    # the same pass again cuts nothing
    assert hm.move((2, 6, -1.0), (18, 6, -1.0)) == (0.0, 0.0)


def test_heightmap_ramp_lowest_tip_per_cell():
    hm = Heightmap((0, 0), (20, 10), 2.0)
    hm.move((2, 5, 0.0), (12, 5, -1.0))
    # the cell under the end of the ramp is at the ramp's lowest Z, mid-ramp at about half
    ix = lambda x: int(round((x - hm.lo[0]) / CELL))
    iy = int(round((5 - hm.lo[1]) / CELL))
    assert abs(hm.h[iy, ix(12)] + 1.0) < 1e-3
    assert abs(hm.h[iy, ix(7)] + 0.6) < 0.06   # covered down to t=0.6 by the disc ahead
    assert np.all(hm.h[:, ix(0.5)] == 0.0)
