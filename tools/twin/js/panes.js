// Hosts for the panes kept from the previous twin (tests, results, job, camera, log): each pane
// asks for its body, header tools and subtitle by name. Here they live in the Test and Cut
// inspectors and in the floating camera panel, so their logic (and the old page's gates) is
// reused unchanged while the shell around them is the reference's.
import { h } from './dom.js';

export function createPaneHost({ isShown, show }) {
  const parts = {};
  const listeners = new Set();
  function make(name, title, { body, sub } = {}) {
    const tools = h('div', { class: 'pane-tools' });
    if (body) {
      // a host already in the page (camera panel, log drawer): use it in place
      parts[name] = { wrap: body, body, tools, sub: sub || h('span'), head: null };
      return body;
    }
    const subEl = sub || h('span', { class: 'pane-sub' });
    const head = h('div', { class: 'pane-head' }, h('h3', {}, title), subEl, tools);
    const b = body || h('div', { class: 'pane-body' });
    const wrap = h('section', { class: `pane-sec pane-${name}` }, head, b);
    parts[name] = { wrap, body: b, tools, sub: subEl, head };
    return wrap;
  }
  const ws = {
    body: n => parts[n].body,
    tools: n => parts[n].tools,
    sub: n => parts[n].sub,
    toggle: n => (parts[n] && parts[n].head) || h('span'),
    isShown: n => isShown(n),
    show: (n, on) => show(n, on),
    onChange: fn => listeners.add(fn),
  };
  return { make, ws, changed: () => listeners.forEach(fn => fn()) };
}
