// Control workspace (UX-SPEC §2.5): the live machine. Viewport = the twin following the machine;
// browser = machine tree (work zero, positions, jobs, demos); inspector = Machine, Jog,
// Positions, Run, Live; dock = Preview, Console, Sound, Camera, Recording. Every request goes to
// the existing server endpoints; the safety kernel there decides.
import { h, icon, $, fmt } from '../core/dom.js';
import * as C from '../core/commands.js';
import { section, button, stepper, chips, segmented } from '../ui/components.js';
import { droView, droSource } from './dro.js';
import { menu, toast, modal } from '../ui/overlay.js';
import { createTree } from '../ui/tree.js';
import { machineState } from '/twin/js/shell.js';
import { bedRows } from '/twin/js/bed.js';
import { createJog } from './control_jog.js';
import { createRun } from './control_run.js';
import { createPanes } from './control_panes.js';
import { createTools } from './control_tools.js';
import { createLcnc } from './control_lcnc.js';
import { createHaas } from './control_haas.js';
import { createZones } from './control_zones.js';
import { fmtLen, lenText } from './units.js';

export function controlWorkspace(app) {
  const { getState, set } = app;
  const run = createRun(app);
  const tools = createTools(app, run, () => refresh());
  const zones = createZones(app);
  // Learn tests run only from Machines: Control has no Tests pane (STUDIO-FLOW)
  const panes = createPanes(app, tools, null);
  const lcnc = createLcnc(app);
  const haas = createHaas(app);
  const jog = createJog(app, { onGoto: g => run.requestPlan({ path: '/api/move/plan', body: { target: g.target, frame: g.frame }, title: g.title, source: 'goto' }) });
  let paper = Number(localStorage.getItem('studio.paper')) || 0.1;
  let posName = '';
  let selectedPos = null;
  set({ jog: ['continuous', 'step', 'goto'].includes(localStorage.getItem('studio.jog.mode')) ? localStorage.getItem('studio.jog.mode') : 'continuous' });

  // ---------------------------------------------------------------- gates (why a command can't run)
  const tw = () => getState().twin || {};
  const linkWhy = () => (getState().link !== 'ok' ? 'Server not answering' : '');
  const connWhy = () => linkWhy() || (!tw().connected ? 'Not connected' : '');
  const idleWhy = () => connWhy() || (tw().tripped ? 'Stopped: Re-arm, then Home' : '') || (tw().state === 'Alarm' ? `Alarm${tw().alarm ? ` (${tw().alarm})` : ''}: Home, or Unlock first` : '') || (tw().busy || (tw().motion && tw().motion.kind !== 'jog') ? 'Machine is busy' : '');
  const homedWhy = () => idleWhy() || (!tw().homed ? 'Needs homing first' : '');
  const jobRunning = () => !!(getState().jobStatus && getState().jobStatus.running);

  async function home() {
    if (await run.confirmHome()) app.act('/api/home', {}, { what: 'home', okMsg: 'Homing' });
  }
  function zeroBelow() {
    const m = tw().mpos;
    if (!m) { app.refuse('work zero Z below', 'not connected'); return; }
    const mpos = [m[0], m[1], Math.round((m[2] - paper) * 1000) / 1000];
    const u = app.units(), pw = lenText(paper, u, 3);
    app.act('/api/workzero/set', { axes: 'z', mpos }, { what: `work zero Z ${pw} below`, okMsg: `Work Z = ${pw} below here` });
  }
  async function savePosition(name) {
    const n = (name || posName || '').trim();
    if (!n) { toast('Name the position first (Positions ▸ name field)', 'warn'); document.querySelector('#posName')?.focus(); return; }
    const r = await app.act('/api/positions/save', { name: n }, { what: 'save position', okMsg: `Saved "${n}"` });
    if (r.ok) { posName = ''; app.refreshPositions(); }
  }
  function gotoPos(p) {
    run.requestPlan({ path: '/api/move/plan', body: { target: { x: p.mpos[0], y: p.mpos[1], z: p.mpos[2] }, frame: 'machine' }, title: `Go to ${p.name}`, source: 'goto' });
  }
  function demo(d) { if (d) { tools.openDemo(d); } }

  const W = 'control';
  C.register(
    { id: 'studio.control.connect', ws: W, palette: true, words: 'connect disconnect port controller', label: 'Connect', icon: 'plug', tip: 'Connect to the machine, or disconnect from it', now: () => (tw().connected ? { label: 'Disconnect', icon: 'plug' } : { label: 'Connect', icon: 'plug' }), enabled: () => linkWhy() || (tw().connected && motionNow() ? 'The machine is moving: Hold or STOP first' : tw().connected && tw().busy ? 'Busy' : ''), run: () => app.act(tw().connected ? '/api/disconnect' : '/api/connect', {}, { what: tw().connected ? 'disconnect' : 'connect' }) },
    { id: 'studio.control.home', ws: W, palette: true, words: 'home homing machine', label: 'Home', icon: 'home', tip: 'Z up, then X and Y to the back-right corner', enabled: () => connWhy() || (tw().tripped ? 'Stopped: Re-arm first' : '') || (tw().busy ? 'Busy' : ''), run: home },
    { id: 'studio.control.unlock', ws: W, palette: true, words: 'unlock alarm clear $X', label: 'Unlock', icon: 'unlock', tip: '$X: clear the alarm to jog near here (not homed)', enabled: () => connWhy() || (tw().state !== 'Alarm' ? 'No alarm' : '') || (tw().tripped ? 'Stopped: Re-arm first' : ''), run: () => app.act('/api/unlock', {}, { what: 'unlock' }) },
    { id: 'studio.control.rearm', ws: W, palette: true, words: 'rearm re-arm after stop', label: 'Re-arm', icon: 'rearm', tip: 'After a STOP: re-arm, then home again', enabled: () => connWhy() || (!tw().tripped ? 'Nothing to re-arm' : ''), run: () => app.act('/api/rearm', {}, { what: 're-arm', okMsg: 'Re-armed: home before cutting' }) },
    { id: 'studio.control.zeroxy', ws: W, palette: true, words: 'zero work origin set xy', label: 'Zero XY here', short: 'Zero XY', icon: 'zero', enabled: () => idleWhy(), run: () => app.act('/api/workzero/set', { axes: 'xy' }, { what: 'work zero XY', okMsg: 'Work zero XY set here' }) },
    { id: 'studio.control.zeroz', ws: W, palette: true, words: 'zero work origin set z height', label: 'Zero Z here', short: 'Zero Z', icon: 'zeroz', enabled: () => idleWhy(), run: () => app.act('/api/workzero/set', { axes: 'z' }, { what: 'work zero Z', okMsg: 'Work zero Z set here' }) },
    { id: 'studio.control.zerobelow', ws: W, palette: true, words: 'zero z paper shim below', label: 'Z zero below here by… (paper, shim)', short: 'Z below', icon: 'zeroz', tip: 'Work Z = current Z minus the paper or shim thickness set under Work zero', enabled: () => homedWhy(), run: zeroBelow },
    { id: 'studio.control.restorezero', ws: W, palette: true, words: 'restore work zero', label: 'Restore last work zero', short: 'Restore', icon: 'history', tip: 'After a STOP/Abort reset and a re-home. Z only holds if the same tool is still in.', enabled: () => homedWhy() || (jobRunning() ? 'Something is running' : ''), run: () => app.act('/api/workzero/restore', { axes: 'xyz' }, { what: 'restore work zero', okMsg: 'Last work zero restored' }) },
    { id: 'studio.control.savepos', ws: W, label: 'Save position here', short: 'Save', icon: 'pin', enabled: () => homedWhy(), run: () => savePosition() },
    { id: 'studio.control.goto', ws: W, palette: true, words: 'go to move position coordinates', label: 'Go to…', icon: 'goto', tip: 'Jog ▸ Go to: coordinates, preview, run', enabled: () => connWhy(), run: () => { if (getState().ws !== W) app.setTab(W); set({ jog: 'goto' }); refresh(); } },
    { id: 'studio.control.positions', ws: W, label: 'Manage positions', short: 'Manage', icon: 'layers', run: () => { const el = document.querySelector('[data-sec="c-pos"]'); if (el) el.scrollIntoView({ block: 'nearest' }); } },
    { id: 'studio.control.gcode', ws: W, palette: true, words: 'open run gcode nc file program', label: 'Run a G-code file…', short: 'G-code file', icon: 'nc', enabled: () => (jobRunning() ? 'A job is running' : ''), run: () => openGcode() },
    { id: 'studio.control.resume', ws: W, label: 'Resume the G-code file at line…', short: 'Resume at', icon: 'play', tip: 'Run the loaded G-code file from a chosen line or operation: retract, XY, router prompt, plunge', enabled: () => linkWhy() || (!oneOff() ? 'Run a G-code file first (a job resumes from its own Cut step)' : (getState().jobStatus || {}).running ? 'A job is running' : ''), run: () => tools.openResume() },
    { id: 'studio.control.camera', ws: W, label: 'Camera picture-in-picture', short: 'Camera', icon: 'camera', pressed: () => panes.pipOpen('camera'), run: () => { panes.togglePip('camera'); C.refresh(); } },
    { id: 'studio.control.sound', ws: W, label: 'Sound picture-in-picture', short: 'Sound', icon: 'mic', pressed: () => panes.pipOpen('sound'), run: () => { panes.togglePip('sound'); C.refresh(); } },
    { id: 'studio.control.follow', ws: W, label: 'Follow machine', short: 'Follow', icon: 'follow', pressed: () => app.scene.pose === 'follow', run: () => app.scene.applyPose(app.scene.pose === 'follow' ? 'iso' : 'follow') },
    { id: 'studio.control.toolview', ws: W, label: 'Simulated tool view', short: 'Tool view', icon: 'toolview', pressed: () => !!toolPip, run: () => toggleToolView() },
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

  // ---------------------------------------------------------------- the view's own small bar (over the twin)
  let vbar = null;
  const VIEW_CMDS = ['studio.control.follow', 'studio.control.toolview', 'studio.control.camera', 'studio.control.sound'];
  function viewBar() {
    if (vbar) vbar.remove();
    vbar = h('div', { class: 'viewbar', role: 'toolbar', 'aria-label': 'View' }, VIEW_CMDS.map(id => {
      const c = C.command(id);
      const b = h('button', { class: 'ib', type: 'button', 'data-cmd': id, 'aria-label': c.label, onclick: () => { C.run(id); paintViewBar(); } }, icon(c.icon, 16));
      return b;
    }));
    $('viewport').append(vbar);
    paintViewBar();
  }
  function paintViewBar() {
    if (!vbar) return;
    for (const b of vbar.children) { const c = C.command(b.dataset.cmd); const on = !!(c.pressed && c.pressed()); b.classList.toggle('on', on); b.setAttribute('aria-pressed', String(on)); }
  }
  let toolPip = null;
  function toggleToolView() {
    if (toolPip) { toolPip.remove(); toolPip = null; app.scene.setPip(null); C.refresh(); return; }
    const cv = h('canvas', { width: 600, height: 360 });
    toolPip = h('div', { class: 'pip' }, h('div', { class: 'ph' }, icon('toolview', 14), 'Tool view', h('small', { class: 'dim' }, 'SIM'), h('span', { class: 'grow' }),
      h('button', { class: 'ib sm', type: 'button', 'aria-label': 'Close tool view', onclick: () => toggleToolView() }, icon('close', 12))), h('div', { class: 'pb' }, cv));
    $('pips').append(toolPip);
    app.scene.setPip(cv);
    C.refresh();
  }

  // ---------------------------------------------------------------- browser: machine tree
  const tree = createTree({
    key: 'control', label: 'Machine',
    onSelect: n => {
      if (n && n.data && n.data.pos) { selectedPos = n.data.pos.name; refreshPins(); }
    },
    onActivate: n => {
      if (!n || !n.data) return;
      if (n.data.pos) gotoPos(n.data.pos);
      if (n.data.job) run.loadJob(n.data.job.id);
      if (n.data.demo) demo(n.data.demo);
    },
    onContext: (n, x, y) => {
      if (n.data && n.data.pos) menu([{ label: 'Go to (preview)', icon: 'goto', run: () => gotoPos(n.data.pos) }, { sep: true }, { label: 'Delete position', icon: 'trash', run: () => delPos(n.data.pos) }], null, { at: [x, y] });
      else if (n.data && n.data.job) menu([{ label: 'Load job', icon: 'job', disabled: jobRunning() ? 'A job is running' : '', run: () => run.loadJob(n.data.job.id) }], null, { at: [x, y] });
      else if (n.data && n.data.demo) menu([{ label: 'Preview demo', icon: 'simulate', run: () => demo(n.data.demo) }], null, { at: [x, y] });
    },
    onDelete: n => { if (n.data && n.data.pos) delPos(n.data.pos); },
  });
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
  function treeNodes() {
    const s = getState(), t = s.twin || {}, j = s.jobStatus || {};
    const wz = t.work_zero;
    const ms = machineState(s);
    return [{ id: 'machine', label: (s.model && s.model.name) || 'Machine', sub: ms.text, icon: 'machine', open: true, status: t.tripped ? 'error' : t.connected && t.homed ? 'valid' : t.connected ? 'warning' : 'none', children: [
      { id: 'wcs', label: 'Work zero', sub: wz && wz.every(v => v != null) ? wz.map(v => fmt(v, 2)).join(' ') : 'not set', icon: 'wcs', ro: true, status: wz && wz.every(v => v != null) ? 'valid' : 'none' },
      { id: 'positions', label: 'Positions', sub: String(s.positions.length), icon: 'pin', open: true, children: s.positions.map(p => ({ id: `pos:${p.name}`, label: p.name, icon: 'pin', metric: p.mpos.map(v => v.toFixed(0)).join(' '), data: { pos: p }, tip: `${p.name}: ${p.mpos.map(v => v.toFixed(2)).join(' ')} (Enter = go to)` })) },
      { id: 'demos', label: 'Demos', sub: String(s.demos.length), icon: 'simulate', children: s.demos.map(d => ({ id: `demo:${d.id}`, label: d.title, icon: 'simulate', data: { demo: d }, tip: d.desc })) },
    ] }];
  }
  function refreshBrowser() { if (getState().ws === W) tree.set(treeNodes()); }

  // ---------------------------------------------------------------- inspector
  /** the one line at the top: the state in words and the one thing to do next (Connect, Home, Re-arm) */
  function machineLine() {
    const s = getState(), t = s.twin || {};
    const ms = machineState(s);
    let text, cls = '', act = null;
    if (s.link !== 'ok') { text = 'Studio is not answering'; cls = 'bad'; }
    else if (!t.connected) { text = 'Not connected'; act = 'studio.control.connect'; }
    else if (t.tripped) { text = 'Stopped. Re-arm, then home.'; cls = 'bad'; act = 'studio.control.rearm'; }
    else if (t.state === 'Alarm') { text = 'Alarm: home the machine to clear it'; cls = 'warn'; act = 'studio.control.home'; }
    else if (!t.homed) { text = 'Connected, not homed'; cls = 'warn'; act = 'studio.control.home'; }
    else if (motionNow()) text = 'Moving';
    else text = 'Ready: homed and idle';
    const c = act && C.command(act);
    return h('div', { class: `mline ${cls}` }, h('span', { class: `sdot ${ms.cls}` }), h('b', { class: 'mtext' }, text),
      c ? button(act === 'studio.control.connect' ? 'Connect' : c.label, { icon: c.icon, kind: 'primary', disabled: C.why(act), onClick: () => C.run(act) }) : null);
  }
  /** everything a person rarely needs: the travel box, the bed, live readings, the other machine verbs */
  function detailsSec() {
    const s = getState(), t = s.twin || {};
    const rows = [];
    if (t.box) ['X', 'Y', 'Z'].forEach((a, i) => rows.push(h('div', { class: 'l' }, `${a} travel`), h('div', { class: 'v mono' }, `${fmtLen(t.box.lo[i], app.units(), 1)} to ${lenText(t.box.hi[i], app.units(), 1)}`)));
    const verbs = ['studio.control.connect', 'studio.control.unlock'].filter(id => {
      if (id === 'studio.control.connect') return t.connected; // Disconnect lives here; Connect is the top line's
      if (id === 'studio.control.unlock') return t.state === 'Alarm' && !t.tripped;
      return true;
    }).map(id => { const c = C.command(id); return button(id === 'studio.control.connect' ? 'Disconnect' : c.label, { icon: c.icon, kind: 'ghost', disabled: C.why(id), tip: c.tip, onClick: () => C.run(id) }); });
    return h('div', {},
      rows.length ? h('div', { class: 'pg' }, rows) : h('div', { class: 'note' }, 'The travel box is known once the machine is homed.'),
      verbs.length ? h('div', { class: 'row wrap dverbs' }, verbs) : null,
      h('h4', { class: 'dsub' }, 'Keep-out'), zones.render(),
      h('h4', { class: 'dsub' }, 'Bed: stock, area, clamps'), bedSec(),
      h('h4', { class: 'dsub' }, 'Live'), liveSec());
  }
  function zeroSec() {
    const t = tw();
    const wz = t.work_zero || [null, null, null];
    const cb = (id, label) => button(label || C.command(id).short || C.command(id).label, { icon: C.command(id).icon, disabled: C.why(id), onClick: () => C.run(id), tip: C.command(id).tip });
    const paperSt = stepper({ value: paper, step: app.units() === 'in' ? 0.0254 : 0.01, min: 0, max: 5, unit: app.units(), unitScale: app.unitScale(), digits: app.units() === 'in' ? 4 : 3, label: 'Paper / shim thickness', width: '96px', onChange: v => { paper = v; localStorage.setItem('studio.paper', String(v)); } });
    return h('div', {},
      h('div', { class: 'wzrow mono' }, ['X', 'Y', 'Z'].map((a, i) => h('span', { class: 'wz' }, h('b', { class: `ax-${a.toLowerCase()}` }, a), ` ${wz[i] == null ? 'not set' : fmtLen(wz[i], app.units(), 3)}`))),
      h('div', { class: 'row wrap', style: { margin: '6px 0' } }, cb('studio.control.zeroxy', 'Zero XY here'), cb('studio.control.zeroz', 'Zero Z here'), cb('studio.control.restorezero', 'Restore work zero')),
      h('div', { class: 'row', 'data-tip': 'Work Z = the current Z minus the paper or shim under the tool. Needs homing.' }, h('span', { class: 'note' }, 'Paper'), paperSt, cb('studio.control.zerobelow', 'Zero Z on it')));
  }
  function bedSec() {
    const bed = bedRows(getState().fixtures);
    return h('div', {},
      h('div', { class: 'bedrows' }, bed.map(r => h('div', { class: 'bedrow' }, h('b', {}, r.label), h('span', { class: r.empty ? 'muted' : '', 'data-tip': r.why || r.tip || null }, r.text), r.warn ? h('span', { class: 'badge warn' }, r.warn) : null))),
      h('div', { class: 'row wrap', style: { marginTop: '4px' } }, [1, 2].map(n => button(`Area corner ${n} here`, { icon: 'pin', kind: 'ghost', tip: `Save the current position as 'area corner ${n}' (usable area)`, disabled: homedWhy(), onClick: () => savePosition(`area corner ${n}`) }))));
  }
  function positionsSec() {
    const ps = getState().positions;
    const name = h('input', { id: 'posName', class: 'tin', type: 'text', maxlength: '40', placeholder: 'Name this position', value: posName, 'aria-label': 'Position name' });
    name.addEventListener('input', () => { posName = name.value; });
    name.addEventListener('keydown', e => { if (e.key === 'Enter') savePosition(); });
    return h('div', {},
      h('div', { class: 'row' }, name, button('Save here', { icon: 'pin', disabled: homedWhy(), onClick: () => savePosition() })),
      h('div', { class: 'plist' }, ps.length ? ps.map(p => h('div', { class: `prow${selectedPos === p.name ? ' on' : ''}` }, h('span', { class: 'pn', 'data-tip': p.name }, p.name), h('span', { class: 'mono muted' }, p.mpos.map(v => v.toFixed(1)).join(' ')),
        h('button', { class: 'btn ghost', type: 'button', 'data-tip': 'Plan a move there: preview, then run', onclick: () => gotoPos(p) }, 'Go to'),
        h('button', { class: 'ib sm', type: 'button', 'aria-label': `More for ${p.name}`, onclick: e => menu([{ label: 'Delete', icon: 'trash', run: () => delPos(p) }], e.currentTarget, { align: 'right' }) }, icon('more', 14))))
        : null));
  }
  const liveRefs = {};
  function liveSec() {
    const cell = k => (liveRefs[k] = h('div', { class: 'v mono' }));
    const el = h('div', { class: 'pg' },
      h('div', { class: 'l' }, 'Spindle (heard)'), cell('rpm'),
      h('div', { class: 'l' }, 'Chatter'), cell('chatter'),
      h('div', { class: 'l' }, 'Feed'), cell('feed'));
    patchLiveSec();
    return el;
  }
  function patchLiveSec() {
    if (!liveRefs.rpm) return;
    const a = (getState().bench || {}).audio || {};
    const f = a.features || {};
    const m = tw().motion;
    liveRefs.rpm.textContent = f.rpm ? `${Math.round(f.rpm).toLocaleString('en-US')} rpm` : a.available ? 'not heard' : 'no audio';
    liveRefs.chatter.textContent = f.chatter_db == null ? '-' : `${fmt(f.chatter_db, 1)} dB${f.chatter_db > 6 ? ' (high)' : ''}`;
    liveRefs.chatter.className = `v mono ${f.chatter_db > 6 ? 'bad' : ''}`;
    const sp = m && app.speed != null ? app.speed : 0;
    liveRefs.feed.textContent = `${app.units() === 'in' ? (sp / 25.4).toFixed(sp / 25.4 < 10 ? 1 : 0) : Math.round(sp)} ${app.units() === 'in' ? 'in/min' : 'mm/min'} · ovr ${tw().feed_override ?? 100}%`;
  }

  // ---------------------------------------------------------------- inspector: one section rebuilt at a
  // time, only when what it shows changed; moving numbers are patched in place (B1)
  const secs = {};
  const SEC = {
    mline: { bare: true, body: () => machineLine(), sig: s => [s.link, s.twin && [s.twin.connected, s.twin.homed, s.twin.tripped, s.twin.state, !!s.twin.busy, !!(s.twin.motion && s.twin.motion.kind !== 'jog')], (s.jobStatus || {}).running] },
    zero: { title: 'Work zero', body: () => zeroSec(), sig: s => [s.link, s.twin && [s.twin.connected, s.twin.homed, s.twin.tripped, s.twin.state, s.twin.work_zero, !!(s.twin.busy && !String(s.twin.busy).startsWith('hold-jog')), !!(s.twin.motion && s.twin.motion.kind !== 'jog')], (s.jobStatus || {}).running] },
    jog: { title: 'Jog', body: () => h('div', {}, jog.render(), getState().jog === 'goto' ? demosRow() : null), sig: s => [s.link, s.jog, jog.uiSig(), s.twin && [s.twin.connected, s.twin.homed, s.twin.tripped, s.twin.state === 'Alarm', s.twin.limits && [s.twin.limits.jog_feed_xy, s.twin.limits.jog_feed_z, s.twin.limits.step_feed_max], s.twin.work_zero], (s.jobStatus || {}).running], guard: true },
    // a move Studio planned here (go to, a demo, MDI): preview and hold, right under the pad
    move: { title: 'Move', body: () => h('div', {}, tools.demoCard(), run.planBody()), empty: s => !s.plan && !tools.demoOpen(), sig: s => { const pl = s.plan; return [tools.uiSig(), (s.twin || {}).box, pl && [pl.id, pl.running, pl.ok, app.player.watched(pl.id)], s.twin && [s.twin.connected, s.twin.homed, s.twin.tripped, !!s.twin.busy, !!(s.twin.motion && s.twin.motion.kind !== 'jog')]]; } },
    file: { title: 'G-code file', body: () => fileSec(), open: false, sig: s => { const j = s.jobStatus || {}; return [oneOff(), tools.uiSig(), j.loaded && [j.id, j.dfm_ok, j.air_mm, j.check, j.running, j.air_done, j.previewed, j.comp, j.epoch, (j.progress || {}).mode, (j.governor || {}).available], s.twin && [s.twin.connected, s.twin.homed, s.twin.tripped, !!s.twin.busy], ((s.bench || {}).audio || {}).available, run.uiSig()]; } },
    pos: { title: 'Positions', body: () => positionsSec(), sig: s => [s.positions.map(p => [p.name, p.mpos]), selectedPos, s.twin && s.twin.homed], aside: s => String(s.positions.length) },
    details: { title: 'Details', body: () => detailsSec(), open: false, sig: s => [s.link, s.twin && [s.twin.connected, s.twin.state, s.twin.tripped, s.twin.box, s.twin.homed], zones.sig(), s.fixtures && bedRows(s.fixtures).map(r => [r.text, r.warn]), ((s.bench || {}).audio || {}).available] },
  };
  // Jog first, always; nothing is ever inserted above it (STUDIO-FLOW, D3)
  const order = () => ['mline', 'jog', 'move', 'zero', 'pos', 'file', 'details'];
  /** machine-only demos (trace the usable area, shapes in the air) live under Jog ▸ Go to */
  function demosRow() {
    const ds = getState().demos || [];
    if (!ds.length) return null;
    return h('div', { class: 'row demos' }, h('span', { class: 'note' }, 'Or trace a shape:'),
      button('Choose…', { icon: 'simulate', kind: 'ghost', onClick: e => menu(ds.map(d => ({ label: d.title, icon: 'simulate', run: () => demo(d) })), e.currentTarget, { align: 'right' }) }));
  }
  function fileSec() {
    const j = getState().jobStatus || {};
    const pick = button('Run a G-code file…', { icon: 'nc', kind: oneOff() ? '' : 'primary', disabled: jobRunning() ? 'A job is running' : '', onClick: () => openGcode() });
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
  function refresh() { if (getState().ws !== W) return; renderInspector(); refreshBrowser(); paintViewBar(); C.refresh(); }

  // ---------------------------------------------------------------- viewport: pins, stock, readout
  function refreshPins() {
    const ps = getState().positions;
    app.scene.setPins(ps.map(p => ({ name: p.name, p: p.mpos, token: p.name, onSelect: () => { selectedPos = p.name; tree.select(`pos:${p.name}`); refreshPins(); menu([{ label: `Go to ${p.name} (preview)`, icon: 'goto', run: () => gotoPos(p) }], null, { at: [app.markingAt ? app.markingAt.x : 200, 200] }); } })), selectedPos);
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
    dro.seg = segmented([{ value: 'work', label: 'Work G54', tip: 'Work coordinates: the work zero Studio keeps (G54). Display only: nothing is sent to the machine.' },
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
      return { plan: { pts: plan.path, upTo: sm ? sm.idx : 0, at: sm && pl.t > 0 ? sm.p : null } };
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
      } else if (pl.track && pl.track.kind === 'job') { const sm = pl.sample(); upTo = sm ? sm.idx : 0; at = sm && pl.t > 0 ? sm.p : null; }
      const zCut = t.work_zero && t.work_zero[2] != null ? t.work_zero[2] + (run.pathMode === 'air' ? (jp.air_mm || 0) : 0) : null;
      return { job: { pts: jp.path, upTo, at, zCut } };
    }
    return {};
  }
  function frame() {
    const t = getState().twin || {};
    const pl = app.player;
    const live = t.motion && t.motion.kind !== 'jog';
    app.scene.setGhost(!live && pl.track && (pl.t > 0 || pl.playing) ? pl.sample().p : null);
  }

  // ---------------------------------------------------------------- updates
  let sigs = {};
  function update(s, ch) {
    if (ch.includes('twin') && s.twin) run.endPlanIfDone(s.twin);
    const ap = s.approvalPreview;
    if (ap && ap.id && (ch.includes('approvals') || ch.includes('twin'))) {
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
    const struct = JSON.stringify([s.positions.map(p => p.name), s.demos.length, s.jobStatus && [s.jobStatus.loaded, s.jobStatus.id], s.twin && [s.twin.connected, s.twin.homed, s.twin.tripped, s.twin.work_zero]]);
    if (struct !== sigs.tree) { sigs.tree = struct; refreshBrowser(); }
    renderInspector();
    run.patchLive();
    patchLiveSec();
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

  // ---------------------------------------------------------------- keys + marking menu
  function key(e, k) { return jog.key(e, k); }
  function marking() {
    return {
      slots: {
        NE: { cmd: 'studio.control.savepos', label: 'Save position' },
        E: { label: 'Go to here', icon: 'goto', run: () => gotoHere(), disabled: homedWhy() },
        SE: { cmd: 'studio.control.zeroxy' },
        S: { cmd: 'studio.control.zeroz' },
        SW: { cmd: 'studio.control.follow' },
      },
      list: [{ label: 'Zero XY here (machine position)', cmd: 'studio.control.zeroxy' }, { label: 'Home', cmd: 'studio.control.home' }],
    };
  }
  function gotoHere() {
    const at = app.markingAt;
    const t = tw();
    const xy = at && app.scene.bedPoint(at.x, at.y, t.mpos ? t.mpos[2] : app.scene.dims.deck);
    if (!xy) { app.refuse('go to here', 'that point is outside the machine travel'); return; }
    run.requestPlan({ path: '/api/move/plan', body: { target: { x: xy[0], y: xy[1], z: t.mpos[2] }, frame: 'machine' }, title: `Go to ${xy[0].toFixed(1)}, ${xy[1].toFixed(1)}`, source: 'goto' });
  }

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
      $('browserBody').replaceChildren(tree.el);
      viewBar();
      sigs = {};
      runbar = null;
      run.loadJobs();
      refreshBrowser();
      renderInspector(true);
      paintReadout();
      applyFixtures();
      refreshPins();
      run.reloadJobTrack();
      if (getState().plan) run.requestPlan; // keep the plan card
      panes.restorePips();
      app.scene.setFocus(null);
    },
    leave() { if (vbar) { vbar.remove(); vbar = null; } lcnc.stop(); haas.stop(); jog.stop(); panes.closePips(); app.scene.setPins([], null); app.scene.setGhost(null); if (toolPip) toggleToolView(); },
    dockTabs: panes.dockTabs,
    refresh, refreshBrowser, drawing, frame, update, key, marking,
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
