// First run, on the setup assistant (js/ui/setup.js), page for page after the Mac's Setup Assistant
// (docs/ux/SETUP-FRAME.md): Welcome; Language & Region -> units; Wi-Fi -> your machine and connecting
// it (flows/machine.js); Migration Assistant -> a profile file (on the machine page); Keyboard ->
// what is in your shop; the material cut most; Siri -> the AI assistant (off unless turned on);
// Terms + Analytics -> one data page; done. No account step. Every answer is kept as the person goes
// on (save), and goes somewhere that uses it:
//   units        settings.units (every length shown)
//   machine      added to the machine list, and connected (the simulator, USB, Haas, LinuxCNC) or not yet
//   shop         settings.equipment (the one shop list Learn reads and writes back) and the tool library
//                (POST /api/tools/shelf: the cutters chosen, never a seed)
//   material     settings.material (new jobs start on it)
//   assistant    settings.assistant.enabled
//   data         the sharing consent (/api/tester/sharing); a tester build also gets the intake
import { cutterArt } from '../ui/cutter_art.js';
import { machinePages, linkedLine, presetOf } from './machine.js';

// the shop: cutters (tool-library catalog keys; the ones Learn names are equipment too) and gauges
// (Learn's equipment ids). One list, one store.
// Cutters are drawn from the catalog's own numbers (cam/tools.py; test/firstrun.test.mjs compares them).
const cut = (tool, title, eq, t) => ({ value: `tool:${tool}`, title, tool, ...(eq ? { eq } : {}), cutter: true, like: t, art: () => cutterArt(t, { w: 84, h: 72, pxmm: 2.8 }) });
export const CUTTERS = [
  cut('201', '1/4" end mill', 'tool_201', { kind: 'flat', dia_mm: 6.35, flutes: 3, flute_len_mm: 19 }),
  cut('102', '1/8" end mill', 'tool_102', { kind: 'flat', dia_mm: 3.175, flutes: 2, flute_len_mm: 12.7 }),
  cut('112', '1/16" end mill', null, { kind: 'flat', dia_mm: 1.5875, flutes: 2, flute_len_mm: 6.35 }),
  cut('101', '1/8" ball end mill', null, { kind: 'ball', dia_mm: 3.175, flutes: 2, flute_len_mm: 12.7 }),
  cut('302', '60° V-bit', 'v_bit', { kind: 'vee', dia_mm: 12.7, flutes: 2, flute_len_mm: 11.1, angle_deg: 60 }),
  cut('301', '90° V-bit', 'v_bit', { kind: 'vee', dia_mm: 6.35, flutes: 2, flute_len_mm: 6.35, angle_deg: 90 }),
  cut('501', '60° engraver', null, { kind: 'vee', dia_mm: 3.175, flutes: 1, flute_len_mm: 3, angle_deg: 60 }),
  cut('502', '40° engraver', null, { kind: 'vee', dia_mm: 3.175, flutes: 1, flute_len_mm: 3, angle_deg: 40 }),
];
export const GAUGES = [
  { value: 'calipers', title: 'Calipers', icon: 'fc-calipers', eq: 'calipers' },
  { value: 'dial_indicator', title: 'Dial indicator', icon: 'fc-dial', eq: 'dial_indicator' },
  { value: 'micrometer', title: 'Micrometer', icon: 'fc-micrometer', eq: 'micrometer' },
  { value: 'pin_quarter', title: '1/4" pin gauge', icon: 'fc-pin', eq: 'pin_quarter' },
  { value: 'pin_gauges', title: 'Pin gauge set', icon: 'fc-pins', eq: 'pin_gauges' },
  { value: 'shim', title: 'Feeler gauge', icon: 'fc-shim', eq: 'shim' },
  { value: 'block_123', title: '1-2-3 block', icon: 'fc-block', eq: 'block_123' },
  { value: 'steel_rule_300', title: '300 mm rule', icon: 'fc-rule', eq: 'steel_rule_300' },
  { value: 'steel_rule_600', title: '600 mm rule', icon: 'fc-rule', eq: 'steel_rule_600' },
  { value: 'touch_plate', title: 'Touch plate', icon: 'fc-plate', eq: 'touch_plate', router: true },
  // a VMC's probing (Renishaw, Haas WIPS): run by its control; OtterCNC records it (studioapi/probe.py)
  { value: 'spindle_probe', title: 'Spindle probe', icon: 'fc-setter', eq: 'spindle_probe', mill: true },
  { value: 'tool_sensor', title: 'Tool setter', icon: 'fc-setter', eq: 'tool_sensor' },
  { value: 'force_gauge', title: 'Force gauge', icon: 'fc-force', eq: 'force_gauge' },
  { value: 'surfacing_bit', title: 'Surfacing bit', icon: 'fc-face', eq: 'surfacing_bit', router: true },
  { value: 'camera', title: 'Camera', icon: 'fl-camera', eq: 'camera' },
  { value: 'microphone', title: 'USB microphone', icon: 'fl-mic', eq: 'microphone' },
];
export const SHOP = [...CUTTERS, ...GAUGES];

// the material cut most: one real material from the library each (GET /api/materials keys)
export const MATERIAL = [
  { value: '6061', title: 'Aluminium', sub: '6061 and similar', tester: 'aluminium' },
  { value: 'hard maple', title: 'Hardwood', sub: 'Maple, oak, walnut', tester: 'wood' },
  { value: 'birch plywood', title: 'Plywood', sub: 'Birch ply', tester: 'wood' },
  { value: 'mdf', title: 'MDF', sub: 'Fibreboard', tester: 'wood' },
  { value: 'acrylic', title: 'Plastics', sub: 'Acrylic, HDPE, Delrin', tester: 'plastic' },
  { value: 'brass 360', title: 'Brass', sub: 'and copper', tester: 'brass' },
  { value: '1018 steel', title: 'Steel', sub: 'Mild steel', tester: 'steel' },
  { value: 'fr4', title: 'PCBs', sub: 'FR4 boards', tester: 'composite' },
];

/** the shop page's answer split into its two stores */
export function shopStores(picked) {
  const on = SHOP.filter(o => (picked || []).includes(o.value));
  return { equipment: [...new Set(on.filter(o => o.eq).map(o => o.eq))], tools: on.filter(o => o.tool).map(o => o.tool) };
}
/** the two stores read back as the shop page's answer */
export function shopFrom(equipment, tools) {
  const eq = new Set(equipment || []), tl = new Set((tools || []).map(String));
  // a cutter is had when it is in the tool library; its equipment id only says a test may use it
  return SHOP.filter(o => (o.tool ? tl.has(o.tool) : eq.has(o.eq))).map(o => o.value);
}

// the tester dataset's words for the answers (studioapi/tester.py INTAKE_FIELDS)
const TESTER_INSTRUMENTS = new Set(['calipers', 'micrometer', 'dial_indicator', 'pin_gauges', 'touch_plate', 'spindle_probe', 'tool_sensor', 'camera', 'microphone', 'force_gauge']);
function ctrlOf(c) {
  const s = String(c || '').toLowerCase();
  if (!s) return 'unknown';
  for (const [k, v] of [['grblhal', 'grblhal'], ['fluidnc', 'fluidnc'], ['grbl', 'grbl'], ['pathpilot', 'linuxcnc'], ['linuxcnc', 'linuxcnc'], ['haas', 'haas'], ['redline', 'other']]) if (s.includes(k)) return v;
  return 'other';
}
export function intakeFrom(s, library) {
  const p = presetOf(library, s.machine);
  const eq = shopStores(s.shop).equipment;
  const probing = [eq.includes('touch_plate') || eq.includes('spindle_probe') ? 'probe' : null, eq.includes('tool_sensor') ? 'tool_setter' : null].filter(Boolean);
  const mat = MATERIAL.find(m => m.value === s.material);
  return {
    machine_type: p && ['router', 'mill', 'lathe'].includes(p.kind) ? p.kind : null,
    machine_model: p && p.source !== 'template' ? String(p.name).slice(0, 60) : null,
    controller: p ? ctrlOf(p.controller) : null,
    instruments: eq.filter(e => TESTER_INSTRUMENTS.has(e)),
    probing: probing.length ? probing : ['none'],
    materials: mat ? [mat.tester] : null,
  };
}

export function firstRunFlow(app, { library = [], caps = {}, desk = {}, tester = null, owned = [] } = {}) {
  const st = app.settings() || {};
  const again = !!st.first_run_done;   // Help > First-time setup: the answers given before
  const lang = ((typeof navigator !== 'undefined' && navigator.language) || 'en-GB').toLowerCase();
  const units = again || st.units === 'in' ? st.units || 'mm' : /^en-(us|lr|mm)$/.test(lang) ? 'in' : 'mm';
  const sh = (tester && tester.sharing) || {};
  const millOf = s => ((presetOf(library, s.machine) || {}).kind || s.importedKind) === 'mill';
  const flow = {
    id: 'firstrun',
    title: 'Set up OtterCNC',
    closable: false,
    state: {
      units,
      cutters: again ? shopFrom([], owned) : [],
      shop: shopFrom(st.equipment, []),
      material: st.material || null,
      assistant: st.assistant && st.assistant.enabled ? 'on' : 'off',
      share: sh.consent_at ? (sh.on ? 'share' : 'keep') : null,
    },
    steps: [
      { id: 'welcome', title: 'Welcome to OtterCNC', line: 'Set up your machine and your shop in a few minutes.',
        visual: { image: 'img/ottercnc.png', alt: 'OtterCNC', height: 96 } },
      { id: 'units', title: 'Choose your units', line: 'Lengths show in these everywhere; change it any time in Settings.',
        body: { type: 'choice', key: 'units', options: [
          { value: 'mm', title: 'Millimetres', sub: 'Metric drawings and cutters' },
          { value: 'in', title: 'Inches', sub: 'Imperial drawings and cutters' }] },
        save: s => { if (app.units() !== s.units) app.toggleUnits(); } },
      ...machinePages(app, { library, caps, desk }),
      // a mill's cutters are the ones in its control
      { id: 'cutters', when: s => !millOf(s), title: 'Which cutters do you have?', line: 'Add any other size or type later, in Machines.',
        body: { type: 'tiles', key: 'cutters', options: CUTTERS } },
      { id: 'shop', title: 'Which gauges do you have?', line: 'Tests use only these, and you can change the list any time in Machines.',
        body: { type: 'tiles', key: 'shop', options: s => GAUGES.filter(o => (millOf(s) ? !o.router : !o.mill)) },
        save: async s => {
          const { equipment, tools } = shopStores([...(millOf(s) ? [] : s.cutters || []), ...(s.shop || [])]);
          await app.saveSettings({ equipment });
          const kind = (presetOf(library, s.machine) || {}).kind || s.importedKind;
          if (kind !== 'mill') await app.post('/api/tools/shelf', { keys: tools });
          else if (s.added) {   // the probe and tool setter go on the machine's probe entry (a record: no probe moves)
            const pr = equipment.includes('spindle_probe'), ts = equipment.includes('tool_sensor');
            const probe = pr && ts ? 'probe-and-setter' : pr ? 'spindle-probe' : ts ? 'tool-setter' : 'none';
            await app.post(`/api/studio/machines/${encodeURIComponent(s.added)}/probe`, { kind: probe, notes: 'from your setup answers' });
          }
        } },
      { id: 'material', title: 'What do you cut most?', line: 'New jobs start on it; each job can still change it.',
        later: { label: 'Not sure yet', set: { material: null } },
        body: { type: 'choice', grid: true, key: 'material', options: MATERIAL },
        save: s => app.saveSettings({ material: s.material || null }) },
      { id: 'assistant', title: 'Use an AI assistant?', line: 'Your own Claude or another assistant can read the machine and plan jobs, and anything that moves waits for you.',
        visual: { icon: 'fl-bot' },
        body: { type: 'choice', key: 'assistant', options: [
          { value: 'off', title: 'Not now', sub: 'Turn it on any time in Settings' },
          { value: 'on', title: 'Turn it on', sub: 'Settings shows how to connect your assistant' }] },
        save: s => { const on = s.assistant === 'on'; if (on !== !!(app.settings().assistant || {}).enabled) return app.saveSettings({ assistant: { enabled: on } }); return null; } },
      { id: 'data', title: 'Your data stays on this computer', line: 'Parts, G-code, pictures and sound never leave it, and sharing anonymous measurements is up to you.',
        visual: { icon: 'fl-shield-checkmark' },
        body: { type: 'choice', key: 'share', options: [
          { value: 'share', title: 'Share anonymous measurements', sub: 'Machine values, app usage and these answers, under a random id (ottercnc.org/data.html)' },
          { value: 'keep', title: 'Don\'t share', sub: 'Nothing is sent; change it any time in Settings' }] },
        human: s => (s.share === 'share' ? 'consent to share data is the person\'s own: they press Continue in OtterCNC' : false),
        save: s => app.post('/api/tester/sharing', { on: s.share === 'share' }) },
      { id: 'done', title: 'You\'re set up', next: 'Get started',
        line: s => linkedLine(s, s.addedName || 'Your machine'),
        visual: { icon: 'fl-checkmark-circle-filled' } },
    ],
    flourish: true,
    async onDone(s) {
      await app.saveSettings({ first_run_done: true });
      if (tester && tester.build === 'tester') app.post('/api/tester/intake', intakeFrom(s, library)).catch(() => {});
      app.track('first_run_done', s.linked || 'none');
      app.reenter();
      if (app.setTab) app.setTab('control');
      // the camera comes round to the machine while the sheet lifts (setup.js flourish)
      if (app.scene && app.scene.applyPose) { app.scene.applyPose('front', true); setTimeout(() => app.scene.applyPose('iso'), 120); }
    },
  };
  return flow;
}
