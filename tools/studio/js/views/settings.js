// Settings: units, theme, the AI assistant and the setup answers (their only place outside the
// command palette), updates (in the desktop app only: this build, Check now, the same switch as the
// menu's "Check for Updates at Launch"), what the 3D view shows, then data sharing (the switch, the data notice, the anonymous install id) and "What we sent":
// every batch the app posted to ottercnc.org, with its time and the events in it, plus what is still
// waiting (GET /api/tester/sent). Reading only; the switch is the one control that changes anything.
import { h, icon } from '../core/dom.js';
import { button, segmented, checkbox } from '../ui/components.js';
import * as C from '../core/commands.js';
import { testerState, sharingSwitch, noticeLink, dataLists } from './firstrun_tester.js';

const LAYERS = [['machine', 'Machine'], ['stock', 'Stock'], ['fixtures', 'Fixtures and clamps'], ['path', 'Toolpaths and plans'], ['travel', 'Travel box and keep-outs'], ['pins', 'Saved positions']];
const when = ms => new Date(ms).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
// times in the payload are epoch ms: shown as local date and time, the rest exactly as sent
const isTime = (k, v) => typeof v === 'number' && v > 1e12 && v < 1e13 && (k === 't' || k === 'ts' || /(_at|_ms|time)$/.test(k));
export const readable = body => JSON.stringify(body, (k, v) => (isTime(k, v) ? new Date(v).toLocaleString() : v), 1);
const kinds = evs => Object.entries(evs.reduce((m, e) => ({ ...m, [e.kind]: (m[e.kind] || 0) + 1 }), {})).map(([k, n]) => `${n} ${k}`).join(', ');

export function openSettings(app) {
  const tester = testerState(app);
  let sent = null, open = null;
  let upd = null, checking = false, said = null;   // upd: GET /api/desktop/updates (null in a browser)
  const box = h('div', { class: 'modal wide settings', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Settings' });
  const scrim = h('div', { class: 'scrim' }, box);
  const close = () => { scrim.remove(); document.removeEventListener('keydown', onKey, true); };
  function onKey(e) { if (e.key === 'Escape' && !app.motionPossible()) { e.preventDefault(); e.stopPropagation(); close(); } }
  document.addEventListener('keydown', onKey, true);
  document.getElementById('layer').append(scrim);
  app.track('settings_open');

  async function load() {
    const [, r, d] = await Promise.all([tester.load(), app.get('/api/tester/sent'), app.get('/api/desktop')]);
    sent = r.ok ? r.data : { error: r.error };
    if (d.ok && d.data.updates) { const u = await app.get('/api/desktop/updates'); upd = u.ok ? u.data : null; }
    paint();
  }
  async function checkNow() {
    checking = true; said = null; paint();
    const r = await app.post('/api/desktop/updates/check', {});
    checking = false;
    said = r.ok ? r.data : { result: 'error', text: r.error };
    const u = await app.get('/api/desktop/updates');
    if (u.ok) upd = u.data;
    paint();
  }
  async function setAuto(on) {
    const r = await app.post('/api/desktop/updates/auto', { on });
    if (r.ok) upd = r.data;
    paint();
  }
  function saidText() {
    if (checking) return 'Checking ottercnc.org…';
    if (said && said.result === 'offer') return `Update to ${said.version} offered: the update notice installs it.`;
    if (said && said.result === 'current') return 'Up to date.';
    if (said) return said.text || '';
    if (upd && upd.offered && (upd.state === 'offer' || upd.state === 'error')) return `Update to ${upd.offered} offered.`;
    return '';
  }
  function updates() {
    if (!upd) return [];
    const line = saidText();
    return [
      h('h3', { class: 'subh' }, 'Updates'),
      h('div', { class: 'row between' }, h('span', { class: 'note' }, upd.text),
        button(checking ? 'Checking…' : 'Check now', { onClick: checkNow, disabled: checking ? 'Checking for updates' : '' })),
      h('div', { class: 'row between' }, checkbox('Check automatically', !!upd.check, setAuto,
        { tip: 'At launch and every 6 hours while OtterCNC is open. The same switch as Check for Updates at Launch in the menu.' })),
      line ? h('div', { class: `note${said && said.result === 'error' ? ' bad' : ''}`, role: 'status' }, line) : null,
    ];
  }
  function batchRow(b, i) {
    const evs = (b.body && b.body.events) || [];
    const isOpen = open === i;
    const head = h('button', { class: 'sentrow', type: 'button', 'aria-expanded': String(isOpen), onclick: () => { open = isOpen ? null : i; paint(); } },
      icon(isOpen ? 'chevdown' : 'chevron', 12), h('span', { class: 'mono' }, when(b.at)), h('span', { class: 'grow' }, kinds(evs)),
      h('span', { class: `badge ${b.status === 'sent' ? 'ok' : 'bad'}` }, b.status === 'sent' ? 'sent' : 'refused'));
    return h('div', {}, head, isOpen ? h('pre', { class: 'snippet mono' }, readable(b.body)) : null);
  }
  function status() {
    const sh = (tester.data && tester.data.sharing) || {};
    if (!sh.consent_at || !sh.on) return 'Sharing off: nothing is sent';
    if (!sent || sent.error) return '';
    if (sent.url == null) return 'Sending is off in this copy';
    if (sent.last_error) return `${sent.queued} waiting · ${sent.last_error}`;
    return sent.queued ? `${sent.queued} waiting` : 'Up to date';
  }
  function paint() {
    if (!tester.data || !sent) { box.replaceChildren(h('div', { class: 'mb' }, 'Loading…')); return; }
    const iid = tester.data.install_id;
    const pending = sent.pending || [];
    const pend = open === 'pending';
    box.replaceChildren(
      h('div', { class: 'mh2' }, icon('gear', 18), 'Settings'),
      h('div', { class: 'mb' },
        h('h3', { class: 'subh' }, 'General'),
        h('div', { class: 'row between' }, h('span', { class: 'note' }, 'Units'),
          segmented([{ value: 'mm', label: 'mm' }, { value: 'in', label: 'in' }], app.units(), v => { if (v !== app.units()) app.toggleUnits(); paint(); }, { label: 'Units' })),
        h('div', { class: 'row between' }, h('span', { class: 'note' }, 'Theme'),
          segmented([{ value: 'light', label: 'Light' }, { value: 'dark', label: 'Dark' }], document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light',
            v => { if (v !== (document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light')) C.run('studio.view.theme'); paint(); }, { label: 'Theme' })),
        h('div', { class: 'row between' }, h('span', { class: 'note' }, `AI assistant: ${(app.settings().assistant || {}).enabled ? 'on' : 'off'}`),
          button('AI assistant…', { onClick: () => { close(); C.run('studio.help.assistant'); } })),
        h('div', { class: 'row between' }, h('span', { class: 'note' }, 'Your setup answers'),
          button('First-time setup…', { onClick: () => { close(); C.run('studio.help.firstrun'); } })),
        ...updates(),
        h('h3', { class: 'subh' }, '3D view shows'),
        h('div', { class: 'layerset' }, LAYERS.map(([k, label]) => checkbox(label, app.scene.layers[k] !== false, v => {
          app.scene.setLayers({ [k]: v });
          localStorage.setItem('studio.layers', JSON.stringify(app.scene.layers));
        }))),
        h('h3', { class: 'subh' }, 'Data sharing'),
        h('div', { class: 'row between' }, sharingSwitch(tester, load), noticeLink()),
        h('div', { class: 'note' }, status()),
        iid ? h('div', { class: 'row' }, h('span', { class: 'note' }, 'Install id'), h('code', { class: 'mono token', 'data-tip': 'Random, made on this computer: it links your profiles over time without naming you' }, iid)) : null,
        dataLists(),
        h('h3', { class: 'subh' }, 'What we sent'),
        pending.length ? h('div', {}, h('button', { class: 'sentrow', type: 'button', 'aria-expanded': String(pend), onclick: () => { open = pend ? null : 'pending'; paint(); } },
          icon(pend ? 'chevdown' : 'chevron', 12), h('span', { class: 'mono' }, 'Waiting'), h('span', { class: 'grow' }, kinds(pending)), h('span', { class: 'badge' }, 'not sent yet')),
        pend ? h('pre', { class: 'snippet mono' }, readable(pending)) : null) : null,
        (sent.batches || []).length ? h('div', { class: 'sentlist' }, sent.batches.map(batchRow)) : h('div', { class: 'empty' }, 'Nothing sent yet')),
      h('div', { class: 'mf' }, button('Close', { kind: 'primary', onClick: close })));
  }
  paint();
  load();
}
