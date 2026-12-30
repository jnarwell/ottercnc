// node --test tools/twin/test: the Nomad 3 model builds, meets the model contract in
// docs/machines/PROCESS.md, moves its table in Y (workOffset = (0, -Y, 0)) and the spindle in X and
// Z, and keeps Carbide 3D's published sizes (docs/machines/nomad-3/SOURCES.md).
import { test } from 'node:test';
import assert from 'node:assert/strict';

// the model paints its bamboo, labels and lettering on canvases: a minimal stand-in so it builds under node
globalThis.document ??= {
  createElement: () => ({
    width: 0, height: 0,
    getContext: () => new Proxy({}, { get: (t, k) => (k in t ? t[k] : () => ({ addColorStop() {} })), set: (t, k, v) => { t[k] = v; return true; } }),
  }),
};

const THREE = await import('../vendor/three.module.js');
const M = await import('../js/models/nomad-3.js');
const ASM = await import('../qa/assembly.mjs');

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

test('the drawn cutter end sits at the commanded tip, for an end mill and a V-bit (spindle and Z body changes must not move it)', () => {
  // pinned before the critic round 1 rework: the lowest drawn point of the spindle group is the
  // cutter's end, on the commanded point, and the cutter is centred on it; the simulator and the
  // planner use this tip
  const m = M.build(T);
  for (const [tool, below] of [[{ kind: 'flat', dia: 3.175 }, 1e-6], [{ kind: 'vee', dia: 6, angle: 60 }, 1e-6], [null, 1e-6]]) {
    m.setTool(tool);
    for (const p of [[0, 0, 0], [-T.X, -T.Y, -T.Z], [-50.5, -120.25, -31]]) {
      m.setTip(p);
      m.root.updateMatrixWorld(true);
      const b = new THREE.Box3();
      m.spindle.traverse(o => { if (o.isMesh) b.expandByObject(o); });
      const want = [p[0], 0, p[2]];   // the table moves in Y, so the tool stays at world y = 0
      assert.ok(Math.abs(b.min.z - want[2]) <= below, `${tool && tool.kind} ${p}: lowest point ${b.min.z} vs ${want[2]}`);
      const t = new THREE.Box3();
      m.spindle.children.filter(o => o.isGroup).forEach(g => g.traverse(o => { if (o.isMesh) t.expandByObject(o); }));
      const c = t.getCenter(new THREE.Vector3());
      assert.ok(Math.abs(c.x - want[0]) < 1e-3 && Math.abs(c.y - want[1]) < 1e-3, `${tool && tool.kind} ${p}: cutter centre ${c.toArray()}`);
      assert.ok(Math.abs(t.min.z - b.min.z) < 1e-6, `${tool && tool.kind} ${p}: the cutter is the lowest part`);
    }
  }
});

// Parts that are meant to touch or enclose each other: the bearing blocks ride on the rods, the nut
// block on the X screw, the chain's ends are fixed to the right post's end block and the carriage, the Y carriage on its rods.
const MEANT = [['X bearing block', 'X rod'], ['X bearing flange', 'X rod'], ['X nut block', 'X lead screw'], ['X nut block', 'X screw thread'],
  ['X chain carriage end', 'X chain upper run'], ['X chain lower run', 'X chain fixed end'],
  ['Y nut block', 'Y lead screw'], ['Z nut block', 'Z lead screw'],   // (2026-12-29: the Y and Z drives are drawn now)
  ['Y carriage block', 'Y rod'],   // the Y carriage rides both rods (i-007-036)
  ['Y bearing collar', 'Y rod'],   // its collars ride the rods (critic round 7 item 4)
  ['spindle motor cable', 'spindle motor cable rise']];   // one cable: the U on the slide runs on into the rise (round 6 item 4)
const meant = (a, b) => MEANT.some(([p, q]) => (a === p && b === q) || (a === q && b === p));
// parts whose box is much larger than the part (a bent sheet, a panel with openings, a half-ring)
const SHEETS = new Set(['door', 'side panel', 'window plate', 'X chain bend', 'deck', 'right upright cable']);   // deck: slotted; cable: a bent tube
function trisMeet(mesh, box) {
  // does any triangle of `mesh` (world) cut into `box`, shrunk by 0.05 mm so touching is allowed
  const b = box.clone().expandByScalar(-0.05), g = mesh.geometry, pos = g.attributes.position, idx = g.index;
  const tri = new THREE.Triangle(), v = [new THREE.Vector3(), new THREE.Vector3(), new THREE.Vector3()];
  const n = idx ? idx.count : pos.count;
  for (let i = 0; i < n; i += 3) {
    for (let k = 0; k < 3; k++) v[k].fromBufferAttribute(pos, idx ? idx.getX(i + k) : i + k).applyMatrix4(mesh.matrixWorld);
    tri.set(v[0], v[1], v[2]);
    if (b.intersectsTriangle(tri)) return true;
  }
  return false;
}

test('no moving part passes through a fixed part, or another moving group, over the whole travel', () => {
  // Box3 per mesh on an unbatched build (batching only merges meshes; the batched build has the same
  // bounds, checked below). Both ends and the middle of each axis: 27 poses. The cutter is let into the
  // wasteboard only at the bottom of Z, where the simulator puts the bed 10 mm above it (layout.py).
  const m = M.build(T, { noBatch: true });
  const meshesOf = g => { const out = []; g.traverse(o => { if (o.isMesh) out.push(o); }); return out; };
  const fixed = [...meshesOf(m.parts.base), ...meshesOf(m.parts.enclosure)];
  const direct = g => g.children.filter(o => o.isMesh);
  const moving = { table: meshesOf(m.table), carriage: direct(m.carriage), slide: direct(m.slide), spindle: meshesOf(m.spindle), chain: meshesOf(m.chain) };
  const pairs = [];
  for (const [k, list] of Object.entries(moving)) pairs.push([k, list, 'fixed', fixed]);
  for (const a of ['carriage', 'slide', 'spindle', 'chain']) pairs.push(['table', moving.table, a, moving[a]]);
  for (const a of ['carriage', 'slide', 'spindle']) pairs.push(['chain', moving.chain, a, moving[a]]);
  pairs.push(['slide', moving.slide, 'carriage', moving.carriage], ['spindle', moving.spindle, 'carriage', moving.carriage]);
  const hits = [];
  const ax = [[0, -T.X / 2, -T.X], [0, -T.Y / 2, -T.Y], [0, -T.Z / 2, -T.Z]];
  for (const x of ax[0]) for (const y of ax[1]) for (const z of ax[2]) {
    m.setTip([x, y, z]);
    m.root.updateMatrixWorld(true);
    const box = new Map();
    const bx = o => { if (!box.has(o)) box.set(o, new THREE.Box3().setFromObject(o)); return box.get(o); };
    for (const [ga, A, gb, B] of pairs) for (const a of A) for (const b of B) {
      if (meant(a.name, b.name)) continue;
      if (z === -T.Z && [a.name, b.name].sort().join() === 'tool,wasteboard') continue;
      const p = bx(a), q = bx(b);
      const o = Math.min(p.max.x, q.max.x) - Math.max(p.min.x, q.min.x), oy = Math.min(p.max.y, q.max.y) - Math.max(p.min.y, q.min.y),
        oz = Math.min(p.max.z, q.max.z) - Math.max(p.min.z, q.min.z);
      if (!(o > 0.05 && oy > 0.05 && oz > 0.05)) continue;
      // boxes meet: a thin bent or cut-through sheet is looked at closer, its triangles against the other box
      if (SHEETS.has(a.name) && !trisMeet(a, q)) continue;
      if (SHEETS.has(b.name) && !trisMeet(b, p)) continue;
      // boxes meet: judge the real surfaces (a round can's box corner is not the can; 2026-12-29, release
      // session), with the assembly checker's triangle depth, the same measure it reports interference by
      a.__box = p; b.__box = q; a.__pose = b.__pose = `${x},${y},${z}`;
      if (ASM.overlapDepth(a, b) <= ASM.OVERLAP) continue;
      hits.push(`${[x, y, z].map(v => +v.toFixed(1))}: ${ga} '${a.name}' x ${gb} '${b.name}' (${o.toFixed(1)}, ${oy.toFixed(1)}, ${oz.toFixed(1)} mm)`);
    }
  }
  assert.deepEqual([...new Set(hits)].slice(0, 12), []);
  // the batched build draws the same thing
  const b = M.build(T);
  for (const g of ['base', 'table', 'carriage', 'slide', 'spindle', 'enclosure']) {
    m.setTip([-60, -70, -20]); b.setTip([-60, -70, -20]); m.root.updateMatrixWorld(true); b.root.updateMatrixWorld(true);
    const p = new THREE.Box3().setFromObject(m.parts[g]), q = new THREE.Box3().setFromObject(b.parts[g]);
    assert.ok(p.min.distanceTo(q.min) < 0.01 && p.max.distanceTo(q.max) < 0.01, `${g}: batched bounds differ (merged geometry is Float32)`);
  }
});

test('the X stepper sits inside the right upright, and the Z body clears the wasteboard over the Z travel', () => {
  const m = M.build(T, { noBatch: true });
  m.root.updateMatrixWorld(true);
  const one = (g, n) => { let f = null; g.traverse(o => { if (o.isMesh && o.name === n) f = f || o; }); assert.ok(f, n); return new THREE.Box3().setFromObject(f); };
  const motor = one(m.parts.base, 'X stepper');
  const ups = []; m.parts.base.traverse(o => { if (o.isMesh && o.name === 'upright') ups.push(new THREE.Box3().setFromObject(o)); });
  const right = ups.sort((a, b) => b.min.x - a.min.x)[0];
  assert.ok(motor.max.x <= right.min.x, `X stepper ends at ${motor.max.x}, the right upright starts at ${right.min.x}`);
  const d = m.dims;
  assert.ok(motor.max.x < d.cx + d.width / 2 - 15, 'X stepper inside the right panel');
  // the lowest non-cutter part of the Z body stays above the wasteboard at the bottom of Z, and the
  // cutter's tip is above it at the top of Z
  for (const z of [0, -T.Z / 2, -T.Z]) {
    m.setTip([-T.X / 2, -T.Y / 2, z]);
    m.root.updateMatrixWorld(true);
    const body = new THREE.Box3(), housing = one(m.slide, 'spindle housing');
    m.slide.traverse(o => { if (o.isMesh && o.name !== 'tool') body.expandByObject(o); });
    assert.ok(body.min.z > d.deck + 15, `Z ${z}: Z body bottom ${body.min.z.toFixed(1)}, wasteboard top ${d.deck}`);
    // the housing sits above the nose, nut and a 30 mm stick-out (i-016-056), not down by the table
    assert.ok(housing.min.z > d.deck + 40, `Z ${z}: spindle housing bottom ${housing.min.z.toFixed(1)}, wasteboard top ${d.deck}`);
  }
  m.setTip([-T.X / 2, -T.Y / 2, 0]);
  assert.ok(m.toolWorld()[2] > d.deck + 60, 'the tip is well above the wasteboard at the top of Z');
});
