// What CAD and drawing programs really write: splines and ellipses, arcs with packed flags, tilted ellipses, sketches on
// the back, drawings with no units (found by reading real files, 2026-12-30). Sizes are checked against the exact curve.
import test from 'node:test';
import assert from 'node:assert/strict';
import { parseDXF, pathToPolys, splinePts } from '../js/ws/importers.js';
import { doWork } from '../js/ui/page_work.js';

const dxf = (ents, units = 4) => ['0', 'SECTION', '2', 'HEADER', ...(units == null ? [] : ['9', '$INSUNITS', '70', `${units}`]), '0', 'ENDSEC', '0', 'SECTION', '2', 'ENTITIES', ...ents.flat().map(String), '0', 'ENDSEC', '0', 'EOF'].join('\n');
const box = pts => [Math.min(...pts.map(p => p[0])), Math.min(...pts.map(p => p[1])), Math.max(...pts.map(p => p[0])), Math.max(...pts.map(p => p[1]))];
const close = (a, b, tol = 0.02) => a.forEach((v, i) => assert.ok(Math.abs(v - b[i]) <= tol, `${a} is not ${b}`));

test('a circle written as a weighted SPLINE stays round, and closes', () => {
  const w = Math.SQRT1_2, P = [[1, 0], [1, 1], [0, 1], [-1, 1], [-1, 0], [-1, -1], [0, -1], [1, -1], [1, 0]].map(([x, y]) => [20 * x, 20 * y]);
  const knots = [0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 4], W = [1, w, 1, w, 1, w, 1, w, 1];
  const r = parseDXF(dxf([[0, 'SPLINE', 8, 0, 70, 12, 71, 2, 72, 12, 73, 9], knots.map(k => [40, k]).flat(), W.map(k => [41, k]).flat(), P.map(([x, y]) => [10, x, 20, y]).flat()]));
  const e = r.entities[0];
  assert.equal(e.closed, true);
  assert.deepEqual(r.skipped, {});
  for (const p of e.pts) assert.ok(Math.abs(Math.hypot(...p) - 20) < 0.002);
  for (let i = 0; i + 1 < e.pts.length; i++) assert.ok(20 - Math.hypot((e.pts[i][0] + e.pts[i + 1][0]) / 2, (e.pts[i][1] + e.pts[i + 1][1]) / 2) < 0.012);
  assert.equal(splinePts(3, [0, 1], [[0, 0]], []), null);
});

test('an ELLIPSE turned 90 degrees has its size the right way round', () => {
  const e = parseDXF(dxf([[0, 'ELLIPSE', 8, 0, 10, 5, 20, 5, 11, 0, 21, 30, 40, 0.5, 41, 0, 42, 2 * Math.PI]])).entities[0];
  assert.equal(e.closed, true);
  close(box(e.pts), [-10, -25, 20, 35]);
});

test('shapes drawn on the back (extrusion -Z) are mirrored in X, lines are not', () => {
  const r = parseDXF(dxf([[0, 'CIRCLE', 8, 0, 10, -30, 20, 10, 40, 4, 230, -1], [0, 'ARC', 8, 0, 10, -10, 20, 0, 40, 5, 50, 0, 51, 90, 230, -1], [0, 'LINE', 8, 0, 10, 1, 20, 2, 11, 3, 21, 4, 230, -1]]));
  assert.equal(r.entities[0].cx, 30);
  close(box(r.entities[1].pts), [5, 0, 10, 5]);
  assert.deepEqual(r.entities[2].pts, [[1, 2], [3, 4]]);
});

test('SVG arcs: flags with nothing between them, and a tilted ellipse', () => {
  const [a] = pathToPolys('M0 0a5 5 0 0110 0'), [b] = pathToPolys('M0 0 a 5 5 0 0 1 10 0');
  assert.deepEqual(a, b);
  close(box(a.pts), [0, -5, 10, 0]);
  const [c] = pathToPolys('M-20 0 A20 5 0 0 1 20 0');       // half of a 40 x 10 ellipse: 5 high, not 12.5
  close(box(c.pts), [-20, -5, 20, 0]);
  const [d] = pathToPolys('M0 -20 A20 5 90 0 1 0 20');
  close(box(d.pts), [0, -20, 5, 20]);
});

test('path data that stops early draws what came before, and never a NaN', () => {
  for (const s of ['M0 0 L10 0 L10', 'M0 0 L5 5 C1 2 3', 'M0 0 L5 5 &', '5 5 M0 0 L1 1', 'M0 0 L4 4 Z 7 L']) for (const p of pathToPolys(s)) assert.ok(p.pts.flat().every(Number.isFinite), s);
});

test('a DXF with no units asks, and takes the answer', () => {
  const data_b64 = Buffer.from(dxf([[0, 'LWPOLYLINE', 8, 0, 90, 4, 70, 1, 10, 0, 20, 0, 10, 12, 20, 0, 10, 12, 20, 8, 10, 0, 20, 8]], null)).toString('base64');
  const w = { kind: 'import', format: 'dxf', name: 'sign.dxf', data_b64, thickness: 6 };
  assert.match(doWork(w).units_question, /12 x 8 mm.*304\.8 x 203\.2 mm/);
  const r = doWork({ ...w, units: 'in' });
  assert.equal(r.units_question, undefined);
  assert.deepEqual(r.draft.outline.polygon[2], [304.8, 203.2]);
});

test('a line drawn there and back is not taken for the outline, and lines that only touch are said so', async () => {
  const { draftFromPolys } = await import('../js/views/part_import.js');
  const flat = { kind: 'poly', closed: true, pts: [[0, 0], [0, 90], [0, 40]] }, part = { kind: 'poly', closed: true, pts: [[5, 5], [25, 5], [25, 15], [5, 15]] };
  const { draft, notes } = draftFromPolys({ entities: [flat, part] }, 6);
  assert.ok(notes.some(n => /1 line with no width left out/.test(n)), notes.join('; '));
  assert.ok(JSON.stringify(draft.outline).includes('20'));
  assert.throws(() => draftFromPolys({ entities: [{ kind: 'poly', closed: false, pts: [[0, 0], [10, 0]] }, { kind: 'poly', closed: false, pts: [[10, 0], [20, 5]] }, { kind: 'poly', closed: false, pts: [[10, 0], [10, 9]] }] }, 6), /never close|closed shapes/);
});

test("another program's own file is named, with what to export from it", async () => {
  const { notAPart } = await import('../js/views/file_draft.js');
  assert.match(notAPart('sign.C2D'), /Carbide Create design.*G-code/);
  assert.match(notAPart('a.b.sldprt'), /save it as STEP/);
  assert.match(notAPart('job.nc'), /open it in Control/);
  assert.match(notAPart('noext'), /reads STEP, DXF, SVG and STL/);
});

test('an STL with a corner that is not a number, and a binary DXF, are refused in words', async () => {
  const { parseSTL } = await import('../js/views/part_import.js');
  const { parseDXF } = await import('../js/ws/importers.js');
  const stl = c => new TextEncoder().encode(`solid a\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\nvertex ${c} 0 0\nvertex 0 9 0\nendloop\nendfacet\nendsolid`).buffer;
  assert.equal(parseSTL(stl('9')).verts.length, 9);
  assert.throws(() => parseSTL(stl('2.0e+0x')), /damaged/);
  assert.throws(() => parseDXF('AutoCAD Binary DXF\r\n\x1a\0\0\0SECTION'), /binary DXF.*ASCII/);
});
