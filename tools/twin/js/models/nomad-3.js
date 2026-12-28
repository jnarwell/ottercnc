// The Carbide 3D Nomad 3 as a three.js model: an enclosed desktop mill. The base and its aluminium
// deck with the two slots the table's carriage runs in; the table (moves in Y) with the 8 x 8 in MDF
// wasteboard; two aluminium uprights carrying the X axis (two round rods and a lead screw, motor at
// the right); the X carriage (moves in X); the Z slide on its HG15 rails with the spindle and its
// motor on top (moves in Z); the BitSetter pin; the side panels with their windows, the acrylic
// door, the tinted roof and the lit back panel. A picture of the machine, not its collision model.
//
// Carbide 3D publishes no Nomad CAD (docs/machines/nomad-3/SOURCES.md), so this is built from the
// vendor's numbers: cutting area 8 x 8 x 3 in, footprint 17.5 x 19 x 17 in (shop page); wasteboard
// 8 x 8 x 1/2 in (Getting Started Guide); table plate 203.2 mm square, hole square 177.8 mm (Carbide's
// Nomad table drawing, 2015; staff: the Nomad 3 table is the same apart from its thickness). The
// placement of parts is read off Carbide's own product photos scaled by the 17 in height, so those
// sizes are estimates (each marked below).
//
// Frames (mm): machine home is 0 on every axis at back-right-top, travel negative, Z up. The spindle
// moves in X and Z; the table moves in Y ("The table is your Y-Axis and it moves forward and
// backward", Getting Started Guide), so the spindle's axis stays at world y = 0 and the table
// carries the machine frame: workOffset() = (0, -Y, 0). At home the table is at the front and the
// spindle over its back-right corner (Guide, Step 3).
import * as THREE from '../../vendor/three.module.js';
import { mat, addMesh, box, cyl, batch } from '../machine3d.js';

export const id = 'nomad-3';

const IN = 25.4;
const SPEC = {
  travel: [8 * IN, 8 * IN, 3 * IN],          // cutting area 8 x 8 x 3 in
  foot: [17.5 * IN, 19 * IN, 17 * IN],       // footprint X, Y, Z
  table: 203.2, holeSquare: 177.8,           // the 2015 table drawing (12.70 + 177.80 + 12.70)
  waste: [8 * IN, 8 * IN, 0.5 * IN],         // MDF wasteboard
  rod: 20,                                   // X rods: '20mm linear bearings' (883 Pro page; unchanged on the Nomad 3)
};
// Estimates, read off Carbide's front photo of the Nomad 3 (shop image front.jpg, 0.64 mm per pixel
// from the 17 in height), heights above the feet: deck top 64, table top 90, X rods 256 and 343, X
// screw 300; uprights 146 to 171 mm either side of the centre; door's chamfer from 290 mm up to
// the roof 110 mm behind the front. Table thickness not published ('Thicker machine table'): 12.7.
const PH = { deck: 64, tableTop: 90, rods: [256, 343], screw: 300, upright: [146, 171], doorKnee: 290, roofSet: 110 };
const TABLE_T = 12.7, PANEL_T = 12.7;
// The spindle's axis from the front of the enclosure (photo estimate): 260 mm.
const SPINDLE_FROM_FRONT = 260;

/** Frame dimensions for this travel (mm). The bed (wasteboard top) is 10 mm above the bottom of Z
 *  travel, where the simulator puts it when the maker publishes no table height (simmachine/layout.py). */
export function dims(travel = {}, info = {}) {
  const tx = +travel.X || SPEC.travel[0], ty = +travel.Y || SPEC.travel[1], tz = +travel.Z || SPEC.travel[2];
  const [width, depth, height] = SPEC.foot;
  const deck = -tz + 10;                                   // wasteboard top
  const floor = deck - SPEC.waste[2] - PH.tableTop;        // the table top is the wasteboard's underside
  const top = floor + height;
  const cx = -tx / 2, front = -SPINDLE_FROM_FRONT, back = front + depth;
  return {
    kind: 'router', model: 'Nomad 3', id, travel: { X: tx, Y: ty, Z: tz },
    width, depth, height, front, back, deck, floor, top, cx, cy: front + depth / 2,
    deckPlate: floor + PH.deck, tableTop: floor + PH.tableTop,
    moving: 'table-y',
    movingTable: 'Y', // the axis that moves the table, not the tool (same key as the 3018; the jog pad reads it)
    frame: { c: [cx, front + depth / 2 - 20, (floor + top) / 2 - 20], r: 0.5 * Math.hypot(width, depth, height) },
    span: Math.max(width, depth, height),
  };
}

function panelGeometry(front, back, floor, top) {
  // side panel profile in (y, z): full height at the back, the front edge rises to the door's knee,
  // then the chamfer runs back to the roof; a rounded window is cut through (Carbide's photos)
  const s = new THREE.Shape();
  const knee = floor + PH.doorKnee, set = front + PH.roofSet;
  s.moveTo(front, floor);
  s.lineTo(back, floor);
  s.lineTo(back, top);
  s.lineTo(set, top);
  s.lineTo(front, knee);
  s.lineTo(front, floor);
  const w = new THREE.Path(), r = 18;
  const y0 = front + 70, y1 = back - 70, z0 = floor + 95, z1 = floor + 330;
  w.moveTo(y0 + r, z0); w.lineTo(y1 - r, z0); w.quadraticCurveTo(y1, z0, y1, z0 + r);
  w.lineTo(y1, z1 - r); w.quadraticCurveTo(y1, z1, y1 - r, z1);
  w.lineTo(y0 + 40, z1); w.lineTo(y0, z1 - 40); w.lineTo(y0, z0 + r); w.quadraticCurveTo(y0, z0, y0 + r, z0);
  s.holes.push(w);
  const g = new THREE.ExtrudeGeometry(s, { depth: PANEL_T, bevelEnabled: false, curveSegments: 4 });
  // shape (u, v, extrude) -> world (extrude, u, v): a cyclic permutation, so normals stay outward
  g.applyMatrix4(new THREE.Matrix4().set(0, 0, 1, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1));
  return g;
}

export function build(travel = {}, info = {}) {
  const d = dims(travel, info);
  const { cx, front, back, width, deck, floor, top, deckPlate, tableTop } = d;
  const tr = d.travel;
  const root = new THREE.Group(), base = new THREE.Group(), table = new THREE.Group(), carriage = new THREE.Group(),
    slide = new THREE.Group(), spindle = new THREE.Group(), enclosure = new THREE.Group();
  root.name = 'Carbide 3D Nomad 3';
  base.name = 'Base, deck, uprights and X axis';
  table.name = 'Table and wasteboard (moves in Y)';
  carriage.name = 'X carriage (moves in X)';
  slide.name = 'Z slide (moves in Z)';
  spindle.name = '130 W spindle';
  enclosure.name = 'Enclosure';
  root.add(base, table, carriage, enclosure);
  carriage.add(slide);
  slide.add(spindle);

  const alu = mat(0xc9ced4, 0.7, 0.32), brushed = mat(0xb9bec4, 0.75, 0.3), dark = mat(0x1a1c1f, 0.2, 0.6),
    steel = mat(0xd5d9de, 0.9, 0.2), screwMat = mat(0xaab1b8, 0.85, 0.28), motorMat = mat(0x16181b, 0.3, 0.55),
    mdf = mat(0xc4a17a, 0.02, 0.9), slot = mat(0x0c0d0f, 0.1, 0.8), hdpe = mat(0x4a474e, 0.05, 0.75),
    glow = mat(0xf4f5f6, 0.0, 0.6), blue = mat(0x3b7ddd, 0.2, 0.4), green = mat(0x3f9a3c, 0.1, 0.5);
  glow.emissive = new THREE.Color(0x8a8d90);
  const glass = new THREE.MeshStandardMaterial({ color: 0xd8e6ee, transparent: true, opacity: 0.1, roughness: 0.05, depthWrite: false, side: THREE.DoubleSide });
  const tint = new THREE.MeshStandardMaterial({ color: 0x2b2d31, transparent: true, opacity: 0.55, roughness: 0.2, depthWrite: false, side: THREE.DoubleSide });

  const xin = width / 2 - PANEL_T;                      // inside the side panels
  const midY = (front + back) / 2;

  // ---------------------------------------------------------------- base and deck (still)
  box(base, alu, cx, midY - 10, (floor + deckPlate) / 2, 2 * xin, back - front - 40, deckPlate - floor - 4);
  box(base, brushed, cx, front + 2, (floor + deckPlate) / 2, 2 * xin, 4, deckPlate - floor);   // front fascia
  box(base, alu, cx, midY - 10, deckPlate - 2, 2 * xin, back - front - 40, 4);                // deck plate
  cyl(base, blue, cx + xin - 60, front - 0.5, floor + 28, 7, 2, 'y', 20);                    // power switch ring
  cyl(base, brushed, cx + xin - 60, front - 1, floor + 28, 5, 2, 'y', 20);
  // the two slots the table's carriage runs in (Y rail and screw below the deck, not drawn)
  for (const s of [-1, 1]) box(base, slot, cx + s * 55, 0, deckPlate + 0.2, 14, tr.Y + 40, 0.6);
  // BitSetter pin, right of the table (reached with travel beyond the 8 in cutting area)
  cyl(base, steel, 12, 0, deckPlate + 22, 6, 44, 'z', 20);
  box(base, green, cx + xin - 25, front + 45, deckPlate + 12, 30, 26, 24);                   // probe connector block

  // uprights and the X axis between them
  const upY0 = 55, upY1 = 125, upTop = floor + 400;
  for (const s of [-1, 1]) {
    const x = cx + s * (PH.upright[0] + PH.upright[1]) / 2;
    box(base, alu, x, (upY0 + upY1) / 2, (deckPlate + upTop) / 2, PH.upright[1] - PH.upright[0], upY1 - upY0, upTop - deckPlate);
  }
  const span = 2 * PH.upright[0];
  for (const zr of PH.rods) cyl(base, steel, cx, 70, floor + zr, SPEC.rod / 2, span, 'x', 24);
  cyl(base, screwMat, cx, 70, floor + PH.screw, 4, span, 'x', 12);
  for (let k = 0; k < 40; k++) cyl(base, steel, cx - span / 2 + 6 + k * (span - 12) / 40, 70, floor + PH.screw, 4.3, 1, 'x', 10);
  const mx = cx + PH.upright[1] + 30;   // X motor outside the right upright, inside the panel
  box(base, motorMat, Math.min(mx, cx + xin - 25), 90, floor + PH.screw, 42, 42, 42);

  // ---------------------------------------------------------------- table (moves in Y)
  // machine frame at Y = 0: the table covers machine x -203.2..0, y -203.2..0
  const tcx = -tr.X / 2, tcy = -tr.Y / 2;
  box(table, alu, tcx, tcy, tableTop - TABLE_T / 2, SPEC.table, SPEC.table, TABLE_T);
  for (const sx of [-1, 1]) for (const sy of [-1, 1]) cyl(table, dark, tcx + sx * SPEC.holeSquare / 2, tcy + sy * SPEC.holeSquare / 2, tableTop + 0.2, 2.5, 0.4, 'z', 12);
  box(table, mdf, tcx, tcy, deck - SPEC.waste[2] / 2, SPEC.waste[0], SPEC.waste[1], SPEC.waste[2]);
  for (const s of [-1, 1]) box(table, alu, tcx + s * 55, tcy, (deckPlate + tableTop - TABLE_T) / 2, 12, 60, tableTop - TABLE_T - deckPlate + 6);

  // ---------------------------------------------------------------- X carriage (moves in X)
  const cz0 = floor + PH.rods[0] - 25, cz1 = floor + PH.rods[1] + 25;
  box(carriage, alu, 0, 70, (cz0 + cz1) / 2, 80, 50, cz1 - cz0);               // bearing block around the rods
  box(carriage, alu, 0, 34, (cz0 + cz1) / 2 + 10, 80, 22, cz1 - cz0 + 20);      // Z backplate
  for (const sx of [-26, 26]) box(carriage, steel, sx, 19, (cz0 + cz1) / 2 + 10, 15, 8, cz1 - cz0);   // HG15 rails
  box(carriage, motorMat, 0, 34, cz1 + 40, 42, 42, 40);                          // Z motor
  cyl(carriage, screwMat, 0, 18, (cz0 + cz1) / 2, 4, cz1 - cz0, 'z', 12);       // Z lead screw

  // ---------------------------------------------------------------- Z slide and spindle (moves in Z)
  box(slide, alu, 0, 8, 80, 76, 14, 110);                                         // slide plate on the rail blocks
  box(slide, alu, 0, -4, 80, 56, 34, 110);                                        // spindle housing
  cyl(slide, brushed, 0, -4, 152, 30, 14, 'z', 32);                              // pulley cover
  cyl(slide, motorMat, 0, -4, 190, 28, 60, 'z', 32);                             // spindle motor (BLDC)
  cyl(slide, brushed, 0, -4, 226, 28.5, 12, 'z', 32);
  // spindle nose and ER-11 nut; the tool tip is the spindle group's origin
  cyl(spindle, brushed, 0, 0, 28, 11, 16, 'z', 24);
  cyl(spindle, dark, 0, 0, 22, 9.5, 8, 'z', 6);
  const toolGroup = new THREE.Group();
  spindle.add(toolGroup);
  function setTool(tool) {
    toolGroup.clear();
    const dia = tool && tool.dia > 0 ? Math.min(7, tool.dia) : 3.175;   // ER-11, 7 mm max cutter
    if (tool && tool.kind === 'vee') {
      const angle = ((tool.angle || 90) * Math.PI) / 180;
      const len = Math.max(1, Math.min(8, dia / 2 / Math.tan(angle / 2)));
      cyl(toolGroup, screwMat, 0, 0, (len + 18) / 2, dia / 2, 18 - len, 'z', 16);
      const cone = new THREE.ConeGeometry(dia / 2, len, 20);
      cone.rotateX(-Math.PI / 2);
      addMesh(toolGroup, cone, steel, 0, 0, len / 2);
    } else {
      cyl(toolGroup, screwMat, 0, 0, 12, dia / 2, 12, 'z', 16);
      cyl(toolGroup, steel, 0, 0, 3, dia / 2, 6, 'z', 16);
    }
  }
  setTool(null);

  // ---------------------------------------------------------------- enclosure (still)
  for (const s of [-1, 1]) {
    const m = addMesh(enclosure, panelGeometry(front, back, floor, top), hdpe, 0, 0, 0);
    m.position.x = s < 0 ? cx - width / 2 : cx + width / 2 - PANEL_T;
    const win = new THREE.Mesh(new THREE.PlaneGeometry(back - front - 140, 235), glass);   // side window (acrylic)
    win.rotation.y = Math.PI / 2;
    win.rotation.x = Math.PI / 2;
    win.position.set(cx + s * (width / 2 - PANEL_T / 2), midY, floor + 212);
    enclosure.add(win);
  }
  box(enclosure, glow, cx, back - 18, (deckPlate + top) / 2, 2 * xin, 6, top - deckPlate);   // lit back panel
  const roof = new THREE.Mesh(new THREE.BoxGeometry(2 * xin, back - front - PH.roofSet, 5), tint);
  roof.position.set(cx, (front + PH.roofSet + back) / 2, top - 2.5);
  enclosure.add(roof);
  // the door: a vertical pane from the fascia to the knee, then the slope to the roof
  const knee = floor + PH.doorKnee;
  const pane = new THREE.Mesh(new THREE.PlaneGeometry(2 * xin, knee - deckPlate), glass);
  pane.rotation.x = Math.PI / 2;
  pane.position.set(cx, front + 1, (knee + deckPlate) / 2);
  enclosure.add(pane);
  const slopeLen = Math.hypot(PH.roofSet, top - knee);
  const slope = new THREE.Mesh(new THREE.PlaneGeometry(2 * xin, slopeLen), glass);
  slope.rotation.x = Math.PI / 2 - Math.atan2(PH.roofSet, top - knee);
  slope.position.set(cx, front + PH.roofSet / 2, (knee + top) / 2);
  enclosure.add(slope);
  box(enclosure, brushed, cx, front + PH.roofSet, top - 6, 2 * xin, 8, 10);     // door hinge rail, where the roof starts

  for (const g of [base, table, carriage, slide, spindle, enclosure]) batch(g);

  // ---------------------------------------------------------------- motion
  let tip = [NaN, NaN, NaN];
  function setTip(pt) {
    const [x, y, z] = pt.map(Number);
    tip = [x, y, z];
    table.position.y = -y;
    carriage.position.x = x;
    slide.position.z = z;
  }
  setTip([-tr.X / 2, -tr.Y / 2, -tr.Z * 0.4]);
  return {
    root, dims: d, table, carriage, slide, spindle, setTip, setTool,
    workOffset: () => [0, -tip[1], 0],
    toolWorld: () => [tip[0], 0, tip[2]],
    parts: { base, table, carriage, slide, spindle, enclosure },
    state: () => ({ tip: tip.slice() }),
  };
}
