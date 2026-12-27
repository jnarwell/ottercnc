// node --test tools/twin/test: the other VF sizes drawn by models/haas-vf-2.js (VF-1, VF-2SS, VF-2YT, VF-3,
// VF-4): each size's table, heights and enclosure from its own Haas page and layout drawing; the SS's 30+1
// side mount. The VF-2 itself is drawn as before (model_haas_vf_2.test.mjs).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as M from '../js/models/haas-vf-2.js';

const T = { 'VF-1': { X: 508, Y: 406, Z: 508 }, 'VF-2': { X: 762, Y: 406, Z: 508 }, 'VF-2YT': { X: 762, Y: 508, Z: 508 },
  'VF-3': { X: 1016, Y: 508, Z: 635 }, 'VF-4': { X: 1270, Y: 508, Z: 635 } };
const near = (a, b, tol = 1e-6) => Math.abs(a - b) < tol;

test('the size comes from the preset, the model name, or the travel', () => {
  assert.equal(M.sizeOf(T['VF-3'], {}), 'VF-3');
  assert.equal(M.sizeOf(T['VF-2'], { preset: 'haas-vf-2ss' }), 'VF-2SS');
  assert.equal(M.sizeOf(T['VF-2'], { model: 'VF-2YT' }), 'VF-2YT');
  assert.equal(M.sizeOf(T['VF-2'], {}), 'VF-2');
  assert.equal(M.sizeOf({ X: 999, Y: 1, Z: 1 }, {}), 'VF-2');
});

test('each size has its own table and enclosure', () => {
  const want = { 'VF-1': [660, 356, 3, 125, 866, 1791, 2301], 'VF-2YT': [914, 457, 3, 125, 889, 1778, 2256],
    'VF-3': [1219, 457, 5, 80, 940, 2004, 3099], 'VF-4': [1321, 457, 5, 80, 940, 2004, 3128] };
  for (const [k, [L, W, slots, pitch, ftt, roof, width]] of Object.entries(want)) {
    const d = M.dims(T[k], { preset: `haas-${k.toLowerCase()}` });
    assert.equal(d.size, k);
    assert.deepEqual([d.table.L, d.table.W, d.table.slots, d.table.pitch], [L, W, slots, pitch], k);
    assert.ok(near(d.deck - d.floor, ftt), k);
    assert.ok(near(d.top - d.floor, roof), k);
    assert.ok(near(d.width, width), k);
    assert.equal(d.changer, 'umbrella');
  }
  assert.ok(near(M.dims(T['VF-3'], {}).deck, -(635 + 4.2 * 25.4))); // nose 4.2 in above the table at the bottom of Z
  const v2 = M.dims(T['VF-2'], {});
  assert.deepEqual([v2.table.L, v2.table.W, v2.top - v2.floor, v2.width, v2.colY], [914, 356, 1778, 2256, 461]); // unchanged
});

test('VF-2SS: the side mount parks, grips and swaps 180 deg; the umbrella sizes do not have an arm', () => {
  const m = M.build(T['VF-2'], { preset: 'haas-vf-2ss' });
  assert.equal(m.dims.changer, 'side_mount');
  assert.equal(m.dims.pockets, 30);
  assert.equal(m.dims.umbrella, null);
  const park = m.toolChanger().arm_deg;
  assert.ok(near(park, 90));
  m.setToolChanger({ phase: 'release', u: 0.5, pocket: 7, from: 1, to: 7 });
  const grip = m.toolChanger().arm_deg;
  m.setToolChanger({ phase: 'clamp', u: 0.5 });
  assert.ok(near(m.toolChanger().arm_deg - grip, 180));
  m.setToolChanger({ phase: 'index', u: 0.5, pocket: 7 });
  assert.ok(near(m.parts.carousel.rotation.x, 6 * (2 * Math.PI / 30)));
  const u = M.build(T['VF-4'], {});
  assert.equal(u.parts.arm.children.length, 0);
  u.setToolChanger({ phase: 'index', u: 0.5, pocket: 4, from: 1, to: 4 });
  assert.equal(u.parts.changer.position.x, -292);
});

test('every size builds with the contract shape', () => {
  for (const [k, t] of Object.entries(T)) {
    const m = M.build(t, { preset: `haas-${k.toLowerCase()}`, rotary: 'HRT160', vise: true });
    m.setTip([-10, -10, -10]);
    assert.deepEqual(m.workOffset(), [10, 10, 0], k);
    let n = 0;
    m.root.traverse(o => { if (o.isMesh) n++; });
    assert.ok(n > 50, `${k} meshes ${n}`);
  }
});
