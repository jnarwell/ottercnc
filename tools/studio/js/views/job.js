// A job tab: what a machinist is given. Centre = the part (2D) or the machine (3D) for the
// selected step; right = the assistant's guide (when the AI assistant is on) and Studio's
// decision cards; bottom = the five step boxes Part · Plan · Setup · Cut · Check, each done /
// needs you / stale, the selected one's history underneath when it has more than one entry.
// The document is the server's CAM document /api/cam/docs/<job name> (doc.js format plus
// doc.job: material, quantity, priority, plan, setup, cut, check, stale steps, log).
import { h, icon, $ } from '../core/dom.js';
import { button, iconButton, segmented, stepper, picker, section } from '../ui/components.js';
import { toast, menu } from '../ui/overlay.js';
import { newDoc, normalizeDoc, MATERIALS, stockFrame } from '../ws/doc.js';
import { fmtSecs } from '../ws/tasks.js';
import { sizeText } from '../ws/units.js';
import { partStep } from './job_part.js';
import { planStep } from './job_plan.js';
import { setupStep, cutStep, checkStep } from './job_shop.js';
import { createGuide } from './guide.js';
import { viewDoc, unview, setupRows, pickSetup, setupOfProgram, isFixture } from '../ws/setups.js';
import { STEPS, PRIORITY, stepStates, markStale, markStaleAll, cutFromRun, cutPlan, cutAllDone, planSummary } from './flow_logic.js';

export { STEPS, PRIORITY, stepStates, markStale };

export function jobView(app) {
  const cache = new Map(); // name -> { rev, saved (doc), doc, step }
  let cur = null; // job name
  // which field holds typing not yet committed (a repaint carries it over: paint())
  document.addEventListener('input', e => { if (e.target && e.target.dataset) e.target.dataset.typed = '1'; }, true);
  document.addEventListener('change', e => { if (e.target && e.target.dataset) delete e.target.dataset.typed; }, true);
  const guide = createGuide(app, () => cur, () => summaryEl());
  const steps = { part: partStep(app, api()), plan: planStep(app, api()), setup: setupStep(app, api()), cut: cutStep(app, api()), check: checkStep(app, api()) };

  // the setup every step works on (a job read from several sides has more than one: ws/setups.js)
  const sid = () => { const c = cache.get(cur); const d = app.getState().doc; const s = pickSetup(d, c && c.sid); return s ? s.id : null; };
  const view = d => viewDoc(d, sid());
  const vedit = (label, fn, opt) => { const id = sid(); return app.editDoc(label, d => unview(fn(viewDoc(d, id)), d, id), opt); };
  const withSetup = e => (e && sid() && app.getState().doc.setups.length > 1 ? { ...e, setup: sid() } : e);
  function api() {
    return {
      doc: () => view(app.getState().doc),
      edit: (label, fn, opt) => vedit(label, fn, opt),
      setJob: (label, patch) => vedit(label, d => Object.freeze({ ...d, job: { ...d.job, ...(typeof patch === 'function' ? patch(d.job) : patch) } })),
      log: (step, text) => vedit(`${step}: ${text}`, d => Object.freeze({ ...d, job: { ...d.job, log: [...(d.job.log || []), { step, text, at: new Date().toISOString() }].slice(-200) } })),
      stale: from => vedit('later steps need redoing', d => Object.freeze({ ...d, job: markStale(d.job, from) })),
      unstale: step => vedit(`${step} redone`, d => Object.freeze({ ...d, job: { ...d.job, stale: (d.job.stale || []).filter(x => x !== step) } })),
      setupId: () => sid(),
      fixtures: () => serverFixtures(),
      name: () => cur,
      go: step => select(step),
      paint: () => paint(),
      draft: (d, label) => serverDraft(d, label),
      feature: (edit, label, opts) => serverFeature(typeof edit === 'function' ? d => withSetup(edit(view(d))) : withSetup(edit), label, opts),
      save: () => save(cur),
      card: c => guide.card(c),
      clearCards: key => guide.clearCards(key),
    };
  }

  // ---------------------------------------------------------------- the server's document
  async function create(name, title) {
    const machine = app.settings().active_machine;
    const doc = newDoc({ title, machine });
    if (!app.mock) {
      const r = await app.put(`/api/cam/docs/${name}`, { doc });
      if (!r.ok) { toast(r.error, 'bad', { title: 'New job' }); return false; }
      cache.set(name, { rev: r.data.rev, saved: doc, doc, step: 'part' });
    } else cache.set(name, { rev: 0, saved: doc, doc, step: 'part' });
    return true;
  }
  /** a job created here and never changed: nothing drawn, no plan, not edited since it was made */
  function untouched(name) {
    const c = cache.get(name);
    return !!c && c.saved === c.doc && !c.doc.setups.some(s => (s.features || []).length) && !(c.doc.job && c.doc.job.plan);
  }
  async function load(name) {
    if (cache.has(name)) return cache.get(name);
    const r = await app.get(`/api/cam/docs/${name}`);
    if (!r.ok) {
      const doc = newDoc({ title: name, machine: app.settings().active_machine });
      const c = { rev: null, saved: null, doc, step: 'part', missing: r.error };
      cache.set(name, c);
      return c;
    }
    const doc = normalizeDoc(r.data.doc) || newDoc({ title: name });
    const c = { rev: r.data.rev, saved: doc, doc, step: stepAfter(doc) };
    cache.set(name, c);
    return c;
  }
  const stepAfter = doc => { const s = stepStates(doc); return STEPS.map(x => x[0]).find(k => s[k] !== 'done') || 'check'; };
  // one server conversation per job at a time: a save, a feature edit or a draft waits for the one
  // before it, so two quick edits never race each other (stale revs, 409s, lost fields)
  const queues = new Map();
  function serial(name, fn) {
    const p = (queues.get(name) || Promise.resolve()).catch(() => {}).then(() => fn());
    queues.set(name, p.catch(() => {}));
    return p;
  }
  const localDoc = name => (name === cur ? app.getState().doc : (cache.get(name) || {}).doc);
  const save = name => serial(name, () => saveNow(name));
  async function saveNow(name) {
    const c = cache.get(name);
    if (!c) return true;
    const doc = localDoc(name);
    if (!doc) return true;
    if (doc === c.saved && c.rev != null) { app.markDirty(name, false); return true; }
    if (app.mock) { c.saved = doc; app.markDirty(name, false); return true; }
    const r = await app.put(`/api/cam/docs/${name}`, c.rev != null ? { doc, base_rev: c.rev } : { doc });
    if (!r.ok) { if (r.status === 409) pull(name); else toast(r.error, 'bad', { title: `Save · ${doc.name}` }); return false; }
    c.rev = r.data.rev; c.saved = doc; c.doc = doc; c.missing = null;
    app.markDirty(name, doc !== localDoc(name));
    return true;
  }
  // autosave: a job is written to the server a moment after each change, so a reload, a closed
  // window or a crash keeps the material, the plan and the setup ticks
  const AUTOSAVE_MS = 1200;
  let autoT = 0;
  function autosave(name) {
    clearTimeout(autoT);
    autoT = setTimeout(() => { const c = cache.get(name); if (c && localDoc(name) !== c.saved) save(name); }, AUTOSAVE_MS);
  }
  /** the page is going away: hand the unsaved document to the server without waiting for a reply */
  function flushNow() {
    if (app.mock || !cur) return;
    const c = cache.get(cur);
    const doc = app.getState().doc;
    if (!c || !doc || doc === c.saved) return;
    try {
      fetch(`/api/cam/docs/${cur}`, { method: 'PUT', keepalive: true, headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(c.rev != null ? { doc, base_rev: c.rev } : { doc }) });
    } catch { /* the page is closing: nothing left to tell */ }
  }
  window.addEventListener('pagehide', flushNow);
  window.addEventListener('beforeunload', flushNow);
  /** the server's copy became the job after an edit made there: one undo step, back to `before` */
  function landed(name, c, data, label, before) {
    const server = normalizeDoc(data.doc);
    const doc = label ? Object.freeze({ ...server, job: { ...server.job, log: [...(server.job.log || []), { step: 'part', text: label, at: new Date().toISOString() }].slice(-200) } }) : server;
    Object.assign(c, { rev: data.rev, saved: server, doc, missing: null });
    if (name === cur && before) app.undo.apply(label || 'part edit', () => doc);
    else if (name === cur) app.set({ doc });
    return doc;
  }
  /** a 2.5D draft becomes the part through the same server route the assistant uses */
  function serverDraft(draft, label) {
    const name = cur;
    if (app.mock) { toast('Imports need the server (this is the mock page)', 'warn'); return Promise.resolve(false); }
    return serial(name, async () => {
      if (!(await saveNow(name))) return false;
      const c = cache.get(name);
      const before = localDoc(name);
      const r = await app.post(`/api/jobs/${name}/draft`, c.rev != null ? { draft, base_rev: c.rev } : { draft });
      if (!r.ok) { toast(r.error, 'bad', { title: 'Part' }); return false; }
      const g = await app.get(`/api/cam/docs/${name}`);
      if (!g.ok) return false;
      landed(name, c, g.data, label, before);
      await saveNow(name);
      return true;
    });
  }
  /** one feature edit (add / update / mark / remove / job) through the route agents use too.
   *  edit is the change, or a function of the document at the moment it is sent (so an edit
   *  queued behind another one builds on that one's result, never on what the form saw) */
  /** opts.onError(text): the caller shows the refusal itself (the text dialog reopens with it) */
  function serverFeature(edit, label, opts = {}) {
    const name = cur;
    if (app.mock) { toast('Feature edits need the server (this is the mock page)', 'warn'); return Promise.resolve(null); }
    return serial(name, async () => {
      if (!(await saveNow(name))) return null;
      const c = cache.get(name);
      const before = localDoc(name);
      const e = typeof edit === 'function' ? edit(before) : edit;
      if (!e) return null;
      const r = await app.post(`/api/jobs/${name}/features`, c.rev != null ? { ...e, base_rev: c.rev } : e);
      if (!r.ok) { if (opts.onError) opts.onError(r.error); else toast(r.error, 'bad', { title: 'Part' }); return null; }
      const g = await app.get(`/api/cam/docs/${name}`);
      if (!g.ok) return null;
      landed(name, c, g.data, label, before);
      if (label) await saveNow(name);
      return r.data;
    });
  }
  /** the fixtures designed again on the server for the machine and tolerances as they are now
   *  (POST /api/jobs/<job>/fixtures); {refused: [...]} or null when the server could not */
  function serverFixtures() {
    const name = cur;
    if (app.mock) return Promise.resolve({ refused: [] });
    return serial(name, async () => {
      if (!(await saveNow(name))) return null;
      const c = cache.get(name);
      const r = await app.post(`/api/jobs/${name}/fixtures`, c.rev != null ? { base_rev: c.rev } : {});
      if (!r.ok) { toast(r.error, 'bad', { title: 'Fixtures' }); return null; }
      if (r.data.changed) {
        const g = await app.get(`/api/cam/docs/${name}`);
        if (g.ok) landed(name, c, g.data, null, null);
      }
      return r.data;
    });
  }
  /** an assistant changed the document on the server: take it when nothing local is unsaved */
  async function pull(name) {
    const c = cache.get(name);
    if (!c || app.mock) return;
    const r = await app.get(`/api/cam/docs/${name}`);
    if (!r.ok || r.data.rev === c.rev) return;
    const local = name === cur ? app.getState().doc : c.doc;
    if (local === c.saved) { take(name, r.data); return; }
    // the server copy moved (the assistant drafted, or another window saved) while this tab has
    // unsaved edits: one decision card per server revision, never a silent overwrite either way
    if (c.conflictRev === r.data.rev) return;
    c.conflictRev = r.data.rev;
    guide.card({ key: 'job:conflict', kind: 'warn', title: 'This job changed elsewhere',
      text: 'Your assistant (or another window) saved a new version while you had unsaved edits here.',
      actions: [
        { label: 'Take the new version', kind: 'primary', run: async () => { const g = await app.get(`/api/cam/docs/${name}`); if (g.ok) take(name, g.data); guide.clearCards('job:conflict'); } },
        { label: 'Keep mine', run: async () => { c.rev = c.conflictRev; guide.clearCards('job:conflict'); await save(name); } },
      ] });
  }
  function take(name, data) {
    const c = cache.get(name);
    const doc = normalizeDoc(data.doc);
    Object.assign(c, { rev: data.rev, saved: doc, doc, conflictRev: null });
    app.markDirty(name, false);
    if (name === cur) { app.undo.reset(); app.set({ doc }); paint(); }
  }

  // ---------------------------------------------------------------- frame
  function select(step) {
    const c = cache.get(cur);
    if (!c) return;
    if (steps[c.step] && steps[c.step].leave) steps[c.step].leave();
    c.step = step;
    paint();
  }
  function paint() {
    if (!cur || app.getState().ws !== `job:${cur}`) return;
    const c = cache.get(cur);
    const doc = app.getState().doc;
    if (!c || !doc) return;
    const step = steps[c.step];
    const mode = step.view || 'center';
    const vp = $('viewport');
    vp.classList.toggle('center-mode', mode === 'center');
    vp.classList.toggle('split-mode', mode === 'split');
    $('center').hidden = mode === 'scene';
    // a repaint while the person is typing keeps the field they are in, what they typed and the caret
    const ae = document.activeElement;
    const keep = ae && $('center').contains(ae) && ae.getAttribute('aria-label') && ['INPUT', 'TEXTAREA'].includes(ae.tagName)
      ? { label: ae.getAttribute('aria-label'), value: ae.value, typed: ae.dataset.typed === '1', a: ae.selectionStart, b: ae.selectionEnd } : null;
    const vd = view(doc);
    $('center').replaceChildren(h('div', { class: 'jobpane' }, header(vd, mode === 'split'), setupStrip(doc), c.missing ? h('div', { class: 'card warn' }, `Could not load this job from the server (${c.missing}). Edits stay in this tab until Save works.`) : null, h('div', { class: 'jobstep' }, step.render())));
    if (keep) {
      const el = [...$('center').querySelectorAll('input, textarea')].find(x => x.getAttribute('aria-label') === keep.label);
      if (el) {
        if (keep.typed) { el.value = keep.value; el.dataset.typed = '1'; }
        el.focus();
        try { el.setSelectionRange(keep.a, keep.b); } catch { /* not a text field */ }
      }
    }
    if (mode === 'scene' && step.overlay) $('center').hidden = true;
    paintSteps(vd, c.step);
    guide.paint();
    app.scene.invalidate();
  }
  /** the job's setups, one chip each, fixtures marked; shown when there is more than one */
  function setupStrip(doc) {
    if (!doc || doc.setups.length < 2) return null;
    const cur2 = sid();
    const states = id => stepStates(viewDoc(doc, id));
    return h('div', { class: 'setupstrip', role: 'tablist', 'aria-label': 'Setups' }, setupRows(doc).map(r => {
      const st = states(r.id);
      const done = Object.values(st).filter(x => x === 'done').length;
      const b = h('button', { class: `setupchip${r.fixture ? ' fx' : ''}${r.id === cur2 ? ' on' : ''}${r.refused ? ' bad' : ''}`, type: 'button', role: 'tab',
        'aria-selected': String(r.id === cur2), 'data-setup': r.id, 'data-tip': r.refused || (r.fixture ? 'A fixture OtterCNC designed: cut it before the setup it holds' : '') },
      r.fixture ? icon('fixture', 14) : h('span', { class: 'sn' }, String(r.n)), h('span', {}, r.label),
      h('small', { class: 'muted' }, r.refused ? 'cannot be held' : `${done} of 5 steps`));
      b.addEventListener('click', () => { const c = cache.get(cur); if (!c || c.sid === r.id) return; if (steps[c.step] && steps[c.step].leave) steps[c.step].leave(); c.sid = r.id; app.player.clear(); guide.clearCards('plan:'); paint(); }); // a plan's cards belong to the setup planned
      return b;
    }));
  }
  // compact: the step shares the width with the 3D view (Setup, Cut), so the header keeps to one row:
  // priority becomes a dropdown, Save an icon, the fields narrower
  function header(doc, compact = false) {
    const j = doc.job;
    const machines = app.settings().machines || [];
    // the machine, material and priority are what the running program was made from: locked while it runs (beginner N17)
    const busy = (app.getState().jobStatus || {}).running ? 'A cut is running: change this after it ends' : '';
    const mp = picker({ disabled: busy, items: machines.map(m => ({ value: m.id, label: m.name, icon: 'machine' })), value: doc.machine, label: 'Machine', placeholder: 'Pick a machine', width: 'auto',
      manage: { label: 'Machines…', run: () => app.setTab('machines') },
      onChange: id => {
        app.editDoc('machine', d => Object.freeze({ ...d, machine: id, setups: d.setups.map(s => ({ ...s, machine: id })), job: markStaleAll(d.job, 'part') }));
        // the fixtures were designed for the last machine (soft jaws on a mill, a plate on a router): design them again
        if (app.getState().doc.setups.some(s => s.held)) serverFixtures().then(() => paint());
        paint();
      } });
    const title = h('input', { class: 'tin jobtitle', type: 'text', value: doc.name, 'aria-label': 'Job name', maxlength: '120' });
    title.addEventListener('change', () => { const v = title.value.trim() || 'Job'; app.editDoc('rename', d => Object.freeze({ ...d, name: v })); app.retitle(cur, v); });
    const fxMat = isFixture(doc.setups[0]) ? 'Set by the fixture OtterCNC designed for this setup' : '';
    const mat = picker({ disabled: busy || fxMat, items: MATERIALS.map(m => ({ ...m, badge: (app.settings().equipment || []).includes(m.value === '6061' ? 'plate_6061' : m.value.includes('steel') ? 'plate_steel' : '') ? { text: 'on hand', kind: 'ok' } : null })),
      value: j.material, label: 'Material', placeholder: 'Material?', width: compact ? '124px' : '150px',
      onChange: v => { app.editDoc('material', d => Object.freeze({ ...d, setups: d.setups.map(s => (isFixture(s) ? s : { ...s, stock: { ...s.stock, material: v } })), job: markStaleAll({ ...d.job, material: v }, 'part') })); paint(); } });
    const qty = stepper({ value: j.quantity || 1, step: 1, min: 1, max: 999, unit: 'pcs', digits: 0, label: 'Quantity', width: compact ? '70px' : '96px', onChange: v => app.editDoc('quantity', d => Object.freeze({ ...d, job: { ...d.job, quantity: Math.max(1, Math.round(v)) } })) });
    const setPri = v => {
      // Fastest, Balanced and Safest are planned together: switching between them picks the plan already made
      if (steps.plan.pick && steps.plan.pick(v)) { paint(); return; }
      app.editDoc('priority', d => Object.freeze({ ...d, setups: d.setups.map(s => ({ ...s, features: s.features.map(f => ({ ...f, intent: { ...f.intent, priority: v } })) })), job: markStaleAll({ ...d.job, priority: v }, 'part') }));
      paint();
    };
    const pri = compact
      ? picker({ disabled: busy, items: PRIORITY.map(([v, l]) => ({ value: v, label: l })), value: j.priority || 'balanced', label: 'Priority', width: '96px', onChange: setPri })
      : segmented(PRIORITY.map(([v, l]) => ({ value: v, label: l, disabled: busy })), j.priority || 'balanced', setPri, { label: 'Priority' });
    if (busy) [mp, mat, pri].forEach(el => { el.dataset.why = busy; });
    if (fxMat && !busy) mat.dataset.why = fxMat;
    const doSave = async () => { if (await save(cur)) toast('Saved', 'ok'); };
    mp.classList.add('jh-machine'); mat.classList.add('jh-mat'); pri.classList.add('jh-pri');
    return h('div', { class: `jobhead${compact ? ' compact' : ''}` }, title, mp, mat, h('label', { class: 'jq' }, qty), pri,
      h('span', { class: 'grow' }),
      compact ? iconButton({ icon: 'save', label: 'Save', tip: 'Save', onClick: doSave }) : button('Save', { icon: 'save', onClick: doSave }));
  }

  // ---------------------------------------------------------------- right: the job at a glance
  function summaryEl() {
    const doc = view(app.getState().doc);
    if (!doc) return null;
    const j = doc.job, s = stepStates(doc);
    const feats = doc.setups[0].features;
    const fr = feats.length ? stockFrame(doc.setups[0]) : null;
    const m = (app.settings().machines || []).find(x => x.id === doc.machine);
    const mat = MATERIALS.find(x => x.value === j.material);
    const js = app.getState().jobStatus || {};
    const prog = j.setup && j.setup.job_id;
    const row = (l, v) => [h('div', { class: 'l' }, l), h('div', { class: 'v' }, v)];
    const next = STEPS.find(([k]) => s[k] !== 'done');
    return h('div', { class: 'jobsum' }, section('j-sum', 'This job', h('div', { class: 'pg' },
      ...row('Machine', m ? m.name : 'not chosen'), ...row('Material', mat ? mat.label : 'not chosen'),
      ...row('Blank', fr ? sizeText([fr.x, fr.y, fr.z], app.units(), 1) : 'no part yet'),
      ...row('Features', feats.length ? String(feats.length) : 'none'),
      ...row('Plan', planSummary(j.plan)),
      ...row('Program', prog ? (js.loaded && js.id === prog ? 'loaded in Control' : 'written') : 'not written'),
      ...row('Cut', cutWords(j)))),
      next ? h('div', { class: 'jnext' }, h('span', { class: 'note' }, 'Next:'), button(`${next[1]}`, { icon: 'chevron', kind: 'ghost', onClick: () => select(next[0]) })) : h('div', { class: 'note ok jnext' }, 'Every step is done.'));
  }

  /** "real cut done", or "1 of 3 programs cut" while the next tool's program waits */
  function cutWords(j) {
    const cp = cutPlan(j), cut = j.cut || {};
    if (cp.all) return 'real cut done';
    if (cp.list.length > 1 && cp.done.length) return `${cp.done.length} of ${cp.list.length} programs cut`;
    return cut.air_done ? 'air cut done' : 'not cut';
  }

  // ---------------------------------------------------------------- bottom: step boxes
  function paintSteps(doc, sel) {
    const s = stepStates(doc);
    const WORD = { done: 'done', needs: 'needs you', stale: 'redo: something changed', todo: 'later' };
    const boxes = STEPS.map(([k, label], i) => {
      const b = h('button', { class: `stepbox ${s[k]}${k === sel ? ' sel' : ''}`, type: 'button', 'data-step': k, 'aria-pressed': String(k === sel) },
        h('span', { class: 'sn' }, s[k] === 'done' ? icon('check', 14) : String(i + 1)), h('span', { class: 'sl' }, h('b', {}, label), h('small', {}, WORD[s[k]])));
      b.addEventListener('click', () => select(k));
      return b;
    });
    const hist = (doc.job.log || []).filter(e => e.step === sel);
    const host = $('dockBody').querySelector('.steps') || h('div', { class: 'steps' });
    host.replaceChildren(h('div', { class: 'stepboxes' }, boxes),
      ...(hist.length > 1 ? [h('div', { class: 'stephist' }, h('span', { class: 'dim' }, 'History'), hist.slice(-8).map(e => h('span', { class: 'he', 'data-tip': e.at }, e.text)))] : []));
    if (!host.isConnected) $('dockBody').replaceChildren(host);
  }

  // ---------------------------------------------------------------- open dialog (File > Open job)
  async function openDialog() {
    const r = await app.get('/api/cam/docs');
    const docs = r.ok ? r.data.docs : [];
    const open = new Set(app.getState().tabs.tabs.map(t => t.name).filter(Boolean));
    menu([{ head: 'Jobs on this server' }, ...(docs.length ? docs.slice(0, 30).map(d => ({ label: `${d.title || d.name}`, sub: `${d.features} features · ${String(d.saved || '').slice(0, 16)}`, icon: 'job', disabled: open.has(d.name) ? 'already open' : '', run: () => app.openJob(d.name, d.title || d.name) }))
      : [{ label: r.ok ? 'No jobs saved yet' : `Could not list jobs: ${r.error}`, icon: 'info', disabled: 'empty' }])], $('appMenu'));
  }

  /** what the machine did with this job's program goes into the job (C7) */
  function recordRun(st) {
    if (!st.doc) return;
    // the run belongs to the setup whose program it is (a job with fixtures has one per setup)
    const id = st.doc.setups.length > 1 ? (setupOfProgram(st.doc, (st.jobStatus || {}).id) || st.doc.setups[0].id) : null;
    const s = id ? { ...st, doc: viewDoc(st.doc, id) } : st;
    const put = (label, fn) => (id ? app.editDoc(label, d => unview(fn(viewDoc(d, id)), d, id)) : app.editDoc(label, fn));
    const next = cutFromRun(s.doc.job, s.jobStatus);
    if (!next) return;
    const prev = s.doc.job.cut || {};
    const newReal = next.real_done && !(prev.job_id === next.job_id && prev.real_done);
    const after = { ...s.doc.job, cut: next };
    const cp = cutPlan(after);
    const what = !newReal ? 'air cut done' : cp.list.length > 1 ? `real cut done: program ${cp.list.indexOf(next.job_id) + 1} of ${cp.list.length}` : 'real cut done';
    // the real cut of every program written since the last change is the cut: Setup and Cut are done,
    // not "redo" (never while the plan itself is stale: then the programs are an older part's)
    const fresh = newReal && cutAllDone(after) && !(s.doc.job.stale || []).includes('plan');
    put(`cut: ${what}`, d => Object.freeze({ ...d, job: { ...d.job, cut: next, stale: fresh ? (d.job.stale || []).filter(x => x !== 'setup' && x !== 'cut') : d.job.stale,
      log: [...(d.job.log || []), { step: 'cut', text: what, at: new Date().toISOString() }].slice(-200) } }));
  }

  let pullT = 0, pulling = false;
  return {
    id: 'job', browserTitle: '', view: 'center',
    async enter(id) {
      const name = id.slice(4);
      cur = name;
      const c = await load(name);
      if (cur !== name) return;
      app.undo.reset();
      app.set({ doc: c.doc });
      app.markDirty(name, c.doc !== c.saved);
      guide.enter(name);
      clearInterval(pullT);
      pullT = setInterval(() => { if (pulling) return; pulling = true; serial(name, () => pull(name)).finally(() => { pulling = false; }); }, 3000);
      paint();
    },
    leave() {
      clearInterval(pullT);
      clearTimeout(autoT);
      const c = cache.get(cur);
      if (c) {
        c.doc = app.getState().doc;
        if (steps[c.step] && steps[c.step].leave) steps[c.step].leave();
        if (c.doc !== c.saved) save(cur);   // switching tabs writes the job now, not later
      }
      guide.leave();
      app.scene.setGhost && app.scene.setGhost(null);
      app.player.clear();
    },
    dockTabs: () => [{ id: 'steps', label: 'Steps', icon: 'list', render: host => { host.append(h('div', { class: 'steps' })); const d = app.getState().doc; const c = cache.get(cur); if (d && c) paintSteps(view(d), c.step); } }],
    update(s, ch) {
      if (!cur || s.ws !== `job:${cur}`) return;
      if (ch.includes('doc')) {
        const c = cache.get(cur);
        if (c) { c.doc = s.doc; app.markDirty(cur, s.doc !== c.saved); if (s.doc !== c.saved) autosave(cur); }
        paintSteps(view(s.doc), c ? c.step : 'part');
        // the drawing and the inspector follow every change to the part (an edit landing, Undo, Redo)
        if (c && c.step === 'part') paint();
        // the tab, the save prompt and the name field say the same name (B12)
        const t = app.getState().tabs.tabs.find(x => x.name === cur);
        if (s.doc && t && s.doc.name && t.title !== s.doc.name) app.retitle(cur, s.doc.name);
      }
      if (ch.includes('jobStatus') || ch.includes('doc')) recordRun(s);
      if (ch.includes('doc') && !(app.settings().assistant || {}).enabled) guide.paint();
      const c = cache.get(cur);
      if (c && steps[c.step].update) steps[c.step].update(s, ch);
      if (ch.includes('approvals') || ch.includes('settings')) guide.paint();
    },
    drawing() { const c = cache.get(cur); return c && steps[c.step].drawing ? steps[c.step].drawing() : {}; },
    refresh: () => paint(),
    create, save, openDialog, untouched,
    planResults: () => { steps.plan.reload(); return steps.plan.results(); },
    dirty: () => { const c = cache.get(cur); return !!(c && app.getState().doc && app.getState().doc !== c.saved); },
    // the tab follows the name field while editing (B12); discarding takes back the saved name too
    discard(name) { const c = cache.get(name); if (c && c.saved && c.saved.name) app.retitle(name, c.saved.name); cache.delete(name); },
    forget(name) { cache.delete(name); },
    key(e, k) { const c = cache.get(cur); return !!(c && steps[c.step].key && steps[c.step].key(e, k)); },
    cancel() { return guide.cancel(); },
  };
}
