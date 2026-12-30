// Report a problem: what the person writes plus what OtterCNC knows about it, shown in full before anything
// leaves. Nothing is sent from here: the button opens a GitHub issue with the text, or Copy takes it.
import { h, icon } from '../core/dom.js';
import { button, checkbox } from '../ui/components.js';
import { toast } from '../ui/overlay.js';

export function openReport(app) {
  let part = false, rep = null, timer = 0, seq = 0;
  const box = h('div', { class: 'modal wide report', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Report a problem' });
  const scrim = h('div', { class: 'scrim' }, box);
  const close = () => { clearTimeout(timer); scrim.remove(); document.removeEventListener('keydown', onKey, true); };
  function onKey(e) { if (e.key === 'Escape' && !app.motionPossible()) { e.preventDefault(); e.stopPropagation(); close(); } }
  document.addEventListener('keydown', onKey, true);
  const said = h('textarea', { class: 'field', rows: 4, style: { width: '100%' }, placeholder: 'What did you want to do, and what happened instead?', 'aria-label': 'What happened' });
  const pre = h('pre', { class: 'snippet mono', style: { maxHeight: '260px', overflow: 'auto', whiteSpace: 'pre-wrap' } }, 'Loading…');
  async function load() {
    const n = ++seq;
    const r = await app.post('/api/report', { said: said.value, part });
    if (n !== seq) return;
    rep = r.ok ? r.data : null;
    pre.textContent = r.ok ? rep.text : r.error;
  }
  said.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(load, 300); });
  const copy = async () => { await load(); if (rep) navigator.clipboard.writeText(rep.text).then(() => toast('Copied', 'ok'), () => toast('Copy failed: select the text and copy it', 'warn')); };
  const send = async () => { await load(); if (rep) window.open(rep.url, '_blank', 'noopener'); };
  box.replaceChildren(
    h('div', { class: 'mh2' }, icon('warning', 18), 'Report a problem'),
    h('div', { class: 'mb' }, said,
      checkbox('Include the part (its shape and sizes)', part, v => { part = v; load(); }),
      h('div', { class: 'note' }, 'This is all of it. GitHub issues are public, and you need a GitHub account to post one.'), pre),
    h('div', { class: 'mf' }, button('Close', { onClick: close }), button('Copy', { icon: 'nc', onClick: copy }),
      button('Open a GitHub issue', { kind: 'primary', onClick: send })));
  document.getElementById('layer').append(scrim);
  said.focus();
  load();
}
