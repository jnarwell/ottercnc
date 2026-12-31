// Things in the 3D scene besides the machine: the studio environment and floor shadow (from
// the design reference), the job's stock at work zero, a ghost tool for previews, the homed
// box / keep-out are drawn in the overlay instead. Machine coordinates, mm.
import * as THREE from '../vendor/three.module.js';
import { canvasTex, mat, box, cyl, addMesh } from './machine3d.js';

/** Soft studio environment map (reference). */
export function studioEnvironment() {
  const { tx, g } = canvasTex(1024, 512);
  const grad = g.createLinearGradient(0, 0, 0, 512);
  ['#f9fbff', '#dce5ef', '#eff5ff', '#718099', '#a4adba', '#f8f9fb'].forEach((c, i) => grad.addColorStop(i / 5, c));
  g.fillStyle = grad;
  g.fillRect(0, 0, 1024, 512);
  for (const [x, w, c] of [[50, 135, '#fff'], [195, 60, '#4c5568'], [290, 35, '#fff'], [520, 130, '#fafaff'], [760, 68, '#3e4c60'], [875, 100, '#fff']]) {
    g.fillStyle = c;
    g.fillRect(x, 98, w, 235);
  }
  tx.mapping = THREE.EquirectangularReflectionMapping;
  return tx;
}

/** Floor: a shadow catcher plus a blurred contact shadow under the machine. */
export function floor(scene, dims) {
  const cy = dims.front + dims.depth / 2;
  const fz = dims.floor ?? -168.6; // the router's feet; a VMC says where its floor is
  const shadow = new THREE.Mesh(new THREE.PlaneGeometry(15000, 15000), new THREE.ShadowMaterial({ opacity: 0.115, color: 0x32394d }));
  shadow.position.set(dims.cx, cy, fz);
  shadow.receiveShadow = true;
  const blur = canvasTex(1024, 768);
  blur.g.fillStyle = 'rgba(31,39,51,.54)';
  blur.g.filter = 'blur(29px)';
  blur.g.fillRect(110, 134, 808, 500);
  const contact = new THREE.Mesh(new THREE.PlaneGeometry(dims.kind === 'vmc' ? dims.width * 1.3 : 1560, dims.depth * 1.37), new THREE.MeshBasicMaterial({ map: blur.tx, transparent: true, depthWrite: false }));
  contact.position.set(dims.cx, cy, fz + 0.15);
  scene.add(shadow, contact);
  return { shadow, contact };
}

/** The job's stock: work zero is the stock's lower-left corner on its top face (cam.jobs). */
export function stockModel() {
  const group = new THREE.Group();
  group.name = 'stock';
  const alu = mat(0xc8ced7, 0.55, 0.38);
  const steel = mat(0x7d8795, 0.7, 0.35), dark = mat(0x2f3641, 0.5, 0.45);
  const edge = new THREE.LineBasicMaterial({ color: 0x6347db, transparent: true, opacity: 0.55 });
  let mesh = null, lines = null;
  function set(stock, zero) {
    group.clear();
    mesh = lines = null;
    group.visible = !!(stock && zero && zero.every(v => v != null));
    if (!group.visible) return;
    const [sx, sy, sz] = [stock.x, stock.y, stock.z];
    const geo = new THREE.BoxGeometry(sx, sy, sz);
    mesh = addMesh(group, geo, stock.color ? mat(stock.color, 0.05, 0.72) : alu, zero[0] + sx / 2, zero[1] + sy / 2, zero[2] - sz / 2);
    lines = new THREE.LineSegments(new THREE.EdgesGeometry(geo), edge);
    lines.position.copy(mesh.position);
    group.add(lines);
    // what is under and beside it (studio ws/stack.js stackBoxes): stock mm from the top front-left
    for (const b of stock.layers || []) {
      const [w, d, t] = [b.x1 - b.x0, b.y1 - b.y0, b.z1 - b.z0];
      if (!(w > 0 && d > 0 && t > 0)) continue;
      if (b.name === 'clamp' || b.name === 'screw') { holdDown(b, stock, zero); continue; }
      const g = new THREE.BoxGeometry(w, d, t);
      const m = addMesh(group, g, mat(new THREE.Color(b.color).getHex(), 0.1, 0.7), zero[0] + b.x0 + w / 2, zero[1] + b.y0 + d / 2, zero[2] + b.z0 + t / 2);
      m.name = b.name;
      const e = new THREE.LineSegments(new THREE.EdgesGeometry(g), new THREE.LineBasicMaterial({ color: 0x2b3240, transparent: true, opacity: 0.35 }));
      e.position.copy(m.position);
      group.add(e);
    }
  }
  /** A clamp or a screw, inside the box the plan keeps clear of (b, stock mm from its top front-left). A clamp is a
   *  slotted bar bolted to the bed beside the stock, its nose on top of the stock's edge and its heel on the bed. */
  function holdDown(b, stock, zero) {
    const g = new THREE.Group();
    g.name = b.name;
    g.position.set(zero[0], zero[1], zero[2]);
    group.add(g);
    const cx = (b.x0 + b.x1) / 2, cy = (b.y0 + b.y1) / 2, w = b.x1 - b.x0, d = b.y1 - b.y0, bed = -stock.z;
    const disc = (r, len, m, z, sides = 32) => { const c = addMesh(g, new THREE.CylinderGeometry(r, r, len, sides), m, cx, cy, z); c.rotation.x = Math.PI / 2; return c; };
    if (b.name === 'screw') {
      const r = Math.min(w, d) / 2;
      disc(r * 0.45, stock.z + 6, steel, bed / 2 - 3);
      disc(r * 1.5, 1.2, steel, bed + 0.6);
      disc(r, 2.4, dark, bed + 2.4);
      return;
    }
    // which way its nose points, and how much of it lies on the stock
    const alongX = w >= d, toward = alongX ? (cx < stock.x / 2 ? 1 : -1) : (cy < stock.y / 2 ? 1 : -1);
    const L = Math.max(w, d), W = Math.min(w, d), T = Math.min(W, 20) * 0.6, on = Math.max(2, alongX ? (toward > 0 ? b.x1 : stock.x - b.x0) : (toward > 0 ? b.y1 : stock.y - b.y0));
    const body = b.look === 'essential' ? mat(0x2f8f46, 0.02, 0.55) : steel;
    const put = (len, wide, high, along, across, z, m) => addMesh(g, new THREE.BoxGeometry(alongX ? len : wide, alongX ? wide : len, high), m, cx + (alongX ? toward * along : across), cy + (alongX ? across : toward * along), z);
    const nose = L / 2, rail = W * 0.3, z = 4 + T / 2, slot0 = nose - on - 4, slot1 = -L / 2 + 9;
    for (const s of [-1, 1]) put(L, rail, T, 0, s * (W - rail) / 2, z, body);          // the bar, a slot down its middle
    put(nose - slot0, W, T, (nose + slot0) / 2, 0, z, body);
    put(9, W, T, -L / 2 + 4.5, 0, z, body);
    put(Math.min(on, 8), W, 4, nose - Math.min(on, 8) / 2, 0, 2, body);                 // the nose, on the stock
    put(8, W, 4 - bed, -L / 2 + 4, 0, (4 + bed) / 2, body);                             // the heel, on the bed
    const bolt = slot0 - Math.min(14, (slot0 - slot1) / 3), bx = cx + (alongX ? toward * bolt : 0), by = cy + (alongX ? 0 : toward * bolt);
    const pin = (r, len, m, zz, n = 24) => { const c = addMesh(g, new THREE.CylinderGeometry(r, r, len, n), m, bx, by, zz); c.rotation.x = Math.PI / 2; };
    pin(3, 4 + T - bed + 10, steel, (4 + T + bed - 10) / 2);                            // M6 into the slot under it
    pin(W * 0.36, 1.4, steel, 4 + T + 0.7);
    pin(5, 6, dark, 4 + T + 4.4);
    pin(2.5, 0.4, steel, 4 + T + 7.5, 6);
  }
  return { group, set };
}

/** A translucent tool + collet for preview playback ("Run in Twin"): never the real position. */
export function ghostTool() {
  const group = new THREE.Group();
  group.name = 'ghost';
  const m = new THREE.MeshStandardMaterial({ color: 0x6347db, transparent: true, opacity: 0.45, metalness: 0.1, roughness: 0.5, depthWrite: false });
  const cone = new THREE.ConeGeometry(3.2, 7, 20);
  cone.rotateX(-Math.PI / 2);
  addMesh(group, cone, m, 0, 0, 3.5);
  cyl(group, m, 0, 0, 22, 3.2, 30);
  cyl(group, m, 0, 0, 44, 11, 14, 'z', 24);
  const ring = new THREE.Mesh(new THREE.RingGeometry(5, 7.2, 32), new THREE.MeshBasicMaterial({ color: 0x6347db, transparent: true, opacity: 0.6, depthWrite: false, side: THREE.DoubleSide }));
  ring.position.z = 0.2;
  group.add(ring);
  group.visible = false;
  group.traverse(o => { o.castShadow = false; o.renderOrder = 5; });
  return group;
}

/** A dial indicator on a mag base for the Test tab's reversal preview; needle turns with set(). */
export function dialIndicator() {
  const group = new THREE.Group();
  group.name = 'dial indicator';
  const steel = mat(0xa5acba, 0.85, 0.24), dark = mat(0x242834, 0.4, 0.36), black = mat(0x141821, 0.08, 0.59);
  box(group, dark, 0, 0, 9, 50, 50, 18);
  cyl(group, steel, 0, 10, 60, 6, 100);
  box(group, black, 0, -12, 118, 28, 70, 20);
  cyl(group, black, 0, -48, 108, 46 / 2, 23, 'y', 48);
  const face = canvasTex(256, 256);
  face.g.fillStyle = '#f5f6f6';
  face.g.fillRect(0, 0, 256, 256);
  face.g.translate(128, 128);
  for (let i = 0; i < 60; i++) {
    face.g.fillStyle = '#1e2431';
    face.g.fillRect(-1.5, -118, 3, i % 5 ? 9 : 21);
    face.g.rotate(Math.PI / 30);
  }
  const disc = addMesh(group, new THREE.CircleGeometry(21, 64), new THREE.MeshBasicMaterial({ map: face.tx }), 0, -60.2, 108);
  disc.rotation.x = Math.PI / 2;
  const needle = new THREE.Group();
  needle.position.set(0, -61, 108);
  box(needle, mat(0x6347db, 0.3, 0.37), 0, 0, 8, 1.4, 1, 17);
  group.add(needle);
  cyl(group, steel, 0, -48, 82, 2.5, 30); // stem pointing down to the contact
  return {
    group,
    set(um) { needle.rotation.y = (Math.PI * 2 * um) / 250; },
  };
}

/** Estimated clamps (GET /api/fixtures): translucent green prisms on the plate plane, dashed
 *  edges, never solid: they are a camera estimate, not a measurement. A warned clamp is red. */
export function clampModels() {
  const group = new THREE.Group();
  group.name = 'clamps (estimated)';
  const fill = c => new THREE.MeshStandardMaterial({ color: c, transparent: true, opacity: 0.32, roughness: 0.6, depthWrite: false });
  const edge = c => new THREE.LineDashedMaterial({ color: c, dashSize: 3, gapSize: 2.4, transparent: true, opacity: 0.9 });
  function set(clamps, plateZ, warned = new Set()) {
    group.clear();
    if (!clamps || !clamps.length || plateZ == null) return;
    clamps.forEach((c, i) => {
      if (!c.poly || c.poly.length < 3) return;
      const shape = new THREE.Shape(c.poly.map(([x, y]) => new THREE.Vector2(x, y)));
      const geo = new THREE.ExtrudeGeometry(shape, { depth: c.height_mm || 20, bevelEnabled: false });
      const col = warned.has(i) ? 0xd43c3c : 0x2e9e55;
      const mesh = new THREE.Mesh(geo, fill(col));
      mesh.position.z = plateZ;
      mesh.renderOrder = 4;
      const lines = new THREE.LineSegments(new THREE.EdgesGeometry(geo), edge(col));
      lines.computeLineDistances();
      lines.position.z = plateZ;
      group.add(mesh, lines);
    });
  }
  return { group, set };
}
