// The Sienci LongMill MK2 as a three.js model, from Sienci's own CAD: the parts of Sienci's Onshape
// assembly "LongMill MK2 30x30" (document "LongMill Benchtop CNC MK2", exported as STEP AP242 on
// 2026-12-26), tessellated into longmill-mk2-30x30/parts.bin with the placement Sienci gave each part
// (longmill-mk2-30x30/parts.json). The build script is docs/machines/longmill-mk2-30x30/cad/build_parts.py;
// every number it reads off the CAD is listed in docs/machines/longmill-mk2-30x30/SOURCES.md.
//
// Licence: the LongMill MK2 mechanical design is CC BY-SA 4.0, Sienci Labs. parts.json and parts.bin are
// adaptations of it and carry the same licence (longmill-mk2-30x30/LICENSE.txt). Credit: "Sienci Labs,
// LongMill MK2, CC BY-SA 4.0".
//
// Moving groups, as the machine moves: the gantry (Y plates, X extrusion, X screw and motor) moves in Y,
// the carriage (XZ plate, MGN12 rails, Z motor) in X, the slide (Z plate, the MGN12 blocks, the Z nut,
// the 65 mm router mount) and the router (Sienci's Makita RT0701 model) in Z. A picture of the machine,
// not its collision model.
//
// Frames (mm), as machine3d.js: machine coordinates, home 0 on every axis, travel negative, Z up. The tool
// tip is at world (X, Y, Z); X = 0 is the right end of travel, Y = 0 the back, Z = 0 the top. The bed is
// still, so workOffset() is zero.
//
// Sizes: the CAD is the 30x30. Another travel (the 12x30, the 48x30, or any other) moves every frame
// part with its side of the machine by half the travel difference, and stretches the parts that run the
// length of an axis (rails, extrusion, dust shields, lead screws); Sienci's 12x30 and 48x30 assemblies
// are built that way (their feet, rails and motors sit where this rule puts them: twin/test pins it).
import * as THREE from '../../vendor/three.module.js';
import { mat, addMesh, box, cyl } from '../machine3d.js';

export const id = 'longmill-mk2-30x30';

// ---------------------------------------------------------------- the CAD (loaded once, with the module)
const HERE = new URL('./longmill-mk2-30x30/', import.meta.url);
async function read(name) {
  if (HERE.protocol === 'file:') { // node (the tests): no fetch for file URLs
    const { readFile } = await import('node:fs/promises');
    const b = await readFile(new URL(name, HERE));
    return b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength);
  }
  const r = await fetch(new URL(name, HERE), { credentials: 'same-origin' });
  if (!r.ok) throw new Error(`${name}: HTTP ${r.status}`);
  return r.arrayBuffer();
}
const [manifestBuf, BIN] = await Promise.all([read('parts.json'), read('parts.bin')]);
export const PARTS = JSON.parse(new TextDecoder().decode(manifestBuf));
const MESHES = PARTS.meshes.map((e) => {
  const q = new Int16Array(BIN, e.pos, e.verts * 3);
  const v = new Float32Array(e.verts * 3);
  for (let i = 0; i < v.length; i++) {
    const a = i % 3;
    v[i] = e.lo[a] + ((q[i] + 32768) / 65535) * (e.hi[a] - e.lo[a]);
  }
  const idx = e.wide ? new Uint32Array(BIN, e.idx, e.tris * 3) : new Uint16Array(BIN, e.idx, e.tris * 3);
  return { v, idx, lo: e.lo, hi: e.hi };
});

// ---------------------------------------------------------------- what the CAD says (parts.json "cad")
const C = PARTS.cad;
const IN = 25.4;
export const CAD = {
  travel: [810, 855, 120], // the CAD is the 30x30: gSender LONGMILL_MK2_30x30 $130-$132
  deck: C.deck_z, // top of MDF Example Base (30x30): 19.05 (3/4 in)
  // Sienci's drawn cutting area (raised rectangle on the MDF): exactly where the router's axis reaches
  // before the XZ plate meets a Y plate (X) or the gantry's wheels meet an end foot (Y)
  reachX: C.reach.x, reachY: C.reach.y,
  feetX: C.feet.x, feetY: C.feet.y, // the four End Foot parts, outer faces
  axis: C.router.axis, // the router's axis (the end mill's centre)
  collet: C.router.collet_z, // bottom of the Makita's collet nut, CAD pose
  zUp: C.z_axis.up_mm, zDown: C.z_axis.down_mm, // Z nut's free travel up / down from the CAD pose
  footW: 115, // End Foot width in X (End Foot box x 545.4 to 660.4)
  railX: [(C.y_rails.x[1][0] + C.y_rails.x[1][1]) / 2, (C.y_rails.x[0][0] + C.y_rails.x[0][1]) / 2], // Y-rail (v7) centres
  midFootFromEnd: 333.5, // Middle Foot centres from the rail ends (30x30: y 146.9 and -176.1, rail ends 480.4 and -509.6)
  mdf: { 810: 52 * IN, 1270: 70 * IN, 355: 24 * IN, 855: 48 * IN }, // MDF Example Base sizes in the three tabs
  mdfFront: { 355: 0, 855: 50 }, // MDF front edge in front of the front feet (12x30: flush; 30x30, 48x30: 50 mm)
  xScrewR: { 810: 4, 1270: 6 }, // X lead screw: T8 on the 12x30 / 30x30, 12 mm (T12) on the 48x30 (48" X-Rail Assembly)
};
const XC = (CAD.reachX[0] + CAD.reachX[1]) / 2; // the travel's centre in X (CAD)
const YR = (CAD.reachY[0] + CAD.reachY[1]) / 2; // the travel's centre in Y (CAD)
const XCUT = XC; // where a size change splits the machine in X (nothing but long parts crosses it)
const YCUT = (CAD.feetY[0] + CAD.feetY[1]) / 2; // and in Y: the frame's centre between the end feet
const COLLET_ABOVE_TIP = 27; // the drawn tool sticks 26 mm out of the collet
const CLEAR_MM = 0.75 * IN; // collet 0.75 in above the bed with the mount at its lowest (Sienci's stiffness test setup)
const MDF = 0.75 * IN; // Sienci recommends one 3/4 in MDF sheet as mount and wasteboard (lmk2-table-mounting.md)
const lerp = (x, x0, y0, x1, y1) => y0 + ((x - x0) * (y1 - y0)) / (x1 - x0);

/** Frame dimensions for this travel (mm). */
export function dims(travel = {}, info = {}) {
  const tx = +travel.X || CAD.travel[0], ty = +travel.Y || CAD.travel[1], tz = +travel.Z || CAD.travel[2];
  const dX = tx - CAD.travel[0], dY = ty - CAD.travel[1];
  const cx = -tx / 2;
  // CAD -> world for a frame point (after its size shift): the travel's centre lands on (-tx/2, -ty/2)
  const wx = (x) => x - XC + cx, wy = (y) => y - YR - ty / 2;
  const width = CAD.feetX[1] - CAD.feetX[0] + dX;
  const depth = CAD.feetY[1] - CAD.feetY[0] + dY;
  const front = wy(CAD.feetY[0] - dY / 2), back = front + depth;
  // the bed top in machine Z: with the mount at its lowest (Z = -travel) the collet is CLEAR_MM up
  const deck = -tz - CLEAR_MM + COLLET_ABOVE_TIP;
  // the Z travel sits in the middle of the Z nut's free travel (zUp + zDown, 122.5 mm, in the CAD)
  const zPose = -(CAD.zUp - (CAD.zUp + CAD.zDown - tz) / 2); // machine Z of the CAD's pose
  const tipZ = CAD.deck - deck + zPose; // CAD z of the tool tip at that pose
  const routerDrop = CAD.collet - tipZ - COLLET_ABOVE_TIP; // the Makita sits this much lower in its clamp
  const mdfW = lerp(tx, 810, CAD.mdf[810], 1270, CAD.mdf[1270]);
  const mdfD = Math.max(400, lerp(ty, 355, CAD.mdf[355], 855, CAD.mdf[855]));
  const mdfFront = Math.max(0, lerp(ty, 355, CAD.mdfFront[355], 855, CAD.mdfFront[855]));
  const sx1 = wx(CAD.feetX[1] + dX / 2);
  const cy = (front + back) / 2;
  return {
    kind: 'router', model: id, travel: { X: tx, Y: ty, Z: tz },
    width, depth, front, back, cx, deck, floor: deck - MDF, foot: CAD.footW,
    railX: (CAD.railX[1] - CAD.railX[0]) / 2 + dX / 2,
    sheet: { x0: sx1 - mdfW, x1: sx1, y0: front - mdfFront, y1: front - mdfFront + mdfD },
    frame: { c: [cx - 60, cy - 30, deck + 130], r: 0.5 * Math.hypot(width + 260, depth) },
    span: Math.max(width, depth),
    cad: { dX, dY, zPose, tipZ, routerDrop, XC, YR, XCUT, YCUT },
  };
}

const METAL = /rail|Rail|Dust Shield|Standoff|608ZZ|F6001|MGN|Lead Screw|lead screw|NEMA|Coupler|Locking Nut/;

export function build(travel = {}, info = {}) {
  const d = dims(travel, info);
  const { cx, deck } = d;
  const { dX, dY, tipZ, routerDrop } = d.cad;
  const ty = d.travel.Y;
  const root = new THREE.Group(), base = new THREE.Group(), gantry = new THREE.Group(),
    carriage = new THREE.Group(), slide = new THREE.Group(), router = new THREE.Group();
  root.name = 'LongMill MK2 (Sienci Labs CAD, CC BY-SA 4.0)';
  base.name = 'MDF sheet, Y rails, feet, Y motors, control box, e-stop';
  gantry.name = 'Y plates, X extrusion, X screw and motor';
  carriage.name = 'XZ plate, MGN12 rails, Z motor';
  slide.name = 'Z plate, MGN12 blocks, Z nut, 65 mm router mount';
  router.name = 'Router (Makita RT0701, Sienci CAD)';
  root.add(base, gantry);
  gantry.add(carriage);
  carriage.add(slide);
  slide.add(router);
  const GROUPS = { base, gantry, carriage, slide, router };

  // CAD point -> the group's own frame, after the size shift (sx, sy)
  const zFrame = (z) => z - CAD.deck + deck;
  const local = {
    base: (x, y, z) => [x - XC + cx, y - YR - ty / 2, zFrame(z)],
    gantry: (x, y, z) => [x - XC + cx, y - CAD.axis[1], zFrame(z)],
    carriage: (x, y, z) => [x - CAD.axis[0], y - CAD.axis[1], zFrame(z)],
    slide: (x, y, z) => [x - CAD.axis[0], y - CAD.axis[1], z - tipZ],
    router: (x, y, z) => [x - CAD.axis[0], y - CAD.axis[1], z - tipZ - routerDrop],
  };
  const sgn = (v, cut) => (v < cut ? -1 : 1);
  const railLen = CAD.feetY[1] - CAD.feetY[0] - 2 * 50 + dY; // between the end feet (each 50 deep)
  const twoMidFeet = railLen >= 740; // Sienci: two middle feet per rail on the 990 mm rail, one on the 490 mm

  // ---- the CAD's parts, merged per group and colour
  const sets = new Map(); // group|colour -> { group, color, metal, pos: [], idx: [] , n }
  const boxes = []; // each part's box in its group's frame (for tests and tools): { name, group, lo, hi }
  for (const p of PARTS.parts) {
    if (p.cyl) continue;
    const mesh = MESHES[p.mesh];
    const M = p.M;
    // the part's centre in the CAD frame decides a rigid part's side
    const c = [(mesh.lo[0] + mesh.hi[0]) / 2, (mesh.lo[1] + mesh.hi[1]) / 2, (mesh.lo[2] + mesh.hi[2]) / 2];
    const ccx = M[0] * c[0] + M[1] * c[1] + M[2] * c[2] + M[3];
    const ccy = M[4] * c[0] + M[5] * c[1] + M[6] * c[2] + M[7];
    let rigidX = p.rx === 'rigid' ? sgn(ccx, XCUT) * dX / 2 : 0;
    let rigidY = p.ry === 'rigid' ? sgn(ccy, YCUT) * dY / 2 : 0;
    if (p.ry === 'midfoot') {
      if (twoMidFeet) rigidY = sgn(ccy, YCUT) * dY / 2;
      else if (ccy < YCUT) rigidY = YCUT - ccy; // one per rail, at the frame's centre
      else continue;
    }
    const key = `${p.group}|${p.color.join(',')}`;
    if (!sets.has(key)) sets.set(key, { group: p.group, color: p.color, metal: METAL.test(p.name), pos: [], idx: [], n: 0 });
    const s = sets.get(key);
    const to = local[p.group];
    const v = mesh.v, base0 = s.n;
    const out = new Float32Array(v.length);
    const lo = [Infinity, Infinity, Infinity], hi = [-Infinity, -Infinity, -Infinity];
    for (let i = 0; i < v.length; i += 3) {
      let x = M[0] * v[i] + M[1] * v[i + 1] + M[2] * v[i + 2] + M[3];
      let y = M[4] * v[i] + M[5] * v[i + 1] + M[6] * v[i + 2] + M[7];
      const z = M[8] * v[i] + M[9] * v[i + 1] + M[10] * v[i + 2] + M[11];
      x += p.rx === 'split' ? sgn(x, XCUT) * dX / 2 : rigidX;
      y += p.ry === 'split' ? sgn(y, YCUT) * dY / 2 : rigidY;
      const w = to(x, y, z);
      out[i] = w[0]; out[i + 1] = w[1]; out[i + 2] = w[2];
      for (let a = 0; a < 3; a++) { if (w[a] < lo[a]) lo[a] = w[a]; if (w[a] > hi[a]) hi[a] = w[a]; }
    }
    boxes.push({ name: p.name, group: p.group, lo, hi });
    s.pos.push(out);
    const ix = new Uint32Array(mesh.idx.length);
    for (let i = 0; i < ix.length; i++) ix[i] = mesh.idx[i] + base0;
    s.idx.push(ix);
    s.n += v.length / 3;
  }
  const materials = new Map();
  const material = (color, metal) => {
    const k = `${color.join(',')}|${metal}`;
    if (!materials.has(k)) {
      const m = mat(0, metal ? 0.6 : 0.1, metal ? 0.38 : 0.58);
      m.color.setRGB(color[0], color[1], color[2], THREE.SRGBColorSpace);
      materials.set(k, m);
    }
    return materials.get(k);
  };
  for (const s of sets.values()) {
    const pos = new Float32Array(s.n * 3);
    let o = 0;
    for (const a of s.pos) { pos.set(a, o); o += a.length; }
    const nIdx = s.idx.reduce((t, a) => t + a.length, 0);
    const idx = new Uint32Array(nIdx);
    o = 0;
    for (const a of s.idx) { idx.set(a, o); o += a.length; }
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.BufferAttribute(pos, 3));
    g.setIndex(new THREE.BufferAttribute(idx, 1));
    g.computeVertexNormals();
    const m = addMesh(GROUPS[s.group], g, material(s.color, s.metal), 0, 0, 0);
    m.name = `${s.group} parts`;
  }

  // ---- the lead screws: cylinders of the CAD's length and diameter (the threads are left out)
  for (const p of PARTS.parts) {
    if (!p.cyl) continue;
    const ends = [p.cyl.a, p.cyl.b].map(([x, y, z]) => {
      const mx = (p.cyl.a[0] + p.cyl.b[0]) / 2, my = (p.cyl.a[1] + p.cyl.b[1]) / 2;
      x += p.rx === 'split' ? sgn(x, XCUT) * dX / 2 : p.rx === 'rigid' ? sgn(mx, XCUT) * dX / 2 : 0;
      y += p.ry === 'split' ? sgn(y, YCUT) * dY / 2 : p.ry === 'rigid' ? sgn(my, YCUT) * dY / 2 : 0;
      return new THREE.Vector3(...local[p.group](x, y, z));
    });
    let r = p.cyl.r;
    if (p.group === 'gantry') r = d.travel.X > 1040 ? CAD.xScrewR[1270] : CAD.xScrewR[810];
    const len = ends[0].distanceTo(ends[1]);
    const g = new THREE.CylinderGeometry(r, r, len, 14);
    const dir = ends[1].clone().sub(ends[0]).normalize();
    g.applyQuaternion(new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0, 1, 0), dir));
    const mid = ends[0].clone().add(ends[1]).multiplyScalar(0.5);
    const m = addMesh(GROUPS[p.group], g, material(p.color || [0.56, 0.53, 0.5], true), mid.x, mid.y, mid.z);
    m.name = p.name;
    boxes.push({ name: p.name, group: p.group, lo: [0, 1, 2].map((a) => Math.min(ends[0].getComponent(a), ends[1].getComponent(a)) - (dir.getComponent(a) ? 0 : r)),
      hi: [0, 1, 2].map((a) => Math.max(ends[0].getComponent(a), ends[1].getComponent(a)) + (dir.getComponent(a) ? 0 : r)), r });
  }

  // ---- the MDF sheet (the CAD's MDF Example Base, sized for this travel) and the travel marked on it
  const sh = d.sheet;
  const mdfMat = mat(0, 0.02, 0.9), mdfEdge = mat(0, 0.02, 0.92);
  mdfMat.color.setRGB(0.83, 0.62, 0.42, THREE.SRGBColorSpace);
  mdfEdge.color.setRGB(0.72, 0.53, 0.35, THREE.SRGBColorSpace);
  box(base, mdfMat, (sh.x0 + sh.x1) / 2, (sh.y0 + sh.y1) / 2, deck - MDF / 2 - 0.5, sh.x1 - sh.x0, sh.y1 - sh.y0, MDF - 1);
  box(base, mdfEdge, (sh.x0 + sh.x1) / 2, (sh.y0 + sh.y1) / 2, deck - MDF + 0.5, sh.x1 - sh.x0 + 0.6, sh.y1 - sh.y0 + 0.6, 1);
  // the travel, lightly marked on the sheet (a separate plane 0.05 mm up: no z-fight)
  const area = new THREE.Mesh(new THREE.PlaneGeometry(d.travel.X, d.travel.Y),
    new THREE.MeshStandardMaterial({ color: 0xc29a6c, roughness: 0.95, metalness: 0 }));
  area.position.set(cx, -d.travel.Y / 2, deck + 0.05);
  area.receiveShadow = true;
  area.userData.solo = true;
  base.add(area);

  // ---- the tool (Studio's own; Sienci's end mill is left out of the router mesh)
  const steel = mat(0xb4bac1, 0.85, 0.25), alu = mat(0xc9ced4, 0.72, 0.3);
  const toolGroup = new THREE.Group();
  router.add(toolGroup);
  const tipMark = new THREE.Object3D();
  tipMark.name = 'tool tip';
  router.add(tipMark);
  function setTool(tool) {
    toolGroup.clear();
    const dia = tool && tool.dia > 0 ? Math.min(25, tool.dia) : 6.35;
    if (tool && tool.kind === 'vee') {
      const angle = ((tool.angle || 90) * Math.PI) / 180;
      const len = Math.max(1, Math.min(20, dia / 2 / Math.tan(angle / 2)));
      cyl(toolGroup, steel, 0, 0, (len + 26) / 2, dia / 2, 26 - len, 'z', 18);
      const cone = new THREE.ConeGeometry(dia / 2, len, 24);
      cone.rotateX(-Math.PI / 2);
      addMesh(toolGroup, cone, alu, 0, 0, len / 2);
    } else {
      cyl(toolGroup, steel, 0, 0, 13, dia / 2, 26, 'z', 18);
    }
  }
  setTool(null);

  function setTip(p) {
    const [x, y, z] = p;
    gantry.position.y = y;
    carriage.position.x = x;
    slide.position.z = z;
  }
  setTip([cx, -d.travel.Y / 2, 0]);
  return {
    root, gantry, carriage, slide, router, tip: tipMark, dims: d, setTip, setTool, boxes,
    workOffset: () => [0, 0, 0],
  };
}
