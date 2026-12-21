// node --test tools/twin/test: the VMC's dimensions follow the profile's travels and Haas's
// VF-2 proportions; the model is picked by machine kind; the Haas read picks changer and taper.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { vmcDims } from '../js/vmc3d.js';
import { MODELS } from '../js/machines3d.js';
import { modelInfo } from '../../studio/js/ws/haas_model.js';

test('VF-2 travels give the VF-2 table, T-slots and nose-to-table', () => {
  const d = vmcDims({ X: 762, Y: 406, Z: 508 }, { model: 'VF-2' });
  assert.equal(d.kind, 'vmc');
  assert.deepEqual([d.table.L, d.table.W, d.table.slots], [914, 356, 3]);
  assert.ok(Math.abs(d.table.pitch - 110) < 0.1 && Math.abs(d.table.slotW - 15.875) < 0.01);
  assert.equal(d.deck, -(508 + 101.6)); // the nose is 4 in above the table at the bottom of Z
  assert.ok(Math.abs(d.width - 101 * 25.4) < 60, `width ${d.width}`); // about 101 in wide
  assert.equal(d.taper, 'CAT40');
  assert.equal(d.changer, 'umbrella');
});

test('a bigger machine is bigger, with five T-slots', () => {
  const a = vmcDims({ X: 762, Y: 406, Z: 508 }), b = vmcDims({ X: 1270, Y: 508, Z: 635 });
  assert.ok(b.width > a.width && b.depth > a.depth && b.table.L > a.table.L);
  assert.equal(b.table.slots, 5);
});

test('models by kind: router, mill, and a slot for the lathe', () => {
  assert.deepEqual(Object.keys(MODELS).sort(), ['lathe', 'mill', 'router']);
});

test('the Haas read picks the changer and taper', () => {
  assert.deepEqual(modelInfo({ identity: { model: 'VF2D' }, options: { ToolChangerPockets: '20' } }),
    { model: 'VF-2D', pockets: 20, changer: 'umbrella', taper: 'CAT40' });
  assert.equal(modelInfo({ options: { ToolChangerPockets: '30' } }).changer, 'side');
  assert.equal(modelInfo({ options: { SideMountToolChanger: 'ON' } }).changer, 'side');
  assert.equal(modelInfo({ options: { SpindleTaper: 'BT40' } }).taper, 'BT40');
  assert.equal(modelInfo({}).model, 'VF-2');
});
