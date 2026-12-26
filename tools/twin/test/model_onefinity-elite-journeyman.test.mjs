// node --test tools/twin/test: the Onefinity Gen 2 Elite Journeyman model builds, meets the model
// contract (docs/machines/PROCESS.md) and matches the dimensions on Onefinity's spec drawing.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as THREE from '../vendor/three.module.js';
import * as M from '../js/models/onefinity-elite-journeyman.js';

const IN = 25.4;
const TRAVEL = { X: 1245, Y: 838, Z: 163 };
const near = (a, b, tol, what) => assert.ok(Math.abs(a - b) <= tol, `${what}: ${a.toFixed(1)} vs ${b.toFixed(1)} (±${tol})`);

function worldBox(obj) {
  let top = obj;
  while (top.parent) top = top.parent;
  top.updateMatrixWorld(true);
  return new THREE.Box3().setFromObject(obj);
}

test('exports the contract: id, dims, build', () => {
  assert.equal(M.id, 'onefinity-elite-journeyman');
  assert.equal(typeof M.dims, 'function');
  assert.equal(typeof M.build, 'function');
});

test('build returns root, dims, setTip, setTool, workOffset; moving parts are separate groups', () => {
  const m = M.build(TRAVEL, {});
  for (const k of ['root', 'dims', 'setTip', 'setTool', 'workOffset']) assert.ok(m[k], k);
  assert.ok(m.root.isGroup);
  assert.deepEqual(m.workOffset(), [0, 0, 0], 'a gantry moves the tool');
  for (const g of [m.gantry, m.carriage, m.slide, m.spindle]) assert.ok(g.isGroup);
  assert.equal(m.carriage.parent, m.gantry);
  assert.equal(m.slide.parent, m.carriage);
  assert.equal(m.dims.kind, 'router');
  assert.deepEqual(m.dims.travel, TRAVEL);
  for (const k of ['cx', 'front', 'depth', 'deck', 'floor', 'width']) assert.ok(Number.isFinite(m.dims[k]), k);
  assert.ok(m.dims.frame && m.dims.frame.r > 0);
});

test('setTip moves the groups: gantry in Y, carriage in X, slide in Z', () => {
  const m = M.build(TRAVEL, {});
  m.setTip([-100, -200, -30]);
  assert.equal(m.gantry.position.y, -200);
  assert.equal(m.carriage.position.x, -100);
  assert.equal(m.slide.position.z, -30);
});

test('the tool tip is at the machine position, home at the back right top, travel negative', () => {
  const m = M.build(TRAVEL, {});
  for (const p of [[0, 0, 0], [-1245, -838, -163], [-600, -400, -80]]) {
    m.setTip(p);
    m.setTool({ dia: 6.35 });
    const b = worldBox(m.spindle.children.find(c => c.isGroup)); // the tool
    near(b.min.z, p[2], 0.01, 'tool tip z');
    near((b.min.x + b.max.x) / 2, p[0], 0.01, 'tool x');
    near((b.min.y + b.max.y) / 2, p[1], 0.01, 'tool y');
  }
});

test('at the bottom of Z the tip is 5 mm above the bed, as on the other router model', () => {
  const d = M.dims(TRAVEL);
  assert.equal(d.deck, -(163 + 5));
});

test('overall size matches the Gen 2 Elite Journeyman spec drawing', () => {
  const m = M.build(TRAVEL, {});
  m.setTip([-622, -419, -80]);
  const b = new THREE.Box3();
  for (const g of [m.gantry]) b.union(worldBox(g));
  // machine only (not the owner's table, which the drawing does not show)
  const base = worldBox(m.base);
  const d = m.dims;
  near(d.width, 60.0625 * IN, 2, 'over the feet, side to side (60-1/16 in)');
  near(d.rear - d.front, 42.375 * IN, 1, 'over the feet, front to back (42-3/8 in)');
  near(d.back - d.front, 46.625 * IN, 1, 'with the Y motors (46-5/8 in)');
  near(b.max.x - (d.cx - d.width / 2), 64.25 * IN - 19, 3, 'left feet to the X motor end (64-1/4 in less the chain)');
  const top = worldBox(m.carriage).max.z;
  near(top - d.floor, 24.125 * IN, 3, 'table to the top of the Z motor (24-1/8 in)');
  assert.ok(base.max.z < top);
});

test('the Y carriages stay between the end castings over the whole travel', () => {
  const d = M.dims(TRAVEL);
  const foot = (2 + 5 / 16) * IN;
  const beamAhead = 148, half = 55;
  assert.ok(0 + beamAhead + half <= d.rear - foot + 1e-6, 'rear');
  assert.ok(-838 + beamAhead - half >= d.front + foot - 1e-6, 'front');
});

test('a Woodworker-sized travel gives a narrower frame, a Foreman a deeper one', () => {
  const j = M.dims(TRAVEL), w = M.dims({ X: 838, Y: 838, Z: 163 }), f = M.dims({ X: 1245, Y: 1248, Z: 163 });
  near(j.width - w.width, 1245 - 838, 0.01, 'width follows X travel');
  near(f.depth - j.depth, 1248 - 838, 0.01, 'depth follows Y travel');
  assert.ok(M.build({ X: 838, Y: 838, Z: 163 }).root.children.length > 0);
});

test('tools: a vee bit and an end mill both build', () => {
  const m = M.build(TRAVEL, {});
  m.setTool({ kind: 'vee', dia: 12.7, angle: 60 });
  m.setTool({ dia: 3.175 });
  m.setTool(null);
});

test('optional groups: the HMI shows by default, the Easy ATC rack only when asked for', () => {
  const m = M.build(TRAVEL, {});
  assert.ok(m.hmi.isGroup && m.atc.isGroup);
  assert.equal(m.hmi.parent, m.root);
  assert.equal(m.atc.parent, m.root, 'the rack is fixed to the table, not to a moving axis');
  assert.equal(m.hmi.visible, true);
  assert.equal(m.atc.visible, false);
  assert.equal(M.build(TRAVEL, { hmi: false }).hmi.visible, false);
  assert.equal(M.build(TRAVEL, { toolChanger: true }).atc.visible, true);
  m.setToolChanger({ visible: true });
  assert.equal(m.atc.visible, true);
});

test('the Easy ATC has four pockets, all inside the spindle reach, and unloaded pockets hide their nut', () => {
  const m = M.build(TRAVEL, { toolChanger: true });
  const P = m.toolChanger.pockets;
  assert.equal(P.length, 4);
  for (const [x, y, top] of P) {
    assert.ok(x <= 0 && x >= -TRAVEL.X, `pocket x ${x} inside X travel`);
    assert.ok(y <= 0 && y >= -TRAVEL.Y, `pocket y ${y} inside Y travel`);
    assert.ok(top > m.dims.deck && top < m.dims.deck + TRAVEL.Z, 'pocket top between the bed and the top of Z');
  }
  const nuts = m.atc.children.filter(c => c.isGroup);
  assert.equal(nuts.length, 4);
  m.setToolChanger({ loaded: [true, false, true, true] });
  assert.deepEqual(nuts.map(g => g.visible), [true, false, true, true]);
});

test('the X beam is 64 mm deep over the shafts in the top view, as on the drawing', () => {
  const m = M.build(TRAVEL, {});
  m.setTip([-622, -419, 0]);
  // the gantry's extent in Y at the beam's mid-span, away from the uprights and the carriage
  const g = worldBox(m.gantry);
  assert.ok(g.max.y - g.min.y > 64);
  const ray = new THREE.Raycaster();
  const depthAt = h => {
    const ys = [1, -1].map(dir => {
      ray.set(new THREE.Vector3(-150, -dir * 5000, m.dims.floor + h), new THREE.Vector3(0, dir, 0));
      return ray.intersectObject(m.gantry, true)[0].point.y;
    });
    return ys[1] - ys[0];
  };
  near(depthAt(385), 64, 1, 'over the upper shaft (the drawing top view)');
  near(depthAt(320), 55, 1, 'the extrusion between the shafts: its face 10 mm behind the shaft fronts');
});
