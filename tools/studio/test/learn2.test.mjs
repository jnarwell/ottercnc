// Round 2 Learn fixes that need no DOM: node --test.
import test from 'node:test';
import assert from 'node:assert/strict';
import { fmtVal } from '../js/core/humane.js';

test('a list or table of values shows its numbers (hunt2 learn M3, haas N7)', () => {
  const rpm = { 1: 10915, 2: 13690, 3: 17830, 4: 22120, 5: 26900, 6: 31624 };
  assert.equal(fmtVal(rpm), '1: 10915, 2: 13690, 3: 17830, 4: 22120, 5: 26900, 6: 31624');
  assert.equal(fmtVal({ '6061|T1': 723.4 }), '6061 with T1: 723.4');
  assert.equal(fmtVal([512.5, 1024, 2048.25, 3071]), '512.5, 1024, 2048.3, 3071');
  assert.equal(fmtVal({}), 'none');
  assert.doesNotMatch(fmtVal(Array.from({ length: 20 }, (_, i) => i + 1)), /values/);
  assert.match(fmtVal(Array.from({ length: 20 }, (_, i) => i + 1)), /\+12 more$/);
  assert.equal(fmtVal(40), '40');
  assert.equal(fmtVal(null), '-');
});
