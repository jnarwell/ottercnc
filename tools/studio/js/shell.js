// Title bar (doc tabs, machine switcher, state chip, approvals, notifications), status bar
// cells and the refusal banner. Approvals: agent motion requests (GET /api/approvals) as a card
// in the title bar with Approve (hold) / Deny; 404 = "not available on this server".
import { h, icon, $, fmt, esc } from './core/dom.js';
import { machineState } from '/twin/js/shell.js';
import { picker, checkbox } from './ui/components.js';
import { holdToConfirm, toast, notifications, onNotify, openPop, menu } from './ui/overlay.js';
import { NOT_HERE } from './core/api.js';
import * as C from './core/commands.js';
import { droView, droSource } from './ws/dro.js';
import { haasActive } from './ws/control_haas.js';

export function createShell(app) {
  const { getState, set } = app;

  // ---------------------------------------------------------------- machine selector (the user's machines, from settings)
  const sw = picker({ items: [], value: null, label: 'Machine', placeholder: 'No machine yet', width: '210px',
    manage: { label: 'Machines…', run: () => app.setTab('machines') },
    onChange: id => { app.saveSettings({ active_machine: id }).then(() => app.reenter()); } });
  $('machineSwitch').append(sw);
  const CONN = { 'this-server': 'this Studio', serial: 'USB', linuxcnc: 'LinuxCNC', haas: 'Haas', 'profile-only': 'profile only' };
  function paintMachines(s) {
    const st = s.settings || {};
    const list = st.machines || [];
    sw.setItems(list.map(m => ({ value: m.id, label: m.name, sub: CONN[m.connection.kind] || m.connection.kind, icon: 'machine',
      badge: m.connection.kind === 'this-server' ? { text: s.twin && s.twin.connected ? 'live' : 'offline', kind: s.twin && s.twin.connected ? 'ok' : '' } : { text: CONN[m.connection.kind] || '' } })));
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
        const b = h('button', { class: 'tab pinned', role: 'tab', type: 'button', 'aria-selected': String(sel), 'data-tab': t.id, 'aria-label': t.title,
          'data-tip': `${t.title}${i < 9 ? `  (${mod}${i + 1})` : ''}` }, icon(t.kind === 'control' ? 'control' : 'machine', 16));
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

  // ---------------------------------------------------------------- state chip
  function paintChip(s) {
    const hl = haasActive(s) ? (s.haasLink || 'down') : null;
    const ms = !hl ? machineState(s)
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
    if (pend.length && pend.some(p => !shownIds.includes(p.id))) toast(`${pend[0].requested_by || 'An agent'} asks: ${pend[0].title}`, 'warn', { title: 'Approval requested' });
    shownIds = ids;
    approvalHost.replaceChildren(...(pend.length ? [approvalButton(pend)] : []));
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
  function approvalCard(a) {
    let confirmed = !a.needs_confirm;
    const tick = a.needs_confirm ? checkbox(a.confirm_text || 'I have checked the machine', false, v => { confirmed = v; }) : null;
    const approve = holdToConfirm('Hold to approve', async () => {
      if (!confirmed) { toast(`Tick "${a.confirm_text}" first`, 'bad'); return; }
      const by = localStorage.getItem('studio.operator') || 'Studio operator';
      // the operator watches the machine, not another workspace, while it moves (C4/B9)
      await showRequested(a, { go: true });
      const r = await app.post(`/api/approvals/${encodeURIComponent(a.id)}/approve`, a.needs_confirm ? { by, confirm: true } : { by });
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
    const pathNote = h('div', { class: 'note' }, 'Loading the requested path…');
    showRequested(a).then(p => { pathNote.textContent = p ? `The requested path is drawn in Control's twin (dashed amber, ${p.length} points).` : 'No path to draw for this request.'; });
    return h('div', { class: 'pop apvcard', role: 'dialog', 'aria-label': 'Approval requested' },
      h('div', { class: 'ah' }, icon('agent', 18), h('div', {}, h('b', {}, pretty(a.title)), h('div', { class: 'muted' }, `${a.requested_by || 'agent'}${a.reason ? ` · ${a.reason}` : ''} · expires in ${Math.round(a.expires_in_s || 0)} s`))),
      facts.length ? h('div', { class: 'note mono' }, facts.join(' · ')) : null,
      h('ul', { class: 'asum' }, (a.summary || []).map(x => h('li', {}, pretty(x)))),
      a.checklist && a.checklist.length ? h('div', { class: 'achk' }, a.checklist.map(c => h('div', { class: `note ${c.ok === true ? 'ok' : c.ok === false ? 'bad' : ''}` }, `${c.ok === true ? '✓' : c.ok === false ? '✕' : '○'} ${pretty(c.label || c.text || c.name || c.id || '')}`))) : null,
      pathNote,
      h('button', { class: 'btn ghost', type: 'button', onclick: () => { showRequested(a, { go: true }); document.getElementById('layer').replaceChildren(); } }, icon('eye', 14), 'Show it in Control'),
      tick, h('div', { class: 'row' }, deny, h('div', { class: 'grow' }, approve)),
      h('div', { class: 'note dim' }, 'Approving switches to Control and frames the motion.'));
  }

  // ---------------------------------------------------------------- notification centre (bell)
  $('bell').addEventListener('click', e => {
    const list = notifications();
    const a = getState().approvals;
    const head = a && a.available === false ? [{ head: 'Approvals' }, { label: 'Agent approvals: not available on this server', icon: 'agent', disabled: NOT_HERE('approvals') }] : [];
    menu([...head, { head: 'Notifications' }, ...(list.length ? list.slice(0, 14).map(n => ({ label: `${n.t.toTimeString().slice(0, 5)}  ${n.text.slice(0, 70)}`, icon: n.kind === 'bad' ? 'error' : n.kind === 'warn' ? 'warning' : 'info', run: () => {} })) : [{ label: 'Nothing yet', icon: 'info', disabled: 'empty' }])], e.currentTarget, { align: 'right' });
  });
  // the bell's dot is for something to look at (a warning or an error), not every "Saved"
  onNotify(n => { if (n && (n.kind === 'bad' || n.kind === 'warn')) $('bell').querySelector('.dot').hidden = false; });

  // ---------------------------------------------------------------- status bar
  const sb = $('statusbar');
  const cell = (cls, tip, onclick) => h(onclick ? 'button' : 'span', { class: `sb ${cls}`, type: onclick ? 'button' : null, 'data-tip': tip, onclick });
  const cLink = cell('', 'Server link', () => { app.setTab('control'); app.layout.showTab('console'); });
  const cState = cell('', 'Machine state', () => app.setTab('control'));
  const cWcs = cell('', 'Active work coordinates (work zero held by the server)', () => app.setTab('control'));
  const cPos = cell('', 'Live position: click to switch work / machine (display only)', () => { const f = (({ tw, pref }) => droView(tw, pref))(droSource(getState())).frame === 'work' ? 'machine' : 'work'; localStorage.setItem('studio.dro', f); set({ frame: f }); });
  const cFeed = cell('', 'Feed and override', null);
  const cMic = cell('', 'Microphone level: click for the Sound panel', () => { app.setTab('control'); app.layout.showTab('sound'); });
  const cRec = cell('rec', 'Recording: every session is kept', () => { app.setTab('control'); app.layout.showTab('recording'); });
  const cCal = cell('', 'Calibration in use', null);
  const cUnits = cell('units', 'Switch units (mm / in)', () => app.toggleUnits());
  const cHint = h('span', { class: 'sb hint' });
  sb.replaceChildren(cLink, cState, cWcs, cPos, cFeed, cMic, cRec, cCal, cUnits, cHint);
  document.addEventListener('focusin', e => { const t = e.target.closest && e.target.closest('[data-tip],[data-cmd]'); hint(t); });
  document.addEventListener('pointerover', e => { const t = e.target.closest && e.target.closest('[data-tip],[data-cmd]'); if (t) hint(t); });
  function hint(t) {
    if (!t) { cHint.textContent = ''; return; }
    const c = t.dataset.cmd && C.command(t.dataset.cmd);
    cHint.textContent = c ? `${c.label}${c.key ? `  (${C.keyText(c.key)})` : ''}` : t.dataset.tip || '';
  }

  function paintStatus(s, speed) {
    const tw = s.twin || {};
    const ms = machineState(s);
    // a few segments, each shown only when it says something: the state chip in the title bar already names the state
    cLink.hidden = s.link === 'ok';
    cLink.replaceChildren(h('span', { class: `dot ${s.link === 'down' ? 'bad' : ''}` }), s.link === 'down' ? 'Server not answering' : 'Connecting');
    cState.hidden = !app.mock;
    cState.replaceChildren(h('span', { class: `dot ${ms.cls}` }), 'Mock machine');
    const wz = tw.work_zero;
    cWcs.hidden = !tw.connected;
    cWcs.textContent = wz && wz.every(v => v != null) ? 'Work zero set' : 'Work zero not set';
    const d = (({ tw: dt, pref }) => droView(dt, pref))(droSource(s));
    const p = d.values;
    cPos.hidden = !(p && p.some(v => v != null));
    cPos.replaceChildren(h('span', { class: 'dim' }, d.frame === 'work' ? 'W' : 'M'), ...['x', 'y', 'z'].flatMap((a, i) => [h('span', { class: `ax ax-${a}` }, a.toUpperCase()), h('span', { class: 'v' }, p && p[i] != null ? fmt(p[i] / app.unitScale(), app.units() === 'in' ? 4 : 3) : '-')]), h('span', { class: 'dim' }, app.units()));
    cFeed.hidden = !tw.connected;
    const sp = speed != null && tw.motion ? speed : 0, inch = app.units() === 'in';
    cFeed.textContent = `feed ${inch ? (sp / 25.4).toFixed(sp / 25.4 < 10 ? 1 : 0) : Math.round(sp)} ${inch ? 'in/min' : 'mm/min'} · ovr ${tw.feed_override ?? 100}%`;
    const au = (s.bench || {}).audio || {};
    const lvl = au.level_dbfs ?? au.dbfs ?? null;
    cMic.hidden = au.available === false;
    cMic.replaceChildren(icon('mic', 12), au.available === false ? 'no mic' : 'mic', h('span', { class: 'meter' }, h('i', { style: { width: `${lvl == null ? 0 : Math.max(0, Math.min(100, (lvl + 80) * 1.25))}%`, background: lvl > -3 ? 'var(--err)' : 'var(--ok)' } })));
    const rec = (((s.bench || {}).camera || {}).rec) || {};
    const on = !!(rec.recording ?? rec.on ?? rec.active);
    cRec.className = `sb rec${on ? '' : ' off'}`;
    cRec.hidden = !on;
    cRec.replaceChildren(h('span', { class: 'dot' }), on ? 'REC' : 'rec off');
    cRec.dataset.tip = on ? 'Recording: camera and sound kept for this session' : `Not recording${rec.reason ? `: ${rec.reason}` : ' (this server was started with recording off)'}`;
    // the dial's calibration matters only while a dial is read (B4: no lab notes on a fresh install)
    const cal = (s.bench || {}).cal;
    const dialOn = !!(tw.dial && tw.dial.locked) || !!(((s.bench || {}).dial || {}).locked);
    cCal.hidden = !(cal && dialOn);
    if (cal && dialOn) { cCal.textContent = `dial ${cal.um_per_div != null ? `${cal.um_per_div} µm/div` : 'not calibrated'}`; cCal.dataset.tip = /nominal/.test(cal.gain_source || '') ? 'Dial scale: the nominal value, not yet measured on this dial' : 'Dial scale: measured'; }
    cUnits.replaceChildren(icon('ruler', 12), `Units: ${app.units()}`);
  }

  return { openApproval: (a, anchor) => openPop(approvalCard(a), anchor || $('approvalHost'), { align: 'right' }), paintMachines, paintTabs, paintDocs: () => paintTabs(getState()), paintChip, showRefusal, paintApprovals, paintStatus };
}
