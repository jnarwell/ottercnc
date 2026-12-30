// The Carbide 3D Nomad 3 as a three.js model: an enclosed desktop mill. The brushed steel base box
// with the power button and the two deck slots the table's carriage runs in; the table (moves in Y)
// with the 8 x 8 in MDF wasteboard and its five countersunk screws; two aluminium uprights joined by
// a top bar, carrying the X axis (rod, lead screw, rod, a steel plate behind them, the X stepper inside
// the right upright) and the X drag chain on top; the X carriage (moves in X) with the Z plate, its
// HG15 rails, the Z screw and the Z stepper; the Z slide (moves in Z) with the spindle housing, the
// belt, and the spindle motor beside it; the spindle nose, ER-11 nut and collet; the BitSetter pin
// and the door interlock; the laminated bamboo side panels with their windows, bottom notch and
// cable slot; the bent clear acrylic door with its labels; the white backlit back panel and the
// LED light bar. A picture of the machine, not its collision model.
//
// Carbide 3D publishes no Nomad CAD (docs/machines/nomad-3/SOURCES.md), so this is built from the
// vendor's numbers: cutting area 8 x 8 x 3 in, footprint 17.5 x 19 x 17 in (shop page); wasteboard
// 8 x 8 x 1/2 in with five countersunk holes, the middle one "just right of center" (Getting Started
// Guide); table plate 203.2 mm square, hole square 177.8 mm (Carbide's Nomad table drawing, 2015). The
// other sizes are read off the guide's photos against a part of known size in the same photo; each
// is listed with its photo, reference and pixel size in SOURCES.md, "Photo estimates".
//
// Frames (mm): machine home is 0 on every axis at back-right-top, travel negative, Z up. The spindle
// moves in X and Z; the table moves in Y ("The table is your Y-Axis and it moves forward and
// backward", Getting Started Guide), so the spindle's axis stays at world y = 0 and the table
// carries the machine frame: workOffset() = (0, -Y, 0). At home the table is at the front and the
// spindle over its back-right corner (Guide, Step 3).
import * as THREE from '../../vendor/three.module.js';
import { mat, addMesh, box, cyl, batch, canvasTex } from '../machine3d.js';

export const id = 'nomad-3';

const IN = 25.4;
const SPEC = {
  travel: [8 * IN, 8 * IN, 3 * IN],          // cutting area 8 x 8 x 3 in
  foot: [17.5 * IN, 19 * IN, 17 * IN],       // footprint X, Y, Z
  table: 203.2, holeSquare: 177.8,           // the 2015 table drawing (12.70 + 177.80 + 12.70)
  waste: [8 * IN, 8 * IN, 0.5 * IN],         // MDF wasteboard
  rod: 20,                                   // X rods: '20mm linear bearings' (883 Pro page; unchanged on the Nomad 3)
  nema17: 42.3,                              // X and Z steppers: 'Motors are NEMA 17' (staff, topic 6424)
  nutAF: 17,                                 // ER-11 nut: the '17mm Collet Wrench' in the accessory kit (Guide p.8)
  noseAF: 13,                                // spindle shaft flats: the '13mm Shaft Wrench' (Guide p.8)
  shcsHead: [10, 6],                         // M6 socket head: 10 mm across, 6 mm tall (ISO 4762)
};
// Read off the guide's photos (SOURCES.md, "Photo estimates"). Heights above the feet, y from the
// front of the enclosure, x from the machine's centre line.
const PANEL = {
  t: 15,                                     // bamboo panel thickness (i-001-000, measured)
  edge: 346, chamfer: 85,                    // front edge height, then a 45 degree chamfer 85 mm deep (i-006-009)
  win: { y0: 86, y1: 254, z0: 130, z1: 352, r: 12, cut: 19 },        // window opening (i-006-009)
  notch: { y0: 147, y1: 333, t0: 162, t1: 313, h: 21 },              // bottom notch, sloped sides (i-006-009)
  slot: { y0: 386, y1: 426, z0: 201, z1: 340, r: 6 },                // cable slot, right panel only (i-006-009); 40 wide, 8.3 % of the panel's depth on i-006-009 (critic round 8 item 11; it was 28 from i-011-044)
  screws: [[461, 412], [334, 347], [334, 75], [444, 40], [44, 39]],  // button heads on the right panel (i-006-009)
};
const DECK = 67, TABLE_TOP = 90, TABLE_T = 8.5;                     // box top (i-001-000), table top (old estimate), table plate (i-013-049)
// uprights, 262 tall from the deck (i-007-035). 2026-12-29 (critic round 6 item 1): each stands against its
// bamboo panel at the deck (i-001-000, i-013-049); they were 16 thick at centres 178, which left a 21 mm strip of
// deck. The cover (i-001-000, native px, rows 560 to 640): front faces 560 to 592 and 1360 to 1390 (30 to 32 px),
// outer edges 832 px apart against the panels' 414.5: 2.0 px/mm (the upper rod's 20 mm reads 38 to 40 px, 1.95,
// independently). So the posts were the right thickness and too close together: 16 thick, outer faces on the
// panels' inside faces, inner faces 191.25 either side (the cover's 768 px is 383 mm).
const UP_W = 16, UP_OUT = 17.5 * 25.4 / 2 - 15;
// Height (2026-12-29 rescale, critic round 6): 289 from the deck. Cover (i-001-000, native px) 585 px at the posts'
// 2.007 px/mm = 291.5; i-007-035 327 px at 0.876 mm/px (its posts' outer edges 473 px over the panels' 414.5) = 286.
// It was 262 from i-007-035 at 0.80 mm/px, a scale set nearer the front (the 517 px panel span, the table edge).
const UP = { x: UP_OUT - UP_W / 2, w: UP_W, h: 289, y0: 55, y1: 125 };
const AX = { y: 72, rods: [0.455, 0.83], screw: 0.645, screwD: 8 };   // X rods and screw as fractions of the upright height (rescale: i-001-000 native px, rod centres at rows 670 and 450, screw 560, between the deck at 935 and the post top at 350; were 0.47 and 0.82)
const SPINDLE_FROM_FRONT = 260;                                      // the spindle's axis behind the front (old estimate from the shop photo)
const STICK = 30;                                                    // drawn tool stick-out below the nut (i-016-056, against the 1/8 in shank)

/** Frame dimensions for this travel (mm). The bed (wasteboard top) is 10 mm above the bottom of Z
 *  travel, where the simulator puts it when the maker publishes no table height (simmachine/layout.py). */
export function dims(travel = {}, info = {}) {
  const tx = +travel.X || SPEC.travel[0], ty = +travel.Y || SPEC.travel[1], tz = +travel.Z || SPEC.travel[2];
  const [width, depth, height] = SPEC.foot;
  const deck = -tz + 10;                                   // wasteboard top
  const floor = deck - SPEC.waste[2] - TABLE_TOP;          // the table top is the wasteboard's underside
  const top = floor + height;
  const cx = -tx / 2, front = -SPINDLE_FROM_FRONT, back = front + depth;
  return {
    kind: 'router', model: 'Nomad 3', id, travel: { X: tx, Y: ty, Z: tz },
    width, depth, height, front, back, deck, floor, top, cx, cy: front + depth / 2,
    deckPlate: floor + DECK, tableTop: floor + TABLE_TOP,
    moving: 'table-y',
    movingTable: 'Y', // the axis that moves the table, not the tool (same key as the 3018; the jog pad reads it)
    frame: { c: [cx, front + depth / 2 - 20, (floor + top) / 2 - 20], r: 0.5 * Math.hypot(width, depth, height) },
    span: Math.max(width, depth, height),
  };
}

const named = (m, n) => { m.name = n; return m; };
const on = (m, n) => { m.userData.on = n; return m; };   // the part it is fastened to (assembly check)

/** a shape in (u, v) extruded `depth` along +w, then turned so (u, v, w) -> world (w, u, v): u is y, v is z */
function sideways(shape, depth) {
  const g = new THREE.ExtrudeGeometry(shape, { depth, bevelEnabled: false, curveSegments: 6 });
  g.applyMatrix4(new THREE.Matrix4().set(0, 0, 1, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1));   // cyclic: normals stay outward
  return g;
}

function roundRect(path, y0, z0, y1, z1, r, cut = 0) {
  // a rounded rectangle; `cut` chamfers the front-top corner (y0, z1) as the windows are cut
  path.moveTo(y0 + r, z0); path.lineTo(y1 - r, z0); path.quadraticCurveTo(y1, z0, y1, z0 + r);
  path.lineTo(y1, z1 - r); path.quadraticCurveTo(y1, z1, y1 - r, z1);
  if (cut) { path.lineTo(y0 + cut, z1); path.lineTo(y0, z1 - cut); }
  else { path.lineTo(y0 + r, z1); path.quadraticCurveTo(y0, z1, y0, z1 - r); }
  path.lineTo(y0, z0 + r); path.quadraticCurveTo(y0, z0, y0 + r, z0);
  return path;
}

function panelShape(right, L, H) {
  // side panel outline in (y from the front, z above the feet): front edge, 45 degree chamfer, flat
  // top, back edge, and the bottom with its notch between the two feet; window and cable slot cut through
  const s = new THREE.Shape(), n = PANEL.notch, w = PANEL.win, c = PANEL.slot;
  s.moveTo(0, 0); s.lineTo(n.y0, 0); s.lineTo(n.t0, n.h); s.lineTo(n.t1, n.h); s.lineTo(n.y1, 0);
  s.lineTo(L, 0); s.lineTo(L, H); s.lineTo(PANEL.chamfer, H); s.lineTo(0, PANEL.edge); s.lineTo(0, 0);
  s.holes.push(roundRect(new THREE.Path(), w.y0, w.z0, w.y1, w.z1, w.r, w.cut));
  if (right) s.holes.push(roundRect(new THREE.Path(), c.y0, c.z0, c.y1, c.z1, c.r));
  return s;
}

/** a fixed pseudo-random sequence in [0, 1), so every build paints the same texture */
function rng(seed) {
  let a = seed >>> 0;
  return () => { a = (a * 1664525 + 1013904223) >>> 0; return a / 4294967296; };
}

function bambooTextures() {
  // laminated bamboo: strips running front to back on the faces, 3 to 9 mm wide, close in tone, with a
  // fine grain along them (i-006-009, i-011-044); darker laminations on the cut edges (i-001-000).
  // Painted, not photographs; the mean tone is the photos' (i-006-009 panel face: hue 33, saturation 62%).
  const face = canvasTex(256, 1024), fg = face.g, r = rng(17);
  const tones = ['#a8763c', '#a27139', '#ad7b41', '#9f6e36', '#a7783f', '#b08046'];
  for (let v = 0; v < 1024;) {                            // 1024 px over 360 mm: about 2.8 px per mm
    const h = 8 + Math.floor(r() * 18);
    fg.fillStyle = tones[Math.floor(r() * tones.length)]; fg.fillRect(0, v, 256, h);
    fg.fillStyle = 'rgba(92, 60, 26, 0.35)'; fg.fillRect(0, v, 256, 1);
    v += h;
  }
  for (let k = 0; k < 700; k++) {                         // grain: short faint streaks along the strips
    fg.fillStyle = r() < 0.5 ? 'rgba(255, 236, 200, 0.10)' : 'rgba(90, 58, 24, 0.10)';
    fg.fillRect(Math.floor(r() * 256), Math.floor(r() * 1024), 20 + Math.floor(r() * 80), 1);
  }
  const edge = canvasTex(64, 64), eg = edge.g;
  // the cut edges are close to the face tone with irregular plies (i-001-000; critic round 4 item 30)
  eg.fillStyle = '#a97c45'; eg.fillRect(0, 0, 64, 64);
  for (const [v, h, c] of [[4, 2, '#8d6434'], [13, 1, '#b8894f'], [21, 3, '#946a38'], [33, 1, '#8a6131'], [40, 2, '#b48650'], [51, 2, '#8f6636'], [59, 1, '#9c713c']]) { eg.fillStyle = c; eg.fillRect(0, v, 64, h); }
  for (const t of [face.tx, edge.tx]) t.wrapS = t.wrapT = THREE.RepeatWrapping;
  face.tx.repeat.set(1 / 300, 1 / 360);      // UVs are in mm: 360 mm of strips per tile
  edge.tx.repeat.set(1 / 300, 1 / PANEL.t);   // across the thickness: five laminations
  return [
    // round 9 sweep: tinted toward the photo (i-013-049 inner face G/R 0.84, B/R 0.64, 0.73 of the deck; ours read 0.80, 0.57, 0.78)
    new THREE.MeshStandardMaterial({ color: 0xe6efff, map: face.tx, metalness: 0, roughness: 0.62 }),
    new THREE.MeshStandardMaterial({ color: 0xffffff, map: edge.tx, metalness: 0, roughness: 0.7 }),
  ];
}

function mdfMat() {
  // MDF (round 9 item 26; i-013-049): grey-brown, G/R 0.87 and B/R 0.67 and 0.76 of the deck there (ours rendered 0.83, 0.63
  // and 0.91 before this), finely speckled
  const t = canvasTex(128, 128), g = t.g, r = rng(23);
  g.fillStyle = '#f2f2f2'; g.fillRect(0, 0, 128, 128);
  for (let k = 0; k < 2600; k++) { const v = 200 + Math.floor(r() * 55); g.fillStyle = `rgb(${v},${v},${v})`; g.fillRect(Math.floor(r() * 128), Math.floor(r() * 128), 1, 1); }
  t.tx.wrapS = t.tx.wrapT = THREE.RepeatWrapping; t.tx.repeat.set(4, 4);
  return new THREE.MeshStandardMaterial({ color: 0x7e6542, map: t.tx, metalness: 0.02, roughness: 0.9 });
}

function brushedSteel() {
  // brushed stainless: fine streaks along the box's width (i-013-049 deck top, i-005-006 front)
  const t = canvasTex(64, 512), g = t.g, r = rng(5);
  g.fillStyle = '#c9c7c2'; g.fillRect(0, 0, 64, 512);
  for (let v = 0; v < 512; v++) { const k = Math.floor(r() * 36) - 18; g.fillStyle = `rgba(${k > 0 ? '255,255,255' : '60,60,60'}, ${Math.abs(k) / 120})`; g.fillRect(0, v, 64, 1); }
  t.tx.wrapS = t.tx.wrapT = THREE.RepeatWrapping;
  return new THREE.MeshStandardMaterial({ color: 0xffffff, map: t.tx, metalness: 0.35, roughness: 0.38 });
}

/** a decal on a canvas: draw(g, w, h) paints it; returns a plane `sx` by `sz` mm, facing -y, text along +x */
function decal(parent, w, h, sx, sz, draw, opacity = 1, unlit = false) {
  const t = canvasTex(w, h);
  draw(t.g, w, h);
  const m = new THREE.Mesh(new THREE.PlaneGeometry(sx, sz), unlit
    ? new THREE.MeshBasicMaterial({ map: t.tx, transparent: true, opacity, depthWrite: false, toneMapped: false })
    : new THREE.MeshStandardMaterial({ map: t.tx, transparent: true, opacity, metalness: 0.05, roughness: 0.5, depthWrite: false }));
  m.rotation.x = Math.PI / 2;
  parent.add(m);
  return m;
}

function doorGeometry(width, front, floor, top, deckZ) {
  // the door: one clear acrylic sheet, 3 mm, bent twice: up the front from the box, along the chamfer, and
  // back along the top to the hinge, where the metal roof starts (i-001-000, i-006-010, i-007-034; guide
  // p.4, p.5 "door hinge"). 2026-12-29 (critic round 5 items 1, 9): the roof's front edge sits behind the
  // acrylic's top edge with a clear strip between (cover, i-006-010); the strip is drawn 60 long, an
  // estimate (the photos show it but give no depth). The sheet's centre line 8 inside the panel outline
  // (it was 4.5: the bamboo stands proud of the acrylic along the front and slope, cover; estimate). Bends
  // of 15 mm radius (estimated).
  const T = 3, r = 15, inset = 8, TOPL = 60;
  const zc = PANEL.edge - inset * Math.SQRT2 + inset;     // where the inset front line meets the inset chamfer
  const topZ = SPEC.foot[2] - inset;
  const peakY = topZ - (PANEL.edge - inset * Math.SQRT2);
  const pts = [[inset, deckZ], [inset, zc], [peakY, topZ], [peakY + TOPL, topZ]];
  // fillet the two bends
  const line = [new THREE.Vector2(...pts[0])];
  for (let i = 1; i < pts.length - 1; i++) {
    const p = new THREE.Vector2(...pts[i]), a = new THREE.Vector2(...pts[i - 1]).sub(p).normalize(), b = new THREE.Vector2(...pts[i + 1]).sub(p).normalize();
    const ang = Math.acos(THREE.MathUtils.clamp(a.dot(b), -1, 1)), tl = r / Math.tan(ang / 2);
    const p0 = p.clone().addScaledVector(a, tl), p1 = p.clone().addScaledVector(b, tl);
    const bis = a.clone().add(b).normalize(), ctr = p.clone().addScaledVector(bis, r / Math.sin(ang / 2));
    const s0 = Math.atan2(p0.y - ctr.y, p0.x - ctr.x), s1 = Math.atan2(p1.y - ctr.y, p1.x - ctr.x);
    let d = s1 - s0; if (d > Math.PI) d -= 2 * Math.PI; if (d < -Math.PI) d += 2 * Math.PI;
    for (let k = 0; k <= 8; k++) line.push(new THREE.Vector2(ctr.x + r * Math.cos(s0 + d * k / 8), ctr.y + r * Math.sin(s0 + d * k / 8)));
  }
  line.push(new THREE.Vector2(...pts[pts.length - 1]));
  const nrm = line.map((p, i) => {
    const q0 = line[Math.max(0, i - 1)], q1 = line[Math.min(line.length - 1, i + 1)];
    const t = q1.clone().sub(q0).normalize();
    return new THREE.Vector2(t.y, -t.x);                  // to the right of the direction of travel: outward
  });
  const s = new THREE.Shape();
  line.forEach((p, i) => { const q = p.clone().addScaledVector(nrm[i], T / 2); i ? s.lineTo(q.x, q.y) : s.moveTo(q.x, q.y); });
  for (let i = line.length - 1; i >= 0; i--) { const q = line[i].clone().addScaledVector(nrm[i], -T / 2); s.lineTo(q.x, q.y); }
  const g = sideways(s, width);
  g.translate(-width / 2, front, floor);
  // the outer surface at the middle of each bend, (y from the front, z above the feet)
  const bends = [5, 14].map(i => [line[i].x + nrm[i].x * T / 2, line[i].y + nrm[i].y * T / 2]);   // line: start, 9 points for each bend, end
  return { g, bends, hinge: pts[3], inset, T };
}

export function build(travel = {}, info = {}) {
  const d = dims(travel, info);
  const { cx, front, back, width, deck, floor, top, deckPlate, tableTop } = d;
  const tr = d.travel;
  const root = new THREE.Group(), base = new THREE.Group(), table = new THREE.Group(), carriage = new THREE.Group(),
    slide = new THREE.Group(), spindle = new THREE.Group(), enclosure = new THREE.Group(), chain = new THREE.Group();
  root.name = 'Carbide 3D Nomad 3';
  base.name = 'Base, deck, uprights and X axis';
  table.name = 'Table and wasteboard (moves in Y)';
  carriage.name = 'X carriage (moves in X)';
  slide.name = 'Z slide (moves in Z)';
  spindle.name = '130 W spindle';
  enclosure.name = 'Enclosure';
  chain.name = 'X drag chain (follows the carriage)';
  root.add(base, table, carriage, enclosure, chain);
  carriage.add(slide);
  slide.add(spindle);

  // colours from the guide's photos (SOURCES.md, "Every visible part"). Machined aluminium (2026-12-29, critic
  // round 5 item 22): medians of the uprights, slide plate and spindle block are about 80 on the cover (in the
  // light bar's shade) and 165 to 205 on guide p.7 photo 3; drawn at the middle. Critic round 8 items 20, 21: the scene's
  // blue fill light and environment shift metal blue (the X back plate at 0x7d8186 rendered 110,118,127 against p.6's
  // 133,134,136), so the metals are set warmer by that shift to render neutral; socket screws darker steel. The lights
  // are shared by every machine and are not changed here. This correction compensates for those lights: undo it if
  // they ever change.
  const alu = mat(0x8a8582, 0.7, 0.36),   /* round 9: Z plate 0.66 and back plate 0.68 of the deck on i-016-056, ours 0.74 and 0.75 */ stainless = brushedSteel(),
    // round 9 follow-up: the polished steel inside the enclosure reads warm against the cool deck in every photo (i-016-056
    // rod 1:0.92:0.84 of the deck's hue, i-013-049 pin 1:0.92:0.79); ours read blue from the sky reflection (1:1.08:1.18).
    // Less metal, a warm base. Outside (back screws, port strip, hinge) the daylight photo is cool: outSteel
    steel = mat(0xb3a895, 0.55, 0.32), outSteel = mat(0xd8dad6, 0.85, 0.22),
    plate = mat(0x8a8784, 0.7, 0.4), screwMat = mat(0x85837f, 0.85, 0.32), motorMat = mat(0x131417, 0.15, 0.6),   /* round 9: the can's band 0.17 of the deck on the cover, ours 0.26 */
    black = mat(0x060606, 0, 0.9),   /* round 9 sweep: the bumper and nut 0.08 to 0.10 of the deck on i-016-056; ours rendered 0.17 at 0x0e0f10 */ mdf = mdfMat(), /* rendered about 192,173,147 against 191,167,128 on i-013-049 (critic round 5 item 23; it was 0xa08462, rendered pale) */ slot = mat(0x0c0d0f, 0.1, 0.8),
    blue = mat(0x0a3cff, 0.2, 0.35), green = mat(0x45622f, 0.1, 0.55), seal = mat(0xb5523a, 0.1, 0.5),
    spindleGrey = mat(0x958e84, 0.45, 0.58),   /* round 9 item 25: warm matte silver (cover: R > G > B against a blue-grey deck; ours read blue-grey) */ rail = mat(0xaaa8a5, 0.85, 0.25),
    pale = mat(0xe4e6e6, 0.05, 0.55), blockMat = mat(0xa4a29e, 0.7, 0.34), roofMat = mat(0xbfc2c4, 0.55, 0.4);
  // the deck's ExtrudeGeometry has its UVs in mm: its own copy of the brushed texture, scaled so the grain shows
  const leadMat = mat(0x6d6b67, 0.85, 0.42);   // lead screws' thread crests (critic round 8 item 21; i-016-056)
  // round 9 sweep: the cores darker than the crests, so the thread reads bright on dark as in i-016-056 (the screw's mean 0.38
  // of the deck there, the cover 0.32; ours was 0.46 with one colour for both)
  const leadCore = mat(0x403e3b, 0.85, 0.45);
  // round 9 sweep: polished rods 0.60 of the deck on i-016-056 (cover 0.73); ours rendered 0.93 with the bright steel
  const rodMat = mat(0xa09686, 0.55, 0.28);
  // pulleys and hubs: the warmest metal on the head (i-001-000 hub 1:0.85:0.60 of the deck's hue)
  const pulleyMat = mat(0xc4baa5, 0.45, 0.34);
  const deckSteel = brushedSteel();
  deckSteel.map.repeat.set(1 / 200, 1 / 200);
  blue.emissive = new THREE.Color(0x1a40ff);   // saturated (item 23; was 0x0b2a9e)
  // lit parts are unlit materials outside tone mapping, so the scene's lights cannot grey them
  const glow = new THREE.MeshBasicMaterial({ color: 0xe6e6e2, toneMapped: false });   // round 9: 1.0 to 1.23 of the deck on i-016-056 and the cover; pure white rendered 1.37
  const led = new THREE.MeshBasicMaterial({ color: 0xffffff, toneMapped: false });
  // the door's acrylic: a faint blue-grey tint, glossy; its cut edges carry light and read bright (i-001-000)
  // 2026-12-29: opacity 0.05 (was 0.2): the real door is nearly invisible but for its edges and highlights; at
  // 0.2 the black parts behind it rendered 80 to 90 against 0 to 16 in the photos
  const acrylic = new THREE.MeshStandardMaterial({ color: 0xc4d8e2, transparent: true, opacity: 0.05, roughness: 0.04, metalness: 0.2, depthWrite: false, side: THREE.DoubleSide });
  const acrylicEdge = new THREE.MeshBasicMaterial({ color: 0xeef7fb, transparent: true, opacity: 0.9, depthWrite: false, side: THREE.DoubleSide, toneMapped: false });
  const glass = new THREE.MeshStandardMaterial({ color: 0xdfe9ef, transparent: true, opacity: 0.05, roughness: 0.05, metalness: 0.1, depthWrite: false, side: THREE.DoubleSide });

  const xin = width / 2 - PANEL.t;                       // inside face of each side panel, from the centre line
  const Y = v => front + v;                              // y from the front of the enclosure
  const upTop = deckPlate + UP.h;
  const rodZ = AX.rods.map(f => deckPlate + f * UP.h), screwZ = deckPlate + AX.screw * UP.h;

  // ---------------------------------------------------------------- base box and deck (still)
  // brushed steel box between the panels, its top the deck; it stands 3 mm off the floor (i-001-000)
  // A sheet box (2 mm, an estimate) holding the Y axis. The Y axis is photographed from below with the
  // base open (guide p.7, i-007-036): two round rods about 106 apart (+-53) running from the front wall to
  // the back wall, the lead screw between them, the stepper inside on the back wall, and one carriage
  // block about 150 wide and 160 long riding both rods, its nut bracket on the block's bottom face.
  // Deck slots: 140 apart centre to centre (i-001-000, both slots at one image row, 243 px at 1.73 px/mm);
  // they run from about 174 behind the spindle line (i-001-000, scale-row fit against the deck front and
  // the uprights) to about 211 in front of it (i-007-034, table fully back; rough). Drawn as the travel of
  // the 160 mm carriage ribs plus 11 mm each end: +-193.
  const SH = 2, bx0 = cx - xin, bx1 = cx + xin, by0 = front, by1 = back - 4, bz0 = floor + 3;
  const YC = 160, slotL = tr.Y + YC + 22, slotW = 14, SLX = 70;
  // critic round 7 item 13 (i-001-000, i-013-049): a cut-out at each rear corner, behind the upright and 10 inboard
  // of it, where the right cable drops into the base (size ESTIMATE); item 14 (i-017-058): round slot ends; item 1
  // (x-030-093, guide p.29): a round hole for the BitSetter's pin
  const UPI = UP.x - UP.w / 2, CUT = { x: UPI - 10, y: UP.y1 };
  const dk = new THREE.Shape();
  dk.moveTo(bx0, by0); dk.lineTo(bx1, by0); dk.lineTo(bx1, CUT.y); dk.lineTo(cx + CUT.x, CUT.y); dk.lineTo(cx + CUT.x, by1);
  dk.lineTo(cx - CUT.x, by1); dk.lineTo(cx - CUT.x, CUT.y); dk.lineTo(bx0, CUT.y); dk.lineTo(bx0, by0);
  for (const s of [-1, 1]) {
    const h = new THREE.Path(), r = slotW / 2, sxc = cx + s * SLX, rc = 2.5, ya = -slotL / 2, yb = slotL / 2;
    h.moveTo(sxc + r, ya + rc); h.lineTo(sxc + r, yb - rc); h.absarc(sxc + r - rc, yb - rc, rc, 0, Math.PI / 2, false);
    h.lineTo(sxc - r + rc, yb); h.absarc(sxc - r + rc, yb - rc, rc, Math.PI / 2, Math.PI, false);
    h.lineTo(sxc - r, ya + rc); h.absarc(sxc - r + rc, ya + rc, rc, Math.PI, 1.5 * Math.PI, false);
    h.lineTo(sxc + r - rc, ya); h.absarc(sxc + r - rc, ya + rc, rc, 1.5 * Math.PI, 2 * Math.PI, false);
    dk.holes.push(h);
  }
  const BS = { x: 30, y: 0, r: 6, hole: 8.5 };   // x 30 (was 12): 0.32 of the deck's width right of its centre (round 9 item 15; i-001-000 0.33, i-007-036 0.30)   // a visible clearance round the pin (critic round 8 item 13; i-013-049)
  { const h = new THREE.Path(); h.absarc(BS.x, BS.y, BS.hole, 0, 2 * Math.PI, true); dk.holes.push(h); }
  // its cut walls dark (slots, BitSetter hole, rear cut-outs): the slots read black along their length (critic round 8
  // item 24); the outer edge stays bright metal, as on the cover. ExtrudeGeometry's side group holds the outer
  // contour's walls first (six vertices an edge), then the holes': split it there
  const dkGeo = new THREE.ExtrudeGeometry(dk, { depth: SH, bevelEnabled: false });
  {
    const outer = dk.extractPoints(12).shape, n0 = outer.length - (outer[0].equals(outer[outer.length - 1]) ? 1 : 0);
    const sides = dkGeo.groups.find(g => g.materialIndex === 1), cut = n0 * 6;
    dkGeo.groups = dkGeo.groups.filter(g => g !== sides);
    dkGeo.addGroup(sides.start, cut, 0); dkGeo.addGroup(sides.start + cut, sides.count - cut, 1);
  }
  named(addMesh(base, dkGeo, [deckSteel, slot], 0, 0, deckPlate - SH), 'deck');
  // critic round 7 item 7 (i-006-009): the box's sides and floor start at the panels' notch top, so the notch is open;
  // the front and back walls run down to the box's foot. The floor stops in front of the Y stepper.
  const boxLo = floor + PANEL.notch.h, yStepF = by1 - SH - 34;
  named(box(base, slot, cx, (by0 + SH + yStepF - 2) / 2, boxLo - SH / 2, 2 * xin, yStepF - 2 - by0 - SH, SH), 'base floor');   // dark: it is what shows through the slots (i-001-000: the slots read black)
  // the small dark tab near the notch's rear end (i-006-009), under the box's side; 10 long: ESTIMATE
  for (const s of [-1, 1]) on(named(box(base, black, cx + s * (xin - 3), Y(PANEL.notch.y1 - 22), boxLo - SH - 2, 6, 10, 4), 'notch tab'), 'base floor');   // 4 deep: only a sliver shows on i-006-009 (critic round 8 item 33; it hung most of the notch)
  named(box(base, stainless, cx, by0 + SH / 2, (bz0 + deckPlate - SH) / 2, 2 * xin, SH, deckPlate - bz0 - SH), 'base front');   // to the bottom edge (critic round 5 item 21: no dark line under it)
  named(box(base, stainless, cx, by1 - SH / 2, (bz0 + SH + deckPlate - SH) / 2, 2 * xin, SH, deckPlate - bz0 - 2 * SH), 'base back');
  for (const s of [-1, 1]) named(box(base, stainless, cx + s * (xin - SH / 2), (by0 + by1) / 2, (boxLo + deckPlate - SH) / 2, SH, by1 - by0 - 2 * SH, deckPlate - SH - boxLo), 'base side');
  // Y axis inside (i-007-036): rods wall to wall, the screw below them (the nut is on the carriage's bottom
  // face) at the stepper's axis, the stepper on the back wall. Rod 16 and heights are estimates.
  const yRodZ = bz0 + SH + 45, yRodR = 8, yScrewZ = bz0 + SH + 28, yScrewX = cx - 5;   // screw 5.5 higher (round 7): clear of the floor at the notch top
  for (const s of [-1, 1]) on(named(cyl(base, rodMat, cx + s * 53, (by0 + SH + by1 - SH) / 2, yRodZ, yRodR, by1 - by0 - 2 * SH, 'y', 20), 'Y rod'), 'base front');
  on(named(box(base, motorMat, yScrewX, by1 - SH - 17, yScrewZ, SPEC.nema17, 34, SPEC.nema17), 'Y stepper'), 'base back');
  named(cyl(base, steel, yScrewX, by1 - SH - 34 - 4, yScrewZ, 7, 8, 'y', 16), 'Y coupler');
  named(cyl(base, leadCore, yScrewX, (by0 + SH + by1 - SH - 42) / 2, yScrewZ, 4, by1 - SH - 42 - (by0 + SH), 'y', 12), 'Y lead screw');
  // its thread, as on X and Z (critic round 7 item 5; x-007-036), and the black bearing block at the front wall it
  // ends in (item 33; x-007-036; 24 x 16 x 24: ESTIMATE)
  for (let y = by0 + SH + 18; y < by1 - SH - 44; y += 2) named(cyl(base, leadMat, yScrewX, y, yScrewZ, 4.3, 0.8, 'y', 10), 'Y lead screw');
  // critic round 8 item 9 (x-007-036, guide p.7): the screw runs to the front plate; beside it on the plate, 23 left of
  // the screw, a small black block 19 wide and 21 deep (16 x 17.5 px at 1.18 mm/px off the rods' collars); its height
  // does not show: 12, ESTIMATE
  on(named(box(base, black, yScrewX - 23, by0 + SH + 10.5, yScrewZ, 19, 21, 12), 'Y front block'), 'base front');
  // the stepper on the rear wall (item 35: its seat at the wall is hidden by the back panel); its four screws through the wall
  for (const [sx, sz] of [[-15.5, -15.5], [-15.5, 15.5], [15.5, -15.5], [15.5, 15.5]]) on(named(cyl(base, steel, yScrewX + sx, by1 + 0.4, yScrewZ + sz, 2.8, 0.8, 'y', 12), 'Y stepper screw'), 'base back');
  // power button: steel bezel with a blue lit ring, 133 mm right of centre, 33 mm up (i-001-000, i-005-006)
  // critic round 8 item 23 (i-005-006): a raised polished bezel 1.5 proud, a wide saturated ring, a small cap (all within 2 of the fascia, as before)
  const bezelMat = mat(0xeef0f2, 0.95, 0.12);
  named(cyl(base, bezelMat, cx + 133, front - 0.75, floor + 33, 12.5, 1.5, 'y', 32), 'power button bezel');
  named(cyl(base, blue, cx + 133, front - 1.7, floor + 33, 9.5, 0.4, 'y', 32), 'power button ring');
  named(cyl(base, steel, cx + 133, front - 1.9, floor + 33, 5, 0.2, 'y', 24), 'power button cap');
  // BitSetter pin, right of the table (reached with travel beyond the 8 in cutting area)
  // critic round 7 item 1: the pin comes up through its hole in the deck (x-030-093, guide p.29) from a machined
  // aluminium housing under the deck, right of the Y carriage (x-007-036, guide p.6), screwed to the deck. Housing
  // 40 x 40 x 22 and its two screws: ESTIMATES. The pin stands 32 above the deck, 2.7 x its diameter
  // (i-001-000, i-007-035), and 12 into the housing.
  const bsTop = deckPlate - SH, bsH = 22;
  // round 9 item 14 (i-007-036 at 1.2 mm/px): the housing 50 square, the pin's bore 9.6 from its table side and 14.4 from its
  // front, dark from below; two small screws 20.4 behind the bore
  named(box(base, alu, BS.x + 15.4, BS.y + 10.6, bsTop - bsH / 2, 50, 50, bsH), 'BitSetter housing');
  on(named(cyl(base, slot, BS.x, BS.y, bsTop - bsH - 0.05, 6, 0.1, 'z', 24), 'BitSetter bore'), 'BitSetter housing');
  { const ring = named(addMesh(base, new THREE.RingGeometry(BS.r + 0.05, BS.hole, 40), slot, BS.x, BS.y, bsTop + 0.03), 'BitSetter clearance'); on(ring, 'BitSetter housing'); }   // dark round the pin (item 13)
  on(named(cyl(base, steel, BS.x, BS.y, (bsTop - 12 + deckPlate + 32) / 2, BS.r, deckPlate + 32 - (bsTop - 12), 'z', 20), 'BitSetter pin'), 'BitSetter housing');
  for (const sx of [-6, 7.2]) {
    on(named(cyl(base, steel, BS.x + sx, BS.y + 20.4, (bsTop - bsH + deckPlate - 0.5) / 2, 1.5, deckPlate - 0.5 - (bsTop - bsH), 'z', 10), 'BitSetter screw'), 'BitSetter housing');   // from below up into the deck: no heads on top (critic round 8 item 8)
    on(named(cyl(base, steel, BS.x + sx, BS.y + 20.4, bsTop - bsH - 0.4, 2.75, 0.8, 'z', 16), 'BitSetter screw head'), 'BitSetter screw');
  }
  // door interlock: green proximity sensor on the right panel, sitting on the box at the front (i-005-006)
  // 2026-12-29 (critic round 6 items 25, 26; i-005-006): screws at the rear, label ahead of them, the sensing face
  // with its round target at the front; its front 12 behind the panel's front edge (i-005-006: about 50 px at
  // the sensor's 4 px/mm, ESTIMATE)
  const IL0 = 12;
  named(box(base, green, cx + xin - 10, Y(IL0 + 15), deckPlate + 9, 20, 30, 18), 'door interlock sensor');
  for (const sz of [4.5, 13.5]) on(named(cyl(base, steel, cx + xin - 20.6, Y(IL0 + 26), deckPlate + sz, 2.2, 1.2, 'x', 10), 'interlock screw'), 'door interlock sensor');
  on(named(cyl(base, mat(0x3f6a2a, 0.05, 0.6), cx + xin - 10, Y(IL0) - 0.3, deckPlate + 9, 6.5, 0.6, 'y', 24), 'interlock target'), 'door interlock sensor');
  on(named(cyl(base, mat(0x2c4d1d, 0.05, 0.6), cx + xin - 10, Y(IL0) - 0.65, deckPlate + 9, 3.5, 0.2, 'y', 20), 'interlock target'), 'interlock target');
  const ilab = decal(base, 128, 96, 14, 12, (g, w, h) => {
    g.fillStyle = '#2e4420'; g.fillRect(0, 0, w, h);
    g.fillStyle = '#e8eadf'; for (let k = 0; k < 5; k++) g.fillRect(10, 14 + k * 16, 70 + (k % 2) * 30, 5);
  });
  ilab.rotation.set(Math.PI / 2, -Math.PI / 2, 0);        // on the face toward the machine's centre
  ilab.position.set(cx + xin - 20.1, Y(IL0 + 14), deckPlate + 9);
  ilab.name = 'interlock label';

  // uprights, the X axis and its back plate
  for (const s of [-1, 1]) named(box(base, alu, cx + s * UP.x, (UP.y0 + UP.y1) / 2, (deckPlate + upTop) / 2, UP.w, UP.y1 - UP.y0, upTop - deckPlate), 'upright');
  const inX = UP.x - UP.w / 2;                            // inner faces of the uprights
  for (const s of [-1, 1]) on(named(cyl(base, black, cx + s * (inX - 0.04), 95, deckPlate + 14, 2, 0.1, 'x', 12), 'upright foot screw hole'), 'upright');   // round 9 item 23 (i-013-049): near the foot, toward the back (position an ESTIMATE)
  // no bar joins the uprights' tops (critic round 6 item 7; i-001-000, guide p.6: the back wall shows there; the
  // 'top bar' drawn before had no source)
  // between the rods (critic round 5 item 11; i-001-000: chain and the pale back wall show above the upper rod,
  // the white panel straight below the lower one); 8 past each rod's centre, hidden behind it
  named(box(base, plate, cx, 103, (rodZ[0] + rodZ[1]) / 2, 2 * inX, 6, rodZ[1] - rodZ[0] + 16), 'X back plate');
  for (const z of rodZ) named(cyl(base, rodMat, cx, AX.y, z, SPEC.rod / 2, 2 * inX, 'x', 28), 'X rod');
  // round 9 sweep (i-001-000, i-007-035): a black mount plate 7 thick on the stepper's screw side, the body 33 long, 9 short of
  // the right post (cover: plate 1265 to 1280 px, body to 1345, the post's face at 1360, at the rods' 2.0 px/mm; it was a 48
  // body 2 from the post); motorX0 is the plate's screw-side face
  const motorX1 = cx + inX - 9, motorX0 = motorX1 - 40;
  named(cyl(base, leadCore, (cx - inX + motorX0 - 11) / 2, AX.y, screwZ, AX.screwD / 2, motorX0 - 11 - (cx - inX), 'x', 12), 'X lead screw');
  for (let x = cx - inX + 6; x < motorX0 - 15; x += 2) named(cyl(base, leadMat, x, AX.y, screwZ, AX.screwD / 2 + 0.3, 0.8, 'x', 10), 'X screw thread');   // continuous fine thread (critic round 5 item 12)
  named(cyl(base, steel, motorX0 - 7, AX.y, screwZ, 7, 8, 'x', 16), 'X coupler');   // 3 off the plate (round 9 item 11: the collar a short way from the motor)
  on(named(cyl(base, steel, motorX0 + 1.55, AX.y, screwZ, 2.5, 11.1, 'x', 12), 'X motor shaft'), 'X stepper');   // through the plate's hole into the stepper
  on(named(box(base, black, motorX0 + 3.5, (AX.y - SPEC.nema17 / 2 + 100) / 2, screwZ, 7, 100 - (AX.y - SPEC.nema17 / 2), SPEC.nema17 + 4), 'X motor plate'), 'X back plate');
  for (const [dy, dz] of [[-15.5, -15.5], [-15.5, 15.5], [15.5, -15.5], [15.5, 15.5]]) on(named(cyl(base, screwMat, motorX0 - 0.6, AX.y + dy, screwZ + dz, 2.75, 1.2, 'x', 14), 'X motor plate screw'), 'X motor plate');   // NEMA 17's 31 mm pattern (cover: two heads 32 mm apart)
  named(box(base, motorMat, (motorX0 + 7 + motorX1) / 2, AX.y, screwZ, motorX1 - motorX0 - 7, SPEC.nema17, SPEC.nema17), 'X stepper');
  // its end caps (critic round 6 item 11, i-001-000): a lighter black, 8 long, 0.4 proud of the stator
  // (ESTIMATE). No screw heads on the front: the Z plate passes 0.85 in front of the stepper at the right end of
  // X travel. The body stays 42.3 square (NEMA 17; the photo's 44 % of the rod spacing is 40, within the reading)
  for (const ex of [motorX0 + 11, motorX1 - 4]) on(named(box(base, mat(0x34363a, 0.35, 0.5), ex, AX.y, screwZ, 8, SPEC.nema17 + 0.8, SPEC.nema17 + 0.8), 'X stepper end cap'), 'X stepper');
  // the X stepper's cable (round 9 item 10; i-007-035): from its top near the post side, up behind the upper rod to the
  // chain's fixed end. Radius 2.5 and path: ESTIMATES
  { const cab = [[motorX1 - 8, AX.y + 8, screwZ + SPEC.nema17 / 2 + 2], [motorX1 - 8, 95, screwZ + SPEC.nema17 / 2 + 14], [motorX1 - 9, 95, rodZ[1]], [motorX1 - 10, 95, rodZ[1] + 7.3]]   // ends under the chain's lower run
      .map(([x, y, z]) => new THREE.Vector3(x, y, z));
    on(named(addMesh(base, new THREE.TubeGeometry(new THREE.CatmullRomCurve3(cab, false, 'centripetal'), 20, 2.5, 8), black, 0, 0, 0), 'X stepper cable'), 'X stepper'); }
  // the X chain's tray on the top rod's carrier and its fixed end at the right
  // critic round 7 items 22, 23, 37: the lower run sits directly behind the upper rod's top (its underside level
  // with the rod's top, so no gap shows; i-001-000, x-007-035), behind the bearing blocks (y 92) and just above the
  // back plate. No tray: the thin bar drawn under it had no source. Bend radius 26 (was 21), so the upper run stays
  // where it was; 345 of chain (was 320), so the loop reaches about 30 left of the can with the head centred.
  const chainY = 103, chainZ = [16, 68].map(v => rodZ[1] + v),
    chainF = cx + inX - 10, chainL = 371;   // 371 (was 345): the bend's far end 0.70 can diameters past the can, i-001-000 (round 9 item 9)   // chainF: the fixed end beside the right post (i-001-000; it follows the post, round 6)
  named(box(base, black, chainF + 5, chainY, chainZ[0], 10, 20, 12), 'X chain fixed end');   // against the right post

  // ---------------------------------------------------------------- table (moves in Y)
  // machine frame at Y = 0: the table covers machine x -203.2..0, y -203.2..0
  const tcx = -tr.X / 2, tcy = -tr.Y / 2;
  named(box(table, alu, tcx, tcy, tableTop - TABLE_T / 2, SPEC.table, SPEC.table, TABLE_T), 'table plate');
  // under the deck (i-007-036): one carriage block on both rods, 150 wide and 160 long, from the screw's
  // top up to 2 under the deck; the nut bracket on its bottom face round the screw; two ribs up through
  // the slots to the table plate (rib size an estimate: as long as the block, 12 wide)
  // critic round 7 items 2 to 4 (x-007-036, guide p.6): the screw runs in a channel along the block's underside;
  // at the block's front edge the channel opens into a pocket holding the nut, two black blocks each with two screws;
  // a collar on each rod where it enters the block. Channel 16, pocket 32 x 34, nut blocks 28 x 15: ESTIMATES.
  const cb0 = yScrewZ - 5, cb1 = deckPlate - SH - 2, sxr = yScrewX - cx + tcx, CH = 8, PK = 23, PL = 65, yF = tcy - YC / 2;   // round 9 item 12 (i-007-036 at 1.2 mm/px): pocket 46 x 65 (was 32 x 34)
  const cbx = (a, b, y0, y1, z0, z1) => box(table, alu, (a + b) / 2, (y0 + y1) / 2, (z0 + z1) / 2, b - a, y1 - y0, z1 - z0);
  named(cbx(tcx - 75, sxr - PK, yF, yF + YC, cb0, cb1), 'Y carriage block');
  const PRF = yScrewZ + 10;   // the pocket's roof; the channel's roof is 8 above the screw's axis, clear of the 7 mm coupler
  for (const [a, b, y0, z0, z1] of [[sxr + PK, tcx + 75, yF, cb0, cb1], [sxr - PK, sxr - CH, yF + PL, cb0, PRF], [sxr + CH, sxr + PK, yF + PL, cb0, PRF],
    [sxr - CH, sxr + CH, yF + PL, yScrewZ + 8, PRF], [sxr - PK, sxr + PK, yF, PRF, cb1]]) on(named(cbx(a, b, y0, yF + YC, z0, z1), 'Y carriage block'), 'Y carriage block');
  for (const k of [0, 1]) {
    const ny = yF + 11 + k * 24.5 + 12;   // round 9 item 12 (i-007-036): 36 wide (0.24 of the carriage) and 49 long together (0.31)
    on(named(box(table, black, sxr, ny, (yScrewZ - 9 + yScrewZ + 10) / 2, 36, 24, 19), 'Y nut block'), 'Y carriage block');
    for (const sx of k ? [-10, 10] : [-8.5, 8.5]) {   // small socket heads 17 apart at the front block's front, M6 button heads 20 apart on the back one
      const hr = k ? 5.25 : 2.75, sy = k ? ny : ny - 5;
      on(named(cyl(table, screwMat, sxr + sx, sy, yScrewZ - 9.4, hr, 0.8, 'z', 16), 'Y nut screw'), 'Y nut block');
      named(cyl(table, black, sxr + sx, sy, yScrewZ - 9.82, hr * 0.45, 0.04, 'z', 6), 'Y nut screw socket');
    }
  }
  for (const sx of [-1, 1]) {   // the pocket's two inner corners rounded, r 5 (item 17; x-007-036)
    const R = 5, C = [sxr - sx * PK, yF + PL], sh = new THREE.Shape([new THREE.Vector2(C[0], C[1])]);
    for (let i = 0; i <= 8; i++) { const f = i / 8 * Math.PI / 2; sh.lineTo(C[0] + sx * R - sx * R * Math.sin(f), C[1] - R + R * Math.cos(f)); }
    on(named(addMesh(table, new THREE.ExtrudeGeometry(sh, { depth: PRF - cb0, bevelEnabled: false }), alu, 0, 0, cb0), 'Y carriage block'), 'Y carriage block');
  }
  for (const s of [-1, 1]) for (const ey of [yF - 2.5, yF + YC + 2.5]) on(named(cyl(table, alu, tcx + s * 53, ey, yRodZ, 12, 5, 'y', 24), 'Y bearing collar'), 'Y carriage block');
  for (const s of [-1, 1]) on(named(box(table, black, tcx + s * SLX, tcy, (cb1 + tableTop - TABLE_T) / 2, 12, YC, tableTop - TABLE_T - cb1), 'table rib'), 'Y carriage block');   // dark: the slots read black (i-001-000)
  // the wasteboard: one flat MDF board with five countersunk holes, the four on the table's 177.8 mm
  // square and the middle one 'just right of center' (Guide p.12; 19.5 right, 12 back: i-008-038)
  const holes = [[-1, -1], [-1, 1], [1, -1], [1, 1]].map(([a, b]) => [a * SPEC.holeSquare / 2, b * SPEC.holeSquare / 2]).concat([[19.5, 12]]);
  // critic round 7 item 31 (i-013-049): the heads sit in counterbores just under the board's top, not on the
  // table. Counterbore 11 across and 8 deep, M5 clearance below it (depth an ESTIMATE): the board is two layers.
  const W = SPEC.waste[0] / 2, CB = 8, WT = SPEC.waste[2];
  const wbLayer = (r, depth, z) => {
    const s = new THREE.Shape();
    s.moveTo(-W, -W); s.lineTo(W, -W); s.lineTo(W, W); s.lineTo(-W, W); s.lineTo(-W, -W);
    for (const [hx, hy] of holes) { const h = new THREE.Path(); h.absarc(hx, hy, r, 0, 2 * Math.PI, true); s.holes.push(h); }
    return named(addMesh(table, new THREE.ExtrudeGeometry(s, { depth, bevelEnabled: false, curveSegments: 16 }), mdf, tcx, tcy, z), 'wasteboard');
  };
  wbLayer(2.8, WT - CB, tableTop);
  on(wbLayer(5.5, CB, tableTop + WT - CB), 'wasteboard');
  const headZ = tableTop + WT - CB;   // the head rests on the counterbore's floor
  for (const [hx, hy] of holes) {
    on(named(cyl(table, steel, tcx + hx, tcy + hy, headZ + SPEC.shcsHead[1] / 2, SPEC.shcsHead[0] / 2, SPEC.shcsHead[1], 'z', 18), 'wasteboard screw'), 'wasteboard');
    on(named(cyl(table, steel, tcx + hx, tcy + hy, (tableTop - 6 + headZ) / 2, 2.4, headZ - tableTop + 6, 'z', 12), 'wasteboard screw'), 'wasteboard screw');
    named(cyl(table, black, tcx + hx, tcy + hy, headZ + SPEC.shcsHead[1] + 0.1, 2.3, 0.2, 'z', 6), 'wasteboard screw socket');
  }

  // ---------------------------------------------------------------- X carriage (moves in X)
  // x relative to the spindle's axis; depths: spindle housing in front, HG15 rails, Z plate, the
  // bearing blocks on the rods behind it (i-001-000, i-007-035, i-016-056)
  // Z plate: 35 mm below the lower rod (2026-12-29, critic round 5 item 27: i-001-000 reads 80 to 85 px under the
  // rod's centre at the rods' 2.4 px/mm, 33 to 35; it was 45) to 1 mm below the uprights' top, so the Z
  // stepper's top is 90 mm above the upper rod (i-001-000 89, i-007-035 97; SOURCES.md)
  const zp0 = rodZ[0] - 41, zp1 = upTop - 1, zLen = 42;   // rescale: plate bottom 82 px under the lower rod at the cover's 2.0 (was 35); zLen the Z stepper's body, i-007-035 48 px at 0.847 and cover 90 px at 2.07: 41 and 43 (was 38)
  // the bearing blocks and the nut block bolt to the back of the Z plate (its back face at y 50): they
  // run from it to 20 mm behind the rod and screw axis (blocks 40 deep before, centred on the rods,
  // which left a 2 mm gap to the plate; assembly check 2026-12-29)
  // 2026-12-29 (critic round 5 item 3): the Z stack is thinner so the slide plate's front is 10 behind the
  // spindle's axis and the spindle pulley clears it (the plate's front was 3 behind the axis). The Z plate's
  // back stays at 50 (the X stepper passes behind it at the right end of travel); the plate is 6 thick (was
  // 10, an estimate either way) and the HG15 blocks 13 (HIWIN HGH15CA: 28 from the rail's foot to the block's
  // top on the 15 mm rail; they were drawn 16).
  const ZPT = 6, ZPF = 50 - ZPT, RF = ZPF - 15;           // Z plate front, rails' front
  const ZPX = -9, ZPW = 122, RAILX = [-49, 30];          // the Z plate (and slide plate) and the rails; see the Z plate below
  // the bearing blocks run the plate's width, their flanges just past its edges (cover: collars at 855 to 862 and
  // 1102 to 1110 px, -73 and +53 at the rods' 1.95 px/mm)
  for (const z of rodZ) on(named(box(carriage, alu, ZPX, (50 + AX.y + 20) / 2, z, ZPW, AX.y + 20 - 50, 32), 'X bearing block'), 'Z plate');
  // the linear bearings' round flanges at both ends of each block, round the rod (i-016-056, i-006-009;
  // 30 across and 4 thick, estimates)
  const flange = new THREE.Shape(); flange.absarc(0, 0, 15, 0, 2 * Math.PI, false);
  const fh = new THREE.Path(); fh.absarc(0, 0, SPEC.rod / 2 + 0.3, 0, 2 * Math.PI, true); flange.holes.push(fh);
  const flangeGeo = new THREE.ExtrudeGeometry(flange, { depth: 4, bevelEnabled: false, curveSegments: 24 });
  flangeGeo.translate(0, 0, -2); flangeGeo.rotateY(Math.PI / 2);          // a ring round the rod, 4 long in x
  for (const z of rodZ) for (const fx of [ZPX - ZPW / 2 - 2, ZPX + ZPW / 2 + 2]) on(named(addMesh(carriage, flangeGeo, alu, fx, AX.y, z), 'X bearing flange'), 'X bearing block');
  on(named(box(carriage, alu, -6, (50 + AX.y + 12) / 2, screwZ, 28, AX.y + 12 - 50, 28), 'X nut block'), 'Z plate');
  // Z plate and slide plate 122 wide, -70 to 52 from the spindle's axis (rescale: cover native 857 to 1111 px, axis
  // at 1002.5, at the HG15 rail's 31 px / 15 mm = 2.07 px/mm; was 104). Rails 49 left and 30 right (cover 900.5
  // and 1064 px; were 53 and 32).
  named(box(carriage, alu, ZPX, ZPF + ZPT / 2, (zp0 + zp1) / 2, ZPW, ZPT, zp1 - zp0), 'Z plate');
  for (const rx of RAILX) named(box(carriage, rail, rx, RF + 7.5, (zp0 + zp1) / 2, 15, 15, zp1 - zp0 - 6), 'Z rail (HG15)');
  for (const rx of RAILX) for (let pz = zp0 + 3 + 20; pz < zp1 - 3 - 4; pz += 60) on(named(cyl(carriage, black, rx, RF, pz, 3.75, 0.08, 'y', 14), 'Z rail hole plug'), 'Z rail (HG15)');
  on(named(box(carriage, black, -12, ZPF - 5, zp0 + 4, 38, 10, 8), 'Z bumper'), 'Z plate');   // round 9 sweep: 38 wide, centre 11.8 left of the spindle (i-001-000: 80 px of the plate's 254, 0.315)   // on the plate's front face (i-016-056); 34 wide, a third of the plate (critic round 6 item 12, i-001-000; was 50)
  // the Z screw, threaded (critic round 5 item 13; guide p.14, p.15): a 2 mm pitch of rings on the core
  // 2026-12-29 (critic round 6 items 2, 3; guide p.7 photo 3, i-001-000): the Z stepper stands on the screw's axis,
  // on a thick bright plate that overhangs forward over the rails and the screw, with a black block under the
  // plate round the coupler. It was centred 19 mm off the screw (11 in X, 16 in Y) on a thin plate, which the
  // checker's coaxial rule now refuses. Plate 10 thick (photo 3: about 10 at the motor's 42.3), block 28 x 22
  // x 16 and the coupler 14 long, 14 across: estimates.
  const ZSX = -11, ZSY = RF + 7, ZMP = 10;                  // the screw's axis; the motor plate's thickness
  named(cyl(carriage, leadCore, ZSX, ZSY, (zp0 + 10 + zp1 - 8) / 2, 4, zp1 - 8 - zp0 - 10, 'z', 12), 'Z lead screw');
  for (let z = zp0 + 12; z < zp1 - 9; z += 2) named(cyl(carriage, leadMat, ZSX, ZSY, z, 4.3, 0.8, 'z', 10), 'Z lead screw');
  on(named(box(carriage, black, ZSX, (ZSY - 14 + ZPF) / 2, zp1 - 8, 28, ZPF - (ZSY - 14), 16), 'Z coupler block'), 'Z plate');
  named(cyl(carriage, steel, ZSX, ZSY, zp1 - 8, 7, 14, 'z', 20), 'Z coupler');
  const brightAlu = mat(0xd0cdc9, 0.7, 0.3);                // the bright machined plate of photo 3
  // the plate's front 15 in front of the screw (y 21): over the rails' fronts (29), behind the slide plate and the
  // spindle's motor plate at the top of Z travel (ESTIMATE, SET BY CLEARANCE); the motor overhangs it 6 at the front
  const zmR = ZPX + ZPW / 2;   // critic round 8 item 16 (i-001-000): its right edge flush with the carriage's (it stopped at 35)
  named(box(carriage, brightAlu, (-55 + zmR) / 2, (ZSY - 15 + 74) / 2, zp1 + ZMP / 2, zmR + 55, 74 - (ZSY - 15), ZMP), 'Z stepper mount');
  named(box(carriage, motorMat, ZSX, ZSY, zp1 + ZMP + zLen / 2, SPEC.nema17, SPEC.nema17, zLen), 'Z stepper');
  named(cyl(carriage, steel, ZSX, ZSY, (zp1 - 1 + zp1 + ZMP) / 2, 2.5, ZMP + 1, 'z', 12), 'Z motor shaft');
  named(box(carriage, black, 10, chainY, chainZ[1] - 7, 8, 20, 6), 'X chain carriage end');
  // the chain's end is held on a bracket off the back of the Z stepper mount (the mount's back face is at
  // y 74, the chain end's underside at upTop + 9); size an estimate, the bracket is not in the photos
  on(named(box(carriage, alu, 10, (74 + chainY + 10) / 2, chainZ[1] - 13, 8, chainY + 10 - 74, 6), 'X chain bracket'), 'Z stepper mount');

  // ---------------------------------------------------------------- Z slide (moves in Z); z from the tool tip
  const nutTop = STICK + 11.5, noseTop = nutTop + 13.5, hb = noseTop + 1.5;      // housing bottom
  // 2026-12-29 (critic round 5 items 2, 3, 7, 8; i-001-000, i-007-035): the spindle block is a separate narrow
  // box, 46 wide (a third of the slide plate's 119 is 40; the cover reads 46 at the rods' 2.4 px/mm), from 25
  // below the slide plate's bottom up to 32 under its top, the spindle's axis at its middle; the slide plate
  // shows beside and above it with socket screws at its right; the pulleys sit in front of the plate's upper
  // part, under the motor plate, which rests on the plate's top; a vertical bracket face on the plate's left
  // carries it, screwed to the plate (it was a short tab). Large pulley on the motor, small on the spindle:
  // the drive speeds the spindle up. Sizes read off i-001-000 and i-007-035 at the rods' spacing; estimates.
  const slideF = 10, slide0 = hb + 25, slide1 = hb + 112, blockTop = hb + 79,   // rescale: block 79 tall (cover 175 px at its 2.2 px/mm; was 72), plate top with it (was hb + 104)
    RBF = slideF + 6;   // RBF: the rail blocks' front
  named(box(slide, alu, ZPX, slideF + 3, (slide0 + slide1) / 2, ZPW, 6, slide1 - slide0), 'Z slide plate');
  on(named(box(slide, blockMat, 0, slideF - 13.5, (hb + blockTop) / 2, 48, 27, blockTop - hb), 'spindle housing'), 'Z slide plate');   // 48 wide (rescale: cover 106.5 px at 2.2; was 46)   // a shade lighter than the plate (p.7 photo 3: 205 to 211 against 186 to 206)
  for (const sx of [-13, 13]) {   // round 9 follow-up: 26 apart, 3 higher (i-001-000 0.54 and 0.62 of the housing's width)
    // critic round 8 item 15 (p.6, i-001-000): M5 socket heads sunk in counterbores, flush with the face: the bore's dark rim round the head
    on(named(cyl(slide, black, sx, slideF - 27.1, hb + 51, 5.4, 0.2, 'y', 24), 'housing screw counterbore'), 'spindle housing');
    on(named(cyl(slide, screwMat, sx, slideF - 27.15, hb + 51, 4.25, 0.3, 'y', 16), 'housing screw'), 'spindle housing');
    named(cyl(slide, black, sx, slideF - 27.32, hb + 51, 2, 0.04, 'y', 6), 'housing screw socket');
  }
  // socket screws on the slide plate's front at its right (i-001-000, i-007-035)
  for (const [sx, sz] of [[17, hb + 86], [42, hb + 86], [42, hb + 62]]) {   // three (critic round 6 item 9, i-001-000)
    on(named(cyl(slide, screwMat, sx, slideF - 1.5, sz, 4.25, 3, 'y', 16), 'slide plate screw'), 'Z slide plate');
    named(cyl(slide, black, sx, slideF - 3.05, sz, 2, 0.1, 'y', 6), 'slide plate screw socket');
  }
  for (const rx of RAILX) on(named(box(slide, steel, rx, RBF + 6.5, hb + 62, 34, 13, 60), 'Z rail block'), 'Z slide plate');   // on the rail's front face
  // the Z nut, on the slide plate's back around the lead screw, high on the plate; not visible in the photos,
  // size an estimate
  on(named(box(slide, alu, -11, (RBF + 43) / 2, hb + 72, 20, 43 - RBF, 20), 'Z nut block'), 'Z slide plate');   // hb + 72 (was 90): under the coupler block at the top of Z travel (estimate)
  // belt drive: the spindle motor stands on its own motor-sized plate at the left; under the plate a large
  // grooved pulley on the motor's shaft and a small one on the spindle's, two round belts between them, all
  // in the open. Motor axis 45 left of the spindle's (i-001-000: 95 px at about 2.2 px/mm) and 12 in front
  // (read 8 on the cover; 12.5 is the least at which the can's surface, not its box, clears the Z stepper at the
  // top of Z travel with the stepper on the screw's axis; 12 overlaps 3.1. OPEN: on guide p.7 photo 3 the motor
  // stands wholly on its plate with the plate running on in front of it; ours overhangs the plate's front by 6, so
  // the Z stepper and screw axis may sit too far forward, which is also what pushes the can forward).
  const mx = -45, my = -16.5, pz = hb + 85, PR = 7, MR = 22, cord = 1;   // round 9 sweep (i-001-000, left edge to axis 0.73 of the can; i-007-035 0.81): motor pulley R 22 (was 16) and the axis 4 further forward (was 12.5) so it clears the bracket, now 4 thick; spindle pulley 14 across (i-001-000 12.6, i-007-035 15; was 16)   // MR 16 (was 14): the motor pulley reads wider (critic round 8 item 14); 16 clears the bracket's face by 0.5   // my: 12.5 in front (read 8): set by the can's real surface against the Z stepper on the screw axis at the top of Z travel
  named(cyl(slide, steel, 0, 0, (blockTop + pz + 20) / 2, 4.5, pz + 20 - blockTop, 'z', 16), 'spindle shaft');
  // critic round 7 items 18, 19 (i-001-000): the spindle's top collar with its cross hole above the small pulley, and
  // the wide hub above the motor's pulley (sizes ESTIMATES against the pulleys)
  // round 9 sweep (i-001-000, i-007-035; mm below the motor plate's underside P = pz + 27): on the spindle a hex nut
  // on top of the pulley (P-15 to P-7, 13 across flats), the pulley (P-25 to P-15) and under it a collar with a dark
  // set-screw hole facing front (P-31 to P-24, 14 across), 1 above the housing; on the motor a hub 13.5 across from
  // P-15 to P-4.5 above its pulley. Sizes at the can's 2.22 px/mm on the cover; the nut's flats an ESTIMATE
  on(named(cyl(slide, steel, 0, 0, pz - 1.5, 7, 7, 'z', 24), 'spindle top collar'), 'spindle shaft');
  on(named(cyl(slide, black, 0, -7.02, pz - 1.5, 1.4, 0.1, 'y', 10), 'spindle collar set screw hole'), 'spindle top collar');
  on(named(cyl(slide, screwMat, 0, 0, pz + 16, 13 / Math.sqrt(3), 8, 'z', 6), 'spindle pulley nut'), 'spindle shaft');
  on(named(cyl(slide, pulleyMat, mx, my, pz + 17.25, 6.75, 10.5, 'z', 24), 'motor pulley hub'), 'motor shaft');
  // round 8 item 14 (p.6, i-001-000): the motor pulley a stack of thin rims; the two belts thin, close together, ride grooves 4 apart
  // round 9 sweep: each pulley a disc 10 tall (cover 22 px at 2.22 px/mm; i-007-035 9) with three grooves 3.3 apart
  for (const [px, py, R, nm] of [[0, 0, PR, 'spindle pulley'], [mx, my, MR, 'motor pulley']]) {
    on(named(cyl(slide, pulleyMat, px, py, pz + 7, R - 2, 10, 'z', 36), nm), nm === 'spindle pulley' ? 'spindle shaft' : 'motor shaft');
    for (const fz of [2.6, 5.9, 9.2, 11.4]) on(named(cyl(slide, pulleyMat, px, py, pz + fz, R, 1.2, 'z', 36), nm + ' flange'), nm);   // the ridges; the belts run in the grooves between
  }
  // two round belts, one in each groove: a ring round each pulley and the two straight runs between
  // them (the outer tangents of the cord's centre circles)
  const beltMat = mat(0x9a9da0, 0.1, 0.45); beltMat.transparent = true; beltMat.opacity = 0.8;   // translucent grey, near the pulleys' colour (item 14)
  const ra = PR - 2 + cord, rb = MR - 2 + cord, ddx = mx, ddy = my, dl = Math.hypot(ddx, ddy), ang = Math.atan2(ddy, ddx), al = Math.acos((ra - rb) / dl);
  for (const bz of [pz + 4.25, pz + 7.55]) {
    for (const [px, py, r] of [[0, 0, ra], [mx, my, rb]]) {
      const ring = new THREE.TorusGeometry(r, cord, 8, 40);
      named(addMesh(slide, ring, beltMat, px, py, bz), 'round belt');
    }
    for (const sg of [-1, 1]) {
      const th = ang + sg * al;
      const pA = new THREE.Vector3(ra * Math.cos(th), ra * Math.sin(th), bz), pB = new THREE.Vector3(mx + rb * Math.cos(th), my + rb * Math.sin(th), bz);
      named(addMesh(slide, new THREE.TubeGeometry(new THREE.LineCurve3(pA, pB), 1, cord, 8), beltMat, 0, 0, 0), 'round belt');
    }
  }
  // the bracket: a wide vertical face on the slide plate's front at the left, from the plate's bottom up to
  // the motor plate, behind the motor pulley, screwed to the plate (i-001-000, i-007-035)
  const plateZ = slide1, plateT = 6;
  // 2026-12-29 (critic round 6 items 8, 9; i-001-000): a separate, shorter bracket. It ends 0.55 of the way from
  // the motor plate down to the slide plate's bottom (photo: 100 of 180 px), so it reads apart from the plate;
  // one plain screw below the belts and two behind them (positions estimates)
  const brk0 = plateZ - 0.55 * (plateZ - slide0);
  // round 9 follow-up (i-001-000 px 837.5 to 940 at 2.22 px/mm): 46 wide, its left edge 7.5 outside the Z plate's (0.13 of the
  // can), so its side and edge read apart from the plate; still 4 thick, the R 22 pulley in front of it
  // 0.83 of the Z plate's brightness below it (i-001-000: 60 against 72), so it reads as its own plate
  on(named(box(slide, mat(0x73706d, 0.7, 0.4), -54, slideF - 2, (brk0 + plateZ) / 2, 46, 4, plateZ - brk0), 'motor bracket'), 'Z slide plate');   // 4 thick (was 6): its face moved back behind the R 22 pulley (round 9)
  // the two behind the belts sit in counterbores, their heads 0.5 proud, so the belts pass in front of them
  // round 9 follow-up (i-001-000): the big one 10 across (0.165 of the can; ours was 8.5) at x -55, 34 under the motor plate;
  // the pair behind the belts at x -56 and -20, 10 under it (0.32 and 0.92 of the can from its left edge); the right one is
  // past the bracket, on the slide plate
  for (const [sx, sz, ht, hr] of [[-55, plateZ - 34, 3, 5], [-56, plateZ - 10, 0.5, 4.25]]) {
    on(named(cyl(slide, screwMat, sx, slideF - 4 - ht / 2, sz, hr, ht, 'y', 16), 'motor bracket screw'), 'motor bracket');
    named(cyl(slide, black, sx, slideF - 4 - ht - 0.05, sz, hr * 0.47, 0.1, 'y', 6), 'motor bracket screw socket');
  }
  on(named(cyl(slide, screwMat, -20, slideF - 0.25, plateZ - 10, 4.25, 0.5, 'y', 16), 'slide plate screw'), 'Z slide plate');
  named(cyl(slide, black, -20, slideF - 0.55, plateZ - 10, 2, 0.1, 'y', 6), 'slide plate screw socket');
  // round 9 sweep (i-001-000 168 px against the can's 133: 1.26; was 64, 1.07): 75.5 square and 6 thick on a 70 wide lip 3
  // thick under it (the total 9: cover 20 px, i-007-035 8.5), the corner screws 5 in from its edges
  on(named(box(slide, alu, mx, my, plateZ + plateT / 2, 75.5, 75.5, plateT), 'motor plate'), 'motor bracket');   // on the slide plate's top
  on(named(box(slide, alu, mx, (my - 35 + slideF - 4) / 2, plateZ - 1.5, 70, slideF - 4 - (my - 35), 3), 'motor plate lip'), 'motor plate');   // stops at the bracket's face
  for (const [sx, sy] of [[-1, -1], [-1, 1], [1, -1], [1, 1]]) on(named(cyl(slide, screwMat, mx + sx * 32.75, my + sy * 32.75, plateZ + plateT + 0.6, 2.5, 1.2, 'z', 12), 'motor plate screw'), 'motor plate');
  on(named(cyl(slide, steel, mx, my, (pz + 1 + plateZ) / 2, 2.5, plateZ - pz - 1, 'z', 12), 'motor shaft'), 'motor plate');
  // spindle motor: silver-grey can with a solid black band (p.6, i-007-034; the light line on i-001-000 is a door reflection: critic round 8 item 7)
  const m0 = plateZ + plateT;
  // can 70 tall (rescale: cover 155 px at its 2.2 px/mm; was 65). Black band 30 of the 70 (43 %; critic round 7 item 15:
  // 42 to 45 % on i-001-000 and guide p.6), the thin silver line low in it
  for (const [z0, z1, m] of [[0, 15.5, spindleGrey], [15.5, 46, motorMat], [46, 70, spindleGrey]])   // round 9 sweep: bottom grey 0.22, band 0.435 (cover 0.24 / 0.42, i-007-035 0.20 / 0.45)
    on(named(cyl(slide, m, mx, my, m0 + (z0 + z1) / 2, 30, z1 - z0, 'z', 36), 'spindle motor'), 'motor plate');
  // the motor's braided cable (critic round 6 item 4; i-001-000, guide p.7 photo 3): it leaves the can's right
  // side, hangs in a U, is clipped at the slide plate's top right and rises to the Z motor plate and on into the
  // chain. The U and the clip ride on the slide; the rise spans the slide and the carriage, so it is drawn on
  // the carriage and re-formed at each Z (placeCable); it runs back over the plate, right of the Z stepper, into
  // the X chain's carriage end (round 6: on the cover it goes up and back into the chain area). Radius 3.5, clip
  // 10 x 6 x 8: estimates.
  const braid = (() => {
    const c = canvasTex(16, 16), g = c.g;
    g.fillStyle = '#141414'; g.fillRect(0, 0, 16, 16);
    g.strokeStyle = '#3a3a3a'; g.lineWidth = 1;
    for (const o of [-16, 0, 16]) { g.beginPath(); g.moveTo(o, 0); g.lineTo(o + 16, 16); g.stroke(); g.beginPath(); g.moveTo(o + 16, 0); g.lineTo(o, 16); g.stroke(); }
    c.tx.wrapS = c.tx.wrapT = THREE.RepeatWrapping; c.tx.repeat.set(110, 3);   // fine braid (critic round 7 item 21)
    return new THREE.MeshStandardMaterial({ color: 0xffffff, map: c.tx, metalness: 0.1, roughness: 0.8 });
  })();
  const CLIP = [24, slideF - 4, slide1 - 8];               // the clip on the slide plate's front face, top right
  on(named(box(slide, black, CLIP[0], slideF - 3, CLIP[2], 10, 6, 8), 'spindle cable clip'), 'Z slide plate');
  // a smooth round U (critic round 7 item 21): out of the can's right side, down past the spindle's collar and pulley
  // (12 clear of its axis), its bottom 14 under the clip, and straight up into the clip
  const uRun = [[mx + 29, my, m0 + 40], [mx + 37, my + 5, m0 + 22], [9, -1, m0 + 4], [17, 1, hb + 100],
    // round 9 item 8: the bottom a round arc of radius 6 into the clip (it came to a point between two points 5 apart)
    ...[235, 270, 305, 340].map(a => [CLIP[0] - 6 + 6 * Math.cos(a * Math.PI / 180), CLIP[1] - 3.5, CLIP[2] - 7 + 6 * Math.sin(a * Math.PI / 180)]), [CLIP[0], CLIP[1] - 3.5, CLIP[2] + 4]]
    .map(([x, y, z]) => new THREE.Vector3(x, y, z));
  on(named(addMesh(slide, new THREE.TubeGeometry(new THREE.CatmullRomCurve3(uRun, false, 'centripetal'), 40, 3.5, 8), braid, 0, 0, 0), 'spindle motor cable'), 'spindle motor');
  const rise = named(addMesh(carriage, new THREE.BufferGeometry(), braid, 0, 0, 0), 'spindle motor cable rise');
  rise.userData.solo = true; rise.userData.on = 'spindle cable clip';
  function placeCable(z) {
    const c0 = CLIP[2] + 4 + z, top = zp1 + ZMP + 3.5;
    const pts = [[CLIP[0], CLIP[1] - 3.5, c0], [CLIP[0], CLIP[1] - 3.5, c0 + 6], [CLIP[0] + 4, ZSY - 22, Math.max(c0 + 12, top - 8)], [CLIP[0] + 5, ZSY - 18, top - 0.5], [CLIP[0] + 5.5, ZSY - 12, top + 1.2], [CLIP[0] + 6, ZSY - 4, top + 0.6]   /* round 9 item 8: the bend over the top rounded */, [CLIP[0] + 4, 64, top + 1.5], [17, 74, upTop + 13.2], [12, chainY - 10, upTop + 12.8]]
      .map(([x, y, zz]) => new THREE.Vector3(x, y, zz));
    rise.geometry.dispose();
    rise.geometry = new THREE.TubeGeometry(new THREE.CatmullRomCurve3(pts, false, 'centripetal'), 24, 3.5, 8);
  }
  // spindle nose, seal, ER-11 nut and the collet's end ride on the spindle group, whose origin is the tip
  named(cyl(spindle, seal, 0, 0, noseTop + 0.75, 9.5, 1.5, 'z', 28), 'spindle seal');
  // the nose (critic round 7 item 17; i-016-056, x-015-053): the nut's thread showing 4 above it, a step, then the
  // wider part with two wrench flats 13 apart (the '13mm Shaft Wrench'); diameters ESTIMATES
  const NT = 4, noseR = 8.1, flatX = SPEC.noseAF / 2, fa = Math.asin(flatX / noseR);   // round 9 sweep: the flats 13 apart (acos put them 9.2 apart); each 9.7 wide, 0.60 of the nose (i-016-056 0.55)
  named(cyl(spindle, steel, 0, 0, nutTop + NT / 2, 6.4, NT, 'z', 24), 'spindle nose');
  for (let z = nutTop + 0.5; z < nutTop + NT; z += 0.75) on(named(cyl(spindle, steel, 0, 0, z, 6.75, 0.35, 'z', 24), 'spindle nose thread'), 'spindle nose');
  const fl = new THREE.Shape();
  fl.absarc(0, 0, noseR, -fa, fa, false); fl.absarc(0, 0, noseR, Math.PI - fa, Math.PI + fa, false); fl.closePath();
  on(named(addMesh(spindle, new THREE.ExtrudeGeometry(fl, { depth: noseTop - nutTop - NT, bevelEnabled: false, curveSegments: 24 }), steel, 0, 0, nutTop + NT), 'spindle nose'), 'spindle seal');
  // the flats face front and back and read dark in i-016-056 (a reflection of the dark housing): a dark face on each
  for (const sy of [-1, 1]) on(named(box(spindle, mat(0x3a3b3d, 0.9, 0.2), 0, sy * (flatX + 0.03), (noseTop + nutTop + NT) / 2, 2 * Math.sqrt(noseR ** 2 - flatX ** 2) - 0.4, 0.05, noseTop - nutTop - NT), 'spindle nose flat'), 'spindle nose');
  // ER-11 nut (critic round 7 item 16): hex flats (17 across, the collet wrench) below a round upper part 19 across
  const NH = 5;
  // round 9 sweep (i-016-056): hex flats over its height, a 1.5 round top under the nose
  named(cyl(spindle, black, 0, 0, (STICK + nutTop - 1.5) / 2, SPEC.nutAF / Math.sqrt(3), nutTop - 1.5 - STICK, 'z', 6), 'ER-11 nut');
  on(named(cyl(spindle, black, 0, 0, nutTop - 0.75, 8.5, 1.5, 'z', 28), 'ER-11 nut'), 'spindle nose');
  named(cyl(spindle, steel, 0, 0, STICK - 0.6, 4.6, 1.2, 'z', 18), 'ER-11 collet end');
  const toolGroup = new THREE.Group();
  spindle.add(toolGroup);
  function setTool(tool) {
    toolGroup.clear();
    const dia = tool && tool.dia > 0 ? Math.min(7, tool.dia) : 3.175;   // ER-11, 7 mm max cutter
    if (tool && tool.kind === 'vee') {
      const angle = ((tool.angle || 90) * Math.PI) / 180;
      const len = Math.max(1, Math.min(8, dia / 2 / Math.tan(angle / 2)));
      cyl(toolGroup, screwMat, 0, 0, (len + STICK + 2) / 2, dia / 2, STICK + 2 - len, 'z', 16);
      const cone = new THREE.ConeGeometry(dia / 2, len, 20);
      cone.rotateX(-Math.PI / 2);
      addMesh(toolGroup, cone, steel, 0, 0, len / 2);
    } else {
      const flute = Math.min(12, 3 * dia);
      cyl(toolGroup, screwMat, 0, 0, (flute + STICK + 2) / 2, dia / 2, STICK + 2 - flute, 'z', 16);
      cyl(toolGroup, steel, 0, 0, flute / 2, dia / 2, flute, 'z', 16);
    }
    toolGroup.children.forEach(o => { o.name = 'tool'; });
  }
  setTool(null);

  // a domed button head on a face at x, its dome toward `sign` (x), with a hex socket
  function dome(parent, x, y, z, r, h, sign, name, axis = 'x') {
    const g = new THREE.SphereGeometry(r, 18, 8, 0, 2 * Math.PI, 0, Math.PI / 2);
    g.scale(1, h / r, 1);
    if (axis === 'x') g.rotateZ(-sign * Math.PI / 2); else if (sign < 0) g.rotateX(Math.PI);
    const m = named(addMesh(parent, g, mat(0xe8eaec, 0.95, 0.12), x, y, z), name);   // polished chrome
    if (axis === 'x') named(cyl(parent, black, x + sign * (h - 0.05), y, z, 1.25, 0.1, 'x', 6), name + ' socket');
    else named(cyl(parent, black, x, y + sign * (h - 0.05), z, 1.25, 0.1, 'y', 6), name + ' socket');
    return m;
  }
  // ---------------------------------------------------------------- enclosure (still)
  const [bambooFace, bambooEdge] = bambooTextures();
  for (const s of [-1, 1]) {
    const m = named(new THREE.Mesh(sideways(panelShape(s > 0, SPEC.foot[1], SPEC.foot[2]), PANEL.t), [bambooFace, bambooEdge]), 'side panel');
    m.position.set(s < 0 ? cx - width / 2 : cx + xin, front, floor);
    m.castShadow = m.receiveShadow = true;
    m.userData.solo = true;
    enclosure.add(m);
    // the acrylic window plate screwed to the inside, 15 mm larger than the opening (i-001-000)
    const w = PANEL.win;
    const wp = named(new THREE.Mesh(sideways(roundRect(new THREE.Shape(), w.y0 - 15, w.z0 - 15, w.y1 + 15, w.z1 + 15, 22, w.cut + 6), 3), glass), 'window plate');
    wp.position.set(s < 0 ? cx - xin : cx + xin - 3, front, floor);
    enclosure.add(wp);
    // six button heads: top centre, two upper, two lower, bottom centre (critic round 6 item 17, i-001-000);
    // domed chrome with hex sockets like the outside ones (item 19, i-006-009, guide p.10). Heads 7 across, 2.5
    // tall (ISO 7380 M4), the window's 35 from top and bottom an estimate
    const ym = (w.y0 + w.y1) / 2;
    for (const [py, pz] of [[ym, w.z1 + 8], [w.y0 - 8, w.z1 - 35], [w.y1 + 8, w.z1 - 35], [w.y0 - 8, w.z0 + 35], [w.y1 + 8, w.z0 + 35], [ym, w.z0 - 8]])
      dome(enclosure, cx + s * (xin - 3), Y(py), floor + pz, 3.5, 2.5, -s, 'window plate screw');
    // outside heads 0.9 tall: the 17.5 in footprint is measured over them (ESTIMATE, SET BY the footprint)
    for (const [py, pz] of PANEL.screws) dome(enclosure, cx + s * width / 2, Y(py), floor + pz, 3.5, 0.9, s, 'panel screw');
  }
  // the door (front plus slope), its hinge at the slope's top bend, and the opaque metal roof from there
  // to the back (i-001-000, i-007-035, i-006-009; guide p.4, p.5)
  const dg = doorGeometry(2 * xin - 2, front, floor, top, DECK);
  const [hy, hz] = dg.hinge;                               // the door's centre line at its top end (y from the front, z above the feet)
  const roofIn = floor + hz;                               // the roof's underside
  named(box(enclosure, roofMat, cx, front + (hy + 4 + SPEC.foot[1] - 1.5) / 2, roofIn + 0.75, 2 * xin, SPEC.foot[1] - 1.5 - hy - 4, 1.5), 'roof');   // up to the back sheet
  named(cyl(enclosure, outSteel, cx, front + hy + 2, roofIn + 2.5, 2.5, 2 * xin - 2, 'x', 16), 'door hinge');
  // round 9 item 18 (guide p.6 photo 3, i-007-035): inside, an aluminium angle where the roof meets the back, with a row of
  // screws on its upright leg. Legs 15 x 2 and six screws evenly along it: ESTIMATES
  on(named(box(enclosure, alu, cx, back - 1.5 - 7.5, roofIn - 1, 2 * xin, 15, 2), 'roof rear angle'), 'roof');
  on(named(box(enclosure, alu, cx, back - 2.5, roofIn - 8.5, 2 * xin, 2, 13), 'roof rear angle'), 'back sheet');
  for (let k = 0; k < 6; k++) on(named(cyl(enclosure, screwMat, cx - xin + 30 + k * (2 * xin - 60) / 5, back - 4, roofIn - 9, 2.75, 1, 'y', 14), 'roof rear angle screw'), 'roof rear angle');
  // back: the white backlit panel inside, from the deck to the top bar; outside, one pale sheet from the
  // base to the roof (i-011-044), with the rating label and four screws (i-011-044)
  named(box(enclosure, glow, cx, back - 3.5, (deckPlate + upTop) / 2, 2 * xin, 4, upTop - deckPlate), 'back panel (lit)');
  named(box(enclosure, pale, cx, back - 0.75, (floor + 3 + roofIn + 1.5) / 2, 2 * xin, 1.5, roofIn + 1.5 - floor - 3), 'back sheet');
  // round 9 items 19, 20 (i-011-044): bright domed button heads; along the top one more at 15 % from each side (the photo shows
  // one in from the far corner; the near side is taken as its mirror, an ESTIMATE)
  const bDome = new THREE.SphereGeometry(4, 16, 6, 0, 2 * Math.PI, 0, 0.9); bDome.scale(1, 0.53, 1);   // the cap faces +y, out of the back; 0.8 proud like the flat heads it replaces (the footprint test is 2.8 over already)
  for (const [fx, sz] of [[-1, floor + 15], [1, floor + 15], [-1, roofIn - 15], [1, roofIn - 15], [-0.7, roofIn - 15], [0.7, roofIn - 15]]) {
    const bx = cx + (Math.abs(fx) === 1 ? fx * (xin - 10) : fx * xin);
    const hd = on(named(addMesh(enclosure, bDome, outSteel, bx, back - 4 * Math.cos(0.9) * 0.53, sz), 'back sheet screw'), 'back sheet');
    named(cyl(enclosure, black, bx, back + 0.83, sz, 1.3, 0.1, 'y', 6), 'back sheet screw socket');
  }
  // the rating label: dark, about 75 wide and 52 tall, high on the back near the right panel (i-011-044:
  // its height read against the port slot; the width is an estimate). Drawn by us: no maker artwork.
  // the rating label (critic round 7 item 8; guide p.10 photo x-011-044): portrait, on the rear face near the
  // connector side's edge, at the upper half of the connector slot's height. Black with a white border; the maker's
  // name as plain text at the top, text lines, a row of symbols and a bottom line. Size 40 x 60 and place read
  // against the slot (139 tall): ESTIMATES. Symbols are plain shapes: no certification mark is drawn.
  const rating = decal(enclosure, 225, 300, 75, 100, (g, w, h) => {
    g.fillStyle = '#1b1c1e'; g.fillRect(0, 0, w, h);
    g.strokeStyle = '#d9dbd8'; g.lineWidth = 3; g.strokeRect(7, 7, w - 14, h - 14);
    g.fillStyle = '#d9dbd8'; g.font = 'bold 20px sans-serif'; g.textAlign = 'center';
    g.fillText('Carbide 3D', w / 2, 42);
    for (let k = 0; k < 6; k++) g.fillRect(24, 64 + k * 18, 100 + (k % 3) * 22, 5);
    g.lineWidth = 3;
    for (let k = 0; k < 3; k++) g.strokeRect(30 + k * 50, 186, 36, 36);
    g.fillRect(24, 250, w - 48, 5);
  });
  rating.rotation.set(Math.PI / 2, Math.PI, 0);           // faces +y, reading from behind
  // round 9 item 1 (MAJOR; guide p.10, i-011-044): near the edge AWAY from the sockets, 75 to 93 % across from the socket side
  // (critic, corrected for perspective), centre 45 % down between the corner screws (i-011-044 at x 630: 0.455) and 24 to 27 %
  // of their spacing tall (critic 0.24, ours read 0.27): 75 wide and 100 tall
  { const zt = roofIn - 15, zb = floor + 15; rating.position.set(cx + xin - 0.84 * 2 * xin, back + 0.05, zt - 0.455 * (zt - zb)); }
  rating.name = 'rating label';
  // 'NOMAD' and a superscript 3 on the back panel: 191 mm wide with the 3, centred 34 above the deck
  // (i-013-049). Thin letters drawn as strokes, with the spacing of the close-up i-016-056 (in cap heights
  // H from the N's left edge: N 0 to 0.73, O 1.39 to 2.20, M 2.87 to 3.82, A 4.46 to 5.28, D 5.99 to
  // 6.73, the 3 from 7.07 to 7.49, 0.42 H tall, its top 0.21 H above the caps; stroke 0.1 H). That
  // makes the caps 25.5 tall, against 30 read off i-013-049; the close-up's proportions are kept.
  const LW = 191, LH = 36, CAP = LW / 7.49;
  const logo = decal(enclosure, 1024, Math.round(1024 * LH / LW), LW, LH, (g, w, h) => {
    const s = w / LW, Hh = CAP * s, bot = h - 0.12 * h, tp = bot - Hh, sw = 0.1 * Hh, X = u => u * Hh;
    g.strokeStyle = '#1f2124'; g.lineWidth = sw; g.lineJoin = 'miter'; g.lineCap = 'butt';
    const t0 = tp + sw / 2, b0 = bot - sw / 2;
    const L = (x0, x1) => [X(x0) + sw / 2, X(x1) - sw / 2];
    let [a0, a1] = L(0, 0.73); g.beginPath(); g.moveTo(a0, bot); g.lineTo(a0, t0); g.lineTo(a1, b0); g.lineTo(a1, tp); g.stroke();   // N
    // round 9 item 28 (i-016-056): the O has straight sides over 0.62 of its height with round ends; the M's tops are cut flat at
    // the cap line and its V reaches the baseline
    [a0, a1] = L(1.39, 2.20); g.beginPath(); g.roundRect(a0, t0, a1 - a0, b0 - t0, (a1 - a0) / 2); g.stroke();   // O
    [a0, a1] = L(2.87, 3.82); g.save(); g.beginPath(); g.rect(0, tp, w, bot - tp); g.clip();
    g.beginPath(); g.moveTo(a0, bot); g.lineTo(a0, tp - sw); g.lineTo((a0 + a1) / 2, bot); g.lineTo(a1, tp - sw); g.lineTo(a1, bot); g.stroke(); g.restore();   // M
    [a0, a1] = L(4.46, 5.28); g.beginPath(); g.moveTo(a0 - sw / 2, bot); g.lineTo((a0 + a1) / 2, t0); g.lineTo(a1 + sw / 2, bot); g.stroke();   // A
    g.beginPath(); g.moveTo(a0 + 0.22 * (a1 - a0), bot - 0.33 * Hh); g.lineTo(a1 - 0.22 * (a1 - a0), bot - 0.33 * Hh); g.stroke();
    [a0, a1] = L(5.99, 6.73); g.beginPath(); g.moveTo(a0, tp); g.lineTo(a0, bot);   // D
    g.moveTo(a0, t0); g.lineTo(a0 + 0.35 * (a1 - a0), t0); g.ellipse(a0 + 0.35 * (a1 - a0), (tp + bot) / 2, 0.65 * (a1 - a0), (Hh - sw) / 2, 0, -Math.PI / 2, Math.PI / 2); g.lineTo(a0, b0); g.stroke();
    const th = 0.42 * Hh, t3 = tp - 0.21 * Hh, x3 = X(7.28), r3 = X(0.21) - 0.03 * Hh;   // superscript 3
    g.lineWidth = 0.06 * Hh;
    g.beginPath(); g.ellipse(x3, t3 + th / 4, r3, th / 4, 0, -0.85 * Math.PI, 0.5 * Math.PI); g.stroke();
    g.beginPath(); g.ellipse(x3, t3 + 3 * th / 4, r3, th / 4, 0, -0.5 * Math.PI, 0.85 * Math.PI); g.stroke();
  }, 1, true);
  logo.position.set(cx, back - 5.6, deckPlate + 34 + (0.5 - (0.88 - CAP / LH / 2)) * LH);
  logo.name = 'NOMAD 3 lettering';
  // LED light bar across the front top, under the roof just behind its upper bend: a dark rail on the
  // roof and the lit diffuser below it, wider than the rail (i-001-000, i-006-010)
  // 2026-12-29 (critic round 5 item 1): under the roof just behind its front edge, behind the door's clear
  // top, and shorter than the opening: 0.66 of the base's width on the cover and 0.80 on i-006-010 (the cover's
  // camera is closer, so the far bar reads short there); drawn 0.75, an estimate between the two
  const LB = 0.75 * 2 * xin;
  named(box(enclosure, plate, cx, front + hy + 18, roofIn - 3, LB + 10, 12, 6), 'light bar rail');
  named(box(enclosure, led, cx, front + hy + 18, roofIn - 8.5, LB, 22, 5), 'light bar diffuser');
  // the door, clear and bent, with its labels: tinted sheet, bright cut edges along both sides, and a
  // light line along each bend and the sheet's outline (i-001-000, i-006-010, i-007-034)
  const door = named(new THREE.Mesh(dg.g, [acrylicEdge, acrylic]), 'door');   // extrusion groups: 0 the profile ends (the sheet's side edges), 1 the faces
  door.position.x = cx;
  door.userData.solo = true;
  enclosure.add(door);
  const doorLines = new THREE.LineSegments(new THREE.EdgesGeometry(dg.g, 40),   // 40 deg: the bends' facets draw no lines (critic round 5 item 10)

    new THREE.LineBasicMaterial({ color: 0xf4fbff, transparent: true, opacity: 0.22, depthWrite: false, toneMapped: false }));
  doorLines.name = 'door edges';
  doorLines.position.x = cx;
  enclosure.add(doorLines);
  // the door's handle: a pale block at its bottom centre, about 69 wide and 17 tall, its bottom 9 above the
  // box top (i-001-000; gone with the door open, i-013-049); 3 deep, ESTIMATE, SET BY the 19 in footprint (flush with the panels' front edges)
  // 2026-12-29 (critic round 6 item 5; i-001-000 crop): a solid block, its front face a warm mid grey (the photo's
  // 150 to 170 against the box front's 190) and its top face bright, with crisp edges. 6 deep (was 3; the most
  // that stays inside the panels' front edges, ESTIMATE, SET BY the 19 in footprint), top face 1 of the 17.
  const hY = front + dg.inset - dg.T / 2 - 3, hZ = floor + DECK + 9 + 8.5;
  const handle = on(named(box(enclosure, mat(0xa9a296, 0.55, 0.42), cx, hY, hZ - 0.5, 69, 6, 16), 'door handle'), 'door');
  on(named(box(enclosure, mat(0xf4f4f0, 0.4, 0.25), cx, hY, hZ + 8, 69, 6, 1), 'door handle'), 'door handle');
  for (const [by, bz] of dg.bends) {
    // a faint line only: the real bend is smooth and nearly invisible (i-001-000; critic round 4 item 32)
    const hl = named(cyl(enclosure, new THREE.MeshBasicMaterial({ color: 0xeef7fb, transparent: true, opacity: 0.18, depthWrite: false, toneMapped: false }), cx, front + by, floor + bz, 0.6, 2 * xin - 2, 'x', 8), 'door bend highlight');
    hl.castShadow = false;
  }
  // pictograms drawn by us, after the guide's photo (i-001-000): gears catching a hand, a face in safety
  // glasses, a hand under a blade; small warning triangles in both bars. No maker artwork.
  const tri = (g, x, y, s, fg) => {
    g.fillStyle = fg; g.beginPath(); g.moveTo(x, y - s); g.lineTo(x + s * 1.1, y + s * 0.8); g.lineTo(x - s * 1.1, y + s * 0.8); g.closePath(); g.fill();
    g.fillStyle = fg === '#ffffff' ? '#d8202a' : '#161616'; g.fillRect(x - s * 0.12, y - s * 0.45, s * 0.24, s * 0.7); g.fillRect(x - s * 0.12, y + s * 0.38, s * 0.24, s * 0.2);
  };
  const triO = (g, x, y, s, fg) => {   // outlined, with its '!' (critic round 8 item 25; i-001-000)
    g.strokeStyle = fg; g.lineWidth = s * 0.2; g.lineJoin = 'round'; g.beginPath(); g.moveTo(x, y - s); g.lineTo(x + s * 1.1, y + s * 0.8); g.lineTo(x - s * 1.1, y + s * 0.8); g.closePath(); g.stroke();
    g.fillStyle = fg; g.fillRect(x - s * 0.1, y - s * 0.4, s * 0.2, s * 0.6); g.fillRect(x - s * 0.1, y + s * 0.32, s * 0.2, s * 0.18);
  };
  const gear = (g, x, y, r, n) => {
    g.beginPath();
    for (let k = 0; k < 4 * n; k++) { const a = (k / (4 * n)) * 2 * Math.PI, rr = (k % 4 < 2) ? r : r * 0.78; g.lineTo(x + rr * Math.cos(a), y + rr * Math.sin(a)); }
    g.closePath(); g.moveTo(x + r * 0.32, y); g.arc(x, y, r * 0.32, 0, 2 * Math.PI, true); g.fill('evenodd');
  };
  const hand = (g, x, y, s, rot) => {
    g.save(); g.translate(x, y); g.rotate(rot);
    g.fillRect(-0.5 * s, -0.4 * s, s, 0.8 * s);
    for (let k = 0; k < 4; k++) g.fillRect(0.5 * s, -0.4 * s + k * 0.21 * s, 0.7 * s - Math.abs(k - 1.5) * 0.12 * s, 0.17 * s);
    g.fillRect(-0.1 * s, -0.75 * s, 0.22 * s, 0.4 * s);
    g.restore();
  };
  const warn = decal(enclosure, 720, 360, 115, 58, (g, w, h) => {
    g.fillStyle = '#d8202a'; g.fillRect(0, 0, w, 84);
    g.fillStyle = '#161616'; g.fillRect(0, 288, w, 72);
    g.fillStyle = '#ffffff'; g.font = 'bold 44px sans-serif'; g.textBaseline = 'middle'; g.textAlign = 'center';
    g.fillText('CAUTION', 105, 42); g.fillText('DANGER', 625, 42);
    g.font = 'bold 22px sans-serif'; g.fillText('ALWAYS WEAR', 365, 30); g.fillText('EYE PROTECTION', 365, 56);
    triO(g, 232, 44, 14, '#ffffff'); triO(g, 500, 44, 14, '#ffffff');
    g.fillStyle = '#ffffff'; g.font = 'bold 22px sans-serif'; g.fillText('KEEP HANDS CLEAR', 115, 312); g.fillText('OF MOVING PARTS', 115, 338);
    g.fillText('CAUTION: SHARP', 610, 312); g.fillText('OBJECTS INSIDE', 610, 338);
    g.fillStyle = '#ffffff'; g.font = 'bold 32px sans-serif'; g.fillText('WARNING', 365, 324);
    triO(g, 262, 326, 12, '#ffffff'); triO(g, 468, 326, 12, '#ffffff');
    g.fillStyle = '#161616';
    gear(g, 120, 170, 42, 9); gear(g, 178, 205, 30, 8); hand(g, 70, 222, 50, 0.35);            // gears catching a hand
    g.beginPath(); g.ellipse(365, 188, 62, 76, 0, 0, 2 * Math.PI); g.lineWidth = 9; g.strokeStyle = '#161616'; g.stroke();   // face
    g.beginPath(); g.ellipse(365, 140, 64, 40, 0, Math.PI, 2 * Math.PI); g.fill();           // hair
    g.beginPath(); g.roundRect(312, 166, 46, 30, 8); g.roundRect(372, 166, 46, 30, 8); g.fill(); g.fillRect(355, 172, 20, 7);   // glasses
    g.fillRect(338, 236, 54, 7);                                                              // mouth
    hand(g, 600, 215, 58, 0);                                                                 // a hand under a blade
    g.beginPath(); g.moveTo(640, 110); g.lineTo(672, 110); g.lineTo(662, 196); g.lineTo(648, 210); g.closePath(); g.fill();
    g.fillRect(636, 96, 40, 18);
    g.globalCompositeOperation = 'destination-in'; g.beginPath(); g.roundRect(0, 0, w, h, 30); g.fill(); g.globalCompositeOperation = 'source-over';   // rounded corners (item 25)
  }, 0.95);
  warn.position.set(cx + 139, front + dg.inset - dg.T / 2 - 0.5, floor + 101);
  warn.name = 'door warning label';
  // the maker's name as plain text (no logo artwork)
  const brand = decal(enclosure, 512, 128, 74, 18, (g, w, h) => {
    g.fillStyle = '#ffffff'; g.font = '600 84px sans-serif'; g.textBaseline = 'middle'; g.textAlign = 'left';
    g.fillText('Carbide 3D', 12, 68, 488);
  }, 0.95);
  brand.position.set(cx - 157, front + dg.inset - dg.T / 2 - 0.5, floor + 94);
  brand.name = 'door Carbide 3D logo';
  // the machine badge on the left panel's inside face near the front (i-001-000, i-030-093): dark plate with
  // rounded corners, the name, the maker's name as plain text, two small text boxes at the bottom
  const badge = decal(enclosure, 256, 340, 45, 60, (g, w, h) => {
    g.fillStyle = '#121314'; g.beginPath(); g.roundRect(0, 0, w, h, 26); g.fill();
    g.fillStyle = '#e8e8e8'; g.fillRect(14, 10, w - 28, 3); g.fillRect(14, h - 13, w - 28, 3);
    g.font = 'bold 58px sans-serif'; g.textAlign = 'center'; g.textBaseline = 'middle';
    g.fillText('NOMAD\u00B3', 128, 58, 220);
    g.font = '22px sans-serif'; g.fillText('DESKTOP CNC', 128, 112); g.fillText('MILLING MACHINE', 128, 138);
    g.font = 'bold 34px sans-serif'; g.fillText('Carbide 3D', 128, 208, 220);
    g.lineWidth = 3; g.strokeRect(22, 262, 96, 52); g.strokeRect(138, 262, 96, 52);
    for (let k = 0; k < 3; k++) { g.fillRect(30, 272 + k * 14, 70, 4); g.fillRect(146, 272 + k * 14, 70, 4); }
  });
  badge.rotation.set(Math.PI / 2, Math.PI / 2, 0);        // faces +x, text reading front to back
  badge.position.set(cx - xin + 0.3, Y(42), floor + 150);
  badge.name = 'machine badge';

  // the three plugs in the right panel's cable slot, on the steel plate at the slot's inner end (i-011-044:
  // a round plug at the top, USB-B in the middle, a round plug at the bottom; i-006-009). Drawn to the
  // panel's outer face: the cables outside it would leave the 17.5 in footprint.
  const sl = PANEL.slot, sx = cx + xin;
  named(box(enclosure, outSteel, sx - 0.75, Y((sl.y0 + sl.y1) / 2), floor + (sl.z0 + sl.z1) / 2, 1.5, sl.y1 - sl.y0 + 4, sl.z1 - sl.z0 + 8), 'slot plate');   // 2 past the slot each side (was 4): clear of the upright with the 40 slot
  // critic round 8 item 12 (p.10, i-006-009): a round metal socket, a square USB socket with a bright rim, a round power socket,
  // on the slot plate, 5 deep (sizes ESTIMATES)
  for (const [z, kind] of [[319, 'round'], [269, 'usb'], [233, 'power']]) {
    const py = Y((sl.y0 + sl.y1) / 2), pz = floor + z;
    if (kind === 'usb') {
      on(named(box(enclosure, outSteel, sx + 2.5, py, pz, 5, 14, 13), 'slot socket'), 'slot plate');
      named(box(enclosure, black, sx + 5.05, py, pz, 0.1, 10, 9), 'slot socket opening');
    } else if (kind === 'round') {
      on(named(cyl(enclosure, outSteel, sx + 2.5, py, pz, 6, 5, 'x', 24), 'slot socket'), 'slot plate');
      named(cyl(enclosure, black, sx + 5.05, py, pz, 2.4, 0.1, 'x', 20), 'slot socket opening');
    } else {
      on(named(cyl(enclosure, black, sx + 2.5, py, pz, 5.5, 5, 'x', 24), 'slot socket'), 'slot plate');
      named(cyl(enclosure, steel, sx + 5.1, py, pz, 1.1, 0.2, 'x', 10), 'slot socket opening');
    }
  }
  // the spindle and X cables leave the chain's fixed end at its back, pass over the back plate and under the
  // top bar, and drop behind the plate to the deck (critic round 5 item 4; i-001-000, i-006-010: nothing goes
  // over the upright, the sleeve shows only below the lower rod, by the back panel). Sleeve 10 thick
  // (i-013-049, 15 px at 0.658); its path behind the plate an estimate.
  // critic round 7 item 24 (i-001-000; x-023-074, guide p.22): from the chain's fixed end it runs behind the back
  // plate, curves out below it, hugs the right post's inner face and drops into the deck's rear corner cut-out.
  // Path an ESTIMATE.
  const XI = cx + UP.x - UP.w / 2, rodLo = AX.rods[0] * UP.h + floor + DECK, rodHi = AX.rods[1] * UP.h + floor + DECK, dkz = floor + DECK;
  const run = [[XI - 5, 118.6, rodHi + 16], [XI - 22, 119, rodHi - 14], [XI - 26, 117, rodLo + 10], [XI - 9, 118, rodLo - 24], [XI - 5.5, 118, dkz + 30],
    [XI - 5, 124, dkz + 8], [XI - 4, 136, dkz - 4], [XI - 4, 138, dkz - 16]].map(([x, y, z]) => new THREE.Vector3(x, y, z));   // it follows the right post (round 6)
  named(addMesh(enclosure, new THREE.TubeGeometry(new THREE.CatmullRomCurve3(run, false, 'centripetal'), 48, 5, 10), black, 0, 0, 0), 'right upright cable');

  // ---------------------------------------------------------------- X drag chain (follows the carriage)
  // fixed at the right on the tray above the top rod, its lower run goes left to a bend and the upper
  // run comes back to the carriage (i-001-000, i-007-035); the bend moves at half the carriage's speed
  // the runs carry a link pattern, 10 mm a link (i-001-000: linked chain; pitch an estimate)
  const linkMat = () => {
    const c = canvasTex(32, 16), g = c.g;
    g.fillStyle = '#17181a'; g.fillRect(0, 0, 32, 16);
    g.fillStyle = '#26282b'; g.fillRect(3, 2, 26, 12);   // the link's flat side plate (round 8 item 10)
    g.fillStyle = '#45474b'; for (const x of [0, 32]) { g.beginPath(); g.arc(x, 8, 4, 0, 2 * Math.PI); g.fill(); }   // its pivots at the joints
    c.tx.wrapS = THREE.RepeatWrapping;
    return new THREE.MeshStandardMaterial({ color: 0xffffff, map: c.tx, metalness: 0.1, roughness: 0.7 });
  };
  const lower = named(addMesh(chain, new THREE.BoxGeometry(1, 20, 12), linkMat(), 0, chainY, chainZ[0]), 'X chain lower run');
  const upper = named(addMesh(chain, new THREE.BoxGeometry(1, 20, 12), linkMat(), 0, chainY, chainZ[1]), 'X chain upper run');
  const bendR = (chainZ[1] - chainZ[0]) / 2;
  // critic round 8 item 10 (i-001-000): the bend is flat angular links on round pivots, not a ribbed hose. Links 20 wide
  // and 12 deep as the runs, each as long as the chord at the inner face so they meet there and open at the outer
  // (round 8 follow-up, i-001-000): the links overlap at each pivot, so the outer edge reads nearly continuous. Each link
  // 1.4 times the pivot spacing with round ends (r 6); they alternate outer side plates (2 thick, y 8 to 10 each side) and
  // an inner body 16 wide, so neighbours overlap in side view and meet at faces; a pivot on each overlap
  const bend = new THREE.Group(); bend.position.set(0, chainY, (chainZ[0] + chainZ[1]) / 2); chain.add(bend);
  const NL = Math.max(4, Math.round(Math.PI * bendR / 10)), linkBlack = mat(0x17181a, 0.1, 0.7), pivot = mat(0x45474b, 0.3, 0.5);
  const pitch = 2 * bendR * Math.sin(Math.PI / (2 * NL)), LL = 1.4 * pitch;
  const linkGeo = (w) => {
    const r = 6, a = LL / 2 - r, sh = new THREE.Shape();
    sh.moveTo(-a, -r); sh.lineTo(a, -r); sh.absarc(a, 0, r, -Math.PI / 2, Math.PI / 2, false); sh.lineTo(-a, r); sh.absarc(-a, 0, r, Math.PI / 2, 3 * Math.PI / 2, false);
    const g = new THREE.ExtrudeGeometry(sh, { depth: w, bevelEnabled: false, curveSegments: 10 });
    g.rotateX(Math.PI / 2);   // shape's y to z; extrusion along -y
    return g;
  };
  const innerLink = linkGeo(16), plateLink = linkGeo(2);
  for (let i = 0; i < NL; i++) {
    const th = Math.PI / 2 + (i + 0.5) * Math.PI / NL, x = bendR * Math.cos(th), z = bendR * Math.sin(th);
    for (const y0 of (i % 2 ? [8, -8] : [8])) {   // extrusion runs from y0 down by the depth
      const lk = named(addMesh(bend, i % 2 ? plateLink : innerLink, linkBlack, x, i % 2 ? (y0 > 0 ? 10 : -8) : 8, z), 'X chain bend');
      lk.rotation.y = -th - Math.PI / 2;
    }
  }
  for (let j = 0; j <= NL; j++) {
    const th = Math.PI / 2 + j * Math.PI / NL;
    for (const sy of [-1, 1]) named(cyl(bend, pivot, bendR * Math.cos(th), sy * 10.2, bendR * Math.sin(th), 2.6, 0.4, 'y', 14), 'X chain pivot');
  }
  function placeChain(x) {
    const c = x + 6, b = (chainF + c - chainL) / 2;      // carriage end, and the bend between the runs
    lower.scale.x = chainF - b; lower.position.x = (chainF + b) / 2;
    upper.scale.x = c - b; upper.position.x = (c + b) / 2;
    lower.material.map.repeat.x = Math.max(1, (chainF - b) / 10);
    upper.material.map.repeat.x = Math.max(1, (c - b) / 10);
    bend.position.x = b;
  }

  if (!info.noBatch) for (const g of [base, table, carriage, slide, spindle, enclosure]) batch(g);
  // the inside is lit by the machine's own light bar: no hard shadow of the panels or the gantry lies on
  // the deck or the wasteboard in any photo (i-001-000, i-013-049). The app's one sun would put the side
  // panels' shadow there, so the deck, table and wasteboard take no shadows; the panels still cast theirs
  // on the floor.
  for (const g of [base, table]) g.traverse(o => { if (o.isMesh && (o.material === stainless || o.material === deckSteel || o.material === mdf || (g === table && o.material === alu))) o.receiveShadow = false; });

  // ---------------------------------------------------------------- motion
  let tip = [NaN, NaN, NaN];
  function setTip(pt) {
    const [x, y, z] = pt.map(Number);
    tip = [x, y, z];
    table.position.y = -y;
    carriage.position.x = x;
    slide.position.z = z;
    placeChain(x);
    placeCable(z);
  }
  setTip([-tr.X / 2, -tr.Y / 2, -tr.Z * 0.4]);
  return {
    root, dims: d, table, carriage, slide, spindle, chain, setTip, setTool,
    workOffset: () => [0, -tip[1], 0],
    toolWorld: () => [tip[0], 0, tip[2]],
    parts: { base, table, carriage, slide, spindle, enclosure, chain },
    // for the assembly check (twin/qa/assembly.mjs, docs/machines/PROCESS.md): each axis's guide and its
    // drive from motor to the moving part
    assembly: {
      guides: { X: ['X rod'], Y: ['Y rod'], Z: ['Z rail (HG15)'] },
      // the Z blocks are HG15 recirculating-ball blocks: their balls run in the rail's side grooves, so a
      // block cannot lift off its rail either way; drawn as boxes on the rail's face, which cannot show that
      captive: { Z: 'HG15 profile rail block (SOURCES.md "Z rails", i-016-056)' },
      drives: {
        X: ['X stepper', 'X motor shaft', 'X coupler', 'X lead screw', 'X nut block'],
        Y: ['Y stepper', 'Y coupler', 'Y lead screw', 'Y nut block'],
        Z: ['Z stepper', 'Z motor shaft', 'Z coupler', 'Z lead screw', 'Z nut block'],
      },
    },
    state: () => ({ tip: tip.slice() }),
  };
}
