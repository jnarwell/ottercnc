// The Haas Toolroom Mills TM-1, TM-1P, TM-2 and TM-2P as a three.js model, from Haas's own Machine Layout
// Drawings TM-1/1P dated 3/15/2022 [MLD1] and TM-2/TM-2P dated 3/6/2023 [MLD2], the older Haas UK TM-1/TM-1P
// drawing Rev F (Jul 2016) [MLD16] for the head, and Haas's published specifications [UK]. Haas's site terms
// say its content "may not be used ... without the written permission of Haas Automation", so no Haas CAD
// is used or shipped here: everything is built from the drawings' printed dimensions, with a few read off
// the drawings by scale (each marked "read"). docs/machines/haas-tm/SOURCES.md has every number.
//
// A TM is a bed mill in a full enclosure: the saddle (Y) carries the long, narrow table (X); the spindle
// head (Z, belt drive, motor on top) rides the column. TM-1 and TM-2 have no tool changer; the P models
// have a 10-pocket umbrella that slides in X and indexes (20 pockets as a TM-2P option).
// Options from info: { preset, model, tool_changer: {kind, pockets}, changer, pockets, taper, vise }.
//
// Frames (mm), as vmc3d.js and haas-vf-2.js: the spindle axis is fixed at world x = 0, y = 0; the spindle
// nose (gauge line) is at world z = machine Z. The table carries the machine-coordinate frame:
// workOffset() = (-X, -Y, 0). Home is 0 on every axis, travel negative. The table top is at deck =
// -(Z travel + 4 in): the nose is 4 in above the table at the bottom of Z and 20 in at home [UK].
import * as THREE from '../../vendor/three.module.js';
import { mat, addMesh, box, cyl, canvasTex, batch } from '../machine3d.js';

export const id = 'haas-tm';

const IN = 25.4;
// heights above the floor and depths behind the enclosure front, [MLD1] / [MLD2] p. 3 unless said
const SIZES = {
  'TM-1': { travel: [762, 406, 406], table: 1213, width: 2531, headTop: 2329, carrierTop: 2708, door: 762 },
  'TM-2': { travel: [1016, 406, 406], table: 1467, width: 2977, headTop: 2435, carrierTop: 2716, door: 1016 },
};
const DWG = {
  tableW: 267, slots: 3, slotPitch: 101.6, slotW: 16, // 10.5 in table, 3 slots 16 mm on 4.00 in [UK]
  noseMin: 4 * IN, // nose to table at the bottom of Z [UK]
  floorToTable: 880, // TO TABLE SURFACE 2'-11" [MLD1][MLD2] p. 3
  roof: 1868, // the main enclosure's top, 73.6 in [MLD1][MLD2] p. 3
  skirt: 214, // the enclosure's bottom edge 8.4 in [MLD2] p. 3 (8.9 in on [MLD1])
  pendantZ: 1289, // TO PENDANT 50.7 in [MLD2] p. 3: the pendant's bottom (4'-3" / 1278 mm on [MLD1])
  pendantTop: 1946, // 76.6 in [MLD1] p. 3: the pendant's top
  pendantW: 500, // read off [MLD1] p. 3 by scale
  doorSill: 835, // 32.9 in [MLD1] p. 3: the door opening's bottom edge, just below the 2'-11" table
  chuteZ: 280, // TO CHIP CHUTE 11 in [MLD2] p. 3
  encDepth: 1048, // TO END OF MAIN ENCLOSURE 41.3 in [MLD2] p. 3 (41.2 in on [MLD1])
  colBack: 1540, // the column and its covers, 60.6 in [MLD2] p. 3
  cabBack: 1641, // TO ELECTRICAL CABINET 64.6 in [MLD2] p. 3
  pendantOut: 164, // the pendant 6.5 in in front of the enclosure [MLD2] p. 3
  // the spindle is 504 mm behind the inner front wall at the gauge plane [MLD2] p. 4: the table's back edge
  // 2.8 in (71 mm) in front of the spindle at Y home, the 267 mm table, 6.5 in (166 mm) to the wall; plus the
  // wall itself (read)
  front: -520,
  wallLeft: 199, // the enclosure's left face to the table's left end at X home (read off [MLD2] p. 4 by scale)
  // the head [MLD16] p. 2 Detail A: 10.39 in (264 mm) wide; its body 8.65 in (220 mm) above the nose; the
  // spindle cartridge 4.65 in (118 mm) long, 6.80 in (173 mm) and 5.2 in (132 mm) across
  headW: 264, headBottom: 220, cartridge: { len: 118, r1: 86.5, r2: 66 },
  // umbrellas [MLD1][MLD2] p. 4, 5: centre 15.6 in (395 mm) from the spindle, travel 8 in (203 mm) for 10
  // pockets (circle 2 x (395 - 203) = 384, derived); 20 pockets: 20.5 in (520 mm), 9 in (229 mm), radius 11.5 in (291 mm)
  umbrella10: { toolCircle: 384, travel: 203, retracted: 395 },
  umbrella20: { toolCircle: 582, travel: 229, retracted: 520 },
};
const VISE = { L: 463.75, W: 187.73, H: 110.74, body: 73.03, jaw: 150.0, jawH: 44.07 }; // Haas 6 in vise 05-0404 [haastooling]

/** Which TM this is: 'TM-1' | 'TM-1P' | 'TM-2' | 'TM-2P' from info.model / info.preset, else by X travel. */
export function modelOf(travel = {}, info = {}) {
  const t = `${info.model || ''} ${info.preset || ''}`.toLowerCase();
  const m = t.match(/tm-?([12])(p?)/);
  if (m) return `TM-${m[1]}${m[2] ? 'P' : ''}`;
  if (/haas-tm\b/.test(t)) return 'TM-1';
  return +travel.X > 900 ? 'TM-2' : 'TM-1';
}

function changerOf(model, info) {
  const tc = info.tool_changer;
  const kind = String((tc && tc.kind) || info.changer || '').toLowerCase();
  if (kind === 'manual' || kind === 'none') return { changer: 'manual', pockets: 0 };
  if (kind === 'umbrella' || /P$/.test(model) || +info.pockets > 1) {
    const p = +info.pockets || +(tc && tc.pockets) || 10;
    return { changer: 'umbrella', pockets: p >= 20 ? 20 : 10 };
  }
  return { changer: 'manual', pockets: 0 };
}

/** Frame dimensions for this travel (mm). */
export function dims(travel = {}, info = {}) {
  const model = modelOf(travel, info), S = SIZES[model.replace(/P$/, '')];
  const tx = +travel.X || S.travel[0], ty = +travel.Y || S.travel[1], tz = +travel.Z || S.travel[2];
  const deck = -(tz + DWG.noseMin);
  const floor = deck - DWG.floorToTable;
  const top = floor + DWG.roof;
  const tableL = S.table + Math.round((tx - S.travel[0]) * (SIZES['TM-2'].table - SIZES['TM-1'].table) / (SIZES['TM-2'].travel[0] - SIZES['TM-1'].travel[0]));
  const left = -(tableL / 2 + tx / 2 + DWG.wallLeft), right = left + S.width + (tx - S.travel[0]) * (SIZES['TM-2'].width - SIZES['TM-1'].width) / 254;
  const front = DWG.front, back = front + DWG.cabBack;
  const { changer, pockets } = changerOf(model, info);
  const width = right - left;
  return {
    kind: 'vmc', model3d: id, travel: { X: tx, Y: ty, Z: tz }, deck, floor, top, front, back, depth: back - front,
    width, cx: (left + right) / 2, xin: width / 2, left, right, colY: front + DWG.encDepth,
    table: { L: tableL, W: DWG.tableW, slots: DWG.slots, pitch: DWG.slotPitch, slotW: DWG.slotW },
    taper: /BT/i.test(info.taper || '') ? 'BT40' : 'CAT40',
    changer, pockets, model, vise: !!info.vise, rotary: null,
    headTop: S.headTop, carrierTop: S.carrierTop, door: S.door,
    umbrella: changer === 'umbrella' ? { ...(pockets === 20 ? DWG.umbrella20 : DWG.umbrella10) } : null,
    frame: { c: [(left + right) / 2 - 80, (front + back) / 2 - 150, floor + 1150], r: 0.43 * Math.hypot(width + 700, back - front + 300, S.carrierTop + 100) },
    span: Math.max(width + 700, back - front, S.carrierTop),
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

function pane(parent, material, x, y, z, w, h) {
  const g = new THREE.PlaneGeometry(w, h);
  g.rotateX(Math.PI / 2);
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

function tmBadge(num) {
  return (g, w, h) => {
    g.clearRect(0, 0, w, h);
    g.fillStyle = '#c8102e'; g.fillRect(0, h * 0.08, w * 0.42, h * 0.84);
    g.fillStyle = '#ffffff'; g.font = `italic 900 ${h * 0.62}px Arial Black, Arial, sans-serif`; g.textBaseline = 'middle';
    g.fillText('TM', w * 0.03, h * 0.52, w * 0.37);
    g.fillStyle = '#2a2f36'; g.font = `900 ${h * (num.length > 1 ? 0.6 : 0.86)}px Arial, sans-serif`;
    g.fillText(num, w * 0.47, h * 0.52, w * 0.5);
  };
}

function haasMark(g, w, h) {
  g.fillStyle = '#e9ebee'; g.fillRect(0, 0, w, h);
  g.fillStyle = '#c8102e';
  g.font = `italic 900 ${h * 0.72}px Arial Black, Arial, sans-serif`;
  g.textAlign = 'center'; g.textBaseline = 'middle';
  g.fillText('HAAS', w / 2, h * 0.55, w * 0.94);
}

// ---------------------------------------------------------------- the machine
export function build(travel = {}, info = {}) {
  const d = dims(travel, info);
  const { deck, floor, front, left, right, table: T } = d;
  const tx = d.travel.X, ty = d.travel.Y;
  const fz = z => floor + z;
  const cxE = (left + right) / 2, W = right - left;

  const root = new THREE.Group(), base = new THREE.Group(), saddle = new THREE.Group(), table = new THREE.Group(),
    head = new THREE.Group(), changer = new THREE.Group(), carousel = new THREE.Group(), enclosure = new THREE.Group(),
    rotary = new THREE.Group(), platter = new THREE.Group(), vise = new THREE.Group();
  root.name = `Haas ${d.model}`;
  base.name = 'Base, column and covers'; saddle.name = 'Saddle (Y)'; table.name = 'Table (X)'; head.name = 'Spindle head (Z)';
  changer.name = d.changer === 'umbrella' ? 'Umbrella tool changer (slide, X)' : 'No tool changer'; carousel.name = 'Carousel (index)';
  enclosure.name = 'Enclosure'; rotary.name = 'Rotary (none offered)'; platter.name = 'A platter'; vise.name = 'Haas 6 in vise (option)';
  root.add(base, saddle, head, changer, enclosure);
  saddle.add(table);
  table.add(rotary, vise);
  changer.add(carousel);

  const sheet = mat(0xe3e6e9, 0.12, 0.5), sheetDark = mat(0x2b3037, 0.25, 0.55), trim = mat(0x41474f, 0.3, 0.45),
    casting = mat(0x8d949c, 0.35, 0.58), castingDark = mat(0x5c636b, 0.35, 0.6), steel = mat(0xa9b1ba, 0.85, 0.3),
    ground = mat(0x9aa3ad, 0.9, 0.24), slotM = mat(0x30353c, 0.5, 0.55), cover = mat(0xc4cbd2, 0.92, 0.22),
    bellows = mat(0x1d2126, 0.05, 0.85), black = mat(0x15181c, 0.2, 0.6), red = mat(0xc8102e, 0.2, 0.45),
    holderMat = mat(0x6f7882, 0.85, 0.28), nose = mat(0xb8c0c8, 0.85, 0.25), pan = mat(0x6b737c, 0.6, 0.45);
  const glass = new THREE.MeshStandardMaterial({ color: 0xcfe0ea, transparent: true, opacity: 0.14, roughness: 0.05, metalness: 0.1, depthWrite: false, side: THREE.DoubleSide });
  const ghost = new THREE.MeshStandardMaterial({ color: 0xe3e6e9, transparent: true, opacity: 0.2, roughness: 0.5, metalness: 0.1, depthWrite: false, side: THREE.DoubleSide });

  const tcx = -tx / 2, tcy = -ty / 2; // the table's centre, machine coordinates
  const colY = d.colY; // the enclosure's back wall; the column's ways just in front of it
  const waysY = colY - 120;

  // ---- base: a knee-high casting under the saddle, chip pans each side
  const baseTop = deck - 200;
  rbox(base, castingDark, 0, (front + 200 + colY) / 2, (fz(DWG.skirt) + baseTop) / 2, 900, colY - front - 200, baseTop - fz(DWG.skirt), 26);
  for (const s of [-1, 1]) {
    const x0 = s > 0 ? 450 : left + 40, x1 = s > 0 ? right - 40 : -450;
    box(base, pan, (x0 + x1) / 2, (front + colY) / 2, baseTop - 40, x1 - x0, colY - front - 60, 8);
  }

  // ---- saddle (Y) with the X way covers
  const sadW = Math.min(900, T.L * 0.7), sadD = T.W + 260;
  rbox(saddle, casting, 0, tcy, deck - 150, sadW, sadD, 130, 18);
  for (const s of [-1, 1]) box(saddle, steel, 0, tcy + s * (T.W / 2 - 40), deck - 95, sadW - 30, 30, 14);
  const xCovers = [-1, 1].map(() => { const m = box(saddle, cover, 0, tcy, deck - 70, 1, T.W - 20, 10); m.userData.solo = true; return m; });

  // ---- table (X): 3 T-slots, 16 mm, on 101.6 mm centres [UK]
  rbox(table, ground, tcx, tcy, deck - 40, T.L, T.W, 80, 4);
  for (let i = 0; i < T.slots; i++) {
    const y = tcy + (i - (T.slots - 1) / 2) * T.pitch;
    box(table, slotM, tcx, y, deck - 11 + 0.4, T.L + 0.6, T.slotW, 22);
    box(table, slotM, tcx, y, deck - 30, T.L + 0.6, 1.06 * IN, 16);
  }
  for (const s of [-1, 1]) box(table, castingDark, tcx + s * (T.L / 2 + 16), tcy, deck - 45, 32, T.W - 40, 60);
  if (d.vise) {
    rbox(vise, casting, tcx, tcy, deck + VISE.body / 2, VISE.L - 40, VISE.W, VISE.body, 6);
    rbox(vise, steel, tcx - VISE.L / 2 + 60, tcy, deck + VISE.body + VISE.jawH / 2, 40, VISE.jaw, VISE.jawH, 2);
    rbox(vise, steel, tcx + 30, tcy, deck + VISE.body + VISE.jawH / 2, 40, VISE.jaw, VISE.jawH, 2);
  }
  const yFront = box(base, cover, 0, 0, deck - 115, 760, 1, 10), yBack = box(base, cover, 0, 0, deck - 115, 760, 1, 10);
  yFront.userData.solo = yBack.userData.solo = true;

  // ---- column: from the base behind the table up through the roof, the Z ways and bellows
  const colTop = fz(d.headTop - 60);
  rbox(base, casting, 0, (waysY + colY) / 2 + 60, (baseTop + fz(DWG.roof)) / 2, 560, colY - waysY + 120, fz(DWG.roof) - baseTop, 26);
  rbox(base, casting, 0, waysY + 200, (fz(DWG.roof) + colTop) / 2, 380, 380, colTop - fz(DWG.roof), 24);
  rbox(base, sheet, 0, front + (DWG.colBack + DWG.encDepth) / 2, fz((DWG.roof + 200) / 2 + 300), 520, DWG.colBack - DWG.encDepth, DWG.roof - 400, 14); // column cover behind the enclosure
  for (const s of [-1, 1]) box(base, steel, s * 150, waysY - 8, (baseTop + colTop) / 2, 36, 14, colTop - baseTop - 60);
  const bellowUp = new THREE.Group(), bellowDown = new THREE.Group();
  base.add(bellowUp, bellowDown);
  bellowUp.userData.solo = bellowDown.userData.solo = true;
  for (const g of [bellowUp, bellowDown]) for (let i = 0; i < 12; i++) {
    const f = new THREE.Mesh(new THREE.BoxGeometry(380, 24, 14), i % 2 ? bellows : black);
    f.castShadow = f.receiveShadow = true;
    g.add(f);
  }

  // ---- spindle head (Z): the 264 mm wide body from 220 mm above the nose, the belt-drive motor on top
  const hz0 = DWG.headBottom, hzTop = d.headTop - (DWG.floorToTable + d.travel.Z + DWG.noseMin); // head top at Z home [MLD p3]
  const motorH = 300, hz1 = hzTop - motorH;
  const yF = -150; // the head's front, read off [MLD16] p. 2
  rbox(head, sheetDark, 0, (yF + waysY) / 2, (hz0 + hz1) / 2, DWG.headW, waysY - yF, hz1 - hz0, 30);
  rbox(head, casting, 0, waysY - 25, (hz0 + hz1) / 2, 420, 70, hz1 - hz0 + 30, 12); // Z saddle on the ways
  rbox(head, red, 0, yF - 2, hz1 - 50, DWG.headW + 4, 16, 40, 6);
  decal(head, haasMark, 0, yF - 12, hz1 - 180, 180, 56);
  rbox(head, sheet, 0, (yF + waysY) / 2 + 20, hz1 + 30, DWG.headW + 40, waysY - yF + 40, 60, 16); // belt cover
  cyl(head, black, 0, (yF + waysY) / 2 + 40, hz1 + 60 + (motorH - 60) / 2, 110, motorH - 60, 'z', 32); // spindle motor
  const carH = Math.max(40, d.carrierTop - d.headTop); // the Z cable carrier above the head [MLD p3]
  rbox(head, black, 0, (yF + waysY) / 2 + 120, hzTop + carH / 2, 130, 160, carH, 16);
  cyl(head, sheetDark, 0, 0, hz0 - DWG.cartridge.len / 2 - 20, DWG.cartridge.r1, DWG.cartridge.len, 'z', 48); // cartridge
  cyl(head, nose, 0, 0, 40, DWG.cartridge.r2, 60, 'z', 48);
  cyl(head, steel, 0, 0, 6, 60, 12, 'z', 48);
  const isBT = d.taper === 'BT40';
  const flangeT = isBT ? 22 : 15.9, flangeR = isBT ? 31.5 : 31.75;
  function holder(parent, x, y, z) {
    const g = new THREE.Group();
    g.position.set(x, y, z);
    parent.add(g);
    cyl(g, holderMat, 0, 0, -flangeT / 2, flangeR, flangeT, 'z', 32);
    addMesh(g, new THREE.TorusGeometry(flangeR - 1, 3.2, 6, 32), black, 0, 0, -flangeT / 2);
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

  // ---- umbrella (P models): carousel centre at spindle Y, retracted left of the spindle, sliding in X to put
  // a pocket under the spindle, at the nose with Z at the change position (machine Z0, as the simulated control)
  const pocketHolders = [];
  const n = d.pockets, U = d.umbrella;
  if (U) {
    const R = U.toolCircle / 2, housingR = R + 45;
    changer.position.set(-U.retracted, 0, 0);
    rbox(base, castingDark, -U.retracted + 60, waysY - 100, fz(DWG.roof) - 110, 380, 160, 100, 12); // slide bracket
    box(base, steel, -U.retracted + 110, waysY - 170, fz(DWG.roof) - 180, 420, 30, 24);
    const dome = new THREE.SphereGeometry(housingR + 8, 36, 10, 0, Math.PI * 2, 0, Math.PI / 2.4);
    dome.rotateX(Math.PI / 2);
    addMesh(carousel, dome, sheet, 0, 0, 36);
    cyl(carousel, castingDark, 0, 0, 20, housingR, 24, 'z', 40);
    cyl(carousel, steel, 0, 0, 170, 34, 280, 'z', 18);
    for (let i = 0; i < n; i++) {
      const a = (i / n) * Math.PI * 2;
      const px = R * Math.cos(a), py = R * Math.sin(a);
      const fork = box(carousel, trim, px, py, 2, 60, 42, 20);
      fork.rotation.z = a;
      const h = holder(carousel, px, py, -4);
      const tg = new THREE.Group(); h.add(tg);
      if (i % 3 !== 1) drawTool(tg, { dia: 6 + (i % 5) * 3 });
      pocketHolders.push(h);
    }
  }

  // ---- enclosure [MLD p1, p3]: grey sheet from the 8.4 in skirt to the 73.6 in roof; upper walls ghosted
  const encD = colY - front, yMid = (front + colY) / 2, sill = DWG.doorSill;
  rbox(enclosure, sheet, cxE, yMid, fz((DWG.skirt + sill) / 2), W, encD, sill - DWG.skirt, 10);
  for (const x of [left + 15, right - 15]) {
    const up = new THREE.Mesh(new THREE.BoxGeometry(14, encD - 40, DWG.roof - sill), ghost);
    up.position.set(x, yMid, fz((sill + DWG.roof) / 2));
    enclosure.add(up);
    for (const z of [sill + 10, DWG.roof - 12]) rbox(enclosure, sheet, x, yMid, fz(z), 30, encD, 22, 6);
    for (const y of [front + 30, colY - 20]) rbox(enclosure, sheet, x, y, fz((sill + DWG.roof) / 2), 30, 50, DWG.roof - sill, 6);
  }
  rbox(enclosure, sheet, cxE, colY + 6, fz((DWG.skirt + DWG.roof) / 2), W, 16, DWG.roof - DWG.skirt, 4); // back wall
  // the front: left and right panels, the two-door frame (door opening 30 in TM-1, 40 in TM-2 [MLD16]), header
  const doorZone = d.door + 160, doorCx = -60; // read: the doors sit just left of the spindle in the front views
  const lw = doorCx - doorZone / 2 - left, rw = right - (doorCx + doorZone / 2);
  rbox(enclosure, sheet, left + lw / 2, front, fz((sill + DWG.roof) / 2), lw, 60, DWG.roof - sill, 10);
  rbox(enclosure, sheet, right - rw / 2, front, fz((sill + DWG.roof) / 2), rw, 60, DWG.roof - sill, 10);
  rbox(enclosure, sheet, cxE, front, fz(DWG.roof - 20), W, 64, 40, 6);
  const doorW = doorZone / 2 + 60, dz0 = sill, dz1 = DWG.roof - 40;
  const doorL = doorCx - d.door / 2 - doorW + 40; // the left door's outer edge
  const badgeW = Math.min(240, doorL - left - 30);
  decal(enclosure, tmBadge(d.model.replace(/^TM-/, '')), (left + doorL) / 2, front - 32, fz(DWG.roof - 260), badgeW, badgeW * 0.4);
  for (const s of [-1, 1]) {
    const dx = doorCx + s * (d.door / 2 + doorW / 2 - 40);
    framePanel(enclosure, sheet, dx, front - 42, fz((dz0 + dz1) / 2), doorW, dz1 - dz0, 20, { w: doorW - 120, h: dz1 - dz0 - 200, cz: 30 });
    pane(enclosure, glass, dx, front - 42, fz((dz0 + dz1) / 2 + 30), doorW - 120, dz1 - dz0 - 200);
  }
  for (const [x0, x1] of [[left, -DWG.headW / 2 - 40], [DWG.headW / 2 + 40, right]]) { // roof, open over the head
    const r = new THREE.Mesh(new THREE.BoxGeometry(x1 - x0, encD - 40, 8), ghost);
    r.position.set((x0 + x1) / 2, yMid, fz(DWG.roof));
    enclosure.add(r);
  }
  // the pendant, front right, 6.5 in out, at the 50.7 in line [MLD2 p3]
  const pend = new THREE.Group();
  enclosure.add(pend);
  const pendH = DWG.pendantTop - DWG.pendantZ;
  pend.position.set(right - rw / 2, front - DWG.pendantOut + 60, fz((DWG.pendantZ + DWG.pendantTop) / 2));
  rbox(pend, sheetDark, 0, 0, 0, DWG.pendantW, 100, pendH, 20);
  rbox(pend, mat(0x0c1522, 0.1, 0.5), 0, -52, pendH * 0.2, DWG.pendantW * 0.75, 4, pendH * 0.36, 6);
  cyl(pend, red, DWG.pendantW * 0.33, -56, -pendH * 0.4, 26, 12, 'y', 24);
  // the electrical cabinet behind, right, to 64.6 in [MLD2 p3]
  rbox(enclosure, sheet, right - 420, front + (DWG.encDepth + DWG.cabBack) / 2, fz(900), 620, DWG.cabBack - DWG.encDepth, 1500, 12);
  // the chip chute out of the left side at 11 in [MLD2 p3]
  rbox(enclosure, sheet, left - 140, front + 250, fz(DWG.chuteZ + 60), 280, 220, 120, 8);

  for (const g of [base, saddle, table, head, carousel, enclosure, pend, vise]) batch(g);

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
    stretch(xCovers[0], left + 20, tcx - x - T.L / 2 - 32, 'x');
    stretch(xCovers[1], tcx - x + T.L / 2 + 32, right - 20, 'x');
    stretch(yFront, front + 40, tcy - y - sadD / 2, 'y');
    stretch(yBack, tcy - y + sadD / 2, waysY - 10, 'y');
    const hb = z + hz0 - 20, ht = z + hz1 + 20;
    const fold = (g, a, b) => g.children.forEach((f, i) => { const k = (i + 0.5) / g.children.length; f.position.set(0, waysY - 20, a + (b - a) * k); f.scale.z = Math.max(0.2, (b - a) / g.children.length / 14); f.visible = b - a > 20; });
    fold(bellowDown, baseTop + 60, hb);
    fold(bellowUp, ht, colTop - 30);
  }
  function setAxes() {} // no rotary is offered on this model
  const tcState = { phase: 'idle', u: 0, pocket: 1, from: null, to: null, spindle: null };
  function setToolChanger(s = {}) {
    Object.assign(tcState, s);
    if (!U) return; // TM-1 / TM-2: the operator changes the tool; nothing moves
    const { phase, u } = tcState;
    const k = phase === 'slide_in' ? u : phase === 'slide_out' ? 1 - u : ['release', 'index', 'clamp'].includes(phase) ? 1 : 0;
    const engaged = -(U.retracted - U.travel);
    changer.position.x = -U.retracted + (engaged + U.retracted) * k;
    carousel.rotation.z = -((+tcState.pocket || 1) - 1) * (2 * Math.PI / n);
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
    toolChanger: () => ({ ...tcState, slide_x: changer.position.x }),
    parts: { base, saddle, table, head, changer, carousel, enclosure, rotary, platter, vise },
  };
}
