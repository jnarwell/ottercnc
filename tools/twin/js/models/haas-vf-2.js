// The Haas VF-2 (current enclosure, 2023 layout) as a three.js model, from Haas's own Machine Layout
// Drawing VF-2/VF-2SS/VF-2TR dated 1/17/2023 [MLD] and Haas's published specifications [UK]. Haas
// offers machine solid models (STL, Parasolid) on haascnc.com product pages, but their licence could
// not be read (the site refuses automated reads), so no Haas CAD is used or shipped here: everything
// is built from the drawing's dimensions. docs/machines/haas-vf-2/SOURCES.md has every number.
// The preset's other sizes (VF-1, VF-2SS, VF-2YT, VF-3, VF-4) draw from the same model with their own
// table, heights and enclosure from their own Haas pages and drawings (SIZES below).
//
// Moving groups the simulator drives: saddle (Y) carrying the table (X), the spindle head (Z), the
// umbrella tool changer (slides in X and indexes) or the SS's side mount (carousel and double arm), and
// the optional HRT160 platter (A). Options from info: { rotary: 'HRT160', vise: true, pockets, taper,
// model, preset, tool_changer: {kind, pockets}, changer }.
//
// Frames (mm), as vmc3d.js: the spindle axis is fixed at world x = 0, y = 0; the spindle nose (gauge
// line) is at world z = machine Z. The table carries the machine-coordinate frame: workOffset() =
// (-X, -Y, 0). Home is 0 on every axis, travel negative. The table top is at deck = -(Z travel +
// 4 in): the nose is 4 in above the table at the bottom of Z and 24 in at home [UK].
import * as THREE from '../../vendor/three.module.js';
import { mat, addMesh, box, cyl, canvasTex, batch } from '../machine3d.js';

export const id = 'haas-vf-2';

const IN = 25.4;
// [MLD] p. 1-6 and [UK]; see SOURCES.md for the page of each
const MLD = {
  travel: [762, 406, 508], // 30 x 16 x 20 in
  table: [914, 356], // 36 x 14 in [UK]; the MLD draws 14.5 in
  slotPitch: 125.0, slotW: 16, slots: 3, // 4.92 in centres, 16 mm slots [UK][MLD p5]
  noseMin: 4 * IN, // nose to table at the bottom of Z [UK]
  floorToTable: 830, // read from the MLD p3 front view: the table sits at the 32.2 in (818 mm) door sill (+-25 mm)
  width: 2256, // enclosure width at the skirt, MLD p3 front view (operating width 3147 mm adds chute and pendant)
  front: -730, // enclosure front face: the spindle centre is 28.7 in (730 mm) behind it [MLD p3 top view]
  sideBack: 461, // the enclosure's side walls end 46.9 in (1191 mm) behind the front [MLD p3]
  back: 1216, // the rear of the column and cabinets, 76.6 in (1946 mm) behind the front [MLD p3]
  roof: 1778, // enclosure top, 70 in [MLD p3]
  plinth: 544, // lower band, 21.4 in [MLD p3]
  sill: 818, // door clearance 32.2 in [MLD p3]
  doorOpen: 939, // door opening 37 in [MLD p3]
  doorZone: 1117, // the two doors' frame width, front view
  pendantZ: 1411, // pendant centre 55.5 in [MLD p3]
  chuteZ: 713, // chip chute outlet 28.1 in high [MLD p3 front view]
  chuteY: 200, chuteOutX: 830, // the chute leaves the left side 7.9 in behind the front and reaches ~830 mm out [MLD p3 top view, scaled]
  trayOut: 266, trayTop: 998, // the front-left tray: 10.5 in in front [MLD p3 top view], top at the 39.3 in line [MLD p3 front view]
  pads: 76, // levelling pads 3.0 in [MLD p1]; the skirt's chamfer read off the front view (+-25 mm)
  tcCoverTop: 2345, // the left roof cabinet (over the umbrella) to the 92.3 in WINDOW line [MLD p3]
  tcCoverX: [-1000, -190], tcCoverY: [356, 1288], // its extent: front view x, top view 50.7 in (1288 mm) back [MLD p3, x scaled]
  eesTop: 2300, eesBody: 2200, // EES 90.5 in [MLD p3]; its main box top read off the front view
  eesX: [690, 1110], eesY: [285, 765], // EES position, front and top views scaled [MLD p3]
  operating: 2724, // operating height 107.2 in: the top of the Z cable carrier at Z home [MLD p1]
  carrier: 168, // the Z cable carrier above the head, 6.6 in [MLD p3]
  headW: 432, headBottom: 138, // head 17 in wide; its body 5.4 in above the nose [MLD p4]
  headFront: -285, // the head's nose casting 17.5 in behind the enclosure front [MLD p3 top view]
  sideDoor: [611, 818, 1413], // right side door: 24.1 in wide, 32.2 to 55.6 in [MLD p3 side view]
  // umbrella changer [MLD p6]: 23 in (585 mm) tool circle, 9 in (230 mm) travel, centre 20.6 in (522 mm) from the spindle retracted
  umbrella: { toolCircle: 585, housingR: 331, travel: 230, retracted: 522, bottomAboveTable: 444 },
};
// The other VF sizes (configure options of the haas-vf-2 preset), each from its own Haas page [UK <model>] and
// layout drawing; docs/machines/haas-vf-2/SOURCES.md, section "Other VF sizes", has each number. Anything a
// size does not give is the VF-2's. table: [L, W]; floorToTable, roof (enclosure top), operating (top of the
// Z cable carrier or spindle at Z home) and width (enclosure) are heights and widths printed on the drawing;
// encDepth: the enclosure's depth (front to the back wall); changer: 'side_mount' for the SS's 30+1 SMTC.
const SIZES = {
  'VF-1': { travel: [508, 406, 508], table: [660, 356], slots: 3, slotPitch: 125.0, floorToTable: 866, roof: 1791,
    operating: 2831, width: 2301, encDepth: 1189 }, // [UK vf-1]; MLD VF-1 11/9/2021 p. 3
  'VF-2': { travel: [762, 406, 508] },
  'VF-2SS': { travel: [762, 406, 508], changer: 'side_mount' }, // the VF-2/VF-2SS/VF-2TR drawing [MLD]
  'VF-2YT': { travel: [762, 508, 508], table: [914, 457], slots: 3, slotPitch: 125.0, floorToTable: 889 }, // [UK vf-2yt]; MLD VF-2YT Rev B 2016 p. 1
  'VF-3': { travel: [1016, 508, 635], table: [1219, 457], slots: 5, slotPitch: 80.0, noseMin: 4.2 * IN, floorToTable: 940,
    roof: 2004, operating: 3093, width: 3099, encDepth: 1467 }, // [UK vf-3]; width: Haas UK MLD VF-3 Rev A 2014 p. 1; table height, roof,
  // operating height and depth ASSUMED the VF-4's (MLD VF-4/4SS 1/2022 p. 3): no Haas VF-3 drawing printing them was read
  'VF-4': { travel: [1270, 508, 635], table: [1321, 457], slots: 5, slotPitch: 80.0, noseMin: 4.2 * IN, floorToTable: 940,
    roof: 2004, operating: 3093, width: 3128, encDepth: 1467 }, // [UK vf-4]; MLD VF-4_4SS 1/17/2022 pp. 1, 3
};
// the SS's 30+1 side mount [MLD p. 6]: the double arm's tool circle 20.9 in (530 mm), its hub 10.07 in (256 mm)
// left of and 2.7 in (69 mm) behind the spindle; 30-SMTC HEIGHT 86.2 in (2190 mm) [MLD p. 1]. The pocket circle
// (641 mm, 12 deg) is not on this drawing: it is the Super Mini Mill's (same arm and hub), as haas-mini-mill.js
const SMTC = { pocketCircle: 641, pitchDeg: 12, armCircle: 530, hub: [-256, 69], top: 2190, cover: [-1000, -190] };

/** Which VF this is: info.model ('VF-3'), info.preset ('haas-vf-3'), else the size whose travel this is. */
export function sizeOf(travel = {}, info = {}) {
  const pick = t => Object.keys(SIZES).find(k => k.toLowerCase() === String(t || '').toLowerCase().replace(/^haas[ -]/, ''));
  const byName = pick(info.model) || pick(info.preset);
  if (byName) return byName;
  const t = [+travel.X, +travel.Y, +travel.Z];
  return Object.keys(SIZES).find(k => !SIZES[k].changer && SIZES[k].travel.every((v, i) => !t[i] || v === t[i])) || 'VF-2';
}

const HRT160 = { platter: 160, centre: 127.0, body: [260, 200, 210] }; // [UK HRT160] platter 160 mm, centre height 127 mm. The housing size is NOT sourced (Haas's HRT160 dimension sheet was not read): a box that clears the platter, marked as such in SOURCES.md
const VISE = { L: 463.75, W: 187.73, H: 110.74, body: 73.03, jaw: 150.0, jawH: 44.07 }; // Haas 6 in vise 05-0404 [haastooling]

/** Frame dimensions for this travel (mm). The VF-2's own sizes, or another VF size's (SIZES); a travel that
 * is no VF size scales the VF-2's table and enclosure. */
export function dims(travel = {}, info = {}) {
  const size = sizeOf(travel, info), S = SIZES[size];
  const tx = +travel.X || S.travel[0], ty = +travel.Y || S.travel[1], tz = +travel.Z || S.travel[2];
  const L = { roof: S.roof || MLD.roof, floorToTable: S.floorToTable || MLD.floorToTable, noseMin: S.noseMin || MLD.noseMin,
    operating: S.operating || MLD.operating };
  L.lift = L.roof - MLD.roof; // the roof cabinets and the column top ride on a taller enclosure
  const deck = -(tz + L.noseMin);
  const floor = deck - L.floorToTable;
  const top = floor + L.roof;
  const tableL = S.table ? S.table[0] : Math.round(tx + (MLD.table[0] - MLD.travel[0]));
  const tableW = S.table ? S.table[1] : Math.round(ty * (MLD.table[1] / MLD.travel[1]));
  const width = S.width || MLD.width + Math.max(0, tx - MLD.travel[0]); // a longer table needs a wider enclosure
  const xin = width / 2;
  const front = MLD.front - Math.max(0, ty - MLD.travel[1]) / 2;
  const colY = S.encDepth ? front + S.encDepth : MLD.sideBack; // the enclosure's back wall and the column's ways
  const back = Math.max(MLD.back + Math.max(0, ty - MLD.travel[1]) / 2, colY + (MLD.back - MLD.sideBack));
  const tcKind = String((info.tool_changer && info.tool_changer.kind) || info.changer || '').toLowerCase();
  const changer = tcKind === 'side' || tcKind === 'side_mount' ? 'side_mount' : tcKind === 'umbrella' ? 'umbrella' : (S.changer || 'umbrella');
  const sup = changer === 'side_mount';
  const pockets = sup ? 30 : +info.pockets || +(info.tool_changer && info.tool_changer.pockets) || 20;
  return {
    kind: 'vmc', model3d: id, travel: { X: tx, Y: ty, Z: tz }, deck, floor, top, front, back, depth: back - front,
    width, cx: 0, xin, colY, size, layout: L,
    table: { L: tableL, W: tableW, slots: S.slots || MLD.slots, pitch: S.slotPitch || MLD.slotPitch, slotW: MLD.slotW },
    taper: /BT/i.test(info.taper || '') ? 'BT40' : 'CAT40',
    changer, pockets, model: info.model || size,
    rotary: info.rotary ? String(info.rotary).toUpperCase() : null, vise: !!info.vise,
    umbrella: sup ? null : { ...MLD.umbrella },
    smtc: sup ? { ...SMTC } : null,
    frame: { c: [-120, (front + back) / 2 - 200, floor + 1300], r: 0.43 * Math.hypot(width + 900, back - front + 300, L.operating + 100) },
    span: Math.max(width + 900, back - front, L.operating),
  };
}

// ---------------------------------------------------------------- helpers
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

/** A box with rounded vertical edges (castings, sheet metal); centre (x, y, z), size w x d x h. */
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
function decal(parent, draw, x, y, z, w, h, facing = 'front') {
  if (!hasDom) return null; // node tests: no canvas
  const { tx, g } = canvasTex(1024, Math.round(1024 * h / w));
  draw(g, 1024, Math.round(1024 * h / w));
  const geo = new THREE.PlaneGeometry(w, h);
  geo.rotateX(Math.PI / 2);
  if (facing === 'right') geo.rotateZ(Math.PI / 2);
  const m = addMesh(parent, geo, new THREE.MeshStandardMaterial({ map: tx, roughness: 0.5, metalness: 0.1, transparent: true }), x, y, z);
  m.castShadow = false;
  return m;
}

function vfLogo(num) {
  return (g, w, h) => vf2Logo(g, w, h, num);
}

function vf2Logo(g, w, h, num = '2') {
  g.clearRect(0, 0, w, h);
  g.fillStyle = '#c8102e';
  g.font = `italic 900 ${h * 0.86}px Arial Black, Arial, sans-serif`;
  g.textBaseline = 'middle';
  g.fillText('VF', w * 0.02, h * 0.52);
  g.fillStyle = '#2a2f36';
  g.font = `900 ${h * (num.length > 1 ? 0.62 : 0.9)}px Arial, sans-serif`;
  g.fillText(num, w * 0.6, h * 0.52, w * 0.4);
}

function haasMark(g, w, h) {
  g.fillStyle = '#e9ebee'; g.fillRect(0, 0, w, h);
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
  const lines = ['G00 G90 G54 X-10. Y0.', 'S6000 M03', 'G43 H01 Z25. M08', 'G01 Z-10. F300.', 'X110. F1500.', 'G00 Z5.', 'T5 M06', 'G83 Z-15. R2. Q3.'];
  lines.forEach((t, i) => { g.fillStyle = i === 4 ? '#f2c94c' : '#7fa6c9'; g.fillText(t, w * 0.04, h * (0.2 + i * 0.07)); });
  g.fillStyle = '#e6f0fa'; g.font = `bold ${h * 0.06}px monospace`;
  ['X -12.3456', 'Y  -6.1234', 'Z  -3.0000'].forEach((t, i) => g.fillText(t, w * 0.65, h * (0.22 + i * 0.1)));
  g.fillStyle = '#3c8d3c'; g.fillRect(w * 0.65, h * 0.6, w * 0.25, h * 0.04);
}

// ---------------------------------------------------------------- the machine
export function build(travel = {}, info = {}) {
  const d = dims(travel, info);
  const L = d.layout;
  const { deck, floor, top, front, xin, table: T } = d;
  const tx = d.travel.X, ty = d.travel.Y;
  const fz = z => floor + z; // heights above the floor, as the drawing gives them

  const root = new THREE.Group(), base = new THREE.Group(), saddle = new THREE.Group(), table = new THREE.Group(),
    head = new THREE.Group(), changer = new THREE.Group(), carousel = new THREE.Group(), arm = new THREE.Group(),
    enclosure = new THREE.Group(), rotary = new THREE.Group(), platter = new THREE.Group(), vise = new THREE.Group();
  root.name = `Haas ${d.model}`;
  base.name = 'Base, column and covers'; saddle.name = 'Saddle (Y)'; table.name = 'Table (X)'; head.name = 'Spindle head (Z)';
  const sup = d.changer === 'side_mount';
  changer.name = sup ? 'Side-mount tool changer' : 'Umbrella tool changer (slide, X)'; arm.name = 'Double arm (side mount)'; carousel.name = 'Carousel (index)'; enclosure.name = 'Enclosure';
  rotary.name = 'HRT160 rotary (A option)'; platter.name = 'A platter'; vise.name = 'Haas 6 in vise (option)';
  root.add(base, saddle, head, changer, enclosure);
  saddle.add(table);
  table.add(rotary, vise);
  changer.add(carousel);
  if (sup) changer.add(arm);

  const sheet = mat(0xe3e6e9, 0.12, 0.5), sheetDark = mat(0x2b3037, 0.25, 0.55),
    trim = mat(0x41474f, 0.3, 0.45), casting = mat(0x8d949c, 0.35, 0.58), castingDark = mat(0x5c636b, 0.35, 0.6),
    steel = mat(0xa9b1ba, 0.85, 0.3), ground = mat(0x9aa3ad, 0.9, 0.24), slotM = mat(0x30353c, 0.5, 0.55),
    cover = mat(0xc4cbd2, 0.92, 0.22), bellows = mat(0x1d2126, 0.05, 0.85), black = mat(0x15181c, 0.2, 0.6),
    red = mat(0xc8102e, 0.2, 0.45), holderMat = mat(0x6f7882, 0.85, 0.28), nose = mat(0xb8c0c8, 0.85, 0.25),
    pan = mat(0x6b737c, 0.6, 0.45), coolant = mat(0x2f6fb3, 0.2, 0.4), blue = mat(0x2a4f7a, 0.3, 0.5);
  const glass = new THREE.MeshStandardMaterial({ color: 0xcfe0ea, transparent: true, opacity: 0.14, roughness: 0.05, metalness: 0.1, depthWrite: false, side: THREE.DoubleSide });
  const ghost = new THREE.MeshStandardMaterial({ color: 0xe3e6e9, transparent: true, opacity: 0.2, roughness: 0.5, metalness: 0.1, depthWrite: false, side: THREE.DoubleSide });

  const tcx = -tx / 2, tcy = -ty / 2; // the table's centre, machine coordinates
  const colY = d.colY; // the column's front face (ways) at the enclosure's back

  // ---- base casting, chip pans and the floor-level skirt
  const baseTop = deck - 230;
  rbox(base, castingDark, 0, (front + 250 + d.back - 200) / 2, (fz(120) + baseTop) / 2, 1100, d.back - 200 - front - 250, baseTop - fz(120), 30);
  for (const s of [-1, 1]) {
    const pw = xin - 560;
    const g = box(base, pan, s * (560 + pw / 2), (front + colY) / 2, baseTop - 60, pw, colY - front - 40, 8);
    g.rotation.y = s * 0.2;
  }

  // ---- saddle (Y), with the X way covers
  const sadW = Math.min(1000, T.L * 0.82), sadD = T.W + 240;
  rbox(saddle, casting, 0, tcy, deck - 160, sadW, sadD, 150, 20);
  for (const s of [-1, 1]) {
    box(saddle, castingDark, 0, tcy + s * (sadD / 2 - 30), deck - 245, sadW - 60, 50, 70);
    box(saddle, steel, 0, tcy + s * (T.W / 2 - 40), deck - 100, sadW - 30, 34, 16);
  }
  const xCovers = [-1, 1].map(() => { const m = box(saddle, cover, 0, tcy, deck - 70, 1, T.W - 20, 10); m.userData.solo = true; return m; });

  // ---- table (X): 914 x 356, three 16 mm T-slots on 125 mm centres [UK]
  rbox(table, ground, tcx, tcy, deck - 45, T.L, T.W, 90, 4);
  for (let i = 0; i < T.slots; i++) {
    const y = tcy + (i - (T.slots - 1) / 2) * T.pitch;
    box(table, slotM, tcx, y, deck - 11 + 0.4, T.L + 0.6, T.slotW, 22); // slot A = 0.628 in, B 1.06 in [MLD p5]
    box(table, slotM, tcx, y, deck - 22 - 8, T.L + 0.6, 1.06 * IN, 16);
  }
  for (const s of [-1, 1]) {
    box(table, steel, tcx, tcy + s * (T.W / 2 + 7), deck - 30, T.L, 14, 30);
    box(table, castingDark, tcx + s * (T.L / 2 + 18), tcy, deck - 50, 36, T.W - 40, 70);
  }

  // ---- options on the table: HRT160 (A axis) at the left end, the Haas 6 in vise in the middle
  if (d.rotary) {
    const [bw, bd, bh] = HRT160.body;
    const rx = tcx - T.L / 2 + 60 + bw / 2;
    rbox(rotary, blue, rx, tcy, deck + bh / 2, bw, bd, bh, 16); // housing, Haas blue-grey
    rbox(rotary, castingDark, rx - 20, tcy, deck + 12, bw + 60, bd + 40, 24, 6); // base flange
    cyl(rotary, black, rx - bw / 2 - 30, tcy, deck + bh * 0.55, 34, 60, 'x', 20); // motor cover stub
    platter.position.set(rx + bw / 2 + 12, tcy, deck + HRT160.centre);
    rotary.add(platter);
    cyl(platter, ground, 0, 0, 0, HRT160.platter / 2, 24, 'x', 48);
    for (let i = 0; i < 6; i++) { // six T-slots at 60 deg [UK]
      const a = (i / 6) * Math.PI * 2;
      const s = box(platter, slotM, 12.5, Math.cos(a) * 45, Math.sin(a) * 45, 2, 10, 60);
      s.rotation.x = a + Math.PI / 2;
    }
    cyl(platter, steel, 13, 0, 0, 19.05, 3, 'x', 24); // 1.5 in through bore face
    platter.userData.solo = true;
  }
  if (d.vise) {
    const vy = tcy, vx = tcx;
    rbox(vise, casting, vx, vy, deck + VISE.body / 2, VISE.W, VISE.L - 40, VISE.body, 6);
    rbox(vise, steel, vx, vy - VISE.L / 2 + 60, deck + VISE.body + VISE.jawH / 2, VISE.jaw, 40, VISE.jawH, 2); // fixed jaw
    rbox(vise, steel, vx, vy + 30, deck + VISE.body + VISE.jawH / 2, VISE.jaw, 40, VISE.jawH, 2); // moving jaw
    cyl(vise, steel, vx, vy + VISE.L / 2, deck + 24, 9, 60, 'y', 16); // screw end
    box(vise, black, vx, vy + VISE.L / 2 + 30, deck + 24, 19, 19, 19); // 3/4 in hex
  }

  // ---- Y way covers
  const yFront = box(base, cover, 0, 0, deck - 125, 900, 1, 10), yBack = box(base, cover, 0, 0, deck - 125, 900, 1, 10);
  yFront.userData.solo = yBack.userData.solo = true;

  // ---- column: casting behind the head, the Z ways and bellows
  const colTop = fz(2240 + L.lift), colH = colTop - baseTop, colRoof = fz(L.roof) - baseTop;
  rbox(base, casting, 0, colY + 360, baseTop + colRoof / 2, 700, 720, colRoof, 30); // below the roof: the full casting
  rbox(base, sheetDark, 0, colY + 260, (fz(L.roof) + colTop) / 2, MLD.headW, 520, colTop - fz(L.roof), 30); // above it, no wider than the head [MLD p3 front view]
  for (const s of [-1, 1]) {
    rbox(base, castingDark, s * 370, colY + 400, baseTop + colRoof * 0.45, 50, 600, colRoof * 0.9, 12);
    box(base, steel, s * 200, colY - 8, (baseTop + colTop) / 2, 44, 16, colH - 80);
  }
  const bellowUp = new THREE.Group(), bellowDown = new THREE.Group();
  base.add(bellowUp, bellowDown);
  bellowUp.userData.solo = bellowDown.userData.solo = true;
  for (const g of [bellowUp, bellowDown]) for (let i = 0; i < 14; i++) {
    const f = new THREE.Mesh(new THREE.BoxGeometry(480, 26, 14), i % 2 ? bellows : black);
    f.castShadow = f.receiveShadow = true;
    g.add(f);
  }

  // ---- spindle head (Z): 432 mm wide body from 138 mm above the nose to its top, the nose casting in front
  // the head rises through the roof: its top at Z home is the operating height less the carrier [MLD p1, p3]
  const hz0 = MLD.headBottom, hz1 = (L.operating - MLD.carrier) - (L.floorToTable + d.travel.Z + L.noseMin), yF = MLD.headFront;
  rbox(head, sheetDark, 0, (yF + colY) / 2, (hz0 + hz1) / 2, MLD.headW, colY - yF, hz1 - hz0, 40);
  rbox(head, casting, 0, colY - 30, (hz0 + hz1) / 2, 520, 80, hz1 - hz0 + 40, 14); // Z saddle on the ways
  rbox(head, red, 0, yF + 6, hz1 - 60, MLD.headW + 4, 20, 50, 8); // red band on the head cover
  rbox(head, black, 0, (yF + colY) / 2 + 60, hz1 + MLD.carrier / 2, 220, 200, MLD.carrier, 20); // Z cable carrier
  decal(head, haasMark, 0, yF - 2, hz1 - 220, 220, 70);
  cyl(head, sheetDark, 0, 0, hz0 / 2 + 30, 104, hz0 - 50, 'z', 56); // spindle cartridge below the body
  cyl(head, trim, 0, 0, 72, 112, 14, 'z', 56); // coolant ring
  cyl(head, nose, 0, 0, 36, 80, 54, 'z', 56);
  cyl(head, steel, 0, 0, 6, 70, 12, 'z', 56);
  for (const s of [-1, 1]) box(head, steel, s * 31, 0, -2, 14, 16, 10); // drive keys
  for (let i = 0; i < 6; i++) {
    const a = (i / 6) * Math.PI * 2 + 0.3;
    const n = cyl(head, coolant, 100 * Math.cos(a), 100 * Math.sin(a), 30, 5, 70, 'z', 8);
    n.rotation.x = -0.45 * Math.sin(a); n.rotation.y = 0.45 * Math.cos(a);
  }
  const isBT = d.taper === 'BT40';
  const flangeT = isBT ? 22 : 15.9, flangeR = isBT ? 31.5 : 31.75;
  function holder(parent, x, y, z) {
    const g = new THREE.Group();
    g.position.set(x, y, z);
    parent.add(g);
    cyl(g, holderMat, 0, 0, -flangeT / 2, flangeR, flangeT, 'z', 32);
    addMesh(g, new THREE.TorusGeometry(flangeR - 1, 3.2, 6, 32), black, 0, 0, -flangeT / 2);
    if (!isBT) box(g, black, flangeR - 3, 0, -flangeT / 2, 8, 14, flangeT + 0.4);
    const body = new THREE.CylinderGeometry(22, 16, 62, 28);
    body.rotateX(Math.PI / 2);
    addMesh(g, body, holderMat, 0, 0, -flangeT - 31);
    cyl(g, steel, 0, 0, -flangeT - 66, 15, 10, 'z', 20);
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
    cyl(g, steel, 0, 0, toolTop - len * 0.3, dia / 2, len * 0.6, 'z', 20);
    const flute = new THREE.CylinderGeometry(dia / 2 * 0.98, dia / 2 * 0.98, len * 0.45, 20);
    flute.rotateX(Math.PI / 2);
    addMesh(g, flute, holderMat, 0, 0, toolTop - len * 0.6 - len * 0.22);
  }
  function setTool(tool) { drawTool(toolGroup, tool); }
  setTool(null);

  const n = d.pockets, pocketHolders = [];
  const tcZ = 0; // world Z of the nose at the tool change position (machine Z0)
  const U = d.umbrella;
  if (!sup) {
    const R = U.toolCircle / 2;
    // ---- umbrella tool changer [MLD p6]: carousel centre at spindle Y, 522 mm left of the spindle
    // retracted, sliding 230 mm in X to put a pocket under the spindle; 20 pockets on a 585 mm circle.
    changer.position.set(-U.retracted, 0, tcZ);
    // the slide and its bracket hang from the roof structure on the left
    rbox(base, castingDark, -U.retracted + 80, colY - 120, fz(L.roof) - 140, 520, 200, 120, 14);
    box(base, steel, -U.retracted + 140, colY - 200, fz(L.roof) - 220, 560, 40, 30);
    const dome = new THREE.SphereGeometry(U.housingR + 10, 40, 10, 0, Math.PI * 2, 0, Math.PI / 2.4);
    dome.rotateX(Math.PI / 2);
    addMesh(carousel, dome, sheet, 0, 0, 40);
    cyl(carousel, castingDark, 0, 0, 22, U.housingR, 26, 'z', 48);
    cyl(carousel, steel, 0, 0, 200, 40, 340, 'z', 20); // the carousel's shaft up to the slide
    for (let i = 0; i < n; i++) {
      const a = (i / n) * Math.PI * 2; // pocket i+1 at angle a in the carousel's frame
      const px = R * Math.cos(a), py = R * Math.sin(a);
      const fork = box(carousel, trim, px, py, 2, 66, 44, 22);
      fork.rotation.z = a;
      const h = holder(carousel, px, py, -4);
      const tg = new THREE.Group(); h.add(tg);
      if (i % 3 !== 1) drawTool(tg, { dia: 6 + (i % 5) * 3 });
      pocketHolders.push(h);
    }
    // the cabinet over the umbrella on the left of the roof, to the 92.3 in line [MLD p3]
    { const [x0, x1] = MLD.tcCoverX, [y0, y1] = MLD.tcCoverY;
      rbox(enclosure, sheet, (x0 + x1) / 2, front + (y0 + y1) / 2, fz((L.roof + (MLD.tcCoverTop + L.lift)) / 2), x1 - x0, y1 - y0, (MLD.tcCoverTop + L.lift) - L.roof, 14);
      box(enclosure, trim, -490, front + y0 - 2, fz((L.roof + (MLD.tcCoverTop + L.lift)) / 2), 4, 4, (MLD.tcCoverTop + L.lift) - L.roof - 40); } // the panel joint in the front view
  } else {
    // ---- the SS's 30+1 side mount [MLD p1, p6]: a 30-pocket carousel standing upright (YZ plane) over the
    // left of the roof under its cover (30-SMTC HEIGHT 86.2 in, 2190 mm); the double arm's hub 256 mm left of
    // and 69 mm behind the spindle swaps tools on a 530 mm circle at the nose with Z at the change position.
    // The pocket circle (641 mm, 12 deg) is the Super Mini Mill's (as haas-mini-mill.js; same arm and hub).
    const S = d.smtc, R = S.pocketCircle / 2;
    const ccz = fz(S.top) - R - 55;
    carousel.position.set(S.hub[0] - 120, S.hub[1] + 60, ccz);
    cyl(carousel, castingDark, 0, 0, 0, R + 20, 40, 'x', 48);
    cyl(carousel, steel, -30, 0, 0, 60, 30, 'x', 24);
    for (let i = 0; i < n; i++) {
      const a = (i / n) * Math.PI * 2; // pocket i+1; pocket 1 at the bottom (the hand-off), then round
      const g = new THREE.Group(); g.position.set(40, R * Math.sin(a), -R * Math.cos(a)); carousel.add(g);
      const h = holder(g, 0, 0, 0);
      h.rotation.y = -Math.PI / 2; // horizontal, the taper into the disc, the tool toward the machine
      const tg = new THREE.Group(); h.add(tg);
      if (i % 4 !== 2) drawTool(tg, { dia: 6 + (i % 5) * 2 });
      pocketHolders.push(g);
    }
    const [cx0, cx1] = S.cover; // its cover: the umbrella cabinet's footprint [MLD p3], up to the SMTC height
    rbox(enclosure, sheetDark, (cx0 + cx1) / 2, S.hub[1] + 60, fz((L.roof + S.top) / 2), cx1 - cx0, 760, S.top - L.roof, 12);
    arm.position.set(S.hub[0], S.hub[1], tcZ);
    cyl(arm, castingDark, 0, 0, 60, 70, 120, 'z', 24);
    cyl(arm, steel, 0, 0, 300, 30, 420, 'z', 16);
    rbox(arm, trim, 0, 0, 4, S.armCircle + 60, 70, 30, 12);
    for (const s of [-1, 1]) {
      const m = addMesh(arm, new THREE.TorusGeometry(40, 10, 6, 20, Math.PI * 1.3), trim, s * S.armCircle / 2, 0, 4);
      m.rotation.z = s > 0 ? -0.65 * Math.PI : 0.35 * Math.PI;
    }
  }

  // ---- enclosure: skirt, walls (upper parts ghosted), roof (ghosted, open over the head), doors slid open
  const yMid = (front + colY) / 2, encD = colY - front + 20;
  // lower skirt: enclosure-grey sheet to 21.4 in, chamfered in at the bottom, on levelling pads [MLD p1, p3]
  const chamfer = 125;
  rbox(enclosure, sheet, 0, yMid, fz((MLD.pads + chamfer + MLD.plinth) / 2), 2 * xin, encD, MLD.plinth - MLD.pads - chamfer, 10);
  rbox(enclosure, sheet, 0, yMid, fz(MLD.pads + chamfer / 2), 2 * xin - 120, encD - 120, chamfer, 10);
  box(enclosure, trim, 0, front - 1, fz(MLD.plinth), 2 * xin, 6, 6); // the joint at 21.4 in
  for (const x of [-xin + 300, -240, 310, xin - 300]) for (const y of [front + 200, colY - 200]) cyl(enclosure, black, x, y, fz(MLD.pads / 2), 60, MLD.pads, 'z', 16);
  for (const s of [-1, 1]) {
    const x = s * (xin - 15);
    rbox(enclosure, sheet, x, yMid, fz((MLD.plinth + MLD.sill) / 2), 30, encD, MLD.sill - MLD.plinth, 6);
    const up = new THREE.Mesh(new THREE.BoxGeometry(14, encD - 40, L.roof - MLD.sill), ghost);
    up.position.set(x, yMid, fz((MLD.sill + L.roof) / 2));
    enclosure.add(up);
    for (const z of [MLD.sill + 10, L.roof - 12]) rbox(enclosure, sheet, x, yMid, fz(z), 34, encD, 24, 6);
    for (const y of [front + 30, colY - 20]) rbox(enclosure, sheet, x, y, fz((MLD.sill + L.roof) / 2), 34, 50, L.roof - MLD.sill, 6);
  }
  // right side door (24.1 in wide, 32.2 to 55.6 in), its window
  const [sdW, sdB, sdT] = MLD.sideDoor;
  const sd = framePanel(enclosure, sheet, 0, 0, 0, sdW, sdT - sdB, 18, { w: sdW - 120, h: sdT - sdB - 120 });
  sd.rotation.z = Math.PI / 2; sd.position.set(xin + 4, front + 230 + sdW / 2, fz((sdB + sdT) / 2));
  pane(enclosure, glass, xin + 4, front + 230 + sdW / 2, fz((sdB + sdT) / 2), sdW - 120, sdT - sdB - 120, 'x');
  // back wall behind the table zone, then the column and the cabinets behind
  rbox(enclosure, sheet, 0, colY + 6, fz(L.roof / 2), 2 * xin, 16, L.roof, 4);
  rbox(enclosure, sheet, xin * 0.55, d.back - 260, fz(880), 760, 500, 1720, 14); // control cabinet, right rear
  rbox(enclosure, sheetDark, xin * 0.55 - 381, d.back - 260, fz(880), 4, 420, 1600, 2);
  { const [x0, x1] = MLD.eesX, [y0, y1] = MLD.eesY; // EES (electrical) cabinet on the roof, right [MLD p3]
    rbox(enclosure, sheet, (x0 + x1) / 2, front + (y0 + y1) / 2, fz((L.roof + (MLD.eesBody + L.lift)) / 2), x1 - x0, y1 - y0, (MLD.eesBody + L.lift) - L.roof, 12);
    rbox(enclosure, sheet, (x0 + x1) / 2 - 25, front + (y0 + y1) / 2, fz(((MLD.eesBody + L.lift) + (MLD.eesTop + L.lift)) / 2), 250, 300, (MLD.eesTop + L.lift) - (MLD.eesBody + L.lift), 8);
    const bar = box(enclosure, trim, (x0 + x1) / 2 - 40, front + y0 - 4, fz((L.roof + (MLD.eesBody + L.lift)) / 2 + 30), 40, 6, 300); bar.rotation.y = 0.45; } // the sloped bar in the front view
  // front: the left panel with the VF-2 badge, the two-door frame, the right column that carries the pendant
  const doorZ0 = MLD.sill, doorZ1 = L.roof - 40;
  const sideW = (2 * xin - MLD.doorZone) / 2;
  for (const s of [-1, 1]) {
    rbox(enclosure, sheet, s * (xin - sideW / 2), front, fz((MLD.plinth + L.roof) / 2), sideW, 60, L.roof - MLD.plinth, 10);
  }
  rbox(enclosure, sheet, 0, front, fz((MLD.plinth + MLD.sill) / 2), MLD.doorZone, 60, MLD.sill - MLD.plinth, 6); // apron under the doors
  box(enclosure, trim, 0, front - 32, fz(MLD.sill - 30), MLD.doorZone, 4, 18);
  rbox(enclosure, sheet, 0, front, fz(L.roof - 20), 2 * xin, 64, 40, 6); // header
  // two sliding doors with windows, slid open to the sides so the work stays in view
  const doorW = MLD.doorZone / 2 + 80;
  // the badge sits on the left panel; on the wide VF-3 / VF-4 the slid-open door would cover it there, so it
  // moves out to the panel's bare part
  const doorOuter = MLD.doorOpen / 2 + doorW - 40;
  const logoX = xin > doorOuter + 400 ? -(xin + doorOuter) / 2 : -(xin - sideW / 2);
  decal(enclosure, vfLogo(String(d.size).replace(/^VF-/, '')), logoX, front - 32, fz(1590), 300, 150);
  box(enclosure, black, logoX, front - 32, fz(1480), 380, 4, 60); // the badge's dark tray (58.3 in) [MLD p3]
  for (const s of [-1, 1]) {
    const dx = s * (MLD.doorOpen / 2 + doorW / 2 - 40);
    framePanel(enclosure, sheet, dx, front - 42, fz((doorZ0 + doorZ1) / 2), doorW, doorZ1 - doorZ0, 20, { w: doorW - 130, h: doorZ1 - doorZ0 - 220, cz: 30 });
    pane(enclosure, glass, dx, front - 42, fz((doorZ0 + doorZ1) / 2 + 30), doorW - 130, doorZ1 - doorZ0 - 220);
    rbox(enclosure, black, s * (MLD.doorOpen / 2 - 10), front - 64, fz((doorZ0 + doorZ1) / 2), 24, 30, 380, 6); // handle
  }
  // roof: ghosted, open where the head and the umbrella cover come through
  for (const [x0, x1] of [[-xin, MLD.tcCoverX[0]], [MLD.headW / 2 + 30, xin]]) {
    const r = new THREE.Mesh(new THREE.BoxGeometry(x1 - x0, encD - 40, 8), ghost);
    r.position.set((x0 + x1) / 2, yMid, fz(L.roof));
    enclosure.add(r);
  }
  // the control pendant, front right, 55.5 in centre, 3.5 in in front of the face [MLD p3]
  const pend = new THREE.Group();
  enclosure.add(pend);
  pend.position.set(xin - sideW / 2, front - 88, fz(MLD.pendantZ));
  pend.rotation.z = -0.1;
  rbox(pend, sheetDark, 0, 0, 0, 440, 110, 760, 22);
  rbox(pend, sheet, 0, 12, 330, 450, 120, 60, 10);
  const scr = decal(pend, pendantScreen, 0, -56, 170, 360, 270);
  if (scr) scr.material = new THREE.MeshBasicMaterial({ map: scr.material.map });
  rbox(pend, mat(0xd5d9de, 0.1, 0.6), 0, -56, -140, 380, 4, 260, 6);
  for (let i = 0; i < 40; i++) box(pend, trim, -160 + (i % 10) * 35, -59, -60 - Math.floor(i / 10) * 52, 26, 3, 32);
  cyl(pend, red, 150, -62, -310, 28, 14, 'y', 24); // [EMERGENCY STOP]
  cyl(pend, mat(0x2b9348, 0.2, 0.4), -150, -62, -310, 22, 12, 'y', 20); // cycle start
  // chip chute: leaves the lower left side 7.9 in behind the front and slopes up and out to its outlet,
  // lip at 28.1 in [MLD p3 front and top views]; entry and outlet positions scaled off the drawing
  { const cy = front + MLD.chuteY, ex = -xin, ez = 360, ox = -xin - MLD.chuteOutX + 170, oz = MLD.chuteZ + 90;
    const L = Math.hypot(ox - ex, oz - ez), ang = Math.atan2(oz - ez, ex - ox);
    rbox(enclosure, sheet, ex - 80, cy, fz(ez), 170, 200, 120, 8); // the stub through the side wall
    const trough = new THREE.Group(); enclosure.add(trough);
    trough.position.set((ex + ox) / 2 - 80, cy, fz((ez + oz) / 2)); trough.rotation.y = ang;
    box(trough, sheet, 0, 0, -50, L, 220, 12); // floor
    for (const s of [-1, 1]) box(trough, sheet, 0, s * 105, 0, L, 10, 110); // walls
    box(trough, pan, 0, 0, 55, L - 40, 200, 6); // cover
    const mouth = new THREE.Group(); enclosure.add(mouth);
    mouth.position.set(ox - 120, cy, fz(oz)); mouth.rotation.y = -0.35;
    const flare = new THREE.CylinderGeometry(150, 95, 200, 4, 1, true); flare.rotateZ(Math.PI / 2); flare.rotateX(Math.PI / 4);
    const m = addMesh(mouth, flare, sheet, 0, 0, 0); m.material = m.material.clone(); m.material.side = THREE.DoubleSide; }
  // the front-left tray: 10.5 in in front of the face, top at 39.3 in [MLD p3]
  rbox(enclosure, sheet, -(xin - 360), front - MLD.trayOut / 2, fz((MLD.trayTop + 700) / 2), 480, MLD.trayOut, MLD.trayTop - 700, 8);
  rbox(enclosure, sheet, -(xin - 360), front - MLD.trayOut / 2 + 30, fz(620), 360, MLD.trayOut - 60, 160, 8); // its narrower lower part (top view)
  box(enclosure, trim, -(xin - 360), front - MLD.trayOut - 1, fz(MLD.trayTop - 120), 440, 4, 6);
  // work light
  rbox(enclosure, mat(0xfafbfc, 0, 0.3), xin * 0.45, colY - 140, fz(L.roof) - 60, 480, 50, 26, 8);

  for (const g of [base, saddle, table, head, carousel, arm, enclosure, pend, rotary, vise]) batch(g);

  // ---- motion
  let tip = [NaN, NaN, NaN], aDeg = 0;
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
    const tl = tcx - x - T.L / 2 - 36, tr = tcx - x + T.L / 2 + 36;
    stretch(xCovers[0], -xin + 20, tl, 'x');
    stretch(xCovers[1], tr, xin - 20, 'x');
    const sf = tcy - y - sadD / 2, sb = tcy - y + sadD / 2;
    stretch(yFront, front + 40, sf, 'y');
    stretch(yBack, sb, colY - 10, 'y');
    const hb = z + hz0 - 20, ht = z + hz1 + 20;
    const fold = (g, a, b) => g.children.forEach((f, i) => { const k = (i + 0.5) / g.children.length; f.position.set(0, colY - 20, a + (b - a) * k); f.scale.z = Math.max(0.2, (b - a) / g.children.length / 14); f.visible = b - a > 20; });
    fold(bellowDown, baseTop + 80, hb);
    fold(bellowUp, ht, colTop - 40);
  }
  function setAxes({ A } = {}) {
    if (A === undefined || !d.rotary) return;
    aDeg = +A || 0;
    platter.rotation.x = (aDeg * Math.PI) / 180;
  }
  // tool changer state, as controllers/haas_model.py reports it: {phase, u, pocket, from, to}
  const tcState = { phase: 'idle', u: 0, pocket: 1, from: null, to: null, spindle: null };
  function setToolChanger(s = {}) {
    Object.assign(tcState, s);
    const { phase, u } = tcState;
    const k = phase === 'slide_in' ? u : phase === 'slide_out' ? 1 - u : ['release', 'index', 'clamp'].includes(phase) ? 1 : 0;
    if (!sup) {
      const engaged = -(U.retracted - U.travel); // carousel centre with a pocket under the spindle
      changer.position.x = -U.retracted + (engaged + U.retracted) * k;
      // the pocket at the change position points at the spindle (+X from the carousel centre)
      carousel.rotation.z = -((+tcState.pocket || 1) - 1) * (2 * Math.PI / n);
    } else {
      // the carousel turns the pocket to the hand-off; the arm turns from its park to grip, swaps 180 deg in index
      carousel.rotation.x = ((+tcState.pocket || 1) - 1) * (2 * Math.PI / n);
      const swap = phase === 'index' ? u : ['clamp', 'slide_out'].includes(phase) ? 1 : 0;
      const park = Math.PI / 2, aim = Math.atan2(-d.smtc.hub[1], -d.smtc.hub[0]);
      arm.rotation.z = park + (aim - park) * k + Math.PI * swap;
    }
    // the holder of the tool in the spindle is not in its pocket; during release..index both are in pockets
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
