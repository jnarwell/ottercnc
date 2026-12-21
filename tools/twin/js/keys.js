// Keyboard help: the keyboard button in the view's icon bar or "?" opens a card listing every
// key the twin answers to (app.js, transport.js, jog.js). Esc still STOPs and closes the card.
import { $ } from './ui.js';

export const KEYS = [
  ['Esc', 'STOP: feed hold + reset (then Re-arm and Home)', 'everywhere'],
  ['Space', 'Play / pause the preview', 'with a preview loaded'],
  ['[  ]', 'Preview speed slower / faster (or scroll over − 2× +)', 'with a preview loaded'],
  ['F', 'Fit the machine in view (Iso)', 'everywhere'],
  ['← → ↑ ↓', 'Jog X and Y: hold to move, release to stop (Step: one step)', 'Machine tab, Continuous / Step'],
  ['Shift + ↑ ↓', 'Jog Z (Page Up / Page Down too)', 'Machine tab, Continuous / Step'],
  ['?', 'This list', 'everywhere'],
];

export function installKeyHelp(typingOrDialog) {
  const card = $('keyHelp');
  card.innerHTML = '<div class="pipbar"><span>Keyboard</span><button id="closeKeys" aria-label="Close keyboard help"><i data-i="close"></i></button></div>' +
    `<table>${KEYS.map(([k, what, where]) => `<tr><td><kbd>${k}</kbd></td><td>${what}<small>${where}</small></td></tr>`).join('')}</table>`;
  const show = on => { card.hidden = !on; $('keysBtn').setAttribute('aria-pressed', String(on)); };
  $('keysBtn').onclick = () => show(card.hidden);
  card.querySelector('#closeKeys').onclick = () => show(false);
  document.addEventListener('keydown', e => {
    if (e.key === '?' && !typingOrDialog(e.target)) { e.preventDefault(); show(card.hidden); return; }
    if (e.key === 'Escape' && !card.hidden) show(false); // and app.js still STOPs
  }, true);
  document.addEventListener('pointerdown', e => { if (!card.hidden && !e.target.closest('#keyHelp,#keysBtn')) show(false); });
  return { show };
}
