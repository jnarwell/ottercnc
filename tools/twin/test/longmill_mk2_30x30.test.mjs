// node --test tools/twin/test: the LongMill MK2 30x30 model (twin/js/models/longmill-mk2-30x30.js) builds
// without a browser, meets the model contract (docs/machines/PROCESS.md) and keeps Sienci's drawn sizes.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as THREE from '../vendor/three.module.js';
import * as M from '../js/models/longmill-mk2-30x30.js';

const IN = 25.4;
const T = { X: 810, Y: 855, Z: 120 };
const near = (a, b, tol, what) => assert.ok(Math.abs(a - b) <= tol, `${what}: ${a} vs ${b} (+-${tol})`);

test('exports the contract', () => {
  assert.equal(M.id, 'longmill-mk2-30x30');
  assert.equal(typeof M.dims, 'function');
  assert.equal(typeof M.build, 'function');
});

test('dims follow the travel and the Sienci drawing', () => {
  const d = M.dims(T);
  assert.equal(d.kind, 'router');
  assert.deepEqual(d.travel, T);
  near(d.width, 44.48 * IN, 0.5, 'overall width');
  near(d.depth, 42.94 * IN, 0.5, 'overall depth');
  near(d.width - 2 * d.foot, 35.42 * IN, 0.5, 'between the feet');
  assert.equal(d.cx, -405); // cutting area centred between the feet
  assert.ok(d.front < -T.Y && d.front + d.depth > 0, 'the frame encloses the travel in Y');
  // at the bottom of Z the collet is 0.75 in above the bed, so the drawn 26 mm tool reaches 8 mm into it
  near(d.deck, -T.Z - 0.75 * IN + 27, 1e-9, 'bed top');
  const big = M.dims({ X: 1270, Y: 855, Z: 120 });
  near(big.width - d.width, 460, 0.01, '48x30 is wider by its travel');
});

test('build returns the machines3d shape with separate moving groups', () => {
  const m = M.build(T);
  for (const k of ['root', 'dims', 'setTip', 'setTool', 'workOffset']) assert.ok(k in m, k);
  assert.deepEqual(m.workOffset(), [0, 0, 0]); // a gantry: the bed is still
  for (const g of [m.gantry, m.carriage, m.slide, m.router]) assert.ok(g.isGroup);
  assert.ok(m.root.children.includes(m.gantry) && m.gantry.children.includes(m.carriage)
    && m.carriage.children.includes(m.slide) && m.slide.children.includes(m.router));
});

test('setTip puts the tool tip at the machine position, anywhere in travel', () => {
  const m = M.build(T);
  for (const p of [[0, 0, 0], [-810, -855, -120], [-123.4, -567.8, -45.6]]) {
    m.setTip(p);
    m.root.updateMatrixWorld(true);
    const v = m.tip.getWorldPosition(new THREE.Vector3());
    near(v.x, p[0], 1e-6, 'x'); near(v.y, p[1], 1e-6, 'y'); near(v.z, p[2], 1e-6, 'z');
  }
});

test('heights match the drawing: top of the Z motor 16.72 in above the bed', () => {
  const m = M.build(T);
  m.setTip([-405, -400, 0]);
  m.root.updateMatrixWorld(true);
  const bb = new THREE.Box3().setFromObject(m.carriage);
  near(bb.max.z - m.dims.deck, 16.72 * IN, 6, 'Z motor top');
  const all = new THREE.Box3().setFromObject(m.root);
  near(all.min.z, m.dims.floor, 1, 'sits on the MDF sheet');
});

test('the tool follows setTool and the model stays small', () => {
  const m = M.build(T);
  m.setTool({ dia: 3.175 });
  m.setTool({ kind: 'vee', dia: 12.7, angle: 60 });
  let verts = 0;
  m.root.traverse(o => { if (o.isMesh) verts += o.geometry.attributes.position.count; });
  assert.ok(verts < 40000, `${verts} vertices`);
});
