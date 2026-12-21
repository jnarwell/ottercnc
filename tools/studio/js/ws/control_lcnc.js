// Control for a LinuxCNC machine (through studio-bridge, /api/linuxcnc/*). Studio starts every
// connection at WATCH: it reads LinuxCNC and commands nothing. A person raises it to OVERRIDE
// (feed override down, hold, stop) or FULL (MDI, programs) here; the owner's ceiling on the
// LinuxCNC computer (`studio-bridge allow`) and the bridge's own checks still decide.
// Adding a LinuxCNC machine (discovery, pairing code) is the first-run wizard's "Your machines" step.
import { h, fmt } from '../core/dom.js';
import { button, chips } from '../ui/components.js';
import { modal, toast } from '../ui/overlay.js';

const LEVELS = [['watch', 'Watch'], ['override', 'Override'], ['full', 'Full']];
const LEVEL_NOTE = {
  watch: 'Watch: Studio reads LinuxCNC and sends nothing. Studio cannot stop this machine: use the machine\'s E-stop.',
  override: 'Override: Studio may lower feed override (50-100 %, 10 % steps), hold and stop. The operator\'s own slider wins.',
  full: 'Full: MDI and programs from Studio, checked by Studio\'s policy and by LinuxCNC\'s own limits. Agents still need your approval.',
};
const STATE_CLS = { idle: 'ok', running: 'run', jogging: 'run', homing: 'run', paused: 'warn', estop: 'bad', off: 'warn', offline: 'bad' };

/** The active machine (settings.active_machine) when it is a LinuxCNC machine, else null. */
export function lcncActive(s) {
  const st = s.settings || {};
  const m = (st.machines || []).find(x => x.id === st.active_machine);
  return m && m.connection && m.connection.kind === 'linuxcnc' ? m : null;
}

export function createLcnc(app) {
  const { getState, set } = app;
  let timer = 0, busy = false;

  const current = () => lcncActive(getState());
  async function poll() {
    const m = current();
    if (!m) { if (getState().lcnc) set({ lcnc: null }); return; }
    if (busy) return;
    busy = true;
    const r = await app.get(`/api/linuxcnc/${m.id}/status`);
    busy = false;
    set({ lcnc: r.ok ? { id: m.id, ...r.data } : { id: m.id, error: r.error } });
  }
  function start() { if (!timer) { timer = setInterval(poll, 300); poll(); } }
  function stop() { clearInterval(timer); timer = 0; }

  async function act(what, body, label) {
    const m = current();
    if (!m) return null;
    const r = await app.post(`/api/linuxcnc/${m.id}/${what}`, body || {});
    if (!r.ok) { app.refuse(label || what, r.error); return null; }
    poll();
    return r.data;
  }

  // ---------------------------------------------------------------- inspector
  function inspector() {
    const L = getState().lcnc;
    const m = current();
    if (!L || L.id !== (m && m.id)) return h('div', { class: 'lcnc' }, h('div', { class: 'note' }, 'Connecting to studio-bridge…'));
    if (L.error) return h('div', { class: 'lcnc' }, h('div', { class: 'note bad' }, L.error), button('Retry connection', { icon: 'plug', onClick: poll }));
    const c = L.connection || {}, t = L.telemetry || {}, caps = L.caps || {}, mach = L.machine || {};
    const up = c.state === 'up';
    const st = up ? (t.state || 'offline') : 'offline';
    const why = !up ? `Bridge ${c.state}${c.last_error ? `: ${c.last_error}` : ''}. Studio retries by itself.`
      : t.linuxcnc === 'down' ? 'LinuxCNC is not running on that computer (the bridge waits for it).'
      : st === 'estop' ? 'E-stop is engaged. Release it at the machine; Studio never does.'
      : st === 'off' ? 'Machine is off. Turn it on at the machine.'
      : (t.homed || []).some(x => !x) ? 'Not all joints are homed.' : '';
    const lvl = c.level || 'watch';
    const ceiling = (c.ceiling || {}).level;
    return h('div', { class: 'lcnc' },
      h('div', { class: 'statebig' }, h('span', { class: `sdot ${STATE_CLS[st] || ''}` }), st[0].toUpperCase() + st.slice(1),
        h('span', { class: 'badge info', style: { marginLeft: '8px' } }, 'LinuxCNC')),
      why ? h('div', { class: `note ${st === 'estop' || !up ? 'bad' : 'warn'}` }, why) : null,
      sec('Integration level', levelBox(lvl, ceiling, up)),
      sec('Position (mm)', dro(t, caps)),
      sec('Following error', ferror(t, caps)),
      sec('Overrides · spindle · program', live(t, lvl, up)),
      sec('Messages', errors(t)),
      sec('Machine', about(mach, caps, c)));
  }
  const sec = (title, body) => h('div', { class: 'lsec' }, h('div', { class: 'lsec-h' }, title), body);

  function levelBox(lvl, ceiling, up) {
    const allowed = LEVELS.map(([v]) => v).slice(0, LEVELS.findIndex(([v]) => v === (ceiling || 'watch')) + 1);
    const ch = chips(LEVELS.map(([v, l]) => ({ value: v, label: l, tip: allowed.includes(v) ? LEVEL_NOTE[v] : `Above the ceiling set on the LinuxCNC computer (${ceiling || 'watch'}): studio-bridge allow ${v}` })),
      lvl, v => setLevel(v), { label: 'Integration level' });
    return h('div', {}, ch, h('div', { class: `note ${lvl === 'watch' ? 'warn' : ''}` }, LEVEL_NOTE[lvl]),
      ceiling && ceiling !== 'full' ? h('div', { class: 'note' }, `Ceiling set on the LinuxCNC computer: ${ceiling}. Raise it there with studio-bridge allow <level>.`) : null);
  }
  async function setLevel(v) {
    if (v !== 'watch') {
      const ok = await modal({ title: `Raise to ${v}?`, icon: 'warning', ok: `Raise to ${v}`, danger: v === 'full',
        body: h('div', {}, h('p', {}, LEVEL_NOTE[v]), h('p', {}, 'The level drops back to Watch after any E-stop, abort, or LinuxCNC restart.')) });
      if (!ok) { set({ lcnc: { ...getState().lcnc } }); return; }
    }
    const d = await act('level', { level: v }, `level ${v}`);
    if (d && d.level !== v) toast(`Granted ${d.level}: the ceiling on the LinuxCNC computer is ${(d.ceiling || {}).level}`, 'warn');
  }

  function dro(t, caps) {
    const axes = caps.axes || Object.keys((t.pos || {}).cmd || {});
    const p = t.pos || {};
    return h('div', { class: 'pg' }, h('div', { class: 'l' }, ''), h('div', { class: 'v mono muted' }, 'work · cmd / actual'),
      ...axes.flatMap(a => [h('div', { class: 'l' }, h('b', { class: `ax-${a.toLowerCase()}` }, a)),
        h('div', { class: 'v mono' }, `${fmt((p.work || {})[a], 3)} · ${fmt((p.cmd || {})[a], 3)} / ${fmt((p.act || {})[a], 3)}`)]));
  }
  function ferror(t, caps) {
    const js = t.joints || [];
    if (!caps.closed_loop) return h('div', { class: 'note' }, `Open loop (${caps.closed_loop_why || 'step/dir'}): following error is ~0 here and measures nothing.`);
    return h('div', { class: 'pg' }, ...js.flatMap(j => {
      const lim = ((caps.ferror_limits || {})[j.index]) || null;
      const um = Math.abs(j.ferror) * 1000;
      const w = Math.min(100, lim ? (Math.abs(j.ferror) / lim) * 100 : um / 10);
      return [h('div', { class: 'l' }, `J${j.index} ${j.axis || ''}`),
        h('div', { class: 'v' }, h('span', { class: 'meter', style: { width: '90px' } }, h('i', { style: { width: `${w}%`, background: w > 60 ? 'var(--warn)' : '' } })),
          h('span', { class: 'mono' }, `${fmt(um, 1)} µm (max ${fmt(Math.abs(j.ferror_high || 0) * 1000, 1)})`))];
    }));
  }
  function live(t, lvl, up) {
    const ov = t.overrides || {}, sp = (t.spindles || [])[0], pr = t.program || {};
    const canOv = up && lvl !== 'watch';
    const ovRow = h('div', { class: 'row wrap' },
      button('−10 %', { disabled: canOv ? '' : 'Needs Override level', onClick: () => act('override', { value: Math.round(((ov.feed || 1) - 0.1) * 10) / 10 }, 'feed override') }),
      button('100 %', { disabled: canOv ? '' : 'Needs Override level', onClick: () => act('feed100', {}, 'feed 100 %') }),
      button('Hold', { icon: 'pause', disabled: canOv ? '' : 'Needs Override level: at Watch use the machine\'s own controls', onClick: () => act('hold', {}, 'hold') }),
      button('Stop', { icon: 'stop', kind: 'danger', disabled: canOv ? '' : 'Needs Override level: at Watch use the machine\'s E-stop', onClick: () => act('stop', {}, 'stop') }),
      ov.yielded ? button('Take back the slider', { onClick: () => act('reclaim', {}, 'reclaim') }) : null);
    return h('div', {},
      h('div', { class: 'pg' },
        h('div', { class: 'l' }, 'Feed / rapid'), h('div', { class: 'v mono' }, `${fmt((ov.feed || 0) * 100, 0)} % / ${fmt((ov.rapid || 0) * 100, 0)} %${ov.yielded ? ' (operator\'s slider)' : ''}`),
        h('div', { class: 'l' }, 'Velocity'), h('div', { class: 'v mono' }, `${fmt((t.velocity || 0) * 60, 0)} mm/min`),
        h('div', { class: 'l' }, 'Spindle'), h('div', { class: 'v mono' }, sp ? `${fmt(sp.speed_cmd_rpm, 0)} rpm cmd${sp.speed_fb_rpm != null ? ` · ${fmt(sp.speed_fb_rpm, 0)} fb` : ''}${sp.load != null ? ` · load ${fmt(sp.load, 0)} %` : ''}` : 'none'),
        h('div', { class: 'l' }, 'Program'), h('div', { class: 'v mono', 'data-tip': pr.file || '' }, pr.file ? `${pr.file.split('/').pop()} · line ${pr.motion_line}` : 'none loaded'),
        h('div', { class: 'l' }, 'Task'), h('div', { class: 'v mono' }, t.task ? `${t.task.mode} · ${t.task.interp}` : '')),
      ovRow);
  }
  function errors(t) {
    const es = (t.errors || []).slice(-5);
    return es.length ? h('div', {}, es.map(e => h('div', { class: `note ${e.kind === 'error' ? 'bad' : ''}` }, e.text))) : h('div', { class: 'note muted' }, 'None since Studio connected.');
  }
  function about(mach, caps, c) {
    const u = mach.units || {};
    return h('div', { class: 'pg' },
      h('div', { class: 'l' }, 'LinuxCNC'), h('div', { class: 'v' }, `${(mach.linuxcnc || {}).version || 'version unknown'} · ${(mach.gui || {}).name || 'GUI unknown'} · ${(mach.mode || {}).kind || ''}`),
      h('div', { class: 'l' }, 'Setup'), h('div', { class: 'v' }, `${(mach.deployment || {}).kind || ''} · ${caps.kinematics || ''} ${caps.coordinates || ''}${caps.gantry && Object.keys(caps.gantry).length ? ` · gantry ${Object.keys(caps.gantry).join(',')}` : ''}`),
      h('div', { class: 'l' }, 'Units'), h('div', { class: 'v' }, `machine in ${u.machine || '?'}; Studio shows mm`),
      h('div', { class: 'l' }, 'Bridge'), h('div', { class: 'v mono' }, `v${c.bridge_version || '?'} · ${c.clock_offset_s != null ? `clock ${fmt(c.clock_offset_s, 2)} s` : ''}`),
      ...(mach.warnings || []).slice(0, 4).map(w => h('div', { class: 'note warn full' }, w)));
  }
  const sig = () => {
    const L = getState().lcnc;
    return JSON.stringify(L && [L.connection, L.telemetry && [L.telemetry.state, L.telemetry.pos, L.telemetry.overrides, L.telemetry.joints, L.telemetry.errors, L.telemetry.program]]);
  };

  return { current, start, stop, poll, inspector, sig };
}
