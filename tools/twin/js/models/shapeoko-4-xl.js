// The Carbide 3D Shapeoko 4 XL as a three.js model, for the preset 'shapeoko-4-xl'.
//
// Carbide 3D does not publish Shapeoko CAD (their FAQ "Are Shapeoko CAD files available?": "We do
// not make Shapeoko CAD files available"), so nothing here is converted from vendor CAD. The model
// is built from what Carbide does publish, each number cited in docs/machines/shapeoko-4-xl/SOURCES.md:
//   - footprint 50 x 24 x 19 in (shop.carbide3d.com/products/shapeoko4, Specs, XL);
//   - the base: 992 x 600 mm baseboard area and the three crossmember rows at 25.4 / 300 / 574.6 mm
//     from the front (Carbide drawing "S4 XL MDF LAYOUT", sheets 4 to 6);
//   - the hybrid table: ten extrusions and ten 3/4 in MDF strips, three screws per strip, MDF about
//     3 mm proud of the T-slots (assembly guide v1.1 steps 8.2 and 8.3; carbide3d.com/shapeoko/hybrid-table);
//   - parts and their places from the assembly guide's figures: endplates at the rail ends (power
//     button front-right, Y proximity switch back-right), the controller on the rear of the Y-right
//     drag chain support panel (step 9.2), two X and two Y drag chains (steps 5.7, 5.8, 6, 7),
//     NEMA 23 motors, 15 mm GT2 belts, the Z-Plus lead-screw Z and the 65 mm router mount.
// Profiles (rail sections, plate outlines, wheels, router) are the generic router's
// (twin/js/machine3d.js, ported from the same guide): a picture of the machine, not its collision model.
//
// Machine coordinates as machine3d.js: home 0 on every axis at back-right-top, travel negative,
// Z up; the gantry moves the tool, so workOffset() is zero. Bed top (MDF face) at DECK_Z = -100, the
// convention shared with machine3d.js. Scene behaviours kept: the MDF strip body stops 1 mm under its
// face (centre deck - 10.5) and the screw counterbore rings are stepped 0.1 mm so no faces share a
// depth (studio/js/viewport/scene.js fitNear handles the rest).
import * as THREE from '../../vendor/three.module.js';
import { mat, addMesh, box, cyl, canvasTex, batch } from '../machine3d.js';

export const id = 'shapeoko-4-xl';

const IN = 25.4;
/** Published and drawn numbers (mm); SOURCES.md gives each one's source. */
export const XL = Object.freeze({
  footprint: [50 * IN, 24 * IN, 19 * IN], // X, Y, Z overall (shop Specs, XL)
  travel: { X: 33 * IN, Y: 17.5 * IN, Z: 4 * IN }, // published cutting area (shop Specs, XL)
  base: { width: 992, depth: 600 }, // S4 XL MDF LAYOUT sheet 6: baseboard 992.00 x 600.00
  crossY: [25.4, 300, 574.6], // S4 XL MDF LAYOUT sheet 6: hole rows from the front edge (the crossmembers)
  holeX: [46, 346, 646, 946], // S4 XL MDF LAYOUT sheet 6: hole columns from the left edge
  slats: 10, // assembly guide 8.2 / 8.3: ten hybrid extrusions, ten MDF strips
  mdf: 19.05, // 3/4 in MDF (hybrid-table page; layout note "19mm material thickness recommended")
  proud: 3, // "it will stand proud of the t-slots by approximately 3mm" (hybrid-table page)
  counterbore: { d: 12.7, depth: 8, thru: 6.35 }, // S4 XL MDF LAYOUT hole detail
});
const DECK_Z = -100; // bed top, the convention shared with machine3d.js (illustrative, not measured)
const BEAM = 130; // X-rail centre behind the tool (machine3d.js gantry geometry)
const FOOT_Z = -168; // underside of the feet (machine3d.js)
const RAIL = 527; // Y-rail centres from the frame centre: the 992 mm baseboard fits between 61 mm rails

/** Frame dimensions for this travel (mm). The XL frame is fixed by Carbide's numbers; the travel only
 *  places it: X centred on the travel, the 600 mm base centred on the gantry wheels' Y span. */
export function dims(travel = {}, info = {}) {
  const tx = +travel.X || XL.travel.X, ty = +travel.Y || XL.travel.Y, tz = +travel.Z || XL.travel.Z;
  const cy = BEAM - ty / 2; // middle of the X rail's Y sweep
  const baseFront = cy - XL.base.depth / 2, baseRear = cy + XL.base.depth / 2;
  const plate = (XL.footprint[1] - XL.base.depth) / 2; // endplate thickness: footprint minus base, each end
  const arc = Math.PI * 35;
  return {
    kind: 'router', model: id,
    width: XL.footprint[0], depth: XL.footprint[1], height: XL.footprint[2],
    front: baseFront - plate, baseFront, baseRear, plate, deck: DECK_Z, foot: FOOT_Z, cx: -tx / 2, rail: RAIL,
    travel: { X: tx, Y: ty, Z: tz },
    crossY: XL.crossY.map(v => baseFront + v),
    slats: XL.slats, pitch: XL.base.width / XL.slats,
    chainLinks: Math.ceil((arc + ty / 2 + 40) / 18),
  };
}

const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

function taper(rTop, rBottom, len, material, x, y, z, seg = 40) {
  const g = new THREE.CylinderGeometry(rTop, rBottom, len, seg);
  g.rotateX(Math.PI / 2);
  const m = new THREE.Mesh(g, material);
  m.position.set(x, y, z);
  m.castShadow = m.receiveShadow = true;
  return m;
}

export function build(travel = {}, info = {}) {
  const d = dims(travel, info);
  const root = new THREE.Group(), base = new THREE.Group(), gantry = new THREE.Group(),
    carriage = new THREE.Group(), slide = new THREE.Group(), router = new THREE.Group();
  root.name = 'Shapeoko 4 XL';
  base.name = 'Baseframe, Y rails, endplates and hybrid table';
  gantry.name = 'Y gantry plates and X rail';
  carriage.name = 'X/Z carrier plate and Z-Plus';
  slide.name = 'Z plate and 65 mm router mount';
  router.name = 'Carbide Compact Router';
  root.add(base, gantry);
  gantry.add(carriage);
  carriage.add(slide);
  slide.add(router);
  const { cx, deck, chainLinks, baseFront, baseRear, plate: endT, width } = d;
  const cy = (baseFront + baseRear) / 2, baseDepth = baseRear - baseFront;
  const dark = mat(0x252b32, 0.34, 0.47), black = mat(0x12161b, 0.1, 0.74), powder = mat(0x353b42, 0.27, 0.51),
    silver = mat(0xb9c2cb, 0.74, 0.31), glint = mat(0xe0e5eb, 0.7, 0.22), raw = mat(0x84919e, 0.7, 0.38),
    inset = mat(0x404952, 0.34, 0.5), rubber = mat(0x181b21, 0.05, 0.8), brown = mat(0xa47d52, 0.03, 0.92),
    red = mat(0xbd342b, 0.15, 0.54), blue = mat(0x3676af, 0.25, 0.42), alu = mat(0xc4ccd4, 0.62, 0.36);
  const flangeMat = dark.clone();
  flangeMat.side = THREE.DoubleSide;

  function fasten(parent, x, y, z, axis = 'z', r = 4, sign = 1) {
    cyl(parent, silver, x, y, z, r, 2, axis, 12);
    cyl(parent, black, x + (axis === 'x' ? 1.13 * sign : 0), y - (axis === 'y' ? 1.13 * sign : 0),
      z + (axis === 'z' ? 1.13 * sign : 0), r * 0.52, 0.5, axis, 6);
  }
  function cable(parent, coords, r = 3.7, m = rubber) {
    const path = new THREE.CatmullRomCurve3(coords.map(p => new THREE.Vector3(...p)));
    return addMesh(parent, new THREE.TubeGeometry(path, 26, r, 8, false), m, 0, 0, 0);
  }
  // NEMA 23 (assembly guide 5.1: "Nema 23 Stepper Motor"); 56.4 mm square frame
  function motor(parent, x, y, z, axis) {
    const group = new THREE.Group();
    parent.add(group);
    group.position.set(x, y, z);
    if (axis === 'x') group.rotation.y = Math.PI / 2;
    if (axis === 'y') group.rotation.x = -Math.PI / 2;
    box(group, black, 0, 0, 0, 56, 56, 47);
    for (const side of [-1, 1]) {
      box(group, raw, 0, 0, side * 26, 57, 57, 7);
      box(group, dark, 0, 0, side * 30, 48, 48, 1);
      for (const i of [-23, 23]) for (const k of [-23, 23]) fasten(group, i, k, side * 30.1, 'z', 2.6, side);
      cyl(group, inset, 0, 0, side * 30, 11, 3);
      cyl(group, silver, 0, 0, side * 34, 3.2, 8);
    }
  }
  function plate(parent, x, thickness, points, m) {
    const pos = [], idx = [], n = points.length;
    for (const side of [-1, 1]) for (const [y, z] of points) pos.push(x + (side * thickness) / 2, y, z);
    for (let i = 1; i < n - 1; i++) idx.push(0, i + 1, i, n, n + i, n + i + 1);
    for (let i = 0; i < n; i++) { const k = (i + 1) % n; idx.push(i, k, k + n, i, k + n, i + n); }
    const g = new THREE.BufferGeometry();
    g.setIndex(idx);
    g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
    const mesh = g.toNonIndexed();
    mesh.computeVertexNormals();
    addMesh(parent, mesh, m, 0, 0, 0);
  }
  // the same extrusion in the X-Z plane, thickness along Y (endplates)
  function plateY(parent, y, thickness, points, m) {
    const pos = [], idx = [], n = points.length;
    for (const side of [-1, 1]) for (const [x, z] of points) pos.push(x, y + (side * thickness) / 2, z);
    for (let i = 1; i < n - 1; i++) idx.push(0, i, i + 1, n, n + i + 1, n + i);
    for (let i = 0; i < n; i++) { const k = (i + 1) % n; idx.push(i, k + n, k, i, i + n, k + n); }
    const g = new THREE.BufferGeometry();
    g.setIndex(idx);
    g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
    const mesh = g.toNonIndexed();
    mesh.computeVertexNormals();
    const out = addMesh(parent, mesh, m, 0, 0, 0);
    out.material = m.clone();
    out.material.side = THREE.DoubleSide; // the outline's winding flips with the side it is on
    out.userData.solo = true;
    return out;
  }
  // plain label plates: no maker's marks or decals are drawn
  function plaque(parent, x, y, z, w, h, bg) {
    addMesh(parent, new THREE.PlaneGeometry(w, h), new THREE.MeshBasicMaterial({ color: bg }), x, y, z).rotation.x = Math.PI / 2;
  }

  // ---- baseframe: three crossmembers at the drawing's hole rows (S4 XL MDF LAYOUT sheet 6)
  for (const y of d.crossY) {
    box(base, alu, cx, y, -145, 2 * RAIL - 30, 49, 31);
    for (let i = -5; i <= 5; i++) fasten(base, cx + 96 * i, y - 24.5, -145, 'y', 3.2);
  }

  // ---- hybrid table: ten extrusions with ten MDF strips (assembly guide 8.2, 8.3)
  const grain = canvasTex(256, 2048), brush = grain.g;
  let seed = 163;
  const rand = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  const stain = brush.createLinearGradient(0, 0, 256, 0);
  for (const [p, c] of [[0, '#a37f57'], [0.055, '#c7a67c'], [0.5, '#cfaf87'], [0.95, '#c9a77e'], [1, '#9d7950']]) stain.addColorStop(p, c);
  brush.fillStyle = stain;
  brush.fillRect(0, 0, 256, 2048);
  for (let i = 0; i < 38000; i++) {
    brush.fillStyle = rand() > 0.48 ? '#774d2940' : '#ffe3b54a';
    brush.fillRect(rand() * 256, rand() * 2048, rand() * 1.7 + 0.3, rand() * 4 + 0.4);
  }
  const mdf = new THREE.MeshStandardMaterial({ map: grain.tx, color: 0xf4eee6, roughness: 0.94 });
  const pitch = d.pitch, bedLength = baseDepth - 4, cbR = XL.counterbore.d / 2;
  for (let i = 0; i < d.slats; i++) {
    const x = cx + (i - (d.slats - 1) / 2) * pitch;
    box(base, raw, x, cy, deck - 25, pitch - 0.4, bedLength, 12);
    box(base, brown, x, cy, deck - 10.5, 79, bedLength, 19); // top 1 mm under the MDF face, not 0.1
    addMesh(base, new THREE.PlaneGeometry(79, bedLength), mdf, x, cy, deck).rotation.z = (i % 2) * Math.PI;
    for (const sign of [-1, 1]) {
      box(base, silver, x + sign * 41.5, cy, deck - 14, 3.8, bedLength, 17);
      box(base, glint, x + sign * 42.5, cy, deck - XL.proud - 1.5, 6, bedLength, 3); // lip top 3 mm under the MDF face
      box(base, inset, x + sign * 46.5, cy, deck - 19, 5.2, bedLength, 1);
    }
    // three M6 SHCS per strip, one over each crossmember; counterbore rings stepped 0.1 mm apart
    for (const y of d.crossY) {
      cyl(base, brown, x, y, deck + 0.1, cbR + 0.85, 0.2, 'z', 16);
      cyl(base, dark, x, y, deck + 0.2, cbR, 0.4, 'z', 16);
      cyl(base, inset, x, y, deck + 0.3, 5, 0.6, 'z', 10); // M6 socket head, 10 mm
      cyl(base, black, x, y, deck + 0.4, 2.5, 0.8, 'z', 6); // 5 mm hex socket
    }
  }

  // ---- Y rails, endplates (outside the rail ends), skirts
  const bz = 77;
  for (const sign of [-1, 1]) {
    const rx = cx + sign * RAIL, px = cx + sign * (RAIL + 39);
    // tall box extrusion with flat faces (guide figs. 2-2, 2-3, 4-5): the decal face inside, the
    // V-rails along the outside top and bottom edges where the gantry wheels ride
    box(base, silver, rx, cy, -92, 61, baseDepth, 138);
    box(base, glint, rx - sign * 27, cy, -21.8, 5, baseDepth - 1, 4);
    for (const z of [-21.8, -122]) box(base, glint, rx + sign * 31.5, cy, z, 4, baseDepth - 1, z > -100 ? 4 : 6);
    box(base, inset, rx + sign * 30.8, cy, -128, 1, baseDepth - 1, 2); // shadow under the lower V-rail
    box(base, black, rx + sign * 8, cy, -21.6, 15, baseDepth - 6, 3); // the Y belt along the rail top
    box(base, dark, rx + sign * 55, cy, -148, 58, baseDepth + 2, 8);
    box(base, powder, rx + sign * 82, cy, -121, 5, baseDepth + 2, 62); // side skirt (guide 4.6)
    for (const [end, dir] of [[baseFront, 1], [baseRear, -1]]) {
      const ey = end - dir * endT / 2;
      // endplate: tapered corner at the outside top, curved flange at the lower inside edge bent
      // into the machine (guide 4.4: "Curved flange on the lower part of the endplate goes to INSIDE",
      // "Tapered corners to the outside-top"; figs. 4-4, 4-5 and the cover photo)
      const xi = rx - sign * 35.5, xo = rx + sign * 81.5;
      plateY(base, ey, endT, [[xi, -163], [xo, -163], [xo, -62], [xo - sign * 44, -15], [xi, -15]], dark);
      const fr = 18, fz0 = -163, fz1 = -112; // rises above the crossmember, as the flange shows in fig. 4-5
      const bend = new THREE.CylinderGeometry(fr, fr, fz1 - fz0, 12, 1, true, sign * dir > 0 ? -Math.PI / 2 : 0, Math.PI / 2);
      bend.rotateX(Math.PI / 2); // axis vertical; the quarter turns from the plate's inner edge into the machine
      const bm = addMesh(base, bend, flangeMat, xi, ey + dir * fr, (fz0 + fz1) / 2);
      bm.rotation.z = dir > 0 ? 0 : Math.PI;
      bm.userData.solo = true;
      box(base, dark, xi - sign * fr, ey + dir * (fr + 6), (fz0 + fz1) / 2, endT, 12, fz1 - fz0);
      box(base, black, rx + sign * 23, end + dir * 40, -164, 110, 78, 8);
      for (const dx of [-21, 21]) for (const z of [-36, -99, -148]) fasten(base, rx + dx, end - dir * (endT + 0.4), z, 'y', 5, dir);
      box(base, raw, rx + sign * 8, end + dir * 16, -19, 19, 35, 4); // belt clip
      fasten(base, rx + sign * 8, end + dir * 27, -16, 'z', 3.5);
    }
    // driven Y plates, V-wheels on the rails and outboard NEMA 23s
    plate(gantry, px, 10, [[BEAM - 76, -119], [BEAM + 76, -119], [BEAM + 81, -112], [BEAM + 81, -19], [BEAM + 45, 119],
      [BEAM + 33, 131], [BEAM - 33, 131], [BEAM - 45, 119], [BEAM - 81, -19], [BEAM - 81, -112]], dark);
    for (const y of [BEAM - 61, BEAM + 61])
      for (const z of [-10, -121]) {
        cyl(gantry, black, rx + sign * 26, y, z, 12.2, 14, 'x');
        cyl(gantry, raw, rx + sign * 33, y, z, 7.4, 13, 'x', 12);
        fasten(gantry, px + sign * 6, y, z, 'x', 6, sign);
      }
    for (const y of [BEAM - 22, BEAM + 22]) for (const z of [38, 77, 115]) fasten(gantry, px + sign * 6, y, z, 'x', 4.5, sign);
    motor(gantry, cx + sign * (width / 2 - 38), BEAM, 14, 'x');
    cyl(gantry, silver, px - sign * 23, BEAM, 14, 9, 36, 'x');
    for (const k of [-1, 1]) {
      cyl(gantry, rubber, rx + sign * 8, BEAM + k * 29, -7, 13, 20, 'x');
      fasten(gantry, px + sign * 6, BEAM + k * 29, -7, 'x', 4, sign);
      box(gantry, black, rx + sign * 8, BEAM + k * 15, 7, 15, 40, 3).rotation.x = -k * 0.79;
    }
    box(gantry, powder, px, BEAM - 36, 70, 11, 8, 106);
    for (const z of [38, 77, 114]) fasten(gantry, px, BEAM - 41, z, 'y', 4);
  }
  // front-right endplate carries the power button, back-right the Y proximity switch (guide 4.1)
  const rR = cx + RAIL;
  cyl(base, red, rR + 40, baseFront - endT - 1.5, -60, 8, 3, 'y', 20);
  box(base, black, rR + 30, baseRear + 1 - 22, -40, 16, 18, 26);

  // X extrusion between the two Y plates
  const xLen = 2 * (RAIL + 39) - 10;
  box(gantry, silver, cx, BEAM, bz, xLen, 62, 94);
  for (const side of [-1, 1]) {
    // plain aluminium beam with a flat front face (cover photo, fig. 8-3); V-rail lips top and bottom
    for (const z of [29, 125]) box(gantry, glint, cx, BEAM + side * 27, z, xLen, 6, 4);
  }
  box(gantry, rubber, cx, BEAM - 6, 126, xLen - 14, 15, 3); // X belt (15 mm GT2) along the rail top
  for (const side of [-1, 1]) {
    box(gantry, powder, cx + side * (RAIL + 4), BEAM - 6, 129, 42, 20, 4);
    fasten(gantry, cx + side * (RAIL - 9), BEAM - 6, 132);
  }

  // X/Z carrier plate, idlers, Z-Plus lead screw and Z plate
  box(carriage, dark, 0, 87, 88, 158, 10, 192);
  box(carriage, dark, 0, 87, 185, 106, 10, 28);
  for (const side of [-1, 1]) {
    for (const z of [17, 137]) {
      cyl(carriage, rubber, side * 64, 105, z, 12.2, 15, 'y');
      fasten(carriage, side * 64, 81, z, 'y', 6);
    }
    cyl(carriage, black, side * 27, 124, 140, 12, 21, 'y');
    fasten(carriage, side * 27, 81, 140, 'y', 4.7);
    box(carriage, black, side * 16, 124, 155, 41, 15, 3).rotation.y = side * 0.96;
    box(carriage, raw, side * 35, 70, 91, 13, 17, 190);
    box(carriage, glint, side * 35, 60, 91, 9, 5, 184);
    for (const z of [9, 46, 91, 136, 172]) fasten(carriage, side * 36, 57, z, 'y', 3);
  }
  motor(carriage, 0, 145, 167, 'y');
  cyl(carriage, silver, 0, 120, 167, 8, 20, 'y');
  box(carriage, raw, 0, 61, 191, 94, 55, 11);
  // Z motor raised on its coupler housing so the machine stands at the published 19 in overall
  const zMotor = FOOT_Z + XL.footprint[2] - 38; // motor top (shaft end) at the overall height
  const couplerLo = 196.5, couplerHi = zMotor - 30.5;
  for (const sx of [-1, 1]) for (const sy of [-1, 1]) cyl(carriage, silver, sx * 23, 61 + sy * 23, (couplerLo + couplerHi) / 2, 3, couplerHi - couplerLo, 'z', 10);
  cyl(carriage, glint, 0, 62, (couplerLo + couplerHi) / 2, 10, Math.max(1, couplerHi - couplerLo - 6), 'z', 18);
  motor(carriage, 0, 61, zMotor, 'z');
  cyl(carriage, raw, 0, 62, 93, 6, 183);
  cyl(carriage, silver, 0, 62, 170, 10, 28);
  for (let z = 6; z < 158; z += 4) cyl(carriage, glint, 0, 62, z, 6.5, 1.15, 'z', 12);
  box(slide, dark, 0, 48, 134, 96, 14, 144); // black Z plate (guide fig. 5-11)
  for (const side of [-1, 1]) {
    for (const z of [112, 170]) box(slide, dark, side * 34, 56, z, 22, 13, 37);
    for (const z of [73, 101, 133, 166, 195]) fasten(slide, side * 39, 40, z, 'y', 4.3);
  }
  // 65 mm router mount (shop: "New, more rigid 65mm router mount")
  box(slide, powder, 0, 24, 106, 88, 37, 36); // black mount, as in the guide's cover photo
  cyl(slide, powder, 0, 0, 106, 43, 36, 'z', 48);
  for (const side of [-1, 1]) {
    box(slide, powder, side * 11, -38, 106, 20, 18, 36);
    for (const z of [98, 114]) fasten(slide, side * 21, -39, z, 'x', 4.7, side);
  }
  box(slide, black, 0, -43, 106, 1.9, 9, 36);
  // compact router, 65 mm body, collet and fluted tool. The tool tip is local 0,0,0.
  cyl(router, silver, 0, 0, 124, 32.5, 124, 'z', 48);
  for (const z of [65, 72, 132, 179, 185]) cyl(router, glint, 0, 0, z, 33, 2.4, 'z', 48);
  cyl(router, black, 0, 0, 208, 35, 46, 'z', 48);
  cyl(router, inset, 0, 0, 230, 34, 7, 'z', 48);
  cyl(router, dark, 0, 0, 236, 28, 7, 'z', 40);
  cyl(router, rubber, 0, 0, 242, 10, 9);
  for (let i = 0; i < 24; i++) {
    const a = (i * Math.PI) / 12;
    box(router, powder, 35 * Math.cos(a), 35 * Math.sin(a), 215, 3, 4, 18).rotation.z = a;
  }
  box(router, red, 0, -35, 198, 18, 4, 11);
  plaque(router, 0, -32.8, 155, 43, 11, '#20252d');
  router.add(taper(32, 20, 17, raw, 0, 0, 54, 36));
  cyl(router, black, 0, 0, 43, 14, 10, 'z', 24);
  cyl(router, inset, 0, 0, 34, 12, 14, 'z', 6);
  cyl(router, glint, 0, 0, 27, 7.5, 3);
  const toolGroup = new THREE.Group();
  router.add(toolGroup);
  function setTool(tool) {
    toolGroup.clear();
    const dia = tool && tool.dia > 0 ? Math.min(25, tool.dia) : 6.35;
    if (tool && tool.kind === 'vee') {
      const angle = ((tool.angle || 90) * Math.PI) / 180;
      const len = clamp(dia / 2 / Math.tan(angle / 2), 1, 20);
      cyl(toolGroup, raw, 0, 0, (len + 26) / 2, dia / 2, 26 - len, 'z', 18);
      const cone = new THREE.ConeGeometry(dia / 2, len, 24);
      cone.rotateX(-Math.PI / 2);
      addMesh(toolGroup, cone, glint, 0, 0, len / 2);
    } else {
      cyl(toolGroup, raw, 0, 0, 13, dia / 2, 26);
      for (let i = 0; i < 2; i++)
        cable(toolGroup, Array.from({ length: 16 }, (_, k) => [
          (dia / 2 - 0.9) * Math.cos(k * 0.34 + i * Math.PI), (dia / 2 - 0.9) * Math.sin(k * 0.34 + i * Math.PI), k * 1.12,
        ]), 0.97, glint);
    }
  }

  // drag chains: data and router chains on the X support panel (guide 5.7, 5.8, 5.10, 6.2),
  // a Y chain each side (guide 6.5, 7.9). Link spacing and bend radius constant.
  box(gantry, dark, cx, 199, 73, xLen - 30, 78, 6);
  box(gantry, powder, cx, 237, 84, xLen - 30, 5, 26);
  for (const side of [-1, 1]) {
    box(carriage, raw, side * 51, 155, 166, 12, 136, 8);
    box(carriage, powder, side * 51, side < 0 ? 215 : 183, 149, 12, 9, 31);
    box(gantry, raw, cx + side * (RAIL + 56), BEAM + 41, 32, 56, 16, 7);
  }
  function chain(parent, axis, fixed, cross, level, direction, radius) {
    const group = new THREE.Group();
    parent.add(group);
    group.position.set(axis === 'x' ? fixed : cross, axis === 'x' ? cross : fixed, level);
    group.rotation.z = (axis === 'y' ? Math.PI / 2 : 0) + (direction === 1 ? 0 : Math.PI);
    const count = axis === 'y' ? chainLinks : 32, step = 18, total = count * step, arc = Math.PI * radius, links = [];
    for (let i = 0; i < count; i++) {
      const link = new THREE.Group();
      group.add(link);
      links.push(link);
      box(link, black, 0, 0, 0, step - 0.3, 25, 16);
      box(link, powder, 0, 0, 0, step - 3, 27, 18);
      box(link, rubber, 0, 0, 8.7, step - 6, 16, 1);
      cyl(link, black, 6, 0, 0, 4.8, 28, 'y', 8);
    }
    return end => {
      const straight = (total - arc + direction * (end - fixed)) / 2;
      for (let i = 0; i < count; i++) {
        const t = (i + 0.5) * step - straight, ang = clamp(t / radius, 0, Math.PI);
        links[i].position.set(straight + Math.min(t, 0) + radius * Math.sin(ang) - Math.max(0, t - arc), 0, radius * (1 - Math.cos(ang)));
        links[i].rotation.y = -ang;
      }
    };
  }
  const chainX1 = chain(gantry, 'x', cx - 51, 215, 87, -1, 30), chainX2 = chain(gantry, 'x', cx + 51, 184, 87, 1, 30);
  const chainsY = [];
  for (const side of [-1, 1]) {
    const runX = cx + side * (RAIL + 55);
    box(base, powder, runX, cy, -40, 42, baseDepth - 20, 5); // Y drag chain support panel
    chainsY.push(chain(base, 'y', cy + 41, runX, -28, 1, 35));
    cable(gantry, [[runX, BEAM + 40, 42], [runX, BEAM + 82, 97], [cx + side * (RAIL + 11), 201, 109], [cx + side * (RAIL - 9), 196, 83]], 4);
  }
  // controller on the rear of the Y-right drag chain support panel, power and USB to the back (guide 9.2, 9.3)
  const ctlX = cx + RAIL + 80, ctlY = baseRear - 20 - 111; // clear of the gantry plate's sweep
  box(base, dark, ctlX, ctlY, -99, 58, 222, 96);
  for (let i = 0; i < 12; i++) box(base, black, ctlX + 29.3, ctlY - 63 + i * 11, -98, 1.1, 4, 46);
  box(base, blue, ctlX - 4, ctlY + 112, -93, 26, 4, 14);
  cable(base, [[ctlX - 9, ctlY + 112, -117], [ctlX - 6, ctlY + 135, -111], [ctlX - 8, ctlY + 139, -65], [ctlX - 17, ctlY + 112, -42], [cx + RAIL + 55, cy + 60, -33]], 5);

  // the router's power cord, from the Z plate to the router chain's head bracket
  const line = new THREE.CatmullRomCurve3(Array.from({ length: 6 }, () => new THREE.Vector3()));
  let cord, priorZ = Infinity;
  function setTip(pt) {
    const [x, y, z] = pt;
    gantry.position.y = y;
    carriage.position.x = x;
    slide.position.z = z;
    chainX1(x - 51);
    chainX2(x + 51);
    for (const run of chainsY) run(y + 171);
    if (z !== priorZ) {
      [[0, 0, 245 + z], [-9, 0, 290 + z], [-66, 45, 307 + z * 0.57], [-83, 109, 283 + z * 0.45], [-73, 190, 226 + z * 0.2], [-51, 219, 156]]
        .forEach((p, i) => line.points[i].fromArray(p));
      line.updateArcLengths();
      if (cord) { cord.geometry.dispose(); cord.geometry = new THREE.TubeGeometry(line, 28, 4.6, 9, false); }
      else cord = addMesh(carriage, new THREE.TubeGeometry(line, 28, 4.6, 9, false), rubber, 0, 0, 0);
      priorZ = z;
    }
  }
  for (const node of [base, gantry, carriage, slide, router]) batch(node);
  setTool(null);
  setTip([cx, cy, -40]);
  return { root, base, gantry, carriage, slide, router, dims: d, setTip, setTool, workOffset: () => [0, 0, 0] };
}
