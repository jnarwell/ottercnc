// Small UI kit: element builder, icon buttons, chips, segmented controls, scrub number
// fields, collapsible sections, tooltips, toasts and a confirm dialog. No dropdowns.
import { svg } from './icons.js';

export function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k === 'style' && typeof v === 'object') Object.assign(el.style, v);
    else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2), v);
    else if (k === 'html') el.innerHTML = v;
    else if (k === 'dataset') Object.assign(el.dataset, v);
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (const kid of kids.flat()) {
    if (kid == null || kid === false) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}

export const icon = (name, size = 20) => h('span', { class: 'icw', html: svg(name, size) });

/** Square icon button. kind: '', 'primary', 'ghost', 'danger'. */
export function iconButton({ icon: name, tip, key, onClick, kind = '', size = 'md', label, attrs = {} }) {
  const b = h('button', { class: `ib ib-${size} ${kind}${label ? ' has-label' : ''}`, type: 'button',
                         'data-tip': tip, 'data-key': key, 'aria-label': tip || label, ...attrs },
              icon(name, size === 'lg' ? 22 : size === 'sm' ? 16 : 20), label ? h('span', { class: 'ib-label' }, label) : null);
  if (onClick) b.addEventListener('click', e => { if (!b.disabled) onClick(e); });
  return b;
}

/** A row of chips; one active. options: [{value,label,tip}] */
export function chips(options, value, onChange, { cls = '', fmt } = {}) {
  const row = h('div', { class: `chips ${cls}`, role: 'radiogroup' });
  let cur = value;
  const btns = options.map(o => {
    const opt = typeof o === 'object' ? o : { value: o, label: fmt ? fmt(o) : String(o) };
    const b = h('button', { class: 'chip', type: 'button', role: 'radio', 'data-tip': opt.tip }, opt.label);
    b.addEventListener('click', () => { if (b.disabled) return; set(opt.value); onChange && onChange(opt.value); });
    b._v = opt.value;
    row.append(b);
    return b;
  });
  function set(v) {
    cur = v;
    btns.forEach(b => { const on = b._v === v; b.classList.toggle('on', on); b.setAttribute('aria-checked', on); });
  }
  set(value);
  row.set = set;
  row.get = () => cur;
  row.buttons = btns;
  return row;
}

export function segmented(options, value, onChange) {
  const el = chips(options, value, onChange, { cls: 'seg' });
  return el;
}

/** Toggle chip (on/off). */
export function toggle({ label, iconName, value, onChange, tip }) {
  const b = h('button', { class: 'chip toggle', type: 'button', 'data-tip': tip, 'aria-pressed': !!value },
              iconName ? icon(iconName, 16) : null, label ? h('span', {}, label) : null);
  let v = !!value;
  const set = nv => { v = !!nv; b.classList.toggle('on', v); b.setAttribute('aria-pressed', v); };
  set(v);
  b.addEventListener('click', () => { set(!v); onChange && onChange(v); });
  b.set = set;
  b.get = () => v;
  return b;
}

/**
 * Number field with an axis/name tag you can drag to scrub (0.1 mm/px; Shift x10, Alt x0.1).
 * Arrow keys step inside the field. Value may be null (blank).
 */
export function numField({ tag, color, value = null, step = 0.1, unit = 'mm', digits = 3, min, max, placeholder = '-', onChange, tip, width }) {
  const input = h('input', { class: 'num-in', type: 'text', inputmode: 'decimal', spellcheck: 'false', placeholder, autocomplete: 'off' });
  const tagEl = h('span', { class: 'num-tag', 'data-tip': tip || 'Drag to scrub · Shift ×10 · Alt ×0.1', style: color ? { color } : null }, tag);
  const wrap = h('label', { class: 'num', style: width ? { width } : null }, tagEl, input, unit ? h('span', { class: 'num-unit' }, unit) : null);
  let v = value;
  const clamp = x => {
    if (x == null) return x;
    if (min != null) x = Math.max(min, x);
    if (max != null) x = Math.min(max, x);
    return x;
  };
  const fmt = () => { input.value = v == null ? '' : trimNum(v, digits); };
  function set(nv, fire = false) {
    v = nv == null || nv === '' || Number.isNaN(+nv) ? null : clamp(+nv);
    if (document.activeElement !== input) fmt();
    if (fire && onChange) onChange(v);
  }
  input.addEventListener('change', () => {
    const t = input.value.trim().replace(',', '.').replace('−', '-');
    if (t === '') return set(null, true);
    const n = Number(t);
    if (Number.isFinite(n)) set(n, true); else fmt();
    fmt();
  });
  input.addEventListener('blur', fmt);
  input.addEventListener('keydown', e => {
    if (e.key === 'ArrowUp' || e.key === 'ArrowDown') {
      e.preventDefault();
      const k = e.shiftKey ? 10 : e.altKey ? 0.1 : 1;
      set((v ?? 0) + (e.key === 'ArrowUp' ? 1 : -1) * step * k, true);
      fmt();
    } else if (e.key === 'Enter') { input.blur(); }
    if (e.key !== 'Escape') e.stopPropagation(); // Esc must still reach the global STOP
  });
  // scrub on the tag
  tagEl.addEventListener('pointerdown', e => {
    e.preventDefault();
    tagEl.setPointerCapture(e.pointerId);
    const x0 = e.clientX, v0 = v ?? 0;
    wrap.classList.add('scrubbing');
    const move = ev => {
      const k = ev.shiftKey ? 10 : ev.altKey ? 0.1 : 1;
      const nv = v0 + (ev.clientX - x0) * step * k;
      set(Math.round(nv / (step * (ev.altKey ? 0.1 : 1))) * step * (ev.altKey ? 0.1 : 1), true);
      fmt();
    };
    const up = () => { wrap.classList.remove('scrubbing'); tagEl.removeEventListener('pointermove', move); tagEl.removeEventListener('pointerup', up); tagEl.removeEventListener('pointercancel', up); };
    tagEl.addEventListener('pointermove', move);
    tagEl.addEventListener('pointerup', up);
    tagEl.addEventListener('pointercancel', up);
  });
  set(value);
  wrap.set = v2 => set(v2);
  wrap.get = () => v;
  wrap.input = input;
  return wrap;
}

export function trimNum(v, digits = 3) {
  if (v == null || !Number.isFinite(+v)) return '';
  let s = (+v).toFixed(digits);
  if (s.includes('.')) s = s.replace(/0+$/, '').replace(/\.$/, '');
  return s === '-0' ? '0' : s;
}

export const fmtMM = (v, d = 3) => (v == null || !Number.isFinite(+v) ? '-' : (+v).toFixed(d).replace('-', '−'));

/** Collapsible panel section; remembers open state. */
export function section({ id, title, iconName, right, body, open = true }) {
  const keyName = `twin.sec.${id}`;
  const stored = localStorage.getItem(keyName);
  const isOpen = stored == null ? open : stored === '1';
  const chev = icon('chevDown', 16);
  const head = h('button', { class: 'sec-head', type: 'button', 'aria-expanded': isOpen },
                 icon(iconName, 16), h('span', { class: 'sec-title' }, title), h('span', { class: 'sec-right' }), chev);
  const sec = h('section', { class: `sec${isOpen ? ' open' : ''}`, id: `sec-${id}` }, head, h('div', { class: 'sec-body' }, body));
  head.addEventListener('click', e => {
    if (e.target.closest('.sec-right button')) return;
    const o = !sec.classList.contains('open');
    sec.classList.toggle('open', o);
    head.setAttribute('aria-expanded', o);
    localStorage.setItem(keyName, o ? '1' : '0');
  });
  if (right) head.querySelector('.sec-right').append(right);
  sec.setRight = el => { const r = head.querySelector('.sec-right'); r.replaceChildren(...(el ? [el] : [])); };
  return sec;
}

// ---- tooltips (one floating element, follows [data-tip])
export function installTooltips() {
  const tip = h('div', { class: 'tip', role: 'tooltip' });
  document.body.append(tip);
  let cur = null, timer = 0;
  const hide = () => { clearTimeout(timer); tip.classList.remove('show'); cur = null; };
  document.addEventListener('pointerover', e => {
    const t = e.target.closest('[data-tip]');
    if (t === cur) return;
    hide();
    if (!t || !t.dataset.tip) return;
    cur = t;
    timer = setTimeout(() => {
      if (!cur || !document.contains(cur)) return;
      tip.replaceChildren(...[h('span', {}, cur.dataset.tip), cur.dataset.key ? h('kbd', {}, cur.dataset.key) : null].filter(Boolean));
      const r = cur.getBoundingClientRect();
      tip.style.left = '0px'; tip.style.top = '0px';
      tip.classList.add('show');
      const tr = tip.getBoundingClientRect();
      let x = r.left + r.width / 2 - tr.width / 2;
      x = Math.max(8, Math.min(window.innerWidth - tr.width - 8, x));
      let y = r.bottom + 8;
      if (y + tr.height > window.innerHeight - 8) y = r.top - tr.height - 8;
      tip.style.left = `${x}px`; tip.style.top = `${y}px`;
    }, 350);
  });
  document.addEventListener('pointerdown', hide);
  window.addEventListener('blur', hide);
}

// ---- toasts
let toastHost = null;
export function toast(msg, kind = 'info', ms = 3500) {
  if (!toastHost) { toastHost = h('div', { class: 'toasts' }); document.body.append(toastHost); }
  const t = h('div', { class: `toast ${kind}` }, icon(kind === 'bad' ? 'warning' : kind === 'ok' ? 'check' : 'info', 16), h('span', {}, msg));
  toastHost.append(t);
  requestAnimationFrame(() => t.classList.add('show'));
  setTimeout(() => { t.classList.remove('show'); setTimeout(() => t.remove(), 250); }, ms);
}

// ---- confirm dialog (motion that needs a second look)
export function confirmDialog({ title, body, ok = 'Confirm', okIcon = 'check', danger = false, cancel = 'Cancel' }) {
  return new Promise(resolve => {
    const okBtn = h('button', { class: `btn ${danger ? 'danger' : 'primary'}`, type: 'button' }, icon(okIcon, 18), h('span', {}, ok));
    const noBtn = h('button', { class: 'btn', type: 'button' }, cancel);
    const card = h('div', { class: 'modal', role: 'dialog', 'aria-modal': 'true' },
                   h('div', { class: 'modal-title' }, title),
                   h('div', { class: 'modal-body' }, ...(Array.isArray(body) ? body : [body])),
                   h('div', { class: 'modal-actions' }, noBtn, okBtn));
    const scrim = h('div', { class: 'scrim' }, card);
    const done = v => { scrim.remove(); document.removeEventListener('keydown', onKey, true); resolve(v); };
    const onKey = e => {
      // Esc closes the dialog and does not STOP: the dialog has focus (STOP is the red button)
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); done(false); }
      if (e.key === 'Enter') { e.preventDefault(); e.stopPropagation(); done(true); }
    };
    okBtn.onclick = () => done(true);
    noBtn.onclick = () => done(false);
    scrim.addEventListener('pointerdown', e => { if (e.target === scrim) done(false); });
    document.addEventListener('keydown', onKey, true);
    document.body.append(scrim);
    okBtn.focus();
  });
}

/** Load an image through fetch (so ?mock=1 can answer it) and show it as a blob URL. */
export async function loadImg(img, url, link) {
  try {
    const r = await fetch(url, { cache: 'no-store' });
    if (!r.ok) throw new Error(`${r.status}`);
    const u = URL.createObjectURL(await r.blob());
    const old = img.dataset.blob;
    img.src = u;
    img.dataset.blob = u;
    if (link) link.href = u;
    if (old) setTimeout(() => URL.revokeObjectURL(old), 60000);
    img.hidden = false;
    return true;
  } catch {
    img.hidden = true;
    return false;
  }
}
