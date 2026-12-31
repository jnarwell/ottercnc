// Control ▸ Run: server plans (go-to, demos) and the loaded job, with the gate chain
// Simulated ✓ → Air cut ✓ → Real cut. The browser never builds G-code: plans run only by the id
// the server issued, after the preview was watched to its end; the job's real cut needs the
// server's checks (homed, DFM, machine box, air cut for this zero) plus the operator's tick
// "router ON at speed, plate clamped" and a hold-to-confirm. The server checks again.
import { h, icon, fmt, fmtDur } from '../core/dom.js';
import { normPlan } from '../core/api.js';
import { buildProfile } from '/twin/js/motion.js';
import { segmented, chips, stepper, checkbox, button, setDisabled } from '../ui/components.js';
import { holdToConfirm, toast, modal } from '../ui/overlay.js';
import { plainError } from '../core/humane.js';
import { readProgress, programLine, programWindow } from './progress.js';

const GENERIC_HOME_CHECKLIST = ['Path clear', 'Hand near STOP'];
async function homeChecklist(machine) {
  try {
    if (machine) { // the active machine's own list, as edited in Control > Details > Keep-out
      const r = await fetch(`/api/studio/machines/${encodeURIComponent(machine)}/rules`);
      const d = r.ok ? await r.json() : null;
      if (d && Array.isArray(d.home_checklist) && d.home_checklist.length) return d.home_checklist;
    }
    const r = await fetch('/api/machines');
    const ms = r.ok ? await r.json() : [];
    const l = Array.isArray(ms) && ms[0] && ms[0].home_checklist;
    return Array.isArray(l) && l.length ? l : GENERIC_HOME_CHECKLIST;
  } catch (e) { return GENERIC_HOME_CHECKLIST; }
}

/** "job sim-2026-12-20/name (air)" -> "the air cut of name": never an internal id */
// "job sim-2026-12-21/job-12-21/Setup1-251 (air)" -> "the air cut of Setup1-251 is running": the program's own
// name, not the folder path (beginner m21/m22)
export const busyWords = b => {
  const m = String(b).match(/^job\s+(\S+?)(?:\s+\((\w+)[^)]*\))?$/);
  return m ? `${m[2] ? `the ${m[2]} cut of ` : 'the program '}${m[1].split('/').pop()} is running` : `busy: ${b}`;
};
const AT_START_MM = 0.05;
// one set of feed override presets wherever a run is controlled (Control and a job's Cut step): a
// preset this run does not allow stays in its place, greyed with the reason (UX inventory G39: the
// Job tab showed 3 chips and Control 6 for the same run)
export const FEED_PRESETS = [50, 75, 100, 125, 150, 200];

export function createRun(app) {
  let seq = 0;
  let jobs = [], jobsErr = null;
  let routerTick = false, comp = null, gov = false, airMm = 10, pathMode = 'air';
  let jobTrack = null, jobPath = null, jobKey = '';

  // ================================================================ plans
  async function requestPlan({ path, body, title, source, unwrap = null }) {
    const r = await app.post(path, body);
    const p = normPlan(r.ok && unwrap ? unwrap(r.data) : r.data, r.error);
    if (!r.ok && !p.why.length) p.why.push(r.error || 'refused');
    const plan = Object.freeze({ ...p, title, source, id: `${source}-${++seq}`, made: performance.now(), ttl_s: (r.data && r.data.ttl_s) || 120 });
    app.set({ plan });
    if (plan.path.length >= 2) {
      const profile = buildProfile(plan.path, { limits: app.limits() });
      app.player.load({ id: plan.id, title: `${plan.title} · preview`, profile, kind: 'plan', ops: [{ label: plan.title, t0: 0, t1: profile.total, color: '#cdd9f0' }] });
      // a go-to is a straight move: its path is drawn in the twin at once and the hold is the
      // confirm (C15); a longer server plan (a demo) still plays through first
      if (!quickPlan(plan)) { app.player.play(); app.layout.showTab('preview'); }
    } else if (!plan.ok) app.refuse(title, plan.why.join(' · '));
    return plan;
  }
  /** moves the operator confirms by looking at the drawn path, not by watching it play */
  const quickPlan = plan => !!plan && plan.source === 'goto';
  function clearPlan() {
    if (app.getState().plan) app.set({ plan: null });
    if (app.player.track && app.player.track.kind === 'plan') app.player.clear();
    // the job's own preview comes back into the player (a plan never blocks the job's Simulated gate)
    if (jobTrack && !app.player.track) app.player.load(jobTrack);
  }
  function planBlocker(plan = app.getState().plan) {
    const tw = app.getState().twin;
    if (!plan) return 'Preview first';
    if (!plan.ok || !plan.plan_id) return plan.why[0] || 'OtterCNC refused this plan';
    if (plan.running) return 'Running';
    if (!tw || !tw.connected) return 'Not connected';
    if (tw.tripped) return 'Stopped: Re-arm first';
    if (tw.busy || (tw.motion && tw.motion.kind !== 'jog')) return 'Machine is busy';
    if ((performance.now() - plan.made) / 1000 > plan.ttl_s - 5) return 'Plan expired: preview again';
    const s = plan.path[0];
    if (tw.mpos && s) {
      const d = Math.hypot(s[0] - tw.mpos[0], s[1] - tw.mpos[1], s[2] - tw.mpos[2]);
      if (d > AT_START_MM) return `Machine moved ${d.toFixed(2)} mm since planning: preview again`;
    }
    if (!quickPlan(plan) && !app.player.watched(plan.id)) return 'Play the preview through to its end first (Simulated gate)';
    return '';
  }
  async function runPlan() {
    const plan = app.getState().plan;
    const why = planBlocker(plan);
    if (why) { app.refuse(`run ${plan ? plan.title : ''}`, why); return; }
    const r = await app.act('/api/move/run', { plan_id: plan.plan_id }, { what: `run ${plan.title}` });
    if (r.ok) app.set({ plan: { ...plan, running: true, startedAt: performance.now() } });
  }
  function endPlanIfDone(tw) {
    const plan = app.getState().plan;
    if (plan && plan.running && !(tw.motion && tw.motion.plan_id === plan.plan_id) && performance.now() - plan.startedAt > 800) {
      const lm = tw.last_motion;
      if (lm && lm.plan_id === plan.plan_id && lm.state !== 'done') toast(`${plan.title} ${lm.state}${lm.error ? `: ${lm.error}` : ''}`, 'warn');
      clearPlan();
    }
  }

  // ================================================================ jobs
  async function loadJobs() {
    const r = await app.get('/api/jobs');
    jobs = r.ok && Array.isArray(r.data) ? r.data : [];
    jobsErr = r.ok ? null : r.error;
  }
  let pathErr = '';   // why the loaded job has no path to show (the server's words), or ''
  async function refreshJobPath(force = false) {
    const s = app.getState(), j = s.jobStatus || {}, z = (s.twin || {}).work_zero;
    // the path shown follows the run: a real cut always shows the real path, an air cut the air one
    const m = (s.twin || {}).motion;
    if (m && m.kind === 'job' && (m.mode === 'real' || m.mode === 'air') && m.mode !== pathMode) pathMode = m.mode;
    const k = JSON.stringify([j.loaded && j.id, z, j.air_mm, pathMode, j.epoch && j.epoch.n]);
    if (k === jobKey && !force) return;
    jobKey = k;
    const dropTrack = () => { if (app.player.track && app.player.track.kind === 'job') app.player.clear(); jobPath = null; jobTrack = null; };
    if (!j.loaded) { dropTrack(); return; } // Unload clears the old path from the player too
    pathErr = '';
    if (!(Array.isArray(z) && z.every(v => v != null))) { dropTrack(); return; } // no path until a zero is set (no 409 noise)
    const r = await app.get(`/api/job/path?mode=${pathMode}`);
    if (!r.ok) { pathErr = r.error; dropTrack(); return; }
    pathErr = '';
    jobPath = r.data;
    const pts = jobPath.path.map((p, i) => [...p, jobPath.feeds ? jobPath.feeds[i] : 600]);
    const profile = buildProfile(pts, { limits: app.limits() });
    jobTrack = { id: `job-${k}`, title: `${String(jobPath.id).split('/').pop()} · ${pathMode === 'air' ? `air path, ${jobPath.air_mm} mm gap` : 'real path'}`, profile, kind: 'job',
      ops: [{ label: `${jobPath.n_lines} lines`, t0: 0, t1: profile.total, color: '#cdd9f0' }] };
    if (!app.getState().plan && !(app.player.track && app.player.track.kind === 'plan')) app.player.load(jobTrack);
  }
  // Simulated = the server's record (this job, zero, air gap, since the last STOP / home / zero change);
  // the player reports it once the job's path has been played through (never by seeking to the end)
  // a stop that kept position (or a home and the same zero) carries the gates its run had passed (jobrun carry)
  const simulated = () => { const j = app.getState().jobStatus || {}; return !!(j.previewed || (j.carried || {}).previewed); };
  const airDone = j => !!(j.air_done || (j.carried || {}).air_done);
  let reporting = '';
  function reportPreview() {
    const j = app.getState().jobStatus || {};
    if (!jobTrack || j.previewed || !app.player.watched(jobTrack.id) || reporting === jobTrack.id) return;
    reporting = jobTrack.id;
    const T = jobTrack.profile.total;
    app.post('/api/job/previewed', { played_s: T, total_s: T }).then(r => {
      if (!r.ok) { reporting = ''; app.refuse('preview record', r.error); } else app.kick();
    });
  }
  app.player.onChange(reportPreview);
  /** "played N%" under the Simulated gates, patched while the preview plays */
  function covSpan(trackId) { const el = h('span', { class: 'cov', 'data-track': trackId || '' }); paintCov(el); return el; }
  function paintCov(el) {
    const tr = app.player.track;
    const pct = tr && tr.id === el.dataset.track ? Math.round(app.player.covered() * 100) : app.player.watched(el.dataset.track) ? 100 : 0;
    el.textContent = pct ? ` · ${pct}%` : '';
  }
  function patchCoverage() { document.querySelectorAll('#inspector .cov').forEach(paintCov); }

  /** {why for real cut, why for air cut, checks[]} from /api/status job (the server's own checks) */
  function jobGates() {
    const s = app.getState(), j = s.jobStatus || {}, b = s.bench || {};
    const c = j.check || null;
    const useComp = !!(j.comp && j.comp.available) && (comp ?? !!(j.comp.job_wants ?? j.comp.job_default));
    const real = c && (useComp ? c.real_comp : c.real), air = c && c.air;
    const run = !!j.running;
    const free = !!b.connected && !b.busy && !b.tripped;
    // which gate blocks each run is the server's decision (tools/flowrules.py cut_gates, in /api/status
    // job.gates), so the page and an assistant's studio_next_step read the same answer; the page words it
    const sg = j.gates || null;
    const airWhy = sg ? gateWords(sg.air, 'air') : 'waiting for the machine status';
    const realWhy = sg ? gateWords(sg[useComp ? 'real_comp' : 'real'], 'real') : 'waiting for the machine status';
    return { j, b, c, real, air, run, free, airWhy, realWhy, useComp };
  }
  function gateWords(g, mode) {
    if (!g) return '';
    switch (g.code) {
      case 'not_connected': return 'not connected';
      case 'not_calibrated': return 'not calibrated';
      case 'tripped': return 'stopped: re-arm and home';
      case 'busy': return busyWords(g.detail);
      case 'running': return 'running';
      case 'unhomed': return 'needs homing';
      case 'air_check': return `air path: ${plainError(g.detail || 'needs work zero')}`;
      case 'not_previewed': return 'play the path preview through to its end first';
      case 'unchecked_program': return 'air cut only';
      case 'real_check': return `real check: ${plainError(g.detail || 'set work zero')}`;
      case 'no_air_cut': return 'air cut first (this job, this zero)';
      case 'router_tick': return routerTick ? '' : 'tick: router ON at speed, stock clamped';
      default: return `${mode} cut: ${g.code}`;
    }
  }

  async function airCut() {
    const g = jobGates();
    if (g.airWhy) { app.refuse('air cut', g.airWhy); return; }
    const r0 = await app.act('/api/job/air', { mm: airMm }, { what: 'air offset' });
    if (!r0.ok) return;
    const r = await app.act('/api/job/run', { mode: 'air', comp: g.useComp, require_gates: true }, { what: 'air cut', okMsg: `Air cut running, ${airMm} mm above the plate` });
    if (r.ok) showPath('air');
  }
  async function realCut() {
    const g = jobGates();
    if (g.realWhy) { app.refuse('real cut', g.realWhy); return; }
    const r = await app.act('/api/job/run', { mode: 'real', confirm: routerTick === true, comp: g.useComp, gov, gov_db: null, require_gates: true }, { what: 'real cut', okMsg: `Real cut running${gov ? ' · governor ON' : ''}` });
    if (r.ok) { gov = false; routerTick = false; showPath('real'); }
  }
  function showPath(mode) { if (pathMode !== mode) { pathMode = mode; jobKey = ''; refreshJobPath(true); } }

  // ================================================================ UI
  function gateChain(steps) {
    return h('div', { class: 'gates', role: 'list', 'aria-label': 'Gate chain' }, steps.map(([label, state, sub], i) => h('div', { class: `gate ${state}`, role: 'listitem' },
      h('span', { class: 'gi' }, state === 'done' ? icon('check', 12) : String(i + 1)), h('div', {}, h('b', {}, label), sub ? h('small', {}, sub) : null))));
  }

  function planCard(plan) {
    const why = planBlocker(plan);
    const run = holdToConfirm('Hold to run on machine', runPlan, { icon: 'play' });
    run.disabled = !!why;
    if (why) run.dataset.why = why;
    return h('div', { class: `card ${plan.ok ? '' : 'bad'}` },
      h('div', { class: 'row between' }, h('b', {}, plan.title), h('button', { class: 'ib sm', type: 'button', 'aria-label': 'Discard plan', 'data-tip': 'Discard this plan', onclick: () => clearPlan() }, icon('close', 14))),
      plan.ok ? h('div', { class: 'note' }, `${plan.path.length - 1} ${plan.path.length === 2 ? 'move' : 'moves'} · about ${fmtDur(plan.est_s)}`) : h('div', { class: 'note bad' }, plainError(plan.why.join(' · '))),
      (plan.clamp_warnings || []).map(w => h('div', { class: 'note warn' }, `⚠ ${w.text}. Check the clamps before Run.`)),
      quickPlan(plan) ? (plan.ok ? h('div', { class: 'note' }, 'The path is drawn in the twin (blue). Check it is clear, then hold to run.') : null)
        : gateChain([['Path', app.player.watched(plan.id) ? 'done' : 'open', h('span', {}, 'preview played through', covSpan(plan.id))], ['Run', why ? 'locked' : 'open', why || 'ready']]),
      h('div', { class: 'row' }, button(quickPlan(plan) ? 'Play it' : 'Replay', { icon: 'simulate', onClick: () => { app.player.seek(0); app.player.play(); app.layout.showTab('preview'); }, disabled: plan.ok ? '' : 'refused' })),
      h('div', { class: 'gap8' }), run, why ? h('div', { class: 'note' }, plainError(why)) : null);
  }

  /** imported G-code: after its air cut a person says it is right, and only then may it cut */
  const checkedB = j => button('I checked this program', { icon: 'check', disabled: airDone(j) ? '' : 'Run its air cut and watch it first',
    onClick: () => app.act('/api/job/checked', { by: localStorage.getItem('studio.operator') || '' }, { what: 'mark the program checked' }) });

  /** opts.job: shown in a job's Cut step, reduced to what a person running the cut needs: the gate
   *  chain, the one hold button that comes next, and a check only when it fails. The path in the twin
   *  follows the next run (air until the air cut is done, then real), the air gap stays the job's,
   *  and a switch this run cannot use is left out (UX inventory G35). Every gate is the same as in
   *  Control: the buttons hidden here are the ones whose turn has not come or has passed. */
  function jobCard(opts = {}) {
    const g = jobGates(), j = g.j;
    if (!j.loaded) {
      return h('div', { class: 'card' }, h('div', { class: 'note' }, jobsErr ? 'Jobs unavailable' : 'No program loaded'));
    }
    const name = String(j.id).split('/').pop();
    if (opts.job && !g.run) { const want = airDone(j) ? 'real' : 'air'; if (pathMode !== want) showPath(want); }
    const runMode = g.run && (g.j.progress || {}).mode;
    const lockWhy = runMode ? `a ${runMode} cut is running: the twin shows its path` : '';
    const pathSw = segmented([{ value: 'air', label: 'Air path', disabled: runMode === 'real' ? lockWhy : '' }, { value: 'real', label: 'Real path', disabled: runMode === 'air' ? lockWhy : '' }], pathMode, v => { pathMode = v; jobKey = ''; refreshJobPath(true); }, { full: true, label: 'Path shown in the twin' });
    const airF = stepper({ value: j.air_mm ?? airMm, step: 1, min: 2, max: 50, unit: 'mm', digits: 0, label: 'Air gap', onChange: v => { airMm = v; app.act('/api/job/air', { mm: v }, { what: 'air offset', quiet: true }); } });
    const tick = checkbox('Router on, stock clamped', routerTick, v => { routerTick = v; app.workspace('control').refresh(); }, { disabled: g.run ? 'running' : '' });
    const cp = j.comp || {};
    const compBox = cp.available ? checkbox(`Lost-motion compensation (X ${fmt((cp.mm || {}).X || 0)} · Y ${fmt((cp.mm || {}).Y || 0)} mm)`, g.useComp,
      v => { comp = v; app.workspace('control').refresh(); }, { disabled: g.run ? 'running' : '' })
      : checkbox('Lost-motion compensation', false, () => {}, { disabled: plainError(cp.off_reason || cp.error || 'no lost-motion calibration yet') });
    const au = (g.b.audio || {});
    const govBox = checkbox('Listen, and slow the feed if it chatters (this run only)', gov, v => { gov = v; }, { disabled: !au.available ? 'no audio in this app' : g.run ? 'running' : '', tip: 'Lowers the feed override in 10% steps while the chatter metric is over the threshold; never stops or moves the machine.' });
    const airB = holdToConfirm('Hold for air cut', airCut, { kind: 'go', icon: 'air' });
    airB.dataset.tip = `${airMm} mm above the stock`;
    airB.disabled = !!g.airWhy; if (g.airWhy) airB.dataset.why = g.airWhy;
    const realB = holdToConfirm('Hold to start the REAL CUT', realCut, { icon: 'cut' });
    realB.disabled = !!g.realWhy; if (g.realWhy) realB.dataset.why = g.realWhy;
    const ln = (ok, txt) => (opts.job && ok ? null : h('div', { class: `note ${ok ? 'ok' : 'bad'}` }, `${ok ? '✓' : '✕'} ${txt}`));
    // the job's next hold: the air cut until it is done at this zero, then the router tick and the real cut
    // while a run is going its Hold and Abort are the controls; the next hold waits for it to end
    const going = opts.job && (j.running || ['running', 'paused'].includes((j.progress || {}).state));
    const showAir = !opts.job || (!airDone(j) && !going), showReal = !opts.job || (airDone(j) && !going);
    const gates = gateChain([['Path', simulated() ? 'done' : 'open', simulated() ? 'path played through' : h('span', {}, 'play it through', covSpan(jobTrack && jobTrack.id))],
      ['Air cut', airDone(j) ? 'done' : g.airWhy ? 'locked' : 'open', airDone(j) ? 'done for this zero' : `Z +${airMm} mm`],
      ['Real cut', g.realWhy ? 'locked' : 'open', g.realWhy || 'ready: hold to start']]);
    const travel = !g.c ? [h('div', { class: 'note' }, 'Needs work zero')] : [
      [g.real && g.real.ok, `Real path inside the machine's travel${g.useComp ? ' (with compensation)' : ''}${g.real && g.real.ok ? '' : `: ${plainError((g.real && g.real.error) || 'unknown')}`}`],
      [g.air && g.air.ok, `Air path inside the machine's travel${g.air && g.air.ok ? '' : `: ${plainError((g.air && g.air.error) || 'unknown')}`}`]];
    const dfmLine = [!!j.dfm_ok, j.dfm_ok ? 'Program checked' : 'Program not checked by a person: air cut only'];
    const holds = [showAir ? h('div', { class: 'gap8' }) : null, showAir ? airB : null, showReal ? h('div', { class: 'gap8' }) : null, showReal && j.imported && !j.dfm_ok ? checkedB(j) : null, showReal ? tick : null, showReal ? realB : null,
      !airDone(j) && !j.running && j.epoch && /STOP|re-arm|homing|un-homed|connect/.test(j.epoch.why || '') ? h('div', { class: 'note warn', 'data-tip': 'An air cut counts until a STOP, re-arm, re-home or work zero change' }, `Air cut needed again: ${j.epoch.why}`) : null];
    const calNote = !j.not_calibrated ? null : h('div', {}, h('div', { class: 'note warn' }, 'Measure this machine once before it runs a program. The travel check is the quickest test.'),
      h('div', { class: 'row', style: { margin: '6px 0' } }, button('Go to Machines', { icon: 'machine', onClick: () => app.setTab('machines') })));
    const note = ([ok, txt]) => h('div', { class: `note ${ok ? 'ok' : 'bad'}` }, `${ok ? '✓' : '✕'} ${txt}`);
    if (opts.job) {
      // in a job's Cut step the job is the page's own subject: no name card, no segment count (the title says it)
      return h('div', { class: 'card nextcard' }, gates, calNote,
        h('div', { class: 'checks' }, !g.c ? travel : [...travel, dfmLine].map(x => ln(x[0], x[1]))),
        !cp.available ? null : compBox, !au.available ? null : govBox, ...holds);
    }
    // Control: what a person running the file needs at a glance (the name, where the program is, the
    // gates, a check that fails, the next hold); the path shown, the air gap, the checks that pass and
    // the options are one click away under More. The badge already says a file is air cut only.
    const failing = g.c ? travel.filter(x => !x[0]) : travel;
    // built only while open: a closed panel holds no controls (the census reads none as hidden ones)
    const moreBody = () => [h('div', { class: 'pg' }, h('div', { class: 'l' }, 'Path shown'), h('div', { class: 'v' }, pathSw), h('div', { class: 'l' }, 'Air gap'), h('div', { class: 'v' }, airF)),
      h('div', { class: 'checks' }, g.c ? [...travel.filter(x => x[0]), dfmLine].map(note) : null), compBox, govBox];
    const sum = h('summary', {}, 'More');
    const more = h('details', { class: 'gmore', open: moreOpen || null }, sum, ...(moreOpen ? moreBody() : []));
    more.addEventListener('toggle', () => { moreOpen = more.open; more.replaceChildren(sum, ...(more.open ? moreBody() : [])); });
    return h('div', { class: 'card' },
      h('div', { class: 'row between' }, h('div', { class: 'row' }, icon('job', 16), h('b', { class: 'ell' }, name), j.not_calibrated ? h('span', { class: 'badge warn', 'data-tip': 'It can be saved and loaded, but not run, until one measuring test has been run on this machine and accepted' }, 'not calibrated') : null, h('span', { class: `badge ${j.dfm_ok ? 'ok' : 'warn'}`, 'data-tip': j.dfm_ok ? 'Planned or checked: it may real-cut' : 'Not planned by Studio: air cut only until a person checks it' }, j.dfm_ok ? 'checked' : 'air cut only')),
        h('button', { class: 'ib sm', type: 'button', 'aria-label': 'Unload job', 'data-tip': 'Unload this job', onclick: () => app.act('/api/job/unload', {}, { what: 'unload job' }) }, icon('close', 14))),
      h('div', { class: 'note' }, `${j.segments ?? '?'} moves${j.pauses ? ` · ${j.pauses} pause${j.pauses > 1 ? 's' : ''}` : ''}${g.real && g.real.est_s ? ` · ~${fmtDur(g.real.est_s)}` : ''}${j.tool ? ` · tool ${j.tool.name || j.tool.id || ''}` : ''}`),
      programView(j), gates, calNote,
      failing.length ? h('div', { class: 'checks' }, g.c ? failing.map(note) : failing) : null,
      ...holds, more);
  }

  // ---------------------------------------------------------------- the program at the line it is on:
  // a few lines either side of it (GET /api/job/lines), patched in place while a run goes; the whole
  // file is one click away (GET /api/job/nc)
  let moreOpen = false;
  const prog = { el: null, key: '', data: null, job: '' };
  function programView(j) {
    const list = h('div', { class: 'glines mono', 'aria-label': 'Program lines around the current one' });
    const all = button('Whole program', { kind: 'ghost', icon: 'nc', tip: 'Every line of the loaded file, at the line it is on', onClick: () => wholeProgram(j.id) });
    prog.el = list; prog.job = j.id;
    paintProgram(true);
    return h('div', { class: 'gprog' }, list, h('div', { class: 'row gprogbar' }, all));
  }
  function progLine() { const s = app.getState(); return programLine((s.jobStatus || {}).progress, (s.twin || {}).motion); }
  function paintProgram(force = false) {
    if (!prog.el || !prog.el.isConnected && !force) return;
    const line = progLine(), w = programWindow(line);
    const key = `${prog.job}|${w.at}`;
    if (key !== prog.key) {
      prog.key = key;
      app.get(`/api/job/lines?at=${w.at}&n=${w.n}`).then(r => { if (prog.key === key) { prog.data = r.ok ? r.data : null; drawProgram(); } });
    }
    drawProgram();
  }
  function drawProgram() {
    if (!prog.el) return;
    const line = progLine(), d = prog.data;
    if (!d || !d.lines) { if (!prog.el.childElementCount) prog.el.append(h('div', { class: 'gl muted' }, 'Reading the program…')); return; }
    prog.el.replaceChildren(...d.lines.map(x => h('div', { class: `gl${x.line === line ? ' on' : ''}`, 'aria-current': x.line === line ? 'step' : null },
      h('span', { class: 'ln' }, String(x.line)), h('span', { class: 'tx' }, x.text || ' '))));
  }
  async function wholeProgram(id) {
    const r = await fetch(`/api/job/nc?id=${encodeURIComponent(id)}`, { cache: 'no-store' });
    if (!r.ok) { toast(`The program could not be read (${r.status})`, 'bad'); return; }
    const lines = (await r.text()).replace(/\r?\n$/, '').split(/\r?\n/);
    const at = progLine();
    const box = h('div', { class: 'glines mono gall' }, lines.map((t, i) => h('div', { class: `gl${i + 1 === at ? ' on' : ''}` }, h('span', { class: 'ln' }, String(i + 1)), h('span', { class: 'tx' }, t || ' '))));
    const name = String(id).split('/').pop();
    const shown = modal({ title: `${name}: ${lines.length} lines`, icon: 'nc', ok: 'Close', cancel: null, body: box });
    requestAnimationFrame(() => { const on = box.querySelector('.gl.on'); if (on) box.scrollTop = on.offsetTop - box.clientHeight / 2; });
    await shown;
  }

  // ---------------------------------------------------------------- run controls (pinned at the bottom
  // of the inspector while anything runs). Built when the structure changes; the numbers that move
  // (progress, ETA, line, feed override, hold timer) are patched in place by patchLive(), so the
  // buttons under the cursor never get replaced while a job streams.
  const live = {};
  let heldSince = null, holdNagAt = 0, progMemo = {};
  const HOLD_NAG_S = 60;
  function runState() {
    const s = app.getState(), tw = s.twin || {}, j = s.jobStatus || {};
    const running = !!((tw.motion && tw.motion.kind !== 'jog') || j.running);
    // a STOP leaves the controller in Hold but nothing can be resumed: tripped is not "on hold"
    return { s, tw, j, running, held: tw.state === 'Hold' && !tw.tripped, fo: tw.feed_override ?? j.feed_ovr ?? 100,
      foMax: running ? (tw.feed_override_max ?? j.feed_max ?? 100) : 100 };
  }
  function liveSig() {
    const { tw, j, running, held, foMax } = runState();
    const pr = j.progress || {};
    return JSON.stringify([running, held, foMax, pr.state === 'paused' && pr.pause, tw.motion && tw.motion.kind]);
  }
  function liveControls({ pause = true } = {}) {   // pause: false = the caller shows the M0 prompt itself
    const { running, held, fo, foMax, j } = runState();
    const none = running ? '' : 'Nothing running';
    const setFeed = pct => app.act('/api/motion/feed', { pct }, { what: `feed override ${pct}%` });
    const max = Math.max(100, foMax);
    live.ovr = null;
    live.ch = chips(FEED_PRESETS.map(v => ({ value: v, label: `${v}%` })), fo, v => setFeed(v), { label: 'Feed override presets' });
    live.ch.buttons.forEach((b, i) => setDisabled(b, none || (FEED_PRESETS[i] > max ? `This run allows up to ${max}%` : '')));
    live.bar = h('i', { style: { width: '0%' } });
    live.txt = h('div', { class: 'note mono', 'data-live': 'progress' });
    live.hold = h('div', { class: 'note warn', 'data-live': 'hold', hidden: true });
    const pr = j.progress;
    const paused = pr && pr.state === 'paused';
    const el = h('div', { class: `runbar${running ? ' active' : ''}` },
      h('div', { class: 'prog' }, live.bar), live.txt, live.hold,
      h('div', { class: 'pg' }, h('div', { class: 'l', 'data-tip': `Up to ${Math.max(100, foMax)}% for this run, never past an axis's speed limit` }, 'Feed override'), h('div', { class: 'v' }, live.ch)),
      running && max < 200 && j.feed_max_why ? h('small', { class: 'muted' }, j.feed_max_why) : null,
      paused && pause ? h('div', { class: 'card warn' }, h('div', { class: 'note' }, pr.pause || 'Paused at M0/M1'), button('Continue (M0)', { icon: 'play', kind: 'primary', onClick: () => app.act('/api/job/continue', {}, { what: 'continue after M0' }) })) : null,
      h('div', { class: 'row' },
        button(held ? 'Resume' : 'Hold', { icon: held ? 'play' : 'pause', kind: held ? 'primary' : '', tip: 'Feed hold / resume (Space)', disabled: none, onClick: () => app.act(held ? '/api/motion/resume' : '/api/motion/hold', {}, { what: held ? 'resume' : 'feed hold' }) }),
        button('Abort', { icon: 'stop', kind: 'danger', tip: '= STOP: feed hold + reset; home again before cutting (Shift+Esc)', disabled: none, onClick: () => app.act('/api/motion/abort', {}, { what: 'abort' }) })));
    patchLive();
    return el;
  }
  /** numbers only: no element is replaced */
  function patchLive() {
    const { tw, j, running, held, fo } = runState();
    const pr = j.progress;
    const m = tw.motion;
    const rp = readProgress(pr, m, progMemo);
    progMemo = rp.memo;
    const k = rp.frac;
    if (held) { if (heldSince == null) { heldSince = Date.now(); holdNagAt = heldSince + HOLD_NAG_S * 1000; } } else heldSince = null;
    if (live.bar) live.bar.style.width = `${Math.round(Math.min(1, k) * 100)}%`;
    if (live.txt) {
      live.txt.textContent = rp.state === 'idle' && running ? 'running' : rp.text;
    }
    if (live.hold) {
      live.hold.hidden = heldSince == null;
      if (heldSince != null) {
        const sec = Math.floor((Date.now() - heldSince) / 1000);
        live.hold.textContent = `On hold for ${fmtDur(sec)}: Resume or Abort`;
        if (Date.now() >= holdNagAt) {
          holdNagAt = Date.now() + HOLD_NAG_S * 1000;
          toast(`Feed hold for ${fmtDur(sec)}. Check the spindle and the cut, then Resume or Abort.`, 'warn', { title: 'Still on hold' });
        }
      }
    }
    paintProgram();
    if (live.ovr && document.activeElement !== live.ovr.input) live.ovr.set(fo);
    if (live.ch) live.ch.set(fo);
  }
  setInterval(() => { if (heldSince != null || runState().running) patchLive(); }, 1000);

  function sectionBody() {
    const plan = app.getState().plan;
    return h('div', {}, plan ? planCard(plan) : null, jobCard());
  }

  function loadJob(id) { app.act('/api/job/load', { id }, { what: 'load job', okMsg: `Loaded ${id.split('/').pop()}` }); }

  return {
    requestPlan, clearPlan, planBlocker, runPlan, endPlanIfDone, loadJobs, refreshJobPath, pathError: () => pathErr, loadJob, sectionBody, airCut, realCut, jobBody: opts => jobCard(opts),
    planBody: () => { const plan = app.getState().plan; return plan ? planCard(plan) : null; },
    liveControls, liveSig, patchLive, runState, patchCoverage,
    uiSig: () => [routerTick, comp, gov, airMm, pathMode, jobTrack && jobTrack.id, jobsErr],
    jobs: () => jobs, jobsErr: () => jobsErr, jobGates, simulated, airDone, routerTicked: () => routerTick, showPath,
    get jobPath() { return jobPath; }, get jobTrack() { return jobTrack; }, get pathMode() { return pathMode; },
    reloadJobTrack() { if (jobTrack && !(app.player.track && app.player.track.kind === 'plan')) app.player.load(jobTrack); },
    confirmHome: async () => { // the checklist is this machine's (GET /api/machines home_checklist)
      const items = await homeChecklist((app.settings() || {}).active_machine);
      return modal({ title: 'Home?', icon: 'home', ok: 'Home', body: h('div', {}, 'Z goes up first, then X and Y run to their home switches.', h('ul', {}, ...items.map(t => h('li', {}, t)))) });
    },
  };
}
