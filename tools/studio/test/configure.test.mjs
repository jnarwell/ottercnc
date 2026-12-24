// Machine -> configuration on the setup assistant (no DOM): the size, spindle and add-on pages
// (flows/machine.js configPages), what Add a machine sends, and Change configuration.
import test from 'node:test';
import assert from 'node:assert/strict';
import { createRunner, textOf, optionsOf } from '../js/ui/setup.js';
import { machinePages, configPages, configOf, configuredShort, axisShown, configureFlow, configuredLine, machineOptions, sizeSub } from '../js/flows/machine.js';

const tick = () => new Promise(r => setImmediate(r));
const timers = { set: f => setImmediate(f), clear: t => clearImmediate(t) };
const settle = async (n = 30) => { for (let i = 0; i < n; i++) await tick(); };

const BOX = {
  key: 'box-m', name: 'Box M (reference)', short: 'Box M', model: 'Box', sub: 'Maker', kind: 'router', controller: 'Grbl', source: 'shared file',
  configure: { model: 'Box', sub: 'Maker', axes: [
    { key: 'size', options: [{ value: 'm', title: 'M', short: 'Box M', footprint_mm: [500, 400] }, { value: 'l', title: 'L', short: 'Box L', footprint_mm: [900, 800] }] },
    { key: 'spindle', default: 'router', options: [{ value: 'router', title: 'Router' }, { value: 'vfd', title: 'VFD', when: { size: ['l'] } }] },
    { key: 'addons', multi: true, options: [{ value: 'setter', title: 'Tool setter', icon: 'fc-setter' }, { value: 'none', title: 'None of these', only: true }] }] },
};
const ONE = { key: 'one', name: 'One (fixed)', short: 'One', model: 'One', kind: 'router', controller: 'Grbl', source: 'shared file',
  configure: { model: 'One', axes: [{ key: 'size', options: [{ value: 'only', title: 'Only' }] }, { key: 'spindle', default: 'vfd', options: [{ value: 'vfd', title: 'VFD' }] }] } };
const LIB = [BOX, ONE, { key: 'template-router', name: 'Generic router', kind: 'router', source: 'template' }];

function fakeApp() {
  let settings = { machines: [], units: 'mm' };
  const calls = [];
  const app = {
    calls, settings: () => settings, getState: () => ({ caps: { sim: true }, settings }),
    async saveSettings(p) { settings = { ...settings, ...p }; return { ok: true, data: settings }; },
    set(p) { if (p.settings) settings = p.settings; }, kick() {}, track() {}, reenter() {}, async reloadSettings() {},
    async get(path) { calls.push(['GET', path]); return path === '/api/discover' ? { ok: true, data: { serial: [], network: { bridges: [] } } } : { ok: true, data: {} }; },
    async post(path, body) {
      calls.push(['POST', path, body]);
      if (path === '/api/studio/machines') {
        const id = body.key || 'm';
        settings = { ...settings, machines: [...settings.machines, { id, name: body.name, connection: { kind: 'profile-only' } }] };
        return { ok: true, data: { ...settings, added: id, names: { [id]: body.name } } };
      }
      if (path.endsWith('/configuration')) return { ok: true, data: { changed: ['travel_x_mm', 'travel_y_mm'], kept: ['travel_z_mm'], name: 'Box L', settings } };
      return { ok: true, data: {} };
    },
  };
  return app;
}

test('the grid shows a model by its model name; its size comes next', () => {
  assert.equal(machineOptions(LIB).find(x => x.value === 'box-m').title, 'Box');
});

test('one page per axis that varies, in order, and none for a model with one option each', () => {
  const pages = configPages(s => LIB.find(p => p.key === s.machine));
  const shown = s => pages.filter(p => p.when(s)).map(p => p.id);
  assert.deepEqual(shown({ machine: 'box-m' }), ['cfg-size', 'cfg-addons'], 'the VFD needs size L: one spindle left for no size');
  assert.deepEqual(shown({ machine: 'box-m', cfg_size: 'l' }), ['cfg-size', 'cfg-spindle', 'cfg-addons']);
  assert.deepEqual(shown({ machine: 'one' }), []);
  for (const p of pages) {
    const line = textOf(p.line, { machine: 'box-m' });
    assert.ok(textOf(p.title, { machine: 'box-m' }));
    assert.equal(line.split(/(?<=[.!?])\s+/).filter(Boolean).length, 1, `${p.id}: one sentence`);
  }
  assert.equal(axisShown(BOX, 'spindle', { cfg_size: 'm' }), false);
});

test('size tiles carry the bed footprint; add-ons are tiles with None of these', () => {
  const pages = configPages(s => LIB.find(p => p.key === s.machine));
  const size = pages.find(p => p.id === 'cfg-size');
  assert.equal(size.body.type, 'choice'); assert.equal(size.body.grid, true);
  assert.deepEqual(optionsOf(size.body, { machine: 'box-m' }).map(o => o.footprint), [[500, 400], [900, 800]]);
  const add = pages.find(p => p.id === 'cfg-addons');
  assert.equal(add.body.type, 'tiles');
  assert.equal(optionsOf(add.body, { machine: 'box-m' }).find(o => o.value === 'none').only, true);
});

test('a single standard comes chosen; a real choice does not', () => {
  const pages = configPages(s => LIB.find(p => p.key === s.machine));
  const st = { machine: 'box-m', cfg_size: 'l' };
  const c = { state: st, set: p => Object.assign(st, p) };
  pages.find(p => p.id === 'cfg-size').enter(c);
  assert.equal(st.cfg_size, 'l', 'an answer already given is kept');
  pages.find(p => p.id === 'cfg-spindle').enter(c);
  assert.equal(st.cfg_spindle, 'router', 'the default');
  const fresh = { machine: 'box-m' };
  pages.find(p => p.id === 'cfg-size').enter({ state: fresh, set: p => Object.assign(fresh, p) });
  assert.equal(fresh.cfg_size, null, 'no size is preselected: the maker sells several');
});

test('the answers go to the server as config, and the name follows the size', () => {
  const s = { machine: 'box-m', cfg_size: 'l', cfg_spindle: 'vfd', cfg_addons: ['setter', 'none'] };
  assert.deepEqual(configOf(BOX, s), { size: 'l', spindle: 'vfd', addons: ['setter'] });
  assert.deepEqual(configOf(BOX, { cfg_size: 'm', cfg_spindle: 'vfd' }), { size: 'm' }, 'a spindle not sold with this size is dropped');
  assert.equal(configuredShort(BOX, s), 'Box L');
});

test('Add a machine: model, size, add-ons, not connected yet: the library add carries the configuration', async () => {
  const app = fakeApp();
  const steps = machinePages(app, { library: LIB, caps: {} });
  const r = createRunner({ id: 'a', title: 'A', steps: [...steps, { id: 'end', title: 'End', line: 'e' }] }, { app, timers });
  r.start();
  r.choose('box-m'); r.next(); await settle();
  assert.equal(r.snapshot().step, 'cfg-size');
  r.next(); await settle();
  assert.equal(r.snapshot().step, 'cfg-size', 'a size must be chosen');
  r.choose('l'); r.next(); await settle();
  assert.equal(r.snapshot().step, 'cfg-spindle');
  r.next(); await settle();   // the router, preselected
  assert.equal(r.snapshot().step, 'cfg-addons');
  r.toggle('setter'); r.next(); await settle();
  assert.equal(r.snapshot().step, 'connect');
  r.choose('later'); r.next(); await settle(60);
  assert.equal(r.snapshot().step, 'end', r.snapshot().error);
  const add = app.calls.find(c => c[0] === 'POST' && c[1] === '/api/studio/machines');
  assert.deepEqual(add[2], { from: 'library', key: 'box-m', name: 'Box L', config: { size: 'l', spindle: 'router', addons: ['setter'] } });
});

test('Change configuration: starts on the machine\'s model and answers, writes them, says what was kept', async () => {
  const app = fakeApp();
  const f = configureFlow(app, { library: LIB, current: { key: 'box-m', choice: { size: 'm' }, configurable: ['box-m', 'one'] }, machine: { id: 'box-m', name: 'Box M' } });
  assert.equal(f.state.machine, 'box-m'); assert.equal(f.state.cfg_size, 'm');
  const r = createRunner(f, { app, timers });
  r.start();
  assert.equal(r.snapshot().step, 'machine');
  r.next(); await settle();
  r.choose('l'); r.next(); await settle();
  r.choose('vfd'); r.next(); await settle();
  r.next(); await settle(60);   // no add-ons
  assert.equal(r.snapshot().step, 'done', r.snapshot().error);
  const post = app.calls.find(c => c[0] === 'POST' && c[1].endsWith('/configuration'));
  assert.deepEqual(post[2], { key: 'box-m', config: { size: 'l', spindle: 'vfd', addons: [] } });
  assert.equal(textOf(f.steps.at(-1).title, r.state), 'Box L is updated');
  assert.equal(textOf(f.steps.at(-1).line, r.state), '2 values set from the published specs; measured travel Z kept.');
  assert.equal(configuredLine({ changed: [], kept: [] }), 'Nothing to change: it already matched.');
});

test('a size tile reads its bed in the person units, keeping only the note past the dimensions', () => {
  assert.equal(sizeSub({ sub: '18 x 11 x 16.25 in, R8', footprint_mm: [457, 279] }, 'in'), '18 x 11 in, R8');
  assert.equal(sizeSub({ sub: '810 x 355 mm', footprint_mm: [810, 355] }, 'in'), '31.9 x 14 in');
  assert.equal(sizeSub({ sub: '17.5 x 17.5 in', footprint_mm: [444.5, 444.5] }, 'mm'), '445 x 445 mm');
  assert.equal(sizeSub({ sub: 'Serial ML, from Dec 2025', footprint_mm: [356, 203] }, 'mm'), '356 x 203 mm, Serial ML, from Dec 2025');
});
