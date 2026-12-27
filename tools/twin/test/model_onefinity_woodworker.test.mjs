// node --test tools/twin/test: the original Onefinity (Woodworker X-35 and its sizes) model builds,
// meets the model contract (docs/machines/PROCESS.md) and matches Onefinity's own drawings.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as THREE from '../vendor/three.module.js';
import * as M from '../js/models/onefinity-woodworker.js';

const IN = 25.4;
const TRAVEL = { X: 816, Y: 816, Z: 133 };
const near = (a, b, tol, what) => assert.ok(Math.abs(a - b) <= tol, `${what}: ${a.toFixed(1)} vs ${b.toFixed(1)} (±${tol})`);

function worldBox(obj) {
  let top = obj;
  while (top.parent) top = top.parent;
  top.updateMatrixWorld(true);
  return new THREE.Box3().setFromObject(obj);
}

test('exports the contract: id, dims, build', () => {
  assert.equal(M.id, 'onefinity-woodworker');
  assert.equal(typeof M.dims, 'function');
  assert.equal(typeof M.build, 'function');
});

test('build returns root, dims, setTip, setTool, workOffset; moving parts are separate groups', () => {
  const m = M.build(TRAVEL, {});
  for (const k of ['root', 'dims', 'setTip', 'setTool', 'workOffset']) assert.ok(m[k], k);
  assert.deepEqual(m.workOffset(), [0, 0, 0], 'a gantry moves the tool');
  for (const g of [m.gantry, m.carriage, m.slide, m.spindle]) assert.ok(g.isGroup);
  assert.equal(m.carriage.parent, m.gantry);
  assert.equal(m.slide.parent, m.carriage);
  assert.equal(m.dims.kind, 'router');
  assert.deepEqual(m.dims.travel, TRAVEL);
  for (const k of ['cx', 'front', 'depth', 'deck', 'floor', 'width', 'span']) assert.ok(Number.isFinite(m.dims[k]), k);
});

test('the tool tip is at the machine position over the whole travel', () => {
  const m = M.build(TRAVEL, {});
  for (const p of [[0, 0, 0], [-816, -816, -133], [-400, -300, -60]]) {
    m.setTip(p);
    m.setTool({ dia: 6.35 });
    const b = worldBox(m.spindle.children.find(c => c.isGroup));
    near(b.min.z, p[2], 0.01, 'tool tip z');
    near((b.min.x + b.max.x) / 2, p[0], 0.01, 'tool x');
    near((b.min.y + b.max.y) / 2, p[1], 0.01, 'tool y');
  }
});

test('footprint matches the Woodworker top-view drawing', () => {
  const m = M.build(TRAVEL, {});
  const d = m.dims;
  near(d.width, 44.244 * IN, 0.5, 'over the feet, side to side (44.244 in)');
  near(d.rear - d.front, 42.597 * IN, 0.5, 'over the feet, front to back (42.597 in)');
  near(d.back - d.front, 44.723 * IN, 0.5, 'with the Y motors (44.723 in)');
  m.setTip([-408, -408, 0]);
  const g = worldBox(m.gantry);
  near(g.max.x - (d.cx - d.width / 2), 45.519 * IN, 0.5, 'left feet to the X motor end (45.519 in)');
  const base = worldBox(m.base);
  near(base.min.x, d.cx - d.width / 2, 0.5, 'base starts at the left feet');
});

test('height: 17.5 in from the bottom of a foot to the top of the Z motor', () => {
  const m = M.build(TRAVEL, {});
  near(worldBox(m.carriage).max.z - m.dims.floor, 17.5 * IN, 2, 'Z motor top');
});

test('the Y carriages stay between the end castings over the whole travel', () => {
  const m = M.build(TRAVEL, {});
  const d = m.dims, foot = (42.597 - 38.0) / 2 * IN;
  assert.ok(d.spare >= 0, `spare ${d.spare}`);
  for (const y of [0, -816]) {
    m.setTip([-408, y, 0]);
    // the uprights, tubes and X motor: the gantry without the X carriage, whose router reaches forward
    const g = new THREE.Box3();
    worldBox(m.gantry);
    for (const c of m.gantry.children) if (c !== m.carriage) g.expandByObject(c);
    assert.ok(g.max.y <= d.rear - foot + 0.5, `rear at Y ${y}: ${g.max.y.toFixed(1)} > ${(d.rear - foot).toFixed(1)}`);
    assert.ok(g.min.y >= d.front + foot - 0.5, `front at Y ${y}: ${g.min.y.toFixed(1)} < ${(d.front + foot).toFixed(1)}`);
  }
});

test('other sizes: width follows X travel and depth Y travel, as on the 2021 sheet', () => {
  const ww = M.dims(TRAVEL), mach = M.dims({ X: 410, Y: 410, Z: 133 }), jm = M.dims({ X: 1220, Y: 816, Z: 133 });
  // 2021 sheet: Machinist A 29-3/8, Woodworker 45-3/8, Journeyman 61-3/8 in (over the X motor)
  near(ww.width - mach.width, (45.375 - 29.375) * IN, 3, 'Woodworker - Machinist');
  near(jm.width - ww.width, (61.375 - 45.375) * IN, 3, 'Journeyman - Woodworker');
  near(ww.depth - mach.depth, (45.375 - 29.375) * IN, 3, 'depth Woodworker - Machinist');
  assert.ok(M.build({ X: 1220, Y: 1225, Z: 160 }).root.children.length > 0, 'Foreman with the Z-20 travel');
});

test('X-50 sizes draw 50 mm X tubes', () => {
  assert.equal(M.dims(TRAVEL, {}).xTubeR, 17.5);
  assert.equal(M.dims({ X: 1220, Y: 816, Z: 133 }, { preset: 'onefinity-journeyman' }).xTubeR, 25);
  assert.equal(M.dims(TRAVEL, { preset: 'onefinity-woodworker-x50' }).xTubeR, 25);
});

test('the controller box shows by default and hides on request; it stands on the table', () => {
  const m = M.build(TRAVEL, {});
  assert.equal(m.controller.visible, true);
  assert.equal(m.controller.parent, m.root);
  near(worldBox(m.controller).min.z, m.dims.floor, 0.5, 'on the table');
  assert.equal(M.build(TRAVEL, { controller: false }).controller.visible, false);
});

test('tools: a vee bit and an end mill both build', () => {
  const m = M.build(TRAVEL, {});
  m.setTool({ kind: 'vee', dia: 12.7, angle: 60 });
  m.setTool({ dia: 3.175 });
  m.setTool(null);
});

test('ball screws with a thread on Y (base), X (gantry) and Z (slider frame)', () => {
  const m = M.build(TRAVEL, {});
  const threaded = g => g.children.some(c => c.isMesh && c.material.color && c.material.color.getHex() === 0xd0d4d8);
  assert.ok(threaded(m.base), 'Y screws');
  assert.ok(threaded(m.gantry), 'X screw');
  assert.ok(threaded(m.carriage), 'Z screw');
});
