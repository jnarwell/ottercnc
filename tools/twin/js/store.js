// Page state. set() replaces the state object (never mutates it) and tells listeners which
// keys changed. Plus a small buffer of live positions for smooth drawing between polls.

let state = Object.freeze({
  mode: 'machine', // header tab: machine | test | cut
  motion: 'continuous', // machine tab: continuous | step | sequence
  frame: 'machine', // coordinate readout: machine | work
  link: 'connecting', // 'ok' | 'down' | 'connecting'
  twin: null, // normalized /api/twin/state (fast)
  bench: null, // /api/status (suite, prompt, dial, gauge, camera, log, job)
  jobStatus: null, // /api/status .job
  model: null, // /api/machine/model
  positions: [],
  demos: [],
  plan: null, // the server plan on show (planrun.js)
  fixtures: null, // GET /api/fixtures: stock, usable area, job outline, estimated clamps, warnings
  refusal: null, // {what, error, at}
});

const subs = new Set();

export const getState = () => state;

export function set(patch) {
  const changed = Object.keys(patch).filter(k => state[k] !== patch[k]);
  if (!changed.length) return;
  state = Object.freeze({ ...state, ...patch });
  subs.forEach(fn => fn(state, changed));
}

export function subscribe(fn) {
  subs.add(fn);
  return () => subs.delete(fn);
}

const samples = [];
const MAX_SAMPLES = 64;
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
