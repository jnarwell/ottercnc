// Parts shared by the Carbide 3D Shapeoko models (shapeoko-4-xl.js, shapeoko-3.js): materials, small
// helpers, the NEMA 23 motor, drag chains, the Z-Plus X/Z carriage with its 65 mm router mount, and the
// Carbide Compact Router. Each model cites where the parts' numbers come from in its own SOURCES.md
// (docs/machines/<id>/SOURCES.md); the shapes were first drawn for the Shapeoko 4 XL and are factored
// here so the Shapeoko 3, which ships the same Z-Plus and router (its 2020 assembly guide), draws the
// same geometry instead of a copy.
import * as THREE from '../../vendor/three.module.js';
import { mat, addMesh, box, cyl } from '../machine3d.js';

export const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

/** One set of materials per build (machine3d.js batch() merges meshes by material identity). */
export function palette() {
  const m = {
    dark: mat(0x252b32, 0.34, 0.47), black: mat(0x12161b, 0.1, 0.74), powder: mat(0x353b42, 0.27, 0.51),
    silver: mat(0xb9c2cb, 0.74, 0.31), glint: mat(0xe0e5eb, 0.7, 0.22), raw: mat(0x84919e, 0.7, 0.38),
    inset: mat(0x404952, 0.34, 0.5), rubber: mat(0x181b21, 0.05, 0.8), brown: mat(0xa47d52, 0.03, 0.92),
    red: mat(0xbd342b, 0.15, 0.54), blue: mat(0x3676af, 0.25, 0.42), alu: mat(0xc4ccd4, 0.62, 0.36),
  };
  m.flange = m.dark.clone();
  m.flange.side = THREE.DoubleSide;
  return m;
}

export function taper(rTop, rBottom, len, material, x, y, z, seg = 40) {
  const g = new THREE.CylinderGeometry(rTop, rBottom, len, seg);
  g.rotateX(Math.PI / 2);
  const mesh = new THREE.Mesh(g, material);
  mesh.position.set(x, y, z);
  mesh.castShadow = mesh.receiveShadow = true;
  return mesh;
}

/** Helpers bound to one palette. */
export function kit(m) {
  const { silver, black, rubber, raw, dark, inset, powder } = m;
  function fasten(parent, x, y, z, axis = 'z', r = 4, sign = 1) {
    cyl(parent, silver, x, y, z, r, 2, axis, 12);
    cyl(parent, black, x + (axis === 'x' ? 1.13 * sign : 0), y - (axis === 'y' ? 1.13 * sign : 0),
      z + (axis === 'z' ? 1.13 * sign : 0), r * 0.52, 0.5, axis, 6);
  }
  function cable(parent, coords, r = 3.7, material = rubber) {
    const path = new THREE.CatmullRomCurve3(coords.map(p => new THREE.Vector3(...p)));
    return addMesh(parent, new THREE.TubeGeometry(path, 26, r, 8, false), material, 0, 0, 0);
  }
  // NEMA 23, 56.4 mm square frame (both machines' guides: "Nema 23 Stepper Motor")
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
    return group;
  }
  // a flat outline in the Y-Z plane, thickness along X (gantry plates)
  function plate(parent, x, thickness, points, material) {
    const pos = [], idx = [], n = points.length;
    for (const side of [-1, 1]) for (const [y, z] of points) pos.push(x + (side * thickness) / 2, y, z);
    for (let i = 1; i < n - 1; i++) idx.push(0, i + 1, i, n, n + i, n + i + 1);
    for (let i = 0; i < n; i++) { const k = (i + 1) % n; idx.push(i, k, k + n, i, k + n, i + n); }
    const g = new THREE.BufferGeometry();
    g.setIndex(idx);
    g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
    const mesh = g.toNonIndexed();
    mesh.computeVertexNormals();
    return addMesh(parent, mesh, material, 0, 0, 0);
  }
  // the same extrusion in the X-Z plane, thickness along Y (endplates)
  function plateY(parent, y, thickness, points, material) {
    const pos = [], idx = [], n = points.length;
    for (const side of [-1, 1]) for (const [x, z] of points) pos.push(x, y + (side * thickness) / 2, z);
    for (let i = 1; i < n - 1; i++) idx.push(0, i, i + 1, n, n + i + 1, n + i);
    for (let i = 0; i < n; i++) { const k = (i + 1) % n; idx.push(i, k + n, k, i, i + n, k + n); }
    const g = new THREE.BufferGeometry();
    g.setIndex(idx);
    g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
    const mesh = g.toNonIndexed();
    mesh.computeVertexNormals();
    const out = addMesh(parent, mesh, material, 0, 0, 0);
    out.material = material.clone();
    out.material.side = THREE.DoubleSide; // the outline's winding flips with the side it is on
    out.userData.solo = true;
    return out;
  }
  // plain label plates: no maker's marks or decals are drawn
  function plaque(parent, x, y, z, w, h, bg) {
    addMesh(parent, new THREE.PlaneGeometry(w, h), new THREE.MeshBasicMaterial({ color: bg }), x, y, z).rotation.x = Math.PI / 2;
  }
  // a drag chain of `count` 18 mm links with a constant bend radius; returns move(end)
  function chain(parent, axis, fixed, cross, level, direction, radius, count) {
    const group = new THREE.Group();
    parent.add(group);
    group.position.set(axis === 'x' ? fixed : cross, axis === 'x' ? cross : fixed, level);
    group.rotation.z = (axis === 'y' ? Math.PI / 2 : 0) + (direction === 1 ? 0 : Math.PI);
    const step = 18, total = count * step, arc = Math.PI * radius, links = [];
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
  return { fasten, cable, motor, plate, plateY, plaque, chain };
}

/** The Z-Plus X/Z carriage in the carriage group (the X rail's centre at y 130, z 77), its Z plate and
 *  65 mm router mount in the slide group. wheelZ: the two rows of carriage V-wheels, above and below
 *  the X rail; zMotorZ: the Z motor's centre (the machine's overall height decides it). */
export function zPlus(carriage, slide, k, m, { wheelZ = [17, 137], zMotorZ }) {
  const { dark, rubber, black, raw, glint, silver, powder } = m;
  const { fasten, motor } = k;
  box(carriage, dark, 0, 87, 88, 158, 10, 192);
  box(carriage, dark, 0, 87, 185, 106, 10, 28);
  for (const side of [-1, 1]) {
    for (const z of wheelZ) {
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
  // Z motor raised on its coupler housing to the machine's overall height
  const couplerLo = 196.5, couplerHi = zMotorZ - 30.5;
  for (const sx of [-1, 1]) for (const sy of [-1, 1]) cyl(carriage, silver, sx * 23, 61 + sy * 23, (couplerLo + couplerHi) / 2, 3, couplerHi - couplerLo, 'z', 10);
  cyl(carriage, glint, 0, 62, (couplerLo + couplerHi) / 2, 10, Math.max(1, couplerHi - couplerLo - 6), 'z', 18);
  motor(carriage, 0, 61, zMotorZ, 'z');
  cyl(carriage, raw, 0, 62, 93, 6, 183);
  cyl(carriage, silver, 0, 62, 170, 10, 28);
  for (let z = 6; z < 158; z += 4) cyl(carriage, glint, 0, 62, z, 6.5, 1.15, 'z', 12);
  box(slide, dark, 0, 48, 134, 96, 14, 144); // black Z plate
  for (const side of [-1, 1]) {
    for (const z of [112, 170]) box(slide, dark, side * 34, 56, z, 22, 13, 37);
    for (const z of [73, 101, 133, 166, 195]) fasten(slide, side * 39, 40, z, 'y', 4.3);
  }
  mount65(slide, k, m);
}

/** The black 65 mm router mount, clamping the router body at slide z 88..124. */
export function mount65(slide, k, m) {
  const { powder, black } = m;
  box(slide, powder, 0, 24, 106, 88, 37, 36);
  cyl(slide, powder, 0, 0, 106, 43, 36, 'z', 48);
  for (const side of [-1, 1]) {
    box(slide, powder, side * 11, -38, 106, 20, 18, 36);
    for (const z of [98, 114]) k.fasten(slide, side * 21, -39, z, 'x', 4.7, side);
  }
  box(slide, black, 0, -43, 106, 1.9, 9, 36);
}

/** The Carbide Compact Router: 65 mm body, collet and a tool group; the tool tip is local 0,0,0.
 *  Returns setTool(tool). */
export function compactRouter(router, k, m) {
  const { silver, glint, black, inset, dark, rubber, powder, red, raw } = m;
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
  k.plaque(router, 0, -32.8, 155, 43, 11, '#20252d');
  router.add(taper(32, 20, 17, raw, 0, 0, 54, 36));
  cyl(router, black, 0, 0, 43, 14, 10, 'z', 24);
  cyl(router, inset, 0, 0, 34, 12, 14, 'z', 6);
  cyl(router, glint, 0, 0, 27, 7.5, 3);
  const toolGroup = new THREE.Group();
  router.add(toolGroup);
  return function setTool(tool) {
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
        k.cable(toolGroup, Array.from({ length: 16 }, (_, j) => [
          (dia / 2 - 0.9) * Math.cos(j * 0.34 + i * Math.PI), (dia / 2 - 0.9) * Math.sin(j * 0.34 + i * Math.PI), j * 1.12,
        ]), 0.97, glint);
    }
  };
}

/** The router's power cord from the router top (follows Z) to `anchor` on the carriage; returns
 *  update(z), which rebuilds the tube only when Z changed. */
export function routerCord(carriage, m, anchor = [-51, 219, 156]) {
  const line = new THREE.CatmullRomCurve3(Array.from({ length: 6 }, () => new THREE.Vector3()));
  let cord, priorZ = Infinity;
  return z => {
    if (z === priorZ) return;
    [[0, 0, 245 + z], [-9, 0, 290 + z], [-66, 45, 307 + z * 0.57], [-83, 109, 283 + z * 0.45], [-73, 190, 226 + z * 0.2], anchor]
      .forEach((p, i) => line.points[i].fromArray(p));
    line.updateArcLengths();
    if (cord) { cord.geometry.dispose(); cord.geometry = new THREE.TubeGeometry(line, 28, 4.6, 9, false); }
    else cord = addMesh(carriage, new THREE.TubeGeometry(line, 28, 4.6, 9, false), m.rubber, 0, 0, 0);
    priorZ = z;
  };
}
