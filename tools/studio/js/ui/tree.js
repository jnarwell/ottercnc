// Browser tree (UX-SPEC §3.6): 20 px rows, indent 14, ←/→ expand/collapse, ↑/↓ move, Enter
// activates (opens the edit dialog), F2 rename, Delete, type-ahead, status-icon column, right
// metric column, context menu (right-click or Shift+F10). Expansion is persisted per tree key.
// nodes: [{id, label, sub, icon, status, metric (Node|string), children, ro, suppressed, data}]
import { h, icon } from '../core/dom.js';
import { statusIcon } from './components.js';

export function createTree({ key, onSelect, onActivate, onContext, onRename, onDelete, label = 'Tree' }) {
  const el = h('div', { class: 'tree', role: 'tree', tabindex: '0', 'aria-label': label });
  let nodes = [], sel = null, flat = [];
  let open = new Set(JSON.parse(localStorage.getItem(`studio.tree.${key}`) || '[]'));
  let typed = '', typedT = 0;
  const saveOpen = () => localStorage.setItem(`studio.tree.${key}`, JSON.stringify([...open]));

  function render() {
    flat = [];
    el.replaceChildren();
    const walk = (list, depth) => {
      for (const n of list) {
        const kids = n.children && n.children.length;
        const isOpen = kids && (open.has(n.id) || (n.open && !open.has(`-${n.id}`)));
        flat.push({ n, depth });
        const row = h('div', { class: `trow${n.suppressed ? ' suppressed' : ''}${n.ro ? ' ro' : ''}`, role: 'treeitem', 'data-id': n.id,
          'aria-selected': String(n.id === sel), 'aria-expanded': kids ? String(!!isOpen) : null, 'aria-level': String(depth + 1),
          style: { paddingLeft: `${4 + depth * 14}px` }, 'data-tip': n.tip || null },
          h('span', { class: 'tw' }, kids ? (isOpen ? '▼' : '▶') : ''),
          n.icon ? icon(n.icon, 16) : null,
          h('span', { class: 'tl' }, n.label, n.sub ? h('small', {}, n.sub) : null),
          n.metric ? h('span', { class: 'tm' }, n.metric) : null,
          n.status ? statusIcon(n.status) : null);
        row.addEventListener('click', e => {
          if (e.target.classList.contains('tw')) { toggle(n); return; }
          select(n.id, true);
        });
        row.addEventListener('dblclick', () => { if (kids && !onActivate) toggle(n); else if (onActivate) onActivate(n); });
        row.addEventListener('contextmenu', e => { e.preventDefault(); select(n.id, true); if (onContext) onContext(n, e.clientX, e.clientY); });
        el.append(row);
        if (isOpen) walk(n.children, depth + 1);
      }
    };
    walk(nodes, 0);
  }
  function toggle(n, force) {
    const isOpen = open.has(n.id) || (n.open && !open.has(`-${n.id}`));
    const want = force ?? !isOpen;
    open.delete(n.id); open.delete(`-${n.id}`);
    if (want) open.add(n.id); else if (n.open) open.add(`-${n.id}`);
    saveOpen();
    render();
  }
  function select(id, user = false) {
    sel = id;
    for (const r of el.querySelectorAll('.trow')) r.setAttribute('aria-selected', String(r.dataset.id === id));
    if (user && onSelect) onSelect(find(id));
  }
  const find = id => (flat.find(f => f.n.id === id) || {}).n || null;

  el.addEventListener('keydown', e => {
    const i = flat.findIndex(f => f.n.id === sel);
    const cur = i >= 0 ? flat[i].n : null;
    const go = k => { const f = flat[Math.max(0, Math.min(flat.length - 1, k))]; if (f) { select(f.n.id, true); el.querySelector(`[data-id="${CSS.escape(f.n.id)}"]`)?.scrollIntoView({ block: 'nearest' }); } };
    if (e.key === 'ArrowDown') { go(i + 1); e.preventDefault(); }
    else if (e.key === 'ArrowUp') { go(i - 1); e.preventDefault(); }
    else if (e.key === 'ArrowRight' && cur && cur.children && cur.children.length) { toggle(cur, true); e.preventDefault(); }
    else if (e.key === 'ArrowLeft' && cur) { if (cur.children && cur.children.length) toggle(cur, false); e.preventDefault(); }
    else if (e.key === 'Enter' && cur && onActivate) { onActivate(cur); e.preventDefault(); }
    else if (e.key === 'F2' && cur && onRename && !cur.ro) { onRename(cur); e.preventDefault(); }
    else if ((e.key === 'Delete' || e.key === 'Backspace') && cur && onDelete && !cur.ro) { onDelete(cur); e.preventDefault(); }
    else if (e.key === 'F10' && e.shiftKey && cur && onContext) {
      const r = el.querySelector(`[data-id="${CSS.escape(cur.id)}"]`).getBoundingClientRect();
      onContext(cur, r.left + 40, r.bottom); e.preventDefault();
    } else if (e.key.length === 1 && /\S/.test(e.key) && !e.metaKey && !e.ctrlKey) {
      clearTimeout(typedT);
      typed += e.key.toLowerCase();
      typedT = setTimeout(() => { typed = ''; }, 700);
      const f = flat.find(x => String(x.n.label).toLowerCase().startsWith(typed));
      if (f) select(f.n.id, true);
      e.stopPropagation();
    }
  });

  return {
    el,
    set(list) { nodes = list; render(); },
    select,
    get selected() { return sel; },
    expand(id) { open.add(id); saveOpen(); render(); },
  };
}
