// Manufacture: the solved plan as a simulation track (player) with issue marks (gouge, keep-out,
// clamp, rapid below the top), the toolpath colours (by move kind / binding constraint /
// confidence), the Explain strip (runs of segments grouped by operation and binding, zoom and pan,
// hover detail, legend), Issues (human names; click jumps the player), Post, Compare and the setup
// sheet. The geometry is the intent engine's own moves (plan.jobs[].path, stock mm); nothing is
// recomputed here except the time profile (the twin's motion model) and the stock heightmap.
import { h, icon, fmt, fmtDur, fmtTime } from '../core/dom.js';
import { buildProfile } from '/twin/js/motion.js';
import { segmented, button } from '../ui/components.js';
import { playerView } from '../ui/player.js';
import { bindWord, bindVar } from './bindings.js';
import { TOOLS, FEATURE_KINDS, outline, stockFrame, originLabel, wcsIsDefault, hasPins } from './doc.js';
import { allowedRegions, pathIssues } from './stocksim.js';
import { taskBar } from './tasks.js';

const KIND_VAR = { cut: '--tp-feed', ramp: '--tp-ramp', lift: '--tp-lead', link: '--tp-link', air: '--tp-rapid' };
const KIND_WORD = { cut: 'cutting', ramp: 'ramping in', lift: 'lifting out', link: 'linking', air: 'rapid' };
const css = v => getComputedStyle(document.documentElement).getPropertyValue(v).trim() || '#888';
const OP_COLORS = ['#cfe0fb', '#d9f0dc', '#fbe5cf', '#eadcf7', '#f7d9de', '#d7eef3'];
const CLAMP_FOOT = [16, 30]; // toe clamp footprint, mm (X, Y), centred on its position
const CLAMP_TOP = 12; // clamp height above the stock top a holder must clear

export const toolDia = key => { const t = TOOLS.find(x => x.value === String(key)); return t ? t.dia : 6.35; };

/** names of features by id, across the document */
export function featureNames(doc) {
  const names = {};
  for (const s of doc.setups) for (const f of s.features) names[f.id] = f.name;
  return names;
}

/** {track, job, pts (stock mm), segs (explain), ops, marks, issues} for one tool job of the plan */
export function trackFromPlan(plan, doc, setup, limits, jobIndex = 0) {
  const job = plan && plan.jobs && plan.jobs[jobIndex];
  if (!job || !Array.isArray(job.path) || job.path.length < 2) return null;
  const pts = job.path.map(p => [p[0], p[1], p[2], p[3] || 600]);
  const profile = buildProfile(pts, { limits });
  const segs = job.segments || [];
  const names = featureNames(doc);
  const ops = [];
  let cur = null;
  for (let i = 1; i < pts.length; i++) {
    const fid = (segs[i] || segs[i - 1] || {}).feature;
    if (!cur || cur.fid !== fid) {
      if (cur) cur.t1 = profile.timeOfPoint(i - 1);
      cur = { fid, label: names[fid] || (fid ? String(fid) : 'link'), t0: profile.timeOfPoint(i - 1), t1: profile.total, i0: i, color: OP_COLORS[ops.length % OP_COLORS.length] };
      ops.push(cur);
    }
    cur.i1 = i;
  }
  const r = toolDia(job.tool) / 2;
  const issues = setup ? simIssues(pts, segs, setup, r).map(m => ({ ...m, t: profile.timeOfPoint(m.i), op: (ops.find(o => m.i >= o.i0 && m.i <= o.i1) || {}).label })) : [];
  const pauses = Object.keys(job.pauses || {}).map(k => ({ t: profile.timeOfPoint(+k), kind: 'warning', text: job.pauses[k] }));
  return { id: `sim-${plan.solve_id || plan.profile_fingerprint || ''}-${jobIndex}-${pts.length}`, title: `${job.name} · T${job.tool} · ${pts.length} moves`, profile, ops,
    marks: [...pauses, ...issues.map(m => ({ t: m.t, kind: m.kind, text: `${m.text}${m.op ? ` · ${m.op}` : ''}` }))], issues, kind: 'sim', job, pts, segs, toolR: r };
}

/** issue marks for a solved path against the setup (stock coordinates) */
export function simIssues(pts, segs, setup, r) {
  const fr = stockFrame(setup);
  const toStock = (x, y) => [x - fr.x0, y - fr.y0];
  const feats = setup.features.filter(f => !f.suppressed).map(f => {
    const polys = outline(f).map(pl => pl.map(p => toStock(p[0], p[1])));
    const closed = !['slot', 'engrave', 'vcarve'].includes(f.kind) && !(f.geometry && f.geometry.paths);
    const extra = f.kind === 'profile' || f.kind === 'chamfer' ? r + 0.5 : f.kind === 'vcarve' ? 3 : 0;
    return { name: f.name, polys, closed, extra, wholeStock: f.kind === 'face' };
  });
  const regions = allowedRegions(feats, r);
  const keepouts = (setup.keepouts || []).map((k, i) => ({ name: `keep-out ${i + 1}`, rect: [k.x0 - fr.x0, k.y0 - fr.y0, k.x1 - fr.x0, k.y1 - fr.y0] }));
  const clamps = (setup.fixtures || []).map((c, i) => { const [x, y] = toStock(c.x, c.y); return { name: `${c.kind || 'clamp'} ${i + 1}`, rect: [x - CLAMP_FOOT[0] / 2, y - CLAMP_FOOT[1] / 2, x + CLAMP_FOOT[0] / 2, y + CLAMP_FOOT[1] / 2], top: CLAMP_TOP }; });
  return pathIssues(pts, { r, regions, keepouts, clamps, clearance: (setup.heights || {}).clearance ?? 5, segs });
}

export function colourFn(track, mode) {
  if (!track) return () => '#888';
  const segs = track.segs;
  const cache = new Map();
  const col = v => { if (!cache.has(v)) cache.set(v, css(v)); return cache.get(v); };
  if (mode === 'binding') return i => col(bindVar((segs[i + 1] || {}).binding));
  if (mode === 'confidence') return i => { const c = (segs[i + 1] || {}).confidence; return c === 'measured' ? col('--ok') : c === 'estimated' ? col('--warn') : col('--err'); };
  return i => col(KIND_VAR[(segs[i + 1] || {}).kind] || '--tp-feed');
}

export function legendItems(mode) {
  if (mode === 'binding') return [['machine_rate', 'Machine rate'], ['deflection', 'Deflection'], ['chatter', 'Chatter'], ['power', 'Spindle power'], ['chip', 'Chip load'], ['ramp', 'Ramp cap'], ['pin', 'Your pin'], ['link', 'Link'], ['rapid', 'Rapid']].map(([b, l]) => [bindVar(b), l]);
  if (mode === 'confidence') return [['--ok', 'Measured'], ['--warn', 'Estimated'], ['--err', 'Default']];
  return [['--tp-feed', 'Cut'], ['--tp-ramp', 'Ramp'], ['--tp-lead', 'Lift / retrace'], ['--tp-link', 'Link'], ['--tp-rapid', 'Air / rapid']];
}

// ---------------------------------------------------------------- Explain strip
/** consecutive segments with the same feature, kind and binding, as one run */
export function explainRuns(track) {
  const runs = [];
  let cur = null;
  for (let i = 1; i < track.pts.length; i++) {
    const s = track.segs[i] || {};
    const key = `${s.feature}|${s.kind}|${s.binding}`;
    if (!cur || cur.key !== key) {
      cur = { key, i0: i, i1: i, feature: s.feature, kind: s.kind, binding: s.binding, t0: track.profile.timeOfPoint(i - 1), t1: 0, feedMin: Infinity, feedMax: -Infinity, marginMin: Infinity, driftMax: -Infinity, rests: new Set(), conf: s.confidence, suggest: s.suggest || [], ap: s.ap_mm, ae: s.ae, rpm: s.rpm, dial: s.dial };
      runs.push(cur);
    }
    cur.i1 = i;
    cur.t1 = track.profile.timeOfPoint(i);
    if (Number.isFinite(s.feed)) { cur.feedMin = Math.min(cur.feedMin, s.feed); cur.feedMax = Math.max(cur.feedMax, s.feed); }
    if (Number.isFinite(s.margin)) cur.marginMin = Math.min(cur.marginMin, s.margin);
    if (Number.isFinite(s.pred_drift_um)) cur.driftMax = Math.max(cur.driftMax, s.pred_drift_um);
    for (const k of s.rests_on || []) cur.rests.add(k);
  }
  return runs;
}

export function explainStrip(app, getTrack, names) {
  const cv = h('canvas', { 'aria-label': 'Explain: operations, the binding constraint per run of segments and the planned feed; wheel zooms, drag pans, click jumps the player' });
  const tip = h('div', { class: 'xtip', hidden: true });
  const info = h('div', { class: 'note xinfo' }, 'Hover a run: its feed, what bound it, the margin and the measurements it rests on. Wheel to zoom, drag to pan, click to jump the player there.');
  const mode = segmented([{ value: 'feed', label: 'Feed mm/min' }, { value: 'margin', label: 'Headroom ×' }, { value: 'drift', label: 'Wall drift µm' }], 'feed', () => draw(), { label: 'Second row shows' });
  const zoomOut = h('button', { class: 'ib sm', type: 'button', 'aria-label': 'Zoom out', 'data-tip': 'Zoom out (wheel)', onclick: () => zoomBy(0.5) }, icon('minus', 12));
  const zoomIn = h('button', { class: 'ib sm', type: 'button', 'aria-label': 'Zoom in', 'data-tip': 'Zoom in (wheel)', onclick: () => zoomBy(2) }, icon('plus', 12));
  const zoomAll = h('button', { class: 'ib sm', type: 'button', 'aria-label': 'Show all', 'data-tip': 'Show the whole program', onclick: () => { view = { a: 0, b: 1 }; draw(); } }, icon('fit', 12));
  const legend = h('div', { class: 'legend-row' }, legendItems('binding').map(([v, l]) => h('span', {}, h('i', { style: { background: `var(${v})` } }), l)));
  const wrap = h('div', { class: 'xwrap' }, cv, tip);
  const el = h('div', { class: 'explain2' }, h('div', { class: 'panebar' }, icon('explain', 14), h('b', {}, 'Explain'), mode, h('span', { class: 'xzoom' }, zoomOut, zoomIn, zoomAll), h('span', { class: 'grow' }), legend), wrap, info);
  let view = { a: 0, b: 1 }; // visible fraction of the program
  let runs = null, runsOf = null;
  const L = { op: [0, 18], bind: [20, 40], plot: [44, 0], axis: 16 };
  const val = (r, m) => (m === 'feed' ? [r.feedMin, r.feedMax] : m === 'margin' ? [r.marginMin, r.marginMin] : [r.driftMax, r.driftMax]);
  function getRuns() { const tr = getTrack(); if (!tr) return null; if (runsOf !== tr) { runsOf = tr; runs = explainRuns(tr); view = { a: 0, b: 1 }; } return runs; }
  const X = (t, T, w) => ((t / T - view.a) / (view.b - view.a)) * w;
  const T_at = (x, T, w) => (view.a + (x / w) * (view.b - view.a)) * T;
  function draw() {
    const tr = getTrack();
    const w = wrap.clientWidth, H = wrap.clientHeight, dpr = devicePixelRatio || 1;
    if (!w || !H) return;
    cv.width = Math.round(w * dpr); cv.height = Math.round(H * dpr);
    const g = cv.getContext('2d');
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.fillStyle = css('--bg-2'); g.fillRect(0, 0, w, H);
    if (!tr) { g.fillStyle = css('--text-3'); g.font = '12px system-ui'; g.fillText('Solve the setup to see why each part of the program runs at its feed.', 12, 22); return; }
    const rs = getRuns();
    const T = tr.profile.total, m = mode.get();
    const plotTop = L.plot[0], plotBot = H - L.axis - 2;
    // operations lane
    g.font = '10px system-ui'; g.textBaseline = 'middle';
    for (const o of tr.ops) {
      const x0 = X(o.t0, T, w), x1 = X(o.t1, T, w);
      if (x1 < 0 || x0 > w) continue;
      g.fillStyle = o.color; g.fillRect(x0, L.op[0] + 1, Math.max(1, x1 - x0 - 1), L.op[1] - 2);
      if (x1 - x0 > 34) { g.fillStyle = '#1f2328'; g.fillText(o.label, Math.max(2, x0) + 4, (L.op[0] + L.op[1]) / 2, Math.min(x1, w) - Math.max(0, x0) - 8); }
    }
    // binding lane + plot
    let vmax = 0;
    for (const r of rs) { const v = val(r, m)[1]; if (Number.isFinite(v)) vmax = Math.max(vmax, v); }
    vmax = vmax || 1;
    const Y = v => plotBot - (v / vmax) * (plotBot - plotTop - 4);
    const cache = new Map();
    const col = v => { if (!cache.has(v)) cache.set(v, css(v)); return cache.get(v); };
    g.strokeStyle = css('--line-2'); g.lineWidth = 1;
    for (let k = 0; k <= 4; k++) { const y = Y((vmax * k) / 4); g.beginPath(); g.moveTo(0, y + 0.5); g.lineTo(w, y + 0.5); g.stroke(); }
    // aggregate the runs into pixel columns: each column shows the binding that held longest in it
    // and the min-max envelope of the value, so a 5000-move pocket reads as a band, not a comb
    const cols = Array.from({ length: Math.ceil(w) }, () => ({ wt: new Map(), lo: Infinity, hi: -Infinity }));
    for (const r of rs) {
      const x0 = X(r.t0, T, w), x1 = X(r.t1, T, w);
      if (x1 < 0 || x0 > w) continue;
      const [lo, hi] = val(r, m);
      for (let c = Math.max(0, Math.floor(x0)); c <= Math.min(cols.length - 1, Math.floor(x1)); c++) {
        const k = cols[c], cover = Math.min(c + 1, x1) - Math.max(c, x0) || 0.01;
        k.wt.set(r.binding, (k.wt.get(r.binding) || 0) + cover);
        if (Number.isFinite(hi)) { k.hi = Math.max(k.hi, hi); k.lo = Math.min(k.lo, Number.isFinite(lo) ? lo : hi); }
      }
    }
    let runStart = 0, runCol = null;
    const flush = (c1) => { if (runCol == null) return; g.fillStyle = runCol; g.fillRect(runStart, L.bind[0], c1 - runStart, L.bind[1] - L.bind[0]); g.globalAlpha = 0.1; g.fillRect(runStart, plotTop, c1 - runStart, plotBot - plotTop); g.globalAlpha = 1; };
    cols.forEach((k, c) => {
      let best = null, bw = 0;
      for (const [b, v] of k.wt) if (v > bw) { bw = v; best = b; }
      const cc = best == null && !k.wt.size ? null : col(bindVar(best));
      if (cc !== runCol) { flush(c); runStart = c; runCol = cc; }
    });
    flush(cols.length);
    g.fillStyle = col('--accent'); g.globalAlpha = 0.85;
    cols.forEach((k, c) => { if (Number.isFinite(k.hi)) { const y1 = Y(k.hi), y0 = Y(k.lo); g.fillRect(c, y1 - 1, 1, Math.max(2, y0 - y1 + 2)); } });
    g.globalAlpha = 1;
    // axes and labels (on a backing so the band never hides them)
    g.textBaseline = 'alphabetic'; g.font = '10px system-ui';
    const unit = m === 'feed' ? 'mm/min' : m === 'margin' ? '× to the next limit' : 'µm wall drift';
    const lab = (txt, x, y) => { const tw = g.measureText(txt).width; g.fillStyle = 'rgba(255,255,255,.85)'; g.fillRect(x - 2, y - 10, tw + 4, 12); g.fillStyle = css('--text-2'); g.fillText(txt, x, y); };
    lab(`${m === 'feed' ? Math.round(vmax) : fmt(vmax, 1)} ${unit}`, 3, Y(vmax) + 11);
    lab(m === 'feed' ? `${Math.round(vmax / 2)}` : fmt(vmax / 2, 1), 3, Y(vmax / 2) + 4);
    const t0 = view.a * T, t1 = view.b * T;
    const step = niceStep((t1 - t0) / 8);
    g.fillStyle = css('--text-3');
    for (let t = Math.ceil(t0 / step) * step; t <= t1; t += step) { const x = X(t, T, w); g.fillRect(x, H - L.axis, 1, 3); g.fillText(fmtTime(t), x + 2, H - 3); }
    // playhead
    const x = X(app.player.t, T, w);
    g.fillStyle = css('--accent'); g.fillRect(x - 1, 0, 2, H - L.axis);
    // marks
    for (const mk of tr.marks || []) { const mx = X(mk.t, T, w); if (mx < 0 || mx > w) continue; g.fillStyle = mk.kind === 'error' ? '#cf222e' : '#e8890c'; g.beginPath(); g.moveTo(mx, L.bind[0]); g.lineTo(mx + 4, L.bind[0] - 6); g.lineTo(mx - 4, L.bind[0] - 6); g.fill(); }
  }
  function niceStep(s) { const p = 10 ** Math.floor(Math.log10(Math.max(s, 1e-3))); return [1, 2, 5, 10].map(k => k * p).find(k => k >= s) || 10 * p; }
  function runAt(x) {
    const tr = getTrack(), rs = getRuns();
    if (!tr || !rs) return null;
    const t = T_at(x, tr.profile.total, wrap.clientWidth);
    return { t, r: rs.find(r => t >= r.t0 && t <= r.t1) || null };
  }
  function describe(r) {
    const fname = (names() || {})[r.feature] || r.feature || 'linking';
    const feed = Number.isFinite(r.feedMin) ? (r.feedMin === r.feedMax ? `${Math.round(r.feedMin)} mm/min` : `${Math.round(r.feedMin)} to ${Math.round(r.feedMax)} mm/min`) : '-';
    return { fname, feed };
  }
  function zoomBy(k, atFrac = 0.5) {
    const span = Math.min(1, Math.max(0.002, (view.b - view.a) / k));
    const c = view.a + atFrac * (view.b - view.a);
    let a = c - atFrac * span;
    a = Math.max(0, Math.min(1 - span, a));
    view = { a, b: a + span };
    draw();
  }
  let drag = null;
  wrap.addEventListener('wheel', e => { e.preventDefault(); zoomBy(e.deltaY < 0 ? 1.4 : 1 / 1.4, e.offsetX / wrap.clientWidth); }, { passive: false });
  wrap.addEventListener('pointerdown', e => { drag = { x: e.clientX, a: view.a, b: view.b, moved: false }; wrap.setPointerCapture(e.pointerId); });
  wrap.addEventListener('pointerup', e => {
    if (drag && !drag.moved) { const r = runAt(e.offsetX); if (r) app.player.seek(r.t); }
    drag = null;
  });
  wrap.addEventListener('pointermove', e => {
    if (drag) {
      const dx = (e.clientX - drag.x) / wrap.clientWidth * (drag.b - drag.a);
      if (Math.abs(e.clientX - drag.x) > 3) drag.moved = true;
      if (drag.moved) { const span = drag.b - drag.a; const a = Math.max(0, Math.min(1 - span, drag.a - dx)); view = { a, b: a + span }; draw(); }
      return;
    }
    const hit = runAt(e.offsetX);
    if (!hit || !hit.r) { tip.hidden = true; return; }
    const r = hit.r, d = describe(r);
    tip.hidden = false;
    tip.style.left = `${Math.min(e.offsetX + 14, wrap.clientWidth - 370)}px`;
    tip.style.top = `${Math.min(e.offsetY + 10, wrap.clientHeight - 120)}px`;
    tip.replaceChildren(h('b', {}, `${d.fname} · ${KIND_WORD[r.kind] || r.kind || ''}`), h('br'),
      `Segments ${r.i0} to ${r.i1} · ${fmtTime(r.t0)} to ${fmtTime(r.t1)}`, h('br'),
      `Feed ${d.feed}, bound by ${bindWord(r.binding)}`, h('br'),
      Number.isFinite(r.marginMin) ? `Headroom ×${fmt(r.marginMin, 2)} to the next limit` : '', Number.isFinite(r.driftMax) ? ` · wall drift up to ${fmt(r.driftMax, 1)} µm` : '',
      r.ap != null ? h('div', {}, `ap ${r.ap} mm · ae ${Math.round((r.ae || 0) * 100)}%${r.dial ? ` · dial ${r.dial}` : ''}${r.rpm ? ` · ${r.rpm} rpm` : ''}`) : '',
      r.rests.size ? h('div', { class: 'note' }, `Rests on ${[...r.rests].join(', ')} (${r.conf || '?'})`) : '');
    info.replaceChildren(h('b', {}, `${d.fname}: `), `${KIND_WORD[r.kind] || r.kind} at ${d.feed}, bound by ${bindWord(r.binding)}.`, r.suggest.length ? h('span', { class: 'note warn' }, `  ${r.suggest[0]}`) : '');
  });
  wrap.addEventListener('pointerleave', () => { tip.hidden = true; });
  new ResizeObserver(() => draw()).observe(wrap);
  const off = app.player.onChange(() => { if (el.isConnected) draw(); else off(); });
  el.draw = draw;
  return el;
}

// ---------------------------------------------------------------- dock panes
export function emptyState(iconName, title, text, action = null) {
  return h('div', { class: 'estate' }, h('span', { class: 'ic' }, icon(iconName, 28)), h('div', { class: 'grow' }, h('b', {}, title), text), action);
}

export function simPane(app, onSolve) {
  return host => host.append(playerView(app.player, { empty: emptyState('simulate', 'Nothing to simulate yet', 'Solve the setup: the solver\'s own moves then play here at the twin\'s motion model, with stock removal and collision marks.',
    button('Solve all', { icon: 'solveall', kind: 'primary', onClick: onSolve, tip: 'Shift+S' })) }));
}

/** Issues: human names; a row with a time jumps the player there, a row with a feature selects it */
export function issuesPane(app, { names, track, onFeature }) {
  return host => {
    const sv = app.getState().solve;
    const p = sv && sv.plan;
    const N = names();
    const nm = id => N[id] || id;
    const rows = [];
    if (sv && sv.error) rows.push({ k: 'error', where: 'Solve refused', what: sv.error });
    const tr = track();
    const tOf = fid => { const o = tr && tr.ops.find(x => x.fid === fid); return o ? o.t0 : null; };
    const fidOf = text => Object.keys(N).find(id => String(text).includes(id) || String(text).startsWith(`${N[id]}:`) || String(text).startsWith(`${N[id]} `));
    for (const g of groupIssues((tr && tr.issues) || [])) rows.push({ k: g.kind, where: g.op || '', what: g.n > 1 ? `${g.text} (${g.n} places; this is the first, the strip marks every one)` : g.text, t: g.t });
    if (p) {
      for (const e of p.errors || []) { const fid = fidOf(e); rows.push({ k: 'error', where: fid ? nm(fid) : 'Plan', what: humanize(e, N), fid, t: fid ? tOf(fid) : null }); }
      for (const w of p.warnings || []) { const fid = fidOf(w); rows.push({ k: 'warning', where: fid ? nm(fid) : 'Plan', what: humanize(w, N), fid, t: fid ? tOf(fid) : null }); }
      for (const [fid, f] of Object.entries(p.features || {})) {
        if (!f.feasible) rows.push({ k: 'error', where: nm(fid), what: `No feasible plan${(f.reasons || []).length ? `: ${f.reasons.join(' · ')}` : ''}`, fid });
        for (const s of f.suggest || []) rows.push({ k: 'info', where: nm(fid), what: s, fid, t: tOf(fid) });
      }
      if (p.next_test) rows.push({ k: 'info', where: 'Next test', what: `${p.next_test.param} carries ${Math.round((p.next_test.share_of_variance || 0) * 100)}% of the predicted-error variance: ${String(p.next_test.test).replace(/^learn:/, 'Learn ▸ ')}` });
    }
    for (const sk of (sv && sv.skipped) || []) rows.push({ k: 'warning', where: sk.name || nm(sk.id), what: `Not planned: ${sk.why}`, fid: sk.id });
    if (!rows.length) {
      host.append(p ? emptyState('check', 'No issues', 'The path stays inside its features, clear of keep-outs and clamps, and every feature is feasible.') : emptyState('issues', 'Nothing checked yet', 'Solve, then this lists collisions, gouges, keep-out breaches and what would tighten each prediction.'));
      return;
    }
    host.append(h('div', { class: 'scroll', style: { height: '100%', overflow: 'auto' } },
      h('table', { class: 'kvt issues' }, h('tr', {}, h('th', {}, ''), h('th', {}, 'When'), h('th', {}, 'Where'), h('th', {}, 'What')),
        rows.map(r => h('tr', { class: r.t != null || r.fid ? 'go' : '', 'data-tip': r.t != null ? 'Jump the player here' : r.fid ? 'Select this feature' : null,
          onclick: () => { if (r.t != null) { app.player.seek(r.t); app.layout.showTab('sim'); if (r.fid) onFeature(r.fid, true); } else if (r.fid) onFeature(r.fid); } },
        h('td', {}, icon(r.k === 'error' ? 'error' : r.k === 'warning' ? 'warning' : 'info', 14)), h('td', { class: 'when' }, r.t != null ? fmtTime(r.t) : ''), h('td', {}, r.where), h('td', {}, r.what))))));
  };
}
/** one row per kind of mark per operation (a zig-zag pocket enters a keep-out hundreds of times) */
export function groupIssues(issues) {
  const out = new Map();
  for (const m of issues) {
    const key = `${m.op}|${m.type}|${String(m.text).replace(/ at Z [-0-9.]+/, '')}`;
    const g = out.get(key);
    if (g) g.n++; else out.set(key, { ...m, text: String(m.text).replace(/ at Z [-0-9.]+/, ''), n: 1 });
  }
  return [...out.values()];
}
const humanize = (text, N) => String(text).replace(/\b(f[a-z0-9]{6,})\b/g, m => N[m] || m);

/** Post (emit) pane: progress, what was written, the DFM verdicts, Send to Control. */
export function postPane(app, getEmit, actions) {
  return host => {
    const em = getEmit();
    const sv = app.getState().solve;
    const why = actions.why();
    const head = h('div', { class: 'row' }, button('Post (write job files)', { icon: 'nc', kind: 'primary', disabled: why, onClick: actions.post }), button('Setup sheet', { icon: 'sheet', disabled: sv && sv.plan ? '' : 'Solve first', onClick: actions.sheet }),
      h('span', { class: 'note' }, why || 'Writes jobs/<today>/<job name>/ from the solved plan (no re-solve). G-code is never made in the browser.'));
    const body = em && em.running ? taskBar(em.progress, { label: 'Posting', onCancel: actions.cancel })
      : em && em.error ? h('div', { class: 'note bad' }, em.error)
        : em && em.jobs ? h('table', { class: 'kvt', style: { marginTop: '8px' } }, h('tr', {}, h('th', {}, 'Job'), h('th', {}, 'Tool'), h('th', {}, 'Dials'), h('th', {}, 'Folder'), h('th', {}, 'DFM'), h('th', {}, '')),
          em.jobs.map(j => h('tr', {}, h('td', {}, j.name), h('td', {}, `T${(j.tool && (j.tool.key || j.tool.id || j.tool)) || ''}`), h('td', {}, Array.isArray(j.dials) ? j.dials.join(' → ') : String(j.dials ?? '')), h('td', { class: 'mono' }, j.dir),
            h('td', {}, (j.dfm_text || '').split('\n')[0] || (j.dfm_ok ? 'OK' : '')), h('td', {}, button('Send to Control', { icon: 'send', onClick: () => actions.send(j) })))))
          : emptyState('nc', 'Not posted yet', sv && sv.plan ? 'Post writes one job per tool from this solve, then Send to Control loads it with the air-cut gate.' : 'Solve first; Post then writes the job files from that same plan.');
    host.append(h('div', { class: 'scroll', style: { height: '100%', overflow: 'auto', padding: '8px' } }, head, h('div', { style: { marginTop: '8px' }, 'data-task': em && em.running ? 'post' : null }, body)));
  };
}

/** Compare: this solve against the previous one of the same setup, per feature */
export function comparePane(prev, cur, setup) {
  const pf = (prev && prev.features) || {}, cf = (cur && cur.features) || {};
  const row = (f) => {
    const a = pf[f.id], b = cf[f.id];
    const ca = (a && a.chosen) || {}, cb = (b && b.chosen) || {};
    const cmp = (x, y) => (x == null || y == null ? '' : y < x - 1e-9 ? 'better' : y > x + 1e-9 ? 'worse' : '');
    return h('tr', {}, h('td', {}, f.name),
      h('td', {}, a ? `T${ca.tool} d${ca.dial} ap ${ca.ap_mm} ae ${Math.round((ca.ae_frac || 0) * 100)}%` : '-'), h('td', {}, b ? `T${cb.tool} d${cb.dial} ap ${cb.ap_mm} ae ${Math.round((cb.ae_frac || 0) * 100)}%` : '-'),
      h('td', { class: 'n' }, ca.time_s ? fmtDur(ca.time_s) : '-'), h('td', { class: `n ${cmp(ca.time_s, cb.time_s)}` }, cb.time_s ? fmtDur(cb.time_s) : '-'),
      h('td', { class: 'n' }, a ? `${fmt(a.predicted_error_mm * 1000, 1)} µm` : '-'), h('td', { class: `n ${cmp(a && a.predicted_error_mm, b && b.predicted_error_mm)}` }, b ? `${fmt(b.predicted_error_mm * 1000, 1)} µm` : '-'));
  };
  const tot = p => Object.values((p && p.features) || {}).reduce((s, f) => s + ((f.chosen && f.chosen.time_s) || 0), 0);
  return h('div', { class: 'sheetdoc' }, h('h2', {}, `Compare solves: ${setup.name}`),
    h('p', { class: 'lead' }, `Previous ${fmtDur(tot(prev))} → this solve ${fmtDur(tot(cur))}. Green is better, red is worse.`),
    h('table', { class: 'kvt cmp' }, h('tr', {}, ['Feature', 'Previous choice', 'This choice', 'Prev. time', 'Time', 'Prev. error', 'Error'].map(x => h('th', {}, x))), setup.features.map(row)));
}

export function setupSheet(app, plan, doc, setup) {
  const rows = [];
  for (const f of setup.features) {
    const s = plan.features[f.id];
    const c = (s && s.chosen) || {};
    rows.push(h('tr', {}, h('td', {}, f.name, hasPins(f) ? ' (locked)' : ''), h('td', {}, FEATURE_KINDS[f.kind].label), h('td', { class: 'n' }, `±${f.intent.tolerance_mm}`), h('td', {}, s ? (s.feasible ? `T${c.tool} d${c.dial} ap${c.ap_mm}` : 'NOT FEASIBLE') : f.suppressed ? 'suppressed' : 'not planned'),
      h('td', { class: 'n' }, s && s.feasible ? `${fmt(s.predicted_error_mm * 1000, 1)} µm` : ''), h('td', {}, s && s.feasible ? bindWord(s.binding).split(' (')[0] : ''), h('td', { class: 'n' }, c.time_s ? fmtDur(c.time_s) : '')));
  }
  const fr = stockFrame(setup);
  const echoed = plan.job_spec && plan.job_spec.wcs;
  return h('div', { class: 'sheetdoc' },
    h('h1', {}, `Setup sheet: ${doc.name} · ${setup.name}`),
    h('div', {}, `${new Date().toISOString().slice(0, 10)} · machine ${plan.machine} · profile ${plan.profile_fingerprint}`),
    h('h2', {}, 'Stock and zero'),
    h('div', {}, `${fmt(fr.x, 1)} × ${fmt(fr.y, 1)} × ${fmt(fr.z, 1)} mm ${setup.stock.material}${setup.stock.mode === 'model' && !setup.stock.blank ? ` (from the model, +${setup.stock.sides} sides, +${setup.stock.top} top)` : ''}.`),
    h('div', {}, `Work zero (${setup.post.wcs || 'G54'}): ${originLabel(setup.wcs)}.${!echoed && !wcsIsDefault(setup) ? ' OtterCNC writes the program from the stock top front-left corner: zero the machine there.' : ''}`),
    h('div', {}, `Clearance ${setup.heights.clearance} mm, retract ${setup.heights.retract} mm above the stock top.`),
    h('h2', {}, 'Tools'), h('div', {}, (plan.jobs || []).map(j => `T${j.tool} (${toolLabel(j.tool)}; dials ${Array.isArray(j.dials) ? j.dials.join(' → ') : j.dials}, ${j.moves} moves)`).join(' · ')),
    h('h2', {}, 'Features'), h('table', { class: 'kvt' }, h('tr', {}, ['Feature', 'Kind', 'Tol mm', 'Choice', 'Pred. error', 'Binding', 'Time'].map(x => h('th', {}, x))), rows),
    h('h2', {}, 'Fixtures'), h('div', {}, (setup.fixtures || []).map((c, i) => `${c.kind} ${i + 1} at X ${c.x} Y ${c.y}`).join(' · ') || 'none listed'),
    h('h2', {}, 'Checks before the real cut'), h('ul', {}, h('li', {}, 'Air cut at this zero (Control ▸ Run)'), h('li', {}, 'Clamps outside the toolpath (the simulation marks any it hits)'), h('li', {}, 'Router dial as listed; M0 stops at each dial change')),
    plan.next_test ? h('div', { class: 'note' }, `Most uncertain: ${plan.next_test.param} (${plan.next_test.test}).`) : null);
}
const toolLabel = k => (TOOLS.find(t => t.value === String(k)) || { label: `T${k}` }).label.replace(/^T\d+ · /, '');
