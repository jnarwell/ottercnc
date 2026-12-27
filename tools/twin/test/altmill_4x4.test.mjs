// node --test tools/twin/test: the Sienci AltMill model (twin/js/models/altmill-4x4.js) builds without a
// browser, meets the model contract (docs/machines/PROCESS.md) and keeps Sienci's drawn sizes.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as THREE from '../vendor/three.module.js';
import * as M from '../js/models/altmill-4x4.js';

const IN = 25.4;
const T = { X: 1260, Y: 1248, Z: 170 };
const T24 = { X: 1260, Y: 648, Z: 170 };
const T48 = { X: 1260, Y: 2661, Z: 220 };
const near = (a, b, tol, what) => assert.ok(Math.abs(a - b) <= tol, `${what}: ${a} vs ${b} (+-${tol})`);
const boxOf = (o) => new THREE.Box3().setFromObject(o);

test('exports the contract', () => {
  assert.equal(M.id, 'altmill-4x4');
  assert.equal(typeof M.dims, 'function');
  assert.equal(typeof M.build, 'function');
});

test('dims follow the travel and the Sienci drawings', () => {
  const d = M.dims(T);
  assert.equal(d.kind, 'router');
  assert.deepEqual(d.travel, T);
  near(d.width, 59.17 * IN, 0.5, 'frame width');
  near(d.depth, 57.95 * IN, 0.5, '4x4 frame depth');
  near(M.dims(T24).depth, 34.33 * IN, 1, '2x4 frame depth');
  near(M.dims(T48).depth, 113.8 * IN, 8, '4x8 frame depth');
  assert.equal(d.cx, -630);
  assert.ok(d.front < -T.Y && d.back > 0, 'the frame encloses the travel in Y');
  near(d.deck, -T.Z + 10, 1e-9, 'wasteboard 10 mm above the bottom of Z (the simulator fallback)');
  near(d.deck - d.floor, 33.8 * IN + 2 * 0.75 * IN, 1e-6, 'table height plus two MDF sheets');
  assert.equal(d.beams, 5);
  assert.equal(M.dims(T24).beams, 3);
  assert.equal(M.dims(T48).beams, 9);
});

test('build returns the machines3d shape with separate moving groups', () => {
  const m = M.build(T);
  for (const k of ['root', 'dims', 'setTip', 'setTool', 'workOffset']) assert.ok(k in m, k);
  assert.deepEqual(m.workOffset(), [0, 0, 0]);
  for (const g of [m.gantry, m.carriage, m.slide, m.spindle]) assert.ok(g.isGroup);
  assert.ok(m.root.children.includes(m.gantry) && m.gantry.children.includes(m.carriage)
    && m.carriage.children.includes(m.slide) && m.slide.children.includes(m.spindle));
});

test('setTip puts the tool tip at the machine position, anywhere in travel, every size', () => {
  for (const t of [T, T24, T48]) {
    const m = M.build(t);
    for (const p of [[0, 0, 0], [-t.X, -t.Y, -t.Z], [-123.4, -t.Y / 3, -45.6]]) {
      m.setTip(p);
      m.root.updateMatrixWorld(true);
      const v = m.tip.getWorldPosition(new THREE.Vector3());
      near(v.x, p[0], 1e-6, 'x'); near(v.y, p[1], 1e-6, 'y'); near(v.z, p[2], 1e-6, 'z');
    }
  }
});

test('sizes match the drawing: overall width, depth, height', () => {
  const m = M.build(T);
  m.setTip([-630, -600, 0]);
  m.root.updateMatrixWorld(true);
  const all = boxOf(m.root);
  near(all.max.x - all.min.x, 62.98 * IN, 12, 'width over the X motor');
  near(all.max.y - all.min.y, 62.07 * IN, 25, 'depth over the Y motors and spindle');
  near(all.min.z, m.dims.floor, 1, 'stands on its feet');
  near(boxOf(m.carriage).max.z - m.dims.beamTop, 22.8 * IN, 3, 'Z motor top above the crossbeams');
  near(all.max.z - all.min.z, 56.6 * IN, 15, 'overall height (leg drawing)');
});

test('the spindle clears the wasteboard at the top of Z and reaches it at the bottom', () => {
  const m = M.build(T);
  m.setTip([-630, -600, 0]);
  m.root.updateMatrixWorld(true);
  assert.ok(boxOf(m.spindle).min.z > m.dims.deck + 100);
  m.setTip([-630, -600, -T.Z]);
  m.root.updateMatrixWorld(true);
  const tip = m.tip.getWorldPosition(new THREE.Vector3());
  assert.ok(tip.z < m.dims.deck, 'the tool reaches into the wasteboard');
});

test('the tool follows setTool and the model stays small', () => {
  const m = M.build(T);
  m.setTool({ dia: 3.175 });
  m.setTool({ kind: 'vee', dia: 12.7, angle: 60 });
  let verts = 0;
  m.root.traverse(o => { if (o.isMesh) verts += o.geometry.attributes.position.count; });
  assert.ok(verts < 40000, `${verts} vertices`);
});
