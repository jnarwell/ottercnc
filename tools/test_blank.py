"""The blank as the person measured it (stock.blank): the page and the planner place the part on it the same
way, and the clamps the page draws reach onto the stock, stay off the part and stand in the T-slots."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from intent import fixture as FX

JS = Path(__file__).parent / "studio" / "js"
needs_node = pytest.mark.skipif(not shutil.which("node"), reason="needs node")
PARTS = [(34, 34), (12.5, 7), (180, 20)]
BLANKS = [None, {"x": 200, "y": 150, "at": "middle"}, {"x": 200, "y": 150, "at": "corner"}, {"x": 181, "y": 40, "at": "corner"},
          {"x": 5, "y": 5, "at": "middle"}, {"x": 0, "y": 90, "at": "corner"}]


def node(src: str):
    r = subprocess.run(["node", "--input-type=module", "-e", src], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def _setup(w, d, blank):
    st = {"mode": "model", "x": 0, "y": 0, "z": 6, "sides": 15, "top": 1, "bottom": 0, **({"blank": blank} if blank else {})}
    return {"stock": st, "features": [{"id": "o", "kind": "profile", "depth": 6, "geometry": {"polygon": [[3, 2], [3 + w, 2], [3 + w, 2 + d], [3, 2 + d]]},
                                       "intent": {"tolerance_mm": .1}}]}


@needs_node
def test_the_page_and_the_planner_put_the_part_in_the_same_place():
    setups = [_setup(w, d, b) for w, d in PARTS for b in BLANKS]
    js = node(f"import {{ stockFrame }} from {json.dumps((JS / 'ws' / 'doc.js').as_uri())}; "
              f"console.log(JSON.stringify({json.dumps(setups)}.map(stockFrame)))")
    for s, got in zip(setups, js):
        want = FX.stock_frame(s)
        assert {k: pytest.approx(v) for k, v in want.items()} == got, s["stock"].get("blank")


def test_the_measured_blank_is_the_stock_that_is_planned():
    fr = FX.stock_frame(_setup(34, 34, {"x": 200, "y": 150, "at": "corner"}))
    assert (fr["x"], fr["y"]) == (200, 150)
    assert (3 - fr["x0"], 2 - fr["y0"]) == (15, 15)      # by the corner: room for the cutter, no more
    mid = FX.stock_frame(_setup(34, 34, {"x": 200, "y": 150, "at": "middle"}))
    assert (3 - mid["x0"], 2 - mid["y0"]) == (83, 58)


@needs_node
@pytest.mark.parametrize("pitch", [0, 99.2, 102.6])
@pytest.mark.parametrize("blank", [{"x": 64, "y": 64, "at": "middle"}, {"x": 200, "y": 150, "at": "corner"}, {"x": 300, "y": 90, "at": "middle"}])
def test_clamps_reach_onto_the_stock_and_stay_off_the_part(pitch, blank):
    m = FX.blank_margins({"blank": blank}, 34, 34)
    fr = {"x": blank["x"], "y": blank["y"], "z": 6}
    n = 4 if not pitch or fr["x"] > pitch + 20 else 2
    out = node("globalThis.localStorage = { getItem: () => null, setItem() {} }; "
               f"const {{ stackFromAnswers }} = await import({json.dumps((JS / 'flows' / 'job_setup.js').as_uri())}); "
               f"console.log(JSON.stringify(stackFromAnswers({{}}, {{hold: 'clamps', under: 'spoilboard', count: {n}}}, {json.dumps(fr)}, 'mm', "
               f"{{margins: {json.dumps(m)}, pitch: {pitch}}})))")
    clamps = [a["rect"] for a in out["around"] if a["kind"] == "clamp"]
    assert len(clamps) == n
    part = (m[0], m[1], m[0] + 34, m[1] + 34)
    for x0, y0, x1, y1 in clamps:
        on = (min(x1, fr["x"]) - max(x0, 0), min(y1, fr["y"]) - max(y0, 0))
        assert min(on) >= 3.9, "the nose sits on the stock"
        assert x0 < 0 or y0 < 0 or x1 > fr["x"] or y1 > fr["y"], "the heel stands on the bed, not in the stock"
        assert x1 <= part[0] - 6.35 or x0 >= part[2] + 6.35 or y1 <= part[1] - 6.35 or y0 >= part[3] + 6.35, "a 1/4 in cutter passes"
    if pitch:   # the slots run front to back: every clamp stands on a slot line
        mids = sorted({round((r[0] + r[2]) / 2, 1) for r in clamps})
        assert all(abs((b - a) - pitch) < .2 for a, b in zip(mids, mids[1:]))
