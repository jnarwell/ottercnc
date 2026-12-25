// The page's job flow rules (views/flow_logic.js) against the table the server's tools/flowrules.py is
// held to (data/flow_cases.json, checked by tools/test_flowrules.py): the Steps bar and an assistant's
// studio_next_step give the same answer for the same document.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { stepStates, checkBlocked, programStale, cutFromRun } from '../js/views/flow_logic.js';

const { cases, runs } = JSON.parse(readFileSync(new URL('./data/flow_cases.json', import.meta.url)));

for (const c of cases) {
  test(`flow case: ${c.name}`, () => {
    assert.deepEqual(stepStates(c.doc), c.expect.steps);
    assert.equal(checkBlocked(c.doc), c.expect.check_blocked);
    assert.deepEqual(programStale(c.doc), c.expect.program_stale);
  });
}

for (const c of runs) {
  test(`run case: ${c.name}`, () => {
    assert.deepEqual(cutFromRun(c.job, c.js, 'now'), c.expect);
  });
}
