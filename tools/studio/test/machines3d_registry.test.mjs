// The 3D model registry (twin/js/machines3d.js): a machine's own model by its preset id, the kind's
// model otherwise, and the contract's defaults filled in.
import test from 'node:test';
import assert from 'node:assert/strict';
import * as THREE from '../../twin/vendor/three.module.js';
import { buildFor, registerModel, modelId, loadModel, registeredModels } from '../../twin/js/machines3d.js';

const stub = {
  id: 'test-mill-x',
  dims: travel => ({ kind: 'vmc', travel }),
  build(travel) { const root = new THREE.Group(); root.name = 'stub'; return { root, dims: this.dims(travel), workOffset: () => [-1, -2, 0] }; },
};

test('a registered model is used by its preset id or sim.model3d, with the contract defaults', () => {
  registerModel(stub);
  assert.ok(registeredModels().includes('test-mill-x'));
  const m = buildFor('mill', { X: 762, Y: 406, Z: 508 }, { model3d: 'test-mill-x' });
  assert.equal(m.root.name, 'stub');
  assert.deepEqual(m.workOffset(), [-1, -2, 0]);
  for (const f of ['setTip', 'setTool', 'setAxes', 'setToolChanger']) assert.equal(typeof m[f], 'function');
  assert.equal(buildFor('mill', { X: 1, Y: 1, Z: 1 }, { preset: 'test-mill-x' }).root.name, 'stub');
});

test('ids are checked; a machine without a model of its own keeps its kind', async () => {
  assert.equal(modelId({ model3d: '../evil' }), null);
  assert.equal(modelId({ preset: 'haas-vf-2' }), 'haas-vf-2');
  assert.equal(modelId({ model3d: 'a', preset: 'b' }), 'a');
  assert.equal(await loadModel('no-such-machine-model'), null);
  assert.throws(() => registerModel({ id: 'Bad Id', dims() {}, build() {} }));
  assert.throws(() => registerModel({ id: 'no-build' }));
  const lathe = buildFor('lathe', { X: 100, Y: 100, Z: 100 }, { model3d: 'no-such-machine-model' });
  assert.equal(lathe.root.name, 'Lathe (no model yet)');
});
