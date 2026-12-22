// Machines tab: your machines (settings), the starting templates and the tool library, and for the
// selected machine its page: what it can hold (every profile value with confidence, source and
// age), the equipment on hand, its history, and the Learn tests ranked "most valuable next" for
// this machine and the user's goals. Each test opens the guided wizard over /api/learn/* (the
// server's phases: equipment -> setup -> sim -> approval -> real_run -> review -> done; a real run
// needs a named person and a hold-to-confirm).
import { h, icon, $, fmt } from '../core/dom.js';
import * as C from '../core/commands.js';
import { section, button, checkbox, statusIcon, setDisabled, stepper } from '../ui/components.js';
import { toast, modal, holdToConfirm, menu } from '../ui/overlay.js';
import { createPanes } from '../ws/control_panes.js';
import { soft, taskBar } from '../ws/tasks.js';
import { emptyState } from '../ws/mfg_sim.js';
import { toolLibrary } from './toollib_view.js';
import { importWords } from '../ws/toollib.js';
import { probeCard, importFromUrl, exportBundle } from './machine_extra.js';
import { haasCard } from './machine_haas.js';
import { keyWords, plainError, plainNote, fmtVal } from '../core/humane.js';
import { planView } from './machines_plan.js';

const GROUPS = [
  ['Motion', /^(lost_motion|steps_per_mm|backlash|repeat|max_rate|accel|runner|travel)/], ['Stiffness', /^(stiffness|deflection)/],
  ['Spindle', /^spindle/], ['Cutting', /^(chatter|cut_force)/], ['Probing', /^prob/], ['Other', /./],
];
const groupOf = k => GROUPS.find(([, r]) => r.test(k))[0];
const CONF_STATUS = { measured: 'valid', estimated: 'warning', default: 'error' };
const PHASES = [['equipment', 'Equipment'], ['setup', 'Setup'], ['sim', 'Plan check'], ['approval', 'Approval'], ['real_run', 'Real run'], ['review', 'Review'], ['done', 'Done']];
// the profile keys a machinist would not read as words (hunt polish 3)
const NAMES = { runner_feed_cap_xy_mm_min: 'Fastest feed on X and Y (mm/min)', runner_feed_cap_z_mm_min: 'Fastest feed on Z (mm/min)', deflection_tool_mm_per_n: 'Bit deflection per newton (mm/N)',
  surface_tilt_mm_per_m: 'Bed tilt (mm per m)', surface_residual_mm: 'Bed flatness after tilt (mm)', pitch_error_x_um_per_m: 'X position error (µm per m)',
  squareness_xy_deg: 'Gantry squareness (°)', mic_clipped_dials: 'Dials where the microphone clipped', periodic_error_x_um: 'X repeating error (µm)' };
const prettyKey = k => NAMES[k] || keyWords(k);
// an analysis note in shop words: µm, ±, no arrows (hunt2 learn polish 1)
const noteWords = n => String(n || '').replace(/\bum\b/g, 'µm').replace(/\+-/g, '±').replace(/\s*->\s*/g, ': ').replace(/\bsigma\b/g, 'spread');
const unitWords = u => String(u || '').replace(/\bum\b/g, 'µm').replace(/\^2/g, '²').replace(/\^3/g, '³');
// what an automatic setup check watches, in words (B3: never the observation key)
const OBS_WORDS = { haas_answering: 'the Haas', haas_cut_samples: 'a program cutting', work_zero_set: 'the work zero', mic_peak: 'the microphone level', mic_clipping: 'microphone clipping', state: 'the machine state', homed: 'homing', connected: 'the connection', dial_conf: 'the dial reading', dial_locked: 'the dial in the camera', gauge_locked: 'the force gauge in the camera', camera: 'the camera' };
const obsWord = k => OBS_WORDS[k] || keyWords(k).toLowerCase();

export function machinesView(app) {
  const W = 'machines';
  const st = { machine: null, profile: null, programme: null, catalog: null, page: null, library: null, session: null, sel: null, view: 'programme', history: {}, err: null, busy: false,
    obs: null, obsSources: {}, obsMissing: false, obsSent: '', runMissing: false, runs: null, runsMissing: false, runErr: null, simHint: null, formVals: {} };
  let obsTimer = 0, runTimer = 0, apTimer = 0;
  const planShown = new Set();
  const panes = createPanes(app);
  // the name is kept in Studio's settings: localStorage is per origin, and the desktop app's port changes each launch
  let operator = (app.settings() || {}).operator || localStorage.getItem('studio.operator') || '';
  let opSave = 0;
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
    if (open() && (st.view === 'programme' || st.view === 'plan')) { st.view = 'wizard'; resumeRun(); }
    else if (st.plan && !st.plan.dismissed && st.view === 'programme' && fresh) { st.view = 'plan'; app.track('plan_view'); }
    paint();
  }
  async function act(path, body, what) {
    st.busy = true; paint();   // paint never throws (safe below): the request always goes out
    const r = await app.post(`/api/learn/${mid()}/${path}`, body);
    st.busy = false;
    if (!r.ok) { app.refuse(what, r.error); paint(); return null; }
    if (r.data && r.data.phase) { if (!st.session || st.session.phase !== r.data.phase) st.runErr = null; st.session = r.data; }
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
  async function startTest(id) {
    st.run = null; st.runErr = null; st.obsSent = '';
    app.track('learn_start', id);
    const s = await act('session/start', { test_id: id }, `start ${id}`);
    if (s) showWizard();
  }
  function showWizard() { st.view = 'wizard'; st.sel = null; paint(); }
  function showTools() { st.view = 'tools'; tools.load(); paint(); }
  C.register({ id: 'studio.learn.abort', ws: W, label: 'Abort this Learn session', short: 'Abort', icon: 'close', enabled: () => (open() ? '' : 'No open session'), run: abortSession });
  async function abortSession() {
    const live = st.run && st.run.state === 'running';
    const moving = live && st.session && (testOf(st.session.test_id) || {}).moves;
    const body = `${moving ? 'The test is running: the machine stops now, as with STOP. Re-arm it in Control before the next run. ' : live ? 'The running test stops now. ' : ''}The steps done so far are kept in the session log; nothing is written to the profile.`;
    if (!(await modal({ title: 'Abort this learn session?', body, ok: 'Abort session', danger: true }))) return;
    await act('session/abort', { reason: 'aborted in Studio' }, 'abort');
    clearTimeout(runTimer); st.run = null; st.runErr = null;
    st.view = 'programme'; load();
  }

  // ---------------------------------------------------------------- left: your machines
  const CONN = { 'this-server': 'on this computer', serial: 'USB serial', linuxcnc: 'LinuxCNC bridge', haas: 'Haas, read only', 'profile-only': 'profile only' };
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
      const same = r => JSON.stringify(r.before && r.before.value) === JSON.stringify(r.after && r.after.value);
      host.replaceChildren(section('l-hist0', 'History', hist.length ? h('div', { class: 'histlist' }, hist.slice(0, 20).map(r => h('div', { class: 'hrow' },
        h('small', { class: 'muted' }, String(r.ts || r.date || '').slice(0, 10)), h('span', {}, r.key ? (same(r) ? `${prettyKey(r.key)}: ${fmtVal(r.after && r.after.value)} confirmed${r.after && r.after.confidence ? ` (${r.after.confidence})` : ''}` : `${prettyKey(r.key)}: ${fmtVal(r.before && r.before.value)} → ${fmtVal(r.after && r.after.value)}`) : (r.evidence && r.evidence.event) === 'created' ? 'Profile created' : (r.evidence && r.evidence.event) === 'example' ? 'Started from the stock profile' : (r.evidence && r.evidence.event) || 'Changed'))))
        : h('div', { class: 'empty' }, 'Nothing changed yet. A test you accept appears here.')));
      return;
    }
    const p = pr.params[k];
    const pending = st.programme && st.programme.pending ? st.programme.pending[k] : null;
    const tests = st.catalog ? st.catalog.tests.filter(t => t.measures.includes(k)) : [];
    const hist = st.history[k];
    host.replaceChildren(...[
      h('div', { class: 'row' }, button('Machine history', { icon: 'history', kind: 'ghost', onClick: () => { st.sel = null; paint(); } })),
      section('l-param', prettyKey(k), h('div', { class: 'pg' },
        h('div', { class: 'l' }, 'Value'), h('div', { class: 'v mono' }, h('b', {}, fmtVal(p.value)), ` ${unitWords(p.unit)}`),
        h('div', { class: 'l' }, 'Uncertainty'), h('div', { class: 'v mono' }, p.sigma != null ? `± ${fmtVal(p.sigma)} ${unitWords(p.unit)}` : '-'),
        h('div', { class: 'l' }, 'Confidence'), h('div', { class: 'v', 'data-tip': p.confidence === 'measured' ? 'from a test on this machine' : p.confidence === 'estimated' ? 'from a fit, a vendor figure or a neighbouring tool' : 'a generic default' }, statusIcon(CONF_STATUS[p.confidence] || 'none'), ` ${p.confidence === 'default' ? 'typical, not measured' : p.confidence}`),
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
        button('Add a machine', { icon: 'plus', kind: 'primary', onClick: () => app.openFirstRun({ step: 'machines' }) }))));
      return;
    }
    if (!st.programme) { c.replaceChildren(h('div', { class: 'center-pane' }, h('p', { class: 'lead' }, st.err || 'Loading…'))); return; }
    let body;
    try {
      body = st.view === 'wizard' && st.session ? wizard() : st.view === 'plan' && st.plan ? plan() : st.view === 'tests' ? library() : st.view === 'equipment' ? equipment() : programme();
    } catch (err) {
      // a screen that cannot be drawn never strands the session (hunt B4): say so, keep Abort working
      console.error('machines view', err);
      body = h('div', { class: 'card warn' }, h('b', {}, 'This screen could not be shown'), h('div', { class: 'note' }, 'OtterCNC logged the problem. The test stays open on the server: abort it to start another.'),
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
      h('div', { class: 'row', style: { gap: '6px' } }, h('span', { class: 'badge' }, `${t.minutes} min`), h('span', { class: `badge ${t.risk === 'high' ? 'bad' : t.risk === 'medium' ? 'warn' : 'ok'}` }, `risk ${t.risk}`),
        t.cuts_metal ? h('span', { class: 'badge warn' }, 'cuts metal') : null,
        t.sim_ok ? h('span', { class: 'badge', 'data-tip': 'The simulator can run this test end to end' }, 'simulator')
          : t.moves || t.run === 'gauge' ? h('span', { class: 'badge warn', 'data-tip': 'The simulator only checks its plan: the run needs the real machine and instrument' }, `needs the real ${instrumentWord(t)}`) : null,
        h('span', { class: `badge ${status === 'done' ? 'ok' : status === 'failed' ? 'bad' : ''}` }, status === 'never' ? 'not run' : status),
        blocked.length ? h('span', { class: 'badge' }, `after: ${blocked.map(blockWord).join(', ')}`) : null),
      rec ? h('div', { class: 'td' }, `Value ${fmt(rec.value, 2)} · cost ${fmt(rec.cost, 2)}`) : null);
    if (blocked.length) {   // a blocked test reads as waiting, and starts what it waits for (hunt2 learn minor 10)
      tile.classList.add('blocked');
      const first = blocked.find(id => testOf(id));
      tile.dataset.why = `Runs after ${blocked.map(blockWord).join(', ')}${first ? `: click to run ${testTitle(first)} first` : ''}`;
      if (!first) { tile.setAttribute('aria-disabled', 'true'); return tile; }
      tile.addEventListener('click', () => { if (open()) { toast('A test is already in progress: finish or abort it first', 'warn'); showWizard(); } else startTest(first); });
      return tile;
    }
    tile.addEventListener('click', () => { if (open()) { toast('A session is already open: finish or abort it first', 'warn'); showWizard(); } else startTest(t.id); });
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
          h('div', { class: 'row' }, isActive ? h('span', { class: 'badge ok' }, mine && mine.connection.kind === 'haas' ? 'Control shows this machine' : 'Control drives this machine') : button('Use in Control', { icon: 'control', onClick: async () => { await app.saveSettings({ active_machine: st.machine }); paintList(); paint(); } }),
            mine ? button('Get more from this machine', { icon: 'wizard', kind: 'ghost', tip: 'What this controller offers, what is turned off, and how to turn it on', onClick: () => app.openGetMore({ machine: st.machine }) }) : null, more)),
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
            h('td', {}, prettyKey(p.key)), h('td', { class: 'n mono' }, `${fmtVal(p.value)} ${unitWords(p.unit)}`),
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
        t.blocked_by.length ? h('span', { class: 'badge' }, `after: ${t.blocked_by.map(blockWord).join(', ')}`) : null,
        t.missing_equipment.length ? h('span', { class: 'badge warn' }, `needs ${t.missing_equipment.map(equipName).join(', ')}`) : null));
    if (t.blocked_by.length) {
      // a test that cannot start yet reads as waiting, not as a button that refuses (B11); when what it
      // waits for is a test, the tile starts that one (hunt minor 11)
      tile.classList.add('blocked');
      const first = t.blocked_by.find(id => testOf(id));
      tile.dataset.why = `Runs after ${t.blocked_by.map(blockWord).join(', ')}${first ? `: click to run ${testTitle(first)} first` : ''}`;
      if (!first) { tile.setAttribute('aria-disabled', 'true'); return tile; }
      tile.addEventListener('click', () => { if (open()) { toast('A test is already in progress: finish or abort it first', 'warn'); showWizard(); } else startTest(first); });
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
    return h('div', {}, h('h2', {}, 'Instruments and tools you own'), h('p', { class: 'lead' }, 'Tests that need something you do not have rank lower.'),
      button('Back to the machine', { icon: 'machine', onClick: () => { st.view = 'programme'; paint(); } }),
      h('div', { class: 'wizbody' }, eq.map(e => h('div', { class: 'row between' }, checkbox(`${e.label}`, owned.has(e.id), v => {
        const next = v ? [...owned, e.id] : [...owned].filter(x => x !== e.id);
        act('equipment', { owned: next }, 'equipment');
      }), h('small', { class: 'muted' }, e.detail)))));
  }

  // ---------------------------------------------------------------- wizard
  function opName() {
    const i = h('input', { class: 'tin', type: 'text', placeholder: 'Your name', 'data-tip': 'Recorded with each confirmation', value: operator, 'aria-label': 'Operator name', style: { maxWidth: '260px' } });
    i.addEventListener('input', () => {
      operator = i.value.trim(); localStorage.setItem('studio.operator', operator);
      clearTimeout(opSave); opSave = setTimeout(() => app.saveSettings({ operator }), 600);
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
    if (tw.tripped) { o.state = 'Stopped'; o.homed = false; }   // after STOP nothing is ready until re-armed (learn/observe.py)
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
      else if (r.ok && r.data) { st.obs = r.data.observations || r.data; st.obsSources = r.data.sources || {}; st.simHint = r.data.sim || null; }
    }
    const t = testOf(s.test_id);
    const obs = observations();
    const key = JSON.stringify(obs);
    // every change goes to the server, also once the machine checks passed: a STOP or an alarm then un-passes them (hunt2 learn minor 13)
    const anyAuto = t && t.setup.some(stp => stp.check && stp.check.kind === 'auto');
    if (anyAuto && key !== st.obsSent && Object.keys(obs).length) {
      st.obsSent = key;
      const r = await app.post(`/api/learn/${mid()}/session/step`, { observations: obs });
      if (r.ok && r.data && r.data.phase) st.session = r.data;
    }
    obsTimer = st.session && st.session.phase === 'setup' ? setTimeout(pollObservations, 1500) : 0;
    pollPaint();
  }
  // ---------------------------------------------------------------- running the test from here
  async function runTest(mode) {
    st.runErr = null;
    const body = { mode, ...(mode === 'real' ? { by: operator } : {}) };
    st.busy = true; paintCentre();
    const r = await soft('POST', `/api/learn/${mid()}/session/run`, body);
    st.busy = false;
    if (r.status === 404) { st.runMissing = true; paintCentre(); loadRuns(); return; }
    if (!r.ok) {
      const kind = (testOf(st.session && st.session.test_id) || {}).run;
      st.runErr = r.error; app.refuse(mode !== 'real' ? 'run in the simulator' : kind === 'read' ? 'read the settings' : kind === 'job' ? 'write the job' : 'run on the machine', r.error);
      const s2 = await app.get(`/api/learn/${mid()}/session`);   // a refusal may have moved the session (approve again)
      if (s2.ok && s2.data && s2.data.session) st.session = s2.data.session;
      paintCentre(); return;
    }
    if (r.data && r.data.task) { st.run = { mode, task: r.data.task, state: 'running', progress: 0, stage: 'starting', elapsed_s: 0, eta_s: r.data.planned_s ?? null }; pollTask(); return; }
    st.run = null;
    if (r.data && (r.data.phase || r.data.run)) st.session = r.data.phase ? r.data : { ...st.session, run: r.data.run };
    pollRun();
  }
  /** the server runs the test as a background task: progress, stage, ETA from GET /api/learn/tasks/<id>
   *  (tasks are server-wide, not per machine). A task that finished with ok:false is a failed run,
   *  with the server's own reason; a poll that cannot reach the task keeps trying, it never reads as a result. */
  async function pollTask() {
    clearTimeout(runTimer);
    const run = st.run;
    if (!run || !run.task) return;
    const r = await soft('GET', `/api/learn/tasks/${run.task}`);
    if (st.run !== run) return;   // a newer run (or none) took its place while this poll was out
    if (r.ok && r.data) st.run = { ...run, ...runFromTask(r.data), lost: 0 };
    else if (r.status === 404) st.run = { ...run, state: 'failed', error: 'the server lost track of this run (it restarted?): check the machine, then run again' };
    else st.run = { ...run, lost: (run.lost || 0) + 1 };   // server busy or briefly away: keep polling
    if (st.run.state === 'running') { pollPaint(); runTimer = setTimeout(pollTask, 500); return; }
    const s2 = await app.get(`/api/learn/${mid()}/session`);
    if (s2.ok && s2.data && s2.data.session) st.session = s2.data.session;
    if (st.run.state === 'done') toast(doneWords(st.run.mode), 'ok', { title: 'Learn' });
    paintCentre();
  }
  function doneWords(mode) {
    const t = st.session && testOf(st.session.test_id);
    const k = t && t.run;
    if (k === 'job') return 'The job is written: load it in Control to cut it';
    if (k === 'read') return 'Settings read: check the values below';
    if (mode !== 'real') return 'Run in the simulator done';
    return st.session && st.session.phase === 'review' ? 'Run on the machine done: check the values below' : 'Run on the machine done';
  }
  /** after a reload or a restart: pick up the run the server is still doing for this machine */
  function resumeRun() {
    const t = st.programme && st.programme.run_task;
    if (!t || (st.run && st.run.task === t.id)) return;
    st.run = { mode: (t.meta || {}).mode || 'real', task: t.id, ...runFromTask(t) };
    if (st.run.state === 'running') pollTask();
  }
  async function pollRun() {
    clearTimeout(runTimer);
    const r = await app.get(`/api/learn/${mid()}/session`);
    if (r.ok && r.data && r.data.session) st.session = r.data.session;
    const run = st.session && st.session.run;
    paintCentre();
    if (run && run.state === 'running') runTimer = setTimeout(pollRun, 500);
    else if (run && run.state === 'done') toast(doneWords(run.mode), 'ok', { title: 'Learn' });
  }
  /** while the approval card is up: the server sends the session back to approval when the machine
   *  changed (reconnect, STOP, home, work zero, restart), so a stale approval never stays on screen */
  async function checkApproval() {
    apTimer = 0;
    if (!st.session || st.session.phase !== 'real_run' || app.getState().ws !== W || st.view !== 'wizard') return;
    if (st.run && st.run.state === 'running') return;
    const r = await app.get(`/api/learn/${mid()}/session`);
    if (r.ok && r.data && r.data.session) {
      const was = st.session.phase;
      st.session = r.data.session;
      if (st.session.phase !== was) { st.runErr = null; pollPaint(); return; }
    }
    if (st.session && st.session.phase === 'real_run') apTimer = setTimeout(checkApproval, 2500);
  }
  async function cancelRun() {
    // cancelling stops the executor the way STOP does (learn/run.py); a run the server cannot find is STOPped outright
    const r = st.run && st.run.task ? await soft('POST', `/api/learn/tasks/${st.run.task}/cancel`, {}) : { ok: false, status: 404 };
    if (!r.ok) { app.stop('Learn: cancel the test run'); }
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
    const ro = (t.controllers || []).includes('haas');   // a Haas test only reads the control: nothing moves
    const phases = ro ? PHASES.map(([p, l]) => [p, { sim: 'Check', real_run: 'Read' }[p] || l]) : PHASES;
    const rail = h('div', { class: 'wizsteps' }, phases.map(([p, label], i) => h('div', { class: `ws${i < cur || s.phase === 'done' ? ' done' : ''}${i === cur ? ' cur' : ''}` }, i < cur || s.phase === 'done' ? icon('check', 12) : h('span', {}, String(i + 1)), label)));
    let body, next = null;
    if (s.phase === 'equipment') {
      body = [h('p', {}, ro ? 'Tick each item when it is in place.' : 'Tick each item when it is on the bench.'), ...t.equipment.map(e => h('div', { class: 'row between' }, checkbox(e.label, !!s.equipment[e.id], v => act('session/confirm', { item: e.id, value: v }, `equipment ${e.id}`), { disabled: st.busy ? 'Working…' : '' }), h('small', { class: 'muted' }, e.detail)))];
      next = ['Tick every item', '', null];
    } else if (s.phase === 'setup') {
      const obs = observations();
      if (!obsTimer) obsTimer = setTimeout(pollObservations, 50);
      body = [h('div', { class: 'row' }, h('span', { class: 'note' }, 'Operator'), opName()), ...t.setup.map((stp, i) => stepLine(stp, s.steps[i], i, obs)),
        st.obsMissing ? h('div', { class: 'card warn' }, h('div', { class: 'note' }, 'This server does not report instrument observations yet (GET /api/learn/…/observations): steps checked by the camera, dial or keep-out cannot pass here. Only state, homed and mic come from this page.'))
          : h('div', { class: 'note' }, 'Steps marked "machine check" pass by themselves as soon as the instruments see them.')];
      next = null;
    } else if (s.phase === 'sim' && ro) {
      body = [h('p', {}, 'This test only reads the Haas: OtterCNC writes nothing to it and moves nothing, so there are no moves to check.'),
        s.sim && !s.sim.ok ? h('div', { class: 'solved bad' }, plainError(s.sim.error || 'no reason given')) : null];
      next = ['Continue', '', () => act('session/step', {}, 'check')];
    } else if (s.phase === 'sim') {
      const what = t.moves ? 'The plan check runs the test\'s moves through the same checks as a real run (homed box, keep-out zones, feeds) without moving anything.'
        : t.run === 'job' ? 'The plan check writes the test\'s job to a scratch folder and checks the program. Control checks it again against your work zero when you load it.'
          : 'This test moves no axes: the plan check only checks its settings.';   // hunt2 learn minor 6
      body = [h('p', {}, `${what}${t.sim_ok || !t.moves ? '' : ' This test has no full simulator model: only the plan is checked.'}`),
        s.sim ? h('div', { class: `solved${s.sim.ok ? '' : ' bad'}` }, s.sim.ok ? 'Plan check passed.' : `Plan check failed: ${plainError(s.sim.error || 'no reason given')}`) : null];
      if (s.sim && s.sim.ok) body.push(runPanel(s, t, false));
      next = s.sim && s.sim.ok ? null : ['Run the plan check', '', () => act('session/step', {}, 'plan check')];
    } else if (s.phase === 'approval') {
      const name = opName();
      const hold = holdToConfirm(ro ? 'Hold to approve' : 'Hold to approve the real run', () => act('session/approve', { by: operator }, 'approve'), { kind: 'go', icon: 'approve' });
      const why = operator ? '' : 'Type your name first';
      hold.disabled = !!why; if (why) hold.dataset.why = why;
      hold.dataset.needsName = '1'; // typing a name enables it at once (B5)
      body = [s.error ? h('div', { class: 'solved bad' }, plainError(s.error)) : null, h('div', { class: 'card' },
        h('b', {}, `Approve: ${t.title}`),
        h('ul', { class: 'asum' }, h('li', {}, ro ? 'Reads the Haas: nothing moves and nothing is sent to it' : `About ${t.minutes} min in all${s.sim && s.sim.est_s ? `, of which the machine runs about ${fmtDur(s.sim.est_s)}` : ''} · risk ${t.risk}${t.cuts_metal ? ' · CUTS METAL' : ' · no cutting'}`), ro ? null : h('li', {}, runWords(t)), h('li', {}, `Measures: ${t.measures.map(prettyKey).join(', ')}`)),
        !ro && t.moves ? h('div', { class: 'note' }, 'The safety kernel checks again when it runs: homed, inside the box, keep-out zones, watchdog, router switch.') : null,
        h('div', { class: 'row' }, h('span', { class: 'note' }, 'Approved by'), name), hold,
        h('div', { class: 'note' }, ro ? 'Approving records your name with what is learned.' : 'Approving records your name. It does not start the machine.'))];
    } else if (s.phase === 'real_run') {
      if (!apTimer && !(st.run && st.run.state === 'running')) apTimer = setTimeout(checkApproval, 2500);
      body = [h('div', { class: 'card' }, h('b', {}, `Approved by ${s.approval.by} at ${String(s.approval.at).slice(11, 16)}`),
        h('div', { class: 'note' }, ro ? 'Read now takes what OtterCNC has read from the Haas so far; if it is not enough, the reason shows here.'
          : { job: 'Write the job here, cut it from Control, then enter what the cut shows.', form: 'Do the steps at the machine, then enter the readings here.', read: 'OtterCNC reads the controller here; the values come back for you to check.' }[t.run] || 'Run the test from here. The server plans it, the safety kernel checks it again, and the recording is submitted when it ends.')), runPanel(s, t, true)];
    } else if (s.phase === 'review') {
      const keep = new Set((s.proposals || []).filter(p => !p.lowers_confidence).map(p => p.key));   // the same value from a weaker source stays unticked
      body = [h('p', {}, 'The analysis proposes these profile changes. Tick the ones to write.'),
        h('table', { class: 'kvt' }, h('tr', {}, h('th', {}, ''), h('th', {}, 'Parameter'), h('th', {}, 'Before'), h('th', {}, 'After'), h('th', {}, 'Confidence'), h('th', {}, 'Note')),
          (s.proposals || []).map(p => h('tr', {}, h('td', {}, checkbox('', keep.has(p.key), v => { if (v) keep.add(p.key); else keep.delete(p.key); }, { tip: p.lowers_confidence ? 'Same value as the profile, from a weaker source: writing it would lose the measurement' : '' })), h('td', {}, prettyKey(p.key)),
            h('td', { class: 'n' }, `${fmtVal(p.before.value)} ${unitWords(p.before.unit)}`), h('td', { class: 'n' }, h('b', {}, `${fmtVal(p.after.value)}`), p.after.sigma ? ` ± ${fmtVal(p.after.sigma)}` : '', ` ${unitWords(p.after.unit || p.before.unit)}`),
            h('td', {}, `${p.before.confidence} → ${p.after.confidence}`), h('td', { class: 'note' }, noteWords(p.note))))),
        h('div', { class: 'row' }, button('Accept selected', { icon: 'check', kind: 'primary', onClick: async () => {
          if (!keep.size && !(await modal({ title: 'Nothing is ticked', body: 'Nothing is written to the profile. The run stays in the session log.', ok: 'Finish without writing' }))) return;   // hunt2 learn minor 9
          act('accept', { keys: [...keep], by: operator || 'user' }, 'accept');
        } }), button('Reject all', { icon: 'close', onClick: async () => { if (await modal({ title: 'Reject every proposed value?', body: 'Nothing is written to the profile. The run stays in the session log.', ok: 'Reject all', danger: true })) act('reject', { by: operator || 'user' }, 'reject'); } }))];
    } else {
      body = [h('div', { class: `solved${s.phase === 'done' ? '' : ' bad'}` }, s.phase === 'done' ? `Done.${s.decision && s.decision.accepted ? ` Written to the profile: ${s.decision.accepted.map(prettyKey).join(', ') || 'nothing'}.` : ''}` : `${s.phase === 'aborted' ? 'Aborted' : 'Failed'}${s.error ? `: ${plainError(s.error)}` : ''}${s.abort_reason ? `: ${plainError(s.abort_reason)}` : ''}`),
        h('div', { class: 'row' }, s.phase !== 'done' ? button('Start this test again', { icon: 'wizard', kind: 'primary', onClick: () => startTest(s.test_id), tip: 'A new session for the same test; the failed one stays in the log' }) : null,
          button('Back to the machine', { icon: 'learn', onClick: () => { st.view = 'programme'; load(); } }))];
    }
    const nb = next ? button(next[0], { icon: 'nextop', kind: 'primary', disabled: st.busy ? 'Working…' : '', onClick: () => next[2] && next[2]() }) : null;
    if (nb && !next[2]) nb.hidden = true;
    return h('div', { class: 'wizard' },
      h('h2', {}, t.title), h('p', { class: 'lead' }, plainNote(t.why)), rail, h('div', { class: 'wizbody' }, ...body),
      h('div', { class: 'wizfoot' }, open() ? button('Abort session', { icon: 'close', kind: 'ghost', onClick: abortSession }) : null, h('span', { class: 'grow' }), nb));
  }
  function stepLine(stp, rec, i, obs = {}) {
    const chk = stp.check;
    const ok = rec.status === 'pass';
    const mark = h('span', {}, statusIcon(ok ? 'valid' : rec.status === 'fail' ? 'error' : 'none'));
    let ctl = null;
    const named = b => { b.dataset.needsName = '1'; return b; };
    if (!ok && (!chk || chk.kind === 'confirm')) ctl = named(button('Done', { icon: 'check', disabled: !operator ? 'Type your name first' : st.busy ? 'Working…' : '', onClick: () => { if (!st.busy) act('session/confirm', { item: i, by: operator }, 'confirm step'); } }));
    else if (!ok && chk && chk.kind === 'measure') {
      let v = null;
      const sp = stepper({ value: null, step: 0.01, unit: chk.unit || '', digits: 3, label: chk.text, allowEmpty: true, onChange: x => { v = x; }, width: '110px' });
      ctl = h('div', { class: 'row' }, sp, named(button('Enter', { disabled: operator ? '' : 'Type your name first', onClick: () => act('session/confirm', { item: i, value: v, by: operator }, 'measurement') })));
    } else if (!ok && chk && chk.kind === 'auto') {
      const v = obs[chk.observe];
      const src = st.obsSources[chk.observe];
      const noMic = /^mic_/.test(chk.observe) && ((app.getState().bench || {}).audio || {}).available === false;
      const badge = noMic ? h('span', { class: 'badge bad', 'data-tip': 'OtterCNC has no microphone here' }, 'cannot pass here')
        : h('span', { class: 'badge live', 'data-tip': src ? 'checked by the instruments' : 'checked by the machine' }, v === undefined ? `machine check: waiting for ${obsWord(chk.observe)}` : 'machine check: not yet');   // what is missing is the step's own line below (hunt2 polish 4)
      const lock = lockButton(chk);
      ctl = lock ? h('div', { class: 'row' }, lock, badge) : badge;
    } else if (ok && chk && chk.kind === 'auto') ctl = h('span', { class: 'badge ok' }, 'passed (machine check)');
    const who = rec.by && rec.by !== 'machine' ? rec.by : '';   // a machine check says so in its badge
    const msg = rec.message && who && !String(rec.message).includes(who) ? `${rec.message} · ${who}` : rec.message || (who ? `confirmed by ${who}` : '');
    const hint = simWhere(stp);
    return h('div', { class: 'stepline' }, mark, h('div', {}, h('div', {}, `${i + 1}. ${stp.text}`), chk ? h('div', { class: 'sm' }, chk.text) : null,
      hint ? h('div', { class: 'sm' }, hint) : null,
      msg ? h('div', { class: `sm ${rec.status === 'fail' ? 'bad' : ''}` }, msg) : null, chk && chk.lesson ? h('div', { class: 'sm muted' }, `Why: ${chk.lesson}`) : null), ctl);
  }
  const ro = t => (t.controllers || []).includes('haas');
  const named = b => { b.dataset.needsName = '1'; return b; };
  /** run in the simulator / run for real, with progress, auto-submit and retry */
  /** the camera steps lock their instrument here (hunt B5: the only Lock buttons were on a pane nobody opens) */
  function lockButton(chk) {
    const b = app.getState().bench || {};
    const cam = b.camera || {};
    const why = cam.running === false ? 'The camera is not running' : (b.suite || {}).running ? 'A test is running' : '';
    if (chk.id === 'dial_lock') return button((b.dial || {}).locked ? 'Lock dial again' : 'Lock dial', { icon: 'lock', tip: 'Find the dial in the camera picture', disabled: why, onClick: () => app.act('/api/dial/lock', {}, { what: 'lock the dial', okMsg: 'Dial locked' }).then(() => { st.obsSent = ''; pollObservations(); }) });
    if (chk.id === 'gauge_readable') return button((b.gauge || {}).locked ? 'Lock gauge again' : 'Lock gauge', { icon: 'lock', tip: 'Find the force gauge display in the camera picture', disabled: why, onClick: () => app.act('/api/gauge/lock', {}, { what: 'lock the gauge', okMsg: 'Gauge locked' }).then(() => { st.obsSent = ''; pollObservations(); }) });
    return null;
  }
  /** on the simulator, where its dials are (a person cannot see a simulated tip) */
  function simWhere(stp) {
    const sh = st.simHint;
    if (!sh || !/^(dial\.(approach|mount)|block\.)/.test(stp.illustration || '')) return '';
    const onX = /-x$/.test((st.session && st.session.test_id) || '');
    const d = onX ? sh.dial_x : sh.dial_y;
    if (!d) return '';
    const blk = /^scale-/.test((st.session && st.session.test_id) || '') && d.pin_block;
    const p = blk ? d.pin_block : d.pin;
    return `Simulator: the dial tip is at X ${d.tip[0]}, Y ${d.tip[1]}. Jog the pin to X ${p[0]}, Y ${p[1]}${blk ? ', just short of the block' : ''} (Z anywhere below the top).`;
  }
  function runPanel(s, t, real) {
    const run = st.run || s.run || null;
    const running = run && run.state === 'running';
    const failed = run && ['failed', 'error', 'cancelled'].includes(run.state);
    if (st.runMissing) {
      loadRuns();
      const pick = st.runs && st.runs.length ? h('div', {}, h('div', { class: 'note' }, 'Recent runs on this server: pick the one that recorded this test.'),
        h('table', { class: 'kvt' }, st.runs.slice(0, 8).map(rr => h('tr', {}, h('td', { class: 'mono' }, rr.dir || rr), h('td', {}, rr.at || ''), h('td', {}, button('Submit this run', { icon: 'send', onClick: () => act('session/submit', { result: { run_dir: rr.dir || rr }, source: 'studio' }, 'submit') }))))))
        : h('div', { class: 'note' }, st.runsMissing ? 'It does not list recent runs either: run the test from Control and come back when the server is updated.' : 'Looking for recent runs…');
      return h('div', { class: 'card warn runpanel' }, h('b', {}, 'This server cannot run Learn tests yet (POST …/session/run).'), real ? pick : null, real ? button('Go to Control', { icon: 'control', onClick: () => app.setTab('control') }) : null);
    }
    if (t.run === 'form') return formPanel(s, t, real);
    if (t.run === 'job') return jobPanel(s, t, real);
    if (t.run === 'probe') return h('div', { class: 'card warn runpanel' }, h('b', {}, 'This test needs a probe set up for this machine.'), h('div', { class: 'note' }, 'Set up the probe first; the test then runs from here.'));
    const rows = [];
    if (running) rows.push(taskBar({ progress: run.progress, stage: run.stage || run.msg, eta_s: run.eta_s, elapsed_s: run.elapsed_s }, { label: ro(t) ? 'Reading the Haas' : t.run === 'read' ? 'Reading the settings' : run.mode === 'real' ? 'Running on the machine' : 'Running in the simulator', onCancel: cancelRun }));
    if (running) { const pc = promptCard(); if (pc) rows.push(pc); }
    if (failed && run.state === 'cancelled') rows.push(h('div', { class: 'solved bad' }, h('b', {}, 'Run cancelled'), h('div', { class: 'note' }, t.moves && !ro(t) ? 'The machine was stopped as with STOP. Re-arm it in Control, then run again.' : 'Nothing was written to the profile.')));
    else if (failed) rows.push(h('div', { class: 'solved bad' }, h('b', {}, ro(t) ? 'Nothing learned yet' : `The ${run.mode === 'real' ? 'machine' : 'simulator'} run did not give a result`), h('div', { class: 'note' }, plainError(run.error || run.msg || run.state)), h('div', { class: 'note' }, 'Nothing was written to the profile. Fix what it says, then run again.')));
    const simRun = s.sim_run;
    if (run && run.state === 'done' && run.mode === 'sim' && s.phase !== 'review') {
      const an = simRun && simRun.analysis;
      const sp = simRun && simRun.start_mpos, mp = (app.getState().bench || {}).mpos;
      if (sp && mp && sp.some((v, i) => Math.abs(v - mp[i]) >= 0.05)) rows.push(h('div', { class: 'card warn' }, h('b', {}, 'Jog back to the setup spot'), h('div', { class: 'note' }, `The simulator run moved the machine. Before the run on the machine, jog back to where it started: X ${sp[0].toFixed(2)}, Y ${sp[1].toFixed(2)}, Z ${sp[2].toFixed(2)}.`)));
      rows.push(h('div', { class: an && !an.ok ? 'solved bad' : 'solved' }, an ? (an.ok ? `Simulator run done. Its recording gives: ${an.keys.map(prettyKey).join(', ')}. Nothing is written from a simulator run: run it on the machine for the real values.` : `Simulator run done, but its recording gave nothing to use: ${plainError(an.error)}.`) : 'Simulator run done. Nothing is written from a simulator run.'));
    }
    if (st.runErr && !running) rows.push(h('div', { class: 'note bad' }, plainError(st.runErr)));
    if (ro(t) && run && run.state === 'done' && s.phase !== 'review') rows.push(h('div', { class: 'solved' }, 'Read done. The values are below for you to check.'));
    if (ro(t)) {   // a Haas: a read, not a run. No simulator, no hold-to-run, no STOP note
      if (!real) return h('div', { class: 'runpanel' }, ...rows);
      return h('div', { class: 'runpanel' }, ...rows, h('div', { class: 'row' }, h('span', { class: 'note' }, 'Read by'), opName()),
        h('div', { class: 'row' }, named(button(failed ? 'Read again' : 'Read now', { icon: 'learn', kind: 'primary', disabled: running ? 'Reading' : operator ? '' : 'Type your name first', onClick: () => runTest('real') }))),
        h('div', { class: 'note' }, 'Nothing moves: OtterCNC only reads the control.'));
    }
    const read = t.run === 'read';
    const simB = read ? null : button(failed && run.mode === 'sim' ? 'Run in the simulator again' : 'Run in the simulator', { icon: 'simulate', kind: real ? '' : 'primary', disabled: running ? 'A run is in progress' : st.busy ? 'Working…' : t.sim_ok === false ? 'This test needs the real instrument: the plan check above is what can be checked without it' : '', onClick: () => runTest('sim'), tip: 'The simulated machine runs the test. Nothing from it is written to the profile.' });
    let realB = null;
    if (real && read) {
      realB = button(failed ? 'Read the settings again' : 'Read the controller\'s settings', { icon: 'import', kind: 'primary', disabled: running ? 'Reading…' : st.busy ? 'Working…' : '', onClick: () => runTest('real'), tip: 'OtterCNC asks the controller for its settings ($$). Nothing moves and nothing is written to the controller.' });
    } else if (real) {
      realB = holdToConfirm(failed && run.mode === 'real' ? 'Hold to run again on the machine' : 'Hold to run on the machine', () => runTest('real'), { kind: 'go', icon: 'play' });
      const why = running ? 'A run is in progress' : !operator ? 'Type your name first' : '';
      realB.disabled = !!why; if (why) realB.dataset.why = why;
      realB.dataset.needsName = running ? 'A run is in progress' : '1';
    }
    const gauge = t.run === 'gauge' ? lockButton({ id: 'gauge_readable' }) : null;
    return h('div', { class: 'runpanel' }, ...rows,
      real && !read ? h('div', { class: 'row' }, h('span', { class: 'note' }, 'Run by'), opName()) : null,
      h('div', { class: 'row' }, gauge, simB, realB),
      real && !read ? h('div', { class: 'note' }, `${t.moves ? `Moves the machine for about ${fmtDur((s.sim && s.sim.est_s) || t.minutes * 60)}${t.cuts_metal ? ', CUTS METAL' : ''}. ` : 'The axes do not move: follow each prompt as it comes. '}Space holds, Esc is STOP. Agents cannot start this: a person holds the button.`) : null);
  }
  /** what the running test asks the person, with Continue (or a number to send) (hunt B1) */
  function promptCard() {
    const p = (app.getState().bench || {}).prompt;
    if (!p) return null;
    const input = p.field ? h('input', { class: 'tin mono', type: 'text', inputmode: 'decimal', placeholder: p.field, autocomplete: 'off', spellcheck: 'false', 'aria-label': p.field }) : null;
    const e = h('div', { class: 'note bad' });
    async function send() {
      let value = null;
      if (input) { const x = input.value.trim().replace(',', '.').replace('−', '-'); if (x === '' || !Number.isFinite(Number(x))) { e.textContent = 'Type a number first'; return; } value = Number(x); }
      const r = await app.post('/api/prompt', { value });
      e.textContent = r.ok ? '' : plainError(r.error);
      if (r.ok) { app.kick(); setTimeout(pollPaint, 300); }
    }
    if (input) input.addEventListener('keydown', ev => { ev.stopPropagation(); if (ev.key === 'Enter') send(); });
    return h('div', { class: 'promptcard', role: 'alertdialog', 'aria-label': 'The test is waiting for you', 'data-prompt': String(p.since) },
      h('b', {}, 'Waiting for you'), h('div', {}, p.text), h('div', { class: 'row' }, input, p.unit ? h('span', { class: 'mono dim' }, p.unit) : null, button(p.field ? 'Send' : 'Continue', { kind: 'primary', icon: p.field ? 'check' : 'play', onClick: send })), e);
  }
  /** a test the person does at the machine: the readings it needs, typed or captured (hunt B3) */
  function formPanel(s, t, real) {
    if (!real) return h('div', { class: 'note' }, 'You do this test at the machine. After approval, this screen takes the readings.');
    const f = t.form || { fields: [] };
    const vals = st.formVals[s.id] || (st.formVals[s.id] = {});
    const mp = ((app.getState().bench || {}).mpos) || null;
    const rows = f.fields.map(fl => {
      if (fl.kind === 'choice') {
        if (vals[fl.key] == null) vals[fl.key] = fl.default;
        return h('div', { class: 'row' }, h('span', { class: 'note', style: { minWidth: '220px' } }, fl.label), ...fl.options.map(o => button(o.toUpperCase(), { kind: vals[fl.key] === o ? 'primary' : '', onClick: () => { vals[fl.key] = o; paintCentre(); } })));
      }
      if (fl.kind === 'list' || fl.kind === 'rows') {
        const ta = h('textarea', { class: 'tin mono', rows: fl.kind === 'rows' ? 8 : 2, placeholder: fl.kind === 'rows' ? fl.columns.join(', ') : 'numbers, separated by spaces', 'aria-label': fl.label, style: { width: '100%' } });
        ta.value = vals[fl.key] || '';
        ta.addEventListener('input', () => { vals[fl.key] = ta.value; });
        return h('div', {}, h('div', { class: 'note' }, `${fl.label}${fl.unit ? ` (${fl.unit})` : ''}${fl.kind === 'rows' ? `: one reading per row, ${fl.columns.join(', ')}` : ''}`), ta);
      }
      if (vals[fl.key] === undefined && fl.default != null) vals[fl.key] = fl.default;
      const sp = stepper({ value: vals[fl.key] ?? null, step: 0.01, unit: fl.unit || '', digits: 3, label: fl.label, allowEmpty: true, onChange: x => { vals[fl.key] = x; }, width: '130px' });
      const here = fl.kind === 'mpos' ? button('Use the current position', { icon: 'pin', disabled: mp ? '' : 'The machine position is not known: connect first', onClick: () => { vals[fl.key] = +mp['XYZ'.indexOf(fl.axis)].toFixed(3); paintCentre(); } }) : null;
      return h('div', { class: 'row' }, h('span', { class: 'note', style: { minWidth: '220px' } }, fl.label), sp, here);
    });
    const submit = button('Submit the readings', { icon: 'check', kind: 'primary', disabled: !operator ? 'Type your name first' : st.busy ? 'Working…' : '', onClick: () => act('session/submit', { form: vals, by: operator }, 'submit the readings') });
    submit.dataset.needsName = '1';
    return h('div', { class: 'runpanel' }, f.intro ? h('p', {}, f.intro) : null, h('div', { class: 'row' }, h('span', { class: 'note' }, 'Measured by'), opName()), ...rows,
      s.error ? h('div', { class: 'solved bad' }, h('b', {}, 'The readings did not give a result'), h('div', { class: 'note' }, plainError(s.error))) : null,
      h('div', { class: 'row' }, submit));
  }
  /** a cutting test (hunt B4): Studio writes the job, Control cuts it (air cut first, its own approval),
   * then the person enters what the cut shows */
  function jobPanel(s, t, real) {
    if (!real) return h('div', { class: 'note' }, 'The plan check wrote this test\'s job to a scratch folder and checked it. After approval, OtterCNC writes it to the jobs folder for Control to cut.');
    const run = st.run || null;
    const running = run && run.state === 'running';
    const jobsDone = s.jobs || [];
    const rows = [];
    if (st.runErr && !running) rows.push(h('div', { class: 'note bad' }, plainError(st.runErr)));
    if (!jobsDone.length) {
      rows.push(h('p', {}, 'OtterCNC writes this test\'s job. Nothing moves here: you load it in Control, air cut it, then cut it there.'),
        h('div', { class: 'row' }, button('Write the job', { icon: 'job', kind: 'primary', disabled: running ? 'Writing…' : st.busy ? 'Working…' : '', onClick: () => runTest('real') })));
      return h('div', { class: 'runpanel' }, ...rows);
    }
    const ctl = app.getState().bench || {};
    rows.push(h('b', {}, jobsDone.length > 1 ? `${jobsDone.length} jobs written` : 'The job is written'),
      h('div', { class: 'note' }, 'Load it in Control, run the air cut, then the cut. Control shows its own checks and asks you to hold to run.'),
      h('table', { class: 'kvt' }, jobsDone.map(j => h('tr', {}, h('td', { class: 'mono' }, j.name), h('td', { class: 'note' }, j.run || ''),
        h('td', {}, button('Load in Control', { icon: 'control', disabled: (ctl.job && ctl.job.running) ? 'Control is running a program' : '', onClick: async () => {
          const r = await app.act('/api/job/load', { id: j.id }, { what: 'load the test job', okMsg: `Loaded ${j.name}` });
          if (r && r.ok !== false) app.setTab('control');
        } }))))));
    return h('div', {}, h('div', { class: 'runpanel' }, ...rows), h('hr'), formPanel(s, t, real));
  }
  function paint() {
    if (app.getState().ws !== W) return;
    for (const fn of [paintList, paintCentre, paintInspector]) {
      try { fn(); } catch (err) { console.error('machines view', err); }   // one part failing never stops the rest
    }
    C.refresh();
  }
  /** a repaint from a poll: never while the person is typing in the centre (it would wipe the field) */
  function pollPaint() {
    const a = document.activeElement;
    if (a && (a.tagName === 'INPUT' || a.tagName === 'TEXTAREA') && $('center') && $('center').contains(a)) return;
    paintCentre();
  }
  let benchSig = '';
  function onBench(s) {
    if (s.ws !== W || st.view !== 'wizard' || !st.session) return;
    const b = s.bench || {};
    const sig = JSON.stringify([b.prompt && b.prompt.since, (b.dial || {}).locked, (b.gauge || {}).locked, (b.camera || {}).running, (b.suite || {}).running]);
    if (sig === benchSig) return;
    benchSig = sig;
    pollPaint();
  }

  return {
    id: W, name: 'Machines', icon: 'machine', browserTitle: 'Your machines', view: 'center',
    enter() { paint(); load(); },
    leave() { clearTimeout(obsTimer); obsTimer = 0; clearTimeout(runTimer); clearTimeout(apTimer); apTimer = 0; },
    refresh: () => { load(); },
    update(s, ch) { if (s.ws === W && ch.includes('settings')) paintList(); if (ch.includes('bench')) onBench(s); },
    startTest, state: st, showTools,
    select(id) { st.machine = id; st.view = 'programme'; planShown.delete(id); load(); },
    paletteItems: () => (st.catalog ? st.catalog.tests.map(t => ({ label: `Learn: ${t.title}`, sub: `${t.minutes} min · ${t.measures.length} values`, icon: 'learn', run: () => startTest(t.id) })) : []),
  };
}

/** a learn task as the wizard's run: a task that finished with ok:false is a failed run, with the server's reason */
function runFromTask(t) {
  const res = t.result || {};
  const bad = t.state === 'done' && res.ok === false;
  return { state: bad ? 'failed' : t.state, progress: t.progress, stage: t.stage || t.msg, eta_s: t.eta_s, elapsed_s: t.elapsed_s,
    error: bad ? ((res.run && res.run.error) || (res.session && res.session.error) || 'the run gave no result') : t.error,
    run_dir: res.run && res.run.run_dir };
}
/** how the test runs, for the approval card (hunt M6: from the catalogue's own run kind) */
function runWords(t) {
  return {
    read: 'OtterCNC reads the controller\'s settings: nothing moves and nothing is written to the controller',
    form: 'You do it at the machine, step by step; OtterCNC records the readings you enter',
    gauge: 'The machine pushes the pin into the force gauge, up to 50 N, inside the safety checks',
    job: 'OtterCNC writes the test job; you cut it from Control (air cut first, then the cut) and enter what the cut shows',
    observe: 'You move the machine at its own controls; OtterCNC only records',
    probe: 'Needs a probe set up for this machine',
  }[t.run] || (t.moves ? 'OtterCNC plans the moves; the machine runs them inside the safety checks' : 'The axes do not move: OtterCNC records while you follow each prompt');
}
/** where a value came from, in words: never a lab file path (hunt polish 1) */
function sourceWords(p) {
  if (p.confidence === 'default' || p.source === 'template') return 'typical for this kind of machine';
  const src = String(p.source || '');
  if (!src) return '-';
  if (/^learn:|sim-runs|\/runs\//.test(src)) return `a Learn test on this machine${p.date ? `, ${p.date}` : ''}`;
  if (/^controller \$\$/.test(src)) return `read from the controller${p.date ? `, ${p.date}` : ''}`;
  if (/readings entered by/.test(src)) return src.replace(/^readings/, 'Readings');
  if (/[\/\\]|\.json|\.md/.test(src)) return 'the stock profile for this machine (published figures and the maker\'s tests)';
  return src;
}
function fmtDur(sec) { return sec >= 90 ? `${Math.round(sec / 60)} min` : `${Math.round(sec)} s`; }


