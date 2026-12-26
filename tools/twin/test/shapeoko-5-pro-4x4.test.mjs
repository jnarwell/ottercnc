// node --test tools/twin/test: the Shapeoko 5 Pro model builds, meets the model contract in
// docs/machines/PROCESS.md, and keeps Carbide 3D's published sizes (SOURCES.md in
// docs/machines/shapeoko-5-pro-4x4/).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as THREE from '../vendor/three.module.js';
import * as M from '../js/models/shapeoko-5-pro-4x4.js';

THREE.Object3D.DEFAULT_UP.set(0, 0, 1);
const T44 = { X: 1237, Y: 1237, Z: 155 };
const near = (a, b, tol, what) => assert.ok(Math.abs(a - b) <= tol, `${what}: ${a} vs ${b} (tol ${tol})`);

test('id is the preset id', () => {
  assert.equal(M.id, 'shapeoko-5-pro-4x4');
});

test('dims follow the 4x4 spec: footprint 60 x 59 in, table-to-Z 4 in, twelve MDF strips', () => {
  const d = M.dims(T44);
  assert.equal(d.kind, 'router');
  near(d.width, 60 * 25.4, 0.01, 'width');
  near(d.depth, 59 * 25.4, 0.01, 'depth');
  near(d.deck, -4 * 25.4, 0.01, 'deck');
  assert.equal(d.strips, 12);
  near(d.bedLen, 1244.6, 0.01, 'MDF length');
  assert.deepEqual(d.travel, T44);
  assert.ok(d.frame && d.frame.r > 800 && d.frame.c.length === 3);
  assert.equal(d.cx, -T44.X / 2);
});

test('build returns the contract and moving parts are separate groups', () => {
  const m = M.build(T44);
  for (const k of ['root', 'dims', 'setTip', 'setTool', 'workOffset']) assert.ok(m[k] !== undefined, k);
  assert.ok(m.root instanceof THREE.Group);
  assert.deepEqual(m.workOffset(), [0, 0, 0]);  // a gantry moves the tool
  for (const g of ['gantry', 'carriage', 'slide', 'router']) assert.ok(m[g] instanceof THREE.Group, g);
  assert.ok(m.root.children.includes(m.gantry));
  assert.ok(m.gantry.children.includes(m.carriage));
  assert.ok(m.carriage.children.includes(m.slide));
  assert.ok(m.slide.children.includes(m.router));
});

test('setTip puts the tool tip at the machine position over the whole travel', () => {
  const m = M.build(T44);
  for (const p of [[0, 0, 0], [-1237, -1237, -155], [-300.5, -900.25, -42]]) {
    m.setTip(p);
    m.root.updateMatrixWorld(true);
    const tip = new THREE.Vector3().setFromMatrixPosition(m.router.matrixWorld);
    near(tip.x, p[0], 1e-6, 'x'); near(tip.y, p[1], 1e-6, 'y'); near(tip.z, p[2], 1e-6, 'z');
  }
});

test('the model fills its footprint and stands on its feet', () => {
  const m = M.build(T44);
  m.setTip([0, 0, 0]);
  m.root.updateMatrixWorld(true);
  const b = new THREE.Box3().setFromObject(m.root);
  const s = b.getSize(new THREE.Vector3());
  near(s.x, 60 * 25.4, 70, 'overall X');   // the X motor stands a little proud of the right end plate
  near(s.y, 59 * 25.4, 60, 'overall Y');
  near(b.min.z, m.dims.floor, 1, 'feet');
  near(b.max.z - b.min.z, 23.25 * 25.4, 60, 'overall height (Z motor top)');
});

test('the bed top is the MDF face at deck and the tool clears it at home', () => {
  const m = M.build(T44);
  m.setTip([-600, -600, 0]);
  m.root.updateMatrixWorld(true);
  const tip = new THREE.Vector3().setFromMatrixPosition(m.router.matrixWorld);
  assert.ok(tip.z - m.dims.deck > 100, 'home Z is 4 in above the table');
});

test('the 2x2 and 4x2 build from their travels', () => {
  for (const t of [{ X: 623, Y: 623, Z: 155 }, { X: 1237, Y: 623, Z: 155 }]) {
    const m = M.build(t);
    near(m.dims.bedLen, 635, 0.01, 'MDF length (4x2 / 2x2 sheet)');
    assert.equal(m.dims.strips, Math.round((t.X - 6) / 102.6));
    m.setTip([-t.X, -t.Y, -t.Z]);
  }
});

test('setTool takes an end mill and a vee bit', () => {
  const m = M.build(T44);
  m.setTool({ kind: 'vee', dia: 12.7, angle: 60 });
  m.setTool({ kind: 'flat', dia: 3.175 });
  m.setTool(null);
});
