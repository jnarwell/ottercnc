// Pure logic behind the audit-2 features (no DOM): materials, the tool library, numeric intent
// with units, the plan's search view and the stock-removal preview. node --test tools/studio/test
import test from 'node:test';
import assert from 'node:assert/strict';
import { newDoc, newFeature, toJobSpec, MATERIALS } from '../js/ws/doc.js';
import { forMaterial, missingTools, toolLabel } from '../js/ws/toollib.js';
import { TOL_UNITS, RA_UNITS, toBase, fromBase, deadlineWords } from '../js/ws/units.js';
import { searchSummary, whyChosen, frontierChart } from '../js/views/search_logic.js';
import { removalFromPlan } from '../js/ws/removal.js';

const LIB = [
  { key: '102', kind: 'flat', dia_mm: 3.175, flutes: 2, count: 1, materials: null, in_library: true },
  { key: '201', kind: 'flat', dia_mm: 6.35, flutes: 3, count: 3, materials: null, in_library: true, coating: 'uncoated' },
  { key: '251', kind: 'flat', dia_mm: 6.35, flutes: 2, count: 1, materials: ['Wood'], in_library: true },
  { key: '501', kind: 'vee', dia_mm: 3.175, flutes: 1, count: 1, materials: null, in_library: true, angle_deg: 60 },
  { key: 'T1001', kind: 'drill', dia_mm: 3, flutes: 2, count: 1, materials: null, in_library: true },
  { key: '112', kind: 'flat', dia_mm: 1.5875, flutes: 2, in_library: false },
];

test('materials: the library offers wood, sheet goods, plastics and FR4, uncited ones marked', () => {
  const keys = MATERIALS.map(m => m.value);
  for (const k of ['6061', 'hard maple', 'pine', 'mdf', 'birch plywood', 'acrylic', 'hdpe', 'delrin', 'fr4', 'brass 360']) assert.ok(keys.includes(k), k);
  const acr = MATERIALS.find(m => m.value === 'acrylic');
  assert.equal(acr.group, 'Plastics');
  assert.match(acr.sub, /guess|default/i);
});

test('tool library: a plan chooses tools on the shelf that suit the material', () => {
  // a twist drill is planned too (tools/intent/drilling.py): the planner drills a hole it fits
  assert.deepEqual(forMaterial(LIB, '6061'), ['102', '201', '501', 'T1001']);
  assert.deepEqual(forMaterial(LIB, 'pine'), ['102', '201', '251', '501', 'T1001']);
  assert.deepEqual(missingTools(LIB, ['102', '112', '999']), ['112', '999']);
  assert.match(toolLabel(LIB[1]), /T201/);
  assert.match(toolLabel(LIB[4]), /drill/);
});

test('job spec: tools from the library, a typed Ra goes to the solver', () => {
  const d = newDoc();
  const s = { ...d.setups[0], features: [newFeature('pocket', 1, { intent: { tolerance_mm: 0.013, finish: 'fine', ra_um: 1.2 } })] };
  const { spec } = toJobSpec(s, null, { tools: ['201', '102'] });
  assert.deepEqual(spec.tools, ['201', '102']);
  assert.deepEqual(spec.features[0].intent.finish, { ra_um: 1.2 });
  assert.equal(spec.features[0].intent.tolerance_mm, 0.013);
  assert.deepEqual(toJobSpec({ ...s, features: [newFeature('pocket', 1)] }).spec.features[0].intent.finish, 'standard');
});

test('units: tolerance and finish typed in the unit the person thinks in', () => {
  assert.deepEqual(TOL_UNITS.map(u => u[0]), ['mm', 'µm', 'in', 'thou']);
  assert.equal(toBase(1, 'thou'), 0.0254);
  assert.ok(Math.abs(fromBase(0.0254, 'in') - 0.001) < 1e-12);
  assert.equal(toBase(13, 'µm'), 0.013);
  assert.equal(RA_UNITS[1][0], 'µin');
  assert.ok(Math.abs(toBase(63, 'µin') - 1.6002) < 1e-9);
  const today = new Date('2026-12-20T10:00:00');
  assert.equal(deadlineWords('2026-12-25', today), 'in 5 days');
  assert.equal(deadlineWords('2026-12-21', today), 'tomorrow');
  assert.equal(deadlineWords('2026-12-20', today), 'today');
  assert.equal(deadlineWords('2026-12-18', today), '2 days late');
  assert.equal(deadlineWords(null, today), 'no deadline');
});

const RES = {
  ok: true, predicted_time_s: 100,
  choices: { p: { tool: '201', time_s: 60, pred_error_mm: 0.02, strategy: 'single' } },
  search: { p: { tried: 4000, feasible: 900, priority: 'balanced', tolerance_mm: 0.05, chosen_on_frontier: true,
    searched: { tools: ['102', '201'], dials: 6, step_downs: 8, engagements: 9, strategies: ['single', 'rough+finish 0.1 mm'] },
    rejected: { chatter: 2000, chip_max: 1100 },
    chosen: { time_s: 60, pred_error_mm: 0.02, tool: '201', strategy: 'single' },
    frontier: [{ time_s: 40, pred_error_mm: 0.045, tool: '201', strategy: 'single' }, { time_s: 60, pred_error_mm: 0.02, tool: '201', strategy: 'single' },
      { time_s: 150, pred_error_mm: 0.008, tool: '102', strategy: 'rough+finish 0.1 mm' }] } },
};

test('search: counts, the front and why the chosen one won, from the planner\'s numbers only', () => {
  const doc = { setups: [{ features: [{ id: 'p', name: 'Pocket1' }] }] };
  const s = searchSummary(RES, doc);
  assert.equal(s.tried, 4000);
  assert.equal(s.feasible, 900);
  assert.equal(s.strategies, 2);
  assert.deepEqual(s.tools, ['102', '201']);
  const f = s.features[0];
  assert.equal(f.name, 'Pocket1');
  assert.equal(f.frontier.length, 3);
  const why = whyChosen(f);
  assert.match(why, /Balanced/);
  assert.match(why, /40 s/);      // the fastest on the front
  assert.match(why, /25 %/);      // the margin rule
  assert.match(why, /chatter/);   // the top rejection reason
  const ch = frontierChart(f, { w: 300, h: 160 });
  assert.equal(ch.points.length, 3);
  assert.ok(ch.chosen && ch.chosen.x > ch.points[0].x);
  assert.ok(ch.tolY > 0 && ch.tolY < 160);
  assert.equal(searchSummary({ choices: {} }, doc), null);
});

test('stock removal: a heightfield of the stock after the plan', () => {
  const d = newDoc();
  const setup = { ...d.setups[0], stock: { ...d.setups[0].stock, mode: 'fixed', x: 40, y: 20, z: 6 } };
  const plan = { jobs: [{ tool: '102', path: [[5, 10, 3], [5, 10, -2], [30, 10, -2], [30, 10, 3]] }] };
  const r = removalFromPlan(plan, setup, k => (k === '102' ? 3.175 : 6.35));
  assert.equal(r.size[0], 40);
  assert.equal(r.size[2], 6);
  assert.ok(r.removed_mm3 > 25 * 3 * 2 * 0.8 && r.removed_mm3 < 28.2 * 3.4 * 2 * 1.2, String(r.removed_mm3));
  assert.ok(Math.min(...r.hm.h) <= -1.99);
  assert.equal(removalFromPlan({ jobs: [] }, setup, () => 3), null);
});

test('planWords: a V-carve cleared by a flat cutter first names both', async () => {
  const { planWords } = await import('../js/views/flow_logic.js');
  const doc = { setups: [{ features: [{ id: 'v', name: 'Globe', depth: 1, intent: {} }] }] };
  const [r] = planWords({ choices: { v: { tool: '301', ap_mm: 0.5, clearing: { tool: '102' } } } }, doc, undefined, k => `T(${k})`);
  assert.equal(r.tool, 'T(102) clears, then T(301)');
  assert.match(r.text, /^Globe: T\(102\) clears, then T\(301\)/);
});

test('planWords: a feature no plan can hold reads as a miss, not a crash', async () => {
  const { planWords } = await import('../js/views/flow_logic.js');
  const doc = { setups: [{ features: [{ id: 'h1', name: 'Hole1', intent: { tolerance_mm: 0.013 } }] }] };
  const rows = planWords({ choices: { h1: null } }, doc);
  assert.equal(rows.length, 1);
  assert.equal(rows[0].ok, false);
  assert.match(rows[0].text, /no plan/i);
});

test('frontierChart: the drawn line is the time-vs-error edge of the reported front', async () => {
  const { frontierChart } = await import('../js/views/search_logic.js');
  const f = { tolerance_mm: 0.1, chosen: null, frontier: [
    { time_s: 10, pred_error_mm: 0.08 }, { time_s: 12, pred_error_mm: 0.09 }, { time_s: 20, pred_error_mm: 0.03 }, { time_s: 30, pred_error_mm: 0.05 }] };
  const c = frontierChart(f);
  assert.equal(c.points.length, 4);
  assert.deepEqual(c.edge.map(p => p.p.time_s), [10, 20]);
});

test('whyChosen: a stick-out hint is said when no plan holds', async () => {
  const { whyChosen } = await import('../js/views/search_logic.js');
  const t = whyChosen({ chosen: null, tried: 10, tolerance_mm: 0.02, rejected: {},
    stickout_hint: { text: "Shorten T102's stick-out from 100 to 86.5 mm to hold +/-0.02 mm" } });
  assert.match(t, /Shorten T102's stick-out from 100 to 86\.5 mm/);
});

test('assemblyLine: runout and stick-out are said in why-this-plan', async () => {
  const { assemblyLine } = await import('../js/views/search_logic.js');
  const t = assemblyLine({ tolerance_mm: 0.1, chosen: { tool: '201' }, assembly: { 201: { stickout_mm: 19, holder: 'router-collet', runout_um: 25,
    compliance_confidence: 'estimated', compliance_source: 'deflection_tool_mm_per_n[201] x (stick-out 19 / 20 mm)^3' } } });
  assert.match(t, /19 mm stick-out/);
  assert.match(t, /runout 0\.025 mm of the ±0\.100 mm tolerance/);
  assert.match(t, /bend estimated/);
});

test('directionLine: the plan says it cuts climb and that conventional is an open question', async () => {
  const { directionLine } = await import('../js/views/search_logic.js');
  const d = directionLine({ cut_direction: 'climb', open_theses: [{ id: 'cut-direction', text: 'no direction term', test: 'cut both' }] });
  assert.match(d.text, /^Cuts climb\./);
  assert.match(d.tip, /no direction term.*Test: cut both/);
  assert.equal(directionLine({}), null);
});

test('the outline question: one choice per way the planner can hold the part, in the person\'s units', async () => {
  const { holdQuestion } = await import('../js/views/flow_logic.js');
  const q = holdQuestion({ options: ['softjaws', 'vise', 'mine', 'blank'], faceoff_mm: 6.35, part_mm: 19.05 }, 'in');
  assert.match(q.title, /outline goes through the part/);
  assert.deepEqual(q.options.map(o => o.value), ['softjaws', 'vise', 'mine', 'blank']);
  assert.match(q.options[0].title, /0\.250 in/, "an inch length shows the places it has, not a padded fourth");
  assert.ok(q.options.every(o => o.sub && o.sub.length < 140));
  assert.deepEqual(holdQuestion({ options: ['softjaws', 'mine'], faceoff_mm: 6.35, part_mm: 19.05 }, 'mm').options.map(o => o.value), ['softjaws', 'mine']);
});
