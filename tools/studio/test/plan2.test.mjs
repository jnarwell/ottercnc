// Round 2 (plan): refusals said once per reason over the three strategies, features named
// together, the plan line in words, the cut order, and the minute formatter. No DOM: node --test.
import test from 'node:test';
import assert from 'node:assert/strict';
import { refusalGroups, refusalText, nameList, planSummary, planWords, fmtSecs } from '../js/views/flow_logic.js';
import { newDoc, newFeature } from '../js/ws/doc.js';

const holes = n => {
  const d = newDoc({ title: 'Grid', machine: 'm1' });
  const fs = Array.from({ length: n }, (_, i) => newFeature('hole', i + 1, { name: `Hole${i + 1}` }));
  return { ...d, setups: [{ ...d.setups[0], features: fs }] };
};

test('900 holes with one reason are one line, said once over Fastest, Balanced and Safest', () => {
  const d = holes(900);
  const fids = d.setups[0].features.map(f => f.id);
  const res = () => ({ ok: false, choices: Object.fromEntries(fids.map(f => [f, null])),
    errors: fids.map(f => `${f}: T102 (3.18 mm) is too wide to cut a 3 mm hole.`),
    no_plan: fids.map(f => ({ feature: f, message: `${f}: T102 (3.18 mm) is too wide to cut a 3 mm hole.`, plain: 'T102 (3.18 mm) is too wide to cut a 3 mm hole', add_tool: 'Add a flat end mill no wider than 2.5 mm to the tool library.' })) });
  const g = refusalGroups([res(), res(), res()], d);
  assert.equal(g.length, 1);
  assert.equal(g[0].fids.length, 900);
  assert.equal(refusalText(g[0]), '900 features (Hole1 to Hole900): T102 (3.18 mm) is too wide to cut a 3 mm hole. Add a flat end mill no wider than 2.5 mm to the tool library.');
});

test('different reasons stay apart, in feature order; errors that are not a feature\'s come last', () => {
  const d = holes(3);
  const [a, b, c] = d.setups[0].features.map(f => f.id);
  const res = { errors: [`${c}: x.`, `${a}: y.`, 'The blank is 900.0 mm long (X), more than this machine\'s 865 mm of travel'],
    no_plan: [{ feature: c, message: `${c}: x.`, plain: 'x' }, { feature: a, message: `${a}: y.`, plain: 'y' }, { feature: b, message: `${b}: x.`, plain: 'x' }] };
  const g = refusalGroups(res, d);
  assert.deepEqual(g.map(x => x.text), ['y', 'x', 'The blank is 900.0 mm long (X), more than this machine\'s 865 mm of travel']);
  assert.equal(refusalText(g[1]), 'Hole2 and Hole3: x.');
  assert.equal(nameList(['A', 'B', 'C']), 'A, B and C');
});

test('the plan line names the strategy in words and never says "about 0 s"', () => {
  assert.equal(planSummary({ alt: 'accurate', ok: true, time_s: 524 }), 'Safest, about 8 min 44 s');
  assert.equal(planSummary({ alt: 'balanced', ok: false, time_s: 0 }), 'Balanced: nothing could be planned');
  assert.equal(planSummary(null), 'not made');
});

test('minutes never show 60 seconds', () => {
  for (const f of [fmtSecs]) {  // ws/tasks.js has the same formatter (it pulls the DOM in, so not loaded here)
    assert.equal(f(419.6), '7 min 00 s');
    assert.equal(f(59.6), '1 min 00 s');
    assert.equal(f(12.2), '12 s');
  }
});

test('the plan in words follows the cut order: the cut-out last', () => {
  const d = newDoc({ title: 'B', machine: 'm1' });
  const o = newFeature('profile', 1, { name: 'Outline' });
  const h1 = newFeature('hole', 1, { name: 'Hole1' });
  const doc = { ...d, setups: [{ ...d.setups[0], features: [o, h1] }] };
  const c = { tool: '201', ap_mm: 1, ae_frac: 1, time_s: 10, pred_error_mm: 0.01 };
  const w = planWords({ choices: { [o.id]: c, [h1.id]: c }, cut_order: [h1.id, o.id] }, doc, 'mm');
  assert.deepEqual(w.map(x => x.name), ['Hole1', 'Outline']);
});
