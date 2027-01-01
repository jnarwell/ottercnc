// A logo drawn with no plate edge: carved whole, openings kept, not read as one part with shapes missing.
import test from 'node:test';
import assert from 'node:assert/strict';
import { draftFromPolys } from '../js/views/part_import.js';

const box = (x0, y0, x1, y1) => ({ kind: 'poly', closed: true, pts: [[x0, y0], [x1, y0], [x1, y1], [x0, y1]] });
const sign = { entities: [box(0, 0, 30, 30), box(10, 10, 20, 20), box(50, 0, 70, 30), box(13, 13, 17, 17)] };

test('one part: the shape outside is counted, so the person can be asked', () => {
  const { draft, outside } = draftFromPolys(sign, 6);
  assert.equal(outside, 1);
  assert.equal(draft.carves, undefined);
});
test('artwork: every shape is carved, openings stand, the board goes round it', () => {
  const { draft, outside, notes } = draftFromPolys(sign, 6, { artwork: true });
  assert.equal(outside, 0);
  assert.deepEqual(draft.outline, { rect: [90, 50] });
  assert.deepEqual(draft.carves.map(c => [c.kind, c.depth, (c.islands || []).length]), [['vcarve', 1.5, 1], ['vcarve', 1.5, 0], ['vcarve', 1.5, 0]]);
  assert.deepEqual(draft.carves[0].polygon[0], [10, 10]);
  assert.ok(notes.some(n => /remove Outline/.test(n)));
});
test('a part with its holes inside has nothing outside', () => {
  assert.equal(draftFromPolys({ entities: [box(0, 0, 30, 30), box(10, 10, 20, 20)] }, 6).outside, 0);
});
test('a round island is cut round, not as a 24-sided shape', () => {
  const { draft } = draftFromPolys({ entities: [box(0, 0, 100, 100), box(5, 5, 95, 95), { kind: 'circle', cx: 50, cy: 50, r: 24 }] }, 6);
  const isl = draft.pockets[0].islands[0], mid = k => Math.hypot((isl[k][0] + isl[k + 1][0]) / 2 - 50, (isl[k][1] + isl[k + 1][1]) / 2 - 50);
  assert.ok(24 - mid(0) < 0.01, `${24 - mid(0)} mm off round`);
});
