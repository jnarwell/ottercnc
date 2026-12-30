// Command palette (Ctrl+K: every command, the one place power users find duplicates), shortcut
// sheet (?) and the app menu. Right-click in the viewport does nothing: no motion lives on it.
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
  );

  const kindNow = () => { const ws = app.getState().ws; return ws && ws.startsWith('job:') ? 'job' : ws; };
  function openPalette() {
    const input = h('input', { class: 'search', type: 'text', placeholder: 'Search commands and settings…', 'aria-label': 'Command palette' });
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
      ['← → ↑ ↓', 'Jog XY (hold = continuous, tap = step)'], ['Shift+↑↓ / PgUp PgDn', 'Jog Z'], ['Middle-drag', 'Pan'], ['Alt+1 … 4', 'Jog step chip (Control)']];
    for (const [k, id] of Object.entries(SPEC_ALIASES)) { const c = C.command(id); if (c && !(c.key || '').split(' or ').includes(k)) { const g = c.ws ? c.ws[0].toUpperCase() + c.ws.slice(1) : 'Global'; if (!groups.has(g)) groups.set(g, []); groups.get(g).push({ key: k, label: c.label }); } }
    const body = h('div', { class: 'sheet' },
      h('div', { class: 'sheetcol' }, h('h3', {}, 'Always'), fixed.map(([k, t]) => h('div', { class: 'srow' }, h('kbd', {}, C.keyText(k)), h('span', {}, t)))),
      ...[...groups].map(([g, cs]) => h('div', { class: 'sheetcol' }, h('h3', {}, g), cs.map(c => h('div', { class: 'srow' }, h('kbd', {}, C.keyText(c.key)), h('span', {}, c.label))))));
    const pop = h('div', { class: 'pop sheetpop', role: 'dialog', 'aria-label': 'Keyboard shortcuts' },
      h('div', { class: 'row between sheethead' }, h('b', {}, 'Keyboard shortcuts'), h('button', { class: 'ib sm', type: 'button', 'aria-label': 'Close', onclick: () => closePop() }, icon('close', 14))), body);
    openPop(pop, document.getElementById('titlebar'), { at: [Math.max(10, Math.round(innerWidth / 2 - 430)), 70] });
  }

  document.getElementById('viewport').addEventListener('contextmenu', e => e.preventDefault());

  // ---------------------------------------------------------------- app menu (≡)
  app.appMenu = anchor => {
    const st = app.getState();
    const open = new Set(st.tabs.tabs.map(t => t.name).filter(Boolean));
    const recent = (st.tabs.recent || []).filter(r => !open.has(r.name)).slice(0, 8);
    // Apple's order: the app (Settings), File, Edit, View, Help. Units, theme, the assistant and
    // first-time setup live in Settings; STOP is the red button and Esc; the tabs are the tab row.
    menu([
      { head: 'OtterCNC' }, { cmd: 'studio.view.settings' },
      { head: 'File' }, { cmd: 'studio.file.new' }, { cmd: 'studio.file.open' }, { cmd: 'studio.file.save' }, { cmd: 'studio.file.close' },
      ...(recent.length ? [{ head: 'Recent' }, ...recent.map(r => ({ label: r.title || r.name, sub: r.name, icon: 'job', run: () => app.openJob(r.name, r.title) }))] : []),
      { head: 'Edit' }, { cmd: 'studio.edit.undo' }, { cmd: 'studio.edit.redo' }, { cmd: 'studio.view.palette' },
      { head: 'View' }, { cmd: 'studio.view.browser' }, { cmd: 'studio.view.inspector' }, { cmd: 'studio.view.dock' },
      { head: 'Help' }, { cmd: 'studio.help.shortcuts' }, { cmd: 'studio.help.report' },
    ], anchor);
  };
}
