// node --test tools/twin/test: the Shapeoko 4 XL model (twin/js/models/shapeoko-4-xl.js) builds,
// meets the model contract (docs/machines/PROCESS.md) and carries Carbide's published numbers.
import { test } from 'node:test';
import assert from 'node:assert/strict';

// the model paints its MDF grain on a canvas: a minimal stand-in so it builds under node
globalThis.document ??= {
  createElement: () => ({
    width: 0, height: 0,
    getContext: () => ({ createLinearGradient: () => ({ addColorStop() {} }), fillRect() {}, fillStyle: '' }),
  }),
};

const THREE = await import('../vendor/three.module.js');
const M = await import('../js/models/shapeoko-4-xl.js');
const { buildFor } = await import('../js/machines3d.js');

const IN = 25.4;
const PRESET = { X: 838.2, Y: 444.5, Z: 101.6 }; // published cutting area
const OWNER = { X: 865, Y: 456, Z: 95 }; // the owner's Carbide Motion travel

function worldBox(obj) {
  obj.updateMatrixWorld(true);
  return new THREE.Box3().setFromObject(obj);
}

test('contract: id, dims(travel) and build(travel) with the moving groups', () => {
  assert.equal(M.id, 'shapeoko-4-xl');
  const m = M.build(PRESET);
  for (const k of ['root', 'dims', 'setTip', 'setTool', 'workOffset']) assert.ok(k in m, k);
  for (const g of ['gantry', 'carriage', 'slide', 'router']) assert.ok(m[g].isGroup, g);
  assert.deepEqual(m.workOffset(), [0, 0, 0]); // a gantry machine moves the tool
  assert.equal(m.dims.kind, 'router');
  assert.deepEqual(m.dims.travel, PRESET);
  assert.ok(m.gantry.parent === m.root && m.carriage.parent === m.gantry && m.slide.parent === m.carriage);
});

test('setTip puts the tool tip at the commanded machine point, home and far corner', () => {
  const m = M.build(OWNER);
  for (const p of [[0, 0, 0], [-865, -456, -95], [-400, -200, -50]]) {
    m.setTip(p);
    m.root.updateMatrixWorld(true);
    const tip = new THREE.Vector3().setFromMatrixPosition(m.router.matrixWorld);
    assert.ok(tip.distanceTo(new THREE.Vector3(...p)) < 1e-6, `${p} -> ${tip.toArray()}`);
  }
});

test("frame matches Carbide's published 50 x 24 x 19 in footprint", () => {
  const m = M.build(PRESET);
  m.setTip([0, 0, 0]);
  const b = worldBox(m.root), size = b.getSize(new THREE.Vector3());
  assert.ok(Math.abs(size.x - 50 * IN) < 8, `width ${size.x}`);
  assert.ok(Math.abs(m.dims.depth - 24 * IN) < 1e-9);
  assert.ok(Math.abs(size.z - 19 * IN) < 3, `height ${size.z}`);
  assert.ok(Math.abs(m.dims.baseRear - m.dims.baseFront - 600) < 1e-9); // S4 XL MDF layout: 600 mm
});

test('hybrid table: ten strips, three crossmembers at the drawing rows, bed top at the deck', () => {
  const d = M.dims(PRESET);
  assert.equal(d.slats, 10);
  assert.ok(Math.abs(d.pitch * 10 - 992) < 1e-9);
  assert.deepEqual(d.crossY.map(y => +(y - d.baseFront).toFixed(2)), [25.4, 300, 574.6]);
  assert.equal(d.deck, -100);
});

test('the gantry wheel axles stay over the 600 mm rails over the whole travel', () => {
  for (const t of [PRESET, OWNER]) {
    const d = M.dims(t);
    const wheelRear = 130 + 61, wheelFront = 130 - 61 - t.Y; // BEAM +- wheel axle offset (machine3d.js plate)
    assert.ok(wheelRear <= d.baseRear + 0.5 && wheelFront >= d.baseFront - 0.5, `${t.Y}: ${wheelFront}..${wheelRear} vs ${d.baseFront}..${d.baseRear}`);
  }
});

test('the generic router (machine3d.js) still builds through machines3d.js', () => {
  const m = buildFor('router', OWNER);
  assert.equal(m.dims.kind, 'router');
  assert.ok(m.root.children.length > 0);
});

test('setTool draws end mills and V-bits without throwing', () => {
  const m = M.build(PRESET);
  m.setTool({ dia: 3.175 });
  m.setTool({ kind: 'vee', dia: 12.7, angle: 60 });
  m.setTool(null);
});

test('each size draws its own published footprint, not the XL frame (build 38)', async () => {
  const M = await import('../js/models/shapeoko-4-xl.js');
  const IN = 25.4;
  const cases = [
    [{ X: 444.5, Y: 444.5, Z: 101.6 }, 'standard', 33 * IN, 24 * IN],
    [{ X: 865, Y: 456, Z: 95 }, 'xl', 50 * IN, 24 * IN],
    [{ X: 838.2, Y: 838.2, Z: 101.6 }, 'xxl', 50 * IN, 41 * IN],
  ];
  for (const [t, size, w, dep] of cases) {
    const d = M.dims(t);
    assert.equal(d.size, size);
    assert.ok(Math.abs(d.width - w) < 0.01 && Math.abs(d.depth - dep) < 0.01, `${size}: ${d.width} x ${d.depth}`);
    assert.ok(d.baseRear - d.baseFront > t.Y, `${size}: the base is deeper than the Y travel`);
  }
});
