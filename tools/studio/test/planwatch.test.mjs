import test from 'node:test';
import assert from 'node:assert/strict';
import { mergedJob } from '../js/ws/removal.js';
import { createHeightmap, carveTo } from '../js/ws/stocksim.js';

const at = (hm, x, y) => hm.h[Math.round(y / hm.cell) * hm.nx + Math.round(x / hm.cell)];

test('a V-bit cuts a V: as wide as it is deep, not the width of its shank', () => {
  const pts = [[5, 10, 2], [5, 10, -2], [35, 10, -2]];
  const hm = createHeightmap(40, 20, 10, 0.25);
  carveTo(hm, pts, 2, 6.35, 1);   // 90 degrees: 1 mm of half-width per mm of depth
  assert.ok(Math.abs(at(hm, 20, 10) + 2) < 1e-6, 'full depth on the line');
  assert.ok(Math.abs(at(hm, 20, 11) + 1) < 0.05, 'half depth 1 mm off it');
  assert.equal(at(hm, 20, 12.5), 0, 'untouched past the V');
});

test('watching a plan joins its tools in order, and never crosses the blank between them', () => {
  const job = (tool, x) => ({ name: `p-${tool}`, tool, path: [[x, 0, 5, 1000], [x, 0, -1, 300], [x + 5, 0, -1, 300]], segments: [{ feature: tool }, { feature: tool }, { feature: tool }], pauses: { 1: 'dial' } });
  const m = mergedJob({ jobs: [job('102', 0), job('201', 40)] });
  assert.deepEqual(m.parts.map(({ tool, from, to }) => ({ tool, from, to })), [{ tool: '102', from: 0, to: 2 }, { tool: '201', from: 5, to: 7 }]);
  assert.deepEqual(m.parts.map(p => [p.cutter.kind, p.cutter.dia_mm]), [['flat', 3.175], ['flat', 6.35]], 'each program carves with its own cutter');
  const own = mergedJob({ jobs: [{ ...job('my-60', 0), cutter: { kind: 'vee', dia_mm: 6, angle_deg: 60 } }] });
  assert.deepEqual(own.parts[0].cutter, { kind: 'vee', dia_mm: 6, angle_deg: 60 }, "a person's own cutter keeps the planner's record of it");
  assert.equal(m.job.path.length, m.job.segments.length);
  assert.ok(m.job.path[3][2] >= 5 && m.job.path[4][2] >= 5, 'up, then across');
  assert.deepEqual(m.job.pauses, { 1: 'dial', 6: 'dial' });
  assert.equal(mergedJob({ jobs: [] }), null);
});
