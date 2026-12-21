// Grbl-like motion timing for a polyline: per-segment trapezoids with junction-deviation
// cornering, a backward and a forward pass, stop at the start and the end. Ported from the
// design reference's planner and extended the way Grbl 1.1 plans: each segment's acceleration
// and top speed are limited per axis (limit_value_by_axis_maximum), and the junction speed uses
// the acceleration along the junction vector. The parameters come from the machine model
// (/api/machine/model: the controller's $$ settings), never from constants here; the defaults
// below only apply until the model has loaded.
//
// Used by the preview (play a plan, a sequence or a job at machine speed), the reversal test
// and the mock machine, so a preview and a mock run take the same time.

export const DEFAULT_LIMITS = Object.freeze({
  accel: [500, 500, 270], // mm/s^2 per axis
  rate: [10000, 10000, 1000], // mm/min per axis
  dev: 0.02, // junction deviation, mm
});
export const DEFAULT_FEED = 1000; // mm/min when a point carries no feed

const sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
const len = v => Math.hypot(v[0], v[1], v[2]);

/** Grbl's limit_value_by_axis_maximum: the largest value along u no axis exceeds. */
export function alongAxes(maxes, u) {
  let out = Infinity;
  for (let i = 0; i < 3; i++) if (Math.abs(u[i]) > 1e-12) out = Math.min(out, maxes[i] / Math.abs(u[i]));
  return out;
}

/** Limits from the /api/machine/model reply (axes keyed X/Y/Z), else the defaults. */
export function limitsFromModel(model) {
  const ax = model && model.axes;
  if (!ax || !ax.X || !ax.Y || !ax.Z) return DEFAULT_LIMITS;
  const pick = (k, d) => ['X', 'Y', 'Z'].map((a, i) => (Number(ax[a][k]) > 0 ? Number(ax[a][k]) : d[i]));
  return Object.freeze({
    accel: pick('accel_mm_s2', DEFAULT_LIMITS.accel),
    rate: pick('max_rate_mm_min', DEFAULT_LIMITS.rate),
    dev: Number(model.junction_deviation_mm) > 0 ? Number(model.junction_deviation_mm) : DEFAULT_LIMITS.dev,
  });
}

function junctionV2(u1, u2, vmax2, limits) {
  const cos = -(u1[0] * u2[0] + u1[1] * u2[1] + u1[2] * u2[2]);
  if (cos > 0.999999) return 0; // full reversal
  if (cos < -0.999999) return vmax2; // straight on
  const d = sub(u2, u1);
  const n = len(d) || 1;
  const acc = alongAxes(limits.accel, d.map(c => c / n));
  const sinHalf = Math.sqrt(0.5 * (1 - cos));
  return Math.min(vmax2, (acc * limits.dev * sinHalf) / (1 - sinHalf));
}

function shape(L, vi, vo, vn, a) {
  let vp = vn;
  let da = (vn * vn - vi * vi) / (2 * a);
  let dd = (vn * vn - vo * vo) / (2 * a);
  if (da + dd > L) {
    vp = Math.sqrt(Math.max(0, (2 * a * L + vi * vi + vo * vo) / 2));
    da = Math.max(0, (vp * vp - vi * vi) / (2 * a));
    dd = Math.max(0, (vp * vp - vo * vo) / (2 * a));
  }
  const dc = Math.max(0, L - da - dd);
  const ta = (vp - vi) / a, td = (vp - vo) / a, tc = vp > 0 ? dc / vp : 0;
  return { vi, vo, vp, da, dc, dd, ta, tc, td, T: ta + tc + td };
}

const ZERO_SHAPE = { T: 0, vi: 0, vo: 0, vp: 0, da: 0, dc: 0, dd: 0, ta: 0, tc: 0, td: 0 };

function rawSegments(pts, limits, feedScale) {
  const raw = [];
  for (let i = 1; i < pts.length; i++) {
    const d = sub(pts[i], pts[i - 1]);
    const L = len(d);
    const dwell = Number(pts[i][4]) || 0;
    if (L < 1e-6 && !dwell) continue;
    const u = L > 0 ? d.map(c => c / L) : [0, 0, 0];
    const f = Number(pts[i][3]) > 0 ? Number(pts[i][3]) : DEFAULT_FEED;
    const vcap = L > 0 ? alongAxes(limits.rate, u) : Infinity;
    const acc = L > 0 ? alongAxes(limits.accel, u) : limits.accel[0];
    raw.push({ a: pts[i - 1].slice(0, 3), b: pts[i].slice(0, 3), L, u, acc,
               vn: (Math.min(f, vcap) / 60) * feedScale, dwell, idx: i });
  }
  return raw;
}

/**
 * points: [[x,y,z,feed_mm_min?,dwell_s?], ...] (first point = start).
 * opts: {limits: {accel[3], rate[3], dev}, feedScale}
 * Returns {total, segs, sample(t) -> {p:[x,y,z], seg, idx, v}, length}.
 */
export function buildProfile(points, { limits = DEFAULT_LIMITS, feedScale = 1 } = {}) {
  const pts = (points || []).filter(p => p && p.length >= 3 && p.slice(0, 3).every(Number.isFinite));
  const raw = rawSegments(pts, limits, feedScale);
  const n = raw.length;
  const jv2 = raw.map((s, i) => {
    if (i === 0 || s.L === 0 || raw[i - 1].L === 0 || raw[i - 1].dwell) return 0;
    return junctionV2(raw[i - 1].u, s.u, Math.min(s.vn, raw[i - 1].vn) ** 2, limits);
  });
  const vin = new Array(n).fill(0), vout = new Array(n).fill(0);
  let next = 0;
  for (let i = n - 1; i >= 0; i--) { // backward pass
    const s = raw[i];
    vout[i] = s.dwell ? 0 : next;
    vin[i] = Math.min(Math.sqrt(jv2[i]), Math.sqrt(vout[i] ** 2 + 2 * s.acc * s.L), s.vn);
    next = vin[i];
  }
  let prev = 0;
  for (let i = 0; i < n; i++) { // forward pass
    const s = raw[i];
    vin[i] = Math.min(vin[i], prev);
    vout[i] = Math.min(vout[i], Math.sqrt(vin[i] ** 2 + 2 * s.acc * s.L), s.vn);
    prev = vout[i];
  }
  let t = 0;
  const segs = raw.map((s, i) => {
    const sh = s.L > 0 ? shape(s.L, vin[i], vout[i], s.vn, s.acc) : ZERO_SHAPE;
    const seg = { ...s, ...sh, t0: t, Tm: sh.T, T: sh.T + s.dwell };
    t += seg.T;
    return seg;
  });
  return makeSampler(segs, t, pts);
}

function makeSampler(segs, total, pts) {
  function distAt(s, tau) {
    if (tau <= 0) return 0;
    if (tau >= s.Tm) return s.L;
    if (tau < s.ta) return s.vi * tau + 0.5 * s.acc * tau * tau;
    if (tau < s.ta + s.tc) return s.da + s.vp * (tau - s.ta);
    const r = tau - s.ta - s.tc;
    return s.da + s.dc + s.vp * r - 0.5 * s.acc * r * r;
  }
  function speedAt(s, tau) {
    if (tau <= 0 || tau >= s.Tm) return 0;
    if (tau < s.ta) return s.vi + s.acc * tau;
    if (tau < s.ta + s.tc) return s.vp;
    return Math.max(0, s.vp - s.acc * (tau - s.ta - s.tc));
  }
  function segAt(tc) {
    let lo = 0, hi = segs.length - 1;
    while (lo < hi) { const m = (lo + hi + 1) >> 1; if (segs[m].t0 <= tc) lo = m; else hi = m - 1; }
    return lo;
  }
  function sample(tq) {
    if (!segs.length) return { p: pts.length ? pts[0].slice(0, 3) : [0, 0, 0], seg: 0, idx: 0, v: 0 };
    const tc = Math.max(0, Math.min(total, tq));
    const k0 = segAt(tc);
    const s = segs[k0];
    const tau = tc - s.t0;
    const k = s.L > 0 ? distAt(s, tau) / s.L : 1;
    return { p: [0, 1, 2].map(i => s.a[i] + (s.b[i] - s.a[i]) * k), seg: k0, idx: s.idx, v: speedAt(s, tau) * 60 };
  }
  /** time at which point index `idx` (1-based into the points) is reached */
  function timeOfPoint(idx) {
    const s = segs.find(x => x.idx >= idx);
    return s ? s.t0 + (s.idx === idx ? s.T : 0) : total;
  }
  const length = segs.reduce((a, s) => a + s.L, 0);
  return { total, segs, sample, timeOfPoint, points: pts, length };
}

export function fmtDuration(s) {
  if (!Number.isFinite(s)) return '—';
  if (s < 10) return s.toFixed(1) + ' s';
  if (s < 90) return Math.round(s) + ' s';
  const m = Math.floor(s / 60), r = Math.round(s % 60);
  return `${m}:${String(r).padStart(2, '0')} min`;
}

/** Clock text for the transport: 0:04.2 */
export function fmtClock(s) {
  if (!Number.isFinite(s)) return '—';
  const m = Math.floor(s / 60), r = s - m * 60;
  return `${m}:${r < 10 ? '0' : ''}${r.toFixed(1)}`;
}
