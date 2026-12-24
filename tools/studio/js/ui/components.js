// Core components (UX-SPEC §3): icon button, segmented, stepper (units, scrub, expressions),
// searchable picker, chips, checkbox, section, property-grid row, confidence badge, status
// icon. No native dropdown, no range input, no alert/confirm anywhere in Studio.
import { h, icon, clamp } from '../core/dom.js';
import { parseExpr, fmtIn } from '../core/expr.js';
import { openPop, closePop } from './overlay.js';

/** Icon button. tip text, key and disabled reason go to the tooltip (data-tip / data-why). */
export function iconButton({ icon: ic, label = '', tip = '', key = '', size = '', onClick, pressed = null, disabled = '' }) {
  const b = h('button', { class: `ib ${size}`, type: 'button', 'aria-label': label || tip, 'data-tip': tip || label, 'data-key': key || null },
    icon(ic, size === 'md' ? 20 : 16));
  if (pressed != null) b.setAttribute('aria-pressed', String(!!pressed));
  setDisabled(b, disabled);
  if (onClick) b.addEventListener('click', e => { if (b.getAttribute('aria-disabled') !== 'true') onClick(e); });
  return b;
}

/** disabled with a reason: aria-disabled keeps the tooltip reachable */
export function setDisabled(el, why) {
  el.setAttribute('aria-disabled', why ? 'true' : 'false');
  if (why) el.dataset.why = why; else delete el.dataset.why;
  if (el.tagName === 'BUTTON' && !el.classList.contains('ib') && !el.classList.contains('rcmd')) el.disabled = !!why;
}

export function button(label, { icon: ic, kind = '', onClick, tip = '', disabled = '' } = {}) {
  const b = h('button', { class: `btn ${kind}`, type: 'button', 'data-tip': tip || null }, ic ? icon(ic, 16) : null, label);
  if (onClick) b.addEventListener('click', onClick);
  setDisabled(b, disabled);
  return b;
}

/** Segmented control: options [{value, label, sub?, icon?, disabled?: reason, tip?}] */
export function segmented(options, value, onChange, { full = false, label = '', stack = false } = {}) {
  const el = h('div', { class: `seg${full ? ' full' : ''}${stack ? ' stack' : ''}`, role: 'radiogroup', 'aria-label': label });
  let cur = value;
  const btns = options.map(o => {
    const b = h('button', { type: 'button', role: 'radio', 'data-value': String(o.value), 'data-tip': o.disabled ? null : o.tip || null, 'data-why': o.disabled || null },
      o.icon ? icon(o.icon, 14) : null, h('span', {}, o.label), o.sub ? h('small', {}, o.sub) : null);
    b.disabled = !!o.disabled;
    b.addEventListener('click', () => pick(o.value, true));
    b.addEventListener('keydown', e => {
      const k = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
      if (!k) return;
      e.preventDefault();
      const live = options.filter(x => !x.disabled);
      const i = live.findIndex(x => x.value === cur);
      const nx = live[(i + k + live.length) % live.length];
      pick(nx.value, true);
      btns[options.indexOf(nx)].focus();
    });
    return b;
  });
  function paint() {
    btns.forEach((b, i) => {
      const on = options[i].value === cur;
      b.setAttribute('aria-checked', String(on));
      b.tabIndex = on || (cur == null && i === 0) ? 0 : -1;
    });
  }
  function pick(v, user) {
    if (v === cur) return;
    cur = v;
    paint();
    if (user && onChange) onChange(v);
  }
  el.append(...btns);
  paint();
  el.set = v => pick(v, false);
  el.get = () => cur;
  return el;
}

/**
 * Stepper with units: mono field, unit suffix, ▲▼ on hover; ↑/↓ ±step, Shift ×10, Alt ÷10;
 * scrub by dragging the label element passed as scrubBy; expressions; invalid -> red border +
 * message; out of range -> clamp + hint. value is in base units (mm); unitScale shows it in
 * the document unit (25.4 for inches).
 */
export function stepper({ value = null, step = 1, min = -Infinity, max = Infinity, unit = 'mm', unitScale = 1, digits = 3, label = '',
  scope = {}, onChange, onInput, placeholder = '', width = null, disabled = '', allowEmpty = false, scrubBy = null }) {
  let v = value;
  const input = h('input', { type: 'text', inputmode: 'decimal', spellcheck: 'false', 'aria-label': label, placeholder, autocomplete: 'off' });
  const up = h('button', { type: 'button', tabindex: '-1', 'aria-label': `Increase ${label}` }, icon('chevup', 10));
  const dn = h('button', { type: 'button', tabindex: '-1', 'aria-label': `Decrease ${label}` }, icon('chevdown', 10));
  const msg = h('div', { class: 'msg', hidden: true });
  const el = h('div', { class: 'stepper', style: width ? { width } : null }, input, unit ? h('span', { class: 'unit' }, unit) : null,
    h('div', { class: 'arrows' }, up, dn), msg);
  const show = () => { input.value = v == null ? '' : fmtIn(v, { unitScale, digits }); };
  function bad(text) { el.classList.toggle('bad', !!text); msg.hidden = !text; msg.textContent = text || ''; }
  function commit(nv, { hint = true } = {}) {
    if (nv == null) {
      if (!allowEmpty) { show(); return; }
      v = null; show(); bad(''); if (onChange) onChange(null); return;
    }
    let c = clamp(nv, min, max);
    if (c !== nv && hint) { bad(''); flashHint(`clamped to ${fmtIn(c, { unitScale, digits })} ${unit}`); }
    c = +c.toFixed(6);
    const changed = c !== v;
    v = c;
    show();
    if (changed && onChange) onChange(v);
  }
  let hintT = 0;
  function flashHint(text) {
    msg.hidden = false; msg.textContent = text; msg.style.color = 'var(--warn)';
    clearTimeout(hintT);
    hintT = setTimeout(() => { msg.hidden = true; msg.style.color = ''; }, 1800);
  }
  function parse() {
    const t = input.value.trim();
    if (!t) return allowEmpty ? { ok: true, v: null } : { ok: false, e: 'a value is needed' };
    try { return { ok: true, v: parseExpr(t, scope, { unitScale }) }; } catch (e) { return { ok: false, e: e.message }; }
  }
  input.addEventListener('input', () => { const p = parse(); bad(p.ok ? '' : (Object.keys(scope).length ? p.e : 'not a number')); if (p.ok && onInput) onInput(p.v); });
  // a value that is not a number ("abc") never stays in the box: the last good value comes back and
  // a short note says why (round 2, m12); the note is under the box, not over the next label
  input.addEventListener('change', () => { const p = parse(); if (p.ok) { bad(''); commit(p.v); } else { bad(''); show(); flashHint(Object.keys(scope).length ? p.e : 'not a number'); } });
  input.addEventListener('blur', () => { const p = parse(); if (!p.ok) { bad(''); show(); } });
  input.addEventListener('keydown', e => {
    if (e.key === 'Enter') { input.dispatchEvent(new Event('change')); e.preventDefault(); return; }
    if (e.key === 'Escape') { show(); bad(''); input.blur(); e.stopPropagation(); return; }
    if (e.key !== 'ArrowUp' && e.key !== 'ArrowDown') return;
    e.preventDefault();
    nudge(e.key === 'ArrowUp' ? 1 : -1, e);
  });
  function nudge(dir, e = {}) {
    const k = e.shiftKey ? 10 : e.altKey ? 0.1 : 1;
    const base = v ?? 0;
    commit(+(base + dir * step * k * unitScale).toFixed(6), { hint: true });
  }
  up.addEventListener('click', e => nudge(1, e));
  dn.addEventListener('click', e => nudge(-1, e));
  if (scrubBy) {
    scrubBy.classList.add('scrub');
    scrubBy.addEventListener('pointerdown', e => {
      if (el.classList.contains('disabled')) return;
      const x0 = e.clientX, v0 = v ?? 0;
      scrubBy.setPointerCapture(e.pointerId);
      const move = ev => { const d = Math.round((ev.clientX - x0) / 4); commit(+(v0 + d * step * unitScale * (ev.shiftKey ? 10 : 1)).toFixed(6), { hint: false }); };
      const up2 = () => { scrubBy.removeEventListener('pointermove', move); scrubBy.removeEventListener('pointerup', up2); };
      scrubBy.addEventListener('pointermove', move);
      scrubBy.addEventListener('pointerup', up2);
    });
  }
  function setDis(why) { input.disabled = !!why; el.classList.toggle('disabled', !!why); if (why) el.dataset.why = why; else delete el.dataset.why; }
  show();
  setDis(disabled);
  el.input = input;
  el.get = () => v;
  el.set = nv => { v = nv; if (document.activeElement !== input) show(); bad(''); };
  el.setDisabled = setDis;
  return el;
}

/**
 * Picker (in place of a native dropdown): value + caret; popover with groups and rich rows (icon,
 * name, secondary, badge), optional "Manage…" footer. Search and recents only for long lists
 * (more than 8 items): a short list is read at a glance, as a Mac menu is.
 * items: [{value, label, sub?, icon?, group?, badge?, disabled?: reason}]
 */
export function picker({ items, value, onChange, label = '', placeholder = 'Choose…', manage = null, width = null, disabled = '' }) {
  let cur = value;
  let list = items;
  const recentKey = `studio.pick.${label}`;
  const val = h('span', { class: 'val' });
  const b = h('button', { class: 'picker', type: 'button', 'aria-haspopup': 'listbox', 'aria-expanded': 'false', 'aria-label': label, style: width ? { width } : null },
    val, h('span', { class: 'caret' }, icon('chevdown', 12)));
  const paint = () => {
    const it = list.find(x => x.value === cur);
    val.replaceChildren(it ? it.label : h('span', { class: 'dim' }, placeholder));
  };
  b.addEventListener('click', () => { if (!b.disabled) open(); });
  b.addEventListener('keydown', e => { if (e.key === 'ArrowDown' || e.key === 'Enter' || e.key === ' ') { e.preventDefault(); open(); } });
  function open() {
    const long = list.length > 8;
    const search = h('input', { class: 'search', type: 'text', placeholder: 'Search', 'aria-label': `Search ${label}` });
    const lst = h('div', { class: 'list', role: 'listbox', tabindex: long ? null : '-1', 'aria-label': label });
    const pop = h('div', { class: 'pop pickpop' }, long ? search : null, lst, manage ? h('div', { class: 'foot' }, h('button', { class: 'btn ghost wide', type: 'button', onclick: () => { closePop(); manage.run(); } }, manage.label)) : null);
    let active = 0, shown = [];
    function render() {
      const q = search.value.trim().toLowerCase();
      const rec = JSON.parse(localStorage.getItem(recentKey) || '[]');
      const match = list.filter(x => !q || `${x.label} ${x.sub || ''} ${x.group || ''}`.toLowerCase().includes(q));
      // Recent: the last picks other than the one already chosen (the chosen one is marked in the list)
      const recent = q || !long ? [] : rec.filter(r => r !== cur).map(r => match.find(x => x.value === r)).filter(Boolean).slice(0, 3);
      const groups = new Map();
      if (recent.length) groups.set('Recent', recent);
      for (const x of match) { const g = x.group || ''; if (!groups.has(g)) groups.set(g, []); groups.get(g).push(x); }
      shown = [];
      lst.replaceChildren();
      for (const [g, xs] of groups) {
        if (g) lst.append(h('div', { class: 'grp' }, g));
        for (const x of xs) {
          const i = shown.length;
          shown.push(x);
          const row = h('div', { class: `opt${x.value === cur ? ' on' : ''}`, role: 'option', 'aria-selected': String(i === active), 'aria-disabled': x.disabled ? 'true' : null, 'data-why': x.disabled || null },
            x.icon ? icon(x.icon, 16) : null, h('div', { class: 't' }, h('span', {}, x.label), x.sub ? h('small', {}, x.sub) : null),
            x.badge ? h('span', { class: `badge ${x.badge.kind || ''}` }, x.badge.text) : null);
          row.addEventListener('mousemove', () => { if (active !== i) { active = i; mark(); } });
          row.addEventListener('click', () => choose(x));
          lst.append(row);
        }
      }
      if (!shown.length) lst.append(h('div', { class: 'none' }, 'No match'));
    }
    function mark() { lst.querySelectorAll('.opt').forEach((r, i) => r.setAttribute('aria-selected', String(i === active))); }
    function choose(x) {
      if (!x || x.disabled) return;
      const rec = JSON.parse(localStorage.getItem(recentKey) || '[]');
      localStorage.setItem(recentKey, JSON.stringify([x.value, ...rec.filter(r => r !== x.value)].slice(0, 5)));
      closePop();
      if (x.value !== cur) { cur = x.value; paint(); if (onChange) onChange(cur); }
      b.focus();
    }
    search.addEventListener('input', () => { active = 0; render(); });
    (long ? search : lst).addEventListener('keydown', e => {
      if (e.key === 'ArrowDown') { active = Math.min(shown.length - 1, active + 1); mark(); e.preventDefault(); }
      else if (e.key === 'ArrowUp') { active = Math.max(0, active - 1); mark(); e.preventDefault(); }
      else if (e.key === 'Enter') { choose(shown[active]); e.preventDefault(); }
    });
    render();
    if (!long) { active = Math.max(0, shown.findIndex(x => x.value === cur)); mark(); }
    b.setAttribute('aria-expanded', 'true');
    openPop(pop, b, { onClose: () => b.setAttribute('aria-expanded', 'false') });
    (long ? search : lst).focus();
  }
  paint();
  b.disabled = !!disabled;
  b.get = () => cur;
  b.set = v => { cur = v; paint(); };
  b.setItems = xs => { list = xs; paint(); };
  return b;
}

/** Chip group: single (or multi) select chips. options [{value, label, tip?}] */
export function chips(options, value, onChange, { multi = false, label = '' } = {}) {
  let cur = multi ? new Set(value || []) : value;
  const el = h('div', { class: 'chips', role: multi ? 'group' : 'radiogroup', 'aria-label': label });
  const bs = options.map(o => {
    const b = h('button', { class: 'chip', type: 'button', role: multi ? null : 'radio', 'data-tip': o.tip || null }, o.icon ? icon(o.icon, 12) : null, o.label);
    b.addEventListener('click', () => {
      if (multi) { const n = new Set(cur); if (n.has(o.value)) n.delete(o.value); else n.add(o.value); cur = n; }
      else cur = o.value;
      paint();
      if (onChange) onChange(multi ? [...cur] : cur);
    });
    return b;
  });
  function paint() {
    bs.forEach((b, i) => {
      const on = multi ? cur.has(options[i].value) : options[i].value === cur;
      b.setAttribute(multi ? 'aria-pressed' : 'aria-checked', String(on));
    });
  }
  el.append(...bs);
  paint();
  el.set = v => { cur = multi ? new Set(v || []) : v; paint(); };
  el.buttons = bs;
  return el;
}

/** Checkbox drawn by us (role=checkbox, Space toggles). */
export function checkbox(label, checked, onChange, { disabled = '', tip = '' } = {}) {
  let on = !!checked;
  const el = h('div', { class: 'check', role: 'checkbox', tabindex: '0', 'aria-checked': String(on), 'data-tip': tip || null }, h('span', { class: 'box' }), h('span', {}, label));
  const toggle = () => { if (el.getAttribute('aria-disabled') === 'true') return; on = !on; el.setAttribute('aria-checked', String(on)); if (onChange) onChange(on); };
  el.addEventListener('click', toggle);
  el.addEventListener('keydown', e => { if (e.key === ' ' || e.key === 'Enter') { e.preventDefault(); e.stopPropagation(); toggle(); } });
  el.get = () => on;
  el.set = v => { on = !!v; el.setAttribute('aria-checked', String(on)); };
  el.setDisabled = why => { el.setAttribute('aria-disabled', why ? 'true' : 'false'); if (why) el.dataset.why = why; else delete el.dataset.why; el.tabIndex = why ? -1 : 0; };
  el.setDisabled(disabled);
  return el;
}

/** Collapsible section with a 24 px header; open state persisted under key. */
export function section(key, title, body, { aside = null, open = true } = {}) {
  const stored = localStorage.getItem(`studio.sec.${key}`);
  let isOpen = stored == null ? open : stored === '1';
  const asideEl = h('span', { class: 'aside' }, aside);
  const head = h('button', { class: 'sh', type: 'button', 'aria-expanded': String(isOpen) }, h('span', { class: 'tw', 'aria-hidden': 'true' }, icon('chevdown', 12)), title, asideEl);
  const sb = h('div', { class: 'sb2' }, body);
  const el = h('div', { class: `sec${isOpen ? '' : ' closed'}`, 'data-sec': key }, head, sb);
  head.addEventListener('click', () => {
    isOpen = !isOpen;
    el.classList.toggle('closed', !isOpen);
    head.setAttribute('aria-expanded', String(isOpen));
    localStorage.setItem(`studio.sec.${key}`, isOpen ? '1' : '0');
  });
  el.body = sb;
  el.aside = asideEl;
  return el;
}

/** Property grid: rows [[label, valueEl, {modified, tip}]] */
export function propGrid(rows) {
  const g = h('div', { class: 'pg' });
  for (const r of rows) {
    if (!r) continue;
    if (r instanceof Node) { g.append(h('div', { class: 'full' }, r)); continue; }
    const [label, val, o = {}] = r;
    g.append(h('div', { class: 'l', 'data-tip': o.tip || null }, o.modified ? h('span', { class: 'mod' }) : null, label),
      h('div', { class: 'v' }, val));
  }
  return g;
}

/** Confidence badge (§5.2): ring + percentage + word. level: measured|fitted|extrapolated|assumed|estimated|default */
export function confidence(pct, word = '', tip = '') {
  const assumed = pct == null || /assumed|default/i.test(word);
  const cls = assumed ? 'none' : pct >= 90 ? 'ok' : pct >= 60 ? 'warn' : 'bad';
  const r = 5.5, c = 2 * Math.PI * r, k = assumed ? 0 : clamp(pct, 0, 100) / 100;
  const ring = `<svg viewBox="0 0 14 14"><circle cx="7" cy="7" r="${r}" fill="none" stroke="currentColor" stroke-opacity=".25" stroke-width="2"${assumed ? ' stroke-dasharray="2 2"' : ''}/>` +
    `<circle cx="7" cy="7" r="${r}" fill="none" stroke="currentColor" stroke-width="2" stroke-dasharray="${(c * k).toFixed(2)} ${c.toFixed(2)}" transform="rotate(-90 7 7)"/></svg>`;
  const el = h('span', { class: `conf ${cls}`, 'data-tip': tip || null });
  el.innerHTML = ring;
  el.append(h('span', {}, assumed ? (word || 'Assumed') : `${Math.round(pct)}%${word ? ` ${word}` : ''}`));
  return el;
}

/** map a profile/explain confidence word to a percentage for the ring */
export function confPct(word, sigmaRel = null) {
  if (word === 'measured') return sigmaRel != null ? clamp(100 - sigmaRel * 100, 60, 99) : 92;
  if (word === 'fitted') return 82;
  if (word === 'estimated' || word === 'extrapolated') return 55;
  if (typeof word === 'number') return word <= 1 ? word * 100 : word;
  return null;
}

/** Fusion status icons (§3): valid, stale, warning, error, queued, generating, locked, suppressed */
export function statusIcon(kind) {
  const P = {
    valid: '<path d="M3 8.5 6.5 12 13 4.5" stroke="var(--ok)" stroke-width="2" fill="none"/>',
    stale: '<path d="M12.5 6A5 5 0 1 0 13 9" stroke="var(--warn)" stroke-width="1.6" fill="none"/><path d="M13 2.5V6H9.5" stroke="var(--warn)" stroke-width="1.6" fill="none"/>',
    warning: '<path d="M8 2 15 14H1z" fill="var(--warn)"/><path d="M8 6.5v3.5M8 11.5v1" stroke="#fff" stroke-width="1.5"/>',
    error: '<path d="M8 1.5 14.5 8 8 14.5 1.5 8z" fill="var(--err)"/><path d="M8 5v4M8 10.5v1" stroke="#fff" stroke-width="1.5"/>',
    queued: '<circle cx="8" cy="8" r="5" fill="none" stroke="var(--text-2)" stroke-width="1.4" stroke-dasharray="2 2"/>',
    generating: '<path d="M8 2 14 8 8 14 2 8z" fill="none" stroke="var(--info)" stroke-width="1.6"/>',
    locked: '<rect x="4" y="7.5" width="8" height="6" fill="var(--text-2)"/><path d="M5.5 7.5V5.5a2.5 2.5 0 0 1 5 0v2" stroke="var(--text-2)" stroke-width="1.4" fill="none"/>',
    suppressed: '<path d="M3 8h10" stroke="var(--text-2)" stroke-width="1.8"/>',
    none: '',
  };
  const s = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  s.setAttribute('viewBox', '0 0 16 16');
  s.setAttribute('class', 'sicon');
  s.setAttribute('aria-label', kind);
  s.innerHTML = P[kind] || '';
  return s;
}

/** a control with its visible label above it */
export function field(label, control) {
  return h('label', { class: 'fld' }, h('span', { class: 'fl' }, label), control);
}
