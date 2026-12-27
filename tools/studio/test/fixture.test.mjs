// A job read from several sides with the fixtures OtterCNC designs (js/ws/setups.js, js/ws/stack.js,
// js/ws/doc.js toJobSpec against tools/intent/fixture.py setup_spec). data/fixture_doc.json is the
// shaft support locating block on the Haas, as the server writes it (intent.fixture.design).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { newDoc, toJobSpec, normalizeDoc } from '../js/ws/doc.js';
import { stackForApi, stackBoxes } from '../js/ws/stack.js';
import { viewDoc, unview, setupRows, setupOfProgram, isFixture, positionDefault, setupName } from '../js/ws/setups.js';
import { stepStates } from '../js/views/flow_logic.js';

const DATA = JSON.parse(readFileSync(new URL('./data/fixture_doc.json', import.meta.url)));
const DOC = normalizeDoc(DATA.doc);

test('the locating block lists three part setups and a fixture before each of the last two', () => {
  const rows = setupRows(DOC);
  assert.deepEqual(rows.map(r => r.fixture), [false, true, false, true, false]);
  assert.deepEqual(rows.filter(r => !r.fixture).map(r => r.n), [1, 2, 3]);
  assert.match(rows[1].label, /^Soft jaws for setup 2$/);
  assert.equal(rows[1].serves, DOC.setups[2].id);
});

test('a one-setup job is its own view, untouched', () => {
  const d = newDoc({ title: 'one' });
  assert.equal(viewDoc(d, 'whatever'), d);
  assert.equal(unview(d, d, null), d);
});

test('each setup is planned from its own view: toJobSpec matches the server\'s setup_spec', () => {
  DOC.setups.forEach((s, i) => {
    const v = viewDoc(DOC, s.id);
    assert.equal(v.setups.length, 1);
    assert.equal(v.setups[0].id, s.id);
    const { spec } = toJobSpec(v.setups[0], null, { tools: ['102', '201'] });
    const py = DATA.specs[i];
    assert.deepEqual(spec.stock, py.stock, s.name);
    assert.deepEqual(spec.features.map(f => [f.id, f.kind, f.depth]), py.features.map(f => [f.id, f.kind, f.depth]), s.name);
    spec.features.forEach((f, k) => {
      const g = py.features[k].geometry;
      for (const key of Object.keys(g)) assert.deepEqual(JSON.parse(JSON.stringify(f.geometry[key])), g[key], `${s.name} ${f.id} ${key}`);
      assert.equal(f.intent.tolerance_mm, py.features[k].intent.tolerance_mm);
    });
    // the stack the planner gets: the fixture goes through, the ledges are parallels
    const a = spec.stack || null, b = py.stack || null;
    if (b && b.fixture) {
      assert.deepEqual(a.fixture, b.fixture);
      assert.deepEqual(a.parallels, b.parallels);
      assert.equal(a.above_jaws_mm, b.above_jaws_mm);
      assert.equal(a.hold, 'vise');
    }
  });
});

test('a fixture setup has its own material and step state; the part setups share the part\'s material', () => {
  const fx = DOC.setups[1];
  assert.ok(isFixture(fx));
  const v = viewDoc(DOC, fx.id);
  assert.equal(v.job.material, '1018 steel');
  assert.equal(viewDoc(DOC, DOC.setups[2].id).job.material, DOC.job.material);
  assert.equal(v.job.plan, null);
  // a plan chosen on the fixture lands in its own state, not the first setup's
  const planned = unview(Object.freeze({ ...v, job: { ...v.job, plan: { alt: 'balanced', ok: true, time_s: 60 } } }), DOC, fx.id);
  assert.equal(planned.job.plan, DOC.job.plan);
  assert.equal(planned.job.per_setup[fx.id].plan.alt, 'balanced');
  assert.equal(planned.job.material, DOC.job.material);
  assert.equal(stepStates(viewDoc(planned, fx.id)).plan, 'done');
  assert.notEqual(stepStates(viewDoc(planned, DOC.setups[0].id)).plan, 'done');
  // an edit on the view of setup 3 changes setup 3 only, and keeps the order
  const s3 = DOC.setups[4];
  const v3 = viewDoc(planned, s3.id);
  const ed = unview(Object.freeze({ ...v3, setups: [{ ...v3.setups[0], name: 'renamed' }] }), planned, s3.id);
  assert.deepEqual(ed.setups.map(s => s.id), DOC.setups.map(s => s.id));
  assert.equal(ed.setups[4].name, 'renamed');
  assert.equal(ed.setups[0], planned.setups[0]);
});

test('the first setup keeps its state in doc.job, as a one-setup job always did', () => {
  const s1 = DOC.setups[0];
  const v = viewDoc(DOC, s1.id);
  const out = unview(Object.freeze({ ...v, job: { ...v.job, plan: { alt: 'fastest', ok: true, time_s: 5 }, material: '6061' } }), DOC, s1.id);
  assert.equal(out.job.plan.alt, 'fastest');
  assert.deepEqual(out.job.per_setup, DOC.job.per_setup);
});

test('a run is recorded on the setup whose program it is', () => {
  const fx = DOC.setups[3];
  const v = viewDoc(DOC, fx.id);
  const d = unview(Object.freeze({ ...v, job: { ...v.job, setup: { job_id: 'jaws-3', programs: [{ id: 'jaws-3' }] } } }), DOC, fx.id);
  assert.equal(setupOfProgram(d, 'jaws-3'), fx.id);
  assert.equal(setupOfProgram(d, 'nothing'), null);
});

test('the 3D view draws the jaws, not the generic vise and parallels, for a fixture-held setup', () => {
  const s = DOC.setups[2];
  const fr = { x: s.stock.x, y: s.stock.y, z: s.stock.z };
  const boxes = stackBoxes(stackForApi(s.stack), fr);
  assert.ok(!boxes.some(b => b.name === 'vise jaw' || b.name === 'parallel'));
  assert.ok(s.fixture.boxes.length >= 4 && s.fixture.boxes.every(b => b.name === 'soft jaw'));
  // the jaws stand below the part's top by what stands above them
  const top = Math.max(...s.fixture.boxes.map(b => b.z1));
  assert.equal(top, -s.stack.above_jaws_mm);
});

test('no setup label or fixture line has an em or en dash', () => {
  const text = JSON.stringify(setupRows(DOC)) + JSON.stringify(DOC.setups.map(s => (s.fixture || {}).lines || []));
  assert.ok(!/[–—]/.test(text));
});

test('position defaults to ISO 2768-m as the server does; an old "Setup1" reads "Setup 1"', () => {
  // the same values as tools/test_fixture.py test_position_default_is_iso_2768_m
  assert.deepEqual([2, 5, 16, 50, 200, 900, 1500, 3000, 9000].map(x => positionDefault(x, 1)), [0.1, 0.1, 0.2, 0.3, 0.5, 0.8, 1.2, 2, 2]);
  assert.equal(setupName('Setup1 (right face up)'), 'Setup 1 (right face up)');
  assert.equal(setupName('Setup 2 (top face up)'), 'Setup 2 (top face up)');
  assert.equal(setupName('Bracket'), 'Bracket');
  assert.equal(newDoc({ title: 't' }).setups[0].name, 'Setup 1');
});

test('a designed fixture does not draw the stack\'s clamps a second time', () => {
  const fr = { x: 50, y: 16, z: 50 };
  const around = [{ kind: 'clamp', rect: [60, 0, 79, 19] }];
  assert.equal(stackBoxes({ under: 'plate', hold: 'clamps', around }, fr).filter(b => b.name === 'clamp').length, 1);
  assert.equal(stackBoxes({ under: 'plate', hold: 'clamps', around, fixture: { kind: 'plate' } }, fr).filter(b => b.name === 'clamp').length, 0);
});

test('a Haas is a Haas by its model, connected or not', async () => {
  const mem = new Map();   // the module reads saved preferences at import
  globalThis.localStorage ??= { getItem: k => mem.get(k) ?? null, setItem: (k, v) => mem.set(k, String(v)), removeItem: k => mem.delete(k) };
  const mod = await import('../js/ws/control_haas.js');
  const app = { settings: () => ({ machines: [
    { id: 'haas-vf-2', connection: { kind: 'profile-only' }, family: 'haas' },
    { id: 'shop-haas', connection: { kind: 'haas', host: '10.0.0.5' }, family: 'haas' },
    { id: 'shapeoko-4xl', connection: { kind: 'this-server' }, family: null }] }) };
  assert.equal(mod.isHaas(app, 'haas-vf-2'), true);
  assert.equal(mod.isHaas(app, 'shop-haas'), true);
  assert.equal(mod.isHaas(app, 'shapeoko-4xl'), false);
});

test('Control offers no jog, zero or G-code file on a Haas, connected or not', async () => {
  const { readFileSync } = await import('node:fs');
  const src = readFileSync(new URL('../js/ws/control.js', import.meta.url), 'utf8');
  assert.match(src, /readOnly = \(\) => isHaas\(app, /, 'by its model, not by its connection');
  assert.match(src, /order = \(\) => \(readOnly\(\) \? \['mline', 'readonly'\]/);
  assert.match(src, /id: 'studio\.control\.gcode'.*enabled: \(\) => \(readOnly\(\) \?/, 'the palette says no too');
});

test('each setup keeps its own plans, and a plan another setup chose is never this one\'s', async () => {
  const { planRunKey, ownPlanResults } = await import('../js/views/flow_logic.js');
  assert.notEqual(planRunKey('lb', 's2'), planRunKey('lb', 's3'));
  const res = { balanced: { plan_id: 'p2' }, fastest: { plan_id: 'p2f' } };
  assert.deepEqual(ownPlanResults(res, { alt: 'balanced', plan_id: 'p2' }), res);
  // setup 3 chose plan p3: setup 2's balanced plan is not shown or posted as its program
  assert.deepEqual(Object.keys(ownPlanResults(res, { alt: 'balanced', plan_id: 'p3' })), ['fastest']);
  assert.deepEqual(ownPlanResults(res, null), res);
});

test('a machine or material change marks every setup stale, later setups included', async () => {
  const { markStaleAll } = await import('../js/views/flow_logic.js');
  const job = { stale: [], per_setup: { a: { plan: { alt: 'balanced' } }, b: { stale: ['check'] } } };
  const out = markStaleAll(job, 'part');
  for (const st of [out, out.per_setup.a, out.per_setup.b]) assert.deepEqual([...st.stale].sort(), ['check', 'cut', 'plan', 'setup']);
  assert.deepEqual(out.per_setup.a.plan, { alt: 'balanced' });
  // what viewDoc shows for a later setup is then stale too
  const planned = { ...DOC, job: { ...DOC.job, per_setup: Object.fromEntries(DOC.setups.slice(1).map(s => [s.id, { ...(DOC.job.per_setup || {})[s.id], plan: { alt: 'balanced', ok: true, plan_id: `p-${s.id}`, errors: [] }, stale: [] }])) } };
  for (const s of DOC.setups.slice(1)) assert.equal(stepStates(viewDoc(planned, s.id)).plan, 'done', s.name);
  const doc = { ...planned, job: markStaleAll(planned.job, 'part') };
  for (const s of DOC.setups.slice(1)) assert.notEqual(stepStates(viewDoc(doc, s.id)).plan, 'done', s.name);
});
