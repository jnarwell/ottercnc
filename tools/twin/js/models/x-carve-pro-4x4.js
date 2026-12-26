// The Inventables X-Carve Pro (4x4 and 4x2) as a three.js model: base (two Y axes, five
// crossmembers, T-slot wasteboard), gantry (moves in Y), X carriage, Z slide with the covered
// VFD spindle and dust shoe, and the two drag chains. A picture of the machine, not its
// collision model.
//
// Geometry source: no X-Carve Pro CAD is published (docs/machines/x-carve-pro-4x4/SOURCES.md).
// Overall sizes are Inventables' published figures: footprint 65.75 x 55.75 x 25 in (4x4; the
// 4x2 is 31.6 in deep), gantry clearance 5 in, the gantry's Y1 end 8 in (200 mm) past the rear
// at the back of travel, motors at the rear, Y guide rails on the outside, two rails on X and Z
// (xcarvepro.inventables.com/4x4 steps 1-9, inventables.com/pages/x-carve-tech-specs). Section
// sizes (Y axis, beam, risers, spindle cover, crossmembers) are read off the assembly guide's
// photos scaled to that footprint, so they are estimates, as is the wasteboard's height. The beam's
// face (rails at its top and bottom edges, screw in a channel), the riser heads, the chain routes
// and the boxy spindle cover follow the 4x4 overview photo (xcarvepro.inventables.com/4x4 step 1).
//
// Machine coordinates as the control reports them: 0 at the back-right-top on every axis,
// travel negative (the X-Carve Pro homes to the front-left, MPos -1217.2,-1217.2,-2 on the 4x4,
// which is the same frame). A gantry machine: the tool moves, workOffset() is zero.
import * as THREE from '../../vendor/three.module.js';
import { mat, addMesh, box, cyl, batch, canvasTex } from '../machine3d.js';

export const id = 'x-carve-pro-4x4';

const IN = 25.4;
const SPEC = { travel: [48 * IN, 48 * IN], footprint: [65.75 * IN, 55.75 * IN], height: 25 * IN, clearance: 5 * IN, y1Overhang: 200 };
const DECK = -110; // wasteboard top: the tip at Z 0 sits 110 mm above it (Z work area 4 in = 101.6 mm, plus room)
const Y_AXIS = { w: 90, h: 100, top: DECK + 20 }; // the Y axis extrusion, its top a little above the board
const BEAM = { front: 135, depth: 110, h: 170 }; // X beam: front face 135 mm behind the spindle axis
const FLOOR = DECK - (SPEC.height - 500); // feet on the table: 635 mm overall to the Z motor top at Z 0

/** Frame dimensions for this travel (mm): the 4x4's footprint, less the travel difference. */
export function dims(travel = {}, info = {}) {
  const tx = +travel.X || SPEC.travel[0], ty = +travel.Y || SPEC.travel[1], tz = +travel.Z || 165.1;
  const width = tx + (SPEC.footprint[0] - SPEC.travel[0]);
  const depth = ty + (SPEC.footprint[1] - SPEC.travel[1]); // 4x2: 609.6 + 196.9 = 806.5 (spec 31.6 in = 802.6)
  const cx = -tx / 2, cy = -ty / 2;
  const front = cy - depth / 2;
  const railX = width / 2 - 121; // Y axis centre from the machine's centre line: risers outboard reach the footprint
  const top = FLOOR + SPEC.height;
  return {
    kind: 'router', model: id, travel: { X: tx, Y: ty, Z: tz }, width, depth, front, back: front + depth, cx, cy,
    deck: DECK, floor: FLOOR, top, railX,
    gap: 2 * railX - Y_AXIS.w, // between the Y axes, assembled (the guide spaces them 56 in apart before sliding Y2 in)
    bed: { x: 2 * railX - Y_AXIS.w - 16, y: ty + 150 },
    frame: { c: [cx, cy + 40, DECK + 120], r: 0.46 * Math.hypot(width, depth + SPEC.y1Overhang, SPEC.height) },
    span: Math.max(width, depth + SPEC.y1Overhang),
    info,
  };
}

export function build(travel = {}, info = {}) {
  const d = dims(travel, info);
  const root = new THREE.Group(), base = new THREE.Group(), gantry = new THREE.Group(),
    carriage = new THREE.Group(), slide = new THREE.Group(), spindle = new THREE.Group();
  root.name = 'Inventables X-Carve Pro';
  base.name = 'Y axes, crossmembers and wasteboard';
  gantry.name = 'Gantry (Y)';
  carriage.name = 'X carriage';
  slide.name = 'Z slide';
  spindle.name = '1.5 kW spindle';
  root.add(base, gantry);
  gantry.add(carriage);
  carriage.add(slide);
  slide.add(spindle);

  const black = mat(0x1d2025, 0.25, 0.55), satin = mat(0x2a2e34, 0.3, 0.48), dark = mat(0x111316, 0.1, 0.7),
    rail = mat(0xb9c0c8, 0.8, 0.28), steel = mat(0x9aa3ad, 0.75, 0.33), screw = mat(0xc9ced4, 0.85, 0.25),
    chainMat = mat(0x16181b, 0.05, 0.8), silver = mat(0xa9b0b8, 0.7, 0.35), mdfEdge = mat(0xb08a5e, 0.02, 0.9);
  const { cx, cy, front, back, railX, deck, floor } = d;
  const sides = [-1, 1]; // -1: Y1 (left, carries the Y drag chain), +1: Y2 (right)

  // ---------------------------------------------------------------- base
  const yLen = d.depth - 40; // extrusion, between the end caps
  for (const s of sides) {
    const x = cx + s * railX;
    box(base, black, x, cy, Y_AXIS.top - Y_AXIS.h / 2, Y_AXIS.w, yLen, Y_AXIS.h);
    box(base, satin, x - s * (Y_AXIS.w / 2 + 0.6), cy, Y_AXIS.top - 50, 1.2, yLen - 10, 60); // inner cover
    box(base, rail, x + s * (Y_AXIS.w / 2 + 8), cy, Y_AXIS.top - 35, 16, yLen - 20, 20); // linear guide on the outside face
    box(base, screw, x - s * 12, cy, Y_AXIS.top - 18, 25, yLen - 30, 25); // 25 mm ball screw
    for (const [y, dir] of [[front + 20, -1], [back - 20, 1]]) {
      box(base, black, x, y, Y_AXIS.top - 60, Y_AXIS.w + 20, 40, 200); // end caps: above the axis top and well below it
      box(base, satin, x, y + dir * 20.5, Y_AXIS.top - 60, Y_AXIS.w + 10, 1, 188);
    }
    // the Y motor hangs under the rear end, belted up to the screw (34:18)
    box(base, dark, x, back - 70, Y_AXIS.top - Y_AXIS.h - 40, 62, 62, 80);
    box(base, black, x, back - 45, Y_AXIS.top - Y_AXIS.h - 12, 70, 110, 24);
  }
  // five crossmembers on 12 in (approx) spacing, feet on the outer and middle ones
  const cmTop = deck - 19, cmH = 60;
  for (let i = 0; i < 5; i++) {
    const y = front + 70 + (i * (d.depth - 140)) / 4;
    box(base, satin, cx, y, cmTop - cmH / 2, 2 * railX - Y_AXIS.w, 50, cmH);
    if (i % 2 === 0) for (const s of sides) {
      const fx = cx + s * (railX - 120);
      cyl(base, steel, fx, y, (floor + cmTop - cmH) / 2, 8, cmTop - cmH - floor);
      cyl(base, dark, fx, y, floor + 4, 22, 8);
    }
  }
  // T-slot clamp bars along the front and back
  for (const [y, dir] of [[front + 40, -1], [back - 40, 1]]) {
    box(base, black, cx, y + dir * 12, cmTop - 10, 2 * railX - Y_AXIS.w, 24, 20);
    for (let k = -10; k <= 10; k++) cyl(base, silver, cx + k * ((2 * railX - 140) / 20), y + dir * 24.5, cmTop - 10, 3.5, 1, 'y', 10);
  }
  // wasteboard: two MDF panels, their faces 0.5 mm apart in height so they never share a depth
  const holes = canvasTex(512, 512), g = holes.g;
  g.fillStyle = '#d8b48a';
  g.fillRect(0, 0, 512, 512);
  let seed = 41;
  const rand = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  for (let i = 0; i < 9000; i++) { g.fillStyle = rand() > 0.5 ? '#c9a3784a' : '#e8c79c40'; g.fillRect(rand() * 512, rand() * 512, 2, 1); }
  g.fillStyle = '#5b4632';
  for (let i = 0; i < 8; i++) for (let j = 0; j < 8; j++) { g.beginPath(); g.arc(32 + 64 * i, 32 + 64 * j, 3.2, 0, 7); g.fill(); }
  holes.tx.wrapS = holes.tx.wrapT = THREE.RepeatWrapping;
  const panelY = d.bed.y / 2;
  for (const k of [0, 1]) {
    const tx = holes.tx.clone();
    tx.needsUpdate = true;
    tx.repeat.set(d.bed.x / 512, panelY / 512);
    const top = deck - k * 0.5;
    const py = cy - d.bed.y / 4 + k * (d.bed.y / 2);
    box(base, mdfEdge, cx, py, top - 10, d.bed.x, panelY - 2, 19.5);
    addMesh(base, new THREE.PlaneGeometry(d.bed.x, panelY - 2), new THREE.MeshStandardMaterial({ map: tx, roughness: 0.93 }), cx, py, top + 0.3);
  }

  // ---------------------------------------------------------------- gantry (moves in Y; origin at the spindle axis)
  const beamBot = deck + SPEC.clearance, beamZ = beamBot + BEAM.h / 2, beamY = BEAM.front + BEAM.depth / 2;
  const beamLen = 2 * (railX + Y_AXIS.w / 2 + 44); // riser to riser
  const beamTop = beamBot + BEAM.h, chZ = beamTop - 62; // screw channel centre
  box(gantry, black, cx, beamY, beamZ, beamLen, BEAM.depth, BEAM.h);
  // the top above the front face: a slope rising to the back (it carries the name), flat behind
  const bevel = new THREE.Shape([[0, 0], [BEAM.depth, 0], [BEAM.depth, 30], [40, 30], [0, 8]].map(([y, z]) => new THREE.Vector2(y, z)));
  const bevelGeo = new THREE.ExtrudeGeometry(bevel, { depth: beamLen, bevelEnabled: false });
  bevelGeo.applyMatrix4(new THREE.Matrix4().set(0, 0, 1, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1)); // profile (y, z), extruded along x
  addMesh(gantry, bevelGeo, black, cx - beamLen / 2, BEAM.front, beamTop);
  box(gantry, dark, cx, BEAM.front + 3, chZ, beamLen - 60, 6.2, 40); // the channel the screw runs in
  cyl(gantry, steel, cx, BEAM.front + 8, chZ, 12.5, beamLen - 160, 'x', 10); // the 25 mm screw, mostly sunk in the channel
  for (const z of [beamTop - 22, beamBot + 16]) {
    box(gantry, rail, cx, BEAM.front - 6, z, beamLen - 120, 12, 15); // linear guide, flush along the edge
    for (let k = 0; k < 24; k++) cyl(gantry, dark, cx - (beamLen - 160) / 2 + k * ((beamLen - 160) / 23), BEAM.front - 12.2, z, 3, 0.6, 'y', 8);
  }
  const plaque = canvasTex(1024, 96);
  plaque.g.fillStyle = '#8d939a'; plaque.g.font = 'italic 600 58px sans-serif'; plaque.g.textAlign = 'right'; plaque.g.fillText('X-CARVE Pro', 1000, 68);
  const slope = Math.atan2(22, 40);
  const label = addMesh(gantry, new THREE.PlaneGeometry(300, 22), new THREE.MeshBasicMaterial({ map: plaque.tx, transparent: true }),
    cx + railX - 200, BEAM.front + 20 - 0.6 * Math.sin(slope), beamTop + 19 + 0.6 * Math.cos(slope)); // on the slope above the top rail
  label.rotation.x = slope;
  for (const s of sides) {
    const x = cx + s * railX;
    // Y carriage: two guide blocks and the adapter plate on the outside rail
    for (const dy of [-45, 45]) box(gantry, steel, x + s * (Y_AXIS.w / 2 + 24), beamY + dy, Y_AXIS.top - 35, 20, 60, 44);
    box(gantry, silver, x + s * (Y_AXIS.w / 2 + 39), beamY, Y_AXIS.top - 35, 10, 170, 80); // adapter plate
    // riser: a solid column whose head wraps the beam end (taller than the beam, forward of the rails),
    // stepping back below the beam into a leg that drops outside the Y axis to the carriage plate
    const rLo = Y_AXIS.top - 75, xo = x + s * (Y_AXIS.w / 2 + 74), xi = x + s * (Y_AXIS.w / 2 - 5); // outer, inner faces
    const yF = BEAM.front - 18, yB = BEAM.front + BEAM.depth + 10, zTop = beamTop + 36, zCap = beamBot - 40;
    const ly0 = BEAM.front + 5, ly1 = BEAM.front + BEAM.depth - 15;
    const prof = new THREE.Shape([[yF, zTop], [yB, zTop], [yB, zCap], [ly1, zCap - 30], [ly1, rLo], [ly0, rLo], [ly0, zCap - 30], [yF, zCap]]
      .map(([y, z]) => new THREE.Vector2(y, z)));
    const legGeo = new THREE.ExtrudeGeometry(prof, { depth: 30, bevelEnabled: false });
    legGeo.applyMatrix4(new THREE.Matrix4().set(0, 0, 1, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1));
    addMesh(gantry, legGeo, black, Math.min(xo, xo - s * 30), 0, 0);
    const capW = Math.abs(xo - s * 30 - xi);
    box(gantry, black, (xi + xo - s * 30) / 2, (yF + yB) / 2, (zCap + zTop) / 2, capW, yB - yF, zTop - zCap); // the head, inside
    box(gantry, satin, xo + s * 0.6, BEAM.front + 40, zTop - 40, 1, 22, 26); // badge
  }
  // X motor behind the Y1 end, belted to the screw: what reaches 8 in past the rear at Y 0
  const xm = cx - railX + 60;
  box(gantry, dark, xm, BEAM.front + BEAM.depth + 42, beamZ - 20, 62, 62, 82);
  box(gantry, black, xm, BEAM.front + BEAM.depth + 10, beamZ - 20, 80, 30, 140);

  // ---------------------------------------------------------------- X carriage (moves in X)
  const cPlateY = 97.5, cTop = beamBot + BEAM.h + 110;
  box(carriage, satin, 0, cPlateY, (beamBot - 40 + cTop) / 2, 210, 25, cTop - beamBot + 40);
  for (const z of [beamTop - 22, beamBot + 16]) for (const sx of [-60, 60]) box(carriage, steel, sx, BEAM.front - 18, z, 50, 12, 26);
  for (const sx of [-55, 55]) box(carriage, rail, sx, cPlateY - 17, (beamBot + cTop) / 2, 18, 10, cTop - beamBot - 20); // Z guides
  box(carriage, screw, 0, cPlateY - 17, (beamBot + cTop) / 2, 16, 16, cTop - beamBot - 30);
  box(carriage, black, 0, cPlateY - 10, cTop + 8, 120, 60, 16); // motor mount
  box(carriage, dark, 0, cPlateY - 10, cTop + 56, 60, 60, 80); // Z motor (NEMA-23)
  box(carriage, black, 0, cPlateY - 10, cTop + 99, 64, 64, 6);

  // ---------------------------------------------------------------- Z slide and spindle (tip at local 0,0,0)
  box(slide, silver, 0, 77, 190, 150, 14, 260); // Z plate on the guide blocks
  for (const sx of [-55, 55]) for (const z of [120, 260]) box(slide, steel, sx, 88, z, 34, 12, 40);
  // the spindle cover: a black box around the 1.5 kW spindle, flat faces, small round vertical edges
  const cw = 150, cd = 145, cr = 14, cyc = -2.5, ch = 240, cz = 175;
  box(spindle, black, 0, cyc, cz, cw - 2 * cr, cd, ch);
  box(spindle, black, 0, cyc, cz, cw, cd - 2 * cr, ch);
  for (const ex of [-1, 1]) for (const ey of [-1, 1]) cyl(spindle, black, ex * (cw / 2 - cr), cyc + ey * (cd / 2 - cr), cz, cr, ch, 'z', 12);
  box(spindle, satin, 0, cyc, cz + ch / 2 + 0.5, cw - 8, cd - 8, 1); // lid
  cyl(spindle, satin, 0, cyc - cd / 2 - 0.6, 110, 9, 1, 'y', 24); // round badge low on the front
  cyl(spindle, satin, 0, 0, 48, 30, 14, 'z', 32); // spindle nose
  cyl(spindle, steel, 0, 0, 36, 17, 12, 'z', 6); // ER16 nut
  // dust shoe on its slider, brushes around the tool
  const shoe = new THREE.TorusGeometry(48, 9, 10, 32);
  addMesh(spindle, shoe, dark, 0, 0, 22);
  box(spindle, dark, 0, -60, 70, 40, 30, 90); // shoe slider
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
      addMesh(toolGroup, cone, rail, 0, 0, len / 2);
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
    const step = 20, total = count * step, arc = Math.PI * radius, links = [];
    for (let i = 0; i < count; i++) {
      const link = new THREE.Group();
      group.add(link);
      links.push(link);
      box(link, chainMat, 0, 0, 0, step - 1, wide, 18);
      cyl(link, dark, 6, 0, 0, 4, wide + 2, 'y', 8);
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
  // As in the overview photo: the X chain is fixed at the beam's Y1 (left) end, its lower run lies along the
  // flat top of the beam, it bends up on the far side of the carriage and its upper run comes back to the
  // back of the Z motor. The Y chain lies along the top of the Y1 axis from the middle of the base, bends up
  // at the back in a tall loop and its upper run lands on the beam's left end; that loop is what reaches
  // 200 mm past the rear with the gantry at the back.
  const xFix = cx - railX + 90, xR = 70, xLevel = beamTop + 40, xAttach = 45;
  const chainX = chain(gantry, 'x', xFix, BEAM.front + 75, xLevel, 1, xR,
    Math.ceil((tx + (railX - tx / 2 - 90 + xAttach) + Math.PI * xR + 40) / 20), 46);
  box(carriage, black, xAttach - 10, (cPlateY + BEAM.front + 75) / 2 + 10, xLevel + 2 * xR, 26, BEAM.front + 75 - cPlateY + 20, 24); // chain bracket off the Z motor
  const yR = (beamTop + 46 - (Y_AXIS.top + 10)) / 2, yAttach = 140; // upper run just over the riser heads
  const yFix = -ty / 2 + yAttach;
  const chainY = chain(base, 'y', yFix, cx - railX - 10, Y_AXIS.top + 10, 1, yR, Math.ceil((ty / 2 + Math.PI * yR + 40) / 20), 60);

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
  setTip([cx, cy, -40]);
  return { root, gantry, carriage, slide, spindle, dims: d, setTip, setTool, workOffset: () => [0, 0, 0] };
}
