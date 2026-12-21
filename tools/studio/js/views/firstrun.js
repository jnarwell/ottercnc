// First run: a full-page setup wizard over the app, one question per page, like any app's setup.
// welcome -> about you -> your machine -> your work -> accuracy -> what goes wrong -> sharing ->
// connect your machine -> done. With no machine added, the app opens on the Simulator. Answers are saved as they are given
// (tester intake, settings). Re-runnable from Help; "Add a machine" opens only the connect page.
// The app always starts on the Simulator; a USB machine chosen here restarts the app on it
// (POST /api/desktop/machine), a Haas or LinuxCNC machine is added by address.
import { h, icon } from '../core/dom.js';
import { button } from '../ui/components.js';
import { toast } from '../ui/overlay.js';
import { testerState, OPTIONS, dataLists, noticeLink } from './firstrun_tester.js';

const PAGES = ['welcome', 'you', 'machine', 'work', 'accuracy', 'problem', 'sharing', 'connect', 'done'];
const USB_FW = ['grbl', 'grblhal', 'fluidnc'];

// which way this machine connects, from its controller
export function connectOrder(intake) {
  const c = (intake || {}).controller;
  const first = c === 'haas' ? 'haas' : c === 'linuxcnc' ? 'lcnc' : USB_FW.includes(c) || !c ? 'usb' : 'file';
  return [first, ...['usb', 'lcnc', 'haas', 'file'].filter(k => k !== first)];
}

/** a labelled dropdown; '' is "Choose…" */
function select(label, options, value, onChange) {
  const el = h('select', { class: 'setup-in', 'aria-label': label },
    h('option', { value: '' }, 'Choose…'), options.map(([v, l]) => h('option', { value: String(v), selected: String(v) === String(value ?? '') ? '' : null }, l)));
  el.addEventListener('change', () => onChange(el.value));
  return h('label', { class: 'setup-field' }, h('span', {}, label), el);
}
function text(label, value, onChange, { area = false, placeholder = '' } = {}) {
  const el = h(area ? 'textarea' : 'input', { class: 'setup-in', rows: area ? '4' : null, maxlength: area ? '600' : '60', placeholder, 'aria-label': label }, area ? (value || '') : null);
  if (!area) el.value = value || '';
  let tm = 0;
  el.addEventListener('input', () => { clearTimeout(tm); tm = setTimeout(() => onChange(el.value), 600); });
  el.addEventListener('change', () => { clearTimeout(tm); onChange(el.value); });
  return h('label', { class: 'setup-field' }, h('span', {}, label), el);
}
function choice(title, sub, on, onClick) {
  return h('button', { class: `setup-choice${on ? ' on' : ''}`, type: 'button', onclick: onClick }, h('b', {}, title), sub ? h('span', {}, sub) : null);
}

export function openFirstRun(app, { step = 'welcome' } = {}) {
  if (step === 'machines') step = 'connect';
  const only = step === 'connect' && app.settings().first_run_done;  // "Add a machine": just that page
  const layer = document.getElementById('layer');
  const s = () => app.settings();
  const t = testerState(app);
  let cur = step, found = null, scanning = false, desk = null, otherOpen = false;
  const bridge = { host: '', port: 7781, code: '', res: null };
  const haas = { host: '', mtc: 8082, mdc: 5051, res: null, busy: false };

  const root = h('div', { class: 'setup', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Set up OtterCNC' });
  layer.append(root);
  async function close() {
    root.remove();
    document.removeEventListener('keydown', onKey, true);
    if (!(s().machines || []).length) {  // nothing added: open on the machine this app's server runs (the Simulator)
      const r = await app.post('/api/studio/machines', { from: 'this-server' });
      if (r.ok) app.set({ settings: r.data });
    }
    if (!s().first_run_done) await app.saveSettings({ first_run_done: true });
    app.reenter();
  }
  function onKey(e) {
    if (e.key === 'Escape' && !app.motionPossible()) { e.preventDefault(); e.stopPropagation(); close(); }
    if (e.key === 'Enter' && !e.shiftKey && e.target.tagName !== 'TEXTAREA' && e.target.tagName !== 'BUTTON' && answered(cur)) { e.preventDefault(); next(); }
  }
  document.addEventListener('keydown', onKey, true);

  const i = () => t.intake();
  const save = patch => t.save(patch).then(paint);

  // ---- pages: [title, lead, body]
  const page = {
    welcome: () => ['Welcome to OtterCNC', 'A few questions so OtterCNC plans for your machine and the work you do. About two minutes.', null],
    you: () => ['About you', null, [
      select('What best describes you?', OPTIONS.role, i().role, v => save({ role: v || null })),
      select('How long have you run CNC machines?', OPTIONS.experience, i().experience, v => save({ experience: v || null }))]],
    machine: () => ['Your machine', null, [
      select('Type', OPTIONS.machine, i().machine_type, v => save({ machine_type: v || null })),
      select('Controller', OPTIONS.controller, i().controller, v => save({ controller: v || null })),
      i().controller === 'other' ? text('Which controller?', i().controller_other, v => t.save({ controller_other: v })) : null]],
    work: () => ['Your work', null, [
      select('What do you mostly make?', OPTIONS.goal, (s().goals || [])[0], v => app.saveSettings({ goals: v ? [v] : [] }).then(paint)),
      select('Main material', OPTIONS.material, (i().materials || [])[0], v => save({ materials: v ? [v] : [] }))]],
    accuracy: () => ['Accuracy', null, [
      select('Tightest tolerance you hold', OPTIONS.tolerance, i().tolerance_mm, v => save({ tolerance_mm: v ? +v : null })),
      select('Probe or tool setter', OPTIONS.probing, probingValue(), v => save({ probing: v === 'both' ? ['probe', 'tool_setter'] : v ? [v] : [] }))]],
    problem: () => ['What goes wrong today?', 'When a part comes out wrong, what is usually the cause?',
      [text('Your answer', i().problem, v => t.save({ problem: v }), { area: true, placeholder: 'One line is enough' })]],
    sharing: sharingPage,
    connect: connectPage,
    done: () => ['You\'re set up', s().machines && s().machines.length ? 'Your machine is added. Learn runs short tests to measure it; start there when you\'re at the machine.' : 'OtterCNC opens on the Simulator so you can try everything. Add your machine any time from Machines.', null],
  };
  function probingValue() {
    const p = i().probing || [];
    return p.includes('probe') && p.includes('tool_setter') ? 'both' : p[0] || '';
  }
  function answered(k) {
    const a = i();
    if (k === 'you') return !!(a.role && a.experience);
    if (k === 'machine') return !!(a.machine_type && a.controller);
    if (k === 'work') return !!(((s().goals || []).length) && (a.materials || []).length);
    if (k === 'accuracy') return !!(a.tolerance_mm && (a.probing || []).length);
    if (k === 'problem') return !!(a.problem || '').trim();
    if (k === 'sharing') { const sh = t.data && t.data.sharing; return !!(sh && sh.consent_at); }
    return true;
  }

  function sharingPage() {
    const sh = (t.data && t.data.sharing) || {};
    const chosen = !!sh.consent_at;
    const pick = async on => { await t.share(on); paint(); };
    return ['Help improve OtterCNC?', 'Share anonymous usage and calibration data. It is tied to a random install id, never your name or email. Change it any time in Settings.', [
      h('div', { class: 'setup-choices' },
        choice('Share', 'Machine measurements, app usage and your answers here', chosen && sh.on, () => pick(true)),
        choice('Don\'t share', 'Everything stays on this computer', chosen && !sh.on, () => pick(false))),
      h('details', { class: 'setup-more' }, h('summary', {}, 'What exactly is sent'), dataLists(), noticeLink())]];
  }

  // ---- connect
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
  function connectPage() {
    const mine = s().machines || [];
    const parts = { usb: usbSection, lcnc: hd => lcncSection(mine, hd), haas: hd => haasSection(mine, hd), file: fileSection };
    const [first, ...rest] = connectOrder(i());
    const title = { haas: 'Connect your Haas', lcnc: 'Connect your LinuxCNC machine', usb: 'Connect your machine', file: 'Add your machine' }[first];
    const lead = first === 'haas' ? 'OtterCNC reads the control over the network: model, travels, tools and offsets. It never moves the machine.'
      : first === 'usb' ? 'Plug the controller in over USB and turn it on. The port opens only when you press Connect in the app.'
        : first === 'lcnc' ? 'Run studio-bridge on the LinuxCNC computer: it prints a pairing code.' : 'Start from typical values for your kind of machine and measure them later.';
    const other = h('details', { class: 'setup-more' }, h('summary', {}, 'Other ways to add a machine'), ...rest.flatMap(k => parts[k](true)));
    if (otherOpen) other.open = true;
    other.addEventListener('toggle', () => { otherOpen = other.open; });
    return [title, lead, [...parts[first](false), other,
      mine.length ? h('div', { class: 'setup-ok' }, icon('check', 14), `Added: ${mine.map(m => m.name).join(', ')}`) : null]];
  }
  function usbSection(head) {
    const rows = [];
    if (scanning) rows.push(h('div', { class: 'setup-note' }, 'Looking for machines…'));
    else if (found && found.error) rows.push(h('div', { class: 'setup-note bad' }, `Could not look: ${found.error}`));
    for (const p of (found && found.serial) || []) {
      const ok = p.status === 'found';
      const fw = p.family === 'grblhal' ? 'grblHAL' : p.family === 'fluidnc' ? 'FluidNC' : 'Grbl';
      const use = desk && desk.desktop
        ? (desk.machine === 'usb' ? h('span', { class: 'badge ok' }, 'in use') : button('Use this machine', { kind: 'primary', tip: 'The app restarts on this machine', onClick: async () => { await app.saveSettings({ first_run_done: true }); const r = await app.post('/api/desktop/machine', { machine: 'usb' }); if (!r.ok) toast(r.error, 'bad'); } }))
        : button('Add', { onClick: () => add({ from: 'serial', name: `${fw} machine`, kind: 'router', port: p.device, firmware: p.family }, p.device) });
      rows.push(h('div', { class: `setup-found${ok ? '' : ' dim'}` }, icon('plug', 18), h('div', { class: 'grow' }, h('b', {}, ok ? `${fw} ${p.version || ''} on ${p.device}` : p.device),
        h('div', { class: 'setup-note' }, ok ? (p.banner || p.description || '') : p.why || p.error || p.status)), ok ? use : null));
    }
    if (found && !(found.serial || []).length && !scanning) rows.push(h('div', { class: 'setup-note' }, 'No machine found on USB.'));
    return [head ? h('h3', { class: 'setup-sub' }, 'USB') : null, h('div', { class: 'setup-list' }, rows), h('div', { class: 'setup-row' }, button('Look again', { icon: 'search', onClick: scan }))];
  }
  function lcncSection(mine, head) {
    const host = h('input', { class: 'setup-in', type: 'text', placeholder: 'Computer name or IP address', value: bridge.host, 'aria-label': 'LinuxCNC computer' });
    host.addEventListener('input', () => { bridge.host = host.value.trim(); });
    const code = h('input', { class: 'setup-in short', type: 'text', inputmode: 'numeric', maxlength: '7', placeholder: 'Pairing code', value: bridge.code, 'aria-label': 'Pairing code' });
    code.addEventListener('input', () => { bridge.code = code.value.trim(); });
    const nets = ((found && found.network && found.network.bridges) || []).map(b => {
      const has = mine.some(m => m.connection.kind === 'linuxcnc' && m.connection.host === b.host && m.connection.port_number === b.port);
      return h('div', { class: 'setup-found' }, icon('machine', 18), h('div', { class: 'grow' }, h('b', {}, `LinuxCNC: ${b.name || b.host}`), h('div', { class: 'setup-note' }, `${b.host}:${b.port}`)),
        has ? h('span', { class: 'badge ok' }, 'added') : button('Use this', { onClick: () => { Object.assign(bridge, { host: b.host, port: b.port, res: { ok: true } }); paint(); } }));
    });
    return [head ? h('h3', { class: 'setup-sub' }, 'LinuxCNC') : null, nets.length ? h('div', { class: 'setup-list' }, nets) : null,
      h('div', { class: 'setup-row' }, host, button('Check', { onClick: async () => { const r = await app.post('/api/discover/bridge', { host: bridge.host, port: bridge.port }); bridge.res = r.ok ? r.data : { ok: false, error: r.error }; paint(); } })),
      bridge.res ? (bridge.res.ok ? h('div', { class: 'setup-row' }, code, button('Pair and add', { kind: 'primary', onClick: () => add({ from: 'bridge', host: bridge.host, port_number: bridge.port, code: bridge.code }, `LinuxCNC on ${bridge.host}`) }))
        : h('div', { class: 'setup-note bad' }, bridge.res.error)) : null];
  }
  function haasSection(mine, head) {
    const sim = found && found.haas_sim;
    if (sim && !haas.host) Object.assign(haas, { host: sim.host, mtc: sim.mtc_port, mdc: sim.mdc_port });
    const host = h('input', { class: 'setup-in', type: 'text', placeholder: 'IP address (Settings > Network on the control)', value: haas.host, 'aria-label': 'Haas IP address' });
    host.addEventListener('input', () => { haas.host = host.value.trim(); haas.res = null; });
    const res = haas.res;
    const has = mine.some(m => m.connection.kind === 'haas' && m.connection.host === haas.host);
    const addIt = async () => {
      haas.busy = true; paint();
      const r = await app.post('/api/haas/add', { host: haas.host, mtc_port: haas.mtc, mdc_port: haas.mdc });
      haas.busy = false;
      if (!r.ok) { toast(r.error, 'bad', { title: 'Add Haas' }); paint(); return; }
      await app.reloadSettings();
      toast(`Added ${r.data.name}: read ${r.data.tools} tools from the control`, 'ok');
      paint();
    };
    return [head ? h('h3', { class: 'setup-sub' }, 'Haas') : null,
      h('div', { class: 'setup-row' }, host, button(haas.busy ? 'Checking…' : 'Check', { kind: res && res.ok ? '' : 'primary', disabled: haas.host ? (haas.busy ? 'Checking' : '') : 'Enter the IP address', onClick: async () => {
        haas.busy = true; paint();
        const r = await app.post('/api/haas/probe', { host: haas.host, mtc_port: haas.mtc, mdc_port: haas.mdc });
        haas.busy = false; haas.res = r.ok ? r.data : { ok: false, message: r.error }; paint();
      } })),
      res && res.ok ? h('div', { class: 'setup-found' }, icon('machine', 18), h('div', { class: 'grow' }, h('b', {}, `Haas ${(res.identity || {}).model || ''}`), h('div', { class: 'setup-note' }, 'Found: read only')),
        has ? h('span', { class: 'badge ok' }, 'added') : button('Add', { kind: 'primary', onClick: addIt }))
        : res ? h('div', { class: 'setup-note bad' }, res.message) : null];
  }
  function fileSection() {
    const kind = { router: 'router', mill: 'mill', lathe: 'lathe' }[i().machine_type] || 'router';
    return [h('h3', { class: 'setup-sub' }, 'Without a connection'), h('div', { class: 'setup-row' },
      button(`Add a ${kind} with typical values`, { icon: 'plus', onClick: () => add({ from: 'library', key: `template-${kind}` }, `a ${kind}`) }),
      button('Import a profile file…', { icon: 'import', onClick: importFile }))];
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

  // ---- frame
  function next() {
    if (only || cur === 'done') { close(); return; }
    go(PAGES[PAGES.indexOf(cur) + 1]);
  }
  function paint() {
    const k = PAGES.indexOf(cur);
    const [title, lead, body] = page[cur]();
    const last = only || cur === 'done';
    const ok = answered(cur);
    const n = PAGES.length - 2;  // welcome and done are not numbered
    root.replaceChildren(
      h('header', { class: 'setup-top' }, h('img', { src: 'img/ottercnc.png', alt: '', width: '28', height: '28' }), h('b', {}, 'OtterCNC'),
        h('span', { class: 'grow' }),
        !only && k > 0 && cur !== 'done' ? h('span', { class: 'setup-count' }, `Step ${k} of ${n}`) : null,
        h('button', { class: 'setup-x', type: 'button', 'aria-label': 'Close setup', 'data-tip': 'Close (Help > First-time setup opens it again)', onclick: close }, icon('close', 16))),
      only ? null : h('div', { class: 'setup-bar' }, h('i', { style: { width: `${Math.round(100 * k / (PAGES.length - 1))}%` } })),
      h('main', { class: 'setup-main' }, h('div', { class: 'setup-col' },
        cur === 'welcome' || cur === 'done' ? h('img', { class: 'setup-logo', src: 'img/ottercnc.png', alt: '' }) : null,
        h('h1', {}, title), lead ? h('p', { class: 'setup-lead' }, lead) : null,
        body ? h('div', { class: 'setup-body' }, body) : null,
        h('div', { class: 'setup-actions' },
          !only && k > 0 && cur !== 'done' ? button('Back', { onClick: () => go(PAGES[k - 1]) }) : h('span'),
          h('span', { class: 'grow' }),
          !last && cur !== 'welcome' && !ok ? h('button', { class: 'setup-skip', type: 'button', onclick: next }, 'Skip') : null,
          button(cur === 'welcome' ? 'Get started' : cur === 'done' ? 'Open OtterCNC' : cur === 'connect' && !(s().machines || []).length ? 'Skip for now' : last ? 'Done' : 'Continue', { kind: cur === 'connect' && !(s().machines || []).length ? '' : 'primary', disabled: ok ? '' : 'Answer, or skip', onClick: next })))));
    const f = root.querySelector('.setup-body select, .setup-body input, .setup-body textarea');
    if (f && !root.contains(document.activeElement)) f.focus();
  }
  async function go(k) {
    cur = k;
    if (!t.data) await t.load();
    app.track('first_run_step', k);
    if (k === 'connect') {
      if (!desk) { const r = await app.get('/api/desktop'); desk = r.ok ? r.data : { desktop: false }; }
      if (!found) scan();
    }
    paint();
  }
  go(cur);
}
