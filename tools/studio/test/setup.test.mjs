// The setup assistant's runner, keys and rules (no DOM): node --test tools/studio/test
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRunner, keyCommand, parseField, installSetup } from '../js/ui/setup.js';
import { demoFlow } from '../js/flows/demo.js';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');

function fakeTimers() {
  let q = [], id = 0;
  return {
    set(f, ms) { q.push({ id: ++id, f, ms }); return id; },
    clear(t) { q = q.filter(x => x.id !== t); },
    flush() { const run = q; q = []; run.forEach(x => x.f()); },
    get pending() { return q.length; },
  };
}
const tick = () => new Promise(r => setImmediate(r));

function flow(extra = {}) {
  return {
    id: 't', title: 'Test',
    steps: [
      { id: 'a', title: 'A', line: 'a', body: { type: 'choice', key: 'kind', options: [{ value: 'router', title: 'Router' }, { value: 'lathe', title: 'Lathe' }] } },
      { id: 'b', title: 'B', line: 'b', when: s => s.kind !== 'lathe', body: { type: 'field', key: 'z', unit: 'mm', number: true, min: 10, max: 600 } },
      { id: 'c', title: 'C', line: 'c', body: { type: 'tiles', key: 'tools', min: 1, options: [{ value: 'dial', title: 'Dial' }, { value: 'cam', title: 'Camera' }, { value: 'mic', title: 'Mic' }] } },
      { id: 'd', title: 'D', line: 'd', later: { label: 'Set up later', set: { ai: 'later' } } },
      { id: 'r', title: 'Review', line: 'r', body: { type: 'review', rows: s => [{ label: 'Kind', value: s.kind, step: 'a' }] } },
    ],
    ...extra,
  };
}

// ---------------------------------------------------------------- no dropdowns, ever
/** every file under dir (recursive) with one of the extensions */
function walk(dir, exts) {
  return readdirSync(dir, { withFileTypes: true }).flatMap(e => (e.isDirectory() ? walk(join(dir, e.name), exts)
    : exts.some(x => e.name.endsWith(x)) ? [join(dir, e.name)] : []));
}
test('no <select> anywhere in the app: every script, style sheet and the page', () => {
  const files = [...walk(join(ROOT, 'js'), ['.js']), ...walk(join(ROOT, 'css'), ['.css']), join(ROOT, 'index.html')];
  const bad = /<select\b|h\(\s*['"`]select['"`]|createElement\(\s*['"`]select['"`]|\bselect\s*\{|\bselect\.|select\[/;
  for (const f of files) {
    const src = readFileSync(f, 'utf8');
    assert.doesNotMatch(src, bad, `${f} builds a <select>: use choice rows, tiles, a segmented control or a field`);
  }
  assert.ok(files.some(f => f.endsWith('setup.js')) && files.some(f => f.endsWith('part_edit.js')) && files.length > 60);
});

test('every demo step has a title and one sentence', () => {
  for (const s of demoFlow({}).steps) {
    assert.ok(s.title, s.id);
    assert.ok(s.line, `${s.id} has no line`);
    const sentences = s.line.split(/(?<=[.!?])\s+/).filter(Boolean);
    assert.equal(sentences.length, 1, `${s.id}: "${s.line}" is more than one sentence`);
  }
});

// ---------------------------------------------------------------- keys
test('keys: Enter continues, Esc and Cmd-[ go back, both cancel a running action', () => {
  const idle = { can: { cancel: false } }, busy = { can: { cancel: true } };
  const div = { tagName: 'DIV' }, input = { tagName: 'INPUT' }, btn = { tagName: 'BUTTON', classList: { contains: () => false } };
  assert.equal(keyCommand({ key: 'Enter', target: div }, idle), 'next');
  assert.equal(keyCommand({ key: 'Enter', target: input }, idle), 'next');
  assert.equal(keyCommand({ key: 'Enter', target: btn }, idle), null, 'a focused button clicks itself');
  assert.equal(keyCommand({ key: 'Enter', target: { tagName: 'TEXTAREA' } }, idle), null);
  assert.equal(keyCommand({ key: 'Enter', shiftKey: true, target: div }, idle), null);
  assert.equal(keyCommand({ key: 'Escape', target: div }, idle), 'back');
  assert.equal(keyCommand({ key: '[', metaKey: true, target: div }, idle), 'back');
  assert.equal(keyCommand({ key: '[', ctrlKey: true, target: div }, idle), 'back');
  assert.equal(keyCommand({ key: '[', target: div }, idle), null, 'a bare [ is typing');
  assert.equal(keyCommand({ key: 'Escape', target: div }, busy), 'cancel');
  assert.equal(keyCommand({ key: '[', metaKey: true, target: div }, busy), 'cancel');
  assert.equal(keyCommand({ key: 'Enter', isComposing: true, target: input }, idle), null);
});

// ---------------------------------------------------------------- pages, answers, skips
test('Continue waits for an answer; skip predicates hide pages and Back skips them too', async () => {
  const r = createRunner(flow(), { timers: fakeTimers() });
  r.start();
  assert.equal(r.snapshot().step, 'a');
  assert.equal(r.snapshot().can.back, false, 'no Back on the first page');
  assert.equal(r.snapshot().can.close, true);
  assert.equal(r.next(), false);
  assert.equal(r.snapshot().reason, 'Choose one.');
  assert.equal(r.choose('mill'), false, 'not an option');
  r.choose('lathe');
  assert.equal(r.next(), true);
  assert.equal(r.snapshot().step, 'c', 'Z travel is skipped for a lathe');
  r.back();
  assert.equal(r.snapshot().step, 'a');
  r.choose('router'); r.next();
  assert.equal(r.snapshot().step, 'b');
});

test('fields: units and expressions, limits as one plain sentence, kept when going back', () => {
  assert.deepEqual(parseField({ unit: 'mm', number: true }, '1/4 in'), { value: 6.35, error: '' });
  assert.deepEqual(parseField({ unit: 'mm', number: true }, '2*50'), { value: 100, error: '' });
  assert.equal(parseField({ unit: 'mm', number: true, min: 10 }, '5').error, 'Use 10 mm or more.');
  assert.equal(parseField({ unit: 'mm', number: true }, 'abc').error, 'Type a number.');
  assert.deepEqual(parseField({ unit: 'rpm', number: true }, '12,000'), { value: 12000, error: '' });
  assert.deepEqual(parseField({}, ' My Shapeoko '), { value: 'My Shapeoko', error: '' });

  const r = createRunner(flow(), { timers: fakeTimers() });
  r.start(); r.choose('router'); r.next();
  assert.equal(r.snapshot().canContinue, false);
  r.field('5');
  assert.equal(r.snapshot().fieldError, '', 'no error while still typing');
  assert.equal(r.next(), false);
  assert.equal(r.snapshot().fieldError, 'Use 10 mm or more.');
  r.field('50');
  assert.equal(r.snapshot().fieldError, '');
  r.field('5');
  assert.equal(r.snapshot().fieldError, 'Use 10 mm or more.', 'after a try, the error follows the typing');
  r.field('95');
  assert.equal(r.next(), true);
  assert.equal(r.state.z, 95);
  r.back();
  assert.equal(r.snapshot().text, '95');
});

test('a number that cannot be used says why, though Continue is off (build 31 review)', () => {
  const mk = () => { const r = createRunner({ id: 'jaws', title: 'Jaws', steps: [{ id: 'j', title: 'Above the jaws?', body: { type: 'field', key: 'j', unit: 'in', number: true, min: 0.04, max: 0.25 } }] }, { timers: fakeTimers() }); r.start(); return r; };
  const a = mk();
  a.field('0.3');
  assert.equal(a.snapshot().fieldError, 'Use 0.25 in or less.', 'too large says so while typing');
  a.field('0.2');
  assert.equal(a.snapshot().fieldError, '');
  const b = mk();
  b.field('0.0');
  assert.equal(b.snapshot().fieldError, '', 'too small may be half typed');
  b.leaveField();
  assert.equal(b.snapshot().fieldError, 'Use 0.04 in or more.', 'leaving the box says why');
  b.field('');
  b.leaveField();
  assert.equal(b.snapshot().fieldError, '', 'an empty box is not an error');
});

test('tiles: multi-select in the page order, with a minimum', () => {
  const r = createRunner(flow(), { timers: fakeTimers() });
  r.start(); r.choose('lathe'); r.next();
  assert.equal(r.snapshot().canContinue, false);
  r.toggle('mic'); r.toggle('dial'); r.toggle('cam'); r.toggle('cam');
  assert.deepEqual(r.state.tools, ['dial', 'mic']);
  assert.equal(r.toggle('drill'), false);
  assert.equal(r.next(), true);
});

test('tiles: an "only" tile (None of these) clears the others and is cleared by them', () => {
  const f = { id: 'o', steps: [{ id: 't', title: 'T', line: 't', body: { type: 'tiles', key: 'k', options: [
    { value: 'a', title: 'A' }, { value: 'b', title: 'B' }, { value: 'none', title: 'None', only: true }] } }] };
  const r = createRunner(f, { timers: fakeTimers() });
  r.start(); r.toggle('a'); r.toggle('b'); r.toggle('none');
  assert.deepEqual(r.state.k, ['none']);
  r.toggle('a');
  assert.deepEqual(r.state.k, ['a']);
  assert.equal(r.next(), true);
});

test('later sets its answer and moves on; review Change returns to the review', async () => {
  const r = createRunner(flow(), { timers: fakeTimers() });
  r.start(); r.choose('lathe'); r.next(); r.toggle('dial'); r.next();
  assert.equal(r.snapshot().step, 'd');
  assert.equal(r.snapshot().can.later, true);
  r.later();
  assert.equal(r.state.ai, 'later');
  assert.equal(r.snapshot().step, 'r');
  r.goTo('a');
  assert.equal(r.snapshot().step, 'a');
  r.choose('router'); r.next();
  assert.equal(r.snapshot().step, 'r', 'Continue after a change goes back to the review');
  r.back();
  assert.equal(r.snapshot().step, 'a');
});

test('done resolves with the answers; close resolves null and calls onClose', async () => {
  let doneWith = null;
  const r = createRunner(flow({ onDone: s => { doneWith = s; } }), { timers: fakeTimers() });
  r.start(); r.choose('lathe'); r.next(); r.toggle('cam'); r.next(); r.next(); r.next();
  assert.equal(r.snapshot().finished, true);
  assert.deepEqual(await r.done, doneWith);
  assert.equal(doneWith.kind, 'lathe');

  let closed = false;
  const r2 = createRunner(flow({ onClose: () => { closed = true; } }), { timers: fakeTimers() });
  r2.start();
  r2.back();   // Esc on the first page of a closable flow closes it
  assert.equal(closed, true);
  assert.equal(await r2.done, null);
  const r3 = createRunner(flow({ closable: false }), { timers: fakeTimers() });
  r3.start();
  assert.equal(r3.snapshot().can.close, false);
  assert.equal(r3.back(), false);
  assert.equal(r3.snapshot().closed, false);
});

// ---------------------------------------------------------------- action pages
function actionFlow(action, extra = {}) {
  return { id: 'act', steps: [
    { id: 'clear', title: 'Is the bed clear?', line: 'x', action: { kind: 'confirm', ok: 'OK', key: 'clear' } },
    { id: 'go', title: 'Go', line: 'x', action },
    { id: 'end', title: 'End', line: 'x' },
  ], ...extra };
}

test('run: shows its working words, then done, then goes on by itself', async () => {
  const t = fakeTimers();
  let release;
  const r = createRunner(actionFlow({ kind: 'run', working: 'Moving to the test start…', done: 'At the test start.',
    run: () => new Promise(res => { release = res; }) }), { timers: t });
  r.start(); r.next();
  assert.equal(r.state.clear, true);
  let s = r.snapshot();
  assert.equal(s.status, 'running');
  assert.equal(s.message, 'Moving to the test start…');
  assert.equal(s.canContinue, false);
  assert.equal(s.can.cancel, true);
  release(); await tick();
  s = r.snapshot();
  assert.equal(s.status, 'done');
  assert.equal(s.message, 'At the test start.');
  t.flush();
  assert.equal(r.snapshot().step, 'end');
});

test('run: an error is one plain sentence with Try again; Try again runs it again', async () => {
  const t = fakeTimers();
  let n = 0;
  const r = createRunner(actionFlow({ kind: 'run', working: 'Moving…', advance: 'manual',
    run: async () => { n++; if (n === 1) throw new Error("ValueError: the machine did not answer: check '/opt/otter/port.json'"); } }), { timers: t });
  r.start(); r.next(); await tick();
  let s = r.snapshot();
  assert.equal(s.status, 'error');
  assert.equal(s.error, 'The machine did not answer: check "port.json".');
  assert.equal(s.can.retry, true);
  assert.equal(s.can.help, true);
  assert.equal(s.can.back, true, 'never a dead end');
  assert.equal(r.retry(), true); await tick();
  s = r.snapshot();
  assert.equal(s.status, 'done');
  assert.equal(t.pending, 0, 'advance: manual waits for Continue');
  r.next();
  assert.equal(r.snapshot().step, 'end');
});

test('run: Cancel stops it, calls onCancel, ignores a late result; Back from stopped goes back', async () => {
  const t = fakeTimers();
  let release, cancelled = 0, aborted = false;
  const r = createRunner(actionFlow({ kind: 'run', working: 'Moving…',
    run: ctx => { ctx.signal.addEventListener('abort', () => { aborted = true; }); return new Promise(res => { release = res; }); },
    onCancel: () => { cancelled++; } }), { timers: t });
  r.start(); r.next();
  assert.equal(r.back(), true, 'Back while running = Cancel');
  let s = r.snapshot();
  assert.equal(s.status, 'stopped');
  assert.equal(s.error, 'Stopped.');
  assert.equal(cancelled, 1);
  assert.equal(aborted, true);
  release(); await tick();
  assert.equal(r.snapshot().status, 'stopped', 'a result after Cancel is ignored');
  assert.equal(r.snapshot().can.retry, true);
  r.back();
  assert.equal(r.snapshot().step, 'clear');
});

test('run: a throw inside run (not a rejection) is still an error page, not a crash', async () => {
  const r = createRunner(actionFlow({ kind: 'run', working: 'x', run: () => { throw new Error('no port'); } }), { timers: fakeTimers() });
  r.start(); r.next(); await tick();
  assert.equal(r.snapshot().status, 'error');
  assert.equal(r.snapshot().error, 'No port.');
});

test('wait: live readings, goes on by itself when the condition is met', async () => {
  const t = fakeTimers();
  let push, unsub = 0;
  const r = createRunner(actionFlow({ kind: 'wait', waiting: 'Waiting for contact…', met: 'Contact.',
    watch: (ctx, p) => { push = p; return () => { unsub++; }; }, until: v => v.value > 0.05 }), { timers: t });
  r.start(); r.next();
  assert.equal(r.snapshot().status, 'waiting');
  push({ value: 0.001 });
  assert.equal(r.snapshot().reading.value, 0.001);
  assert.equal(r.snapshot().status, 'waiting');
  push({ value: 0.08 });
  assert.equal(r.snapshot().status, 'met');
  assert.equal(r.snapshot().message, 'Contact.');
  assert.equal(unsub, 1, 'the source is let go once met');
  push({ value: 0 });
  assert.equal(r.snapshot().status, 'met', 'late readings change nothing');
  t.flush();
  assert.equal(r.snapshot().step, 'end');
});

test('wait: a timeout is a plain sentence with Try again; Cancel lets the source go', async () => {
  const t = fakeTimers();
  let subs = 0, unsubs = 0, cancelled = 0;
  const r = createRunner(actionFlow({ kind: 'wait', waiting: 'Waiting…', timeoutMs: 60000, timeoutText: 'No contact after a minute.',
    watch: () => { subs++; return () => { unsubs++; }; }, until: () => false, onCancel: () => { cancelled++; } }), { timers: t });
  r.start(); r.next();
  t.flush();
  assert.equal(r.snapshot().status, 'error');
  assert.equal(r.snapshot().error, 'No contact after a minute.');
  assert.equal(unsubs, 1);
  r.retry();
  assert.equal(subs, 2);
  assert.equal(r.snapshot().status, 'waiting');
  r.cancel();
  assert.equal(r.snapshot().status, 'stopped');
  assert.equal(unsubs, 2);
  assert.equal(cancelled, 1);
});

test('wait: a source that throws is an error page', () => {
  const r = createRunner(actionFlow({ kind: 'wait', watch: () => { throw new Error('dial not found in the camera view'); }, until: () => true }), { timers: fakeTimers() });
  r.start(); r.next();
  assert.equal(r.snapshot().status, 'error');
  assert.equal(r.snapshot().error, 'Dial not found in the camera view.');
});

test('closing during an action cancels it', async () => {
  let cancelled = 0;
  const r = createRunner(actionFlow({ kind: 'run', run: () => new Promise(() => {}), onCancel: () => { cancelled++; } }), { timers: fakeTimers() });
  r.start(); r.next();
  r.close();
  assert.equal(cancelled, 1);
  assert.equal(await r.done, null);
});

// ---------------------------------------------------------------- what an agent sees and does
test('Get help hands the page and its state over; the snapshot says what each verb can do', async () => {
  let got = null;
  const r = createRunner(actionFlow({ kind: 'run', run: async () => { throw new Error('limit switch hit'); } }), { timers: fakeTimers(), onHelp: s => { got = s; } });
  r.start(); r.next(); await tick();
  r.help();
  assert.equal(got.flow, 'act');
  assert.equal(got.step, 'go');
  assert.equal(got.status, 'error');
  assert.equal(got.error, 'Limit switch hit.');
  assert.deepEqual(got.state, { clear: true });
  assert.deepEqual(Object.keys(got.can).sort(), ['back', 'cancel', 'close', 'help', 'later', 'next', 'retry']);
});

test('app.setup is null-safe with nothing open', () => {
  const app = {};
  installSetup(app);
  assert.equal(app.setup.current(), null);
  assert.equal(app.setup.next(), false);
  for (const k of ['run', 'current', 'next', 'back', 'choose', 'toggle', 'field', 'later', 'retry', 'cancel', 'help', 'goTo', 'close']) assert.equal(typeof app.setup[k], 'function', k);
});

test('a flow whose every page is skipped finishes at once', async () => {
  const r = createRunner({ id: 'x', steps: [{ id: 'a', title: 'A', line: 'a', when: () => false }] }, { timers: fakeTimers() });
  r.start();
  assert.equal(r.snapshot().finished, true);
  assert.deepEqual(await r.done, {});
});

// ---------------------------------------------------------------- frame additions for Learn
test('a page that went on by itself ignores Continue for a moment (a late press does not confirm the next page)', async () => {
  const timers = fakeTimers();
  let t = 1000;
  const confirmed = [];
  const r = createRunner({ id: 'g', steps: [
    { id: 'move', title: 'Moving', line: 'x', action: { kind: 'run', run: async () => {} } },
    { id: 'clamp', title: 'Clamp it', line: 'x', action: { kind: 'confirm', ok: 'Clamped' }, onNext: () => confirmed.push('clamp') },
    { id: 'end', title: 'End', line: 'x' },
  ] }, { timers, now: () => t, settleMs: 450 });
  r.start();
  await tick();
  timers.flush();                       // the run's done timer: on to "clamp"
  assert.equal(r.snapshot().step, 'clamp');
  t += 100; assert.equal(r.next(), false);   // the press meant for "Moving"
  assert.deepEqual(confirmed, []);
  t += 500; assert.equal(r.next(), true);
  assert.deepEqual(confirmed, ['clamp']);
});

test('noBack: a result page has no Back; press runs a page button; prompt and answer', async () => {
  const timers = fakeTimers();
  let pressed = 0, answered = null;
  const r = createRunner({ id: 'p', steps: [
    { id: 'a', title: 'A', line: 'x', body: { type: 'actions', buttons: [{ label: '1 mm closer', run: async () => { pressed++; } }] } },
    { id: 'run', title: 'Run', line: 'x', action: { kind: 'run', run: ctx => new Promise(res => ctx.prompt({ text: 'Type it', field: 'v', answer: v => { answered = v; res(); } })) } },
    { id: 'res', title: 'Result', line: 'x', noBack: true },
  ] }, { timers });
  r.start();
  r.press(0); await tick();
  assert.equal(pressed, 1);
  r.next(); await tick();
  assert.equal(r.snapshot().prompt.text, 'Type it');
  r.answer('3'); await tick();
  assert.equal(answered, '3');
  timers.flush();
  assert.equal(r.snapshot().step, 'res');
  assert.equal(r.snapshot().can.back, false);
  assert.equal(r.back(), false);
});

test('a skip offered only on error (later.onError) appears when the page fails', async () => {
  const timers = fakeTimers();
  const r = createRunner({ id: 's', steps: [
    { id: 'w', title: 'W', line: 'x', later: { label: 'Skip this test', onError: true, set: { skipped: true } },
      action: { kind: 'run', run: async () => { throw new Error('no microphone'); } } },
    { id: 'after', title: 'After', line: 'x', when: s => !s.skipped },
  ] }, { timers });
  r.start();
  assert.equal(r.snapshot().can.later, false);
  await tick(); await tick();
  assert.equal(r.snapshot().status, 'error');
  assert.match(r.snapshot().error, /no microphone/i);
  assert.equal(r.snapshot().can.later, true);
  r.later();
  assert.equal(r.snapshot().finished, true);
});
