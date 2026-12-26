// Toasts clear of the readout and open dialogs, inch precision, the machine history's unchanged
// settings as one line, the G-code excerpt's line, and a REC that is on only while frames are kept.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

// overlay.js reaches the command registry, which reads the page's storage when it loads
const mem = {};
globalThis.localStorage ??= { getItem: k => mem[k] ?? null, setItem: (k, v) => { mem[k] = String(v); }, removeItem: k => { delete mem[k]; } };
const { chooseToastSpot, toastSpots, spotRect } = await import('../js/ui/overlay.js');
const { inchText, fmtTol, fmtLen, lenText } = await import('../js/ws/units.js');
const { historyRows } = await import('../js/views/machines_plan.js');
const { programLine, programWindow } = await import('../js/ws/progress.js');
const { recordingOn } = await import('../js/core/recstate.js');

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const R = (left, top, right, bottom) => ({ left, top, right, bottom });

test('toasts: the lane stays when it is clear, moves beside an open dialog, and gives up toasts before covering the readout', () => {
  const spots = toastSpots(1280, 800, 40, 800);
  const readout = R(10, 50, 508, 90);
  const lane = R(588, 370, 928, 692);
  assert.equal(chooseToastSpot(lane, spots, [readout], [readout], 40), null, 'nothing covered: the lane in the stylesheet');
  const modal = R(420, 311, 860, 529);
  const s = chooseToastSpot(lane, spots, [readout, modal], [readout], 40);
  assert.ok(s && s !== 'trim');
  const r = spotRect(s, 340, 322);
  assert.ok(!(r.left < modal.right && modal.left < r.right && r.top < modal.bottom && modal.top < r.bottom), 'clear of the dialog');
  assert.ok(r.top >= 40 && r.bottom <= 800 - 12 + 0.01, 'inside the window, under the title bar');
  // a stack so tall that every corner reaches the readout row: drop toasts rather than cover it
  const tall = R(588, 30, 928, 760);
  assert.equal(chooseToastSpot(tall, spots, [R(10, 50, 1270, 90)], [R(10, 50, 1270, 90)], 40), 'trim');
  // a sheet that fills the middle: the whole card cannot be cleared, its buttons can
  const card = R(220, 80, 1060, 720), btn = R(925, 675, 1040, 705);
  const s2 = chooseToastSpot(R(600, 450, 940, 700), spots, [card], [btn], 40);
  const r2 = spotRect(s2, 340, 250);
  assert.ok(!(r2.left < btn.right && btn.left < r2.right && r2.top < btn.bottom && btn.top < r2.bottom), 'clear of the sheet\'s button');
});

test('toasts are re-placed while they show and the STOP toast is the last one dropped', () => {
  const src = readFileSync(join(ROOT, 'js/ui/overlay.js'), 'utf8');
  assert.match(src, /getElementById\('readout'\)/);
  assert.match(src, /\.scrim \.modal/);
  assert.match(src, /\.toast:not\(\[data-sticky\]\)/);
});

test('inches show the places the value has: three, four only when needed', () => {
  assert.equal(inchText(0.004), '0.004');
  assert.equal(inchText(0.0005), '0.0005');
  assert.equal(inchText(1), '1.000');
  assert.equal(inchText(-23.622), '-23.622');
  assert.equal(inchText(-0.00001), '0.000', 'no minus on a zero');
  assert.equal(inchText(2.5, 2), '2.50', 'fewer places asked for are kept');
  assert.equal(fmtTol(0.1016, 'in'), '0.004 in', 'was 0.0040 in');
  assert.equal(fmtTol(0.0127, 'in'), '0.0005 in');
  assert.equal(fmtTol(0.015, 'µm'), '15 µm');
  assert.equal(fmtTol(0.1, 'mm'), '0.100 mm');
  assert.equal(fmtLen(-600, 'in', 3), '-23.622', 'a work zero, was -23.6220');
  assert.equal(fmtLen(6.35, 'in', 2), '0.250');
  assert.equal(lenText(12, 'in', 2), '0.4724 in');
  assert.equal(fmtLen(6.35, 'mm', 2), '6.35');
  for (const f of ['js/views/job_shop.js', 'js/views/part_edit.js', 'js/views/job_plan.js']) {
    const src = readFileSync(join(ROOT, f), 'utf8');
    assert.doesNotMatch(src, /\/ 25\.4\)\.toFixed\(4\)|toFixed\(4\)\} mm`|tolerance_mm, 2\)\} mm/, `${f} formats inches or tolerances itself`);
  }
});

const rec = (key, b, a, ts = '2026-12-25T10:00:03', ev = { event: 'test', test: 'read-settings' }) =>
  ({ ts, key, before: { value: b }, after: { value: a }, evidence: ev });

test('machine history: a read that changed nothing is one line; changes keep their own', () => {
  const name = k => k.toUpperCase();
  const read = Array.from({ length: 14 }, (_, i) => rec(`k${i}`, i, i));
  assert.deepEqual(historyRows(read, { name }).map(r => r.text), ['Read 14 settings, no changes']);
  assert.match(historyRows(read, { name })[0].tip, /K0: 0/);
  const mixed = [rec('a', 1, 2), rec('b', 3, 3), rec('c', 4, 4)];
  assert.deepEqual(historyRows(mixed, { name }).map(r => r.text), ['A: 1 → 2', '2 other settings read, no change']);
  assert.deepEqual(historyRows([rec('b', 3, 3)], { name }).map(r => r.text), ['B: 3, no change'], 'one unchanged value keeps its words');
  const two = [...read.slice(0, 2), ...read.slice(0, 2).map(r => ({ ...r, ts: '2026-12-24T09:00:00' }))];
  assert.equal(historyRows(two, { name }).length, 2, 'two reads on two days stay two lines');
  const events = [{ ts: '2026-12-23T05:01:43', key: null, evidence: { event: 'created' } }, { ts: '2026-12-23T05:01:43', key: null, evidence: { event: 'example' } }];
  assert.deepEqual(historyRows(events).map(r => r.text), ['Profile created', 'Started from the stock profile']);
});

test('the G-code excerpt marks the line the machine is on, or none before a run', () => {
  assert.equal(programLine(null, null), null);
  assert.equal(programLine({ state: 'running', src_exec: 23, src: 30 }, { kind: 'job', at_src: 22 }), 23);
  assert.equal(programLine({ state: 'running', src_exec: 0, src: 30 }, { kind: 'job', at_src: 22 }), 22);
  assert.equal(programLine({ state: 'running', src: 30 }, null), 30);
  assert.deepEqual(programWindow(null), { at: 3, n: 2 }, 'the first lines');
  assert.deepEqual(programWindow(40), { at: 40, n: 2 });
  const src = readFileSync(join(ROOT, 'js/ws/control_run.js'), 'utf8');
  assert.match(src, /\/api\/job\/lines\?at=/);
  assert.match(src, /'Whole program'/);
  assert.match(src, /class: 'gmore'/, 'path shown, air gap and the options are under More');
});

test('REC is on only when the server says frames are being kept', () => {
  assert.equal(recordingOn({ off: true }), false, 'no recorder: the simulator, --no-record');
  assert.equal(recordingOn({}), false);
  assert.equal(recordingOn(null), false);
  assert.equal(recordingOn({ written: 120, recording: false }), false, 'written before, nothing now');
  assert.equal(recordingOn({ written: 120, recording: true }), true);
  const shell = readFileSync(join(ROOT, 'js/shell.js'), 'utf8');
  assert.match(shell, /recordingOn\(rec\)/);
  assert.doesNotMatch(shell, /rec\.on \?\? rec\.active/);
});

test('planner text follows the shop units', async () => {
  const { mmInText } = await import('../js/ws/units.js');
  assert.equal(mmInText('rough+finish 0.1 mm', 'mm'), 'rough+finish 0.1 mm');
  assert.equal(mmInText('single, rough+finish 0.1 mm, rough+finish 0.2 mm', 'in'), 'single, rough+finish 0.0039 in, rough+finish 0.0079 in');
});
