// Which 3D machine model to draw, by the machine's kind (profile "kind"): a router is the
// Shapeoko-style gantry (machine3d.js), a mill is a vertical machining centre (vmc3d.js). A lathe
// has its slot here and draws as nothing until it has a model of its own: never as another kind.
//
// Every model returns { root, dims, setTip(p), setTool(t), workOffset() }, where workOffset() is
// where the machine-coordinate frame sits in the world now (zero for a gantry, whose bed is
// still; the table's travel for a VMC, whose table moves).
import * as THREE from '../vendor/three.module.js';
import { buildMachine, machineDims } from './machine3d.js';
import { buildVmc, vmcDims } from './vmc3d.js';

const ZERO = () => [0, 0, 0];

function router(travel) {
  const dims = { kind: 'router', ...machineDims(travel) };
  const m = buildMachine(dims);
  return { ...m, dims, workOffset: ZERO };
}

function mill(travel, info) {
  return buildVmc(vmcDims(travel, info));
}

function lathe(travel) {
  const dims = { kind: 'lathe', ...machineDims(travel) };
  const root = new THREE.Group();
  root.name = 'Lathe (no model yet)';
  return { root, dims, setTip() {}, setTool() {}, workOffset: ZERO };
}

export const MODELS = Object.freeze({ router, mill, lathe });

/** kind: 'router' | 'mill' | 'lathe' (anything else draws as a router, the default kind) */
export function buildFor(kind, travel, info = {}) {
  return (MODELS[kind] || MODELS.router)(travel, info);
}
