// Hunt round, cam batch: drawings come in as the CAD drew them (joined lines, arcs in polylines,
// group transforms, the real outline, islands), and "Loosen what matters" knows where to go.
import test from 'node:test';
import assert from 'node:assert/strict';
import { parseDXF, bulgePts, parseTransform, apply, mul, similarity } from '../js/ws/importers.js';
import { draftFromPolys, joinOpen } from '../js/views/part_import.js';
import { loosenTargets } from '../js/views/flow_logic.js';

const dxf = ents => ['0', 'SECTION', '2', 'HEADER', '9', '$INSUNITS', '70', '4', '0', 'ENDSEC', '0', 'SECTION', '2', 'ENTITIES', ...ents.flat(), '0', 'ENDSEC', '0', 'EOF'].join('\n');
const line = (x0, y0, x1, y1) => ['0', 'LINE', '8', '0', '10', x0, '20', y0, '11', x1, '21', y1].map(String);
const circle = (x, y, r) => ['0', 'CIRCLE', '8', '0', '10', x, '20', y, '40', r].map(String);
const arc = (x, y, r, a0, a1) => ['0', 'ARC', '8', '0', '10', x, '20', y, '40', r, '50', a0, '51', a1].map(String);
const lw = (pts, closed, bulges = []) => ['0', 'LWPOLYLINE', '8', '0', '90', String(pts.length), '70', closed ? '1' : '0',
  ...pts.flatMap((p, i) => ['10', String(p[0]), '20', String(p[1]), ...(bulges[i] ? ['42', String(bulges[i])] : [])])];
const bbox = pts => [Math.min(...pts.map(p => p[0])), Math.min(...pts.map(p => p[1])), Math.max(...pts.map(p => p[0])), Math.max(...pts.map(p => p[1]))];

test('an outline drawn as separate LINEs (in any order and direction) is one closed outline; circles are holes', () => {
  // 100 x 60 with a rounded corner (an ARC) between two lines, lines out of order and one reversed
  const d = dxf([line(0, 0, 90, 0), line(0, 60, 0, 0), arc(90, 10, 10, 270, 360), line(100, 60, 0, 60), line(100, 10, 100, 60.004),
    circle(15, 15, 3), circle(85, 45, 5)]);
  const { draft, notes } = draftFromPolys(parseDXF(d), 6);
  const ol = draft.outline.polygon;
  assert.ok(ol, 'a joined outline');
  assert.deepEqual(bbox(ol).map(v => Math.round(v * 100) / 100), [0, 0, 100, 60]);
  assert.deepEqual(draft.holes.map(h => [h.x, h.y, h.dia]), [[15, 15, 6], [85, 45, 10]], 'both circles are holes, never the outline');
  assert.ok(notes.includes('1 outline joined from lines and arcs'), notes.join(' | '));
  assert.ok(!notes.some(n => /open line/.test(n)));
});

test('ends further apart than the join tolerance stay open and are said so', () => {
  const r = joinOpen([{ kind: 'poly', closed: false, pts: [[0, 0], [10, 0]] }, { kind: 'poly', closed: false, pts: [[10.5, 0], [10, 10]] }]);
  assert.equal(r.loops.length, 0);
  assert.equal(r.open, 2);
});

test('an arc inside a polyline (bulge) stays an arc', () => {
  // 60 x 40 with the right edge a semicircle bulging out (bulge 1 = 180 degrees, counter-clockwise)
  const d = dxf([lw([[0, 0], [60, 0], [60, 40], [0, 40]], true, [0, 1, 0, 0])]);
  const e = parseDXF(d).entities[0];
  const [, , x1] = bbox(e.pts);
  assert.ok(Math.abs(x1 - 80) < 0.02, `bulged out to x = 80, got ${x1}`);
  assert.ok(e.pts.length > 20, 'the arc is many points, not one chord');
  for (const p of e.pts.filter(q => q[0] > 60.001)) assert.ok(Math.abs(Math.hypot(p[0] - 60, p[1] - 20) - 20) < 0.011, 'on the arc');
  // and the sign: a negative bulge goes the other way
  const back = bulgePts([[0, 0, -1], [10, 0, 0]], false);
  assert.ok(back.some(p => p[1] > 4.9), 'clockwise half circle goes up from (0,0) to (10,0)');
});

test('the outline is the shape that holds the others, shapes outside it are left out, islands stand', () => {
  const d = dxf([lw([[0, 0], [120, 0], [120, 80], [0, 80]], true),           // outline
    lw([[20, 20], [100, 20], [100, 60], [20, 60]], true),                     // pocket
    lw([[50, 35], [70, 35], [70, 45], [50, 45]], true),                       // island in it
    circle(10, 10, 2.5),                                                      // hole
    circle(300, 300, 50)]);                                                   // a big circle off to the side
  const { draft, notes } = draftFromPolys(parseDXF(d), 6);
  assert.deepEqual(bbox(draft.outline.polygon), [0, 0, 120, 80], 'the outline, not the biggest circle');
  assert.equal(draft.pockets.length, 1);
  const pk = draft.pockets[0];
  assert.equal(pk.islands.length, 1);
  assert.deepEqual(bbox(pk.islands[0]), [50, 35, 70, 45]);
  assert.ok(pk.depth < 6, 'not cut through, so the island stays joined');
  assert.deepEqual(draft.holes, [{ x: 10, y: 10, dia: 5 }]);
  assert.ok(notes.includes('1 shape outside the outline left out'), notes.join(' | '));
  assert.ok(notes.some(n => /island standing/.test(n)));
});

test('a drawing with thousands of holes nests quickly', () => {
  const ents = [lw([[0, 0], [500, 0], [500, 500], [0, 500]], true)];
  for (let i = 0; i < 4900; i++) ents.push(circle(5 + (i % 70) * 7, 5 + Math.floor(i / 70) * 7, 1.5));
  const t0 = process.cpuUsage();   // CPU time: a busy computer is not a slow algorithm
  const { draft } = draftFromPolys(parseDXF(dxf(ents)), 6);
  assert.equal(draft.holes.length, 4900);
  assert.ok(process.cpuUsage(t0).user / 1000 < 5000, `took ${process.cpuUsage(t0).user / 1000} ms of CPU`);
});

test('dropped entities are named in the notes', () => {
  const { notes } = draftFromPolys({ entities: [{ kind: 'rect', x: 0, y: 0, w: 10, h: 10 }], skipped: { TEXT: 2, SPLINE: 1 } }, 3);
  assert.ok(notes.includes('left out: 2 TEXT, 1 SPLINE'));
});

test('SVG transforms: translate, scale, rotate about a point, lists, and which ones keep circles round', () => {
  const close = (a, b) => a.every((v, i) => Math.abs(v - b[i]) < 1e-9);
  assert.ok(close(apply(parseTransform('translate(50,50)'), [0, 0]), [50, 50]));
  assert.ok(close(apply(mul(parseTransform('translate(50,50)'), parseTransform('scale(2)')), [10, 0]), [70, 50]));
  assert.ok(close(apply(parseTransform('rotate(90 10 10)'), [20, 10]), [10, 20]));
  assert.ok(close(apply(parseTransform('translate(5) scale(2,3)'), [1, 1]), [7, 3]));
  assert.deepEqual(similarity(parseTransform('scale(2)')), { s: 2, axis: true });
  assert.equal(similarity(parseTransform('scale(2,1)')), null);
  assert.equal(similarity(parseTransform('rotate(30)')).axis, false);
  assert.throws(() => parseTransform('perspective(3)'));
});

test('Loosen what matters: the tolerance the planner says holds, per feature, only where it opens it', () => {
  const doc = { setups: [{ features: [
    { id: 'a', name: 'Hole1', intent: { tolerance_mm: 0.02 } },
    { id: 'b', name: 'Pocket1', intent: { tolerance_mm: 0.05 } },
    { id: 'c', name: 'Slot1', intent: { tolerance_mm: 0.2 } }] }] };
  const results = {
    balanced: { search: { a: { tolerance_hint: { tolerance_mm: 0.07, from_mm: 0.02 } }, b: { tolerance_hint: null }, c: { tolerance_hint: { tolerance_mm: 0.1 } } } },
    accurate: { search: { a: { tolerance_hint: { tolerance_mm: 0.06, from_mm: 0.02 } }, b: {} } },
  };
  assert.deepEqual(loosenTargets(results, doc), [{ fid: 'a', tolerance_mm: 0.06, from_mm: 0.02 }]);
  assert.deepEqual(loosenTargets({}, doc), []);
});

test('plan in words: passes counted from the depth, never "in one pass" beside a pass depth', async () => {
  const { planWords } = await import('../js/views/flow_logic.js');
  const d = { setups: [{ features: [{ id: 'o', name: 'Outline', depth: 6, intent: { tolerance_mm: 0.2 } }, { id: 'p', name: 'Pocket1', depth: 2, intent: { tolerance_mm: 0.05 } }] }] };
  const w = planWords({ choices: {
    o: { tool: '201', strategy: 'single', ap_mm: 0.2, time_s: 273, pred_error_mm: 0.142, binding: 'chip_max' },
    p: { tool: '102', strategy: 'rough+finish 0.2 mm', allowance_mm: 0.2, finish_passes: 1, finish_ap_mm: 2, ap_mm: 0.5, time_s: 43, pred_error_mm: 0.03 },
  } }, d);
  assert.match(w[0].text, /^Outline: .*, 30 passes, about 4 min 33 s\. Holds ±0\.200 mm\.$/);
  assert.match(w[0].detail, /^Outline: 30 passes of 0\.20 mm; predicted error 0\.142 mm; feed set by /);
  assert.doesNotMatch(w[0].text + w[0].detail, /one pass/);
  assert.match(w[1].text, /roughed, then finished, about 43 s\. Holds ±0\.050 mm/);
  assert.match(w[1].detail, /roughed in 4 passes of 0\.50 mm leaving 0\.20 mm, then finished in 1 pass of 2\.00 mm/);
});

test('Setup names the tool of the first written job, not of the first feature', async () => {
  const { jobTools } = await import('../js/views/flow_logic.js');
  const res = { choices: { outline: { tool: '251' }, pocket: { tool: '102' } }, jobs: [{ name: 'part-t102', tool: '102' }, { name: 'part-t251', tool: '251' }] };
  assert.deepEqual(jobTools(res), ['102', '251']);
  assert.deepEqual(jobTools({ choices: { a: { tool: '201' }, b: null } }), ['201']);
});

test('bundle import says what it added and what was already here', async () => {
  const { importWords } = await import('../js/ws/toollib.js');
  assert.equal(importWords({ added: 'shapeoko-4xl', added_all: [], already_here: ['shapeoko-4xl'], tools_added: [], tools_same: ['201'] }, 'shop.studio-bundle.json'),
    'shapeoko-4xl already here. Its tools are already in the library. From shop.studio-bundle.json.');
});
