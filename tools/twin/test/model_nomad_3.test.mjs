// node --test tools/twin/test: the Nomad 3 model builds, meets the model contract in
// docs/machines/PROCESS.md, moves its table in Y (workOffset = (0, -Y, 0)) and the spindle in X and
// Z, and keeps Carbide 3D's published sizes (docs/machines/nomad-3/SOURCES.md).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as THREE from '../vendor/three.module.js';
import * as M from '../js/models/nomad-3.js';

THREE.Object3D.DEFAULT_UP.set(0, 0, 1);
const IN = 25.4;
const T = { X: 8 * IN, Y: 8 * IN, Z: 3 * IN };
const near = (a, b, tol, what) => assert.ok(Math.abs(a - b) <= tol, `${what}: ${a} vs ${b} (tol ${tol})`);
const worldOf = obj => { obj.updateWorldMatrix(true, false); return new THREE.Vector3().setFromMatrixPosition(obj.matrixWorld); };

test('id is the preset id', () => {
  assert.equal(M.id, 'nomad-3');
});

test('dims: footprint 17.5 x 19 x 17 in, bed 10 mm above the bottom of Z', () => {
  const d = M.dims(T);
  assert.equal(d.kind, 'router');
  near(d.width, 17.5 * IN, 0.01, 'width');
  near(d.depth, 19 * IN, 0.01, 'depth');
  near(d.top - d.floor, 17 * IN, 0.01, 'height');
  near(d.deck, -T.Z + 10, 1e-9, 'bed top');
  assert.deepEqual(d.travel, T);
  assert.ok(d.frame && d.frame.r > 300 && d.frame.c.length === 3);
});

test('build returns the contract and moving parts are separate groups', () => {
  const m = M.build(T);
  for (const k of ['root', 'dims', 'setTip', 'setTool', 'workOffset']) assert.ok(m[k] !== undefined, k);
  for (const g of ['table', 'carriage', 'slide', 'spindle']) assert.ok(m[g] instanceof THREE.Group, g);
  assert.ok(m.root.children.includes(m.table) && m.root.children.includes(m.carriage));
  assert.ok(m.carriage.children.includes(m.slide) && m.slide.children.includes(m.spindle));
  assert.ok(!m.carriage.children.includes(m.table), 'the table does not ride on the spindle axes');
});

test('the table moves in Y and the spindle in X and Z, over the whole travel', () => {
  const m = M.build(T);
  for (const p of [[0, 0, 0], [-T.X, -T.Y, -T.Z], [-50.5, -120.25, -31]]) {
    m.setTip(p);
    const tip = worldOf(m.spindle);
    near(tip.x, p[0], 1e-6, 'tool x'); near(tip.y, 0, 1e-6, 'tool y fixed'); near(tip.z, p[2], 1e-6, 'tool z');
    const off = m.workOffset();
    near(off[0], 0, 1e-9, 'offset x'); near(off[1], -p[1], 1e-9, 'offset y'); near(off[2], 0, 1e-9, 'offset z');
    // the tool tip in the table's (machine) frame is the commanded position
    near(tip.x - off[0], p[0], 1e-6, 'x on table'); near(tip.y - off[1], p[1], 1e-6, 'y on table'); near(tip.z - off[2], p[2], 1e-6, 'z');
    near(worldOf(m.table).y, -p[1], 1e-6, 'table group');
    m.toolWorld().forEach((v, i) => near(v, [p[0], 0, p[2]][i], 1e-9, 'toolWorld'));
  }
});

test('at home the table is at the front and the spindle over its back-right corner', () => {
  const m = M.build(T);
  m.setTip([0, 0, 0]);
  m.root.updateMatrixWorld(true);
  const b = new THREE.Box3().setFromObject(m.table);
  near(b.max.y, 0, 1, 'table back edge under the spindle');
  near(b.max.x, 0, 1, 'table right edge under the spindle');
  assert.ok(b.min.y < m.dims.front + 100, 'table near the door');
});

test('the model fills its footprint and stands on its feet', () => {
  const m = M.build(T);
  m.setTip([-T.X / 2, -T.Y / 2, 0]);
  m.root.updateMatrixWorld(true);
  const b = new THREE.Box3().setFromObject(m.root);
  const s = b.getSize(new THREE.Vector3());
  near(s.x, 17.5 * IN, 2, 'overall X');
  near(s.y, 19 * IN, 3, 'overall Y');   // the power switch ring stands 2 mm proud of the fascia
  near(b.min.z, m.dims.floor, 1, 'feet');
  near(b.max.z, m.dims.top, 1, 'roof');
});

test('the tool clears the wasteboard at Z 0 and reaches it at the bottom of Z', () => {
  const m = M.build(T);
  m.setTip([-100, -100, 0]);
  assert.ok(worldOf(m.spindle).z - m.dims.deck > 60);
  m.setTip([-100, -100, -T.Z]);
  assert.ok(worldOf(m.spindle).z < m.dims.deck);
});

test('setTool takes an end mill and a vee bit', () => {
  const m = M.build(T);
  m.setTool({ kind: 'vee', dia: 6, angle: 60 });
  m.setTool({ kind: 'flat', dia: 3.175 });
  m.setTool(null);
});

test('names the axis that moves the table, as the 3018 does', () => {
  assert.equal(M.dims(T).movingTable, 'Y');
});
