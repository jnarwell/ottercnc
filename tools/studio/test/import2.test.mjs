// Round 2 (import): DXF units from the full $INSUNITS table, damaged files refused, blocks placed
// with INSERT, the gap that keeps an outline open, holes across the outline's edge. No DOM.
import test from 'node:test';
import assert from 'node:assert/strict';
import { parseDXF } from '../js/ws/importers.js';
import { draftFromPolys } from '../js/views/part_import.js';

const dxf = (units, ents, blocks = []) => ['0', 'SECTION', '2', 'HEADER', ...(units == null ? [] : ['9', '$INSUNITS', '70', String(units)]), '0', 'ENDSEC',
  ...(blocks.length ? ['0', 'SECTION', '2', 'BLOCKS', ...blocks.flat(), '0', 'ENDSEC'] : []),
  '0', 'SECTION', '2', 'ENTITIES', ...ents.flat(), '0', 'ENDSEC', '0', 'EOF'].join('\n');
const square = s => ['0', 'LWPOLYLINE', '8', '0', '90', '4', '70', '1', '10', '0', '20', '0', '10', String(s), '20', '0', '10', String(s), '20', String(s), '10', '0', '20', String(s)];
const circle = (x, y, r) => ['0', 'CIRCLE', '8', '0', '10', String(x), '20', String(y), '40', String(r)];

test('DXF units: feet are feet, no units says mm, an unknown code is refused', () => {
  const ft = parseDXF(dxf(2, [square(1)]));
  assert.deepEqual(ft.entities[0].pts[2], [304.8, 304.8]);
  assert.equal(ft.note, 'read in feet');
  assert.equal(parseDXF(dxf(4, [square(10)])).note, '');
  assert.equal(parseDXF(dxf(null, [square(10)])).note, 'no units in the file: read as mm');
  assert.equal(parseDXF(dxf(0, [square(10)])).note, 'no units in the file: read as mm');
  assert.throws(() => parseDXF(dxf(3, [square(1)])), /units OtterCNC does not know \(code 3\)/);
});

test('a damaged DXF is refused, not read', () => {
  const bad = ['0', 'SECTION', '2', 'ENTITIES', '0', 'LINE', '10', 'abc', '20', '', '0', 'CIRCLE', '10', '5', '40', '-3', '0', 'LWPOLYLINE', '90'].join('\n');
  assert.throws(() => parseDXF(bad), /damaged: line 8 should be a number and reads "abc"/);
  const cut = ['0', 'SECTION', '2', 'ENTITIES', ...square(10)].join('\n');
  assert.throws(() => parseDXF(cut), /cut short/);
  assert.throws(() => parseDXF(dxf(4, [circle(5, 5, -3)])), /a circle has radius -3/);
});

test('DXF blocks: each INSERT places the block at its point, scale and turn', () => {
  const blk = ['0', 'BLOCK', '8', '0', '2', 'HOLEPAT', '70', '0', '10', '0', '20', '0', ...circle(0, 0, 3), ...circle(10, 0, 3), '0', 'ENDBLK'];
  const ins = (x, y, s, a) => ['0', 'INSERT', '8', '0', '2', 'HOLEPAT', '10', String(x), '20', String(y), '41', String(s), '42', String(s), '50', String(a)];
  const r = parseDXF(dxf(4, [square(100), ins(20, 20, 1, 90), ins(60, 30, 2, 0)], [blk]));
  const cs = r.entities.filter(e => e.kind === 'circle').map(c => [c.cx, c.cy, c.r]);
  assert.deepEqual(cs, [[20, 20, 3], [20, 30, 3], [60, 30, 6], [80, 30, 6]]);
  const { draft } = draftFromPolys(r, 6);
  assert.equal(draft.holes.length, 4);
});

test('an outline that almost closes says where; a hole on the edge is not "outside"', () => {
  const open = ['0', 'LINE', '8', '0', '10', '0', '20', '0.5', '11', '0', '21', '50'];
  const rest = [[0, 50, 100, 50], [100, 50, 100, 0], [100, 0, 0, 0]].map(([a, b, c, d]) => ['0', 'LINE', '8', '0', '10', String(a), '20', String(b), '11', String(c), '21', String(d)]);
  assert.throws(() => draftFromPolys(parseDXF(dxf(4, [open, ...rest])), 6), /two ends are 0\.5 mm apart at X 0, Y 0\.25/);
  const { draft, notes } = draftFromPolys(parseDXF(dxf(4, [square(100), circle(0, 50, 6), circle(40, 50, 5), circle(43, 50, 5)])), 6);
  assert.equal(draft.holes.length, 2);
  assert.ok(notes.some(n => /1 shape crosses the outline's edge/.test(n)), notes.join(' | '));
  assert.ok(notes.some(n => /1 pair of holes overlaps/.test(n)), notes.join(' | '));
  assert.ok(!notes.some(n => /outside the outline/.test(n)), notes.join(' | '));
});
