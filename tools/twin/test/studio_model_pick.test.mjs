// node --test tools/twin/test: Studio draws a machine's own 3D model (studio/js/viewport/modelref.js
// -> scene.setMachine -> machines3d loadModel / buildFor). Before 2026-12-26 Studio passed no info
// for a router, so the registry was never consulted and every router drew the generic model.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

globalThis.document ??= {
  createElement: () => ({
    width: 0, height: 0,
    getContext: () => ({ createLinearGradient: () => ({ addColorStop() {} }), fillRect() {}, fillStyle: '' }),
  }),
};

const TOOLS = join(dirname(fileURLToPath(import.meta.url)), '..', '..');
const { machineModel } = await import(join(TOOLS, 'studio/js/viewport/modelref.js'));
const M3 = await import(join(TOOLS, 'twin/js/machines3d.js'));

/** a server that answers like studioapi for one machine */
function server({ kind = 'router', model = {}, haas = null } = {}) {
  const asked = [];
  const get = async path => {
    asked.push(path);
    if (path.endsWith('/profile')) return { ok: true, data: { kind, params: { travel_x_mm: { value: 400 }, travel_y_mm: { value: 300 }, travel_z_mm: { value: 380 } } } };
    if (path.endsWith('/model')) return { ok: true, data: model };
    if (path.endsWith('/control')) return { ok: !!haas, data: haas };
    return { ok: false };
  };
  return { get, asked };
}

test('a router names its own model: the server\'s model3d reaches the viewport', async () => {
  const s = server({ model: { model3d: 'x-carve-pro-4x4', preset: 'x-carve-pro-4x2', from: 'profile' } });
  const mm = await machineModel({ id: 'xc', connection: { kind: 'profile-only' } }, s.get);
  assert.equal(mm.kind, 'router');
  assert.equal(mm.travel, null, 'a router keeps the live travel');
  assert.equal(M3.modelId(mm.info), 'x-carve-pro-4x4');
  assert.ok(s.asked.includes('/api/studio/machines/xc/model'));
});

test('the registry is consulted: the named model is drawn, not the generic router', async () => {
  // a marker model under the name the server gives: buildFor must return its root
  const marker = { isMarker: true, children: [], traverse() {} };
  M3.registerModel({ id: 'test-marker-model', dims: () => ({ kind: 'router' }), build: () => ({ root: marker, dims: { kind: 'router' } }) });
  const s = server({ model: { model3d: 'test-marker-model', preset: 'test-marker-model' } });
  const mm = await machineModel({ id: 'tm', connection: { kind: 'this-server' } }, s.get);
  const travel = { X: 800, Y: 800, Z: 100 };
  assert.equal(M3.buildFor(mm.kind, travel, mm.info).root, marker, 'the named model, not the generic router');
  assert.notEqual(M3.buildFor('router', travel, {}).root, marker);
  // and a real model file loads by the same name
  await M3.loadModel('x-carve-pro-4x4');
  assert.ok(M3.registeredModels().includes('x-carve-pro-4x4'));
});

test('no model known: the generic model (a profile-only machine with no preset)', async () => {
  const s = server({ model: {} });
  const mm = await machineModel({ id: 'my-router', connection: { kind: 'profile-only' } }, s.get);
  assert.equal(M3.modelId(mm.info), null);
});

test('a Haas keeps what its control said and gains its model', async () => {
  const s = server({ kind: 'mill', model: { model3d: 'haas-vf-2', preset: 'haas-vf-2' }, haas: { identity: { model: 'VF2' }, options: {} } });
  const mm = await machineModel({ id: 'h', connection: { kind: 'haas' } }, s.get, { haasInfo: c => ({ model: c.identity.model, pockets: 20 }) });
  assert.equal(mm.kind, 'mill');
  assert.deepEqual(mm.travel, { X: 400, Y: 300, Z: 380 });
  assert.equal(mm.info.pockets, 20);
  assert.equal(M3.modelId(mm.info), 'haas-vf-2');
});

test('Studio wires it: app.js draws what machineModel says, and setMachine loads the model first', () => {
  const app = readFileSync(join(TOOLS, 'studio/js/app.js'), 'utf8');
  const scene = readFileSync(join(TOOLS, 'studio/js/viewport/scene.js'), 'utf8');
  assert.match(app, /await machineModel\(m, get/);
  assert.match(app, /scene\.setMachine\(mm\.kind, mm\.travel \|\| travel, mm\.info\)/);
  assert.match(scene, /await loadModel\(modelId\(nextInfo\)\)/);
});
