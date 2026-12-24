// The open setup page and the person's own agent (agentapi/setup_relay.py on the server).
// The page tells the server its snapshot on every change (the same fetch the page uses for
// everything; it has no push channel of its own), and long-polls the server for an agent's
// command, which it runs by calling the runner verb its buttons call (app.setup.*). The server
// decides what an agent may do; the page runs a command only while the facts the server checked
// (snapshot().agent for that verb, and the page) are still the same.
//
//   startRelay(app, runner) -> { push(), stop() }
const PUSH_MS = 150;        // at most this often while a reading streams in; the last change always goes
const POLL_WAIT_S = 20;

const factsFor = (snap, verb, arg) => {
  const g = (snap && snap.agent) || {};
  const f = { cur: g.cur };
  if (['next', 'later', 'back', 'retry'].includes(verb)) f[verb] = g[verb];
  else if (verb === 'goTo') f.goTo = (g.goTo || {})[String(arg)];
  return f;
};
let lastStamp = 0;   // when a snapshot was taken: the server keeps the newest (a closing sheet's last word can arrive late)
const stamp = () => (lastStamp = Math.max(lastStamp + 0.001, Date.now()));
const same = (a, b) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);

let looping = null;   // the one command loop of this page (it runs against whichever setup is open)

/** the agent's commands, for the page's whole life: each runs on the open setup through app.setup */
function commandLoop(app) {
  if (looping === app) return;
  looping = app;
  async function run(cmd) {
    const snap = app.setup && app.setup.current();
    let refused = '';
    if (!snap) refused = 'no setup is open in OtterCNC';
    else if (typeof app.setup[cmd.verb] !== 'function') refused = `the page has no ${cmd.verb}`;
    else if (!cmd.checked || snap.step !== cmd.checked.step || !same(factsFor(snap, cmd.verb, cmd.arg), cmd.checked.facts))
      refused = 'the page changed before it could do that: read the status again';
    let ok = false;
    if (!refused) {
      try { ok = !!app.setup[cmd.verb](cmd.arg); } catch (e) { refused = String((e && e.message) || e); }
    }
    await app.post('/api/setup/result', { id: cmd.id, ok, ...(refused ? { refused } : {}), snapshot: (app.setup && app.setup.current()) || null, stamp: stamp() });
  }
  (async () => {
    for (;;) {
      const r = await app.get(`/api/setup/commands?wait=${POLL_WAIT_S}`);
      if (r && r.ok && r.data && r.data.command) await run(r.data.command);
      else if (!r || !r.ok) await new Promise(res => setTimeout(res, r && r.status === 404 ? 60000 : 2000));   // an older server, or it is restarting
    }
  })();
}

/** this sheet's snapshot to the server, on every change (coalesced while a reading streams in) */
export function startRelay(app, runner) {
  if (!app || typeof app.post !== 'function' || typeof app.get !== 'function') return { push() {}, stop() {} };
  commandLoop(app);
  let timer = 0, inflight = false, dirty = false, lastSent = 0;
  async function send() {
    if (inflight) { dirty = true; return; }
    inflight = true; dirty = false; lastSent = Date.now();
    const snap = runner.snapshot(), at = stamp();
    try { await app.post('/api/setup/state', { snapshot: snap, open: !snap.finished && !snap.closed, stamp: at }); } catch { /* the next change tries again */ }
    inflight = false;
    if (dirty) push();
  }
  function push() {
    if (timer) return;
    timer = setTimeout(() => { timer = 0; send(); }, Math.max(0, PUSH_MS - (Date.now() - lastSent)));
  }
  push();
  return { push, stop() { clearTimeout(timer); timer = 0; send(); } };
}
