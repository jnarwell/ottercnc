// The tester layer's pieces for the setup wizard (firstrun.js) and Settings: the dropdown choices,
// intake and sharing state, and what is sent. Answers go to /api/tester/intake as they are given.
import { h } from '../core/dom.js';
import { checkbox } from '../ui/components.js';
import { toast } from '../ui/overlay.js';

export const NOTICE_URL = 'https://www.ottercnc.org/data.html';
const opts = {
  role: [['hobbyist', 'Hobbyist'], ['machinist', 'Machinist (full-time)'], ['engineer', 'Engineer'], ['student', 'Student']],
  experience: [['new', 'Under a year'], ['1-5', '1 to 5 years'], ['5-15', '5 to 15 years'], ['15+', 'Over 15 years']],
  machine: [['router', 'Router'], ['mill', 'Mill (VMC such as a Haas)'], ['lathe', 'Lathe'], ['other', 'Other']],
  controller: [['grbl', 'Grbl'], ['grblhal', 'grblHAL'], ['fluidnc', 'FluidNC'], ['linuxcnc', 'LinuxCNC'], ['haas', 'Haas'], ['fanuc', 'Fanuc'],
    ['siemens', 'Siemens'], ['mach', 'Mach3/4'], ['centroid', 'Centroid'], ['other', 'Other']],
  probing: [['probe', 'Touch probe'], ['tool_setter', 'Tool setter'], ['both', 'Both'], ['none', 'Neither']],
  material: [['wood', 'Wood'], ['plastic', 'Plastics'], ['aluminium', 'Aluminium'], ['brass', 'Brass, copper'], ['steel', 'Steel'],
    ['stainless', 'Stainless'], ['titanium', 'Titanium'], ['composite', 'Composites']],
  goal: [['aluminium', 'Aluminium parts'], ['steel', 'Steel parts'], ['signs', 'Signs and engraving'], ['wood', 'Woodwork'], ['pcb', 'PCBs'], ['learning', 'Learning the machine']],
  tolerance: [[0.1, '0.1 mm (.004 in)'], [0.05, '0.05 mm (.002 in)'], [0.02, '0.02 mm (.0008 in)'], [0.01, '0.01 mm (.0004 in)'], [0.005, '0.005 mm (.0002 in)']],
};
/** the setup wizard's dropdown choices, [value, label] */
export const OPTIONS = opts;
// what the person measures and probes with (setup wizard checklist); `learn` lists the ids Learn's
// own test catalog knows, which also go to settings "equipment"
export const INSTRUMENTS = {
  groups: [
    ['Measuring', [['calipers', 'Calipers'], ['micrometer', 'Micrometer'], ['dial_indicator', 'Dial indicator'], ['test_indicator', 'Test indicator'],
      ['height_gauge', 'Height gauge'], ['bore_gauge', 'Bore gauge']]],
    ['Reference', [['pin_gauges', 'Pin gauges'], ['gauge_blocks', 'Gauge blocks'], ['block_123', '1-2-3 blocks'], ['steel_rule_300', 'Steel rule'],
      ['surface_plate', 'Surface plate'], ['square', 'Machinist square']]],
    ['On the machine', [['spindle_probe', 'Spindle touch probe'], ['touch_plate', 'Touch plate'], ['tool_sensor', 'Tool setter'], ['edge_finder', 'Edge finder']]],
    ['Sensors', [['camera', 'Camera or phone on a stand'], ['usb_microscope', 'USB microscope'], ['microphone', 'USB microphone'], ['force_gauge', 'Force gauge']]],
  ],
  learn: ['calipers', 'micrometer', 'dial_indicator', 'pin_gauges', 'block_123', 'steel_rule_300', 'touch_plate', 'tool_sensor', 'camera', 'usb_microscope', 'microphone', 'force_gauge'],
};
// the same lists as ottercnc.org/data.html; each line is what studioapi/telemetry.py actually sends
export const SENT = ['App usage: screens and steps', 'Machine profiles, without their names, and calibration values', 'Which Learn tests ran, and where one stopped', 'Planned vs measured error on parts you check', 'Your answers in this setup', 'Install id, app version and operating system'];
export const KEPT = ['Part files and geometry', 'G-code', 'Job names', 'Camera frames', 'Audio'];


/** the tester state for the wizard: GET /api/tester, saved patches, consent */
export function testerState(app) {
  const t = { data: null };
  t.load = async () => { const r = await app.get('/api/tester'); t.data = r.ok ? r.data : null; return t.data; };
  t.intake = () => (t.data && t.data.intake) || {};
  t.save = async patch => {
    const r = await app.post('/api/tester/intake', patch);
    if (!r.ok) { toast(r.error, 'bad', { title: 'Setup' }); return; }
    t.data = { ...t.data, intake: r.data };
  };
  t.share = async on => {
    const r = await app.post('/api/tester/sharing', { on });
    if (!r.ok) { toast(r.error, 'bad', { title: 'Sharing' }); return; }
    t.data = { ...t.data, sharing: r.data };
  };
  return t;
}

export function dataLists() {
  return h('div', { class: 'datacols' },
    h('div', {}, h('h3', { class: 'subh' }, 'Sent to OtterCNC'), h('ul', { class: 'datalist' }, SENT.map(s => h('li', {}, s)))),
    h('div', {}, h('h3', { class: 'subh' }, 'Never sent, stays on this computer'), h('ul', { class: 'datalist' }, KEPT.map(s => h('li', {}, s)))));
}

export function noticeLink(label = 'Data notice') {
  return h('a', { class: 'btn ghost', href: NOTICE_URL, target: '_blank', rel: 'noopener', 'data-tip': 'ottercnc.org/data.html' }, label);
}

/** the Settings switch: the same choice, recorded the same way */
export function sharingSwitch(t, onChange) {
  const sh = (t.data && t.data.sharing) || {};
  return checkbox('Share usage and calibration data', !!(sh.consent_at && sh.on), async v => { await t.share(v); if (onChange) onChange(); },
    { tip: 'Anonymous: a random install id, no name or email' });
}
