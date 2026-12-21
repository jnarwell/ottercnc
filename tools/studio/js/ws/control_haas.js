// Control for a Haas (/api/haas/*). Studio only reads a Haas: state, position, spindle, program,
// alarms and what it has learned. Nothing here can move, hold or stop the machine; the panel says
// so with a chip, and STOP in the title bar points at the machine's own buttons.
import { h, fmt } from '../core/dom.js';
import { button } from '../ui/components.js';
import { toast } from '../ui/overlay.js';

const STATE_CLS = { Run: 'run', Idle: 'ok', Hold: 'warn', Alarm: 'bad' };
const CONF_CLS = { high: 'ok', medium: 'info', low: '' };

/** The active machine when it is a Haas, else null. */
export function haasActive(s) {
  const st = s.settings || {};
  const m = (st.machines || []).find(x => x.id === st.active_machine);
  return m && m.connection && m.connection.kind === 'haas' ? m : null;
}

export function isHaas(app, machineId) {
  const m = ((app.settings() || {}).machines || []).find(x => x.id === machineId);
  return !!(m && m.connection && m.connection.kind === 'haas');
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
    if (!control || control.id !== m.id) {
      const c = await app.get(`/api/haas/${m.id}/control`);
      control = c.ok ? { id: m.id, ...c.data } : null;
    }
    busy = false;
    set({ haas: r.ok ? { id: m.id, ...r.data } : { id: m.id, error: r.error } });
  }
  function start() { if (!timer) { timer = setInterval(poll, 1000); poll(); } }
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

  const sec = (title, body) => h('div', { class: 'lsec' }, h('div', { class: 'lsec-h' }, title), body);
  const row = (l, v, tip) => [h('div', { class: 'l' }, l), h('div', { class: 'v mono', 'data-tip': tip || null }, v)];

  function inspector() {
    const S = getState().haas;
    const m = current();
    if (!S || S.id !== (m && m.id)) return h('div', { class: 'lcnc haas' }, h('div', { class: 'note' }, 'Connecting…'));
    if (S.error) return h('div', { class: 'lcnc haas' }, h('div', { class: 'note bad' }, S.error), button('Retry connection', { icon: 'plug', onClick: poll }));
    const s = S.snapshot;
    const head = h('div', { class: 'statebig' }, h('span', { class: `sdot ${s ? STATE_CLS[s.state] || '' : 'bad'}` }), s ? s.state : 'No answer',
      h('span', { class: 'badge info', style: { marginLeft: '8px' }, 'data-tip': 'Studio reads this machine and sends it nothing. Use the control for Cycle Start, Feed Hold and E-stop.' }, 'Haas · read only'));
    if (!s) return h('div', { class: 'lcnc haas' }, head, S.error ? h('div', { class: 'note bad' }, S.error) : null, button('Retry connection', { icon: 'plug', onClick: poll }));
    const p = s.machine_mm || [];
    return h('div', { class: 'lcnc haas' }, head,
      S.error ? h('div', { class: 'note bad' }, S.error) : null,
      (s.alarms || []).length ? sec('Alarms', h('div', {}, s.alarms.map(a => h('div', { class: 'note bad' }, a.text || `Alarm ${a.code}`)))) : null,
      sec('Position (mm)', h('div', { class: 'pg' }, ...['X', 'Y', 'Z'].flatMap((a, i) => [h('div', { class: 'l' }, h('b', { class: `ax-${a.toLowerCase()}` }, a)),
        h('div', { class: 'v mono', 'data-tip': 'Machine coordinates' }, fmt(p[i], 3))]))),
      sec('Spindle · program', h('div', { class: 'pg' },
        ...row('Spindle', `${fmt(s.rpm || 0, 0)} rpm`),
        ...row('Load', s.load_pct == null ? '—' : `${fmt(s.load_pct, 1)} %`, 'Spindle load, % of the drive rating'),
        ...row('Tool', s.tool ? `T${s.tool}` : '—'),
        ...row('Program', s.program || '—'),
        ...row('Parts', s.parts == null ? '—' : String(s.parts), 'M30 counter #1'))),
      sec('Learned from cutting', learned(S.passive || {})),
      sec('Machine', about()));
  }
  function learned(fit) {
    const ks = Object.keys(fit);
    if (!ks.length) return h('div', { class: 'note muted' }, 'Run a program saved from Studio');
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
    const id = c.identity || {}, sv = c.services || {};
    return h('div', {},
      h('div', { class: 'pg' },
        ...row('Model', `${id.model || '?'} · ${id.serial || ''}`),
        ...row('Software', id.software || '?'),
        ...row('Links', [sv.mtconnect ? 'MTConnect' : null, sv.mdc ? 'MDC' : null].filter(Boolean).join(' + ') || 'none'),
        ...row('Units', c.units === 'inch' ? 'inch' : 'mm', 'Setting 9 on the control'),
        ...row('Tools read', String(Object.keys(c.tool_table || {}).length)),
        ...row('Read', (c.read_at || '').replace('T', ' '), 'Read from the control')),
      h('div', { class: 'row wrap' }, button('Read the control again', { icon: 'learn', onClick: relearn })));
  }
  const sig = () => {
    const S = getState().haas;
    return JSON.stringify(S && [S.error, S.snapshot && [S.snapshot.state, S.snapshot.machine_mm, S.snapshot.rpm, S.snapshot.load_pct, S.snapshot.program, S.snapshot.parts, S.snapshot.alarms, S.snapshot.tool], S.passive, control && control.read_at]);
  };

  return { current, start, stop, poll, inspector, sig };
}
