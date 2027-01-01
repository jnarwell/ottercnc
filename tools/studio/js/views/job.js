// A job tab: what a machinist is given. Centre = the part (2D) or the machine (3D) for the
// selected step; right = the assistant's guide (when the AI assistant is on) and Studio's
// decision cards; bottom = the five step boxes Part · Plan · Setup · Cut · Check, each done /
// needs you / stale, the selected one's history underneath when it has more than one entry.
// The document is the server's CAM document /api/cam/docs/<job name> (doc.js format plus
// doc.job: material, quantity, priority, plan, setup, cut, check, stale steps, log).
import { h, icon, $ } from '../core/dom.js';
import { iconButton } from '../ui/components.js';
import { toast, menu } from '../ui/overlay.js';
import { newDoc, normalizeDoc, MATERIALS } from '../ws/doc.js';
import { adopt } from '../ws/docmerge.js';
import { runSetup } from '../ui/setup.js';
import { partStep } from './job_part.js';
import { planStep } from './job_plan.js';
import { setupStep, cutStep, checkStep } from './job_shop.js';
import { createGuide } from './guide.js';
import { viewDoc, unview, setupRows, pickSetup, setupOfProgram, isFixture } from '../ws/setups.js';
import { STEPS, PRIORITY, stepStates, markStale, markStaleAll, cutFromRun, cutPlan, cutAllDone, cutLock, defaultMaterial } from './flow_logic.js';

export { STEPS, PRIORITY, stepStates, markStale };

export function jobView(app) {
  const cache = new Map(); // name -> { rev, saved (doc), doc, step }
  let cur = null; // job name
  // which field holds typing not yet committed (a repaint carries it over: paint())
  document.addEventListener('input', e => { if (e.target && e.target.dataset) e.target.dataset.typed = '1'; }, true);
  document.addEventListener('change', e => { if (e.target && e.target.dataset) delete e.target.dataset.typed; }, true);
  const guide = createGuide(app, () => cur);
  const steps = { part: partStep(app, api()), plan: planStep(app, api()), setup: setupStep(app, api()), cut: cutStep(app, api()), check: checkStep(app, api()) };

  // the setup every step works on (a job read from several sides has more than one: ws/setups.js)
  const sid = () => { const c = cache.get(cur); const d = app.getState().doc; const s = pickSetup(d, c && c.sid); return s ? s.id : null; };
  const view = d => viewDoc(d, sid());
  const vedit = (label, fn, opt) => { const id = sid(); return app.editDoc(label, d => unview(fn(viewDoc(d, id)), d, id), opt); };
  const withSetup = e => (e && sid() && app.getState().doc.setups.length > 1 ? { ...e, setup: sid() } : e);
  // the part cannot change under the program cutting it: an edit says why instead (UX inventory G43)
  const locked = label => { const w = cutLock(view(app.getState().doc).job, app.getState().jobStatus); if (w) toast(`${w}.`, 'warn', { title: label || 'Part' }); return !!w; };
  function api() {
    return {
      doc: () => view(app.getState().doc),
      edit: (label, fn, opt) => vedit(label, fn, opt),
      setJob: (label, patch) => vedit(label, d => Object.freeze({ ...d, job: { ...d.job, ...(typeof patch === 'function' ? patch(d.job) : patch) } })),
      log: (step, text, extra = {}) => vedit(`${step}: ${text}`, d => Object.freeze({ ...d, job: { ...d.job, log: [...(d.job.log || []), { step, text, at: new Date().toISOString(), ...extra }].slice(-200) } })),
      stale: from => vedit('later steps need redoing', d => Object.freeze({ ...d, job: markStale(d.job, from) })),
      unstale: step => vedit(`${step} redone`, d => Object.freeze({ ...d, job: { ...d.job, stale: (d.job.stale || []).filter(x => x !== step) } })),
      setupId: () => sid(),
      fixtures: () => serverFixtures(),
      name: () => cur,
      // the job's own name (the tab, the saved job and the program header say it)
      rename: v => { app.editDoc('rename', d => Object.freeze({ ...d, name: v })); app.retitle(cur, v); },
      go: step => select(step),
      // another setup of this job, at a step (the next setup after a saved program: one click)
      toSetup: (id, step = 'plan') => { const c = cache.get(cur); if (!c) return; if (steps[c.step] && steps[c.step].leave) steps[c.step].leave(); c.sid = id; app.player.clear(); guide.clearCards('plan:'); c.step = step; paint(); },
      // Part's "Plan it": open Plan, which plans by itself when nothing is planned; a plan made
      // before the part changed is made again
      planNow: () => { select('plan'); const d = view(app.getState().doc); if ((d.job.stale || []).includes('plan') && Object.keys(steps.plan.results()).length) steps.plan.run(); },
      paint: () => paint(),
      draft: (d, label) => (locked(label) ? Promise.resolve(false) : serverDraft(d, label)),
      placeStock: () => steps.setup.placeStock(),   // the stock and its clamps in the 3D view, for the Cut step too
      feature: (edit, label, opts) => (locked(label) ? Promise.resolve(false) : serverFeature(typeof edit === 'function' ? d => withSetup(edit(view(d))) : withSetup(edit), label, opts)),
      save: () => save(cur),
      // why the part and plan cannot change now ('' = they can): this job's program is being cut
      lock: () => cutLock(view(app.getState().doc).job, app.getState().jobStatus),
      // plan again from another step (Setup's assistant): true when the chosen plan holds everything
      replan: async () => { await steps.plan.run(); const p = view(app.getState().doc).job.plan; return !!(p && p.ok); },
      planWhy: () => steps.plan.why(),
      openSetup: () => { select('setup'); return steps.setup.open(); },
      card: c => guide.card(c),
      clearCards: key => guide.clearCards(key),
    };
  }

  // ---------------------------------------------------------------- the server's document
  async function create(name, title) {
    const machine = app.settings().active_machine;
    let doc = newDoc({ title, machine });
    // the main material the person gave in setup is the new job's material (UX inventory G3, A13)
    const intake = app.mock ? null : await app.get('/api/tester').then(r => (r.ok ? r.data.intake : null)).catch(() => null);
    const mat = defaultMaterial(app.settings(), intake, MATERIALS);
    if (mat) doc = Object.freeze({ ...doc, setups: doc.setups.map(s => ({ ...s, stock: { ...s.stock, material: mat } })), job: { ...doc.job, material: mat } });
    if (!app.mock) {
      const r = await app.put(`/api/cam/docs/${name}`, { doc, base_rev: 0 });
      if (r.status === 409) return null;   // a job of that name is already on disk: never written over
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
  async function saveNow(name, tries = 0) {
    const c = cache.get(name);
    if (!c) return true;
    const doc = localDoc(name);
    if (!doc) return true;
    if (doc === c.saved && c.rev != null) { app.markDirty(name, false); return true; }
    if (app.mock) { c.saved = doc; app.markDirty(name, false); return true; }
    // 0 = "nothing was there when I looked": a tab opened before its job was drafted once saved its
    // empty page over the assistant's part (2026-12-31), because no revision meant overwrite
    const r = await app.put(`/api/cam/docs/${name}`, { doc, base_rev: c.rev ?? 0 });
    if (r.status === 409 && tries < 3) return (await rebase(name)) ? saveNow(name, tries + 1) : false;
    if (!r.ok) { toast(r.error, 'bad', { title: `Save · ${doc.name}` }); return false; }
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
        body: JSON.stringify({ doc, base_rev: c.rev ?? 0 }) });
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
    rebaseOn(name, r.data);   // both changed it: keep both, and save the result
    await saveNow(name);
  }
  /** the server's copy moved while this tab had unsaved edits: they are put on top of it (ws/docmerge.js) */
  async function rebase(name) {
    const g = await app.get(`/api/cam/docs/${name}`);
    if (!g.ok) { toast(g.error, 'bad', { title: 'Save' }); return false; }
    rebaseOn(name, g.data);
    return true;
  }
  function rebaseOn(name, data) {
    const c = cache.get(name), server = normalizeDoc(data.doc);
    const { doc, clash } = adopt(c.saved, localDoc(name), server);
    const merged = Object.freeze(normalizeDoc(doc) || doc);
    Object.assign(c, { rev: data.rev, saved: server, doc: merged, missing: null });
    if (name === cur) { app.undo.reset(); app.set({ doc: merged }); paint(); }
    if (clash.length) toast(`You and your assistant both changed ${clash.slice(0, 3).join(', ')}. Yours was kept.`, 'info', { title: merged.name });
  }
  function take(name, data) {
    const c = cache.get(name);
    const doc = normalizeDoc(data.doc);
    Object.assign(c, { rev: data.rev, saved: doc, doc });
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
    $('center').replaceChildren(h('div', { class: 'jobpane' }, header(vd), setupStrip(doc), c.missing ? h('div', { class: 'card warn' }, `Could not load this job (${c.missing}). Edits stay in this tab until Save works.`) : null, h('div', { class: `jobstep${c.step === 'part' && cutLock(vd.job, app.getState().jobStatus) ? ' locked' : ''}` }, step.render())));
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
    machineCard(vd);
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
  // The job bar: the job's name, its material, Save. The machine is the one in the title bar (a job
  // made for another one says so in a card), quantity and priority live on the Plan step where they
  // decide something (UX inventory G2, G4, G5).
  function header(doc) {
    const j = doc.job;
    // the material is what the running program was made from: locked while it runs (beginner N17)
    const busy = (app.getState().jobStatus || {}).running ? 'A cut is running: change this after it ends' : '';
    const title = h('input', { class: 'tin jobtitle', type: 'text', value: doc.name, 'aria-label': 'Job name', maxlength: '120' });
    title.addEventListener('change', () => { const v = title.value.trim() || 'Job'; app.editDoc('rename', d => Object.freeze({ ...d, name: v })); app.retitle(cur, v); });
    const fxMat = isFixture(doc.setups[0]) ? 'Set by the fixture OtterCNC designed for this setup' : '';
    const m = MATERIALS.find(x => x.value === j.material);
    const why = busy || fxMat;
    const mat = h('button', { class: `jobmat${m ? '' : ' none'}`, type: 'button', 'aria-label': 'Material', 'data-tip': why || 'The stock this part is cut from', 'data-why': why || null,
      onclick: () => { if (!why) pickMaterial(); } }, h('small', {}, 'Material'), h('b', {}, m ? m.label : 'Choose…'));
    if (why) mat.setAttribute('aria-disabled', 'true');
    const doSave = async () => { if (await save(cur)) toast('Saved', 'ok'); };
    return h('div', { class: 'jobhead' }, title, mat, h('span', { class: 'grow' }), iconButton({ icon: 'save', label: 'Save', tip: 'Save (a job also saves itself a moment after each change)', onClick: doSave }));
  }
  /** the material as two setup pages (the family, then the stock): no dropdown (UX inventory G3) */
  function pickMaterial() {
    const j = view(app.getState().doc).job;
    const groups = [...new Set(MATERIALS.map(x => x.group))];
    const cur0 = MATERIALS.find(x => x.value === j.material);
    const sub = g => { const l = MATERIALS.filter(x => x.group === g).map(x => x.label); return l.length > 3 ? `${l.slice(0, 3).join(', ')} and ${l.length - 3} more` : l.join(', '); };
    const inGroup = (g = {}) => { return MATERIALS.filter(x => x.group === g.group).map(x => ({ value: x.value, title: x.label, sub: x.confidence === 'default' ? 'Typical values: the plan keeps wider margins' : '' })); };
    return runSetup(app, { id: 'job-material', title: 'Material', state: { group: cur0 ? cur0.group : null, material: j.material || null },
      steps: [
        { id: 'group', title: 'What is the stock made of?', line: 'The plan\'s tools, feeds and speeds follow the material.',
          body: { type: 'choice', key: 'group', options: groups.map(g => ({ value: g, title: g, sub: sub(g) })) } },
        { id: 'material', title: 'Which one?', line: 'Pick the closest one.',
          body: { type: 'choice', key: 'material', grid: true, compact: true, options: st => inGroup(st) },
          canContinue: st => (MATERIALS.some(x => x.value === st.material && x.group === st.group) ? true : 'Choose one.'),
          next: 'Done' },
      ],
      onDone: st => setMaterial(st.material) });
  }
  function setMaterial(v) {
    if (!v || v === view(app.getState().doc).job.material) return;
    vedit('material', d => Object.freeze({ ...d, setups: d.setups.map(s => (isFixture(s) ? s : { ...s, stock: { ...s.stock, material: v } })), job: markStaleAll({ ...d.job, material: v }, 'part') }));
    paint();
  }
  /** a job made for another machine than the one in use: one card, one action (the job bar no longer picks machines) */
  function machineCard(doc) {
    const active = app.settings().active_machine;
    const ms = app.settings().machines || [];
    const a = ms.find(x => x.id === active), mine = ms.find(x => x.id === doc.machine);
    const key = 'job:machine';
    if (a && doc.machine !== active && !doc.setups.some(s => (s.features || []).length)) {   // nothing drawn: it is for the machine in use
      setTimeout(() => {
        const d0 = app.getState().doc;
        if (d0 && d0.machine === doc.machine && !d0.setups.some(s => (s.features || []).length)) app.editDoc('machine', d => Object.freeze({ ...d, machine: active, setups: d.setups.map(s => ({ ...s, machine: active })) }));
      }, 0);
      guide.clearCards(key); return;
    }
    if (!a || doc.machine === active || cutLock(doc.job, app.getState().jobStatus)) { guide.clearCards(key); return; }
    guide.card({ key, kind: 'warn', title: `This job is for ${mine ? mine.name : 'another machine'}`,
      text: `The machine in use is ${a.name}. Plan the job for it to cut it there.`,
      actions: [{ label: `Use ${a.name}`, kind: 'primary', run: () => {
        app.editDoc('machine', d => Object.freeze({ ...d, machine: active, setups: d.setups.map(s => ({ ...s, machine: active })), job: markStaleAll(d.job, 'part') }));
        // the fixtures were designed for the last machine (soft jaws on a mill, a plate on a router): design them again
        if (app.getState().doc.setups.some(s => s.held)) serverFixtures().then(() => paint());
        guide.clearCards(key); paint();
      } }] });
  }

  // ---------------------------------------------------------------- bottom: step boxes
  function paintSteps(doc, sel) {
    if (app.layout.dockTab && app.layout.dockTab !== 'steps') return;   // the Terminal is in the dock now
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
    menu([{ head: 'Saved jobs' }, ...(docs.length ? docs.slice(0, 30).map(d => ({ label: `${d.title || d.name}`, sub: `${d.features} features · ${String(d.saved || '').slice(0, 16)}`, icon: 'job', disabled: open.has(d.name) ? 'already open' : '', run: () => app.openJob(d.name, d.title || d.name) }))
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

  let pullT = 0, pulling = false, pendingFollow = null;
  /** go to the step (and feature) the assistant works on in this job, once the job is loaded */
  function applyFollow() {
    const f = pendingFollow;
    const c = cache.get(cur);
    if (!f || f.name !== cur || !c || !app.getState().doc) return;
    pendingFollow = null;
    if (f.step && steps[f.step] && c.step !== f.step) select(f.step);
    if (f.feature && (f.step || c.step) === 'part' && steps.part.select) {
      if (c.step !== 'part') select('part');
      steps.part.select(f.feature);
    }
  }
  return {
    id: 'job', browserTitle: '', view: 'center',
    importFiles: files => steps.part.importFiles(files),   // dropped anywhere on the window (app.js)
    async enter(id) {
      const name = id.slice(4);
      cur = name;
      const c = await load(name);
      if (cur !== name) return;
      app.undo.reset();
      app.set({ doc: c.doc });
      app.markDirty(name, c.doc !== c.saved);
      guide.enter(name);
      applyFollow();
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
      const tag = $('previewTag');
      if (tag) tag.remove();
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
    pose() { const c = cache.get(cur); return c && steps[c.step].pose ? steps[c.step].pose() : null; },
    frame() {
      const c = cache.get(cur), tag = $('previewTag');
      if (c && c.step === 'cut') app.views.control.frame(); else if (tag) tag.remove();
    },
    drawing() { const c = cache.get(cur); return c && steps[c.step].drawing ? steps[c.step].drawing() : {}; },
    refresh: () => paint(),
    create, save, openDialog, untouched,
    follow(name, { step = null, feature = null } = {}) {
      pendingFollow = { name, step, feature };
      applyFollow();
      // the assistant just changed the job on the server: fetch it now, not at the next 3 s pull
      if (cur === name && !pulling) { pulling = true; serial(name, () => pull(name)).finally(() => { pulling = false; }); }
    },
    planResults: () => { steps.plan.reload(); return steps.plan.results(); },
    dirty: () => { const c = cache.get(cur); return !!(c && app.getState().doc && app.getState().doc !== c.saved); },
    // the tab follows the name field while editing (B12); discarding takes back the saved name too
    discard(name) { const c = cache.get(name); if (c && c.saved && c.saved.name) app.retitle(name, c.saved.name); cache.delete(name); },
    forget(name) { cache.delete(name); },
    key(e, k) { const c = cache.get(cur); return !!(c && steps[c.step].key && steps[c.step].key(e, k)); },
    cancel() { return guide.cancel(); },
  };
}
