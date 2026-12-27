// node --test tools/twin/test: the Genmitsu 3018-PROVer V2 model (twin/js/models/genmitsu-3018-prover.js) builds
// without a browser, meets the model contract (docs/machines/PROCESS.md) for a machine whose bed moves in Y,
// and keeps SainSmart's published sizes.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as THREE from '../vendor/three.module.js';
import * as M from '../js/models/genmitsu-3018-prover.js';

const T = { X: 284, Y: 180, Z: 40 };
const near = (a, b, tol, what) => assert.ok(Math.abs(a - b) <= tol, `${what}: ${a} vs ${b} (+-${tol})`);

test('exports the contract', () => {
  assert.equal(M.id, 'genmitsu-3018-prover');
  assert.equal(typeof M.dims, 'function');
  assert.equal(typeof M.build, 'function');
});

test('dims follow the travel and the manual (425 x 353 x 301 mm)', () => {
  const d = M.dims(T);
  assert.equal(d.kind, 'router');
  assert.deepEqual(d.travel, T);
  near(d.width, 425, 0.01, 'width');
  near(d.depth, 353, 0.01, 'depth');
  assert.equal(d.cx, -142);
  near(d.deck, -T.Z + 10, 1e-9, 'bed 10 mm above the bottom of Z');
  assert.equal(d.movingTable, 'Y');
});

test('build returns the machines3d shape; the bed moves, so workOffset is (0, -Y, 0)', () => {
  const m = M.build(T);
  for (const k of ['root', 'dims', 'setTip', 'setTool', 'workOffset']) assert.ok(k in m, k);
  assert.ok(m.root.children.includes(m.table) && m.base.children.includes(m.carriage)
    && m.carriage.children.includes(m.slide) && m.slide.children.includes(m.spindle));
  m.setTip([-10, -120, -5]);
  assert.deepEqual(m.workOffset(), [0, 120, 0]);
});

test('the tool tip sits over machine point p drawn at p + workOffset(), anywhere in travel', () => {
  const m = M.build(T);
  for (const p of [[0, 0, 0], [-284, -180, -40], [-123.4, -67.8, -25.6]]) {
    m.setTip(p);
    m.root.updateMatrixWorld(true);
    const v = m.tip.getWorldPosition(new THREE.Vector3());
    const o = m.workOffset();
    near(v.x, p[0] + o[0], 1e-6, 'x'); near(v.y, p[1] + o[1], 1e-6, 'y'); near(v.z, p[2] + o[2], 1e-6, 'z');
    near(v.y, 0, 1e-6, 'the gantry stands still in Y');
    // the bed's own machine frame moves with it: its centre is drawn at (-Y/2 machine) + offset
    const bed = new THREE.Box3().setFromObject(m.table);
    near((bed.min.y + bed.max.y) / 2, -T.Y / 2 + o[1], 1, 'bed centre');
  }
});

test('overall size matches the manual', () => {
  const m = M.build(T);
  m.setTip([-142, -90, 0]);
  m.root.updateMatrixWorld(true);
  const all = new THREE.Box3().setFromObject(m.base);
  near(all.max.z - m.dims.floor, 301, 6, 'height to the Z motor top');
  near(all.min.z, m.dims.floor, 1, 'sits on its feet');
  near(all.max.x - all.min.x, 425, 20, 'overall width');
  near(all.max.y - all.min.y, 353, 30, 'overall depth');
  for (const z of [0, -40]) {
    m.setTip([-142, -90, z]);
    m.root.updateMatrixWorld(true);
    const s = new THREE.Box3().setFromObject(m.slide);
    assert.ok(s.min.z >= z - 1e-6, `slide bottom ${s.min.z} at Z ${z}`);
  }
});

test('the tool follows setTool and the model stays small', () => {
  const m = M.build(T);
  m.setTool({ dia: 3.175 });
  m.setTool({ kind: 'vee', dia: 3.175, angle: 20 });
  let verts = 0;
  m.root.traverse(o => { if (o.isMesh) verts += o.geometry.attributes.position.count; });
  assert.ok(verts < 40000, `${verts} vertices`);
});
