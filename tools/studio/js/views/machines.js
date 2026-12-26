// Machines tab: your machines (settings), the starting templates and the tool library, and for the
// selected machine its page: what it can hold (every profile value with confidence, source and
// age), the equipment on hand, its history, and the Learn tests ranked "most valuable next" for
// this machine and the user's goals. Each test opens in the setup assistant (js/flows/learn.js):
// pages made from the test's definition, the wizard moving the machine itself, the server's
// phases and safety gates underneath (learn/programme.py, learn/run.py).
import { h, icon, $, fmt } from '../core/dom.js';
import * as C from '../core/commands.js';
import { section, button, checkbox, statusIcon } from '../ui/components.js';
import { toast, modal, menu } from '../ui/overlay.js';
import { emptyState } from '../ws/mfg_sim.js';
import { toolLibrary } from './toollib_view.js';
import { importWords } from '../ws/toollib.js';
import { paramInUnits, nameInUnits } from '../ws/units.js';
import { importFromUrl, exportBundle } from './machine_extra.js';
import { haasCard } from './machine_haas.js';
import { keyWords, plainNote, fmtVal } from '../core/humane.js';
import { planView, planList, historyRows, shownParam as shownParamOf } from './machines_plan.js';
import { openLearnTest, prettyKey as learnKey } from '../flows/learn.js';
import { SHOP, shopFrom } from '../flows/firstrun.js';

const GROUPS = [
  ['Motion', /^(lost_motion|steps_per_mm|backlash|repeat|max_rate|accel|runner|travel)/], ['Stiffness', /^(stiffness|deflection)/],
  ['Spindle', /^spindle/], ['Cutting', /^(chatter|cut_force)/], ['Probing', /^prob/], ['Other', /./],
];
const groupOf = k => GROUPS.find(([, r]) => r.test(k))[0];
const CONF_STATUS = { measured: 'valid', estimated: 'warning', default: 'error' };
// the profile keys a machinist would not read as words (hunt polish 3)
const NAMES = { runner_feed_cap_xy_mm_min: 'Fastest feed on X and Y (mm/min)', runner_feed_cap_z_mm_min: 'Fastest feed on Z (mm/min)', deflection_tool_mm_per_n: 'Bit deflection per newton (mm/N)',
  surface_tilt_mm_per_m: 'Bed tilt (mm per m)', surface_residual_mm: 'Bed flatness after tilt (mm)', pitch_error_x_um_per_m: 'X position error (µm per m)',
  squareness_xy_deg: 'Gantry squareness (°)', mic_clipped_dials: 'Dials where the microphone clipped', periodic_error_x_um: 'X repeating error (µm)' };
const prettyKey = k => NAMES[k] || learnKey(k);
const shownParam = (k, v, unit, pr) => shownParamOf(k, v, unit, pr, prettyKey);
const unitWords = u => String(u || '').replace(/\bum\b/g, 'µm').replace(/\^2/g, '²').replace(/\^3/g, '³');

export function machinesView(app) {
  const W = 'machines';
  const st = { machine: null, profile: null, programme: null, catalog: null, page: null, library: null, session: null, sel: null, view: 'programme', history: {}, err: null, busy: false };
  const planShown = new Set();
  const avail = () => app.available('learn');
  const notHere = () => (avail() === false ? app.NOT_HERE('learn') : '');
  const mid = () => st.machine;
  const tools = toolLibrary(app, { paint: () => paint(), onBack: () => { st.view = 'programme'; paint(); } });
  const haasInfo = {};

  // ---------------------------------------------------------------- data
  async function load() {
    if (avail() === false) { paint(); return; }
    const mine = app.settings().machines || [];
    if (!mine.some(x => x.id === st.machine)) st.machine = app.settings().active_machine || (mine[0] && mine[0].id) || null;
    st.err = null;
    if (!st.machine) { st.profile = null; st.programme = null; paint(); return; }
    const p = await app.get(`/api/learn/${st.machine}/profile`);
    const kind = p.ok && p.data ? p.data.kind : 'router';
    const ctl = encodeURIComponent((p.ok && p.data && p.data.controller) || '');   // LinuxCNC machines get their own tests
    const [g, c, pg, pl, cf] = await Promise.all([app.get(`/api/learn/${st.machine}/state`), app.get(`/api/learn/catalog?kind=${kind}&controller=${ctl}`), app.get(`/api/studio/machines/${st.machine}/page`),
      app.get(`/api/tester/plan/${st.machine}`), app.get(`/api/studio/machines/${st.machine}/configuration`)]);
    st.conf = cf.ok ? cf.data : null;
    st.plan = pl.ok ? pl.data : null;
    st.profile = p.ok ? p.data : null;
    st.programme = g.ok ? g.data : null;
    st.catalog = c.ok ? c.data : null;
    st.page = pg.ok ? pg.data : null;
    st.session = st.programme ? st.programme.session : null;
    st.err = [p, g, c].find(r => !r.ok)?.error || null;
    // a test in progress comes first (after a reload or a restart too); else a new machine opens on
    // the plan made for this tester, until they go to the machine page
    const fresh = !planShown.has(st.machine);
    planShown.add(st.machine);
    if (st.plan && !st.plan.dismissed && st.view === 'programme' && fresh) { st.view = 'plan'; app.track('plan_view'); }
    paint();
  }
  async function act(path, body, what) {
    st.busy = true; paint();   // paint never throws (safe below): the request always goes out
    const r = await app.post(`/api/learn/${mid()}/${path}`, body);
    st.busy = false;
    if (!r.ok) { app.refuse(what, r.error); paint(); return null; }
    if (r.data && r.data.phase) st.session = r.data;
    await load();
    return r.data;
  }
  const testOf = id => (st.catalog ? st.catalog.tests.find(t => t.id === id) : null);

  // ---------------------------------------------------------------- commands
  const open = () => (st.session && !['done', 'aborted', 'failed'].includes(st.session.phase));
  C.register(
    { id: 'studio.machines.next', ws: W, label: 'Run the next test in the plan', short: 'Next test', icon: 'wizard', enabled: () => notHere() || (!st.machine ? 'Add a machine first' : open() ? '' : !nextTest() ? 'Nothing left in the plan' : ''), run: () => startTest(open() ? st.session.test_id : nextTest()) },
    { id: 'studio.machines.add', ws: W, label: 'Add a machine…', short: 'Add', icon: 'plus', run: () => app.openAddMachine() },
    { id: 'studio.machines.import', ws: W, label: 'Import a machine profile file…', short: 'Import', icon: 'import', run: () => importFile() },
    { id: 'studio.machines.export', ws: W, label: 'Export this machine\'s profile file', short: 'Export', icon: 'export', enabled: () => (st.machine ? '' : 'Select a machine'), run: () => exportFile() },
    { id: 'studio.machines.library', ws: W, label: 'Machine presets', short: 'Presets', icon: 'template', run: () => { st.view = 'library'; loadLibrary(); paint(); } },
    { id: 'studio.machines.tools', ws: W, label: 'Tool library', short: 'Tools', icon: 'tool', run: () => showTools() },
    { id: 'studio.machines.importurl', ws: W, label: 'Import a machine profile from a URL…', short: 'From URL', icon: 'import', run: () => importFromUrl(app, added => { st.machine = added; st.view = 'programme'; load(); }) },
    { id: 'studio.machines.bundle', ws: W, label: 'Export every machine and the tool library (bundle)', short: 'Bundle', icon: 'export', enabled: () => ((app.settings().machines || []).length ? '' : 'Add a machine first'), run: () => exportBundle(app) },
  );
  /** the next Learn step of the plan (GET /api/tester/plan: the one plan, on the overview and the machine page) */
  const nextTest = () => { const s = st.plan && st.plan.steps.find(x => x.kind === 'learn' && !x.done); return s ? s.test_id : null; };
  async function importFile() {
    const inp = h('input', { type: 'file', accept: '.json,application/json', style: { display: 'none' } });
    inp.addEventListener('change', async () => {
      const f = inp.files[0];
      if (!f) return;
      let data;
      try { data = JSON.parse(await f.text()); } catch { toast(`${f.name} is not JSON`, 'bad', { title: 'Import' }); return; }
      const r = await app.post('/api/studio/machines', { from: 'file', file: data });
      if (!r.ok) { toast(r.error, 'bad', { title: `Import · ${f.name}` }); return; }
      app.set({ settings: r.data });
      st.machine = r.data.added; st.view = 'programme';
      toast(importWords(r.data, f.name), 'ok');
      load();
    });
    document.body.append(inp); inp.click(); inp.remove();
  }
  async function exportFile() {
    const r = await app.get(`/api/studio/machines/${st.machine}/export`);
    if (!r.ok) { toast(r.error, 'bad', { title: 'Export' }); return; }
    const a = h('a', { href: URL.createObjectURL(new Blob([JSON.stringify(r.data, null, 1)], { type: 'application/json' })), download: `${st.machine}.studio-machine.json` });
    document.body.append(a); a.click(); a.remove();
  }
  async function loadLibrary() {
    const r = await app.get('/api/studio/library');
    st.library = r.ok ? r.data.profiles : [];
    paint();
  }
  async function addFromLibrary(key) {
    const r = await app.post('/api/studio/machines', { from: 'library', key });
    if (!r.ok) { toast(r.error, 'bad', { title: 'Add from library' }); return; }
    app.set({ settings: r.data });
    st.machine = r.data.added; st.view = 'programme';
    toast(`Added ${r.data.added}: values marked default are typical, not measured on your machine`, 'ok');
    load();
  }
  /** every test opens in the setup assistant; when it ends the page shows what changed */
  async function startTest(id) {
    if (!id || !st.machine) return;
    app.track('learn_start', id);
    try { await openLearnTest(app, st.machine, id, { onEnd: () => { st.view = st.view === 'plan' ? 'plan' : 'programme'; load(); } }); }
    catch (e) { toast(String(e.message || e), 'bad', { title: 'Tests' }); }
  }
  async function changeConfiguration() {
    try { await app.openConfigure(st.machine, { onDone: () => { paintList(); load(); } }); }
    catch (e) { toast(String(e.message || e), 'bad', { title: 'Change configuration' }); }
  }
  function showTools() { st.view = 'tools'; tools.load(); paint(); }
  C.register({ id: 'studio.learn.abort', ws: W, label: 'Abort this Learn session', short: 'Abort', icon: 'close', enabled: () => (open() ? '' : 'No open session'), run: abortSession });
  async function abortSession() {
    const body = 'The steps done so far are kept in the session log; nothing is written to the profile.';
    if (!(await modal({ title: 'Abort this learn session?', body, ok: 'Abort session', danger: true }))) return;
    await act('session/abort', { reason: 'aborted in Studio' }, 'abort');
    st.view = 'programme'; load();
  }

  // ---------------------------------------------------------------- left: your machines
  const CONN = { 'this-server': 'on this computer', serial: 'USB serial', linuxcnc: 'LinuxCNC bridge', haas: 'Haas, read only', 'profile-only': 'not connected yet' };
  function paintList() {
    if (app.getState().ws !== W) return;
    const mine = app.settings().machines || [];
    $('browserBody').replaceChildren(h('div', { class: 'mlist' },
      mine.length ? mine.map(m => {
        const r = h('button', { class: `mrow${m.id === st.machine ? ' on' : ''}`, type: 'button', 'data-machine': m.id },
          icon('machine', 16), h('span', { class: 'mt' }, h('b', {}, m.name), h('small', { class: 'muted' }, CONN[m.connection.kind] || m.connection.kind)),
          m.id === app.settings().active_machine ? h('span', { class: 'badge ok', 'data-tip': 'Control drives this machine' }, 'active') : null);
        r.addEventListener('click', () => { st.machine = m.id; st.sel = null; st.view = 'programme'; load(); });
        return r;
      }) : h('div', { class: 'empty' }, 'No machines yet.'),
      h('div', { class: 'mactions' },
        button('Add a machine', { icon: 'plus', kind: 'primary', onClick: () => app.openAddMachine() }),
        button('Tool library', { icon: 'tool', kind: st.view === 'tools' ? 'primary' : '', onClick: () => C.run('studio.machines.tools') }),
        mine.length ? button('Export bundle', { icon: 'export', onClick: () => C.run('studio.machines.bundle') }) : null)));
  }

  // ---------------------------------------------------------------- inspector: one parameter
  function paintInspector() {
    if (app.getState().ws !== W) return;
    const host = $('inspector');
    const pr = st.profile;
    if (st.view === 'tools') { host.replaceChildren(tools.inspector()); return; }
    if (!pr) { host.replaceChildren(h('div', { class: 'empty' }, notHere() || st.err || 'Loading the profile…')); return; }
    const k = st.sel;
    if (!k || !pr.params[k]) {
      const pg = st.page;
      const hist = pg ? pg.history : [];
      // in the shop's units: an inch shop reads in/min and steps per inch, not mm/min and steps per mm
      const unitOf = k => ((pr.params || {})[k] || {}).unit;
      const sh = (k, v) => shownParam(k, v, unitOf(k), pr);
      const rows = historyRows(hist, { name: k => nameInUnits(sh(k).name, sh(k).unit, app.units()),
        val: (v, k) => fmtVal(paramInUnits(sh(k, v).v, sh(k).unit, app.units())[0]) });
      host.replaceChildren(section('l-hist0', 'History', rows.length ? h('div', { class: 'histlist' }, rows.slice(0, 20).map(r => h('div', { class: 'hrow' },
        h('small', { class: 'muted' }, r.date), h('span', r.tip ? { 'data-tip': r.tip } : {}, r.text))))
        : h('div', { class: 'empty' }, 'Nothing changed yet. A test you accept appears here.')));
      return;
    }
    const p = pr.params[k];
    const pending = st.programme && st.programme.pending ? st.programme.pending[k] : null;
    const tests = st.catalog ? st.catalog.tests.filter(t => t.measures.includes(k)) : [];
    const hist = st.history[k];
    host.replaceChildren(...[
      h('div', { class: 'row' }, button('Machine history', { icon: 'history', kind: 'ghost', onClick: () => { st.sel = null; paint(); } })),
      section('l-param', nameInUnits(shownParam(k, p.value, p.unit, pr).name, shownParam(k, p.value, p.unit, pr).unit, app.units()), h('div', { class: 'pg' },
        h('div', { class: 'l' }, 'Value'), (([v, un]) => h('div', { class: 'v mono' }, h('b', {}, fmtVal(v)), ` ${unitWords(un)}`))((s => paramInUnits(s.v, s.unit, app.units()))(shownParam(k, p.value, p.unit, pr))),
        h('div', { class: 'l' }, 'Uncertainty'), h('div', { class: 'v mono' }, p.sigma != null ? `± ${fmtVal(paramInUnits(p.sigma, p.unit, app.units())[0])} ${unitWords(paramInUnits(p.sigma, p.unit, app.units())[1])}` : '-'),
        h('div', { class: 'l' }, 'Confidence'), h('div', { class: 'v', 'data-tip': p.confidence === 'measured' ? 'from a test on this machine' : p.confidence === 'estimated' ? 'from a fit, a vendor figure or a neighbouring tool' : 'a typical value for this kind of machine' }, statusIcon(CONF_STATUS[p.confidence] || 'none'), ` ${p.confidence === 'default' ? 'typical, not measured' : p.confidence}`),
        h('div', { class: 'l' }, 'Source'), h('div', { class: 'v note' }, sourceWords(p)),
        h('div', { class: 'l' }, 'Date'), h('div', { class: 'v' }, p.confidence === 'default' ? 'not measured' : p.date || '-'))),
      pending ? h('div', { class: 'card warn' }, h('div', { class: 'note' }, pending)) : null,
      section('l-meas', 'Measured by', tests.length ? h('div', {}, tests.map(t => h('div', { class: 'row between', style: { padding: '3px 0' } },
        h('span', {}, t.title, h('small', { class: 'muted' }, ` · ${t.minutes} min${t.cuts_metal ? ' · cuts metal' : ''}`)),
        button('Measure', { icon: 'wizard', kind: 'primary', disabled: open() ? 'A session is already open' : '', onClick: () => startTest(t.id) })))) : h('div', { class: 'empty' }, 'No test in the catalog measures this yet.')),
      section('l-hist', 'History', hist ? (hist.length ? h('table', { class: 'kvt' }, h('tr', {}, h('th', {}, 'Date'), h('th', {}, 'Value'), h('th', {}, 'By')), hist.slice(-8).reverse().map(r => h('tr', {}, h('td', {}, String(r.ts || r.date || '').slice(0, 16).replace('T', ' ')), h('td', { class: 'n' }, fmtVal((r.after || r).value)), h('td', {}, r.by || r.actor || (r.evidence && r.evidence.approved_by) || r.test || '')))) : h('div', { class: 'empty' }, 'No history rows.'))
        : h('div', {}, button('Load history', { icon: 'history', onClick: () => loadHistory(k) })), { open: false })].filter(Boolean));
  }
  async function loadHistory(k) {
    if (!k) return;
    const r = await app.get(`/api/learn/${mid()}/history?key=${encodeURIComponent(k)}`);
    st.history = { ...st.history, [k]: r.ok ? r.data.history : [] };
    paintInspector();
  }

  // ---------------------------------------------------------------- centre
  function paintCentre() {
    if (app.getState().ws !== W) return;
    const c = $('center');
    if (st.view === 'library') { c.replaceChildren(h('div', { class: 'center-pane' }, communityLibrary())); return; }
    if (st.view === 'tools') { c.replaceChildren(h('div', { class: 'center-pane' }, tools.render())); return; }
    if (notHere()) { c.replaceChildren(h('div', { class: 'center-pane' }, h('h2', {}, 'Machines'), h('p', { class: 'lead' }, notHere()))); return; }
    if (!st.machine) {
      c.replaceChildren(h('div', { class: 'center-pane' }, emptyState('machine', 'No machines yet', 'Add one to start.',
        button('Add a machine', { icon: 'plus', kind: 'primary', onClick: () => app.openAddMachine() }))));
      return;
    }
    if (!st.programme) { c.replaceChildren(h('div', { class: 'center-pane' }, h('p', { class: 'lead' }, st.err || 'Loading…'))); return; }
    let body;
    try {
      body = st.view === 'plan' && st.plan ? plan() : st.view === 'tests' ? library() : st.view === 'equipment' ? equipment() : programme();
    } catch (err) {
      // a screen that cannot be drawn never strands the session (hunt B4): say so, keep Abort working
      console.error('machines view', err);
      body = h('div', { class: 'card warn' }, h('b', {}, 'This screen could not be shown'), h('div', { class: 'note' }, 'OtterCNC logged the problem.'),
        h('div', { class: 'row' }, open() ? button('Abort this test', { icon: 'close', kind: 'danger', onClick: abortSession }) : null, button('Back to the machine', { icon: 'machine', onClick: () => { st.view = 'programme'; load(); } })));
    }
    c.replaceChildren(h('div', { class: 'center-pane' }, body));
  }
  function testTile(t, rec) {
    const tr = st.programme.tests[t.id] || {};
    const status = tr.status || 'never';
    const blocked = (rec && rec.blocked_by) || tr.blocked_by || [];
    const tile = h('button', { class: 'tile', type: 'button', 'data-test': t.id, 'data-tip': plainNote(t.why) },
      h('div', { class: 'tt' }, icon(t.cuts_metal ? 'cut' : 'measure', 16), t.title),
      h('div', { class: 'td' }, `Measures ${t.measures.slice(0, 3).map(prettyKey).join(', ')}${t.measures.length > 3 ? ` +${t.measures.length - 3}` : ''}`),
      h('div', { class: 'row', style: { gap: '6px' } }, h('span', { class: 'badge' }, `${t.minutes} min`), h('span', { class: `badge ${t.risk === 'high' ? 'bad' : t.risk === 'medium' ? 'warn' : 'ok'}` }, t.risk === 'none' ? 'no risk' : `${t.risk} risk`),
        t.cuts_metal ? h('span', { class: 'badge warn' }, 'cuts metal') : null,
        t.sim_ok ? h('span', { class: 'badge', 'data-tip': 'The simulator can run this test end to end' }, 'runs in the simulator')
          : t.moves || t.run === 'gauge' ? h('span', { class: 'badge warn', 'data-tip': 'The simulator only checks its plan: the run needs the real machine and instrument' }, `needs the real ${instrumentWord(t)}`) : null,
        h('span', { class: `badge ${status === 'done' ? 'ok' : status === 'failed' ? 'bad' : ''}` }, status === 'never' ? 'not run' : status),
        blocked.length ? h('span', { class: 'badge' }, `runs after ${blocked.map(blockWord).join(", ")}`) : null),
      rec ? h('div', { class: 'td' }, `Value ${fmt(rec.value, 2)} · cost ${fmt(rec.cost, 2)}`) : null);
    if (blocked.length) {   // a blocked test reads as waiting, and starts what it waits for (hunt2 learn minor 10)
      tile.classList.add('blocked');
      const first = blocked.find(id => testOf(id));
      tile.dataset.why = `Runs after ${blocked.map(blockWord).join(', ')}${first ? `: click to run ${testTitle(first)} first` : ''}`;
      if (!first) { tile.setAttribute('aria-disabled', 'true'); return tile; }
      tile.addEventListener('click', () => startTest(first));
      return tile;
    }
    tile.addEventListener('click', () => startTest(t.id));
    return tile;
  }
  /** what a test waits for, in words: a test title, or the probe that is off in this version */
  function blockWord(id) { return /^probe\b/.test(id) && !testOf(id) ? 'a probe (probing is off in this version)' : testTitle(id); }
  function instrumentWord(t) {
    const eq = (t.equipment || []).map(e => e.id);
    return eq.includes('force_gauge') ? 'force gauge' : eq.some(e => /dial/.test(e)) ? 'dial indicator' : eq.some(e => /probe|touch|sensor/.test(e)) ? 'probe' : 'machine';
  }
  function programme() {
    const pg = st.page;
    const caps = pg ? pg.capabilities : null;
    const next = pg ? pg.next.tests : [];
    const goals = (app.settings().goals || []);
    const mine = (app.settings().machines || []).find(m => m.id === st.machine);
    const ps = caps ? caps.params : [];
    const meas = ps.filter(p => p.confidence === 'measured').length;
    const isActive = app.settings().active_machine === st.machine;
    const pct = ps.length ? meas / ps.length : 0;
    const groupsMeasured = [...new Set(ps.filter(p => p.confidence === 'measured').map(p => groupOf(p.key)))];
    const canDo = !ps.length ? '' : meas === 0 ? 'Typical values only: plans stay cautious'
      : meas === ps.length ? 'Every value measured'
        : `Measured: ${groupsMeasured.join(', ').toLowerCase()}`;
    const conn = mine ? [CONN[mine.connection.kind] || '', mine.connection.port || '', mine.connection.host || ''].filter(Boolean).join(' ') : '';
    const more = h('button', { class: 'ib', type: 'button', 'aria-label': 'More for this machine', 'data-tip': 'Export, remove', onclick: e => menu([{ label: 'Export profile', icon: 'export', run: exportFile }, { label: 'Remove this machine…', icon: 'close', run: removeMachine }], e.currentTarget, { align: 'right' }) }, icon('more', 16));
    return h('div', { class: 'mpage' },
      h('div', { class: 'msum card' },
        h('div', { class: 'row between' }, h('h2', {}, caps ? caps.name : st.machine),
          h('div', { class: 'row' }, isActive ? null : button('Use in Control', { icon: 'control', onClick: async () => { await app.saveSettings({ active_machine: st.machine }); paintList(); paint(); } }),
            mine && st.conf && (st.conf.configurable || []).length ? button('Change configuration', { icon: 'setup', kind: 'ghost', tip: 'Its size, spindle and add-ons: travel and spindle limits follow', onClick: () => changeConfiguration() }) : null,
            mine ? button('Get more from this machine', { icon: 'wizard', kind: 'ghost', tip: 'What this controller offers, what is turned off, and how to turn it on', onClick: () => app.openGetMore({ machine: st.machine }) }) : null, more)),
        h('div', { class: 'note' }, [caps && caps.kind, caps && (caps.controller || 'controller not set'), conn].filter(Boolean).join(' · ')),
        st.conf && (st.conf.summary || []).length ? h('div', { class: 'note', 'data-config': '' }, st.conf.summary.map(r => r.value).filter(v => v && v !== 'None').join(' · ')) : null,
        h('p', { class: 'cando' }, canDo),
        h('div', { class: 'covm', role: 'meter', 'aria-valuemin': '0', 'aria-valuemax': String(ps.length), 'aria-valuenow': String(meas), 'aria-label': 'Values measured' },
          h('div', { class: 'mbar' }, h('i', { style: { width: `${Math.round(pct * 100)}%` } })), h('span', {}, `${meas} of ${ps.length} values measured`))),
      mine && mine.connection.kind === 'haas' ? haasCard(app, st.machine, () => paint(), haasInfo, { onRead: r => { if (r.ok) load(); else toast(r.error, 'bad', { title: 'Read the control' }); } }) : null,
      open() ? h('div', { class: 'card warn' }, h('div', { class: 'row between' }, h('span', {}, `Test in progress: ${(testOf(st.session.test_id) || {}).title || 'a test'}`),
        h('div', { class: 'row' }, button('Continue', { icon: 'wizard', kind: 'primary', onClick: () => startTest(st.session.test_id) }), button('Abort', { icon: 'close', kind: 'ghost', onClick: abortSession })))) : null,
      h('div', { class: 'row between subrow' }, h('h3', { class: 'subh' }, `Your plan${goals.length ? ` for ${goals.join(', ')}` : ''}`),
        h('div', { class: 'row' }, button('All tests', { icon: 'library', kind: 'ghost', onClick: () => { st.view = 'tests'; paint(); } }), button('Equipment on hand', { icon: 'measure', kind: 'ghost', onClick: () => { st.view = 'equipment'; paint(); } }))),
      st.plan ? planList(st.plan, planActions()) : h('div', { class: 'empty' }, 'Nothing left to measure for this machine kind.'),
      capsSummary(ps) ? h('h3', { class: 'subh' }, 'What it can do now') : null,
      capsSummary(ps),
      capsTable(ps));
  }
  /** one line per group: how much of it is measured (B10: no 37-row wall on arrival) */
  function capsSummary(ps) {
    const groups = GROUPS.map(([g]) => [g, ps.filter(p => groupOf(p.key) === g)]).filter(([, l]) => l.length);
    if (!ps.some(p => p.confidence === 'measured' || p.confidence === 'estimated')) return null; // the summary card already says so
    return h('div', { class: 'capsum' }, groups.map(([g, l]) => {
      const m = l.filter(p => p.confidence === 'measured').length, e = l.filter(p => p.confidence === 'estimated').length;
      return h('div', { class: 'capg' }, statusIcon(m === l.length ? 'valid' : m || e ? 'warning' : 'error'), h('b', {}, g),
        h('span', { class: 'muted' }, m === l.length ? 'measured' : m ? `${m} of ${l.length} measured` : e ? 'estimated' : 'typical values, not measured'));
    }));
  }
  function capsTable(ps) {
    const d = h('details', { class: 'capsall' }, h('summary', {}, 'All values'));
    if (st.capsOpen || st.sel) d.open = true;
    d.addEventListener('toggle', () => { st.capsOpen = d.open; if (d.open && !d.querySelector('.capbody')) d.append(body()); });
    function body() {
      const shown = st.showTypical ? ps : ps.filter(p => p.confidence !== 'default');
      const typical = ps.length - ps.filter(p => p.confidence !== 'default').length;
      const toggle = checkbox(`Show the ${typical} typical values (not measured)`, !!st.showTypical, v => { st.showTypical = v; d.querySelector('.capbody').replaceWith(body()); });
      const groups = GROUPS.map(([g]) => [g, shown.filter(p => groupOf(p.key) === g)]).filter(([, l]) => l.length);
      return h('div', { class: 'capbody' }, typical ? h('div', { class: 'row' }, toggle) : null,
        groups.length ? groups.map(([g, l]) => h('div', { class: 'capgrp' }, h('h4', {}, g), h('table', { class: 'kvt caps' },
          l.map(p => h('tr', { class: st.sel === p.key ? 'on' : '', onclick: () => { st.sel = p.key; paintInspector(); paint(); } },
            ...(s => [h('td', {}, nameInUnits(s.name, s.unit, app.units()).replace(/\s*\([^()]*(?:mm|in|µm|um|N|Hz|W|s²|%|°)[^()]*\)$/, '')), h('td', { class: 'n mono' }, (([v, un]) => `${fmtVal(v)} ${unitWords(un)}`)(paramInUnits(s.v, s.unit, app.units())))])(shownParam(p.key, p.value, p.unit, st.profile)),   // the unit once, with the value
            h('td', { class: 'conf' }, statusIcon(CONF_STATUS[p.confidence] || 'none'), ` ${p.confidence === 'default' ? 'typical' : p.confidence}`),
            h('td', { class: 'n' }, p.confidence === 'default' || p.age_days == null ? '' : p.age_days === 0 ? 'today' : `${p.age_days} d ago`))))))
          : h('div', { class: 'empty' }, 'Nothing measured yet. Run a test above, or show the typical values.'));
    }
    if (d.open) d.append(body());
    return d;
  }
  function planActions() {
    return {
      start: id => { app.track('plan_step', id); startTest(id); },
      connect: () => { app.track('plan_step', 'connect'); const mine = (app.settings().machines || []).find(m => m.id === st.machine); app.openAddMachine(mine && mine.connection && mine.connection.kind === 'profile-only' ? { machine: mine.id } : {}); },
      // a job is planned for the active machine: starting one from this machine's plan makes it the active one first
      job: async () => {
        app.track('plan_step', 'job');
        if (app.settings().active_machine !== st.machine) await app.saveSettings({ active_machine: st.machine });
        app.newJob();
      },
    };
  }
  function plan() {
    const mine = (app.settings().machines || []).find(m => m.id === st.machine);
    const conf = mine && st.conf && (st.conf.configurable || []).length ? { summary: st.conf.summary, onChange: () => changeConfiguration() } : null;
    return planView(app, st.plan, mine ? mine.name : st.machine, planActions(), conf);
  }
  function testTitle(id) { const t = testOf(id); return t ? t.title : keyWords(id); }
  function equipName(id) { const e = st.catalog && (st.catalog.equipment || []).find(x => x.id === id); return e ? e.label : keyWords(id).toLowerCase(); }
  async function removeMachine() {
    const m = (app.settings().machines || []).find(x => x.id === st.machine);
    if (!(await modal({ title: `Remove ${m ? m.name : st.machine} from your machines?`, body: 'Its profile file stays on disk (Import brings it back). Control stops offering it.', ok: 'Remove', danger: true }))) return;
    const r = await app.post(`/api/studio/machines/${st.machine}/remove`, {});
    if (r.ok) { app.set({ settings: r.data }); st.machine = null; load(); paintList(); app.shell.paintMachines(app.getState()); }
  }
  function library() {
    return h('div', {}, h('div', { class: 'row between' }, h('h2', {}, 'All tests for this machine'), button('Back to the machine', { icon: 'machine', onClick: () => { st.view = 'programme'; paint(); } })),
      h('p', { class: 'lead' }, 'Every test for this kind of machine.'),
      h('div', { class: 'tiles' }, (st.catalog ? st.catalog.tests : []).map(t => testTile(t, null))));
  }
  function communityLibrary() {
    const lib = st.library;
    return h('div', {}, h('div', { class: 'row between' }, h('h2', {}, 'Machine presets'), st.machine ? button('Back to the machine', { icon: 'machine', onClick: () => { st.view = 'programme'; paint(); } }) : null),
      !lib ? h('p', {}, 'Loading…') : h('div', { class: 'tiles' }, lib.map(p => {
        const t = h('button', { class: 'tile', type: 'button', 'data-lib': p.key },
          h('div', { class: 'tt' }, icon('machine', 16), p.name),
          h('div', { class: 'td' }, `${p.kind}${p.controller ? ` · ${p.controller}` : ''} · ${p.measured} of ${p.params} values measured`),
          h('div', { class: 'row' }, h('span', { class: `badge ${p.source === 'shared file' ? 'ok' : ''}` }, p.source === 'template' ? 'generic' : 'published specs'), h('span', { class: 'badge' }, 'Add')));
        t.addEventListener('click', () => addFromLibrary(p.key));
        return t;
      })),
      h('div', { class: 'row', style: { marginTop: '12px' } }, button('Import a profile file…', { icon: 'import', onClick: importFile }), button('Import from a URL…', { icon: 'import', onClick: () => C.run('studio.machines.importurl') })));
  }
  /** the shop page of first run, again: the same tiles, the same two stores (equipment list and
   *  tool shelf). One tap toggles one thing; a mill's cutters are the ones in its control. */
  function equipment() {
    const owned = new Set(app.settings().equipment || []);   // the one list (first run writes it, tests add to it)
    const mill = ((st.page && st.page.capabilities) || {}).kind === 'mill';
    const tiles = SHOP.filter(o => !(mill && o.cutter));
    const on = new Set(shopFrom([...owned], st.shelf || []));
    const toggle = async o => {
      const now = !on.has(o.value);
      if (o.eq) {
        const next = now ? [...owned, o.eq] : [...owned].filter(x => x !== o.eq);
        await app.saveSettings({ equipment: next });
        load();
      }
      if (o.tool && !mill) {
        const r = await app.post('/api/tools/shelf', now ? { add: [o.tool] } : { remove: [o.tool] });
        if (!r.ok) { app.refuse('the tool shelf', r.error); return; }
        st.shelf = r.data.library; paint();
      }
    };
    if (st.shelf == null && !mill) app.get('/api/tools').then(r => { st.shelf = r.ok ? r.data.library : []; paint(); });
    return h('div', {}, h('h2', {}, 'Equipment on hand'), h('p', { class: 'lead' }, 'The cutters and gauges you have; plans and tests use only these.'),
      button('Back to the machine', { icon: 'machine', onClick: () => { st.view = 'programme'; paint(); } }),
      h('div', { class: 'eqtiles' }, tiles.map(o => {
        const t = h('button', { class: 'eqtile', type: 'button', 'aria-pressed': String(on.has(o.value)), 'data-value': o.value, disabled: st.busy || null },
          icon(o.icon, 28), h('b', {}, o.title));
        t.addEventListener('click', () => toggle(o));
        return t;
      })));
  }

  function paint() {
    if (app.getState().ws !== W) return;
    for (const fn of [paintList, paintCentre, paintInspector]) {
      try { fn(); } catch (err) { console.error('machines view', err); }   // one part failing never stops the rest
    }
    C.refresh();
  }

  return {
    id: W, name: 'Machines', icon: 'machine', browserTitle: 'Your machines', view: 'center',
    enter() { paint(); load(); },
    leave() {},
    refresh: () => { load(); },
    update(s, ch) { if (s.ws === W && ch.includes('settings')) paintList(); },
    startTest, state: st, showTools,
    select(id) { st.machine = id; st.view = 'programme'; planShown.delete(id); load(); },
    current: () => st.machine,
    dockTabs: () => (app.terminal ? [app.terminal.tab()] : []),   // the person's Claude Code is here too
    paletteItems: () => (st.catalog ? st.catalog.tests.map(t => ({ label: `Learn: ${t.title}`, sub: `${t.minutes} min · ${t.measures.length} values`, icon: 'learn', run: () => startTest(t.id) })) : []),
  };
}

/** where a value came from, in words: never a lab file path (hunt polish 1) */
function sourceWords(p) {
  if (p.confidence === 'default' || p.source === 'template') return 'typical for this kind of machine';
  const src = String(p.source || '');
  if (!src) return '-';
  if (/^learn:|sim-runs|\/runs\//.test(src)) return `a test on this machine${p.date ? `, ${p.date}` : ''}`;
  if (/^controller \$\$/.test(src)) return `read from the controller${p.date ? `, ${p.date}` : ''}`;
  // a control that keeps its own travel and limits (a Haas, LinuxCNC's INI): read, never tested by driving it
  if (/^read from the control|^controller-config:/.test(src)) return `from the control${p.date ? `, ${p.date}` : ''}`;
  if (/readings entered by/.test(src)) return src.replace(/^readings/, 'Readings');
  if (/[\/\\]|\.json|\.md/.test(src)) return 'the stock profile for this machine (published figures and the maker\'s tests)';
  return src;
}


