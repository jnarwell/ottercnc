// Bug hunt fix round (job batch): the job's own rules with no DOM. Setup says a zero outside the
// machine's reach before Cut does; Check sends only a real cut of the current plan; a new program
// starts its own cut record; lengths follow Units: mm / in. node --test.
import test from 'node:test';
import assert from 'node:assert/strict';
import { reachProblems, checkBlocked, cutFromRun, stepStates } from '../js/views/flow_logic.js';
import { fmtLen, lenText, sizeText, lenStep, PLATE_DEFAULT } from '../js/ws/units.js';
import { newDoc, newFeature } from '../js/ws/doc.js';

const BOX = { lo: [-863, -454, -93], hi: [-1, -1, -1] };   // the simulator's homed box

test('a work zero outside the machine says so at Setup (beginner M11)', () => {
  const blank = { x: 70, y: 50, z: 6 };
  assert.deepEqual(reachProblems([-400, -150, -60], blank, BOX, 6), [], 'mid-bed fits');
  const home = reachProblems([-3, -3, -3], blank, BOX, 6);
  assert.equal(home.length, 3, 'zero at the home corner: X, Y and the lift above the stock all miss');
  assert.match(home[0], /^X: the stock reaches 68\.0 mm past/);
  assert.match(home[2], /^Z: the tool needs 3\.0 mm above/);
  const deep = reachProblems([-400, -150, -90], blank, BOX, 6);
  assert.equal(deep.length, 1);
  assert.match(deep[0], /^Z: the cut goes 6\.0 mm down/);
  assert.match(reachProblems([-3, -3, -60], blank, BOX, 6, 'in')[0], /in past/, 'in the person\'s units');
  assert.deepEqual(reachProblems([-3, -3, -3], blank, null, 6), [], 'not homed: nothing to check against');
  assert.deepEqual(reachProblems([null, -3, -3], blank, BOX, 6), []);
});

const planned = () => {
  const d = newDoc({ title: 'Job 1', machine: 'm1' });
  const s = d.setups[0];
  const f = newFeature('hole', 1, { geometry: { cx: 10, cy: 10, dia: 8 }, depth: 6, name: 'Hole1', intent: { tolerance_mm: 0.05, finish: 'machined', priority: 'balanced' } });
  return { ...d, setups: [{ ...s, features: [{ ...f, matters: 'tolerance' }] }],
    job: { ...d.job, material: 'birch plywood', plan: { ok: true, alt: 'balanced' }, setup: { items: {}, job_id: 'studio/j/Setup1' } } };
};

test('Check sends only a real cut of the current plan (beginner M10)', () => {
  const d = planned();
  assert.match(checkBlocked({ ...d, job: { ...d.job, plan: null } }), /^Plan the part first/);
  assert.match(checkBlocked(d), /^Cut the part first/, 'never cut');
  const cut = { real_done: 't', job_id: 'studio/j/Setup1' };
  assert.equal(checkBlocked({ ...d, job: { ...d.job, cut } }), '');
  assert.match(checkBlocked({ ...d, job: { ...d.job, cut, stale: ['plan', 'setup', 'cut', 'check'] } }), /changed since it was cut/, 'a feature edited after the cut');
  assert.match(checkBlocked({ ...d, job: { ...d.job, cut: { ...cut, job_id: 'studio/j/old' } } }), /older program/);
});

test('a newly written program starts its own cut record (beginner m25)', () => {
  const d = planned();
  const old = { air_done: 'a', real_done: 'r', job_id: 'studio/j/old' };
  const js = { loaded: true, id: 'studio/j/Setup1', air_done: false, progress: { mode: 'air', state: 'done' } };
  const next = cutFromRun({ ...d.job, cut: old }, js, 't');
  assert.deepEqual(next, { job_id: 'studio/j/Setup1', air_done: 't' }, 'the old program\'s real cut is not carried over');
  const st = stepStates({ ...d, job: { ...d.job, cut: { ...next, real_done: 't2' } } });
  assert.equal(st.cut, 'done');
});

test('lengths follow Units: mm / in (settings 2)', () => {
  assert.equal(fmtLen(25.4, 'in', 1), '1.000');
  assert.equal(fmtLen(6, 'mm', 2), '6.00');
  assert.equal(lenText(12, 'in', 2), '0.4724 in');
  assert.equal(sizeText([90, 60, 6], 'mm', 1), '90.0 × 60.0 × 6.0 mm');
  assert.equal(sizeText([25.4, 50.8, 6.35], 'in', 1), '1.000 × 2.000 × 0.250 in');
  assert.equal(lenStep('in', 1), 0.1);
  assert.equal(lenStep('mm', 0.5), 0.5);
  assert.equal(fmtLen(null, 'in'), '-');
});

test('Setup names the first tool the program runs, not the first feature\'s (beginner M9)', async () => {
  const { toolsInOrder } = await import('../js/views/flow_logic.js');
  const res = { choices: { f1: { tool: '251' }, f2: { tool: '102' } }, jobs: [{ name: 'Setup1-102', tool: '102' }, { name: 'Setup1-251', tool: '251' }] };
  assert.deepEqual(toolsInOrder(res), ['102', '251']);
  assert.deepEqual(toolsInOrder({ choices: { f1: { tool: 251 }, f2: null } }), ['251'], 'no programs listed: the planned features');
  assert.deepEqual(toolsInOrder(null), []);
});

test('the runner\'s travel refusal reads as words (beginner M11)', async () => {
  const { plainError } = await import('../js/core/humane.js');
  assert.equal(plainError('X/Y/Z outside the allowed region (homed box)'), 'the cut runs past the machine\'s X, Y, Z travel at this work zero');
  assert.equal(plainError('X outside the allowed region (homed box): 35.0 mm past the left end of X: set work zero X at least that much further right'), 'the cut runs past the machine\'s X travel at this work zero: 35.0 mm past the left end of X: set work zero X at least that much further right');
  assert.equal(plainError('machine is outside the allowed region (homed box)'), 'machine is outside the allowed region (homed box)', 'not an axis list: unchanged');
});

test('hunt 2: the starting plate in inches is round stock, read at one precision', () => {
  const [w, d, t] = PLATE_DEFAULT.in;
  assert.equal(sizeText([w, d, t], 'in', 1), '3.000 × 2.000 × 0.250 in');
  assert.equal(sizeText(PLATE_DEFAULT.mm, 'mm', 1), '80.0 × 50.0 × 6.0 mm');
  assert.equal(lenText(t, 'in', 1), '0.250 in', 'a feature depth and the blank use the same digits');
});
