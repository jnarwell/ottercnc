// The Haas path gaps (STEP part -> plan -> vise and soft jaws -> saved program): the job named
// from its part, tool lengths in the shop's units, the next setup after a program is saved. No DOM.
import test from 'node:test';
import assert from 'node:assert/strict';
import { jobNameFrom } from '../js/views/part_import.js';

test('a job still called by its default takes the part name; a named job keeps its name', () => {
  assert.equal(jobNameFrom('Job 1', 'haas bracket', 'haas_bracket.step'), 'haas bracket');
  assert.equal(jobNameFrom('Job 12', null, 'shaft_support_SS-12.dxf'), 'shaft support SS-12');
  assert.equal(jobNameFrom('Job 2', 'Shaft support', 'x.step'), 'Shaft support');
  assert.equal(jobNameFrom('Bracket rev B', 'haas bracket', 'haas_bracket.step'), null);
  assert.equal(jobNameFrom('Job 1', '', ''), null);
});

test('tool sizes follow the shop units; a tool keeps the size it is sold as', async () => {
  const { fraction, diaText } = await import('../js/ws/toollib.js');
  assert.equal(fraction(9.525, 'in'), '3/8"');
  assert.equal(fraction(6.6, 'in'), '0.2598 in');
  assert.equal(fraction(6.6, 'mm'), '6.6 mm');
  assert.equal(diaText(19.05, 'in'), '0.750 in (3/4")');
  assert.equal(diaText(6.6, 'in'), '0.2598 in (6.6 mm)');
  assert.equal(diaText(6.6, 'mm'), '6.600 mm');
  assert.equal(diaText(9.525, 'mm'), '9.525 mm (3/8")');
});

test('why-this-plan says the stick-out in inches in an inch shop, and a Haas tool once', async () => {
  const { assemblyLine } = await import('../js/views/search_logic.js');
  const f = { tolerance_mm: 0.05, chosen: { tool: 'T6' }, assembly: { T6: { stickout_mm: 38.1, holder: 'er-collet', runout_um: 0 } } };
  const t = assemblyLine(f, 'in');
  assert.match(t, /^T6 at 1\.5 in stick-out in the ER collet/);
  assert.doesNotMatch(t, /TT6/);
});

test('after a saved program the next setup is the soft jaws, then the setup they hold', async () => {
  const { nextSetup } = await import('../js/ws/setups.js');
  const doc = { setups: [
    { id: 's1', name: 'Setup 1', features: [] },
    { id: 'fx', role: 'fixture', serves: 's2', features: [] },
    { id: 's2', name: 'Setup 2 (bottom face up)', fixture: { kind: 'jaws' }, features: [] }] };
  const a = nextSetup(doc, 's1');
  assert.equal(a.id, 'fx');
  assert.equal(a.label, 'Soft jaws for setup 2');
  assert.equal(a.go, 'Plan the soft jaws');
  assert.match(a.why, /^Setup 2 holds the part in these jaws/);
  const b = nextSetup(doc, 'fx');
  assert.equal(b.id, 's2');
  assert.equal(b.go, 'Plan Setup 2');
  assert.match(b.why, /soft jaws you just cut/);
  assert.equal(nextSetup(doc, 's2'), null);
  assert.equal(nextSetup({ setups: [{ id: 'only', features: [] }] }, 'only'), null);
  for (const t of [a.why, b.why]) assert.doesNotMatch(t, /—/);
});

test('a hole read as a clearance hole says so', async () => {
  const { recognisedText } = await import('../js/views/part_import.js');
  assert.equal(recognisedText({ recognised: { label: 'M6 clearance, normal fit', standard: 'ISO 273' } }),
    'Read as M6 clearance, normal fit (ISO 273). Change what matters below if it is a fit.');
  assert.equal(recognisedText({}), '');
});

test('the plan says the spindle speed is the machine maximum, and from which data', async () => {
  const { speedLine } = await import('../js/views/search_logic.js');
  const t = speedLine({ speed: { rpm: 8100, machine_max_rpm: 8100, capped_by: 'machine', material: '6061', vc_max_m_min: 616,
    rpm_at_vc_max: 10293, vc_m_min: 484.8, vc_source_short: "Machinery's Handbook 27th ed. Table 10 p. 1044" } });
  assert.equal(t, "Spindle 8,100 rpm: the machine's maximum. The 6061 surface-speed ceiling 616 m/min (Machinery's Handbook 27th ed. Table 10 p. 1044) would allow 10,293 rpm on this tool.");
  assert.equal(speedLine({}), '');
});

test('a tool named in the other unit shows its diameter in the shop units', async () => {
  const { nameInUnits: toolLabel } = await import('../js/ws/toollib.js');
  assert.equal(toolLabel('6.6 mm', 6.604, 'in'), '6.6 mm (0.260 in)');
  assert.equal(toolLabel('1/4 in', 6.35, 'in'), '1/4 in');
  assert.equal(toolLabel('1/4 in', 6.35, 'mm'), '1/4 in (6.35 mm)');
  assert.equal(toolLabel('6 mm flat', 6, 'mm'), '6 mm flat');
});

test('each setup program is named for the part and the setup', async () => {
  const { programName } = await import('../js/ws/setups.js');
  const doc = { name: 'haas bracket', setups: [
    { id: 's1', name: 'Setup 1', features: [] },
    { id: 'fx', role: 'fixture', serves: 's2', features: [] },
    { id: 's2', name: 'Setup 2 (bottom face up)', fixture: { kind: 'jaws' }, features: [] }] };
  assert.equal(programName(doc, 's1'), 'haas bracket, setup 1');
  assert.equal(programName(doc, 'fx'), 'haas bracket, soft jaws for setup 2');
  assert.equal(programName(doc, 's2'), 'haas bracket, setup 2');
  assert.equal(programName({ name: 'plate', setups: [{ id: 'a', features: [] }] }, 'a'), 'plate');
});

test('a Haas tool already named T3 is not written TT3', async () => {
  const { whyChosen } = await import('../js/views/search_logic.js');
  const t = whyChosen({ chosen: { tool: 'T3', time_s: 94, pred_error_mm: 0.008, strategy: 'single', ap_mm: 0.5 }, frontier: [], tolerance_mm: 0.05, priority: 'balanced' });
  assert.match(t, /, T3 cutting/);
  assert.doesNotMatch(t, /TT3/);
});
