// Which 3D machine model to draw. A machine whose profile names a model (sim.model3d, else its preset
// id) is drawn by twin/js/models/<id>.js (the contract in docs/machines/PROCESS.md) once that module
// is loaded; otherwise by its kind: a router is the Shapeoko-style gantry (machine3d.js), a mill is a
// vertical machining centre (vmc3d.js). A lathe has its slot here and draws as nothing until it has
// a model of its own: never as another kind.
//
// Every model returns { root, dims, setTip(p), setTool(t), workOffset() }, where workOffset() is
// where the machine-coordinate frame sits in the world now (zero for a gantry, whose bed is
// still; the table's travel for a VMC, whose table moves); optionally setAxes({A}) and
// setToolChanger(state) for a rotary and a tool changer (no-ops here when a model has none).
//
// buildFor() stays synchronous for its callers: a per-machine model is used when it is already
// loaded (loadModel(id) / buildForAsync(), or `ready`, which loads the simulated machine's model
// named by /api/machines on a page served by gserve).
import * as THREE from '../vendor/three.module.js';
import { buildMachine, machineDims } from './machine3d.js';
import { buildVmc, vmcDims } from './vmc3d.js';

const ZERO = () => [0, 0, 0];
const NOOP = () => {};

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

// ---------------------------------------------------------------- per-machine models (registry)
const REGISTRY = new Map(); // id -> module { id, dims(travel, info), build(travel, info) }
const MISSING = new Set(); // ids whose module is not there (asked once)
const ID = /^[a-z0-9][a-z0-9-]{0,63}$/;

/** Register a model module (the contract's shape); returns its id. */
export function registerModel(mod) {
  if (!mod || typeof mod.id !== 'string' || !ID.test(mod.id)) throw new Error('model: id must be a preset id');
  if (typeof mod.build !== 'function' || typeof mod.dims !== 'function') throw new Error(`model ${mod.id}: needs dims() and build()`);
  REGISTRY.set(mod.id, mod);
  MISSING.delete(mod.id);
  return mod.id;
}

export function registeredModels() { return [...REGISTRY.keys()]; }

/** The model id a machine names: sim.model3d, else its preset id (info.model3d | info.preset). */
export function modelId(info = {}) {
  const id = info && (info.model3d || info.preset);
  return typeof id === 'string' && ID.test(id) ? id : null;
}

/** Load twin/js/models/<id>.js into the registry; the module, or null when there is none. */
export async function loadModel(id) {
  if (!id || !ID.test(id)) return null;
  if (REGISTRY.has(id)) return REGISTRY.get(id);
  if (MISSING.has(id)) return null;
  try {
    const mod = await import(`./models/${id}.js`);
    registerModel(mod);
    return mod;
  } catch (err) {
    MISSING.add(id);
    return null;
  }
}

function contract(m, kind) {
  if (!m || !m.root || !m.dims) throw new Error('model build() must return { root, dims, ... }');
  return { setTip: NOOP, setTool: NOOP, workOffset: ZERO, setAxes: NOOP, setToolChanger: NOOP, ...m,
    dims: { kind: m.dims.kind || (kind === 'mill' ? 'vmc' : kind), ...m.dims } };
}

/** kind: 'router' | 'mill' | 'lathe' (anything else draws as a router, the default kind); info.model3d /
 * info.preset: the machine's own model when it is loaded. */
export function buildFor(kind, travel, info = {}) {
  const mod = REGISTRY.get(modelId(info));
  if (mod) {
    try {
      return contract(mod.build(travel, info), kind);
    } catch (err) {
      console.error(`3D model ${mod.id} failed; drawing the ${kind} model`, err);
    }
  }
  return (MODELS[kind] || MODELS.router)(travel, info);
}

/** buildFor after loading the machine's own model (if it has one). */
export async function buildForAsync(kind, travel, info = {}) {
  await loadModel(modelId(info));
  return buildFor(kind, travel, info);
}

/** On a page served by gserve: the model of the machine this server simulates, loaded (or null). */
export const ready = (async () => {
  if (typeof fetch !== 'function' || typeof location === 'undefined') return null;
  try {
    const r = await fetch('/api/machines', { credentials: 'same-origin' });
    if (!r.ok) return null;
    const ms = await r.json();
    const m = Array.isArray(ms) ? ms[0] : null;
    return m ? await loadModel(modelId(m)) : null;
  } catch (err) {
    return null;
  }
})();
