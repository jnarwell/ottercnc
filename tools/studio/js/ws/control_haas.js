// Control for a Haas (/api/haas/*). OtterCNC only reads a Haas: state, position, spindle, program,
// alarms, tool and work offsets, and what it has learned. Nothing here can move, hold or stop the
// machine; the panel says so with a chip, and STOP in the title bar points at the machine's own buttons.
import { h, fmt } from '../core/dom.js';
import { button } from '../ui/components.js';
import { toast } from '../ui/overlay.js';
import { identityRows, optionChips, readAt } from '../views/machine_haas.js';
import { haasWorkZero } from './dro.js';
import { fmtLen } from './units.js';

const STATE_CLS = { Run: 'run', Idle: 'ok', Hold: 'warn', Alarm: 'bad' };
const CONF_CLS = { high: 'ok', medium: 'info', low: '' };

/** The active machine when it is a Haas, else null. */
export function haasActive(s) {
  const st = s.settings || {};
  const m = (st.machines || []).find(x => x.id === st.active_machine);
  return m && m.connection && m.connection.kind === 'haas' ? m : null;
}

export { modelInfo } from './haas_model.js';

/** a Haas by its model (the server reads the profile's controller: settings family), connected or not:
 * its Setup and Cut are a Haas's whether or not OtterCNC talks to its control */
export function isHaas(app, machineId) {
  const m = ((app.settings() || {}).machines || []).find(x => x.id === machineId);
  return !!(m && ((m.connection && m.connection.kind === 'haas') || m.family === 'haas'));
}

export function createHaas(app) {
  const { getState, set } = app;
  let timer = 0, busy = false, control = null;

  const current = () => haasActive(getState());
  async function poll() {
    const m = current();
    if (!m) { if (getState().haas) set({ haas: null }); return; }
    if (busy) return;
    busy = true;
    const r = await app.get(`/api/haas/${m.id}/status`);
    const hc = getState().haasControl;   // app.js keeps the control's read in state (offsets, tools)
    if (hc && hc.id === m.id) control = hc;
    else if (!control || control.id !== m.id) {
      const c = await app.get(`/api/haas/${m.id}/control`);
      control = c.ok ? { id: m.id, ...c.data } : null;
    }
    busy = false;
    set({ haas: r.ok ? { id: m.id, ...r.data } : { id: m.id, error: r.error } });
  }
  function start() { if (!timer) { timer = setInterval(poll, 500); poll(); } }
  function stop() { clearInterval(timer); timer = 0; }

  async function relearn() {
    const m = current();
    if (!m) return;
    const r = await app.post(`/api/haas/${m.id}/relearn`, {});
    if (!r.ok) { app.refuse('Read the control', r.error); return; }
    control = null;
    toast('Read from the control', 'ok');
    poll();
  }

  // values that change while a program runs: updated in place (refresh), so the panel and its
  // buttons are not rebuilt on every poll
  // lengths in the person's units (Settings > Units): the control's own values are mm on the wire
  const L = v => fmtLen(v, app.units(), 3);
  const LIVE = {
    m0: s => L((s.machine_mm || [])[0]), m1: s => L((s.machine_mm || [])[1]), m2: s => L((s.machine_mm || [])[2]),
    ...Object.fromEntries([0, 1, 2].map(i => [`w${i}`, (s, z) => { const v = (s.machine_mm || [])[i]; return z && z[i] != null && Number.isFinite(v) ? L(v - z[i]) : '-'; }])),
    rpm: s => `${fmt(s.rpm || 0, 0)} rpm`, load: s => (s.load_pct == null ? '-' : `${fmt(s.load_pct, 1)} %`),
    program: s => s.program || '-', parts: s => (s.parts == null ? '-' : String(s.parts)),
  };
  const liveRow = (l, k, s, z, tip) => [h('div', { class: 'l' }, l), h('div', { class: 'v mono', 'data-live': k, 'data-tip': tip || null }, LIVE[k](s, z))];
  function refresh(host) {
    const S = getState().haas, s = S && S.snapshot;
    if (!s) return;
    const z = haasWorkZero(control, s.tool);
    for (const el of host.querySelectorAll('.haas [data-live]')) {
      const v = LIVE[el.dataset.live](s, z);
      if (el.textContent !== v) el.textContent = v;
    }
  }
  const sec = (title, body) => h('div', { class: 'lsec' }, h('div', { class: 'lsec-h' }, title), body);
  const row = (l, v, tip) => [h('div', { class: 'l' }, l), h('div', { class: 'v mono', 'data-tip': tip || null }, v)];

  function inspector() {
    const S = getState().haas;
    const m = current();
    if (!S || S.id !== (m && m.id)) return h('div', { class: 'lcnc haas' }, h('div', { class: 'note' }, 'Connecting…'));
    if (S.error) return h('div', { class: 'lcnc haas' }, h('div', { class: 'note bad' }, S.error), button('Retry connection', { icon: 'plug', onClick: poll }));
    const s = S.snapshot;
    const head = h('div', { class: 'statebig' }, h('span', { class: `sdot ${s ? STATE_CLS[s.state] || '' : 'bad'}` }), s ? s.state : 'No answer',
      h('span', { class: 'badge info', style: { marginLeft: '8px' }, 'data-tip': 'OtterCNC reads this machine and sends it nothing. Use the control for Cycle Start, Feed Hold and E-stop.' }, 'Haas · read only'));
    if (!s) return h('div', { class: 'lcnc haas' }, head, S.error ? h('div', { class: 'note bad' }, S.error) : null, button('Retry connection', { icon: 'plug', onClick: poll }));
    const p = s.machine_mm || [];
    const z = haasWorkZero(control, s.tool);
    return h('div', { class: 'lcnc haas' }, head,
      S.error ? h('div', { class: 'note bad' }, S.error) : null,
      (s.alarms || []).length ? sec('Alarms', h('div', {}, s.alarms.map(a => h('div', { class: 'note bad' }, a.text || `Alarm ${a.code}`)))) : null,
      sec(`Position (${app.units()})`, h('div', { class: 'pg pg3' }, h('div', { class: 'l' }), h('div', { class: 'l', 'data-tip': 'Machine coordinates (G53)' }, 'Machine'),
        h('div', { class: 'l', 'data-tip': 'Machine minus the control\'s G54 and, on Z, the length offset of the tool in the spindle' }, 'Work G54'),
        ...['X', 'Y', 'Z'].flatMap((a, i) => [h('div', { class: 'l' }, h('b', { class: `ax-${a.toLowerCase()}` }, a)),
          h('div', { class: 'v mono', 'data-live': `m${i}` }, LIVE[`m${i}`](s, z)),
          h('div', { class: 'v mono', 'data-live': `w${i}` }, LIVE[`w${i}`](s, z))]))),
      sec('Spindle · program', h('div', { class: 'pg' },
        ...liveRow('Spindle', 'rpm', s, z),
        ...liveRow('Load', 'load', s, z, 'Spindle load, % of the drive rating'),
        ...row('Tool', s.tool ? `T${s.tool}` : '-'),
        ...liveRow('Program', 'program', s, z),
        ...liveRow('Parts', 'parts', s, z, 'M30 counter #1'))),
      sec(`Tool offsets (${app.units()})`, toolTable(s.tool)),
      sec(`Work offsets (${app.units()})`, workOffsets()),
      sec('Learned from cutting', learned(S.passive || {})),
      sec('Machine', about()));
  }
  const at = () => (control && control.read_at ? `Read from the control ${readAt(control.read_at)}` : 'Read from the control');
  function toolTable(inSpindle) {
    const t = (control && control.tool_table) || {};
    const ns = Object.keys(t).sort((a, b) => a - b);
    if (!ns.length) return h('div', { class: 'note muted' }, 'The control reported no tool offsets.');
    return h('table', { class: 'kvt', 'data-tip': at() }, h('tr', {}, h('th', {}, 'T'), h('th', { class: 'n' }, 'Length'), h('th', { class: 'n' }, 'Diameter')),
      ns.map(n => { const r = t[n] || {}; const Ln = (r.length_mm ?? 0) + (r.length_wear_mm || 0), D = (r.diameter_mm ?? 0) + (r.diameter_wear_mm || 0);
        return h('tr', { class: String(inSpindle) === n ? 'on' : '' }, h('td', {}, h('b', {}, `T${n}`), String(inSpindle) === n ? h('span', { class: 'muted' }, ' in spindle') : null),
          h('td', { class: 'n mono' }, r.length_mm == null ? '-' : fmtLen(Ln, app.units(), 3)), h('td', { class: 'n mono' }, r.diameter_mm == null ? '-' : fmtLen(D, app.units(), 3))); }));
  }
  function workOffsets() {
    const w = (control && control.work_offsets) || {};
    const gs = ['G54', 'G55', 'G56', 'G57', 'G58', 'G59'].filter(g => Array.isArray(w[g]));
    if (!gs.length) return h('div', { class: 'note muted' }, 'The control reported no work offsets.');
    return h('table', { class: 'kvt', 'data-tip': `${at()}. Set them at the control.` }, h('tr', {}, h('th', {}, ''), ...['X', 'Y', 'Z'].map(a => h('th', { class: 'n' }, a))),
      gs.map(g => h('tr', {}, h('td', {}, h('b', {}, g)), ...w[g].slice(0, 3).map(v => h('td', { class: 'n mono' }, fmtLen(v, app.units(), 3))))));
  }
  function learned(fit) {
    const ks = Object.keys(fit);
    if (!ks.length) return h('div', { class: 'note muted' }, 'Run a program saved from OtterCNC');
    return h('div', { class: 'pg' }, ...ks.flatMap(k => {
      const f = fit[k], [mat, tool] = k.split('|');
      return [h('div', { class: 'l' }, `${mat} · ${tool}`),
        h('div', { class: 'v mono', 'data-tip': f.why || `${f.n} samples; assumes 100 % overrides` },
          f.kc_n_mm2 == null ? `${f.n} samples` : `Kc ${fmt(f.kc_n_mm2, 0)} N/mm² · n ${f.n} `,
          h('span', { class: `badge ${CONF_CLS[f.confidence] || ''}` }, f.confidence))];
    }));
  }
  function about() {
    const c = control || {};
    const row = (l, v, tip) => [h('div', { class: 'l' }, l), h('div', { class: 'v mono', 'data-tip': tip || null }, v)];
    return h('div', {},
      h('div', { class: 'pg' }, ...identityRows(c),
        ...row('Units', c.units === 'inch' ? 'inch' : 'mm', 'Setting 9 on the control'),
        ...row('Read', readAt(c.read_at), 'Read from the control')),
      optionChips(c.options),
      h('div', { class: 'row wrap' }, button('Read the control again', { icon: 'learn', onClick: relearn })));
  }
  const sig = () => {
    const S = getState().haas;
    return JSON.stringify(S && [app.units(), S.id, S.error, !!S.snapshot, S.snapshot && [S.snapshot.state, S.snapshot.alarms, S.snapshot.tool], S.passive, control && control.read_at]);
  };

  return { current, start, stop, poll, inspector, sig, refresh };
}
