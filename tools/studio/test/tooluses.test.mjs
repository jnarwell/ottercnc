// A Haas's load-the-tools page lists every tool the program changes to, in cutting order: a drilled
// hole's spot drill too (the manual build found T7 missing from the page while the program called it).
import test from 'node:test';
import assert from 'node:assert/strict';
import { toolUses } from '../js/views/flow_logic.js';

test('a drilled hole names its spot drill, before the drill, in cutting order', () => {
  const res = {
    jobs: [{ tool: 'T7' }, { tool: 'T8' }, { tool: 'T2' }, { tool: 'T6' }],
    choices: { o: { tool: 'T6' }, h1: { tool: 'T8', spot: 'T7', cycle: 'G73' }, h2: { tool: 'T8', spot: 'T7', cycle: 'G73' }, p: { tool: 'T2' }, x: null },
  };
  const names = { o: 'Outline', h1: 'Hole1', h2: 'Hole2', p: 'Pocket1' };
  assert.deepEqual(toolUses(res, names), [
    { tool: 'T7', features: ['Hole1', 'Hole2'] },
    { tool: 'T8', features: ['Hole1', 'Hole2'] },
    { tool: 'T2', features: ['Pocket1'] },
    { tool: 'T6', features: ['Outline'] },
  ]);
  assert.deepEqual(toolUses({ choices: { a: { tool: 'T5' } } }), [{ tool: 'T5', features: ['a'] }], 'no jobs listed: the planned features');
});
