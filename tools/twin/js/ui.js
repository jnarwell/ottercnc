// Small helpers for the shell: the reference's icon set (24px strokes), element lookup,
// pressed-state groups, the floating message, and HTML escaping.

const PATHS = {
  sequence: 'M9 5h12M9 12h12M9 19h12M3 5h1M3 12h1M3 19h1',
  keyboard: 'M5 6.5h14a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-7a2 2 0 0 1 2-2zM7 10h.01M10 10h.01M13 10h.01M16 10h.01M8 14h8',
  up: 'm6 15 6-6 6 6',
  copy: 'M9 9h12v12H9zM15 6V3H3v12h3',
  trash: 'M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7M14 10v7',
  machine: 'M3 19h18v2H3zm1-3V5h16v11M6 8h12M10 6v6h4V6m-2 6v3',
  test: 'M3 15h4l3-10 4 15 3-9h4',
  cut: 'M7 3h10v5l-3 3v5l-2 2-2-2v-5L7 8zM8 8h8M3 21h18',
  shield: 'M12 2 3.5 5v6c0 5 5.5 9 8.5 11 3-2 8.5-6 8.5-11V5zM8 12l2.6 2.6L16 9',
  cube: 'M12 2 3 7v10l9 5 9-5V7zM3 7l9 5 9-5M12 12v10',
  top: 'M4 4h16v16H4zM8 8h8v8H8z',
  front: 'M3 5h18v15H3zM3 15h18M8 15v-5h8v5',
  focus: 'M3 9V4h5m8 0h5v5m0 6v5h-5M8 20H3v-5M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0',
  fit: 'M4 9V4h5m6 0h5v5m0 6v5h-5M9 20H4v-5M4 4l5 5m6 6 5 5m0-16-5 5m-6 6-5 5',
  full: 'M3 9V3h6M21 9V3h-6M3 15v6h6M21 15v6h-6',
  video: 'M3 5h12v14H3zM15 10l6-4v12l-6-4',
  camera: 'M3 8h4l2-3h6l2 3h4v12H3zM15.5 13.5a3.5 3.5 0 1 1-7 0 3.5 3.5 0 1 1 7 0',
  layers: 'm12 3 10 5-10 5L2 8zm-10 9 10 5 10-5M2 16l10 5 10-5',
  close: 'M5 5l14 14M5 19 19 5',
  cross: 'M3 12h5m8 0h5m-9-9v5m0 8v5M19 12a7 7 0 1 1-14 0 7 7 0 1 1 14 0',
  exchange: 'M3 8h17l-4-4M21 16H4l4 4',
  next: 'm9 6 6 6-6 6',
  down: 'm6 9 6 6 6-6',
  prev: 'M5 5v14m14 0L9 12l10-7z',
  skip: 'M19 5v14M5 5l10 7-10 7z',
  play: 'M6.5 4 20 12 6.5 20z',
  pause: 'M6 4h3v16H6zM15 4h3v16h-3z',
  bookmark: 'M6 4h12v17l-6-4-6 4z',
  move: 'M12 2v20m-3-3 3 3 3-3m-6-14 3-3 3 3M2 12h20m-3-3 3 3-3 3M5 9l-3 3 3 3',
  info: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 11v5m0-9v.4',
  replay: 'M4 5v6h6M4 11a8 8 0 1 1 2 7',
  plus: 'M4 12h16M12 4v16',
  minus: 'M4 12h16',
  home: 'M3 10l9-7 9 7v10h-7v-6h-4v6H3z',
  check: 'm4 12 5 5L20 6',
  pen: 'M4 20l5-1L21 7l-4-4L5 15zM14 6l4 4',
  terminal: 'M3 4h18v16H3zM7 9l3 3-3 3M12 15h5',
  plug: 'M9 3v5M15 3v5M6 8h12v3a6 6 0 0 1-12 0zM12 17v4',
  unlock: 'M5 11h14v10H5zM8 11V7a4 4 0 0 1 7.5-2',
  rearm: 'M4 12a8 8 0 1 0 2.3-5.6M4 4v4h4',
  zero: 'M5 19V5M5 19h14M5 19l8-8',
  pin: 'M12 21s-6-5.6-6-10.5a6 6 0 0 1 12 0C18 15.4 12 21 12 21zM14 10.5a2 2 0 1 1-4 0 2 2 0 1 1 4 0',
  demo: 'M4 18c3-9 5-12 8-12s5 3 8 12',
  mic: 'M9 6a3 3 0 0 1 6 0v5a3 3 0 0 1-6 0zM5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21M8.5 21h7',
  warning: 'M12 4 2.8 19.5h18.4zM12 10v4.5M12 17h.01',
};

export function svgIcon(name, cls = 'ic') {
  const d = PATHS[name] || PATHS.info;
  const filled = name === 'play' || name === 'pause' || name === 'skip' || name === 'prev';
  return `<svg class="${cls}" viewBox="0 0 24 24" fill="${filled ? 'currentColor' : 'none'}" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${d}"/></svg>`;
}

/** Replace every <i data-i="name"> under root with its icon. */
export function hydrateIcons(root = document) {
  for (const el of root.querySelectorAll('i[data-i]')) el.outerHTML = svgIcon(el.dataset.i);
}

export const $ = id => document.getElementById(id);
export const $$ = sel => Array.from(document.querySelectorAll(sel));

/** aria-pressed on a group by predicate. */
export function pressed(sel, pred) {
  for (const el of $$(sel)) el.setAttribute('aria-pressed', String(!!pred(el)));
}

export const esc = v => String(v).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);

let msgTimer = 0;
/** The floating message over the 3D view (reference #message). */
export function message(text, ms = 2600) {
  const el = $('message');
  if (!el) return;
  el.textContent = text;
  el.hidden = false;
  clearTimeout(msgTimer);
  msgTimer = setTimeout(() => { el.hidden = true; }, ms);
}

/** Is focus somewhere typing or a dialog? (then Esc is not STOP) */
export function typingOrDialog(target = document.activeElement) {
  if (document.querySelector('.scrim')) return true;
  const t = target && target.closest ? target : null;
  return !!(t && t.closest('input,select,textarea,[contenteditable],[role=dialog],[role=alertdialog]'));
}

/** A number field in the reference's look: label + fieldBox with unit. */
export function field(id, label, value, unit, min, max, step = 'any') {
  return `<label class="field">${esc(label)}<span class="fieldBox"><input type="number" id="${id}" value="${value}" min="${min}" max="${max}" step="${step}"><small>${esc(unit)}</small></span></label>`;
}

export const fmt3 = v => (v == null || !Number.isFinite(+v) ? '—' : (+v).toFixed(3).replace('-', '−'));
export const fmtNum = v => Number((+v).toFixed(1)).toLocaleString('en-US');
