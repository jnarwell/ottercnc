// Pieces the Onefinity models share (onefinity-elite-journeyman.js, onefinity-woodworker.js): the
// end-casting outline extruded along Y, the drag chain that rolls over as an axis moves, and the
// tool in the collet. Not a machine model itself (machines3d.js loads models by preset id, and no
// preset is called this).
import * as THREE from '../../vendor/three.module.js';
import { addMesh, box, cyl } from '../machine3d.js';

export const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

/** A symmetric outline [[half width, height], ...] (bottom to top, one side) as a shape in (x, y),
 *  with round holes [[x, y, r], ...]. */
export function outlineShape(outline, holes = []) {
  const pts = [...outline.map(([x, h]) => [x, h]), ...outline.slice().reverse().map(([x, h]) => [-x, h])];
  const shape = new THREE.Shape(pts.map(([x, y]) => new THREE.Vector2(x, y)));
  for (const [x, y, r] of holes) {
    const hole = new THREE.Path();
    hole.absarc(x, y, r, 0, Math.PI * 2, true);
    shape.holes.push(hole);
  }
  return shape;
}

/** Extrude a shape drawn in (x, z) along Y, centred on y; its z = 0 at zBase. */
export function extrudeY(parent, material, shape, depth, x, y, zBase) {
  const geo = new THREE.ExtrudeGeometry(shape, { depth, bevelEnabled: false, curveSegments: 20 });
  geo.rotateX(Math.PI / 2);         // shape y -> z, extrusion +z -> -y
  geo.translate(0, depth / 2, 0);
  return addMesh(parent, geo, material, x, y, zBase);
}

/** A drag chain of `count` links fixed at `fixed` along `axis`, rolling over with radius `radius`;
 *  returns update(end) that lays the links for the moving end's position. */
export function dragChain(parent, mats, axis, fixed, cross, level, direction, radius, count, w = 34) {
  const group = new THREE.Group();
  parent.add(group);
  group.position.set(axis === 'x' ? fixed : cross, axis === 'x' ? cross : fixed, level);
  group.rotation.z = (axis === 'y' ? Math.PI / 2 : 0) + (direction === 1 ? 0 : Math.PI);
  const step = 18, total = count * step, arc = Math.PI * radius, links = [];
  for (let i = 0; i < count; i++) {
    const link = new THREE.Group();
    group.add(link);
    links.push(link);
    box(link, mats.rubber, 0, 0, 0, step - 0.4, w, 14);
    box(link, mats.black, 0, 0, 7.4, step - 4, w - 6, 1);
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

/** setTool(tool) for a group whose z = 0 is the tool tip: an end mill or a vee bit, 24 mm out. */
export function toolSetter(toolGroup, mats) {
  return function setTool(tool) {
    toolGroup.clear();
    const dia = tool && tool.dia > 0 ? Math.min(25, tool.dia) : 6.35;
    if (tool && tool.kind === 'vee') {
      const angle = ((tool.angle || 90) * Math.PI) / 180;
      const len = clamp(dia / 2 / Math.tan(angle / 2), 1, 20);
      cyl(toolGroup, mats.raw, 0, 0, (len + 24) / 2, dia / 2, 24 - len, 'z', 18);
      const cone = new THREE.ConeGeometry(dia / 2, len, 24);
      cone.rotateX(-Math.PI / 2);
      addMesh(toolGroup, cone, mats.glint, 0, 0, len / 2);
    } else {
      cyl(toolGroup, mats.raw, 0, 0, 12, dia / 2, 24, 'z', 18);
    }
  };
}

/** A ball screw of radius r (to the thread crest) and length len along 'x' | 'y' | 'z', centred on
 *  (x, y, z): a root cylinder and the thread as a helix of the screw's own lead. */
export function ballScrew(parent, mats, x, y, z, r, len, axis, lead) {
  const turns = Math.max(1, Math.round(len / lead));
  class Helix extends THREE.Curve {
    getPoint(t, out = new THREE.Vector3()) {
      const a = t * turns * Math.PI * 2, rr = r * 0.82;
      return out.set(rr * Math.cos(a), rr * Math.sin(a), (t - 0.5) * len);
    }
  }
  const g = new THREE.TubeGeometry(new Helix(), turns * 10, r * 0.2, 4, false);
  const core = new THREE.CylinderGeometry(r * 0.8, r * 0.8, len, 16);
  core.rotateX(Math.PI / 2);                     // both along z
  for (const geo of [g, core]) {
    if (axis === 'x') geo.rotateY(Math.PI / 2);
    if (axis === 'y') geo.rotateX(Math.PI / 2);
  }
  addMesh(parent, core, mats.root, x, y, z);
  return addMesh(parent, g, mats.thread, x, y, z);
}
