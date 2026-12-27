// The Carbide 3D Shapeoko 3 (Standard, XL and XXL) as a three.js model, for the preset 'shapeoko-3'
// and its size options. The size comes from the travel: X travel over 600 mm is the XL / XXL frame
// (40 in X rail), Y travel over 600 mm the XXL (40 in Y rails).
//
// Carbide 3D publishes no current Shapeoko CAD ("We do not make Shapeoko CAD files available",
// Carbide FAQ, quoted in docs/machines/shapeoko-3/SOURCES.md). In 2015 Carbide posted 2D part drawings
// of the Shapeoko 3 marked CC BY-NC; nothing here is converted from them or from any CAD file: the
// model is drawn from the numbers on those drawings and in Carbide's assembly guides, each cited in
// SOURCES.md:
//   - rails: S3000 "85mm x 55mm x 600mm Custom Extrusion": body 80 x 55 mm, a 4 mm V-ridge on the top
//     and bottom of one face, end holes 40 x 65 mm apart; 600 mm (Standard and XL Y), 40 in (XL X, XXL);
//   - gantry plates: S3001 "210.5mm x 160mm x 10ga, Y-Axis Mount Plate": V-wheels at (13, 13), (147, 13),
//     (13, 120), (147, 120) mm, the X rail's end holes at (30..70, 122..187) mm, the motor opening at
//     about (114.5, 160) mm;
//   - footprint: 28.5 in (Standard), 44.8 in (XL) and 1137.73 mm (XXL drawing) wide; the frame depth is
//     the Y rail plus two 10 ga (3.42 mm) endplates (606.8 mm; 1022.83 mm on the XXL drawing);
//   - baseboards: S3_Wasteboard 717.55 x 580, S3_XL_Wasteboard 1041.40 x 580, S3_XXL two boards
//     1066.80 x 501.65, all 19.05 mm;
//   - the 2020 kits ship the Z-Plus carriage and the Carbide Compact Router (all three assembly guides),
//     drawn by the parts shared with the Shapeoko 4 model (shapeoko-parts.js);
//   - overall height 17.5 in (Standard guide). The XL and XXL guides say 18.5 in and 16.6 in.
// Not from any source (estimates from the guides' cover photos, said so in SOURCES.md): the bed height
// under the rails, the endplate outline, the feet, the controller box, the chain trays.
//
// Machine coordinates as machine3d.js: home 0 on every axis at back-right-top, travel negative, Z up;
// the gantry moves the tool, so workOffset() is zero. The X rail's centre sits at y 130, z 77 behind
// the tool, as in the Shapeoko 4 model, so the shared Z-Plus geometry carries over.
import * as THREE from '../../vendor/three.module.js';
import { addMesh, box, cyl, mat, batch } from '../machine3d.js';
import { palette, kit, zPlus, compactRouter, routerCord } from './shapeoko-parts.js';

export const id = 'shapeoko-3';

const IN = 25.4;
/** Carbide's numbers (mm); SOURCES.md gives each one's source. */
export const SO3 = Object.freeze({
  rail: { body: [55, 80], vee: 4, veeBase: 8, short: 600, long: 40 * IN }, // S3000; wiki B.O.M. 40 in
  plate: { y: 160, z: 210.5, t: 3.42, wheels: [[13, 13], [147, 13], [13, 120], [147, 120]], xRail: [22.5, 114.5], motor: [114.5, 160] }, // S3001
  width: { standard: 28.5 * IN, xl: 44.8 * IN, xxl: 1137.73 }, // guides (Standard, XL); XXL drawing
  board: { standard: [[717.55, 580]], xl: [[1041.4, 580]], xxl: [[1066.8, 501.65], [1066.8, 501.65]], t: 19.05 },
  height: 17.5 * IN, // Standard guide: 28.5 x 24 x 17.5 in
  travel: { standard: { X: 420, Y: 430, Z: 95 }, xl: { X: 830, Y: 430, Z: 95 }, xxl: { X: 830, Y: 850, Z: 95 } }, // Carbide's travel table (Z-Plus)
  belt: 9, // wiki B.O.M.: "current and upgrade kits are 9mm"
  controllerOut: 2.625 * IN, // wiki: the enclosure stands about 2 5/8 in proud of the extrusion it mounts on
});
const BEAM = 130, BZ = 77; // X rail centre behind and above the tool (the Shapeoko 4 model's frame)
const PLATE_Y0 = BEAM - 27.5 - SO3.plate.xRail[0]; // plate's front edge: the X rail's front face at plate x 22.5
const PLATE_Z0 = BZ - 40 - SO3.plate.xRail[1]; // plate's bottom edge: the X rail's body bottom at plate z 114.5
const WHEEL_DZ = SO3.plate.wheels[2][1] - SO3.plate.wheels[0][1]; // 107 mm between the rows of V-wheels on one rail
const YRAIL_Z = PLATE_Z0 + (SO3.plate.wheels[0][1] + SO3.plate.wheels[2][1]) / 2; // Y rail centre
const WHEEL_R = 12.2;
// estimate (photos): the baseboard just below the lowest Y-plate wheels
const DECK_Z = Math.floor(PLATE_Z0 + SO3.plate.wheels[0][1] - WHEEL_R - 3);
const ENDPLATE_LOW = DECK_Z - SO3.board.t - SO3.plate.t; // the endplate's bottom flange under the boards
const FOOT_Z = ENDPLATE_LOW - 20; // leveling feet (estimate)
const Z_MOTOR = FOOT_Z + SO3.height - 38; // the Z-Plus motor's centre at the published overall height

/** 'standard' | 'xl' | 'xxl' from the travel (mm). */
export function sizeOf(travel = {}) {
  const tx = +travel.X || SO3.travel.standard.X, ty = +travel.Y || SO3.travel.standard.Y;
  return ty > SO3.rail.short ? 'xxl' : tx > SO3.rail.short ? 'xl' : 'standard'; // a 600 mm rail cannot give 600 mm travel
}

/** Frame dimensions for this travel (mm). */
export function dims(travel = {}, info = {}) {
  const size = sizeOf(travel), t0 = SO3.travel[size];
  const tx = +travel.X || t0.X, ty = +travel.Y || t0.Y, tz = +travel.Z || t0.Z;
  const railX = size === 'standard' ? SO3.rail.short : SO3.rail.long;
  const railY = size === 'xxl' ? SO3.rail.long : SO3.rail.short;
  const width = SO3.width[size], depth = railY + 2 * SO3.plate.t;
  const cy = PLATE_Y0 + SO3.plate.y / 2 - ty / 2; // the gantry plates' sweep, centred on the rails
  const arc = Math.PI * 35;
  return {
    kind: 'router', model: id, size,
    width, depth, height: SO3.height,
    front: cy - depth / 2, baseFront: cy - railY / 2, baseRear: cy + railY / 2, plate: SO3.plate.t,
    deck: DECK_Z, foot: FOOT_Z, floor: FOOT_Z - 0.6, cx: -tx / 2, cy, railX, railY,
    travel: { X: tx, Y: ty, Z: tz },
    chains: size !== 'standard', // wiki B.O.M.: drag chains n/a on the Standard, two on XL / XXL
    chainLinksX: Math.ceil((arc + tx / 2 + railX / 2) / 18), chainLinksY: Math.ceil((arc + ty / 2 + 40) / 18),
  };
}

/** The S3000 section in the Y-Z plane (a rail running along X), V-ridges toward -Y. */
function railSection(faceSign) {
  const [w, h] = SO3.rail.body, v = SO3.rail.vee, b = SO3.rail.veeBase;
  const s = new THREE.Shape();
  const f = faceSign; // the V face: -1 front (y-) side
  const pts = [[f * w / 2, -h / 2], [f * (w / 2 - b / 2), -h / 2 - v], [f * (w / 2 - b), -h / 2], [-f * w / 2, -h / 2],
    [-f * w / 2, h / 2], [f * (w / 2 - b), h / 2], [f * (w / 2 - b / 2), h / 2 + v], [f * w / 2, h / 2]];
  s.moveTo(...pts[0]);
  for (const p of pts.slice(1)) s.lineTo(...p);
  return s;
}

/** A rail of length len along 'x' or 'y' centred at (x, y, z); vSide: the side (-1 or +1 across the
 *  rail: y for an X rail, x for a Y rail) its V face looks to. */
function rail(parent, material, axis, len, x, y, z, vSide) {
  const g = new THREE.ExtrudeGeometry(railSection(vSide < 0 ? -1 : 1), { depth: len, bevelEnabled: false, curveSegments: 1 });
  const pos = g.attributes.position, p = new THREE.Vector3();
  for (let i = 0; i < pos.count; i++) {
    p.fromBufferAttribute(pos, i);
    const u = p.x, v = p.y, w = p.z - len / 2; // across, up, along
    if (axis === 'x') pos.setXYZ(i, w, u, v);
    else pos.setXYZ(i, u, -w, v);
  }
  g.computeVertexNormals();
  return addMesh(parent, g, material, x, y, z);
}

export function build(travel = {}, info = {}) {
  const d = dims(travel, info);
  const root = new THREE.Group(), base = new THREE.Group(), gantry = new THREE.Group(),
    carriage = new THREE.Group(), slide = new THREE.Group(), router = new THREE.Group();
  root.name = `Shapeoko 3 ${{ standard: 'Standard', xl: 'XL', xxl: 'XXL' }[d.size]}`;
  base.name = 'Endplates, Y rails and baseboard';
  gantry.name = 'Y plates and X rail';
  carriage.name = 'Z-Plus X/Z carriage';
  slide.name = 'Z plate and 65 mm router mount';
  router.name = 'Carbide Compact Router';
  root.add(base, gantry);
  gantry.add(carriage);
  carriage.add(slide);
  slide.add(router);
  const m = palette(), k = kit(m);
  const { dark, black, powder, silver, glint, raw, inset, rubber } = m;
  const mdfTop = mat(0xc9a77c, 0.02, 0.95);
  const { fasten, cable, motor, plate, plateY } = k;
  const { cx, cy, deck, width, railX, railY } = d;
  const pt = SO3.plate.t, [rw, rh] = SO3.rail.body;

  // ---- baseboards (MDF), on the endplates' bottom flanges
  const boards = SO3.board[d.size], bt = SO3.board.t;
  const span = boards.reduce((s, b) => s + b[1], 0);
  let by = cy - span / 2;
  for (const [bw, bd] of boards) {
    // one solid board, top face at the deck: a separate face plane over a body 1 mm below it
    // self-shadowed under Studio's shadow bias (-0.0003 over a 4 m shadow frustum is about 1.2 mm)
    box(base, mdfTop, cx, by + bd / 2, deck - bt / 2, bw, bd - 0.6, bt);
    by += bd;
  }
  // XL / XXL: three folded steel straps under the boards (XL guide "Cross Straps" x3; XXL drawing)
  if (d.size !== 'standard') for (const dx of [-457.2, 0, 457.2]) {
    box(base, dark, cx + dx, cy, ENDPLATE_LOW + 1.71, 40, railY, pt);
    box(base, dark, cx + dx - 18.3, cy, ENDPLATE_LOW - 8, pt, railY, 20);
  }

  // ---- Y rails between the endplates, outer faces flush with the footprint, V face inward
  const yRailX = [-1, 1].map(s => cx + s * (width / 2 - rw / 2));
  for (const [i, sign] of [[0, -1], [1, 1]]) {
    const rx = yRailX[i];
    rail(base, silver, 'y', railY, rx, cy, YRAIL_Z, -sign);
    box(base, black, rx, cy, YRAIL_Z + rh / 2 + 0.8, SO3.belt, railY - 30, 1.6); // Y belt on the rail top
    for (const dir of [-1, 1]) {
      const end = cy + dir * railY / 2;
      box(base, raw, rx, end - dir * 16, YRAIL_Z + rh / 2 + 3, 16, 32, 4); // belt clip
      fasten(base, rx, end - dir * 24, YRAIL_Z + rh / 2 + 5.5, 'z', 3.5);
    }
  }

  // ---- endplates: 10 ga channel across the full width, ears up the rail ends, flange under the boards
  for (const dir of [-1, 1]) {
    const ey = cy + dir * (railY / 2 + pt / 2), x0 = cx - width / 2, x1 = cx + width / 2;
    const ear = rw + 12, top = YRAIL_Z + rh / 2, low = deck + 3;
    box(base, dark, cx, ey, (ENDPLATE_LOW + low) / 2, width, pt, low - ENDPLATE_LOW); // the strip under the boards
    for (const [xo, s] of [[x0, 1], [x1, -1]]) // the ears up the rail ends, chamfered at the inner top corner
      plateY(base, ey, pt, [[xo, low - 1], [xo + s * ear, low - 1], [xo + s * ear, top - 10], [xo + s * (ear - 10), top], [xo, top]], dark);
    box(base, dark, cx, ey - dir * 12, ENDPLATE_LOW + pt / 2, width - 2, 24, pt); // bottom flange
    for (const rx of yRailX) {
      for (const dx of [-20, 20]) for (const z of [YRAIL_Z - 32.5, YRAIL_Z + 32.5]) fasten(base, rx + dx, ey + dir * (pt / 2 + 0.6), z, 'y', 4.5, -dir);
      cyl(base, rubber, rx, ey - dir * 14, ENDPLATE_LOW - 10, 11, 20, 'z', 16); // leveling foot
      cyl(base, silver, rx, ey - dir * 14, ENDPLATE_LOW - 2, 4, 4, 'z', 10);
    }
    for (let i = 1; i < 6; i++) fasten(base, x0 + (i * width) / 6, ey + dir * (pt / 2 + 0.6), ENDPLATE_LOW + 12, 'y', 3.5, -dir);
  }

  // ---- gantry: S3001 plates at the X rail's ends, V-wheels outboard on the Y rails, motors inboard
  const plateOutline = [[0, 0], [160, 0], [160, 210.5], [100, 210.5], [96, 215], [52, 215], [48, 210.5], [0, 210.5]]
    .map(([u, v]) => [PLATE_Y0 + u, PLATE_Z0 + v]);
  for (const [i, sign] of [[0, -1], [1, 1]]) {
    const px = cx + sign * (railX / 2 + pt / 2), rx = yRailX[i];
    plate(gantry, px, pt, plateOutline, dark);
    const wx = rx - sign * (rw / 2 - SO3.rail.veeBase / 2); // the wheels' V on the rail's V-ridges
    for (const [u, v] of SO3.plate.wheels) {
      const y = PLATE_Y0 + u, z = PLATE_Z0 + v;
      cyl(gantry, rubber, wx, y, z, WHEEL_R, 10.5, 'x', 20);
      cyl(gantry, raw, wx, y, z, 5.5, 11.5, 'x', 12);
      cyl(gantry, raw, (wx + px) / 2, y, z, 4.5, Math.abs(wx - px), 'x', 10); // spacer
      fasten(gantry, wx + sign * 6, y, z, 'x', 4.3, sign);
    }
    for (const [u, v] of [[30, 122], [70, 122], [30, 187], [70, 187]]) fasten(gantry, px + sign * (pt / 2 + 0.6), PLATE_Y0 + u, PLATE_Z0 + v, 'x', 4.3, sign);
    const my = PLATE_Y0 + SO3.plate.motor[0], mz = PLATE_Z0 + SO3.plate.motor[1];
    motor(gantry, px - sign * (pt / 2 + 30), my, mz, 'x');
    cyl(gantry, silver, px + sign * 8, my, mz, 6.4, 12, 'x', 20); // GT2 20 tooth pulley
    for (const dy of [-26, 26]) cyl(gantry, rubber, px + sign * 8, my + dy, YRAIL_Z + rh / 2 + 9, 8, 11, 'x', 16); // belt idlers
    for (const dy of [-1, 1]) box(gantry, black, wx, my + dy * 16, (YRAIL_Z + rh / 2 + mz) / 2 + 4, 2, 4, mz - YRAIL_Z - rh / 2).rotation.x = dy * 0.25;
  }
  // X rail (V face to the front, where the Z-Plus wheels run) and its belt
  rail(gantry, silver, 'x', railX, cx, BEAM, BZ, -1);
  // controller enclosure on the back of the X rail, rides with the gantry (2020 guide step 7:
  // "Position the enclosure on the BACK of the X-rail, with the USB and power ports facing the Y1-RAIL").
  // Its size is an estimate from photos: depth from the wiki's 2 5/8 in overhang, 160 x 72 mm face.
  const ctlY = BEAM + SO3.rail.body[0] / 2 + SO3.controllerOut / 2;
  box(gantry, dark, cx, ctlY, BZ, 160, SO3.controllerOut, 72);
  for (let i = 0; i < 9; i++) box(gantry, black, cx - 60 + i * 15, ctlY + SO3.controllerOut / 2 + 0.3, BZ, 5, 0.8, 40);
  box(gantry, black, cx, BEAM - 6, BZ + rh / 2 + 0.8, railX - 30, SO3.belt, 1.6);
  for (const side of [-1, 1]) {
    box(gantry, raw, cx + side * (railX / 2 - 16), BEAM - 6, BZ + rh / 2 + 3, 32, 16, 4);
    fasten(gantry, cx + side * (railX / 2 - 24), BEAM - 6, BZ + rh / 2 + 5.5);
  }

  // ---- Z-Plus carriage, wheel rows 107 mm apart on the 85 mm rail; Compact Router
  zPlus(carriage, slide, k, m, { wheelZ: [BZ - WHEEL_DZ / 2, BZ + WHEEL_DZ / 2], zMotorZ: Z_MOTOR });
  const setTool = compactRouter(router, k, m);
  const cord = routerCord(carriage, m, d.chains ? [-30, 205, 190] : [-60, 150, 150]);

  // ---- XL / XXL drag chains: X on a tray behind the rail, Y on a tray outside the left rail (cover photos)
  let chainX = () => {}, chainY = () => {};
  if (d.chains) {
    box(gantry, dark, cx, 195, BZ + rh / 2 + 6, railX - 20, 44, 3);
    box(gantry, powder, cx, 218, BZ + rh / 2 + 16, railX - 20, 3, 22);
    // fixed at the rail's left end, lying to the right and looping back to the carriage (XL cover photo)
    chainX = k.chain(gantry, 'x', cx - railX / 2 + 40, 195, BZ + rh / 2 + 17, 1, 35, d.chainLinksX);
    box(carriage, powder, 0, 195, BZ + rh / 2 + 20, 30, 40, 4);
    const runX = cx - width / 2 - 22;
    box(base, powder, runX, cy, YRAIL_Z + rh / 2 - 2, 40, railY - 20, 3);
    chainY = k.chain(base, 'y', cy, runX, YRAIL_Z + rh / 2 + 9, 1, 35, d.chainLinksY);
    cable(gantry, [[runX, PLATE_Y0 + 100, YRAIL_Z + rh / 2 + 30], [runX + 10, PLATE_Y0 + 130, BZ + 30], [cx - railX / 2 + 40, 195, BZ + rh / 2 + 25]], 4);
  }

  function setTip(pt) {
    const [x, y, z] = pt;
    gantry.position.y = y;
    carriage.position.x = x;
    slide.position.z = z;
    chainX(x);
    chainY(y + PLATE_Y0 + 80);
    cord(z);
  }
  for (const node of [base, gantry, carriage, slide, router]) batch(node);
  setTool(null);
  setTip([cx, cy, -40]);
  return { root, base, gantry, carriage, slide, router, dims: d, setTip, setTool, workOffset: () => [0, 0, 0] };
}
