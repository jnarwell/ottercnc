// Audit 2 (UI half): progress and ETA, the DRO, words shown to people, plans the solver could not
// make, step boxes that follow what happened, and a job tab's own program. No DOM: node --test.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readProgress } from '../js/ws/progress.js';
import { droView, droSource, haasWorkZero } from '../js/ws/dro.js';
import { plainError, keyWords, plainNote } from '../js/core/humane.js';
import { stepStates, planWords, plannedChoices, worstError, planErrors, cutFromRun, ownProgram, checkRows, setupProgress, HAAS_SETUP_ITEMS } from '../js/views/flow_logic.js';
import { newDoc, newFeature } from '../js/ws/doc.js';
import { nextTitle } from '../js/tabmodel.js';

const plate = () => {
  const d = newDoc({ title: 'Job 1', machine: 'm1' });
  const s = d.setups[0];
  return { ...d, setups: [{ ...s, features: [newFeature('profile', 1, { geometry: { rect: [0, 0, 80, 50] }, depth: 6, name: 'Outline', intent: { tolerance_mm: 0.05, finish: 'machined', priority: 'balanced' } })] }] };
};

test('C8 progress: one line count, the line being cut, the server ETA while running', () => {
  const pr = { mode: 'air', state: 'running', n: 8, N: 8, elapsed_s: 3.2, eta_s: 7, est_s: 11 };
  const r = readProgress(pr, { kind: 'job', at: 4, of: 8 }, {});
  assert.equal(r.line, 4, 'the line the machine is on, not the last line sent');
  assert.equal(r.of, 8);
  assert.equal(r.frac, 0.5);
  assert.match(r.text, /^AIR running · line 4 of 8 · 3 s elapsed · about 7 s left$/);
});

test('C8 progress: a finished run stops its clock and shows no ETA', () => {
  let memo = {};
  const running = { mode: 'air', state: 'running', n: 5, N: 8, elapsed_s: 10.6, eta_s: 1, est_s: 11 };
  memo = readProgress(running, { kind: 'job', at: 7, of: 8 }, memo).memo;
  const done = { ...running, state: 'done', n: 8, elapsed_s: 454, eta_s: 2 }; // the server's clock keeps counting
  const r = readProgress(done, null, memo);
  assert.equal(r.line, 8);
  assert.equal(r.frac, 1);
  assert.match(r.text, /AIR done · line 8 of 8 · took 11 s$/);
  assert.doesNotMatch(r.text, /ETA|left|7:34/);
  const fresh = readProgress(done, null, {});
  assert.equal(fresh.text, 'AIR done · line 8 of 8', 'a run never seen running shows no made-up time');
});

test('C8 progress: nothing running, and a stopped run says why in plain words', () => {
  assert.equal(readProgress(null, null).text, 'Nothing running');
  const r = readProgress({ mode: 'real', state: 'stopped', n: 3, N: 9, est_s: 5, error: "[Errno 2] No such file or directory: '/private/tmp/x/calibration/comp.json'" }, null, {});
  assert.match(r.text, /REAL stopped · line 3 of 9 · no lost-motion calibration yet/);
});

test('A13 DRO: work once a zero is set, machine before; display only, honest before homing', () => {
  const tw = { connected: true, homed: true, mpos: [-400, -150, -60], wpos: [0, 0, 0], work_zero: [-400, -150, -60] };
  assert.equal(droView(tw, 'auto').frame, 'work');
  assert.deepEqual(droView(tw, 'auto').values, [0, 0, 0]);
  assert.equal(droView(tw, 'machine').frame, 'machine');
  assert.deepEqual(droView(tw, 'machine').values, [-400, -150, -60]);
  const nz = { connected: true, homed: true, mpos: [-3, -3, -3], wpos: null, work_zero: [null, null, null] };
  assert.equal(droView(nz, 'auto').frame, 'machine');
  assert.deepEqual(droView(nz, 'work').values, [null, null, null], 'no work numbers without a zero');
  assert.equal(droView(nz, 'work').note, 'work zero not set');
  const unhomed = { connected: true, homed: false, mpos: [0, 0, 0], work_zero: [null, null, null] };
  assert.equal(droView(unhomed, 'auto').unknown, true);
  assert.match(droView(unhomed, 'auto').note, /not homed/);
  assert.equal(droView(null, 'auto').note, 'not connected');
});

test('B3 words: no paths, errno or exception names reach a person', () => {
  assert.equal(plainError("lost-motion compensation unavailable: compensation file /private/x/calibration/comp.json: [Errno 2] No such file or directory: '/private/x/calibration/comp.json'"),
    'no lost-motion calibration yet: run the lost-motion test on Machines');
  assert.equal(plainError('real check: no compensation file'), 'no lost-motion calibration yet: run the lost-motion test on Machines');
  assert.equal(plainError("TypeError: '<' not supported between instances of 'NoneType' and 'float'"), 'Studio hit an internal error and logged it.');
  assert.equal(plainError("could not open '/Users/someone/jobs/part.nc'"), 'could not open "part.nc"');
  assert.equal(plainError('outside the machine box'), 'outside the machine box');
  assert.equal(keyWords('max_rate_x_mm_min'), 'Max rate X (mm/min)');
  assert.equal(keyWords('lost_motion_x_um'), 'Lost motion X (µm)');
});

test('C2 plan: a feature with no plan never throws, and the reason is in words', () => {
  const d = plate();
  const fid = d.setups[0].features[0].id;
  const res = { ok: false, choices: { [fid]: null }, errors: [`${fid}: no plan meets the intent; most common reasons: chatter: step-down past the measured onset (40)`] };
  assert.deepEqual(plannedChoices(res), []);
  assert.equal(worstError(res), null);
  const w = planWords(res, d);
  assert.equal(w.length, 1);
  assert.equal(w[0].ok, false);
  assert.match(w[0].text, /^Outline: no plan holds/);
  assert.match(planErrors(res, d)[0], /^Outline: no plan meets the intent/);
  assert.equal(checkRows([{ ...d.setups[0].features[0], matters: 'tolerance' }], res.choices, new Map())[0].predicted_error_mm, null);
  assert.equal(worstError({ choices: { a: { pred_error_mm: 0.02 }, b: null, c: { pred_error_mm: 0.05 } } }), 0.05);
});

test('C7 step boxes: a cut on this job\'s program marks setup and cut done; check done implies the rest', () => {
  let d = plate();
  d = { ...d, job: { ...d.job, material: '6061', plan: { ok: true, alt: 'balanced' }, setup: { items: { post: true }, job_id: 'studio/job-1/Setup1' } } };
  assert.equal(stepStates(d).setup, 'needs', 'begun but not finished');
  const js = { loaded: true, id: 'studio/job-1/Setup1', air_done: false, progress: { mode: 'real', state: 'done', n: 9, N: 9 } };
  const cut = cutFromRun(d.job, js, 't');
  assert.equal(cut.real_done, 't');
  assert.equal(cut.air_done, 't');
  const after = stepStates({ ...d, job: { ...d.job, cut } });
  assert.equal(after.setup, 'done');
  assert.equal(after.cut, 'done');
  assert.equal(after.check, 'needs');
  assert.equal(cutFromRun({ ...d.job, cut }, js), null, 'recorded once');
  assert.equal(cutFromRun(d.job, { ...js, id: 'gcode/test' }), null, 'another program is not this job\'s cut');
  const checked = stepStates({ ...d, job: { ...d.job, setup: {}, check: { submitted: true } } });
  assert.deepEqual([checked.setup, checked.cut, checked.check], ['done', 'done', 'done']);
});

test('C6 own program: only the program this job wrote counts', () => {
  const job = { setup: { job_id: 'studio/a/Setup1' } };
  assert.deepEqual(ownProgram(job, { loaded: true, id: 'studio/a/Setup1' }), { id: 'studio/a/Setup1', mine: true, other: null });
  assert.deepEqual(ownProgram(job, { loaded: true, id: 'gcode/test-2' }), { id: 'studio/a/Setup1', mine: false, other: 'test-2' });
  assert.deepEqual(ownProgram({ setup: {} }, { loaded: true, id: 'gcode/test-2' }), { id: null, mine: false, other: 'test-2' });
});

test('B12 new jobs get their own names', () => {
  assert.equal(nextTitle([]), 'Job 1');
  assert.equal(nextTitle(['Job 1', 'job 2', 'Bracket']), 'Job 3');
});

test('B4 test descriptions drop bracketed lab notes, keep plain asides', () => {
  assert.equal(plainNote("The homing span can be wrong (12-13: $131=850 on a 456 mm axis); planning needs the real box."), 'The homing span can be wrong; planning needs the real box.');
  assert.equal(plainNote("the dial's printed numbers are off (12-19 chatter map)."), "the dial's printed numbers are off.");
  assert.equal(plainNote('how far chips push the slot sideways (the cutting force).'), 'how far chips push the slot sideways (the cutting force).');
  assert.equal(plainNote(null), '');
});

test('C7 an air cut on the program written after a re-plan clears the stale setup', () => {
  const d = plate();
  const job = { ...d.job, material: '6061', plan: { ok: true, alt: 'balanced' }, stale: ['setup'], setup: { done: true, items: { post: true }, job_id: 'p/2' }, cut: { job_id: 'p/2', air_done: 't' } };
  const s = stepStates({ ...d, job });
  assert.equal(s.setup, 'done');
  assert.equal(s.cut, 'needs');
  const old = stepStates({ ...d, job: { ...job, cut: { job_id: 'p/1', air_done: 't' } } });
  assert.equal(old.setup, 'stale', 'a run on an older program does not count');
});

test('a new job is named by the local day, not the UTC day (settings.md 33)', async () => {
  const { localMonthDay } = await import('../js/tabmodel.js');
  assert.equal(localMonthDay(new Date(2026, 11, 21, 23, 30)), '12-21');
  assert.equal(localMonthDay(new Date(2026, 0, 5, 0, 10)), '01-05');
});

test('Haas: Work G54 is machine minus the control\'s G54 and the tool\'s length (M3)', () => {
  const control = { id: 'haas-vf-2', work_offsets: { G54: [-381, -203, -406.4] }, tool_table: { 2: { length_mm: 110, length_wear_mm: 0.05 } } };
  assert.deepEqual(haasWorkZero(control, 2), [-381, -203, -406.4 + 110.05]);
  assert.deepEqual(haasWorkZero(control, null), [-381, -203, null]);  // no tool: Z unknown, not guessed
  assert.equal(haasWorkZero({}, 2), null);
  const s = { settings: { active_machine: 'haas-vf-2', machines: [{ id: 'haas-vf-2', connection: { kind: 'haas' } }] },
    haasLink: 'Idle', haasPos: [-331, -183, -286.35], haasControl: control, haasTool: 2, frame: 'work' };
  const { tw, pref } = droSource(s);
  const v = droView(tw, pref);
  assert.equal(v.frame, 'work');  // the toggle is honoured on a Haas
  assert.deepEqual(v.values.map(x => +x.toFixed(3)), [50, 20, 10]);
  assert.equal(droView(...Object.values(droSource({ ...s, frame: 'machine' }))).frame, 'machine');
  assert.equal(droSource({ ...s, haasLink: 'down' }).tw, null);
});

test('Haas setup asks for nothing that jogs or zeroes from OtterCNC (M4)', () => {
  const words = HAAS_SETUP_ITEMS.map(x => x.join(' ')).join(' ');
  assert.ok(!/jog|bed|camera|zero x|router|Studio/i.test(words), words);
  assert.match(words, /at the control/);
  const p = setupProgress({ items: Object.fromEntries(HAAS_SETUP_ITEMS.map(([k]) => [k, true])) }, HAAS_SETUP_ITEMS);
  assert.ok(p.complete && p.total === HAAS_SETUP_ITEMS.length);
});

test('a reading with its uncertainty never shows more digits in the ± than in the reading', async () => {
  const { fmtPm } = await import('../js/core/humane.js');
  assert.equal(fmtPm(3.0127, 0.1856), '3.01 ± 0.19');
  assert.equal(fmtPm(40.0213, 0.0042), '40.0213 ± 0.0042');
  assert.equal(fmtPm(812.4, 23), '812 ± 23');
  assert.equal(fmtPm(5, null), '5');
});
