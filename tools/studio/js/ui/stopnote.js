// After a STOP during a job or a test, anywhere but the job's own Cut page (which has its stop card):
// a small note at the bottom left with where it stopped, whether the machine kept its position,
// Re-arm when it is still stopped, and the optional "What happened?" saved with the stop record
// (tools/stoprec.py). Closed by the person; never in the way of STOP.
import { h, icon } from '../core/dom.js';
import { button } from './components.js';
import { toast } from './overlay.js';
import * as C from '../core/commands.js';
import { stopNoteText } from '../views/stop_logic.js';

const SHOW_FOR = new Set(['job', 'test']);

export function installStopNote(app, { getState, subscribe }) {
  const host = h('div', { class: 'stopnote', role: 'status', 'aria-live': 'polite', hidden: true });
  document.body.appendChild(host);
  let shownId = '', closed = new Set(), text = '', saved = '';
  function paint(s) {
    const rec = (s.bench || {}).last_stop;
    const run = rec && rec.running;
    const onCut = rec && document.querySelector(`.stopcard[data-stop="${rec.id}"]`);
    // a job's stop belongs to its Cut page: the note only shows away from it, not once the job runs again,
    // and only while the stop still stands (the server's offer names it): a stop already put right and
    // resumed, or a job no longer loaded, is history (the manual build found an old stop's note on Control)
    const js = s.jobStatus || {};
    const jobElsewhere = run && run.kind === 'job' && !document.querySelector('.cutview') && !js.running
      && !((js.progress || {}).after_stop === rec.id) && !!js.stop && js.stop.stop_id === rec.id;
    const show = rec && run && SHOW_FOR.has(run.kind) && (run.kind !== 'job' || jobElsewhere) && !closed.has(rec.id) && !onCut;
    if (!show) { host.hidden = true; return; }
    const tripped = !!((s.twin || {}).tripped);
    const key = JSON.stringify([rec.id, tripped, rec.what_happened, saved]);
    if (!host.hidden && shownId === key) return;
    if (!shownId.startsWith(`["${rec.id}"`)) text = rec.what_happened || '';
    shownId = key;
    const t = stopNoteText(rec);
    const box = h('textarea', { class: 'stopwhy', rows: 2, maxlength: 2000, placeholder: 'What happened? (optional)', 'aria-label': 'What happened?' });
    box.value = text;
    box.addEventListener('input', () => { text = box.value; });
    box.addEventListener('keydown', e => e.stopPropagation());
    const save = async () => {
      const r = await app.act('/api/stop/reason', { id: rec.id, text: text.trim() }, { what: 'save what happened' });
      if (r.ok) { saved = `${rec.id}:${text.trim()}`; toast('Saved with the stop record.', 'ok'); app.kick(); }
    };
    host.replaceChildren(
      h('div', { class: 'row between' }, h('div', { class: 'row' }, icon('stop', 14), h('b', {}, t.head)),
        h('button', { class: 'ib sm', type: 'button', 'aria-label': 'Close', 'data-tip': 'Close', onclick: () => { closed.add(rec.id); host.hidden = true; } }, icon('close', 14))),
      h('div', { class: 'note' }, t.pos),
      box,
      h('div', { class: 'row' }, button(saved === `${rec.id}:${text.trim()}` ? 'Saved' : 'Save', { icon: 'save', onClick: save }),
        tripped ? button('Re-arm', { icon: 'rearm', kind: 'primary', tip: 'Checks the machine is still, then watches it again', onClick: () => C.run('studio.control.rearm') }) : null));
    host.hidden = false;
  }
  subscribe((s, ch) => { if (ch.includes('bench') || ch.includes('twin') || ch.includes('ws') || ch.includes('jobStatus')) paint(s); });
  paint(getState());
}
