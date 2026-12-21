// One-line toolbar for the view that has commands (Control). Every button is a registered
// command: a disabled one says why in its tooltip and the status bar, and runs nowhere else.
// A command may say what it is now (now() -> {label, icon}: Connect / Disconnect, B6). What does
// not fit the window goes into a "More" menu at the end of the line (B13), never clipped.
import { h, icon, $ } from '../core/dom.js';
import * as C from '../core/commands.js';
import { menu } from './overlay.js';

export function createToolbar() {
  const host = $('toolbar');
  let groups = [];
  const more = h('button', { class: 'tcmd tmore', type: 'button', 'aria-label': 'More commands', 'data-tip': 'More commands', hidden: true }, icon('more', 16), h('span', {}, 'More'));
  more.addEventListener('click', () => {
    const hidden = [...host.querySelectorAll('.tgroup [data-cmd]')].filter(b => b.hidden).map(b => ({ cmd: b.dataset.cmd }));
    if (hidden.length) menu(hidden, more, { align: 'right' });
  });

  function render(gs) {
    groups = gs || [];
    document.getElementById('app').classList.toggle('no-toolbar', !groups.length);
    host.replaceChildren(...groups.map(g => h('div', { class: 'tgroup', role: 'group', 'aria-label': g.label, 'data-group': g.label },
      g.cmds.map(c => button(typeof c === 'string' ? c : c.id)))), more);
    paint();
    fit();
  }
  function button(id) {
    const c = C.command(id);
    if (!c) { console.warn('toolbar: no command', id); return h('span'); }
    const b = h('button', { class: `tcmd${c.danger ? ' danger' : ''}`, type: 'button', 'data-cmd': id, 'aria-label': c.label },
      icon(c.icon, 16), h('span', {}, c.short || c.label));
    b.addEventListener('click', () => { if (b.getAttribute('aria-disabled') !== 'true') C.run(id); });
    return b;
  }
  function paint() {
    for (const b of host.querySelectorAll('[data-cmd]')) {
      const c = C.command(b.dataset.cmd);
      if (!c) continue;
      const now = c.now ? c.now() : null;
      const label = (now && now.label) || c.label;
      if (now) {
        const span = b.querySelector('span');
        if (span && span.textContent !== (now.short || now.label)) { span.textContent = now.short || now.label; b.setAttribute('aria-label', label); }
        if (now.icon && b.dataset.icon !== now.icon) { b.dataset.icon = now.icon; b.firstChild.replaceWith(icon(now.icon, 16)); }
      }
      const why = C.why(c.id);
      b.setAttribute('aria-disabled', why ? 'true' : 'false');
      b.dataset.tip = why ? `${label}: ${why}` : `${label}${c.key ? `  (${C.keyText(c.key)})` : ''}${c.tip ? ` · ${c.tip}` : ''}`;
      if (c.pressed) b.setAttribute('aria-pressed', String(!!c.pressed()));
    }
  }
  /** hide the buttons that do not fit, from the end, and list them under More */
  function fit() {
    const btns = [...host.querySelectorAll('.tgroup [data-cmd]')];
    btns.forEach(b => { b.hidden = false; });
    host.querySelectorAll('.tgroup').forEach(g => { g.hidden = false; });
    more.hidden = true;
    if (host.scrollWidth <= host.clientWidth + 1) return;
    more.hidden = false;
    const fits = () => host.scrollWidth <= host.clientWidth + 1;
    for (let i = btns.length - 1; i >= 0 && !fits(); i--) {
      btns[i].hidden = true;
      const g = btns[i].parentElement;
      g.hidden = ![...g.querySelectorAll('[data-cmd]')].some(b => !b.hidden);
    }
  }
  new ResizeObserver(() => fit()).observe(host);
  C.onRefresh(paint);
  return { render, paint, fit };
}
