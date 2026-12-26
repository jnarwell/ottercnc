// The Sienci LongMill MK2 30x30 as a three.js model: the 3/4 in MDF sheet it bolts to, two Y rails
// on their end plates and risers, the gantry (two Y plates and the X extrusion, moves in Y), the XZ
// plate (moves in X), the router mount (moves in Z) with a compact router, the lead screws, the
// motors, the drag chains, the control box and the e-stop. A picture of the machine, not its
// collision model.
//
// Sizes: Sienci's "LongMill MK2 30x30 Dimensions" drawing (rev 2, 1:10,
// sienci.com/wp-content/uploads/2021/12/LongMill-MK2-48x30-30x30-and-12x30-dimensions.pdf), read
// 2026-12-25: 44.48 in overall width, 42.94 in overall depth, 35.42 in between the feet, 16.72 in
// to the top of the Z motor, 5.48 in to the underside of the X extrusion, 4.49 in to the underside
// of the XZ plate, cutting area 32.28 x 34.17 in centred between the feet. Parts the drawing does
// not dimension were scaled off it (about +-5 mm). Plates 6.35 mm, NEMA 23 motors and 8 mm lead
// screws from Sienci's MK2 specifications (Sienci-Labs/Resources lmk2-mk2-specs.md). Colours from
// Sienci's own render (lmk2_knowcnc_Your-CNC-Assembly-View.png). Sienci publishes the LongMill MK2
// design under CC BY-SA 4.0 (Sienci-Labs/Resources lmk2-open-source.md); this model uses only the
// dimensions and is credited to "Sienci Labs, LongMill MK2, CC BY-SA 4.0". Sources:
// docs/machines/longmill-mk2-30x30/SOURCES.md.
//
// Frames (mm), as machine3d.js: machine coordinates, home 0 on every axis, travel negative, Z up.
// The tool tip is at world (X, Y, Z); X = 0 is the right end of travel, Y = 0 the back, Z = 0 the
// top. The bed is still, so workOffset() is zero. Other sizes (12x30, 48x30) stretch the frame by
// their travel difference.
import * as THREE from '../../vendor/three.module.js';
import { mat, addMesh, box, cyl, batch } from '../machine3d.js';

export const id = 'longmill-mk2-30x30';

const IN = 25.4;
const MK2 = {
  travel: [810, 855, 120], // gSender LONGMILL_MK2_30x30 $130-$132
  width: 44.48 * IN, // feet outer edge to feet outer edge (X)
  depth: 42.94 * IN, // rail ends, feet included (Y)
  feetGap: 35.42 * IN, // between the feet
  frontPast: 68, // the front feet sit this far in front of the front end of travel (scaled)
  beamUnder: 5.48 * IN, // bed to the underside of the X extrusion
  plateUnder: 4.49 * IN, // bed to the underside of the XZ plate
  top: 16.72 * IN, // bed to the top of the Z motor
};
const CLEAR_MM = 0.75 * IN; // collet 0.75 in above the bed with the mount at its lowest (Sienci's stiffness test setup)
const COLLET_ABOVE_TIP = 27; // the drawn tool sticks 26 mm out of the collet
const MDF = 0.75 * IN; // Sienci recommends one 3/4 in MDF sheet as mount and wasteboard (lmk2-table-mounting.md)

/** Frame dimensions for this travel (mm). */
export function dims(travel = {}, info = {}) {
  const tx = +travel.X || MK2.travel[0], ty = +travel.Y || MK2.travel[1], tz = +travel.Z || MK2.travel[2];
  const width = MK2.width + (tx - MK2.travel[0]);
  const depth = MK2.depth + (ty - MK2.travel[1]);
  const cx = -tx / 2;
  const front = -ty - MK2.frontPast;
  const back = front + depth;
  const foot = (width - (MK2.feetGap + (tx - MK2.travel[0]))) / 2; // foot width (X)
  const railX = width / 2 - foot / 2; // rail centre from cx
  // the bed top in machine Z: with the mount at its lowest (Z = -travel) the collet is CLEAR_MM up
  const deck = -tz - CLEAR_MM + COLLET_ABOVE_TIP;
  const cy = (front + back) / 2;
  return {
    kind: 'router', model: id, travel: { X: tx, Y: ty, Z: tz },
    width, depth, front, back, cx, deck, floor: deck - MDF, foot, railX,
    sheet: { x0: cx + width / 2 - 48 * IN, x1: cx + width / 2, y0: front, y1: front + 48 * IN },
    frame: { c: [cx - 60, cy - 30, deck + 130], r: 0.5 * Math.hypot(width + 260, depth) },
    span: Math.max(width, depth),
  };
}

// An extruded outline: points [u, v] in the plane normal to `axis`, thickness t, centred at `at`.
function slab(parent, material, points, t, axis, at) {
  const s = new THREE.Shape(points.map(([u, v]) => new THREE.Vector2(u, v)));
  const g = new THREE.ExtrudeGeometry(s, { depth: t, bevelEnabled: false });
  g.translate(0, 0, -t / 2);
  if (axis === 'x') g.applyMatrix4(new THREE.Matrix4().set(0, 0, 1, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1)); // (u, v) = (y, z)
  if (axis === 'y') g.rotateX(Math.PI / 2); // (u, v) = (x, z)
  const m = addMesh(parent, g, material, at[0], at[1], at[2]);
  return m;
}

export function build(travel = {}, info = {}) {
  const d = dims(travel, info);
  const { cx, deck, front, back, railX, foot } = d;
  const H = (h) => deck + h; // height above the bed
  const root = new THREE.Group(), base = new THREE.Group(), gantry = new THREE.Group(),
    carriage = new THREE.Group(), slide = new THREE.Group(), router = new THREE.Group();
  root.name = 'LongMill MK2';
  base.name = 'MDF sheet, Y rails and end plates';
  gantry.name = 'Y plates and X extrusion';
  carriage.name = 'XZ plate';
  slide.name = 'Z router mount';
  router.name = 'Router';
  root.add(base, gantry);
  gantry.add(carriage);
  carriage.add(slide);
  slide.add(router);

  const black = mat(0x1d2024, 0.35, 0.55), steel = mat(0x26292e, 0.55, 0.42),
    alu = mat(0xc9ced4, 0.72, 0.3), aluDark = mat(0x9aa2ab, 0.7, 0.36), screw = mat(0xb4bac1, 0.85, 0.25),
    delrin = mat(0x15171a, 0.05, 0.6), motorBody = mat(0x17191c, 0.2, 0.6), motorCap = mat(0x8d949c, 0.7, 0.35),
    mdf = mat(0xb48a5c, 0.02, 0.9), mdfEdge = mat(0x9c7449, 0.02, 0.92), rubber = mat(0x101214, 0.05, 0.85),
    teal = mat(0x1f88aa, 0.25, 0.45), red = mat(0xc22c24, 0.15, 0.5), yellow = mat(0xe9b821, 0.15, 0.5);

  function nema23(parent, x, y, z, axis, len = 76) {
    const g = new THREE.Group();
    g.position.set(x, y, z);
    if (axis === 'x') g.rotation.y = Math.PI / 2;
    if (axis === 'y') g.rotation.x = Math.PI / 2;
    parent.add(g);
    box(g, motorBody, 0, 0, 0, 57, 57, len - 14);
    box(g, motorCap, 0, 0, len / 2 - 5, 57, 57, 10);
    box(g, motorCap, 0, 0, -len / 2 + 4, 57, 57, 8);
    cyl(g, aluDark, 0, 0, -len / 2 - 2, 19, 3, 'z', 24);
    for (const o of g.children.slice()) o.userData.solo = true; // moved by the group, not merged
    return g;
  }

  // ---- base: the MDF sheet, the Y rails on end plates and risers, the Y screws and motors
  const sh = d.sheet;
  box(base, mdf, (sh.x0 + sh.x1) / 2, (sh.y0 + sh.y1) / 2, deck - MDF / 2 - 0.5, sh.x1 - sh.x0, sh.y1 - sh.y0, MDF - 1);
  box(base, mdfEdge, (sh.x0 + sh.x1) / 2, (sh.y0 + sh.y1) / 2, deck - MDF + 0.5, sh.x1 - sh.x0 + 0.6, sh.y1 - sh.y0 + 0.6, 1);
  // the cutting area, lightly marked on the sheet (1 mm proud of nothing: a separate plane, no z-fight)
  const area = new THREE.Mesh(new THREE.PlaneGeometry(d.travel.X, d.travel.Y),
    new THREE.MeshStandardMaterial({ color: 0xc29a6c, roughness: 0.95, metalness: 0 }));
  area.position.set(cx, -d.travel.Y / 2, deck + 0.05);
  area.receiveShadow = true;
  area.userData.solo = true;
  base.add(area);
  const railLen = back - front - 16;
  const railCy = (front + back) / 2;
  for (const side of [-1, 1]) {
    const rx = cx + side * railX;
    // custom MK2 Y extrusion: a top track for the V-wheels over two walls, the screw running between
    box(base, alu, rx, railCy, H(100), 64, railLen, 30);
    box(base, aluDark, rx, railCy, H(116), 30, railLen, 2);
    for (const w of [-1, 1]) box(base, alu, rx + w * 28, railCy, H(52), 7, railLen, 72);
    for (const w of [-1, 1]) for (const z of [70, 100]) box(base, aluDark, rx + w * 32.3, railCy, H(z), 1, railLen - 4, 4);
    // end plates (the drawing's feet): black, a little wider at the bottom
    for (const [y, dir] of [[front + 4, 1], [back - 4, -1]]) {
      const w0 = foot, w1 = foot * 0.78;
      slab(base, steel, [[-w0 / 2, 0], [w0 / 2, 0], [w1 / 2, 125], [-w1 / 2, 125]], 8, 'y', [rx, y, deck]);
      box(base, black, rx, y + dir * 22, H(3), foot, 44, 6); // flange screwed to the sheet
      cyl(base, aluDark, rx, y - dir * 4.5, H(79), 11, 2, 'y', 20); // the screw's bearing
    }
    for (const f of [0.3, 0.7]) box(base, black, rx, front + (back - front) * f, H(8), 80, 40, 16); // risers
    // the 8 mm lead screw and its motor at the back
    cyl(base, screw, rx, railCy, H(79), 4, railLen - 8, 'y', 12);
    nema23(base, rx, back + 30, H(79), 'y');
  }
  // drag chain tray along the left rail (static run of the Y chain)
  const chainX = cx - railX - 58;
  box(base, black, chainX, railCy - 60, H(118), 26, (back - front) * 0.5, 20);
  // control box (left of the machine) and e-stop (front left), placed as the drawing shows them
  const boxX = cx - d.width / 2 - 92;
  box(base, black, boxX, -0.44 * d.travel.Y, H(36), 148, 280, 72);
  box(base, aluDark, boxX, -0.44 * d.travel.Y, H(72.5), 120, 250, 1);
  box(base, yellow, boxX + 6, front + 70, H(28), 74, 74, 56);
  cyl(base, red, boxX + 6, front + 70, H(64), 18, 14, 'z', 24);

  // ---- gantry (moves in Y): Y plates riding the rails, X extrusion, X screw and motor
  const beamY = 123, beamD = 80, beamZ0 = MK2.beamUnder, beamZ1 = MK2.beamUnder + 106;
  const beamL = 2 * railX - 12;
  box(gantry, alu, cx, beamY, H((beamZ0 + beamZ1) / 2), beamL, beamD, beamZ1 - beamZ0);
  for (const z of [beamZ0 + 26, beamZ0 + 53, beamZ0 + 80]) box(gantry, aluDark, cx, beamY - beamD / 2 - 0.3, H(z), beamL - 4, 1, 5);
  for (const side of [-1, 1]) {
    const px = cx + side * railX;
    // Y plate: wide over the rail, narrowing up to the top of the extrusion (scaled off the drawing)
    slab(gantry, steel, [[beamY - 105, 64], [beamY + 95, 64], [beamY + 70, beamZ1 + 6], [beamY - 60, beamZ1 + 6], [beamY - 105, 170]],
      6.35, 'x', [px + side * 36, 0, deck]);
    for (const y of [beamY - 75, beamY + 65]) {
      cyl(gantry, delrin, px + side * 10, y, H(126), 12, 10, 'x', 18); // V-wheels on the track
      cyl(gantry, delrin, px + side * 10, y, H(85), 12, 10, 'x', 18);
    }
    // anti-backlash nut block under the plate, on the Y screw
    box(gantry, delrin, px, beamY - 10, H(79), 30, 34, 26);
  }
  cyl(gantry, screw, cx, beamY - beamD / 2 - 14, H(192), 4, beamL, 'x', 12);
  nema23(gantry, cx - railX - 82, beamY - beamD / 2 - 14, H(192), 'x');
  box(gantry, black, cx - railX - 40, beamY - beamD / 2 - 14, H(192), 6.35, 70, 70); // X motor mount
  // X drag chain tray on top of the extrusion
  box(gantry, black, cx - beamL / 4, beamY + 8, H(beamZ1 + 12), beamL / 2, 30, 22);

  // ---- carriage (moves in X): the XZ plate, its wheels, MGN12 rails, Z motor on top
  const plateY = 79, plateZ0 = MK2.plateUnder, plateZ1 = MK2.plateUnder + 218;
  slab(carriage, steel, [[-86, plateZ0 + 14], [-72, plateZ0], [72, plateZ0], [86, plateZ0 + 14], [86, plateZ1 - 22], [64, plateZ1], [-64, plateZ1], [-86, plateZ1 - 22]],
    6.35, 'y', [0, plateY, deck]);
  for (const sx of [-60, 60]) for (const z of [beamZ0 - 8, beamZ1 + 8]) cyl(carriage, delrin, sx, plateY + 12, H(z), 12, 10, 'y', 18);
  box(carriage, delrin, 0, beamY - beamD / 2 - 14, H(192), 36, 26, 30); // X anti-backlash nut
  for (const sx of [-42, 42]) box(carriage, aluDark, sx, plateY - 8, H((plateZ0 + plateZ1) / 2 + 10), 12, 8, 190);
  box(carriage, steel, 0, plateY - 30, H(plateZ1 + 3), 90, 66, 6.35); // top bracket
  nema23(carriage, 0, 68, H(MK2.top - 46), 'z', 88);
  cyl(carriage, screw, 0, plateY - 30, H((plateZ0 + plateZ1) / 2 + 20), 4, 180, 'z', 12); // Z screw

  // ---- slide (moves in Z; local z = height above the tool tip): the router mount
  box(slide, steel, 0, 66, 116, 118, 6.35, 152);
  for (const sx of [-42, 42]) for (const z of [70, 160]) box(slide, black, sx, 58, z, 27, 10, 34); // MGN12 blocks
  // clamp ring round the router, two bolts
  cyl(slide, steel, 0, 0, 82, 40, 44, 'z', 40);
  box(slide, steel, 0, 44, 82, 60, 24, 44);
  box(slide, delrin, 0, 66 - 26, 150, 30, 34, 26); // Z anti-backlash nut

  // ---- router: a compact router, collet 27 mm above the tool tip
  const c0 = COLLET_ABOVE_TIP;
  cyl(router, aluDark, 0, 0, c0 + 6, 13, 12, 'z', 24); // collet nut
  cyl(router, motorCap, 0, 0, c0 + 20, 22, 16, 'z', 32);
  cyl(router, teal, 0, 0, c0 + 105, 34, 150, 'z', 40);
  cyl(router, rubber, 0, 0, c0 + 192, 33, 24, 'z', 40);
  cyl(router, black, 0, 0, c0 + 208, 24, 8, 'z', 32);
  box(router, rubber, 0, -34, c0 + 150, 14, 6, 26); // switch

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
      cyl(toolGroup, screw, 0, 0, (len + 26) / 2, dia / 2, 26 - len, 'z', 18);
      const cone = new THREE.ConeGeometry(dia / 2, len, 24);
      cone.rotateX(-Math.PI / 2);
      addMesh(toolGroup, cone, alu, 0, 0, len / 2);
    } else {
      cyl(toolGroup, screw, 0, 0, 13, dia / 2, 26, 'z', 18);
    }
  }

  for (const node of [base, gantry, carriage, slide, router]) batch(node);
  setTool(null);

  function setTip(p) {
    const [x, y, z] = p;
    gantry.position.y = y;
    carriage.position.x = x;
    slide.position.z = z;
  }
  setTip([cx, -d.travel.Y / 2, 0]);
  return {
    root, gantry, carriage, slide, router, tip: tipMark, dims: d, setTip, setTool,
    workOffset: () => [0, 0, 0],
  };
}
