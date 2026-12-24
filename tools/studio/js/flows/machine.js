// The machine pages every setup shares (first run, Add a machine, Connect on a machine that has
// no link yet): which machine it is (a picture grid, Apple's region page drawn as tiles), bringing a
// profile over (Migration Assistant), and connecting it (the Wi-Fi page: what was found on USB and on
// the network, the simulator, or "not connected yet"), then the one page that does it.
//
//   machinePages(app, ctx) -> [step...]     ctx = { library, desk, caps, existing? }
//
// State keys: machine (preset key | template-<kind> | 'import'), connect ('usb:<port>' | 'lcnc:<host>:<port>'
// | 'haas' | 'lcnc' | 'sim' | 'later'), host, code, found (GET /api/discover), and what the link page
// did: added (machine id), addedName, linked ('usb' | 'sim' | 'haas' | 'lcnc' | 'later' | 'restart').
import { plainError } from '../core/humane.js';

// the presets' short names come with the library (GET /api/studio/library: short, sub); the file's
// own name carries the maker and the controller and is the fallback, without its brackets
const shortOf = p => (p ? p.short || String(p.name).replace(/\s*\(.*\)\s*/g, ' ').trim() : '');
const KIND_ICON = { router: 'fc-router', mill: 'fc-mill', lathe: 'fc-lathe' };
const KIND_WORD = { router: 'router', mill: 'mill', lathe: 'lathe' };
const FW = { grblhal: 'grblHAL', fluidnc: 'FluidNC', grbl: 'Grbl' };

/** the machine grid: the presets, then "another router / mill / lathe", then a profile file */
export function machineOptions(library) {
  const lib = (library || []).filter(p => KIND_ICON[p.kind]);
  const presets = lib.filter(p => p.source !== 'template').map(p => {
    const title = shortOf(p), sub = p.sub || '';
    return { value: p.key, title, sub, icon: KIND_ICON[p.kind] };
  });
  const generic = ['router', 'mill', 'lathe'].map(k => lib.find(p => p.key === `template-${k}`)).filter(Boolean)
    .map(p => ({ value: p.key, title: `Another ${KIND_WORD[p.kind]}`, sub: 'Typical values', icon: KIND_ICON[p.kind] }));
  return [...presets, ...generic, { value: 'import', title: 'From a profile file', sub: 'Exported from OtterCNC', icon: 'fl-arrow-import' }];
}

/** the chosen preset's library row (null for a profile file) */
export function presetOf(library, key) { return (library || []).find(p => p.key === key) || null; }

/** how this machine is most likely reached: a Haas over the network, PathPilot or LinuxCNC through
 *  studio-bridge, anything else (Grbl, grblHAL, FluidNC, unknown) over USB */
export function linkFirst(preset) {
  const c = String((preset && preset.controller) || '').toLowerCase();
  if (c.includes('haas')) return 'haas';
  if (c.includes('pathpilot') || c.includes('linuxcnc')) return 'lcnc';
  return 'usb';
}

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
  const lcnc = { value: 'lcnc', title: 'A LinuxCNC machine on the network', sub: 'Through studio-bridge on its computer', icon: 'fl-globe' };
  const simOk = !!caps.sim || (!!desk.desktop && desk.machine !== 'simulator');
  const sim = simOk ? [{ value: 'sim', title: 'The simulator', sub: 'A simulated Shapeoko 4 XL on this computer; nothing real moves', icon: 'fl-desktop' }] : [];
  const later = existing ? [] : [{ value: 'later', title: 'Not connected yet', sub: 'Connect it from Control when you are at the machine', icon: 'fl-info' }];
  const first = linkFirst(preset);
  // a Haas is reached over the network only: USB, LinuxCNC and the router simulator are not ways to it
  if (first === 'haas') return [haas, ...later];
  const net = [...bridges, lcnc, haas];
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
  const nameOf = s => s.addedName || (existing && existing.name) || shortOf(preset(s)) || 'your machine';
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
      const r = await app.post('/api/studio/machines', { from: 'serial', name: pre ? shortOf(pre) : `${FW[p.family] || 'Grbl'} machine`,
        kind: kindOf(s), port, firmware: p.family || 'grbl', ...(pre && pre.source !== 'template' ? { key: pre.key } : {}) });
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
      c.say('Adding the simulator…');
      const r = await app.post('/api/studio/machines', { from: 'this-server' });
      if (!r.ok) fail(r.error);
      app.set({ settings: r.data });
      // the machine chosen on the grid is kept too, not connected yet, so the answer is not lost
      const pre = preset(s);
      if (pre && !existing && !s.importedId && !(r.data.machines || []).some(m => m.name === pre.name || m.name === shortOf(pre))) {
        const r2 = await app.post('/api/studio/machines', { from: 'library', key: pre.key, name: shortOf(pre) });
        if (r2.ok) { app.set({ settings: r2.data }); c.set({ kept: shortOf(pre) }); }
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
    const have = (settings().machines || []).find(m => m.name === pre.name || m.name === shortOf(pre));
    if (have) { await makeActive(have.id); c.set({ added: have.id, addedName: have.name, linked: 'later' }); return; }
    const r = await app.post('/api/studio/machines', { from: 'library', key: pre.key, name: shortOf(pre) });
    if (!r.ok) fail(r.error);
    app.set({ settings: r.data });
    await makeActive(r.data.added);
    c.set({ added: r.data.added, addedName: (r.data.names || {})[r.data.added], linked: 'later' });
  }

  const netKind = s => (s.connect === 'haas' ? 'haas' : s.connect === 'lcnc' ? 'lcnc' : null);
  return [
    { id: 'machine', title: 'What machine do you have?', line: 'OtterCNC starts from its published specs and measures the rest with you.',
      when: () => !existing,
      body: { type: 'choice', grid: true, key: 'machine', options: machineOptions(library) } },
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
      line: s => (linkFirst(preset(s)) === 'haas' && !existing ? 'OtterCNC reads a Haas over the network; choose how it reaches yours.'
        : 'Plug the controller in over USB and turn it on, or choose another way to reach it.'),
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
    case 'restart': return 'OtterCNC restarts on the machine you chose.';
    default: return 'Add your machine any time from Machines.';
  }
}
