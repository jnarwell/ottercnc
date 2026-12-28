// Floating things: popovers, tooltips, context menus, toasts, the modal
// (blocking choices only, never over STOP) and hold-to-confirm (every start of real motion).
import { h, icon } from '../core/dom.js';
import * as C from '../core/commands.js';

const layer = () => document.getElementById('layer');

// ---------------------------------------------------------------- popovers (one at a time)
let popEl = null, popClose = null;
export function openPop(el, anchor, { onClose, at = null, align = 'left' } = {}) {
  closePop();
  layer().append(el);
  popEl = el;
  popClose = onClose || null;
  place(el, anchor, at, align);
  setTimeout(() => document.addEventListener('pointerdown', outside, true), 0);
  return el;
}
function outside(e) { if (popEl && !popEl.contains(e.target)) closePop(); }
export function closePop() {
  if (!popEl) return false;
  document.removeEventListener('pointerdown', outside, true);
  popEl.remove();
  const fn = popClose;
  popEl = popClose = null;
  if (fn) fn();
  return true;
}
export const popOpen = () => !!popEl;
function place(el, anchor, at, align) {
  const r = at ? { left: at[0], right: at[0], top: at[1], bottom: at[1] } : anchor.getBoundingClientRect();
  const w = el.offsetWidth, hgt = el.offsetHeight;
  let x = align === 'right' ? r.right - w : r.left;
  let y = r.bottom + 2;
  if (x + w > innerWidth - 4) x = innerWidth - w - 4;
  if (y + hgt > innerHeight - 4) y = Math.max(4, (at ? r.top : r.top - 2) - hgt);
  el.style.left = `${Math.max(4, x)}px`;
  el.style.top = `${y}px`;
}

// ---------------------------------------------------------------- tooltips
// data-tip on any element; data-why = the reason it is disabled; data-cmd = a command id (its
// label, key and id shown). 500 ms delay.
export function installTooltips() {
  let t = 0, tipEl = null, over = null, pressedAt = null;
  const hide = () => { clearTimeout(t); if (tipEl) tipEl.remove(); tipEl = null; };
  document.addEventListener('pointerover', e => {
    const el = e.target.closest && e.target.closest('[data-tip],[data-why],[data-cmd]');
    if (el === over) return;
    over = el;
    hide();
    // a click that repaints puts a new element under a pointer that has not moved: no tip for it
    // until the pointer moves (else it sits over what the click just changed)
    if (!el || (pressedAt && e.clientX === pressedAt[0] && e.clientY === pressedAt[1])) return;
    t = setTimeout(() => show(el), 500);
  });
  document.addEventListener('pointermove', e => { if (pressedAt && (e.clientX !== pressedAt[0] || e.clientY !== pressedAt[1])) pressedAt = null; }, true);
  document.addEventListener('pointerdown', e => { pressedAt = [e.clientX, e.clientY]; hide(); }, true);
  document.addEventListener('keydown', hide, true);
  function show(el) {
    if (!el.isConnected) return;
    const cmd = el.dataset.cmd ? C.command(el.dataset.cmd) : null;
    const why = el.dataset.why || (cmd ? C.why(cmd.id) : '');
    const title = cmd ? cmd.label : el.dataset.tip;
    if (!title && !why) return;
    tipEl = h('div', { class: 'tip', role: 'tooltip' },
      h('div', {}, h('b', {}, title || ''), (cmd && cmd.key) || el.dataset.key ? h('kbd', {}, C.keyText((cmd && cmd.key) || el.dataset.key)) : null),
      cmd && cmd.tip ? h('div', { class: 'sub' }, cmd.tip) : null,
      why ? h('div', { class: 'why' }, why) : null);
    document.body.append(tipEl);
    const r = el.getBoundingClientRect();
    let x = r.left, y = r.bottom + 6;
    // a row in a list or tree: beside the row, so the tip never covers the rows below it (B15)
    const row = el.closest('.tree, .browser, #browser');
    if (row) { const pr = row.getBoundingClientRect(); x = pr.right + 6; y = r.top; }
    if (x + tipEl.offsetWidth > innerWidth - 4) x = innerWidth - tipEl.offsetWidth - 4;
    if (y + tipEl.offsetHeight > innerHeight - 4) y = r.top - tipEl.offsetHeight - 6;
    tipEl.style.left = `${x}px`;
    tipEl.style.top = `${y}px`;
  }
}

// ---------------------------------------------------------------- menus
/** items: [{cmd} | {label, icon, key, run, disabled} | {sep:true} | {head:'...'}] */
export function menu(items, anchor, { at = null, align } = {}) {
  const el = h('div', { class: 'pop menu', role: 'menu' });
  const rows = [];
  for (const it of items) {
    if (it.sep) { el.append(h('div', { class: 'sep' })); continue; }
    if (it.head) { el.append(h('div', { class: 'mh' }, it.head)); continue; }
    const c = it.cmd ? C.command(it.cmd) : null;
    const label = it.label || (c && c.label) || it.cmd;
    const why = it.disabled || (c ? C.why(c.id) : '');
    const row = h('div', { class: 'mi', role: 'menuitem', tabindex: '-1', 'aria-disabled': why ? 'true' : 'false', 'data-why': why || null },
      icon(it.icon || (c && c.icon) || 'dot', 16), h('span', {}, label), h('span', { class: 'k' }, C.keyText(it.key || (c && c.key) || '')));
    row.addEventListener('click', () => { if (why) return; closePop(); if (c) C.run(c.id, it.arg); else if (it.run) it.run(); });
    rows.push(row);
    el.append(row);
  }
  let i = -1;
  el.addEventListener('keydown', e => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      i = (i + (e.key === 'ArrowDown' ? 1 : -1) + rows.length) % rows.length;
      rows.forEach((r, k) => r.classList.toggle('on', k === i));
      rows[i].focus();
    } else if (e.key === 'Enter' && rows[i]) rows[i].click();
  });
  openPop(el, anchor, { at, align });
  el.tabIndex = -1;
  el.focus();
  return el;
}

// ---------------------------------------------------------------- toasts
// every toast leaves on its own: errors stay longest, a pointer over one holds it; the same message
// again counts up on the one already shown instead of stacking a copy. Only an explicit
// sticky: true (a STOP that Studio cannot carry out itself) waits for the person.
export const TOAST_MS = { ok: 5000, info: 6000, warn: 10000, bad: 15000 };
export const TOAST_MAX = 4;
export function toast(text, kind = 'info', { title = '', sticky = false, actions = [] } = {}) {
  const host = document.getElementById('toasts');
  const key = `${kind}\u0000${title}\u0000${text}`;
  const same = [...host.children].find(x => x.dataset.key === key);
  if (same && !actions.length) {
    const n = (+same.dataset.count || 1) + 1;
    same.dataset.count = String(n);
    const c = same.querySelector('.tcount');
    if (c) { c.textContent = `×${n}`; c.hidden = false; }
    host.append(same);   // the newest is at the bottom of the stack
    same._arm && same._arm();
    return same;
  }
  const close = iconBtn('close', 'Dismiss', () => el.remove());
  const el = h('div', { class: `toast ${kind}`, role: kind === 'bad' ? 'alert' : 'status', 'data-key': key },
    h('div', { class: 'tx' }, title ? h('b', {}, title) : null, h('span', {}, text), h('span', { class: 'tcount', hidden: true }),
      actions.length ? h('div', { class: 'acts' }, actions) : null), close);
  if (sticky) el.dataset.sticky = '1';
  host.append(el);
  while (host.children.length > TOAST_MAX) host.firstChild.remove();
  watchToasts();
  if (!sticky) {
    let t = 0;
    el._arm = () => { clearTimeout(t); t = setTimeout(() => el.remove(), TOAST_MS[kind] || TOAST_MS.info); };
    el.addEventListener('pointerenter', () => clearTimeout(t));
    el.addEventListener('pointerleave', () => el._arm());
    el._arm();
  }
  return el;
}
function iconBtn(ic, label, fn) { return h('button', { class: 'ib sm', type: 'button', 'aria-label': label, onclick: fn }, icon(ic, 14)); }

// where the stack sits: the lane in components.css, unless that covers the machine readout, the view
// cube, the STOP note or an open dialog. Then the first corner of the window that covers none of them (first the
// whole dialog, then at least its controls); if no corner clears them, the oldest toast goes.
const hit = (a, b) => a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;
/** the stack's box at a spot: spot = {x, y, from: 'bl' | 'br' | 'tl' | 'tr'} (the corner at x, y) */
export function spotRect(spot, w, hgt) {
  const left = spot.from[1] === 'r' ? spot.x - w : spot.x, top = spot.from[0] === 'b' ? spot.y - hgt : spot.y;
  return { left, top, right: left + w, bottom: top + hgt };
}
/** the corners a stack of w x hgt may use in a window of vw x vh, between the title bar (top) and the
 *  dock and status bar (bottom), 12 px in */
export function toastSpots(vw, vh, top, bottom) {
  return [{ x: 12, y: bottom - 12, from: 'bl' }, { x: vw - 12, y: bottom - 12, from: 'br' }, { x: 12, y: top + 12, from: 'tl' }, { x: vw - 12, y: top + 12, from: 'tr' }];
}
/** null: the lane is clear. Otherwise the first spot that clears `whole` (readout, STOP note, whole
 *  dialogs), then the first that clears `controls` (readout, STOP note, a dialog's buttons and fields);
 *  'trim' when none does */
export function chooseToastSpot(lane, spots, whole, controls, top = 0) {
  if (lane.top >= top && !whole.some(a => hit(lane, a))) return null;
  const w = lane.right - lane.left, hgt = lane.bottom - lane.top;
  for (const avoid of [whole, controls]) {
    const s = spots.find(sp => { const r = spotRect(sp, w, hgt); return r.top >= top && !avoid.some(a => hit(r, a)); });
    if (s) return s;
  }
  return 'trim';
}
const shown = el => { if (!el || el.hidden) return null; const r = el.getBoundingClientRect(); return r.width > 2 && r.height > 2 ? r : null; };
const DIALOGS = '.scrim .modal, .floatdlg, #layer > .pop, .sa-card';
const CONTROLS = 'button, input, select, textarea, a[href], [role=button], [role=tab], [role=radio], [role=checkbox]';
function fitToasts() {
  const host = document.getElementById('toasts');
  if (!host) return;
  for (let guard = 0; guard < TOAST_MAX + 1; guard++) {
    host.style.cssText = '';   // the lane first
    if (!host.children.length) return;
    const lane = host.getBoundingClientRect();
    const title = shown(document.getElementById('titlebar'));
    const below = ['dock', 'statusbar'].map(id => shown(document.getElementById(id))).filter(Boolean);
    const topY = title ? title.bottom : 0, botY = Math.min(innerHeight, ...below.map(r => r.top));
    const fixed = [shown(document.getElementById('readout')), shown(document.getElementById('viewcube')), shown(document.querySelector('.stopnote'))].filter(Boolean);
    const dlgs = [...document.querySelectorAll(DIALOGS)].filter(d => !host.contains(d)).map(d => [d, shown(d)]).filter(x => x[1]);
    const whole = [...fixed, ...dlgs.map(x => x[1])];
    const controls = [...fixed, ...dlgs.flatMap(([d]) => [...d.querySelectorAll(CONTROLS)].map(shown).filter(Boolean))];
    const s = chooseToastSpot(lane, toastSpots(innerWidth, innerHeight, topY, botY), whole, controls, topY);
    if (s === null) return;
    if (s !== 'trim') {
      const r = spotRect(s, lane.width, lane.height);
      Object.assign(host.style, { left: `${r.left}px`, top: `${r.top}px`, right: 'auto', bottom: 'auto' });
      return;
    }
    if (host.children.length === 1) return;   // the one toast left stays where its lane puts it
    (host.querySelector('.toast:not([data-sticky])') || host.firstElementChild).remove();
  }
}
let fitTimer = 0;
function watchToasts() {
  fitToasts();
  if (fitTimer) return;
  // dialogs open and close and the dock is dragged while toasts show: re-place them a few times a second
  fitTimer = setInterval(() => {
    const host = document.getElementById('toasts');
    if (!host || !host.children.length) { clearInterval(fitTimer); fitTimer = 0; if (host) host.style.cssText = ''; return; }
    fitToasts();
  }, 250);
}

// ---------------------------------------------------------------- modal
let modalOpen = false;
export const isModalOpen = () => modalOpen;
/** Resolves true (OK) / false (Cancel). Focus trapped; Esc cancels; STOP stays above it. */
/** resolves true (ok), false (cancel / Esc) or 'alt' (the optional third button, e.g. "Don't save"); cancel: null shows OK alone */
export function modal({ title, body, ok = 'OK', cancel = 'Cancel', alt = null, danger = false, icon: ic = null, wide = false, check = null }) {
  return new Promise(resolve => {
    const okB = h('button', { class: `btn ${danger ? 'danger' : 'primary'}`, type: 'button' }, ok);
    const cB = cancel === null ? null : h('button', { class: 'btn', type: 'button' }, cancel);   // null: one button (a view, not a choice)
    const aB = alt ? h('button', { class: 'btn', type: 'button', style: { marginRight: 'auto' } }, alt) : null;
    const box = h('div', { class: `modal${wide ? ' mid' : ''}`, role: 'dialog', 'aria-modal': 'true', 'aria-label': title },
      h('div', { class: 'mh2' }, ic ? icon(ic, 18) : null, title), h('div', { class: 'mb' }, body), h('div', { class: 'mf' }, aB, cB, okB));
    const scrim = h('div', { class: 'scrim' }, box);
    const prev = document.activeElement;
    const done = v => { modalOpen = false; scrim.remove(); document.removeEventListener('keydown', key, true); if (prev && prev.focus) prev.focus(); resolve(v); };
    function key(e) {
      if (e.key === 'Escape' && !document.querySelector('.pop')) { e.preventDefault(); e.stopPropagation(); done(false); }
      else if (document.querySelector('.pop')) return;   // a list opened from the box has the keys
      else if (e.key === 'Enter' && !(document.activeElement && document.activeElement.matches('button') && document.activeElement !== okB)) { e.preventDefault(); e.stopPropagation(); accept(); }
      else if (e.key === 'Tab') {
        const f = [...box.querySelectorAll('button, input, textarea, [tabindex="0"]')].filter(x => !x.disabled && x.tabIndex >= 0 && x.offsetParent);
        const i = f.indexOf(document.activeElement);
        e.preventDefault();
        if (f.length) f[(i + (e.shiftKey ? -1 : 1) + f.length) % f.length].focus();
      }
    }
    // check() keeps the box open when what was typed cannot be taken (it says why itself)
    let busy = false;
    async function accept() {
      if (busy) return;
      const a = document.activeElement;
      if (a && box.contains(a) && a !== okB) a.blur();   // a value still being typed lands first
      if (!check) { done(true); return; }
      busy = true;
      try { if (await check()) done(true); } finally { busy = false; }
    }
    okB.onclick = accept;
    if (cB) cB.onclick = () => done(false);
    if (aB) aB.onclick = () => done('alt');
    document.addEventListener('keydown', key, true);
    modalOpen = true;
    layer().append(scrim);
    okB.focus();
  });
}

// ---------------------------------------------------------------- hold to confirm
/** Fills over 1.0 s; release cancels; keyboard hold Enter/Space. onConfirm runs once per hold. */
export function holdToConfirm(label, onConfirm, { kind = 'danger', ms = 1000, icon: ic = 'play' } = {}) {
  const b = h('button', { class: `hold${kind === 'go' ? ' go' : ''}`, type: 'button', 'data-hold': '1' },
    h('i', { class: 'fillbar' }), icon(ic, 16), h('span', { class: 'hl' }, label));
  let t = 0, armed = false;
  const lbl = b.querySelector('.hl');
  function start(e) {
    if (b.disabled || armed) return;
    if (e) e.preventDefault();
    armed = true;
    b.classList.add('holding');
    lbl.textContent = 'Keep holding…';
    t = setTimeout(() => {
      armed = false;
      b.classList.remove('holding');
      b.classList.add('done');
      lbl.textContent = label;
      setTimeout(() => b.classList.remove('done'), 600);
      onConfirm();
    }, ms);
  }
  function cancel() {
    if (!armed) return;
    armed = false;
    clearTimeout(t);
    b.classList.remove('holding');
    lbl.textContent = label;
  }
  b.addEventListener('pointerdown', e => { if (e.button === 0) { b.setPointerCapture(e.pointerId); start(e); } });
  b.addEventListener('pointerup', cancel);
  b.addEventListener('pointercancel', cancel);
  b.addEventListener('lostpointercapture', cancel);
  b.addEventListener('keydown', e => { if ((e.key === 'Enter' || e.key === ' ') && !e.repeat) { e.stopPropagation(); start(e); } });
  b.addEventListener('keyup', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); cancel(); } });
  b.addEventListener('blur', cancel);
  b.addEventListener('click', e => e.preventDefault());
  b.setLabel = l => { label = l; if (!armed) lbl.textContent = l; };
  return b;
}
