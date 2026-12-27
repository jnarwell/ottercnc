// node --test tools/twin/test: the Genmitsu 4040-PRO model (twin/js/models/genmitsu-4040-pro.js) builds without
// a browser, meets the model contract (docs/machines/PROCESS.md) and keeps SainSmart's published sizes.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as THREE from '../vendor/three.module.js';
import * as M from '../js/models/genmitsu-4040-pro.js';

const T = { X: 400, Y: 400, Z: 80 };
const near = (a, b, tol, what) => assert.ok(Math.abs(a - b) <= tol, `${what}: ${a} vs ${b} (+-${tol})`);

test('exports the contract', () => {
  assert.equal(M.id, 'genmitsu-4040-pro');
  assert.equal(typeof M.dims, 'function');
  assert.equal(typeof M.build, 'function');
});

test('dims follow the travel and the manual (674 x 664 x 333 mm)', () => {
  const d = M.dims(T);
  assert.equal(d.kind, 'router');
  assert.deepEqual(d.travel, T);
  near(d.width, 674, 0.01, 'width');
  near(d.depth, 664, 0.01, 'depth');
  assert.equal(d.cx, -200);
  assert.ok(d.front < -T.Y && d.back > 0, 'the frame encloses the travel in Y');
  near(d.deck, -T.Z + 10, 1e-9, 'bed 10 mm above the bottom of Z');
  const big = M.dims({ X: 600, Y: 600, Z: 80 }); // SainSmart resource page: 6060 footprint 873 x 865
  near(big.width, 874, 0.01, '6060 width');
  near(big.depth, 864, 0.01, '6060 depth');
});

test('build returns the machines3d shape with separate moving groups', () => {
  const m = M.build(T);
  for (const k of ['root', 'dims', 'setTip', 'setTool', 'workOffset']) assert.ok(k in m, k);
  assert.deepEqual(m.workOffset(), [0, 0, 0]);
  assert.ok(m.root.children.includes(m.gantry) && m.gantry.children.includes(m.carriage)
    && m.carriage.children.includes(m.slide) && m.slide.children.includes(m.spindle));
});

test('setTip puts the tool tip at the machine position, anywhere in travel', () => {
  const m = M.build(T);
  for (const p of [[0, 0, 0], [-400, -400, -80], [-123.4, -267.8, -45.6]]) {
    m.setTip(p);
    m.root.updateMatrixWorld(true);
    const v = m.tip.getWorldPosition(new THREE.Vector3());
    near(v.x, p[0], 1e-6, 'x'); near(v.y, p[1], 1e-6, 'y'); near(v.z, p[2], 1e-6, 'z');
  }
});

test('overall size matches the manual, the frame stays clear of the bed', () => {
  const m = M.build(T);
  m.setTip([-200, -200, 0]);
  m.root.updateMatrixWorld(true);
  const all = new THREE.Box3().setFromObject(m.root);
  near(all.max.z - m.dims.floor, 333, 8, 'height to the Z motor top');
  near(all.min.z, m.dims.floor, 1, 'sits on the floor');
  near(all.max.x - all.min.x, 674, 25, 'overall width');
  near(all.max.y - all.min.y, 664, 25, 'overall depth');
  for (const z of [0, -80]) { // the spindle never dips below the tool tip
    m.setTip([-200, -200, z]);
    m.root.updateMatrixWorld(true);
    const s = new THREE.Box3().setFromObject(m.slide);
    assert.ok(s.min.z >= z - 1e-6, `slide bottom ${s.min.z} at Z ${z}`);
  }
});

test('the tool follows setTool and the model stays small', () => {
  const m = M.build(T);
  m.setTool({ dia: 3.175 });
  m.setTool({ kind: 'vee', dia: 6, angle: 30 });
  let verts = 0;
  m.root.traverse(o => { if (o.isMesh) verts += o.geometry.attributes.position.count; });
  assert.ok(verts < 40000, `${verts} vertices`);
});
