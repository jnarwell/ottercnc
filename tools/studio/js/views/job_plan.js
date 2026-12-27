// Plan step: the intent solver (POST /api/intent/solve, async tasks with progress, stage, ETA,
// cancel) run three ways (fastest / balanced / safest) so the person picks between real
// trade-offs, then the chosen plan in a machinist's words. Problems become question cards; the
// test that would tighten the plan most becomes a Learn card; the numbers and the toolpath stay
// under "Plan details", closed until asked for.
import { h, icon, fmt } from '../core/dom.js';
import { button, stepper } from '../ui/components.js';
import { toJobSpec, stockFrame, MATERIALS } from '../ws/doc.js';
import { isHaas } from '../ws/control_haas.js';
import { planWords, haasToolWords, paramWord, plannedChoices, worstError, loosenTargets, refusalGroups, refusalText, planSummary, planRunKey, ownPlanResults, holdQuestion } from './flow_logic.js';
import { toast } from '../ui/overlay.js';
import { plainError, keyWords } from '../core/humane.js';
import { runTask, taskBar, fmtSecs } from '../ws/tasks.js';
import { trackFromPlan, colourFn } from '../ws/mfg_sim.js';
import { bindWord } from '../ws/bindings.js';
import { fmtTol, sizeText, lenUnit } from '../ws/units.js';
import { forMaterial, missingTools } from '../ws/toollib.js';
import { searchView, showRemoval } from './plan_extra.js';
import { runSetup } from '../ui/setup.js';



export const ALTS = [['fastest', 'Fastest', 'time'], ['balanced', 'Balanced', 'balanced'], ['accurate', 'Safest', 'accuracy']];
export function planStep(app, job) {
  // job name and setup id -> {tasks: {alt: {t, res}}, results: {alt: data}, err}: each setup has its own
  // plans, so Setup 3 never shows (or chooses, or posts) the plan made for Setup 2
  const runs = new Map();
  let hood = false;
  const mine = () => { const n = planRunKey(job.name(), job.setupId()); if (!runs.has(n)) runs.set(n, { tasks: {}, results: {}, err: null }); return runs.get(n); };
  const ownResults = () => ownPlanResults(mine().results, job.doc().job.plan);

  let lastWhy = '';
  async function plan() {
    if (job.lock()) return;
    lastWhy = '';
    // a setup after the first is held by a fixture designed from the part as it is now (its
    // tolerances, the machine): design it again first, so the plan is made against the fixture
    // the setups are made again on the server from the part as it is now: a fixture designed from
    // its tolerances, and on a mill a part cut out through asks how it is held (intent/fixture.py)
    if (!app.mock) {
      const fx = await job.fixtures();
      if (!fx) return;
      const ask = fx.ask;
      job.clearCards('plan:hold');
      if (ask && !ask.answer && ask.setup === job.doc().setups[0].id) {
        const got = await askHold(ask);
        if (!got) {
          lastWhy = 'the plan waits for how the part is held';
          job.card({ key: 'plan:hold', kind: 'warn', title: 'The plan waits for one answer', text: 'The outline goes through the part: say how it is held and the plan is made for that.',
            actions: [{ label: 'Answer', kind: 'primary', run: () => plan() }] });
          job.paint();
          return;
        }
      }
    }
    const doc = job.doc();
    const setup = doc.setups[0];
    const why = (setup.fixture || {}).refused;
    job.clearCards('plan:fixture');
    if (why) {
      job.card({ key: 'plan:fixture', kind: 'bad', title: 'This setup cannot be held', text: why, actions: [{ label: 'Back to the part', run: () => job.go('part') }] });
      lastWhy = why;
      return;
    }
    // the shop's tool library decides what the planner may use (Machines > Tool library)
    const lr = app.mock ? null : await app.get(`/api/tools${setup.machine ? `?machine=${encodeURIComponent(setup.machine)}` : ''}`);  // a Haas: its control's tools
    const lib = lr && lr.ok ? lr.data.tools : null;
    const usable = lib ? forMaterial(lib, doc.job.material) : null;
    if (usable && !usable.length) {
      job.card({ key: 'plan:notools', kind: 'bad', title: 'No tool in your library suits this', text: `Nothing on your tool shelf can plan ${doc.job.material}: add a flat end mill or V-bit to the tool library, or check the counts.`,
        actions: [{ label: 'Open the tool library', kind: 'primary', run: () => { app.setTab('machines'); setTimeout(() => app.views.machines.showTools(), 300); } }] });
      lastWhy = `nothing in your tool library can cut ${doc.job.material}`;
      return;
    }
    const { spec, skipped } = toJobSpec(setup, null, { tools: usable });
    if (!spec.features.length) { lastWhy = 'the part has no features the planner knows yet'; job.card({ key: 'plan:none', title: 'Nothing to plan', text: 'The part has no features the planner knows yet.', actions: [{ label: 'Back to the part', run: () => job.go('part') }] }); return; }
    const r = mine();
    r.results = {}; r.err = null;
    job.clearCards('plan:');
    for (const sk of skipped) job.card({ key: `plan:skip:${sk.id}`, title: `${sk.name} is not planned`, text: sk.why, kind: 'warn', actions: [{ label: 'Understood', run: () => job.clearCards(`plan:skip:${sk.id}`) }] });
    await Promise.all(ALTS.map(async ([alt, , api]) => {
      const s = { ...spec, features: spec.features.map(f => ({ ...f, intent: { ...f.intent, priority: api } })) };
      const ctl = runTask(app, '/api/intent/solve', { job_spec: s }, { onUpdate: t => { r.tasks[alt] = { ...r.tasks[alt], t }; job.paint(); } });
      r.tasks[alt] = { ctl, t: null };
      const res = await ctl.promise;
      delete r.tasks[alt];
      if (res.ok) r.results[alt] = res.data; else if (!res.cancelled) r.err = res.error;
      job.paint();
    }));
    const pickAlt = doc.job.priority || 'balanced';
    if (r.results[pickAlt]) choose(pickAlt, { quiet: true });
    const got = r.results[pickAlt];
    if (r.err) lastWhy = plainError(r.err);
    else if (got && !got.ok) { const g = refusalGroups(got, job.doc())[0]; lastWhy = g ? refusalText(g) : 'the plan cannot hold everything'; }
    questions();
    job.paint();
  }
  /** one page in the setup frame: how a mill part whose outline goes through it is held. The answer is
   *  kept with the job (features op "outline"), the setups are made from it, and the plan goes on. */
  async function askHold(ask) {
    const q = holdQuestion(ask, lenUnit());
    const st = await runSetup(app, { id: 'job-outline-hold', title: 'Holding the part', state: { hold: null },
      steps: [{ id: 'hold', title: q.title, line: q.line, body: { type: 'choice', key: 'hold', options: q.options },
        canContinue: s => (s.hold ? true : 'Choose one.'), next: 'Plan it' }] });
    if (!st || !st.hold) return false;
    const r = await job.feature({ op: 'outline', hold: st.hold }, 'how the part is held');
    return !!r;
  }
  // the Plan step plans by itself when it opens with nothing planned ("Make the plan" was a second
  // press after "Plan it": UX inventory G19); once per part, so a refusal is not repeated in a loop
  let autoFor = null;
  function autoPlan() {
    const doc = job.doc();
    const r = mine();
    if (job.lock() || !doc.job.material || !doc.setups[0].features.length || doc.setups[0].fixture && doc.setups[0].fixture.refused) return;
    if (Object.keys(r.tasks).length || Object.keys(r.results).length || r.reloading) return;
    if (doc.job.plan && doc.job.plan.plan_id && r.tried !== doc.job.plan.plan_id) return;   // reload() brings the kept plan back first
    const key = `${planRunKey(job.name(), job.setupId())}|${JSON.stringify(doc.setups[0].features.map(f => [f.id, f.matters, f.depth]))}|${doc.job.material}`;
    if (autoFor === key) return;
    autoFor = key;
    setTimeout(() => plan(), 0);
  }
  /** open each feature the plan cannot hold to the tolerance the planner says holds here, then plan again */
  async function loosen() {
    const doc = job.doc();
    const targets = loosenTargets(mine().results, doc);
    if (!targets.length) {
      toast('Tolerance is not what stops these features. Open each one on the Part step to change it.', 'warn', { title: 'Loosen what matters' });
      job.go('part');
      return;
    }
    const names = [];
    for (const t of targets) {
      const f = doc.setups[0].features.find(x => x.id === t.fid);
      const it = f.intent || {};
      const label = `${f.name}: ±${fmtTol(t.tolerance_mm)} (was ±${fmtTol(it.tolerance_mm)})`;
      const ok = await job.feature({ op: 'mark', id: f.id, matters: f.matters || 'dontcare', tolerance_mm: t.tolerance_mm, finish: it.finish || 'machined', ...(it.ra_um ? { ra_um: it.ra_um } : {}) }, label);
      if (!ok) return;
      names.push(label);
    }
    toast(`Loosened to what this machine holds: ${names.join(', ')}. Planning again.`, 'ok', { title: 'Loosen what matters' });
    job.clearCards('plan:');
    await plan();
  }
  function choose(alt, { quiet = false } = {}) {
    const res = mine().results[alt];
    if (!res) return;
    job.setJob(`plan: ${alt}`, j => ({ ...j, priority: alt, plan: { alt, ok: !!res.ok, plan_id: res.plan_id, time_s: res.predicted_time_s, errors: res.errors || [], at: new Date().toISOString() },
      stale: (j.stale || []).filter(x => x !== 'plan') }));
    if (!quiet) job.log('plan', `chose ${alt}: about ${fmtSecs(res.predicted_time_s)}`);
    job.stale('plan');
    job.unstale('plan');
  }
  function questions() {
    const r = mine();
    const res = r.results[(job.doc().job.plan || {}).alt] || r.results.balanced || Object.values(r.results)[0];
    if (!res) return;
    // one card per reason, the features that share it named together, and only the actions that can help
    // a fixture's tolerances follow the part's (the server refuses a mark on it): nothing here to loosen
    const canLoosen = job.doc().setups[0].role !== 'fixture' && loosenTargets(r.results, job.doc()).length > 0;
    const cur = (job.doc().job.plan || {}).alt;
    const safer = r.results.accurate && cur !== 'accurate' && plannedChoices(r.results.accurate).length > plannedChoices(res).length;
    for (const g of refusalGroups(res, job.doc())) {
      const acts = [];
      // what is under and around the stock (parallels, vise jaws, clamps, screws) is changed in Setup, not with a tool
      const stack = /over the parallel|where the vise jaw is|runs over (clamp|screw)/.test(g.text);
      if (stack) acts.push({ label: 'Change the setup', kind: 'primary', run: () => job.go('setup') });
      else if (g.add || /Tool library|too wide|reaches|wider than|too big for its corners/.test(g.text)) acts.push({ label: 'Open the tool library', kind: 'primary', run: openTools });
      if (canLoosen && /tighter than this machine|bends more/.test(g.text)) acts.push({ label: 'Loosen what matters', run: () => loosen() });
      if (safer) acts.push({ label: 'Try safest', run: () => choose('accurate') });
      if (g.fids.length) acts.push({ label: 'Back to the part', run: () => job.go('part') });
      job.card({ key: `plan:err:${g.text}|${g.add || ''}`, kind: 'bad', title: g.fids.length > 1 ? `${g.fids.length} features cannot be planned` : 'This cannot be planned', text: refusalText(g), actions: acts });
    }
    const off = res.not_in_library || [];
    if (off.length) job.card({ key: 'plan:offlib', kind: 'warn', title: `Not in your tool library: ${off.map(k => (/^\d+$/.test(String(k)) ? `T${k}` : k)).join(', ')}`,
      text: 'This plan uses a cutter your library does not list (or has none left of). Add it to the library if you have it, or plan again so the planner picks from what you own.',
      actions: [{ label: 'Open the tool library', run: openTools }, { label: 'Plan again', kind: 'primary', run: () => plan() }] });
    // a plan from typical values: one chip on the plan, not a card (the server's sentence is its tooltip)
    // a part that comes loose has its own card on the plan, with the tabs button (stack.py words it for the API)
    for (const w of (res.warnings || []).filter(x => !/^this plan rests on default values/.test(x) && !/comes loose when the cut breaks through/.test(x))) job.card({ key: `plan:warn:${w}`, kind: 'warn', title: 'Worth knowing', text: w, actions: [{ label: 'OK', run: () => job.clearCards(`plan:warn:${w}`) }] });
    const nt = res.next_test;
    if (nt && nt.test && nt.share_of_variance > 0.2) {
      const testId = String(nt.test).split(':')[1];
      job.card({ key: 'plan:learn', title: 'One test would tighten this plan', text: `Your machine's ${paramWord(nt.param)} is ${({ default: 'a typical value, not measured', estimated: 'an estimate', assumed: 'assumed' })[nt.confidence] || nt.confidence}. Measuring it would tighten this plan and every plan after it.`,
        actions: [{ label: 'Run the test', kind: 'primary', icon: 'wizard', run: () => { app.setTab('machines'); app.views.machines.select(job.doc().machine); setTimeout(() => app.views.machines.startTest(testId), 400); } }, { label: 'Not now', run: () => job.clearCards('plan:learn') }] });
    }
  }

  function openTools() { app.setTab('machines'); setTimeout(() => app.views.machines.showTools(), 300); }

  function render() {
    const doc = job.doc();
    if (!doc.setups[0].features.length) return h('div', { class: 'empty' }, 'Bring the part in first.', button('Go to Part', { onClick: () => job.go('part') }));
    if (!doc.job.material) return h('div', { class: 'card warn' }, 'Pick the material at the top first: the plan depends on it.');
    const r = mine();
    const lock = job.lock();
    const busy = Object.entries(r.tasks);
    const chosen = doc.job.plan;
    const stale = (doc.job.stale || []).includes('plan');
    const parts = [];
    const fxw = doc.setups[0].fixture || {};
    if (fxw.refused) parts.push(h('div', { class: 'card bad', 'data-fixture': 'refused' }, h('b', {}, 'This setup cannot be held'), h('div', {}, fxw.refused)));
    else if (fxw.kind) parts.push(h('div', { class: 'note' }, `Planned against the ${fxw.kind === 'plate' ? 'fixture plate' : 'soft jaws'} OtterCNC designed for it: no cut goes into them.`));
    else if (doc.setups[0].role === 'fixture') parts.push(h('div', { class: 'note' }, 'A fixture OtterCNC designed: plan and cut it before the setup it holds.'));
    if (busy.length) {
      const ts = busy.map(([, v]) => v.t).filter(Boolean);
      const t = { progress: ts.length ? ts.reduce((a, x) => a + (+x.progress || 0), 0) / ALTS.length : 0, stage: ts[0] ? ts[0].stage : 'starting', elapsed_s: ts[0] ? ts[0].elapsed_s : 0, eta_s: ts.length ? Math.max(...ts.map(x => +x.eta_s || 0)) : null };
      parts.push(taskBar(t, { label: 'Planning three ways', onCancel: () => busy.forEach(([, v]) => v.ctl && v.ctl.cancel()) }));
    } else parts.push(h('div', { class: 'row' }, button('Plan again', { icon: 'solve', tip: 'Plans it three ways (fastest, balanced, safest); about a minute, nothing moves', disabled: lock, kind: chosen && !stale && Object.keys(r.results).length ? '' : 'primary', onClick: plan }),
      stale && chosen ? h('span', { class: 'badge warn' }, 'the part changed since this plan') : null,
      lock ? h('span', { class: 'badge warn' }, lock) : null));
    if (r.err) parts.push(h('div', { class: 'card bad' }, `The planner refused: ${plainError(r.err)}`));
    // before the first plan: what goes into it, so the page says what pressing the button does (B9)
    if (!busy.length && !Object.keys(r.results).length) parts.push(inputsEl(doc));
    const have = ALTS.filter(([a]) => r.results[a]);
    if (have.length) {
      parts.push(h('div', { class: 'alts' }, have.map(([a, label]) => {
        const res = r.results[a];
        const worst = worstError(res);
        const none = !plannedChoices(res).length;
        const b = h('button', { class: `alt${chosen && chosen.alt === a ? ' on' : ''}${res.ok ? '' : ' bad'}`, type: 'button', 'data-alt': a },
          h('b', {}, label), h('span', { class: 'big mono' }, none ? 'no plan' : fmtSecs(res.predicted_time_s)), worst == null ? null : h('small', {}, `worst predicted error ${fmtTol(worst)}`), res.ok ? null : h('small', { class: 'bad' }, none ? 'nothing can be planned' : 'cannot hold everything'));
        if (lock) b.disabled = true;
        b.addEventListener('click', () => { if (job.lock()) return; choose(a); job.clearCards('plan:'); questions(); job.paint(); });
        return b;
      })));
      // say it when two of them came out as one plan, so the cards do not look broken
      const sig = a => JSON.stringify(Object.entries(r.results[a].choices || {}).map(([k, c]) => [k, c && c.pins]));
      const same = [];
      for (let i = 1; i < have.length; i++) for (let k = 0; k < i; k++) if (sig(have[i][0]) === sig(have[k][0]) && plannedChoices(r.results[have[i][0]]).length) { same.push(`${have[i][1]} is the same plan as ${have[k][1]}`); break; }
      if (same.length && !busy.length) parts.push(h('div', { class: 'note' }, `${same.join('; ')}: the planner found no gentler cut that differs on this job.`));
    }
    // no alternative planned anything: say why, in the server's words, where the plan would be
    if (have.length && !busy.length && have.every(([a]) => !plannedChoices(r.results[a]).length)) {
      // the server's no_plan rows, said once over the three strategies, features with one reason together
      const groups = refusalGroups(have.map(([a]) => r.results[a]), doc);
      const rows = have.flatMap(([a]) => r.results[a].no_plan || []);
      const nt = (rows.find(x => x.next_test && x.next_test.test) || {}).next_test;
      const toMachines = () => { app.setTab('machines'); app.views.machines.select(doc.machine); };
      const tools = groups.some(g => g.add || /Tool library|too wide|reaches|wider than/.test(g.text));
      const canLoosen = loosenTargets(r.results, doc).length > 0;
      parts.push(h('div', { class: 'card bad noplan' }, h('b', {}, `No plan on ${machineName(doc)}`),
        h('ul', {}, (groups.length ? groups.map(refusalText) : ['Nothing holds what you asked for.']).map(w => h('li', {}, w))),
        h('div', { class: 'row wrap' }, tools ? button('Open the tool library', { kind: 'primary', onClick: openTools }) : null,
          canLoosen ? button('Loosen what matters', { onClick: () => loosen() }) : null,
          nt && !tools ? button(`Measure ${keyWords(nt.param || nt.test).toLowerCase()}`, { icon: 'wizard', tip: 'The test that would most help this plan', onClick: toMachines }) : null,
          button('Back to the part', { onClick: () => job.go('part') }))));
    }
    const res = chosen && r.results[chosen.alt];
    if (res && plannedChoices(res).length) {
      const st = stockFrame(doc.setups[0]);
      const matName = (MATERIALS.find(m => m.value === doc.job.material) || { label: doc.job.material }).label;
      const typ = (res.warnings || []).find(x => /^this plan rests on default values/.test(x));
      parts.push(h('div', { class: 'planwords' }, h('h3', {}, `The plan (${(ALTS.find(x => x[0] === chosen.alt) || [])[1]})`, typ ? h('span', { class: 'badge warn chipwarn', 'data-tip': plainError(typ) }, 'Typical values: wide margins') : null),
        h('p', {}, `Cut from ${matName}, a blank of at least ${sizeText([st.x, st.y, st.z], app.units(), 1)}, about ${fmtSecs(res.predicted_time_s)} of cutting${doc.job.quantity > 1 ? ' each' : ''}.`),
        quantityEl(doc, res),
        h('ol', {}, planWords(res, doc, undefined, isHaas(app, doc.machine) ? k => haasToolWords(k, (doc.job.setup || {}).pockets) : undefined).filter(w => (res.choices || {})[w.fid]).map(w => h('li', { class: w.ok ? '' : 'bad' }, w.text)),
          refusalGroups(res, doc).filter(g => g.fids.length).map(g => h('li', { class: 'bad' }, refusalText(g)))),
        h('div', { class: 'row' }, button('Set it up', { icon: 'setup', kind: 'primary', disabled: job.lock() || (res.ok ? '' : 'The plan cannot hold everything yet'), onClick: () => job.openSetup() }))));
      // a part cut free with nothing under it and no tabs comes loose: offer the tabs (tools/intent/stack.py)
      const loose = ((res.stack || {}).loose || []).filter(fid => doc.setups[0].features.some(f => f.id === fid));
      if (loose.length) {
        const names = loose.map(fid => (doc.setups[0].features.find(f => f.id === fid) || { name: fid }).name);
        parts.push(h('div', { class: 'card warn', 'data-loose': '1' }, h('b', {}, `${names.join(', ')} ${names.length > 1 ? 'come' : 'comes'} loose when the cut breaks through`),
          h('div', { class: 'note' }, 'Nothing is under the stock there. Tabs keep the part attached until you cut them by hand.'),
          h('div', { class: 'row' }, button('Add tabs and plan again', { icon: 'solve', kind: 'primary', onClick: () => {
            job.edit('add tabs', d => Object.freeze({ ...d, setups: d.setups.map((s0, i) => (i ? s0 : { ...s0, features: s0.features.map(f => (loose.includes(f.id) ? { ...f, geometry: { ...f.geometry, tabs: { width: 6, height: 1.5, ...((f.geometry || {}).tabs || {}), count: 4 } } } : f)) })) }));
            job.stale('part'); plan();
          } }))));
      }
      const sv = searchView(res, doc);
      if (sv) parts.push(sv);
      parts.push(hoodEl(res, doc));
    } else if (chosen && !busy.length) parts.splice(1, 0, h('div', { class: 'note' }, `Chosen last time: ${planSummary(chosen)}. The plan's moves are kept only while the job is open: plan again to see them and write the job.`));
    return h('div', { class: 'planview' }, parts);
  }
  // how many parts (UX inventory G4: it sat in the job bar, far from the only thing it changes)
  function quantityEl(doc, res) {
    const q = doc.job.quantity || 1;
    const st = stepper({ value: q, step: 1, min: 1, max: 999, unit: 'parts', digits: 0, label: 'How many', width: '110px',
      onChange: v => { job.setJob('quantity', j => ({ ...j, quantity: Math.max(1, Math.round(v)) })); job.paint(); } });
    return h('div', { class: 'row qtyrow' }, h('span', { class: 'muted' }, 'How many'), st, q > 1 ? h('span', { class: 'muted' }, `about ${fmtSecs(res.predicted_time_s * q)} for all ${q}`) : null);
  }
  function inputsEl(doc) {
    const s0 = doc.setups[0];
    const st = stockFrame(s0);
    const matName = (MATERIALS.find(m => m.value === doc.job.material) || { label: doc.job.material }).label;
    const matters = s0.features.filter(f => ['fit', 'tolerance'].includes(f.matters));
    const pri = (ALTS.find(a => a[0] === (doc.job.priority || 'balanced')) || [])[1];
    return h('div', { class: 'planin' }, h('h3', {}, 'What the plan works from'),
      h('div', { class: 'pg' },
        h('div', { class: 'l' }, 'Machine'), h('div', { class: 'v' }, machineName(doc)),
        h('div', { class: 'l' }, 'Material'), h('div', { class: 'v' }, `${matName}, a blank of ${sizeText([st.x, st.y, st.z], app.units(), 1)}`),
        h('div', { class: 'l' }, 'Features'), h('div', { class: 'v' }, `${s0.features.length}: ${s0.features.slice(0, 6).map(f => f.name).join(', ')}${s0.features.length > 6 ? ' …' : ''}`),
        h('div', { class: 'l' }, 'What matters'), h('div', { class: 'v' }, matters.length ? matters.map(f => `${f.name} ±${fmtTol(f.intent.tolerance_mm)}`).join(', ') : 'nothing marked: every size is cosmetic'),
        h('div', { class: 'l' }, 'Priority'), h('div', { class: 'v' }, pri)));
  }
  function machineName(doc) { const m = (app.settings().machines || []).find(x => x.id === doc.machine); return m ? m.name : 'this machine'; }
  function hoodEl(res, doc) {
    const d = h('details', { class: 'hood' }, h('summary', {}, icon('explain', 14), 'Plan details'));
    if (hood) d.open = true;
    d.addEventListener('toggle', () => { if (hood !== d.open) { hood = d.open; job.paint(); } });
    if (!d.open) return d;
    d.append(h('ol', { class: 'plandetail' }, planWords(res, doc).filter(w => w.detail).map(w => h('li', {}, w.detail))));
    d.append(h('table', { class: 'kvt' }, h('tr', {}, ...['Feature', 'Tool', 'Dial', 'Depth/pass', 'Stepover', 'Feed', 'Time', 'Error', 'Chatter risk', 'Bound by'].map(x => h('th', {}, x))),
      plannedChoices(res).map(([fid, c]) => h('tr', {}, h('td', {}, (doc.setups[0].features.find(f => f.id === fid) || {}).name || fid), h('td', {}, /^\d+$/.test(String(c.tool)) ? `T${c.tool}` : c.tool), h('td', { class: 'n' }, c.dial),
        h('td', { class: 'n' }, fmt(c.ap_mm, 2)), h('td', { class: 'n' }, `${Math.round(c.ae_frac * 100)} %`), h('td', { class: 'n' }, `${c.feed_clear}/${c.feed_wall}`), h('td', { class: 'n' }, fmtSecs(c.time_s)),
        h('td', { class: 'n' }, fmtTol(c.pred_error_mm)), h('td', { class: 'n' }, fmt(c.chatter_risk, 2)), h('td', {}, bindWord(c.binding).split(' (')[0])))),
      h('div', { class: 'row' }, button('Watch the toolpath', { icon: 'simulate', onClick: () => preview(res, doc) }),
        button(removal ? 'Hide stock removal' : 'Show stock removal', { icon: 'stock', kind: removal ? 'primary' : '', tip: 'The stock after this plan, as a heightfield on the twin (2.5D: flat-bottom tool shape)', onClick: () => toggleRemoval(res, doc) }),
        removal ? h('small', { class: 'muted' }, `${fmt(removal.removed_mm3 / 1000, 2)} cm³ removed`) : null));
    return d;
  }
  function preview(res, doc) {
    const tr = trackFromPlan(res, doc, doc.setups[0], app.limits(), 0);
    if (!tr) return;
    const wz = (app.getState().twin || {}).work_zero;
    const off = wz && wz.every(v => v != null) ? wz : [-app.travel.X / 2, -app.travel.Y / 2, -app.travel.Z + 20];
    previewOff = off;
    previewPts = tr.pts.map(p => [p[0] + off[0], p[1] + off[1], p[2] + off[2]]);
    previewTrack = { ...tr, segs: tr.segs || [] };
    previewColour = colourFn(previewTrack, 'kind');
    split = true;
    app.player.load({ ...tr, pts: previewPts });
    app.player.play();
    job.paint();
  }
  let previewPts = null, previewOff = [0, 0, 0], previewTrack = null, previewColour = null, split = false, removal = null;
  function zeroOf() {
    const wz = (app.getState().twin || {}).work_zero;
    return wz && wz.every(v => v != null) ? wz : [-app.travel.X / 2, -app.travel.Y / 2, -app.travel.Z + 20];
  }
  function toggleRemoval(res, doc) {
    removal = removal ? showRemoval(app, null, null, null, false) : showRemoval(app, res, doc.setups[0], zeroOf(), true);
    if (removal) { split = true; app.scene.setLayer && app.scene.setLayer('stock', true); }
    job.paint();
  }

  return {
    get view() { return split ? 'split' : 'center'; },
    render() { reload(); autoPlan(); return render(); },
    /** plan it now (Part's "Plan it", Setup's "plan again"): resolves when the three plans are in */
    run: () => plan(),
    /** why the last plan did not come out (one sentence), '' when it did */
    why: () => lastWhy,
    leave() { split = false; previewPts = null; previewTrack = null; if (app.player.track && app.player.pause) app.player.pause(); if (removal) { removal = null; showRemoval(app, null, null, null, false); } for (const v of Object.values(mine().tasks)) if (v.ctl) v.ctl.cancel(); },
    drawing() {
      if (!previewPts) return {};
      const sm = app.player.track ? app.player.sample() : null;
      // the move-type colours the Cut player uses (segment i of the plan ends at point i)
      // the player samples the track in work mm; the drawing is in machine mm
      const at = sm && sm.p ? [sm.p[0] + previewOff[0], sm.p[1] + previewOff[1], sm.p[2] + previewOff[2]] : null;
      return { toolpath: { pts: previewPts, upTo: sm ? sm.idx : previewPts.length - 1, at,
        colorOf: previewColour, dashed: i => (previewTrack.segs[i + 1] || {}).kind === 'air' } };
    },
    results: () => ownResults(),
    /** the header's priority: the three are planned together, so pick that one when it is planned (true) */
    pick(alt) { if (!mine().results[alt]) return false; choose(alt); job.clearCards('plan:'); questions(); return true; },
    reload,
  };
  /** after a restart: the kept plan from the server, so Setup can write it without planning again */
  async function reload() {
      const r = mine(), ch = job.doc().job.plan;
      if (!ch || !ch.plan_id || r.results[ch.alt] || r.reloading || r.tried === ch.plan_id) return false;
      r.tried = ch.plan_id;
      r.reloading = true;
      const g = await app.get(`/api/intent/plans/${encodeURIComponent(ch.plan_id)}`);
      r.reloading = false;
      if (!g.ok) return false;
      r.results = { ...r.results, [ch.alt]: g.data };
      job.paint();
      return true;
  }
}
