// The Carbide 3D Shapeoko 5 Pro (4x4 by default; 4x2 and 2x2 from their travels) as a three.js
// model: side extrusions with HG-15 rails and outboard Y ball screws (one motor per side, at the
// rear), the hybrid T-slot table with its MDF strips, the gantry (moves in Y) with the X beam,
// its two HG-15 rails and the X ball screw, the X carriage with the HDZ Z unit (moves in X), and
// the Z plate with a 65 mm router (moves in Z). A picture of the machine, not its collision model.
//
// Carbide 3D does not publish Shapeoko CAD ("We do not make Shapeoko CAD files available",
// carbide3d.com/hub/faq/are-shapeoko-cad-files-available/), so this is built from the vendor's
// published numbers and drawings, every one cited in docs/machines/shapeoko-5-pro-4x4/SOURCES.md:
// footprint 60 x 59 x 23.25 in, travel 1237 x 1237 x 155 mm, T-slots 102.6 mm apart, MDF strips
// 1244.6 x 75 x 18 mm, table-to-Z clearance 4 in (spec page and CS-S5-MDF-REFERENCE.pdf); the
// placement of parts is read off the spec page's dimensioned top, front and side views.
//
// Frames (mm), as the other models: machine home is 0 on every axis at back-right-top, travel
// negative, Z up; the tool tip is at machine (X, Y, Z); the bed is still (workOffset zero).
import * as THREE from '../../vendor/three.module.js';
import { mat, addMesh, box, cyl, batch } from '../machine3d.js';

export const id = 'shapeoko-5-pro-4x4';

const IN = 25.4;
const S5 = {
  travel: [1237, 1237, 155],                    // 4x4: formatMM(1249-12), formatMM(165-10)
  foot: [60 * IN, 59 * IN, 23.25 * IN],         // 4x4 machine footprint X x Y x Z
  clear: 4 * IN,                                // table to Z axis, with the hybrid table
  slot: 102.6,                                  // T-slot spacing, centre to centre
  mdf: { w: 75, t: 18, len4: 1244.6, len2: 635, holes: [25.4, 423.4, 821.2, 1219.2] },
};
// Read off the spec page's dimensioned views (scale from the 62 x 65 in table outline), not
// published as numbers: bed top above the machine's feet, gantry rear behind the tool at home,
// X beam centre behind the tool.
const BED_ABOVE_FEET = 45, REAR = 222, BEAM_Y = 172;

const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

/** Frame dimensions for this travel (mm): the 4x4's frame around the travel, which is how the
 *  4x2 and 2x2 relate to it on the spec page (the frame grows with the travel). */
export function dims(travel = {}, info = {}) {
  const tx = +travel.X || S5.travel[0], ty = +travel.Y || S5.travel[1], tz = +travel.Z || S5.travel[2];
  const width = tx + (S5.foot[0] - S5.travel[0]);
  const depth = ty + (S5.foot[1] - S5.travel[1]);
  const deck = -S5.clear;
  const floor = deck - BED_ABOVE_FEET;
  const rear = REAR, front = REAR - depth, cx = -tx / 2;
  const strips = Math.max(2, Math.round((tx - 6) / S5.slot));
  const bedLen = Math.abs(ty - 1237) < 1 ? S5.mdf.len4 : Math.abs(ty - 623) < 1 ? S5.mdf.len2 : ty + 8;
  const top = floor + S5.foot[2];
  return {
    kind: 'router', model: info.model || 'Shapeoko 5 Pro', id,
    travel: { X: tx, Y: ty, Z: tz }, width, depth, front, rear, deck, floor, top, cx,
    beamY: BEAM_Y, railX: width / 2 - 96, strips, bedLen, bedRear: -5,
    slots: { pitch: S5.slot, x: Array.from({ length: strips - 1 }, (_, i) => cx + (i + 1 - strips / 2) * S5.slot) },
    // the whole machine in view (the scene fits this sphere)
    frame: { c: [cx, front + depth / 2 + 40, deck + 110], r: 0.46 * Math.hypot(width, depth, top - floor) },
    span: Math.max(width, depth, top - floor),
    chainLinks: Math.ceil((Math.PI * 40 + ty / 2 + 60) / 18),
  };
}

export function build(travel = {}, info = {}) {
  const d = dims(travel, info);
  const { cx, front, rear, depth, width, deck, floor: H0, railX, beamY, strips, bedLen, bedRear } = d;
  const cy = front + depth / 2;
  const root = new THREE.Group(), base = new THREE.Group(), gantry = new THREE.Group(),
    carriage = new THREE.Group(), slide = new THREE.Group(), router = new THREE.Group();
  root.name = 'Shapeoko 5 Pro';
  base.name = 'Side extrusions, Y screws and hybrid table';
  gantry.name = 'Gantry: X beam, rails and X screw (moves in Y)';
  carriage.name = 'X carriage and HDZ (moves in X)';
  slide.name = 'Z plate (moves in Z)';
  router.name = '65 mm router';
  root.add(base, gantry);
  gantry.add(carriage);
  carriage.add(slide);
  slide.add(router);

  const black = mat(0x1c1f23, 0.3, 0.5), satin = mat(0x2a2e34, 0.35, 0.45),
    steel = mat(0xa9b2bc, 0.8, 0.3), alu = mat(0xc3cad2, 0.65, 0.35), glint = mat(0xe2e6eb, 0.75, 0.2),
    motorBody = mat(0x16191d, 0.2, 0.6), slotDark = mat(0x30353b, 0.3, 0.6),
    mdf = mat(0xc8a274, 0.02, 0.9), hole = mat(0x5a4632, 0.05, 0.9), green = mat(0x58c94a, 0.1, 0.5),
    rubber = mat(0x15171a, 0.05, 0.85), raw = mat(0x8c98a4, 0.7, 0.38);

  function motor(parent, x, y, z, axis, len = 76) {   // NEMA 23 frame, shaft along `axis`
    const g = new THREE.Group();
    parent.add(g);
    g.position.set(x, y, z);
    if (axis === 'x') g.rotation.y = Math.PI / 2;
    if (axis === 'y') g.rotation.x = Math.PI / 2;
    box(g, motorBody, 0, 0, 0, 56, 56, len - 14);
    for (const s of [-1, 1]) box(g, raw, 0, 0, s * (len / 2 - 3.5), 57, 57, 7);
    cyl(g, steel, 0, 0, len / 2 + 6, 4, 12);
    return g;
  }
  // HG-15 rail (15 wide, 12.5 high) along x, y or z
  function rail(parent, axis, x, y, z, len, up = 'z') {
    if (axis === 'y') box(parent, steel, x, y, z, 15, len, 12.5);
    else if (axis === 'z') box(parent, steel, x, y, z, 15, 12.5, len);   // on a vertical face, upright
    else if (up === 'z') box(parent, steel, x, y, z, len, 15, 12.5);
    else box(parent, steel, x, y, z, len, 12.5, 15);   // on a vertical face (facing -y)
  }

  // ---------------------------------------------------------------- base (still)
  for (const s of [-1, 1]) {
    const rx = cx + s * railX;
    // side extrusion and its HG-15 rail on top
    box(base, black, rx, cy, H0 + 55, 80, depth - 40, 110);
    for (const z of [H0 + 25, H0 + 55, H0 + 85]) box(base, slotDark, rx - s * 40.3, cy, z, 1, depth - 44, 6);
    rail(base, 'y', rx, cy, H0 + 110 + 6.25, depth - 60);
    // Y ball screw outboard (16 mm, 20 mm lead), its end blocks, motor at the rear
    const sx = rx + s * 52;
    cyl(base, steel, sx, cy - 10, H0 + 54, 8, depth - 150, 'y', 16);
    for (let k = 0; k < 40; k++) cyl(base, glint, sx, front + 90 + k * (depth - 170) / 40, H0 + 54, 8.4, 1.2, 'y', 12);
    for (const y of [front + 68, rear - 98]) box(base, black, sx, y, H0 + 54, 40, 24, 46);
    motor(base, sx, rear - 50, H0 + 54, 'y', 70);
    // shelf carrying the Y cable chain above the screw (on brackets, so the screw stays in view)
    box(base, satin, rx + s * 80, cy, H0 + 98, 34, depth - 60, 4);
    for (const f of [0.08, 0.5, 0.92]) box(base, black, rx + s * 58, front + 20 + f * (depth - 40), H0 + 90, 44, 12, 14);
    // end caps (front), with the C mark on the right one
    box(base, black, rx + s * 8, front + 30, H0 + 60, 112, 60, 120);
    box(base, black, rx + s * 8, rear - 16, H0 + 60, 112, 32, 120);
    if (s > 0) box(base, green, rx + 44, front - 0.6, H0 + 92, 18, 1, 22);
  }
  // hybrid table: aluminium base, extrusion lips with T-slots between the MDF strips
  const bedCy = bedRear - bedLen / 2, pitch = 2 * (cx + railX - 40 - cx); // inner span between rails
  const tableW = strips * S5.slot + (S5.slot - S5.mdf.w);
  box(base, alu, cx, bedCy, H0 + (BED_ABOVE_FEET - 26) / 2, Math.min(tableW, pitch), bedLen, BED_ABOVE_FEET - 26);
  for (let i = 0; i <= strips; i++) {
    const x = cx + (i - strips / 2) * S5.slot;
    for (const s of [-1, 1]) box(base, alu, x + s * 8.9, bedCy, deck - 0.5 - 9, 9.8, bedLen, 18);
    box(base, slotDark, x, bedCy, deck - 9 - 3, 8, bedLen, 6);
  }
  for (let i = 0; i < strips; i++) {
    const x = cx + (i + 0.5 - strips / 2) * S5.slot;
    box(base, mdf, x, bedCy, deck - S5.mdf.t / 2, S5.mdf.w, bedLen, S5.mdf.t);
    const holes = bedLen > 1000 ? S5.mdf.holes : [25.4, 317.5, 609.6];
    for (const h of holes) cyl(base, hole, x, bedRear - h, deck + 0.2, 5.5, 0.4, 'z', 14);
  }
  // BitSetter, front right beside the bed
  cyl(base, black, cx + railX - 58, front + 130, deck + 4, 17, 30, 'z', 24);
  cyl(base, glint, cx + railX - 58, front + 130, deck + 19.4, 9, 1.2, 'z', 18);

  // ---------------------------------------------------------------- gantry (moves in Y)
  const gy0 = beamY - 150, gy1 = beamY + 50, gcy = (gy0 + gy1) / 2;
  const beamLen = 2 * (railX + 44) - 14;
  for (const s of [-1, 1]) {
    const rx = cx + s * railX, px = rx + s * 44;
    for (const y of [gy0 + 40, gy1 - 40]) box(gantry, satin, rx, y, H0 + 110 + 12.5 + 10, 34, 60, 20);   // rail blocks
    box(gantry, black, rx + s * 12, gcy, H0 + 149, 100, gy1 - gy0, 12);              // carriage plate
    box(gantry, black, px, gcy, H0 + 210, 14, gy1 - gy0, 160);                       // end plate
    box(gantry, black, rx + s * 52, gcy - 30, H0 + 70, 40, 70, 66);                  // screw nut housing
  }
  box(gantry, black, cx, beamY, H0 + 223, beamLen, 80, 138);                         // X beam
  for (const s of [-1, 1]) for (const dz of [-45, 0, 45]) box(gantry, slotDark, cx, beamY + 40.3, H0 + 223 + dz, beamLen - 4, 1, 6);
  const railFace = beamY - 40;
  for (const z of [H0 + 180, H0 + 268]) rail(gantry, 'x', cx, railFace - 6.25, z, beamLen - 40, 'y');
  cyl(gantry, steel, cx, railFace - 16, H0 + 224, 8, beamLen - 120, 'x', 16);           // X ball screw
  for (let k = 0; k < 60; k++) cyl(gantry, glint, cx - (beamLen - 140) / 2 + k * (beamLen - 140) / 60, railFace - 16, H0 + 224, 8.4, 1.2, 'x', 12);
  for (const s of [-1, 1]) box(gantry, black, cx + s * (beamLen / 2 - 50), railFace - 16, H0 + 224, 26, 36, 46);
  motor(gantry, cx + beamLen / 2 + 45, railFace - 16, H0 + 224, 'x', 76);             // X motor, right end
  box(gantry, satin, cx, beamY, H0 + 294, beamLen - 20, 76, 4);                         // chain tray
  box(gantry, satin, cx, beamY + 38, H0 + 306, beamLen - 20, 3, 24);

  // ---------------------------------------------------------------- X carriage + HDZ (moves in X)
  for (const sx of [-48, 48]) for (const z of [H0 + 180, H0 + 268]) box(carriage, satin, sx, railFace - 22.5, z, 40, 20, 34);
  box(carriage, black, 0, railFace - 38, H0 + 312, 170, 10, 330);                       // carriage plate
  box(carriage, black, 0, 73, H0 + 312, 165, 32, 317);                                   // HDZ housing
  for (const sx of [-58, 58]) rail(carriage, 'z', sx, 56, H0 + 312, 300) ;
  motor(carriage, 0, 73, H0 + 312 + 158 + 38, 'z', 76);                                // Z motor on top
  for (const s of [-1, 1]) {                                                           // chain brackets
    box(carriage, satin, s * 50, beamY - 8 + (s < 0 ? -18 : 18), H0 + 380, 14, 30, 10);
    box(carriage, satin, s * 50, railFace - 20, H0 + 380, 14, 60, 10);
  }

  // ---------------------------------------------------------------- Z plate + router (moves in Z)
  box(slide, black, 0, 51, 160, 125, 12, 240);                                          // Z plate
  box(slide, black, 0, 39, 150, 104, 16, 56);                                            // clamp block
  cyl(slide, black, 0, 0, 150, 41, 52, 'z', 40);                                         // 65 mm mount
  // a 65 mm trim router; the tool tip is the router's local origin
  cyl(router, satin, 0, 0, 140, 32.5, 190, 'z', 40);
  for (const z of [62, 120, 205]) cyl(router, glint, 0, 0, z, 33, 2, 'z', 40);
  cyl(router, rubber, 0, 0, 248, 34, 28, 'z', 40);
  cyl(router, satin, 0, 0, 266, 26, 8, 'z', 32);
  const nose = new THREE.CylinderGeometry(30, 18, 16, 32);
  nose.rotateX(Math.PI / 2);
  addMesh(router, nose, raw, 0, 0, 37);
  cyl(router, black, 0, 0, 25, 12, 10, 'z', 24);
  cyl(router, raw, 0, 0, 18, 8, 6, 'z', 6);
  const toolGroup = new THREE.Group();
  router.add(toolGroup);
  function setTool(tool) {
    toolGroup.clear();
    const dia = tool && tool.dia > 0 ? Math.min(25, tool.dia) : 6.35;
    if (tool && tool.kind === 'vee') {
      const angle = ((tool.angle || 90) * Math.PI) / 180;
      const len = clamp(dia / 2 / Math.tan(angle / 2), 1, 14);
      cyl(toolGroup, raw, 0, 0, (len + 16) / 2, dia / 2, 16 - len, 'z', 18);
      const cone = new THREE.ConeGeometry(dia / 2, len, 24);
      cone.rotateX(-Math.PI / 2);
      addMesh(toolGroup, cone, glint, 0, 0, len / 2);
    } else {
      cyl(toolGroup, raw, 0, 0, 12, dia / 2, 8, 'z', 18);
      cyl(toolGroup, glint, 0, 0, 4.5, dia / 2, 9, 'z', 18);
      box(toolGroup, slotDark, 0, 0, 4.5, dia * 0.9, 0.8, 9).rotation.z = 0.7;
    }
  }

  // ---------------------------------------------------------------- cable chains
  // A chain lies along `axis` from its fixed end, bends up through a half circle and returns on
  // top to its moving end; links keep their spacing and the bend shifts half the moving end's
  // travel (as machine3d.js's chains).
  function chain(parent, axis, fixed, cross, level, direction, radius, count) {
    const group = new THREE.Group();
    parent.add(group);
    group.position.set(axis === 'x' ? fixed : cross, axis === 'x' ? cross : fixed, level);
    group.rotation.z = (axis === 'y' ? Math.PI / 2 : 0) + (direction === 1 ? 0 : Math.PI);
    const step = 18, total = count * step, arc = Math.PI * radius, links = [];
    for (let i = 0; i < count; i++) {
      const link = new THREE.Group();
      group.add(link);
      links.push(link);
      box(link, black, 0, 0, 0, step - 0.4, 30, 18);
      cyl(link, satin, 5, 0, 0, 4, 32, 'y', 8);
    }
    return end => {
      const straight = (total - arc + direction * (end - fixed)) / 2;
      for (let i = 0; i < count; i++) {
        const t = (i + 0.5) * step - straight, ang = clamp(t / radius, 0, Math.PI);
        links[i].position.set(straight + Math.min(t, 0) + radius * Math.sin(ang) - Math.max(0, t - arc), 0, radius * (1 - Math.cos(ang)));
        links[i].rotation.y = -ang;
      }
    };
  }
  const xCount = Math.ceil((Math.PI * 40 + d.travel.X / 2 + 80) / 18);
  const chainX1 = chain(gantry, 'x', cx - 50, beamY - 18, H0 + 305, -1, 40, xCount),
    chainX2 = chain(gantry, 'x', cx + 50, beamY + 18, H0 + 305, 1, 40, xCount);
  const chainsY = [-1, 1].map(s => chain(base, 'y', cy + 40, cx + s * (railX + 80), H0 + 110, 1, 45, d.chainLinks));

  for (const node of [base, gantry, carriage, slide, router]) batch(node);
  setTool(null);

  function setTip(pt) {
    const [x, y, z] = pt;
    gantry.position.y = y;
    carriage.position.x = x;
    slide.position.z = z;
    chainX1(x - 50);
    chainX2(x + 50);
    for (const run of chainsY) run(y + gcy);
  }
  setTip([cx, -d.travel.Y / 2, -20]);
  return { root, dims: d, gantry, carriage, slide, router, setTip, setTool, workOffset: () => [0, 0, 0] };
}
