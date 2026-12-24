// Mock backend for the twin page (?mock=1). Answers /api/* inside the page with a simulated
// Grbl-like machine: moves along planned paths at their feeds with trapezoid acceleration
// (500 mm/s^2, same timing code as the ghost preview), holds, feed override, hold-to-jog,
// homing, a homed box (no keep-out zones), saved positions, demos and a job path.
// Nothing here talks to a network or a serial port.
//
// Extra query flags for testing: &mockstate=homed (start connected, homed, idle),
// &mockjob=run (start an air-cut of the sample job), &mocklag=ms (reply delay).
import { buildProfile } from './js/motion.js';
import { installBench } from './mock_bench.js';

const q = new URLSearchParams(location.search);
const LAG = Number(q.get('mocklag') || 15);
const SPEED = Number(q.get('mockspeed') || 1); // time multiplier for testing
const TRAVEL = { X: 865, Y: 456, Z: 95 };
const END = 2.0;
const JOG_MAX = 10, JOG_MAX_Z = 5, FEED_MAX = 1000, EXCURSION = 150;
const HOME_SEEK = 2000;
const PLAN_TTL_S = 120;

const now = () => performance.now() / 1000;
const r3 = v => Math.round(v * 1000) / 1000;
const AX = ['X', 'Y', 'Z'];

function homedBox(home) {
  const lo = AX.map(a => -TRAVEL[a] + END);
  const hi = home.map(v => Math.min(v + 2, -1));
  return { X: [lo[0], hi[0]], Y: [lo[1], hi[1]], Z: [lo[2], hi[2]] };
}

const S = {
  connected: false, state: null, mpos: null, homed: false, box: null, connectPos: null,
  work_zero: { X: null, Y: null, Z: null }, fo: 100, busy: null, tripped: null, alarm: null,
  run: null, // {kind, profile, t, plan_id, label, onDone, lines}
  hj: null, // hold-jog {axis, dir, feed, last, v}
  plans: new Map(),
  log: [],
  job: null,
};

function note(msg) { S.log = [...S.log.slice(-11), `${new Date().toTimeString().slice(0, 8)} ${msg}`]; }

function loadPositions() {
  try { const v = JSON.parse(localStorage.getItem('twin.mock.positions')); if (Array.isArray(v)) return v; } catch { /* fresh */ }
  return [
    { name: 'dial touch', mpos: [-430.0, -150.0, -62.0], saved: '2026-12-17 12:35' },
    { name: 'plate centre', mpos: [-540.0, -125.0, -70.0], saved: '2026-12-17 14:02' },
    { name: 'park', mpos: [-60.0, -40.0, -5.0], saved: '2026-12-16 18:20' },
  ];
}
let positions = loadPositions();
const savePositions = () => localStorage.setItem('twin.mock.positions', JSON.stringify(positions));

// ---- sample job: a contour-parallel pocket and a droplet outline
function makeJob() {
  const pts = [];
  const safe = -60, cut = -86;
  const x0 = -640, x1 = -470, y0 = -175, y1 = -85;
  pts.push([x0, y0, safe], [x0, y0, cut]);
  for (let k = 0; k < 7; k++) {
    const o = k * 6;
    pts.push([x0 + o, y0 + o, cut], [x1 - o, y0 + o, cut], [x1 - o, y1 - o, cut], [x0 + o, y1 - o, cut], [x0 + o, y0 + o + 6, cut]);
  }
  pts.push([x0 + 42, y0 + 48, safe]);
  const cx = -380, cy = -130;
  pts.push([cx, cy + 35, safe], [cx, cy + 35, cut]);
  for (let i = 0; i <= 90; i++) {
    const a = (i / 90) * Math.PI * 2; // teardrop, point at the back (+Y)
    pts.push([r3(cx + 34 * Math.sin(a) * Math.sin(a / 2)), r3(cy - 10 + 50 * Math.cos(a) * 0.9), cut]);
  }
  pts.push([cx, cy + 35, safe]);
  return { id: '2026-12-17/badge', name: 'badge.nc', points: pts, frame: 'machine' };
}
S.jobDef = makeJob();

// ---- motion
function startRun(kind, points, { plan_id = null, label = '', speed = 1, onDone } = {}) {
  const profile = buildProfile(points);
  S.run = { kind, profile, t: 0, plan_id, label, onDone, speed, t0: now() };
  if (kind !== 'jog' && kind !== 'home') S.last_motion = null;
  S.state = kind === 'jog' ? 'Jog' : kind === 'home' ? 'Home' : 'Run';
  S.busy = kind === 'jog' ? null : label || kind;
}

function tick(dt) {
  if (S.run && S.state !== 'Hold' && !(S.run.kind === 'job' && S.job && S.job.paused)) {
    const r = S.run;
    const k = r.kind === 'home' ? 1 : S.fo / 100;
    r.t += dt * k * (r.speed || 1);
    const s = r.profile.sample(r.t);
    S.mpos = s.p.map(r3);
    r.seg = s.seg;
    if (r.t >= r.profile.total) {
      S.run = null;
      if (r.kind !== 'jog' && r.kind !== 'home') S.last_motion = { kind: r.kind, plan_id: r.plan_id, state: 'done', error: null, line: r.profile.segs.length, of: r.profile.segs.length };
      S.state = 'Idle';
      S.busy = null;
      if (r.onDone) r.onDone();
    }
  }
  if (S.hj) {
    const h = S.hj, a = 500;
    const want = now() - h.last < 0.6 && !h.released ? h.feed / 60 : 0;
    h.v = want > h.v ? Math.min(want, h.v + a * dt) : Math.max(want, h.v - a * dt);
    const i = AX.indexOf(h.axis);
    const lim = limitsFor(i);
    const nv = S.mpos[i] + h.dir * h.v * dt;
    const clamped = Math.max(lim[0], Math.min(lim[1], nv));
    if (clamped !== nv) h.v = 0;
    S.mpos = S.mpos.map((v, j) => (j === i ? r3(clamped) : v));
    S.state = h.v > 0 ? 'Jog' : 'Idle';
    if (h.v === 0 && (want === 0)) S.hj = null;
  }
  if (S.job && S.job.running && S.run && S.run.kind === 'job') {
    S.job.n = Math.min(S.job.N, (S.run.profile.sample(S.run.t).idx || 0));
  }
}
let last = now();
setInterval(() => { const t = now(); tick(Math.min(0.1, t - last) * SPEED); last = t; }, 16);

function limitsFor(i) {
  if (S.box) return S.box[AX[i]];
  const c = S.connectPos[i];
  return [c - EXCURSION, c + EXCURSION];
}

// ---- errors
class Refuse extends Error {}
const need = (cond, msg) => { if (!cond) throw new Refuse(msg); };
const free = () => {
  need(S.connected, 'not connected: press Connect');
  need(!S.tripped, `stopped (${S.tripped}): Re-arm first`);
  need(!S.run, `busy: ${S.busy || S.state}`);
  need(S.state !== 'Alarm', 'machine is in alarm: Unlock first');
};

// ---- planning
function checkPoint(p, why, label) {
  if (!S.box) return;
  AX.forEach((a, i) => {
    const [lo, hi] = S.box[a];
    if (p[i] < lo - 1e-6 || p[i] > hi + 1e-6) {
      why.push(`${label}: ${a} ${p[i].toFixed(1)} is outside the homed box ${lo.toFixed(1)}..${hi.toFixed(1)}`);
    }
  });
}

// made-up clamps (&mockclamps=1) either side of the work zero, and fixtures.py's warning on
// a path below a clamp top + 5 mm within tool r 3.175 + 2 mm of it (bounding boxes here)
function mockClamps() {
  const z = S.work_zero;
  if (q.get('mockclamps') !== '1' || ['X', 'Y', 'Z'].some(a => z[a] == null)) return [];
  const box = (x, y, w, l) => [[x, y], [x + w, y], [x + w, y + l], [x, y + l]];
  return [
    { poly: box(z.X - 40, z.Y + 50, 34, 24), conf: 0.62, size_mm: [24, 34], height_mm: 20, estimated: true },
    { poly: box(z.X + 60, z.Y - 38, 26, 50), conf: 0.41, size_mm: [26, 50], height_mm: 20, estimated: true },
  ];
}
function mockClampWarnings(path) {
  const out = [], zTop = S.work_zero.Z;
  mockClamps().forEach((c, k) => {
    const xs = c.poly.map(p => p[0]), ys = c.poly.map(p => p[1]), g = 3.175 + 2;
    const inside = p => p[2] < zTop + c.height_mm + 5 && p[0] > Math.min(...xs) - g && p[0] < Math.max(...xs) + g && p[1] > Math.min(...ys) - g && p[1] < Math.max(...ys) + g;
    const along = (a, b) => Array.from({ length: 21 }, (_, j) => a.map((v, m) => v + (b[m] - v) * j / 20));
    const i = path.findIndex((p, n) => n > 0 && along(path[n - 1], p).some(inside));
    if (i >= 0) out.push({ clamp: k, conf: c.conf, segment: Math.max(0, i - 1), at: path[i].slice(0, 3), text: `move ${Math.max(1, i)} passes over estimated clamp ${k + 1} (confidence ${c.conf}) (camera fit stale: position unreliable)` });
  });
  return out;
}

function makePlan(path, kind, title) {
  const why = [];
  if (!S.connected) why.push('not connected');
  if (!S.homed) why.push('not homed: home first so machine coordinates mean something');
  if (S.tripped) why.push(`stopped (${S.tripped}): Re-arm first`);
  path.forEach((p, i) => { if (i > 0) checkPoint(p, why, i === path.length - 1 ? 'target' : `point ${i}`); });
  path.forEach(p => { if (p[3] > FEED_MAX) { p[3] = FEED_MAX; } });
  const uniq = [...new Set(why)].slice(0, 6);
  const prof = buildProfile(path);
  const id = 'p' + Math.random().toString(36).slice(2, 8);
  const lo = [0, 1, 2].map(i => Math.min(...path.map(p => p[i])));
  const hi = [0, 1, 2].map(i => Math.max(...path.map(p => p[i])));
  const ok = uniq.length === 0;
  const plan = { plan_id: ok ? id : null, path: path.map(p => p.map(r3)), est_s: Math.round(prof.total * 10) / 10, ok, why: uniq, bbox: { lo, hi }, kind, title, clamp_warnings: ok ? mockClampWarnings(path) : [] };
  if (ok) S.plans.set(id, { ...plan, made: now() });
  return plan;
}

// Sequence plans (/api/move/plan {steps}), as moveplan.plan_sequence: each step from where the
// previous one ended; lift must raise and down must lower; step_of maps points to steps.
const SEQ_KINDS = ['to', 'xy', 'lift', 'down', 'by', 'back', 'wait'];
function seqPlan(b) {
  need(S.connected && S.mpos, 'not connected');
  need(Array.isArray(b.steps) && b.steps.length, 'steps: a non-empty list');
  const cur = S.mpos.slice();
  const path = [[...cur, 0]], stepOf = [], why = [];
  let p = cur.slice();
  b.steps.forEach((st, i) => {
    need(st && SEQ_KINDS.includes(st.kind), `step ${i + 1}: kind must be one of ${SEQ_KINDS.join(', ')}`);
    if (st.kind === 'wait') { path.push([...p, 0, Number(st.s)]); stepOf.push(i); return; }
    const f = Math.min(st.kind === 'lift' || st.kind === 'down' ? 600 : 2500, Number(st.feed) || 600);
    const q = p.slice();
    if (st.kind === 'by' || st.kind === 'back') { q[0] += Number(st.dx || 0); q[1] += Number(st.dy || 0); q[2] += Number(st.dz || 0); }
    else for (const [k, a] of [['x', 0], ['y', 1], ['z', 2]]) if (st[k] != null) q[a] = Number(st[k]);
    if (st.kind === 'lift' && q[2] < p[2] - 1e-9) why.push(`step ${i + 1}: Retract must raise Z`);
    if (st.kind === 'down' && q[2] > p[2] + 1e-9) why.push(`step ${i + 1}: Approach must lower Z`);
    const ap = st.approach;
    if (ap && Number(ap.dist) > 0) {
      const d = [0, 1, 2].map(a => q[a] - p[a]), L = Math.hypot(...d);
      if (L < ap.dist) why.push(`step ${i + 1}: approach dist ${ap.dist} mm is longer than the final leg`);
      else {
        const u = d.map(c => c / L), s0 = q.map((v, a) => v - u[a] * ap.dist);
        path.push([...s0, f]); stepOf.push(i);
        const n = Math.ceil(ap.dist / ap.step - 1e-9);
        for (let k = 1; k <= n; k++) { const r = Math.max(0, ap.dist - k * ap.step); path.push([...q.map((v, a) => v - u[a] * r), Math.min(600, ap.feed || 60)]); stepOf.push(i); if (ap.dwell_s) { path.push([...path[path.length - 1].slice(0, 3), 0, ap.dwell_s]); stepOf.push(i); } }
      }
    } else if (Math.hypot(q[0] - p[0], q[1] - p[1], q[2] - p[2]) > 1e-6) { path.push([...q, f]); stepOf.push(i); }
    p = q;
  });
  const plan = makePlan(path.map(x => x.map(r3)), 'move', b.name || 'sequence');
  plan.step_of = stepOf;
  if (why.length) { plan.ok = false; plan.why = [...why, ...plan.why]; plan.plan_id = null; }
  if (path.length < 2) { plan.ok = false; plan.why = ['no motion: every step ends where the sequence starts']; plan.plan_id = null; }
  return plan;
}

function movePlan(b) {
  if (b.steps) return seqPlan(b);
  need(S.connected && S.mpos, 'not connected');
  const frame = b.frame === 'work' ? 'work' : 'machine';
  const t = b.target || {};
  const cur = S.mpos.slice();
  const why = [];
  const tgt = AX.map((a, i) => {
    const v = t[a.toLowerCase()] ?? t[a];
    if (v == null || v === '') return cur[i];
    if (frame === 'work') {
      const z = S.work_zero[a];
      if (z == null) { why.push(`work zero ${a} is not set`); return cur[i]; }
      return Number(v) + z;
    }
    return Number(v);
  });
  const feed = Math.min(FEED_MAX, Number(b.feed) || 600);
  const safeZ = b.safe_z != null ? Number(b.safe_z) + (frame === 'work' && S.work_zero.Z != null ? S.work_zero.Z : 0) : null;
  const path = [[...cur, 0]];
  const xyMove = Math.hypot(tgt[0] - cur[0], tgt[1] - cur[1]) > 0.01;
  let lift = null;
  if (xyMove) {
    lift = Math.max(cur[2], tgt[2], safeZ ?? -Infinity, S.box ? Math.min(S.box.Z[1], -5) : cur[2]);
    if (lift > cur[2] + 0.01) path.push([cur[0], cur[1], lift, feed]);
    path.push([tgt[0], tgt[1], lift, feed]);
  }
  const ap = b.approach;
  const final = path[path.length - 1];
  if (ap && Number(ap.dist) > 0) {
    const d = AX.map((_, i) => tgt[i] - final[i]);
    const L = Math.hypot(...d);
    const dist = Math.min(Number(ap.dist), L);
    const u = L > 0 ? d.map(c => c / L) : [0, 0, -1];
    const start = tgt.map((v, i) => v - u[i] * dist);
    if (L - dist > 0.01) path.push([...start, feed]);
    const step = Math.max(0.005, Number(ap.step) || 0.1);
    const af = Math.min(FEED_MAX, Number(ap.feed) || 60);
    const dwell = Number(ap.dwell_s) || 0;
    const n = Math.ceil(dist / step - 1e-9);
    for (let k = 1; k <= n; k++) {
      const s = Math.min(dist, k * step);
      path.push([...start.map((v, i) => v + u[i] * s), af, dwell]);
    }
  } else {
    path.push([...tgt, feed]);
  }
  const plan = makePlan(path.filter((p, i) => i === 0 || Math.hypot(p[0] - path[i - 1][0], p[1] - path[i - 1][1], p[2] - path[i - 1][2]) > 1e-6 || p[4]), 'move', 'Go to');
  if (why.length) { plan.ok = false; plan.why = [...why, ...plan.why]; plan.plan_id = null; }
  return plan;
}

const DEMOS = [
  { id: 'square', title: 'Square 80 mm', desc: 'Four sides at 800 mm/min around the current XY, same Z.', est_s: 26 },
  { id: 'circle', title: 'Circle Ø 80', desc: '72-segment circle at 600 mm/min: shows cornering on short segments.', est_s: 27 },
  { id: 'spiral', title: 'Spiral out-in', desc: 'Archimedean spiral to r 50 and back at 1000 mm/min.', est_s: 38 },
  { id: 'zsteps', title: 'Z staircase', desc: '5 steps of 2 mm down with 0.5 s dwells, then back up.', est_s: 9 },
  { id: 'tour', title: 'Box tour', desc: 'Visit the four corners of the homed box at safe Z, 1000 mm/min.', est_s: 75 },
];

function demoPlan(b) {
  need(S.connected && S.mpos, 'not connected');
  const id = String(b.id);
  const d = DEMOS.find(x => x.id === id);
  need(d, `unknown demo ${id}`);
  const c = S.mpos.slice();
  const fit = (r) => {
    if (!S.box) return c;
    return [Math.max(S.box.X[0] + r, Math.min(S.box.X[1] - r, c[0])), Math.max(S.box.Y[0] + r, Math.min(S.box.Y[1] - r, c[1])), c[2]];
  };
  const P = [[...c, 0]];
  if (id === 'square') {
    const o = fit(41), s = 40;
    P.push([o[0] - s, o[1] - s, o[2], 800], [o[0] + s, o[1] - s, o[2], 800], [o[0] + s, o[1] + s, o[2], 800], [o[0] - s, o[1] + s, o[2], 800], [o[0] - s, o[1] - s, o[2], 800], [...c, 800]);
  } else if (id === 'circle') {
    const o = fit(41);
    P.push([o[0] + 40, o[1], o[2], 600]);
    for (let i = 1; i <= 72; i++) { const a = (i / 72) * Math.PI * 2; P.push([o[0] + 40 * Math.cos(a), o[1] + 40 * Math.sin(a), o[2], 600]); }
    P.push([...c, 600]);
  } else if (id === 'spiral') {
    const o = fit(51);
    P.push([...o, 1000]);
    const N = 160;
    for (let i = 0; i <= N; i++) { const k = i / N, a = k * Math.PI * 10, r = 50 * k; P.push([o[0] + r * Math.cos(a), o[1] + r * Math.sin(a), o[2], 1000]); }
    for (let i = N; i >= 0; i--) { const k = i / N, a = -k * Math.PI * 10, r = 50 * k; P.push([o[0] + r * Math.cos(a), o[1] + r * Math.sin(a), o[2], 1000]); }
    P.push([...c, 1000]);
  } else if (id === 'zsteps') {
    for (let k = 1; k <= 5; k++) P.push([c[0], c[1], c[2] - 2 * k, 300, 0.5]);
    P.push([...c, 600]);
  } else if (id === 'tour') {
    const bx = S.box || { X: [c[0] - 100, c[0] + 100], Y: [c[1] - 100, c[1] + 100], Z: [c[2], c[2]] };
    const z = Math.min(bx.Z[1], -5);
    const m = 20;
    P.push([c[0], c[1], z, 1000]);
    P.push([bx.X[1] - m, bx.Y[1] - m, z, 1000], [bx.X[0] + m, bx.Y[1] - m, z, 1000], [bx.X[0] + m, bx.Y[0] + m, z, 1000], [bx.X[1] - m, bx.Y[0] + m, z, 1000], [bx.X[1] - m, bx.Y[1] - m, z, 1000]);
    P.push([c[0], c[1], z, 1000], [...c, 1000]);
  }
  return makePlan(P.map(p => p.map(r3)), 'demo', d.title);
}

// ---- state
function twinState() {
  const wz = S.work_zero;
  const wpos = S.mpos ? S.mpos.map((v, i) => (wz[AX[i]] == null ? null : r3(v - wz[AX[i]]))) : null;
  const run = S.run;
  const t = now();
  return {
    t: Date.now() / 1000,
    connected: S.connected,
    state: S.connected ? S.state : null,
    mpos: S.mpos, wpos: wpos && wpos.some(v => v != null) ? wpos : null, work_zero: Object.values(wz).every(v => v == null) ? null : { x: wz.X, y: wz.Y, z: wz.Z }, homed: S.homed,
    box: S.box && { x: S.box.X, y: S.box.Y, z: S.box.Z },
    feed_override: S.fo, busy: S.busy, tripped: S.tripped, alarm: S.alarm,
    motion: run && run.kind !== 'home' && run.kind !== 'jog'
      ? { kind: run.kind, mode: run.kind === 'job' ? S.job && S.job.mode : undefined, line: Math.min(run.profile.segs.length, (run.seg ?? 0) + 4), of: run.profile.segs.length,
          at: (run.seg ?? 0) + 1, at_src: run.kind === 'job' ? Math.max(0, (run.seg ?? 0) + 1 - (S.job ? S.job.lead : 0)) : 0, plan_id: run.plan_id, elapsed_s: Math.round((t - run.t0) * 10) / 10 }
      : (S.hj || (run && run.kind === 'jog') ? { kind: 'jog', line: 0, of: 0, plan_id: null } : null),
    last_motion: S.last_motion || null,
    dial: bench.dialTwin(),
    gauge: bench.gaugeTwin(),
  };
}

// ---- routes
const routes = {
  'GET /api/machines': () => [{ id: 'shapeoko4xl', name: 'Shapeoko 4 XL', kind: 'router', controller: 'grbl-1.1f (mock)', travel: { x: 865, y: 456, z: 95 }, home: 'back-right-top', keep_out: [], keep_out_zones: [], home_checklist: ['Path clear', 'Hand near STOP'], connected: S.connected, homed: S.homed }],
  'GET /api/twin/state': twinState,
  // the machine model as the server reads it from models/shapeoko4xl.json
  'GET /api/machine/model': () => ({
    name: 'Shapeoko 4 XL', kind: 'router', controller: 'Grbl 1.1f (mock)', junction_deviation_mm: 0.02,
    axes: {
      X: { steps_per_mm: 40, max_rate_mm_min: 10000, accel_mm_s2: 500, travel_mm: 865, lost_motion_um: 129.2 },
      Y: { steps_per_mm: 40, max_rate_mm_min: 10000, accel_mm_s2: 500, travel_mm: 456, lost_motion_um: 3.33 },
      Z: { steps_per_mm: 200, max_rate_mm_min: 1000, accel_mm_s2: 270, travel_mm: 95, lost_motion_um: 0 },
    },
    source: 'mock: values from models/shapeoko4xl.json ($$ dump)',
    limits: { jog_feed_xy: 1000, jog_feed_z: 300, step_cap_mm: { X: 10, Y: 10, Z: 5 }, step_feed_max: 1000, plan_feed_xy: 2500, plan_feed_z: 600, max_dwell_s: 10, plan_ttl_s: 120 },
  }),
  'GET /api/positions': () => positions,
  'POST /api/positions/save': b => {
    const name = String(b.name || '').trim();
    need(S.homed, 'saving a position needs the machine homed');
    need(name, 'give the position a name');
    need(name.length <= 40, 'name too long (40 characters)');
    const mpos = b.mpos ? (Array.isArray(b.mpos) ? b.mpos : [b.mpos.x, b.mpos.y, b.mpos.z]).map(Number) : S.mpos;
    need(mpos && mpos.every(Number.isFinite), 'no position to save: connect first');
    positions = [...positions.filter(p => p.name !== name), { name, mpos: mpos.map(r3), saved: new Date().toISOString().slice(0, 16).replace('T', ' ') }];
    savePositions();
    note(`saved position "${name}"`);
    return positions[positions.length - 1];
  },
  'POST /api/positions/delete': b => {
    need(positions.some(p => p.name === b.name), `no position named ${b.name}`);
    positions = positions.filter(p => p.name !== b.name);
    savePositions();
    return { ok: true };
  },
  'POST /api/connect': () => {
    if (S.connected) return { ok: true };   // already connected: nothing to open (as the server)
    // A real Grbl reads 0,0,0 until homed; the mock starts mid-bed so homing is visible.
    Object.assign(S, { connected: true, state: 'Alarm', alarm: 'homing required', mpos: [-420, -210, -40], connectPos: [-420, -210, -40], homed: false, box: null, tripped: null, work_zero: { X: null, Y: null, Z: null } });
    note('connected (mock): Grbl 1.1h, alarm: homing required');
  },
  'POST /api/disconnect': () => { Object.assign(S, { connected: false, state: null, mpos: null, homed: false, box: null, run: null, hj: null, busy: null }); note('disconnected'); },
  'POST /api/unlock': () => { need(S.connected, 'not connected'); need(!S.run, 'busy'); S.state = 'Idle'; S.alarm = null; note('$X unlocked'); },
  'POST /api/home': () => {
    need(S.connected, 'not connected'); need(!S.tripped, 'stopped: Re-arm first'); need(!S.run, `busy: ${S.busy}`);
    const c = S.mpos;
    S.alarm = null;
    startRun('home', [[...c, 0], [c[0], c[1], 0, HOME_SEEK], [0, 0, 0, HOME_SEEK], [-1.5, -1.5, -1.5, 300]], {
      label: 'homing',
      onDone: () => { S.homed = true; S.box = homedBox([-1.5, -1.5, -1.5]); S.work_zero = { X: null, Y: null, Z: null }; note('homed'); },
    });
  },
  'POST /api/stop': () => {
    if (S.run && S.run.kind !== 'jog' && S.run.kind !== 'home') S.last_motion = { kind: S.run.kind, plan_id: S.run.plan_id, state: 'stopped', error: 'operator STOP', line: (S.run.seg ?? 0) + 1, of: S.run.profile.segs.length };
    S.run = null; S.hj = null; S.busy = null;
    if (S.job && S.job.running) S.job = { ...S.job, running: false, state: 'aborted' };
    if (S.connected) { S.tripped = 'operator STOP'; S.state = 'Alarm'; S.homed = false; S.box = null; }
    note('STOP: feed hold + reset; home again before cutting');
  },
  'POST /api/rearm': () => { need(S.connected, 'not connected'); need(S.tripped, 'nothing to re-arm'); S.tripped = null; S.state = 'Alarm'; S.alarm = 'homing required'; note('re-armed'); },
  'POST /api/jog': b => {
    free();
    const axis = String(b.axis).toUpperCase(), i = AX.indexOf(axis);
    need(i >= 0, `bad axis ${b.axis}`);
    const dist = Number(b.dist), feed = Number(b.feed);
    need(Math.abs(dist) <= (axis === 'Z' ? JOG_MAX_Z : JOG_MAX), `jog step ${Math.abs(dist)} mm is over the ${axis === 'Z' ? JOG_MAX_Z : JOG_MAX} mm cap`);
    need(feed > 0 && feed <= FEED_MAX, `feed ${feed} outside 0..${FEED_MAX}`);
    const tgt = S.mpos.slice(); tgt[i] += dist;
    const lim = limitsFor(i);
    need(tgt[i] >= lim[0] - 1e-6 && tgt[i] <= lim[1] + 1e-6, S.box ? `${axis} ${tgt[i].toFixed(2)} is outside the homed box ${lim[0].toFixed(1)}..${lim[1].toFixed(1)}` : `${axis} would go more than ${EXCURSION} mm from where you connected`);
    startRun('jog', [[...S.mpos, 0], [...tgt, feed]]);
  },
  'POST /api/move/step': b => {
    free();
    need(S.homed, 'steps over 10 mm need homing');
    const axis = String(b.axis).toUpperCase(), i = AX.indexOf(axis);
    const tgt = S.mpos.slice(); tgt[i] += Number(b.dist);
    const why = []; checkPoint(tgt, why, 'step');
    need(!why.length, why.join('; '));
    startRun('move', [[...S.mpos, 0], [...tgt, Math.min(FEED_MAX, Number(b.feed) || 600)]], { label: `step ${axis}` });
  },
  'POST /api/jog/hold': b => {
    need(S.connected && !S.tripped && S.state !== 'Alarm', S.state === 'Alarm' ? 'alarm: Unlock first' : 'not ready');
    need(!S.run, `busy: ${S.busy || S.state}`);
    const axis = String(b.axis).toUpperCase();
    const feed = Math.min(axis === 'Z' ? 300 : FEED_MAX, Number(b.feed));
    if (S.hj && S.hj.axis === axis && S.hj.dir === Math.sign(b.dir) && !S.hj.released) S.hj.last = now();
    else S.hj = { axis, dir: Math.sign(Number(b.dir)) || 1, feed, last: now(), v: 0 };
  },
  'POST /api/jog/release': () => { if (S.hj) S.hj.released = true; },
  'POST /api/move/plan': movePlan,
  'POST /api/move/run': b => {
    free();
    const p = S.plans.get(b.plan_id);
    need(p, 'unknown or expired plan: plan again');
    need(now() - p.made < PLAN_TTL_S, 'plan is stale: plan again');
    const d = Math.hypot(...p.path[0].slice(0, 3).map((v, i) => v - S.mpos[i]));
    need(d < 0.05, `machine moved ${d.toFixed(2)} mm since planning: plan again`);
    S.plans.delete(b.plan_id);
    startRun(p.kind === 'demo' ? 'demo' : 'move', p.path, { plan_id: b.plan_id, label: p.title || p.kind });
    note(`running ${p.kind} ${b.plan_id} (${p.path.length - 1} moves, ~${p.est_s}s)`);
    return { started: b.plan_id, est_s: p.est_s };
  },
  'GET /api/demos': () => DEMOS.map(d => ({ id: d.id, name: d.title, desc: d.desc, params: {} })),
  'POST /api/demo/plan': demoPlan,
  'POST /api/demo/run': b => routes['POST /api/move/run'](b),
  'POST /api/motion/hold': () => { need(S.run, 'nothing is moving'); S.state = 'Hold'; note('feed hold'); },
  'POST /api/motion/resume': () => { need(S.state === 'Hold', 'not held'); S.state = S.run ? (S.run.kind === 'jog' ? 'Jog' : 'Run') : 'Idle'; note('resumed'); },
  'POST /api/motion/abort': () => routes['POST /api/stop'](), // = STOP, running or not
  'POST /api/motion/feed': b => {
    need(S.run && S.run.kind !== 'jog', 'nothing running');
    if (b.pct != null) S.fo = Number(b.pct);
    else S.fo += Number(b.delta || 0);
    S.fo = Math.max(10, Math.min(100, Math.round(S.fo)));
    return { feed_req: S.fo };
  },
  'POST /api/workzero/set': b => {
    need(S.connected && S.mpos, 'not connected');
    need(!S.run, 'busy');
    const axes = String(b.axes || '').toUpperCase();
    need(/^[XYZ]+$/.test(axes), `bad axes ${b.axes}`);
    const at = b.mpos ? (Array.isArray(b.mpos) ? b.mpos : [b.mpos.x, b.mpos.y, b.mpos.z]) : S.mpos;
    const wz = { ...S.work_zero };
    for (const a of axes) wz[a] = r3(at[AX.indexOf(a)]);
    S.work_zero = wz;
    note(`work zero ${axes} set`);
    return { work_zero: { x: wz.X, y: wz.Y, z: wz.Z } };
  },
};

// ---- bench: camera, dial, gauge, suites, prompts, results, jobs (mock_bench.js)
const bench = installBench({ S, routes, note, need, free, startRun, now, r3, Refuse, homedBox });

// ---- fixtures (GET /api/fixtures): the same shape as fixtures.py; two made-up clamps either side
// of the work zero, labelled as a mock estimate with a stale camera fit when &mockclamps=1
routes['GET /api/fixtures'] = async () => {
  const z = S.work_zero, zeroSet = ['X', 'Y', 'Z'].every(a => z[a] != null);
  const js = await (await window.fetch('/api/status')).json().catch(() => ({}));
  const job = js && js.job && js.job.loaded ? js.job : null;
  const st = job && job.stock && zeroSet ? { lo: [z.X, z.Y, z.Z - job.stock.z], hi: [z.X + job.stock.x, z.Y + job.stock.y, z.Z], size: [job.stock.x, job.stock.y, job.stock.z], material: job.stock.material } : null;
  const by = Object.fromEntries(positions.map(p => [p.name, p.mpos]));
  const a = by['area corner 1'], b = by['area corner 2'];
  const area = a && b ? { lo: [Math.min(a[0], b[0]), Math.min(a[1], b[1])], hi: [Math.max(a[0], b[0]), Math.max(a[1], b[1])], z: z.Z ?? Math.min(a[2], b[2]) } : null;
  const clamps = mockClamps(), clampsOn = clamps.length > 0;
  const cal = { stale: true, age_s: 12917, reasons: ['camera moved since the fit (mock)'] };
  return {
    stock: st, stock_why: job ? (st ? null : 'set work zero') : 'no job loaded', work_zero: [z.X, z.Y, z.Z], area,
    area_why: area ? null : "save 'area corner 1' and 'area corner 2' to show it", job_outline: null,
    clamps: { status: clampsOn ? 'ok' : 'no-colour', message: clampsOn ? `${clamps.length} green blobs as clamps (mock)` : 'the camera frames are grey (camera.py asks ffmpeg for format=gray): green clamps need colour', clamps, plate_z: z.Z, height_mm: 20, calibration: cal },
    warnings: [],
  };
};

// ---- startup presets
if (q.get('mockstate') === 'homed' || q.get('mockjob')) {
  routes['POST /api/connect']();
  S.state = 'Idle'; S.alarm = null; S.homed = true; S.box = homedBox([-1.5, -1.5, -1.5]);
  S.mpos = [-300, -120, -30];
  S.work_zero = { X: -640, Y: -175, Z: -86 };
}
if (q.get('mockjob')) bench.loadJob('2026-12-17/badge');
if (q.get('mockjob') === 'run') setTimeout(() => bench.startJob('air'), 300);

// ---- fetch interceptor
const realFetch = window.fetch.bind(window);
window.fetch = async (input, init = {}) => {
  const url = new URL(typeof input === 'string' ? input : input.url, location.href);
  if (!url.pathname.startsWith('/api/')) return realFetch(input, init);
  const method = (init.method || 'GET').toUpperCase();
  const key = `${method} ${url.pathname}`;
  await new Promise(r => setTimeout(r, LAG));
  const reply = (code, obj) => new Response(JSON.stringify(obj), { status: code, headers: { 'Content-Type': 'application/json' } });
  const fn = routes[key];
  if (!fn) return reply(404, { error: `not found (mock): ${key}` });
  let body = {};
  try { body = init.body ? JSON.parse(init.body) : {}; } catch { return reply(400, { error: 'bad json' }); }
  try {
    const out = await fn(body, url.searchParams);
    if (out instanceof Response) return out;
    if (out !== undefined) return reply(200, out);
    return reply(200, { ok: true, ...twinState() });
  } catch (e) {
    if (e instanceof Refuse) return reply(409, { error: e.message });
    return reply(500, { error: String(e && e.message || e) });
  }
};

window.__twinMock = { S, routes, bench };
console.info('[twin] mock backend active');
