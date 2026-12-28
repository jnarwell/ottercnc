// The machine pages every setup shares (first run, Add a machine, Connect on a machine that has
// no link yet): which machine it is (a picture grid, Apple's region page drawn as tiles), bringing a
// profile over (Migration Assistant), and connecting it (the Wi-Fi page: what was found on USB and on
// the network, the simulator, or "not connected yet"), then the one page that does it.
//
//   machinePages(app, ctx) -> [step...]     ctx = { library, desk, caps, existing? }
//
// State keys: machine (preset key | template-<kind> | 'import'), cfg_size / cfg_spindle / cfg_addons
// (the model's configuration, configPages), connect ('usb:<port>' | 'lcnc:<host>:<port>'
// | 'haas' | 'lcnc' | 'sim' | 'later'), host, code, found (GET /api/discover), and what the link page
// did: added (machine id), addedName, linked ('usb' | 'sim' | 'haas' | 'lcnc' | 'later' | 'restart').
import { plainError } from '../core/humane.js';

// the presets' short names come with the library (GET /api/studio/library: short, sub); the file's
// own name carries the maker and the controller and is the fallback, without its brackets
const shortOf = p => (p ? p.short || String(p.name).replace(/\s*\(.*\)\s*/g, ' ').trim() : '');
const KIND_ICON = { router: 'fc-router', mill: 'fc-mill', lathe: 'fc-lathe' };
const KIND_WORD = { router: 'router', mill: 'mill', lathe: 'lathe' };
const FW = { grblhal: 'grblHAL', fluidnc: 'FluidNC', grbl: 'Grbl' };

/** the machine grid: the presets, then "another router / mill / lathe", then a profile file. A
 *  preset with configurations is shown by its model ("Shapeoko 4"); its size comes on the next page */
export function machineOptions(library) {
  const lib = (library || []).filter(p => KIND_ICON[p.kind]);
  const presets = lib.filter(p => p.source !== 'template').map(p => {
    const title = p.model || shortOf(p), sub = p.sub || '';
    return { value: p.key, title, sub, icon: KIND_ICON[p.kind] };
  });
  const generic = ['router', 'mill', 'lathe'].map(k => lib.find(p => p.key === `template-${k}`)).filter(Boolean)
    .map(p => ({ value: p.key, title: `Another ${KIND_WORD[p.kind]}`, sub: 'Typical values', icon: KIND_ICON[p.kind] }));
  return [...presets, ...generic, { value: 'import', title: 'From a profile file', sub: 'Exported from OtterCNC', icon: 'fl-arrow-import' }];
}

// ------------------------------------------------------------------ configuration (size, spindle, add-ons)
// A preset's configure block (GET /api/studio/library: configure.axes, studioapi/configure.py): one
// page per axis that varies for the chosen model, answers kept as state cfg_<axis>.
export const AXES = ['size', 'spindle', 'addons'];
// each page's title and its one sentence (a library file may word its own)
const AXIS_WORDS = {
  size: ['Which size is it?', 'Its travel comes from the size; each bed is drawn to the same scale.'],
  spindle: ['Which spindle does it have?', 'Its speed range and power set the speeds plans may use.'],
  addons: ['What else is fitted?', 'A tool setter or probe is recorded on the machine and added to your shop.'],
};
export const cfgKey = k => `cfg_${k}`;
const axisOf = (pre, k) => ((pre && pre.configure && pre.configure.axes) || []).find(a => a.key === k) || null;
const onlyOf = a => new Set(a.options.filter(o => o.only).map(o => o.value));
/** the answers so far as the server's config ({size: 'xl', spindle: 'ccr', addons: ['bitsetter']}) */
export function configOf(pre, s) {
  if (!pre || !pre.configure) return null;
  const out = {};
  for (const a of pre.configure.axes) {
    const v = s[cfgKey(a.key)];
    if (v == null || !axisShown(pre, a.key, s)) continue;   // an axis with one option: the server fills it
    if (a.multi) { if (Array.isArray(v)) { const ok = new Set(axisOptions(pre, a.key, s).map(o => o.value)); out[a.key] = v.filter(x => ok.has(x) && !onlyOf(a).has(x)); } }
    else if (axisOptions(pre, a.key, s).some(o => o.value === v)) out[a.key] = v;
  }
  return out;
}
const answersBefore = (pre, k, s) => {
  const before = {};
  for (const b of pre.configure.axes) { if (b.key === k) break; before[b.key] = s[cfgKey(b.key)]; }
  return before;
};
const matches = (when, before) => Object.entries(when || {}).every(([ak, allowed]) => allowed.includes(before[ak]));
/** an axis's options for the answers so far (a spindle sold only with some sizes) */
export function axisOptions(pre, k, s) {
  const a = axisOf(pre, k);
  if (!a) return [];
  const before = answersBefore(pre, k, s);
  return a.options.filter(o => matches(o.when, before));
}
/** the manufacturer's standard for the answers so far (defaults_when, then default), or null */
export function axisDefault(pre, k, s) {
  const a = axisOf(pre, k);
  if (!a) return null;
  const before = answersBefore(pre, k, s);
  const d = (a.defaults_when || []).find(x => matches(x.when, before));
  return d ? d.value : a.default ?? null;
}
/** the page for this axis is shown: the model has it and more than one option to choose from */
export const axisShown = (pre, k, s) => axisOptions(pre, k, s).length > 1;
/** the machine's name for the answers: the size's short name ("Shapeoko 4 XXL"), else the preset's */
export function configuredShort(pre, s) {
  const a = axisOf(pre, 'size');
  const o = a && a.options.find(x => x.value === s[cfgKey('size')]);
  return (o && o.short) || shortOf(pre);
}
/** the configuration pages, for whichever model state.machine names (library rows by key) */
/** a size tile's second line: its bed in the person's units, then any note the maker's spec carries
 *  past the dimensions ("Serial ML, from Dec 2025", "R8"), so every size reads the same way */
export function sizeSub(o, units = 'mm') {
  const f = o.footprint_mm;
  const note = String(o.sub || '').replace(/^[\d.]+\s*"?\s*x\s*[\d.]+\s*"?(\s*x\s*[\d.]+\s*"?)?\s*(mm|in)?\s*,?\s*/, '');
  if (!Array.isArray(f)) return o.sub || '';
  const n = v => (units === 'in' ? String(Math.round(v / 25.4 * 10) / 10) : String(Math.round(v)));
  const dims = `${n(f[0])} x ${n(f[1])} ${units === 'in' ? 'in' : 'mm'}`;
  return note ? `${dims}, ${note}` : dims;
}

export function configPages(presetOf, units = () => 'mm') {
  return AXES.map(k => ({
    id: `cfg-${k}`,
    title: s => (axisOf(presetOf(s), k) || {}).title || AXIS_WORDS[k][0],
    line: s => (axisOf(presetOf(s), k) || {}).line || AXIS_WORDS[k][1],
    when: s => axisShown(presetOf(s), k, s),
    enter(c) {   // the manufacturer's single standard comes chosen; nothing is chosen where they offer a choice
      const pre = presetOf(c.state), a = axisOf(pre, k), cur = c.state[cfgKey(k)];
      if (!a) return;
      const vals = axisOptions(pre, k, c.state).map(o => o.value);
      const d = axisDefault(pre, k, c.state);
      if (a.multi) { if (!Array.isArray(cur) || cur.some(v => !vals.includes(v))) c.set({ [cfgKey(k)]: Array.isArray(d) ? d.filter(v => vals.includes(v)) : [] }); return; }
      if (!vals.includes(cur)) c.set({ [cfgKey(k)]: d != null && vals.includes(d) ? d : null });
    },
    body: k === 'addons'
      ? { type: 'tiles', key: cfgKey(k), options: s => axisOptions(presetOf(s), k, s).map(o => ({ value: o.value, title: o.title, sub: o.sub, icon: o.icon, only: o.only })) }
      : { type: 'choice', key: cfgKey(k), grid: k === 'size',
        options: s => axisOptions(presetOf(s), k, s).map(o => ({ value: o.value, title: o.title, sub: k === 'size' ? sizeSub(o, units()) : o.sub, icon: o.icon, footprint: o.footprint_mm })) },
  }));
}

/** the chosen preset's library row (null for a profile file) */
export function presetOf(library, key) { return (library || []).find(p => p.key === key) || null; }

/** how this machine is most likely reached: a Haas over the network, PathPilot or LinuxCNC through
 *  studio-bridge, Onefinity's own controllers not at all (files at the machine, no G-code link),
 *  anything else (Grbl, grblHAL, FluidNC, unknown) over USB */
export function linkFirst(preset) {
  const c = String((preset && preset.controller) || '').toLowerCase();
  if (c.includes('haas')) return 'haas';
  if (c.includes('pathpilot') || c.includes('linuxcnc')) return 'lcnc';
  if (c.startsWith('onefinity controller') || c.startsWith('redline')) return 'none';
  return 'usb';
}

/** the simulator can be built as this pick: a library preset (not a template or a profile file) */
export const simulates = preset => !!(preset && preset.key && preset.source !== 'template');

/** the connect page's list, from what the scan found and what this app can run */
export function connectOptions(state, { caps = {}, desk = {}, preset = null, existing = null } = {}) {
  const f = state.found || null;
  const usb = ((f && f.serial) || []).map(p => {
    const fw = FW[p.family] || 'Grbl';
    return p.status === 'found'
      ? { value: `usb:${p.device}`, title: `${fw}${p.version ? ` ${p.version}` : ''} on USB`, sub: p.device, icon: 'fl-plug-connected' }
      : { note: true, value: `usb-note:${p.device}`, title: p.device, sub: plainError(p.why || p.error || p.status) || 'Not a machine OtterCNC knows' };
  });
  if (!usb.some(o => !o.note)) usb.push({ note: true, value: 'usb-none', spin: !f, icon: f ? 'fl-plug-connected' : null,
    title: f ? 'No machine on USB yet' : 'Looking for machines on USB…', sub: f ? 'Plug the controller in and turn it on; it shows here.' : '' });
  const bridges = ((f && f.network && f.network.bridges) || []).map(b => ({ value: `lcnc:${b.host}:${b.port}`, title: `LinuxCNC: ${b.name || b.host}`, sub: `${b.host}:${b.port}`, icon: 'fl-globe' }));
  const haas = { value: 'haas', title: 'A Haas on the network', sub: 'By its IP address; OtterCNC only reads it', icon: 'fc-mill' };
  const lcnc = { value: 'lcnc', title: 'On the network, through LinuxCNC', sub: 'Through studio-bridge on its computer', icon: 'fl-globe' };
  const simOk = !!caps.sim || (!!desk.desktop && desk.machine !== 'simulator');
  // the simulator is built as the machine picked on the grid (a preset), else the Shapeoko 4 XL
  const simName = simulates(preset) ? (state && preset ? configuredShort(preset, state) : shortOf(preset)) : 'Shapeoko 4 XL';
  const sim = simOk ? [{ value: 'sim', title: 'The simulator', sub: `A simulated ${simName} on this computer; nothing real moves`, icon: 'fl-desktop' }] : [];
  const first = linkFirst(existing || preset);
  const later = existing ? [] : [{ value: 'later', title: first === 'none' ? 'Add it without a connection' : 'Not connected yet',
    sub: first === 'none' ? 'Plan parts for it on this computer' : 'Connect it from Control when you are at the machine', icon: 'fl-info' }];
  // a Haas is reached over the network only: USB, LinuxCNC and the router simulator are not ways to it
  if (first === 'haas') return [haas, ...later];
  // no link to this controller: the simulator, or a controller fitted in its place once one is found
  if (first === 'none') {
    const fitted = [...usb.filter(o => !o.note), ...bridges];
    return [...(fitted.length ? fitted : [{ note: true, value: 'no-link', title: 'No connection to this controller yet', sub: 'If you fitted a USB controller instead, plug it in; it shows here.', icon: 'fl-plug-connected' }]), ...sim, ...later];
  }
  // only the ways this machine has (Jamie, build 38): a Grbl-family controller is on USB; one whose
  // controller is not known may also be LinuxCNC. A Haas has its own tile, so it is never a second
  // network choice here. A bridge the scan found is always offered: something fitted there answers.
  const known = /grbl|fluidnc|carbide|openbuilds|smoothie/i.test(String((existing || preset || {}).controller || ''));
  const net = [...bridges, ...(first === 'usb' && known ? [] : [lcnc])];
  const body = first === 'usb' ? [...usb, ...net] : [...net, ...usb];
  return [...body, ...sim, ...later];
}

const sentence = s => { const t = String(s || '').trim(); return t && !/[.!?]$/.test(t) ? `${t}.` : t; };
const fail = msg => { throw new Error(sentence(plainError(msg))); };

/** open the file picker (the Continue press that opened this page is the person's click) */
function pickFile(signal) {
  return new Promise((res, rej) => {
    const inp = document.createElement('input');
    inp.type = 'file'; inp.accept = '.json,application/json'; inp.style.display = 'none';
    const done = () => inp.remove();
    inp.addEventListener('change', () => { const f = inp.files[0]; done(); if (f) res(f); else rej(new Error('No file chosen.')); });
    inp.addEventListener('cancel', () => { done(); rej(new Error('No file chosen.')); });
    if (signal) signal.addEventListener('abort', () => { done(); rej(new Error('stopped')); }, { once: true });
    document.body.append(inp);
    inp.click();
  });
}

export function machinePages(app, ctx) {
  const { library, caps = {}, desk = {}, existing = null } = ctx;
  const preset = s => presetOf(library, s.machine);
  const kindOf = s => (existing && existing.kind) || (preset(s) || {}).kind || s.importedKind || 'router';
  const nameOf = s => s.addedName || (existing && existing.name) || configuredShort(preset(s), s) || 'your machine';
  const settings = () => app.settings() || {};
  const replaceEntry = async (id, conn) => {   // a machine already in the list gets its link (no second copy)
    const ms = (settings().machines || []).map(m => (m.id === id ? { ...m, connection: conn } : m));
    const r = await app.saveSettings({ machines: ms, active_machine: id });
    if (!r.ok) fail(r.error);
  };
  const dropEntry = async id => {   // the placeholder a read-from-the-control machine replaces
    if (!id) return;
    const ms = (settings().machines || []).filter(m => m.id !== id);
    await app.saveSettings({ machines: ms });
  };
  const target = s => (existing && existing.id) || s.importedId || null;   // a machine already added (Connect, or a file)

  async function link(c) {
    const s = c.state, k = s.connect || 'later';
    if (k.startsWith('usb:')) {
      const port = k.slice(4);
      const p = ((s.found && s.found.serial) || []).find(x => x.device === port) || {};
      if (desk.desktop) {   // the app restarts on the USB machine (it opens the port itself)
        await app.saveSettings({ first_run_done: true });
        const r = await app.post('/api/desktop/machine', { machine: 'usb' });
        if (!r.ok) fail(r.error);
        c.set({ linked: 'restart' });
        return;
      }
      const conn = { kind: 'serial', port, firmware: p.family || 'grbl' };
      if (target(s)) { await replaceEntry(target(s), conn); c.set({ added: target(s), linked: 'usb' }); return; }
      const pre = preset(s);
      const r = await app.post('/api/studio/machines', { from: 'serial', name: pre ? configuredShort(pre, s) : `${FW[p.family] || 'Grbl'} machine`,
        kind: kindOf(s), port, firmware: p.family || 'grbl', ...(pre && pre.source !== 'template' ? { key: pre.key, config: configOf(pre, s) } : {}) });
      if (!r.ok) fail(r.error);
      app.set({ settings: r.data });
      await app.saveSettings({ active_machine: r.data.added });
      c.set({ added: r.data.added, addedName: (r.data.names || {})[r.data.added], linked: 'usb' });
      return;
    }
    if (k === 'sim') {
      if (!caps.sim) {   // the app restarts on its simulator
        const r = await app.post('/api/desktop/machine', { machine: 'simulator' });
        if (!r.ok) fail(r.error);
        c.set({ linked: 'restart' });
        return;
      }
      const pre = preset(s);
      if (simulates(pre)) {   // the simulator becomes the machine picked on the grid, in its size
        c.say(`Building the simulator as a ${configuredShort(pre, s)}…`);
        // a different simulated machine is a new board: let go of the old one first
        if ((app.getState().twin || {}).connected) await app.post('/api/disconnect', {});
        const sw = await app.post('/api/sim/machine', { preset: pre.key, config: configOf(pre, s) });
        if (!sw.ok) fail(sw.error);
      }
      c.say('Adding the simulator…');
      const r = await app.post('/api/studio/machines', { from: 'this-server' });
      if (!r.ok) fail(r.error);
      app.set({ settings: r.data });
      // a machine chosen on the grid that the simulator is not (a template) is kept too, not
      // connected yet, so the answer is not lost
      if (pre && !simulates(pre) && !existing && !s.importedId && !(r.data.machines || []).some(m => m.name === pre.name || m.name === configuredShort(pre, s))) {
        const r2 = await app.post('/api/studio/machines', { from: 'library', key: pre.key, name: configuredShort(pre, s), config: configOf(pre, s) });
        if (r2.ok) { app.set({ settings: r2.data }); c.set({ kept: configuredShort(pre, s) }); }
      }
      await app.saveSettings({ active_machine: r.data.added });
      c.say('Connecting to the simulator…');
      const cn = await app.post('/api/connect', {});
      if (!cn.ok && !/already connected/i.test(cn.error || '')) fail(cn.error);
      app.kick();
      c.set({ added: r.data.added, addedName: (r.data.names || {})[r.data.added], linked: 'sim' });
      return;
    }
    if (k === 'haas') {
      const host = String(s.host || '').trim();
      const hs = (s.found && s.found.haas_sim) || {};
      const ports = host === hs.host ? { mtc_port: hs.mtc_port, mdc_port: hs.mdc_port } : { mtc_port: 8082, mdc_port: 5051 };
      c.say(`Looking for the Haas at ${host}…`);
      const pr = await app.post('/api/haas/probe', { host, ...ports });
      if (!pr.ok) fail(pr.error);
      if (!pr.data.ok) fail(pr.data.message);
      c.say('Reading the control…');
      const r = await app.post('/api/haas/add', { host, ...ports });
      if (!r.ok) fail(r.error);
      await app.reloadSettings();
      if (target(s) && target(s) !== r.data.machine) await dropEntry(target(s));
      const id = r.data.machine || r.data.id || ((settings().machines || []).find(m => m.connection && m.connection.kind === 'haas' && m.connection.host === host) || {}).id;
      if (id) await app.saveSettings({ active_machine: id });
      c.set({ added: id, addedName: r.data.name, linked: 'haas' });
      return;
    }
    if (k === 'lcnc' || k.startsWith('lcnc:')) {
      const [host, port] = k === 'lcnc' ? [String(s.host || '').trim(), 7781] : [k.split(':')[1], +k.split(':')[2]];
      c.say(`Looking for studio-bridge at ${host}…`);
      const ck = await app.post('/api/discover/bridge', { host, port });
      if (!ck.ok) fail(ck.error);
      if (!ck.data.ok) fail(ck.data.error);
      c.say('Pairing…');
      const r = await app.post('/api/studio/machines', { from: 'bridge', host, port_number: port, code: String(s.code || '').trim() });
      if (!r.ok) fail(r.error);
      app.set({ settings: r.data });
      if (target(s)) await dropEntry(target(s));
      await app.saveSettings({ active_machine: r.data.added });
      c.set({ added: r.data.added, addedName: (r.data.names || {})[r.data.added], linked: 'lcnc' });
      return;
    }
    // not connected yet: the machine is added from its published specs, Connect finds it later. It
    // becomes the machine Control drives only when Control has no connected machine now: adding one
    // for later must not take Control away from the machine in front of you
    const activeLinked = () => { const st = settings(); const m = (st.machines || []).find(x => x.id === st.active_machine); return !!(m && m.connection && m.connection.kind !== 'profile-only'); };
    const makeActive = id => (activeLinked() ? null : app.saveSettings({ active_machine: id }));
    if (s.importedId) { await makeActive(s.importedId); c.set({ added: s.importedId, linked: 'later' }); return; }
    const pre = preset(s);
    if (!pre) { c.set({ linked: 'none' }); return; }
    const later = linkFirst(pre) === 'none' ? 'nolink' : 'later';
    const have = (settings().machines || []).find(m => m.name === pre.name || m.name === configuredShort(pre, s));
    if (have) { await makeActive(have.id); c.set({ added: have.id, addedName: have.name, linked: later }); return; }
    const r = await app.post('/api/studio/machines', { from: 'library', key: pre.key, name: configuredShort(pre, s), config: configOf(pre, s) });
    if (!r.ok) fail(r.error);
    app.set({ settings: r.data });
    await makeActive(r.data.added);
    c.set({ added: r.data.added, addedName: (r.data.names || {})[r.data.added], linked: later });
  }

  const netKind = s => (s.connect === 'haas' ? 'haas' : s.connect === 'lcnc' ? 'lcnc' : null);
  return [
    { id: 'machine', title: 'What machine do you have?', line: 'OtterCNC starts from its published specs and measures the rest with you.',
      when: () => !existing,
      body: { type: 'choice', grid: true, key: 'machine', options: machineOptions(library) } },
    ...configPages(s => (existing ? null : preset(s)), () => (app.units ? app.units() : 'mm')),
    { id: 'import', title: 'Bring over a machine profile', line: 'Choose the profile or bundle file you exported from OtterCNC on another computer.',
      when: s => !existing && s.machine === 'import',
      visual: { icon: 'fl-arrow-import' },
      action: { kind: 'run', working: 'Choose the file…', done: 'Added.', stoppedText: 'Stopped: nothing was added.',
        async run(c) {
          const f = await pickFile(c.signal);
          let data;
          try { data = JSON.parse(await f.text()); } catch { fail(`${f.name} is not a profile file`); }
          c.say(`Adding ${f.name}…`);
          const r = await app.post('/api/studio/machines', { from: 'file', file: data });
          if (!r.ok) fail(r.error);
          app.set({ settings: r.data });
          const id = r.data.added || (r.data.added_all || [])[0] || (r.data.already_here || [])[0];
          const prof = id ? await app.get(`/api/learn/${id}/profile`) : { ok: false };
          c.set({ importedId: id, addedName: (r.data.names || {})[id] || id, importedKind: prof.ok ? prof.data.kind : 'router' });
        } } },
    { id: 'connect', title: s => (existing ? `Connect ${existing.name}` : 'Connect your machine'),
      line: s => ({ haas: 'OtterCNC reads a Haas over the network; choose how it reaches yours.',
        none: existing ? 'OtterCNC cannot connect to Onefinity\'s own controller yet.'
          : 'OtterCNC cannot connect to Onefinity\'s own controller yet; you can still try the machine in the simulator.' }[linkFirst(existing || preset(s))]
        || 'Plug the controller in over USB and turn it on, or choose another way to reach it.'),
      enter(c) {   // scan now and every few seconds while the page is open, as the Wi-Fi page does
        let stop = false, t = 0;
        const scan = async () => {
          const r = await app.get('/api/discover');
          if (stop) return;
          c.set({ found: r.ok ? r.data : { serial: [], error: r.error } });
          t = setTimeout(scan, 3000);
        };
        scan();
        return () => { stop = true; clearTimeout(t); };
      },
      body: { type: 'choice', key: 'connect', options: s => connectOptions(s, { caps, desk, preset: preset(s), existing }) } },
    { id: 'address', title: s => (netKind(s) === 'haas' ? 'What is the Haas\'s address?' : 'What is the LinuxCNC computer\'s address?'),
      line: s => (netKind(s) === 'haas' ? 'On the control, SETTING > Network shows its IP address.' : 'Its name or IP address; studio-bridge prints it when it starts.'),
      when: s => !!netKind(s),
      enter(c) {   // the simulated Haas's address, when this app runs one
        const hs = c.state.found && c.state.found.haas_sim;
        if (netKind(c.state) === 'haas' && hs && !c.state.host) c.set({ host: hs.host });
      },
      body: { type: 'field', key: 'host', placeholder: '192.168.1.20' } },
    { id: 'code', title: 'Type the pairing code', line: 'studio-bridge shows a six-digit code on the LinuxCNC computer.',
      when: s => s.connect === 'lcnc' || String(s.connect || '').startsWith('lcnc:'),
      body: { type: 'field', key: 'code', placeholder: '123456' } },
    { id: 'link', title: s => ({ sim: 'Connecting the simulator', haas: 'Reading the Haas', lcnc: 'Pairing with LinuxCNC', later: 'Adding your machine' }[netKind(s) || s.connect]
        || (String(s.connect).startsWith('usb:') ? 'Connecting over USB' : String(s.connect).startsWith('lcnc:') ? 'Pairing with LinuxCNC' : 'Adding your machine')),
      line: s => (s.connect === 'later' ? 'It starts from typical values until it is connected and measured.' : 'This takes a few seconds; nothing on the machine moves.'),
      when: s => !(s.connect === 'later' && !preset(s) && !s.importedId),
      visual: { icon: 'fl-plug-connected' },
      action: { kind: 'run', working: 'Working…', done: 'Done.', run: link } },
  ];
}

/** the last page's sentence: what is connected now, and what to do next */
export function linkedLine(s, name) {
  const kept = s.kept ? `; ${s.kept} is added too, not connected yet` : '';
  switch (s.linked) {
    case 'sim': return `The simulator is connected and ready to try${kept}.`;
    case 'usb': return `${name} is added on ${String(s.connect || '').slice(4)}; press Connect in Control when it is on.`;
    case 'haas': return `${name} is connected; OtterCNC reads it and never moves it.`;
    case 'lcnc': return `${name} is paired through studio-bridge.`;
    case 'later': return `${name} is added; press Connect in Control when you are at the machine.`;
    case 'nolink': return `${name} is added; plan its parts here, or try it in the simulator.`;
    case 'restart': return 'OtterCNC restarts on the machine you chose.';
    default: return 'Add your machine any time from Machines.';
  }
}

/** the answer to Change configuration, in a sentence: what was set, and what was kept */
export function configuredLine(r) {
  if (!r) return '';
  const n = (r.changed || []).length;
  const set = n ? `${n} value${n === 1 ? '' : 's'} set from the published specs` : 'Nothing to change: it already matched';
  const kept = (r.kept || []).length ? `; measured ${r.kept.map(k => KEY_WORDS[k] || k.replace(/_/g, ' ')).join(', ')} kept` : '';
  return `${set}${kept}.`;
}
const KEY_WORDS = { travel_x_mm: 'travel X', travel_y_mm: 'travel Y', travel_z_mm: 'travel Z', spindle_max_rpm: 'top speed',
  spindle_power_w: 'spindle power', spindle_dial_rpm: 'dial speeds', max_rate_x_mm_min: 'rapid X', max_rate_y_mm_min: 'rapid Y', max_rate_z_mm_min: 'rapid Z' };

/** Change configuration on a machine already added: its model (the presets of its kind that have
 *  configurations), the size, spindle and add-on pages, then the values are written */
export function configureFlow(app, { library, current, machine }) {
  const lib = (library || []).filter(p => p.configure && (current.configurable || []).includes(p.key));
  const pre = s => presetOf(lib, s.machine);
  const state = { machine: lib.some(p => p.key === current.key) ? current.key : lib.length === 1 ? lib[0].key : null };
  for (const [k, v] of Object.entries(current.choice || {})) state[cfgKey(k)] = v;
  return {
    id: 'configure', title: `Configure ${machine.name}`, state,
    steps: [
      { id: 'machine', title: 'Which model is it?', line: 'Its size, spindle and add-ons come next.',
        body: { type: 'choice', grid: true, key: 'machine', options: machineOptions(lib).filter(o => lib.some(p => p.key === o.value)) } },
      ...configPages(pre, () => (app.units ? app.units() : 'mm')),
      { id: 'apply', title: `Updating ${machine.name}`, line: 'Travel and spindle limits come from the published specs; nothing on the machine moves.',
        visual: { icon: 'fl-settings' },
        action: { kind: 'run', working: 'Updating…', done: 'Updated.',
          async run(c) {
            const r = await app.post(`/api/studio/machines/${encodeURIComponent(machine.id)}/configuration`, { key: c.state.machine, config: configOf(pre(c.state), c.state) });
            if (!r.ok) fail(r.error);
            app.set({ settings: r.data.settings });
            c.set({ result: { changed: r.data.changed, kept: r.data.kept, name: r.data.name } });
          } } },
      { id: 'done', title: s => `${(s.result && s.result.name) || machine.name} is updated`, line: s => configuredLine(s.result), next: 'Done', noBack: true,
        visual: { icon: 'fl-checkmark-circle-filled' } },
    ],
  };
}
