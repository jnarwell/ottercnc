// The original Onefinity (Woodworker X-35, and every size its controller offers: Machinist X-35,
// Woodworker X-50, Journeyman X-50, Foreman Pro) as a three.js model: two Y rails, each two 35 mm
// chrome tubes with the ball screw between them, held by black end castings on their feet; the
// gantry (a Y carriage and upright on each rail, two X tubes with the X ball screw between them, the X
// motor outboard right, the Y motors behind); the X carriage with the Z-16 slider and its motor on top;
// the Z slide carrying a 65 mm router (the recommended Makita RT0701C) in its clamp; and, optional and shown by default, the controller box with its E-stop and 7 in touch screen at the
// front left. A picture of the machine, not its collision model; no logos or lettering.
//
// Geometry: Onefinity publishes no CAD under terms that allow reuse (docs/machines/onefinity-woodworker/
// SOURCES.md), so sizes come from Onefinity's own drawings:
//   - top view, "Onefinity-Woodworker-Dimensions" (forum.onefinitycnc.com/t/35, 2020-06-24): 44.244 in
//     over the feet side to side, 36.299 in between them, feet 4.000 in wide, 42.597 in over the feet
//     front to back, 38.000 in between them (so each foot is 2.2985 in deep), 44.723 in with the Y
//     motors, 45.519 in with the X motor;
//   - front view on the spec sheet (same topic): Z plate 5-1/2 in wide; heights not dimensioned there
//     (tube and screw centres, casting and upright tops, the Z plate, the Z motor) scaled off it at
//     0.905 mm per pixel (checked against the 5-1/2 in plate and the 45-5/8 in overall width, +-1.5 %),
//     the Z motor top at 444 mm agreeing with Onefinity's "17.5 inches from bottom of foot to top of z
//     motor" (forum t/7258);
//   - the other sizes keep these offsets around their own travel (the 2021 sheet's Machinist and
//     Journeyman widths differ from the Woodworker's by their travel, 16 in each).
// Router clamp 38.1 mm thick (an owner's measurement, forum t/189 post 22); controller box 3.775 in
// tall and its E-stop 1.25 in (owner, t/189 posts 16, 18); its width, depth and the screen's place are
// scaled off Onefinity's render on Easel's page, roughly +-25 %.
//
// Frames (mm), as the other routers: machine coordinates, home 0 on every axis at the back right top,
// travel negative, Z up; the gantry moves the tool, so workOffset() is zero and the tool tip is at
// world = machine position. The real controller homes at the front-left-top corner with X/Y positive
// (controllers/sim_bbctrl.py: to_otter / from_otter); the axes point the same way.
import * as THREE from '../../vendor/three.module.js';
import { mat, addMesh, box, cyl, batch } from '../machine3d.js';
import { outlineShape, extrudeY, toolSetter, ballScrew } from './_onefinity_parts.js';

export const id = 'onefinity-woodworker';

const IN = 25.4;
const X50 = new Set(['onefinity-woodworker-x50', 'onefinity-journeyman', 'onefinity-foreman']);
const D = {
  railHalfOver: (44.244 * IN - 4 * IN) / 2 - 816 / 2,  // 103.1 mm: rail centre beyond half the X travel
  feetOverY: 42.597 * IN,          // 1082 mm over the feet, front to back, at 816 mm Y travel
  travelY0: 816, travelX0: 816,
  motorBack: (44.723 - 42.597) * IN,   // the Y motors 54 mm behind the rear feet
  xMotorOut: (45.519 - 44.244) * IN,   // the X motor end 32.4 mm beyond the right feet
  foot: [4 * IN, (42.597 - 38.0) / 2 * IN], // end casting footprint, X by Y: 101.6 x 58.4
  // end casting outline, half width by height above the table (front view): a foot flaring to the
  // 101.6 mm footprint, a 59 mm body up to 153 mm
  cast: [[50.8, 0], [50.8, 8], [29.5, 30], [29.5, 145], [22, 153]],
  yTube: { r: 17.5, z: [31.7, 126] },  // Y tubes: 35 mm, centres above the table (front view)
  yScrew: { r: 8, z: 80 },             // 16 mm ball screw between them
  xTube: { r: 17.5, z: [185.5, 279] }, // X tubes: 35 mm (X-50 rails: 50 mm)
  xScrewZ: 232,
  upright: [59, 141, 6, 300],          // width (front view), depth with bearing seals (top view), bottom, top above the table
  uprightD: 107,                       // the blocks' own depth between the seals (top view)
  carriageY: 141,                      // the Y carriage and upright depth (top view)
  ahead: 102,                          // router axis ahead of the X tube centres (top view)
  xCarriage: [143, 58],                // X carriage width and depth (top view)
  zPlate: [5.5 * IN, 116, 349],        // Z-16 plate: width (spec sheet C), bottom, top above the table
  zMotorTop: 444,                      // top of the Z motor above the table (front view; 17.5 in)
  router: { r: 32.5, clamp: 38.1 },    // 65 mm router body; clamp ring thickness (owner)
  waste: 19,                           // a 3/4 in wasteboard on the owner's table (not part of the machine)
  ctl: { box: [202, 260, 3.775 * IN], estop: [20, 1.25 * IN], screen: [178, 112, 18] },
};

/** Frame dimensions for this travel (mm). */
export function dims(travel = {}, info = {}) {
  const tx = +travel.X || D.travelX0, ty = +travel.Y || D.travelY0, tz = +travel.Z || 133;
  const cx = -tx / 2;
  const railX = tx / 2 + D.railHalfOver;
  const deck = -(tz + 5);                // the routers' convention: bed 5 mm under the lowest tip
  const floor = deck - D.waste;          // the table the feet stand on
  const feetY = D.feetOverY - (D.travelY0 - ty);
  // the Y carriages stay between the end castings over the whole travel, with even margins
  const spare = feetY - 2 * D.foot[1] - D.carriageY - ty;
  const rear = D.ahead + D.carriageY / 2 + D.foot[1] + spare / 2; // outer face of the rear feet
  const front = rear - feetY;
  const back = rear + D.motorBack;
  const width = 2 * (railX + D.foot[0] / 2);
  const top = floor + D.zMotorTop;
  const x50 = !!(info && (info.xRail === 50 || X50.has(info.preset) || X50.has(info.id)));
  return {
    kind: 'router', model: id, travel: { X: tx, Y: ty, Z: tz }, cx, railX, deck, floor, top,
    front, rear, back, depth: back - front, width, spare, x50,
    xTubeR: x50 ? 25 : D.xTube.r,
    frame: { c: [cx, (front + back) / 2 - 60, (floor + top) / 2], r: 0.4 * Math.hypot(width + 300, back - front, top - floor) },
    span: Math.max(width, back - front, top - floor),
  };
}

export function build(travel = {}, info = {}) {
  const d = dims(travel, info);
  const { cx, railX, floor: T, deck, front, rear } = d;
  const root = new THREE.Group(), base = new THREE.Group(), gantry = new THREE.Group(),
    carriage = new THREE.Group(), slide = new THREE.Group(), spindle = new THREE.Group(),
    controller = new THREE.Group();
  root.name = 'Onefinity Woodworker (original series)';
  base.name = 'Y rails and table';
  gantry.name = 'Gantry: Y carriages, uprights, X rail';
  carriage.name = 'X carriage and Z-16 slider';
  slide.name = 'Z slide and router clamp';
  spindle.name = '65 mm router';
  controller.name = 'Controller box and touch screen (optional)';
  root.add(base, gantry, controller);
  controller.visible = info.controller !== false;
  gantry.add(carriage);
  carriage.add(slide);
  slide.add(spindle);

  const black = mat(0x1c1f23, 0.3, 0.6), dark = mat(0x2b3036, 0.35, 0.5),
    chrome = mat(0xb8a68e, 0.95, 0.16), steel = mat(0xc4c9ce, 0.85, 0.25), raw = mat(0x8a96a2, 0.7, 0.38),
    rubber = mat(0x15181c, 0.05, 0.8), mdf = mat(0xd8c3a0, 0.02, 0.93), glint = mat(0xe8ecf0, 0.75, 0.2),
    motorDark = mat(0x34383d, 0.25, 0.45), plateGrey = mat(0xaeb3b8, 0.6, 0.35),
    screwRoot = mat(0x6d747b, 0.85, 0.3), screwThread = mat(0xd0d4d8, 0.9, 0.22), green = mat(0x2f9e5a, 0.2, 0.5), red = mat(0xc8201c, 0.1, 0.45),
    glass = mat(0x0d1420, 0.5, 0.12), sheet = mat(0x22262b, 0.6, 0.4);
  const z = h => T + h; // height above the table -> world z
  const xr = d.xTubeR;
  const screwMats = { root: screwRoot, thread: screwThread };

  // ---------------------------------------------------------------- wasteboard on the owner's table
  const bedW = 2 * railX - D.foot[0] - 30, bedD = (rear - front) - 2 * D.foot[1] - 20, bedCy = (front + rear) / 2;
  box(base, mdf, cx, bedCy, (T + deck) / 2 + 0.1, bedW, bedD, deck - T - 0.2);

  // ---------------------------------------------------------------- Y rails, end castings, Y motors
  const railLen = rear - front - 2 * D.foot[1], railCy = (front + rear) / 2;
  const castHoles = [[0, D.yTube.z[0], D.yTube.r + 0.5], [0, D.yTube.z[1], D.yTube.r + 0.5], [0, D.yScrew.z, 14]];
  for (const s of [-1, 1]) {
    const rx = cx + s * railX;
    for (const zc of D.yTube.z) cyl(base, chrome, rx, railCy, z(zc), D.yTube.r, railLen, 'y', 28);
    ballScrew(base, screwMats, rx, railCy, z(D.yScrew.z), D.yScrew.r, railLen, 'y', 10); // 16 mm ball screw, 10 mm lead
    for (const [y0, dir] of [[front, 1], [rear, -1]]) {
      const y = y0 + dir * D.foot[1] / 2;
      extrudeY(base, black, outlineShape(D.cast, castHoles), D.foot[1], rx, y, T);
      for (const zc of D.yTube.z) {
        cyl(base, chrome, rx, y + dir * 3, z(zc), D.yTube.r, D.foot[1] - 6, 'y', 28);
        cyl(base, dark, rx, y - dir * (D.foot[1] / 2 - 3), z(zc), D.yTube.r - 3, 1, 'y', 24); // tube end seen end-on
      }
      cyl(base, dark, rx, y, z(D.yScrew.z), 14, D.foot[1] - 6, 'y', 24);                      // bearing housing
      for (const dx of [-40, 40]) cyl(base, raw, rx + dx, y, z(8.5), 7.5, 1.5, 'z', 12);   // counterbored foot holes
    }
    box(base, dark, rx, rear + 12, z(D.yScrew.z), 52, 24, 52);                               // coupler housing
    box(base, black, rx, rear + 24 + (D.motorBack - 24) / 2, z(D.yScrew.z), 57, D.motorBack - 24, 57); // Y motor
  }

  // ---------------------------------------------------------------- gantry (moves in Y)
  const by = D.ahead; // X tube centres, gantry-local y (the tool is at y = 0)
  const [uw, ud, ub, ut] = D.upright;
  const xIn = railX - uw / 2;
  for (const s of [-1, 1]) {
    const rx = cx + s * railX;
    // the Y carriage (bored for the Y tubes and the ball nut) with the X rail block on it: two black
    // blocks 59 mm wide and 107 mm deep (top view; with the bearing seals 141 mm), split at the tube lines
    const yTop = D.yTube.z[1] + D.yTube.r + 12, xBot = D.xTube.z[0] - xr - 12;
    const yShape = outlineShape([[uw / 2, 0], [uw / 2, yTop - ub]],
      [[0, D.yTube.z[0] - ub, D.yTube.r + 0.5], [0, D.yTube.z[1] - ub, D.yTube.r + 0.5], [0, D.yScrew.z - ub, 12]]);
    extrudeY(gantry, black, yShape, D.uprightD, rx, by, z(ub));
    box(gantry, dark, rx, by, z((yTop + xBot) / 2), uw - 10, D.uprightD - 14, xBot - yTop + 0.5);   // neck between the blocks
    extrudeY(gantry, black, outlineShape([[uw / 2, 0], [uw / 2, ut - xBot - 10], [uw / 2 - 10, ut - xBot]]), D.uprightD, rx, by, z(xBot));
    for (const k of [-1, 1]) {
      for (const zc of D.yTube.z) {
        cyl(gantry, steel, rx, by + k * (D.uprightD / 2 + 8), z(zc), D.yTube.r + 5, 16, 'y', 28);   // sealed bearing ends
        cyl(gantry, rubber, rx, by + k * (D.uprightD / 2 + 16.5), z(zc), D.yTube.r + 2, 1, 'y', 28);
      }
      for (const zc of [...D.yTube.z, ...D.xTube.z]) box(gantry, rubber, rx, by + k * (D.uprightD / 2 + 0.2), z(zc), uw + 0.4, 0.6, 2); // clamp split lines
    }
    for (const zz of [ub + 60, ut - 30]) for (const k of [-1, 1]) cyl(gantry, raw, rx + s * (uw / 2 + 0.5), by + k * 35, z(zz), 4, 1.5, 'x', 10);
  }
  for (const zc of D.xTube.z) cyl(gantry, chrome, cx, by, z(zc), xr, 2 * xIn, 'x', 32);  // X tubes
  ballScrew(gantry, screwMats, cx, by, z(D.xScrewZ), 8, 2 * xIn, 'x', d.x50 ? 16 : 10);     // X ball screw (16 mm; lead 10, X-50 16)
  // X motor outboard right, on the screw line
  const xm0 = cx + railX + uw / 2, xmLen = D.xMotorOut + D.foot[0] / 2 - uw / 2;
  box(gantry, dark, xm0 + 8, by, z(D.xScrewZ), 16, 52, 52);
  box(gantry, black, xm0 + 16 + (xmLen - 16) / 2, by, z(D.xScrewZ), xmLen - 16, 57, 57);

  // ---------------------------------------------------------------- X carriage + Z-16 slider (moves in X)
  const [cw, cd] = D.xCarriage;
  for (const zc of D.xTube.z) {
    box(carriage, black, 0, by, z(zc), cw, cd, 2 * xr + 16);                                  // bearing block round each tube
    for (const k of [-1, 1]) cyl(carriage, dark, k * (cw / 2 + 1), by, z(zc), xr + 5, 2, 'x', 28);
  }
  box(carriage, black, 0, by, z(D.xScrewZ), cw - 30, cd, 30);                                // ball nut housing
  // the Z-16 slider: a narrow open frame (two side plates, top and bottom plates) on the carriage's
  // front, two guide rods and the 12 mm ball screw inside it, the stepper on the top plate
  const [zw, zb, zt] = D.zPlate;
  const frameY = by - cd / 2 - 24, fd = 36;                                                  // the frame's centre and depth
  for (const s of [-1, 1]) box(carriage, black, s * (zw / 2 - 3), frameY, z((zb + zt) / 2), 6, fd, zt - zb);   // side plates
  box(carriage, black, 0, frameY + fd / 2 + 3, z((zb + zt) / 2), zw, 6, zt - zb);              // back plate on the carriage
  for (const [zz, hh] of [[zb + 5, 10], [zt - 6, 12]]) box(carriage, black, 0, frameY, z(zz), zw, fd, hh); // bottom and top plates
  for (const s of [-1, 1]) cyl(carriage, glint, s * 45, frameY - 2, z((zb + zt) / 2), 6, zt - zb - 20, 'z', 14); // guide rods
  ballScrew(carriage, screwMats, 0, frameY - 2, z((zb + zt) / 2), 6, zt - zb - 24, 'z', 4);   // Z ball screw, 4 mm lead
  const motorBase = zt + 8;                                                                   // the stepper on the top plate
  box(carriage, dark, 0, frameY - 2, z(motorBase), 40, 40, 16);                                // coupler spacer
  const mb = motorBase + 8, mh = D.zMotorTop - mb;
  box(carriage, plateGrey, 0, frameY - 2, z(mb + 4), 57, 57, 8);
  box(carriage, black, 0, frameY - 2, z(mb + mh / 2), 55, 55, mh - 16);
  box(carriage, plateGrey, 0, frameY - 2, z(D.zMotorTop - 4), 57, 57, 8);
  box(carriage, green, 29, frameY - 2, z(mb + mh / 2), 2, 12, 6);

  // ---------------------------------------------------------------- Z slide (moves in Z): bearings, nut, round router clamp
  const R = D.router, sy = frameY - 2;
  for (const s of [-1, 1]) cyl(slide, steel, s * 45, sy, 175, 11, 40, 'z', 20);              // linear bearings on the rods
  box(slide, black, 0, sy, 175, 80, 26, 30);                                                   // nut block joining them
  const ring = new THREE.Shape();
  ring.absarc(0, 0, R.r + 13, 0, Math.PI * 2, false);
  const hole = new THREE.Path();
  hole.absarc(0, 0, R.r + 0.5, 0, Math.PI * 2, true);
  ring.holes.push(hole);
  const ringGeo = new THREE.ExtrudeGeometry(ring, { depth: R.clamp, bevelEnabled: false, curveSegments: 32 });
  addMesh(slide, ringGeo, black, 0, 0, 82 - R.clamp / 2);                                      // round clamp, 38.1 mm thick
  box(slide, black, -R.r - 18, 0, 82, 14, 12, R.clamp);                                       // its split and clamp screw boss
  // the router: dark motor housing, black cap, aluminium base ring and collet
  cyl(spindle, motorDark, 0, 0, 125, R.r, 160, 'z', 48);
  cyl(spindle, black, 0, 0, 220, R.r + 4, 30, 'z', 48);
  cyl(spindle, dark, 0, 0, 240, 14, 6, 'z', 24);                                              // speed dial
  cyl(spindle, raw, 0, 0, 42, 22, 12, 'z', 32);
  cyl(spindle, glint, 0, 0, 30, 12, 12, 'z', 6);                                              // collet nut
  const toolGroup = new THREE.Group();
  spindle.add(toolGroup);
  const setTool = toolSetter(toolGroup, { raw, glint });

  // ---------------------------------------------------------------- controller box and screen (optional, static)
  {
    const [bw, bd, bh] = D.ctl.box, [er, eh] = D.ctl.estop, [sw, sh, sd] = D.ctl.screen;
    const bx = cx - railX - D.foot[0] / 2 - 40 - bw / 2, byy = front + bd / 2 - 40;
    box(controller, sheet, bx, byy, T + bh / 2, bw, bd, bh);
    box(controller, sheet, bx, byy, T + 1.7, bw + 30, bd, 3.3);                              // the lip
    cyl(controller, black, bx - bw / 4, byy - bd / 4, T + bh + 4, er + 6, 8, 'z', 24);
    cyl(controller, red, bx - bw / 4, byy - bd / 4, T + bh + eh - er / 2, er, er, 'z', 24);   // E-stop, 1.25 in up
    const screen = new THREE.Group();
    controller.add(screen);
    screen.position.set(bx + bw / 2 - sw / 2 + 30, front - 30, T);
    screen.rotation.x = -(15 * Math.PI) / 180;                                               // leaned back
    box(screen, black, 0, 0, sh / 2 + 10, sw, sd, sh);
    box(screen, glass, 0, -sd / 2 - 0.4, sh / 2 + 10, sw - 16, 0.8, sh - 16);
    box(screen, dark, 0, sd, 6, sw * 0.6, 40, 12);                                           // stand
    batch(screen);
    screen.position.z += T - new THREE.Box3().setFromObject(screen).min.z; // leaned back, still standing on the table
  }

  function setTip(p) {
    const [x, y, zz] = p;
    gantry.position.y = y;
    carriage.position.x = x;
    slide.position.z = zz;
  }
  for (const node of [base, gantry, carriage, slide, spindle, controller]) batch(node);
  setTool(null);
  setTip([cx, -d.travel.Y / 2, -40]);
  return { root, base, gantry, carriage, slide, spindle, controller, dims: d, setTip, setTool, workOffset: () => [0, 0, 0] };
}
