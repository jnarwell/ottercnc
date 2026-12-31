// Pure-logic tests for Studio modules (no DOM): node --test tools/studio/test
import test from 'node:test';
import assert from 'node:assert/strict';
import { parseExpr } from '../js/core/expr.js';
import { createUndo } from '../js/core/undo.js';
import { newDoc, toJobSpec, sketchToFeature, addFeature, removeFeature, addSetup, removeSetup, stockFrame, wcsOffset, normalizeDoc, pinsFromPoint, newFeature, mapSetup, mapFeature, PRIORITIES } from '../js/ws/doc.js';
import { createHeightmap, simulateTo, pathIssues, allowedRegions } from '../js/ws/stocksim.js';
import { parseDXF, pathToPolys } from '../js/ws/importers.js';
import * as T from '../js/tabmodel.js';
import { stepStates, markStale, planWords, paramWord, setupProgress, checkRows, nominal, snippets, SETUP_ITEMS, fmtSecs } from '../js/views/flow_logic.js';
import { mattersIntent, asCircle, draftFromPolys, parseSTL, draftFromMesh } from '../js/views/part_import.js';

// a document with the three features the old sample had (pocket, hole, slot): fixtures only live
// in tests and ?mock=1, never in a new document
function sampleDoc() {
  const d = newDoc();
  const s = d.setups[0];
  return Object.freeze({ ...d, setups: [{ ...s, features: [
    newFeature('pocket', 1, { geometry: { rect: [15, 12, 55, 38] }, depth: 3, name: 'Pocket1', intent: { tolerance_mm: 0.02, finish: 'smooth', priority: 'balanced' } }),
    newFeature('hole', 1, { geometry: { cx: 85, cy: 25, dia: 8 }, depth: 6, name: 'Hole1', intent: { tolerance_mm: 0.05, finish: 'machined', priority: 'fastest' } }),
    newFeature('slot', 1, { geometry: { a: [70, 45], b: [105, 45] }, depth: 2, name: 'Slot1', intent: { tolerance_mm: 0.1, finish: 'any', priority: 'fastest' } }),
  ] }] });
}

test('expressions: arithmetic, fractions, units', () => {
  assert.equal(parseExpr('2+3*4'), 14);
  assert.ok(Math.abs(parseExpr('1/4 in') - 6.35) < 1e-9);
  assert.equal(parseExpr('=10/2'), 5);
});

test('undo: apply, undo, redo and merge of one drag', () => {
  let doc = { n: 0 };
  const u = createUndo({ get: () => doc, put: d => { doc = d; } });
  u.apply('a', d => ({ n: d.n + 1 }));
  u.apply('drag', d => ({ n: d.n + 1 }), { merge: 'k' });
  u.apply('drag', d => ({ n: d.n + 1 }), { merge: 'k' });
  assert.equal(doc.n, 3);
  u.undo();
  assert.equal(doc.n, 1, 'the two drag moves undo as one');
  u.redo();
  assert.equal(doc.n, 3);
});

test('a new document is empty: no sample part, no sample clamps', () => {
  const d = newDoc({ title: 'Bracket', machine: 'm1' });
  assert.equal(d.name, 'Bracket');
  assert.equal(d.machine, 'm1');
  assert.equal(d.setups[0].features.length, 0);
  assert.deepEqual(d.setups[0].fixtures, []);
  assert.equal(d.job.material, null);
  assert.deepEqual(d.job.stale, []);
});

test('document edits are immutable and the job spec maps intent', () => {
  const d0 = sampleDoc();
  const s = d0.setups[0];
  const { spec, skipped } = toJobSpec(s);
  assert.deepEqual(spec.features.map(f => f.kind), ['pocket', 'bore', 'slot']);
  assert.equal(skipped.length, 0);
  assert.equal(spec.features[0].intent.priority, 'balanced', 'Balanced goes to the API as balanced (B5)');
  const f = sketchToFeature({ id: 'e1', kind: 'circle', cx: 5, cy: 5, r: 2 }, 9);
  const d1 = addFeature(d0, s.id, f);
  assert.equal(d0.setups[0].features.length, 3, 'original untouched');
  assert.equal(d1.setups[0].features.length, 4);
  assert.equal(removeFeature(d1, f.id).setups[0].features.length, 3);
});

test('sketch shapes map to the features the solver plans', () => {
  assert.equal(sketchToFeature({ id: 'a', kind: 'rect', x: 0, y: 0, w: 10, h: 5 }, 1).kind, 'pocket');
  assert.equal(sketchToFeature({ id: 'b', kind: 'circle', cx: 0, cy: 0, r: 3 }, 1).geometry.dia, 6);
  assert.equal(sketchToFeature({ id: 'c', kind: 'poly', closed: false, pts: [[0, 0], [5, 0]] }, 1).kind, 'slot');
  assert.equal(sketchToFeature({ id: 'd', kind: 'poly', closed: false, pts: [[0, 0], [5, 0], [5, 5]] }, 1).kind, 'engrave', 'open paths engrave');
  assert.equal(sketchToFeature({ id: 'e', kind: 'text', x: 0, y: 0, text: 'A', cap: 5 }, 1).kind, 'engrave');
});

test('SVG path data flattens lines, curves and closes', () => {
  const [p] = pathToPolys('M0 0 L10 0 L10 10 Z');
  assert.equal(p.closed, true);
  assert.deepEqual(p.pts, [[0, 0], [10, 0], [10, 10]]);
  const [q] = pathToPolys('M0 0 Q5 10 10 0');
  for (let i = 0; i + 1 < q.pts.length; i++) { // the curve is y = 2x - x*x/5: no piece strays 0.01 from it
    const [a, b] = [q.pts[i], q.pts[i + 1]], x = (a[0] + b[0]) / 2;
    assert.ok(Math.abs((a[1] + b[1]) / 2 - (2 * x - (x * x) / 5)) < 0.0101);
  }
  assert.deepEqual(q.pts.at(-1), [10, 0]);
  const [r] = pathToPolys('m1 1 h4 v4 h-4 z');
  assert.deepEqual(r.pts, [[1, 1], [5, 1], [5, 5], [1, 5]]);
});

test('DXF: inch units, LINE, CIRCLE, closed LWPOLYLINE', () => {
  const dxf = ['0', 'SECTION', '2', 'HEADER', '9', '$INSUNITS', '70', '1', '0', 'ENDSEC',
    '0', 'SECTION', '2', 'ENTITIES',
    '0', 'LINE', '8', '0', '10', '0', '20', '0', '11', '1', '21', '0',
    '0', 'CIRCLE', '8', '0', '10', '1', '20', '1', '40', '0.5',
    '0', 'LWPOLYLINE', '8', '0', '90', '3', '70', '1', '10', '0', '20', '0', '10', '1', '20', '0', '10', '1', '20', '1',
    '0', 'SPLINE', '8', '0',
    '0', 'ENDSEC', '0', 'EOF'].join('\n');
  const r = parseDXF(dxf);
  assert.equal(r.entities.length, 3);
  assert.deepEqual(r.entities[0].pts, [[0, 0], [25.4, 0]]);
  assert.equal(r.entities[1].r, 12.7);
  assert.equal(r.entities[2].closed, true);
  assert.deepEqual(r.skipped, { SPLINE: 1 });
});

test('Make as: closed outlines become cut-outs with tabs, text V-carves, lines engrave', () => {
  const r = sketchToFeature({ id: 'r', kind: 'rect', x: 0, y: 0, w: 50, h: 30, as: 'profile-outside' }, 1);
  assert.equal(r.kind, 'profile');
  assert.equal(r.geometry.side, 'outside');
  assert.ok(r.geometry.tabs.count > 0);
  assert.equal(sketchToFeature({ id: 't', kind: 'text', x: 0, y: 0, text: 'AB', cap: 6, as: 'vcarve' }, 1).kind, 'vcarve');
  assert.equal(sketchToFeature({ id: 'l', kind: 'poly', closed: false, pts: [[0, 0], [9, 0]], as: 'engrave' }, 1).kind, 'engrave');
  assert.equal(sketchToFeature({ id: 'c', kind: 'rect', x: 0, y: 0, w: 5, h: 5, as: 'chamfer' }, 1).kind, 'chamfer');
});

test('every feature kind goes to the solver under its own name (engrave is never a pocket)', () => {
  let d = sampleDoc();
  const sid = d.setups[0].id;
  for (const k of ['profile', 'face', 'engrave', 'vcarve', 'chamfer']) d = addFeature(d, sid, newFeature(k, 1));
  const { spec, skipped } = toJobSpec(d.setups[0]);
  assert.equal(skipped.length, 0);
  assert.deepEqual(spec.features.map(f => f.kind), ['pocket', 'bore', 'slot', 'profile', 'face', 'engrave', 'vcarve', 'chamfer']);
  const face = spec.features.find(f => f.kind === 'face');
  assert.deepEqual(face.geometry.rect, [0, 0, 120, 60], 'face defaults to the whole stock');
  assert.ok(spec.features.every(f => f.heights && f.linking));
});

test('pins: a frontier point becomes the feature pin in the job spec', () => {
  const p = { tool: '201', dial: 6, ap_mm: 0.3, ae_frac: 0.5, strategy: 'single', feed_clear: 2500 };
  assert.deepEqual(pinsFromPoint(p), { tool: '201', dial: 6, ap: 0.3, ae: 0.5, strategy: 'single', feed: 2500 });
  assert.deepEqual(pinsFromPoint({ ...p, pins: { tool: '102' } }), { tool: '102' }, 'server pins win');
  let d = sampleDoc();
  const f0 = d.setups[0].features[0];
  d = mapFeature(d, f0.id, f => ({ ...f, pins: pinsFromPoint(p) }));
  const { spec } = toJobSpec(d.setups[0]);
  assert.equal(spec.features[0].pin.tool, '201');
  assert.equal(spec.features[1].pin, undefined);
});

test('setups: a second setup copies stock and tools; WCS and stock-from-model move the frame', () => {
  const d0 = sampleDoc();
  const { doc: d1, setup: s2 } = addSetup(d0, d0.setups[0]);
  assert.equal(d1.setups.length, 2);
  assert.equal(s2.stock.x, d0.setups[0].stock.x);
  assert.equal(s2.post.wcs, 'G55');
  assert.equal(removeSetup(d1, s2.id).setups.length, 1);
  assert.equal(removeSetup(d0, d0.setups[0].id).setups.length, 1, 'the last setup stays');
  const s = { ...d0.setups[0], wcs: { origin: 'top-mid-mid' } };
  assert.deepEqual(wcsOffset(s), [60, 30, 0]);
  const m = { ...d0.setups[0], stock: { ...d0.setups[0].stock, mode: 'model', z: 6, sides: 2, top: 1, bottom: 0 } };
  const fr = stockFrame(m);
  assert.equal(fr.x0, 13); // pocket rect starts at 15, minus 2
  assert.equal(fr.top, 1);
  const { spec } = toJobSpec(m);
  assert.deepEqual(spec.features[0].geometry.rect, [2, 2, 42, 28], 'geometry in stock coordinates');
  assert.equal(spec.features[0].depth, 4, 'depth measured from the model top, + top offset');
  assert.deepEqual(spec.wcs.offset_mm, [0, 0, 0]);
});

test('old documents: safest becomes balanced, missing fields filled', () => {
  const d = JSON.parse(JSON.stringify(sampleDoc()));
  d.setups[0].features[0].intent.priority = 'safest';
  delete d.setups[0].heights; d.setups[0].stock.mode = 'relative';
  const n = normalizeDoc(d);
  assert.equal(n.setups[0].features[0].intent.priority, 'balanced');
  assert.equal(n.setups[0].heights.clearance, 5);
  assert.equal(n.setups[0].stock.mode, 'fixed');
  assert.deepEqual(PRIORITIES.map(p => p.api), ['time', 'balanced', 'accuracy']);
});

test('stock heightmap carves along the path and resets when played backwards', () => {
  const hm = createHeightmap(40, 20, 10, 0.5);
  const pts = [[5, 10, 2], [5, 10, -1], [35, 10, -1], [35, 10, 2]];
  simulateTo(hm, pts, 3, 1.5);
  const at = (x, y) => hm.h[Math.round(y / hm.cell) * hm.nx + Math.round(x / hm.cell)];
  assert.ok(Math.abs(at(20, 10) + 1) < 1e-6, 'cut to -1 mm along the line');
  assert.equal(at(20, 15), 0, 'untouched 5 mm away');
  simulateTo(hm, pts, 1, 1.5);
  assert.equal(at(20, 10), 0, 'rewound');
});

test('issue marks: gouge outside features, keep-out, clamp, rapid below the top', () => {
  const feats = [{ name: 'P', polys: [[[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]]], closed: true }];
  const regions = allowedRegions(feats, 1);
  const pts = [[5, 5, 2], [5, 5, -1], [8, 5, -1], [30, 5, -1], [30, 5, 2], [50, 5, 2], [50, 5, -0.5]];
  const segs = [{}, { kind: 'ramp' }, { kind: 'cut' }, { kind: 'cut' }, { kind: 'lift' }, { kind: 'air' }, { kind: 'air' }];
  const m = pathIssues(pts, { r: 1, regions, keepouts: [{ name: 'keep-out 1', rect: [28, 0, 32, 10] }], clamps: [{ name: 'toe clamp 1', rect: [48, 0, 52, 10], top: 12 }], segs });
  const types = [...new Set(m.map(x => x.type))].sort();
  assert.deepEqual(types, ['clamp', 'gouge', 'keepout', 'rapid']);
  assert.ok(m.every(x => x.kind === 'error'));
});

test('tabs: pinned stay first, new names are free, close goes left and joins Recent', () => {
  let m = T.createModel();
  assert.deepEqual(m.tabs.map(t => t.id), ['control', 'machines']);
  const n1 = T.freeName(m, 'Job 12/20');
  assert.equal(n1, 'job-12-20');
  m = T.openJob(m, { name: n1, title: 'First' });
  const n2 = T.freeName(m, 'Job 12/20');
  assert.equal(n2, 'job-12-20-2');
  m = T.openJob(m, { name: n2, title: 'Second' });
  assert.equal(m.active, 'job:job-12-20-2');
  const m2 = T.moveTab(m, 'job:job-12-20-2', 0);
  assert.deepEqual(m2.tabs.map(t => t.id), ['control', 'machines', 'job:job-12-20-2', 'job:job-12-20'], 'pinned tabs stay first');
  assert.equal(m.tabs.length, 4, 'original untouched');
  assert.equal(T.closeTab(m, 'control'), m, 'pinned tabs never close');
  const m3 = T.closeTab(m, 'job:job-12-20-2');
  assert.equal(m3.active, 'job:job-12-20', 'the left neighbour becomes active');
  assert.deepEqual(m3.recent[0], { name: 'job-12-20-2', title: 'Second' });
  assert.equal(T.openJob(m3, { name: 'job-12-20' }).tabs.length, 3, 'opening an open job focuses it');
  assert.equal(T.neighbour(m3, 1), 'control', 'wraps');
});

test('steps: states follow the document; a part change makes later steps stale', () => {
  let d = sampleDoc();
  assert.deepEqual(stepStates(d), { part: 'needs', plan: 'needs', setup: 'todo', cut: 'todo', check: 'todo' }, 'no material yet');
  d = { ...d, job: { ...d.job, material: '6061', plan: { ok: true, alt: 'balanced' } } };
  assert.equal(stepStates(d).part, 'done');
  assert.equal(stepStates(d).plan, 'done');
  assert.equal(stepStates(d).setup, 'needs');
  d = { ...d, job: { ...d.job, setup: { done: true }, cut: { done: true } } };
  assert.equal(stepStates(d).check, 'needs');
  const j = markStale(d.job, 'part');
  assert.deepEqual(j.stale, ['plan', 'setup', 'cut', 'check']);
  const s = stepStates({ ...d, job: j });
  assert.equal(s.plan, 'stale');
  assert.equal(s.setup, 'stale');
  assert.equal(s.cut, 'stale');
  assert.deepEqual(markStale({ stale: ['cut'] }, 'setup').stale, ['cut', 'check'], 'no duplicates');
  assert.deepEqual(stepStates(newDoc()), { part: 'needs', plan: 'todo', setup: 'todo', cut: 'todo', check: 'todo' });
});

test('plan in words: tool, passes, time, and a miss is called a miss', () => {
  const d = sampleDoc();
  const [p, h] = d.setups[0].features;
  const res = { choices: {
    [p.id]: { tool: '102', strategy: 'rough+finish', ap_mm: 0.25, time_s: 78, pred_error_mm: 0.015, binding: 'deflection' },
    [h.id]: { tool: '201', strategy: 'single', ap_mm: 0.5, time_s: 30, pred_error_mm: 0.09 },
  } };
  const w = planWords(res, d);
  assert.equal(w.length, 2);
  assert.match(w[0].text, /^Pocket1: .*, roughed, then finished, about 1 min 18 s\. Holds ±0\.020 mm\.$/);
  assert.match(w[0].detail, /^Pocket1: roughed in [0-9]+ passes? of 0\.25 mm( leaving [0-9.]+ mm)?, then finished in .*; predicted error 0\.015 mm; feed set by /);
  assert.ok(w[0].ok);
  assert.match(w[1].text, /MISSES ±0\.05/);
  assert.equal(w[1].ok, false);
  assert.equal(paramWord('cut_force.kn_per_mm2'), 'cutting force per chip area');
  assert.equal(paramWord('spindle_dial_rpm'), 'spindle dial rpm');
});

test('setup progress and Check rows: only fit and tolerance features are measured', () => {
  assert.deepEqual(setupProgress({}), { done: 0, total: SETUP_ITEMS.length, complete: false });
  assert.ok(setupProgress({ items: Object.fromEntries(SETUP_ITEMS.map(([k]) => [k, true])) }).complete);
  const fs = [
    { id: 'a', name: 'Bore', matters: 'fit', geometry: { cx: 0, cy: 0, dia: 8 }, intent: { tolerance_mm: 0.02 } },
    { id: 'b', name: 'Slot', matters: 'tolerance', geometry: { a: [0, 0], b: [30, 40] }, intent: { tolerance_mm: 0.05 } },
    { id: 'c', name: 'Logo', matters: 'cosmetic', geometry: { rect: [0, 0, 5, 5] }, intent: { tolerance_mm: 0.2 } },
  ];
  assert.deepEqual(nominal(fs[1]), { what: 'length', mm: 50 });
  const rows = checkRows(fs, { a: { pred_error_mm: 0.012 } }, new Map([['a', 8.03], ['b', 50.01]]));
  assert.deepEqual(rows.map(r => r.feature), ['Bore', 'Slot']);
  assert.equal(rows[0].ok, false, '+30 µm misses ±20 µm');
  assert.equal(rows[0].predicted_error_mm, 0.012);
  assert.equal(rows[1].ok, true);
  assert.equal(checkRows(fs, null, new Map())[0].ok, null, 'not measured yet');
});

test('assistant snippets: the app\'s own launch command, token only when pairing is on, Windows quoting', () => {
  const app = { command: '/Applications/OtterCNC.app/Contents/MacOS/OtterCNC', args: ['--mcp'], env: { STUDIO_TOKEN: 'abc' } };
  const on = snippets({ launch: app, platform: 'mac' });
  assert.deepEqual(on.map(s => s[0]), ['Claude Code', 'Cursor', 'VS Code', 'Other']);
  assert.equal(on[0][2], "claude mcp add --scope user ottercnc -e STUDIO_TOKEN='abc' -e STUDIO_AGENT='Claude Code' -- /Applications/OtterCNC.app/Contents/MacOS/OtterCNC --mcp");
  assert.equal(JSON.parse(on[1][2]).ottercnc.env.STUDIO_TOKEN, 'abc');
  assert.equal(JSON.parse(on[1][2]).ottercnc.env.STUDIO_AGENT, 'Cursor', 'each client is named, so Studio shows who is connected');
  assert.equal(JSON.parse(on[2][2]).ottercnc.type, 'stdio');
  const off = snippets({ launch: { command: 'C:\\Program Files\\OtterCNC\\OtterCNC.exe', args: ['--mcp'], env: {} }, platform: 'win' });
  assert.ok(!off.some(s => s[2].includes('STUDIO_TOKEN')));
  assert.match(off[0][2], /-- "C:\\Program Files\\OtterCNC\\OtterCNC.exe" --mcp$/);
  assert.deepEqual(JSON.parse(off[1][2]).ottercnc.env, { STUDIO_AGENT: 'Cursor' });
  assert.ok(!off[3][2].includes('STUDIO_AGENT'));
  assert.equal(off[3][2], '& "C:\\Program Files\\OtterCNC\\OtterCNC.exe" --mcp');
  // hunt 2: cmd's `set K=v && ...` stored "v " (trailing space) and the token was refused
  const win = snippets({ launch: { command: 'C:\\OtterCNC\\OtterCNC.exe', args: ['--mcp'], env: { STUDIO_TOKEN: 'abc' } }, platform: 'win' });
  assert.equal(win[3][2], `$env:STUDIO_TOKEN='abc'; & "C:\\OtterCNC\\OtterCNC.exe" --mcp`);
  assert.ok(!/abc\s/.test(win[3][2]), 'no space after the token');
});

test('imports: what matters maps to tolerance; drawings and meshes become drafts', () => {
  assert.equal(mattersIntent('fit').tolerance_mm, 0.02);
  assert.equal(mattersIntent('cosmetic').finish, 'smooth');
  const circ = Array.from({ length: 24 }, (_, i) => [50 + 4 * Math.cos(i * Math.PI / 12), 30 + 4 * Math.sin(i * Math.PI / 12)]);
  const c = asCircle(circ);
  assert.ok(Math.abs(c.dia - 8) < 0.05 && Math.abs(c.cx - 50) < 1e-6);
  assert.equal(asCircle([[0, 0], [10, 0], [10, 10], [0, 10], [0, 0], [5, 0], [10, 5], [5, 10]]), null);
  const parsed = { entities: [
    { kind: 'rect', x: 10, y: 5, w: 100, h: 60 },
    { kind: 'circle', cx: 30, cy: 25, r: 3 },
    { kind: 'poly', closed: true, pts: [[60, 20], [80, 20], [80, 40], [60, 40]] },
    { kind: 'poly', closed: false, pts: [[0, 0], [5, 5]] },
  ] };
  const { draft, notes } = draftFromPolys(parsed, 6);
  assert.deepEqual(draft.outline, { rect: [100, 60] });
  assert.deepEqual(draft.holes, [{ x: 20, y: 20, dia: 6 }], 'moved to the outline corner');
  assert.equal(draft.pockets.length, 1);
  assert.ok(notes.some(n => /^1 open line left out/.test(n)));
  assert.throws(() => draftFromPolys({ entities: [{ kind: 'poly', closed: false, pts: [[0, 0], [1, 1]] }] }, 3), /no closed shapes/);
  // ASCII STL of a 20 x 10 x 4 box -> outline rect and thickness
  const v = [[0, 0, 0], [20, 0, 0], [20, 10, 0], [0, 10, 0], [0, 0, 4], [20, 0, 4], [20, 10, 4], [0, 10, 4]];
  const f = [[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5], [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]];
  const stl = `solid box\n${f.map(t => `facet normal 0 0 0\nouter loop\n${t.map(i => `vertex ${v[i].join(' ')}`).join('\n')}\nendloop\nendfacet`).join('\n')}\nendsolid box\n`;
  const mesh = parseSTL(new TextEncoder().encode(stl).buffer);
  assert.equal(mesh.verts.length, 12 * 9);
  const md = draftFromMesh(mesh);
  assert.equal(md.draft.thickness, 4);
  assert.ok(md.draft.outline.rect || md.draft.outline.polygon);
});

test('job tabs stop at the number the settings keep, so the tab list always saves', () => {
  let m = T.createModel();
  for (let i = 0; i < T.MAX_OPEN; i++) m = T.openJob(m, { name: `j${i}` });
  assert.equal(T.jobs(m).length, T.MAX_OPEN);
  assert.equal(T.full(m, 'another'), true, 'one more would be refused');
  assert.equal(T.full(m, 'j3'), false, 'an open job only takes focus');
  assert.equal(T.full(T.closeTab(m, T.jobId('j0')), 'another'), false);
});

test('hunt 2: durations never read "6 min 60 s"', () => {
  assert.equal(fmtSecs(419.6), '7 min 00 s');
  assert.equal(fmtSecs(59.6), '1 min 00 s');
  assert.equal(fmtSecs(59.4), '59 s');
  assert.equal(fmtSecs(796), '13 min 16 s');
  assert.equal(fmtSecs(null), '-');
});
