// Tiny DOM helpers. h('div', {class, onclick, ...}, ...children) builds elements; strings are
// text nodes (never parsed as HTML).
import { iconEl } from './icons.js';

export function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2), v);
    else if (k === 'style' && typeof v === 'object') Object.assign(el.style, v);
    else if (k === 'dataset') Object.assign(el.dataset, v);
    else if (k === 'text') el.textContent = v;
    else if (v === true) el.setAttribute(k, '');
    else el.setAttribute(k, String(v));
  }
  add(el, kids);
  return el;
}

function add(el, kids) {
  for (const k of kids.flat(Infinity)) {
    if (k == null || k === false) continue;
    el.append(k instanceof Node ? k : document.createTextNode(String(k)));
  }
}

export const icon = (name, size = 16) => iconEl(name, { size });
export const $ = id => document.getElementById(id);
export const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
export const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
export const fmt = (v, d = 3) => (v == null || !Number.isFinite(+v) ? '-' : (+v).toFixed(d));
export const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

/** A field the user is typing in, or an open modal: keyboard shortcuts leave it alone. */
export function typing(t) {
  return !!(t && t.closest && (t.closest('input, textarea, [contenteditable="true"]')));
}

export function fmtTime(s) {
  if (s == null || !Number.isFinite(+s)) return '-';
  s = +s;
  const m = Math.floor(s / 60), r = s - m * 60;
  return `${m}:${r < 10 ? '0' : ''}${r.toFixed(1)}`;
}
export function fmtDur(s) {
  if (s == null || !Number.isFinite(+s)) return '-';
  s = Math.round(+s);
  return s < 60 ? `${s} s` : `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}
