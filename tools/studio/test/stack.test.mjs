// The stack under and around the stock in the job document (js/ws/stack.js, js/ws/doc.js)
import test from 'node:test';
import assert from 'node:assert/strict';
import { newDoc, toJobSpec, normalizeDoc } from '../js/ws/doc.js';
import { stackOf, stackForApi, defaultStack, STACK_VERSION } from '../js/ws/stack.js';

const FR = { x: 100, y: 60, z: 6 };

test('an old job (no stack on its setup) sends no stack, so it plans as it always did', () => {
  const d = newDoc({ title: 'old' });
  const { stack: _s, ...old } = d.setups[0];
  const doc = normalizeDoc({ ...d, setups: [old] });
  assert.equal(doc.setups[0].stack, undefined);
  assert.equal('stack' in toJobSpec(doc.setups[0]).spec, false);
});

test('an old router job reads as a bare spoilboard leaving a skin', () => {
  const r = stackOf({}, 'router', FR);
  assert.equal(r.legacy, true);
  assert.equal(r.stack.under, 'spoilboard');
  assert.equal(r.stack.through, 'skin');
});

test('a new job starts at the machine default and stores the version', () => {
  const s = newDoc({ title: 'new' }).setups[0];
  assert.deepEqual(s.stack, { version: STACK_VERSION, under: 'auto' });
  assert.deepEqual(toJobSpec(s).spec.stack, { version: STACK_VERSION, under: 'auto' });
  assert.equal(stackOf(s, 'mill', FR).stack.under, 'parallels');
  assert.equal(stackOf(s, 'router', FR).stack.under, 'spoilboard');
});

test('a described stack goes to the planner with its numbers', () => {
  const s = { ...defaultStack('router', FR), under: 'sheet', layer: { material: 'mdf', thickness_mm: 6 }, into_mm: 0.3 };
  const api = stackForApi(s);
  assert.equal(api.version, STACK_VERSION);
  assert.equal(api.under, 'sheet');
  assert.equal(api.into_mm, 0.3);
  assert.deepEqual(api.layer, { material: 'mdf', thickness_mm: 6 });
});
