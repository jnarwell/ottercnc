// The Shapeoko 4 XL as a three.js model (the router; machines3d.js picks a model by machine kind): base, gantry (moves in Y), carriage (X), Z slide and
// router. Ported from the design reference (Twin-Offline.html, which modelled the 4 XXL from the
// Carbide 3D assembly guide); the Y depth here is the XL's, from our travel. Dimensions in mm in
// machine coordinates (home back-right-top = 0, all axes negative). Internal profiles and the bed
// offset are illustrative: this is a picture of the machine, not its collision model.
import * as THREE from '../vendor/three.module.js';

const XXL = { width: 1270, depth: 1041.4, front: -805, travelY: 838.2 };
const DECK_Z = -100; // illustrative bed top, below the Z travel

/** Frame dimensions for the given travel (mm): the XXL's, shortened in Y by the travel difference. */
export function machineDims(travel) {
  const ty = +travel.Y || 456, tx = +travel.X || 865;
  const depth = XXL.depth - (XXL.travelY - ty);
  const arc = Math.PI * 35;
  return {
    width: XXL.width, depth, front: XXL.front + (XXL.travelY - ty), deck: DECK_Z, cx: -tx / 2,
    travel: { X: tx, Y: ty, Z: +travel.Z || 95 },
    chainLinks: Math.ceil((arc + ty / 2 + 40) / 18),
  };
}

export const mat = (color, metalness = 0.15, roughness = 0.5) =>
  new THREE.MeshStandardMaterial({ color, metalness, roughness });

export function addMesh(parent, geo, material, x, y, z) {
  const m = new THREE.Mesh(geo, material);
  m.position.set(x, y, z);
  m.castShadow = m.receiveShadow = true;
  parent.add(m);
  return m;
}

export function box(parent, material, x, y, z, w, d, h) {
  return addMesh(parent, new THREE.BoxGeometry(w, d, h), material, x, y, z);
}

export function cyl(parent, material, x, y, z, r, len, axis = "z", seg = 18) {
  const g = new THREE.CylinderGeometry(r, r, len, seg);
  if (axis === "z") g.rotateX(Math.PI / 2);
  if (axis === "x") g.rotateZ(Math.PI / 2);
  return addMesh(parent, g, material, x, y, z);
}

function taper(rTop, rBottom, len, material, x, y, z, seg = 40) {
  const g = new THREE.CylinderGeometry(rTop, rBottom, len, seg);
  g.rotateX(Math.PI / 2);
  const m = new THREE.Mesh(g, material);
  m.position.set(x, y, z);
  m.castShadow = m.receiveShadow = true;
  return m;
}

export function canvasTex(w, h) {
  const c = document.createElement("canvas");
  c.width = w;
  c.height = h;
  const tx = new THREE.CanvasTexture(c);
  tx.colorSpace = THREE.SRGBColorSpace;
  tx.anisotropy = 8;
  return { c, g: c.getContext("2d"), tx };
}

const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

// Merge static hardware separately for each moving frame, for both renderers.
export function batch(parent) {
  const sets = new Map();
  for (const part of parent.children.slice()) {
    if (!part.isMesh || part.material.map || part.material.transparent || part.userData.solo) continue;
    part.updateMatrix();
    const geo = part.geometry.clone().applyMatrix4(part.matrix);
    if (!sets.has(part.material)) sets.set(part.material, []);
    sets.get(part.material).push(geo);
    parent.remove(part);
  }
  for (const [mat, items] of sets) {
    const positions = [],
      normals = [],
      indices = [];
    for (const geo of items) {
      const offset = positions.length / 3;
      for (const v of geo.attributes.position.array) positions.push(v);
      for (const v of geo.attributes.normal.array) normals.push(v);
      if (geo.index) for (const i of geo.index.array) indices.push(i + offset);
      else for (let i = 0; i < geo.attributes.position.count; i++) indices.push(i + offset);
    }
    const geo = new THREE.BufferGeometry();
    geo.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
    geo.setAttribute("normal", new THREE.Float32BufferAttribute(normals, 3));
    geo.setIndex(indices);
    addMesh(parent, geo, mat, 0, 0, 0);
  }
}

export function buildMachine(dims) {
  const root = new THREE.Group(),
    base = new THREE.Group(),
    gantry = new THREE.Group(),
    carriage = new THREE.Group(),
    slide = new THREE.Group(),
    router = new THREE.Group();
  root.name = "Shapeoko 4 XL";
  base.name = "Hybrid table";
  gantry.name = "Y carriages and X rail";
  carriage.name = "X carrier and Z-Plus";
  slide.name = "Z slide";
  router.name = "65 mm trim router";
  root.add(base, gantry);
  gantry.add(carriage);
  carriage.add(slide);
  slide.add(router);
  const { cx, front, depth, width, deck, chainLinks } = dims,
    cy = front + depth / 2,
    rear = front + depth;
  const dark = mat(0x252b32, 0.34, 0.47),
    black = mat(0x12161b, 0.1, 0.74),
    powder = mat(0x353b42, 0.27, 0.51),
    silver = mat(0xb9c2cb, 0.74, 0.31),
    glint = mat(0xe0e5eb, 0.7, 0.22),
    raw = mat(0x84919e, 0.7, 0.38),
    inset = mat(0x404952, 0.34, 0.5),
    rubber = mat(0x181b21, 0.05, 0.8),
    brown = mat(0xa47d52, 0.03, 0.92),
    red = mat(0xbd342b, 0.15, 0.54),
    blue = mat(0x3676af, 0.25, 0.42);
  function fasten(parent, x, y, z, axis = "z", r = 4, sign = 1) {
    cyl(parent, silver, x, y, z, r, 2, axis, 12);
    cyl(
      parent,
      black,
      x + (axis === "x" ? 1.13 * sign : 0),
      y - (axis === "y" ? 1.13 * sign : 0),
      z + (axis === "z" ? 1.13 * sign : 0),
      r * 0.52,
      0.5,
      axis,
      6,
    );
  }
  function cable(parent, coords, r = 3.7, mat = rubber) {
    const path = new THREE.CatmullRomCurve3(coords.map((p) => new THREE.Vector3(...p)));
    return addMesh(parent, new THREE.TubeGeometry(path, 26, r, 8, false), mat, 0, 0, 0);
  }
  function motor(parent, x, y, z, axis) {
    const group = new THREE.Group();
    parent.add(group);
    group.position.set(x, y, z);
    if (axis === "x") group.rotation.y = Math.PI / 2;
    if (axis === "y") group.rotation.x = -Math.PI / 2;
    box(group, black, 0, 0, 0, 56, 56, 47);
    for (const side of [-1, 1]) {
      box(group, raw, 0, 0, side * 26, 57, 57, 7);
      box(group, dark, 0, 0, side * 30, 48, 48, 1);
      for (const i of [-23, 23]) for (const k of [-23, 23]) fasten(group, i, k, side * 30.1, "z", 2.6, side);
      cyl(group, inset, 0, 0, side * 30, 11, 3);
      cyl(group, silver, 0, 0, side * 34, 3.2, 8);
    }
  }
  // Extruded side plates. Points follow the perimeter in Y/Z.
  function plate(parent, x, thickness, points, mat) {
    const pos = [],
      idx = [],
      n = points.length;
    for (const side of [-1, 1]) for (const [y, z] of points) pos.push(x + (side * thickness) / 2, y, z);
    for (let i = 1; i < n - 1; i++) idx.push(0, i + 1, i, n, n + i, n + i + 1);
    for (let i = 0; i < n; i++) {
      const k = (i + 1) % n;
      idx.push(i, k, k + n, i, k + n, i + n);
    }
    const rawMesh = new THREE.BufferGeometry();
    rawMesh.setIndex(idx);
    rawMesh.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
    const mesh = rawMesh.toNonIndexed();
    mesh.computeVertexNormals();
    addMesh(parent, mesh, mat, 0, 0, 0);
  }
  function decal(parent, label, x, y, z, w, h, bg, fg) {
    const { tx, g } = canvasTex(1024, 128);
    g.fillStyle = bg;
    g.fillRect(0, 0, 1024, 128);
    g.fillStyle = fg;
    g.textAlign = "center";
    g.textBaseline = "middle";
    g.font = "bold 90px Arial, sans-serif";
    g.fillText(label, 512, 69, 958);
    addMesh(parent, new THREE.PlaneGeometry(w, h), new THREE.MeshBasicMaterial({ map: tx }), x, y, z).rotation.x = Math.PI / 2;
  }
  // Crossmembers, front and rear lips, ten longitudinal MDF infills and their T-slots.
  for (const y of [front + 25, cy - 150, cy + 150, rear - 25]) box(base, dark, cx, y, -145, 1080, 49, 31);
  for (const end of [front + 4, rear - 4]) {
    box(base, dark, cx, end, -147, 1100, 8, 33);
    for (let i = -5; i <= 5; i++) fasten(base, cx + 96 * i, end - 4, -146, "y", 3.7);
  }
  const grain = canvasTex(256, 2048),
    brush = grain.g;
  let seed = 163;
  const rand = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  const stain = brush.createLinearGradient(0, 0, 256, 0);
  for (const [p, c] of [
    [0, "#a37f57"],
    [0.055, "#c7a67c"],
    [0.5, "#cfaf87"],
    [0.95, "#c9a77e"],
    [1, "#9d7950"],
  ])
    stain.addColorStop(p, c);
  brush.fillStyle = stain;
  brush.fillRect(0, 0, 256, 2048);
  for (let i = 0; i < 38000; i++) {
    brush.fillStyle = rand() > 0.48 ? "#774d2940" : "#ffe3b54a";
    brush.fillRect(rand() * 256, rand() * 2048, rand() * 1.7 + 0.3, rand() * 4 + 0.4);
  }
  const mdf = new THREE.MeshStandardMaterial({ map: grain.tx, color: 0xf4eee6, roughness: 0.94 });
  const pitch = 98,
    bedLength = depth - 18;
  for (let i = 0; i < 10; i++) {
    const x = cx + (i - 4.5) * pitch;
    box(base, raw, x, cy, deck - 25, pitch - 0.4, bedLength, 12);
    box(base, brown, x, cy, deck - 9.6, 79, bedLength, 19);
    addMesh(base, new THREE.PlaneGeometry(79, bedLength), mdf, x, cy, deck).rotation.z = (i % 2) * Math.PI;
    for (const sign of [-1, 1]) {
      box(base, silver, x + sign * 41.5, cy, deck - 14, 3.8, bedLength, 17);
      box(base, glint, x + sign * 42.5, cy, deck - 5.7, 6, bedLength, 3);
      box(base, inset, x + sign * 46.5, cy, deck - 19, 5.2, bedLength, 1);
    }
    for (const f of [0.042, 0.36, 0.64, 0.958]) {
      const y = cy + bedLength * (f - 0.5);
      cyl(base, brown, x, y, deck + 0.02, 7.2, 0.25, "z", 16);
      cyl(base, dark, x, y, deck + 0.16, 5.8, 0.2, "z", 16);
      cyl(base, inset, x, y, deck + 0.31, 4, 0.2, "z", 10);
      cyl(base, black, x, y, deck + 0.45, 2.7, 0.1, "z", 6);
    }
  }
  const rail = 523,
    beam = 130,
    bz = 77;
  for (const sign of [-1, 1]) {
    const rx = cx + sign * rail,
      px = cx + sign * 562;
    box(base, powder, rx, cy, -135, 64, depth - 14, 52);
    box(base, silver, rx, cy, -68, 61, depth - 14, 90);
    for (const face of [-1, 1]) {
      for (const z of [-100, -69, -38]) {
        box(base, inset, rx + face * 30.6, cy, z, 1, depth - 17, 5);
        box(base, glint, rx + face * 30.7, cy, z + 3, 1, depth - 17, 1);
      }
      box(base, glint, rx + face * 27, cy, -21.8, 5, depth - 15, 4);
    }
    box(base, black, rx + sign * 8, cy, -21.6, 15, depth - 20, 3);
    box(base, dark, rx + sign * 55, cy, -148, 58, depth - 12, 8);
    box(base, powder, rx + sign * 82, cy, -121, 5, depth - 12, 62);
    for (const [end, dir] of [
      [front, 1],
      [rear, -1],
    ]) {
      box(base, dark, rx + sign * 23, end + dir * 4, -94, 117, 8, 137);
      box(base, dark, rx + sign * 3, end + dir * 4, -22, 72, 8, 15);
      box(base, black, rx + sign * 23, end + dir * 44, -164, 110, 78, 8);
      for (const dx of [-21, 21])
        for (const z of [-36, -99, -148]) fasten(base, rx + dx, end - dir * 0.4, z, "y", 5, dir);
      box(base, raw, rx + sign * 8, end + dir * 20, -19, 19, 35, 4);
      fasten(base, rx + sign * 8, end + dir * 31, -16, "z", 3.5);
    }
    // Driven Y plates, V-wheels on the rails and outboard NEMA 23s.
    plate(
      gantry,
      px,
      10,
      [
        [beam - 76, -119],
        [beam + 76, -119],
        [beam + 81, -112],
        [beam + 81, -19],
        [beam + 45, 119],
        [beam + 33, 131],
        [beam - 33, 131],
        [beam - 45, 119],
        [beam - 81, -19],
        [beam - 81, -112],
      ],
      dark,
    );
    for (const y of [beam - 61, beam + 61])
      for (const z of [-10, -121]) {
        cyl(gantry, black, rx + sign * 26, y, z, 12.2, 14, "x");
        cyl(gantry, raw, rx + sign * 33, y, z, 7.4, 13, "x", 12);
        fasten(gantry, px + sign * 6, y, z, "x", 6, sign);
      }
    for (const y of [beam - 22, beam + 22])
      for (const z of [38, 77, 115]) fasten(gantry, px + sign * 6, y, z, "x", 4.5, sign);
    motor(gantry, cx + sign * (width / 2 - 38), beam, 14, "x");
    cyl(gantry, silver, px - sign * 23, beam, 14, 9, 36, "x");
    for (const k of [-1, 1]) {
      cyl(gantry, rubber, rx + sign * 8, beam + k * 29, -7, 13, 20, "x");
      fasten(gantry, px + sign * 6, beam + k * 29, -7, "x", 4, sign);
      box(gantry, black, rx + sign * 8, beam + k * 15, 7, 15, 40, 3).rotation.x = -k * 0.79;
    }
    box(gantry, powder, px, beam - 36, 70, 11, 8, 106);
    for (const z of [38, 77, 114]) fasten(gantry, px, beam - 41, z, "y", 4);
  }
  // X extrusion rides with the two Y plates.
  box(gantry, silver, cx, beam, bz, 1114, 62, 94);
  for (const side of [-1, 1]) {
    for (const dz of [-31, 0, 31]) {
      box(gantry, inset, cx, beam + side * 31.1, bz + dz, 1114, 1, 4.6);
      box(gantry, glint, cx, beam + side * 31.3, bz + dz + 3.3, 1114, 1, 1.3);
    }
    for (const z of [29, 125]) box(gantry, glint, cx, beam + side * 27, z, 1114, 6, 4);
  }
  box(gantry, rubber, cx, beam - 6, 126, 1100, 15, 3);
  for (const side of [-1, 1]) {
    box(gantry, powder, cx + side * 527, beam - 6, 129, 42, 20, 4);
    fasten(gantry, cx + side * 514, beam - 6, 132);
  }
  decal(gantry, "S H A P E O K O", cx - 357, 98.1, 92, 225, 21, "#bcc3cc", "#252d35");
  // Belt path, carrier plate, lead screw and moving clamp.
  box(carriage, dark, 0, 87, 88, 158, 10, 192);
  box(carriage, dark, 0, 87, 185, 106, 10, 28);
  for (const side of [-1, 1]) {
    for (const z of [17, 137]) {
      cyl(carriage, rubber, side * 64, 105, z, 12.2, 15, "y");
      fasten(carriage, side * 64, 81, z, "y", 6);
    }
    cyl(carriage, black, side * 27, 124, 140, 12, 21, "y");
    fasten(carriage, side * 27, 81, 140, "y", 4.7);
    box(carriage, black, side * 16, 124, 155, 41, 15, 3).rotation.y = side * 0.96;
    box(carriage, raw, side * 35, 70, 91, 13, 17, 190);
    box(carriage, glint, side * 35, 60, 91, 9, 5, 184);
    for (const z of [9, 46, 91, 136, 172]) fasten(carriage, side * 36, 57, z, "y", 3);
  }
  motor(carriage, 0, 145, 167, "y");
  cyl(carriage, silver, 0, 120, 167, 8, 20, "y");
  box(carriage, raw, 0, 61, 191, 94, 55, 11);
  motor(carriage, 0, 61, 226, "z");
  cyl(carriage, raw, 0, 62, 93, 6, 183);
  cyl(carriage, silver, 0, 62, 170, 10, 28);
  for (let z = 6; z < 158; z += 4) cyl(carriage, glint, 0, 62, z, 6.5, 1.15, "z", 12);
  box(slide, silver, 0, 48, 134, 96, 14, 144);
  for (const side of [-1, 1]) {
    for (const z of [112, 170]) box(slide, dark, side * 34, 56, z, 22, 13, 37);
    for (const z of [73, 101, 133, 166, 195]) fasten(slide, side * 39, 40, z, "y", 4.3);
  }
  box(slide, silver, 0, 24, 106, 88, 37, 36);
  cyl(slide, silver, 0, 0, 106, 43, 36, "z", 48);
  for (const side of [-1, 1]) {
    box(slide, silver, side * 11, -38, 106, 20, 18, 36);
    for (const z of [98, 114]) fasten(slide, side * 21, -39, z, "x", 4.7, side);
  }
  box(slide, black, 0, -43, 106, 1.9, 9, 36);
  // Compact router with a vented cap, collet and fluted tool. The tool tip is local 0,0,0.
  cyl(router, silver, 0, 0, 124, 32.5, 124, "z", 48);
  for (const z of [65, 72, 132, 179, 185]) cyl(router, glint, 0, 0, z, 33, 2.4, "z", 48);
  cyl(router, black, 0, 0, 208, 35, 46, "z", 48);
  cyl(router, inset, 0, 0, 230, 34, 7, "z", 48);
  cyl(router, dark, 0, 0, 236, 28, 7, "z", 40);
  cyl(router, rubber, 0, 0, 242, 10, 9);
  for (let i = 0; i < 24; i++) {
    const angle = (i * Math.PI) / 12;
    box(router, powder, 35 * Math.cos(angle), 35 * Math.sin(angle), 215, 3, 4, 18).rotation.z = angle;
  }
  box(router, red, 0, -35, 198, 18, 4, 11);
  decal(router, "C A R B I D E", 0, -32.8, 155, 43, 11, "#20252d", "#ffffff");
  router.add(taper(32, 20, 17, raw, 0, 0, 54, 36));
  cyl(router, black, 0, 0, 43, 14, 10, "z", 24);
  cyl(router, inset, 0, 0, 34, 12, 14, "z", 6);
  cyl(router, glint, 0, 0, 27, 7.5, 3);
  const toolGroup = new THREE.Group();
  router.add(toolGroup);
  function setTool(tool) {
    toolGroup.clear();
    const dia = tool && tool.dia > 0 ? Math.min(25, tool.dia) : 6.35;
    if (tool && tool.kind === "vee") {
      const angle = ((tool.angle || 90) * Math.PI) / 180;
      const len = clamp(dia / 2 / Math.tan(angle / 2), 1, 20);
      cyl(toolGroup, raw, 0, 0, (len + 26) / 2, dia / 2, 26 - len, "z", 18);
      const cone = new THREE.ConeGeometry(dia / 2, len, 24);
      cone.rotateX(-Math.PI / 2);
      addMesh(toolGroup, cone, glint, 0, 0, len / 2);
    } else {
      cyl(toolGroup, raw, 0, 0, 13, dia / 2, 26);
      for (let i = 0; i < 2; i++)
        cable(toolGroup, Array.from({ length: 16 }, (_, k) => [
          (dia / 2 - 0.9) * Math.cos(k * 0.34 + i * Math.PI),
          (dia / 2 - 0.9) * Math.sin(k * 0.34 + i * Math.PI),
          k * 1.12,
        ]), 0.97, glint);
    }
  }
  // Two return chains on the X tray. Keep link spacing and bend radii
  // constant, shifting each bend half the distance of its moving end.
  box(gantry, dark, cx, 199, 73, 1084, 78, 6);
  box(gantry, powder, cx, 237, 84, 1084, 5, 26);
  for (const side of [-1, 1]) {
    box(carriage, raw, side * 51, 155, 166, 12, 136, 8);
    box(carriage, powder, side * 51, side < 0 ? 215 : 183, 149, 12, 9, 31);
    box(gantry, raw, cx + side * 579, beam + 41, 32, 56, 16, 7);
  }
  function chain(parent, axis, fixed, cross, level, direction, radius) {
    const group = new THREE.Group();
    parent.add(group);
    group.position.set(axis === "x" ? fixed : cross, axis === "x" ? cross : fixed, level);
    group.rotation.z = (axis === "y" ? Math.PI / 2 : 0) + (direction === 1 ? 0 : Math.PI);
    const count = axis === "y" ? chainLinks : 32,
      step = 18,
      total = count * step,
      arc = Math.PI * radius,
      links = [];
    for (let i = 0; i < count; i++) {
      const link = new THREE.Group();
      group.add(link);
      links.push(link);
      box(link, black, 0, 0, 0, step - 0.3, 25, 16);
      box(link, powder, 0, 0, 0, step - 3, 27, 18);
      box(link, rubber, 0, 0, 8.7, step - 6, 16, 1);
      cyl(link, black, 6, 0, 0, 4.8, 28, "y", 8);
    }
    return (end) => {
      const straight = (total - arc + direction * (end - fixed)) / 2;
      for (let i = 0; i < count; i++) {
        const t = (i + 0.5) * step - straight,
          ang = clamp(t / radius, 0, Math.PI);
        links[i].position.set(
          straight + Math.min(t, 0) + radius * Math.sin(ang) - Math.max(0, t - arc),
          0,
          radius * (1 - Math.cos(ang)),
        );
        links[i].rotation.y = -ang;
      }
    };
  }
  const chainX1 = chain(gantry, "x", cx - 51, 215, 87, -1, 30),
    chainX2 = chain(gantry, "x", cx + 51, 184, 87, 1, 30);
  const chainsY = [];
  for (const side of [-1, 1]) {
    const runX = cx + side * 578;
    box(base, powder, runX, cy, -40, 42, depth - 34, 5);
    chainsY.push(chain(base, "y", cy + 41, runX, -28, 1, 35));
    cable(
      gantry,
      [
        [runX, beam + 40, 42],
        [runX, beam + 82, 97],
        [cx + side * 534, 201, 109],
        [cx + side * 514, 196, 83],
      ],
      4,
    );
  }
  // Main board housing on the outside left rail.
  box(base, dark, cx - 599, cy - 62, -99, 67, 222, 96);
  for (let i = 0; i < 12; i++) box(base, black, cx - 632.8, cy - 125 + i * 11, -98, 1.1, 4, 46);
  box(base, blue, cx - 603, cy - 174, -93, 26, 4, 14);
  cable(
    base,
    [
      [cx - 590, cy - 174, -117],
      [cx - 593, cy - 199, -111],
      [cx - 591, cy - 203, -65],
      [cx - 582, cy - 174, -42],
      [cx - 578, cy, -33],
    ],
    5,
  );
  // Moving power cord joins a bracket on the stationary part of the X carrier.
  const line = new THREE.CatmullRomCurve3(Array.from({ length: 6 }, () => new THREE.Vector3()));
  let cord,
    priorZ = Infinity;
  function setTip(pt) {
    const [x, y, z] = pt;
    gantry.position.y = y;
    carriage.position.x = x;
    slide.position.z = z;
    chainX1(x - 51);
    chainX2(x + 51);
    for (const run of chainsY) run(y + 171);
    if (z !== priorZ) {
      const bends = [
        [0, 0, 245 + z],
        [-9, 0, 290 + z],
        [-66, 45, 307 + z * 0.57],
        [-83, 109, 283 + z * 0.45],
        [-73, 190, 226 + z * 0.2],
        [-51, 219, 156],
      ];
      bends.forEach((p, i) => line.points[i].fromArray(p));
      line.updateArcLengths();
      if (cord) {
        cord.geometry.dispose();
        cord.geometry = new THREE.TubeGeometry(line, 28, 4.6, 9, false);
      } else cord = addMesh(carriage, new THREE.TubeGeometry(line, 28, 4.6, 9, false), rubber, 0, 0, 0);
      priorZ = z;
    }
  }
  for (const node of [base, gantry, carriage, slide, router]) batch(node);
  setTool(null);
  setTip([cx, front + depth / 2, -40]);
  return { root, gantry, carriage, slide, router, dims, setTip, setTool };
}
