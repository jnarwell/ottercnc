// fix2-cut: a job with one program per tool is cut program by program; Setup and Cut say when the
// plan is stale; an M0 prompt in the person's words; jog chips in inches. No DOM: node --test.
import test from 'node:test';
import assert from 'node:assert/strict';
import { stepStates, cutFromRun, checkBlocked, cutPlan, cutAllDone, programsOf, programStale, pauseWords, markStale } from '../js/views/flow_logic.js';
import { newDoc, newFeature } from '../js/ws/doc.js';

const P = ['studio/j/Setup1-201', 'studio/j/Setup1-102', 'studio/j/Setup1-302'];
const job3 = (extra = {}) => {
  const d = newDoc({ title: 'Plate', machine: 'm1' });
  const s = d.setups[0];
  const f = newFeature('hole', 1, { geometry: { cx: 10, cy: 10, dia: 8 }, depth: 6, name: 'Hole1', intent: { tolerance_mm: 0.05, finish: 'machined', priority: 'balanced' } });
  return { ...d, setups: [{ ...s, features: [{ ...f, matters: 'tolerance' }] }],
    job: { ...d.job, material: 'birch plywood', plan: { ok: true, alt: 'balanced' },
      setup: { done: true, items: {}, job_id: P[0], programs: P.map((id, i) => ({ id, tool: ['201', '102', '302'][i] })) }, ...extra } };
};
const run = (id, mode) => ({ loaded: true, id, air_done: mode === 'air', progress: { mode, state: 'done' } });

test('beginner N1: one of three programs cut is not the part; every program, in order, is', () => {
  let d = job3();
  assert.deepEqual(programsOf(d.job), P);
  let cut = cutFromRun(d.job, run(P[0], 'real'), 't1');
  d = { ...d, job: { ...d.job, cut } };
  assert.deepEqual(cut.done_ids, [P[0]]);
  assert.equal(cutAllDone(d.job), false);
  assert.notEqual(stepStates(d).cut, 'done', 'Cut is not done after the first tool');
  assert.match(checkBlocked(d), /1 of 3 are cut/);
  const cp = cutPlan(d.job);
  assert.equal(cp.next, P[1], 'the next program is the second in cutting order');
  // the next program loads: its own record, the first stays cut
  d = { ...d, job: { ...d.job, setup: { ...d.job.setup, job_id: P[1] }, cut: { done_ids: cp.done, job_id: P[1] } } };
  assert.equal(cutFromRun(d.job, run(P[0], 'real')), null, 'a run of another program is not this one');
  cut = cutFromRun(d.job, run(P[1], 'air'), 't2');
  assert.deepEqual(cut.done_ids, [P[0]]) ;
  assert.equal(cut.real_done, undefined, 'the first program\'s real cut is not carried to the second');
  d = { ...d, job: { ...d.job, cut: cutFromRun({ ...d.job, cut }, run(P[1], 'real'), 't3') } };
  d = { ...d, job: { ...d.job, setup: { ...d.job.setup, job_id: P[2] }, cut: { done_ids: cutPlan(d.job).done, job_id: P[2] } } };
  d = { ...d, job: { ...d.job, cut: cutFromRun(d.job, run(P[2], 'real'), 't4') } };
  assert.deepEqual(cutPlan(d.job).done, P);
  assert.equal(cutAllDone(d.job), true);
  assert.equal(stepStates(d).cut, 'done');
  assert.equal(checkBlocked(d), '');
});

test('a one-program job is cut by its one real cut, as before', () => {
  const d = job3();
  const one = { ...d.job, setup: { ...d.job.setup, programs: [{ id: P[0] }] } };
  assert.equal(cutAllDone({ ...one, cut: { real_done: 't', job_id: P[0] } }), true);
  const legacy = { ...d.job, setup: { done: true, job_id: P[0] } };
  assert.equal(cutAllDone({ ...legacy, cut: { real_done: 't', job_id: P[0] } }), true);
});

test('beginner N11: Setup is not "done" while the plan is stale, and says so', () => {
  let d = job3();
  d = { ...d, job: { ...d.job, setup: { ...d.job.setup, programs: [{ id: P[0] }] }, cut: { real_done: 't', air_done: 't', job_id: P[0] } } };
  assert.equal(stepStates(d).setup, 'done');
  assert.equal(programStale(d), null);
  d = { ...d, job: markStale(d.job, 'part') };
  const st = stepStates(d);
  assert.equal(st.plan, 'stale');
  assert.equal(st.setup, 'stale', 'a cut of the program written before the change does not make Setup done');
  assert.equal(programStale(d).step, 'plan');
  // re-planned, not yet written: Setup is what is stale (the programs are the old plan's)
  d = { ...d, job: { ...d.job, plan: { ...d.job.plan, plan_id: 'new' }, setup: { ...d.job.setup, plan_id: 'old' }, stale: ['setup', 'cut', 'check'] } };
  assert.equal(stepStates(d).setup, 'stale');
  assert.equal(programStale(d).step, 'setup');
  // written again from this plan: nothing is stale
  d = { ...d, job: { ...d.job, setup: { ...d.job.setup, plan_id: 'new' }, stale: ['cut', 'check'] } };
  assert.equal(programStale(d), null);
});

test('beginner N6: the M0 prompt names the feature, not its id, and says what to press', () => {
  const d = job3();
  const f = d.setups[0].features[0];
  const w = pauseWords(`set the router to DIAL 4 (~22000 rpm) for ${f.id}, let it settle (M0, line 1607)`, d);
  assert.equal(w, 'Set the router to DIAL 4 (~22000 rpm) for Hole1, let it settle, then press Continue.');
  assert.ok(!w.includes(f.id) && !/line \d/.test(w));
  assert.match(pauseWords('M0/M1 at line 12: press Continue', d), /^The program stopped for you, then press Continue\.$/);
});

test('settings 5: jog chips are round inch values in inches, mm to the server', async () => {
  const { stepChips, feedChips, lenWord, feedWord } = await import('../js/ws/units.js');
  assert.deepEqual(stepChips('in', 10).map(v => lenWord(v, 'in')), ['0.001', '0.01', '0.1'], 'a 10 mm cap leaves out the 1 in step');
  assert.deepEqual(stepChips('mm', 10), [0.01, 0.1, 1, 10]);
  assert.deepEqual(feedChips('in', true, 1000).map(v => feedWord(v, 'in')), ['4', '12', '39'], 'the cap itself, in in/min');
  assert.equal(feedChips('in', true, 1000)[1], 304.8, 'the server gets mm/min');
  assert.deepEqual(feedChips('mm', true, 1000), [100, 300, 1000]);
});
