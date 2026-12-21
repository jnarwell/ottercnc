import { test } from 'node:test';
import assert from 'node:assert/strict';
import { zoneBody, zoneWords } from '../js/ws/zones_logic.js';

test('a zone from two corners: each axis ordered, empty axes left open', () => {
  assert.deepEqual(zoneBody(' Vise ', [-300, -100, null], [-400, -50, null]), { name: 'Vise', x: [-400, -300], y: [-100, -50] });
});
test('a zone needs a name, both corners per axis, and one axis', () => {
  assert.throws(() => zoneBody('', [1, 2, 3], [4, 5, 6]), /name/);
  assert.throws(() => zoneBody('A', [1, null, null], [null, null, null]), /both corners/);
  assert.throws(() => zoneBody('A', [null, null, null], [null, null, null]), /at least one axis/);
  assert.throws(() => zoneBody('A', [1, null, null], [1, null, null]), /same/);
});
test('zone words name every axis', () => {
  assert.equal(zoneWords({ name: 'V', x: [-400, -300], y: null, z: null }), 'X -400 to -300 · Y any · Z any');
});
