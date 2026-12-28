// The Learn wizard's pages (js/flows/learn.js) for every test in the catalog: what each test asks,
// in what order, and the rules the owner set (one action per page, equipment asked once, a moving
// test approved once before it moves, nothing-moves tests in 2-3 pages, results only list changes).
// test/data/learn_catalog.json is GET /api/learn/catalog?kind=router&controller=grbl-1.1f.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { learnPages, changedRows, testSpot, meets } from '../js/flows/learn.js';
import { createRunner } from '../js/ui/setup.js';

const cat = JSON.parse(readFileSync(new URL('./data/learn_catalog.json', import.meta.url)));
const byId = id => cat.tests.find(t => t.id === id);
const box = { x: [-863, -1], y: [-454, -1], z: [-93, -1] };
const hint = { dial_y: { tip: [-30, -120], pin: [-30, -119], pin_block: [-30, -92.6] }, dial_x: { tip: [-60, -60], pin: [-61, -60], pin_block: [-87.4, -60] } };
const travel = { x: { mm: 865, from: 'the controller\'s settings' }, y: { mm: 456, from: 'the controller\'s settings' }, z: { mm: 95, from: 'the controller\'s settings' } };
const env = (o = {}) => ({ owned: new Set(), twin: { homed: false, connected: false }, box, hint, travel, act: new Proxy({}, { get: () => () => {} }), ...o });
const shown = (t, e, state = {}) => learnPages(t, e).filter(p => !p.when || p.when(state));
const ids = (t, e, s) => shown(t, e, s).map(p => p.id);

test('reading the controller settings is 3 pages: read, reading, result', () => {
  const t = byId('controller-settings');
  assert.deepEqual(ids(t, env({ hint: null }), { rows: [] }), ['read', 'run', 'same']);
  assert.deepEqual(ids(t, env({ hint: null }), { rows: [{ key: 'k' }] }), ['read', 'run', 'result']);
  const p = shown(t, env({ hint: null }))[0];
  assert.equal(p.action.kind, 'confirm');
  assert.match(p.line, /nothing moves/);
});

test('on the simulator a test says it is practice first, and its result is never saved', () => {
  for (const id of ['controller-settings', 'travel-check', 'lost-motion-y']) {
    const st = { rows: [{ key: 'k' }] };
    const sim = shown(byId(id), env(), st), real = shown(byId(id), env({ hint: null }), st);
    assert.equal(sim[0].id, 'practice', id);
    assert.match(sim[0].line, /nothing it reads is saved/);
    assert.ok(!real.some(p => p.id === 'practice'), id);
    const end = sim.find(p => p.id === 'result');
    if (!end) continue;
    assert.equal(end.next, 'Done');
    end.onNext(st);
    assert.equal(st.reject, true, 'the session is closed without writing the profile');
    assert.equal(real.find(p => p.id === 'result').next, 'Save');
  }
});

test('a test that moves asks "Is the bed clear?" once, before the machine homes, then moves itself', () => {
  for (const id of ['lost-motion-y', 'lost-motion-x', 'scale-x', 'scale-y', 'stiffness-x', 'stiffness-y', 'deflection-tool', 'motion-timing', 'travel-check']) {
    const p = ids(byId(id), env(id === 'deflection-tool' ? { hint: null } : {}), {});   // deflection-tool runs on a real machine only
    assert.equal(p.filter(x => x === 'bed').length, 1, id);
    assert.ok(p.indexOf('bed') < p.indexOf('ready'), id);
    if (id !== 'travel-check') assert.ok(p.includes('move'), `${id} moves to its spot`);
  }
});

test('on the simulator, a test it has no model for says so on its first page and moves nothing', () => {
  const p = shown(byId('deflection-tool'), env());
  assert.deepEqual(p.map(x => x.id), ['blocked']);
  assert.equal(p[0].title, 'This test needs the real machine');
  assert.equal(p[0].next, 'Close');
});

test('no machine page for a test that moves nothing and needs no homing', () => {
  for (const id of ['controller-settings', 'spindle-speed', 'tap-test']) {
    const p = ids(byId(id), env(), {});
    assert.ok(!p.includes('bed') && !p.includes('ready') && !p.includes('move'), id);
  }
});

test('equipment: only what is missing from Equipment on hand is asked, in one page', () => {
  const t = byId('lost-motion-y');
  const all = shown(t, env()).find(p => p.id === 'need');
  assert.deepEqual(all.body.options.map(o => o.value).sort(), ['camera', 'dial_indicator', 'pin_quarter']);
  const some = shown(t, env({ owned: new Set(['camera', 'dial_indicator']) })).find(p => p.id === 'need');
  assert.deepEqual(some.body.options.map(o => o.value), ['pin_quarter']);
  assert.equal(some.title, 'Do you have a 1/4 in pin gauge?');
  const none = shown(t, env({ owned: new Set(['camera', 'dial_indicator', 'pin_quarter']) })).find(p => p.id === 'need');
  assert.equal(none, undefined);
  assert.equal(typeof all.onNext, 'function', 'what is ticked is written back');
});

test('"I don\'t have these" ends on a page that says what is needed, nothing else runs', () => {
  const t = byId('lost-motion-y');
  assert.deepEqual(ids(t, env(), { lacks: true }), ['need', 'lacks']);
});

test('the dial is clamped on a page showing the machine with the attach point marked', () => {
  const p = shown(byId('lost-motion-y'), env()).find(x => x.id === 's3');
  assert.equal(typeof p.visual.view, 'function');
  assert.equal(p.title, 'Clamp the dial here');
  const spot = testSpot(byId('lost-motion-y'), env());
  assert.deepEqual(spot.at, [-30, -119, -21]);
  assert.deepEqual(spot.mark, [-30, -120, -21]);
  const blk = testSpot(byId('scale-x'), env());
  assert.deepEqual(blk.at.slice(0, 2), [-87.4, -60]);
});

test('travel: verify, not measure: each axis drives to 10 mm short and the person says how it went', () => {
  const t = byId('travel-check');
  assert.deepEqual(ids(t, env({ hint: null }), {}), ['bed', 'ready', 'go-x', 'chk-x', 'go-y', 'chk-y', 'bitout', 'go-z', 'chk-z', 'save']);
  const pages = shown(t, env({ hint: null }));
  const go = pages.find(x => x.id === 'go-x');
  assert.equal(go.title, 'Moving X to 10 mm short of its end');
  assert.match(go.line, /moves slowly toward the end of its 865 mm of travel \(from the controller's settings\)/);
  assert.ok(go.moves && go.later.set.skipped);
  const chk = pages.find(x => x.id === 'chk-x');
  assert.equal(chk.title({}), 'Did it get there without touching anything?');
  assert.deepEqual(chk.body.options({}).map(o => o.title), ['Yes, clear', 'It touched or nearly did', 'It has more room than this']);
  assert.ok(chk.measured && chk.human, 'what it did is the person\'s word: an agent cannot answer it');
  // stopped on the way: only "touched" or leave it unchecked, and the page says stopping was right
  assert.deepEqual(chk.body.options({ stop_x: true }).map(o => o.value), ['touched', 'other']);
  assert.match(chk.title({ stop_x: true, reach_x: 612.4 }), /stopped X 612\.4 mm from home/);
  // stepping only after "more room", optional, sentence-case button; a touch asks before setting anything
  assert.deepEqual(ids(t, env({ hint: null }), { chk_x: 'more' }).slice(2, 5), ['go-x', 'chk-x', 'end-x']);
  const end = shown(t, env({ hint: null }), { chk_x: 'more' }).find(x => x.id === 'end-x');
  assert.match(end.title, /optional/);
  assert.equal(end.next, 'At the end');
  assert.ok(end.moves && end.later);
  assert.deepEqual(end.body.buttons.map(b => b.label), ['5 mm closer', '1 mm closer', '0.1 mm closer', '1 mm back']);
  assert.deepEqual(ids(t, env({ hint: null }), { chk_y: 'touched' }).slice(4, 7), ['go-y', 'chk-y', 'hit-y']);
  const hit = shown(t, env({ hint: null }), { chk_y: 'touched' }).find(x => x.id === 'hit-y');
  assert.deepEqual(hit.body.options({ reach_y: 446 }).map(o => o.title), ['Set Y travel to 441 mm', 'Keep 456 mm']);
  assert.ok(hit.human && !hit.moves);
  assert.ok(!shown(t, env({ hint: null }), { chk_y: 'touched' }).some(x => x.id === 'end-y'), 'after a touch nothing offers to drive further');
});

test('travel: no configured travel, no driving: it asks for the controller\'s settings first', () => {
  const p = shown(byId('travel-check'), env({ travel: { x: { mm: null }, y: { mm: 456 }, z: { mm: 95 } } }));
  assert.deepEqual(p.map(x => x.id), ['blocked']);
  assert.match(p[0].line, /X.*Read the controller's settings first/);
});

test('verified travel reads as verified, without "was"', () => {
  const rows = changedRows([{ key: 'travel_x_mm', before: { value: 865, unit: 'mm', confidence: 'estimated' }, after: { value: 865, unit: 'mm', confidence: 'measured' },
    changes_value: false, raises_confidence: true, lowers_confidence: false, note: 'verified 2026-12-23: driven to 10 mm short' }]);
  assert.deepEqual(rows.map(r => [r.label, r.value]), [['X travel verified', '865 mm']]);
});

test('every run and wait page offers Skip this test when it cannot go on', () => {
  for (const t of cat.tests) for (const p of shown(t, env())) {
    if (p.action && (p.action.kind === 'run' || p.action.kind === 'wait')) {
      assert.ok(p.later && p.later.onError && p.later.set.skipped, `${t.id}/${p.id}`);
    }
  }
});

test('the spindle test reaches its microphone check and the check can be skipped', () => {
  const p = shown(byId('spindle-speed'), env());
  const mic = p.find(x => x.action && x.action.kind === 'wait');
  assert.equal(mic.title, 'Checking the microphone level');
  assert.ok(mic.later.onError);
  // skipped: nothing after it is shown
  assert.deepEqual(ids(byId('spindle-speed'), env(), { skipped: true }), []);
});

test('every page: one sentence line, a title, no dropdown, at most one action', () => {
  for (const t of cat.tests) for (const p of learnPages(t, env())) {
    assert.ok(p.title, `${t.id}/${p.id} has a title`);
    assert.ok(p.line && !/\n/.test(p.line), `${t.id}/${p.id} line`);
    assert.ok(!(p.body && p.action && p.action.kind !== 'confirm'), `${t.id}/${p.id} one action`);
    assert.ok(!/select/i.test(JSON.stringify(p.body || {})), `${t.id}/${p.id} no select`);
  }
});

test('form tests ask one reading per page and submit', () => {
  const p = ids(byId('xy-squareness'), env(), {});
  assert.deepEqual(p.slice(-4), ['r-x_leg_mm', 'r-y_leg_mm', 'r-diag_mm', 'submit']);
});

test('probe tests say why they cannot run, in one page', () => {
  const p = shown(byId('probe-repeatability'), env());
  assert.equal(p.length, 1);
  assert.match(p[0].line, /Probing is off/);
});

test('a blocked test says what to run first', () => {
  const p = shown(byId('lost-motion-y'), env({ blocked: 'It runs after Read the controller\'s settings: run that first.' }));
  assert.deepEqual(p.map(x => x.id), ['blocked']);
});

test('results list only what changed or got better evidence, never Before = After', () => {
  const prop = (key, bv, av, o = {}) => ({ key, before: { value: bv, unit: 'mm', confidence: 'estimated' }, after: { value: av, unit: 'mm', confidence: 'measured', sigma: 0 }, changes_value: bv !== av, raises_confidence: false, lowers_confidence: false, ...o });
  const rows = changedRows([prop('travel_x_mm', 860, 860), prop('travel_y_mm', 450, 452.5), prop('travel_z_mm', 90, 90, { raises_confidence: true }), prop('lost_motion_x_um', 1, 2, { lowers_confidence: true })]);
  assert.deepEqual(rows.map(r => r.key), ['travel_y_mm', 'travel_z_mm']);
  assert.equal(rows[0].label, 'Y travel');
  assert.match(rows[0].value, /452\.5 mm \(was 450 mm\)/);
});

test('meets mirrors the server comparison', () => {
  assert.ok(meets({ op: '>=', threshold: 1.3 }, 1.5));
  assert.ok(!meets({ op: '<=', threshold: 0.9 }, 0.95));
  assert.ok(meets({ op: 'between', threshold: [1, 2] }, 1.5));
  assert.ok(!meets({ op: '==', threshold: true }, undefined));
});

test('the pages run in the setup runner: confirms queue in order, a skip ends the test', async () => {
  const sent = [];
  const t = byId('lost-motion-y');
  const e = env({ owned: new Set(['camera', 'dial_indicator', 'pin_quarter']), twin: { homed: true, connected: true } });
  e.act = new Proxy({ queue: (list) => sent.push(...list.map(x => x.item)), watch: (ctx, push) => { setTimeout(() => push({ ok: true, value: 1.5 }), 1); return () => {}; } },
    { get: (o, k) => o[k] || (async () => {}) });
  const steps = learnPages(t, e);
  const r = createRunner({ id: 'x', steps, state: {} }, {});
  r.start();
  const go = async () => { await new Promise(res => setTimeout(res, 5)); };
  for (let i = 0; i < 12 && r.snapshot().step !== 'start'; i++) { await go(); if (r.snapshot().canContinue) r.next(); }
  assert.equal(r.snapshot().step, 'start');
  assert.deepEqual(sent, [2, 3, 7, 6]);   // pin, clamp (+ the approach step it covers), square: as the pages ask them
  r.close();
});

test('probe tests: a page saying probing is off where no probe is wired; where one is, they run to a result', () => {
  for (const id of ['surface-map', 'probe-repeatability', 'tool-length-sensor']) {
    assert.deepEqual(ids(byId(id), env()), ['blocked'], id);
    const pages = shown(byId(id), env({ probe: true }));
    const at = pages.map(p => p.id);
    assert.ok(at.includes('over') && !at.includes('blocked'), `${id}: ${at}`);
    assert.ok(pages.some(p => p.action && p.action.kind === 'run' && p.moves), id);
  }
  // in the simulator the plate and the sensor are on the table: the wizard moves the tool there itself
  const sim = { plate: { box: [-600, -400, -200, -100], at: [-400, -250], top_z: -78.69 }, sensor: { at: [-40, -420], top_z: -72 } };
  const e = env({ probe: true, hint: { ...hint, ...sim } });
  assert.deepEqual(testSpot(byId('probe-repeatability'), e).at, [-400, -250, -68.69]);
  assert.deepEqual(testSpot(byId('tool-length-sensor'), e).at, [-40, -420, -62]);
  assert.ok(ids(byId('surface-map'), e).includes('move'));
});

test('stiffness tests: in the simulator the pin goes just short of the simulated gauge', () => {
  const e = env({ hint: { ...hint, gauge_y: { tip: [-150, -200], pin: [-149.95, -199.7] }, gauge_x: { tip: [-100, -260], pin: [-100.3, -259.95] } } });
  const y = testSpot(byId('stiffness-y'), e);
  assert.deepEqual(y.at.slice(0, 2), [-149.95, -199.7]);
  assert.ok(y.gauge && y.sim);
  assert.deepEqual(testSpot(byId('stiffness-x'), e).mark.slice(0, 2), [-100, -260]);
});
