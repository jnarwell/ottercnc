// The assembly check (twin/qa/assembly.mjs) on shapes with a known answer, and on a real model with
// one collision and one floating part put in by hand: both must be caught.
import { test } from 'node:test';
import assert from 'node:assert/strict';
const A = await import('../qa/assembly.mjs');
const THREE = await import('../vendor/three.module.js');

function mesh(geo, x, y, z, rx = 0) {
  const o = new THREE.Mesh(geo, new THREE.MeshBasicMaterial());
  o.position.set(x, y, z); o.rotation.x = rx; o.updateMatrixWorld(true);
  o.__pose = Math.random(); o.__box = new THREE.Box3().setFromObject(o);
  return o;
}
const box = (w, d, h, x, y, z) => mesh(new THREE.BoxGeometry(w, d, h), x, y, z);

test('two blocks resting face to face touch and do not overlap', () => {
  const a = box(10, 10, 10, 0, 0, 0), b = box(10, 10, 10, 0, 0, 10);
  assert.equal(A.touches(a, b), true);
  assert.ok(A.overlapDepth(a, b) <= A.OVERLAP);
});
test('blocks 1 mm apart neither touch nor overlap; 0.1 mm apart touch', () => {
  assert.equal(A.touches(box(10, 10, 10, 0, 0, 0), box(10, 10, 10, 0, 0, 11)), false);
  assert.equal(A.touches(box(10, 10, 10, 0, 0, 0), box(10, 10, 10, 0, 0, 10.1)), true);
});
test('blocks sunk 2 mm into each other overlap by 2 mm', () => {
  assert.ok(Math.abs(A.overlapDepth(box(10, 10, 10, 0, 0, 0), box(10, 10, 10, 3, 0, 8)) - 2) < 1e-6);
});
test('a rod through a 3 mm plate overlaps by the plate thickness', () => {
  const rod = mesh(new THREE.CylinderGeometry(4, 4, 50, 24), 0, 0, 0, Math.PI / 2), plate = box(40, 40, 3, 0, 0, 0);
  assert.ok(Math.abs(A.overlapDepth(rod, plate) - 3) < 1e-6, String(A.overlapDepth(rod, plate)));
});
test('an 8 mm rod through a 20 mm plate overlaps by 8 mm, the smaller side (the two crossing rings are one place)', () => {
  const rod = mesh(new THREE.CylinderGeometry(4, 4, 80, 24), 0, 0, 0, Math.PI / 2), plate = box(60, 60, 20, 0, 0, 0);
  assert.ok(Math.abs(A.overlapDepth(rod, plate) - 8) < 1e-6, String(A.overlapDepth(rod, plate)));
});
test('a ball sunk 2 mm into a face overlaps by 2 mm, coarse or fine (the fine one takes the gridded path)', () => {
  for (const [w, h] of [[16, 12], [160, 120]]) {
    const ball = mesh(new THREE.SphereGeometry(10, w, h), 0, 0, 18), slab = box(60, 60, 20, 0, 0, 0);
    const d = A.overlapDepth(ball, slab);
    assert.ok(Math.abs(d - 2) < 0.15, `${w}x${h}: ${d}`);
  }
});
test('two parts that meet at two places far apart give the depth of the deeper place, not the span', () => {
  // one mesh holding two 10 mm blocks, the second 300 mm along X, 100 along Y and 40 up (as a CAD
  // model's merged base), against a bar that sinks 1 mm into the top of the first and 3 mm into the second
  const g = new THREE.BoxGeometry(10, 10, 10).toNonIndexed(), g2 = g.clone().translate(300, 100, 40);
  const pos = [...g.attributes.position.array, ...g2.attributes.position.array];
  const two = new THREE.BufferGeometry(); two.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
  const base = mesh(two, 0, 0, 0);
  const a = new THREE.Vector3(0, 0, 5 - 1 + 2), b = new THREE.Vector3(300, 100, 45 - 3 + 2);   // bar 4 mm thick: centre 2 below the top face
  const bar = new THREE.Mesh(new THREE.BoxGeometry(a.distanceTo(b) + 20, 4, 4), new THREE.MeshBasicMaterial());
  bar.position.copy(a.clone().add(b).multiplyScalar(0.5));
  bar.quaternion.setFromUnitVectors(new THREE.Vector3(1, 0, 0), b.clone().sub(a).normalize());
  bar.updateMatrixWorld(true); bar.__pose = 1; bar.__box = new THREE.Box3().setFromObject(bar);
  const d = A.overlapDepth(base, bar);
  assert.ok(d > 2 && d < 4.5, String(d));
});
test('a block wholly inside another is found (no faces cross)', () => {
  assert.ok(Math.abs(A.overlapDepth(box(2, 2, 2, 0, 0, 0), box(10, 10, 10, 0, 0, 0)) - 2) < 1e-6);
});
test('a wheel standing on a rail touches it', () => {
  const wheel = mesh(new THREE.CylinderGeometry(12, 12, 6, 32), 0, 0, 12), rail = box(100, 10, 10, 0, 0, -5);
  assert.equal(A.touches(wheel, rail), true);
  assert.ok(A.overlapDepth(wheel, rail) <= A.OVERLAP);
});

// a V-wheel as the gantry plates carry it: axle along X, rolling along Y; centre z, 1 mm into the lip
function wheel(x, y, z) {
  const o = new THREE.Mesh(new THREE.CylinderGeometry(12, 12, 10, 32), new THREE.MeshBasicMaterial());
  o.position.set(x, y, z); o.rotation.z = Math.PI / 2; o.updateMatrixWorld(true);
  o.__pose = Math.random(); o.__box = new THREE.Box3().setFromObject(o); o.name = 'wheel';
  return o;
}
test('a carriage on wheels over its rail only is free to lift; wheels under the rail too hold it both ways', () => {
  // a 5 mm lip 100 tall standing along Y (a rail's outer wall); wheels sunk 1 mm into its top and bottom edges
  const lip = box(5, 600, 100, 0, 0, 50);
  const over = [wheel(0, -50, 111), wheel(0, 50, 111)], under = [wheel(0, -50, -11), wheel(0, 50, -11)];
  const top = A.holdsBothWays('Y', over, [lip]);
  assert.ok(top.some(s => s.includes('free to lift')), top.join('; '));
  assert.ok(top.some(s => s.includes('one way only along z')), top.join('; '));
  assert.deepEqual(A.holdsBothWays('Y', [...over, ...under], [lip]), []);
});
test('a bearing block around its rail holds both ways without probing', () => {
  const rod = mesh(new THREE.CylinderGeometry(8, 8, 600, 24), 0, 0, 0); // along Y
  assert.deepEqual(A.holdsBothWays('Y', [box(30, 40, 30, 0, 0, 0)], [rod]), []);
});

test('on a real model, a block put in the gantry path and a block in mid air are both caught', async () => {
  const M = await import('../js/models/shapeoko-3.js');
  const T = { X: 420, Y: 430, Z: 95 };
  const clean = A.checkAssembly(M, T, {}, { steps: 3 });
  const faulty = A.checkAssembly(M, T, {}, { steps: 3, mutate: (m, THREE) => {
    // in the frame group: a 40 mm block on a Y rail top in the middle of the Y travel, where the
    // gantry's plate runs; and a block 300 mm above the bed, touching nothing
    const rails = new THREE.Box3(); m.base.updateMatrixWorld(true); rails.setFromObject(m.base);
    const hit = new THREE.Mesh(new THREE.BoxGeometry(400, 40, 400), new THREE.MeshBasicMaterial());
    hit.position.set((rails.min.x + rails.max.x) / 2, (rails.min.y + rails.max.y) / 2, rails.max.z + 100);
    hit.name = 'INJECTED collision block';
    const fly = new THREE.Mesh(new THREE.BoxGeometry(10, 10, 10), new THREE.MeshBasicMaterial());
    fly.position.set(rails.min.x - 200, rails.min.y - 200, rails.max.z + 300);
    fly.name = 'INJECTED floating block';
    m.base.add(hit, fly);
    // and in the frame, a block sunk 5 mm into the top of a part of the frame
    const sunk = new THREE.Mesh(new THREE.BoxGeometry(30, 30, 30), new THREE.MeshBasicMaterial());
    sunk.position.set(rails.min.x + 20, (rails.min.y + rails.max.y) / 2, rails.min.z + 10);
    sunk.name = 'INJECTED sunk block';
    m.base.add(sunk);
  } });
  const has = (list, s) => list.some(h => JSON.stringify(h).includes(s));
  assert.equal(has(clean.interference, 'INJECTED'), false);
  assert.equal(has(faulty.interference, 'INJECTED collision block'), true, 'collision not caught');
  assert.equal(has(faulty.floating, 'INJECTED floating block'), true, 'floating part not caught');
  assert.equal(has(clean.embedded, 'INJECTED'), false);
  assert.equal(has(faulty.embedded, 'INJECTED sunk block'), true, 'part sunk into its own body not caught');
});

test('a model that declares its assembly: the Nomad 3 passes, and an unnamed part, a broken drive and a part off its mount are each caught', async () => {
  const M = await import('../js/models/nomad-3.js');
  const T = { X: 203.2, Y: 203.2, Z: 76.2 };
  const { SPECS } = await import('../qa/assembly_specs.mjs');
  const spec = SPECS['nomad-3'];
  const clean = A.checkAssembly(M, T, spec, { steps: 3 });
  assert.deepEqual(clean.pass, { interference: true, holds: true, moves: true }, JSON.stringify(clean.contract));
  const find = (m, n) => { let f = null; m.root.traverse(o => { if (o.isMesh && o.name === n) f = f || o; }); return f; };
  const unnamed = A.checkAssembly(M, T, spec, { steps: 3, mutate: m => { find(m, 'Z bumper').name = ''; } });
  assert.ok(unnamed.contract.refused && unnamed.pass.holds === false, 'unnamed part not refused');
  const broken = A.checkAssembly(M, T, spec, { steps: 3, mutate: m => { const c = find(m, 'X coupler'); c.position.x -= 30; } });
  // round 9: the X drive names its shaft (stepper > shaft > coupler), so the break shows between the shaft and the coupler
  assert.ok(broken.contract.drives.some(s => s.includes("'X motor shaft' and 'X coupler'")), JSON.stringify(broken.contract.drives));
  const off = A.checkAssembly(M, T, spec, { steps: 3, mutate: m => { find(m, 'Z bumper').position.y -= 5; } });
  assert.ok(off.contract.fastening.some(s => s.startsWith('Z bumper')), JSON.stringify(off.contract.fastening));
  // the Z profile rail is declared captive; without the declaration its box-drawn blocks are held one way
  // only, and a declaration with no reason or on an unguided axis is refused
  assert.deepEqual(clean.contract.captive, ['Z: guide not probed, declared captive: HG15 profile rail block (SOURCES.md "Z rails", i-016-056)']);
  const bare = A.checkAssembly(M, T, spec, { steps: 3, mutate: m => { delete m.assembly.captive; } });
  assert.ok(bare.contract.guides.some(s => s.startsWith('Z: held one way only')), JSON.stringify(bare.contract.guides));
  const bad = A.checkAssembly(M, T, spec, { steps: 3, mutate: m => { m.assembly.captive = { Z: '', Q: 'x' }; } });
  assert.equal(bad.contract.guides.filter(s => s.includes('captive needs')).length, 2, JSON.stringify(bad.contract.guides));
});

// 2026-12-29 (release session): touching is not a drive. The Nomad's Z motor sat 19 mm off its lead screw and
// passed, the chain running motor > mount plate > screw. A direct drive's motor (or shaft), coupler and screw
// must share one axis within COAXIAL, a mount or bracket is not a drive link, and two pulleys need a belt.
test('a direct drive off its screw axis, a mount used as a drive link, and pulley to pulley are each caught', async () => {
  const M = await import('../js/models/nomad-3.js');
  const T = { X: 203.2, Y: 203.2, Z: 76.2 };
  const { SPECS } = await import('../qa/assembly_specs.mjs');
  const spec = SPECS['nomad-3'];
  const find = (m, n) => { let f = null; m.root.traverse(o => { if (o.isMesh && o.name === n) f = f || o; }); return f; };
  const clean = A.checkAssembly(M, T, spec, { steps: 3 });
  assert.deepEqual(clean.contract.drives, [], JSON.stringify(clean.contract.drives));
  // the X motor's shaft 2 mm off its screw's axis: still touching its coupler, but not coaxial (round 9: the X drive names
  // its shaft, and a motor is judged by its shaft when the chain names one)
  const off = A.checkAssembly(M, T, spec, { steps: 3, mutate: m => { find(m, 'X motor shaft').position.z += 2; } });
  assert.ok(off.contract.drives.some(s => s.includes("'X motor shaft' is 2.0 mm off the axis")), JSON.stringify(off.contract.drives));
  const viaMount = A.checkAssembly(M, T, spec, { steps: 3, mutate: m => { m.assembly.drives.Z.splice(1, 0, 'Z stepper mount'); } });
  assert.ok(viaMount.contract.drives.some(s => s.includes("'Z stepper mount' is a mount or bracket")), JSON.stringify(viaMount.contract.drives));
  assert.equal(A.linkRole('motor pulley'), 'pulley');
  assert.equal(A.linkRole('Z stepper mount'), 'mount');
  assert.equal(A.linkRole('X lead screw'), 'screw');
  assert.equal(A.linkRole('Z nut block'), 'nut');
});
