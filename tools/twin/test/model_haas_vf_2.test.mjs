// node --test tools/twin/test: the Haas VF-2 model (models/haas-vf-2.js) builds in node and meets the
// contract in docs/machines/PROCESS.md: id, dims(travel, info), build() -> {root, dims, setTip, setTool,
// workOffset, setAxes, setToolChanger}, moving parts as separate groups, sizes from Haas's drawing.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as M from '../js/models/haas-vf-2.js';
import { vmcDims } from '../js/vmc3d.js';
import { buildFor } from '../js/machines3d.js';

const VF2 = { X: 762, Y: 406, Z: 508 };

test('contract: id and exports', () => {
  assert.equal(M.id, 'haas-vf-2');
  assert.equal(typeof M.dims, 'function');
  assert.equal(typeof M.build, 'function');
});

test('dims follow the VF-2 drawing and the vmc conventions', () => {
  const d = M.dims(VF2, {});
  assert.equal(d.kind, 'vmc');
  assert.equal(d.model3d, 'haas-vf-2');
  assert.equal(d.deck, -(508 + 101.6)); // nose 4 in above the table at the bottom of Z
  assert.deepEqual([d.table.L, d.table.W, d.table.slots, d.table.pitch, d.table.slotW], [914, 356, 3, 125, 16]);
  assert.equal(d.top - d.floor, 1778); // enclosure 70 in high
  assert.ok(Math.abs(d.width - 2256) < 1);
  assert.equal(d.pockets, 20);
  assert.equal(d.umbrella.toolCircle, 585);
  for (const k of ['front', 'back', 'depth', 'cx', 'frame', 'span', 'travel', 'floor']) assert.ok(k in d, k);
  // the same table and deck as the generic mill model, so the work sits where the Studio expects it
  const g = vmcDims(VF2, { model: 'VF-2' });
  assert.equal(g.deck, d.deck);
  assert.equal(g.table.L, d.table.L);
});

test('build: the contract shape and moving groups', () => {
  const m = M.build(VF2, { rotary: 'HRT160', vise: true });
  for (const k of ['root', 'dims', 'setTip', 'setTool', 'workOffset', 'setAxes', 'setToolChanger']) assert.ok(m[k], k);
  for (const k of ['saddle', 'table', 'head', 'changer', 'carousel', 'enclosure', 'rotary', 'platter', 'vise']) assert.ok(m.parts[k], k);
  m.setTip([-100, -50, -200]);
  assert.deepEqual(m.workOffset(), [100, 50, 0]);
  assert.equal(m.parts.head.position.z, -200);
  assert.equal(m.parts.table.position.x, 100);
  assert.equal(m.parts.saddle.position.y, 50);
  m.setTool({ dia: 10 });
  let n = 0;
  m.root.traverse(o => { if (o.isMesh) n++; });
  assert.ok(n > 50, `meshes ${n}`);
});

test('rotary: A turns the platter; without the option there is none', () => {
  const m = M.build(VF2, { rotary: 'HRT160' });
  m.setAxes({ A: 90 });
  assert.ok(Math.abs(m.parts.platter.rotation.x - Math.PI / 2) < 1e-9);
  const bare = M.build(VF2, {});
  assert.equal(bare.parts.rotary.children.length, 0);
  assert.equal(bare.parts.vise.children.length, 0);
});

test('umbrella: slides 230 mm in X and indexes to the pocket', () => {
  const m = M.build(VF2, {});
  const ch = m.parts.changer;
  assert.equal(ch.position.x, -522); // retracted, 20.6 in from the spindle
  m.setToolChanger({ phase: 'index', u: 0.5, pocket: 6, from: 1, to: 6 });
  assert.equal(ch.position.x, -292); // engaged: a pocket on the 585 mm circle under the spindle (522 - 230)
  assert.ok(Math.abs(m.parts.carousel.rotation.z + 5 * (2 * Math.PI / 20)) < 1e-9);
  m.setToolChanger({ phase: 'slide_in', u: 0.5 });
  assert.equal(ch.position.x, -522 + 115);
  m.setToolChanger({ phase: 'idle', u: 0, pocket: 6, to: 6 });
  assert.equal(ch.position.x, -522);
});

test('the generic mill model still builds (vmc3d.js unchanged)', () => {
  assert.doesNotThrow(() => vmcDims(VF2, {}));
  assert.equal(typeof buildFor, 'function');
});
