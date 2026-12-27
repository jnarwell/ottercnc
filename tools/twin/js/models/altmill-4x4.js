// The Sienci AltMill (MK2; sizes 2x4, 4x4, 4x8) as a three.js model: the steel legs, the crossbeams with
// the MDF table surface and wasteboard, two Y rails on their end plates with the Y ball screws and
// motors at the back, the gantry (two Y plates and the X extrusion, moves in Y), the Z housing (moves
// in X) and the spindle slide (moves in Z) with the 80 mm spindle, the drag chains, the SLB-EXT box and
// the e-stop. A picture of the machine, not its collision model.
//
// Geometry: Sienci's published drawings of the machine, which are drawn from its Onshape CAD ("MK2
// 4x4 Key Dimensions", sienci.com/wp-content/uploads/2025/01/MK2-4x4-Key-Dimensions.pdf; "MK2 2x4 Key
// Dimensions", .../2024/12/MK2-2x4-Key-Dimensions.pdf; "AltMill Table Leg Dimensions"; the 4x8
// drawings, resources.sienci.com/wp-content/uploads/2025/10/4x8-dimensions-V2.pdf), read 2026-12-27:
// frame 59.17 x 57.95 in (4x4; 34.33 in deep for the 2x4, 113.8 in for the 4x8), 62.98 in over the X
// motor, 62.07 in over the Y motors, 24.8 in from the bottom of the end plates to the top of the Z
// motor, 6.25 in from the crossbeams to the underside of the X extrusion, crossbeams on 13.96 in
// centres (16.1 in on the 2x4), table top 33.8 in above the floor, legs 40.56 in apart inside at the
// top and 55.3 in outside at the feet. Parts the drawings do not dimension were scaled off them (about
// +-5 mm). Ball screws (16 mm X/Y, 12 mm Z), 15 mm rails, NEMA 23 motors and the 80 mm spindle mount
// from Sienci's specification pages. Colours from Sienci's Onshape document "AltMill MK2 4x4 CNC" as
// it renders. The CAD and drawings are Sienci Labs' and published under Creative Commons BY-SA
// (resources.sienci.com/view/am-open-source/); this model is built from their dimensions, not from
// the CAD's geometry, and is credited to "Sienci Labs, AltMill MK2, CC BY-SA". Sources:
// docs/machines/altmill-4x4/SOURCES.md.
//
// Frames (mm), as machine3d.js: machine coordinates, home 0 on every axis, travel negative, Z up. The
// tool tip is at world (X, Y, Z); X = 0 is the right end of travel, Y = 0 the back, Z = 0 the top
// (the AltMill itself homes to the back left; the drawing is the same either way). The bed is still,
// so workOffset() is zero. The wasteboard top is not tied to a machine Z by Sienci: it is drawn 10 mm
// above the bottom of Z travel, where the simulator puts it (sim.assumptions.bed_z in the preset).
import * as THREE from '../../vendor/three.module.js';
import { mat, addMesh, box, cyl, batch } from '../machine3d.js';

export const id = 'altmill-4x4';

const IN = 25.4;
const AM = {
  travel: [1260, 1248, 170], // gSender ALTMILL_DEFAULT $130-$132
  width: 59.17 * IN, // end plate to end plate (X)
  depth: 57.95 * IN, // frame, without the Y motors (Y)
  frontPast: 9, // the frame's front edge sits this far in front of the spindle at the front end of travel (scaled)
  motorBack: (62.07 - 57.95) * IN, // Y motors stick out behind the frame
  xMotorOut: (62.98 - 59.17) * IN, // X motor sticks out left of the frame
  beamUnder: 6.25 * IN, // crossbeam top to the underside of the X extrusion
  zMotorTop: (24.8 - 2.0) * IN, // crossbeam top to the top of the Z motor (end plates reach 2.0 in below it)
  tableH: 33.8 * IN, // floor to the crossbeam top (leg drawing)
  legGapTop: 40.56 * IN, // between the legs, inside, at the top
  legFeet: 55.3 * IN, // over the feet
};
const MDF = 0.75 * IN; // table surface and wasteboard: each a 3/4 in MDF sheet (am-mk2-wasteboard.md)
const BED_ABOVE_ZMIN = 10; // the simulator's bed fallback (simmachine/layout.py): 10 mm above the bottom of Z
const NUT_ABOVE_TIP = 27; // the collet nut's face this far above the tip (the drawn tool sticks out 26 mm)
const LIFT_4X8 = (29.6 - 24.8) * IN; // the 4x8 gantry stands this much taller (4x8 drawing, gantry view 29.6 in)

/** Frame dimensions for this travel (mm). */
export function dims(travel = {}, info = {}) {
  const tx = +travel.X || AM.travel[0], ty = +travel.Y || AM.travel[1], tz = +travel.Z || AM.travel[2];
  const big = ty > 2000; // the 4x8: rack and pinion Y, taller gantry
  const width = AM.width + (tx - AM.travel[0]);
  const depth = AM.depth + (ty - AM.travel[1]); // 2x4: 872 mm (drawn 34.33 in = 872); 4x8: 2885 (113.8 in = 2891)
  const cx = -tx / 2; // X travel centred between the end plates (drawn 119 and 114 mm from them)
  const front = -ty - AM.frontPast;
  const back = front + depth;
  const deck = -tz + BED_ABOVE_ZMIN; // wasteboard top
  const beamTop = deck - 2 * MDF; // crossbeam top
  const floor = beamTop - AM.tableH;
  const cy = (front + back) / 2;
  const pitch = ty < 1000 ? 16.1 * IN : 13.96 * IN; // crossbeam centres (2x4: 3 beams on 16.1 in)
  const beams = Math.max(2, Math.round((depth - 2.1 * IN) / pitch) + 1);
  return {
    kind: 'router', model: id, travel: { X: tx, Y: ty, Z: tz }, size: big ? '4x8' : ty < 1000 ? '2x4' : '4x4',
    width, depth, front, back, cx, cy, deck, beamTop, floor, pitch, beams,
    lift: big ? LIFT_4X8 : 0,
    edge: [cx - width / 2, cx + width / 2],
    frame: { c: [cx - 40, cy - 20, deck + 140], r: 0.5 * Math.hypot(width + 2 * AM.xMotorOut, depth + AM.motorBack) },
    span: Math.max(width + AM.xMotorOut, depth + AM.motorBack),
  };
}

// An extruded outline: points [u, v] in the plane normal to `axis`, thickness t, centred at `at`.
function slab(parent, material, points, t, axis, at) {
  const s = new THREE.Shape(points.map(([u, v]) => new THREE.Vector2(u, v)));
  const g = new THREE.ExtrudeGeometry(s, { depth: t, bevelEnabled: false });
  g.translate(0, 0, -t / 2);
  if (axis === 'x') g.applyMatrix4(new THREE.Matrix4().set(0, 0, 1, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1)); // (u, v) = (y, z)
  if (axis === 'y') g.rotateX(Math.PI / 2); // (u, v) = (x, z)
  return addMesh(parent, g, material, at[0], at[1], at[2]);
}

export function build(travel = {}, info = {}) {
  const d = dims(travel, info);
  const { cx, front, back, beamTop, floor, lift } = d;
  const [xl, xr] = d.edge;
  const H = (h) => beamTop + h; // height above the crossbeams
  const G = (h) => beamTop + lift + h; // gantry heights (raised on the 4x8)
  const root = new THREE.Group(), base = new THREE.Group(), gantry = new THREE.Group(),
    carriage = new THREE.Group(), slide = new THREE.Group(), spindle = new THREE.Group();
  root.name = 'Sienci AltMill';
  base.name = 'Legs, crossbeams, table, Y rails';
  gantry.name = 'Y plates and X extrusion';
  carriage.name = 'Z housing';
  slide.name = 'Spindle slide';
  spindle.name = '80 mm spindle';
  root.add(base, gantry);
  gantry.add(carriage);
  carriage.add(slide);
  slide.add(spindle);

  const black = mat(0x1c1e22, 0.3, 0.55), legMat = mat(0x232529, 0.35, 0.5), alu = mat(0xc6cbd1, 0.72, 0.3),
    aluDark = mat(0x9aa2ab, 0.7, 0.36), rail = mat(0xb4bac2, 0.85, 0.25), screw = mat(0xcfd4da, 0.85, 0.22),
    motorBody = mat(0x17191c, 0.2, 0.6), motorCap = mat(0x8d949c, 0.7, 0.35), mdf = mat(0xb48a5c, 0.02, 0.9),
    mdfEdge = mat(0x9c7449, 0.02, 0.92), chainMat = mat(0x141618, 0.05, 0.8), silver = mat(0xb9bfc6, 0.75, 0.3),
    rubber = mat(0x101214, 0.05, 0.85), red = mat(0xc22c24, 0.15, 0.5), yellow = mat(0xe9b821, 0.15, 0.5);

  // a closed-loop NEMA 23: 57 mm square body, the encoder and driver behind it, shaft forward (+axis)
  function nema23(parent, x, y, z, axis, sign = 1, len = 100) {
    const g = new THREE.Group();
    g.position.set(x, y, z);
    if (axis === 'x') g.rotation.y = sign * Math.PI / 2;
    if (axis === 'y') g.rotation.x = -sign * Math.PI / 2;
    if (axis === 'z' && sign < 0) g.rotation.x = Math.PI;
    parent.add(g);
    box(g, motorCap, 0, 0, -6, 57, 57, 10); // front flange
    box(g, motorBody, 0, 0, -11 - (len - 40) / 2, 57, 57, len - 40); // body
    box(g, black, 0, 0, -len + 14, 60, 60, 28); // encoder and driver cover
    cyl(g, aluDark, 0, 0, 2, 19, 6, 'z', 24);
    for (const o of g.children.slice()) o.userData.solo = true; // moved by the group, not merged
    return g;
  }

  // ---------------------------------------------------------------- base
  // legs: front and back, under the outer crossbeams; outer edge 58 mm inside the end plates, 175 mm
  // wide at the top, tapering inside to 73 mm at 16 in down and 47 mm at the floor (leg drawing)
  const legT = 60;
  const legTop = -53, legKnee = -9.9 * IN, legNarrow = -16 * IN;
  for (const [y] of [[front + 30], [back - 30]]) {
    for (const s of [-1, 1]) {
      const xo = s < 0 ? xl + 58 : xr - 58; // outer edge
      const w = (v) => s * v; // inward is -s
      const pts = [[0, legTop], [0, -AM.tableH + 15], [-w(47), -AM.tableH + 15], [-w(73), legNarrow],
        [-w(175), legKnee], [-w(175), legTop]];
      slab(base, legMat, pts, legT, 'y', [xo, y, beamTop]);
      cyl(base, rubber, xo - w(24), y, floor + 7, 30, 14, 'z', 24); // levelling foot
      cyl(base, aluDark, xo - w(24), y, floor + 19, 8, 12, 'z', 12);
    }
  }
  // crossbeams (silver extrusions) on the drawing's pitch, the table surface and wasteboard on them
  const between = d.width - 2 * 83; // inside the Y rails
  for (let i = 0; i < d.beams; i++) {
    const y = back - 1.05 * IN - i * d.pitch;
    if (y < front + 20) break;
    box(base, alu, cx, y, H(-25), between, 40, 50);
    box(base, aluDark, cx, y - 20.3, H(-25), between - 6, 0.6, 8);
  }
  const tableW = 51.75 * IN; // table surface 34.3 x 51.75 in on the 2x4 (am-mk2-wasteboard.md); same width here
  const tableD = d.depth - 20;
  box(base, mdf, cx, (front + back) / 2, H(MDF / 2), tableW, tableD, MDF - 0.6);
  box(base, mdfEdge, cx, (front + back) / 2, H(MDF * 1.5 - 0.3), tableW - 2, tableD - 2, MDF - 0.6);
  // the cutting area, lightly marked on the wasteboard (a separate plane above it: no z-fight)
  const area = new THREE.Mesh(new THREE.PlaneGeometry(d.travel.X, d.travel.Y),
    new THREE.MeshStandardMaterial({ color: 0xc29a6c, roughness: 0.95, metalness: 0 }));
  area.position.set(cx, -d.travel.Y / 2, d.deck + 0.05);
  area.receiveShadow = true;
  area.userData.solo = true;
  base.add(area);

  // Y rails: an extrusion open to the outside, the 15 mm guide on top, the ball screw in the outer channel
  const yLen = d.depth - 24;
  const ry = (front + back) / 2;
  for (const s of [-1, 1]) {
    const e = s < 0 ? xl : xr, inw = -s; // the frame edge and the inward direction
    const at = (o) => e + inw * o; // a point o mm inside the edge
    box(base, alu, at(72), ry, H(0), 22, yLen, 96); // inner wall
    box(base, alu, at(47), ry, H(40), 72, yLen, 16); // top flange
    box(base, alu, at(47), ry, H(-40), 72, yLen, 16); // bottom flange
    box(base, rail, at(55), ry, H(55), 15, yLen - 30, 14); // HGR15 guide
    cyl(base, screw, at(37), ry, H(-15), 8, yLen - 40, 'y', 14); // 16 mm ball screw
    // end plates (black), with the screw's bearing
    for (const [y, dir] of [[front + 5, 1], [back - 5, -1]]) {
      const u0 = 0, u1 = 121 * inw, u2 = 300 * inw;
      const pts = s < 0 ? [[u0, -51], [u2, -51], [u2, 4], [u1, 4], [u1, 61], [u0, 61]]
        : [[u0, -51], [u0, 61], [u1, 61], [u1, 4], [u2, 4], [u2, -51]];
      slab(base, black, pts, 10, 'y', [e, y, beamTop]);
      cyl(base, aluDark, at(37), y - dir * 6, H(-15), 16, 3, 'y', 20);
    }
    // the Y motor at the back, on the rear end plate
    nema23(base, at(37), back + 2, H(-15), 'y', -1, AM.motorBack - 6);
  }
  // Y drag chain along the outside of the left rail (static run)
  box(base, chainMat, xl - 22, ry - d.depth * 0.18, H(30), 28, d.depth * 0.6, 34);
  // SLB-EXT box and e-stop on the front left leg's outer side (leg drawing)
  const legX = xl + 58;
  box(base, black, legX - 40, front + 62, H(-300), 70, 120, 170);
  box(base, aluDark, legX - 76, front + 62, H(-300), 1, 100, 150);
  box(base, yellow, legX - 34, front + 40, H(-150), 58, 70, 70);
  cyl(base, red, legX - 72, front + 40, H(-150), 20, 18, 'x', 24);

  // ---------------------------------------------------------------- gantry (moves in Y)
  // local y is measured from the spindle axis (back is +y): the X extrusion's front face 130 mm behind
  // it, 92 mm deep; Y plates from 8 mm in front of the axis to 230 mm behind (scaled off the top view)
  const beamY = 176, beamD = 92, beamZ0 = AM.beamUnder, beamZ1 = AM.beamUnder + 153;
  const beamL = d.width - 2 * 28;
  box(gantry, alu, cx, beamY, G((beamZ0 + beamZ1) / 2), beamL, beamD, beamZ1 - beamZ0);
  for (const z of [beamZ0 + 12, beamZ1 - 12]) box(gantry, rail, cx, beamY - beamD / 2 - 7, G(z), beamL - 20, 14, 15); // X guides
  for (const z of [beamZ0 + 50, beamZ0 + 103]) box(gantry, aluDark, cx, beamY - beamD / 2 - 0.4, G(z), beamL - 10, 1, 6);
  cyl(gantry, screw, cx, beamY - beamD / 2 - 12, G(beamZ0 + 77), 8, beamL - 30, 'x', 14); // X ball screw
  for (const s of [-1, 1]) {
    const e = s < 0 ? xl : xr, inw = -s;
    const px = e + inw * 14; // plate centre: flush with the end plates
    // vertical plate: wide at the guide blocks, narrowing to the extrusion
    slab(gantry, black, [[-8, 62], [230, 62], [230, beamZ1 + lift + 2], [110, beamZ1 + lift + 2], [-8, 160 + lift]], 14, 'x', [px, 0, beamTop]);
    box(gantry, black, e + inw * 50, 111, G(62 - lift + 6), 80, 238, 12); // flange on the guide blocks
    for (const y of [20, 200]) box(gantry, black, e + inw * 55, y, G(48 - lift), 34, 60, 24); // HGR15 blocks
    box(gantry, aluDark, e + inw * 37, 111, G(-15 - lift), 40, 46, 40); // ball nut block
    if (lift) box(gantry, black, px, 111, G(62 - lift / 2), 14, 200, lift); // the 4x8's riser
  }
  nema23(gantry, xl - AM.xMotorOut + 100, beamY - beamD / 2 - 12, G(beamZ0 + 77), 'x', 1, 96);
  box(gantry, chainMat, cx - beamL / 4, beamY + 10, G(beamZ1 + 16), beamL / 2, 34, 30); // X drag chain on top

  // ---------------------------------------------------------------- carriage (moves in X): Z housing
  // black shell 147 mm wide from 134 to 492 mm above the crossbeams, Z motor on top to 580 mm
  const hz0 = 134, hz1 = 492;
  slab(carriage, black, [[-73, hz0], [73, hz0], [73, hz1 - 40], [48, hz1], [-48, hz1], [-73, hz1 - 40]], 12, 'y', [0, 90, beamTop + lift]);
  for (const sx of [-73, 73]) box(carriage, black, sx, 72, G((hz0 + hz1) / 2), 6, 48, hz1 - hz0 - 30); // side walls
  for (const sx of [-50, 50]) box(carriage, rail, sx, 60, G((hz0 + hz1) / 2 + 20), 15, 12, hz1 - hz0 - 70); // Z guides
  for (const z of [beamZ0 + 12, beamZ1 - 12]) for (const sx of [-55, 55]) box(carriage, black, sx, beamY - beamD / 2 - 24, G(z), 50, 20, 30);
  box(carriage, aluDark, 0, beamY - beamD / 2 - 12, G(beamZ0 + 77), 44, 26, 34); // X ball nut
  cyl(carriage, screw, 0, 64, G((hz0 + hz1) / 2 + 30), 6, hz1 - hz0 - 60, 'z', 12); // 12 mm Z ball screw
  nema23(carriage, 0, 64, G(hz1 + 8), 'z', -1, AM.zMotorTop - hz1 - 8);

  // ---------------------------------------------------------------- slide (moves in Z; local z above the tip)
  box(slide, black, 0, 50, NUT_ABOVE_TIP + 170, 150, 10, 148); // slide plate on the Z guides
  for (const sx of [-50, 50]) for (const z of [125, 215]) box(slide, black, sx, 58, NUT_ABOVE_TIP + z - 25, 32, 10, 40);
  box(slide, black, 0, 30, NUT_ABOVE_TIP + 122, 120, 30, 48); // 80 mm spindle clamp
  box(slide, aluDark, 0, 48, NUT_ABOVE_TIP + 250, 30, 26, 24); // Z ball nut

  // ---------------------------------------------------------------- spindle: 80 mm, collet nut 27 mm above the tip
  const n0 = NUT_ABOVE_TIP;
  cyl(spindle, silver, 0, 0, n0 + 17, 17, 34, 'z', 6); // ER20 nut (hex)
  cyl(spindle, aluDark, 0, 0, n0 + 42, 26, 16, 'z', 32);
  cyl(spindle, silver, 0, 0, n0 + 160, 40, 220, 'z', 48); // 80 mm body
  cyl(spindle, black, 0, 0, n0 + 276, 36, 14, 'z', 40);
  box(spindle, black, 0, 30, n0 + 290, 24, 24, 26); // connector

  const toolGroup = new THREE.Group();
  spindle.add(toolGroup);
  const tipMark = new THREE.Object3D();
  tipMark.name = 'tool tip';
  spindle.add(tipMark);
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

  for (const node of [base, gantry, carriage, slide, spindle]) batch(node);
  setTool(null);

  function setTip(p) {
    const [x, y, z] = p;
    gantry.position.y = y;
    carriage.position.x = x;
    slide.position.z = z;
  }
  setTip([cx, -d.travel.Y / 2, 0]);
  return {
    root, gantry, carriage, slide, spindle, router: spindle, tip: tipMark, dims: d, setTip, setTool,
    workOffset: () => [0, 0, 0],
  };
}
