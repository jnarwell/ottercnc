// The job's right panel. Top: Studio's own decision cards (questions the plan or the setup needs
// answered; each button does the thing). Below, only when the AI assistant is on: the guide, a
// feed of the user's OWN assistant connected over MCP (Studio runs no model). It shows the
// assistant's messages and question cards, what it did (in the activity line's words, never a
// route), and approval cards for anything that would move the machine. There is no free-text box:
// the person talks to the assistant where it runs (the Terminal, Claude Desktop), so one place to
// type is one place an answer comes from. A question card's buttons reach it through studio_guide_read.
import { h, icon, $ } from '../core/dom.js';
import { button } from '../ui/components.js';

const POLL_MS = 1500;

export function createGuide(app, curName) {
  const cards = new Map(); // key -> {key, title, text, kind, actions:[{label, run, kind}]}
  let entries = [], last = 0, timer = 0, job = null, agents = [], err = null;
  const on = () => !!(app.settings().assistant || {}).enabled;

  async function poll() {
    clearTimeout(timer);
    if (!job || !on() || app.mock) return;
    const r = await app.get(`/api/guide/${job}?since=${last}`);
    if (r.ok) {
      err = null;
      agents = r.data.agents || [];
      if (r.data.entries.length) { entries = [...entries, ...r.data.entries].slice(-300); last = r.data.last; paint(); } else paintAgents();
    } else err = r.error;
    timer = setTimeout(poll, POLL_MS);
  }
  async function send(text, answerTo = null) {
    if (!text.trim()) return;
    const r = await app.post(`/api/guide/${job}/post`, answerTo ? { text, answer_to: answerTo } : { text });
    if (r.ok) poll(); else { err = r.error; paint(); }
  }

  function card(c) { cards.set(c.key, c); paint(); }
  function clearCards(prefix) { for (const k of [...cards.keys()]) if (!prefix || k.startsWith(prefix)) cards.delete(k); paint(); }

  function decisionCards() {
    const list = [...cards.values()];
    if (!list.length) return null;
    return h('div', { class: 'dcards' }, h('div', { class: 'panehead' }, 'Decisions'), list.map(c => h('div', { class: `dcard ${c.kind || ''}`, 'data-card': c.key },
      h('b', {}, c.title), c.text ? h('div', { class: 'note' }, c.text) : null,
      c.actions && c.actions.length ? h('div', { class: 'row wrap' }, c.actions.map(a => button(a.label, { kind: a.kind || '', icon: a.icon, onClick: () => a.run() }))) : null)));
  }
  function approvals() {
    const a = app.getState().approvals;
    const pend = a && a.items ? a.items.filter(x => x.status === 'pending') : [];
    return pend.map(p => h('div', { class: 'gentry approval' }, icon('approve', 16), h('div', {}, h('b', {}, `${p.requested_by || 'Assistant'} asks to move the machine`), h('div', { class: 'note' }, p.title),
      button('Review and approve…', { kind: 'primary', icon: 'approve', onClick: e => app.shell.openApproval(p, e && e.currentTarget) }))));
  }
  function entryEl(e) {
    if (e.kind === 'action') return h('div', { class: 'gentry action' }, icon('agent', 12), h('span', {}, e.text));
    const answered = e.kind === 'question' && entries.some(x => x.answer_to === e.id);
    return h('div', { class: `gentry ${e.from}${e.kind === 'question' ? ' question' : ''}` },
      h('div', { class: 'who' }, e.from === 'user' ? 'You' : e.agent || 'Assistant'),
      h('div', { class: 'txt' }, e.text),
      e.kind === 'question' && e.options && !answered ? h('div', { class: 'row wrap' }, e.options.map(o => button(o, { onClick: () => send(o, e.id) }))) : null);
  }
  function paintAgents() {
    const el = document.querySelector('#inspector .gagents');
    if (el) el.replaceChildren(...agentLine());
  }
  function agentLine() {
    return agents.length ? [h('span', { class: 'dot ok' }), `${agents.map(a => a.name).join(', ')} connected`]
      : [h('span', { class: 'dot' }), 'No assistant connected. ', h('button', { class: 'linkbtn', type: 'button', onclick: () => app.openAssistant() }, 'How to connect')];
  }

  function paint() {
    if (!job || app.getState().ws !== `job:${job}`) return;
    const host = $('inspector');
    const parts = [decisionCards()];
    if (on()) {
      const list = h('div', { class: 'glist scroll' }, entries.length ? entries.map(entryEl) : h('div', { class: 'empty' }, 'Your assistant\'s messages, questions and actions on this job appear here.'), ...approvals());
      parts.push(h('div', { class: 'guide' }, h('div', { class: 'panehead' }, 'Assistant'), h('div', { class: 'gagents note' }, ...agentLine()),
        err ? h('div', { class: 'note bad' }, err) : null, list));
      requestAnimationFrame(() => { list.scrollTop = list.scrollHeight; });
    }
    // no "Plan this job with Claude" card and no job summary: the assistant has one door (Settings),
    // and the step boxes say where the job stands (UX inventory G16, G17). With nothing to decide
    // the panel closes, so the part and the machine get the width.
    host.replaceChildren(...parts.filter(Boolean));
    const empty = !host.children.length;
    const frame = $('body');   // the app's panel grid (#body), as ui/layout.js toggles it
    if (frame && frame.classList.contains('no-inspector') !== empty) { frame.classList.toggle('no-inspector', empty); window.dispatchEvent(new Event('resize')); }
  }

  return {
    enter(name) { if (job !== name) { entries = []; last = 0; cards.clear(); } job = name; poll(); paint(); },
    leave() { clearTimeout(timer); },
    paint, card, clearCards,
    cancel: () => false,
    get job() { return curName(); },
  };
}
