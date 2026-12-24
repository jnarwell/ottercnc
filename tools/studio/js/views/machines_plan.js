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
    config && (config.summary || []).length ? h('div', { class: 'note', 'data-config': '' }, config.summary.map(r => r.value).join(' · ')) : null,
    plan.read_only_first ? h('div', { class: 'note' }, 'Read only first. Nothing runs on the machine without you.') : null,
    planList(plan, on));
}

/** the step's badge: what it does to the machine, in two words (the server's note is a sentence) */
const motionWord = s => (/cut/i.test(s.note || '') ? 'Cuts metal' : s.runs_machine ? 'Machine moves' : s.read_only === false || /machine/.test(s.note || '') ? 'At the machine' : 'Read only');
