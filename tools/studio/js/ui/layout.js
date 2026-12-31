// Splitters (sizes persisted per workspace), panel toggles (Ctrl+Shift+B / I, Ctrl+J) and the
// bottom dock's tab strip (double-click a tab maximises; collapsed shows only the strip).
import { h, icon, $, clamp } from '../core/dom.js';

const LIMITS = { browser: [200, 520], inspector: [280, 900], dock: [90, 560], center: [26, 80] };   // center: a job step beside the 3D view, % of the width
const DEFAULTS = { browser: 264, inspector: 320, dock: 200, center: 42 };

export function createLayout({ getWs, defaults = {}, sizeDefaults = {}, forced = {}, floatDock = () => false, onApply = null }) {
  const root = document.documentElement;
  const key = () => `studio.layout.${getWs()}`;
  let sizes = { ...DEFAULTS }, flags = { browser: true, inspector: true, dock: true };

  function load() {
    const s = JSON.parse(localStorage.getItem(key()) || '{}');
    sizes = { ...DEFAULTS, ...(sizeDefaults[getWs()] || {}), ...(s.sizes || {}) };
    flags = { browser: true, inspector: true, dock: true, ...(defaults[getWs()] || {}), ...(s.flags || {}), ...(forced[getWs()] || {}) };
    apply();
  }
  function save() { localStorage.setItem(key(), JSON.stringify({ sizes, flags })); }
  function apply() {
    root.style.setProperty('--browser-w', `${sizes.browser}px`);
    root.style.setProperty('--browser-now', `${flags.browser ? sizes.browser : 0}px`); // the toast lane starts past it
    root.style.setProperty('--inspector-w', `${sizes.inspector}px`);
    root.style.setProperty('--dock-h', `${sizes.dock}px`);
    root.style.setProperty('--center-w', `${sizes.center}%`);
    $('body').classList.toggle('no-browser', !flags.browser);
    $('body').classList.toggle('no-inspector', !flags.inspector);
    $('app').classList.toggle('dock-collapsed', !flags.dock);
    $('app').classList.toggle('dock-float', floatDock());
    if (onApply) onApply();
    root.style.setProperty('--dock-now', `${!flags.dock || floatDock() ? 32 : sizes.dock}px`); // the toast lane sits above the dock
    window.dispatchEvent(new Event('resize'));
  }

  for (const sp of document.querySelectorAll('[data-split]')) {
    const which = sp.dataset.split;
    if (!LIMITS[which]) continue;
    sp.addEventListener('pointerdown', e => {
      e.preventDefault();
      sp.setPointerCapture(e.pointerId);
      sp.classList.add('drag');
      const x0 = e.clientX, y0 = e.clientY, s0 = sizes[which], full = $('viewport').clientWidth || 1;
      const move = ev => {
        const d = which === 'center' ? ((ev.clientX - x0) / full) * 100 : which === 'browser' ? ev.clientX - x0 : which === 'inspector' ? x0 - ev.clientX : y0 - ev.clientY;
        sizes = { ...sizes, [which]: clamp(s0 + d, ...LIMITS[which]) };
        if (which === 'dock' && !flags.dock) flags = { ...flags, dock: true };
        apply();
      };
      const up = () => { sp.classList.remove('drag'); sp.removeEventListener('pointermove', move); sp.removeEventListener('pointerup', up); save(); };
      sp.addEventListener('pointermove', move);
      sp.addEventListener('pointerup', up);
    });
    sp.addEventListener('dblclick', () => { sizes = { ...sizes, [which]: DEFAULTS[which] }; apply(); save(); });
  }

  // ---------------------------------------------------------------- dock tabs
  let tabs = [], cur = null, maxed = false;
  function setDockTabs(list, preferred) {
    tabs = list;
    const stored = localStorage.getItem(`studio.dock.${getWs()}`);
    const want = preferred || stored;
    cur = tabs.find(t => t.id === want) ? want : tabs[0] && tabs[0].id;
    renderDock();
  }
  function renderDock() {
    const strip = $('dockTabs');
    strip.replaceChildren(...[...tabs.map(t => {
      const b = h('button', { class: 'dtab', role: 'tab', type: 'button', 'aria-selected': String(t.id === cur && (flags.dock || !floatDock())), 'data-dock': t.id },
        t.icon ? icon(t.icon, 14) : null, t.label, t.badge ? t.badge : null);
      b.addEventListener('click', () => { if (floatDock() && flags.dock && cur === t.id) { toggle('dock', false); return; } if (!flags.dock) toggle('dock', true); showTab(t.id); });
      b.addEventListener('dblclick', () => { if (floatDock()) return; maxed = !maxed; sizes = { ...sizes, dock: maxed ? 480 : DEFAULTS.dock }; apply(); });
      return b;
    }), h('span', { class: 'spacer' }),
    floatDock() && !flags.dock ? null : h('button', { class: 'ib sm', type: 'button', 'aria-label': flags.dock ? 'Hide the bottom panel (Ctrl+J)' : 'Show the bottom panel (Ctrl+J)', 'data-tip': 'Hide or show the bottom panel (Ctrl+J)', onclick: () => toggle('dock') },
      icon(flags.dock ? 'chevdown' : 'chevron', 14))].filter(Boolean));
    const body = $('dockBody');
    body.replaceChildren();
    const t = tabs.find(x => x.id === cur);
    if (t && !(floatDock() && !flags.dock)) { const host = h('div', { class: 'dockpane', 'data-pane': t.id }); body.append(host); t.render(host); }
  }
  function showTab(id) {
    if (!tabs.find(t => t.id === id)) return;
    if (!flags.dock) toggle('dock', true);
    if (cur === id) return;
    const prev = tabs.find(t => t.id === cur);
    if (prev && prev.leave) prev.leave();
    cur = id;
    localStorage.setItem(`studio.dock.${getWs()}`, id);
    renderDock();
  }
  function toggle(which, on) {
    flags = { ...flags, [which]: on ?? !flags[which] };
    apply();
    save();
    if (which === 'dock') renderDock();
  }

  /** the right column at least this wide (Claude's terminal needs the columns); kept for this tab kind */
  function ensureSide(px) {
    if (sizes.inspector >= px) return;
    sizes = { ...sizes, inspector: clamp(px, ...LIMITS.inspector) };
    root.style.setProperty('--inspector-w', `${sizes.inspector}px`);
    save();
  }
  /** the dock at least this tall; kept for this tab kind */
  function ensureDock(px) {
    if (sizes.dock >= px) return;
    sizes = { ...sizes, dock: clamp(px, ...LIMITS.dock) };
    apply();
    save();
  }

  return { load, toggle, setDockTabs, showTab, ensureDock, ensureSide, get dockTab() { return cur; }, refreshDock: renderDock, flags: () => flags };
}
