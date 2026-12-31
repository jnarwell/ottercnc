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
import { addMesh, box, cyl, canvasTex, batch } from '../machine3d.js';
import { palette, kit, zPlus, compactRouter, routerCord } from './shapeoko-parts.js';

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

/** Overall footprint per size (in, X x Y x Z), from the same shop Specs tab as XL (Wayback capture
 *  20260821005409 of shop.carbide3d.com/products/shapeoko4): Standard 33 x 24 x 19, XL 50 x 24 x 19,
 *  XXL 50 x 41 x 19. The XL's drawn numbers (base, rail spacing, endplates) scale with them below. */
export const FOOTPRINT = Object.freeze({
  standard: [33 * IN, 24 * IN, 19 * IN], xl: XL.footprint, xxl: [50 * IN, 41 * IN, 19 * IN],
});

/** 'standard' | 'xl' | 'xxl' from the travel (mm): Carbide's cutting areas are 17.5 or 33 in per axis. */
export function sizeOf(travel = {}) {
  const tx = +travel.X || XL.travel.X, ty = +travel.Y || XL.travel.Y, mid = 25 * IN;
  return ty > mid ? 'xxl' : tx > mid ? 'xl' : 'standard';
}

/** Frame dimensions for this travel (mm). Each size's frame comes from its published footprint: the
 *  width sets the Y-rail spacing (the XL's 108 mm from the footprint edge to the rail centre kept) and
 *  the depth sets the base (the XL's endplate allowance kept). Build 38: every size drew the XL's frame,
 *  so the XXL's tool ran 241 mm past its front. The base stays centred on the X rail's sweep so the
 *  gantry wheels stay on the rails. OPEN (critic round, needs photos): with the generic 130 mm from the
 *  tool to the X rail (BEAM, not from any Carbide source) the tool still reaches about 50 mm past the
 *  front at full Y on the XL and Standard; the tool-to-rail offset is the likely error. */
export function dims(travel = {}, info = {}) {
  const size = sizeOf(travel), fp = FOOTPRINT[size];
  const tx = +travel.X || XL.travel.X, ty = +travel.Y || XL.travel.Y, tz = +travel.Z || XL.travel.Z;
  const plate = (XL.footprint[1] - XL.base.depth) / 2; // endplate allowance: XL footprint minus its base, each end
  const baseDepth = fp[1] - 2 * plate;
  const rail = fp[0] / 2 - (XL.footprint[0] / 2 - RAIL); // XL: 527
  const cy = BEAM - ty / 2; // middle of the X rail's Y sweep: the gantry wheels stay on the rails
  const baseFront = cy - baseDepth / 2, baseRear = cy + baseDepth / 2;
  const baseWidth = XL.base.width - (XL.footprint[0] - fp[0]);
  const slats = Math.max(1, Math.round(baseWidth / (XL.base.width / XL.slats))); // the XL's strip pitch kept (SIM CHOICE off the XL)
  // crossmembers: the XL drawing's front and rear rows 25.4 mm in, then one about every 275 mm between (SIM CHOICE off the XL)
  const inner = baseDepth - 2 * XL.crossY[0], n = Math.max(1, Math.round(inner / (XL.crossY[1] - XL.crossY[0])));
  const crossY = Array.from({ length: n + 1 }, (_, i) => baseFront + XL.crossY[0] + (inner * i) / n);
  const arc = Math.PI * 35;
  return {
    kind: 'router', model: id, size,
    width: fp[0], depth: fp[1], height: fp[2],
    front: baseFront - plate, baseFront, baseRear, plate, deck: DECK_Z, foot: FOOT_Z, cx: -tx / 2, rail,
    travel: { X: tx, Y: ty, Z: tz },
    crossY, slats, pitch: baseWidth / slats,
    slots: { pitch: baseWidth / slats, x: Array.from({ length: slats - 1 }, (_, i) => -tx / 2 + (i + 1 - slats / 2) * (baseWidth / slats)) },
    chainLinks: Math.ceil((arc + ty / 2 + 40) / 18),
  };
}

export function build(travel = {}, info = {}) {
  const d = dims(travel, info);
  const root = new THREE.Group(), base = new THREE.Group(), gantry = new THREE.Group(),
    carriage = new THREE.Group(), slide = new THREE.Group(), router = new THREE.Group();
  root.name = `Shapeoko 4 ${{ standard: 'Standard', xl: 'XL', xxl: 'XXL' }[d.size]}`;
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
  const m = palette(), k = kit(m);
  const { dark, black, powder, silver, glint, raw, inset, rubber, brown, red, blue, alu } = m;
  const flangeMat = m.flange;
  const { fasten, cable, motor, plate, plateY } = k;

  // ---- baseframe: three crossmembers at the drawing's hole rows (S4 XL MDF LAYOUT sheet 6)
  for (const y of d.crossY) {
    box(base, alu, cx, y, -145, 2 * d.rail - 30, 49, 31);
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
    const rx = cx + sign * d.rail, px = cx + sign * (d.rail + 39);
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
  const rR = cx + d.rail;
  cyl(base, red, rR + 40, baseFront - endT - 1.5, -60, 8, 3, 'y', 20);
  box(base, black, rR + 30, baseRear + 1 - 22, -40, 16, 18, 26);

  // X extrusion between the two Y plates
  const xLen = 2 * (d.rail + 39) - 10;
  box(gantry, silver, cx, BEAM, bz, xLen, 62, 94);
  for (const side of [-1, 1]) {
    // plain aluminium beam with a flat front face (cover photo, fig. 8-3); V-rail lips top and bottom
    for (const z of [29, 125]) box(gantry, glint, cx, BEAM + side * 27, z, xLen, 6, 4);
  }
  box(gantry, rubber, cx, BEAM - 6, 126, xLen - 14, 15, 3); // X belt (15 mm GT2) along the rail top
  for (const side of [-1, 1]) {
    box(gantry, powder, cx + side * (d.rail + 4), BEAM - 6, 129, 42, 20, 4);
    fasten(gantry, cx + side * (d.rail - 9), BEAM - 6, 132);
  }

  // X/Z carrier plate, idlers, Z-Plus lead screw, Z plate and 65 mm router mount (shop: "New, more
  // rigid 65mm router mount"); the Z motor raised so the machine stands at the published 19 in overall
  zPlus(carriage, slide, k, m, { wheelZ: [17, 137], zMotorZ: FOOT_Z + XL.footprint[2] - 38 });
  // compact router, 65 mm body, collet and fluted tool. The tool tip is local 0,0,0.
  const setTool = compactRouter(router, k, m);

  // drag chains: data and router chains on the X support panel (guide 5.7, 5.8, 5.10, 6.2),
  // a Y chain each side (guide 6.5, 7.9). Link spacing and bend radius constant.
  box(gantry, dark, cx, 199, 73, xLen - 30, 78, 6);
  box(gantry, powder, cx, 237, 84, xLen - 30, 5, 26);
  for (const side of [-1, 1]) {
    box(carriage, raw, side * 51, 155, 166, 12, 136, 8);
    box(carriage, powder, side * 51, side < 0 ? 215 : 183, 149, 12, 9, 31);
    box(gantry, raw, cx + side * (d.rail + 56), BEAM + 41, 32, 56, 16, 7);
  }
  const chainX1 = k.chain(gantry, 'x', cx - 51, 215, 87, -1, 30, 32), chainX2 = k.chain(gantry, 'x', cx + 51, 184, 87, 1, 30, 32);
  const chainsY = [];
  for (const side of [-1, 1]) {
    const runX = cx + side * (d.rail + 55);
    box(base, powder, runX, cy, -40, 42, baseDepth - 20, 5); // Y drag chain support panel
    chainsY.push(k.chain(base, 'y', cy + 41, runX, -28, 1, 35, chainLinks));
    cable(gantry, [[runX, BEAM + 40, 42], [runX, BEAM + 82, 97], [cx + side * (d.rail + 11), 201, 109], [cx + side * (d.rail - 9), 196, 83]], 4);
  }
  // controller on the rear of the Y-right drag chain support panel, power and USB to the back (guide 9.2, 9.3)
  const ctlX = cx + d.rail + 80, ctlY = baseRear - 20 - 111; // clear of the gantry plate's sweep
  box(base, dark, ctlX, ctlY, -99, 58, 222, 96);
  for (let i = 0; i < 12; i++) box(base, black, ctlX + 29.3, ctlY - 63 + i * 11, -98, 1.1, 4, 46);
  box(base, blue, ctlX - 4, ctlY + 112, -93, 26, 4, 14);
  cable(base, [[ctlX - 9, ctlY + 112, -117], [ctlX - 6, ctlY + 135, -111], [ctlX - 8, ctlY + 139, -65], [ctlX - 17, ctlY + 112, -42], [cx + d.rail + 55, cy + 60, -33]], 5);

  // the router's power cord, from the Z plate to the router chain's head bracket
  const cord = routerCord(carriage, m);
  function setTip(pt) {
    const [x, y, z] = pt;
    gantry.position.y = y;
    carriage.position.x = x;
    slide.position.z = z;
    chainX1(x - 51);
    chainX2(x + 51);
    for (const run of chainsY) run(y + 171);
    cord(z);
  }
  for (const node of [base, gantry, carriage, slide, router]) batch(node);
  setTool(null);
  setTip([cx, cy, -40]);
  return { root, base, gantry, carriage, slide, router, dims: d, setTip, setTool, workOffset: () => [0, 0, 0] };
}
