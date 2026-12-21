// First-run steps for the tester layer, folded into the setup wizard (firstrun.js): who you are and
// your machine, the work you do (with the tightest tolerance and what goes wrong today), and the
// data-sharing consent. Answers go to /api/tester/intake as they are given (studioapi/tester.py).
import { h } from '../core/dom.js';
import { button, chips, checkbox } from '../ui/components.js';
import { toast } from '../ui/overlay.js';

export const NOTICE_URL = 'https://www.ottercnc.org/data.html';
const ROLES = [['hobbyist', 'Hobbyist'], ['machinist', 'Machinist (full-time)'], ['engineer', 'Engineer'], ['student', 'Student']];
const EXPERIENCE = [['new', 'Under a year'], ['1-5', '1–5 years'], ['5-15', '5–15 years'], ['15+', '15+ years']];
const MACHINE = [['router', 'Router'], ['mill', 'Mill (VMC such as Haas)'], ['lathe', 'Lathe'], ['other', 'Other']];
const CONTROLLERS = [['grbl', 'Grbl'], ['grblhal', 'grblHAL'], ['fluidnc', 'FluidNC'], ['linuxcnc', 'LinuxCNC'], ['haas', 'Haas'], ['fanuc', 'Fanuc'],
  ['siemens', 'Siemens'], ['mach', 'Mach3/4'], ['centroid', 'Centroid'], ['other', 'Other']];
const PROBING = [['probe', 'Touch probe'], ['tool_setter', 'Tool setter'], ['none', 'Neither']];
const MATERIALS = [['wood', 'Wood'], ['plastic', 'Plastics'], ['aluminium', 'Aluminium'], ['brass', 'Brass, copper'], ['steel', 'Steel'],
  ['stainless', 'Stainless'], ['titanium', 'Titanium'], ['composite', 'Composites']];
const TOLERANCE = [[0.1, '0.1 mm (.004″)'], [0.05, '0.05 mm (.002″)'], [0.02, '0.02 mm (.001″)'], [0.01, '0.01 mm (.0004″)'], [0.005, '0.005 mm (.0002″)']];
export const SENT = ['App usage: screens and steps', 'Machine profiles and calibration points', 'Learn results', 'Planned vs measured on parts you check', 'Status replies from a networked control', 'Your answers in this setup'];
export const KEPT = ['Part files and geometry', 'G-code', 'Camera frames', 'Audio'];

const opts = list => list.map(([value, label]) => ({ value, label }));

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

function q(label, control) { return [h('div', { class: 'ql' }, label), h('div', { class: 'qv' }, control)]; }

export function youStep(t, paint) {
  const i = t.intake();
  const other = h('input', { class: 'tin', type: 'text', maxlength: '60', placeholder: 'Which controller', value: i.controller_other || '', 'aria-label': 'Other controller' });
  other.addEventListener('change', () => t.save({ controller_other: other.value }));
  return [h('h2', {}, 'About you'),
    h('div', { class: 'qgrid' },
      ...q('Who you are', chips(opts(ROLES), i.role, v => t.save({ role: v }), { label: 'Who you are' })),
      ...q('CNC experience', chips(opts(EXPERIENCE), i.experience, v => t.save({ experience: v }), { label: 'CNC experience' })),
      ...q('Machine', chips(opts(MACHINE), i.machine_type, v => t.save({ machine_type: v }), { label: 'Machine' })),
      ...q('Controller', h('div', {}, chips(opts(CONTROLLERS), i.controller, v => t.save({ controller: v }).then(paint), { label: 'Controller' }),
        i.controller === 'other' ? h('div', { class: 'row' }, other) : null)),
      ...q('Probe or tool setter', chips(opts(PROBING), i.probing || [], v => t.save({ probing: v }).then(paint), { multi: true, label: 'Probe or tool setter' })))];
}

export function workStep(t, goalsChips) {
  const i = t.intake();
  const txt = h('textarea', { class: 'tin qtext', rows: '2', maxlength: '600', placeholder: 'One line is enough', 'aria-label': 'What goes wrong today' }, i.problem || '');
  let tm = 0;
  txt.addEventListener('input', () => { clearTimeout(tm); tm = setTimeout(() => t.save({ problem: txt.value }), 700); });
  txt.addEventListener('change', () => { clearTimeout(tm); t.save({ problem: txt.value }); });
  return [h('h2', {}, 'Your work'),
    h('div', { class: 'qgrid' },
      ...q('What you make', goalsChips),
      ...q('Materials', chips(opts(MATERIALS), i.materials || [], v => t.save({ materials: v }), { multi: true, label: 'Materials' })),
      ...q('Tightest tolerance', chips(opts(TOLERANCE), i.tolerance_mm, v => t.save({ tolerance_mm: v }), { label: 'Tightest tolerance' })),
      ...q('What goes wrong today', txt))];
}

export function dataLists() {
  return h('div', { class: 'datacols' },
    h('div', {}, h('h3', { class: 'subh' }, 'Sent to OtterCNC'), h('ul', { class: 'datalist' }, SENT.map(s => h('li', {}, s)))),
    h('div', {}, h('h3', { class: 'subh' }, 'Stays on this computer unless you share it'), h('ul', { class: 'datalist' }, KEPT.map(s => h('li', {}, s)))));
}

export function noticeLink(label = 'Data notice') {
  return h('a', { class: 'btn ghost', href: NOTICE_URL, target: '_blank', rel: 'noopener', 'data-tip': 'ottercnc.org/data.html' }, label);
}

export function sharingStep(t, paint, next) {
  const sh = (t.data && t.data.sharing) || { proposed: false, consent_at: null, on: false };
  const chosen = !!sh.consent_at;
  const pick = async on => { await t.share(on); paint(); if (next) next(); };
  return [h('h2', {}, 'Sharing with OtterCNC'),
    dataLists(),
    h('div', { class: 'row' },
      button('Share', { kind: sh.proposed && !chosen ? 'primary' : '', tip: 'Anonymous: a random install id, no name or email', onClick: () => pick(true) }),
      button('Don\'t share', { onClick: () => pick(false) }), noticeLink(),
      chosen ? h('span', { class: `badge ${sh.on ? 'ok' : ''}` }, sh.on ? 'Sharing on' : 'Sharing off') : null),
    h('div', { class: 'note' }, 'Change it any time in Settings')];
}

/** the Settings switch: the same choice, recorded the same way */
export function sharingSwitch(t, onChange) {
  const sh = (t.data && t.data.sharing) || {};
  return checkbox('Share usage and calibration data', !!(sh.consent_at && sh.on), async v => { await t.share(v); if (onChange) onChange(); },
    { tip: 'Anonymous: a random install id, no name or email' });
}
