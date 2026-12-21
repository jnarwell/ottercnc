// The plan made for this tester (GET /api/tester/plan/<id>): the first screen of Machines for a new
// machine. An ordered list of what to run first, each with rough minutes and whether it moves the
// machine, the one next step as the primary button, and what we would like back.
import { h, icon } from '../core/dom.js';
import { button } from '../ui/components.js';

const ACTION = { learn: 'Start', connect: 'Connect', job: 'Start a job' };

export function planView(app, plan, name, on) {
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
          h('span', { class: `badge ${s.runs_machine ? 'warn' : 'ok'}`, 'data-tip': s.runs_machine ? 'The machine moves only when you start it' : 'Nothing moves' }, s.note))),
      act);
  });
  return h('div', { class: 'mpage planpage' },
    h('div', { class: 'row between' }, h('h2', {}, `Your plan for ${name}`), h('span', { class: 'badge' }, `about ${plan.minutes} min`)),
    plan.read_only_first ? h('div', { class: 'note' }, 'Read only first. Nothing runs on the machine without you.') : null,
    h('ol', { class: 'planlist' }, rows),
    h('h3', { class: 'subh' }, 'What we would like back'),
    h('ul', { class: 'datalist' }, plan.want_back.map(w => h('li', {}, w))),
    h('div', { class: 'row' }, button('Machine page', { icon: 'machine', onClick: on.page }),
      button('Sharing…', { kind: 'ghost', tip: 'What is sent, and the switch', onClick: () => app.openSettings() })));
}
