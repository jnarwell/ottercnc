// Command registry. Every command has a stable id (studio.<ws>.<verb>, UX-SPEC §5.8), a
// label, an icon, an optional key, and enabled() -> '' when it can run or the reason it can't
// (shown in the tooltip). Ribbons, menus, the palette, the marking menu and shortcuts all run
// commands through here, so a disabled command is disabled everywhere with the same reason.

const cmds = new Map();
const listeners = new Set();
let recent = JSON.parse(localStorage.getItem('studio.recent') || '[]');
let lastRun = null;

export function register(...defs) {
  for (const d of defs) {
    if (!d.id || !d.label) throw new Error(`command needs id and label: ${JSON.stringify(d)}`);
    cmds.set(d.id, Object.freeze({ icon: 'dot', ws: null, key: null, tip: '', enabled: () => '', ...d }));
  }
}

export const command = id => cmds.get(id) || null;
export const all = () => Array.from(cmds.values());

/** '' when the command can run; else why not */
export function why(id) {
  const c = cmds.get(id);
  if (!c) return `unknown command ${id}`;
  try { return c.enabled() || ''; } catch (e) { return String(e.message || e); }
}

export async function run(id, arg) {
  const c = cmds.get(id);
  if (!c) { console.warn('no command', id); return false; }
  const w = why(id);
  if (w) { listeners.forEach(fn => fn({ id, refused: w })); return false; }
  if (id !== 'studio.edit.repeat') lastRun = id;
  recent = [id, ...recent.filter(r => r !== id)].slice(0, 8);
  localStorage.setItem('studio.recent', JSON.stringify(recent));
  listeners.forEach(fn => fn({ id }));
  await c.run(arg);
  return true;
}

export const recents = () => recent.filter(id => cmds.has(id));
export const last = () => lastRun;
export function onRun(fn) { listeners.add(fn); }
/** Tell ribbons and menus to repaint enabled states (cheap; called on state changes). */
const refreshers = new Set();
export function onRefresh(fn) { refreshers.add(fn); }
export function refresh() { refreshers.forEach(fn => fn()); }

/** a shortcut as this platform writes it: Ctrl+ is Cmd on a Mac (keys.js maps Cmd to Ctrl) */
export function keyText(k) {
  if (!k) return '';
  const mac = typeof document !== 'undefined' && document.documentElement.dataset.platform === 'mac';
  return mac ? String(k).replace(/Ctrl\+/g, '⌘').replace(/Shift\+/g, '⇧').replace(/Alt\+/g, '⌥') : String(k);
}
