// node --test tools/twin/test: the Haas Toolroom Mill model (models/haas-tm.js) builds in node and meets the
// contract in docs/machines/PROCESS.md, with sizes from Haas's layout drawings TM-1/1P (2022) and TM-2/TM-2P
// (2023): no tool changer on the TM-1 / TM-2, a 10-pocket umbrella on the P models, 20 as a TM-2P option.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as M from '../js/models/haas-tm.js';

const TM1 = { X: 762, Y: 406, Z: 406 }, TM2 = { X: 1016, Y: 406, Z: 406 };
const near = (a, b, tol = 1e-9) => Math.abs(a - b) < tol;

test('contract: id and exports', () => {
  assert.equal(M.id, 'haas-tm');
  assert.equal(typeof M.dims, 'function');
  assert.equal(typeof M.build, 'function');
});

test('dims follow the TM drawings', () => {
  const d = M.dims(TM1, { preset: 'haas-tm' });
  assert.equal(d.kind, 'vmc');
  assert.equal(d.model3d, 'haas-tm');
  assert.equal(d.model, 'TM-1');
  assert.ok(near(d.deck, -(406 + 101.6))); // nose 4 in above the table at the bottom of Z
  assert.ok(near(d.deck - d.floor, 880, 1e-6)); // TO TABLE SURFACE 2'-11"
  assert.ok(near(d.top - d.floor, 1868, 1e-6)); // the enclosure 73.6 in
  assert.deepEqual([d.table.L, d.table.W, d.table.slots, d.table.pitch, d.table.slotW], [1213, 267, 3, 101.6, 16]);
  assert.ok(near(d.width, 2531, 1e-6));
  assert.equal(d.changer, 'manual');
  assert.equal(d.umbrella, null);
  const d2 = M.dims(TM2, { preset: 'haas-tm-2' });
  assert.equal(d2.table.L, 1467);
  assert.ok(near(d2.width, 2977, 1e-6));
  for (const k of ['front', 'back', 'depth', 'cx', 'frame', 'span', 'travel', 'floor']) assert.ok(k in d, k);
});

test('changer: none on the TM, 10-pocket umbrella on the P, 20 as an option', () => {
  assert.equal(M.dims(TM1, { preset: 'haas-tm-1p' }).pockets, 10);
  assert.deepEqual(M.dims(TM1, { preset: 'haas-tm-1p' }).umbrella, { toolCircle: 384, travel: 203, retracted: 395 });
  const t20 = M.dims(TM2, { preset: 'haas-tm-2p', tool_changer: { kind: 'umbrella', pockets: 20 } });
  assert.deepEqual([t20.changer, t20.pockets, t20.umbrella.retracted], ['umbrella', 20, 520]);
  assert.equal(M.dims(TM2, { preset: 'haas-tm-2', tool_changer: { kind: 'manual' } }).changer, 'manual');
  assert.equal(M.modelOf(TM2, {}), 'TM-2');
});

test('build: the contract shape and moving groups', () => {
  const m = M.build(TM1, { preset: 'haas-tm-1p', vise: true });
  for (const k of ['root', 'dims', 'setTip', 'setTool', 'workOffset', 'setAxes', 'setToolChanger']) assert.ok(m[k], k);
  for (const k of ['saddle', 'table', 'head', 'changer', 'carousel', 'enclosure', 'vise']) assert.ok(m.parts[k], k);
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

test('umbrella: slides 203 mm in X from 395 mm out and indexes; nothing moves on a TM-1', () => {
  const m = M.build(TM1, { preset: 'haas-tm-1p' });
  const ch = m.parts.changer;
  assert.equal(ch.position.x, -395);
  m.setToolChanger({ phase: 'index', u: 0.5, pocket: 4, from: 1, to: 4 });
  assert.equal(ch.position.x, -192);
  assert.ok(near(m.parts.carousel.rotation.z, -3 * (2 * Math.PI / 10)));
  m.setToolChanger({ phase: 'idle', u: 0 });
  assert.equal(ch.position.x, -395);
  const bare = M.build(TM1, { preset: 'haas-tm' });
  bare.setToolChanger({ phase: 'index', u: 0.5, pocket: 4 });
  assert.equal(bare.parts.carousel.children.length, 0);
  assert.equal(bare.parts.changer.position.x, 0);
});
