// node --test tools/twin/test  (no browser): which transport bar the twin shows.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { transportLayout } from '../js/transport_layout.js';

test('machine tab with nothing to preview shows the jog help', () => {
  assert.equal(transportLayout({ mode: 'machine', motion: 'continuous', track: null, live: null }), 'jogging');
  assert.equal(transportLayout({ mode: 'machine', motion: 'step', track: null, live: null }), 'jogging');
});

test('a demo or go-to preview on the machine tab shows play, seek and speed (the demo bug)', () => {
  const track = { kind: 'plan' };
  assert.equal(transportLayout({ mode: 'machine', motion: 'continuous', track, live: null }), 'previewing');
  assert.equal(transportLayout({ mode: 'machine', motion: 'step', track, live: null }), 'previewing');
});

test('a plan running on the machine shows its live progress, not the jog help', () => {
  const live = { title: 'Square', frac: 0.2 };
  assert.equal(transportLayout({ mode: 'machine', motion: 'continuous', track: null, live }), 'previewing');
});

test('sequence mode keeps its compact bar; test and cut tabs the full bar', () => {
  assert.equal(transportLayout({ mode: 'machine', motion: 'sequence', track: null, live: null }), 'sequencing');
  assert.equal(transportLayout({ mode: 'test', motion: 'continuous', track: null, live: null }), '');
  assert.equal(transportLayout({ mode: 'cut', motion: 'step', track: { kind: 'job' }, live: null }), '');
});
