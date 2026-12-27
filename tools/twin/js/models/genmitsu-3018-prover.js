// The SainSmart Genmitsu 3018-PROVer V2 as a three.js model: the aluminium base frame, the bed plate on
// two Y rods (moves in Y), the two gantry side plates with the X rods and lead screw, the X carriage
// with the Z motor (moves in X), the spindle holder with the 775 spindle (moves in Z), the blue
// acrylic side baffles and the e-stop. A picture of the machine, not its collision model.
//
// Sizes: SainSmart's 3018-PROVer V2 user manual (part 101-60-3018PV2L, dated 2023-10-17; the
// "3018-PROVer V2 User Manual (PDF)" link on docs.sainsmart.com/article/appuv0ufmb-3018-prover-v-2),
// p.3 Specifications "Work Area 284 x 180 x 40 mm", "Overall Dimensions 425 x 353 x 301 mm",
// "Leadscrew ACME T8 ( 8mm ) Pitch: 2mm Lead:4mm", "Spindle Motor 775 motor", and its p.8 Dimensions
// render (425 mm wide, 353 mm deep, 301 mm to the top of the Z motor). Everything the manual does not
// dimension (plate sizes, rod heights, the bed plate) was scaled off that render, about +-10 mm.
// SainSmart publishes no CAD for this machine, so nothing here comes from vendor CAD. Sources:
// docs/machines/genmitsu-3018-prover/SOURCES.md.
//
// Frames (mm): machine coordinates, home 0 on every axis, travel negative, Z up. X = 0 is the right end
// of travel, Y = 0 the back, Z = 0 the top. The bed moves in Y and the gantry stands still, so the tool
// tip is at world (X, 0, Z) and the machine frame (the bed) sits at world (0, -Y, 0): workOffset() =
// (0, -Y, 0). The bed top is 10 mm above the bottom of Z travel (the simulator's own layout when a
// preset gives no bed height, simmachine/layout.py), since the spindle's height in its holder is the
// owner's choice. The V1 option (260 x 155 x 35 mm) draws the same frame with its travel.
import * as THREE from '../../vendor/three.module.js';
import { mat, addMesh, box, cyl, batch } from '../machine3d.js';

export const id = 'genmitsu-3018-prover';

const V2 = {
  travel: [284, 180, 40], // manual p.3 Work Area
  width: 425, // manual p.3 Overall Dimensions (X)
  depth: 353, // (Y)
  height: 301, // floor to the top of the Z motor
};
const BED_ABOVE_BOTTOM = 10; // simmachine/layout.py BED_ABOVE_BOTTOM: the bed 10 mm above the bottom of Z
const FRAME_BELOW = 72; // bed top above the floor (scaled off the p.8 render)

/** Frame dimensions for this travel (mm). */
export function dims(travel = {}, info = {}) {
  const tx = +travel.X || V2.travel[0], ty = +travel.Y || V2.travel[1], tz = +travel.Z || V2.travel[2];
  const width = V2.width + (tx - V2.travel[0]);
  const depth = V2.depth + (ty - V2.travel[1]);
  const cx = -tx / 2;
  // the gantry is at world y = 0; the bed travels from y = -ty (Y home) to +ty, so the frame is centred on it
  const front = -depth / 2, back = depth / 2;
  const deck = -tz + BED_ABOVE_BOTTOM;
  const floor = deck - FRAME_BELOW;
  return {
    kind: 'router', model: id, travel: { X: tx, Y: ty, Z: tz },
    width, depth, front, back, cx, deck, floor, height: V2.height,
    bedPlate: { w: tx + 16, d: ty + 30 }, // scaled: the plate a little larger than the travel
    movingTable: 'Y',
    frame: { c: [cx, 0, deck + 70], r: 0.62 * Math.hypot(width, depth + ty) },
    span: Math.max(width, depth + ty),
  };
}

export function build(travel = {}, info = {}) {
  const d = dims(travel, info);
  const { cx, deck, floor, front, back } = d;
  const tz = d.travel.Z;
  const F = (h) => floor + h; // height above the floor
  const root = new THREE.Group(), base = new THREE.Group(), table = new THREE.Group(),
    carriage = new THREE.Group(), slide = new THREE.Group(), spindle = new THREE.Group();
  root.name = 'Genmitsu 3018-PROVer V2';
  base.name = 'Base frame, gantry plates, X rods, baffles';
  table.name = 'Bed (moves in Y)';
  carriage.name = 'X carriage and Z motor';
  slide.name = 'Z spindle holder';
  spindle.name = '775 spindle';
  root.add(base, table);
  base.add(carriage);
  carriage.add(slide);
  slide.add(spindle);

  const blue = mat(0x1f6fb5, 0.55, 0.35), blueDark = mat(0x174f86, 0.5, 0.4), alu = mat(0xc4cad1, 0.75, 0.28),
    rod = mat(0xd9dee3, 0.9, 0.18), screw = mat(0xb4bac1, 0.85, 0.25), black = mat(0x16181b, 0.15, 0.6),
    motorCap = mat(0x8d949c, 0.7, 0.35), red = mat(0xc22c24, 0.15, 0.5), brass = mat(0xb8904a, 0.7, 0.35),
    white = mat(0xe8eaec, 0.05, 0.6);
  const acrylic = new THREE.MeshStandardMaterial({ color: 0x2a6fd0, transparent: true, opacity: 0.28, roughness: 0.15, metalness: 0, depthWrite: false });

  function nema17(parent, x, y, z, axis, len = 40) {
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

  // ---- base: two side extrusions and the front and back ones (20 x 40), feet, the Y rods and screw
  const sideX = [cx - d.width / 2 + 28, cx + d.width / 2 - 52]; // under the gantry plates (scaled)
  // the frame proper: the 353 mm overall depth includes the Y handwheel in front and the Y motor behind
  const fy0 = front + 24, fy1 = back - 40, fyc = (fy0 + fy1) / 2, fd = fy1 - fy0;
  for (const x of sideX) {
    box(base, blue, x, fyc, F(30), 20, fd, 40);
    for (const y of [fy0 + 18, fy1 - 18]) cyl(base, black, x, y, F(4), 8, 8, 'z', 16); // feet
  }
  const midX = (sideX[0] + sideX[1]) / 2, spanX = sideX[1] - sideX[0] + 20;
  for (const y of [fy0 + 10, fy1 - 10]) box(base, blue, midX, y, F(30), spanX, 20, 40);
  // front label plate and the Y handwheel at the front (p.8 render)
  box(base, white, midX - 90, fy0 - 0.6, F(33), 80, 1, 26);
  cyl(base, alu, cx, fy0 - 12, F(30), 15, 22, 'y', 28);
  for (const sx of [-70, 70]) cyl(base, rod, cx + sx, fyc, F(40), 5, fd - 30, 'y', 16); // Y rods
  cyl(base, screw, cx, fyc, F(36), 4, fd - 30, 'y', 12); // Y lead screw (T8)
  nema17(base, cx, fy1 + 18, F(36), 'y');

  // ---- gantry: two side plates with the X rods and screw, X motor and knob outside the right plate
  const plateY0 = -32, plateY1 = 62, plateTop = deck + 182;
  for (const x of sideX) {
    const w = plateY1 - plateY0;
    box(base, blue, x, (plateY0 + plateY1) / 2, (F(50) + plateTop) / 2, 10, w, plateTop - F(50));
    box(base, blueDark, x, (plateY0 + plateY1) / 2, plateTop + 2, 12, w + 2, 4);
  }
  const rodY = 40, rodZ = [deck + 90, deck + 150], screwZ = deck + 120;
  const span = sideX[1] - sideX[0];
  for (const z of rodZ) cyl(base, rod, midX, rodY, z, 5, span, 'x', 16);
  cyl(base, screw, midX, rodY, screwZ, 4, span, 'x', 12);
  nema17(base, sideX[1] + 26, rodY, screwZ, 'x');
  cyl(base, alu, sideX[1] + 58, rodY, screwZ, 13, 18, 'x', 24); // X handwheel
  // e-stop on the right plate, below the X motor (p.8 render)
  cyl(base, black, sideX[1] + 10, rodY - 30, deck + 72, 14, 10, 'x', 24);
  cyl(base, red, sideX[1] + 18, rodY - 30, deck + 72, 11, 10, 'x', 24);
  // blue acrylic baffles: quarter-round panels outside both plates, high at the gantry, low at the front
  for (const [i, x] of sideX.entries()) {
    const s = new THREE.Shape();
    const y0 = fy0 + 8, y1 = plateY1, z0 = F(48), z1 = plateTop - 6;
    s.moveTo(y0, z0); s.lineTo(y1, z0); s.lineTo(y1, z1);
    s.absarc(y1, z0, z1 - z0, Math.PI / 2, Math.PI * 0.92, false);
    s.lineTo(y0, z0);
    const g = new THREE.ExtrudeGeometry(s, { depth: 4, bevelEnabled: false, curveSegments: 18 });
    g.applyMatrix4(new THREE.Matrix4().set(0, 0, 1, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1));
    const m = addMesh(base, g, acrylic, x + (i ? 8 : -12), 0, 0);
    m.castShadow = false;
    m.renderOrder = 2;
  }

  // ---- table (moves in Y; built in machine coordinates, drawn at world y - Y): carriage under the plate
  const bp = d.bedPlate;
  const tcy = -d.travel.Y / 2;
  box(table, alu, cx, tcy, deck - 4, bp.w, bp.d, 8);
  for (let i = 1; i < 6; i++) for (let j = 1; j < 4; j++) // the plate's tapped holes, as dark dots
    cyl(table, black, cx - bp.w / 2 + (bp.w * i) / 6, tcy - bp.d / 2 + (bp.d * j) / 4, deck + 0.2, 2.5, 0.6, 'z', 10);
  for (const sx of [-70, 70]) for (const sy of [-45, 45]) box(table, blueDark, cx + sx, tcy + sy, F(44), 30, 34, 20); // bearing blocks
  box(table, brass, cx, tcy, F(38), 22, 18, 14); // Y nut

  // ---- carriage (moves in X): the block on the rods, Z motor on top, Z rods and screw
  const cy0 = rodY;
  box(carriage, blue, 0, cy0, (rodZ[0] + rodZ[1]) / 2, 74, 34, rodZ[1] - rodZ[0] + 40);
  box(carriage, brass, 0, cy0, screwZ, 20, 22, 18); // X nut
  box(carriage, blue, 0, cy0 - 26, rodZ[1] + 26, 74, 70, 8); // Z top plate
  box(carriage, blue, 0, cy0 - 26, rodZ[0] - 44, 74, 70, 8); // Z bottom plate
  for (const sx of [-26, 26]) cyl(carriage, rod, sx, cy0 - 26, (rodZ[0] + rodZ[1]) / 2 - 6, 4, rodZ[1] - rodZ[0] + 64, 'z', 12);
  cyl(carriage, screw, 0, cy0 - 26, (rodZ[0] + rodZ[1]) / 2, 4, rodZ[1] - rodZ[0] + 50, 'z', 12);
  // Z motor on top, its top at the drawn 301 mm with Z at home
  const motorTop = F(d.height);
  nema17(carriage, 0, cy0 - 26, motorTop - 20, 'z', 40);
  box(carriage, motorCap, 0, cy0 - 26, (rodZ[1] + 30 + motorTop - 40) / 2, 30, 30, motorTop - 40 - rodZ[1] - 30); // standoffs / coupler

  // ---- slide (moves in Z; local z = height above the tool tip): spindle holder block
  const holderZ = 86; // holder centre above the tip (scaled: collet nut 20 mm above the tip, 775 can above it)
  box(slide, blue, 0, 4, holderZ, 70, 56, 46);
  box(slide, blue, 0, 26, holderZ, 70, 14, 60);
  // ---- spindle: the 775 motor body in the holder, collet nut 20 mm above the tip
  cyl(spindle, motorCap, 0, 0, 13, 7, 10, 'z', 20); // ER11 nut
  const bodyTop = holderZ + 16, bodyLen = 67; // 775 can, about 42 x 67 mm (estimated, not published)
  cyl(spindle, alu, 0, 0, (18 + bodyTop - bodyLen) / 2, 6, bodyTop - bodyLen - 18, 'z', 20); // shaft extension
  cyl(spindle, alu, 0, 0, bodyTop - bodyLen / 2, 21, bodyLen, 'z', 36); // 775 body
  cyl(spindle, black, 0, 0, bodyTop + 3, 18, 6, 'z', 28);
  for (const sx of [-8, 8]) box(spindle, brass, sx, 0, bodyTop + 9, 3, 6, 8); // terminals

  const toolGroup = new THREE.Group();
  spindle.add(toolGroup);
  const tipMark = new THREE.Object3D();
  tipMark.name = 'tool tip';
  spindle.add(tipMark);
  function setTool(tool) {
    toolGroup.clear();
    const dia = tool && tool.dia > 0 ? Math.min(8, tool.dia) : 3.175; // ER11 takes up to 7 mm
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

  for (const node of [base, table, carriage, slide, spindle]) batch(node);
  setTool(null);

  let tip = [cx, -d.travel.Y / 2, 0];
  function setTip(p) {
    const [x, y, z] = p.map(Number);
    tip = [x, y, z];
    carriage.position.x = x;
    slide.position.z = z;
    table.position.y = -y;
  }
  setTip(tip);
  return {
    root, base, table, carriage, slide, spindle, tip: tipMark, dims: d, setTip, setTool,
    workOffset: () => [0, -tip[1], 0],
    toolWorld: () => [tip[0], 0, tip[2]],
  };
}
