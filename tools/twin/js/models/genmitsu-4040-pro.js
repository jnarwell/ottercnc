// The SainSmart Genmitsu 4040-PRO as a three.js model: the front and rear floor profiles with the
// spoilboard frame and two MDF boards, the two raised Y modules on their teal end stands with the Y motors
// at the back, the X module (moves in Y) riding the Y sliders with its motor on the left, the Z module
// (moves in X) and the spindle holder with the 775 spindle (moves in Z), and the control box on the
// left. A picture of the machine, not its collision model.
//
// Sizes: SainSmart's 4040-PRO user manual (V3.0; the "4040-PRO User Manual (PDF)" link under Getting
// Started on docs.sainsmart.com/article/oq9mdxodpe-genmitsu-4040-pro-resource-page),
// p.3 Specifications "Work Area 400 x 400 x 80mm", "Overall Dimensions 674 x 664 x 333mm",
// "X&Y Axis ACME T10 (10mm), Pitch: 2mm, Lead: 4mm", "Z Axis ACME T8 (8mm), Pitch: 2mm, Lead: 4mm",
// "775Motor, 12V-24V, 9000RPM"; the module layout from the same manual's unboxing (p.4) and assembly
// renders (pp.14 and 18). SainSmart's resource page gives the extended footprints (4060 673 x 865,
// 6040 873 x 665, 6060 873 x 865 mm): the frame stretches by the extra travel. Heights the manual does
// not dimension were scaled off the renders, about +-10 mm. SainSmart publishes no CAD for this
// machine. Sources: docs/machines/genmitsu-4040-pro/SOURCES.md.
//
// Frames (mm): machine coordinates, home 0 on every axis, travel negative, Z up. X = 0 is the right end
// of travel, Y = 0 the back, Z = 0 the top. A gantry: the tool tip is at world (X, Y, Z) and the bed is
// still, so workOffset() is zero. The bed top is 10 mm above the bottom of Z travel (the simulator's own
// layout when a preset gives no bed height, simmachine/layout.py).
import * as THREE from '../../vendor/three.module.js';
import { mat, addMesh, box, cyl, batch } from '../machine3d.js';

export const id = 'genmitsu-4040-pro';

const PRO = {
  travel: [400, 400, 80], // manual p.3 Work Area
  width: 674, // manual p.3 Overall Dimensions (X)
  depth: 664, // (Y)
  height: 333, // floor to the top of the Z motor
};
const BED_ABOVE_BOTTOM = 10; // simmachine/layout.py BED_ABOVE_BOTTOM
const DECK_ABOVE_FLOOR = 42; // MDF top above the floor profiles' underside (scaled)
const FRONT_PAST = 96; // the front stands sit this far in front of the front end of travel (scaled)

/** Frame dimensions for this travel (mm). */
export function dims(travel = {}, info = {}) {
  const tx = +travel.X || PRO.travel[0], ty = +travel.Y || PRO.travel[1], tz = +travel.Z || PRO.travel[2];
  const width = PRO.width + (tx - PRO.travel[0]);
  const depth = PRO.depth + (ty - PRO.travel[1]);
  const cx = -tx / 2;
  const front = -ty - FRONT_PAST;
  const back = front + depth;
  const deck = -tz + BED_ABOVE_BOTTOM;
  const floor = deck - DECK_ABOVE_FLOOR;
  const railX = width / 2 - 52; // Y module centre from cx (the X motor sticks out on the left)
  const cy = (front + back) / 2;
  return {
    kind: 'router', model: id, travel: { X: tx, Y: ty, Z: tz },
    width, depth, front, back, cx: cx, deck, floor, railX, height: PRO.height,
    frame: { c: [cx - 20, cy - 20, deck + 90], r: 0.56 * Math.hypot(width + 160, depth) },
    span: Math.max(width, depth),
  };
}

export function build(travel = {}, info = {}) {
  const d = dims(travel, info);
  const { cx, deck, floor, front, back, railX } = d;
  const F = (h) => floor + h;
  const tz = d.travel.Z;
  const root = new THREE.Group(), base = new THREE.Group(), gantry = new THREE.Group(),
    carriage = new THREE.Group(), slide = new THREE.Group(), spindle = new THREE.Group();
  root.name = 'Genmitsu 4040-PRO';
  base.name = 'Floor profiles, spoilboard, Y modules';
  gantry.name = 'X module (moves in Y)';
  carriage.name = 'Z module (moves in X)';
  slide.name = 'Z spindle holder';
  spindle.name = '775 spindle';
  root.add(base, gantry);
  gantry.add(carriage);
  carriage.add(slide);
  slide.add(spindle);

  const teal = mat(0x2aa7c2, 0.35, 0.42), alu = mat(0xc9ced4, 0.72, 0.3), aluDark = mat(0x9aa2ab, 0.7, 0.36),
    rod = mat(0xd9dee3, 0.9, 0.18), screw = mat(0xb4bac1, 0.85, 0.25), black = mat(0x16181b, 0.15, 0.6),
    motorCap = mat(0x8d949c, 0.7, 0.35), mdf = mat(0xc9a77a, 0.02, 0.9), mdfEdge = mat(0xae8a5c, 0.02, 0.92),
    brass = mat(0xb8904a, 0.7, 0.35), red = mat(0xc22c24, 0.15, 0.5);

  function nema17(parent, x, y, z, axis, len = 48) {
    const g = new THREE.Group();
    g.position.set(x, y, z);
    if (axis === 'x') g.rotation.y = Math.PI / 2;
    if (axis === 'y') g.rotation.x = Math.PI / 2;
    parent.add(g);
    box(g, black, 0, 0, 0, 42, 42, len - 10);
    box(g, motorCap, 0, 0, len / 2 - 3, 42, 42, 6);
    box(g, motorCap, 0, 0, -len / 2 + 2, 42, 42, 4);
    for (const o of g.children.slice()) o.userData.solo = true;
    return g;
  }

  // ---- base: front and rear floor profiles, the spoilboard middle frame, two MDF boards
  const yIn0 = front + 30, yIn1 = back - 70; // the boards' front and back edges (scaled)
  for (const y of [front + 18, back - 58]) box(base, alu, cx, y, F(10), 2 * railX + 40, 36, 20);
  box(base, aluDark, cx, (yIn0 + yIn1) / 2, F(12), 40, yIn1 - yIn0, 24); // middle frame (T-track)
  const boardW = railX - 30;
  for (const s of [-1, 1]) {
    const bx = cx + s * (boardW / 2 + 22);
    box(base, mdf, bx, (yIn0 + yIn1) / 2, deck - 7.5, boardW, yIn1 - yIn0, 15);
    box(base, mdfEdge, bx, (yIn0 + yIn1) / 2, deck - 15.5, boardW + 0.6, yIn1 - yIn0 + 0.6, 1);
    for (let i = 1; i < 4; i++) for (let j = 1; j < 7; j++) // threaded-insert holes, as dark dots
      cyl(base, black, bx - boardW / 2 + (boardW * i) / 4, yIn0 + ((yIn1 - yIn0) * j) / 7, deck + 0.2, 3, 0.6, 'z', 10);
  }
  // the Y modules: an extrusion raised on teal end stands, the T10 screw inside, motor at the back
  const yTop = 150, yH = 78, yW = 46;
  for (const s of [-1, 1]) {
    const rx = cx + s * railX;
    box(base, alu, rx, (front + back - 40) / 2, F(yTop - yH / 2), yW, back - front - 80, yH);
    for (const z of [yTop - 20, yTop - 58]) box(base, aluDark, rx + s * (yW / 2 + 0.3), (front + back - 40) / 2, F(z), 1, back - front - 84, 5);
    for (const y of [front + 20, back - 60]) {
      box(base, teal, rx, y, F((yTop - yH + 4) / 2 + 2), yW + 16, 40, yTop - yH + 4); // stand
      box(base, teal, rx, y, F(3), yW + 40, 52, 6); // foot
    }
    cyl(base, screw, rx, (front + back - 40) / 2, F(yTop - 16), 5, back - front - 90, 'y', 14);
    nema17(base, rx, back - 16, F(yTop - 30), 'y');
  }
  // control box on the outside of the left Y module, front half (manual p.14 render)
  const boxX = cx - railX - yW / 2 - 30;
  box(base, black, boxX, front + 0.33 * (back - front), F(yTop - 45), 44, 0.42 * (back - front), 64);
  cyl(base, red, boxX, front + 0.1 * (back - front), F(yTop - 6), 9, 10, 'z', 20); // e-stop button

  // ---- gantry (moves in Y): Y sliders, the X module beam, X screw, motor on the left
  const beamY = 92, beamD = 56, beamZ0 = yTop + 26, beamH = 80; // beam centre 92 mm behind the tip (scaled)
  const beamL = 2 * railX + yW;
  for (const s of [-1, 1]) {
    const rx = cx + s * railX;
    box(gantry, teal, rx, beamY - 8, F(yTop + 13), yW + 14, 96, 26); // Y slider
    box(gantry, brass, rx, beamY - 8, F(yTop - 16), 22, 26, 16); // Y nut
    box(gantry, teal, rx, beamY, F(beamZ0 + beamH / 2), yW + 10, beamD + 12, beamH + 14); // X end block
  }
  box(gantry, alu, cx, beamY, F(beamZ0 + beamH / 2), beamL - 20, beamD, beamH);
  for (const z of [beamZ0 + 20, beamZ0 + 60]) box(gantry, aluDark, cx, beamY - beamD / 2 - 0.3, F(z), beamL - 24, 1, 5);
  cyl(gantry, screw, cx, beamY - beamD / 2 - 12, F(beamZ0 + beamH / 2), 5, beamL - 30, 'x', 14);
  for (const z of [beamZ0 + 12, beamZ0 + beamH - 12]) cyl(gantry, rod, cx, beamY - beamD / 2 - 12, F(z), 4, beamL - 30, 'x', 12);
  nema17(gantry, cx - railX - yW / 2 - 30, beamY, F(beamZ0 + beamH / 2), 'x');

  // ---- carriage (moves in X): the teal Z module plate, Z rails, Z motor on top
  const plateY = 38, plateZ0 = deck + 30, plateZ1 = F(PRO.height - 48);
  box(carriage, teal, 0, plateY, (plateZ0 + plateZ1) / 2, 96, 12, plateZ1 - plateZ0);
  box(carriage, teal, 0, plateY + 20, F(beamZ0 + beamH / 2), 70, 30, beamH + 10); // wraps the X screw
  box(carriage, brass, 0, beamY - beamD / 2 - 12, F(beamZ0 + beamH / 2), 24, 18, 20); // X nut
  for (const sx of [-34, 34]) cyl(carriage, rod, sx, plateY - 10, (plateZ0 + plateZ1) / 2, 4, plateZ1 - plateZ0 - 10, 'z', 12);
  cyl(carriage, screw, 0, plateY - 10, (plateZ0 + plateZ1) / 2, 4, plateZ1 - plateZ0 - 10, 'z', 12);
  box(carriage, teal, 0, plateY - 20, plateZ1 + 3, 96, 46, 6);
  nema17(carriage, 0, plateY - 20, F(PRO.height) - 24, 'z', 48);

  // ---- slide (local z = height above the tool tip): the 52 mm holder and its back plate
  const holderZ = 71; // holder centre above the tip (scaled: ER11 nut 20 mm above the tip, the 775 can above it)
  box(slide, teal, 0, plateY - 18, holderZ, 84, 10, 70);
  cyl(slide, teal, 0, 0, holderZ, 28, 40, 'z', 36);
  box(slide, teal, 0, -30, holderZ, 30, 18, 40); // clamp lugs
  // ---- spindle: 775 motor body in the holder, ER11 nut 20 mm above the tip
  const bodyTop = holderZ + 26, bodyLen = 67; // 775 can, about 42 x 67 mm (estimated, not published)
  cyl(spindle, motorCap, 0, 0, 13, 7, 10, 'z', 20);
  cyl(spindle, alu, 0, 0, (18 + bodyTop - bodyLen) / 2, 6, bodyTop - bodyLen - 18, 'z', 20);
  cyl(spindle, alu, 0, 0, bodyTop - bodyLen / 2, 21, bodyLen, 'z', 36);
  cyl(spindle, black, 0, 0, bodyTop + 3, 18, 6, 'z', 28);

  const toolGroup = new THREE.Group();
  spindle.add(toolGroup);
  const tipMark = new THREE.Object3D();
  tipMark.name = 'tool tip';
  spindle.add(tipMark);
  function setTool(tool) {
    toolGroup.clear();
    const dia = tool && tool.dia > 0 ? Math.min(8, tool.dia) : 3.175;
    if (tool && tool.kind === 'vee') {
      const angle = ((tool.angle || 30) * Math.PI) / 180;
      const len = Math.max(1, Math.min(14, dia / 2 / Math.tan(angle / 2)));
      cyl(toolGroup, screw, 0, 0, (len + 18) / 2, dia / 2, 18 - len, 'z', 16);
      const cone = new THREE.ConeGeometry(dia / 2, len, 20);
      cone.rotateX(-Math.PI / 2);
      addMesh(toolGroup, cone, alu, 0, 0, len / 2);
    } else {
      cyl(toolGroup, screw, 0, 0, 9, dia / 2, 18, 'z', 16);
    }
  }

  for (const node of [base, gantry, carriage, slide, spindle]) batch(node);
  setTool(null);

  function setTip(p) {
    const [x, y, z] = p.map(Number);
    gantry.position.y = y;
    carriage.position.x = x;
    slide.position.z = z;
  }
  setTip([cx, -d.travel.Y / 2, 0]);
  return {
    root, gantry, carriage, slide, spindle, tip: tipMark, dims: d, setTip, setTool,
    workOffset: () => [0, 0, 0],
  };
}
