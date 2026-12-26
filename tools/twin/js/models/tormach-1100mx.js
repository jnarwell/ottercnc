// The Tormach 1100MX as a three.js model: a bed mill on its stand inside the enclosure. Base,
// saddle (Y), table (X) with its three T-slots, column, spindle head (Z) with a BT30 nose, the
// optional 12-pocket umbrella ATC on the Z column (tray slides in and spins), and the optional 4th
// axis (A along X) on the left of the table. A picture of the machine, not its collision model.
//
// Sizes (docs/machines/tormach-1100mx/SOURCES.md): travel 18 x 11 x 16.25 in; table 34 x 9.5 in
// (864 x 241 mm), three 5/8 in T-slots on 2-3/8 in (60.3 mm) centres; spindle nose to table
// 17.25 in (438 mm) at the top of Z; spindle centreline to column 11 in (279 mm); machine
// 69 x 56 in, 96 in high (UM10586 2.2, 5.1). ATC: 12 pockets, umbrella, on the Z column (PN 39289,
// ATC installation manual). Rotary tables: Tormach's 4th-axis comparison sheet (02/24). Everything
// else (castings, stand height, covers) is drawn in proportion to Tormach's photos: illustrative.
// Tormach's solid model (1100M, 2018) has no licence that allows redistribution; none of it is here.
//
// Frames (mm), as vmc3d.js: the spindle's axis is fixed at world x = 0, y = 0; the nose (gauge
// line) is at world z = machine Z. The table carries the machine frame: workOffset = (-X, -Y, 0).
// Home is 0 on every axis and travel negative, as in the simulator's INI (controllers/sim_linuxcnc.py).
import * as THREE from '../../vendor/three.module.js';
import { mat, addMesh, box, cyl, batch } from '../machine3d.js';

export const id = 'tormach-1100mx';

const IN = 25.4;
const SPEC = {
  travel: [457, 279, 413], table: [864, 241], slots: 3, slotW: 15.9, pitch: 60.3,
  noseToTableMax: 438, spindleToColumn: 279, footprint: [69 * IN, 56 * IN], height: 96 * IN,
};
// Not published: measured off Tormach's front render (39314 / gallery360 01.jpg) scaled by the
// 96 in overall height (3.34 mm per pixel), heights from the floor, x from the spindle centreline
// (the stand and the motor cover are centred on it): table top ~1000 mm; enclosure 770 to 1900 mm,
// its centre ~125 mm left of the spindle (the 69 in width runs ~-1000 to ~+750); stand ~970 mm wide,
// ~640 mm high; window frame ~-520 to ~+385, 920 to 1850; roof vents ~270 wide at ~-450 and ~+435;
// a ~60 mm dark strip at ~-90 up to the 96 in top; console (CON) in front of the right of the body.
const FLOOR_TO_TABLE = 1000;
const ENC = { bottom: 770, chamfer: 640, top: 1900, cx: -125, standW: 970, windowX: [-520, 385], windowLo: 920, windowHi: 1850,
  vents: [-450, 435], ventW: 270, strip: { x: -90, w: 60 } };
const CON = { // PathPilot console, from the same render: x from the spindle, heights from the floor
  panel: { x: [585, 968], z: [1386, 1854] }, screen: { x: [618, 878], z: [1603, 1787] },
  box: { x: [518, 968], z: [1186, 1386] }, shelf: { x: [468, 1062], z: 1169 }, post: { x: 550, z: [835, 1720] },
};

/** Frame dimensions for this travel (mm) and the options (info.atc, info.rotary). */
export function dims(travel = {}, info = {}) {
  const tx = +travel.X || SPEC.travel[0], ty = +travel.Y || SPEC.travel[1], tz = +travel.Z || SPEC.travel[2];
  const nose = SPEC.noseToTableMax - SPEC.travel[2]; // 25 mm: nose to table at the bottom of Z
  const deck = -(tz + nose);
  const floor = deck - FLOOR_TO_TABLE;
  const top = floor + SPEC.height;
  const [W, D] = SPEC.footprint;
  const colY = SPEC.spindleToColumn;
  const back = colY + 520, front = back - D;
  const xin = W / 2;
  const atc = info.atc === undefined ? true : !!info.atc;
  const rotary = info.rotary === undefined ? 'rotary-8in' : (info.rotary || null);
  return {
    kind: 'vmc', model: '1100MX', id, travel: { X: tx, Y: ty, Z: tz }, deck, floor, top, front, back, depth: D,
    width: W, cx: 0, xin, colY,
    table: { L: SPEC.table[0], W: SPEC.table[1], slots: SPEC.slots, pitch: SPEC.pitch, slotW: SPEC.slotW },
    taper: 'BT30', changer: atc ? 'umbrella' : null, pockets: atc ? 12 : 0, rotary,
    frame: { c: [0, (front + back) / 2 - 120, (floor + top) / 2 + 80], r: 0.43 * Math.hypot(W + 300, D, top - floor) },
    span: Math.max(W, D, top - floor),
  };
}

// the two 4th-axis tables Tormach lists for the 1100M/MX (comparison sheet 02/24), mm
const ROTARY = {
  'rotary-8in': { name: '8 in. motorized rotary table (PN 30194)', dia: 200, centre: 150, height: 295, len: 300 },
  'microarc-4': { name: 'microARC 4 (PN 38412)', dia: 100, centre: 80, height: 145, len: 230 },
};

function rbox(parent, material, x, y, z, w, d, h) { // a box with softened edges (cheap: a bevelled extrude)
  const s = new THREE.Shape(), r = Math.min(10, w / 4, d / 4), X = -w / 2, Y = -d / 2;
  s.moveTo(X + r, Y); s.lineTo(X + w - r, Y); s.quadraticCurveTo(X + w, Y, X + w, Y + r);
  s.lineTo(X + w, Y + d - r); s.quadraticCurveTo(X + w, Y + d, X + w - r, Y + d);
  s.lineTo(X + r, Y + d); s.quadraticCurveTo(X, Y + d, X, Y + d - r);
  s.lineTo(X, Y + r); s.quadraticCurveTo(X, Y, X + r, Y);
  const g = new THREE.ExtrudeGeometry(s, { depth: Math.max(0.5, h - 4), bevelEnabled: true, bevelThickness: 2, bevelSize: 2, bevelSegments: 1, curveSegments: 3 });
  g.translate(0, 0, -(h - 4) / 2);
  return addMesh(parent, g, material, x, y, z);
}

export function build(travel = {}, info = {}) {
  const d = dims(travel, info);
  const { deck, floor, top, front, back, xin, colY, table: T } = d;
  const tr = d.travel;
  const root = new THREE.Group(), base = new THREE.Group(), saddle = new THREE.Group(), table = new THREE.Group(),
    head = new THREE.Group(), changer = new THREE.Group(), tray = new THREE.Group(), rotary = new THREE.Group(),
    platter = new THREE.Group(), enclosure = new THREE.Group();
  root.name = 'Tormach 1100MX';
  base.name = 'Stand, base and column'; saddle.name = 'Saddle (Y)'; table.name = 'Table (X)'; head.name = 'Spindle head (Z)';
  changer.name = 'ATC (12-pocket umbrella)'; tray.name = 'ATC tray'; rotary.name = '4th axis (A)'; platter.name = 'A platter';
  enclosure.name = 'Enclosure';
  root.add(base, saddle, head, enclosure);
  saddle.add(table);

  const cast = mat(0x2b2f33, 0.3, 0.6), castLight = mat(0x3a3f45, 0.3, 0.55), sheet = mat(0x1e2226, 0.25, 0.55),
    sheetLight = mat(0x474e56, 0.2, 0.55), lime = mat(0x9cc63b, 0.1, 0.5), white = mat(0xe8eaec, 0.1, 0.5), ground = mat(0xa7afb7, 0.9, 0.25), slot = mat(0x30353c, 0.5, 0.55),
    steel = mat(0xb4bcc4, 0.85, 0.3), black = mat(0x141619, 0.2, 0.65), 
    holderMat = mat(0x737c86, 0.85, 0.28), bellows = mat(0x1a1c1f, 0.05, 0.85), blue = mat(0x1f5fa8, 0.2, 0.45);
  const ghost = new THREE.MeshStandardMaterial({ color: 0x474e56, transparent: true, opacity: 0.18, roughness: 0.5, depthWrite: false, side: THREE.DoubleSide });
  const glass = new THREE.MeshStandardMaterial({ color: 0xcfe0ea, transparent: true, opacity: 0.12, roughness: 0.05, depthWrite: false, side: THREE.DoubleSide });

  const tcx = -tr.X / 2, tcy = -tr.Y / 2; // the table's centre, machine coordinates
  const tableH = 70, tableZ = deck - tableH / 2;

  // ---- stand (a narrower pedestal under the enclosure) and the base casting with its Y ways
  const standTop = deck - 260;
  rbox(base, sheetLight, 0, (front + back) / 2 + 40, floor + ENC.chamfer / 2, ENC.standW, back - front - 200, ENC.chamfer);
  rbox(base, sheet, 0, (front + back) / 2 + 40, (floor + ENC.chamfer + standTop) / 2, 900, back - front - 300, standTop - floor - ENC.chamfer);
  rbox(base, cast, 0, (tcy + colY) / 2 + 40, standTop + 70, 620, colY - tcy + T.W + 120, 140);
  for (const s of [-1, 1]) box(base, steel, s * 200, (tcy + colY) / 2 + 20, standTop + 145, 50, colY - tcy + T.W + 60, 10); // Y ways (scraped, gibbed)

  // ---- saddle (Y) and table (X): box ways, not linear guides
  rbox(saddle, castLight, 0, tcy, deck - tableH - 55, 560, T.W + 140, 110);
  for (const s of [-1, 1]) box(saddle, steel, 0, tcy + s * (T.W / 2 - 25), deck - tableH - 3, 540, 30, 6);
  rbox(table, ground, tcx, tcy, tableZ, T.L, T.W, tableH);
  for (let i = 0; i < T.slots; i++) {
    const y = tcy + (i - (T.slots - 1) / 2) * T.pitch;
    box(table, slot, tcx, y, deck - 9, T.L + 0.6, T.slotW, 18.4);
    box(table, slot, tcx, y, deck - 24, T.L + 0.6, T.slotW * 1.7, 12);
  }
  for (const s of [-1, 1]) cyl(table, black, tcx + s * (T.L / 2 + 12), tcy, tableZ, 22, 24, 'x', 20); // way-wiper end caps

  // ---- column and the head on its Z ways; bellows above and below the head
  const colTop = top - 70, colBase = standTop + 140, colH = colTop - colBase;
  // the casting ends at the enclosure roof; the Z way cover runs on to the top (renders)
  const castTop = Math.min(colTop, floor + ENC.top), castH = castTop - colBase;
  rbox(base, cast, 0, colY + 230, colBase + castH / 2, 420, 460, castH);
  for (const s of [-1, 1]) box(base, steel, s * 140, colY + 4, (colBase + castTop) / 2, 46, 10, castH - 60);
  rbox(base, black, ENC.strip.x, colY + 40, (castTop + top) / 2, ENC.strip.w, 60, top - castTop); // the narrow dark strip above the roof (render)
  const bellowUp = new THREE.Group(), bellowDown = new THREE.Group();
  base.add(bellowUp, bellowDown);
  bellowUp.userData.solo = bellowDown.userData.solo = true;
  for (const g of [bellowUp, bellowDown]) for (let i = 0; i < 12; i++) {
    const f = new THREE.Mesh(new THREE.BoxGeometry(330, 20, 12), bellows);
    f.castShadow = f.receiveShadow = true;
    g.add(f);
  }
  const hz0 = 120, hz1 = 560;
  rbox(head, cast, 0, colY - 40, (hz0 + hz1) / 2, 360, 90, hz1 - hz0 + 20); // Z saddle
  rbox(head, castLight, 0, (-150 + colY - 80) / 2, (hz0 + hz1) / 2, 300, colY + 70, hz1 - hz0); // head casting
  rbox(head, white, 0, colY - 200, hz1 + 140, 230, 230, 280); // spindle motor (white cover in Tormach's renders)
  rbox(head, sheetLight, 0, -40, hz1 + 50, 250, 200, 100); // poly-V belt cover
  box(head, lime, 0, -152, hz1 - 60, 220, 3, 36); // the lime trim band
  cyl(head, black, 0, 0, hz0 / 2 + 10, 70, hz0 - 20, 'z', 40); // spindle cartridge
  cyl(head, steel, 0, 0, 14, 46, 28, 'z', 40); // BT30 nose
  for (const s of [-1, 1]) box(head, steel, s * 22, 0, -1, 10, 12, 8); // drive keys
  // BT30 holder: flange 46 mm diameter, 15 mm thick (illustrative)
  const holder = new THREE.Group();
  head.add(holder);
  cyl(holder, holderMat, 0, 0, -7.5, 23, 15, 'z', 32);
  const body = new THREE.CylinderGeometry(16, 12, 44, 28);
  body.rotateX(Math.PI / 2);
  addMesh(holder, body, holderMat, 0, 0, -15 - 22);
  const toolGroup = new THREE.Group();
  holder.add(toolGroup);
  const toolTop = -15 - 44;
  function setTool(tool) {
    toolGroup.clear();
    const dia = tool && tool.dia > 0 ? Math.min(40, tool.dia) : 9.525;
    const len = Math.max(25, Math.min(75, dia * 3.5));
    cyl(toolGroup, steel, 0, 0, toolTop - len * 0.3, dia / 2, len * 0.6, 'z', 18);
    const flute = new THREE.CylinderGeometry(dia / 2 * 0.98, dia / 2 * 0.98, len * 0.45, 18);
    flute.rotateX(Math.PI / 2);
    addMesh(toolGroup, flute, holderMat, 0, 0, toolTop - len * 0.6 - len * 0.22);
  }
  setTool(null);

  // ---- ATC: bracket on the Z column (left), slide, 12-pocket tray; trayIn moves it under the spindle
  const R = 150, trayOut = -(R + 330), trayInX = -R; // the pocket at the tray's +x edge sits under the spindle when in
  let trayState = { trayIn: false, pocket: 1 };
  if (d.changer) {
    base.add(changer);
    const z = 60; // tray height when out: just above the nose at the tool change position (Z0)
    const bt = floor + ENC.top - 40; // the bracket stays inside the enclosure
    rbox(changer, sheet, -330, colY + 40, (bt + z + 80) / 2, 120, 140, bt - z - 80); // bracket on the column's left
    rbox(changer, white, (trayOut - 60) / 2 - 120, colY - 40, z + 90, 460, 120, 120); // slide and air cylinder housing
    changer.add(tray);
    tray.position.set(trayOut, -20, z);
    tray.userData.z = z;
    cyl(tray, sheet, 0, 0, 20, R + 25, 16, 'z', 48);
    const dome = new THREE.SphereGeometry(R + 20, 36, 8, 0, Math.PI * 2, 0, Math.PI / 2.8);
    dome.rotateX(Math.PI / 2);
    addMesh(tray, dome, sheetLight, 0, 0, 26);
    for (let i = 0; i < d.pockets; i++) {
      const a = (i / d.pockets) * Math.PI * 2;
      const px = R * Math.cos(a), py = R * Math.sin(a);
      box(tray, black, px, py, 0, 50, 36, 18).rotation.z = a;
      cyl(tray, holderMat, px, py, -18, 23, 12, 'z', 20);
      const b = new THREE.CylinderGeometry(15, 10, 44, 14);
      b.rotateX(Math.PI / 2);
      addMesh(tray, b, holderMat, px, py, -46);
    }
  }
  /** state: { trayIn: bool, pocket: 1..12 } (the sim's sim.atc.* HAL pins) */
  function setToolChanger(state = {}) {
    if (!d.changer) return;
    trayState = { ...trayState, ...state };
    tray.position.x = trayState.trayIn ? trayInX : trayOut;
    tray.position.z = trayState.trayIn ? (head.position.z + 18) : tray.userData.z;
    const p = Math.max(1, Math.min(d.pockets, +trayState.pocket || 1));
    tray.rotation.z = -((p - 1) / d.pockets) * Math.PI * 2; // pocket p at the tray's +x side (the spindle)
  }

  // ---- 4th axis (A along X) on the left of the table: body, platter (rotates), tailstock
  let aDeg = 0;
  const ro = d.rotary ? ROTARY[d.rotary] : null;
  if (ro) {
    table.add(rotary);
    const rx = tcx - T.L / 2 + 70;
    rotary.position.set(rx, tcy, deck);
    rbox(rotary, blue, 40, 0, ro.height / 2, 110, ro.dia + 40, ro.height);
    rbox(rotary, black, 40 - 85, 0, ro.centre, 60, 110, 110); // motor
    rotary.add(platter);
    platter.position.set(110, 0, ro.centre);
    cyl(platter, steel, 0, 0, 0, ro.dia / 2, 22, 'x', 40);
    for (let i = 0; i < 3; i++) { // chuck jaws, so the rotation shows
      const a = (i / 3) * Math.PI * 2;
      box(platter, black, 18, Math.cos(a) * ro.dia * 0.25, Math.sin(a) * ro.dia * 0.25, 16, 18, 18);
    }
    rbox(rotary, blue, 110 + ro.len, 0, ro.centre / 2 + 20, 60, 90, ro.centre + 40); // tailstock
    cyl(rotary, steel, 110 + ro.len - 40, 0, ro.centre, 12, 40, 'x', 16);
  }
  /** axes: { A: degrees } */
  function setAxes(axes = {}) {
    if (axes.A === undefined) return;
    aDeg = +axes.A || 0;
    platter.rotation.x = aDeg * Math.PI / 180;
  }

  // ---- enclosure (slate sheet metal, as Tormach's renders): body from ENC.bottom to ENC.top with a
  // chamfered underside down to the stand; side walls and roof ghosted, the front a framed window
  const yMid = (front + back) / 2, D = back - front;
  const eb = floor + ENC.bottom, et = floor + ENC.top, wlo = floor + ENC.windowLo, whi = floor + ENC.windowHi;
  const ex = ENC.cx, [wx0, wx1] = ENC.windowX, ww = wx1 - wx0, wcx = (wx0 + wx1) / 2;
  for (const s of [-1, 1]) {
    const edge = ex + s * xin, sx = s * ENC.standW / 2, run = Math.abs(edge - sx);
    rbox(enclosure, sheetLight, edge - s * 20, yMid, (eb + wlo) / 2, 40, D, wlo - eb); // lower side walls
    const up = new THREE.Mesh(new THREE.BoxGeometry(12, D - 40, et - wlo), ghost);
    up.position.set(edge - s * 20, yMid, (wlo + et) / 2);
    enclosure.add(up);
    const ch = box(enclosure, sheetLight, (edge + sx) / 2, yMid, eb - (ENC.bottom - ENC.chamfer) / 2, Math.hypot(run, ENC.bottom - ENC.chamfer), D, 16);
    ch.rotation.y = -s * Math.atan2(ENC.bottom - ENC.chamfer, run); // the chamfer under the body, body edge to stand
    const inner = s < 0 ? wx0 : wx1, fw = Math.abs(edge - inner); // front panels either side of the window
    rbox(enclosure, sheetLight, (edge + inner) / 2, front + 10, (eb + et) / 2, fw, 20, et - eb);
  }
  rbox(enclosure, sheetLight, wcx, front + 10, (eb + wlo) / 2, ww, 20, wlo - eb); // below the window
  rbox(enclosure, sheetLight, 0, front + 10, floor + (ENC.chamfer + ENC.bottom) / 2, ENC.standW, 20, ENC.bottom - ENC.chamfer); // front skirt between the chamfers
  rbox(enclosure, sheetLight, wcx, front + 10, (whi + et) / 2, ww, 20, et - whi); // above it
  const win = new THREE.Mesh(new THREE.PlaneGeometry(ww, whi - wlo), glass);
  win.rotation.x = Math.PI / 2;
  win.position.set(wcx, front + 4, (wlo + whi) / 2);
  enclosure.add(win);
  box(enclosure, lime, (ex - xin + wx0) / 2, front - 2, (eb + et) / 2 + 60, 60, 4, 520); // the lime "1100MX" mark, as a bar
  rbox(enclosure, sheetLight, ex, back - 20, (eb + et) / 2, 2 * xin, 40, et - eb); // back wall
  const roof = new THREE.Mesh(new THREE.BoxGeometry(2 * xin, D, 8), ghost);
  roof.position.set(ex, yMid, et);
  enclosure.add(roof);
  for (const vx of ENC.vents) box(enclosure, black, vx, yMid + 120, et + 38, ENC.ventW, 200, 76); // roof vents
  // the PathPilot console in front of the body's right side, at window height, keyboard shelf below
  const arm = new THREE.Group();
  enclosure.add(arm);
  arm.position.set(0, front, floor);
  const mid = r => (r[0] + r[1]) / 2, len = r => r[1] - r[0];
  rbox(arm, sheetLight, mid(CON.panel.x), -45, mid(CON.panel.z), len(CON.panel.x), 60, len(CON.panel.z));
  rbox(arm, sheetLight, mid(CON.box.x), -110, mid(CON.box.z), len(CON.box.x), 190, len(CON.box.z));
  rbox(arm, sheetLight, mid(CON.shelf.x), -170, CON.shelf.z, len(CON.shelf.x), 300, 16); // keyboard shelf
  const scr = new THREE.Mesh(new THREE.PlaneGeometry(len(CON.screen.x), len(CON.screen.z)), mat(0x0d2236, 0.1, 0.4));
  scr.rotation.x = Math.PI / 2;
  scr.position.set(mid(CON.screen.x), -76, mid(CON.screen.z));
  arm.add(scr);
  box(arm, black, CON.post.x, -30, mid(CON.post.z), 60, 50, len(CON.post.z)); // the arm's post

  for (const g of [base, saddle, table, head, enclosure, arm, ...(d.changer ? [changer, tray] : []), ...(ro ? [rotary, platter] : [])]) batch(g);

  // ---- motion
  let tip = [NaN, NaN, NaN];
  function fold(g, a, b) {
    g.children.forEach((f, i) => {
      const k = (i + 0.5) / g.children.length;
      f.position.set(0, colY - 14, a + (b - a) * k);
      f.scale.z = Math.max(0.2, (b - a) / g.children.length / 12);
      f.visible = b - a > 20;
    });
  }
  function setTip(pt) {
    const [x, y, z] = pt.map(Number);
    if (x === tip[0] && y === tip[1] && z === tip[2]) return;
    tip = [x, y, z];
    saddle.position.y = -y;
    table.position.x = -x;
    head.position.z = z;
    fold(bellowDown, colBase + 40, z + hz0 - 10);
    fold(bellowUp, z + hz1 + 10, Math.min(colTop, floor + ENC.top) - 30); // the upper bellows end at the roof
    if (trayState.trayIn) setToolChanger({});
  }
  setTip([-tr.X / 2, -tr.Y / 2, -tr.Z * 0.4]);
  setToolChanger({});
  return {
    root, dims: d, setTip, setTool, setAxes, setToolChanger,
    workOffset: () => [-tip[0], -tip[1], 0],
    toolWorld: () => [0, 0, tip[2]],
    parts: { base, saddle, table, head, changer: d.changer ? changer : null, tray: d.changer ? tray : null,
      rotary: ro ? rotary : null, platter: ro ? platter : null, enclosure },
    state: () => ({ tip: tip.slice(), A: aDeg, ...trayState }),
  };
}
