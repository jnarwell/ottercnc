// The job flow rebuild (Setup as a setup assistant, honest import, prefilled material, the cut lock):
// node --test tools/studio/test
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const mem = new Map();
globalThis.localStorage ??= { getItem: k => mem.get(k) ?? null, setItem: (k, v) => mem.set(k, String(v)), removeItem: k => mem.delete(k) };

const { createRunner } = await import('../js/ui/setup.js');
const { jobSetupFlow, stackFromAnswers, answersFrom } = await import('../js/flows/job_setup.js');
const { haasToolWords, planWords, defaultMaterial, cutLock, nominal, FAMILY_MATERIAL, SETUP_ITEMS } = await import('../js/views/flow_logic.js');
const { stlNote } = await import('../js/views/part_import.js');
const { createPlayer } = await import('../js/ui/player.js');
const { MATERIALS, newDoc } = await import('../js/ws/doc.js');

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');

function fakeTimers() {
  let q = [], id = 0;
  return { set(f, ms) { q.push({ id: ++id, f, ms }); return id; }, clear(t) { q = q.filter(x => x.id !== t); }, flush() { const r = q; q = []; r.forEach(x => x.f()); } };
}
const tick = () => new Promise(r => setImmediate(r));

/** a job, its setup api (job_shop.js S) and an app, all in memory */
const TWO = [{ kind: 'clamp', rect: [-30, 15, -2, 35] }, { kind: 'clamp', rect: [82, 15, 110, 35] }];
function rig({ haas = false, twin = {}, reach = [], stack = { under: 'spoilboard', hold: 'clamps', through: 'skin', around: TWO } } = {}) {
  const doc = newDoc({ title: 't', machine: 'm' });
  const ticked = [];
  const calls = [];
  let st = { ...stack };
  const state = { twin: { connected: true, homed: true, work_zero: [-300, -200, -20], ...twin } };
  const app = { units: () => 'mm', getState: () => state, post: async p => { calls.push(p); return { ok: true }; }, setup: null };
  const S = {
    job: { doc: () => doc, paint() {}, go: s => calls.push(`go:${s}`), feature: async () => true, stale() {} },
    haas: () => haas, kind: () => (haas ? 'mill' : 'router'), frame: () => ({ x: 80, y: 50, z: 6 }),
    stack: () => st, applyStack: s => { st = s; calls.push('apply'); }, at: () => null,
    result: () => ({ ok: true }), tools: () => ['102'], post: async () => { calls.push('post'); ticked.push('post'); return true; }, postWhy: () => '',
    tick: k => ticked.push(k), reach: () => reach, haasOffset: () => null,
    replan: async () => { calls.push('replan'); return true; }, planWhy: () => '',
    slotPitch: () => 0, margins: () => [0, 0, 0, 0], blank: () => null, setBlank() {}, clampWarn: () => 0, clampWords: () => '',
  };
  return { doc, S, app, ticked, calls, state };
}
const ids = f => f.steps.map(s => s.id);

test('job setup: one decision per page, in the order the shop does it', () => {
  const { S, app } = rig();
  const f = jobSetupFlow(app, S);
  const order = ids(f);
  for (const [a, b] of [['blank', 'under'], ['under', 'hold'], ['hold', 'clamp'], ['clamp', 'tool'], ['tool', 'post'], ['post', 'zero'], ['zero', 'check'], ['check', 'review']])
    assert.ok(order.indexOf(a) < order.indexOf(b), `${a} before ${b}: ${order.join(' ')}`);
  // every page asks one thing: one body or one action, never both
  for (const s of f.steps) assert.ok(!(s.body && s.action), `${s.id} has a body and an action`);
});

test('job setup: the program is written before work zero, so the zero page checks the program itself', () => {
  const { S, app } = rig();
  const order = ids(jobSetupFlow(app, S));
  assert.ok(order.indexOf('post') < order.indexOf('zero'));
});

test('job setup: Continue on the zero page waits for a zero that fits, with the reason', () => {
  const r1 = rig({ twin: { work_zero: [null, null, null] } });
  const z1 = jobSetupFlow(r1.app, r1.S).steps.find(s => s.id === 'zero');
  assert.equal(z1.canContinue({}), 'Set work zero first.');
  const r2 = rig({ reach: ['X: the stock reaches 137.0 mm past the machine\'s travel at this zero.'] });
  const z2 = jobSetupFlow(r2.app, r2.S).steps.find(s => s.id === 'zero');
  assert.match(z2.canContinue({}), /137\.0 mm past the machine's travel/);
  const r3 = rig();
  assert.equal(jobSetupFlow(r3.app, r3.S).steps.find(s => s.id === 'zero').canContinue({}), true);
});

test('job setup: connect and home pages only when the machine needs them', () => {
  const { S, app, state } = rig({ twin: { connected: false, homed: false } });
  const f = jobSetupFlow(app, S);
  const when = id => f.steps.find(s => s.id === id).when;
  assert.equal(when('connect')({}), true);
  assert.equal(when('homeok')({}), true);
  state.twin = { ...state.twin, connected: true, homed: true };
  assert.equal(when('connect')({}), false);
  assert.equal(when('homeok')({}), false);
});

test('job setup on a Haas: no jog, no connect; the work offset is set at the control (HAAS_SETUP_ITEMS)', () => {
  const { S, app } = rig({ haas: true });
  const order = ids(jobSetupFlow(app, S));
  assert.ok(!order.includes('connect') && !order.includes('homeok') && !order.includes('check'));
  assert.ok(order.includes('space') && order.includes('zero') && order.includes('post'));
});

test('job setup: walking it ticks the checklist items the step boxes read', async () => {
  const timers = fakeTimers();
  const { S, app, ticked, calls } = rig();
  const f = jobSetupFlow(app, S);
  const r = createRunner(f, { app, timers });
  r.start();
  for (let i = 0; i < 40 && !r.snapshot().finished; i++) {
    const s = r.snapshot();
    if (s.status === 'running') { await tick(); timers.flush(); continue; }
    if (s.status === 'done') { timers.flush(); continue; }
    r.next();
    await tick();
  }
  assert.ok(r.snapshot().finished, `stopped at ${r.snapshot().step}: ${r.snapshot().reason}`);
  for (const [k] of SETUP_ITEMS) assert.ok(ticked.includes(k), `${k} ticked (${ticked.join(' ')})`);
  assert.ok(calls.includes('post'));
  assert.ok(calls.includes('go:cut'), 'Go to Cut ends on Cut');
  assert.ok(!calls.includes('apply'), 'an unchanged stack is not saved again');
});

test('job setup: a changed stack is saved and planned again before the clamps page', async () => {
  const timers = fakeTimers();
  const { S, app, calls } = rig();
  const r = createRunner(jobSetupFlow(app, S), { app, timers });
  r.start();
  r.next();                       // blank
  r.choose('sheet'); r.next();    // under
  assert.equal(r.snapshot().step, 'layer');
  assert.notEqual(r.snapshot().canContinue, true, 'a sheet needs its thickness');
  r.field('6'); r.next();
  r.next();                       // sheet material
  r.next();                       // hold (clamps)
  r.next();                       // count
  assert.equal(r.snapshot().step, 'save');
  await tick(); await tick();
  assert.deepEqual(calls.filter(c => c === 'apply' || c === 'replan'), ['apply']);   // no plan yet in this job: saved only
});

test('stackFromAnswers: a sheet carries its thickness; clamps hold the stock, screws stand at its corners', () => {
  const fr = { x: 80, y: 50, z: 6 };
  const s = stackFromAnswers({ under: 'spoilboard', hold: 'clamps' }, { under: 'sheet', layer: 6, sheet: 'mdf', hold: 'clamps', count: 2 }, fr);
  assert.equal(s.under, 'sheet');
  assert.equal(s.layer.thickness_mm, 6);
  assert.equal(s.layer.material, 'mdf');
  assert.equal(s.around.length, 2);
  assert.deepEqual(s.around.map(a => a.kind), ['clamp', 'clamp']);
  // a clamp holds by its nose on the stock (up to 10 mm) with its heel on the bed: beside the stock it held nothing (Jamie, build 41)
  for (const { rect: [x0, y0, x1, y1] } of s.around) {
    const on = [Math.min(x1, fr.x) - Math.max(x0, 0), Math.min(y1, fr.y) - Math.max(y0, 0)];
    assert.ok(Math.min(...on) >= 4 && Math.min(on[0], on[1]) <= 10, `on the stock by ${on}`);
    assert.ok(x0 < 0 || y0 < 0 || x1 > fr.x || y1 > fr.y, 'the heel is off the stock');
  }
  const sc = stackFromAnswers(s, { ...answersFrom(s), hold: 'screws', count: 4 }, fr);
  assert.equal(sc.around.filter(a => a.kind === 'screw').length, 4);
  assert.equal(sc.around.filter(a => a.kind === 'clamp').length, 0);
  const inch = stackFromAnswers({}, { under: 'parallels', par_h: 0.5, hold: 'vise', jaws: 0.25 }, fr, 'in');
  assert.equal(inch.parallels[0].height_mm, 12.7);
  assert.equal(inch.above_jaws_mm, 6.35);
});

test('switching a vise to clamps starts at two clamps, not none (build 31 review)', () => {
  const fr = { x: 80, y: 50, z: 6 };
  const vise = stackFromAnswers({}, { under: 'none', hold: 'vise', jaws: 6 }, fr);
  const a = answersFrom(vise);
  assert.equal(a.count, 2);
  assert.equal(stackFromAnswers(vise, { ...a, hold: 'clamps' }, fr).around.filter(x => x.kind === 'clamp').length, 2);
  const { S, app } = rig({ haas: true });
  assert.equal(jobSetupFlow(app, S).steps.find(x => x.id === 'count').body.min, 1, 'zero clamps holds nothing');
});

test('the main material from first run prefills a new job', () => {
  assert.equal(defaultMaterial({}, { materials: ['aluminium'] }, MATERIALS), '6061');
  assert.equal(defaultMaterial({ material: 'delrin' }, { materials: ['aluminium'] }, MATERIALS), 'delrin');
  assert.equal(defaultMaterial({}, {}, MATERIALS), null);
  assert.equal(defaultMaterial({}, { materials: ['unobtainium'] }, MATERIALS), null);
  for (const v of Object.values(FAMILY_MATERIAL)) assert.ok(MATERIALS.some(m => m.value === v), `${v} is in the materials list`);
});

test('the part and its plan are locked only while this job\'s program runs', () => {
  const job = { setup: { job_id: 'a/b', programs: [{ id: 'a/b' }] } };
  assert.match(cutLock(job, { loaded: true, id: 'a/b', running: true }), /being cut/);
  assert.equal(cutLock(job, { loaded: true, id: 'a/b', running: false }), '');
  assert.equal(cutLock(job, { loaded: true, id: 'other', running: true }), '');
});

test('a polygon outline has a width to measure', () => {
  assert.deepEqual(nominal({ geometry: { polygon: [[0, 0], [40, 0], [40, 10], [0, 30]] } }), { what: 'width', mm: 40 });
});

test('an STL note never points at a STEP this copy cannot open', () => {
  assert.match(stlNote(true), /import the STEP/);
  assert.doesNotMatch(stlNote(false), /STEP/);
  const part = readFileSync(join(ROOT, 'js/views/job_part.js'), 'utf8');
  assert.doesNotMatch(part, /STEP files cannot be opened in this copy/);
});

test('End on the player counts as watched', () => {
  const p = createPlayer();
  p.load({ id: 'job-1', profile: { total: 12 }, ops: [], marks: [] });
  assert.equal(p.watched('job-1'), false);
  p.end();
  assert.equal(p.watched('job-1'), true);
  assert.equal(p.t, 12);
  const q = createPlayer();
  q.load({ id: 'job-2', profile: { total: 12 }, ops: [], marks: [] });
  q.seek(12);
  assert.equal(q.watched('job-2'), false, 'a scrub to the end still adds nothing');
});

test('one set of feed overrides, the same six in Control and the job', () => {
  const run = readFileSync(join(ROOT, 'js/ws/control_run.js'), 'utf8');
  assert.match(run, /FEED_PRESETS = \[50, 75, 100, 125, 150, 200\]/);
  const shop = readFileSync(join(ROOT, 'js/views/job_shop.js'), 'utf8');
  assert.doesNotMatch(shop, /chips\(\[/, 'the job draws no feed chips of its own');
});

test('the job bar has no machine picker, quantity or priority, and no dropdown', () => {
  const src = readFileSync(join(ROOT, 'js/views/job.js'), 'utf8');
  const head = src.slice(src.indexOf('function header('), src.indexOf('function pickMaterial('));
  assert.doesNotMatch(head, /picker\(|stepper\(|segmented\(|<select|'select'/);
});

test('on a Haas, T is always a pocket: a shop tool never shows its library number as one (build 32 review)', () => {
  assert.match(haasToolWords('102', { 102: 7 }), /^T7 \(1\/8" .*flat\)$/);
  assert.match(haasToolWords('102'), /^1\/8" .*flat$/, 'no pocket yet: the cutter alone');
  assert.equal(haasToolWords('T6'), 'T6', 'the control\'s own tool is already its pocket');
  assert.equal(haasToolWords('999', {}), 'tool 999');
  const doc = { setups: [{ features: [{ id: 'o', name: 'Outline', intent: {} }] }] };
  const w = planWords({ choices: { o: { tool: '102', time_s: 60 } } }, doc, 'mm', k => haasToolWords(k, { 102: 7 }));
  assert.match(w[0].text, /^Outline: T7 \(1\/8"/);
  const js = f => readFileSync(join(dirname(fileURLToPath(import.meta.url)), '..', f), 'utf8');
  assert.match(js('js/views/job_plan.js'), /planWords\(res, doc, undefined, isHaas\(/, 'the plan page uses it');
  assert.match(js('js/views/job_shop.js'), /tools\.map\(k => haasToolWords\(k, /, 'the Setup page uses it');
  assert.match(js('js/views/job_shop.js'), /onHaas\(\) \? 'You confirmed everything below/, 'nothing was read from the machine');
  assert.match(js('js/views/job_shop.js'), /'not written', it\.post && !stale\]/, 'an out-of-date program is not ticked');
});

test('job setup on a Haas: the blank goes where the hold says, not always the vise (build 32 review)', () => {
  for (const [hold, title] of [['vise', 'Put the blank in the vise'], ['clamps', 'Put the blank on the table']]) {
    const { S, app } = rig({ haas: true });
    S.stack = () => ({ under: 'none', hold });
    assert.equal(jobSetupFlow(app, S).steps.find(x => x.id === 'blank').title, title);
  }
});

test('job setup on a Haas: a shop tool asks its pocket, the tools page and Cut use that number (build 28 review)', () => {
  const { S, app } = rig({ haas: true });
  const pockets = {};
  S.toolUses = () => [{ tool: '102', features: ['Outline'] }, { tool: 'T6', features: ['Hole 1'] }];
  S.pockets = () => ({ ...pockets });
  S.setPocket = (t, n) => { pockets[t] = n; };
  const f = jobSetupFlow(app, S);
  const order = ids(f);
  assert.ok(order.includes('pk_102'), 'a tool from the shop library asks which pocket it is in');
  assert.ok(!order.includes('pk_T6'), 'a tool read from the control is already its pocket');
  assert.ok(order.indexOf('pk_102') < order.indexOf('tool') && order.indexOf('tool') < order.indexOf('post'), 'asked before the program is written');
  assert.match(f.steps.find(s => s.id === 'pk_102').title, /^Which T number is the 1\/8" .*flat\?$/, 'the cutter, not T102; and no pocket is assumed (a TM-1 has no changer)');
  f.steps.find(s => s.id === 'pk_102').onNext({ pk_102: '7' });
  assert.deepEqual(pockets, { 102: 7 });
  assert.equal(jobSetupFlow(app, S).state.pk_102, 7, 'set up again: the pocket given before is filled in');
  const raw = f.steps.find(s => s.id === 'tool').line;
  const line = typeof raw === 'function' ? raw({}) : raw;   // worked out when the page shows, after the pocket page
  assert.match(line, /T7: Outline/, 'the tools page names the pocket the program calls');
  assert.match(line, /T6: Hole 1/);
  const review = f.steps.find(s => s.id === 'review').body.rows({});
  assert.match(review.find(r => r.label === 'Tools').value, /^T7 \(/, 'the review names the pocket too');
  const haasCut = readFileSync(join(dirname(fileURLToPath(import.meta.url)), '..', 'js/views/job_haas.js'), 'utf8');
  assert.match(haasCut, /tool_map: \{ \.\.\.\(\(\(doc\(\)\.job \|\| \{\}\)\.setup \|\| \{\}\)\.pockets/, 'Cut starts from the pockets given in Setup');
});
