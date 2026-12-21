// First run (re-runnable from Help): what you want to make -> your machines (found on USB, a
// LinuxCNC bridge by address, a Haas by IP (read only: MTConnect, then MDC), the simulator, a profile file) -> the equipment you have -> the AI
// assistant (off unless you turn it on) -> the tests worth running first and a first job.
// Every answer is saved in the user's settings as it is given.
import { h, icon } from '../core/dom.js';
import { button, checkbox, chips } from '../ui/components.js';
import { toast } from '../ui/overlay.js';

const GOALS = [['signs', 'Signs and engraving'], ['aluminium', 'Aluminium parts'], ['steel', 'Steel'], ['pcb', 'PCBs'], ['wood', 'Wood'], ['learning', 'Learning the machine']];
const STEPS = [['goals', 'What you make'], ['machines', 'Your machines'], ['equipment', 'Equipment'], ['assistant', 'AI assistant'], ['start', 'Start']];

export function openFirstRun(app, { step = 'goals' } = {}) {
  const layer = document.getElementById('layer');
  let cur = step, found = null, scanning = false, bridge = { host: '', port: 7781, code: '', res: null }, haas = { host: '', mtc: 8082, mdc: 5051, res: null, busy: false }, catalog = null, next = null;
  const s = () => app.settings();

  const box = h('div', { class: 'firstrun', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Set up Studio' });
  const scrim = h('div', { class: 'scrim fr' }, box);
  function close(done = true) {
    scrim.remove();
    document.removeEventListener('keydown', onKey, true);
    if (done && !s().first_run_done) app.saveSettings({ first_run_done: true });
    app.reenter();
  }
  function onKey(e) { if (e.key === 'Escape' && !app.motionPossible()) { e.preventDefault(); e.stopPropagation(); close(); } }
  document.addEventListener('keydown', onKey, true);
  layer.append(scrim);

  async function scan() {
    scanning = true; paint();
    const r = await app.get('/api/discover');
    scanning = false; found = r.ok ? r.data : { error: r.error };
    paint();
  }
  async function add(body, label) {
    const r = await app.post('/api/studio/machines', body);
    if (!r.ok) { toast(r.error, 'bad', { title: `Add ${label}` }); return; }
    app.set({ settings: r.data });
    toast(`Added ${label}`, 'ok');
    paint();
  }

  function goals() {
    return [h('h2', {}, 'What do you want to make?'), h('p', { class: 'lead' }, 'Pick any.'),
      chips(GOALS.map(([v, l]) => ({ value: v, label: l })), s().goals || [], v => app.saveSettings({ goals: v }).then(paint), { multi: true, label: 'Goals' })];
  }
  function machines() {
    const mine = s().machines || [];
    const ts = found && found.this_server;
    const rows = [];
    if (scanning) rows.push(h('div', { class: 'note' }, 'Looking for machines…'));
    else if (found && found.error) rows.push(h('div', { class: 'note bad' }, `Could not look: ${found.error}`));
    if (ts && ts.machine) {
      const has = mine.some(m => m.connection.kind === 'this-server');
      rows.push(h('div', { class: 'found' }, icon('machine', 18), h('div', { class: 'grow' }, h('b', {}, ts.sim ? `Simulator: ${ts.machine.name}` : ts.machine.name),
        h('div', { class: 'note' }, ts.sim ? 'A simulated machine in this Studio: everything works, nothing moves.' : `The machine this Studio's server drives${ts.connected ? ' (connected)' : ''}.`)),
      has ? h('span', { class: 'badge ok' }, 'added') : button('Add', { kind: 'primary', onClick: () => add({ from: 'this-server' }, ts.machine.name) })));
    }
    for (const p of (found && found.serial) || []) {
      const ok = p.status === 'found';
      rows.push(h('div', { class: `found ${ok ? '' : 'dimmed'}` }, icon('plug', 18), h('div', { class: 'grow' }, h('b', {}, ok ? `${p.family === 'grblhal' ? 'grblHAL' : p.family === 'fluidnc' ? 'FluidNC' : 'Grbl'} ${p.version || ''} on ${p.device}` : p.device),
        h('div', { class: 'note' }, ok ? (p.banner || p.description || 'answered $I') : p.why || p.error || p.status)),
      ok ? button('Add', { onClick: () => add({ from: 'serial', name: `${p.family === 'fluidnc' ? 'FluidNC' : 'Grbl'} machine`, kind: 'router', port: p.device, firmware: p.family }, p.device) }) : h('span', { class: 'badge' }, p.status === 'in-use' ? 'in use' : 'not probed')));
    }
    if (found && !(found.serial || []).length && !scanning) rows.push(h('div', { class: 'note' }, 'No USB machine controllers on this computer.'));
    const host = h('input', { class: 'tin', type: 'text', placeholder: 'LinuxCNC computer (name or IP)', value: bridge.host, 'aria-label': 'LinuxCNC host' });
    host.addEventListener('input', () => { bridge.host = host.value.trim(); });
    const port = h('input', { class: 'tin', type: 'number', value: String(bridge.port), min: '1', max: '65535', style: { width: '90px' }, 'aria-label': 'Bridge port' });
    port.addEventListener('input', () => { bridge.port = +port.value; });
    const code = h('input', { class: 'tin mono', type: 'text', inputmode: 'numeric', maxlength: '7', placeholder: 'pairing code', value: bridge.code, style: { width: '110px' }, 'aria-label': 'Pairing code' });
    code.addEventListener('input', () => { bridge.code = code.value.trim(); });
    const pick = b => { bridge.host = b.host; bridge.port = b.port; bridge.res = { ok: true, host: b.host, port: b.port, health: b }; paint(); };
    const nets = ((found && found.network && found.network.bridges) || []).map(b => {
      const has = mine.some(m => m.connection.kind === 'linuxcnc' && m.connection.host === b.host && m.connection.port_number === b.port);
      return h('div', { class: 'found' }, icon('machine', 18), h('div', { class: 'grow' }, h('b', {}, `LinuxCNC: ${b.name || b.host}`),
        h('div', { class: 'note' }, `studio-bridge ${b.bridge_version || ''} at ${b.host}:${b.port}${b.tls ? ' (TLS)' : ''}`)),
      has ? h('span', { class: 'badge ok' }, 'added') : button('Use this', { onClick: () => pick(b) }));
    });
    return [h('h2', {}, 'Your machines'), h('p', { class: 'lead' }, 'Studio looked on this computer without moving anything: it only reads what a controller says when asked "$I". A port another program holds is left alone.'),
      h('div', { class: 'foundlist' }, rows), h('div', { class: 'row' }, button('Look again', { icon: 'search', onClick: scan })),
      h('h3', { class: 'subh' }, 'LinuxCNC on the network'),
      nets.length ? h('div', { class: 'foundlist' }, nets) : null,
      h('div', { class: 'row wrap' }, host, port, button('Check', { onClick: async () => { const r = await app.post('/api/discover/bridge', { host: bridge.host, port: bridge.port }); bridge.res = r.ok ? r.data : { ok: false, error: r.error }; paint(); } }),
        bridge.res ? (bridge.res.ok ? h('span', { class: 'row' }, code, button('Pair and add', { kind: 'primary', onClick: () => add({ from: 'bridge', kind: undefined, host: bridge.host, port_number: bridge.port, code: bridge.code }, `LinuxCNC on ${bridge.host}`) })) : h('span', { class: 'note bad' }, bridge.res.error)) : null),
      h('div', { class: 'note' }, (found && found.network && (found.network.bridges || []).length) ? 'Studio connects at Watch: it reads the machine and sends nothing until you raise the level in Control.' : 'Run studio-bridge on the LinuxCNC computer (docs/linuxcnc/QUICKSTART.md). It prints a pairing code; type its address if it is not listed.'),
      ...haasSection(mine),
      h('h3', { class: 'subh' }, 'From a profile file'),
      h('div', { class: 'row' }, button('Import a profile file…', { icon: 'import', onClick: () => importFile() }), button('Browse community profiles', { icon: 'library', onClick: () => { close(false); app.setTab('machines'); setTimeout(() => window.__studio && window.__studio.C.run('studio.machines.library'), 300); } })),
      mine.length ? h('div', { class: 'note ok' }, `Your machines: ${mine.map(m => m.name).join(', ')}`) : null];
  }
  function haasSection(mine) {
    const sim = found && found.haas_sim;
    if (sim && !haas.host) Object.assign(haas, { host: sim.host, mtc: sim.mtc_port, mdc: sim.mdc_port });
    const host = h('input', { class: 'tin', type: 'text', placeholder: 'IP address', value: haas.host, 'aria-label': 'Haas IP address', 'data-tip': 'On the control: Settings > Network' });
    host.addEventListener('input', () => { haas.host = host.value.trim(); haas.res = null; });
    const port = (key, label, tip) => {
      const el = h('input', { class: 'tin', type: 'number', value: String(haas[key]), min: '1', max: '65535', style: { width: '80px' }, 'aria-label': label, 'data-tip': tip });
      el.addEventListener('input', () => { haas[key] = +el.value; haas.res = null; });
      return el;
    };
    const check = async () => {
      haas.busy = true; paint();
      const r = await app.post('/api/haas/probe', { host: haas.host, mtc_port: haas.mtc, mdc_port: haas.mdc });
      haas.busy = false; haas.res = r.ok ? r.data : { ok: false, message: r.error }; paint();
    };
    const res = haas.res;
    const has = mine.some(m => m.connection.kind === 'haas' && m.connection.host === haas.host);
    const found2 = res && res.ok ? h('div', { class: 'found' }, icon('machine', 18), h('div', { class: 'grow' },
      h('b', {}, `Haas ${(res.identity || {}).model || ''}`), h('div', { class: 'note' }, [res.mtconnect ? 'MTConnect' : null, res.mdc ? 'MDC' : null].filter(Boolean).join(' + ') + ' · read only')),
    has ? h('span', { class: 'badge ok' }, 'added') : button('Add', { kind: 'primary', tip: 'Reads the control: model, travels, tools, work offsets', onClick: async () => {
      haas.busy = true; paint();
      const r = await app.post('/api/haas/add', { host: haas.host, mtc_port: haas.mtc, mdc_port: haas.mdc });
      haas.busy = false;
      if (!r.ok) { toast(r.error, 'bad', { title: 'Add Haas' }); paint(); return; }
      await app.reloadSettings();
      toast(`Added ${r.data.name}: read ${r.data.tools} tools from the control`, 'ok');
      paint();
    } })) : null;
    return [h('h3', { class: 'subh' }, 'Haas on the network'),
      h('div', { class: 'row wrap' }, host, port('mtc', 'MTConnect port', 'MTConnect port (8082 on the Haas)'), port('mdc', 'MDC port', 'Setting 143 on the Haas'),
        button(haas.busy ? 'Checking…' : 'Check', { disabled: haas.host ? (haas.busy ? 'Checking' : '') : 'Enter the IP address', onClick: check })),
      found2 ? h('div', { class: 'foundlist' }, found2) : res ? h('div', { class: 'note bad' }, res.message) : null];
  }
  function importFile() {
    const inp = h('input', { type: 'file', accept: '.json,application/json', style: { display: 'none' } });
    inp.addEventListener('change', async () => {
      const f = inp.files[0];
      inp.remove();
      if (!f) return;
      try { await add({ from: 'file', file: JSON.parse(await f.text()) }, f.name); } catch { toast(`${f.name} is not a profile file`, 'bad'); }
    });
    document.body.append(inp); inp.click();
  }
  function equipment() {
    const own = new Set(s().equipment || []);
    const eq = catalog ? catalog.equipment.filter(e => e.id !== 'computer') : [];
    return [h('h2', {}, 'What do you have on the bench?'), h('p', { class: 'lead' }, 'Tests that need something you don\'t have rank lower, and none ask for it.'),
      !catalog ? h('div', { class: 'note' }, 'Loading…') : h('div', { class: 'eqgrid' }, eq.map(e => checkbox(e.label, own.has(e.id), v => {
        const next2 = v ? [...own, e.id] : [...own].filter(x => x !== e.id);
        app.saveSettings({ equipment: next2 }).then(() => { for (const m of s().machines || []) app.post(`/api/learn/${m.id}/equipment`, { owned: next2 }); paint(); });
      }, { tip: e.detail })))];
  }
  function assistant() {
    const on = !!(s().assistant || {}).enabled;
    return [h('h2', {}, 'AI assistant'), h('p', { class: 'lead' }, 'Studio works fully without one. If you use an AI assistant (Claude, ChatGPT, Cursor, a local model…), it can connect to Studio, help plan jobs and draft parts. It talks to you in the job\'s side panel, and anything that would move the machine waits for you to approve it.'),
      h('div', { class: 'row' }, button(on ? 'On' : 'Turn it on', { kind: on ? '' : 'primary', icon: 'agent', onClick: async () => { answered.add('assistant'); await app.saveSettings({ assistant: { enabled: true } }); paint(); } }),
        button(on ? 'Turn it off' : 'Leave it off', { onClick: async () => { answered.add('assistant'); if (on) await app.saveSettings({ assistant: { enabled: false } }); go('start'); } })),
      on ? h('div', { class: 'row' }, button('How to connect your assistant…', { icon: 'help', onClick: () => app.openAssistant() })) : null];
  }
  function start() {
    const mine = s().machines || [];
    return [h('h2', {}, 'Ready'),
      mine.length ? h('p', { class: 'lead' }, `Worth doing first on ${mine[0].name}:`) : h('p', { class: 'lead' }, 'Add a machine (or the simulator) to use Control and plan jobs.'),
      next ? h('div', { class: 'tiles' }, next.slice(0, 3).map(t => h('button', { class: 'tile', type: 'button', onclick: () => { close(); app.setTab('machines'); app.views.machines.select(mine[0].id); setTimeout(() => app.views.machines.startTest(t.id), 400); } },
        h('div', { class: 'tt' }, icon('measure', 16), t.title), h('div', { class: 'td' }, t.why), h('span', { class: 'badge' }, `${t.minutes} min`)))) : null,
      h('div', { class: 'row' }, button('Start a first job', { icon: 'job', kind: 'primary', disabled: mine.length ? '' : 'Add a machine first', onClick: () => { close(); app.newJob('First job'); } }),
        button('Go to Control', { icon: 'control', disabled: mine.length ? '' : 'Add a machine first', onClick: () => { close(); app.setTab('control'); } }))];
  }

  // a step shows a green check only when it was answered, not merely passed (B17)
  const answered = new Set();
  function isDone(k) {
    const st = s();
    if (k === 'goals') return (st.goals || []).length > 0;
    if (k === 'machines') return (st.machines || []).length > 0;
    if (k === 'equipment') return (st.equipment || []).length > 0;
    if (k === 'assistant') return answered.has('assistant') || !!(st.assistant || {}).enabled;
    return false;
  }
  function paint() {
    const i = STEPS.findIndex(x => x[0] === cur);
    const body = { goals, machines, equipment, assistant, start }[cur]();
    box.replaceChildren(
      h('div', { class: 'frhead' }, h('div', { class: 'wizsteps' }, STEPS.map(([k, l], j) => { const done = j !== i && isDone(k); return h('button', { class: `ws${done ? ' done' : j < i ? ' skipped' : ''}${j === i ? ' cur' : ''}`, type: 'button', 'data-tip': j < i && !done ? 'Skipped: you can come back to it' : null, onclick: () => go(k) }, done ? icon('check', 12) : h('span', {}, String(j + 1)), l); })),
        h('button', { class: 'ib', type: 'button', 'aria-label': 'Close', 'data-tip': 'Close (you can run this again from Help)', onclick: () => close() }, icon('close', 16))),
      h('div', { class: 'frbody scroll' }, body),
      h('div', { class: 'frfoot' }, i > 0 ? button('Back', { onClick: () => go(STEPS[i - 1][0]) }) : h('span'), h('span', { class: 'grow' }),
        i < STEPS.length - 1 ? button('Next', { kind: 'primary', onClick: () => go(STEPS[i + 1][0]) }) : button('Done', { kind: 'primary', onClick: () => close() })));
  }
  async function go(k) {
    cur = k;
    if (k === 'machines' && !found) scan();
    if (k === 'equipment' && !catalog) { const r = await app.get('/api/learn/catalog?kind=router'); catalog = r.ok ? r.data : { equipment: [] }; }
    if (k === 'start' && (s().machines || []).length) { const r = await app.get(`/api/studio/machines/${s().machines[0].id}/page`); next = r.ok ? r.data.next.tests.filter(t => !t.blocked_by.length) : null; }
    paint();
  }
  go(cur);
}
