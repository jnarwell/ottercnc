// node --test tools/twin/test: the Shapeoko 3 model (twin/js/models/shapeoko-3.js) builds for all three
// sizes, meets the model contract (docs/machines/PROCESS.md) and carries Carbide's published numbers
// (docs/machines/shapeoko-3/SOURCES.md); the Shapeoko 4 XL still draws the same after the shared parts
// moved to shapeoko-parts.js.
import { test } from 'node:test';
import assert from 'node:assert/strict';

globalThis.document ??= {
  createElement: () => ({
    width: 0, height: 0,
    getContext: () => ({ createLinearGradient: () => ({ addColorStop() {} }), fillRect() {}, fillStyle: '' }),
  }),
};

const THREE = await import('../vendor/three.module.js');
const M = await import('../js/models/shapeoko-3.js');
const S4 = await import('../js/models/shapeoko-4-xl.js');
const { buildFor, registerModel } = await import('../js/machines3d.js');

const IN = 25.4;
// Carbide's travel table (community topic 27681 post 11), Z-Plus
const SIZES = {
  standard: { X: 420, Y: 430, Z: 95 },
  xl: { X: 830, Y: 430, Z: 95 },
  xxl: { X: 830, Y: 850, Z: 95 },
};
// footprint width: Standard guide 28.5 in, XL guide 44.8 in, XXL drawing 1137.73 mm; depth: the Y rail
// (600 mm, or 40 in on the XXL) plus two 10 ga endplates
const WIDTH = { standard: 28.5 * IN, xl: 44.8 * IN, xxl: 1137.73 };
const DEPTH = { standard: 606.84, xl: 606.84, xxl: 1022.84 };

function worldBox(obj) {
  obj.updateMatrixWorld(true);
  return new THREE.Box3().setFromObject(obj);
}
function meshBox(group, name) {
  const b = new THREE.Box3();
  group.updateMatrixWorld(true);
  group.traverse(o => { if (o.isMesh && (!name || o.name === name)) b.expandByObject(o); });
  return b;
}

test('contract: id, dims(travel) and build(travel) with the moving groups', () => {
  assert.equal(M.id, 'shapeoko-3');
  const m = M.build(SIZES.standard);
  for (const k of ['root', 'dims', 'setTip', 'setTool', 'workOffset']) assert.ok(k in m, k);
  for (const g of ['gantry', 'carriage', 'slide', 'router']) assert.ok(m[g].isGroup, g);
  assert.deepEqual(m.workOffset(), [0, 0, 0]);
  assert.equal(m.dims.kind, 'router');
  assert.deepEqual(m.dims.travel, SIZES.standard);
  assert.ok(m.gantry.parent === m.root && m.carriage.parent === m.gantry && m.slide.parent === m.carriage);
});

test('the size follows the travel', () => {
  for (const [size, t] of Object.entries(SIZES)) assert.equal(M.dims(t).size, size);
  assert.equal(M.dims({}).size, 'standard');
  assert.equal(M.dims({ X: 838.2, Y: 444.5, Z: 76 }).size, 'xl'); // published XL cutting area 33 x 17.5 in
});

test('setTip puts the tool tip at the commanded machine point on every size', () => {
  for (const t of Object.values(SIZES)) {
    const m = M.build(t);
    for (const p of [[0, 0, 0], [-t.X, -t.Y, -t.Z], [-t.X / 3, -t.Y / 2, -50]]) {
      m.setTip(p);
      m.root.updateMatrixWorld(true);
      const tip = new THREE.Vector3().setFromMatrixPosition(m.router.matrixWorld);
      assert.ok(tip.distanceTo(new THREE.Vector3(...p)) < 1e-6, `${JSON.stringify(t)} ${p} -> ${tip.toArray()}`);
    }
  }
});

test("frame: Carbide's footprint width, the rails' depth and the published 17.5 in height", () => {
  for (const [size, t] of Object.entries(SIZES)) {
    const m = M.build(t);
    m.setTip([0, 0, 0]);
    const d = m.dims;
    assert.ok(Math.abs(d.width - WIDTH[size]) < 1e-9 && Math.abs(d.depth - DEPTH[size]) < 0.01, size);
    const frame = meshBox(m.base); // base without the controller box, which hangs off the left rail
    const ends = worldBox(m.root);
    assert.ok(Math.abs(ends.max.z - ends.min.z - 17.5 * IN) < 0.5, `${size} height ${ends.max.z - ends.min.z}`);
    assert.ok(frame.max.x - (d.cx + d.width / 2) < 3, `${size} right edge ${frame.max.x}`);
    assert.ok(Math.abs(ends.max.y - ends.min.y - d.depth) < 6, `${size} depth ${ends.max.y - ends.min.y}`);
  }
});

test('the gantry plates stay between the endplates over the whole travel (travel table vs S3001 plate)', () => {
  for (const t of Object.values(SIZES)) {
    const d = M.dims(t);
    const m = M.build(t);
    for (const y of [0, -t.Y]) {
      m.setTip([-t.X / 2, y, 0]);
      m.root.updateMatrixWorld(true);
      const g = new THREE.Box3(); // the gantry's own parts: plates, wheels, motors (not the carriage)
      for (const o of m.gantry.children) if (o.isMesh) g.expandByObject(o);
      assert.ok(g.min.y >= d.baseFront - 0.5 && g.max.y <= d.baseRear + 0.5, `${t.Y} at ${y}: ${g.min.y}..${g.max.y} vs ${d.baseFront}..${d.baseRear}`);
    }
  }
});

test('the Z-Plus carriage stays on the X rail over the whole X travel', () => {
  for (const t of Object.values(SIZES)) {
    const m = M.build(t);
    const d = m.dims;
    for (const x of [0, -t.X]) {
      m.setTip([x, -t.Y / 2, 0]);
      const c = meshBox(m.carriage);
      assert.ok(c.min.x >= d.cx - d.railX / 2 - 1 && c.max.x <= d.cx + d.railX / 2 + 1, `${t.X} at ${x}: ${c.min.x}..${c.max.x}`);
    }
  }
});

test('the bed sits below the tool reach and the lowest Y-plate wheels clear it', () => {
  for (const t of Object.values(SIZES)) {
    const m = M.build(t);
    m.setTip([0, 0, 0]);
    const g = meshBox(m.gantry);
    assert.ok(g.min.z > m.dims.deck, `wheels ${g.min.z} vs deck ${m.dims.deck}`);
    assert.ok(m.dims.deck > -t.Z - 100 && m.dims.deck < 0);
    assert.ok(m.dims.floor < m.dims.foot);
  }
});

test('drag chains on the XL and XXL only (wiki B.O.M.)', () => {
  assert.equal(M.dims(SIZES.standard).chains, false);
  assert.equal(M.dims(SIZES.xl).chains, true);
  assert.equal(M.dims(SIZES.xxl).chains, true);
});

test('machines3d.js draws the registered model for preset shapeoko-3 and its size options', () => {
  registerModel(M);
  const m = buildFor('router', SIZES.xxl, { model3d: 'shapeoko-3', preset: 'shapeoko-3-xxl' });
  assert.equal(m.dims.model, 'shapeoko-3');
  assert.equal(m.dims.size, 'xxl');
});

test('setTool draws end mills and V-bits without throwing', () => {
  const m = M.build(SIZES.xl);
  m.setTool({ dia: 3.175 });
  m.setTool({ kind: 'vee', dia: 12.7, angle: 60 });
  m.setTool(null);
});

test('the Shapeoko 4 XL draws the same geometry after the shared parts moved out', () => {
  // pinned before the refactor (commit 4dc9e5f): vertex count, mesh count and world box at home
  const m = S4.build({ X: 838.2, Y: 444.5, Z: 101.6 });
  m.setTip([0, 0, 0]);
  let verts = 0, meshes = 0;
  m.root.traverse(o => { if (o.isMesh) { meshes++; verts += o.geometry.attributes.position.count; } });
  const b = worldBox(m.root);
  assert.equal(verts, 59389);
  assert.equal(meshes, 586);
  assert.deepEqual(b.min.toArray().map(v => +v.toFixed(2)), [-1054.1, -400.05, -168]);
  assert.deepEqual(b.max.toArray().map(v => +v.toFixed(2)), [217.75, 239.5, 314.6]);
  // and where every vertex sits, at home and at a moved pose (weighted world sums; the 4dc9e5f file
  // gives the same two numbers), so a part moved inside the box is caught too
  const sum = (pose) => {
    m.setTip(pose); m.root.updateMatrixWorld(true);
    const v = new THREE.Vector3(); let s = 0;
    m.root.traverse(o => {
      if (!o.isMesh) return;
      const p = o.geometry.attributes.position;
      for (let i = 0; i < p.count; i++) { v.fromBufferAttribute(p, i).applyMatrix4(o.matrixWorld); s += v.x + 2 * v.y + 3 * v.z; }
    });
    return s;
  };
  assert.ok(Math.abs(sum([0, 0, 0]) - -7619435.7) < 1, 'home');
  assert.ok(Math.abs(sum([-400, -200, -50]) - -30857592.6) < 1, 'moved');
});
