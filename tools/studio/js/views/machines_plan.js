// The plan made for this tester (GET /api/tester/plan/<id>): the first screen of Machines for a new
// machine. An ordered list of what to run first, each with rough minutes and whether it moves the
// machine, and the one next step as the primary button. (What sharing sends is in Settings > Data
// sharing and on the first-run data page, not repeated here.)
import { h, icon } from '../core/dom.js';
import { button } from '../ui/components.js';

const ACTION = { learn: 'Start', connect: 'Connect', job: 'Start a job' };

/** the plan's steps as one list: the same rows on the Machines overview and the machine page (one source, GET /api/tester/plan) */
export function planList(plan, on) {
  const rows = plan.steps.map((s, i) => {
    const isNext = s.id === plan.next;
    const act = s.done ? null : button(ACTION[s.kind] || 'Start', {
      kind: isNext ? 'primary' : '', icon: s.kind === 'job' ? 'job' : s.kind === 'connect' ? 'plug' : 'wizard',
      onClick: () => (s.kind === 'learn' ? on.start(s.test_id) : s.kind === 'connect' ? on.connect() : on.job()),
    });
    return h('li', { class: `planstep${s.done ? ' done' : ''}${isNext ? ' next' : ''}`, 'data-step': s.id },
      h('span', { class: 'pn' }, s.done ? icon('check', 14) : String(i + 1)),
      h('div', { class: 'grow' }, h('b', {}, s.title),
        h('div', { class: 'row' }, h('span', { class: 'badge' }, `${Math.round(s.minutes)} min`),
          h('span', { class: `badge ${s.runs_machine ? 'warn' : 'ok'}`, 'data-tip': s.runs_machine ? 'Moves only when you press Start' : 'Nothing moves' }, motionWord(s)))),
      act);
  });
  return h('ol', { class: 'planlist' }, rows);
}

export function planView(app, plan, name, on, config = null) {
  return h('div', { class: 'mpage planpage' },
    h('div', { class: 'row between' }, h('h2', {}, `Your plan for ${name}`),
      h('div', { class: 'row' }, config && config.onChange ? button('Change configuration', { icon: 'setup', kind: 'ghost', tip: 'Its size, spindle and add-ons: travel and spindle limits follow', onClick: config.onChange }) : null,
        h('span', { class: 'badge' }, `about ${plan.minutes} min`))),
    config && (config.summary || []).length ? h('div', { class: 'note', 'data-config': '' }, config.summary.map(r => r.value).filter(v => v && v !== 'None').join(' · ')) : null,
    plan.read_only_first ? h('div', { class: 'note' }, 'Read only first. Nothing runs on the machine without you.') : null,
    planList(plan, on));
}

/** the step's badge: what it does to the machine, in two words (the server's note is a sentence) */
const motionWord = s => (/cut/i.test(s.note || '') ? 'Cuts metal' : s.runs_machine ? 'Machine moves' : s.read_only === false || /machine/.test(s.note || '') ? 'At the machine' : 'Read only');

// a servo control (Haas) has no steps: its steps_per_mm is the finest move a program can ask for, so it
// reads as a resolution, 1000 per mm being 1 µm
const servo = pr => /haas/i.test(String((pr && pr.controller) || ''));
const RES = /^steps_per_mm_([xyz])$/;
export function shownParam(k, v, unit, pr, name = x => x) {
  const m = servo(pr) && RES.exec(k);
  if (!m) return { name: name(k), v, unit };
  // in µm, like lost motion beside it: 1 µm reads plainly in either shop (0.0000394 in does not)
  return { name: `${m[1].toUpperCase()} resolution (µm)`, v: typeof v === 'number' && v > 0 ? +(1000 / v).toPrecision(3) : v, unit: 'µm' };
}

/** the machine's history as lines, newest first. Records written together (same minute, same
 *  evidence: one read of the controller's settings, one accepted test) that left a value as it was
 *  are one line ("Read 14 settings, no changes"); each value that changed keeps its own line.
 *  name(key) and val(value) word a parameter and its value. Returns [{date, text, tip}]. */
export function historyRows(hist, { name = k => k, val = v => String(v) } = {}) {
  const same = r => JSON.stringify(r.before && r.before.value) === JSON.stringify(r.after && r.after.value);
  const group = r => `${String(r.ts || r.date || '').slice(0, 16)}|${JSON.stringify(r.evidence || null)}`;
  const date = r => String(r.ts || r.date || '').slice(0, 10);
  const one = r => (r.key ? `${name(r.key)}: ${val(r.before && r.before.value, r.key)} → ${val(r.after && r.after.value, r.key)}`
    : (r.evidence && r.evidence.event) === 'created' ? 'Profile created' : (r.evidence && r.evidence.event) === 'example' ? 'Started from the stock profile' : (r.evidence && r.evidence.event) || 'Changed');
  const out = [];
  for (let i = 0; i < hist.length;) {
    let j = i;
    while (j < hist.length && group(hist[j]) === group(hist[i])) j++;
    const recs = hist.slice(i, j), kept = recs.filter(r => r.key && same(r));
    for (const r of recs) if (!(r.key && same(r))) out.push({ date: date(r), text: one(r), tip: '' });
    if (kept.length === 1) out.push({ date: date(kept[0]), text: `${name(kept[0].key)}: ${val(kept[0].after && kept[0].after.value, kept[0].key)}, no change`, tip: '' });
    else if (kept.length > 1) {
      const n = kept.length, changed = recs.some(r => r.key && !same(r));
      out.push({ date: date(kept[0]), text: changed ? `${n} other settings read, no change` : `Read ${n} settings, no changes`,
        tip: kept.map(r => `${name(r.key)}: ${val(r.after && r.after.value, r.key)}`).join('\n') });
    }
    i = j;
  }
  return out;
}
