// First run: a full-page setup wizard over the app, one question per page, like any app's setup.
// welcome -> about you -> your machine -> your work -> accuracy -> what goes wrong -> sharing ->
// connect your machine -> done. With no machine added, the app opens on the Simulator. Answers are saved as they are given
// (tester intake, settings). Re-runnable from Help; "Add a machine" opens only the connect page.
// The app always starts on the Simulator; a USB machine chosen here restarts the app on it
// (POST /api/desktop/machine), a Haas or LinuxCNC machine is added by address.
import { h, icon } from '../core/dom.js';
import { button, setDisabled } from '../ui/components.js';
import { toast } from '../ui/overlay.js';
import { testerState, OPTIONS, INSTRUMENTS, dataLists, noticeLink } from './firstrun_tester.js';

const PAGES = ['welcome', 'you', 'machine', 'work', 'accuracy', 'measure', 'problem', 'sharing', 'connect', 'done'];
const USB_FW = ['grbl', 'grblhal', 'fluidnc'];

// which way this machine connects, from its controller
export function connectOrder(intake) {
  const c = (intake || {}).controller;
  // a router whose controller is unknown is almost always a USB board (Grbl, grblHAL, FluidNC)
  const unsureRouter = c === 'unknown' && ['router', undefined, null, ''].includes((intake || {}).machine_type);
  const first = c === 'haas' ? 'haas' : c === 'linuxcnc' ? 'lcnc' : USB_FW.includes(c) || !c || unsureRouter ? 'usb' : 'file';
  return [first, ...['usb', 'lcnc', 'haas', 'file'].filter(k => k !== first)];
}

/** a labelled dropdown; '' is "Choose…" */
function select(label, options, value, onChange) {
  const el = h('select', { class: 'setup-in', 'aria-label': label },
    h('option', { value: '' }, 'Choose…'), options.map(([v, l]) => h('option', { value: String(v), selected: String(v) === String(value ?? '') ? '' : null }, l)));
  el.addEventListener('change', () => onChange(el.value));
  return h('label', { class: 'setup-field' }, h('span', {}, label), el);
}
function text(label, value, onChange, { area = false, placeholder = '', onInput = null } = {}) {
  const el = h(area ? 'textarea' : 'input', { class: 'setup-in', rows: area ? '4' : null, maxlength: area ? '600' : '60', placeholder, 'aria-label': label }, area ? (value || '') : null);
  if (!area) el.value = value || '';
  let tm = 0;
  el.addEventListener('input', () => { if (onInput) onInput(el.value); clearTimeout(tm); tm = setTimeout(() => onChange(el.value), 600); });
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
  let cur = step, found = null, scanning = false, desk = null, otherOpen = false, presets = null, notListed = false;
  const bridge = { host: '', port: 7781, code: '', res: null };
  const haas = { host: '', mtc: 8082, mdc: 5051, res: null, busy: false, adding: false };

  const before = new Set((s().machines || []).map(m => m.id));   // the machines there when this opened
  const root = h('div', { class: 'setup', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Set up OtterCNC' });
  layer.append(root);
  async function close() {
    root.remove();
    document.removeEventListener('keydown', onKey, true);
    // nothing added: open on the machine this app's server runs (the Simulator). On a simulator the
    // Simulator stays in the machine list beside a machine added here, so there is a way back to it
    const ms = s().machines || [];
    if (!ms.length || ((app.getState().caps || {}).sim && !ms.some(m => m.connection && m.connection.kind === 'this-server'))) {
      const r = await app.post('/api/studio/machines', { from: 'this-server' });
      if (r.ok) app.set({ settings: r.data });
    }
    if (!s().first_run_done) await app.saveSettings({ first_run_done: true });
    app.reenter();
  }
  function onKey(e) {
    if (e.key === 'Escape' && !app.motionPossible()) { e.preventDefault(); e.stopPropagation(); close(); }
    if (e.key === 'Enter' && e.target.dataset && e.target.dataset.enter === 'own') return;  // the box's own Enter (Haas IP: Check)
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
    machine: machinePage,
    work: () => ['Your work', null, [
      select('What do you mostly make?', OPTIONS.goal, (s().goals || [])[0], v => app.saveSettings({ goals: v ? [v] : [] }).then(paint)),
      select('Main material', OPTIONS.material, (i().materials || [])[0], v => save({ materials: v ? [v] : [] }))]],
    accuracy: () => ['How accurate do your parts need to be?', null, [
      select('Tightest tolerance you hold', [...OPTIONS.tolerance, ...(beginner() || i().tolerance_unsure ? [['unsure', 'Not sure yet']] : [])], i().tolerance_mm ?? (i().tolerance_unsure ? 'unsure' : ''),
        v => save({ tolerance_mm: v && v !== 'unsure' ? +v : null, tolerance_unsure: v === 'unsure' }))]],
    measure: measurePage,
    problem: () => [beginner() ? 'What worries you most?' : 'What goes wrong today?',   // a beginner may not have cut a part yet
      beginner() ? 'About cutting your first parts, or about the machine.' : 'When a part comes out wrong, what is usually the cause?',
      [text('Your answer', problemDraft ?? i().problem, v => t.save({ problem: v }).then(paintActions), { area: true, placeholder: 'One line is enough', onInput: v => { problemDraft = v; paintActions(); } })]],
    sharing: sharingPage,
    connect: connectPage,
    done: () => ['You\'re set up', s().machines && s().machines.length ? `${s().machines.length > 1 ? 'Your machines are' : 'Your machine is'} added. Learn runs short tests to measure ${s().machines.length > 1 ? 'each one' : 'it'}; start there when you\'re at the machine.` : 'OtterCNC opens on the Simulator so you can try everything. Add your machine any time from Machines.',
      (s().machines || []).length ? [h('div', { class: 'setup-list' }, s().machines.map(m => h('div', { class: 'setup-found' },
        h('div', { class: 'grow' }, h('b', {}, m.name || m.id), h('div', { class: 'setup-note' }, 'See what this controller offers and what is turned off')),
        button('Get more from this machine', { onClick: () => app.openGetMore({ machine: m.id }) }))))] : null],
  };
  let problemDraft = null;   // what is typed in the problem box, before it is saved
  let instruments = null;    // the measuring kit as ticked here (the saves catch up in order)
  let instSave = Promise.resolve();
  const beginner = () => i().experience === 'new';
  // presets: the library's machine files (not the generic per-kind templates)
  const CTRL = { grbl: 'grbl', grblhal: 'grblhal', fluidnc: 'fluidnc', linuxcnc: 'linuxcnc', pathpilot: 'linuxcnc', haas: 'haas', fanuc: 'fanuc', siemens: 'siemens', mach3: 'mach', mach4: 'mach', mach: 'mach', centroid: 'centroid' };
  const ctrlOf = c => {
    const s = String(c || '').toLowerCase();
    if (!s) return 'unknown';
    if (s.includes('grblhal')) return 'grblhal';
    const hit = Object.keys(CTRL).find(k => s.includes(k));
    return hit ? CTRL[hit] : 'other';
  };
  function machinePage() {
    const list = (presets || []).filter(p => p.source !== 'template');
    const model = i().machine_model || '';
    const picked = list.find(p => p.name === model);
    const pick = v => {
      if (v === '__other') { notListed = true; save({ machine_model: null }); return; }
      notListed = false;
      const p = list.find(x => x.key === v);
      if (p) save({ machine_model: p.name, machine_type: ['router', 'mill', 'lathe'].includes(p.kind) ? p.kind : 'other', controller: ctrlOf(p.controller) });
      else save({ machine_model: null });
    };
    const own = !list.length || notListed || (!picked && (i().machine_type || i().controller));
    const kinds = { router: 'Routers', mill: 'Mills', lathe: 'Lathes' };
    const groups = Object.entries(kinds).map(([k, l]) => [l, list.filter(p => p.kind === k)]).filter(([, g]) => g.length);
    const modelSel = list.length ? (() => {
      const el = h('select', { class: 'setup-in', 'aria-label': 'Which machine do you have?' }, h('option', { value: '' }, 'Choose…'),
        groups.map(([l, g]) => h('optgroup', { label: l }, g.map(p => h('option', { value: p.key, selected: picked && picked.key === p.key ? '' : null }, p.name)))),
        h('option', { value: '__other', selected: own && !picked ? '' : null }, 'My machine isn\'t listed'));
      el.addEventListener('change', () => pick(el.value));
      return h('label', { class: 'setup-field' }, h('span', {}, 'Which machine do you have?'), el);
    })() : null;
    const ctrlOpts = [...OPTIONS.controller, ['unknown', 'I don\'t know']];
    return ['Your machine', null, [
      modelSel,
      own ? select('Type', OPTIONS.machine, i().machine_type, v => save({ machine_type: v || null })) : null,
      own ? select(beginner() ? 'Controller (if you know it)' : 'Controller', ctrlOpts, i().controller, v => save({ controller: v || null })) : null,
      own && i().controller === 'other' ? text('Which controller?', i().controller_other, v => t.save({ controller_other: v })) : null]];
  }
  // what the person measures with: their own list, Learn's catalog ids among it go to settings
  function measurePage() {
    if (!instruments) instruments = new Set(i().instruments || []);
    const have = instruments;
    // each tick changes the one set at once; the saves go one after another, each sending the set as
    // it is when its turn comes, so quick ticks are never lost to a reply about an older list
    const toggle = (id, on) => {
      if (on) have.add(id); else have.delete(id);
      paintActions();
      instSave = instSave.then(async () => {
        const nx = [...have];
        const probing = [nx.some(x => x === 'spindle_probe' || x === 'touch_plate') ? 'probe' : null, nx.includes('tool_sensor') ? 'tool_setter' : null].filter(Boolean);
        await t.save({ instruments: nx, probing: probing.length ? probing : ['none'] });
        await app.saveSettings({ equipment: nx.filter(x => INSTRUMENTS.learn.includes(x)) });
      }).catch(() => {});
    };
    return ['What do you measure with?', 'Check everything you have. OtterCNC picks tests that use it.', [
      h('div', { class: 'setup-groups' }, INSTRUMENTS.groups.map(([g, items]) => h('div', { class: 'setup-group' }, h('div', { class: 'setup-gl' }, g),
        items.map(([id, label]) => { const cb = h('input', { type: 'checkbox', checked: have.has(id) ? '' : null }); cb.addEventListener('change', () => toggle(id, cb.checked)); return h('label', { class: 'setup-check' }, cb, h('span', {}, label)); }))))]];
  }
  function answered(k) {
    const a = i();
    if (k === 'you') return !!(a.role && a.experience);
    if (k === 'machine') return !!(a.machine_model || (a.machine_type && a.controller));
    if (k === 'measure') return (instruments ? [...instruments] : a.instruments || []).length > 0;
    if (k === 'work') return !!(((s().goals || []).length) && (a.materials || []).length);
    if (k === 'accuracy') return !!a.tolerance_mm || !!a.tolerance_unsure;
    if (k === 'problem') return !!((problemDraft ?? a.problem) || '').trim();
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
        choice('Don\'t share', 'Your data stays on this computer', chosen && !sh.on, () => pick(false))),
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
        : first === 'lcnc' ? 'Run studio-bridge on the LinuxCNC computer: it prints a pairing code.' : 'Start from your machine\'s published specs and measure the rest later.';
    const other = h('details', { class: 'setup-more' }, h('summary', {}, 'Other ways to add a machine'), ...rest.flatMap(k => parts[k](true)));
    if (otherOpen) other.open = true;
    other.addEventListener('toggle', () => { otherOpen = other.open; });
    const added = mine.filter(m => !before.has(m.id));   // only what was added on this page, this time
    return [title, lead, [...parts[first](false), other,
      added.length ? h('div', { class: 'setup-ok' }, icon('check', 14), `Added: ${added.map(m => m.name).join(', ')}`) : null]];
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
    host.addEventListener('input', () => { const had = !!bridge.host; bridge.host = host.value.trim(); if (had !== !!bridge.host) { const b = host.parentElement.querySelector('button'); if (b) setDisabled(b, bridge.host ? '' : 'Enter the computer name or IP address'); } });
    const code = h('input', { class: 'setup-in short', type: 'text', inputmode: 'numeric', maxlength: '7', placeholder: 'Pairing code', value: bridge.code, 'aria-label': 'Pairing code' });
    code.addEventListener('input', () => { bridge.code = code.value.trim(); });
    const nets = ((found && found.network && found.network.bridges) || []).map(b => {
      const has = mine.some(m => m.connection.kind === 'linuxcnc' && m.connection.host === b.host && m.connection.port_number === b.port);
      return h('div', { class: 'setup-found' }, icon('machine', 18), h('div', { class: 'grow' }, h('b', {}, `LinuxCNC: ${b.name || b.host}`), h('div', { class: 'setup-note' }, `${b.host}:${b.port}`)),
        has ? h('span', { class: 'badge ok' }, 'added') : button('Use this', { onClick: () => { Object.assign(bridge, { host: b.host, port: b.port, res: { ok: true } }); paint(); } }));
    });
    return [head ? h('h3', { class: 'setup-sub' }, 'LinuxCNC') : null, nets.length ? h('div', { class: 'setup-list' }, nets) : null,
      h('div', { class: 'setup-row' }, host, button('Check', { disabled: bridge.host ? '' : 'Enter the computer name or IP address', onClick: async () => { const r = await app.post('/api/discover/bridge', { host: bridge.host, port: bridge.port }); bridge.res = r.ok ? r.data : { ok: false, error: r.error }; paint(); } })),
      bridge.res ? (bridge.res.ok ? h('div', { class: 'setup-row' }, code, button('Pair and add', { kind: 'primary', onClick: () => add({ from: 'bridge', host: bridge.host, port_number: bridge.port, code: bridge.code }, `LinuxCNC on ${bridge.host}`) }))
        : h('div', { class: 'setup-note bad' }, bridge.res.error)) : null];
  }
  function haasSection(mine, head) {
    const sim = found && found.haas_sim;
    if (sim && !haas.host) Object.assign(haas, { host: sim.host, mtc: sim.mtc_port, mdc: sim.mdc_port });
    const host = h('input', { class: 'setup-in', type: 'text', placeholder: 'IP address (Settings > Network on the control)', value: haas.host, 'aria-label': 'Haas IP address', 'data-enter': 'own' });
    const res = haas.res;
    const hasM = mine.find(m => m.connection.kind === 'haas' && m.connection.host === haas.host);
    const has = !!hasM;
    const addIt = async () => {
      haas.adding = true; paint();
      const r = await app.post('/api/haas/add', { host: haas.host, mtc_port: haas.mtc, mdc_port: haas.mdc });
      haas.adding = false;
      if (!r.ok) { toast(r.error, 'bad', { title: 'Add Haas' }); paint(); return; }
      await app.reloadSettings();
      const f = r.data.found || {};
      toast(`${r.data.updated ? `Updated ${r.data.name}` : `Added ${r.data.name}`}: read ${r.data.tools} tools from the control${f.mtconnect ? '' : '. MTConnect does not answer, so position and program are not shown'}`, f.mtconnect ? 'ok' : 'warn');
      paint();
    };
    const checkIt = async () => {
      if (!haas.host || haas.busy) return;
      haas.busy = true; paint();
      const r = await app.post('/api/haas/probe', { host: haas.host, mtc_port: haas.mtc, mdc_port: haas.mdc });
      haas.busy = false; haas.res = r.ok ? r.data : { ok: false, message: r.error }; paint();
    };
    const check = button(haas.busy ? 'Checking…' : 'Check', { kind: res && res.ok ? '' : 'primary', disabled: haas.host ? (haas.busy || haas.adding ? 'Checking' : '') : 'Enter the IP address', onClick: checkIt });
    const out = res && res.ok ? h('div', { class: 'setup-found' }, icon('machine', 18), h('div', { class: 'grow' }, h('b', {}, `Haas ${(res.identity || {}).model || ''}`), h('div', { class: 'setup-note' }, res.mtconnect && res.mdc ? 'Found: read only' : `Found over ${res.mtconnect ? 'MTConnect' : 'MDC'} only: ${res.mtconnect ? 'MDC' : 'MTConnect'} on port ${res.mtconnect ? haas.mdc : haas.mtc} does not answer. Read only`),
      hasM ? h('button', { class: 'setup-skip', type: 'button', style: { padding: '4px 0', color: 'var(--accent)' }, 'data-tip': 'What this Haas offers, what is turned off, and how to turn it on', onclick: () => app.openGetMore({ machine: hasM.id }) }, 'Get more from this machine') : null),
      has ? h('span', { class: 'row' }, h('span', { class: 'badge ok' }, 'added'), button(haas.adding ? 'Saving…' : 'Use these ports', { disabled: haas.adding ? 'Saving' : '', tip: 'Keep this address and these ports for the Haas already added', onClick: addIt }))
        : button(haas.adding ? 'Adding…' : 'Add', { kind: 'primary', disabled: haas.adding ? 'Adding' : '', onClick: addIt }))
      : res ? h('div', { class: 'setup-note bad' }, res.message) : null;
    // typing changes only the button and drops the old answer; no repaint, so the box keeps focus
    host.addEventListener('input', () => { haas.host = host.value.trim(); haas.res = null; setDisabled(check, haas.host ? '' : 'Enter the IP address'); if (out) out.remove(); });
    host.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); checkIt(); } });
    const port = (k, label, tip) => {
      const el = h('input', { class: 'setup-in', type: 'text', inputmode: 'numeric', value: String(haas[k]), maxlength: '5', 'aria-label': label, style: { width: '80px' } });
      // a changed port drops the old answer and its Add: the new port must be checked (haas N4)
      el.addEventListener('input', () => { const v = Number(el.value); if (Number.isInteger(v) && v > 0 && v < 65536 && v !== haas[k]) { haas[k] = v; haas.res = null; if (out) out.remove(); check.classList.add('primary'); } });
      return h('label', { class: 'setup-note', style: { display: 'inline-flex', gap: '6px', alignItems: 'center', whiteSpace: 'nowrap' }, 'data-tip': tip }, label, el);
    };
    return [head ? h('h3', { class: 'setup-sub' }, 'Haas') : null,
      h('div', { class: 'setup-row' }, host, check),
      h('div', { class: 'setup-row' }, port('mtc', 'MTConnect port', 'Settings > Network > MTConnect on the control'), port('mdc', 'MDC port', 'Setting 143 on the control')),
      out];
  }
  function fileSection() {
    const kind = { router: 'router', mill: 'mill', lathe: 'lathe' }[i().machine_type] || 'router';
    const list = (presets || []).filter(p => p.source !== 'template');
    const picked = list.find(p => p.name === i().machine_model);
    let key = picked ? picked.key : '';
    const sel = h('select', { class: 'setup-in', 'aria-label': 'Machine preset' }, h('option', { value: '' }, `Generic ${kind}`),
      list.map(p => h('option', { value: p.key, selected: p.key === key ? '' : null }, p.name)));
    sel.addEventListener('change', () => { key = sel.value; });
    return [h('h3', { class: 'setup-sub' }, 'Without a connection'), h('div', { class: 'setup-row' }, sel,
      button('Add', { icon: 'plus', onClick: () => {
        const p = list.find(x => x.key === key);
        if (p && (s().machines || []).some(m => m.name === p.name)) { toast(`${p.name} is already in your machines.`, 'info', { title: 'Add a machine' }); return; }
        add({ from: 'library', key: p ? p.key : `template-${kind}` }, p ? p.name : `a ${kind}`);
      } }),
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
  /** Back, Skip and Continue: they follow the answer as it is typed or ticked (no full repaint) */
  function actionsRow() {
    const k = PAGES.indexOf(cur);
    const last = only || cur === 'done';
    const ok = answered(cur);
    return h('div', { class: 'setup-actions' },
      !only && k > 0 && cur !== 'done' ? button('Back', { onClick: () => go(PAGES[k - 1]) }) : h('span'),
      h('span', { class: 'grow' }),
      !last && cur !== 'welcome' && !ok ? h('button', { class: 'setup-skip', type: 'button', onclick: next }, 'Skip') : null,
      button(cur === 'welcome' ? 'Get started' : cur === 'done' ? 'Open OtterCNC' : cur === 'connect' && !(s().machines || []).length ? 'Skip for now' : last ? 'Done' : 'Continue', { kind: cur === 'connect' && !(s().machines || []).length ? '' : 'primary', disabled: ok ? '' : 'Answer, or skip', onClick: next }));
  }
  function paintActions() {
    const row = root.querySelector('.setup-actions');
    if (row) row.replaceWith(actionsRow());
  }
  function paint() {
    const k = PAGES.indexOf(cur);
    const [title, lead, body] = page[cur]();
    const n = PAGES.length - 2;  // welcome and done are not numbered
    root.replaceChildren(...[   // (replaceChildren writes a null as the text "null")
      h('header', { class: 'setup-top' }, h('img', { src: 'img/ottercnc.png', alt: '', width: '28', height: '28' }), h('b', {}, 'OtterCNC'),
        h('span', { class: 'grow' }),
        !only && k > 0 && cur !== 'done' ? h('span', { class: 'setup-count' }, `Step ${k} of ${n}`) : null,
        h('button', { class: 'setup-x', type: 'button', 'aria-label': 'Close setup', 'data-tip': 'Close (Help > First-time setup opens it again)', onclick: close }, icon('close', 16))),
      ...(only ? [] : [h('div', { class: 'setup-bar' }, h('i', { style: { width: `${Math.round(100 * k / (PAGES.length - 1))}%` } }))]),  // replaceChildren writes a null as "null"
      h('main', { class: 'setup-main' }, h('div', { class: 'setup-col' },
        cur === 'welcome' || cur === 'done' ? h('img', { class: 'setup-logo', src: 'img/ottercnc.png', alt: '' }) : null,
        h('h1', {}, title), lead ? h('p', { class: 'setup-lead' }, lead) : null,
        body ? h('div', { class: 'setup-body' }, body) : null,
        actionsRow()))].filter(Boolean));
    const f = root.querySelector('.setup-body select, .setup-body input, .setup-body textarea');
    if (f && !root.contains(document.activeElement)) f.focus();
  }
  async function go(k) {
    cur = k;
    if (!t.data) await t.load();
    if (!presets) { const r = await app.get('/api/studio/library'); presets = r.ok ? (r.data.profiles || []) : []; }
    app.track('first_run_step', k);
    if (k === 'connect') {
      if (!desk) { const r = await app.get('/api/desktop'); desk = r.ok ? r.data : { desktop: false }; }
      if (!found) scan();
    }
    paint();
  }
  go(cur);
}
