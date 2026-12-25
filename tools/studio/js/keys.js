// Keyboard map (UX-SPEC §4, decisions §7): Esc closes an open popover first; with none open it is
// STOP while the machine can move or a run is active, otherwise cancel (dialog, selection). Space = feed hold / resume during a
// real run, play / pause of the simulation or preview otherwise. Single keys never fire while
// typing in a field.
import { typing } from './core/dom.js';
import * as C from './core/commands.js';
import { closePop, popOpen, isModalOpen } from './ui/overlay.js';

/** the machine can move or a run is active */
export function motionPossible(s) {
  const tw = s.twin;
  if (!tw || !tw.connected) return false;
  if (tw.motion || tw.busy) return true;
  if (['Run', 'Jog', 'Home', 'Hold', 'Door'].includes(tw.state)) return true;
  const j = s.jobStatus;
  return !!(j && j.running);
}

/** a real run (job or plan) is going: Space is feed hold then */
export function realRun(s) {
  const tw = s.twin || {};
  const m = tw.motion;
  return !!((m && m.kind !== 'jog') || (s.jobStatus && s.jobStatus.running));
}

/** UX-SPEC §4 bindings kept beside each command's own key (B7: the spec and the keymap agree).
 *  Fire only in the command's workspace and only when nothing else took the key. */
export const SPEC_ALIASES = {};

/** focus is in the Terminal pane (xterm's own text field) */
const inTerminal = t => !!(t && t.closest && t.closest('.xterm'));

function keyName(e) {
  const mods = [];
  if (e.ctrlKey || e.metaKey) mods.push('Ctrl');
  if (e.altKey) mods.push('Alt');
  if (e.shiftKey && e.key.length > 1) mods.push('Shift');
  let k = e.key;
  if (k === ' ') k = 'Space';
  else if (k.length === 1) k = e.shiftKey && /[a-z]/i.test(k) ? `Shift+${k.toUpperCase()}` : k.toUpperCase();
  if (e.code && /^Digit\d$/.test(e.code) && (e.altKey || e.ctrlKey || e.metaKey)) k = e.code.slice(5);
  return [...mods, k].join('+');
}

export function installKeys(app, wsOrder) {
  // During a real run Space is feed hold / resume, whatever has focus: decided in the capture
  // phase, before any button (a jog-pad button keeps focus after a click and takes Space for a
  // jog, which a run refuses as busy) or input sees it. gSender PR #208 / #374.
  const spaceHold = e => {
    if (e.key !== ' ' || e.ctrlKey || e.metaKey || e.isComposing) return;
    if (inTerminal(e.target)) return;   // a space typed to Claude Code is a space (STOP and Esc still stop)
    const s = app.getState();
    if (!realRun(s)) return;
    e.preventDefault(); e.stopPropagation();
    if (e.repeat) return;
    const held = s.twin && s.twin.state === 'Hold';
    app.act(held ? '/api/motion/resume' : '/api/motion/hold', {}, { what: held ? 'resume (Space)' : 'feed hold (Space)' });
  };
  document.addEventListener('keydown', spaceHold, true);
  // Esc in the terminal while the machine can move is STOP, decided before the terminal sees the key
  document.addEventListener('keydown', e => {
    if (e.key !== 'Escape' || e.isComposing || !inTerminal(e.target) || popOpen() || !motionPossible(app.getState())) return;
    e.preventDefault(); e.stopPropagation();
    app.stop('Esc key in Studio (terminal)');
  }, true);
  document.addEventListener('keydown', e => {
    if (e.isComposing) return;
    const s = app.getState();
    // ---------------------------------------------------------------- Esc: STOP always wins
    if (e.key === 'Escape') {
      // an open dropdown or popover takes the first Esc, even during a run (beginner N4): the person
      // pressed it to close what is in front of them. With nothing open, Esc is STOP as before.
      if (popOpen()) { closePop(); e.preventDefault(); return; }
      if (motionPossible(s)) { e.preventDefault(); app.stop('Esc key in Studio'); return; }
      if (isModalOpen()) return; // the modal's own handler cancels it
      if (inTerminal(e.target)) return;   // Esc belongs to the program in the terminal (Claude Code interrupts)
      if (typing(e.target)) { e.target.blur(); return; }
      const w = app.workspace(s.ws);
      if (w.cancel && w.cancel()) { e.preventDefault(); return; }
      if (s.selection) app.set({ selection: null });
      return;
    }
    if (isModalOpen()) return;
    if (typing(e.target)) {
      if ((e.ctrlKey || e.metaKey) && ['s', 'k'].includes(e.key.toLowerCase())) { /* fall through */ } else return;
    }
    // ---------------------------------------------------------------- Space: hold / resume or play / pause
    if (e.key === ' ' && !e.ctrlKey && !e.metaKey) {
      if (e.target.closest && e.target.closest('button, [role="checkbox"], [role="radio"], [data-hold]') && !e.target.closest('.player')) return;
      e.preventDefault();
      if (e.repeat) return;
      // a real run's Space was taken by the capture-phase listener above
      if (!realRun(s) && app.player.track) app.player.toggle();
      return;
    }
    const k = keyName(e);
    // workspace-specific keys first (jog arrows, sketch letters, P / H ...)
    const w = app.workspace(s.ws);
    if (w.key && w.key(e, k)) { e.preventDefault(); return; }
    if (/^Ctrl\+[1-9]$/.test(k)) { e.preventDefault(); app.tabAt(+k.slice(-1) - 1); return; }
    if (k === 'Ctrl+Shift+Z') { e.preventDefault(); C.run('studio.edit.redo'); return; }
    const hit = C.all().find(c => c.key && c.key.split(' or ').some(x => x === k) && (!c.ws || c.ws === s.ws) && c.id !== 'studio.machine.stop');
    if (hit) { e.preventDefault(); C.run(hit.id); return; }
    const alias = SPEC_ALIASES[k] && C.command(SPEC_ALIASES[k]);
    if (alias && (!alias.ws || alias.ws === s.ws)) { e.preventDefault(); C.run(alias.id); }
  });
}
