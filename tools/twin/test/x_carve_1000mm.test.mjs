// node --test tools/twin/test: the original (belt) X-Carve model meets the model contract
// (docs/machines/PROCESS.md): id, dims(travel), build(travel) returning root, dims, setTip, setTool
// and workOffset; moving parts are separate groups that follow setTip; each rail size matches
// Inventables' published footprint (750 x 500, 1000 x 750, 1250 x 1000 x 350 mm, side board included).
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
const M = await import('../js/models/x-carve-1000mm.js');

const SIZES = { 500: { X: 250, Y: 250, Z: 65 }, 750: { X: 500, Y: 500, Z: 65 }, 1000: { X: 750, Y: 750, Z: 65 } };
const FOOT = { 500: [750, 500, 350], 750: [1000, 750, 350], 1000: [1250, 1000, 350] };

function bbox(obj) {
  obj.updateMatrixWorld(true);
  return new THREE.Box3().setFromObject(obj);
}

test('contract: id, dims, build shape', () => {
  assert.equal(M.id, 'x-carve-1000mm');
  const m = M.build(SIZES[1000]);
  for (const k of ['root', 'dims', 'setTip', 'setTool', 'workOffset']) assert.ok(k in m, k);
  assert.ok(m.root.isObject3D);
  assert.deepEqual(m.workOffset(), [0, 0, 0]); // a gantry: the bed stays still
  assert.equal(m.dims.kind, 'router');
  assert.deepEqual(m.dims.travel, SIZES[1000]);
  assert.ok(Number.isFinite(m.dims.deck) && Number.isFinite(m.dims.front) && Number.isFinite(m.dims.depth));
  assert.ok(m.dims.frame && m.dims.frame.r > 0 && m.dims.frame.c.length === 3);
});

for (const rails of [500, 750, 1000]) {
  test(`${rails} mm rails: footprint matches Inventables' ${FOOT[rails].join(' x ')} mm`, () => {
    const m = M.build(SIZES[rails]);
    m.setTip([-SIZES[rails].X / 2, -SIZES[rails].Y / 2, 0]); // Z at the top: the router's cap is the highest point
    assert.equal(m.dims.rails, rails);
    assert.equal(m.dims.width, FOOT[rails][0]);
    assert.equal(m.dims.depth, FOOT[rails][1]);
    const size = bbox(m.root).getSize(new THREE.Vector3());
    // the Y motors stand 54 mm past the right plate and the left one past the rail into the side board
    assert.ok(size.x > FOOT[rails][0] && size.x < FOOT[rails][0] + 70, `width ${size.x}`);
    assert.ok(Math.abs(size.y - FOOT[rails][1]) < 10, `depth ${size.y}`);
    assert.ok(Math.abs(size.z - FOOT[rails][2]) < 15, `height ${size.z}`);
  });
}

test('setTip drives gantry (Y), carriage (X) and Z slide; the tool tip is at the commanded point', () => {
  const m = M.build(SIZES[1000]);
  for (const p of [[0, 0, 0], [-750, -750, -65], [-300.5, -512.25, -42]]) {
    m.setTip(p);
    assert.equal(m.gantry.position.y, p[1]);
    assert.equal(m.carriage.position.x, p[0]);
    assert.equal(m.slide.position.z, p[2]);
    m.root.updateMatrixWorld(true);
    const tip = new THREE.Vector3().setFromMatrixPosition(m.spindle.matrixWorld);
    assert.ok(tip.distanceTo(new THREE.Vector3(...p)) < 1e-6, `tip ${tip.toArray()} vs ${p}`);
  }
});

test('the travel stays inside the frame and over the waste board; the tip reaches the board', () => {
  for (const rails of [500, 750, 1000]) {
    const d = M.dims(SIZES[rails]);
    assert.ok(d.xl + 30 < -d.travel.X && d.xr - 30 > 0, 'X over the board');
    assert.ok(d.front + 1 < -d.travel.Y && d.back - 1 > 0, 'Y over the board');
    assert.ok(-100 < d.deck && d.deck < -d.travel.Z, `deck ${d.deck}: below the 65 mm work area, within the firmware's 100 mm $132`);
  }
});

test('the gantry stays on its rails at both ends of Y travel', () => {
  const m = M.build(SIZES[1000]);
  for (const y of [0, -750]) {
    m.setTip([-375, y, 0]);
    const plates = bbox(m.gantry);
    assert.ok(plates.min.y > m.dims.front - 1 && plates.max.y < m.dims.back + 1, `gantry ${plates.min.y}..${plates.max.y}`);
  }
});

test('moving parts are separate groups; setTool changes the cutter', () => {
  const m = M.build(SIZES[500]);
  const names = new Set();
  m.root.traverse(o => o.isGroup && o.name && names.add(o.name));
  for (const n of ['Gantry (Y)', 'X carriage', 'Z slide', 'DeWalt 611 router']) assert.ok(names.has(n), n);
  assert.ok(m.gantry.children.includes(m.carriage) && m.carriage.children.includes(m.slide));
  m.setTool({ kind: 'vee', dia: 12.7, angle: 60 });
  m.setTool({ dia: 3.175 });
  m.setTool(null);
});

test('small enough: under 40k triangles', () => {
  const m = M.build(SIZES[1000]);
  let tris = 0;
  m.root.traverse(o => {
    if (o.isMesh) tris += (o.geometry.index ? o.geometry.index.count : o.geometry.attributes.position.count) / 3;
  });
  assert.ok(tris < 40000, `${tris} triangles`);
});
