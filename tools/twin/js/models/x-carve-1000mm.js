// The original (belt) Inventables X-Carve, 500, 750 and 1000 mm rails, as a three.js model: base
// (20 x 20 mm extrusion frame, MDF waste board, two MakerSlide Y rails on end plates, the side board
// with the X-Controller), gantry (moves in Y: side plates with V-wheels, the Y motors outside them,
// the extra-wide MakerSlide X rail, the drag-chain rail behind), X carriage (plate, wheels, X motor,
// the fixed Z rail, lead screw, Z motor), the Z slide with the DeWalt 611 in its mount, and the two
// drag chains. A picture of the machine, not its collision model.
//
// Geometry source: Inventables' X-Carve CAD (x-carve-instructions, 1000mm/step12/XCarve Public CAD
// Files/Assembly/x-carve2.stp, 2016-09-28, the 750 mm configuration) and X-Controller drawings
// 14064 and 14066, licensed CC BY-SA 4.0. The original design was done by Inventables; the X-Carve is
// an extension of the Shapeoko project by Edward Ford, itself an extension of MakerSlide by Bart Dring.
// This file is an adaptation of that CAD (part positions and sizes measured from it, redrawn as
// primitives) and is shared under CC BY-SA 4.0 (https://creativecommons.org/licenses/by-sa/4.0/).
// Inventables, X-Carve and X-Controller are Inventables, Inc. trademarks; no licence to them is implied.
// The 500 and 1000 mm machines are the same parts on rails 250 mm shorter or longer, as the CAD's
// readme says ("a configurable parameter"). Numbers and their sources: docs/machines/x-carve-1000mm/SOURCES.md.
//
// Machine coordinates as the control reports them: 0 at the back-right-top on every axis, travel
// negative (Grbl with $23=3 homes front-left to -travel + pull-off, the same frame). A gantry
// machine: the tool moves, workOffset() is zero.
import * as THREE from '../../vendor/three.module.js';
import { mat, addMesh, box, cyl, batch, canvasTex } from '../machine3d.js';

export const id = 'x-carve-1000mm';

// From the CAD (750 mm rails, travel 500): the rails are travel + 250 long; the tool's axis sits
// 77.5 mm in front of the gantry plates' centre and 125 mm in from each end of travel's rail.
const MARGIN = 125, TOOL_FWD = 77.5;
const H0 = 116.4; // CAD height (floor = 0) of the tool tip at Z 0: router nose 150.4, minus a 34 mm tool
const zc = y => y - H0; // CAD height -> machine Z
const SIDE = 250; // the side board beside the left rail (CAD 813-00004: 250 mm extrusions)

/** Frame dimensions for this travel (mm). */
export function dims(travel = {}, info = {}) {
  const tx = +travel.X || 750, ty = +travel.Y || 750, tz = +travel.Z || 65;
  const rx = tx + 2 * MARGIN, ry = ty + 2 * MARGIN; // rail lengths: 500, 750, 1000
  const xr = MARGIN, xl = MARGIN - rx; // the frame's right and left edges
  const yb = MARGIN + TOOL_FWD, yf = yb - ry; // back and front edges
  const deck = zc(32.7), floor = zc(0), top = zc(349.5);
  return {
    kind: 'router', model: id, travel: { X: tx, Y: ty, Z: tz }, rails: rx,
    width: rx + SIDE, depth: ry, front: yf, back: yb, left: xl - SIDE, right: xr, cx: -tx / 2, cy: -ty / 2,
    deck, floor, top, xl, xr,
    bed: { x: rx - 60, y: ry - 2, cy: (yf + yb) / 2 },
    frame: { c: [(xl - SIDE + xr) / 2, (yf + yb) / 2, deck + 80], r: 0.5 * Math.hypot(rx + SIDE, ry, top - floor) },
    span: Math.max(rx + SIDE, ry),
    info,
  };
}

export function build(travel = {}, info = {}) {
  const d = dims(travel, info);
  const root = new THREE.Group(), base = new THREE.Group(), gantry = new THREE.Group(),
    carriage = new THREE.Group(), slide = new THREE.Group(), spindle = new THREE.Group();
  root.name = 'Inventables X-Carve';
  base.name = 'Frame, Y rails, waste board and side board';
  gantry.name = 'Gantry (Y)';
  carriage.name = 'X carriage';
  slide.name = 'Z slide';
  spindle.name = 'DeWalt 611 router';
  root.add(base, gantry);
  gantry.add(carriage);
  carriage.add(slide);
  slide.add(spindle);

  const black = mat(0x1b1d21, 0.35, 0.5), anod = mat(0x24272c, 0.45, 0.42), dark = mat(0x111214, 0.1, 0.7),
    wheel = mat(0x2b2b2b, 0.05, 0.6), steel = mat(0x9aa3ad, 0.75, 0.33), screw = mat(0xb8bec6, 0.8, 0.3),
    belt = mat(0x101010, 0.0, 0.85), chainMat = mat(0x16181b, 0.05, 0.8), yellow = mat(0xf2b705, 0.1, 0.5),
    mdfEdge = mat(0xb08a5e, 0.02, 0.9), red = mat(0xc4161c, 0.1, 0.5), white = mat(0xd9dde2, 0.2, 0.5);
  const { xl, xr, front: yf, back: yb, deck } = d, rx = d.rails, ry = d.depth;
  const xm = (xl + xr) / 2, ym = (yf + yb) / 2;

  // ---------------------------------------------------------------- base
  // bottom frame: 20 x 20 extrusions, front and back full width, three running front to back
  for (const y of [yf + 10, yb - 10]) box(base, black, xm, y, zc(10), rx, 20, 20);
  for (const x of [xl + 40, xm, xr - 40]) box(base, black, x, ym, zc(10), 20, ry - 42, 20);
  // MDF waste board (12.7 mm), 30 mm in from the rails each side, M5 inserts on a grid
  const tex = canvasTex(512, 512), g = tex.g;
  g.fillStyle = '#cfa577';
  g.fillRect(0, 0, 512, 512);
  let seed = 7;
  const rand = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  for (let i = 0; i < 7000; i++) { g.fillStyle = rand() > 0.5 ? '#bf96684a' : '#e2bf9240'; g.fillRect(rand() * 512, rand() * 512, 2, 1); }
  g.strokeStyle = '#a07b5355'; g.lineWidth = 1;
  for (let i = 0; i <= 16; i++) { g.beginPath(); g.moveTo(i * 32, 0); g.lineTo(i * 32, 512); g.moveTo(0, i * 32); g.lineTo(512, i * 32); g.stroke(); }
  g.fillStyle = '#4e3b2a';
  for (let i = 0; i < 4; i++) for (let j = 0; j < 4; j++) { g.beginPath(); g.arc(64 + 128 * i, 64 + 128 * j, 4, 0, 7); g.fill(); }
  tex.tx.wrapS = tex.tx.wrapT = THREE.RepeatWrapping;
  tex.tx.repeat.set(d.bed.x / 250, d.bed.y / 250); // inserts on about a 62.5 mm pitch (12 x 12 on the 1000 mm board)
  box(base, mdfEdge, xm, ym, deck - 6.35, d.bed.x, d.bed.y, 12.7);
  addMesh(base, new THREE.PlaneGeometry(d.bed.x, d.bed.y), new THREE.MeshStandardMaterial({ map: tex.tx, roughness: 0.93 }), xm, ym, deck + 0.3);
  // Y axes: a MakerSlide rail (CAD 22.4 x 46) standing between two 60 x 113 mm end plates
  const yRailX = { '-1': xl + 15.3, '1': xr - 15.3 };
  for (const s of [-1, 1]) {
    const xe = s < 0 ? xl + 30 : xr - 30;
    for (const y of [yf - 1.35, yb + 1.35]) box(base, anod, xe, y, zc(56.5), 60, 2.7, 113);
    box(base, black, yRailX[s], ym, zc(80), 22.4, ry, 46);
    box(base, dark, yRailX[s] - s * 11.4, ym, zc(80), 0.6, ry - 4, 18); // the T-slot face
    box(base, belt, yRailX[s], ym, zc(103.8), 6.35, ry - 30, 1.6); // GT2 belt, fixed at both rail ends
  }
  // side board: extrusion frame and MDF beside the left rail, the X-Controller on it
  const sx0 = xl - SIDE;
  for (const y of [yf + 10, yb - 10]) box(base, black, sx0 + SIDE / 2, y, zc(10), SIDE, 20, 20);
  for (const x of [sx0 + 10, xl - 39]) box(base, black, x, ym, zc(10), 20, ry - 42, 20);
  box(base, mdfEdge, sx0 + 110.5, ym, zc(26.35), 221, ry - 2, 12.7);
  const xcW = 145, xcD = 260, xcH = 107, xcX = sx0 + 110.5, xcY = ym; // drawings 14064 / 14066; centred, as in Inventables' photos
  box(base, black, xcX, xcY, zc(32.7) + xcH / 2, xcW, xcD, xcH);
  box(base, anod, xcX, xcY - xcD / 2 - 0.8, zc(32.7) + xcH / 2, xcW + 2, 1.6, xcH + 2); // front plate
  cyl(base, dark, xcX - 40, xcY - xcD / 2 + 30, zc(32.7) + xcH + 6, 18, 12, 'z', 20); // e-stop collar
  cyl(base, red, xcX - 40, xcY - xcD / 2 + 30, zc(32.7) + xcH + 18, 15, 12, 'z', 20); // e-stop head
  for (const k of [0, 1, 2]) cyl(base, white, xcX + 10 + 22 * k, xcY - xcD / 2 - 2, zc(32.7) + xcH - 30, 7, 3, 'y', 14); // buttons
  for (let k = 0; k < 6; k++) box(base, dark, xcX - 40 + 16 * k, xcY - xcD / 2 - 1.8, zc(32.7) + 18, 10, 1, 4); // vents

  // ---------------------------------------------------------------- gantry (moves in Y; origin at the tool axis)
  const gy = z => -282.5 - z; // CAD depth -> gantry-local Y
  const plateY = gy(-360);
  for (const s of [-1, 1]) {
    const xp = s < 0 ? xl - 1.35 : xr + 1.35;
    box(gantry, anod, xp, plateY, zc(118), 2.7, 160, 160); // side plate, 160 x 160 mm
    for (const zw of [-430, -290]) for (const yw of [48.85, 112.65]) // V-wheels above and below the rail
      cyl(gantry, wheel, xp - s * 7.85, gy(zw), zc(yw), 11.75, 11, 'x', 16);
    // Y motor outside the plate, shaft inward through it (NEMA 23)
    const xmot = s < 0 ? xl - 2.7 - 25.5 : xr + 2.7 + 25.5; // CAD 10010: body from the plate out to 53.7 mm, pulley inside
    box(gantry, dark, xmot, gy(-345), zc(145.4), 51, 56, 56);
    box(gantry, steel, xmot - s * 4, gy(-345), zc(145.4), 30, 56.8, 56.8);
    box(gantry, black, xp + s * 2, gy(-470), zc(147), 7.2, 29, 95); // drag-chain rail bracket
  }
  // X rail: MakerSlide Extra Wide (CAD 80040, 46 tall x 49 deep), the full rail length
  const railY = gy(-402), railZ = zc(165.35);
  box(gantry, black, xm, railY, railZ, rx, 49, 46);
  box(gantry, dark, xm, railY - 24.8, railZ, rx - 8, 0.8, 20); // front T-slots
  box(gantry, belt, xm, railY - 25.5, railZ + 14, rx - 20, 1.6, 6.35); // X belt along the front, round the motor pulley
  box(gantry, black, xm, gy(-469.2), zc(142.4), rx, 20, 20); // the 20 x 20 rail the X drag chain lies on
  const plaque = canvasTex(512, 64);
  plaque.g.fillStyle = '#e8eaed'; plaque.g.font = '600 40px sans-serif'; plaque.g.textAlign = 'right'; plaque.g.fillText('X-CARVE', 500, 46);
  addMesh(gantry, new THREE.PlaneGeometry(120, 15), new THREE.MeshBasicMaterial({ map: plaque.tx, transparent: true }),
    xr - 75, railY - 25.8, railZ - 6).rotation.x = Math.PI / 2;

  // ---------------------------------------------------------------- X carriage (moves in X)
  box(carriage, anod, 0, gy(-372.5), zc(173.25), 152, 6, 138.5); // carriage plate (CAD 80028)
  for (const xw of [-70, 70]) for (const zw of [-424, -380]) for (const yw of [132.65, 198.05])
    cyl(carriage, wheel, xw, gy(zw), zc(yw), 11.75, 11, 'y', 16);
  box(carriage, dark, 0, gy(-447), zc(210), 56, 77, 56); // X motor behind, above the rail
  box(carriage, steel, 0, gy(-447) + 10, zc(210), 57, 44, 57);
  box(carriage, black, 0, gy(-358.3), zc(202), 46, 22.4, 200); // the fixed Z rail (MakerSlide 200 mm)
  box(carriage, anod, 0, gy(-380.6), zc(305.15), 60, 106, 6.3); // Z top plate (CAD 24028)
  cyl(carriage, screw, 0, gy(-341), zc(229.9), 4.76, 206.4, 'z', 12); // ACME 3/8-12 lead screw
  box(carriage, dark, 0, gy(-401.5), zc(172.8), 56, 56, 77); // Z motor under the top plate
  cyl(carriage, steel, 0, gy(-401.5), zc(322), 9, 11, 'z', 16); // its pulley
  cyl(carriage, steel, 0, gy(-341), zc(318), 9, 11, 'z', 16); // the screw's pulley
  box(carriage, belt, 0, gy(-371.2), zc(318), 20, 60, 6); // GT2 80T loop between them

  // ---------------------------------------------------------------- Z slide and router (tip at local 0,0,0)
  box(slide, anod, 0, gy(-319), zc(229.95), 92, 31, 104); // spindle mount back (CAD 80033)
  const ring = new THREE.CylinderGeometry(48, 48, 104, 32, 1, true);
  ring.rotateX(Math.PI / 2);
  addMesh(slide, ring, mat(0x24272c, 0.45, 0.42), 0, 0, zc(229.95)).material.side = THREE.DoubleSide; // its own material: batch() merges by material
  for (const xw of [-32.35, 32.35]) for (const yw of [191, 271]) cyl(slide, wheel, xw, gy(-349.5), zc(yw), 11.75, 11, 'y', 16);
  box(slide, white, 0, gy(-341), zc(266), 35, 13, 20); // Delrin nut
  cyl(spindle, steel, 0, 0, zc(157.4), 12, 14, 'z', 6); // collet nut
  cyl(spindle, dark, 0, 0, zc(170), 22, 12, 'z', 24); // nose
  cyl(spindle, black, 0, 0, zc(232), 43, 112, 'z', 32); // body in the mount
  cyl(spindle, yellow, 0, 0, zc(318), 44, 60, 'z', 32); // motor housing
  cyl(spindle, dark, 0, 0, zc(349.5) - 1, 36, 2, 'z', 24); // vented cap
  box(spindle, yellow, -46, 0, zc(310), 18, 40, 30); // switch housing
  const toolGroup = new THREE.Group();
  spindle.add(toolGroup);
  function setTool(tool) {
    toolGroup.clear();
    const dia = tool && tool.dia > 0 ? Math.min(25, tool.dia) : 6.35;
    if (tool && tool.kind === 'vee') {
      const ang = ((tool.angle || 90) * Math.PI) / 180;
      const len = Math.max(1, Math.min(20, dia / 2 / Math.tan(ang / 2)));
      cyl(toolGroup, steel, 0, 0, (34 + len) / 2, dia / 2, 34 - len, 'z', 18);
      const cone = new THREE.ConeGeometry(dia / 2, len, 24);
      cone.rotateX(-Math.PI / 2);
      addMesh(toolGroup, cone, screw, 0, 0, len / 2);
    } else {
      cyl(toolGroup, steel, 0, 0, 17, dia / 2, 34, 'z', 18);
    }
  }

  // ---------------------------------------------------------------- drag chains
  // A rolling loop: links keep their pitch; the bend moves half as far as the moving end.
  function chain(parent, axis, fixed, cross, level, dir, radius, count, wide) {
    const group = new THREE.Group();
    parent.add(group);
    group.position.set(axis === 'x' ? fixed : cross, axis === 'x' ? cross : fixed, level);
    group.rotation.z = (axis === 'y' ? Math.PI / 2 : 0) + (dir === 1 ? 0 : Math.PI);
    const step = 15, total = count * step, arc = Math.PI * radius, links = [];
    for (let i = 0; i < count; i++) {
      const link = new THREE.Group();
      group.add(link);
      links.push(link);
      box(link, chainMat, 0, 0, 0, step - 1, wide, 14);
      cyl(link, dark, 4, 0, 0, 3, wide + 2, 'y', 8);
    }
    return end => {
      const straight = (total - arc + dir * (end - fixed)) / 2;
      for (let i = 0; i < count; i++) {
        const t = (i + 0.5) * step - straight, ang = Math.max(0, Math.min(Math.PI, t / radius));
        links[i].position.set(straight + Math.min(t, 0) + radius * Math.sin(ang) - Math.max(0, t - arc), 0, radius * (1 - Math.cos(ang)));
        links[i].rotation.y = -ang;
      }
    };
  }
  const tx = d.travel.X, ty = d.travel.Y;
  // X chain: fixed at the left end of the chain rail behind the gantry, lower run on that rail, bending up
  // to the right of the carriage and back to a bracket on it (Inventables' photos: the loop is right of the router).
  const xR = 50, xLevel = zc(160), xAttach = 0, xFix = xl + 60;
  const chainX = chain(gantry, 'x', xFix, gy(-469.2), xLevel, 1, xR, Math.ceil((tx + 100 + Math.PI * xR) / 15), 30);
  box(carriage, black, 0, (gy(-469.2) + gy(-447)) / 2, xLevel + 2 * xR, 24, gy(-469.2) - gy(-447) + 20, 10);
  // Y chain: lower run along the side board, bending up to the left gantry plate (CAD 14076 / 432-00004)
  const yR = (zc(137) - zc(28)) / 2, yAttach = gy(-420), yFix = -ty / 2 + yAttach;
  const chainY = chain(base, 'y', yFix, xl - 28, zc(28), 1, yR, Math.ceil((ty / 2 + Math.PI * yR + 60) / 15), 30);

  // ---------------------------------------------------------------- motion
  function setTip(p) {
    const [x, y, z] = p;
    gantry.position.y = y;
    carriage.position.x = x;
    slide.position.z = z;
    chainX(x + xAttach);
    chainY(y + yAttach);
  }
  for (const node of [base, gantry, carriage, slide, spindle]) batch(node);
  setTool(null);
  setTip([d.cx, d.cy, -20]);
  return { root, gantry, carriage, slide, spindle, dims: d, setTip, setTool, workOffset: () => [0, 0, 0] };
}
