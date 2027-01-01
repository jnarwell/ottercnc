"""The Plan step's carved stock (studio/js/viewport/carve3d.js, on the graphics card) against heights worked out here
from the same path, for a flat, a V and a ball cutter, whole and part-way, in both browser engines."""
import functools
import http.server
import pathlib
import threading

import numpy as np
import pytest

sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright
ROOT = pathlib.Path(__file__).resolve().parent
PTS = [[5, 5, 3], [5, 5, 0], [25, 5, -1.5], [25, 20, -1.5], [8, 20, -2.0], [8, 12, -0.7], [20, 12, -0.7], [20, 12, 3], [30, 25, 3],
       [30, 25, -2.5], [30, 25, 3], [12, 26, 3], [12, 26, 0], [22, 28, -3], [22, 28, 3]]
MID = [15.0, 20.0, -1.8]
CUTTERS = {"flat": {"kind": "flat", "dia_mm": 3.175}, "vee": {"kind": "vee", "dia_mm": 12.7, "angle_deg": 60}, "ball": {"kind": "ball", "dia_mm": 6.0}}
JS = """async ([pts, cut, q, mid]) => {
  const T = await import('/twin/vendor/three.module.js'), C = await import('/js/viewport/carve3d.js');
  const r = new T.WebGLRenderer({ canvas: document.createElement('canvas') });
  if (!C.carveSupported(r)) return null;
  const c = C.createCarve(r), k = '#111';
  c.set({ id: 't', lo: [0, 0, 0], size: [40, 32, 4], pts, parts: [{ from: 0, to: pts.length - 1, cutter: cut }], code: () => 0, colour: '#ccc',
    colours: { cut: k, finish: k, ramp: k, link: k, drill: k, air: k } });
  if (mid) { c.carveTo(pts.length - 1); c.carveTo(4, mid, true); } else { c.carveTo(3); c.carveTo(9); c.carveTo(pts.length - 1); }
  return c.heights(q); }"""


class _Files(http.server.SimpleHTTPRequestHandler):
    def translate_path(self, p):
        p = p.split("?")[0]
        return str(ROOT / "twin" / p[6:]) if p.startswith("/twin/") else str(ROOT / "studio" / p.lstrip("/"))

    def log_message(self, *a):
        pass


def _reference(cut, path, q):
    r, k, h = cut["dia_mm"] / 2, np.tan(np.radians(cut.get("angle_deg", 0) / 2)), np.zeros(len(q))
    for a, b in zip(path, path[1:]):
        a, b = np.array(a, float), np.array(b, float)
        for t in np.linspace(0, 1, max(2, int(np.linalg.norm(b - a) / 0.01))):
            x = a + (b - a) * t
            if x[2] >= 0:
                continue
            d = np.hypot(*(q - x[:2]).T)
            m = d <= r
            up = {"flat": lambda s: 0.0 * s, "vee": lambda s: s / k, "ball": lambda s: r - np.sqrt(np.maximum(0, r * r - s * s))}[cut["kind"]]
            h[m] = np.minimum(h[m], x[2] + up(d[m]))
    return np.maximum(h, -4)


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_the_drawn_stock_is_the_one_the_path_cuts(engine):
    rng = np.random.default_rng(1)
    q = np.column_stack([rng.uniform(.5, 39.5, 2000), rng.uniform(.5, 31.5, 2000)])
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_Files))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as p:
            try:
                b = getattr(p, engine).launch()
            except Exception as exc:  # the engine is not installed here
                pytest.skip(str(exc).splitlines()[0])
            pg = b.new_page()
            pg.goto(f"http://127.0.0.1:{srv.server_port}/js/viewport/carve3d.js")
            for cut in CUTTERS.values():
                for mid in (None, MID):
                    got = pg.evaluate(JS, [PTS, cut, q.tolist(), mid])
                    if got is None:
                        pytest.skip("no float textures here")
                    e = np.abs(np.array(got) - _reference(cut, PTS if mid is None else [*PTS[:5], mid], q))
                    assert np.median(e) < 0.005 and np.percentile(e, 99) < 0.05, (cut["kind"], mid)
                    assert (e > 0.1).mean() < 0.005, (cut["kind"], mid)   # only points within a cell of a vertical wall
            b.close()
    finally:
        srv.shutdown()
