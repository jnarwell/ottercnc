// Studio: the frame, the tabs (Control, Machines, then one tab per job), polling and the shared
// context every view gets. Every machine request goes to the existing server endpoints (the
// safety kernel decides); every STOP says which control sent it.
import { get, post, put, del, normTwin, normPositions, normDemos, probe, available, onMissing, NOT_HERE, discover } from './core/api.js';
import { lcncActive } from './ws/control_lcnc.js';
import { haasActive, modelInfo } from './ws/control_haas.js';
import { getState, set, subscribe, pushSample, sampleAt, clearSamples } from './core/store.js';
import { installStopNote } from './ui/stopnote.js';
import { hydrate } from './core/icons.js';
import { $ } from './core/dom.js';
import * as C from './core/commands.js';
import { createUndo } from './core/undo.js';
import { installTooltips, toast, modal } from './ui/overlay.js';
import { createToolbar } from './ui/toolbar.js';
import { createLayout } from './ui/layout.js';
import { createPlayer } from './ui/player.js';
import { createScene } from './viewport/scene.js';
import { machineModel } from './viewport/modelref.js';
import { createViewCube } from './viewport/viewcube.js';
import { profileOnly } from './ws/dro.js';
import { createShell } from './shell.js';
import { installKeys, motionPossible } from './keys.js';
import { installPalette } from './palette.js';
import { limitsFromModel } from '/twin/js/motion.js';
import { loadTools, loadMaterials, setJobDefaults } from './ws/doc.js';
import { controlWorkspace } from './ws/control.js';
import { machinesView } from './views/machines.js';
import { jobView } from './views/job.js';
import { openReport } from './views/report.js';
import { lockedView } from './views/locked.js';
import { openFirstRun, openAddMachine, openConfigure } from './views/firstrun.js';
import { openGetMore } from './views/getmore.js';
import { openAssistant } from './views/assistant.js';
import { openSettings } from './views/settings.js';
import { createTerminal } from './ws/terminal.js';
import { createSide } from './ui/side.js';
import { installAgentFollow } from './ui/agentfollow.js';
import { installSetup } from './ui/setup.js';
import { installPageWork } from './ui/page_work.js';
import * as T from './tabmodel.js';
import { plainError } from './core/humane.js';

const POLL_MS = 66, STATUS_MS = 250, FIXTURES_MS = 3000, APPROVALS_MS = 2000;
const FALLBACK_TRAVEL = { X: 865, Y: 456, Z: 95 };
const DEFAULT_SETTINGS = { version: 1, first_run_done: false, goals: [], machines: [], active_machine: null, equipment: [], tools: [],
  assistant: { enabled: false, require_token: true, token: null, follow: true }, recent_jobs: [], open_jobs: [] };

export async function start({ mock }) {
  hydrate();
  installTooltips();
  document.documentElement.dataset.theme = localStorage.getItem('studio.theme') || 'light';
  document.documentElement.dataset.platform = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent) ? 'mac' : 'other';
  await discover();
  if (!mock) await Promise.all([loadTools(), loadMaterials()]);
  const modelReply = await get('/api/machine/model');
  const model = modelReply.ok ? modelReply.data : null;
  const travel = model ? { X: model.axes.X.travel_mm, Y: model.axes.Y.travel_mm, Z: model.axes.Z.travel_mm } : FALLBACK_TRAVEL;
  const sr = await get('/api/studio/settings');
  const settings = sr.ok && sr.data ? sr.data : { ...DEFAULT_SETTINGS };
  const cr = await get('/api/studio/capabilities');
  // a tab whose job no longer exists on the server is dropped, not reopened to a 404; the others
  // are titled from the saved job itself, so the tab and the job say the same name
  const savedTitle = {};
  if (sr.ok && (settings.open_jobs || []).length) {
    const got = await Promise.all(settings.open_jobs.map(n => get(`/api/cam/docs/${n}`)));
    got.forEach((r, i) => { const t = r.ok && r.data && r.data.doc && r.data.doc.name; if (t) savedTitle[settings.open_jobs[i]] = t; });
    settings.open_jobs = settings.open_jobs.filter((n, i) => got[i].status !== 404);
  }
  set({ model, settings, settingsAvailable: sr.ok, caps: cr.ok ? cr.data : { sim: false, step_import: false }, doc: null,
    tabs: T.createModel({ jobs: (settings.open_jobs || []).map(name => ({ name, title: savedTitle[name] || ((settings.recent_jobs || []).find(r => r.name === name) || {}).title || name })), active: localStorage.getItem('studio.tab') || 'control', recent: settings.recent_jobs || [] }) });

  const scene = createScene({ host: $('scene'), overlay: $('overlay'), labels: $('labels') }, travel);
  const player = createPlayer();
  // units live in the settings (the page's own storage is new at every launch in a browser)
  let units = ['mm', 'in'].includes(settings.units) ? settings.units : localStorage.getItem('studio.units') || 'mm';
  try { localStorage.setItem('studio.units', units); } catch { /* the tolerance unit then starts in mm */ }

  const app = {
    mock, get, post, put, del, getState, set, scene, player, travel,
    limits: () => limitsFromModel(getState().model),
    // one place for every refusal: the banner over the twin, or a toast where there is no twin (B8);
    // the words a person reads, the raw text in the Console (B3)
    refuse(what, error) {
      const plain = plainError(error);
      if (plain !== String(error)) console.warn(`refused · ${what}: ${error}`);
      set({ refusal: { what, error: plain, at: Date.now() } });
    },
    async act(path, body = {}, { what, quiet = false, okMsg } = {}) {
      const r = await post(path, body);
      if (!r.ok) { if (!quiet) app.refuse(what || path.replace('/api/', ''), r.error); } else { if (okMsg) toast(okMsg, 'ok'); kick(); }
      return r;
    },
    stop: source => stop(source),
    setWs: id => setTab(id === 'learn' ? 'machines' : id),
    ws: () => getState().ws,
    units: () => units,
    unitScale: () => (units === 'in' ? 25.4 : 1),
    toggleUnits() {
      units = units === 'mm' ? 'in' : 'mm';
      localStorage.setItem('studio.units', units);
      set({ unitsTick: Date.now() });
      refreshAll();
      app.saveSettings({ units });
    },
    available, NOT_HERE,
    kick: () => kick(),
    refreshPositions, pollApprovals,
    motionPossible: () => motionPossible(getState()),
    dialogMode: () => 'docked',
    settings: () => getState().settings,
    hasMachine: () => (getState().settings.machines || []).length > 0,
    async saveSettings(patch) {
      if (mock || !getState().settingsAvailable) { set({ settings: { ...getState().settings, ...patch } }); return { ok: true, data: getState().settings }; }
      const r = await post('/api/studio/settings', patch);
      if (r.ok) set({ settings: r.data }); else toast(r.error, 'bad', { title: 'Settings' });
      return r;
    },
    async reloadSettings() {   // after the server changed them itself (a machine added by IP)
      const r = await get('/api/studio/settings');
      if (r.ok) set({ settings: r.data });
      return r;
    },
    openFirstRun: opts => openFirstRun(app, opts),
    openAddMachine: opts => openAddMachine(app, opts),
    openConfigure: (id, opts) => openConfigure(app, id, opts),
    openGetMore: opts => openGetMore(app, opts),
    openAssistant: () => openAssistant(app),
    openSettings: opts => openSettings(app, opts),
    // an app usage event for the tester dataset: the server queues it only once the person has
    // agreed to share; names only, never what is in a job
    track(name, detail) { if (!mock) post('/api/tester/event', detail ? { name, detail } : { name }).catch(() => {}); },
    tabAt: i => { const t = getState().tabs.tabs[i]; if (t) setTab(t.id); },
  };
  app.terminal = createTerminal(app);   // one terminal for the app: Claude, in the right column (ui/side.js)
  /** show Claude in the right column and put the cursor in it */
  app.openTerminal = () => { if (kindOf(getState().ws) === 'locked') setTab('machines'); app.side.show(); };
  app.undo = createUndo({ get: () => getState().doc, put: d => set({ doc: d }) });
  app.editDoc = (label, fn, opt) => app.undo.apply(label, fn, opt);
  app.dirty = () => views.job.dirty();
  app.layout = createLayout({ getWs: () => kindOf(getState().ws), defaults: { control: { dock: false }, machines: { dock: false, inspector: true }, job: { browser: false }, locked: { browser: false, inspector: false, dock: false } }, sizeDefaults: { job: { dock: 118 }, control: { inspector: 340 } }, forced: { control: { browser: false } },
    floatDock: () => kindOf(getState().ws) === 'control', onApply: () => { if (app.side) app.side.apply(); } });  // Control is one surface: the twin and one panel
  app.side = createSide(app, { getKind: () => kindOf(getState().ws) });
  app.toolbar = createToolbar();
  app.shell = createShell(app);

  // ---------------------------------------------------------------- views: one per tab kind
  const views = { control: controlWorkspace(app), machines: machinesView(app), job: jobView(app), locked: lockedView(app) };
  const kindOf = id => (T.isJob(id) ? 'job' : id === 'control' && !app.hasMachine() ? 'locked' : id === 'machines' ? 'machines' : id === 'control' ? 'control' : 'locked');
  app.workspace = id => views[kindOf(id)] || views.control;
  app.views = views;
  let entered = null;

  function setTab(id, { force = false } = {}) {
    const tabs = getState().tabs;
    if (!T.tab(tabs, id)) return;
    const kind = kindOf(id);
    if (!force && getState().ws === id && entered === `${kind}:${id}`) return;
    if (entered) { const [pk] = entered.split(':'); if (views[pk] && views[pk].leave) views[pk].leave(); }
    set({ ws: id, tabs: T.activate(tabs, id) });
    localStorage.setItem('studio.tab', id);
    entered = `${kind}:${id}`;
    app.track('tab', kind);
    app.layout.load();
    enterView(views[kind], id);
  }
  app.setTab = setTab;
  function enterView(w, id) {
    $('browserTitle').textContent = w.browserTitle || '';
    const vp = $('viewport');
    vp.classList.toggle('center-mode', w.view === 'center');
    vp.classList.toggle('split-mode', w.view === 'split');
    $('center').hidden = w.view === 'scene';
    $('readout').hidden = w.id !== 'control';
    $('legend').hidden = true;
    $('app').classList.toggle('no-dock', !w.dockTabs);
    $('browserBody').replaceChildren();
    $('inspector').replaceChildren();
    $('center').replaceChildren();
    player.clear();
    app.toolbar.render(w.tabs ? w.tabs.flatMap(t => t.groups) : []);
    w.enter(id);
    app.layout.setDockTabs(w.dockTabs ? w.dockTabs() : []);
    app.shell.paintTabs(getState());
    scene.invalidate();
  }
  function refreshAll() { const w = app.workspace(getState().ws); if (w && w.refresh) w.refresh(); C.refresh(); }
  app.refreshAll = refreshAll;
  /** settings changed what Control can be (a first machine added): re-enter the view */
  app.reenter = () => setTab(getState().ws, { force: true });

  // ---------------------------------------------------------------- tabs: new, open, close, reorder
  async function persistTabs() {
    const m = getState().tabs;
    const open_jobs = T.jobs(m).map(t => t.name);
    // open tabs' titles ride along in recent_jobs (the File menu hides the open ones) so they
    // come back with the right names
    const open = T.jobs(m).map(t => ({ name: t.name, title: t.title }));
    const recent_jobs = [...open, ...m.recent.map(r => ({ name: r.name, title: r.title })).filter(r => !open_jobs.includes(r.name))].slice(0, 24);
    const s = getState().settings;
    if (JSON.stringify(s.open_jobs) === JSON.stringify(open_jobs) && JSON.stringify(s.recent_jobs) === JSON.stringify(recent_jobs)) return;
    await app.saveSettings({ open_jobs, recent_jobs });
  }
  // past MAX_OPEN the settings would refuse the tab list ("open_jobs: ..."), so the tab is refused here
  const tooMany = () => toast(`${T.MAX_OPEN} job tabs are open. Close one to open another (closed jobs stay in File > Recent).`, 'bad', { title: 'Job tabs' });
  async function newJob(title = null) {
    // a fresh job tab nobody has touched is reused rather than stacked next to another one
    if (!title) {
      const fresh = T.jobs(getState().tabs).find(t => !t.dirty && views.job.untouched && views.job.untouched(t.name));
      if (fresh) { setTab(fresh.id); return; }
    }
    // every new job has its own name: Job 1, Job 2 ... (B12), never a row of "New job" tabs
    if (!title) title = T.nextTitle([...T.jobs(getState().tabs).map(t => t.title), ...(getState().settings.recent_jobs || []).map(r => r.title)]);
    if (T.full(getState().tabs, '')) { tooMany(); return; }
    const used = (getState().settings.recent_jobs || []).map(r => r.name);
    let name, ok = null;
    for (let i = 0; ok === null && i < 50; i++) {   // null: that name is a job already on disk
      name = T.freeName(getState().tabs, `job-${T.localMonthDay()}`, used);
      ok = await views.job.create(name, title);
      used.push(name);
    }
    if (!ok) return;
    set({ tabs: T.openJob(getState().tabs, { name, title }) });
    app.track('job_new');
    setTab(T.jobId(name));
    persistTabs();
  }
  function openJob(name, title) {
    if (T.full(getState().tabs, name)) { tooMany(); return; }
    set({ tabs: T.openJob(getState().tabs, { name, title: title || name }) });
    setTab(T.jobId(name));
    persistTabs();
  }
  async function closeTab(id) {
    const t = T.tab(getState().tabs, id);
    if (!t || t.kind !== 'job') return;
    if (t.dirty || (getState().ws === id && views.job.dirty())) {
      const r = await modal({ title: `Save changes to "${t.title}"?`, body: 'Closing the tab without saving loses the changes since the last save.', ok: 'Save', alt: "Don't save", cancel: 'Cancel', icon: 'save' });
      if (r === false) return;
      if (r === true && !(await views.job.save(t.name))) return;
      if (r === 'alt') views.job.discard(t.name);
    }
    views.job.forget(t.name);
    const wasActive = getState().ws === id;
    set({ tabs: T.closeTab(getState().tabs, id) });
    if (wasActive) setTab(getState().tabs.active, { force: true }); else app.shell.paintTabs(getState());
    persistTabs();
  }
  app.newJob = newJob;
  app.openJob = openJob;
  // a file dropped anywhere on the window is an import: into the open job while it is empty, else its own job
  const files = e => !!(e.dataTransfer && [...(e.dataTransfer.types || [])].includes('Files'));
  window.addEventListener('dragover', e => { if (files(e)) { e.preventDefault(); e.dataTransfer.dropEffect = app.setup && app.setup.current() ? 'none' : 'copy'; } });
  window.addEventListener('drop', e => {
    if (!files(e)) return;
    e.preventDefault();
    if (app.setup && app.setup.current()) return;   // a setup sheet is open
    if (e.dataTransfer.files.length) views.job.importFiles([...e.dataTransfer.files]);
  });
  app.closeTab = closeTab;
  app.moveTab = (id, to) => { set({ tabs: T.moveTab(getState().tabs, id, to) }); app.shell.paintTabs(getState()); persistTabs(); };
  app.markDirty = (name, dirty) => {
    const id = T.jobId(name);
    const t = T.tab(getState().tabs, id);
    if (t && (t.dirty !== dirty)) { set({ tabs: T.patchTab(getState().tabs, id, { dirty }) }); app.shell.paintTabs(getState()); }
  };
  app.retitle = (name, title) => { set({ tabs: T.patchTab(getState().tabs, T.jobId(name), { title }) }); app.shell.paintTabs(getState()); persistTabs(); };

  // ---------------------------------------------------------------- global commands
  const activeJob = () => (T.isJob(getState().ws) ? T.tab(getState().tabs, getState().ws) : null);
  C.register(
    { id: 'studio.edit.undo', label: 'Undo', icon: 'undo', key: 'Ctrl+Z', enabled: () => (!activeJob() ? 'Undo works on a job (machine motion is never undoable)' : app.undo.canUndo() ? '' : 'Nothing to undo'), run: () => { const l = app.undo.undo(); if (l) { toast(`Undid: ${l}`, 'info'); refreshAll(); } } },
    { id: 'studio.edit.redo', label: 'Redo', icon: 'redo', key: document.documentElement.dataset.platform === 'mac' ? 'Ctrl+Shift+Z' : 'Ctrl+Y', enabled: () => (!activeJob() ? 'Redo works on a job' : app.undo.canRedo() ? '' : 'Nothing to redo'), run: () => { const l = app.undo.redo(); if (l) { toast(`Redid: ${l}`, 'info'); refreshAll(); } } },
    { id: 'studio.file.new', label: 'New job', icon: 'new', key: 'Ctrl+N', tip: 'A new job tab (also the + at the end of the tabs)', run: () => newJob() },
    { id: 'studio.file.close', label: 'Close tab', icon: 'close', key: 'Ctrl+W', enabled: () => (activeJob() ? '' : 'Control and Machines are always open'), run: () => closeTab(getState().ws) },
    { id: 'studio.file.save', label: 'Save job', icon: 'save', key: 'Ctrl+S', enabled: () => (activeJob() ? '' : 'Open a job to save it'), run: async () => { if (await views.job.save(activeJob().name)) toast('Saved', 'ok'); } },
    { id: 'studio.file.open', label: 'Open job…', icon: 'folder', key: 'Ctrl+O', run: () => views.job.openDialog() },
    { id: 'studio.tab.control', label: 'Go to Control', icon: 'control', run: () => setTab('control') },
    { id: 'studio.tab.machines', label: 'Go to Machines', icon: 'machine', run: () => setTab('machines') },
    { id: 'studio.view.browser', label: 'Toggle left panel', icon: 'layers', key: 'Ctrl+Shift+B', run: () => app.layout.toggle('browser') },
    { id: 'studio.view.inspector', label: 'Toggle right panel', icon: 'layers', key: 'Ctrl+Shift+I', run: () => app.layout.toggle('inspector') },
    { id: 'studio.view.dock', label: 'Toggle bottom panel', icon: 'layers', key: 'Ctrl+J', enabled: () => (app.workspace(getState().ws).dockTabs ? '' : 'This tab has no bottom panel'), run: () => app.layout.toggle('dock') },
    { id: 'studio.view.fit', label: 'Fit view', icon: 'fit', key: 'F', run: () => scene.applyPose(['free', 'follow'].includes(scene.pose) ? 'iso' : scene.pose) },
    { id: 'studio.view.home', label: 'Home view (iso)', icon: 'home', key: 'Home', run: () => scene.applyPose('iso') },
    ...[['top', '1'], ['front', '2'], ['right', '3'], ['back', '4'], ['left', '5'], ['bottom', '6'], ['iso', '0']].map(([v, k]) => ({ id: `studio.view.${v}`, label: `View ${v}`, icon: 'cube', key: k, run: () => scene.applyPose(v) })),
    // units and theme are Settings' (these two are its controls' commands, so the palette finds them)
    { id: 'studio.view.theme', label: 'Switch light / dark theme', icon: 'sun', run: () => { const t = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark'; document.documentElement.dataset.theme = t; localStorage.setItem('studio.theme', t); refreshAll(); } },
    { id: 'studio.view.units', label: 'Switch units mm / in', icon: 'ruler', run: () => app.toggleUnits() },
    { id: 'studio.machine.stop', label: 'STOP (feed hold + reset)', icon: 'stop', key: 'Esc', tip: 'Esc is STOP while anything can move or a run is active', run: () => stop('Studio command') },
    { id: 'studio.help.firstrun', label: 'First-time setup…', icon: 'wizard', run: () => openFirstRun(app) },
    { id: 'studio.view.settings', label: 'Settings…', icon: 'gear', key: 'Ctrl+,', tip: 'Units, theme, assistant, setup answers, data sharing', run: () => openSettings(app) },
    { id: 'studio.view.terminal', label: 'Claude', icon: 'agent', key: 'Ctrl+`', tip: 'Your own Claude Code, connected to OtterCNC', run: () => app.openTerminal() },
    { id: 'studio.help.report', label: 'Report a problem…', icon: 'warning', tip: 'What happened, as text you read before you send it', run: () => openReport(app) },
    { id: 'studio.help.assistant', label: 'AI assistant…', icon: 'agent', tip: 'Off / On, and how to connect your own assistant (MCP)', run: () => openAssistant(app) },
  );

  // ---------------------------------------------------------------- STOP
  async function stop(source) {
    $('stop').classList.add('pressed');
    setTimeout(() => $('stop').classList.remove('pressed'), 400);
    views.control.jogStop();
    player.pause();
    // STOP acts on the machine this server is connected to, whatever machine the settings have
    // selected: a Haas or LinuxCNC picked in the machine list while the router is connected is
    // never named in STOP's answer (the router is what can move here)
    const local = !!(getState().twin || {}).connected;
    const lc = lcncActive(getState());
    if (lc) {   // the selected machine is LinuxCNC: STOP goes to it too (abort), if its level allows
      const lv = ((getState().lcnc || {}).connection || {}).level || 'watch';
      if (lv === 'watch') { if (!local) toast(`${lc.name} is at Watch: Studio cannot stop it. Use the machine's E-stop.`, 'bad', { title: 'STOP', sticky: true }); }
      else post(`/api/linuxcnc/${lc.id}/stop`, {}).then(x => toast(x.ok ? `${lc.name}: abort sent to LinuxCNC` : `${lc.name}: ${x.error}`, 'bad', { title: 'STOP' }));
    }
    const hm = haasActive(getState());
    if (hm && !local) {   // only a Haas in view, nothing connected here: OtterCNC only reads it, so say so
      toast(`OtterCNC cannot stop ${hm.name}: it only reads the control. Press Feed Hold or E-stop on the Haas.`, 'bad', { title: 'STOP', sticky: true });
      // anything this server could still be moving gets STOP too (never weaken that path)
      if (!motionPossible(getState())) { kick(); return; }
      const r2 = await post('/api/stop', { source });
      if (!r2.ok) app.refuse('STOP', r2.error);
      kick();
      return;
    }
    const r = await post('/api/stop', { source });
    // another machine selected in view (a Haas, LinuxCNC): say which machine the STOP went to
    const here = (hm || lc) && ((app.settings() || {}).machines || []).find(m => (m.connection || {}).kind === 'this-server');
    if (!r.ok) app.refuse('STOP', r.error);
    else toast(`Stopped${here ? ` ${here.name}` : ''}. Re-arm when the machine is still.`, 'bad', { title: 'STOP' });
    kick();
  }
  $('stop').addEventListener('click', () => stop('STOP button in Studio title bar'));
  $('appMenu').addEventListener('click', e => app.appMenu(e.currentTarget));

  // a command that cannot run says why, loudly (C6): keys and the palette reach here
  C.onRun(ev => { if (!ev.refused) return; const c = C.command(ev.id); app.refuse(c ? c.label : 'that command', ev.refused); });
  installKeys(app, []);
  installPalette(app);

  // ---------------------------------------------------------------- viewport furniture
  createViewCube($('viewcube'), scene);
  // what the 3D view shows: chosen in Settings, kept in this browser (no toolbar over the view)
  try { scene.setLayers(JSON.parse(localStorage.getItem('studio.layers') || '{}')); } catch { /* the defaults */ }
  scene.setDrawing(() => { const w = app.workspace(getState().ws); return w.drawing ? w.drawing() : {}; });
  scene.onFrame((now, dt) => {
    player.frame(dt);
    const w = app.workspace(getState().ws);
    // a page playing a path moves the drawn machine (Plan's Watch); otherwise it stands where it really is
    const p = (w.pose && w.pose()) || sampleAt(now);
    if (p) scene.setLive(p);
    if (w.frame) w.frame(now, dt);
    if (player.track) scene.invalidate();
  });
  scene.applyPose('iso', true);

  // ---------------------------------------------------------------- polling
  let kickNow = null, prevLive = null;
  app.speed = null;
  function kick() { if (kickNow) kickNow(); }
  async function pollTwin() {
    for (;;) {
      const r = await get('/api/twin/state');
      if (r.ok && r.data) {
        const tw = normTwin(r.data);
        // a Haas's position comes from the Haas (pollHaas); a machine with no link has none to show
        if (tw.mpos && !haasActive(getState()) && !profileOnly(getState())) {
          const t = performance.now();
          if (prevLive) {
            const d = Math.hypot(...tw.mpos.map((v, i) => v - prevLive.p[i]));
            const ds = (t - prevLive.t) / 1000;
            if (ds > 0.02) app.speed = (app.speed == null ? 0 : app.speed * 0.5) + ((d / ds) * 60) * 0.5;
          }
          prevLive = { p: tw.mpos, t };
          // drawn where the simulated carriage really is (it stops at the frame when MPos runs past
          // it); a real machine sends no sim_physical and is drawn at MPos. Only the drawing uses it.
          pushSample(tw.sim_physical || tw.mpos);
        }
        set({ twin: tw, link: 'ok' });
      } else set({ link: r.status === 0 ? 'down' : getState().link });
      await new Promise(res => { kickNow = res; setTimeout(res, r.ok ? POLL_MS : 1000); });
    }
  }
  // a Haas: its live position (MTConnect / MDC, through the server's watch) moves the model
  async function pollHaas() {
    for (;;) {
      const hm = haasActive(getState());
      if (hm) {
        if (getState().haasLinkId !== hm.id) set({ haasLinkId: hm.id, haasLink: 'connecting', haasControl: null, haasTool: null });
        const r = await get(`/api/haas/${hm.id}/status`);
        const snap = r.ok && r.data && !r.data.error ? r.data.snapshot : null;
        // the header chip shows the Haas, not the twin's Grbl link; before the first reading it is
        // connecting, not "not answering" (the server's watch takes a moment to start)
        const waiting = r.ok && r.data && !r.data.error && !snap && getState().haasLink === 'connecting';
        const haasLink = snap ? (snap.state || 'Idle') : waiting ? 'connecting' : 'down';
        if (getState().haasLink !== haasLink) set({ haasLink });
        const p = r.ok && r.data && r.data.snapshot && r.data.snapshot.machine_mm;
        if (p && p.every(v => Number.isFinite(v))) { pushSample(p); set({ haasPos: p }); }
        if (snap && getState().haasTool !== (snap.tool || null)) set({ haasTool: snap.tool || null });
        const c = getState().haasControl;   // what the control reported (offsets, tool table), re-read after "Read the control again"
        if (!c || c.id !== hm.id || (r.ok && r.data.learned_at && r.data.learned_at !== c.learned_at)) {
          const cr = await get(`/api/haas/${hm.id}/control`);
          if (cr.ok) set({ haasControl: { id: hm.id, learned_at: r.ok ? r.data.learned_at : null, ...cr.data } });
        }
      }
      await new Promise(res => setTimeout(res, hm ? 500 : 2000));
    }
  }
  // the 3D machine is the active machine's kind: router -> gantry, mill -> VMC (lathe: none yet)
  let modelFor = null, modelAsk = 0;
  async function syncMachineModel() {
    const s = getState().settings || {};
    const m = (s.machines || []).find(x => x.id === s.active_machine);
    const key = m ? `${m.id}:${m.connection && m.connection.kind}:${(m.connection && m.connection.sim) || ''}` : '';
    if (key === modelFor) return;
    modelFor = key;
    const ask = ++modelAsk;
    clearSamples();
    // the machine's own 3D model when it has one (viewport/modelref.js), else the generic router / VMC
    const mm = await machineModel(m, get, { haasInfo: modelInfo });
    // switched again while the server answered: the machine asked for last is drawn, not the slowest
    // answer (build 38: the Nomad stayed on screen after switching back to the Shapeoko)
    if (ask !== modelAsk) return;
    await scene.setMachine(mm.kind, mm.travel || travel, mm.info);
  }
  app.syncMachineModel = () => { modelFor = null; return syncMachineModel(); };
  async function pollStatus() {
    for (;;) {
      const r = await get('/api/status');
      if (r.ok && r.data) set({ bench: r.data, jobStatus: r.data.job || null });
      await new Promise(res => setTimeout(res, r.ok ? STATUS_MS : 1500));
    }
  }
  async function pollFixtures() {
    for (;;) {
      const r = await get('/api/fixtures');
      if (r.ok && r.data) set({ fixtures: r.data });
      await new Promise(res => setTimeout(res, r.ok ? FIXTURES_MS : 6000));
    }
  }
  async function pollApprovals() {
    if (available('approvals') === false) { if (!getState().approvals) set({ approvals: { available: false, items: [] } }); return; }
    const r = await probe('approvals', '/api/approvals');
    if (r.ok) set({ approvals: { available: true, items: (r.data && r.data.approvals) || [] } });
    else if (r.status === 404) set({ approvals: { available: false, items: [] } });
  }
  async function refreshPositions() {
    const r = await get('/api/positions');
    if (r.ok) set({ positions: normPositions(r.data) });
  }
  onMissing(f => { if (f === 'approvals') set({ approvals: { available: false, items: [] } }); refreshAll(); });

  // ---------------------------------------------------------------- reacting to state
  let shownConnected = false;   // the machine list's live / not connected badge follows the link
  subscribe((s, ch) => {
    if (ch.includes('refusal')) app.shell.showRefusal(s.refusal);
    if (ch.includes('twin') || ch.includes('link') || ch.includes('bench') || ch.includes('frame')) {
      app.shell.paintChip(s);
      app.shell.paintStatus(s);
      scene.setBox(s.twin && s.twin.box);
    }
    if (ch.includes('settings')) { app.shell.paintMachines(s); app.shell.paintChip(s); syncMachineModel(); setJobDefaults(s.settings); }
    else if (ch.includes('twin') && !!(s.twin && s.twin.connected) !== shownConnected) { shownConnected = !!(s.twin && s.twin.connected); app.shell.paintMachines(s); }
    if (ch.includes('approvals')) app.shell.paintApprovals(s);
    for (const w of Object.values(views)) if (w.update) w.update(s, ch);
    if (ch.some(k => ['twin', 'doc', 'jobStatus', 'plan', 'selection', 'solve', 'ws', 'settings'].includes(k))) C.refresh();
  });
  app.undo.onChange(() => C.refresh());
  installStopNote(app, { getState, subscribe });   // "What happened?" after a stop in a test or away from Cut

  setJobDefaults(getState().settings);
  app.shell.paintMachines(getState());
  setTab(getState().tabs.active);
  pollTwin().catch(e => console.error('twin poll stopped', e));
  pollStatus().catch(e => console.error('status poll stopped', e));
  pollHaas().catch(e => console.error('haas poll stopped', e));
  syncMachineModel();
  pollFixtures().catch(e => console.error('fixtures poll stopped', e));
  pollApprovals();
  setInterval(pollApprovals, APPROVALS_MS);
  // an assistant that connects or plans on the simulator adds its machine on the server: until there is one, ask.
  // Control is entered again only when this finds it: never under a held jog button.
  if (!mock) {
    const noMachine = setInterval(async () => {
      if (app.hasMachine()) { clearInterval(noMachine); return; }
      await app.reloadSettings();
      if (app.hasMachine() && getState().tabs.active === 'control') app.reenter();
    }, 2000);
  }
  refreshPositions();
  get('/api/demos').then(r => { if (r.ok) set({ demos: normDemos(r.data) }); });
  app.track('app_open');
  installAgentFollow(app);   // the corner tag: what the assistant is doing; Follow takes the page there
  installSetup(app);   // app.setup: the open setup page, readable and drivable by an agent
  installPageWork(app);   // an assistant's SVG, DXF or STL import, read by the Part step's own readers
  // ?setupdemo=1 (development): every page type of the setup assistant, on the Simulator
  const setupDemo = new URLSearchParams(location.search).get('setupdemo');
  if (setupDemo) import('./flows/demo.js').then(m => m.openSetupDemo(app, setupDemo));
  else if (!getState().settings.first_run_done && !mock && getState().settingsAvailable) openFirstRun(app);
  window.__studio = { getState, set, scene, player, app, C, views };
}
