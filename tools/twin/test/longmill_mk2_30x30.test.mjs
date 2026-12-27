// node --test tools/twin/test: the LongMill MK2 model (twin/js/models/longmill-mk2-30x30.js), built from
// Sienci's own CAD (longmill-mk2-30x30/parts.json + parts.bin, made by
// docs/machines/longmill-mk2-30x30/cad/build_parts.py), builds without a browser, meets the model
// contract (docs/machines/PROCESS.md), keeps the CAD's geometry at all three sizes, and moves the right
// parts with setTip.
//
// The pinned numbers are read off Sienci's STEP files (longmill-mk2-12x30.step, -30x30.step,
// -48x30.step, exported 2026-12-26; `build_parts.py <dir> --check` prints them). The model is built from
// the 30x30 file only; the 12x30 and 48x30 numbers check the rule that makes the other sizes.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { statSync } from 'node:fs';
import * as THREE from '../vendor/three.module.js';
import * as M from '../js/models/longmill-mk2-30x30.js';

const IN = 25.4;
const SIZES = {
  '12x30': { X: 810, Y: 355, Z: 120 },
  '30x30': { X: 810, Y: 855, Z: 120 },
  '48x30': { X: 1270, Y: 855, Z: 120 },
};
// From each size's STEP (End Foot union box, Y-rail, Y-motor NEMA 23 boxes, X-rail extrusion, MDF Example
// Base, Middle Foot count), relative to the feet so the files' different origins drop out.
const CAD = {
  '12x30': { width: 1129.7, depth: 590.0, yRail: 490.0, xRail: 990.0, midFeet: 2, mdf: [52 * IN, 24 * IN], mdfFront: 0, motorX: [17.5, 1032.2] },
  '30x30': { width: 1129.7, depth: 1090.0, yRail: 990.0, xRail: 990.0, midFeet: 4, mdf: [52 * IN, 48 * IN], mdfFront: 50, motorX: [17.5, 1032.2] },
  '48x30': { width: 1589.7, depth: 1090.0, yRail: 990.0, xRail: 1450.0, midFeet: 4, mdf: [70 * IN, 48 * IN], mdfFront: 50, motorX: [17.5, 1492.2] },
};
const near = (a, b, tol, what) => assert.ok(Math.abs(a - b) <= tol, `${what}: ${a} vs ${b} (+-${tol})`);
const parts = (m, name, group) => m.boxes.filter((b) => b.name === name && (!group || b.group === group));
const union = (bs) => ({
  lo: [0, 1, 2].map((a) => Math.min(...bs.map((b) => b.lo[a]))),
  hi: [0, 1, 2].map((a) => Math.max(...bs.map((b) => b.hi[a]))),
});
function worldBox(obj) {
  obj.updateMatrixWorld(true);
  return new THREE.Box3().setFromObject(obj);
}

test('exports the contract and carries Sienci\'s licence', () => {
  assert.equal(M.id, 'longmill-mk2-30x30');
  assert.equal(typeof M.dims, 'function');
  assert.equal(typeof M.build, 'function');
  assert.match(M.PARTS.licence, /CC BY-SA 4\.0 \(Sienci Labs\)/);
  assert.match(M.PARTS.source, /59335d21bb649cd2b941a693/);
});

test('build returns the machines3d shape with separate moving groups', () => {
  const m = M.build(SIZES['30x30']);
  for (const k of ['root', 'dims', 'setTip', 'setTool', 'workOffset']) assert.ok(k in m, k);
  assert.deepEqual(m.workOffset(), [0, 0, 0]); // a gantry: the bed is still
  for (const g of [m.gantry, m.carriage, m.slide, m.router]) assert.ok(g.isGroup);
  assert.ok(m.root.children.includes(m.gantry) && m.gantry.children.includes(m.carriage)
    && m.carriage.children.includes(m.slide) && m.slide.children.includes(m.router));
  // the parts sit in the group that moves them
  assert.equal(parts(m, 'Y-Gantry')[0].group, 'gantry');
  assert.equal(parts(m, 'X-rail (v10.1)')[0].group, 'gantry');
  assert.equal(parts(m, 'X-gantry')[0].group, 'carriage');
  assert.equal(parts(m, 'Z-gantry')[0].group, 'slide');
  assert.equal(parts(m, 'Router Mount Front (65mm)')[0].group, 'slide');
  assert.equal(parts(m, 'Makita RT0701')[0].group, 'router');
  assert.equal(parts(m, 'Y-rail (v7)').length, 2);
  assert.ok(parts(m, 'Y-rail (v7)').every((b) => b.group === 'base'));
});

for (const [size, T] of Object.entries(SIZES)) {
  test(`${size}: overall size and frame parts match Sienci's ${size} CAD`, () => {
    const c = CAD[size];
    const m = M.build(T);
    const d = m.dims;
    assert.deepEqual(d.travel, T);
    near(d.width, c.width, 0.05, 'feet outer to outer (X)');
    near(d.depth, c.depth, 0.05, 'feet front to back (Y)');
    const feet = union(parts(m, 'End Foot'));
    near(feet.hi[0] - feet.lo[0], c.width, 0.2, 'End Foot boxes, X');
    near(feet.hi[1] - feet.lo[1], c.depth, 0.2, 'End Foot boxes, Y');
    near(feet.lo[1], d.front, 0.2, 'dims.front is the front feet');
    for (const r of parts(m, 'Y-rail (v7)')) {
      near(r.hi[1] - r.lo[1], c.yRail, 0.2, 'Y rail length');
      near(r.lo[1] - feet.lo[1], 50, 0.2, 'Y rail starts behind the 50 mm front foot');
    }
    for (const s of parts(m, '1030mm ACME Lead Screw (T8, 4-start)', 'base')) near(s.hi[1] - s.lo[1], c.yRail + 40, 0.3, 'Y screw: 1030 / 530 mm');
    const xr = parts(m, 'X-rail (v10.1)')[0];
    near(xr.hi[0] - xr.lo[0], c.xRail, 0.2, 'X extrusion length');
    near(xr.lo[0] - feet.lo[0], 69.85, 0.2, 'X extrusion from the left feet');
    const motors = parts(m, 'NEMA 23', 'base').map((b) => b.lo[0] - feet.lo[0]).sort((a, b) => a - b);
    near(motors[0], c.motorX[0], 0.2, 'left Y motor');
    near(motors[1], c.motorX[1], 0.2, 'right Y motor');
    for (const b of parts(m, 'NEMA 23', 'base')) near(b.lo[1] - feet.hi[1], 501.37 - 530.4, 0.2, 'Y motors behind the back feet');
    const mid = parts(m, 'Middle Foot');
    assert.equal(mid.length, c.midFeet, 'middle feet');
    if (c.midFeet === 2) for (const b of mid) near((b.lo[1] + b.hi[1]) / 2, (feet.lo[1] + feet.hi[1]) / 2, 0.2, 'one middle foot per rail, centred');
    const sh = d.sheet;
    near(sh.x1 - sh.x0, c.mdf[0], 0.5, 'MDF width');
    near(sh.y1 - sh.y0, c.mdf[1], 0.5, 'MDF depth');
    near(sh.x1, feet.hi[0], 0.2, 'MDF flush with the right feet');
    near(feet.lo[1] - sh.y0, c.mdfFront, 0.2, 'MDF in front of the front feet');
    // the 48x30's X screw is the T12 (12 mm, 48" X-Rail Assembly); the others a T8
    const xs = parts(m, '1030mm ACME Lead Screw (T8, 4-start)', 'gantry')[0];
    near(xs.r, size === '48x30' ? 6 : 4, 1e-9, 'X screw radius');
    near(xs.hi[0] - xs.lo[0], c.xRail + 40, 0.3, 'X screw length');
  });
}

test('heights match Sienci\'s drawing and the CAD: Z motor top, XZ plate and X extrusion undersides', () => {
  const m = M.build(SIZES['30x30']);
  m.setTip([-405, -400, 0]);
  const deck = m.dims.deck;
  near(worldBox(m.carriage).max.z - deck, 16.72 * IN, 0.5, 'top of the Z motor, 16.72 in');
  near(parts(m, 'X-gantry')[0].lo[2] - deck, 4.49 * IN, 0.1, 'XZ plate underside, 4.49 in');
  near(parts(m, 'X-rail (v10.1)')[0].lo[2] - deck, 5.48 * IN, 0.2, 'X extrusion underside, 5.48 in');
  near(worldBox(m.root).min.z, m.dims.floor, 1, 'sits on the MDF sheet');
  near(deck, -120 - 0.75 * IN + 27, 1e-9, 'bed top (sim.bed.top_z_mm -112.05)');
});

test('the router sits on the tip: the mount clamp centred on it, the collet 27 mm up, Sienci\'s end mill gone', () => {
  const m = M.build(SIZES['30x30']);
  for (const p of [[0, 0, 0], [-810, -855, -120], [-123.4, -567.8, -45.6]]) {
    m.setTip(p);
    const clamp = new THREE.Box3();
    // the clamp halves are in the slide; their boxes are in the slide's frame, the tip is its origin
    for (const b of [...parts(m, 'Router Mount Front (65mm)'), ...parts(m, 'Router Mount Back (65mm)')]) clamp.union(new THREE.Box3(new THREE.Vector3(...b.lo), new THREE.Vector3(...b.hi)));
    near((clamp.min.x + clamp.max.x) / 2, 0, 0.05, 'clamp centred on the tool in X');
    const r = parts(m, 'Makita RT0701')[0];
    near(r.lo[2], 27, 0.05, 'the Makita\'s lowest point is its collet nut, 27 mm above the tip');
    const v = m.tip.getWorldPosition(new THREE.Vector3());
    near(v.x, p[0], 1e-6, 'x'); near(v.y, p[1], 1e-6, 'y'); near(v.z, p[2], 1e-6, 'z');
  }
});

test('setTip moves the gantry in Y, the carriage in X and the slide and router in Z, nothing else', () => {
  const m = M.build(SIZES['30x30']);
  // each group's own parts (its meshes, not the groups it carries)
  const own = (g) => {
    g.updateMatrixWorld(true);
    const b = new THREE.Box3();
    for (const o of g.children) if (o.isMesh) b.union(new THREE.Box3().setFromObject(o));
    return b;
  };
  const boxes = () => Object.fromEntries(['gantry', 'carriage', 'slide', 'router'].map((k) => [k, own(m[k])]));
  const baseBox = () => {
    const b = new THREE.Box3();
    for (const o of m.root.children) if (o !== m.gantry) b.union(worldBox(o));
    return b;
  };
  m.setTip([-100, -200, -10]);
  const a = boxes(), base0 = baseBox();
  m.setTip([-600, -700, -100]);
  const b = boxes(), base1 = baseBox();
  const delta = (k) => b[k].min.clone().sub(a[k].min);
  assert.deepEqual(delta('gantry').toArray().map((x) => Math.round(x * 1e6) / 1e6 || 0), [0, -500, 0], 'gantry: Y only');
  assert.deepEqual(delta('carriage').toArray().map((x) => Math.round(x * 1e6) / 1e6 || 0), [-500, -500, 0], 'carriage: X and Y');
  assert.deepEqual(delta('slide').toArray().map((x) => Math.round(x * 1e6) / 1e6 || 0), [-500, -500, -90], 'slide: X, Y, Z');
  assert.deepEqual(delta('router').toArray().map((x) => Math.round(x * 1e6) / 1e6 || 0), [-500, -500, -90], 'router: X, Y, Z');
  assert.ok(base0.equals(base1), 'the frame does not move');
});

test('the travel the preset gives fits the machine: no hard stop is reached in X, Y or Z', () => {
  for (const T of Object.values(SIZES)) {
    const m = M.build(T);
    const ypl = parts(m, 'Y-Gantry');
    const left = Math.min(...ypl.map((b) => b.hi[0])), right = Math.max(...ypl.map((b) => b.lo[0]));
    const plate = parts(m, 'X-gantry')[0]; // carriage frame: x relative to the tool
    // X: the XZ plate stays between the Y plates at both ends of travel (Sienci's cutting area is 820 mm, $130 is 810)
    near(left - (0 - T.X + plate.lo[0]), -5, 0.3, `${T.X}: X plate to the left Y plate at X = -travel`);
    assert.ok(0 + plate.hi[0] <= right + 1e-6 && right - plate.hi[0] >= 4.5, `${T.X}: X plate inside the right Y plate at X = 0`);
    // Y: the gantry's wheels stay between the end feet (Sienci's cutting area is 868 mm, $131 855: about 6 mm each end)
    const feet = union(parts(m, 'End Foot'));
    const wheels = union(parts(m, 'Custom V-Wheel', 'gantry'));
    const frontFootInner = feet.lo[1] + 50, backFootInner = feet.hi[1] - 50;
    const front = wheels.lo[1] - T.Y - frontFootInner, back = backFootInner - wheels.hi[1];
    assert.ok(front > 5 && front < 7, `${T.Y}: front margin ${front}`);
    assert.ok(back > 5 && back < 7, `${T.Y}: back margin ${back}`);
    // Z: the Z nut stays between the screw's lower end and the locking nut under the top bearing
    const nut = parts(m, '8mm ACME Anti-Backlash Nut Block', 'slide')[0];
    const screw = parts(m, 'Z lead screw (200 mm, T8)')[0];
    const lock = parts(m, 'T8 Locking Nut', 'carriage')[0];
    // slide frame: z above the tip; carriage frame: world z (Z = 0 at the top of travel)
    const nutHiAtTop = nut.hi[2] + 0, nutLoAtBottom = nut.lo[2] - T.Z;
    // the CAD leaves the nut 122.5 mm of free travel (its screw heads 8 mm above the block to the locking
    // nut, the block's bottom to the screw end): $132's 120 sits in the middle, 1.25 mm short of each end
    near(lock.lo[2] - nutHiAtTop, 8 + 1.25, 0.05, 'Z = 0: nut block to the locking nut');
    near(nutLoAtBottom - screw.lo[2], 1.25, 0.05, 'Z = -travel: nut block to the screw end');
  }
});

test('the tool follows setTool and the model stays small', () => {
  const m = M.build(SIZES['30x30']);
  m.setTool({ dia: 3.175 });
  m.setTool({ kind: 'vee', dia: 12.7, angle: 60 });
  let verts = 0, meshes = 0;
  m.root.traverse((o) => { if (o.isMesh) { verts += o.geometry.attributes.position.count; meshes++; } });
  assert.ok(verts < 200000, `${verts} vertices`);
  assert.ok(meshes < 80, `${meshes} draw calls`);
  const bytes = statSync(new URL('../js/models/longmill-mk2-30x30/parts.bin', import.meta.url)).size
    + statSync(new URL('../js/models/longmill-mk2-30x30/parts.json', import.meta.url)).size;
  assert.ok(bytes < 2 * 1024 * 1024, `${bytes} bytes of assets`);
});
