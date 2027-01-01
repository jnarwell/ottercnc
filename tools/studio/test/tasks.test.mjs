// Following a long task: one dropped request (a laptop changing networks) is not the end of the plan.
import test from 'node:test';
import assert from 'node:assert/strict';

globalThis.localStorage ??= { getItem: () => null, setItem() {} };
const { runTask } = await import('../js/ws/tasks.js');

const app = answers => ({ post: async () => ({ ok: true, status: 202, data: { task: 't1' } }), get: async () => (answers.length > 1 ? answers.shift() : answers[0]) });
const LOST = { ok: false, status: 0, data: null, error: 'OtterCNC is not answering' };

test('a dropped progress check is asked again', async () => {
  const r = await runTask(app([LOST, LOST, { ok: true, status: 200, data: { state: 'done', result: { ok: true } } }]), '/x', {}).promise;
  assert.deepEqual([r.ok, r.data], [true, { ok: true }]);
});
test('an app that stays silent is reported', async () => {
  const r = await runTask(app([LOST]), '/x', {}, { lostMs: 600 }).promise;
  assert.equal(r.ok, false); assert.match(r.error, /not answering/);
});
test('a real refusal is not retried', async () => {
  const r = await runTask(app([{ ok: false, status: 500, data: null, error: 'boom' }, { ok: true, status: 200, data: { state: 'done' } }]), '/x', {}).promise;
  assert.deepEqual([r.ok, r.error], [false, 'boom']);
});
