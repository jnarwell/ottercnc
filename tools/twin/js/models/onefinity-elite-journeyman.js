// The Onefinity Gen 2 Elite Journeyman as a three.js model: two Y rails (two 50 mm steel shafts
// each, between end castings on their feet), the gantry (Y carriages, uprights, the X beam on two
// 60 mm shafts, the X motor outboard right, the Y motors behind), the X carriage with the Z-20
// slider and its braking motor on top, the Z slide carrying an 80 mm spindle, and the drag
// chains (Y outside the left rail, X on top of the beam). Two optional groups: the 15 in Redline HMI
// touchscreen on its arm at the front left (with the VFD keypad box beside it), and the RapidChange
// Easy ATC rack of four collet-nut pockets at the front of the bed. A picture of the machine, not
// its collision model; it carries no maker's name, logos or lettering.
//
// Geometry: Onefinity publishes no CAD under terms that allow reuse (docs/machines/
// onefinity-elite-journeyman/SOURCES.md), so every size here comes from Onefinity's "Gen 2
// Elite Journeyman 49x33.375"" spec drawing (forum.onefinitycnc.com/t/36907, 2025-12-19):
// 60-1/16 in over the feet side to side, 52-1/16 in between them, 4 x 2-5/16 in feet,
// 42-3/8 in over the feet front to back, 46-5/8 in with the Y motors, 64-1/4 in with the X
// motor, 24-1/8 in tall; heights and offsets not dimensioned on it (shaft centres, beam height,
// spindle ahead of the beam, the end-casting outline, the X beam's 64 mm depth in the top view) are
// scaled off the same drawing at 2.40 mm per pixel and checked against Onefinity's product renders.
// The HMI, the keypad box and the ATC rack are not dimensioned anywhere public: their sizes are
// scaled off Onefinity's product photos (SOURCES.md), roughly +-20 %. Other sizes keep these
// offsets around their own travel.
//
// Frames (mm), as the other routers: machine coordinates, home 0 on every axis at the back
// right top, travel negative, Z up; the gantry moves the tool, so workOffset() is zero and the
// tool tip is at world = machine position. The real control homes at the front-left-top corner
// with X/Y positive (controllers/sim_rtsx.py: to_otter / from_otter); the axes point the same way.
import * as THREE from '../../vendor/three.module.js';
import { mat, addMesh, box, cyl, batch } from '../machine3d.js';

export const id = 'onefinity-elite-journeyman';

const IN = 25.4;
const D = {
  railHalfOver: 89.5,        // Y rail centre beyond half the X travel: 1424 mm c-c at 1245 mm travel
  feetOverY: 42.375 * IN,    // 1076 mm over the feet, front to back, at 838 mm travel
  travelY0: 838, travelX0: 1245,
  motorBack: (46.625 - 42.375) * IN, // the Y motors stick out 108 mm behind the rear feet
  xMotorOut: 64.25 * IN - 60.0625 * IN - 19, // X motor end beyond the right feet (the left side has 19 mm of chain)
  foot: [4 * IN, (2 + 5 / 16) * IN], // end casting footprint, X by Y
  castH: 214,                // end casting height (drawing)
  yTube: { r: 25, z: [46, 174] },     // Y shafts above the table: 50 mm, centres (drawing)
  xTube: { r: 30, z: [252, 385] },    // X shafts: 60 mm, centres (drawing)
  upright: [62, 105, 214, 437],       // width (front view), depth (top view), bottom, top above the table
  // the X beam: 64 mm deep over the shafts in the top view; the shafts stand 10 mm proud of the
  // extrusion's front face, the extrusion runs between and behind them
  beam: { depth: 64, face: 10, z: [232, 405] },
  // end casting / Y carriage outline, half width by height above the table (drawing front view and
  // the product render): a lobe round each shaft, a waist round the ball screw, chamfered corners
  cast: [[45, 0], [51, 14], [51, 63], [31, 78], [31, 125], [51, 146], [51, 188], [27, 214]],
  screwZ: 110,               // Y ball screw centre above the table
  carriageY: 110,            // Y carriage depth
  ahead: 148,                // spindle axis ahead of the X beam centre (top view)
  zPlate: [118, 190, 462],   // Z-20 fixed plate: width, bottom, top above the table
  zMotorTop: 24.125 * IN,    // 613 mm: the top of the Z motor
  waste: 19,                 // a 3/4 in wasteboard on the owner's table (not part of the machine)
  track: 19,                 // T-track between the slats (photo: about 1/14 of a slat's width)
  // optional parts, sized off the product photos
  hmi: { frame: [297, 35, 393], glass: [196, 327], up: 7, bottom: 25, keypad: [66, 40, 92], tilt: 8, turn: 12 },
  atc: { pockets: 4, pitch: 110, cupR: 37, cupH: 80, bar: [40, 70], fromCx: 223, inFront: 25 },
};

/** Frame dimensions for this travel (mm). */
export function dims(travel = {}, info = {}) {
  const tx = +travel.X || D.travelX0, ty = +travel.Y || D.travelY0, tz = +travel.Z || 163;
  const cx = -tx / 2;
  const railX = tx / 2 + D.railHalfOver;
  const deck = -(tz + 5);                // the same convention as the other router: bed 5 mm under the lowest tip
  const floor = deck - D.waste;          // the table the feet stand on
  const feetY = D.feetOverY - (D.travelY0 - ty);
  // the gantry's Y carriages stay between the end castings over the whole travel, with even margins
  const spare = feetY - 2 * D.foot[1] - D.carriageY - ty;
  const rear = D.ahead + D.carriageY / 2 + D.foot[1] + spare / 2; // outer face of the rear feet
  const front = rear - feetY;
  const back = rear + D.motorBack;
  const width = 2 * (railX + D.foot[0] / 2);
  const top = floor + D.zMotorTop;
  return {
    kind: 'router', model: id, travel: { X: tx, Y: ty, Z: tz }, cx, railX, deck, floor, top,
    front, rear, back, depth: back - front, width,
    frame: { c: [cx, (front + back) / 2 - 60, (floor + top) / 2], r: 0.4 * Math.hypot(width + 120, back - front, top - floor) },
    span: Math.max(width, back - front, top - floor),
    chainLinks: { y: Math.ceil((Math.PI * 34 + ty / 2 + 60) / 18), x: Math.ceil((Math.PI * 26 + tx / 2 + 60) / 18) },
  };
}

const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

/** The end-casting outline (x across, y up) with round holes [[x, y, r], ...]. */
function castShape(holes = []) {
  const pts = [...D.cast.map(([x, h]) => [x, h]), ...D.cast.slice().reverse().map(([x, h]) => [-x, h])];
  const shape = new THREE.Shape(pts.map(([x, y]) => new THREE.Vector2(x, y)));
  for (const [x, y, r] of holes) {
    const hole = new THREE.Path();
    hole.absarc(x, y, r, 0, Math.PI * 2, true);
    shape.holes.push(hole);
  }
  return shape;
}

/** Extrude a shape drawn in (x, z) along Y, centred on y; its z = 0 at zBase. */
function extrudeY(parent, material, shape, depth, x, y, zBase) {
  const geo = new THREE.ExtrudeGeometry(shape, { depth, bevelEnabled: false, curveSegments: 20 });
  geo.rotateX(Math.PI / 2);         // shape y -> z, extrusion +z -> -y
  geo.translate(0, depth / 2, 0);
  return addMesh(parent, geo, material, x, y, zBase);
}

export function build(travel = {}, info = {}) {
  const d = dims(travel, info);
  const { cx, railX, floor: T, deck, front, rear } = d;
  const root = new THREE.Group(), base = new THREE.Group(), gantry = new THREE.Group(),
    carriage = new THREE.Group(), slide = new THREE.Group(), spindle = new THREE.Group(),
    hmi = new THREE.Group(), atc = new THREE.Group();
  root.name = 'Onefinity Elite Journeyman (Gen 2)';
  base.name = 'Y rails and table';
  gantry.name = 'Gantry: Y carriages, uprights, X beam';
  carriage.name = 'X carriage and Z-20 slider';
  slide.name = 'Z slide';
  spindle.name = '80 mm spindle';
  hmi.name = 'Redline HMI on its arm (optional)';
  atc.name = 'Easy ATC rack (optional)';
  root.add(base, gantry, hmi, atc);
  hmi.visible = info.hmi !== false;                         // in every product photo
  atc.visible = !!(info.toolChanger || info.tool_changer); // an add-on that needs the 80 mm ER20 spindle
  gantry.add(carriage);
  carriage.add(slide);
  slide.add(spindle);

  const black = mat(0x1c1f23, 0.3, 0.55), dark = mat(0x2b3036, 0.35, 0.5),
    chrome = mat(0xd9dde2, 0.92, 0.18), alu = mat(0xb4bcc4, 0.7, 0.35), raw = mat(0x8a96a2, 0.7, 0.38),
    rubber = mat(0x15181c, 0.05, 0.8), mdf = mat(0xd8c3a0, 0.02, 0.93),
    glint = mat(0xe8ecf0, 0.75, 0.2), green = mat(0x2f9e5a, 0.2, 0.5), track = mat(0x26292d, 0.6, 0.4),
    glass = mat(0x0d1420, 0.5, 0.12), red = mat(0xc8201c, 0.1, 0.45), steel = mat(0xc4c9ce, 0.85, 0.25);
  const z = h => T + h; // height above the table -> world z

  // ---------------------------------------------------------------- wasteboard on the owner's table (the floor plane)
  const bedW = 2 * railX - D.foot[0] - 30, bedD = (rear - front) - 2 * D.foot[1] - 20, bedCy = (front + rear) / 2;
  const slats = 5, pitch = bedW / slats;
  for (let i = 0; i < slats; i++) {
    const x = cx + (i - (slats - 1) / 2) * pitch;
    box(base, mdf, x, bedCy, (T + deck) / 2 + 0.1, pitch - D.track, bedD, deck - T - 0.2); // top at the deck
    if (i) box(base, track, x - pitch / 2, bedCy, deck - 9.6, D.track, bedD, 19);          // T-track 0.6 mm under the face
  }

  // ---------------------------------------------------------------- Y rails, end castings, Y motors
  const railLen = rear - front - 2 * D.foot[1], railCy = (front + rear) / 2;
  for (const s of [-1, 1]) {
    const rx = cx + s * railX;
    for (const zc of D.yTube.z) cyl(base, chrome, rx, railCy, z(zc), D.yTube.r, railLen, 'y', 28);
    box(base, black, rx, railCy, z((D.yTube.z[0] + D.yTube.z[1]) / 2), 34, railLen, D.yTube.z[1] - D.yTube.z[0]);
    const endShape = castShape([[0, D.yTube.z[0], D.yTube.r + 1], [0, D.yTube.z[1], D.yTube.r + 1], [0, D.screwZ, 19]]);
    for (const [y0, dir] of [[front, 1], [rear, -1]]) {
      const y = y0 + dir * D.foot[1] / 2;
      extrudeY(base, black, endShape, D.foot[1], rx, y, T);
      for (const zc of D.yTube.z) {
        cyl(base, chrome, rx, y + dir * 4, z(zc), D.yTube.r, D.foot[1] - 8, 'y', 28);                // shaft ends in their bores
        cyl(base, dark, rx, y - dir * (D.foot[1] / 2 - 4), z(zc), D.yTube.r, 1, 'y', 28);            // seen end-on: a dark bore
      }
      cyl(base, dark, rx, y, z(D.screwZ), 19, D.foot[1] - 8, 'y', 24);                               // bearing housing
      cyl(base, glint, rx, y - dir * (D.foot[1] / 2 - 3), z(D.screwZ), 9, 2, 'y', 16);              // ball screw end
      for (const zc of [D.yTube.z[1] + 30, D.screwZ - 34, D.yTube.z[0] - 26])
        for (const k of [-1, 1]) cyl(base, raw, rx + k * 22, y - dir * (D.foot[1] / 2 + 0.5), z(zc), 3.5, 1.5, 'y', 10);
      for (const dx of [-38, 38]) cyl(base, raw, rx + dx, y, z(0.6) + 4, 5, 1.5, 'z', 10);
    }
    // Y motor behind the rear casting, on the ball screw's line
    box(base, dark, rx, rear + 20, z(110), 60, 40, 60);
    box(base, black, rx, rear + 20 + 20 + (D.motorBack - 40) / 2, z(110), 57, D.motorBack - 40, 57);
    box(base, green, rx + s * 29, rear + 70, z(122), 2, 12, 6);
  }

  // ---------------------------------------------------------------- gantry (moves in Y)
  const by = D.ahead; // X beam centre, gantry-local y (the tool is at y = 0)
  const xIn = railX - D.upright[0] / 2;
  const shaftY = by - D.beam.depth / 2 + D.xTube.r;                  // X shafts at the beam's front
  const faceY = shaftY - D.xTube.r + D.beam.face;                    // the extrusion's front face
  for (const s of [-1, 1]) {
    const rx = cx + s * railX;
    // Y carriage wrapping the two shafts, bearing housings on its ends
    // Y carriage: the same outline as the end castings, bored for the two shafts and the ball nut
    const carShape = castShape([[0, D.yTube.z[0], D.yTube.r + 0.5], [0, D.yTube.z[1], D.yTube.r + 0.5], [0, D.screwZ, 16]]);
    extrudeY(gantry, black, carShape, D.carriageY, rx, by, T + 2);
    for (const k of [-1, 1]) {
      for (const zc of D.yTube.z) cyl(gantry, dark, rx, by + k * (D.carriageY / 2 + 1), z(zc + 2), D.yTube.r + 7, 2, 'y', 28); // wipers
      cyl(gantry, dark, rx, by + k * (D.carriageY / 2 + 1), z(D.screwZ + 2), 14, 2, 'y', 20);
    }
    const [uw, ud, ub, ut] = D.upright;
    box(gantry, black, rx, by, z((ub + ut) / 2), uw, ud, ut - ub);
    for (const zc of D.xTube.z) cyl(gantry, dark, rx - s * (uw / 2 + 1), shaftY, z(zc), D.xTube.r + 5, 2, 'x', 28);
    for (const zz of [240, 320, 400]) for (const k of [-1, 1]) cyl(gantry, raw, rx + s * (uw / 2 + 0.5), by + k * 36, z(zz), 4, 1.5, 'x', 10);
    box(gantry, dark, rx + s * (uw / 2 + 12), by + 30, z(ut - 30), 24, 34, 30);                     // homing sensor housing
  }
  // X beam: a tall black extrusion, the two 60 mm shafts on its front face
  for (const zc of D.xTube.z) cyl(gantry, chrome, cx, shaftY, z(zc), D.xTube.r, 2 * xIn, 'x', 32);
  const beamBack = by + D.beam.depth / 2;
  box(gantry, black, cx, (faceY + beamBack) / 2, z((D.beam.z[0] + D.beam.z[1]) / 2), 2 * xIn, beamBack - faceY, D.beam.z[1] - D.beam.z[0]);
  box(gantry, dark, cx, faceY - 0.6, z((D.xTube.z[0] + D.xTube.z[1]) / 2), 2 * xIn, 1, D.xTube.z[1] - D.xTube.z[0] - 2 * D.xTube.r - 4); // graphic panel, no lettering
  for (const zz of [D.beam.z[0] + 4, D.beam.z[1] - 4]) box(gantry, dark, cx, beamBack - 4, z(zz), 2 * xIn, 8, 8); // rear T-slots
  // X motor outboard right, on the beam's ball screw line
  const xm0 = cx + railX + D.upright[0] / 2, xmLen = D.xMotorOut + D.foot[0] / 2 - D.upright[0] / 2;
  box(gantry, dark, xm0 + 20, by, z(318), 40, 62, 62);
  box(gantry, black, xm0 + 40 + (xmLen - 40) / 2, by, z(318), xmLen - 40, 57, 57);
  box(gantry, green, xm0 + xmLen - 10, by + 29, z(330), 6, 2, 6);

  // ---------------------------------------------------------------- X carriage + Z-20 (moves in X)
  const beamFront = shaftY - D.xTube.r - 2;
  const [zw, zb, zt] = D.zPlate;
  for (const zc of D.xTube.z) {
    box(carriage, black, 0, shaftY - 6, z(zc), 124, 2 * D.xTube.r + 10, 2 * D.xTube.r + 18);         // bearing block round each shaft
    for (const k of [-1, 1]) cyl(carriage, dark, k * 63, shaftY, z(zc), D.xTube.r + 6, 3, 'x', 28); // wipers
  }
  box(carriage, dark, 0, beamBack + 8, z((D.beam.z[0] + D.beam.z[1]) / 2), 124, 10, D.beam.z[1] - D.beam.z[0] + 30); // rear plate
  box(carriage, black, 0, beamFront - 10, z((zb + zt) / 2), zw, 20, zt - zb);                       // Z fixed plate
  for (const s of [-1, 1]) {
    box(carriage, glint, s * 40, beamFront - 24, z((zb + zt) / 2), 16, 8, zt - zb - 20);            // 20 mm guide rails
    for (const zz of [zb + 30, zt - 30]) cyl(carriage, raw, s * 48, beamFront - 20.5, z(zz), 4, 1.5, 'y', 10);
  }
  cyl(carriage, glint, 0, beamFront - 34, z((zb + zt) / 2), 8, zt - zb - 30, 'z', 16);              // Z ball screw (1610)
  const zmY = beamFront - 34;
  box(carriage, dark, 0, zmY, z(zt + 15), 60, 60, 30);
  box(carriage, black, 0, zmY, z(zt + 30 + (D.zMotorTop - zt - 30) / 2), 57, 57, D.zMotorTop - zt - 30); // braking motor
  box(carriage, dark, 40, zmY, z(D.zMotorTop - 40), 24, 40, 60);                                     // its connector box

  // ---------------------------------------------------------------- Z slide (moves in Z) and spindle
  const plateY = beamFront - 52;
  box(slide, black, 0, plateY, 180, zw - 6, 14, 240);
  for (const s of [-1, 1]) for (const zz of [95, 265]) box(slide, dark, s * 40, plateY + 12, zz, 30, 12, 40); // bearing blocks
  box(slide, black, 0, (plateY - 7 + 46) / 2, 140, 90, plateY - 7 - 46 + 4, 120);                  // spindle mount
  for (const zz of [92, 188]) cyl(slide, black, 0, 0, zz, 47, 26, 'z', 48);                        // clamp rings
  cyl(spindle, alu, 0, 0, 145, 40, 200, 'z', 48);
  for (const zz of [60, 232]) cyl(spindle, glint, 0, 0, zz, 40.5, 2, 'z', 48);
  cyl(spindle, dark, 0, 0, 252, 32, 14, 'z', 32);
  cyl(spindle, rubber, 0, 0, 266, 9, 14, 'z', 12);
  cyl(spindle, raw, 0, 0, 40, 20, 10, 'z', 32);
  cyl(spindle, glint, 0, 0, 30, 17, 12, 'z', 6);                                                     // ER collet nut
  const toolGroup = new THREE.Group();
  spindle.add(toolGroup);
  function setTool(tool) {
    toolGroup.clear();
    const dia = tool && tool.dia > 0 ? Math.min(25, tool.dia) : 6.35;
    if (tool && tool.kind === 'vee') {
      const angle = ((tool.angle || 90) * Math.PI) / 180;
      const len = clamp(dia / 2 / Math.tan(angle / 2), 1, 20);
      cyl(toolGroup, raw, 0, 0, (len + 24) / 2, dia / 2, 24 - len, 'z', 18);
      const cone = new THREE.ConeGeometry(dia / 2, len, 24);
      cone.rotateX(-Math.PI / 2);
      addMesh(toolGroup, cone, glint, 0, 0, len / 2);
    } else {
      cyl(toolGroup, raw, 0, 0, 12, dia / 2, 24, 'z', 18);
    }
  }

  // ---------------------------------------------------------------- Redline HMI (optional, static)
  // On its arm off the front of the left front end casting (Elite manual: the display mount bolts
  // to "the front of the Rail End closest to the Controller"); 15 in portrait touchscreen, E-stop on
  // top, the VFD keypad box on its left, as in the product photo.
  {
    const H = D.hmi, rxL = cx - railX, [fw, fd, fh] = H.frame;
    box(hmi, dark, rxL, front - 12, z(120), 60, 24, 80);                     // display mount on the casting
    box(hmi, black, rxL, front - 24 - 25, z(95), 40, 50, 30);                // arm
    const screen = new THREE.Group();
    hmi.add(screen);
    screen.position.set(rxL + 30, front - 24 - 50 - fd / 2, z(H.bottom));
    screen.rotation.order = 'ZXY';
    screen.rotation.x = -(H.tilt * Math.PI) / 180;                           // top leaned back
    screen.rotation.z = (H.turn * Math.PI) / 180;                            // turned toward the bed
    box(screen, black, 0, 0, fh / 2, fw, fd, fh);
    box(screen, glass, 0, -fd / 2 - 0.4, fh / 2 + H.up, H.glass[0], 0.8, H.glass[1]);
    box(screen, dark, 0, fd / 2 + 15, fh / 2, 100, 30, 100);                // VESA block onto the arm
    box(screen, dark, -70, 0, fh + 6, 44, 30, 12);                           // E-stop base
    cyl(screen, red, -70, 0, fh + 22, 20, 20, 'z', 24);                      // E-stop
    const [kw, kd, kh] = H.keypad;
    box(screen, black, -fw / 2 - kw / 2, 0, fh / 2 + 110, kw, kd, kh);       // VFD keypad box
    box(screen, glass, -fw / 2 - kw / 2, -kd / 2 - 0.4, fh / 2 + 125, kw - 16, 0.8, 26);
    for (const [dx, m] of [[-12, green], [12, red]]) box(screen, m, -fw / 2 - kw / 2 + dx, -kd / 2 - 0.6, fh / 2 + 85, 12, 1.2, 8);
    batch(screen);
  }

  // ---------------------------------------------------------------- Easy ATC rack (optional, static)
  // Four pockets, each holding a collet nut with its tool; the spindle threads the nut off (unload)
  // and on (load) in the pocket while an infrared beam checks the nut (docs.realtimecnc.com/settings,
  // Easy ATC). Mounted along the front of the bed on the right, as in the product photo, with the
  // pocket centres inside the spindle's reach; the tool setter it needs sits at its left end.
  const A = D.atc, pocketY = -d.travel.Y + A.inFront, atcCx = cx + A.fromCx;
  const barTop = deck + 12, [barH, barD] = A.bar;
  box(atc, black, atcCx, pocketY, barTop - barH / 2, A.pockets * A.pitch + 40, barD, barH);
  box(atc, dark, atcCx, pocketY - barD / 2 - 0.5, barTop - barH / 2, A.pockets * A.pitch, 1, barH - 14); // label band, no lettering
  const pockets = [], pocketNuts = [];
  for (let i = 0; i < A.pockets; i++) {
    const px = atcCx + (i - (A.pockets - 1) / 2) * A.pitch;
    cyl(atc, black, px, pocketY, barTop + (A.cupH - 14) / 2, A.cupR, A.cupH - 14, 'z', 40);
    const taper = new THREE.CylinderGeometry(A.cupR - 9, A.cupR, 14, 40);  // chamfered mouth
    taper.rotateX(Math.PI / 2);
    addMesh(atc, taper, black, px, pocketY, barTop + A.cupH - 7);
    cyl(atc, dark, px, pocketY, barTop + A.cupH + 0.3, A.cupR - 10, 0.8, 'z', 32);
    const nut = new THREE.Group();
    nut.name = `pocket ${i + 1} collet nut`;
    atc.add(nut);
    cyl(nut, glint, px, pocketY, barTop + A.cupH - 8, 17, 14, 'z', 6);
    pocketNuts.push(nut);
    pockets.push([px, pocketY, barTop + A.cupH]);
  }
  const setterX = atcCx - (A.pockets * A.pitch) / 2 - 50;
  box(atc, dark, setterX, pocketY, barTop - 15, 50, 50, 30);
  cyl(atc, steel, setterX, pocketY, barTop + 15, 15, 30, 'z', 28);           // tool setter
  batch(atc);
  /** Show or hide the rack; loaded[i] false hides pocket i's nut (its tool is in the spindle). */
  function setToolChanger(state = {}) {
    if ('visible' in state) atc.visible = !!state.visible;
    if (Array.isArray(state.loaded)) pocketNuts.forEach((g, i) => { g.visible = state.loaded[i] !== false; });
  }

  // ---------------------------------------------------------------- drag chains
  function chain(parent, axis, fixed, cross, level, direction, radius, count, w = 34) {
    const group = new THREE.Group();
    parent.add(group);
    group.position.set(axis === 'x' ? fixed : cross, axis === 'x' ? cross : fixed, level);
    group.rotation.z = (axis === 'y' ? Math.PI / 2 : 0) + (direction === 1 ? 0 : Math.PI);
    const step = 18, total = count * step, arc = Math.PI * radius, links = [];
    for (let i = 0; i < count; i++) {
      const link = new THREE.Group();
      group.add(link);
      links.push(link);
      box(link, rubber, 0, 0, 0, step - 0.4, w, 14);
      box(link, black, 0, 0, 7.4, step - 4, w - 6, 1);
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
  const yChainX = cx - railX - D.foot[0] / 2 - 22;
  box(base, dark, yChainX, railCy, T + 2, 44, railLen, 4);                                          // tray
  const yMid = by - d.travel.Y / 2;
  const chainY = chain(base, 'y', yMid, yChainX, T + 12, 1, 34, d.chainLinks.y);
  box(gantry, dark, yChainX + 8, by, z(80), 50, 40, 10);                                            // chain bracket
  const chainX = chain(gantry, 'x', cx, by + 18, z(D.xTube.z[1] + D.xTube.r + 10), 1, 26, d.chainLinks.x, 30);
  box(carriage, dark, 0, by + 18, z(D.xTube.z[1] + D.xTube.r + 10 + 52 + 10), 40, 34, 6);

  function setTip(p) {
    const [x, y, zz] = p;
    gantry.position.y = y;
    carriage.position.x = x;
    slide.position.z = zz;
    chainY(y + by);
    chainX(x);
  }
  for (const node of [base, gantry, carriage, slide, spindle, hmi]) batch(node);
  setTool(null);
  setTip([cx, -d.travel.Y / 2, -40]);
  return {
    root, base, gantry, carriage, slide, spindle, hmi, atc, dims: d, setTip, setTool, setToolChanger,
    toolChanger: { pockets }, workOffset: () => [0, 0, 0],
  };
}
