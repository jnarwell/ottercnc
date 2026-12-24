// After a STOP on the Cut page: where it stopped (in words, on the path, the program line), whether
// the machine kept its position, the one next step to get going again, and "What happened?".
// The server owns every rule (tools/stoprec.py, jobrun.JobRunner carry): this page only shows the
// stop offer (/api/status job.stop) and the record (bench.last_stop, /api/stops?job=1), and sends
// re-arm / home / restore zero / the resume run with the same gates as any run.
import { h, icon } from '../core/dom.js';
import { button, checkbox } from '../ui/components.js';
import { holdToConfirm, toast } from '../ui/overlay.js';
import * as C from '../core/commands.js';
import { stopNext, stopWords, stopState, putRight } from './stop_logic.js';

export { stopNext, stopWords, stopState };

export function createStopCard(app, job, runOf) {
  const run = { jobGates: () => runOf().jobGates(), showPath: m => runOf().showPath(m) };   // Control's runner, made after this
  let text = null, textFor = '', savedFor = '', lines = null, linesFor = '', recs = {}, dismissed = '';
  let tickRouter = false, tickUntouched = false, onLog = '';
  const offer = () => (app.getState().jobStatus || {}).stop || null;
  const tw = () => app.getState().twin || {};
  function record(o) {
    const last = (app.getState().bench || {}).last_stop;
    if (last && o && last.id === o.stop_id) { recs[last.id] = last; return last; }
    if (o && !recs[o.stop_id]) {
      recs[o.stop_id] = { pending: true };
      app.get('/api/stops?job=1').then(r => { if (r.ok) for (const x of r.data.stops || []) recs[x.id] = x; app.kick(); });
    }
    return o ? recs[o.stop_id] : null;
  }
  function loadLines(o) {
    const k = `${o.stop_id}:${o.line}`;
    if (!o.line || linesFor === k) return;
    linesFor = k;
    app.get(`/api/job/lines?at=${o.line}&n=1`).then(r => { lines = r.ok ? r.data : null; app.kick(); });
  }
  /** the job's history gets one entry per stop, with the person's words once given */
  function logOnce(o, rec) {
    if (!o || onLog === o.stop_id) return;
    onLog = o.stop_id;
    const seen = (job.doc().job.log || []).some(e => e.stop === o.stop_id);
    if (!seen) job.log('cut', `${stopWords(o, rec)}${rec && rec.why_not_clean ? ' (position may be lost)' : ''}`, { stop: o.stop_id });
  }
  async function resume(o) {
    const g = run.jobGates();
    if (tw().tripped) {
      const r0 = await app.act('/api/rearm', {}, { what: 're-arm' });
      if (!r0.ok) return;
    }
    const body = { mode: o.mode, from_line: o.line, after_stop: o.stop_id, require_gates: true, comp: g.useComp };
    if (o.mode === 'real') Object.assign(body, { confirm: tickRouter === true, untouched: tickUntouched === true });
    const r = await app.act('/api/job/run', body, { what: `resume at line ${o.line}`, okMsg: `Resuming at line ${o.line}: up to clear height, over the point, ${o.mode === 'real' ? 'a pause for the router, ' : ''}then down` });
    if (r.ok) { tickRouter = tickUntouched = false; run.showPath(o.mode); }
  }
  async function saveText(o) {
    const t = (text ?? '').trim();
    const r = await app.act('/api/stop/reason', { id: o.stop_id, text: t }, { what: 'save what happened' });
    if (!r.ok) return;
    savedFor = `${o.stop_id}:${t}`;
    recs[o.stop_id] = r.data;
    if (t) job.log('cut', `Stop at line ${o.line ?? '?'}: ${t}`, { stop: o.stop_id });
    toast('Saved with the stop record.', 'ok');
    job.paint();
  }
  function actionFor(o, nx) {
    const real = o.mode === 'real';
    if (nx.step === 'rearm') return button('Re-arm', { icon: 'rearm', kind: 'primary', tip: 'Checks the machine is still, then watches it again', onClick: () => C.run('studio.control.rearm') });
    if (nx.step === 'home') return button('Home', { icon: 'home', kind: 'primary', onClick: () => C.run('studio.control.home') });
    if (nx.step === 'zero') return button('Restore Work Zero', { icon: 'history', kind: 'primary', tip: 'The zero the stopped run used. Z holds only with the same tool in.', onClick: () => C.run('studio.control.restorezero') });
    if (nx.step === 'restart' || nx.step === 'blocked' || nx.step === 'wait') return null;
    const label = `Resume ${real ? 'the REAL CUT' : 'the air cut'} from line ${o.line}`;
    const go = holdToConfirm(label, () => resume(o), { icon: 'play', kind: real ? 'danger' : 'go' });
    go.dataset.tip = `Hold to start. ${tw().tripped ? 'Re-arms, then ' : ''}Z up to clear height, over the point, ${real ? 'a pause for the router, ' : ''}then down and on from line ${o.line}`;
    const why = !real ? '' : !tickRouter ? 'tick: router on at speed, stock clamped' : !tickUntouched ? 'tick: tool and stock not touched since the stop' : '';
    go.disabled = !!why; if (why) go.dataset.why = why;
    if (!real) return go;
    return h('div', { class: 'stack' },
      checkbox('Router on at speed, stock clamped', tickRouter, v => { tickRouter = v; job.paint(); }),
      checkbox('Tool and stock not touched since the stop', tickUntouched, v => { tickUntouched = v; job.paint(); }), go);
  }
  return {
    /** shown instead of the normal next step while a stopped run's offer stands */
    active() { const o = offer(), j = app.getState().jobStatus || {}; return !!o && !j.running && dismissed !== o.stop_id; },
    sig() { const o = offer(), t = tw(); return JSON.stringify([o, t.tripped, t.homed, t.connected, lines && lines.at, dismissed, tickRouter, tickUntouched, !!record(o)]); },
    marker() {
      const o = offer();
      if (!o || !o.mpos || !this.active()) return null;
      return { at: o.mpos, line: o.line };
    },
    render() {
      const o = offer();
      const rec = record(o);
      loadLines(o);
      logOnce(o, rec && !rec.pending ? rec : null);
      const nx = stopNext(o, tw());
      // one box per stop: a new stop starts empty (or with what was saved for it)
      if (textFor !== o.stop_id) { text = (rec && rec.what_happened) || ''; textFor = o.stop_id; }
      else if (text === '' && rec && rec.what_happened) text = rec.what_happened;
      const box = h('textarea', { class: 'stopwhy', rows: 2, maxlength: 2000, placeholder: 'What happened? (optional: a chip, a clamp, the sound, a wrong zero…)', 'aria-label': 'What happened?' });
      box.value = text;
      box.addEventListener('input', () => { text = box.value; });
      box.addEventListener('keydown', e => e.stopPropagation());   // typing here is never a shortcut (Space = hold)
      const saved = savedFor === `${o.stop_id}:${(text ?? '').trim()}` || (rec && !rec.pending && (rec.what_happened || '') === (text ?? '').trim() && text.trim());
      const ex = lines && lines.lines ? h('pre', { class: 'stoplines mono', 'aria-label': 'Program around the stop' },
        ...lines.lines.map(l => h('div', { class: l.line === o.line ? 'at' : '' }, h('span', { class: 'ln' }, String(l.line)), l.text))) : null;
      const act = actionFor(o, nx);
      return h('div', { class: `card stopcard ${o.clean ? 'clean' : 'lost'}`, 'data-stop': o.stop_id },
        h('div', { class: 'row between' }, h('div', { class: 'row' }, icon('stop', 16), h('b', {}, stopWords(o, rec && !rec.pending ? rec : null))),
          h('span', { class: `badge ${o.clean || putRight(o) ? 'ok' : 'warn'}` }, o.clean ? 'Position kept' : putRight(o) ? 'Homed, zero restored' : 'Position may be lost')),
        // the badge already says kept / lost / put right: the note only says why it may be lost, and who stopped it
        (() => { const why = !o.clean && !putRight(o) && o.why_not_clean ? `Why: ${o.why_not_clean}.` : '';
          const by = rec && rec.by && rec.by !== 'person' ? `Stopped by the ${rec.by}${rec.reason ? `: ${rec.reason}` : ''}.` : '';
          return why || by ? h('div', { class: 'note' }, [why, by].filter(Boolean).join(' ')) : null; })(),
        ex,
        nx.why ? h('div', { class: `note ${nx.step === 'blocked' ? 'bad' : ''}` }, nx.why) : null,
        act,
        h('div', { class: 'stopwhybox' }, box,
          h('div', { class: 'row' }, button(saved ? 'Saved' : 'Save', { icon: saved ? 'check' : 'save', disabled: saved ? 'saved' : '', onClick: () => saveText(o) }),
            h('span', { class: 'grow' }),
            button('Start over instead', { kind: 'ghost', tip: 'Hide this and run the whole program from the beginning (the normal gates)', onClick: () => { dismissed = o.stop_id; job.paint(); } }))));
    },
  };
}
