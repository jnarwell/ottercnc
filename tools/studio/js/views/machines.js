// Machines tab: your machines (settings), the starting templates and the tool library, and for the
// selected machine its page: what it can hold (every profile value with confidence, source and
// age), the equipment on hand, its history, and the Learn tests ranked "most valuable next" for
// this machine and the user's goals. Each test opens the guided wizard over /api/learn/* (the
// server's phases: equipment -> setup -> sim -> approval -> real_run -> review -> done; a real run
// needs a named person and a hold-to-confirm).
import { h, icon, $, fmt } from '../core/dom.js';
import * as C from '../core/commands.js';
import { section, button, checkbox, confidence, confPct, statusIcon, setDisabled } from '../ui/components.js';
import { toast, modal, holdToConfirm, menu } from '../ui/overlay.js';
import { createPanes } from '../ws/control_panes.js';
import { soft, taskBar } from '../ws/tasks.js';
import { emptyState } from '../ws/mfg_sim.js';
import { toolLibrary } from './toollib_view.js';
import { probeCard, importFromUrl, exportBundle } from './machine_extra.js';
import { haasCard } from './machine_haas.js';
import { keyWords, plainError, plainNote } from '../core/humane.js';
import { planView } from './machines_plan.js';

const GROUPS = [
  ['Motion', /^(lost_motion|steps_per_mm|backlash|repeat|max_rate|accel|runner|travel)/], ['Stiffness', /^(stiffness|deflection)/],
  ['Spindle', /^spindle/], ['Cutting', /^(chatter|cut_force)/], ['Probing', /^prob/], ['Other', /./],
];
const groupOf = k => GROUPS.find(([, r]) => r.test(k))[0];
const CONF_STATUS = { measured: 'valid', estimated: 'warning', default: 'error' };
const PHASES = [['equipment', 'Equipment'], ['setup', 'Setup'], ['sim', 'Plan check'], ['approval', 'Approval'], ['real_run', 'Real run'], ['review', 'Review'], ['done', 'Done']];
const prettyKey = k => keyWords(k);
// what an automatic setup check watches, in words (B3: never the observation key)
const OBS_WORDS = { mic_peak: 'the microphone level', mic_clipping: 'microphone clipping', state: 'the machine state', homed: 'homing', connected: 'the connection', dial_conf: 'the dial reading', dial_locked: 'the dial in the camera', gauge_locked: 'the force gauge in the camera', camera: 'the camera' };
const obsWord = k => OBS_WORDS[k] || keyWords(k).toLowerCase();

export function machinesView(app) {
  const W = 'machines';
  const st = { machine: null, profile: null, programme: null, catalog: null, page: null, library: null, session: null, sel: null, view: 'programme', history: {}, err: null, busy: false,
    obs: null, obsSources: {}, obsMissing: false, obsSent: '', runMissing: false, runs: null, runsMissing: false, runErr: null };
  let obsTimer = 0, runTimer = 0;
  const planShown = new Set();
  const panes = createPanes(app);
  let operator = localStorage.getItem('studio.operator') || '';
  const avail = () => app.available('learn');
  const notHere = () => (avail() === false ? app.NOT_HERE('learn') : '');
  const mid = () => st.machine;
  const tools = toolLibrary(app, { paint: () => paint(), onBack: () => { st.view = 'programme'; paint(); } });
  const probes = {}, haasInfo = {};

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
    const [g, c, pg, pl] = await Promise.all([app.get(`/api/learn/${st.machine}/state`), app.get(`/api/learn/catalog?kind=${kind}&controller=${ctl}`), app.get(`/api/studio/machines/${st.machine}/page`),
      app.get(`/api/tester/plan/${st.machine}`)]);
    st.plan = pl.ok ? pl.data : null;
    // a new machine opens on the plan made for this tester, until they go to the machine page
    if (st.plan && !st.plan.dismissed && st.view === 'programme' && !planShown.has(st.machine)) { st.view = 'plan'; app.track('plan_view'); }
    planShown.add(st.machine);
    st.profile = p.ok ? p.data : null;
    st.programme = g.ok ? g.data : null;
    st.catalog = c.ok ? c.data : null;
    st.page = pg.ok ? pg.data : null;
    st.session = st.programme ? st.programme.session : null;
    st.err = [p, g, c].find(r => !r.ok)?.error || null;
    if (st.session && !['done', 'aborted', 'failed'].includes(st.session.phase) && st.view === 'programme') st.view = 'wizard';
    paint();
  }
  async function act(path, body, what) {
    st.busy = true; paint();
    const r = await app.post(`/api/learn/${mid()}/${path}`, body);
    st.busy = false;
    if (!r.ok) { app.refuse(what, r.error); paint(); return null; }
    if (r.data && r.data.phase) st.session = r.data;
    if (path === 'accept' || path === 'reject' || path === 'equipment') await load(); else paint();
    return r.data;
  }
  const testOf = id => (st.catalog ? st.catalog.tests.find(t => t.id === id) : null);

  // ---------------------------------------------------------------- commands
  const open = () => (st.session && !['done', 'aborted', 'failed'].includes(st.session.phase));
  C.register(
    { id: 'studio.machines.next', ws: W, label: 'Run the most valuable next test', short: 'Next test', icon: 'wizard', enabled: () => notHere() || (!st.machine ? 'Add a machine first' : open() ? '' : !nextTest() ? 'Nothing recommended: the profile is covered' : ''), run: () => (open() ? showWizard() : startTest(nextTest().id)) },
    { id: 'studio.machines.add', ws: W, label: 'Add a machine…', short: 'Add', icon: 'plus', run: () => app.openFirstRun({ step: 'machines' }) },
    { id: 'studio.machines.import', ws: W, label: 'Import a machine profile file…', short: 'Import', icon: 'import', run: () => importFile() },
    { id: 'studio.machines.export', ws: W, label: 'Export this machine\'s profile file', short: 'Export', icon: 'export', enabled: () => (st.machine ? '' : 'Select a machine'), run: () => exportFile() },
    { id: 'studio.machines.library', ws: W, label: 'Machine presets', short: 'Presets', icon: 'template', run: () => { st.view = 'library'; loadLibrary(); paint(); } },
    { id: 'studio.machines.tools', ws: W, label: 'Tool library', short: 'Tools', icon: 'tool', run: () => showTools() },
    { id: 'studio.machines.importurl', ws: W, label: 'Import a machine profile from a URL…', short: 'From URL', icon: 'import', run: () => importFromUrl(app, added => { st.machine = added; st.view = 'programme'; load(); }) },
    { id: 'studio.machines.bundle', ws: W, label: 'Export every machine and the tool library (bundle)', short: 'Bundle', icon: 'export', enabled: () => ((app.settings().machines || []).length ? '' : 'Add a machine first'), run: () => exportBundle(app) },
  );
  const nextTest = () => ((st.page && st.page.next.tests) || []).find(t => !t.blocked_by.length) || null;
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
      toast(`Added ${r.data.added} from ${f.name}`, 'ok');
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
  async function startTest(id) {
    st.run = null; st.runErr = null; st.obsSent = '';
    app.track('learn_start', id);
    const s = await act('session/start', { test_id: id }, `start ${id}`);
    if (s) showWizard();
  }
  function showWizard() { st.view = 'wizard'; paint(); }
  function showTools() { st.view = 'tools'; tools.load(); paint(); }
  C.register({ id: 'studio.learn.abort', ws: W, label: 'Abort this Learn session', short: 'Abort', icon: 'close', enabled: () => (open() ? '' : 'No open session'), run: abortSession });
  async function abortSession() {
    if (!(await modal({ title: 'Abort this learn session?', body: 'The steps done so far are kept in the session log; nothing is written to the profile.', ok: 'Abort session', danger: true }))) return;
    await act('session/abort', { reason: 'aborted in Studio' }, 'abort');
    st.view = 'programme'; load();
  }

  // ---------------------------------------------------------------- left: your machines
  const CONN = { 'this-server': 'on this Studio', serial: 'USB serial', linuxcnc: 'LinuxCNC bridge', haas: 'Haas, read only', 'profile-only': 'profile only' };
  function paintList() {
    if (app.getState().ws !== W) return;
    const mine = app.settings().machines || [];
    $('browserBody').replaceChildren(h('div', { class: 'mlist' },
      mine.length ? mine.map(m => {
        const r = h('button', { class: `mrow${m.id === st.machine ? ' on' : ''}`, type: 'button', 'data-machine': m.id },
          icon('machine', 16), h('span', { class: 'mt' }, h('b', {}, m.name), h('small', { class: 'muted' }, CONN[m.connection.kind] || m.connection.kind)),
          m.id === app.settings().active_machine ? h('span', { class: 'badge ok', 'data-tip': 'Control drives this machine' }, 'active') : null);
        r.addEventListener('click', () => { st.machine = m.id; st.sel = null; st.view = open() ? 'wizard' : 'programme'; load(); });
        return r;
      }) : h('div', { class: 'empty' }, 'No machines yet.'),
      h('div', { class: 'mactions' },
        button('Add a machine', { icon: 'plus', kind: 'primary', onClick: () => app.openFirstRun({ step: 'machines' }) }),
        button('Tool library', { icon: 'tool', kind: st.view === 'tools' ? 'primary' : '', onClick: () => C.run('studio.machines.tools') }),
        button('Machine presets', { icon: 'template', onClick: () => C.run('studio.machines.library') }),
        button('Import profile file', { icon: 'import', onClick: importFile }),
        button('Import from a URL', { icon: 'import', onClick: () => C.run('studio.machines.importurl') }),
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
      host.replaceChildren(section('l-hist0', 'History', hist.length ? h('div', { class: 'histlist' }, hist.filter(r => !r.key || JSON.stringify(r.before && r.before.value) !== JSON.stringify(r.after && r.after.value)).slice(0, 20).map(r => h('div', { class: 'hrow' },
        h('small', { class: 'muted' }, String(r.ts || r.date || '').slice(0, 10)), h('span', {}, r.key ? `${prettyKey(r.key)}: ${fmtVal(r.before && r.before.value)} → ${fmtVal(r.after && r.after.value)}` : (r.evidence && r.evidence.event) === 'created' ? 'Profile created' : (r.evidence && r.evidence.event) === 'example' ? 'Started from the stock profile' : (r.evidence && r.evidence.event) || 'Changed'))))
        : h('div', { class: 'empty' }, 'Nothing changed yet. A test you accept appears here.')));
      return;
    }
    const p = pr.params[k];
    const pending = st.programme && st.programme.pending ? st.programme.pending[k] : null;
    const tests = st.catalog ? st.catalog.tests.filter(t => t.measures.includes(k)) : [];
    const hist = st.history[k];
    host.replaceChildren(...[
      section('l-param', prettyKey(k), h('div', { class: 'pg' },
        h('div', { class: 'l' }, 'Value'), h('div', { class: 'v mono' }, h('b', {}, fmtVal(p.value)), ` ${p.unit || ''}`),
        h('div', { class: 'l' }, 'Uncertainty'), h('div', { class: 'v mono' }, p.sigma != null ? `± ${fmtVal(p.sigma)} ${p.unit || ''}` : '-'),
        h('div', { class: 'l' }, 'Confidence'), h('div', { class: 'v' }, confidence(confPct(p.confidence), p.confidence, `${p.confidence}: ${p.confidence === 'measured' ? 'from a test on this machine' : p.confidence === 'estimated' ? 'from a fit, a vendor figure or a neighbouring tool' : 'a generic default'}`)),
        h('div', { class: 'l' }, 'Source'), h('div', { class: 'v note' }, p.confidence === 'default' || p.source === 'template' ? 'typical for this kind of machine' : p.source || '-'),
        h('div', { class: 'l' }, 'Date'), h('div', { class: 'v' }, p.confidence === 'default' ? 'not measured' : p.date || '-'))),
      pending ? h('div', { class: 'card warn' }, h('div', { class: 'note' }, pending)) : null,
      section('l-meas', 'Measured by', tests.length ? h('div', {}, tests.map(t => h('div', { class: 'row between', style: { padding: '3px 0' } },
        h('span', {}, t.title, h('small', { class: 'muted' }, ` · ${t.minutes} min${t.cuts_metal ? ' · cuts metal' : ''}`)),
        button('Measure', { icon: 'wizard', kind: 'primary', disabled: open() ? 'A session is already open' : '', onClick: () => startTest(t.id) })))) : h('div', { class: 'empty' }, 'No test in the catalog measures this yet.')),
      section('l-hist', 'History', hist ? (hist.length ? h('table', { class: 'kvt' }, h('tr', {}, h('th', {}, 'Date'), h('th', {}, 'Value'), h('th', {}, 'By')), hist.slice(-8).reverse().map(r => h('tr', {}, h('td', {}, String(r.ts || r.date || '').slice(0, 16).replace('T', ' ')), h('td', { class: 'n' }, fmtVal((r.after || r).value)), h('td', {}, r.by || r.test || '')))) : h('div', { class: 'empty' }, 'No history rows.'))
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
        button('Add a machine', { icon: 'plus', kind: 'primary', onClick: () => app.openFirstRun({ step: 'machines' }) }))));
      return;
    }
    if (!st.programme) { c.replaceChildren(h('div', { class: 'center-pane' }, h('p', { class: 'lead' }, st.err || 'Loading…'))); return; }
    const body = st.view === 'wizard' && st.session ? wizard() : st.view === 'plan' && st.plan ? plan() : st.view === 'tests' ? library() : st.view === 'equipment' ? equipment() : programme();
    c.replaceChildren(h('div', { class: 'center-pane' }, body));
  }
  function testTile(t, rec) {
    const status = (st.programme.tests[t.id] || {}).status || 'never';
    const tile = h('button', { class: 'tile', type: 'button', 'data-test': t.id, 'data-tip': plainNote(t.why) },
      h('div', { class: 'tt' }, icon(t.cuts_metal ? 'cut' : 'measure', 16), t.title),
      h('div', { class: 'td' }, `Measures ${t.measures.slice(0, 3).map(prettyKey).join(', ')}${t.measures.length > 3 ? ` +${t.measures.length - 3}` : ''}`),
      h('div', { class: 'row', style: { gap: '6px' } }, h('span', { class: 'badge' }, `${t.minutes} min`), h('span', { class: `badge ${t.risk === 'high' ? 'bad' : t.risk === 'medium' ? 'warn' : 'ok'}` }, `risk ${t.risk}`),
        t.cuts_metal ? h('span', { class: 'badge warn' }, 'cuts metal') : null, h('span', { class: `badge ${status === 'done' ? 'ok' : status === 'failed' ? 'bad' : ''}` }, status === 'never' ? 'not run' : status)),
      rec ? h('div', { class: 'td' }, `Value ${fmt(rec.value, 2)} · cost ${fmt(rec.cost, 2)}${rec.blocked_by && rec.blocked_by.length ? ` · after ${rec.blocked_by.map(testTitle).join(', ')}` : ''}`) : null);
    tile.addEventListener('click', () => { if (open()) { toast('A session is already open: finish or abort it first', 'warn'); showWizard(); } else startTest(t.id); });
    return tile;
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
          h('div', { class: 'row' }, isActive ? h('span', { class: 'badge ok' }, 'Control drives this machine') : button('Use in Control', { icon: 'control', onClick: async () => { await app.saveSettings({ active_machine: st.machine }); paintList(); paint(); } }), more)),
        h('div', { class: 'note' }, [caps && caps.kind, caps && (caps.controller || 'controller not set'), conn].filter(Boolean).join(' · ')),
        h('p', { class: 'cando' }, canDo),
        h('div', { class: 'covm', role: 'meter', 'aria-valuemin': '0', 'aria-valuemax': String(ps.length), 'aria-valuenow': String(meas), 'aria-label': 'Values measured' },
          h('div', { class: 'mbar' }, h('i', { style: { width: `${Math.round(pct * 100)}%` } })), h('span', {}, `${meas} of ${ps.length} values measured`))),
      mine && mine.connection.kind === 'haas' ? haasCard(app, st.machine, () => paint(), haasInfo, { onRead: r => { if (r.ok) load(); else toast(r.error, 'bad', { title: 'Read the control' }); } }) : null,
      open() ? h('div', { class: 'card warn' }, h('div', { class: 'row between' }, h('span', {}, `Test in progress: ${(testOf(st.session.test_id) || {}).title || 'a test'}`), button('Continue', { icon: 'wizard', kind: 'primary', onClick: showWizard }))) : null,
      h('div', { class: 'row between subrow' }, h('h3', { class: 'subh' }, `Measure next${goals.length ? ` for ${goals.join(', ')}` : ''}`),
        h('div', { class: 'row' }, st.plan ? button('Your plan', { icon: 'wizard', kind: 'ghost', onClick: () => { st.view = 'plan'; app.track('plan_view'); paint(); } }) : null, button('All tests', { icon: 'library', kind: 'ghost', onClick: () => { st.view = 'tests'; paint(); } }), button('Equipment on hand', { icon: 'measure', kind: 'ghost', onClick: () => { st.view = 'equipment'; paint(); } }))),
      next.length ? h('div', { class: 'tiles next3' }, next.filter(t => !t.blocked_by.length).concat(next.filter(t => t.blocked_by.length)).slice(0, 3).map(t => nextTile(t))) : h('div', { class: 'empty' }, 'Nothing left to measure for this machine kind.'),
      probeCard(app, st.machine, () => paint(), probes),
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
            h('td', {}, prettyKey(p.key)), h('td', { class: 'n mono' }, `${fmtVal(p.value)} ${p.unit || ''}`),
            h('td', { class: 'conf' }, statusIcon(CONF_STATUS[p.confidence] || 'none'), ` ${p.confidence === 'default' ? 'typical' : p.confidence}`),
            h('td', { class: 'n' }, p.confidence === 'default' || p.age_days == null ? '' : p.age_days === 0 ? 'today' : `${p.age_days} d ago`))))))
          : h('div', { class: 'empty' }, 'Nothing measured yet. Run a test above, or show the typical values.'));
    }
    if (d.open) d.append(body());
    return d;
  }
  function nextTile(t) {
    const tile = h('button', { class: 'tile', type: 'button', 'data-test': t.id, 'data-tip': plainNote(t.why) },
      h('div', { class: 'tt' }, icon(t.cuts_metal ? 'cut' : 'measure', 16), t.title),
      h('div', { class: 'row', style: { gap: '6px', flexWrap: 'wrap' } }, h('span', { class: 'badge' }, `${t.minutes} min`),
        t.for_goals.length ? h('span', { class: 'badge ok' }, `for ${t.for_goals.join(', ')}`) : null,
        t.cuts_metal ? h('span', { class: 'badge warn' }, 'cuts metal') : null,
        t.blocked_by.length ? h('span', { class: 'badge' }, `after: ${t.blocked_by.map(testTitle).join(', ')}`) : null,
        t.missing_equipment.length ? h('span', { class: 'badge warn' }, `needs ${t.missing_equipment.map(equipName).join(', ')}`) : null));
    if (t.blocked_by.length) {
      // a test that cannot start yet reads as waiting, not as a button that refuses (B11)
      tile.classList.add('blocked');
      tile.setAttribute('aria-disabled', 'true');
      tile.dataset.why = `Runs after ${t.blocked_by.map(testTitle).join(', ')}`;
      return tile;
    }
    tile.addEventListener('click', () => { if (open()) { toast('A test is already in progress: finish or abort it first', 'warn'); showWizard(); } else startTest(t.id); });
    return tile;
  }
  function plan() {
    const mine = (app.settings().machines || []).find(m => m.id === st.machine);
    return planView(app, st.plan, mine ? mine.name : st.machine, {
      start: id => { app.track('plan_step', id); if (open()) { toast('A test is already in progress: finish or abort it first', 'warn'); showWizard(); } else startTest(id); },
      connect: () => { app.track('plan_step', 'connect'); app.openFirstRun({ step: 'machines' }); },
      job: () => { app.track('plan_step', 'job'); app.newJob(); },
      page: async () => { st.view = 'programme'; await app.post(`/api/tester/plan/${st.machine}/dismiss`, { dismissed: true }); st.plan = { ...st.plan, dismissed: true }; paint(); },
    });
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
      h('p', { class: 'lead' }, 'Every test the catalog has for this kind of machine. Click one to start its guided wizard.'),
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
  function equipment() {
    const owned = new Set(st.programme.equipment_owned || []);
    const eq = st.catalog ? st.catalog.equipment : [];
    return h('div', {}, h('h2', {}, 'Instruments and tools you own'), h('p', { class: 'lead' }, 'The programme ranks tests lower when they need something you do not have.'),
      button('Back to the machine', { icon: 'machine', onClick: () => { st.view = 'programme'; paint(); } }),
      h('div', { class: 'wizbody' }, eq.map(e => h('div', { class: 'row between' }, checkbox(`${e.label}`, owned.has(e.id), v => {
        const next = v ? [...owned, e.id] : [...owned].filter(x => x !== e.id);
        act('equipment', { owned: next }, 'equipment');
      }), h('small', { class: 'muted' }, e.detail)))));
  }

  // ---------------------------------------------------------------- wizard
  function opName() {
    const i = h('input', { class: 'tin', type: 'text', placeholder: 'Your name (recorded with each confirmation)', value: operator, 'aria-label': 'Operator name', style: { maxWidth: '260px' } });
    i.addEventListener('input', () => {
      operator = i.value.trim(); localStorage.setItem('studio.operator', operator);
      for (const b of document.querySelectorAll('[data-needs-name]')) setDisabled(b, operator ? (b.dataset.needsName === '1' ? '' : b.dataset.needsName) : 'Type your name first');
      for (const o of document.querySelectorAll('input[aria-label="Operator name"]')) if (o !== i) o.value = i.value;
      C.refresh();
    });
    return i;
  }
  function observations() {
    const s = app.getState(), tw = s.twin || {}, au = (s.bench || {}).audio || {};
    const o = { ...(st.obs || {}) };
    if (tw.state) o.state = tw.state;
    if (tw.connected) o.homed = !!tw.homed;
    if (au.available && au.peak != null) o.mic_peak = au.peak;
    if (au.clipping != null && au.available) o.mic_clipping = !!au.clipping;
    return o;
  }
  /** the server's instrument observations, every 1.5 s during setup; machine-checked steps pass live */
  async function pollObservations() {
    clearTimeout(obsTimer);
    obsTimer = -1; // in flight
    const s = st.session;
    if (!s || s.phase !== 'setup' || app.getState().ws !== W || st.view !== 'wizard') { obsTimer = 0; return; }
    if (!st.obsMissing) {
      const r = await soft('GET', `/api/learn/${mid()}/observations`);
      if (r.status === 404) st.obsMissing = true;
      else if (r.ok && r.data) { st.obs = r.data.observations || r.data; st.obsSources = r.data.sources || {}; }
    }
    const t = testOf(s.test_id);
    const obs = observations();
    const key = JSON.stringify(obs);
    const pendingAuto = t && t.setup.some((stp, i) => stp.check && stp.check.kind === 'auto' && s.steps[i].status !== 'pass');
    if (pendingAuto && key !== st.obsSent && Object.keys(obs).length) {
      st.obsSent = key;
      const r = await app.post(`/api/learn/${mid()}/session/step`, { observations: obs });
      if (r.ok && r.data && r.data.phase) st.session = r.data;
    }
    obsTimer = st.session && st.session.phase === 'setup' ? setTimeout(pollObservations, 1500) : 0;
    paintCentre();
  }
  // ---------------------------------------------------------------- running the test from here
  async function runTest(mode) {
    st.runErr = null;
    const body = { mode, ...(mode === 'real' ? { by: operator } : {}) };
    st.busy = true; paintCentre();
    const r = await soft('POST', `/api/learn/${mid()}/session/run`, body);
    st.busy = false;
    if (r.status === 404) { st.runMissing = true; paintCentre(); loadRuns(); return; }
    if (!r.ok) { st.runErr = r.error; app.refuse(`run ${mode === 'real' ? 'for real' : 'in the simulator'}`, r.error); paintCentre(); return; }
    if (r.data && r.data.task) { st.run = { mode, task: r.data.task, state: 'running', progress: 0, stage: 'starting', elapsed_s: 0, eta_s: r.data.planned_s ?? null }; pollTask(); return; }
    st.run = null;
    if (r.data && (r.data.phase || r.data.run)) st.session = r.data.phase ? r.data : { ...st.session, run: r.data.run };
    pollRun();
  }
  /** the server runs the test as a background task: progress, stage, ETA from GET .../tasks/<id> */
  async function pollTask() {
    clearTimeout(runTimer);
    const run = st.run;
    if (!run || !run.task) return;
    const r = await soft('GET', `/api/learn/${mid()}/tasks/${run.task}`);
    if (r.ok && r.data) {
      const t = r.data;
      st.run = { ...run, state: t.state === 'done' ? 'done' : t.state, progress: t.progress, stage: t.stage || t.msg, eta_s: t.eta_s, elapsed_s: t.elapsed_s, error: t.error, run_dir: t.result && (t.result.run_dir || t.result.dir) };
    } else if (r.status === 404) st.run = { ...run, state: 'failed', error: r.error };
    if (st.run.state === 'running') { paintCentre(); runTimer = setTimeout(pollTask, 500); return; }
    const s2 = await app.get(`/api/learn/${mid()}/session`);
    if (s2.ok && s2.data && s2.data.session) st.session = s2.data.session;
    if (st.run.state === 'done') toast(`Run ${st.run.mode === 'real' ? 'on the machine' : 'in the simulator'} done: the recording was submitted`, 'ok', { title: 'Learn' });
    paintCentre();
  }
  async function pollRun() {
    clearTimeout(runTimer);
    const r = await app.get(`/api/learn/${mid()}/session`);
    if (r.ok && r.data && r.data.session) st.session = r.data.session;
    const run = st.session && st.session.run;
    paintCentre();
    if (run && run.state === 'running') runTimer = setTimeout(pollRun, 500);
    else if (run && run.state === 'done') toast(`Run ${run.mode === 'real' ? 'on the machine' : 'in the simulator'} done: the recording was submitted`, 'ok', { title: 'Learn' });
  }
  async function cancelRun() {
    const path = st.run && st.run.task ? `/api/learn/${mid()}/tasks/${st.run.task}/cancel` : `/api/learn/${mid()}/session/run/cancel`;
    const r = await soft('POST', path, {});
    if (!r.ok && r.status === 404) { app.stop('Learn: cancel the test run'); return; }
    if (st.run && st.run.task) pollTask(); else pollRun();
  }
  async function loadRuns() {
    if (st.runs || st.runsMissing) return;
    const r = await soft('GET', `/api/learn/${mid()}/runs`);
    if (r.ok) st.runs = (r.data && (r.data.runs || r.data)) || []; else st.runsMissing = true;
    paintCentre();
  }
  function wizard() {
    const s = st.session, t = testOf(s.test_id) || { title: s.test_id, setup: [], equipment: [], measures: [] };
    const cur = PHASES.findIndex(([p]) => p === s.phase);
    const rail = h('div', { class: 'wizsteps' }, PHASES.map(([p, label], i) => h('div', { class: `ws${i < cur || s.phase === 'done' ? ' done' : ''}${i === cur ? ' cur' : ''}` }, i < cur || s.phase === 'done' ? icon('check', 12) : h('span', {}, String(i + 1)), label)));
    let body, next = null;
    if (s.phase === 'equipment') {
      body = [h('p', {}, 'Tick each item when it is on the bench.'), ...t.equipment.map(e => h('div', { class: 'row between' }, checkbox(e.label, !!s.equipment[e.id], v => { if (v) act('session/confirm', { item: e.id }, `equipment ${e.id}`); }, { disabled: s.equipment[e.id] ? 'ticked' : '' }), h('small', { class: 'muted' }, e.detail)))];
      next = ['Tick every item', '', null];
    } else if (s.phase === 'setup') {
      const obs = observations();
      if (!obsTimer) obsTimer = setTimeout(pollObservations, 50);
      body = [h('div', { class: 'row' }, h('span', { class: 'note' }, 'Operator'), opName()), ...t.setup.map((stp, i) => stepLine(stp, s.steps[i], i, obs)),
        st.obsMissing ? h('div', { class: 'card warn' }, h('div', { class: 'note' }, 'This server does not report instrument observations yet (GET /api/learn/…/observations): steps checked by the camera, dial or keep-out cannot pass here. Only state, homed and mic come from this page.'))
          : h('div', { class: 'note' }, 'Steps marked "machine check" pass by themselves as soon as the instruments see them.')];
      next = null;
    } else if (s.phase === 'sim') {
      body = [h('p', {}, `The plan check runs the test's moves through the same checks as a real run (homed box, keep-out zones, feeds) without moving anything.${t.sim_ok ? '' : ' This test has no full simulator model: only the plan is checked.'}`),
        s.sim ? h('div', { class: `solved${s.sim.ok ? '' : ' bad'}` }, s.sim.ok ? 'Plan check passed.' : `Plan check failed: ${plainError(s.sim.error || 'no reason given')}`) : null];
      if (s.sim && s.sim.ok) body.push(runPanel(s, t, false));
      next = s.sim && s.sim.ok ? null : ['Run the plan check', '', () => act('session/step', {}, 'plan check')];
    } else if (s.phase === 'approval') {
      const name = opName();
      const hold = holdToConfirm('Hold to approve the real run', () => act('session/approve', { by: operator }, 'approve'), { kind: 'go', icon: 'approve' });
      const why = operator ? '' : 'Type your name first';
      hold.disabled = !!why; if (why) hold.dataset.why = why;
      hold.dataset.needsName = '1'; // typing a name enables it at once (B5)
      body = [h('div', { class: 'card' },
        h('b', {}, `Approve: ${t.title}`),
        h('ul', { class: 'asum' }, h('li', {}, `About ${t.minutes} min · risk ${t.risk}${t.cuts_metal ? ' · CUTS METAL' : ' · no cutting'}`), h('li', {}, t.kind === 'query' ? 'Reads the controller\'s settings: nothing moves' : t.builder ? 'Studio plans the moves; the machine runs them' : 'You run it, step by step, with Studio guiding'), h('li', {}, `Measures: ${t.measures.map(prettyKey).join(', ')}`), s.sim && s.sim.est_s ? h('li', {}, `Plan ~${Math.round(s.sim.est_s)} s`) : null),
        h('div', { class: 'note' }, 'The safety kernel checks again when it runs: homed, inside the box, keep-out zones, watchdog, router switch.'),
        h('div', { class: 'row' }, h('span', { class: 'note' }, 'Approved by'), name), hold,
        h('div', { class: 'note' }, 'Approving records your name. It does not start the machine.'))];
    } else if (s.phase === 'real_run') {
      body = [h('div', { class: 'card' }, h('b', {}, `Approved by ${s.approval.by} at ${String(s.approval.at).slice(11, 16)}`),
        h('div', { class: 'note' }, 'Run the test from here. The server plans it, the safety kernel checks it again, and the recording is submitted when it ends.')), runPanel(s, t, true)];
    } else if (s.phase === 'review') {
      const keep = new Set((s.proposals || []).map(p => p.key));
      body = [h('p', {}, 'The analysis proposes these profile changes. Tick the ones to write.'),
        h('table', { class: 'kvt' }, h('tr', {}, h('th', {}, ''), h('th', {}, 'Parameter'), h('th', {}, 'Before'), h('th', {}, 'After'), h('th', {}, 'Confidence'), h('th', {}, 'Note')),
          (s.proposals || []).map(p => h('tr', {}, h('td', {}, checkbox('', true, v => { if (v) keep.add(p.key); else keep.delete(p.key); })), h('td', {}, prettyKey(p.key)),
            h('td', { class: 'n' }, `${fmtVal(p.before.value)} ${p.before.unit || ''}`), h('td', { class: 'n' }, h('b', {}, `${fmtVal(p.after.value)}`), p.after.sigma != null ? ` ± ${fmtVal(p.after.sigma)}` : ''),
            h('td', {}, `${p.before.confidence} → ${p.after.confidence}`), h('td', { class: 'note' }, p.note || '')))),
        h('div', { class: 'row' }, button('Accept selected', { icon: 'check', kind: 'primary', onClick: () => act('accept', { keys: [...keep], by: operator || 'user' }, 'accept') }), button('Reject all', { icon: 'close', onClick: () => act('reject', { by: operator || 'user' }, 'reject') }))];
    } else {
      body = [h('div', { class: `solved${s.phase === 'done' ? '' : ' bad'}` }, s.phase === 'done' ? `Done.${s.decision && s.decision.accepted ? ` Written to the profile: ${s.decision.accepted.map(prettyKey).join(', ') || 'nothing'}.` : ''}` : `${s.phase === 'aborted' ? 'Aborted' : 'Failed'}${s.error ? `: ${plainError(s.error)}` : ''}${s.abort_reason ? `: ${plainError(s.abort_reason)}` : ''}`),
        h('div', { class: 'row' }, s.phase !== 'done' ? button('Start this test again', { icon: 'wizard', kind: 'primary', onClick: () => startTest(s.test_id), tip: 'A new session for the same test; the failed one stays in the log' }) : null,
          button('Back to the machine', { icon: 'learn', onClick: () => { st.view = 'programme'; load(); } }))];
    }
    const nb = next ? button(next[0], { icon: 'nextop', kind: 'primary', disabled: st.busy ? 'Working…' : '', onClick: () => next[2] && next[2]() }) : null;
    if (nb && !next[2]) nb.hidden = true;
    return h('div', {},
      h('h2', {}, t.title), h('p', { class: 'lead' }, plainNote(t.why)), rail, h('div', { class: 'wizbody' }, ...body),
      h('div', { class: 'wizfoot' }, button('Abort session', { icon: 'close', kind: 'ghost', disabled: open() ? '' : 'Session closed', onClick: abortSession }), h('span', { class: 'grow' }), nb));
  }
  function stepLine(stp, rec, i, obs = {}) {
    const chk = stp.check;
    const ok = rec.status === 'pass';
    const mark = h('span', {}, statusIcon(ok ? 'valid' : rec.status === 'fail' ? 'error' : 'none'));
    let ctl = null;
    const named = b => { b.dataset.needsName = '1'; return b; };
    if (!ok && (!chk || chk.kind === 'confirm')) ctl = named(button('Done', { icon: 'check', disabled: operator ? '' : 'Type your name first', onClick: () => act('session/confirm', { item: i, by: operator }, 'confirm step') }));
    else if (!ok && chk && chk.kind === 'measure') {
      let v = null;
      const sp = stepper({ value: null, step: 0.01, unit: chk.unit || '', digits: 3, label: chk.text, allowEmpty: true, onChange: x => { v = x; }, width: '110px' });
      ctl = h('div', { class: 'row' }, sp, named(button('Enter', { disabled: operator ? '' : 'Type your name first', onClick: () => act('session/confirm', { item: i, value: v, by: operator }, 'measurement') })));
    } else if (!ok && chk && chk.kind === 'auto') {
      const v = obs[chk.observe];
      const src = st.obsSources[chk.observe];
      const noMic = /^mic_/.test(chk.observe) && ((app.getState().bench || {}).audio || {}).available === false;
      ctl = noMic ? h('span', { class: 'badge bad', 'data-tip': 'This Studio has no microphone: this step cannot pass here' }, 'no microphone')
        : h('span', { class: 'badge live', 'data-tip': src ? 'checked by the instruments' : 'checked by the machine' }, v === undefined ? `machine check: waiting for ${obsWord(chk.observe)}` : `machine check: ${obsWord(chk.observe)} not there yet`);
    } else if (ok && chk && chk.kind === 'auto') ctl = h('span', { class: 'badge ok' }, 'passed (machine check)');
    const msg = rec.message && rec.by && !String(rec.message).includes(rec.by) ? `${rec.message} · ${rec.by}` : rec.message || (rec.by ? `confirmed by ${rec.by}` : '');
    return h('div', { class: 'stepline' }, mark, h('div', {}, h('div', {}, `${i + 1}. ${stp.text}`), chk ? h('div', { class: 'sm' }, chk.text) : null,
      msg ? h('div', { class: `sm ${rec.status === 'fail' ? 'bad' : ''}` }, msg) : null, chk && chk.lesson ? h('div', { class: 'sm muted' }, `Why: ${chk.lesson}`) : null), ctl);
  }
  /** run in the simulator / run for real, with progress, auto-submit and retry */
  function runPanel(s, t, real) {
    const run = st.run || s.run || null;
    const running = run && run.state === 'running';
    const failed = run && ['failed', 'error', 'cancelled'].includes(run.state);
    if (st.runMissing) {
      loadRuns();
      const pick = st.runs && st.runs.length ? h('div', {}, h('div', { class: 'note' }, 'Recent runs on this server: pick the one that recorded this test.'),
        h('table', { class: 'kvt' }, st.runs.slice(0, 8).map(rr => h('tr', {}, h('td', { class: 'mono' }, rr.dir || rr), h('td', {}, rr.at || ''), h('td', {}, button('Submit this run', { icon: 'send', onClick: () => act('session/submit', { result: { run_dir: rr.dir || rr }, source: 'studio' }, 'submit') }))))))
        : h('div', { class: 'note' }, st.runsMissing ? 'It does not list recent runs either: run the test from Control and come back when the server is updated.' : 'Looking for recent runs…');
      return h('div', { class: 'card warn runpanel' }, h('b', {}, 'This server cannot run Learn tests yet (POST …/session/run).'), real ? pick : null, real ? button('Go to Control', { icon: 'control', onClick: () => app.setWs('control') }) : null);
    }
    const rows = [];
    if (running) rows.push(taskBar({ progress: run.progress, stage: run.stage || run.msg, eta_s: run.eta_s, elapsed_s: run.elapsed_s }, { label: run.mode === 'real' ? 'Running on the machine' : 'Running in the simulator', onCancel: cancelRun }));
    if (failed) rows.push(h('div', { class: 'solved bad' }, h('b', {}, `The ${run.mode === 'real' ? 'machine' : 'simulator'} run did not give a result`), h('div', { class: 'note' }, plainError(run.error || run.msg || run.state)), h('div', { class: 'note' }, 'Nothing was written to the profile. Fix what it says, then run again.')));
    if (run && run.state === 'done' && s.phase !== 'review') rows.push(h('div', { class: 'solved' }, `Run done. ${real ? 'The recording was submitted.' : 'Simulated recording submitted: review below, or run for real.'}`));
    if (st.runErr && !running) rows.push(h('div', { class: 'note bad' }, plainError(st.runErr)));
    const simB = button(failed && run.mode === 'sim' ? 'Retry in the simulator' : 'Run in the simulator', { icon: 'simulate', kind: real ? '' : 'primary', disabled: running ? 'A run is in progress' : st.busy ? 'Working…' : t.sim_ok === false ? 'This test has no simulator model: the plan check above is what can be checked without the machine' : '', onClick: () => runTest('sim'), tip: 'The simulated machine runs the test; its recording is submitted like a real one' });
    let realB = null;
    if (real) {
      realB = holdToConfirm(failed && run.mode === 'real' ? 'Hold to run again on the machine' : 'Hold to run on the machine', () => runTest('real'), { kind: 'go', icon: 'play' });
      const why = running ? 'A run is in progress' : !operator ? 'Type your name first' : '';
      realB.disabled = !!why; if (why) realB.dataset.why = why;
      realB.dataset.needsName = running ? 'A run is in progress' : '1';
    }
    return h('div', { class: 'runpanel' }, ...rows,
      real ? h('div', { class: 'row' }, h('span', { class: 'note' }, 'Run by'), opName()) : null,
      h('div', { class: 'row' }, simB, realB),
      real ? h('div', { class: 'note' }, `Moves the machine: about ${t.minutes} min${t.cuts_metal ? ', CUTS METAL' : ''}. Space holds, Esc is STOP. Agents cannot start this: a person holds the button.`) : null);
  }

  function paint() {
    if (app.getState().ws !== W) return;
    paintList();
    paintCentre();
    paintInspector();
    C.refresh();
  }

  return {
    id: W, name: 'Machines', icon: 'machine', browserTitle: 'Your machines', view: 'center',
    enter() { paint(); load(); },
    leave() { clearTimeout(obsTimer); obsTimer = 0; clearTimeout(runTimer); },
    refresh: () => { load(); },
    update(s, ch) { if (s.ws === W && ch.includes('settings')) paintList(); },
    startTest, state: st, showTools,
    select(id) { st.machine = id; st.view = 'programme'; planShown.delete(id); load(); },
    paletteItems: () => (st.catalog ? st.catalog.tests.map(t => ({ label: `Learn: ${t.title}`, sub: `${t.minutes} min · ${t.measures.length} values`, icon: 'learn', run: () => startTest(t.id) })) : []),
  };
}

function fmtVal(v) {
  if (v == null) return '-';
  if (typeof v === 'number') return Math.abs(v) >= 100 ? v.toFixed(1).replace(/\.0$/, '') : Math.abs(v) >= 1 ? v.toFixed(3).replace(/0+$/, '').replace(/\.$/, '') : v.toPrecision(3);
  if (Array.isArray(v)) return `${v.length} values`;
  if (typeof v === 'object') return `${Object.keys(v).length} values`;
  return String(v);
}
