// Control workspace (UX-SPEC §2.5): the live machine. Viewport = the twin following the machine;
// one panel: the machine line (state + the one thing to do: Connect, Home, Re-arm), Jog, the move
// being planned, Work zero, the G-code file, Keep-out; dock = Preview, Console, Camera. Saved
// positions and the trace-a-shape demos are reached from the command palette (and positions from
// their pins in the view). Every request goes to the existing server endpoints; the safety kernel
// there decides.
import { h, icon, $, fmt } from '../core/dom.js';
import * as C from '../core/commands.js';
import { section, button, stepper, segmented, field } from '../ui/components.js';
import { droView, droSource } from './dro.js';
import { menu, toast, modal } from '../ui/overlay.js';
import { machineState } from '/twin/js/shell.js';
import { createJog } from './control_jog.js';
import { createRun } from './control_run.js';
import { createPanes } from './control_panes.js';
import { createTools } from './control_tools.js';
import { createLcnc } from './control_lcnc.js';
import { createHaas, isHaas } from './control_haas.js';
import { createZones } from './control_zones.js';
import { fmtLen, lenText } from './units.js';

export function controlWorkspace(app) {
  const { getState, set } = app;
  const run = createRun(app);
  const tools = createTools(app, run, () => refresh());
  const zones = createZones(app);
  // Learn tests run only from Machines: Control has no Tests pane (STUDIO-FLOW)
  const panes = createPanes(app, tools);
  const lcnc = createLcnc(app);
  const haas = createHaas(app);
  const jog = createJog(app, { onGoto: g => run.requestPlan({ path: '/api/move/plan', body: { target: g.target, frame: g.frame }, title: g.title, source: 'goto' }) });
  let paper = Number(localStorage.getItem('studio.paper')) || 0.1;
  let selectedPos = null;
  set({ jog: ['continuous', 'step', 'goto'].includes(localStorage.getItem('studio.jog.mode')) ? localStorage.getItem('studio.jog.mode') : 'continuous' });

  // ---------------------------------------------------------------- gates (why a command can't run)
  const tw = () => getState().twin || {};
  const linkWhy = () => (getState().link !== 'ok' ? 'Server not answering' : '');
  // the active machine has no link yet (added from a preset or a file): Connect opens its connect page
  const unlinked = () => { const st = getState().settings || {}; const m = (st.machines || []).find(x => x.id === st.active_machine); return m && m.connection && m.connection.kind === 'profile-only' ? m : null; };
  // a Haas is only read, connected or not: jog, zeros and programs are run at its own control
  const readOnly = () => isHaas(app, (getState().settings || {}).active_machine);
  const connWhy = () => linkWhy() || (unlinked() ? 'Not connected yet: press Connect' : !tw().connected ? 'Not connected' : '');
  async function connect() {
    const m = unlinked();
    if (m) { app.openAddMachine({ machine: m.id }); return; }
    if (tw().connected) { app.act('/api/disconnect', {}, { what: 'disconnect' }); return; }
    const r = await app.act('/api/connect', {}, { what: 'connect', quiet: true });
    // the board was connected already (the page had not caught up): that is the state asked for
    if (!r.ok && /already connected/i.test(r.error || '')) { app.kick(); return; }
    if (!r.ok) app.refuse('connect', r.error);
  }
  const idleWhy = () => connWhy() || (tw().tripped ? 'Stopped: Re-arm first' : '') || (tw().state === 'Alarm' ? `Alarm${tw().alarm && !/^alarm state$/i.test(tw().alarm) ? ` (${tw().alarm})` : ''}: home it, or unlock it first` : '') || (tw().busy || (tw().motion && tw().motion.kind !== 'jog') ? 'Machine is busy' : '');
  const homedWhy = () => idleWhy() || (!tw().homed ? 'Needs homing first' : '');
  const jobRunning = () => !!(getState().jobStatus && getState().jobStatus.running);

  async function home() {
    if (await run.confirmHome()) app.act('/api/home', {}, { what: 'home', okMsg: 'Homing' });
  }
  /** Z zero on a sheet of paper or a shim: asks its thickness (kept), then work Z = here minus it */
  async function zeroBelowAsk() {
    const st = stepper({ value: paper, step: app.units() === 'in' ? 0.0254 : 0.01, min: 0, max: 5, unit: app.units(), unitScale: app.unitScale(), digits: app.units() === 'in' ? 4 : 3, label: 'Paper or shim thickness', width: '140px', onChange: v => { paper = v; } });
    const ok = await modal({ title: 'Zero Z on paper', icon: 'zeroz', ok: 'Zero Z', body: h('div', {}, h('p', {}, 'Work Z becomes the tool tip minus the thickness of the paper or shim under it.'), field('Thickness', st)) });
    if (!ok) return;
    localStorage.setItem('studio.paper', String(paper));
    zeroBelow();
  }
  function zeroBelow() {
    const m = tw().mpos;
    if (!m) { app.refuse('work zero Z below', 'not connected'); return; }
    const mpos = [m[0], m[1], Math.round((m[2] - paper) * 1000) / 1000];
    const u = app.units(), pw = lenText(paper, u, 3);
    app.act('/api/workzero/set', { axes: 'z', mpos }, { what: `work zero Z ${pw} below`, okMsg: `Work Z = ${pw} below here` });
  }
  /** a named position at the tool, asked for in a dialog (palette: Save position here…) */
  async function savePosition() {
    const inp = h('input', { class: 'tin', type: 'text', maxlength: '40', placeholder: 'Name', 'aria-label': 'Position name' });
    setTimeout(() => inp.focus(), 30);
    const ok = await modal({ title: 'Save this position', icon: 'pin', ok: 'Save', body: h('div', {}, h('p', {}, 'Its pin appears in the view: click it to go back there.'), inp) });
    const n = inp.value.trim();
    if (!ok) return;
    if (!n) { app.refuse('save position', 'give it a name'); return; }
    const r = await app.act('/api/positions/save', { name: n }, { what: 'save position', okMsg: `Saved "${n}"` });
    if (r.ok) app.refreshPositions();
  }
  function gotoPos(p) {
    run.requestPlan({ path: '/api/move/plan', body: { target: { x: p.mpos[0], y: p.mpos[1], z: p.mpos[2] }, frame: 'machine' }, title: `Go to ${p.name}`, source: 'goto' });
  }
  function demo(d) { if (d) { tools.openDemo(d); } }

  const W = 'control';
  C.register(
    { id: 'studio.control.connect', ws: W, palette: true, words: 'connect disconnect port controller', label: 'Connect', icon: 'plug', tip: 'Connect to the machine, or disconnect from it', now: () => (tw().connected && !unlinked() ? { label: 'Disconnect', icon: 'plug' } : { label: 'Connect', icon: 'plug' }), enabled: () => (unlinked() ? '' : linkWhy() || (tw().connected && motionNow() ? 'The machine is moving: Hold or STOP first' : tw().connected && tw().busy ? 'Busy' : '')), run: connect },
    { id: 'studio.control.home', ws: W, palette: true, words: 'home homing machine', label: 'Home', icon: 'home', tip: 'Z up, then X and Y to their home switches', enabled: () => connWhy() || (tw().tripped ? 'Stopped: Re-arm first' : '') || (tw().busy ? 'Busy' : ''), run: home },
    { id: 'studio.control.unlock', ws: W, palette: true, words: 'unlock alarm clear $X', label: 'Unlock', icon: 'unlock', tip: '$X: clear the alarm to jog near here (not homed)', enabled: () => connWhy() || (tw().state !== 'Alarm' ? 'No alarm' : '') || (tw().tripped ? 'Stopped: Re-arm first' : ''), run: () => app.act('/api/unlock', {}, { what: 'unlock' }) },
    { id: 'studio.control.rearm', ws: W, palette: true, words: 'rearm re-arm after stop', label: 'Re-arm', icon: 'rearm', tip: 'After a STOP: checks the machine is still and watches it again. A clean stop keeps homing and work zero; otherwise home again', enabled: () => connWhy() || (!tw().tripped ? 'Nothing to re-arm' : ''), run: () => app.act('/api/rearm', {}, { what: 're-arm', okMsg: 'Re-armed' }) },
    { id: 'studio.control.zeroxy', ws: W, palette: true, words: 'zero work origin set xy', label: 'Zero XY here', short: 'Zero XY', icon: 'zero', enabled: () => idleWhy(), run: () => app.act('/api/workzero/set', { axes: 'xy' }, { what: 'work zero XY', okMsg: 'Work zero XY set here' }) },
    { id: 'studio.control.zeroz', ws: W, palette: true, words: 'zero work origin set z height', label: 'Zero Z here', short: 'Zero Z', icon: 'zeroz', enabled: () => idleWhy(), run: () => app.act('/api/workzero/set', { axes: 'z' }, { what: 'work zero Z', okMsg: 'Work zero Z set here' }) },
    { id: 'studio.control.zerobelow', ws: W, palette: true, words: 'zero z paper shim below', label: 'Zero Z on paper or a shim…', short: 'Z on paper', icon: 'zeroz', tip: 'Work Z = the tool tip minus the thickness of the paper or shim under it', enabled: () => homedWhy(), run: zeroBelowAsk },
    { id: 'studio.control.restorezero', ws: W, palette: true, words: 'restore work zero', label: 'Restore last work zero', short: 'Restore', icon: 'history', tip: 'After a STOP/Abort reset and a re-home. Z only holds if the same tool is still in.', enabled: () => homedWhy() || (jobRunning() ? 'Something is running' : ''), run: () => app.act('/api/workzero/restore', { axes: 'xyz' }, { what: 'restore work zero', okMsg: 'Last work zero restored' }) },
    { id: 'studio.control.savepos', ws: W, palette: true, words: 'save position name pin', label: 'Save position here…', short: 'Save', icon: 'pin', enabled: () => homedWhy(), run: () => savePosition() },
    { id: 'studio.control.goto', ws: W, palette: true, words: 'go to move position coordinates', label: 'Go to…', icon: 'goto', tip: 'Jog ▸ Go to: coordinates, preview, run', enabled: () => connWhy(), run: () => { if (getState().ws !== W) app.setTab(W); set({ jog: 'goto' }); refresh(); } },
    { id: 'studio.control.gcode', ws: W, palette: true, words: 'open run gcode nc file program', label: 'Run a G-code file…', short: 'G-code file', icon: 'nc', enabled: () => (readOnly() ? 'Load programs at the Haas control' : jobRunning() ? 'A job is running' : ''), run: () => openGcode() },
    { id: 'studio.control.resume', ws: W, label: 'Resume the G-code file at line…', short: 'Resume at', icon: 'play', tip: 'Run the loaded G-code file from a chosen line or operation: retract, XY, router prompt, plunge', enabled: () => linkWhy() || (!oneOff() ? 'Run a G-code file first (a job resumes from its own Cut step)' : (getState().jobStatus || {}).running ? 'A job is running' : ''), run: () => tools.openResume() },
    { id: 'studio.control.follow', ws: W, label: 'Follow machine', short: 'Follow', icon: 'follow', pressed: () => app.scene.pose === 'follow', run: () => app.scene.applyPose(app.scene.pose === 'follow' ? 'iso' : 'follow') },
    // machine verbs in the command palette from any tab (A15): one step per run, in Control
    ...[['X', '+'], ['X', '−'], ['Y', '+'], ['Y', '−'], ['Z', '+'], ['Z', '−']].map(([a, d]) => ({
      id: `studio.control.jog.${a.toLowerCase()}${d === '+' ? 'p' : 'm'}`, ws: W, palette: true, words: 'jog step move nudge', icon: 'goto',
      label: `Jog ${a}${d} one step`, tip: 'One step of the step size chosen in Jog', enabled: () => jog.why(),
      run: () => { if (getState().ws !== W) app.setTab(W); jog.step(`${a}${d}`); } })),
    { id: 'studio.control.abort', ws: W, label: 'Abort job (= STOP)', icon: 'stop', key: 'Shift+Esc', enabled: () => (motionNow() ? '' : 'Nothing running'), run: () => app.act('/api/motion/abort', {}, { what: 'abort' }) },
  );
  const motionNow = () => !!((tw().motion && tw().motion.kind !== 'jog') || jobRunning());
  /** the loaded program came from a file, not from a job tab. Jobs write ids <day>/<job>/<setup>;
   *  an imported file is <day>/<name>. A job's program runs only from its own Cut step. */
  const oneOff = () => { const j = getState().jobStatus || {}; return !!(j.loaded && j.id && String(j.id).split('/').length === 2); };
  const jobOfLoaded = () => { const j = getState().jobStatus || {}; return j.loaded && j.id && !oneOff() ? String(j.id).split('/')[1] : null; };

  // Delete with Undo (C7): the toast puts the same name and machine position back (save with mpos)
  async function delPos(p) {
    const r = await app.act('/api/positions/delete', { name: p.name }, { what: 'delete position' });
    if (!r.ok) return;
    app.refreshPositions();
    let t = null;
    const undo = h('button', { class: 'btn', type: 'button', onclick: async () => {
      t.remove();
      const body = { name: p.name, mpos: p.mpos, ...(p.setup ? { setup: p.setup } : {}), ...(p.note ? { note: p.note } : {}) };
      const u = await app.act('/api/positions/save', body, { what: `undo delete "${p.name}"`, okMsg: `Restored "${p.name}"` });
      if (u.ok) app.refreshPositions();
    } }, icon('undo', 14), 'Undo');
    t = toast(`Deleted "${p.name}" (${p.mpos.map(v => v.toFixed(1)).join(' ')})`, 'info', { title: 'Position deleted', actions: [undo], sticky: false });
  }

  // ---------------------------------------------------------------- inspector
  /** the one line at the top: the state in words and the one thing to do next (Connect, Home, Re-arm) */
  function machineLine() {
    const s = getState(), t = s.twin || {};
    const ms = machineState(s);
    let text, cls = '', act = null;
    if (s.link !== 'ok') { text = 'Studio is not answering'; cls = 'bad'; }
    else if (unlinked()) { text = 'Not connected yet'; act = 'studio.control.connect'; }
    else if (!t.connected) { text = 'Not connected'; act = 'studio.control.connect'; }
    else if (t.tripped) { text = 'Stopped. Re-arm when the machine is still.'; cls = 'bad'; act = 'studio.control.rearm'; }
    else if (t.state === 'Alarm') { text = 'Alarm: home the machine to clear it'; cls = 'warn'; act = 'studio.control.home'; }
    else if (!t.homed) { text = 'Not homed yet'; cls = 'warn'; act = 'studio.control.home'; }
    else if (motionNow()) text = 'Moving';
    else text = 'Ready';
    const c = act && C.command(act);
    // the other machine verbs sit beside the state they belong to: Disconnect once connected, Unlock in an alarm
    const side = [];
    if (t.connected && !unlinked() && s.link === 'ok' && !t.tripped) side.push('studio.control.connect');
    if (t.state === 'Alarm' && !t.tripped) side.push('studio.control.unlock');
    return h('div', { class: `mline ${cls}` }, h('span', { class: `sdot ${unlinked() ? '' : ms.cls}` }), h('b', { class: 'mtext' }, text),
      ...side.map(id => { const k = C.command(id); return button(id === 'studio.control.connect' ? 'Disconnect' : k.label, { icon: k.icon, kind: 'ghost', disabled: C.why(id), tip: k.tip, onClick: () => C.run(id) }); }),
      c ? button(act === 'studio.control.connect' ? 'Connect' : c.label, { icon: c.icon, kind: 'primary', disabled: C.why(act), onClick: () => C.run(act) }) : null);
  }
  /** Zero XY / Zero Z at the tool; Restore once a STOP has cleared a zero (the one work-zero entry in Control) */
  function zeroSec() {
    const t = tw();
    const wz = t.work_zero || [null, null, null];
    const cb = (id, label, kind = '') => button(label || C.command(id).short || C.command(id).label, { icon: C.command(id).icon, kind, disabled: C.why(id), onClick: () => C.run(id), tip: C.command(id).tip });
    const anySet = wz.some(v => v != null);
    return h('div', {},
      h('div', { class: 'wzrow' }, ['X', 'Y', 'Z'].map((a, i) => h('span', { class: 'wz' }, h('b', { class: `ax-${a.toLowerCase()}` }, a), ' ', wz[i] == null ? h('span', { class: 'muted' }, 'not set') : h('span', { class: 'num' }, fmtLen(wz[i], app.units(), 3))))),
      h('div', { class: 'row wrap wzacts' }, cb('studio.control.zeroxy', 'Zero XY here'), cb('studio.control.zeroz', 'Zero Z here'),
        !anySet && t.zero_kept && t.homed && !C.why('studio.control.restorezero') ? cb('studio.control.restorezero', 'Restore last zero', 'ghost') : null));
  }

  // ---------------------------------------------------------------- inspector: one section rebuilt at a
  // time, only when what it shows changed; moving numbers are patched in place (B1)
  const secs = {};
  const SEC = {
    mline: { bare: true, body: () => machineLine(), sig: s => [s.link, !!unlinked(), s.twin && [s.twin.connected, s.twin.homed, s.twin.tripped, s.twin.state, !!s.twin.busy, !!(s.twin.motion && s.twin.motion.kind !== 'jog')], (s.jobStatus || {}).running] },
    zero: { title: 'Work zero', body: () => zeroSec(), sig: s => [s.link, !!unlinked(), s.twin && [s.twin.connected, s.twin.homed, s.twin.zero_kept, s.twin.tripped, s.twin.state, s.twin.work_zero, !!(s.twin.busy && !String(s.twin.busy).startsWith('hold-jog')), !!(s.twin.motion && s.twin.motion.kind !== 'jog')], (s.jobStatus || {}).running] },
    jog: { title: 'Jog', body: () => jog.render(), sig: s => [s.link, s.jog, s.frame, jog.uiSig(), s.twin && [s.twin.connected, s.twin.homed, s.twin.tripped, s.twin.state === 'Alarm', s.twin.limits && [s.twin.limits.jog_feed_xy, s.twin.limits.jog_feed_z, s.twin.limits.step_feed_max], s.twin.work_zero], (s.jobStatus || {}).running], guard: true },
    // a move Studio planned here (go to, a demo, MDI): preview and hold, right under the pad
    move: { title: 'Move', body: () => h('div', {}, tools.demoCard(), run.planBody()), empty: s => !s.plan && !tools.demoOpen(), sig: s => { const pl = s.plan; return [tools.uiSig(), (s.twin || {}).box, pl && [pl.id, pl.running, pl.ok, app.player.watched(pl.id)], s.twin && [s.twin.connected, s.twin.homed, s.twin.tripped, !!s.twin.busy, !!(s.twin.motion && s.twin.motion.kind !== 'jog')]]; } },
    file: { title: 'G-code file', body: () => fileSec(), sig: s => { const j = s.jobStatus || {}; return [oneOff(), tools.uiSig(), j.loaded && [j.id, j.dfm_ok, j.air_mm, j.check, j.running, j.air_done, j.previewed, j.comp, j.epoch, (j.progress || {}).mode, (j.governor || {}).available], s.twin && [s.twin.connected, s.twin.homed, s.twin.tripped, !!s.twin.busy], ((s.bench || {}).audio || {}).available, run.uiSig()]; } },
    // keep-out boxes and the pre-home checklist of this machine (the server enforces them)
    zones: { title: 'Keep-out', body: () => zones.render(), open: false, sig: s => [s.link, zones.sig(), s.twin && [s.twin.connected, !!s.twin.mpos]] },
  };
  SEC.readonly = { bare: true, body: () => h('div', { class: 'note' }, 'OtterCNC reads a Haas and never moves it. Jog, set offsets and run programs at its control.'), sig: () => [] };
  // Jog first, always; nothing is ever inserted above it (STUDIO-FLOW, D3)
  const order = () => (readOnly() ? ['mline', 'readonly'] : ['mline', 'jog', 'move', 'zero', 'file', 'zones']);
  function fileSec() {
    const j = getState().jobStatus || {};
    const pick = button('Run a G-code file…', { icon: 'nc', disabled: jobRunning() ? 'A job is running' : '', onClick: () => openGcode() });
    if (oneOff()) return h('div', {}, run.jobBody(), tools.resumeCard(), h('div', { class: 'row' }, pick));
    const name = jobOfLoaded();
    pick.dataset.tip = 'A program Studio did not write: the same preview, air cut and approval gates as a job';
    return h('div', {}, name ? h('div', { class: 'row' }, h('span', { class: 'note' }, 'A job\'s program is loaded.'), button('Open job', { kind: 'ghost', icon: 'job', onClick: () => app.openJob(name) })) : null, h('div', { class: 'row' }, pick));
  }
  let runbar = null;
  function focusInside(el) {
    const a = document.activeElement;
    if (jog.held() && el.contains(document.querySelector('.jogpad'))) return true; // a held jog button stays put
    return !!(a && el.contains(a) && (a.matches('input') || a.closest('[data-hold].holding')));
  }
  function renderInspector(force = false) {
    const host = $('inspector');
    const s = getState();
    if (lcnc.current()) {   // a LinuxCNC machine is selected: its own panel (Watch until a person raises it)
      lcnc.start();
      const ls = lcnc.sig();
      if (force || sigs.lcnc !== ls || !host.querySelector('.lcnc')) {
        if (!force && focusInside(host)) return;
        sigs.lcnc = ls;
        host.replaceChildren(lcnc.inspector());
      }
      return;
    }
    lcnc.stop();
    if (haas.current()) {   // a Haas is selected: its read-only panel
      haas.start();
      const hs = haas.sig();
      if (force || sigs.haas !== hs || !host.querySelector('.haas')) {
        if (!force && focusInside(host)) return;
        sigs.haas = hs;
        host.replaceChildren(haas.inspector());
      } else haas.refresh(host);
      return;
    }
    haas.stop();
    if (host.querySelector('.lcnc')) { host.replaceChildren(); force = true; }
    if (force) { for (const k of Object.keys(secs)) delete secs[k]; sigs.secs = {}; }
    sigs.secs = sigs.secs || {};
    for (const k of Object.keys(SEC)) {
      const d = SEC[k], sig = JSON.stringify(d.sig(s));
      if (!secs[k]) {
        if (d.bare) { const el = h('div', { class: 'secbare', 'data-sec': `c-${k}` }, d.body()); el.body = el; secs[k] = el; } else secs[k] = section(`c-${k}`, d.title, d.body(), { open: d.open !== false, aside: d.aside ? d.aside(s) : null });
        sigs.secs[k] = sig; continue;
      }
      if (sigs.secs[k] === sig) continue;
      if (d.guard !== false && focusInside(secs[k])) continue; // never under the user's hand
      sigs.secs[k] = sig;
      secs[k].body.replaceChildren(d.body());
      if (d.aside && secs[k].aside) secs[k].aside.textContent = d.aside(s);
    }
    const want = order(s).filter(k => !(SEC[k].empty && SEC[k].empty(s))).map(k => secs[k]);
    const rsig = run.liveSig();
    if (!runbar || sigs.runbar !== rsig) {
      const holding = runbar && focusInside(runbar);
      if (!holding) { sigs.runbar = rsig; const nb = run.liveControls(); if (runbar) runbar.replaceWith(nb); runbar = nb; }
    }
    // the run bar sits right under Jog, open, whenever anything moves or a run is held or paused (census: never off-screen)
    const pst = ((s.jobStatus || {}).progress || {}).state;
    const live = motionNow() || (s.jobStatus || {}).running || pst === 'running' || pst === 'paused' || (s.twin || {}).state === 'Hold';
    const kids = [...want];
    if (live) kids.splice(Math.max(0, kids.indexOf(secs.jog) + 1), 0, runbar);
    if (host.children.length !== kids.length || kids.some((el, i) => host.children[i] !== el)) host.replaceChildren(...kids);
  }
  function refresh() { if (getState().ws !== W) return; renderInspector(); C.refresh(); }

  // ---------------------------------------------------------------- viewport: pins, stock, readout
  let pointerAt = [200, 200];   // a pin's menu opens where it was clicked
  $('viewport').addEventListener('pointerdown', e => { pointerAt = [e.clientX, e.clientY]; }, true);
  function refreshPins() {
    const ps = getState().positions;
    app.scene.setPins(ps.map(p => ({ name: p.name, p: p.mpos, token: p.name, onSelect: () => { selectedPos = p.name; refreshPins();
      menu([{ label: `Go to ${p.name} (preview)`, icon: 'goto', run: () => gotoPos(p) }, { sep: true }, { label: 'Delete position', icon: 'trash', run: () => delPos(p) }], null, { at: pointerAt }); } })), selectedPos);
  }
  function applyFixtures() {
    const s = getState(), fx = s.fixtures, j = s.jobStatus || {};
    const z = (s.twin || {}).work_zero;
    if (j.loaded && j.stock) app.scene.setStock(j.stock, z);
    else if (fx && fx.stock) app.scene.setStock({ x: fx.stock.size[0], y: fx.stock.size[1], z: fx.stock.size[2] }, fx.work_zero);
    else app.scene.setStock(null, null);
    app.scene.setTool(j.loaded ? j.tool : null);
    if (!fx) return;
    const cl = fx.clamps || {};
    const warned = new Set([...(fx.warnings || []), ...((s.plan && s.plan.clamp_warnings) || [])].map(w => w.clamp));
    app.scene.setFixtures({ area: fx.area, outline: fx.job_outline, clamps: cl.clamps || [], plateZ: cl.plate_z, warned, stale: !!(cl.calibration && cl.calibration.stale) });
  }
  // the DRO (A13): built once, numbers patched in place; choosing Work / Machine is display only
  const dro = {};
  function buildReadout() {
    const pick = v => { localStorage.setItem('studio.dro', v); set({ frame: v }); };
    dro.seg = segmented([{ value: 'work', label: 'Work', tip: 'Measured from the work zero you set. Display only: nothing is sent to the machine.' },
      { value: 'machine', label: 'Machine', tip: 'Machine coordinates from homing (G53). Display only.' }], null, pick, { label: 'Coordinates shown' });
    dro.v = [0, 1, 2].map(() => h('span', { class: 'v' }));
    dro.u = h('span', { class: 'u' });
    dro.note = h('span', { class: 'dronote' });
    $('readout').replaceChildren(dro.seg, ...['x', 'y', 'z'].flatMap((a, i) => [h('span', { class: `ax ax-${a}` }, a.toUpperCase()), dro.v[i]]), dro.u, dro.note);
  }
  function paintReadout() {
    if (!dro.seg || !dro.seg.isConnected) buildReadout();
    const s = getState();
    const d = (({ tw: dt, pref }) => droView(dt, pref))(droSource(s));
    if (dro.seg.set) dro.seg.set(d.frame);
    d.values = d.values || [null, null, null];
    dro.v.forEach((el, i) => { const txt = d.values[i] == null ? '-' : fmt(d.values[i] / app.unitScale(), 3); if (el.textContent !== txt) el.textContent = txt; el.classList.toggle('unknown', d.unknown); });
    dro.u.textContent = app.units();
    dro.note.textContent = d.note;
    dro.note.hidden = !d.note;
    $('readout').dataset.frame = d.frame;
  }

  // ---------------------------------------------------------------- liveness of the preview vs the real run
  let liveIdx = 0;
  function planIndexNear(path, p, from) {
    let best = from, bd = Infinity;
    for (let i = Math.max(1, from); i < path.length; i++) {
      const a = path[i - 1], b = path[i];
      const d = [b[0] - a[0], b[1] - a[1], b[2] - a[2]], L2 = d[0] ** 2 + d[1] ** 2 + d[2] ** 2 || 1;
      const k = Math.max(0, Math.min(1, ((p[0] - a[0]) * d[0] + (p[1] - a[1]) * d[1] + (p[2] - a[2]) * d[2]) / L2));
      const dist = Math.hypot(a[0] + d[0] * k - p[0], a[1] + d[1] * k - p[1], a[2] + d[2] * k - p[2]);
      if (dist < bd - 1e-6) { bd = dist; best = i; }
      if (bd < 0.02 && i > best + 3) break;
    }
    return best;
  }
  function drawing() {
    const out = drawingMain();
    const ap = getState().approvalPreview;
    const pts = ap && (Array.isArray(ap) ? ap : ap.path);
    if (pts && pts.length > 1) return { ...out, toolpath: { pts, dashed: () => true, colorOf: () => '#d08a00' } };
    return out;
  }
  function drawingMain() {
    const s = getState(), t = s.twin || {}, plan = s.plan;
    const pl = app.player;
    if (plan && plan.path.length > 1) {
      if (plan.running && t.motion && t.motion.plan_id === plan.plan_id && t.mpos) { liveIdx = planIndexNear(plan.path, t.mpos, liveIdx); return { plan: { pts: plan.path, upTo: liveIdx, at: t.mpos } }; }
      const sm = pl.track && pl.track.kind === 'plan' ? pl.sample() : null;
      return { plan: { pts: plan.path, upTo: sm ? sm.idx : 0, at: null } };   // the drawn tool is the marker
    }
    const jp = run.jobPath;
    if (jp) {
      const m = t.motion;
      let upTo = 0, at = null;
      if (m && m.kind === 'job' && m.at_src != null && jp.line_index_map) {
        const map = jp.line_index_map;
        let lo = 0, hi = map.length - 1;
        while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (map[mid] <= m.at_src) lo = mid; else hi = mid - 1; }
        upTo = lo + 1; at = t.mpos;
      } else if (pl.track && pl.track.kind === 'job') { const sm = pl.sample(); upTo = sm ? sm.idx : 0; }
      const zCut = t.work_zero && t.work_zero[2] != null ? t.work_zero[2] + (run.pathMode === 'air' ? (jp.air_mm || 0) : 0) : null;
      return { job: { pts: jp.path, upTo, at, zCut } };
    }
    return {};
  }
  function frame() {
    const t = getState().twin || {};
    const pl = app.player;
    const live = t.motion && t.motion.kind !== 'jog';
    app.scene.setGhost(null);
    const on = !live && !!(pl.track && (pl.t > 0 || pl.playing));
    let tag = $('previewTag');
    if (!on) { if (tag) tag.remove(); return; }
    if (!tag) { tag = h('div', { id: 'previewTag' }); $('viewport').append(tag); }
    const words = (getState().caps || {}).sim ? 'Preview' : 'Preview: the real machine is not moving';
    if (tag.textContent !== words) tag.textContent = words;
  }
  /** where the drawn machine stands while a path is played: on the path. null: where it really is */
  function pose() {
    const t = getState().twin || {}, pl = app.player;
    if ((t.motion && t.motion.kind !== 'jog') || !(pl.track && (pl.t > 0 || pl.playing))) return null;
    const sm = pl.sample();
    return sm ? sm.p : null;
  }

  // ---------------------------------------------------------------- updates
  let sigs = {};
  function update(s, ch) {
    if (ch.includes('twin') && s.twin) run.endPlanIfDone(s.twin);
    const ap = s.approvalPreview;
    if (ap && ap.until && Date.now() > ap.until) set({ approvalPreview: null });   // an assistant's plan, shown a while
    else if (ap && ap.id && !ap.until && (ch.includes('approvals') || ch.includes('twin'))) {
      const pending = ((s.approvals || {}).items || []).some(x => x.id === ap.id && x.status === 'pending');
      const moving = !!((s.twin && s.twin.motion && s.twin.motion.kind !== 'jog') || (s.jobStatus || {}).running);
      if (!pending && !moving && Date.now() - (sigs.apSeen || (sigs.apSeen = Date.now())) > 3000) { sigs.apSeen = 0; set({ approvalPreview: null }); }
      else if (pending || moving) sigs.apSeen = Date.now();
    }
    if (s.ws !== W) return;
    if (ch.includes('twin') || ch.includes('frame') || ch.includes('unitsTick')) paintReadout();
    if (ch.some(k => ['fixtures', 'jobStatus', 'plan', 'ws'].includes(k)) || (ch.includes('twin') && JSON.stringify(s.twin && s.twin.work_zero) !== sigs.wz)) { sigs.wz = JSON.stringify(s.twin && s.twin.work_zero); applyFixtures(); }
    if (ch.includes('positions')) refreshPins();
    if (ch.includes('jobStatus') || ch.includes('twin')) run.refreshJobPath();
    renderInspector();
    run.patchLive();
    jog.patch();
    if (ch.includes('bench')) panes.update();
  }
  app.player.onChange(() => {
    if (getState().ws !== W) return;
    const tr = app.player.track;
    const w = tr ? app.player.watched(tr.id) : false;
    if (w !== sigs.watched) { sigs.watched = w; update(getState(), []); }
    run.patchCoverage();
  });

  // ---------------------------------------------------------------- keys
  function key(e, k) { return jog.key(e, k); }

  // a G-code file from elsewhere: the server parses it (refusing what the runner would refuse) and
  // files it as a job that may only air-cut until a person says they checked it
  function openGcode() {
    const inp = h('input', { type: 'file', accept: '.nc,.gcode,.ngc,.tap,.txt', style: { display: 'none' } });
    inp.addEventListener('change', async () => {
      const f = inp.files[0];
      inp.remove();
      if (!f) return;
      const name = f.name.replace(/\.[^.]+$/, ''), text = await f.text();
      // the server's transform first: every line it would change, then one approval for this exact file
      const pv = await app.post('/api/studio/gcode/preview', { name, text });
      let body = { name, text };
      if (pv.ok && !pv.data.refused.length && pv.data.needs_approval) {
        const who = await approveImport(f.name, pv.data);
        if (!who) return;
        body = { ...body, approved_by: who, source_sha256: pv.data.source_sha256 };
      } else if (pv.ok && pv.data.refused.length) {
        toast(pv.data.refused.slice(0, 3).map(x => `line ${x.line}: ${x.why}`).join('; '), 'bad', { title: `${f.name} can't run` });
        return;
      } else if (!pv.ok && pv.status !== 404) { toast(pv.error, 'bad', { title: `Open ${f.name}` }); return; }
      const r = await app.post('/api/studio/gcode', body);
      if (!r.ok) { toast(r.error, 'bad', { title: `Open ${f.name}` }); return; }
      toast(`${r.data.segments} moves`, r.data.dfm_ok ? 'ok' : 'warn', { title: f.name });
      await run.loadJobs();
      if (r.data.id) await run.loadJob(r.data.id);
      const sec = document.querySelector('[data-sec="c-file"]');
      if (sec && sec.classList.contains('closed')) sec.querySelector('.sh').click();
      requestAnimationFrame(() => { $('inspector').scrollTop = 0; }); // Jog stays in view; the file sits below Work zero
    });
    document.body.append(inp);
    inp.click();
  }
  /** the changed lines as a compact diff and one Approve; resolves to the approver's name or null */
  async function approveImport(file, pv) {
    const who = h('input', { class: 'tin', type: 'text', placeholder: 'Your name', value: localStorage.getItem('studio.operator') || '', 'aria-label': 'Approved by' });
    const list = h('div', { class: 'gdiff' }, pv.changes.map(c => h('div', { class: 'gd', 'data-tip': c.why },
      h('span', { class: 'ln mono' }, String(c.line)), h('del', { class: 'mono' }, c.before.trim()), h('ins', { class: 'mono' }, [].concat(c.after).join('  ').trim()))));
    const ok = await modal({ title: `${file}: ${pv.changes.length} line${pv.changes.length === 1 ? '' : 's'} changed`, icon: 'nc', ok: 'Approve', body: h('div', {}, list, h('div', { class: 'row' }, h('span', { class: 'note' }, 'Approved by'), who)) });
    const name = who.value.trim();
    if (!ok) return null;
    if (!name) { app.refuse('approve the G-code file', 'type your name to approve'); return null; }
    localStorage.setItem('studio.operator', name);
    return name;
  }
  return {
    id: W, name: 'Control', icon: 'control', browserTitle: 'Machine', view: 'scene',
    // one surface: no ribbon (the right panel holds every machine verb; view toggles float over the twin)
    tabs: null,
    enter() {
      sigs = {};
      runbar = null;
      run.loadJobs();
      renderInspector(true);
      paintReadout();
      applyFixtures();
      refreshPins();
      run.reloadJobTrack();
      if (getState().plan) run.requestPlan; // keep the plan card
      app.scene.setFocus(null);
    },
    leave() { lcnc.stop(); haas.stop(); jog.stop(); app.scene.setPins([], null); app.scene.setGhost(null); const tag = $('previewTag'); if (tag) tag.remove(); },
    dockTabs: panes.dockTabs,
    refresh, drawing, frame, pose, update, key,
    jogStop: () => jog.stop(),
    loadJob: id => run.loadJob(id),
    demo: id => demo(getState().demos.find(d => d.id === id)),
    run,
    // the Cut step of a job tab owns resume for its program
    resumeCard: () => tools.resumeCard(), toolsSig: () => tools.uiSig(),
    paletteItems: () => [...getState().positions.map(p => ({ label: `Go to ${p.name}`, sub: 'saved position', icon: 'pin', run: () => gotoPos(p) })), ...getState().demos.map(d => ({ label: `Demo: ${d.title}`, sub: d.desc, icon: 'simulate', run: () => demo(d) }))],
    cancel() { if (getState().plan && !getState().plan.running) { run.clearPlan(); return true; } return false; },
  };
}
