// JSON API client. With ?mock=1 the mock (../mock.js) answers /api/* in the page; the code
// here is the same either way. Every call resolves to {ok, status, data, error} and never
// throws, so callers can show refusals inline.

const BASE = ''; // paths carry /api themselves

async function call(method, path, body) {
  const t0 = performance.now();
  try {
    const r = await fetch(BASE + path, {
      method,
      cache: 'no-store',
      headers: body !== undefined ? { 'Content-Type': 'application/json' } : undefined,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
    let data = null;
    try { data = await r.json(); } catch { data = null; }
    const error = r.ok ? null : (data && (data.error || data.detail)) || `${r.status} ${r.statusText || 'error'}`;
    return { ok: r.ok, status: r.status, data, error, ms: performance.now() - t0 };
  } catch (e) {
    return { ok: false, status: 0, data: null, error: 'server unreachable', ms: performance.now() - t0 };
  }
}

export const get = path => call('GET', path);
export const post = (path, body = {}) => call('POST', path, body);

// ---- normalizers: tolerate list-vs-object and array-vs-{x,y,z} shapes
export function xyz(v) {
  if (v == null) return null;
  if (Array.isArray(v)) return v.length >= 3 && v.slice(0, 3).every(n => n != null) ? v.slice(0, 3).map(Number) : null;
  if (typeof v === 'object') {
    const g = k => v[k] ?? v[k.toUpperCase()];
    const a = [g('x'), g('y'), g('z')];
    return a.every(n => n != null && Number.isFinite(+n)) ? a.map(Number) : null;
  }
  return null;
}

export function listOf(data, key) {
  if (Array.isArray(data)) return data;
  if (data && Array.isArray(data[key])) return data[key];
  if (data && typeof data === 'object' && key in (data || {}) && data[key] && typeof data[key] === 'object') {
    return Object.entries(data[key]).map(([name, v]) => ({ name, ...(typeof v === 'object' && !Array.isArray(v) ? v : { mpos: v }) }));
  }
  return [];
}

export function normPositions(data) {
  let rows = listOf(data, 'positions');
  if (!rows.length && data && typeof data === 'object' && !Array.isArray(data) && !('positions' in data)) {
    rows = Object.entries(data).map(([name, v]) => ({ name, mpos: v }));
  }
  return rows.map(r => ({ name: String(r.name ?? r.id ?? '?'), mpos: xyz(r.mpos ?? r.pos ?? r), saved: r.saved ?? r.t ?? null, note: r.note, setup: r.setup }))
             .filter(r => r.mpos);
}

export function normDemos(data) {
  return listOf(data, 'demos').map(d => ({
    id: String(d.id ?? d.name),
    title: d.title ?? d.name ?? d.id,
    desc: d.desc ?? d.description ?? '',
    est_s: d.est_s ?? null,
    params: d.params ?? null,
  }));
}

export const DEFAULT_MACHINE = {
  id: 'shapeoko-4-xl', name: 'Shapeoko 4 XL', kind: 'shapeoko4xl',
  travel: { X: 865, Y: 456, Z: 95 }, home: 'back-right-top', front_keep_out: 0, // keep-out zones are per machine, none by default
};

function keepOutFrac(m, t) {
  const k = Array.isArray(m.keep_out) ? m.keep_out.find(z => String(z.axis).toLowerCase() === 'y') : null;
  const ty = +(t.Y ?? t.y);
  if (!k || !ty) return null;
  return Math.abs((+k.to) - (+k.from)) / ty;
}

/** 1-based index of the line executing now: motion.at (from MPos) when the server has it, else lines sent. */
export const motionAt = m => (m ? (m.at || m.line || 0) : 0);

export function normMachines(data) {
  const rows = listOf(data, 'machines');
  return rows.map(m => {
    const t = m.travel || m.travel_mm || {};
    return {
      ...DEFAULT_MACHINE,
      ...m,
      id: String(m.id ?? m.name ?? DEFAULT_MACHINE.id),
      name: m.name ?? m.title ?? m.id ?? DEFAULT_MACHINE.name,
      travel: { X: +(t.X ?? t.x ?? DEFAULT_MACHINE.travel.X), Y: +(t.Y ?? t.y ?? DEFAULT_MACHINE.travel.Y), Z: +(t.Z ?? t.z ?? DEFAULT_MACHINE.travel.Z) },
      front_keep_out: m.front_keep_out ?? keepOutFrac(m, t) ?? DEFAULT_MACHINE.front_keep_out,
    };
  });
}

/** box from the server: {X:[lo,hi],Y:[..],Z:[..]} or {lo:[..],hi:[..]} -> {lo:[3],hi:[3]} */
export function normBox(b) {
  if (!b) return null;
  if (b.lo && b.hi) return { lo: xyz(b.lo), hi: xyz(b.hi) };
  const ax = k => b[k] ?? b[k.toLowerCase()];
  if (ax('X') && ax('Y') && ax('Z')) return { lo: ['X', 'Y', 'Z'].map(k => +ax(k)[0]), hi: ['X', 'Y', 'Z'].map(k => +ax(k)[1]) };
  return null;
}

export function normWorkZero(w) {
  if (!w) return null;
  if (Array.isArray(w)) return w.length >= 3 ? w.slice(0, 3).map(v => (v == null ? null : +v)) : null;
  const g = k => w[k] ?? w[k.toLowerCase()];
  return ['X', 'Y', 'Z'].map(k => (g(k) == null ? null : +g(k)));
}

/** twin state -> a consistent shape for the page */
export function normTwin(s) {
  if (!s) return null;
  const mpos = xyz(s.mpos);
  const work_zero = normWorkZero(s.work_zero);
  let wpos = xyz(s.wpos);
  if (!wpos && mpos && work_zero) wpos = mpos.map((v, i) => (work_zero[i] == null ? null : v - work_zero[i]));
  const connected = s.connected ?? (s.state != null);
  return {
    t: s.t ?? null,
    state: s.state ?? null,
    connected: !!connected,
    mpos,
    // the simulator's real carriage position, for drawing only (twin.py _sim_physical); null on a real machine
    sim_physical: xyz(s.sim_physical),
    wpos,
    work_zero,
    homed: !!s.homed,
    box: normBox(s.box),
    feed_override: s.feed_override ?? s.feed_ovr ?? 100,
    feed_override_max: s.feed_override_max ?? 100,
    limits: s.limits || null, // the server's motion caps right now (speed limits, homed or not)
    busy: s.busy || null,
    motion: s.motion || null,
    last_motion: s.last_motion || null,
    tripped: s.tripped || null,
    zero_kept: !!s.zero_kept,   // a last work zero is on disk: Restore can put it back
    alarm: s.alarm || null,
    status_age_s: s.status_age_s ?? null,
    dial: s.dial || null,
    gauge: s.gauge || null,
    job: s.job || null,
    jog_room: s.jog_room || null, // mm left per axis [towards -, towards +] to the server's limits
    hold_jog: s.hold_jog || null, // the hold-jog in progress (feed now, at a limit)
  };
}

/** plan reply -> {plan_id, path, est_s, ok, why[], bbox} */
export function normPlan(d, fallbackWhy) {
  if (!d) return { plan_id: null, path: [], est_s: null, ok: false, why: [fallbackWhy || 'no reply'], clamp_warnings: [] };
  const why = Array.isArray(d.why) ? d.why.map(String) : d.why ? [String(d.why)] : [];
  if (d.error && !why.length) why.push(String(d.error));
  return {
    plan_id: d.plan_id ?? d.id ?? null,
    path: Array.isArray(d.path) ? d.path.filter(p => Array.isArray(p) && p.length >= 3) : [],
    est_s: d.est_s ?? null,
    ok: d.ok !== false && !d.error && !!(d.plan_id ?? d.id),
    why,
    bbox: d.bbox ?? null,
    title: d.title ?? null,
    clamp_warnings: Array.isArray(d.clamp_warnings) ? d.clamp_warnings.filter(w => w && typeof w.text === 'string') : [],
  };
}
