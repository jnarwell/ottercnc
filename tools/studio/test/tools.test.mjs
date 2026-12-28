// Tools and gauges: names people use, the add sheet's answers, which cutters a test may use, the
// drawing's numbers, and the jog pad of a machine whose bed moves.
import test from 'node:test';
import assert from 'node:assert/strict';
import { cutterName, testCutters, forMaterial } from '../js/ws/toollib.js';
import { toolFromAnswers, addToolFlow } from '../js/flows/add_tool.js';
import { cutterShape } from '../js/ui/cutter_art.js';
import { padDir } from '../js/ws/jog_dir.js';

test('a cutter is named by what it is, not by a maker\'s number', () => {
  assert.equal(cutterName({ name: '#201 1/4" 3-flute flat', kind: 'flat', dia_mm: 6.35, flutes: 3 }), '1/4" flat end mill');
  assert.equal(cutterName({ name: '#251 1/4" downcut flat', kind: 'flat', dia_mm: 6.35, flutes: 2 }), '1/4" downcut end mill');
  assert.equal(cutterName({ name: 'My good one', kind: 'flat', dia_mm: 6.35, flutes: 2 }), 'My good one');
});

test('the add sheet: sizes in the shop\'s units, the point as the cutting length of a V-bit', () => {
  const e = toolFromAnswers({ kind: 'flat', size: 'other', dia: 0.25, flutes: 2, length: 1, made: 'carbide' }, 'in');
  assert.deepEqual([e.dia_mm, e.flute_len_mm, e.stickout_mm, e.flutes], [6.35, 25.4, 27.7, 2]);
  const v = toolFromAnswers({ kind: 'vee', size: 12.7, angle: 90, flutes: 2 }, 'mm');
  assert.deepEqual([v.flute_len_mm, v.angle_deg], [6.35, 90]);
  assert.deepEqual(toolFromAnswers({ kind: 'flat', known: '112' }, 'mm', [{ key: '112' }]), { key: '112' });
});

test('the add sheet asks for the cutting length, except on a V-bit, and never guesses it', () => {
  const f = addToolFlow({ units: () => 'mm' }, { rows: [], add() {} });
  const len = f.steps.find(s => s.id === 'length');
  assert.ok(len.when({ kind: 'flat' }) && len.when({ kind: 'drill' }) && !len.when({ kind: 'vee' }));
  assert.ok(!len.body.optional && !('length' in f.state));
});

test('any cutter of the size a test asks for counts, whoever made it', () => {
  const on = rows => Object.fromEntries(testCutters(rows));
  assert.equal(on([{ in_library: true, count: 1, kind: 'flat', dia_mm: 6.35, flutes: 3 }]).tool_201, true);
  assert.equal(on([{ in_library: true, count: 0, kind: 'flat', dia_mm: 6.35, flutes: 3 }]).tool_201, false);
  assert.equal(on([{ in_library: true, count: 1, kind: 'flat', dia_mm: 6.35, flutes: 2 }]).tool_201, false);
});

test('a cutter kept for another machine is not offered to this plan', () => {
  const t = { key: '1', in_library: true, count: 1, kind: 'flat' };
  assert.deepEqual(forMaterial([t, { ...t, key: '2', for_this: false }], '6061'), ['1']);
});

test('the drawing uses the cutter\'s own numbers', () => {
  const s = cutterShape({ kind: 'vee', dia_mm: 12.7, angle_deg: 90, stickout_mm: 11 });
  assert.ok(Math.abs(s.cone - 6.35) < 1e-9 && s.out === 11 && s.r === 6.35);
});

test('up on the jog pad moves what moves away from you: a moving bed gets Y minus', () => {
  assert.equal(padDir('Y+', null), 'Y+');
  assert.equal(padDir('Y+', 'Y'), 'Y\u2212');
  assert.equal(padDir('Y\u2212', 'Y'), 'Y+');
  assert.equal(padDir('X+', 'Y'), 'X+');
});
