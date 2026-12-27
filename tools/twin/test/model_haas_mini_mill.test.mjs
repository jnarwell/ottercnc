// node --test tools/twin/test: the Haas Mini Mill model (models/haas-mini-mill.js) builds in node and meets
// the contract in docs/machines/PROCESS.md, with sizes from Haas's machine layout drawings (MLD MINI MILL
// and SUPER MINI MILL, 2024): 10 or 20 pocket umbrella, or the Super Mini Mill's 30+1 side-mount changer.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as M from '../js/models/haas-mini-mill.js';

const MM = { X: 406, Y: 356, Z: 381 };
const near = (a, b, tol = 1e-9) => Math.abs(a - b) < tol;

test('contract: id and exports', () => {
  assert.equal(M.id, 'haas-mini-mill');
  assert.equal(typeof M.dims, 'function');
  assert.equal(typeof M.build, 'function');
});

test('dims follow the Mini Mill drawing', () => {
  const d = M.dims(MM, {});
  assert.equal(d.kind, 'vmc');
  assert.equal(d.model3d, 'haas-mini-mill');
  assert.ok(near(d.deck, -(381 + 101.6))); // nose 4 in above the table at the bottom of Z
  assert.ok(near(d.deck - d.floor, 855)); // floor to table 33.7 in
  assert.ok(near(d.top - d.floor, 1787)); // enclosure roof 70.4 in
  assert.deepEqual([d.table.L, d.table.W, d.table.slots, d.table.pitch, d.table.slotW], [914, 305, 3, 110, 16]);
  assert.equal(d.changer, 'umbrella');
  assert.equal(d.pockets, 10);
  assert.deepEqual(d.umbrella, { toolCircle: 380, travel: 205, retracted: 395 });
  for (const k of ['front', 'back', 'depth', 'cx', 'frame', 'span', 'travel', 'floor']) assert.ok(k in d, k);
});

test('changer kind: 20-pocket umbrella option, side-mount on the Super Mini Mill', () => {
  const tc20 = M.dims(MM, { pockets: 20 });
  assert.equal(tc20.pockets, 20);
  assert.equal(tc20.umbrella.toolCircle, 585);
  for (const info of [{ model: 'Super Mini Mill' }, { changer: 'side' }, { changer: 'side_mount' }, { pockets: 30 }]) {
    const d = M.dims(MM, info);
    assert.equal(d.changer, 'side_mount', JSON.stringify(info));
    assert.equal(d.pockets, 30);
    assert.equal(d.umbrella, null);
  }
  assert.equal(M.dims(MM, { model: 'Mini Mill', changer: 'umbrella' }).changer, 'umbrella');
});

test('build: the contract shape and moving groups', () => {
  const m = M.build(MM, { rotary: 'HRT160', vise: true });
  for (const k of ['root', 'dims', 'setTip', 'setTool', 'workOffset', 'setAxes', 'setToolChanger']) assert.ok(m[k], k);
  for (const k of ['saddle', 'table', 'head', 'changer', 'carousel', 'arm', 'enclosure', 'rotary', 'platter', 'vise']) assert.ok(m.parts[k], k);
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

test('umbrella: slides 205 mm in X from 395 mm out and indexes the short way', () => {
  const m = M.build(MM, {});
  const ch = m.parts.changer;
  assert.equal(ch.position.x, -395);
  m.setToolChanger({ phase: 'index', u: 0.5, pocket: 4, from: 1, to: 4 });
  assert.equal(ch.position.x, -190); // a pocket on the 380 mm circle under the spindle
  assert.ok(near(m.parts.carousel.rotation.z, -3 * (2 * Math.PI / 10)));
  m.setToolChanger({ phase: 'slide_in', u: 0.5 });
  assert.equal(ch.position.x, -395 + 102.5);
  m.setToolChanger({ phase: 'idle', u: 0, pocket: 4, to: 4 });
  assert.equal(ch.position.x, -395);
  const t20 = M.build(MM, { pockets: 20 });
  t20.setToolChanger({ phase: 'release', u: 0.2 });
  assert.equal(t20.parts.changer.position.x, -521 + 228);
});

test('side-mount: the arm parks clear and swings 180 deg in the swap; the carousel indexes', () => {
  const m = M.build(MM, { model: 'Super Mini Mill' });
  assert.equal(m.dims.changer, 'side_mount');
  const park = m.toolChanger().arm_deg;
  assert.ok(near(park, 90, 1e-6));
  m.setToolChanger({ phase: 'release', u: 0.5, pocket: 7, from: 1, to: 7 });
  const grip = m.toolChanger().arm_deg;
  m.setToolChanger({ phase: 'clamp', u: 0.5 });
  assert.ok(near(m.toolChanger().arm_deg - grip, 180, 1e-6));
  assert.ok(Math.abs(grip - park) > 5); // it does turn toward the spindle to grip
  m.setToolChanger({ phase: 'index', u: 0.5, pocket: 7 });
  assert.ok(near(m.parts.carousel.rotation.x, 6 * (2 * Math.PI / 30)));
  m.setToolChanger({ phase: 'idle', u: 0 });
  assert.ok(near(m.toolChanger().arm_deg, park, 1e-6)); // back to its park after the change
});

test('rotary: A turns the platter; without the option there is none', () => {
  const m = M.build(MM, { rotary: 'HRT160' });
  m.setAxes({ A: 90 });
  assert.ok(near(m.parts.platter.rotation.x, Math.PI / 2));
  const bare = M.build(MM, {});
  assert.equal(bare.parts.rotary.children.length, 0);
  assert.equal(bare.parts.vise.children.length, 0);
});
