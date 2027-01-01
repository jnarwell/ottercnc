// Long server work as tasks (solve, optimize, post, Learn runs): POST {..., async: true} answers
// {task}; GET <poll>/<id> answers {state, progress 0-1, stage, eta_s, elapsed_s, msg, result|error};
// POST <poll>/<id>/cancel stops it. A server that predates tasks answers the result directly,
// which is treated as a task that finished at once. taskBar() is the one progress display:
// a determinate bar, the stage, elapsed and ETA, and Cancel. Nothing here moves the machine.
import { h } from '../core/dom.js';
import { button } from '../ui/components.js';

const POLL_MS = 400;
const LOST_MS = 20000;   // no answer for this long: the app is gone. Less is a network change or a busy moment
const DONE = ['done', 'ok', 'finished', 'succeeded'];
const FAILED = ['error', 'failed', 'cancelled', 'canceled'];

export const fmtSecs = s => { if (s == null || !Number.isFinite(+s)) return '-'; const r = Math.round(+s); return r < 60 ? `${r} s` : `${Math.floor(r / 60)} min ${String(r % 60).padStart(2, '0')} s`; };

/**
 * Start a task and follow it. onUpdate(t) gets {state, progress, stage, eta_s, elapsed_s, msg}.
 * Resolves to {ok, data, error, cancelled}. ctl.cancel() asks the server to stop.
 */
export function runTask(app, path, body, { poll = '/api/intent/tasks', onUpdate = () => {}, lostMs = LOST_MS } = {}) {
  const t0 = performance.now();
  const ctl = { id: null, cancelled: false, state: 'starting', cancel: null };
  const elapsed = () => (performance.now() - t0) / 1000;
  ctl.cancel = async () => {
    ctl.cancelled = true;
    if (ctl.id) await app.post(`${poll}/${ctl.id}/cancel`, {});
  };
  ctl.promise = (async () => {
    onUpdate({ state: 'starting', progress: 0, stage: 'starting', elapsed_s: 0, eta_s: null });
    const r = await app.post(path, { ...body, async: true });
    if (ctl.cancelled && r.ok && !(r.data && r.data.task)) return { ok: false, cancelled: true, error: 'cancelled' };
    if (!r.ok) return { ok: false, error: r.error, status: r.status };
    if (!r.data || !r.data.task) { onUpdate({ state: 'done', progress: 1, stage: 'done', elapsed_s: elapsed() }); return { ok: true, data: r.data, sync: true }; }
    ctl.id = typeof r.data.task === 'object' ? r.data.task.id : r.data.task;
    // Cancel pressed while the start request was still in flight: stop it now that it has an id
    if (ctl.cancelled) await app.post(`${poll}/${ctl.id}/cancel`, {});
    let heard = performance.now();
    for (;;) {
      await new Promise(res => setTimeout(res, POLL_MS));
      const q = await app.get(`${poll}/${ctl.id}`);
      if (!q.ok) {
        if (q.status === 404 && ctl.cancelled) return { ok: false, cancelled: true, error: 'cancelled' };
        if (!q.status && performance.now() - heard < lostMs) continue;   // the task goes on in the app: ask again
        return { ok: false, error: q.error || 'lost the task', status: q.status };
      }
      heard = performance.now();
      const t = q.data || {};
      const state = String(t.state || 'running').toLowerCase();
      ctl.state = state;
      onUpdate({ state, progress: t.progress, stage: t.stage || t.msg || '', msg: t.msg || '', eta_s: t.eta_s, elapsed_s: t.elapsed_s ?? elapsed() });
      if (DONE.includes(state)) return { ok: true, data: t.result, task: t };
      if (FAILED.includes(state)) return { ok: false, cancelled: state.startsWith('cancel') || ctl.cancelled, error: t.error || t.msg || state, task: t };
    }
  })();
  return ctl;
}

/** Determinate progress row: bar, stage, elapsed · ETA, Cancel. t: the last update (or null). */
export function taskBar(t, { label = 'Working', onCancel = null, compact = false } = {}) {
  const p = t && Number.isFinite(+t.progress) ? Math.max(0, Math.min(1, +t.progress)) : 0;
  const eta = t && t.eta_s != null && Number.isFinite(+t.eta_s) ? `about ${fmtSecs(+t.eta_s)} left` : p > 0.02 && t && t.elapsed_s ? `about ${fmtSecs((t.elapsed_s / p) * (1 - p))} left` : 'estimating time left';
  return h('div', { class: `taskbar${compact ? ' compact' : ''}`, role: 'progressbar', 'aria-label': label, 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-valuenow': String(Math.round(p * 100)) },
    h('div', { class: 'tb-head' }, h('b', {}, label), h('span', { class: 'tb-pct mono' }, `${Math.round(p * 100)}%`), h('span', { class: 'grow' }),
      onCancel ? button('Cancel', { icon: 'close', kind: 'ghost', onClick: onCancel, tip: 'Stop this task' }) : null),
    h('div', { class: 'tb-track' }, h('i', { style: { width: `${(p * 100).toFixed(1)}%` } })),
    h('div', { class: 'tb-foot note' }, h('span', { class: 'tb-stage' }, (t && t.stage) || 'starting'), h('span', { class: 'grow' }),
      h('span', { class: 'mono' }, `${fmtSecs(t ? t.elapsed_s : 0)} elapsed · ${eta}`)));
}

/** A request to a route that may not exist on this server yet. Unlike app.get/app.post, a 404
 *  here does not mark the whole backend family unavailable. Resolves {ok, status, data, error}. */
export async function soft(method, path, body) {
  try {
    const r = await fetch(path, { method, cache: 'no-store', headers: body !== undefined ? { 'Content-Type': 'application/json' } : undefined, body: body !== undefined ? JSON.stringify(body) : undefined });
    let data = null;
    try { data = await r.json(); } catch { data = null; }
    return { ok: r.ok, status: r.status, data, error: r.ok ? null : (data && (data.error || data.detail)) || `${r.status} ${r.statusText || ''}`.trim() };
  } catch { return { ok: false, status: 0, data: null, error: 'OtterCNC is not answering' }; }
}
