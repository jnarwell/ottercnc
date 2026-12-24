// What an agent may make happen in a setup flow: the facts each snapshot carries (snapshot().agent),
// which agentapi/setup_relay.py decides on, and the guard that every Learn page that moves the
// machine or approves as the person says so (a page added later without the marker fails here).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { learnPages } from '../js/flows/learn.js';
import { createRunner } from '../js/ui/setup.js';

const cat = JSON.parse(readFileSync(new URL('./data/learn_catalog.json', import.meta.url)));
const box = { x: [-863, -1], y: [-454, -1], z: [-93, -1] };
const hint = { dial_y: { tip: [-30, -120], pin: [-30, -119], pin_block: [-30, -92.6] }, dial_x: { tip: [-60, -60], pin: [-61, -60], pin_block: [-87.4, -60] } };
const MOTION = new Set(['ready', 'moveTo', 'verifyEnd', 'stopAt', 'nudge', 'travelSubmit']);
const APPROVAL = new Set(['run', 'submitForm', 'travelSubmit']);
const ON_MACHINE = new Set(['suite', 'gauge', 'observe']);

test('every Learn page that moves the machine or approves as the person is marked', () => {
  for (const t of cat.tests) {
    let called = new Set();
    const act = new Proxy({}, { get: (_, k) => (...a) => { called.add(k); if (k === 'watch') return () => {}; return Promise.resolve(); } });
    const travel = { x: { mm: 865 }, y: { mm: 456 }, z: { mm: 95 } };
    const pages = learnPages(t, { owned: new Set(), twin: { homed: false, connected: false }, box, hint, travel, act });
    for (const p of pages) {
      called = new Set();
      const ctx = { state: {}, signal: new AbortController().signal, set() {}, say() {}, prompt() {} };
      if (p.action && p.action.run) p.action.run(ctx);
      if (p.action && p.action.watch) p.action.watch(ctx, () => {});
      if (p.body && p.body.type === 'actions') p.body.buttons.forEach(b => b.run(ctx));
      const moves = [...called].some(k => MOTION.has(k)) || (called.has('run') && ON_MACHINE.has(t.run));
      const approves = [...called].some(k => APPROVAL.has(k));
      if (moves) assert.ok(p.moves, `${t.id}/${p.id} moves the machine: mark it moves`);
      if (approves) assert.ok(p.approves || p.moves, `${t.id}/${p.id} approves as the person: mark it approves`);
    }
  }
});

const flow = (steps, extra = {}) => createRunner({ id: 'f', steps, ...extra });

test('a confirm before a page that moves is the person\'s; landing on a moving page is too', () => {
  const r = flow([
    { id: 'pick', title: 'Pick', body: { type: 'choice', key: 'k', options: [{ value: 'a', title: 'A' }] } },
    { id: 'bed', title: 'Bed', action: { kind: 'confirm', ok: 'Clear' } },
    { id: 'home', title: 'Homing', moves: true, action: { kind: 'run', run: () => new Promise(() => {}) } },
  ]);
  r.start();
  let g = r.snapshot().agent;
  assert.equal(g.cur.confirm, false);
  assert.equal(g.next, null, 'Continue is off until a choice');
  r.choose('a');
  g = r.snapshot().agent;
  assert.deepEqual(g.next, { to: 'bed', moves: false, approves: false });
  assert.equal(g.cur.leads_to_motion, true);
  r.next();
  g = r.snapshot().agent;
  assert.equal(g.cur.confirm, true);
  assert.equal(g.cur.leads_to_motion, true);
  assert.equal(g.next.moves, true);
  assert.equal(g.goTo.home.moves, true);
  assert.equal(g.back.to, 'pick');
});

test('landing on a page that goes on by itself counts the pages it leads to', () => {
  const r = flow([
    { id: 'a', title: 'A' },
    { id: 'read', title: 'Read', action: { kind: 'run', run: () => Promise.resolve() } },
    { id: 'skip', title: 'Hidden', when: () => false, moves: true },
    { id: 'go', title: 'Go', moves: true, action: { kind: 'run', run: () => Promise.resolve() } },
    { id: 'end', title: 'End' },
  ]);
  r.start();
  assert.deepEqual(r.snapshot().agent.next, { to: 'read', moves: true, approves: false });
  const r2 = flow([{ id: 'a', title: 'A' }, { id: 'save', title: 'S', approves: true, action: { kind: 'run', run: () => Promise.resolve() } }, { id: 'b', title: 'B' }]);
  r2.start();
  assert.deepEqual(r2.snapshot().agent.next, { to: 'save', moves: false, approves: true });
});

test('retry, later and human pages carry their facts; a flow that cuts makes every confirm the person\'s', () => {
  let fail = true;
  const r = flow([
    { id: 'w', title: 'W', later: { label: 'Skip', onError: true, set: { skipped: true } }, action: { kind: 'run', run: () => (fail ? Promise.reject(new Error('no')) : Promise.resolve()) } },
    { id: 'm', title: 'M', when: s => !s.skipped, moves: true, action: { kind: 'run', run: () => Promise.resolve() } },
    { id: 'res', title: 'R', human: 'the person saves it' },
  ]);
  r.start();
  return Promise.resolve().then(() => {
    const g = r.snapshot().agent;
    assert.equal(r.snapshot().status, 'error');
    assert.deepEqual(g.retry, { to: 'w', moves: true, approves: false }, 'retrying goes on into the moving page');
    assert.deepEqual(g.later, { to: 'res', moves: false, approves: false }, 'Skip lands past the moving page');
    r.later();
    assert.equal(r.snapshot().agent.cur.human, 'the person saves it');
    fail = false;
    const c = flow([{ id: 'held', title: 'Held', action: { kind: 'confirm' } }, { id: 'done', title: 'D' }], { cuts: true });
    c.start();
    assert.equal(c.snapshot().agent.cur.leads_to_motion, true);
  });
});

test('a page whose words read the open setup does not recurse (job material page)', () => {
  let r;
  const app = { setup: { current: () => r.snapshot() } };
  r = createRunner({ id: 'm', steps: [{ id: 'x', title: () => `Pick ${(app.setup.current().state || {}).g || ''}`, body: { type: 'choice', key: 'g', get options() { return [{ value: (app.setup.current().state || {}).g || 'a', title: 'A' }]; } } }], state: { g: 'b' } }, { app });
  r.start();
  const s = r.snapshot();
  assert.equal(s.heading, 'Pick b');
  assert.deepEqual(s.choices, [{ value: 'b', title: 'A' }]);
});
