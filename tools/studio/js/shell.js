// Title bar (doc tabs, the one machine switcher, state chip, approvals), the status bar (shown only
// when it has something to say: the server is not answering, mock mode, recording, a dial in use)
// and the refusal banner. Approvals: agent motion requests (GET /api/approvals) as a card
// in the title bar with Approve (hold) / Deny; 404 = "not available on this server".
import { h, icon, $, fmt } from './core/dom.js';
import { machineState } from '/twin/js/shell.js';
import { picker, checkbox } from './ui/components.js';
import { holdToConfirm, toast, openPop, menu } from './ui/overlay.js';
import { haasActive } from './ws/control_haas.js';
import { recordingOn } from './core/recstate.js';

export function createShell(app) {
  const { getState, set } = app;

  // ---------------------------------------------------------------- machine selector (the user's machines, from settings)
  const sw = picker({ items: [], value: null, label: 'Machine', placeholder: 'No machine yet', width: '210px', manage: { label: 'Add a machine…', run: () => app.openAddMachine() },
    onChange: id => { app.saveSettings({ active_machine: id }).then(() => app.reenter()); } });
  $('machineSwitch').append(sw);
  const CONN = { 'this-server': 'this Studio', serial: 'USB', linuxcnc: 'LinuxCNC', haas: 'Haas', 'profile-only': 'not connected yet' };
  function paintMachines(s) {
    const st = s.settings || {};
    const list = st.machines || [];
    sw.setItems(list.map(m => ({ value: m.id, label: m.name, sub: CONN[m.connection.kind] || m.connection.kind, icon: 'machine',
      badge: m.connection.kind === 'profile-only' ? null : m.connection.kind === 'this-server' ? { text: s.twin && s.twin.connected ? 'connected' : 'not connected', kind: s.twin && s.twin.connected ? 'ok' : '' } : { text: CONN[m.connection.kind] || '' } })));
    sw.set(st.active_machine || (list[0] && list[0].id) || null);
    $('machineSwitch').hidden = !list.length;
  }

  // ---------------------------------------------------------------- tab row: Control, Machines, job tabs, +
  const isMac = document.documentElement.dataset.platform === 'mac';
  const mod = isMac ? '⌘' : 'Ctrl+';
  let dragId = null;
  function paintTabs(s) {
    const m = s.tabs;
    const row = $('tabRow');
    const els = m.tabs.map((t, i) => {
      const sel = t.id === m.active;
      if (t.kind !== 'job') {
        // the two fixed tabs carry their names: an icon alone did not say which is which (inventory B2, B3)
        const b = h('button', { class: 'tab pinned', role: 'tab', type: 'button', 'aria-selected': String(sel), 'data-tab': t.id,
          'data-tip': `${mod}${i + 1}` }, icon(t.kind === 'control' ? 'control' : 'machine', 16), h('span', { class: 'tl' }, t.title));
        b.addEventListener('click', () => app.setTab(t.id));
        return b;
      }
      const x = h('button', { class: 'tx', type: 'button', 'aria-label': `Close ${t.title}`, 'data-tip': `Close (${mod}W)` }, icon('close', 12));
      x.addEventListener('click', e => { e.stopPropagation(); app.closeTab(t.id); });
      const el = h('div', { class: 'tab', role: 'tab', tabindex: '0', 'aria-selected': String(sel), 'data-tab': t.id, draggable: 'true', 'data-tip': `${t.title}${i < 9 ? `  (${mod}${i + 1})` : ''}` },
        icon('job', 14), h('span', { class: 'tl' }, t.title), t.dirty ? h('span', { class: 'dirty', 'aria-label': 'unsaved changes' }) : null, x);
      el.addEventListener('click', () => app.setTab(t.id));
      el.addEventListener('auxclick', e => { if (e.button === 1) app.closeTab(t.id); });
      el.addEventListener('keydown', e => { if (e.key === 'Enter') app.setTab(t.id); });
      el.addEventListener('dragstart', e => { dragId = t.id; el.classList.add('dragging'); e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', t.id); });
      el.addEventListener('dragend', () => { dragId = null; el.classList.remove('dragging'); row.querySelectorAll('.drop-before').forEach(x2 => x2.classList.remove('drop-before')); });
      el.addEventListener('dragover', e => { if (!dragId || dragId === t.id) return; e.preventDefault(); row.querySelectorAll('.drop-before').forEach(x2 => x2.classList.remove('drop-before')); el.classList.add('drop-before'); });
      el.addEventListener('drop', e => { e.preventDefault(); if (dragId && dragId !== t.id) { const from = m.tabs.findIndex(q => q.id === dragId); app.moveTab(dragId, from < i ? i - 1 : i); } });
      return el;
    });
    const add = h('button', { class: 'tabadd', type: 'button', 'aria-label': 'New job', 'data-tip': `New job (${mod}N)` }, icon('plus', 16));
    add.addEventListener('click', () => app.newJob());
    add.addEventListener('dragover', e => { if (dragId) e.preventDefault(); });
    add.addEventListener('drop', e => { e.preventDefault(); if (dragId) app.moveTab(dragId, m.tabs.length); });
    // too many job tabs to fit: hide the ones that do not (never the active one) behind a chevron menu
    const jobs = m.tabs.filter(t => t.kind === 'job');
    const more = h('button', { class: 'tabmore', type: 'button', 'aria-label': 'All job tabs', 'data-tip': 'All job tabs' }, icon('chevdown', 16));
    more.addEventListener('click', () => menu(jobs.map(t => ({ label: t.title, icon: 'job', checked: t.id === m.active, run: () => app.setTab(t.id) })), more));
    row.replaceChildren(...els, add);
    const fits = () => row.scrollWidth <= row.clientWidth + 1;
    if (!fits()) {
      row.insertBefore(more, add);
      const tabEls = [...row.querySelectorAll('.tab:not(.pinned)')];
      for (let k = tabEls.length - 1; k >= 0 && !fits(); k--) if (tabEls[k].getAttribute('aria-selected') !== 'true') tabEls[k].hidden = true;
      const hiddenN = tabEls.filter(e => e.hidden).length;
      more.dataset.tip = `${hiddenN} more job tab${hiddenN === 1 ? '' : 's'}`;
    }
  }

  // the window narrowed or widened: fit the job tabs again (the fixed tabs carry names now, so a
  // row that fitted at 1440 wide no longer does at 1280)
  let rsT = 0;
  window.addEventListener('resize', () => { clearTimeout(rsT); rsT = setTimeout(() => paintTabs(getState()), 80); });

  // ---------------------------------------------------------------- state chip
  function paintChip(s) {
    const hl = haasActive(s) ? (s.haasLink || 'down') : null;
    const act = ((s.settings || {}).machines || []).find(m => m.id === (s.settings || {}).active_machine);
    const ms = act && act.connection && act.connection.kind === 'profile-only' ? { cls: '', text: 'Not connected yet' }
      : !hl ? machineState(s)
      : hl === 'down' ? { cls: '', text: 'Haas not answering' }
      : hl === 'connecting' ? { cls: '', text: 'Haas · connecting' }
      : { cls: hl === 'Alarm' ? 'warn' : hl === 'Idle' ? 'ok' : 'run', text: `Haas · ${hl} · read only` };
    const chip = $('stateChip');
    chip.className = `state-chip ${ms.cls}`;
    chip.querySelector('b').textContent = ms.text;
    const stopTip = hl ? 'OtterCNC only reads a Haas: use Feed Hold or E-stop on the control.' : 'STOP: feed hold + reset (Esc while anything can move). Home again afterwards.';
    const sb = $('stop');
    if (sb && sb.dataset.tip !== stopTip) sb.dataset.tip = stopTip;
  }

  // ---------------------------------------------------------------- refusal banner
  let rfT = 0;
  function showRefusal(r) {
    const el = $('refusal');
    // the banner sits over the twin; a page with no twin (Machines, a job's Plan / Check, a dialog)
    // gets the same words once, as a toast
    const twinShown = $('center').hidden && !document.querySelector('.scrim, .modal');
    if (r && !twinShown) { el.hidden = true; toast(r.error, 'bad', { title: `Refused · ${r.what}` }); return; }
    el.hidden = !r;
    if (!r) return;
    el.replaceChildren(icon('warning', 18), h('div', {}, h('div', { class: 'rf-what' }, `Refused · ${r.what}`), h('div', {}, r.error)),
      h('button', { class: 'ib sm', type: 'button', 'aria-label': 'Dismiss', onclick: () => set({ refusal: null }) }, icon('close', 14)));
    clearTimeout(rfT);
    rfT = setTimeout(() => { if (getState().refusal === r) set({ refusal: null }); }, 12000);
  }

  // ---------------------------------------------------------------- approvals
  const approvalHost = $('approvalHost');
  let shownIds = '';
  function paintApprovals(s) {
    const a = s.approvals;
    const pend = a && a.items ? a.items.filter(x => x.status === 'pending') : [];
    const ids = pend.map(x => x.id).join(',');
    if (ids === shownIds) return;
    const fresh = pend.find(p => !shownIds.split(',').includes(p.id));
    if (fresh) toast(`${fresh.requested_by || 'An agent'} asks: ${fresh.title}`, 'warn', { title: 'Approval requested' });
    shownIds = ids;
    approvalHost.replaceChildren(...(pend.length ? [approvalButton(pend)] : []));
    // an approval card always comes to the front, Follow on or off; it takes no focus, so typing goes on
    if (fresh && !app.mock) {
      const b = approvalHost.querySelector('.apv');
      const keep = document.activeElement;
      openPop(approvalCard(fresh), b, { align: 'right' });
      if (keep && keep !== document.activeElement && keep.isConnected) keep.focus();
      if (app.following && app.following()) showRequested(fresh, { go: true });
    }
  }
  function approvalButton(pend) {
    const b = h('button', { class: 'apv', type: 'button', 'data-tip': 'Agent motion waiting for a person' }, icon('approve', 16), h('span', {}, `Approval requested${pend.length > 1 ? ` (${pend.length})` : ''}`));
    b.addEventListener('click', () => openPop(approvalCard(pend[0]), b, { align: 'right' }));
    return b;
  }
  // Python reprs from the server's summary lines ("work zero {'X': -450.0, 'Z': None}") read as
  // "work zero X -450.000 · Z not set" (B9)
  function pretty(line) {
    return String(line).replace(/\{('[^']*': [^{}]*)\}/g, (_, body) => body.split(/,\s*(?=')/).map(kv => {
      const m = /^'([^']*)':\s*(.*)$/.exec(kv.trim());
      if (!m) return kv;
      const v = m[2].trim();
      const num = Number(v);
      return `${m[1]} ${v === 'None' ? 'not set' : v === 'True' ? 'yes' : v === 'False' ? 'no' : Number.isFinite(num) && v !== '' ? fmt(num, 3) : v.replace(/^'|'$/g, '')}`;
    }).join(' · ')).replace(/\bNone\b/g, 'none').replace(/\(\)/g, 'none');
  }
  /** the requested motion's path: the plan's own, or the loaded job's (air or real) path */
  async function requestedPath(a) {
    const p = a.preview || {};
    if (Array.isArray(p.path) && p.path.length > 1) return p.path;
    if (p.job_id && (p.mode === 'air' || p.mode === 'real')) {
      const r = await app.get(`/api/job/path?mode=${p.mode}`);
      if (r.ok && r.data && Array.isArray(r.data.path) && r.data.path.length > 1) return r.data.path;
    }
    return null;
  }
  /** draw it in Control's twin (dashed amber); go to Control and frame it when asked */
  async function showRequested(a, { go = false } = {}) {
    const path = await requestedPath(a);
    if (path) app.set({ approvalPreview: { id: a.id, path } });
    if (!go) return path;
    app.setTab('control');
    if (path) {
      const lo = [0, 1, 2].map(i => Math.min(...path.map(q => q[i]))), hi = [0, 1, 2].map(i => Math.max(...path.map(q => q[i])));
      const r = Math.max(30, ...[0, 1, 2].map(i => (hi[i] - lo[i]) / 2)) * 1.3;
      app.scene.setFocus({ c: lo.map((v, i) => (v + hi[i]) / 2), r });
      app.scene.applyPose('iso');
    }
    return path;
  }
  // actions that start motion: approving one goes to Control and frames it; the rest (work zero, keep-outs,
  // configuration, a Haas save) move nothing and stay where the person is
  const MOVES = new Set(['home', 'jog', 'move', 'demo', 'job.run', 'job.continue', 'motion.resume', 'job.resume']);
  // a job folder as people name it: "sim-2026-12-25/tiny1/Setup-1" -> "tiny1, setup 1"
  const jobWords = t => String(t).replace(/(?:sim-\d{4}-\d{2}-\d{2}\/)?([^\s/]+)\/Setup-(\d+)/g, '$1, setup $2');
  function approvalCard(a) {
    // the person's ticks, each its own box (a real cut: router on; a real resume: also tool and stock untouched)
    const ticks = Array.isArray(a.confirms) && a.confirms.length ? a.confirms
      : a.needs_confirm ? [{ key: 'confirm', text: a.confirm_text || 'I have checked the machine' }] : [];
    const ticked = {};
    const tick = ticks.length ? h('div', { class: 'stack' }, ticks.map(t => checkbox(t.text, false, v => { ticked[t.key] = v; }))) : null;
    const approve = holdToConfirm('Hold to approve', async () => {
      const missing = ticks.find(t => ticked[t.key] !== true);
      if (missing) { toast(`Tick "${missing.text}" first`, 'bad'); return; }
      const by = localStorage.getItem('studio.operator') || 'Studio operator';
      // the operator watches the machine, not another workspace, while it moves (C4/B9)
      if (MOVES.has(a.action)) await showRequested(a, { go: true });
      const r = await app.post(`/api/approvals/${encodeURIComponent(a.id)}/approve`, { by, ...Object.fromEntries(ticks.map(t => [t.key, true])) });
      if (!r.ok) { app.set({ approvalPreview: null }); app.refuse(`approve ${a.title}`, r.error); } else toast(`Approved: ${a.title}`, 'ok');
      document.getElementById('layer').replaceChildren();
      app.pollApprovals();
    }, { kind: 'go', icon: 'approve' });
    const deny = h('button', { class: 'btn', type: 'button', onclick: async () => {
      const r = await app.post(`/api/approvals/${encodeURIComponent(a.id)}/deny`, { by: localStorage.getItem('studio.operator') || 'Studio operator', why: 'denied in Studio' });
      app.set({ approvalPreview: null });
      if (!r.ok) app.refuse('deny', r.error); else toast(`Denied: ${a.title}`, 'info');
      document.getElementById('layer').replaceChildren();
      app.pollApprovals();
    } }, 'Deny');
    const pv = a.preview || {};
    const facts = [];
    if (pv.est_s != null) facts.push(`~${Math.round(pv.est_s)} s`);
    if (pv.lines != null) facts.push(`${pv.lines} lines`);
    if (pv.mode) facts.push(pv.mode === 'real' ? 'REAL CUT (spindle on)' : 'air cut');
    if (pv.air_done === false && pv.mode === 'real') facts.push('no air cut at this zero yet');
    const moves = MOVES.has(a.action);
    const pathNote = moves ? h('div', { class: 'note dim' }, '') : null;
    if (moves) showRequested(a).then(p => { pathNote.textContent = p ? 'The path is drawn in Control (dashed amber).' : ''; });
    // one place per thing: what the person ticks is not repeated as a warning or a failed check, raw machine
    // coordinates and record ids stay in what the assistant is told, and the checks that pass fold into one line
    const tickWords = ticks.map(t => t.text.toLowerCase().slice(0, 18));
    const isTick = txt => /\(you confirm\)/.test(txt) || /^confirm /i.test(txt) || tickWords.some(w => txt.toLowerCase().includes(w));
    const summary = (a.summary || []).map(jobWords)
      .filter(x => !/^MPos /.test(x) && !/\bstop-\d{6,}/.test(x) && !(pv.lines != null && facts.length && x.includes(`${pv.lines} lines`)));
    const risks = (a.risks || []).filter(r => r.level !== 'info' && !(ticks.length && isTick(r.short || r.text)));
    const checks = a.checklist || [];
    const passed = checks.filter(c => c.ok === true), open = checks.filter(c => c.ok === false && !(ticks.length && isTick(c.label || c.text || '')));
    const label = c => pretty(c.label || c.text || c.name || c.id || '');
    return h('div', { class: 'pop apvcard', role: 'dialog', 'aria-label': 'Approval requested' },
      h('div', { class: 'ah' }, icon('agent', 18), h('div', {}, h('b', {}, jobWords(pretty(a.title))), h('div', { class: 'muted' }, `${a.requested_by || 'agent'}${a.reason ? ` · ${a.reason}` : ''} · expires in ${Math.round(a.expires_in_s || 0)} s`))),
      facts.length ? h('div', { class: 'note mono' }, facts.join(' · ')) : null,
      summary.length ? h('ul', { class: 'asum' }, summary.map(x => h('li', {}, pretty(x)))) : null,
      // what it could break, from the live checks (tools/agentapi/consequences.py): the assistant was told the same
      // one line each; the reason (what the assistant was told) opens under it
      risks.map(r => r.short && r.short !== r.text
        ? h('details', { class: 'note warn arisk', 'data-risk': r.check }, h('summary', {}, `⚠ ${pretty(r.short)}`), h('div', { class: 'muted' }, pretty(r.text)))
        : h('div', { class: 'note warn', 'data-risk': r.check }, `⚠ ${pretty(r.text)}`)),
      checks.length ? h('div', { class: 'achk' },
        open.map(c => h('div', { class: `note ${c.ok === false ? 'bad' : ''}` }, `${c.ok === false ? '✕' : '○'} ${label(c)}`)),
        passed.length ? h('details', { class: 'note ok' }, h('summary', {}, `✓ ${passed.length} check${passed.length > 1 ? 's' : ''} pass`),
          h('div', { class: 'muted' }, passed.map(label).join(' · '))) : null) : null,
      pathNote,
      moves ? h('button', { class: 'btn ghost', type: 'button', onclick: () => { showRequested(a, { go: true }); document.getElementById('layer').replaceChildren(); } }, icon('eye', 14), 'Show it in Control') : null,
      tick, h('div', { class: 'row' }, deny, h('div', { class: 'grow' }, approve)),
      moves ? h('div', { class: 'note dim' }, 'Approving switches to Control and frames the motion.') : null);
  }

  // ---------------------------------------------------------------- status bar
  const sb = $('statusbar');
  const cell = (cls, tip) => h('span', { class: `sb ${cls}`, 'data-tip': tip });
  const cLink = cell('', 'Server link');
  const cState = cell('', 'Machine state');
  const cRec = cell('rec', 'Recording: camera frames are kept for this session');
  const cCal = cell('', 'Calibration in use');
  sb.replaceChildren(cLink, cState, cRec, cCal);

  function paintStatus(s) {
    const tw = s.twin || {};
    const ms = machineState(s);
    // each cell is shown only when it says something; with nothing to say the bar is not drawn
    cLink.hidden = s.link === 'ok';
    cLink.replaceChildren(h('span', { class: `dot ${s.link === 'down' ? 'bad' : ''}` }), s.link === 'down' ? 'Server not answering' : 'Connecting');
    cState.hidden = !app.mock;
    cState.replaceChildren(h('span', { class: `dot ${ms.cls}` }), 'Mock machine');
    const rec = (((s.bench || {}).camera || {}).rec) || {};
    cRec.hidden = !recordingOn(rec);
    cRec.replaceChildren(h('span', { class: 'dot' }), 'REC');
    cRec.dataset.tip = 'Recording: camera frames are kept for this session';
    // the dial's calibration matters only while a dial is read (B4: no lab notes on a fresh install)
    const cal = (s.bench || {}).cal;
    const dialOn = !!(tw.dial && tw.dial.locked) || !!(((s.bench || {}).dial || {}).locked);
    cCal.hidden = !(cal && dialOn);
    if (cal && dialOn) { cCal.textContent = `dial ${cal.um_per_div != null ? `${cal.um_per_div} µm/div` : 'not calibrated'}`; cCal.dataset.tip = /nominal/.test(cal.gain_source || '') ? 'Dial scale: the nominal value, not yet measured on this dial' : 'Dial scale: measured'; }
    const empty = [cLink, cState, cRec, cCal].every(c => c.hidden);
    if (document.getElementById('app').classList.contains('no-status') !== empty) document.getElementById('app').classList.toggle('no-status', empty);
  }

  return { showRequested, openApproval: (a, anchor) => openPop(approvalCard(a), anchor || $('approvalHost'), { align: 'right' }), paintMachines, paintTabs, paintDocs: () => paintTabs(getState()), paintChip, showRefusal, paintApprovals, paintStatus };
}
