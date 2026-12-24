// The tester layer's pieces for Settings and first run: intake and sharing state, and what is sent.
// First run (flows/firstrun.js) records the consent on its data page and, in a tester build, sends
// the intake made from its answers to /api/tester/intake.
import { h } from '../core/dom.js';
import { checkbox } from '../ui/components.js';
import { toast } from '../ui/overlay.js';

export const NOTICE_URL = 'https://www.ottercnc.org/data.html';
// the same lists as ottercnc.org/data.html; each line is what studioapi/telemetry.py actually sends
export const SENT = ['App usage: screens and steps', 'Machine profiles, without their names, and calibration values', 'Which tests ran, and where one stopped', 'Planned vs measured error on parts you check', 'Your first-time setup answers', 'Install id, app version and operating system'];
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
  return checkbox('Share anonymous measurements', !!(sh.consent_at && sh.on), async v => { await t.share(v); if (onChange) onChange(); },
    { tip: 'Anonymous: a random install id, no name or email' });
}
