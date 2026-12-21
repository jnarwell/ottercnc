// Command palette (Ctrl+K), shortcut sheet (?), radial marking menu (right-click in the
// viewport: 8 slots + a context list, flick gestures run without waiting) and the app menu.
import { h, icon } from './core/dom.js';
import * as C from './core/commands.js';
import { openPop, closePop, menu } from './ui/overlay.js';
import { SPEC_ALIASES } from './keys.js';

/** fuzzy score: all query chars in order; earlier and contiguous matches score higher */
export function fuzzy(q, text) {
  q = q.toLowerCase(); text = text.toLowerCase();
  if (!q) return 1;
  let ti = 0, score = 0, run = 0;
  for (const c of q) {
    const i = text.indexOf(c, ti);
    if (i < 0) return 0;
    run = i === ti ? run + 1 : 0;
    score += 1 + run * 2 - Math.min(i - ti, 5) * 0.1;
    ti = i + 1;
  }
  return score + (text.startsWith(q) ? 5 : 0);
}

export function installPalette(app) {
  C.register(
    { id: 'studio.view.palette', label: 'Command palette', icon: 'search', key: 'Ctrl+K', run: () => openPalette() },
    { id: 'studio.help.shortcuts', label: 'Keyboard shortcuts', icon: 'keyboard', key: '?', run: () => openSheet() },
    { id: 'studio.edit.repeat', label: 'Repeat last command', icon: 'redo', enabled: () => (C.last() ? '' : 'Nothing run yet'), run: () => C.run(C.last()) },
  );

  const kindNow = () => { const ws = app.getState().ws; return ws && ws.startsWith('job:') ? 'job' : ws; };
  function openPalette() {
    const input = h('input', { class: 'search', type: 'text', placeholder: 'Search commands, settings, tree items…', 'aria-label': 'Command palette' });
    const list = h('div', { class: 'list', role: 'listbox' });
    const pop = h('div', { class: 'pop palette', role: 'dialog', 'aria-label': 'Command palette' }, input, list);
    let rows = [], active = 0;
    function items() {
      const ws = app.getState().ws;
      const kind = ws && ws.startsWith('job:') ? 'job' : ws;
      const cmds = C.all().filter(c => (!c.ws || c.ws === kind || c.palette) && c.id !== 'studio.view.palette'); // not itself
      const extra = (app.workspace(ws).paletteItems || (() => []))();
      return [...cmds.map(c => ({ kind: 'cmd', c })), ...extra.map(x => ({ kind: 'item', x }))];
    }
    function render() {
      const q = input.value.trim();
      const rec = C.recents();
      rows = items().map(it => {
        const text = it.kind === 'cmd' ? `${it.c.label} ${it.c.words || ''}` : `${it.x.label} ${it.x.sub || ''}`;
        const sc = fuzzy(q, text) + (it.kind === 'cmd' && !q && rec.includes(it.c.id) ? 10 - rec.indexOf(it.c.id) : 0);
        return { it, sc };
      }).filter(r => r.sc > 0).sort((a, b) => b.sc - a.sc).slice(0, 40);
      active = Math.min(active, rows.length - 1);
      list.replaceChildren(...rows.map((r, i) => {
        const { it } = r;
        const why = it.kind === 'cmd' ? C.why(it.c.id) : '';
        const row = h('div', { class: 'opt', role: 'option', 'aria-selected': String(i === active), 'aria-disabled': why ? 'true' : null, 'data-why': why || null },
          icon(it.kind === 'cmd' ? it.c.icon : it.x.icon || 'dot', 16),
          h('div', { class: 't' }, h('span', {}, it.kind === 'cmd' ? it.c.label : it.x.label, it.kind === 'cmd' && it.c.palette && kindNow() !== it.c.ws ? h('span', { class: 'badge pal' }, 'Machine') : null), h('small', {}, it.kind === 'cmd' ? (why || it.c.tip || '') : it.x.sub || '')),
          it.kind === 'cmd' && it.c.key ? h('kbd', {}, C.keyText(it.c.key)) : null);
        row.addEventListener('click', () => choose(r));
        row.addEventListener('mousemove', () => { if (active !== i) { active = i; mark(); } });
        return row;
      }));
      if (!rows.length) list.append(h('div', { class: 'none' }, 'No match'));
    }
    const mark = () => list.querySelectorAll('.opt').forEach((x, i) => x.setAttribute('aria-selected', String(i === active)));
    function choose(r) {
      if (!r) return;
      closePop();
      if (r.it.kind === 'cmd') C.run(r.it.c.id); else r.it.x.run();
    }
    input.addEventListener('input', () => { active = 0; render(); });
    input.addEventListener('keydown', e => {
      if (e.key === 'ArrowDown') { active = Math.min(rows.length - 1, active + 1); mark(); e.preventDefault(); }
      else if (e.key === 'ArrowUp') { active = Math.max(0, active - 1); mark(); e.preventDefault(); }
      else if (e.key === 'Enter') { choose(rows[active]); e.preventDefault(); }
    });
    render();
    openPop(pop, document.getElementById('titlebar'), { at: [Math.round(innerWidth / 2 - 280), 64] });
    input.focus();
  }

  function openSheet() {
    const groups = new Map();
    const fixedKeys = new Set(['Esc', 'Space']);
    for (const c of C.all().filter(x => x.key && !fixedKeys.has(x.key))) {
      const g = c.ws ? c.ws[0].toUpperCase() + c.ws.slice(1) : 'Global';
      if (!groups.has(g)) groups.set(g, []);
      groups.get(g).push(c);
    }
    const fixed = [['Esc', 'STOP while anything can move or a run is active; else cancel'], ['Space', 'Feed hold / resume in a real run; play / pause otherwise'],
      ['← → ↑ ↓', 'Jog XY (hold = continuous, tap = step)'], ['Shift+↑↓ / PgUp PgDn', 'Jog Z'], ['Middle-drag', 'Pan'], ['Right-click', 'Marking menu (right-drag is not used)'], ['Alt+1 … 4', 'Jog step chip (Control)']];
    for (const [k, id] of Object.entries(SPEC_ALIASES)) { const c = C.command(id); if (c && !(c.key || '').split(' or ').includes(k)) { const g = c.ws ? c.ws[0].toUpperCase() + c.ws.slice(1) : 'Global'; if (!groups.has(g)) groups.set(g, []); groups.get(g).push({ key: k, label: c.label }); } }
    const body = h('div', { class: 'sheet' },
      h('div', { class: 'sheetcol' }, h('h3', {}, 'Always'), fixed.map(([k, t]) => h('div', { class: 'srow' }, h('kbd', {}, C.keyText(k)), h('span', {}, t)))),
      ...[...groups].map(([g, cs]) => h('div', { class: 'sheetcol' }, h('h3', {}, g), cs.map(c => h('div', { class: 'srow' }, h('kbd', {}, C.keyText(c.key)), h('span', {}, c.label))))));
    const pop = h('div', { class: 'pop sheetpop', role: 'dialog', 'aria-label': 'Keyboard shortcuts' },
      h('div', { class: 'row between sheethead' }, h('b', {}, 'Keyboard shortcuts'), h('button', { class: 'ib sm', type: 'button', 'aria-label': 'Close', onclick: () => closePop() }, icon('close', 14))), body);
    openPop(pop, document.getElementById('titlebar'), { at: [Math.max(10, Math.round(innerWidth / 2 - 430)), 70] });
  }

  // ---------------------------------------------------------------- marking menu
  const SLOTS = ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'];
  const ANG = { N: -90, NE: -45, E: 0, SE: 45, S: 90, SW: 135, W: 180, NW: -135 };
  function openMarking(x, y) {
    const ws = app.workspace(app.getState().ws);
    const spec = ws.marking ? ws.marking() : {};
    const slots = { N: { cmd: 'studio.edit.repeat', label: 'Repeat' }, W: { cmd: 'studio.edit.undo' }, NW: { cmd: 'studio.edit.redo' }, ...spec.slots };
    const R = 92;
    const wrap = h('div', { class: 'pop marking', style: { left: `${x}px`, top: `${y}px` }, role: 'menu', 'aria-label': 'Marking menu' }, h('div', { class: 'mk-c' }));
    const els = {};
    for (const sl of SLOTS) {
      const it = slots[sl];
      if (!it) continue;
      const c = it.cmd ? C.command(it.cmd) : null;
      const why = it.disabled || (c ? C.why(c.id) : '');
      const a = (ANG[sl] * Math.PI) / 180;
      const b = h('button', { class: 'mk', type: 'button', role: 'menuitem', 'aria-disabled': why ? 'true' : 'false', 'data-why': why || null,
        style: { left: `${Math.cos(a) * R}px`, top: `${Math.sin(a) * R * 0.78}px` } }, icon(it.icon || (c && c.icon) || 'dot', 16), h('span', {}, it.label || (c && (c.short || c.label))), it.sub ? h('span', { class: 'mk-sub' }, '▸') : null);
      b.addEventListener('click', () => fire(it, b));
      els[sl] = { b, it };
      wrap.append(b);
    }
    if (spec.list && spec.list.length) {
      const lst = h('div', { class: 'mk-list menu' }, spec.list.map(it => {
        const c = it.cmd ? C.command(it.cmd) : null;
        const why = it.disabled || (c ? C.why(c.id) : '');
        const r = h('div', { class: 'mi', role: 'menuitem', 'aria-disabled': why ? 'true' : 'false', 'data-why': why || null }, icon(it.icon || (c && c.icon) || 'dot', 16), h('span', {}, it.label || (c && c.label)));
        r.addEventListener('click', () => { if (!why) { closePop(); if (c) C.run(c.id, it.arg); else it.run(); } });
        return r;
      }));
      wrap.append(lst);
    }
    function fire(it, b) {
      if (b.getAttribute('aria-disabled') === 'true') return;
      if (it.sub) { const r = b.getBoundingClientRect(); closePop(); menu(it.sub, null, { at: [r.right, r.top] }); return; }
      closePop();
      if (it.cmd) C.run(it.cmd, it.arg); else if (it.run) it.run();
    }
    openPop(wrap, null, { at: [x, y] });
    wrap.style.left = `${x}px`;
    wrap.style.top = `${y}px`;
    // flick: a drag past 40 px in a slot's direction fires it on release
    return (dx, dy, release) => {
      const d = Math.hypot(dx, dy);
      let best = null;
      if (d > 40) {
        const ang = (Math.atan2(dy, dx) * 180) / Math.PI;
        best = SLOTS.reduce((acc, sl) => { const diff = Math.abs(((ang - ANG[sl] + 540) % 360) - 180); return !acc || diff < acc.diff ? { sl, diff } : acc; }, null).sl;
      }
      for (const [sl, e] of Object.entries(els)) e.b.classList.toggle('on', sl === best);
      if (release && best && els[best]) fire(els[best].it, els[best].b);
    };
  }
  const vp = document.getElementById('viewport');
  vp.addEventListener('contextmenu', e => e.preventDefault());
  vp.addEventListener('pointerdown', e => {
    if (e.button !== 2 || e.target.closest('#viewcube, #navbar, .pip, #legend, #center')) return;
    e.preventDefault();
    const x0 = e.clientX, y0 = e.clientY;
    app.markingAt = { x: x0, y: y0 };
    const flick = openMarking(x0, y0);
    let moved = false;
    const move = ev => { if (Math.hypot(ev.clientX - x0, ev.clientY - y0) > 8) moved = true; flick(ev.clientX - x0, ev.clientY - y0, false); };
    const up = ev => { document.removeEventListener('pointermove', move); document.removeEventListener('pointerup', up); if (moved) flick(ev.clientX - x0, ev.clientY - y0, true); };
    document.addEventListener('pointermove', move);
    document.addEventListener('pointerup', up);
  });

  // ---------------------------------------------------------------- app menu (≡)
  app.appMenu = anchor => {
    const st = app.getState();
    const open = new Set(st.tabs.tabs.map(t => t.name).filter(Boolean));
    const recent = (st.tabs.recent || []).filter(r => !open.has(r.name)).slice(0, 8);
    menu([
      { head: 'File' }, { cmd: 'studio.file.new' }, { cmd: 'studio.file.open' }, { cmd: 'studio.file.save' }, { cmd: 'studio.file.close' },
      ...(recent.length ? [{ head: 'Recent' }, ...recent.map(r => ({ label: r.title || r.name, sub: r.name, icon: 'job', run: () => app.openJob(r.name, r.title) }))] : []),
      { head: 'Edit' }, { cmd: 'studio.edit.undo' }, { cmd: 'studio.edit.redo' }, { cmd: 'studio.view.palette' },
      { head: 'View' }, { cmd: 'studio.view.theme' }, { cmd: 'studio.view.units' }, { cmd: 'studio.view.browser' }, { cmd: 'studio.view.inspector' }, { cmd: 'studio.view.dock' }, { cmd: 'studio.view.settings' },
      { head: 'Machine' }, { cmd: 'studio.machine.stop' }, { cmd: 'studio.tab.control' }, { cmd: 'studio.tab.machines' },
      { head: 'Help' }, { cmd: 'studio.help.assistant' }, { cmd: 'studio.help.firstrun' }, { cmd: 'studio.help.shortcuts' },
    ], anchor);
  };
}
