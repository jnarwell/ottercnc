// First run and Add a machine on the setup assistant (no DOM): node --test tools/studio/test
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRunner, optionsOf, textOf } from '../js/ui/setup.js';
import { firstRunFlow, SHOP, CUTTERS, GAUGES, MATERIAL, shopStores, shopFrom, intakeFrom } from '../js/flows/firstrun.js';
import { machinePages, machineOptions, connectOptions, linkFirst, linkedLine } from '../js/flows/machine.js';
import { demoFlow } from '../js/flows/demo.js';
import { plainError } from '../js/core/humane.js';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const TOOLS = join(ROOT, '..');
const tick = () => new Promise(r => setImmediate(r));
// the runner's timers (a run page's "done" pause) fire at once here
const timers = { set: (f) => setImmediate(f), clear: t => clearImmediate(t) };
const settle = async (n = 30) => { for (let i = 0; i < n; i++) await tick(); };

const LIB = [
  { key: 'shapeoko-4-xl', name: 'Shapeoko 4 XL (Carbide 3D, stock spec)', short: 'Shapeoko 4 XL', sub: 'Carbide 3D', kind: 'router', controller: 'grbl 1.1', source: 'published' },
  { key: 'haas-vf-2', name: 'Haas VF-2', short: 'Haas VF-2', sub: 'Vertical mill', kind: 'mill', controller: 'Haas NGC', source: 'published' },
  { key: 'tormach-1100mx', name: 'Tormach 1100MX', kind: 'mill', controller: 'PathPilot', source: 'published' },
  { key: 'template-router', name: 'Generic router', kind: 'router', source: 'template' },
  { key: 'template-mill', name: 'Generic mill', kind: 'mill', source: 'template' },
  { key: 'template-lathe', name: 'Generic lathe', kind: 'lathe', source: 'template' },
  { key: 'template-printer', name: 'Generic printer', kind: 'printer', source: 'template' },
];

/** an app that answers like the server, and remembers what was asked of it */
function fakeApp(over = {}) {
  let settings = { machines: [], units: 'mm', first_run_done: false, ...over.settings };
  const calls = [];
  const app = {
    calls,
    settings: () => settings,
    getState: () => ({ caps: { sim: true }, settings }),
    units: () => settings.units,
    toggleUnits() { settings = { ...settings, units: settings.units === 'mm' ? 'in' : 'mm' }; calls.push(['units', settings.units]); },
    async saveSettings(p) { calls.push(['settings', p]); settings = { ...settings, ...p }; return { ok: true, data: settings }; },
    async reloadSettings() {},
    set(p) { if (p.settings) settings = p.settings; },
    kick() { calls.push(['kick']); },
    track() {},
    reenter() { calls.push(['reenter']); },
    async get(path) {
      calls.push(['GET', path]);
      if (path === '/api/discover') return { ok: true, data: { serial: [], network: { bridges: [] }, haas_sim: null } };
      return { ok: true, data: {} };
    },
    async post(path, body) {
      calls.push(['POST', path, body]);
      if (over.post) { const r = await over.post(path, body, app); if (r) return r; }
      if (path === '/api/studio/machines') {
        const id = body.from === 'this-server' ? 'shapeoko-4xl' : body.key || 'm';
        const name = body.from === 'this-server' ? 'Shapeoko 4 XL (simulator)' : body.name || id;
        const kind = body.from === 'this-server' ? 'this-server' : 'profile-only';
        settings = { ...settings, machines: [...settings.machines.filter(m => m.id !== id), { id, name, connection: { kind } }] };
        return { ok: true, data: { ...settings, added: id, names: { [id]: name } } };
      }
      return { ok: true, data: {} };
    },
  };
  return app;
}

// ---------------------------------------------------------------- the runner pieces the flows use
test('runner: options may come from the answers; note rows are shown but cannot be chosen', () => {
  const body = { type: 'choice', key: 'k', options: s => [{ note: true, value: 'n', title: 'Looking' }, ...(s.found ? [{ value: 'usb', title: 'USB' }] : [])] };
  const r = createRunner({ id: 't', title: 'T', steps: [{ id: 'a', title: 'A', line: 'a', body }] }, {});
  r.start();
  assert.equal(r.choose('n'), false, 'a note is not an answer');
  assert.equal(r.choose('usb'), false, 'not found yet');
  r.state.found = true;
  assert.equal(r.choose('usb'), true);
  assert.deepEqual(optionsOf(body, { found: true }).map(o => o.value), ['n', 'usb']);
  assert.equal(textOf(s => `Connect ${s.name}`, { name: 'X' }), 'Connect X');
});

test('runner: enter() runs on arrival and its cleanup on leaving; save() runs on Continue', async () => {
  const seen = [];
  const r = createRunner({ id: 't', title: 'T', steps: [
    { id: 'a', title: 'A', line: 'a', enter: c => { seen.push('enter'); c.set({ x: 1 }); return () => seen.push('leave'); }, save: s => seen.push(`save ${s.x}`) },
    { id: 'b', title: 'B', line: 'b' },
  ] }, {});
  r.start();
  assert.equal(r.state.x, 1);
  r.next();
  await settle();
  assert.deepEqual([...seen].sort(), ['enter', 'leave', 'save 1']);
});

// ---------------------------------------------------------------- the machine pages
test('machine grid: presets with short names, then another router / mill / lathe, then a file; no printer', () => {
  const o = machineOptions(LIB);
  assert.deepEqual(o.map(x => x.value), ['shapeoko-4-xl', 'haas-vf-2', 'tormach-1100mx', 'template-router', 'template-mill', 'template-lathe', 'import']);
  assert.equal(o[0].title, 'Shapeoko 4 XL');
  assert.equal(o[0].sub, 'Carbide 3D', 'the short name and its line come with the library');
  assert.equal(o.find(x => x.value === 'tormach-1100mx').title, 'Tormach 1100MX', 'a preset without a short name: its own, without brackets');
  assert.ok(o.every(x => x.icon), 'every tile has a picture');
  assert.equal(o.find(x => x.value === 'template-lathe').icon, 'fc-lathe');
});

test('connect: the likely way first; the simulator is a choice; "not connected yet" only when adding', () => {
  assert.equal(linkFirst(LIB[0]), 'usb');
  assert.equal(linkFirst(LIB[1]), 'haas');
  assert.equal(linkFirst(LIB[2]), 'lcnc');
  const scanning = connectOptions({}, { caps: { sim: true }, preset: LIB[0] });
  assert.equal(scanning[0].note, true, 'the scan shows as a line, not a choice');
  assert.match(scanning[0].title, /Looking/);
  assert.deepEqual(scanning.filter(o => !o.note).map(o => o.value), ['sim', 'later'], 'a Grbl machine has USB and no network choices');
  assert.deepEqual(connectOptions({ found: { serial: [] } }, { caps: { sim: true } }).filter(o => !o.note).map(o => o.value), ['lcnc', 'sim', 'later'], 'an unknown router: one network choice');
  const found = connectOptions({ found: { serial: [{ device: '/dev/cu.usbmodem1', status: 'found', family: 'grblhal', version: '1.1f' }] } }, { caps: { sim: true }, preset: LIB[0] });
  assert.equal(found[0].value, 'usb:/dev/cu.usbmodem1');
  assert.equal(found[0].title, 'grblHAL 1.1f on USB');
  const haas = connectOptions({ found: { serial: [] } }, { caps: {}, preset: LIB[1] });
  assert.equal(haas[0].value, 'haas', 'a Haas is reached over the network first');
  assert.ok(!haas.some(o => o.value === 'sim'), 'no simulator where this app has none');
  // a Haas is reached over the network only: no USB row, no LinuxCNC, no router simulator
  assert.deepEqual(connectOptions({ found: { serial: [] } }, { caps: { sim: true }, preset: LIB[1] }).map(o => o.value), ['haas', 'later']);
  const existing = connectOptions({ found: { serial: [] } }, { caps: { sim: true }, existing: { id: 'x', name: 'X' } });
  assert.ok(!existing.some(o => o.value === 'later'), 'Connect on a machine offers a way to connect, not "later"');
  const odd = connectOptions({ found: { serial: [{ device: '/dev/cu.x', status: 'error', error: '<urlopen error [Errno 61] Connection refused>' }] } }, {});
  assert.ok(!/urlopen|Errno/.test(odd[0].sub), `raw error shown: ${odd[0].sub}`);
});

test('connect: Onefinity\'s own controllers have no link, and the page says so instead of asking for USB', () => {
  for (const controller of ['Onefinity controller (Buildbotics fork, Raspberry Pi + AVR, web UI)', 'Redline CNC Controller (Realtime CNC)']) {
    const pre = { key: 'one', name: 'One', source: 'library', controller };
    assert.equal(linkFirst(pre), 'none');
    const o = connectOptions({ found: { serial: [] } }, { caps: { sim: true }, preset: pre });
    assert.deepEqual(o.filter(x => !x.note).map(x => x.value), ['sim', 'later']);
    assert.match(o[0].title, /No connection to this controller/);
    const saved = connectOptions({ found: { serial: [] } }, { caps: { sim: true }, existing: { id: 'x', name: 'X', controller } });
    assert.deepEqual(saved.filter(x => !x.note).map(x => x.value), ['sim']);
    const swapped = connectOptions({ found: { serial: [{ device: '/dev/cu.u', status: 'found', family: 'grblhal' }] } }, { preset: pre });
    assert.equal(swapped[0].value, 'usb:/dev/cu.u', 'a controller fitted in its place is offered');
  }
  assert.deepEqual(connectOptions({ found: { serial: [] } }, { caps: { sim: true }, existing: { id: 'h', name: 'H', controller: 'Haas control' } }).map(x => x.value), ['haas'],
    'a saved Haas is connected over the network');
});

test('the last page says what is connected, in one sentence', () => {
  for (const linked of ['sim', 'usb', 'haas', 'lcnc', 'later', 'nolink', 'restart', 'none']) {
    const t = linkedLine({ linked, connect: 'usb:/dev/cu.x', kept: linked === 'sim' ? 'Shapeoko 4 XL' : null }, 'Haas VF-2');
    assert.equal(t.split(/(?<=[.!?])\s+/).filter(Boolean).length, 1, t);
  }
});

// ---------------------------------------------------------------- first run, page by page
const FLOW_FILES = readdirSync(join(ROOT, 'js/flows')).filter(f => f.endsWith('.js'));

test('first run: titles and one sentence each, no account page, cannot be closed', () => {
  const f = firstRunFlow(fakeApp(), { library: LIB, caps: { sim: true } });
  assert.equal(f.closable, false);
  const ids = f.steps.map(s => s.id);
  assert.deepEqual(ids, ['welcome', 'units', 'machine', 'cfg-size', 'cfg-spindle', 'cfg-addons', 'import', 'connect', 'address', 'code', 'link', 'cutters', 'shop', 'material', 'assistant', 'data', 'done']);
  assert.ok(!ids.some(id => /account|sign|login|email|role|experience|worr|tolerance/.test(id)));
  const states = [{}, { machine: 'haas-vf-2', connect: 'haas' }, { linked: 'sim', connect: 'later' }];
  for (const s of f.steps) for (const st of states) {
    const line = textOf(s.line, st);
    assert.ok(textOf(s.title, st), s.id);
    assert.equal(line.split(/(?<=[.!?])\s+/).filter(Boolean).length, 1, `${s.id}: "${line}"`);
  }
});

test('action buttons say the answer in a word or two', () => {
  const steps = [...demoFlow({}).steps, ...firstRunFlow(fakeApp(), { library: LIB }).steps];
  for (const s of steps) {
    const ok = s.action && s.action.ok;
    if (ok) assert.ok(ok.split(/\s+/).length <= 2, `${s.id}: "${ok}"`);
  }
});

test('the shop is one list: equipment ids Learn knows, tools the catalog has, round trip', () => {
  const catalog = readFileSync(join(TOOLS, 'learn/catalog.py'), 'utf8');
  for (const o of SHOP.filter(x => x.eq && !x.mill)) assert.ok(catalog.includes(`"${o.eq}"`), `${o.eq} is not in Learn's equipment`);
  // a VMC's spindle probe is not Learn equipment yet: it is the tester dataset's instrument and the probe entry's kind
  const tester = readFileSync(join(TOOLS, 'studioapi/tester.py'), 'utf8');
  for (const o of SHOP.filter(x => x.eq && x.mill)) assert.ok(tester.includes(`"${o.eq}"`), `${o.eq} is not a tester instrument`);
  const cam = readFileSync(join(TOOLS, 'cam/tools.py'), 'utf8');
  for (const o of SHOP.filter(x => x.tool)) assert.ok(new RegExp(`["']${o.tool}["']`).test(cam), `cutter ${o.tool} is not in the catalog`);
  const picked = ['tool:102', 'tool:302', 'tool:112', 'dial_indicator', 'touch_plate'];
  const st = shopStores(picked);
  assert.deepEqual(st.tools, ['102', '112', '302']);
  assert.deepEqual(st.equipment, ['tool_102', 'v_bit', 'dial_indicator', 'touch_plate']);
  assert.deepEqual(shopFrom(st.equipment, st.tools).sort(), [...picked].sort());
  // one page of tiles for each kind of machine (a router's list, a mill's list)
  assert.ok(CUTTERS.length <= 15 && GAUGES.filter(o => !o.mill).length <= 15 && GAUGES.filter(o => !o.router).length <= 15, 'one page of tiles each');
  // each cutter is drawn from the catalog's own numbers
  for (const o of CUTTERS) {
    const m = new RegExp(`"${o.tool}": Tool\\("${o.tool}", '[^']*', "(\\w+)", ([\\d.]+), (\\d+), ([\\d.]+)(?:, angle=([\\d.]+))?`).exec(cam);
    assert.ok(m, `cutter ${o.tool} not read`);
    assert.deepEqual([m[1], +m[2], +m[3], +m[4], m[5] ? +m[5] : undefined], [o.like.kind, o.like.dia_mm, o.like.flutes, o.like.flute_len_mm, o.like.angle_deg], o.tool);
  }
});

test('materials are real library keys', () => {
  const spec = readFileSync(join(TOOLS, 'intent/spec.py'), 'utf8');
  for (const m of MATERIAL) assert.ok(spec.includes(`"${m.value}"`), m.value);
});

test('tester intake is made from the setup answers, in the dataset\'s words', () => {
  const i = intakeFrom({ machine: 'shapeoko-4-xl', shop: ['calipers', 'touch_plate', 'tool:102'], material: 'hard maple' }, LIB);
  assert.equal(i.machine_type, 'router');
  assert.equal(i.controller, 'grbl');
  assert.deepEqual(i.instruments, ['calipers', 'touch_plate']);
  assert.deepEqual(i.probing, ['probe']);
  assert.deepEqual(i.materials, ['wood']);
});

test('first run on the simulator: every answer lands where it is used, and it ends connected', async () => {
  const app = fakeApp();
  const f = firstRunFlow(app, { library: LIB, caps: { sim: true }, tester: { build: 'tester' } });
  let finished = null;
  const r = createRunner({ ...f, onDone: async s => { await f.onDone(s); finished = s; } }, { app, timers });
  r.start();
  r.next();                                // welcome
  r.choose('in'); r.next(); await settle();
  r.choose('shapeoko-4-xl'); r.next(); await settle();
  assert.equal(r.snapshot().step, 'connect');
  r.choose('sim'); r.next(); await settle(80);
  assert.equal(r.snapshot().step, 'cutters', `stuck on ${r.snapshot().step}: ${r.snapshot().error || ''}`);
  for (const v of ['tool:102', 'tool:201']) r.toggle(v);
  r.next(); await settle();
  assert.equal(r.snapshot().step, 'shop');
  for (const v of ['calipers', 'dial_indicator']) r.toggle(v);
  r.next(); await settle();
  r.choose('6061'); r.next(); await settle();
  r.next(); await settle();                // assistant: Not now (the default)
  r.choose('keep'); r.next(); await settle();
  assert.equal(r.snapshot().step, 'done');
  assert.match(textOf(f.steps.at(-1).line, r.state), /simulator is connected/);
  r.next(); await settle();
  assert.ok(finished, 'finished');
  const posts = app.calls.filter(c => c[0] === 'POST').map(c => [c[1], c[2]]);
  const saved = Object.assign({}, ...app.calls.filter(c => c[0] === 'settings').map(c => c[1]));
  assert.equal(app.settings().units, 'in');
  assert.deepEqual(posts.find(p => p[0] === '/api/connect'), ['/api/connect', {}], 'the simulator is connected, not only added');
  // the simulator is built as the machine chosen on the grid, in its size, before it is added; so the
  // chosen machine is not added a second time as an unconnected entry (feat/sim-picker, 2026-12-26)
  const sw = posts.findIndex(p => p[0] === '/api/sim/machine');
  assert.ok(sw >= 0, 'the simulator is built as the chosen machine');
  assert.equal(posts[sw][1].preset, 'shapeoko-4-xl');
  assert.ok(sw < posts.findIndex(p => p[0] === '/api/studio/machines' && p[1].from === 'this-server'), 'built before it is added');
  assert.ok(!posts.some(p => p[0] === '/api/studio/machines' && p[1].from === 'library'), 'no second entry for the same machine');
  assert.equal(saved.active_machine, 'shapeoko-4xl', 'the simulator is the active machine');
  assert.deepEqual([...saved.equipment].sort(), ['calipers', 'dial_indicator', 'tool_102', 'tool_201'], 'both pages land in the one list');
  assert.deepEqual(posts.find(p => p[0] === '/api/tools/shelf')[1], { keys: ['201', '102'] }, 'the tool library is what was picked');
  assert.equal(saved.material, '6061');
  assert.equal(saved.first_run_done, true);
  assert.deepEqual(posts.find(p => p[0] === '/api/tester/sharing')[1], { on: false });
  assert.ok(posts.some(p => p[0] === '/api/tester/intake'), 'a tester build still gets its intake');
  assert.ok(!('assistant' in saved), 'the assistant stays off unless turned on');
});

test('Connect when the simulator is connected already is not an error', async () => {
  const app = fakeApp({ post: p => (p === '/api/connect' ? { ok: false, error: 'already connected' } : null) });
  const steps = machinePages(app, { library: LIB, caps: { sim: true } });
  const r = createRunner({ id: 'a', title: 'A', steps: [...steps, { id: 'end', title: 'End', line: 'e' }] }, { app, timers });
  r.start();
  r.choose('shapeoko-4-xl'); r.next(); await settle();
  r.choose('sim'); r.next(); await settle(80);
  assert.equal(r.snapshot().step, 'end', r.snapshot().error);
});

test('a failed link is one plain sentence with Try again, never a raw exception', async () => {
  const app = fakeApp({ post: p => (p === '/api/haas/probe' ? { ok: true, data: { ok: false, message: 'probe failed (<urlopen error [Errno 61] Connection refused>)' } } : null) });
  const steps = machinePages(app, { library: LIB, caps: {} });
  const r = createRunner({ id: 'a', title: 'A', steps }, { app, timers });
  r.start();
  r.choose('haas-vf-2'); r.next(); await settle();
  r.choose('haas'); r.next(); await settle();
  assert.equal(r.snapshot().step, 'address');
  r.field('10.0.0.9'); r.next(); await settle(80);
  const snap = r.snapshot();
  assert.equal(snap.status, 'error');
  assert.ok(!/urlopen|Errno|\(\s*$/.test(snap.error), snap.error);
  assert.equal(snap.can.retry, true);
});

test('Add a machine skips nothing it needs and Connect on a machine skips the grid', () => {
  const add = machinePages(fakeApp(), { library: LIB, caps: { sim: true } });
  assert.equal(add.find(s => s.id === 'machine').when({}), true);
  const conn = machinePages(fakeApp(), { library: LIB, caps: { sim: true }, existing: { id: 'x', name: 'X', kind: 'router' } });
  assert.equal(conn.find(s => s.id === 'machine').when({}), false);
  assert.equal(textOf(conn.find(s => s.id === 'connect').title, {}), 'Connect X');
});

test('plain errors: no raw urlopen, no doubled help, no "none" family', () => {
  assert.ok(!/urlopen/.test(plainError('could not reach 10.0.0.1 (<urlopen error timed out>)')));
  assert.equal(plainError('already connected'), 'it is connected already');
  const haas = readFileSync(join(TOOLS, 'controllers/haas.py'), 'utf8');
  assert.ok(!/turn MTConnect on \(\{ENABLE_HELP/.test(haas), 'the help sentence is not wrapped in itself');
  const gm = readFileSync(join(ROOT, 'js/views/getmore.js'), 'utf8');
  assert.match(gm, /family === 'none'/);
});

test('no flow file uses a dropdown or opens the old wizard', () => {
  for (const f of FLOW_FILES) {
    const t = readFileSync(join(ROOT, 'js/flows', f), 'utf8');
    assert.ok(!/<select|'select'|select\(/.test(t), f);
  }
  const fr = readFileSync(join(ROOT, 'js/views/firstrun.js'), 'utf8');
  assert.ok(!/<select|h\('select'/.test(fr));
});

test('connect: the simulator is offered as the machine picked on the grid', () => {
  const sim = (pre, s = {}) => connectOptions({ found: { serial: [] }, ...s }, { caps: { sim: true }, preset: pre }).find(o => o.value === 'sim');
  const xc = { key: 'x-carve-pro-4x4', name: 'X-Carve Pro 4x4 (Inventables)', short: 'X-Carve Pro', kind: 'router', controller: 'grbl 1.1', source: 'published' };
  assert.match(sim(xc).sub, /A simulated X-Carve Pro on this computer/);
  assert.match(sim(null).sub, /A simulated Shapeoko 4 XL/, 'no pick: the default bench');
  assert.match(sim({ key: 'template-router', source: 'template', kind: 'router', name: 'Router' }).sub, /Shapeoko 4 XL/,
    'a template is not a machine the simulator can be built as');
});
