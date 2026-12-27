// The Haas Mini Mill and Super Mini Mill (the 2024 redesign: 16 x 14 x 15 in) as a three.js model, from
// Haas's own Machine Layout Drawings MINI MILL dated 1/8/2024 [MLD] and SUPER MINI MILL dated 1/10/2024
// [MLDS], and Haas's published specifications [HC]. Haas offers solid models on its product pages, but
// its site terms say everything there "may not be used ... without the written permission of Haas
// Automation", so no Haas CAD is used or shipped here: everything is built from the drawings'
// printed dimensions, with a few sizes read off the drawings by scale (each marked "read").
// docs/machines/haas-mini-mill/SOURCES.md has every number.
//
// Moving groups the simulator drives: saddle (Y) carrying the table (X), the spindle head (Z), the tool
// changer (Mini Mill: a 10-pocket umbrella, 20 as an option, that slides in X and indexes; Super Mini
// Mill: a 30-pocket side-mount carousel and its double arm), and the optional HRT160 platter (A).
// Options from info: { rotary: 'HRT160', vise: true, pockets, changer: 'umbrella' | 'side' |
// 'side_mount', taper, model, preset }.
//
// Frames (mm), as vmc3d.js and haas-vf-2.js: the spindle axis is fixed at world x = 0, y = 0; the
// spindle nose (gauge line) is at world z = machine Z. The table carries the machine-coordinate frame:
// workOffset() = (-X, -Y, 0). Home is 0 on every axis, travel negative. The table top is at deck =
// -(Z travel + 4 in): the nose is 4 in above the table at the bottom of Z and 19 in at home [HC].
import * as THREE from '../../vendor/three.module.js';
import { mat, addMesh, box, cyl, canvasTex, batch } from '../machine3d.js';

export const id = 'haas-mini-mill';

const IN = 25.4;
// [MLD] / [MLDS] pages and [HC]; see SOURCES.md for each. x is from the spindle axis (+ right, looking
// at the front), y from the spindle axis (+ back), z above the floor unless said.
const MLD = {
  travel: [406, 356, 381], // 16 x 14 x 15 in [HC]
  table: [914, 305], // 36 x 12 in [HC]; MLD p5 draws 914 mm long, slots at 0 and +-110 mm
  slotPitch: 110.0, slotW: 16, slots: 3, // 4.33 in centres, 16 mm slots [HC][MLD p5]
  noseMin: 4 * IN, // nose to table at the bottom of Z [HC]
  floorToTable: 855, // TABLE 33.7 in [MLD p3]
  spindleHome: 1346, // SPINDLE 53 in: the nose at Z home [MLD p3] (855 + 483 = 1338, inside the drawing's 13 mm)
  headTop: 2288, // SPINDLE MAX 90.1 in: the head's top at Z home [MLD p3]
  carrierTop: 2565, // CABLE CARRIER 101 in (operational height) [MLD p1, p3]
  roof: 1787, // ENCLOSURE 70.4 in [MLD p3]
  heatRegen: 2166, // HEAT REGEN 85.3 in [MLD p3]
  windowZ: [743, 1505], // door WINDOW BOTTOM 29.25 in, WINDOW TOP 59.25 in [MLD p3]
  front: -596, // SPINDLE CL 23.5 in behind the enclosure front [MLD p3 top view]
  back: 435, // ENCLOSURE 40.6 in deep (1031 - 596) [MLD p3]
  airCab: 732, elecCab: 1133, // AIR CABINET 52.3 in, ELECTRIC CABINET 68.1 in from the front [MLD p3]
  tankBack: 1284, // COOLANT TANK 74 in from the front [MLD p3]
  doorDepth: 279, // DOOR DEPTH 11 in [MLD p3]
  sideWindow: 583, // AUTO WINDOW 22.9 in, right side [MLD p3]
  chuteZ: 406, chuteY: 257, // CHIP CHUTE 16 in high, 10.1 in behind the front [MLD p3]
  convOut: 336, convW: 483, // CONVENIENCE PACKAGE 13.2 in in front, 19 in wide [MLD p3]
  pendSwing: 564, // PENDANT SWING 22.2 in [MLD p3]
  pads: 76, // levelling pad height 3 in [MLD p1]
  // read off the MLD p3 front view by scale (4.23 mm per drawing unit at 150 dpi, +-25 mm) and the top view (+-40 mm):
  left: -1030, right: 780, // enclosure sides (front view -990 / +787, top view -1066 / +777)
  skirtZ: 558, // the enclosure's bottom edge; the base casting stands open below it
  zones: [-355, 250], // the front's left panel | door frame | pendant panel
  doorWin: [-195, 211], // the door window's x extent
  pendant: { x: [292, 787], z: [1193, 1734] },
  headW: 338, headBottom: 130, // head cover width; its bottom above the nose
  headFront: -130, // the head's nose casting in front of the spindle axis (top view)
  colY: 400, // the column's ways: behind the table's back edge at Y home (178 + 152 = 330)
  base: { w: 710, y: [-470, 760] }, // base casting under the enclosure (front view 710 wide)
  regen: { x: [169, 355], top: 2166 }, regen2: { x: [355, 460], top: 1936 }, // regen2 top from the p2 side view
  tcCover: { x: [-456, -173], top: 1946 }, // the box on the roof over the umbrella's slide
  shelf: { x: [-986, -503], z: [1425, 1565] }, tray: { z: [706, 1002] }, // the left panel's shelf and tray
  chuteBox: { x: [-1271, -990], z: [482, 736] },
  rearCab: { x: [300, 652] }, // the electric and air cabinets behind, right (top view)
  // MLD p2 right side view, read by scale (0.2624 px/mm at 200 dpi, +-25 mm): the electric cabinet hangs
  // from 606 mm (AIR 23.9 in) to 1913 mm (POWER 75.3 in, its top); the heat regen sits behind on a frame
  elecZ: [606, 1913],
  regenY: [872, 1081], regen2Y: [528, 1104],
  // the shelf and the convenience tray seen from the side [MLD p2]: (out from the front, height) points
  shelfProfile: [[0, 1560], [333, 1550], [318, 1420], [0, 1470]],
  trayProfile: [[0, 1002], [299, 1002], [76, 857], [276, 714], [0, 686]],
  // the Z cable carrier: an arch from the head's top back over to the column, its top 101 in [MLD p1 iso, p3]
  carrier: { w: 135, link: 55, r: 265, foot: -90 }, // foot and radius read off the iso: front of the head to the column cover
  tankX: [-1104, -406], // the coolant tank cart, left (front view)
  // umbrella [MLD p5 Section A-A / B-B]: 10 pockets on a 15 in (380 mm) circle, centre 15.5 in (395 mm)
  // from the spindle retracted, travel 8.1 in (205 mm); 20 pockets: 23 in (585), 20.5 in (521), 9 in (228)
  umbrella10: { toolCircle: 380, travel: 205, retracted: 395 },
  umbrella20: { toolCircle: 585, travel: 228, retracted: 521 },
  // side mount [MLDS p5, p6]: 30 pockets on a 25.3 in (641 mm) circle, 12 deg apart; the double arm's tool
  // circle 20.9 in (530 mm), its hub 10.07 in (256 mm) left of and 2.7 in (69 mm) behind the spindle;
  // TOOL CHANGER top 84.7 in (2150 mm) [MLDS p3]; its cover's x extent read off the front view
  smtc: { pocketCircle: 641, pitchDeg: 12, armCircle: 530, hub: [-256, 69], top: 2150, cover: [-860, -160] },
};
const HRT160 = { platter: 160, centre: 127.0, body: [260, 200, 210] }; // [UK HRT160] platter 160 mm, centre height 127 mm. The housing size is NOT sourced (as in haas-vf-2.js)
const VISE = { L: 463.75, W: 187.73, H: 110.74, body: 73.03, jaw: 150.0, jawH: 44.07 }; // Haas 6 in vise 05-0404 [haastooling]

function changerKind(info = {}) {
  const c = String(info.changer || '').toLowerCase();
  if (c === 'side' || c === 'side_mount') return 'side_mount';
  if (c === 'umbrella') return 'umbrella';
  return /super/i.test(`${info.model || ''} ${info.preset || ''}`) || +info.pockets >= 24 ? 'side_mount' : 'umbrella';
}

/** Frame dimensions for this travel (mm). The Mini Mill's own sizes. */
export function dims(travel = {}, info = {}) {
  const tx = +travel.X || MLD.travel[0], ty = +travel.Y || MLD.travel[1], tz = +travel.Z || MLD.travel[2];
  const deck = -(tz + MLD.noseMin);
  const floor = deck - MLD.floorToTable;
  const top = floor + MLD.roof;
  const changer = changerKind(info);
  const pockets = changer === 'side_mount' ? 30 : (+info.pockets === 20 ? 20 : 10);
  const tableL = Math.round(tx + (MLD.table[0] - MLD.travel[0])), tableW = Math.round(ty * (MLD.table[1] / MLD.travel[1]));
  const left = MLD.left - Math.max(0, tx - MLD.travel[0]) / 2, right = MLD.right + Math.max(0, tx - MLD.travel[0]) / 2;
  const front = MLD.front - Math.max(0, ty - MLD.travel[1]) / 2, back = MLD.elecCab + Math.max(0, ty - MLD.travel[1]) / 2;
  const width = right - left;
  const sup = changer === 'side_mount';
  return {
    kind: 'vmc', model3d: id, travel: { X: tx, Y: ty, Z: tz }, deck, floor, top, front, back, depth: back - front,
    width, cx: (left + right) / 2, xin: width / 2, left, right, colY: MLD.colY, encBack: MLD.back,
    table: { L: tableL, W: tableW, slots: MLD.slots, pitch: MLD.slotPitch, slotW: MLD.slotW },
    taper: /BT/i.test(info.taper || '') ? 'BT40' : 'CAT40',
    changer, pockets, model: info.model || (sup ? 'Super Mini Mill' : 'Mini Mill'),
    rotary: info.rotary ? String(info.rotary).toUpperCase() : null, vise: !!info.vise,
    umbrella: sup ? null : { ...(pockets === 20 ? MLD.umbrella20 : MLD.umbrella10) },
    smtc: sup ? { ...MLD.smtc } : null,
    frame: { c: [(left + right) / 2 - 80, (front + back) / 2 - 150, floor + 1150], r: 0.43 * Math.hypot(width + 700, back - front + 300, MLD.carrierTop + 100) },
    span: Math.max(width + 700, back - front, MLD.carrierTop),
  };
}

// ---------------------------------------------------------------- helpers (as haas-vf-2.js)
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

function rbox(parent, material, x, y, z, w, d, h, r = 12) {
  const g = new THREE.ExtrudeGeometry(roundRect(w, d, r), { depth: h, bevelEnabled: false, curveSegments: 4 });
  g.translate(0, 0, -h / 2);
  return addMesh(parent, g, material, x, y, z);
}

/** A panel in the XZ plane (thickness along Y) with a rectangular window. */
function framePanel(parent, material, x, y, z, w, h, t, hole) {
  const s = roundRect(w, h, 6);
  if (hole) {
    const p = new THREE.Path();
    p.setFromPoints(roundRect(hole.w, hole.h, hole.r || 14).getPoints(4).map(v => new THREE.Vector2(v.x + (hole.cx || 0), v.y + (hole.cz || 0))));
    s.holes.push(p);
  }
  const g = new THREE.ExtrudeGeometry(s, { depth: t, bevelEnabled: false, curveSegments: 4 });
  g.translate(0, 0, -t / 2);
  g.rotateX(Math.PI / 2);
  return addMesh(parent, g, material, x, y, z);
}

// a prism from a 2D profile: plane 'yz' (points [out from y0 toward -y, z]) extruded along x from x0 to x1,
// or plane 'xz' (points [x, z]) extruded along y from y0 to y1. Heights are world z.
function prism(parent, material, pts, plane, a0, a1, y0 = 0) {
  const sh = new THREE.Shape();
  pts.forEach(([u, v], i) => (i ? sh.lineTo(plane === 'yz' ? -u : u, v) : sh.moveTo(plane === 'yz' ? -u : u, v)));
  const g = new THREE.ExtrudeGeometry(sh, { depth: a1 - a0, bevelEnabled: false });
  const pos = g.attributes.position;
  for (let i = 0; i < pos.count; i++) {
    const a = pos.getX(i), b = pos.getY(i), c = pos.getZ(i);
    if (plane === 'yz') pos.setXYZ(i, a0 + c, y0 + a, b); // det +1: windings kept
    else pos.setXYZ(i, a, a1 - c, b);
  }
  g.computeVertexNormals();
  const m = new THREE.Mesh(g, material);
  m.castShadow = m.receiveShadow = true;
  parent.add(m);
  return m;
}
function pane(parent, material, x, y, z, w, h, axis = 'y') {
  const g = new THREE.PlaneGeometry(w, h);
  g.rotateX(Math.PI / 2);
  if (axis === 'x') g.rotateZ(Math.PI / 2);
  const m = addMesh(parent, g, material, x, y, z);
  m.castShadow = false;
  m.renderOrder = 5;
  return m;
}

const hasDom = typeof document !== 'undefined';
function decal(parent, draw, x, y, z, w, h) {
  if (!hasDom) return null; // node tests: no canvas
  const { tx, g } = canvasTex(1024, Math.round(1024 * h / w));
  draw(g, 1024, Math.round(1024 * h / w));
  const geo = new THREE.PlaneGeometry(w, h);
  geo.rotateX(Math.PI / 2);
  const m = addMesh(parent, geo, new THREE.MeshStandardMaterial({ map: tx, roughness: 0.5, metalness: 0.1, transparent: true }), x, y, z);
  m.castShadow = false;
  return m;
}

function badge(text) {
  return (g, w, h) => {
    g.fillStyle = '#ffffff'; g.fillRect(0, 0, w, h);
    g.fillStyle = '#c8102e'; g.fillRect(0, 0, w, h * 0.22);
    g.fillStyle = '#2a2f36';
    g.font = `italic 900 ${h * 0.36}px Arial Black, Arial, sans-serif`;
    g.textAlign = 'center'; g.textBaseline = 'middle';
    g.fillText(text, w / 2, h * 0.62, w * 0.92);
  };
}

function haasMark(g, w, h) {
  g.clearRect(0, 0, w, h);
  g.fillStyle = '#c8102e';
  g.font = `italic 900 ${h * 0.72}px Arial Black, Arial, sans-serif`;
  g.textAlign = 'center'; g.textBaseline = 'middle';
  g.fillText('HAAS', w / 2, h * 0.55, w * 0.94);
}

function pendantScreen(g, w, h) {
  g.fillStyle = '#0c1522'; g.fillRect(0, 0, w, h);
  g.fillStyle = '#1d3550'; g.fillRect(0, 0, w, h * 0.09);
  g.fillStyle = '#9fc3e6'; g.font = `bold ${h * 0.055}px Arial`; g.fillText('OPERATION: MEM   O01234', w * 0.03, h * 0.065);
  g.fillStyle = '#112235'; g.fillRect(w * 0.02, h * 0.13, w * 0.58, h * 0.84); g.fillRect(w * 0.63, h * 0.13, w * 0.35, h * 0.4);
  g.font = `${h * 0.045}px monospace`;
  ['G00 G90 G54 X-10. Y0.', 'S6000 M03', 'G43 H01 Z25. M08', 'G01 Z-10. F300.', 'X110. F1500.', 'G00 Z5.', 'T5 M06']
    .forEach((t, i) => { g.fillStyle = i === 4 ? '#f2c94c' : '#7fa6c9'; g.fillText(t, w * 0.04, h * (0.2 + i * 0.07)); });
  g.fillStyle = '#e6f0fa'; g.font = `bold ${h * 0.06}px monospace`;
  ['X -12.3456', 'Y  -6.1234', 'Z  -3.0000'].forEach((t, i) => g.fillText(t, w * 0.65, h * (0.22 + i * 0.1)));
}

// ---------------------------------------------------------------- the machine
export function build(travel = {}, info = {}) {
  const d = dims(travel, info);
  const { deck, floor, front, left, right, table: T } = d;
  const tx = d.travel.X, ty = d.travel.Y;
  const fz = z => floor + z; // heights above the floor, as the drawing gives them
  const sup = d.changer === 'side_mount';

  const root = new THREE.Group(), base = new THREE.Group(), saddle = new THREE.Group(), table = new THREE.Group(),
    head = new THREE.Group(), changer = new THREE.Group(), carousel = new THREE.Group(), arm = new THREE.Group(),
    enclosure = new THREE.Group(), rotary = new THREE.Group(), platter = new THREE.Group(), vise = new THREE.Group();
  root.name = `Haas ${d.model}`;
  base.name = 'Base, column and covers'; saddle.name = 'Saddle (Y)'; table.name = 'Table (X)'; head.name = 'Spindle head (Z)';
  changer.name = sup ? 'Side-mount tool changer' : 'Umbrella tool changer (slide, X)'; carousel.name = 'Carousel (index)';
  arm.name = 'Double arm (side mount)'; enclosure.name = 'Enclosure';
  rotary.name = 'HRT160 rotary (A option)'; platter.name = 'A platter'; vise.name = 'Haas 6 in vise (option)';
  root.add(base, saddle, head, changer, enclosure);
  saddle.add(table);
  table.add(rotary, vise);
  changer.add(carousel);
  if (sup) changer.add(arm);

  const sheet = mat(0xe3e6e9, 0.12, 0.5), sheetDark = mat(0x2b3037, 0.25, 0.55), sheetGrey = mat(0x6d747c, 0.25, 0.5),
    trim = mat(0x41474f, 0.3, 0.45), casting = mat(0x8d949c, 0.35, 0.58), castingDark = mat(0x3d434a, 0.35, 0.6),
    steel = mat(0xa9b1ba, 0.85, 0.3), ground = mat(0x9aa3ad, 0.9, 0.24), slotM = mat(0x30353c, 0.5, 0.55),
    cover = mat(0xc4cbd2, 0.92, 0.22), bellows = mat(0x1d2126, 0.05, 0.85), black = mat(0x15181c, 0.2, 0.6),
    red = mat(0xc8102e, 0.2, 0.45), holderMat = mat(0x6f7882, 0.85, 0.28), nose = mat(0xb8c0c8, 0.85, 0.25),
    pan = mat(0x6b737c, 0.6, 0.45), coolant = mat(0x2f6fb3, 0.2, 0.4), blue = mat(0x2a4f7a, 0.3, 0.5);
  const sheetSide = sheet; // the extruded hoppers (their windings face out)
  const glass = new THREE.MeshStandardMaterial({ color: 0xcfe0ea, transparent: true, opacity: 0.14, roughness: 0.05, metalness: 0.1, depthWrite: false, side: THREE.DoubleSide });
  const ghost = new THREE.MeshStandardMaterial({ color: 0xe3e6e9, transparent: true, opacity: 0.2, roughness: 0.5, metalness: 0.1, depthWrite: false, side: THREE.DoubleSide });

  const tcx = -tx / 2, tcy = -ty / 2; // the table's centre, machine coordinates
  const colY = MLD.colY, encBack = MLD.back;

  // ---- base casting: stands on levelling pads, open below the enclosure skirt [MLD p3 front view]
  const baseTop = deck - 200;
  const [by0, by1] = MLD.base.y;
  rbox(base, castingDark, 0, (by0 + by1) / 2, (fz(MLD.pads + 40) + baseTop) / 2, MLD.base.w, by1 - by0, baseTop - fz(MLD.pads + 40), 24);
  for (const sx of [-1, 1]) for (const y of [by0 + 90, by1 - 90]) {
    cyl(base, black, sx * (MLD.base.w / 2 - 40), y, fz(MLD.pads / 2), 55, MLD.pads, 'z', 16); // pads
  }
  for (const sx of [-1, 1]) { // the two triangular windows in the base's front face (front view)
    const g = new THREE.CylinderGeometry(70, 70, 8, 3); g.rotateX(Math.PI / 2);
    addMesh(base, g, black, sx * 150, by0 - 3, fz(250));
  }
  box(base, pan, 0, (front + colY) / 2, baseTop - 40, d.width - 160, colY - front - 40, 6); // chip pan

  // ---- saddle (Y), with the X way covers
  const sadW = 640, sadD = T.W + 200;
  rbox(saddle, casting, 0, tcy, deck - 135, sadW, sadD, 130, 18);
  for (const s of [-1, 1]) box(saddle, steel, 0, tcy + s * (T.W / 2 - 40), deck - 82, sadW - 30, 30, 14);
  const xCovers = [-1, 1].map(() => { const m = box(saddle, cover, 0, tcy, deck - 62, 1, T.W - 20, 8); m.userData.solo = true; return m; });

  // ---- table (X): 914 x 305, three 16 mm T-slots on 110 mm centres [HC][MLD p5]
  rbox(table, ground, tcx, tcy, deck - 38, T.L, T.W, 76, 4);
  for (let i = 0; i < T.slots; i++) {
    const y = tcy + (i - (T.slots - 1) / 2) * T.pitch;
    box(table, slotM, tcx, y, deck - 11 + 0.4, T.L + 0.6, T.slotW, 22); // slot A = 0.628 in [MLD p5]
    box(table, slotM, tcx, y, deck - 22 - 8, T.L + 0.6, 1.06 * IN, 16); // slot B = 1.06 in
  }
  for (const s of [-1, 1]) box(table, castingDark, tcx + s * (T.L / 2 + 15), tcy, deck - 45, 30, T.W - 40, 60);

  // ---- options on the table: HRT160 (A axis) at the left end, the Haas 6 in vise in the middle
  if (d.rotary) {
    const [bw, bd, bh] = HRT160.body;
    const rx = tcx - T.L / 2 + 50 + bw / 2;
    rbox(rotary, blue, rx, tcy, deck + bh / 2, bw, bd, bh, 16);
    rbox(rotary, castingDark, rx - 20, tcy, deck + 12, bw + 60, bd + 40, 24, 6);
    cyl(rotary, black, rx - bw / 2 - 30, tcy, deck + bh * 0.55, 34, 60, 'x', 20);
    platter.position.set(rx + bw / 2 + 12, tcy, deck + HRT160.centre);
    rotary.add(platter);
    cyl(platter, ground, 0, 0, 0, HRT160.platter / 2, 24, 'x', 48);
    for (let i = 0; i < 6; i++) {
      const a = (i / 6) * Math.PI * 2;
      const s = box(platter, slotM, 12.5, Math.cos(a) * 45, Math.sin(a) * 45, 2, 10, 60);
      s.rotation.x = a + Math.PI / 2;
    }
    platter.userData.solo = true;
  }
  if (d.vise) {
    const vy = tcy, vx = tcx + 60;
    rbox(vise, casting, vx, vy, deck + VISE.body / 2, VISE.W, VISE.L - 40, VISE.body, 6);
    rbox(vise, steel, vx, vy - VISE.L / 2 + 60, deck + VISE.body + VISE.jawH / 2, VISE.jaw, 40, VISE.jawH, 2);
    rbox(vise, steel, vx, vy + 30, deck + VISE.body + VISE.jawH / 2, VISE.jaw, 40, VISE.jawH, 2);
    cyl(vise, steel, vx, vy + VISE.L / 2, deck + 24, 9, 60, 'y', 16);
  }

  // ---- Y way covers
  const yFront = box(base, cover, 0, 0, deck - 110, sadW - 60, 1, 8), yBack = box(base, cover, 0, 0, deck - 110, sadW - 60, 1, 8);
  yFront.userData.solo = yBack.userData.solo = true;

  // ---- column: casting behind the head, from the base to under the head's top at Z home
  const colTop = fz(MLD.headTop - 60);
  rbox(base, casting, 0, colY + 230, (baseTop + fz(MLD.roof)) / 2, 520, 460, fz(MLD.roof) - baseTop, 26); // below the roof
  rbox(base, sheetDark, 0, colY + 230, (fz(MLD.roof) + colTop) / 2, MLD.headW, 460, colTop - fz(MLD.roof), 26); // above: a black cover no wider than the head [MLD p1 iso, p3 front]
  for (const s of [-1, 1]) box(base, steel, s * 150, colY - 8, (baseTop + colTop) / 2, 40, 16, colTop - baseTop - 60);
  const bellowUp = new THREE.Group(), bellowDown = new THREE.Group();
  base.add(bellowUp, bellowDown);
  bellowUp.userData.solo = bellowDown.userData.solo = true;
  for (const g of [bellowUp, bellowDown]) for (let i = 0; i < 12; i++) {
    const f = new THREE.Mesh(new THREE.BoxGeometry(360, 24, 14), i % 2 ? bellows : black);
    f.castShadow = f.receiveShadow = true;
    g.add(f);
  }

  // ---- spindle head (Z): a 338 mm cover from 130 mm above the nose to SPINDLE MAX (90.1 in) at Z home,
  // the cable carrier on top to 101 in [MLD p3]
  const zHome = MLD.floorToTable + d.travel.Z + MLD.noseMin; // the nose's height at Z home
  const hz0 = MLD.headBottom, hz1 = MLD.headTop - zHome, yF = MLD.headFront;
  rbox(head, sheetDark, 0, (yF + colY) / 2, (hz0 + hz1) / 2, MLD.headW, colY - yF, hz1 - hz0, 30);
  rbox(head, casting, 0, colY - 30, (hz0 + hz1) / 2 - 150, 420, 70, hz1 - hz0 - 300, 12); // Z saddle on the ways
  { // the cable carrier: links on a half circle from the head's top, back and down to the column top
    const C = MLD.carrier, zc = MLD.carrierTop - zHome - C.r - C.link / 2, yc = C.foot + C.r, n = 22;
    const step = (Math.PI * C.r) / n;
    for (let i = 0; i < n; i++) {
      const th = Math.PI - (i + 0.5) * (Math.PI / n);
      const l = box(head, i % 2 ? black : castingDark, 0, yc + C.r * Math.cos(th), zc + C.r * Math.sin(th), C.w, step * 1.06, C.link);
      l.rotation.x = th + Math.PI / 2;
    }
    box(head, black, 0, C.foot, (hz1 + zc) / 2, C.w, C.link, zc - hz1 + 2); // front foot on the head
    box(head, black, 0, C.foot + 2 * C.r, (hz1 - 60 + zc) / 2, C.w, C.link, zc - hz1 + 62); // rear leg to the column
    cyl(head, black, 0, 170, hz1 + 6, 80, 12, 'z', 32); // the head's fan grille on top [MLD p1 iso]
    cyl(head, castingDark, 0, 170, hz1 + 13, 62, 4, 'z', 32);
  }
  decal(head, haasMark, 0, yF - 2, hz1 - 220, 200, 64);
  rbox(head, red, 0, yF - 1, hz1 - 300, 180, 4, 30, 2);
  cyl(head, sheetDark, 0, 0, hz0 / 2 + 22, 92, hz0 - 44, 'z', 48); // spindle cartridge below the cover
  cyl(head, trim, 0, 0, 56, 100, 12, 'z', 48); // coolant ring
  cyl(head, nose, 0, 0, 28, 72, 44, 'z', 48);
  cyl(head, steel, 0, 0, 5, 64, 10, 'z', 48);
  for (const s of [-1, 1]) box(head, steel, s * 31, 0, -2, 14, 16, 10); // drive keys
  for (let i = 0; i < 4; i++) {
    const a = (i / 4) * Math.PI * 2 + 0.5;
    const n = cyl(head, coolant, 88 * Math.cos(a), 88 * Math.sin(a), 26, 5, 60, 'z', 8);
    n.rotation.x = -0.45 * Math.sin(a); n.rotation.y = 0.45 * Math.cos(a);
  }
  const isBT = d.taper === 'BT40';
  const flangeT = isBT ? 22 : 15.9, flangeR = isBT ? 31.5 : 31.75;
  function holder(parent, x, y, z) {
    const g = new THREE.Group();
    g.position.set(x, y, z);
    parent.add(g);
    cyl(g, holderMat, 0, 0, -flangeT / 2, flangeR, flangeT, 'z', 28);
    addMesh(g, new THREE.TorusGeometry(flangeR - 1, 3.2, 6, 28), black, 0, 0, -flangeT / 2);
    const body = new THREE.CylinderGeometry(22, 16, 62, 24);
    body.rotateX(Math.PI / 2);
    addMesh(g, body, holderMat, 0, 0, -flangeT - 31);
    cyl(g, steel, 0, 0, -flangeT - 66, 15, 10, 'z', 18);
    return g;
  }
  const spindleHolder = holder(head, 0, 0, 0);
  const toolGroup = new THREE.Group();
  spindleHolder.add(toolGroup);
  const toolTop = -flangeT - 70;
  function drawTool(g, tool) {
    g.clear();
    const dia = tool && tool.dia > 0 ? Math.min(50, tool.dia) : 12.7;
    const len = Math.max(30, Math.min(90, dia * 3.5));
    cyl(g, steel, 0, 0, toolTop - len * 0.3, dia / 2, len * 0.6, 'z', 18);
    const flute = new THREE.CylinderGeometry(dia / 2 * 0.98, dia / 2 * 0.98, len * 0.45, 18);
    flute.rotateX(Math.PI / 2);
    addMesh(g, flute, holderMat, 0, 0, toolTop - len * 0.6 - len * 0.22);
  }
  function setTool(tool) { drawTool(toolGroup, tool); }
  setTool(null);

  // ---- tool changer
  const pocketHolders = [];
  const n = d.pockets;
  let U = null;
  if (!sup) {
    // umbrella [MLD p5]: carousel centre at spindle Y, retracted left of the spindle, sliding in X to put a
    // pocket under the spindle; the pockets at the nose with Z at the change position (machine Z0, as the
    // simulated control has it)
    U = d.umbrella;
    const R = U.toolCircle / 2, housingR = R + 45;
    changer.position.set(-U.retracted, 0, 0);
    rbox(base, castingDark, -U.retracted + 60, colY - 110, fz(MLD.roof) - 110, 380, 170, 100, 12); // slide bracket
    box(base, steel, -U.retracted + 110, colY - 180, fz(MLD.roof) - 180, 420, 34, 26);
    const dome = new THREE.SphereGeometry(housingR + 8, 36, 10, 0, Math.PI * 2, 0, Math.PI / 2.4);
    dome.rotateX(Math.PI / 2);
    addMesh(carousel, dome, sheet, 0, 0, 36);
    cyl(carousel, castingDark, 0, 0, 20, housingR, 24, 'z', 40);
    cyl(carousel, steel, 0, 0, 170, 34, 280, 'z', 18);
    for (let i = 0; i < n; i++) {
      const a = (i / n) * Math.PI * 2; // pocket i+1 at angle a in the carousel's frame
      const px = R * Math.cos(a), py = R * Math.sin(a);
      const fork = box(carousel, trim, px, py, 2, 60, 42, 20);
      fork.rotation.z = a;
      const h = holder(carousel, px, py, -4);
      const tg = new THREE.Group(); h.add(tg);
      if (i % 3 !== 1) drawTool(tg, { dia: 6 + (i % 5) * 3 });
      pocketHolders.push(h);
    }
    const [cx0, cx1] = MLD.tcCover.x; // the box on the roof over the slide [MLD p3 front view, read]
    rbox(enclosure, sheet, (cx0 + cx1) / 2, colY - 200, fz((MLD.roof + MLD.tcCover.top) / 2), cx1 - cx0, 380, MLD.tcCover.top - MLD.roof, 10);
  } else {
    // side mount [MLDS p3, p5, p6]: a 30-pocket carousel standing upright (in the YZ plane) above the
    // left of the roof, its pockets 12 deg apart on a 641 mm circle; the double arm's hub 256 mm left of
    // and 69 mm behind the spindle, swapping tools on a 530 mm circle at the nose with Z at the change position
    const S = d.smtc, R = S.pocketCircle / 2;
    const czTop = fz(S.top), ccz = czTop - R - 55;
    carousel.position.set(S.hub[0] - 120, S.hub[1] + 60, ccz);
    const disc = cyl(carousel, castingDark, 0, 0, 0, R + 20, 40, 'x', 48);
    disc.castShadow = true;
    cyl(carousel, steel, -30, 0, 0, 60, 30, 'x', 24);
    for (let i = 0; i < n; i++) {
      const a = (i / n) * Math.PI * 2; // pocket i+1; pocket 1 at the bottom (the hand-off), then round
      const py = R * Math.sin(a), pz = -R * Math.cos(a);
      const g = new THREE.Group(); g.position.set(40, py, pz); carousel.add(g);
      const h = holder(g, 0, 0, 0);
      h.rotation.y = -Math.PI / 2; // horizontal, the taper into the disc, the tool toward the machine
      const tg = new THREE.Group(); h.add(tg);
      if (i % 4 !== 2) drawTool(tg, { dia: 6 + (i % 5) * 2 });
      pocketHolders.push(g);
    }
    // the cover over the carousel, to the 84.7 in TOOL CHANGER line, dark grey as Haas's photos show
    const [cx0, cx1] = S.cover;
    rbox(enclosure, sheetGrey, (cx0 + cx1) / 2, S.hub[1] + 60, fz((MLD.roof + S.top) / 2), cx1 - cx0, 760, S.top - MLD.roof, 12);
    // the double arm: hub, two grippers 265 mm out, at the nose
    arm.position.set(S.hub[0], S.hub[1], 0);
    cyl(arm, castingDark, 0, 0, 60, 70, 120, 'z', 24);
    cyl(arm, steel, 0, 0, 300, 30, 420, 'z', 16);
    rbox(arm, trim, 0, 0, 4, S.armCircle + 60, 70, 30, 12);
    for (const s of [-1, 1]) {
      const gr = new THREE.TorusGeometry(40, 10, 6, 20, Math.PI * 1.3);
      const m = addMesh(arm, gr, trim, s * S.armCircle / 2, 0, 4);
      m.rotation.z = s > 0 ? -0.65 * Math.PI : 0.35 * Math.PI;
    }
  }

  // ---- enclosure [MLD p3]: grey sheet from the skirt (open below to the base) to the 70.4 in roof
  const encY0 = front, encY1 = encBack, yMid = (encY0 + encY1) / 2, encD = encY1 - encY0;
  const zSk = MLD.skirtZ, chamfer = 90;
  const [z0, z1] = MLD.zones;
  // lower band below the door: the left and right panels' bottoms chamfer in (front view)
  rbox(enclosure, sheet, (left + right) / 2, yMid, fz((zSk + chamfer + MLD.windowZ[0] - 40) / 2), right - left, encD, MLD.windowZ[0] - 40 - zSk - chamfer, 10);
  rbox(enclosure, sheet, (left + right) / 2, yMid, fz(zSk + chamfer / 2), right - left - 110, encD - 60, chamfer, 10);
  // side walls: solid below the sill, ghosted above so the work stays in view; the right side's auto window
  for (const [x, s] of [[left + 15, -1], [right - 15, 1]]) {
    const up = new THREE.Mesh(new THREE.BoxGeometry(14, encD - 40, MLD.roof - MLD.windowZ[0]), ghost);
    up.position.set(x, yMid, fz((MLD.windowZ[0] + MLD.roof) / 2));
    enclosure.add(up);
    for (const z of [MLD.windowZ[0] + 10, MLD.roof - 12]) rbox(enclosure, sheet, x, yMid, fz(z), 30, encD, 22, 6);
    for (const y of [encY0 + 30, encY1 - 20]) rbox(enclosure, sheet, x, y, fz((MLD.windowZ[0] + MLD.roof) / 2), 30, 50, MLD.roof - MLD.windowZ[0], 6);
    if (s > 0) { // the right side window (auto window option), 583 mm [MLD p3]
      const wy = encY0 + MLD.doorDepth + 80 + MLD.sideWindow / 2;
      const sd = framePanel(enclosure, sheet, 0, 0, 0, MLD.sideWindow + 120, MLD.windowZ[1] - MLD.windowZ[0] + 80, 14, { w: MLD.sideWindow, h: MLD.windowZ[1] - MLD.windowZ[0] });
      sd.rotation.z = Math.PI / 2; sd.position.set(x + 8, wy, fz((MLD.windowZ[0] + MLD.windowZ[1]) / 2));
      pane(enclosure, glass, x + 8, wy, fz((MLD.windowZ[0] + MLD.windowZ[1]) / 2), MLD.sideWindow, MLD.windowZ[1] - MLD.windowZ[0], 'x');
    }
  }
  rbox(enclosure, sheet, (left + right) / 2, encBack + 6, fz((zSk + MLD.roof) / 2), right - left, 16, MLD.roof - zSk, 4); // back wall
  // roof: sheet over the left (the umbrella sits under it, as the drawing shows), ghosted over the work on
  // the right, open over the head (and the changer cover)
  for (const [x0, x1, m] of [[left, sup ? MLD.smtc.cover[0] : -MLD.headW / 2 - 30, sheet], [MLD.headW / 2 + 30, right, ghost]]) {
    const r = new THREE.Mesh(new THREE.BoxGeometry(x1 - x0, encD - 40, 8), m);
    r.position.set((x0 + x1) / 2, yMid, fz(MLD.roof));
    enclosure.add(r);
  }
  // front: left panel (badge, shelf, tray), door frame with the window, the pendant panel
  rbox(enclosure, sheet, (left + z0) / 2, front, fz((MLD.windowZ[0] + MLD.roof) / 2), z0 - left, 50, MLD.roof - MLD.windowZ[0], 8);
  rbox(enclosure, sheet, (z1 + right) / 2, front, fz((MLD.windowZ[0] + MLD.roof) / 2), right - z1, 50, MLD.roof - MLD.windowZ[0], 8);
  rbox(enclosure, sheet, (left + right) / 2, front, fz(MLD.roof - 20), right - left, 56, 40, 6); // header
  decal(enclosure, badge(sup ? 'SUPER MINI MILL' : 'MINI MILL'), (left + z0) / 2, front - 28, fz(1640), 300, 110);
  { const [sx0, sx1] = MLD.shelf.x, [sz0, sz1] = MLD.shelf.z; // the shelf (front view)
    // angled, as the side view draws them [MLD p2]: the shelf, and the tray over its sloped chip plate
    const hop = (pts, x0, x1) => prism(enclosure, sheetSide, pts.map(([o, z]) => [o, fz(z)]), 'yz', x0, x1, front - 25);
    hop(MLD.shelfProfile, sx0, sx1);
    void sz0; void sz1;
    const tc = (sx0 + sx1) / 2; // the convenience-package tray: 336 mm out, 483 mm wide [MLD p3]
    hop(MLD.trayProfile, tc - MLD.convW / 2, tc + MLD.convW / 2);
    rbox(enclosure, black, tc, front - 25 - 150, fz(MLD.tray.z[1] + 2), MLD.convW - 60, 240, 4, 2); } // its open top
  // the door, closed as the drawing shows it: the work is seen through its window (743 to 1505)
  const doorW = z1 - z0, doorH = MLD.roof - 40 - (MLD.windowZ[0] - 60);
  const doorX = (z0 + z1) / 2, winX = (MLD.doorWin[0] + MLD.doorWin[1]) / 2;
  framePanel(enclosure, sheet, doorX, front - 36, fz((MLD.windowZ[0] - 60 + MLD.roof - 40) / 2), doorW, doorH, 18,
    { w: MLD.doorWin[1] - MLD.doorWin[0], h: MLD.windowZ[1] - MLD.windowZ[0], cx: winX - doorX, cz: (MLD.windowZ[0] + MLD.windowZ[1]) / 2 - (MLD.windowZ[0] - 60 + MLD.roof - 40) / 2 });
  pane(enclosure, glass, winX, front - 36, fz((MLD.windowZ[0] + MLD.windowZ[1]) / 2), MLD.doorWin[1] - MLD.doorWin[0], MLD.windowZ[1] - MLD.windowZ[0]);
  rbox(enclosure, black, MLD.doorWin[1] + 28, front - 52, fz(1150), 20, 26, 300, 6); // handle
  box(enclosure, trim, (z0 + z1) / 2, front - 28, fz(MLD.windowZ[0] - 50), z1 - z0, 4, 16); // sill
  // the pendant on the right panel [MLD p3 front view]: 22.2 in swing
  const pend = new THREE.Group();
  enclosure.add(pend);
  { const [px0, px1] = MLD.pendant.x, [pz0, pz1] = MLD.pendant.z;
    pend.position.set((px0 + px1) / 2, front - 70, fz((pz0 + pz1) / 2));
    rbox(pend, sheet, 0, 0, 0, px1 - px0, 90, pz1 - pz0, 18);
    const scr = decal(pend, pendantScreen, 70, -46, 110, 300, 220);
    if (scr) scr.material = new THREE.MeshBasicMaterial({ map: scr.material.map });
    decal(pend, haasMark, -190, -46, 220, 80, 40);
    for (let i = 0; i < 4; i++) cyl(pend, black, -190, -48, 120 - i * 70, i === 1 ? 30 : 18, 6, 'y', 18);
    cyl(pend, red, -190, -50, -200, 26, 12, 'y', 20); // [EMERGENCY STOP]
    rbox(pend, mat(0xd5d9de, 0.1, 0.6), 70, -46, -150, 300, 4, 200, 6);
    rbox(pend, trim, (px1 - px0) / 2 + 12, 30, -60, 24, 30, pz1 - pz0 + 120, 8); } // the pendant's hinge post
  // chip chute out of the left side at 16 in, 10.1 in behind the front [MLD p3]
  { const [cx0, cx1] = MLD.chuteBox.x, [cz0, cz1] = MLD.chuteBox.z;
    rbox(enclosure, sheet, (cx0 + cx1) / 2, front + MLD.chuteY, fz((cz0 + cz1) / 2), cx1 - cx0, 300, cz1 - cz0, 8);
    // the funnel from the chute box down into the coolant cart [MLD p3 front view, read by scale]
    prism(enclosure, sheetSide, [[cx0 + 20, fz(cz0)], [cx1 - 10, fz(cz0)], [MLD.tankX[0] + 90, fz(230)], [MLD.tankX[0] - 30, fz(230)]], 'xz',
      front + MLD.chuteY - 120, front + MLD.chuteY + 120); }
  // the external coolant tank on casters, left [MLD p3: 74 in back]
  { const [tx0, tx1] = MLD.tankX;
    rbox(enclosure, castingDark, (tx0 + tx1) / 2, (front + 150 + MLD.tankBack) / 2, fz(130), tx1 - tx0, MLD.tankBack - front - 150, 150, 10);
    for (const x of [tx0 + 60, tx1 - 60]) for (const y of [front + 220, MLD.tankBack - 80]) cyl(enclosure, black, x, y, fz(40), 38, 30, 'x', 14); }
  // behind: the air and electric cabinets (right rear), the heat regen boxes on the roof by the head
  { const [rx0, rx1] = MLD.rearCab.x;
    rbox(enclosure, sheet, (rx0 + rx1) / 2, (encBack + MLD.airCab) / 2 + 10, fz((zSk + MLD.roof) / 2), rx1 - rx0, MLD.airCab - encBack - 20, MLD.roof - zSk, 10);
    const [ez0, ez1] = MLD.elecZ;
    rbox(enclosure, sheet, (rx0 + rx1) / 2, (MLD.airCab + MLD.elecCab) / 2, fz((ez0 + ez1) / 2), rx1 - rx0, MLD.elecCab - MLD.airCab, ez1 - ez0, 10);
    box(enclosure, sheetDark, (rx0 + rx1) / 2, MLD.elecCab + 2, fz((ez0 + ez1) / 2), rx1 - rx0 - 80, 4, ez1 - ez0 - 120); }
  for (const [R2, [ry0, ry1]] of [[MLD.regen, MLD.regenY], [MLD.regen2, MLD.regen2Y]]) {
    rbox(enclosure, R2 === MLD.regen ? sheetGrey : sheet, (R2.x[0] + R2.x[1]) / 2, (ry0 + ry1) / 2, fz((MLD.roof + R2.top) / 2), R2.x[1] - R2.x[0], ry1 - ry0, R2.top - MLD.roof, 8);
  }
  rbox(enclosure, mat(0xfafbfc, 0, 0.3), 380, colY - 120, fz(MLD.roof) - 50, 380, 44, 24, 8); // work light

  for (const g of [base, saddle, table, head, carousel, arm, enclosure, pend, rotary, vise]) batch(g);

  // ---- motion
  let tip = [NaN, NaN, NaN];
  function stretch(m, a, b, axis) {
    m.scale[axis] = Math.max(1, b - a);
    m.position[axis] = (a + b) / 2;
    m.visible = b - a > 2;
  }
  function setTip(pt) {
    const [x, y, z] = pt.map(Number);
    if (x === tip[0] && y === tip[1] && z === tip[2]) return;
    tip = [x, y, z];
    saddle.position.y = -y;
    table.position.x = -x;
    head.position.z = z;
    stretch(xCovers[0], left + 20, tcx - x - T.L / 2 - 30, 'x');
    stretch(xCovers[1], tcx - x + T.L / 2 + 30, right - 20, 'x');
    stretch(yFront, front + 30, tcy - y - sadD / 2, 'y');
    stretch(yBack, tcy - y + sadD / 2, colY - 10, 'y');
    const hb = z + hz0 - 20, ht = z + hz1 + 20;
    const fold = (g, a, b) => g.children.forEach((f, i) => { const k = (i + 0.5) / g.children.length; f.position.set(0, colY - 20, a + (b - a) * k); f.scale.z = Math.max(0.2, (b - a) / g.children.length / 14); f.visible = b - a > 20; });
    fold(bellowDown, baseTop + 60, hb);
    fold(bellowUp, ht, colTop - 30);
  }
  function setAxes({ A } = {}) {
    if (A === undefined || !d.rotary) return;
    platter.rotation.x = ((+A || 0) * Math.PI) / 180;
  }
  // tool changer state, as controllers/haas_model.py reports it: {phase, u, pocket, from, to}
  const tcState = { phase: 'idle', u: 0, pocket: 1, from: null, to: null, spindle: null };
  function setToolChanger(s = {}) {
    Object.assign(tcState, s);
    const { phase, u } = tcState;
    const busy = ['release', 'index', 'clamp'].includes(phase);
    const k = phase === 'slide_in' ? u : phase === 'slide_out' ? 1 - u : busy ? 1 : 0;
    if (!sup) {
      const engaged = -(U.retracted - U.travel); // carousel centre with a pocket under the spindle
      changer.position.x = -U.retracted + (engaged + U.retracted) * k;
      carousel.rotation.z = -((+tcState.pocket || 1) - 1) * (2 * Math.PI / n);
    } else {
      // the carousel turns the pocket to the hand-off; the arm turns 90 deg to grip, swaps 180 deg in index
      carousel.rotation.x = ((+tcState.pocket || 1) - 1) * (2 * Math.PI / n);
      const swap = phase === 'index' ? u : ['clamp', 'slide_out'].includes(phase) ? 1 : 0;
      // parked along Y (clear of the head), turned to put a gripper under the spindle while engaged
      const park = Math.PI / 2, aim = Math.atan2(-MLD.smtc.hub[1], -MLD.smtc.hub[0]);
      arm.rotation.z = park + (aim - park) * k + Math.PI * swap;
    }
    const inSpindle = ['release', 'index'].includes(phase) ? null : phase === 'clamp' || phase === 'slide_out' ? tcState.to : (tcState.spindle ?? tcState.to);
    pocketHolders.forEach((h, i) => { h.visible = inSpindle !== i + 1; });
    spindleHolder.visible = !['release', 'index'].includes(phase);
  }
  setToolChanger({});
  setTip([-tx / 2, -ty / 2, -d.travel.Z * 0.45]);
  return {
    root, dims: d, setTip, setTool, setAxes, setToolChanger,
    workOffset: () => [-tip[0], -tip[1], 0],
    toolWorld: () => [0, 0, tip[2]],
    toolChanger: () => ({ ...tcState, slide_x: changer.position.x, arm_deg: (arm.rotation.z * 180) / Math.PI }),
    parts: { base, saddle, table, head, changer, carousel, arm, enclosure, rotary, platter, vise },
  };
}
