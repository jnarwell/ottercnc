// The Cut tab: the job pane from the previous twin (job list, preview picture, DFM, work zero,
// machine-box check, lost-motion compensation, air cut, real cut behind the confirm box, feed
// override down only, Hold / Resume / Abort, M0 continue, progress), plus in 3D: the job's path
// from /api/job/path (air or real), the stock from job.json at work zero and the job's tool,
// a timed preview of the path (play the ghost along it), and the progress drawn on the path
// while it runs.
import { h } from './dom.js';
import { jobPane } from './pane_job.js';
import { buildProfile } from './motion.js';

export function createCutTab(ctx, host, paneHost) {
  const jobEl = paneHost.make('job', 'Job');
  const pathBar = h('div', { class: 'switch', role: 'group', 'aria-label': 'Path shown' });
  const pathNote = h('small', { class: 'hint' });
  const pathEl = h('section', { class: 'pane-sec' }, h('div', { class: 'pane-head' }, h('h3', {}, 'Path in the twin')), pathBar, pathNote);
  host.append(pathEl, jobEl);
  const pane = jobPane(ctx, paneHost.ws);

  let mode = localStorage.getItem('twin.cutPath') || 'air';
  let path = null; // /api/job/path reply
  let key = '', loading = false, track = null, upTo = 0;

  function renderBar() {
    pathBar.innerHTML = [['air', 'Air cut path'], ['real', 'Real cut path']].map(([k, l]) => `<button data-path="${k}" aria-pressed="${mode === k}">${l}</button>`).join('');
    for (const b of pathBar.querySelectorAll('[data-path]')) b.onclick = () => { mode = b.dataset.path; localStorage.setItem('twin.cutPath', mode); key = ''; refresh(); renderBar(); };
  }
  async function refresh() {
    const j = ctx.getState().jobStatus || {};
    const z = (ctx.getState().twin || {}).work_zero;
    const k = JSON.stringify([j.loaded && j.id, z, j.air_mm, mode]);
    if (k === key || loading) return;
    key = k;
    if (!j.loaded) { path = null; track = null; pathNote.textContent = 'Load a job to see its path.'; sync(); return; }
    loading = true;
    const r = await ctx.get(`/api/job/path?mode=${mode}`);
    loading = false;
    if (!r.ok) { path = null; track = null; pathNote.textContent = r.error; sync(); return; }
    path = r.data;
    const pts = path.path.map((p, i) => [...p, path.feeds ? path.feeds[i] : 600]);
    const profile = buildProfile(pts, { limits: ctx.limits() });
    track = { id: `job-${path.id}-${mode}-${k.length}`, title: `${String(path.id).split('/').pop()} · ${mode === 'air' ? `air, ${path.air_mm} mm gap` : 'real'}`, profile, phases: [{ label: `${path.n_lines} lines`, t: 0 }], kind: 'job' };
    pathNote.textContent = `${path.n_lines} moves${path.decimated_every > 1 ? ` (drawn every ${path.decimated_every})` : ''} · server estimate ${path.est_s} s · planner ${profile.total.toFixed(0)} s. Press play to watch it.`;
    sync();
  }
  function sync() {
    if (ctx.getState().mode !== 'cut') return;
    if (track && ctx.transport.track !== track && !ctx.transport.live) ctx.transport.load(track);
    if (!track && ctx.transport.track && ctx.transport.track.kind === 'job') ctx.transport.clear();
    ctx.scene.invalidate();
  }
  let stockKey = '';
  function stockAndTool(force = false) {
    const j = ctx.getState().jobStatus || {};
    const z = (ctx.getState().twin || {}).work_zero;
    const k = JSON.stringify([j.loaded && j.stock, j.loaded && j.tool, z]);
    if (k === stockKey && !force) return;
    stockKey = k;
    ctx.scene.setStock(j.loaded ? j.stock : null, z);
    ctx.scene.setTool(j.loaded ? j.tool : null);
  }

  /** The 3D drawing for the overlay: the job path with progress. */
  function drawing() {
    if (!path || ctx.getState().mode !== 'cut') return null;
    const tw = ctx.getState().twin || {};
    const m = tw.motion;
    let at = null;
    if (m && m.kind === 'job' && m.at_src != null && path.line_index_map) {
      const map = path.line_index_map;
      let lo = 0, hi = map.length - 1;
      while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (map[mid] <= m.at_src) lo = mid; else hi = mid - 1; }
      upTo = lo + 1;
      at = tw.mpos;
    } else if (ctx.transport.track === track && track) {
      const s = ctx.transport.sample();
      upTo = s ? s.idx : 0;
      at = s ? s.p : null;
    } else upTo = 0;
    const zCut = tw.work_zero && tw.work_zero[2] != null ? tw.work_zero[2] + (mode === 'air' ? (path.air_mm || 0) : 0) : null;
    return { pts: path.path, upTo, at, zCut };
  }

  renderBar();
  return {
    enter() { key = ''; refresh(); stockAndTool(true); sync(); },
    leave() { ctx.scene.setStock(null, null); stockKey = ''; },
    drawing,
    update(s, ch) {
      pane.update(s, ch);
      if (ch.includes('jobStatus') || ch.includes('twin')) { if (s.mode === 'cut') { refresh(); stockAndTool(); } }
    },
    get track() { return track; },
  };
}
