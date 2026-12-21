// A vertical machining centre (Haas VF-series) as a three.js model: base, saddle (Y), table (X)
// with its T-slots, column, spindle head (Z) with a CAT40 or BT40 nose and holder, the umbrella
// or side-mount tool changer, and the enclosure with its doors open and the upper walls ghosted
// so the work stays in view. A picture of the machine, not its collision model.
//
// Sizes: travels from the profile (read from the control); everything else in proportion to
// the Haas VF-2 spec sheet (30 x 16 x 20 in travel, 36 x 14 in table with three 5/8 in T-slots
// on 4.33 in centres, spindle nose 4 to 24 in above the table, about 101 x 99 x 101 in overall).
//
// Frames (mm). The spindle's axis is fixed at world x = 0, y = 0; the spindle nose (gauge line)
// is at world z = machine Z. The table carries the machine-coordinate frame: a point p in
// machine coordinates on the table sits at world p + workOffset(), workOffset = (-X, -Y, 0), so
// the tool (at machine X, Y) is always over the table point (X, Y). Machine home is 0 on every
// axis and the travel is negative, as on the control: at home the table is left and forward.
import * as THREE from '../vendor/three.module.js';
import { mat, addMesh, box, cyl, canvasTex, batch } from './machine3d.js';

const IN = 25.4;
const NOSE_MIN = 4 * IN; // spindle nose to table at the bottom of Z
const VF2 = { travel: [762, 406, 508], table: [914, 356], height: 101 * IN, floorToTable: 37 * IN };

/** Frame dimensions for the given travel (mm) and what the control said (model, options). */
export function vmcDims(travel, info = {}) {
  const tx = +travel.X || VF2.travel[0], ty = +travel.Y || VF2.travel[1], tz = +travel.Z || VF2.travel[2];
  const tableL = Math.round(tx + (VF2.table[0] - VF2.travel[0])), tableW = Math.round(ty * (VF2.table[1] / VF2.travel[1]));
  const slots = tableW < 420 ? 3 : 5;
  const pitch = slots === 3 ? 4.33 * IN : Math.min(4.33 * IN, tableW / (slots + 0.8));
  const deck = -(tz + NOSE_MIN);
  const floor = deck - VF2.floorToTable;
  const xin = tx / 2 + tableL / 2 + 370; // the table's sweep plus the tool changer and chip room (VF-2: 101 in wide)
  const front = -(ty / 2 + tableW / 2) - 310;
  const colY = ty / 2 + tableW / 2 + 70;
  const back = colY + 760;
  const top = floor + VF2.height * Math.max(0.9, Math.min(1.25, (tz + 600) / (VF2.travel[2] + 600)));
  const width = 2 * xin + 140;
  const pockets = +info.pockets || 20;
  return {
    kind: 'vmc', travel: { X: tx, Y: ty, Z: tz }, deck, floor, top, front, back, depth: back - front, width, cx: 0, xin, colY,
    table: { L: tableL, W: tableW, slots, pitch, slotW: 5 / 8 * IN },
    taper: /BT/i.test(info.taper || '') ? 'BT40' : 'CAT40',
    changer: info.changer === 'side' ? 'side' : 'umbrella', pockets,
    model: info.model || 'VF-2',
    // the whole machine in view: half its diagonal (the work is a zoom away: Follow, or F)
    frame: { c: [80, (front + back) / 2 - 150, (floor + top) / 2 + 60], r: 0.43 * Math.hypot(width + 400, back - front, top - floor) },
    span: Math.max(width, back - front, top - floor),
  };
}

// ---------------------------------------------------------------- geometry helpers
function roundRect(w, h, r) {
  const s = new THREE.Shape(), x = -w / 2, y = -h / 2;
  r = Math.max(0.01, Math.min(r, w / 2 - 0.01, h / 2 - 0.01));
  s.moveTo(x + r, y);
  s.lineTo(x + w - r, y); s.quadraticCurveTo(x + w, y, x + w, y + r);
  s.lineTo(x + w, y + h - r); s.quadraticCurveTo(x + w, y + h, x + w - r, y + h);
  s.lineTo(x + r, y + h); s.quadraticCurveTo(x, y + h, x, y + h - r);
  s.lineTo(x, y + r); s.quadraticCurveTo(x, y, x + r, y);
  return s;
}

/** A box with rounded vertical edges and a small bevel (castings, sheet metal). */
function rbox(parent, material, x, y, z, w, d, h, r = 12, b = 2) {
  const g = new THREE.ExtrudeGeometry(roundRect(w - 2 * b, d - 2 * b, r), {
    depth: Math.max(0.5, h - 2 * b), bevelEnabled: true, bevelThickness: b, bevelSize: b, bevelSegments: 2, curveSegments: 5,
  });
  g.translate(0, 0, -(h - 2 * b) / 2);
  return addMesh(parent, g, material, x, y, z);
}

/** A vertical panel in the XZ plane with a rounded window cut out; thickness along Y. */
function framePanel(parent, material, x, y, z, w, h, t, hole) {
  const s = roundRect(w, h, 6);
  if (hole) {
    const p = new THREE.Path();
    const hs = roundRect(hole.w, hole.h, hole.r || 18);
    p.setFromPoints(hs.getPoints(6).map(v => new THREE.Vector2(v.x + (hole.cx || 0), v.y + (hole.cz || 0))));
    s.holes.push(p);
  }
  const g = new THREE.ExtrudeGeometry(s, { depth: t, bevelEnabled: false, curveSegments: 6 });
  g.translate(0, 0, -t / 2);
  g.rotateX(Math.PI / 2);
  return addMesh(parent, g, material, x, y, z);
}

function glassPane(parent, material, x, y, z, w, h, axis = 'y') {
  const g = new THREE.PlaneGeometry(w, h);
  g.rotateX(Math.PI / 2);
  if (axis === 'x') g.rotateZ(Math.PI / 2);
  const m = addMesh(parent, g, material, x, y, z);
  m.castShadow = false;
  m.renderOrder = 5;
  return m;
}

function label(parent, text, x, y, z, w, h, { bg = '#e9ebee', fg = '#c8102e', font = 'italic 900 104px Arial Black, Arial, sans-serif', facing = -1 } = {}) {
  const { tx, g } = canvasTex(1024, 256);
  g.fillStyle = bg;
  g.fillRect(0, 0, 1024, 256);
  g.fillStyle = fg;
  g.textAlign = 'center';
  g.textBaseline = 'middle';
  g.font = font;
  g.fillText(text, 512, 136, 980);
  const geo = new THREE.PlaneGeometry(w, h);
  geo.rotateX(Math.PI / 2);
  if (facing > 0) geo.rotateZ(Math.PI);
  const m = addMesh(parent, geo, new THREE.MeshStandardMaterial({ map: tx, roughness: 0.55, metalness: 0.1 }), x, y, z);
  m.castShadow = false;
  return m;
}

function pendantScreen() {
  const { tx, g } = canvasTex(512, 384);
  g.fillStyle = '#0c1522'; g.fillRect(0, 0, 512, 384);
  g.fillStyle = '#1d3550'; g.fillRect(0, 0, 512, 34);
  g.fillStyle = '#9fc3e6'; g.font = 'bold 20px Arial'; g.fillText('MEMORY   O01234', 14, 24);
  g.fillStyle = '#112235'; g.fillRect(12, 48, 300, 316); g.fillRect(324, 48, 176, 150); g.fillRect(324, 210, 176, 154);
  g.font = '15px monospace';
  for (let i = 0; i < 15; i++) { g.fillStyle = i === 4 ? '#f2c94c' : '#7fa6c9'; g.fillText(['G01 X1.25 Y-0.5', 'G01 Z-0.25 F20.', 'X3.5', 'Y2.75', 'X1.25', 'G00 Z1.', 'M09', 'M05'][i % 8], 22, 72 + i * 20); }
  g.fillStyle = '#e6f0fa'; g.font = 'bold 22px monospace';
  ['X  -12.3456', 'Y   -6.1234', 'Z   -3.0000'].forEach((t, i) => g.fillText(t, 332, 84 + i * 38));
  g.fillStyle = '#3c8d3c'; g.fillRect(332, 232, 150, 14); g.fillStyle = '#7fa6c9'; g.font = '15px Arial'; g.fillText('SPINDLE LOAD', 332, 268);
  return tx;
}

// ---------------------------------------------------------------- the machine
export function buildVmc(dims) {
  const { deck, floor, top, front, back, xin, colY, table: T, travel } = dims;
  const root = new THREE.Group(), base = new THREE.Group(), saddle = new THREE.Group(), table = new THREE.Group(),
    head = new THREE.Group(), changer = new THREE.Group(), enclosure = new THREE.Group();
  root.name = `Haas ${dims.model}`;
  base.name = 'Base, column and covers'; saddle.name = 'Saddle (Y)'; table.name = 'Table (X)'; head.name = 'Spindle head (Z)';
  changer.name = dims.changer === 'side' ? 'Side-mount tool changer' : 'Umbrella tool changer'; enclosure.name = 'Enclosure';
  root.add(base, saddle, head, changer, enclosure);
  saddle.add(table);

  const sheet = mat(0xe4e7ea, 0.12, 0.48), sheetDark = mat(0x2a2f36, 0.25, 0.55), trim = mat(0x3a4048, 0.3, 0.45),
    casting = mat(0x8d949c, 0.35, 0.58), castingDark = mat(0x5c636b, 0.35, 0.6), steel = mat(0xa9b1ba, 0.85, 0.3),
    ground = mat(0x9aa3ad, 0.9, 0.24), slot = mat(0x30353c, 0.5, 0.55), cover = mat(0xc4cbd2, 0.92, 0.22),
    bellows = mat(0x1d2126, 0.05, 0.85), black = mat(0x15181c, 0.2, 0.6), red = mat(0xc8102e, 0.2, 0.45),
    holderMat = mat(0x6f7882, 0.85, 0.28), nose = mat(0xb8c0c8, 0.85, 0.25), pan = mat(0x6b737c, 0.6, 0.45),
    rubber = mat(0x23272d, 0.05, 0.8), coolant = mat(0x2f6fb3, 0.2, 0.4);
  const glass = new THREE.MeshStandardMaterial({ color: 0xcfe0ea, transparent: true, opacity: 0.13, roughness: 0.05, metalness: 0.1, depthWrite: false, side: THREE.DoubleSide });
  const ghost = new THREE.MeshStandardMaterial({ color: 0xe4e7ea, transparent: true, opacity: 0.22, roughness: 0.5, metalness: 0.1, depthWrite: false, side: THREE.DoubleSide });

  const tcx = -travel.X / 2, tcy = -travel.Y / 2; // the table's centre, machine coordinates
  const tableZ = deck - 45; // the table's mid-height (90 mm thick)

  // ---- base casting under the saddle, and the chip pans either side
  const baseTop = deck - 210;
  rbox(base, castingDark, 0, (front + 200 + colY + 100) / 2, (floor + baseTop) / 2 + 60, 1040, colY + 100 - front - 200, baseTop - floor - 120, 30, 4);
  for (const s of [-1, 1]) {
    const pw = xin - 520;
    const panZ = baseTop - 80;
    const g = box(base, pan, s * (520 + pw / 2), (front + colY) / 2, panZ, pw, colY - front, 8);
    g.rotation.y = s * 0.22; // sloped into the trough
  }
  box(base, pan, 0, front + 120, baseTop - 160, 2 * xin - 40, 200, 10); // the front chip trough
  cyl(base, steel, 0, front + 120, baseTop - 140, 34, 2 * xin - 80, 'x', 20); // chip auger
  for (let i = -12; i <= 12; i++) cyl(base, steel, i * ((xin - 40) / 12.5), front + 120, baseTop - 140, 40, 6, 'x', 16);

  // ---- saddle (moves in Y with the table), with its gibs and the X way covers either side
  const sadW = Math.min(1000, T.L * 0.82), sadD = T.W + 230;
  rbox(saddle, casting, 0, tcy, deck - 150, sadW, sadD, 150, 20, 4);
  for (const s of [-1, 1]) {
    box(saddle, castingDark, 0, tcy + s * (sadD / 2 - 30), deck - 230, sadW - 60, 50, 70); // way blocks
    box(saddle, steel, 0, tcy + s * (T.W / 2 - 40), deck - 98, sadW - 30, 34, 16); // X linear guides
  }
  const xCovers = [-1, 1].map(s => {
    const m = box(saddle, cover, 0, tcy, deck - 66, 1, T.W - 20, 10);
    m.userData.solo = true;
    return { s, m };
  });

  // ---- table (X), machine-coordinate frame: centre (tcx, tcy), top at deck, T-slots along X
  rbox(table, ground, tcx, tcy, tableZ, T.L, T.W, 90, 4, 1.5);
  const slotDepth = 22;
  for (let i = 0; i < T.slots; i++) {
    const y = tcy + (i - (T.slots - 1) / 2) * T.pitch;
    box(table, slot, tcx, y, deck - slotDepth / 2 + 0.4, T.L + 0.6, T.slotW, slotDepth);
    box(table, slot, tcx, y, deck - slotDepth - 6, T.L + 0.6, T.slotW * 1.75, 12); // the T's undercut, seen at the ends
  }
  for (const s of [-1, 1]) {
    box(table, steel, tcx, tcy + s * (T.W / 2 + 7), deck - 30, T.L, 14, 30); // chip lips
    box(table, castingDark, tcx + s * (T.L / 2 + 18), tcy, deck - 50, 36, T.W - 40, 70); // way-cover end plates
  }

  // ---- Y way covers (telescoping, stainless, ribbed): front to the door, back to the column
  const yFront = box(base, cover, 0, 0, deck - 120, 900, 1, 10), yBack = box(base, cover, 0, 0, deck - 120, 900, 1, 10);
  yFront.userData.solo = yBack.userData.solo = true;
  const ribs = { front: [], back: [] };
  for (const k of ['front', 'back']) for (let i = 0; i < 5; i++) {
    const r = box(base, steel, 0, 0, deck - 112, 910, 6, 8);
    r.userData.solo = true;
    ribs[k].push(r);
  }

  // ---- column, its Z ways and bellows, and the spindle motor housing
  const colW = 720, colTop = top - 260, colH = colTop - baseTop;
  rbox(base, casting, 0, colY + 380, baseTop + colH / 2, colW, 760, colH, 30, 5);
  for (const s of [-1, 1]) {
    rbox(base, castingDark, s * (colW / 2 + 20), colY + 420, baseTop + colH * 0.42, 60, 620, colH * 0.84, 14, 3); // side ribs
    box(base, steel, s * 200, colY - 8, (baseTop + colTop) / 2, 44, 16, colH - 80); // Z linear guides
  }
  const bellowUp = new THREE.Group(), bellowDown = new THREE.Group();
  base.add(bellowUp, bellowDown);
  bellowUp.userData.solo = bellowDown.userData.solo = true;
  for (const g of [bellowUp, bellowDown]) for (let i = 0; i < 14; i++) {
    const f = new THREE.Mesh(new THREE.BoxGeometry(480, 26, 14), i % 2 ? bellows : rubber);
    f.castShadow = f.receiveShadow = true;
    g.add(f);
  }

  // ---- spindle head (Z): housing, motor, belt cover, cartridge, nose, holder, tool
  const yF = -175, yB = colY + 40; // housing from in front of the spindle back to the column
  const hz0 = 175, hz1 = 720; // housing from 175 to 720 above the nose: the cartridge shows below it
  rbox(head, sheet, 0, (yF + yB) / 2, (hz0 + hz1) / 2, 420, yB - yF, hz1 - hz0, 40, 6);
  rbox(head, casting, 0, colY - 30, (hz0 + hz1) / 2 - 10, 500, 90, hz1 - hz0 + 30, 16, 3); // the Z saddle on the ways
  rbox(head, trim, 0, yF + 12, hz1 - 40, 424, 30, 60, 10, 2);
  rbox(head, sheetDark, 0, colY - 160, hz1 + 110, 300, 300, 220, 40, 4); // spindle motor
  for (let i = 0; i < 11; i++) box(head, black, 0, colY - 290 + i * 26, hz1 + 110, 308, 6, 200); // cooling fins
  rbox(head, sheet, 0, yF + 150, hz1 + 50, 200, 160, 120, 30, 4); // belt cover
  label(head, dims.model, 0, yF - 1, 400, 140, 34, { bg: '#e4e7ea', fg: '#2a2f36', font: 'bold 120px Arial, sans-serif' });
  // cartridge and spindle nose (the gauge line is local z = 0)
  cyl(head, sheetDark, 0, 0, (hz0 + 70) / 2 + 5, 104, hz0 - 60, 'z', 56); // spindle cartridge
  cyl(head, trim, 0, 0, 70, 112, 14, 'z', 56); // coolant ring
  cyl(head, nose, 0, 0, 36, 80, 54, 'z', 56);
  cyl(head, steel, 0, 0, 6, 70, 12, 'z', 56);
  for (const s of [-1, 1]) box(head, steel, s * 31, 0, -2, 14, 16, 10); // drive keys
  for (let i = 0; i < 6; i++) { // programmable coolant nozzles (SPIGOT ring)
    const a = (i / 6) * Math.PI * 2 + 0.3;
    const n = cyl(head, coolant, 100 * Math.cos(a), 100 * Math.sin(a), 30, 5, 70, 'z', 8);
    n.rotation.x = -0.45 * Math.sin(a); n.rotation.y = 0.45 * Math.cos(a); // aimed in at the tool
  }
  // the holder: CAT40 (thinner flange, orientation notch) or BT40 (thicker, symmetric)
  const isBT = dims.taper === 'BT40';
  const flangeT = isBT ? 22 : 15.9, flangeR = isBT ? 31.5 : 31.75;
  const holder = new THREE.Group();
  head.add(holder);
  cyl(holder, holderMat, 0, 0, -flangeT / 2, flangeR, flangeT, 'z', 40);
  const vg = new THREE.TorusGeometry(flangeR - 1, 3.2, 8, 40);
  addMesh(holder, vg, black, 0, 0, -flangeT / 2);
  if (!isBT) box(holder, black, flangeR - 3, 0, -flangeT / 2, 8, 14, flangeT + 0.4); // CAT orientation notch
  const body = new THREE.CylinderGeometry(22, 16, 62, 36);
  body.rotateX(Math.PI / 2);
  addMesh(holder, body, holderMat, 0, 0, -flangeT - 31);
  cyl(holder, steel, 0, 0, -flangeT - 66, 15, 10, 'z', 24); // collet nut
  const toolGroup = new THREE.Group();
  holder.add(toolGroup);
  const toolTop = -flangeT - 70;
  function setTool(tool) {
    toolGroup.clear();
    const dia = tool && tool.dia > 0 ? Math.min(50, tool.dia) : 12.7;
    const len = Math.max(30, Math.min(90, dia * 3.5));
    cyl(toolGroup, steel, 0, 0, toolTop - len * 0.3, dia / 2, len * 0.6, 'z', 20);
    const flute = new THREE.CylinderGeometry(dia / 2 * 0.98, dia / 2 * 0.98, len * 0.45, 20);
    flute.rotateX(Math.PI / 2);
    addMesh(toolGroup, flute, holderMat, 0, 0, toolTop - len * 0.6 - len * 0.22);
  }
  setTool(null);

  // ---- tool changer: umbrella carousel (standard) or side-mount (SMTC)
  if (dims.changer === 'side') {
    const mx = -(colW / 2 + 330);
    rbox(changer, sheet, mx, colY + 160, 260, 560, 620, 900, 24, 4);
    rbox(changer, sheetDark, mx - 2, colY - 150, 260, 520, 10, 820, 18, 2);
    glassPane(changer, glass, mx, colY - 156, 300, 420, 600);
    for (let i = 0; i < 12; i++) cyl(changer, holderMat, mx - 160 + (i % 6) * 64, colY - 100, 120 + Math.floor(i / 6) * 260, 30, 40, 'z', 20);
    const arm = new THREE.Group();
    changer.add(arm);
    arm.position.set(-210, colY - 170, -60);
    box(arm, castingDark, 0, 0, 0, 400, 60, 50).rotation.z = 0.4;
    for (const s of [-1, 1]) cyl(arm, holderMat, s * 185 * Math.cos(0.4), s * 185 * Math.sin(0.4), -20, 34, 30, 'z', 24);
    cyl(arm, steel, 0, 0, 40, 40, 60, 'z', 24);
  } else {
    const R = 300, cx = -(R + 210), cy = colY - R * 0.15, cz = 120;
    const car = new THREE.Group();
    changer.add(car);
    car.position.set(cx, cy, cz);
    const dome = new THREE.SphereGeometry(R + 40, 40, 12, 0, Math.PI * 2, 0, Math.PI / 2.6);
    dome.rotateX(Math.PI / 2);
    addMesh(car, dome, sheet, 0, 0, 30);
    cyl(car, castingDark, 0, 0, 10, R + 20, 24, 'z', 48);
    for (let i = 0; i < dims.pockets; i++) {
      const a = (i / dims.pockets) * Math.PI * 2;
      const px = R * Math.cos(a), py = R * Math.sin(a);
      box(car, trim, px, py, -14, 70, 46, 22).rotation.z = a;
      cyl(car, holderMat, px, py, -40, 31, 16, 'z', 24);
      const b = new THREE.CylinderGeometry(20, 12, 70, 16);
      b.rotateX(Math.PI / 2);
      addMesh(car, b, holderMat, px, py, -84);
      if (i % 3 !== 1) cyl(car, steel, px, py, -140, 5 + (i % 4) * 2, 50, 'z', 12);
    }
    rbox(changer, castingDark, cx + R * 0.55, colY + 80, cz + 120, 340, 260, 120, 18, 3); // slide and bracket
    box(changer, steel, cx + R * 0.7, colY - 10, cz + 120, 420, 30, 24);
  }

  // ---- enclosure: plinth, walls with the upper parts ghosted, doors slid open, roof ghosted
  const wallT = 18, plinthH = 120, yMid = (front + back) / 2, depth = back - front;
  const doorTop = top - 230, sillZ = deck + 20;
  rbox(enclosure, sheetDark, 0, yMid, floor + plinthH / 2, 2 * xin + 120, depth + 40, plinthH, 10, 3);
  for (const s of [-1, 1]) {
    const x = s * (xin + 40);
    rbox(enclosure, sheet, x, yMid, (floor + plinthH + sillZ) / 2, 60, depth, sillZ - floor - plinthH, 10, 3); // lower side wall
    const up = new THREE.Mesh(new THREE.BoxGeometry(wallT, depth - 40, top - sillZ), ghost);
    up.position.set(x, yMid, (sillZ + top) / 2);
    enclosure.add(up);
    for (const z of [sillZ + 6, top - 10]) rbox(enclosure, sheet, x, yMid, z, 64, depth, 24, 6, 2); // rails
    for (const y of [front + 30, back - 30]) rbox(enclosure, sheet, x, y, (sillZ + top) / 2, 64, 60, top - sillZ, 8, 2); // posts
  }
  // back wall and the electrical cabinet behind the column
  rbox(enclosure, sheet, 0, back + 10, (floor + top) / 2, 2 * xin + 120, 30, top - floor, 8, 3);
  rbox(enclosure, sheet, xin * 0.45, back + 240, floor + 1000, 900, 420, 1900, 16, 4);
  // front: apron below the doors, the header with the logo, fixed side panels and two doors
  const openW = Math.min(1250, xin * 1.25);
  rbox(enclosure, sheet, 0, front, (floor + plinthH + sillZ) / 2, 2 * xin + 120, 70, sillZ - floor - plinthH, 10, 3);
  box(enclosure, trim, 0, front - 36, sillZ - 30, 2 * xin + 100, 4, 18);
  rbox(enclosure, sheet, 0, front, (doorTop + top) / 2 + 10, 2 * xin + 120, 70, top - doorTop + 20, 12, 3);
  box(enclosure, black, 0, front - 36, doorTop + 18, 2 * xin + 100, 3, 10);
  const doorW = (2 * xin + 120 - openW) / 2 + 160;
  for (const s of [-1, 1]) {
    const dx = s * (xin + 60 - doorW / 2);
    // fixed side panel (behind) and the door (in front), both with windows
    framePanel(enclosure, sheet, s * (xin + 60 - (doorW - 160) / 2), front + 14, (sillZ + doorTop) / 2, doorW - 160, doorTop - sillZ, 16,
      { w: doorW - 300, h: doorTop - sillZ - 260, cz: 40, r: 20 });
    glassPane(enclosure, glass, s * (xin + 60 - (doorW - 160) / 2), front + 14, (sillZ + doorTop) / 2 + 40, doorW - 300, doorTop - sillZ - 260);
    framePanel(enclosure, sheet, dx, front - 24, (sillZ + doorTop) / 2 + 10, doorW, doorTop - sillZ + 20, 22,
      { w: doorW - 150, h: doorTop - sillZ - 200, cz: 50, r: 24 });
    glassPane(enclosure, glass, dx, front - 24, (sillZ + doorTop) / 2 + 60, doorW - 150, doorTop - sillZ - 200);
    rbox(enclosure, black, s * (xin + 60 - doorW + 40), front - 52, (sillZ + doorTop) / 2, 26, 34, 420, 8, 2); // handle
    box(enclosure, trim, dx, front - 37, sillZ + 40, doorW - 20, 4, 40);
  }
  const roof = new THREE.Mesh(new THREE.BoxGeometry(2 * xin + 100, depth - 60, 10), ghost);
  roof.position.set(0, yMid, top + 5);
  enclosure.add(roof);
  box(enclosure, trim, 0, yMid, top + 12, 2 * xin + 120, 40, 8);
  // the control pendant on its arm, front right
  const pend = new THREE.Group();
  enclosure.add(pend);
  pend.position.set(xin + 170, front - 90, sillZ + 420);
  pend.rotation.z = -0.45; // turned toward the operator at the doors
  rbox(pend, sheetDark, 0, 0, 0, 420, 120, 620, 24, 4);
  const scr = new THREE.PlaneGeometry(330, 250);
  scr.rotateX(Math.PI / 2);
  const screen = addMesh(pend, scr, new THREE.MeshBasicMaterial({ map: pendantScreen() }), 0, -61, 150);
  screen.castShadow = false;
  rbox(pend, mat(0xd5d9de, 0.1, 0.6), 0, -61, -120, 360, 4, 250, 6, 1); // keypad
  for (let i = 0; i < 40; i++) box(pend, i === 39 ? red : trim, -150 + (i % 10) * 33, -64, -40 - Math.floor(i / 10) * 50, 24, 3, 30);
  cyl(pend, red, 140, -66, -260, 26, 12, 'y', 24); // E-stop
  cyl(pend, steel, -100, 30, 380, 30, 260, 'z', 16);
  box(pend, steel, -100, 30, 510, 40, 260, 40);
  // the work light inside, under the roof
  rbox(enclosure, mat(0xfafbfc, 0, 0.3), -xin * 0.5, colY - 120, top - 60, 500, 60, 30, 10, 2);

  for (const g of [base, saddle, table, head, changer, enclosure, pend, ...changer.children.filter(c => c.isGroup)]) batch(g);

  // ---- motion
  let tip = [NaN, NaN, NaN];
  function stretch(m, a, b, axis) { // a box mesh of unit length along axis, from a to b
    const len = Math.max(1, b - a);
    m.scale[axis] = len;
    m.position[axis] = (a + b) / 2;
    m.visible = b - a > 2;
  }
  function setTip(pt) {
    const [x, y, z] = pt.map(Number);
    if (x === tip[0] && y === tip[1] && z === tip[2]) return;
    tip = [x, y, z];
    saddle.position.y = -y; // the saddle and table: the table point (X, Y) is under the spindle
    table.position.x = -x;
    head.position.z = z;
    // X covers from the table's ends to the enclosure's sides (saddle frame: x is world x)
    const tl = tcx - x - T.L / 2 - 36, tr = tcx - x + T.L / 2 + 36;
    stretch(xCovers[0].m, -xin + 20, tl, 'x');
    stretch(xCovers[1].m, tr, xin - 20, 'x');
    // Y covers from the saddle to the door and to the column (base frame: world)
    const sf = tcy - y - sadD / 2, sb = tcy - y + sadD / 2;
    stretch(yFront, front + 40, sf, 'y');
    stretch(yBack, sb, colY - 10, 'y');
    ribs.front.forEach((r, i) => { r.position.y = front + 40 + (sf - front - 40) * ((i + 0.5) / 5); r.visible = yFront.visible; });
    ribs.back.forEach((r, i) => { r.position.y = sb + (colY - 10 - sb) * ((i + 0.5) / 5); r.visible = yBack.visible; });
    // bellows above and below the head on the column face
    const hb = z + hz0 - 20, ht = z + hz1 + 20;
    const fold = (g, a, b) => g.children.forEach((f, i) => { const k = (i + 0.5) / g.children.length; f.position.set(0, colY - 20, a + (b - a) * k); f.scale.z = Math.max(0.2, (b - a) / g.children.length / 14); f.visible = b - a > 20; });
    fold(bellowDown, baseTop + 80, hb);
    fold(bellowUp, ht, colTop - 40);
  }
  setTip([-travel.X / 2, -travel.Y / 2, -travel.Z * 0.45]);
  return {
    root, dims, setTip, setTool,
    workOffset: () => [-tip[0], -tip[1], 0],
    toolWorld: () => [0, 0, tip[2]],
    parts: { base, saddle, table, head, changer, enclosure },
  };
}
