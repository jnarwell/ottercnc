// App state. set() replaces the frozen state object (never mutates it) and tells listeners
// which keys changed. Live position samples are kept for smooth drawing between polls.

let state = Object.freeze({
  ws: 'control',          // design | manufacture | learn | optimize | control
  link: 'connecting',     // ok | down | connecting
  twin: null,             // normalised /api/twin/state
  bench: null,            // /api/status
  jobStatus: null,        // /api/status .job
  model: null,            // /api/machine/model
  machines: [],           // /api/machines (+ /api/learn/machines when present)
  positions: [],
  demos: [],
  plan: null,             // server plan on show (Control)
  fixtures: null,         // /api/fixtures
  refusal: null,          // {what, error, at}
  approvals: null,        // {available, items[]} from /api/approvals
  frame: (typeof localStorage !== 'undefined' && localStorage.getItem('studio.dro')) || 'auto', // readout: auto | work | machine (display only)
  jog: 'continuous',      // continuous | step | goto
  doc: null,              // the CAM document (doc.js)
  selection: null,        // {kind, id}
  solve: null,            // {by feature id: {status, plan, explain, error}}
  sim: null,              // simulation track state (player.js)
  colorMode: 'move',      // viewport toolpath colour mode
  dialog: null,           // {kind, id} open command dialog
  approvalPreview: null,  // path of an agent request being looked at (Control draws it dashed)
});

const subs = new Set();
export const getState = () => state;

export function set(patch) {
  const changed = Object.keys(patch).filter(k => state[k] !== patch[k]);
  if (!changed.length) return;
  state = Object.freeze({ ...state, ...patch });
  for (const fn of subs) {
    try { fn(state, changed); } catch (e) { console.error('subscriber failed', e); }
  }
}

export function subscribe(fn) {
  subs.add(fn);
  return () => subs.delete(fn);
}

const samples = [];
const MAX_SAMPLES = 64;
/** forget the live positions (another machine is drawn: its position is not the last one's) */
export function clearSamples() { samples.length = 0; }

export function pushSample(mpos) {
  if (!mpos) return;
  samples.push({ t: performance.now(), p: mpos });
  if (samples.length > MAX_SAMPLES) samples.shift();
}

/** Position at (now - delay), linear between the bracketing samples. */
export function sampleAt(now, delay = 90) {
  if (!samples.length) return null;
  const t = now - delay;
  if (t <= samples[0].t) return samples[0].p;
  for (let i = samples.length - 1; i > 0; i--) {
    const a = samples[i - 1], b = samples[i];
    if (t >= a.t) {
      if (t >= b.t) return b.p;
      const k = (t - a.t) / Math.max(1, b.t - a.t);
      return [0, 1, 2].map(j => a.p[j] + (b.p[j] - a.p[j]) * k);
    }
  }
  return samples[samples.length - 1].p;
}
