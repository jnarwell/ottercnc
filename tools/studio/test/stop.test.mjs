// After a STOP: the Cut page's next step from the server's offer (js/views/job_stop.js), and the
// words a stop is described in (here and in the note away from Cut, js/ui/stopnote.js). No DOM.
import test from 'node:test';
import assert from 'node:assert/strict';
import { stopNext, stopWords, stopState, stopNoteText, putRight } from '../js/views/stop_logic.js';

const offer = (o = {}) => ({ stop_id: 'stop-1', mode: 'air', line: 517, clean: true, why_not: null, home_first: null, homed_since: false, mpos: [-1, -2, -3], ...o });
const tw = (t = {}) => ({ connected: true, homed: true, tripped: null, ...t });

test('clean stop of an air cut: resume straight away, the hold re-arms first', () => {
  assert.equal(stopNext(offer(), tw({ tripped: 'operator STOP' })).step, 'resume');
  assert.equal(stopNext(offer(), tw()).step, 'resume');
});

test('clean stop near a travel limit: re-arm, then home, then restore zero, then resume', () => {
  const o = offer({ home_first: 'the re-entry point is 7.0 mm from the Z travel limit (OtterCNC\'s resume margin is 12.7 mm): Home, Restore work zero, then resume' });
  assert.equal(stopNext(o, tw({ tripped: 'x' })).step, 'rearm');
  const h = stopNext(o, tw());
  assert.equal(h.step, 'home');
  assert.match(h.why, /^The re-entry point is 7.0 mm/);
  // homed since: the server drops home_first and asks for the zero back
  assert.equal(stopNext(offer({ homed_since: true, why_not: 'work zero is not the one the stopped run used: Restore work zero' }), tw()).step, 'zero');
});

test('unclean stop: re-arm, home, restore work zero, then resume', () => {
  const o = offer({ clean: false, why_not_clean: 'the controller reported ALARM:3 (reset while moving)' });
  assert.equal(stopNext({ ...o, why_not: 're-arm first' }, tw({ tripped: 'x' })).step, 'rearm');
  assert.equal(stopNext({ ...o, why_not: 'the stop may have lost position: Home, then Restore work zero' }, tw({ homed: false })).step, 'home');
  assert.equal(stopNext({ ...o, homed_since: true, why_not: 'work zero is not the one the stopped run used: Restore work zero' }, tw()).step, 'zero');
  assert.equal(stopNext({ ...o, homed_since: true }, tw()).step, 'resume');
  assert.match(stopState(o), /may be lost \(the controller reported ALARM:3/);
});

test('no line to resume at, no connection, or another reason: say so, no resume button', () => {
  assert.equal(stopNext(offer({ line: null }), tw()).step, 'restart');
  assert.equal(stopNext(offer(), tw({ connected: false })).step, 'wait');
  const b = stopNext(offer({ why_not: 'the air gap changed since the stop (10 mm then)' }), tw());
  assert.equal(b.step, 'blocked');
  assert.equal(b.why, 'The air gap changed since the stop (10 mm then).');
  assert.equal(stopNext(null, tw()), null);
});

test('where it stopped, in words (as stoprec.words)', () => {
  const rec = { running: { line: 517, of_line: 1533 }, wpos: [41.2, 12.05, -0.5], mpos: [-1, -2, -3] };
  assert.equal(stopWords(offer(), rec), 'Stopped at line 517 of 1533, X 41.20 Y 12.05 Z -0.50 in work coordinates');
  assert.equal(stopWords(offer(), { running: {}, mpos: [-1, -2, -3] }), 'Stopped at line 517, X -1.00 Y -2.00 Z -3.00 in machine coordinates');
});

test('the note away from Cut names the test and what to do', () => {
  const t = stopNoteText({ running: { kind: 'test', name: 'backlash-x' }, clean: true, mpos: [-10, -20, -5] });
  assert.match(t.head, /STOP during the test \(backlash-x\): at X -10.00/);
  assert.match(t.pos, /kept its position: re-arm and carry on, no homing needed/);
  assert.match(stopNoteText({ running: { kind: 'job', mode: 'real' }, clean: false, why_not_clean: 'x' }).pos, /may be lost \(x\): re-arm, then home/);
});

test('an unclean stop, homed and zero restored, no longer says the position may be lost', () => {
  const o = offer({ clean: false, why_not_clean: 'ALARM:3' });
  assert.equal(putRight(o), false);
  assert.equal(putRight({ ...o, homed_since: true, why_not: 'work zero is not the one the stopped run used: Restore work zero' }), false);
  assert.equal(putRight({ ...o, homed_since: true }), true);
  assert.equal(stopState({ ...o, homed_since: true }), 'It has been homed and work zero restored since the stop.');
  assert.equal(putRight(offer()), false, 'a clean stop keeps its own words');
});

test('the note away from Cut shows a job stop only while the server still offers it', async () => {
  const { readFileSync } = await import('node:fs');
  const src = readFileSync(new URL('../js/ui/stopnote.js', import.meta.url), 'utf8');
  assert.match(src, /jobElsewhere = [^;]*!!js\.stop && js\.stop\.stop_id === rec\.id;/);
});
