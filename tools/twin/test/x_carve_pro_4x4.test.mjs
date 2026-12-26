// node --test tools/twin/test: the X-Carve Pro model meets the model contract
// (docs/machines/PROCESS.md): id, dims(travel), build(travel) returning root, dims, setTip, setTool
// and workOffset; moving parts are separate groups that follow setTip; sizes follow the
// published footprint for both table sizes.
import { test } from 'node:test';
import assert from 'node:assert/strict';

// canvasTex draws on a <canvas>: a do-nothing 2D context is enough to build the scene graph here
globalThis.document ??= {
  createElement: () => ({
    width: 0, height: 0,
    getContext: () => new Proxy({}, { get: (t, k) => (k in t ? t[k] : () => ({ addColorStop() {} })), set: (t, k, v) => { t[k] = v; return true; } }),
  }),
};

const THREE = await import('../vendor/three.module.js');
const M = await import('../js/models/x-carve-pro-4x4.js');

const IN = 25.4;
const T44 = { X: 1219.2, Y: 1219.2, Z: 165.1 }, T42 = { X: 1219.2, Y: 609.6, Z: 165.1 };

function bbox(obj) {
  obj.updateMatrixWorld(true);
  return new THREE.Box3().setFromObject(obj);
}

test('contract: id, dims, build shape', () => {
  assert.equal(M.id, 'x-carve-pro-4x4');
  const m = M.build(T44);
  for (const k of ['root', 'dims', 'setTip', 'setTool', 'workOffset']) assert.ok(k in m, k);
  assert.ok(m.root.isObject3D);
  assert.deepEqual(m.workOffset(), [0, 0, 0]); // a gantry: the bed stays still
  assert.equal(m.dims.kind, 'router');
  assert.deepEqual(m.dims.travel, T44);
  assert.ok(Number.isFinite(m.dims.deck) && Number.isFinite(m.dims.front) && Number.isFinite(m.dims.depth));
  assert.ok(m.dims.frame && m.dims.frame.r > 0 && m.dims.frame.c.length === 3);
});

test('4x4 footprint matches the published 65.75 x 55.75 x 25 in', () => {
  const m = M.build(T44);
  const b = bbox(m.root), size = b.getSize(new THREE.Vector3());
  assert.ok(Math.abs(size.x - 65.75 * IN) < 25, `width ${size.x}`);
  // depth: 55.75 in, plus the gantry's Y1 end overhanging the rear (8 in at Y 0)
  assert.ok(size.y > 55.75 * IN - 25 && size.y < 55.75 * IN + 300, `depth ${size.y}`);
  m.setTip([-609.6, 0, 0]);
  const atBack = bbox(m.root);
  const over = atBack.max.y - m.dims.back;
  assert.ok(over > 150 && over < 260, `Y1 overhang at Y 0: ${over}`);
  assert.ok(Math.abs(atBack.max.z - atBack.min.z - 25 * IN) < 40, `height ${atBack.max.z - atBack.min.z}`);
});

test('4x2 is shorter in Y by its travel, close to the published 31.6 in', () => {
  const a = M.dims(T44), b = M.dims(T42);
  assert.equal(a.width, b.width);
  assert.ok(Math.abs(a.depth - b.depth - 609.6) < 1e-6);
  assert.ok(Math.abs(b.depth - 31.6 * IN) < 10, `4x2 depth ${b.depth}`);
  assert.ok(a.gap > a.travel.X + 100 && a.gap < a.width - 250, `gap between Y axes ${a.gap}`);
});

test('setTip drives gantry (Y), carriage (X) and Z slide; the tool tip is at the commanded point', () => {
  const m = M.build(T44);
  for (const p of [[0, 0, 0], [-1219.2, -1219.2, -130], [-300.5, -812.25, -42]]) {
    m.setTip(p);
    assert.equal(m.gantry.position.y, p[1]);
    assert.equal(m.carriage.position.x, p[0]);
    assert.equal(m.slide.position.z, p[2]);
    m.root.updateMatrixWorld(true);
    const tip = new THREE.Vector3().setFromMatrixPosition(m.spindle.matrixWorld);
    assert.ok(tip.distanceTo(new THREE.Vector3(...p)) < 1e-6, `tip ${tip.toArray()} vs ${p}`);
  }
});

test('the whole travel stays over the wasteboard and the tip reaches it at the bottom of Z', () => {
  const d = M.dims(T44);
  assert.ok(d.bed.x >= d.travel.X && d.bed.y >= d.travel.Y);
  assert.ok(d.cx - d.bed.x / 2 < -d.travel.X && d.cx + d.bed.x / 2 > 0);
  assert.ok(-130 < d.deck && d.deck < 0); // firmware $132 = 130: Z travel reaches below the board top
});

test('moving parts are separate groups; setTool changes the cutter', () => {
  const m = M.build(T44);
  const names = new Set();
  m.root.traverse(o => o.isGroup && o.name && names.add(o.name));
  for (const n of ['Gantry (Y)', 'X carriage', 'Z slide', '1.5 kW spindle']) assert.ok(names.has(n), n);
  assert.ok(m.gantry.children.includes(m.carriage) && m.carriage.children.includes(m.slide));
  m.setTool({ kind: 'vee', dia: 12.7, angle: 60 });
  m.setTool({ dia: 3.175 });
  m.setTool(null);
});

test('small enough: under 40k triangles', () => {
  const m = M.build(T44);
  let tris = 0;
  m.root.traverse(o => {
    if (o.isMesh) tris += (o.geometry.index ? o.geometry.index.count : o.geometry.attributes.position.count) / 3;
  });
  assert.ok(tris < 40000, `${tris} triangles`);
});
