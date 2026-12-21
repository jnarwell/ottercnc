// Control tools beyond jog and run (A7, parity with the old twin):
//   MDI        one typed G-code line -> POST /api/mdi/plan -> a server plan (preview, Simulated
//              gate, hold to run by id) or the server's refusal, shown in the console. Nothing
//              typed is ever sent to the controller as typed.
//   Resume at  a job from a chosen line or operation (GET /api/job/ops) with the server's safe
//              re-entry (retract, XY, spindle prompt, plunge): POST /api/job/run {from_line}.
//   Demos      placed and sized before planning (cx, cy and the demo's own params); refused here
//              with a reason and a fix when the shape leaves the homed box, and by the server anyway.
//   Sequence   a list of moves (the server's step kinds) planned by /api/move/plan {steps},
//              saved sets in this browser.
import { h, icon, fmt } from '../core/dom.js';
import { segmented, chips, stepper, button } from '../ui/components.js';
import { toast, holdToConfirm } from '../ui/overlay.js';

const MDI_HISTORY = 50;
const DEMO_NUM = ['size', 'dia', 'feed', 'depth', 'step', 'above', 'dwell_s', 'margin'];
const DEMO_LIMITS = { size: [1, 400], dia: [2, 400], feed: [10, 10000], depth: [0.1, 50], step: [0.05, 50], above: [0.5, 50], dwell_s: [0, 10], margin: [0, 20] };
const SEQ_KINDS = [
  { value: 'to', label: 'To', axes: ['x', 'y', 'z'] }, { value: 'xy', label: 'XY', axes: ['x', 'y'] },
  { value: 'lift', label: 'Lift', axes: ['z'] }, { value: 'down', label: 'Down', axes: ['z'] },
  { value: 'by', label: 'By', axes: ['dx', 'dy', 'dz'] }, { value: 'wait', label: 'Wait', axes: ['s'] },
];
const SETS_KEY = 'studio.seq.sets';

export function createTools(app, run, onChange) {
  const tw = () => app.getState().twin || {};

  // ================================================================ MDI
  let modal = { motion: 'G0', distance: 'G90', feed: null };
  const mdiLog = [];
  const history = [];
  let hIdx = -1;
  async function sendMdi(line) {
    const text = String(line || '').trim();
    if (!text) return;
    history.unshift(text); history.length = Math.min(history.length, MDI_HISTORY); hIdx = -1;
    let reply = null;
    const plan = await run.requestPlan({ path: '/api/mdi/plan', body: { line: text, modal }, title: `MDI: ${text.slice(0, 40)}`, source: 'mdi',
      unwrap: d => { reply = d; return d.plan; } });
    if (reply) modal = reply.modal || modal;
    if (reply && !reply.plan) { mdiLog.push({ line: text, kind: 'ok', text: reply.note || 'modal state updated' }); app.set({ plan: null }); }
    else if (plan.ok) mdiLog.push({ line: text, kind: 'ok', text: `planned: ${plan.path.length - 1} moves, ~${plan.est_s ?? '?'} s · play the preview, then hold Run (Run section)${reply && reply.note ? ` · ${reply.note}` : ''}` });
    else { mdiLog.push({ line: text, kind: 'bad', text: `refused: ${plan.why.join(' · ')}` }); toast(plan.why.join(' · '), 'bad', { title: `Refused · ${text.slice(0, 30)}` }); }
    mdiLog.splice(0, Math.max(0, mdiLog.length - MDI_HISTORY));
    paintMdi();
  }
  let mdiHost = null;
  function mdiView() {
    const out = h('div', { class: 'mdilog mono' });
    const modalEl = h('span', { class: 'mdimodal mono dim' });
    const input = h('input', { class: 'mdi', type: 'text', placeholder: 'MDI: one G-code line, e.g. G1 X10 Y5 F600 (planned and previewed, never sent as typed)', 'aria-label': 'MDI line', spellcheck: 'false', autocomplete: 'off' });
    input.addEventListener('keydown', e => {
      if (e.key === 'Enter') { e.preventDefault(); sendMdi(input.value); input.value = ''; }
      else if (e.key === 'ArrowUp' && history.length) { e.preventDefault(); hIdx = Math.min(history.length - 1, hIdx + 1); input.value = history[hIdx]; }
      else if (e.key === 'ArrowDown') { e.preventDefault(); hIdx = Math.max(-1, hIdx - 1); input.value = hIdx < 0 ? '' : history[hIdx]; }
      e.stopPropagation();
    });
    mdiHost = { out, modalEl };
    paintMdi(true);
    return h('div', { class: 'mdibox' }, out, h('div', { class: 'row' }, modalEl, input));
  }
  function paintMdi(fresh = false) {
    if (!mdiHost || (!fresh && !mdiHost.out.isConnected)) return;
    mdiHost.modalEl.textContent = `${modal.motion} ${modal.distance}${modal.feed ? ` F${modal.feed}` : ''}`;
    mdiHost.out.replaceChildren(...mdiLog.slice(-6).map(r => h('div', { class: `ll ${r.kind}` }, h('b', {}, `> ${r.line}`), ` ${r.text}`)));
  }

  // ================================================================ resume at line
  let ops = null, opsFor = '', resumeLine = null, resumeMode = 'air', resumeOpen = false;
  async function loadOps() {
    const j = app.getState().jobStatus || {};
    if (!j.loaded || opsFor === j.id) return;
    opsFor = j.id;
    const r = await app.get('/api/job/ops');
    ops = r.ok ? r.data : { ops: [], error: r.error };
    if (resumeLine == null && ops.first_line) resumeLine = ops.ops && ops.ops[0] ? ops.ops[0].line : ops.first_line + 1;
    onChange();
  }
  function resumeWhy(g) {
    if (!ops) return 'loading the job\'s lines';
    if (ops.error) return ops.error;
    if (resumeLine == null) return 'choose a line';
    const base = resumeMode === 'air' ? g.airWhy : g.realWhy;
    return base.replace('play the path preview through to its end first', 'play the whole job\'s path preview first (Simulated gate)');
  }
  async function doResume() {
    const g = run.jobGates();
    const why = resumeWhy(g);
    if (why) { app.refuse('resume at line', why); return; }
    const body = { mode: resumeMode, comp: g.useComp, require_gates: true, from_line: resumeLine };
    if (resumeMode === 'real') body.confirm = run.routerTicked();
    const r = await app.act('/api/job/run', body, { what: `resume ${resumeMode} at line ${resumeLine}`, okMsg: `Resuming at line ${resumeLine}: retract, XY, ${resumeMode === 'real' ? 'router prompt, ' : ''}plunge` });
    if (r.ok) run.showPath(resumeMode);
  }
  function resumeCard() {
    const j = app.getState().jobStatus || {};
    if (!j.loaded) return null;
    loadOps();
    const g = run.jobGates();
    const head = h('button', { class: 'btn ghost', type: 'button', 'aria-expanded': String(resumeOpen), onclick: () => { resumeOpen = !resumeOpen; onChange(); } }, icon('play', 14), 'Resume at line…');
    if (!resumeOpen) return h('div', { class: 'resume', 'data-sec': 'resume' }, head);
    const why = resumeWhy(g);
    const opChips = ops && ops.ops && ops.ops.length ? chips(ops.ops.map(o => ({ value: o.line, label: o.label, tip: `line ${o.line}` })), resumeLine, v => { resumeLine = v; onChange(); }, { label: 'Operations' }) : h('div', { class: 'note' }, ops && !ops.error ? 'Give a line number' : '');
    const ln = stepper({ value: resumeLine, step: 1, min: (ops && ops.first_line) || 1, max: (ops && ops.last_line) || 1e6, unit: '', digits: 0, label: 'Resume at line', onChange: v => { resumeLine = v; onChange(); } });
    const mode = segmented([{ value: 'air', label: 'Air' }, { value: 'real', label: 'Real' }], resumeMode, v => { resumeMode = v; onChange(); }, { full: true, label: 'Resume mode' });
    const go = holdToConfirm(`Resume ${resumeMode === 'real' ? 'REAL CUT' : 'air cut'} at ${resumeLine ?? '?'}`, doResume, { icon: 'play', kind: resumeMode === 'real' ? 'danger' : 'go' });
    go.dataset.tip = `Hold to start. Z up to clear height, XY over the entry point, ${resumeMode === 'real' ? 'a pause for the router, ' : ''}then a plunge and the job from that line`;
    go.disabled = !!why; if (why) go.dataset.why = why;
    return h('div', { class: 'resume card', 'data-sec': 'resume' }, head,
      opChips, h('div', { class: 'pg' }, h('div', { class: 'l' }, 'Line'), h('div', { class: 'v' }, ln), h('div', { class: 'l' }, 'Mode'), h('div', { class: 'v' }, mode)),
      go, why ? h('div', { class: 'note' }, why) : null);
  }

  // ================================================================ demos, placed
  let demoSet = null; // {d, cx, cy, params}
  function openDemo(d) {
    const t = tw();
    const box = t.box;
    const wz = t.work_zero;
    const centre = wz && wz[0] != null ? [wz[0], wz[1]] : box ? [(box.lo[0] + box.hi[0]) / 2, (box.lo[1] + box.hi[1]) / 2] : t.mpos ? [t.mpos[0], t.mpos[1]] : [-430, -160];
    const params = {};
    for (const k of DEMO_NUM) if (d.params && typeof d.params[k] === 'number') params[k] = d.params[k];
    demoSet = { d, cx: centre[0], cy: centre[1], params, placed: 'cx' in (d.params || {}) };
    onChange();
    document.querySelector('[data-sec="demo"]')?.scrollIntoView({ block: 'nearest' });
  }
  function halfSize() { const p = demoSet.params; return p.size != null ? p.size / 2 : p.dia != null ? p.dia / 2 : 0; }
  /** '' or why the shape leaves the homed box, and a centre that fits */
  function demoFit() {
    const box = tw().box;
    if (!demoSet.placed) return { why: '', fix: null };
    if (!box) return { why: 'needs the machine homed (the box is not known)', fix: null };
    const r = halfSize();
    const bad = [];
    const fix = [demoSet.cx, demoSet.cy];
    [0, 1].forEach(i => {
      const c = i ? demoSet.cy : demoSet.cx, lo = box.lo[i], hi = box.hi[i], a = 'XY'[i];
      if (c - r < lo - 1e-6) { bad.push(`${a} ${fmt(c - r, 1)} is outside ${fmt(lo, 1)}`); fix[i] = lo + r + 1; }
      if (c + r > hi + 1e-6) { bad.push(`${a} ${fmt(c + r, 1)} is past ${fmt(hi, 1)}${t2(a)}`); fix[i] = hi - r - 1; }
    });
    if (2 * r > box.hi[0] - box.lo[0] || 2 * r > box.hi[1] - box.lo[1]) return { why: `a ${fmt(2 * r, 0)} mm shape does not fit in the homed box`, fix: null };
    return { why: bad.join('; '), fix: bad.length ? fix : null };
  }
  const t2 = a => (a === 'X' || a === 'Y' ? ' (near home)' : '');
  function previewDemo() {
    const f = demoFit();
    if (f.why) { app.refuse(`demo ${demoSet.d.title}`, `${f.why}.${f.fix ? ' Use "Move it inside".' : ''}`); return; }
    const params = { ...demoSet.params, ...(demoSet.placed ? { cx: demoSet.cx, cy: demoSet.cy } : {}) };
    run.requestPlan({ path: '/api/demo/plan', body: { id: demoSet.d.id, params }, title: demoSet.d.title, source: 'demo' });
  }
  function demoCard() {
    if (!demoSet) return null;
    const { d } = demoSet;
    const f = demoFit();
    const set = (k, v) => { demoSet = k === 'cx' || k === 'cy' ? { ...demoSet, [k]: v } : { ...demoSet, params: { ...demoSet.params, [k]: v } }; onChange(); };
    const rows = [];
    if (demoSet.placed) {
      rows.push(h('div', { class: 'l' }, 'Centre X'), h('div', { class: 'v' }, stepper({ value: demoSet.cx, step: 5, unit: 'mm', digits: 1, label: 'Centre X (machine)', onChange: v => set('cx', v) })));
      rows.push(h('div', { class: 'l' }, 'Centre Y'), h('div', { class: 'v' }, stepper({ value: demoSet.cy, step: 5, unit: 'mm', digits: 1, label: 'Centre Y (machine)', onChange: v => set('cy', v) })));
    }
    for (const [k, v] of Object.entries(demoSet.params)) {
      const [lo, hi] = DEMO_LIMITS[k] || [0, 1e6];
      rows.push(h('div', { class: 'l' }, k.replace('_s', ' s')), h('div', { class: 'v' }, stepper({ value: v, step: k === 'feed' ? 100 : 1, min: lo, max: hi, unit: k === 'feed' ? 'mm/min' : k === 'dwell_s' ? 's' : 'mm', digits: k === 'feed' ? 0 : 1, label: k, onChange: nv => set(k, nv) })));
    }
    const at = (label, tip, xy) => button(label, { kind: 'ghost', tip, disabled: xy ? '' : 'not available', onClick: () => { demoSet = { ...demoSet, cx: xy[0], cy: xy[1] }; onChange(); } });
    const t = tw();
    const wz = t.work_zero;
    return h('div', { class: 'card', 'data-sec': 'demo' },
      h('div', { class: 'row between' }, h('b', {}, `Demo: ${d.title}`), h('button', { class: 'ib sm', type: 'button', 'aria-label': 'Close demo', onclick: () => { demoSet = null; onChange(); } }, icon('close', 14))),
      h('div', { class: 'note' }, d.desc || ''),
      demoSet.placed ? h('div', { class: 'row wrap' }, at('Here', 'Centre at the tool', t.mpos && [t.mpos[0], t.mpos[1]]), at('Work zero', 'Centre at work X0 Y0', wz && wz[0] != null && [wz[0], wz[1]]), at('Bed centre', 'Centre of the homed box', t.box && [(t.box.lo[0] + t.box.hi[0]) / 2, (t.box.lo[1] + t.box.hi[1]) / 2])) : null,
      h('div', { class: 'pg' }, ...rows),
      f.why ? h('div', { class: 'note bad' }, `✕ ${f.why}`) : demoSet.placed ? h('div', { class: 'note ok' }, '✓ fits inside the homed box') : null,
      f.fix ? button('Move it inside', { icon: 'goto', tip: 'Shift the centre so the whole shape is inside the box', onClick: () => { demoSet = { ...demoSet, cx: f.fix[0], cy: f.fix[1] }; onChange(); } }) : null,
      button('Preview', { icon: 'simulate', kind: 'primary', disabled: f.why ? f.why : '', onClick: previewDemo }));
  }

  // ================================================================ sequence
  let seq = loadSeq();
  function loadSeq() { try { const v = JSON.parse(localStorage.getItem('studio.seq.v1') || 'null'); return v && Array.isArray(v.steps) ? v : { name: 'Sequence', frame: 'machine', steps: [] }; } catch { return { name: 'Sequence', frame: 'machine', steps: [] }; } }
  function saveSeq(n) { seq = n; localStorage.setItem('studio.seq.v1', JSON.stringify(seq)); paintSeq(); }
  const sets = () => { try { const v = JSON.parse(localStorage.getItem(SETS_KEY) || '[]'); return Array.isArray(v) ? v : []; } catch { return []; } };
  let seqHost = null;
  function newStep(kind) {
    const t = tw(), p = (seq.frame === 'work' ? t.wpos : t.mpos) || [0, 0, 0];
    const k = SEQ_KINDS.find(x => x.value === kind);
    const st = { kind };
    for (const a of k.axes) st[a] = a === 's' ? 1 : a.startsWith('d') ? 0 : p['xyz'.indexOf(a)];
    return st;
  }
  function stepRow(st, i) {
    const k = SEQ_KINDS.find(x => x.value === st.kind);
    const upd = (key, v) => saveSeq({ ...seq, steps: seq.steps.map((s, j) => (j === i ? { ...s, [key]: v } : s)) });
    const move = d => { const s = [...seq.steps]; const [x] = s.splice(i, 1); s.splice(Math.max(0, Math.min(s.length, i + d)), 0, x); saveSeq({ ...seq, steps: s }); };
    return h('div', { class: 'seqrow' }, h('span', { class: 'mono dim' }, String(i + 1)), h('b', {}, k.label),
      ...k.axes.map(a => stepper({ value: st[a], step: a === 's' ? 0.5 : 1, unit: a === 's' ? 's' : 'mm', digits: a === 's' ? 1 : 2, label: `${k.label} ${a}`, width: '92px', onChange: v => upd(a, v) })),
      st.kind !== 'wait' ? stepper({ value: st.feed ?? null, step: 100, min: 10, unit: 'F', digits: 0, label: 'Feed (empty = default)', allowEmpty: true, placeholder: 'feed', width: '84px', onChange: v => upd('feed', v ?? undefined) }) : null,
      h('button', { class: 'ib sm', type: 'button', 'aria-label': 'Up', onclick: () => move(-1) }, icon('chevup', 12)),
      h('button', { class: 'ib sm', type: 'button', 'aria-label': 'Down', onclick: () => move(1) }, icon('chevdown', 12)),
      h('button', { class: 'ib sm', type: 'button', 'aria-label': 'Delete step', onclick: () => saveSeq({ ...seq, steps: seq.steps.filter((_, j) => j !== i) }) }, icon('trash', 12)));
  }
  function seqPane(host) {
    seqHost = host;
    paintSeq();
  }
  function paintSeq() {
    if (!seqHost || !seqHost.isConnected) return;
    const add = chips(SEQ_KINDS.map(k => ({ value: k.value, label: `+ ${k.label}` })), null, v => saveSeq({ ...seq, steps: [...seq.steps, newStep(v)] }), { label: 'Add a step' });
    const frame = segmented([{ value: 'machine', label: 'Machine' }, { value: 'work', label: 'Work' }], seq.frame, v => saveSeq({ ...seq, frame: v }), { label: 'Coordinates' });
    const name = h('input', { class: 'tin', type: 'text', value: seq.name, maxlength: '60', 'aria-label': 'Sequence name' });
    name.addEventListener('change', () => saveSeq({ ...seq, name: name.value.trim() || 'Sequence' }));
    const saved = sets();
    const body = (seq.steps || []).map((s, i) => s && s.kind ? s : null).filter(Boolean).map(s => Object.fromEntries(Object.entries(s).filter(([, v]) => v != null)));
    seqHost.replaceChildren(...[h('div', { class: 'panebar' }, name, frame, h('span', { class: 'grow' }),
      button('Save set', { icon: 'save', tip: 'Keep this sequence in this browser', disabled: seq.steps.length ? '' : 'empty', onClick: () => { const s = [...sets().filter(x => x.name !== seq.name), { ...seq }]; localStorage.setItem(SETS_KEY, JSON.stringify(s)); toast(`Saved "${seq.name}"`, 'ok'); paintSeq(); } }),
      button('Clear', { kind: 'ghost', disabled: seq.steps.length ? '' : 'empty', onClick: () => saveSeq({ ...seq, steps: [] }) }),
      button('Preview', { icon: 'simulate', kind: 'primary', disabled: seq.steps.length ? '' : 'add a step first', onClick: () => run.requestPlan({ path: '/api/move/plan', body: { name: seq.name, frame: seq.frame, steps: body }, title: seq.name, source: 'sequence' }) })),
      saved.length ? h('div', { class: 'row wrap' }, h('span', { class: 'note' }, 'Saved:'), ...saved.map(x => h('button', { class: 'chip', type: 'button', onclick: () => saveSeq({ ...x }) }, x.name)),
        h('button', { class: 'chip', type: 'button', 'data-tip': 'Delete the saved set with this name', onclick: () => { localStorage.setItem(SETS_KEY, JSON.stringify(sets().filter(x => x.name !== seq.name))); paintSeq(); } }, icon('trash', 12))) : null,
      h('div', { class: 'seqlist scroll' }, seq.steps.length ? seq.steps.map(stepRow) : h('div', { class: 'empty' }, 'No steps. Add To / XY / Lift / Down / By / Wait; Preview plans it on the server; Run is in the Run section after the preview played.')),
      h('div', { class: 'row seqadd' }, add)].filter(Boolean));
  }

  return {
    mdiView, sendMdi, resumeCard, openDemo, demoCard, seqPane, demoOpen: () => !!demoSet,
    openResume() { resumeOpen = true; onChange(); },
    uiSig: () => [resumeLine, resumeMode, resumeOpen, ops && ops.ops && ops.ops.length, opsFor, demoSet],
    jobChanged() { const j = app.getState().jobStatus || {}; if (!j.loaded || j.id !== opsFor) { opsFor = ''; ops = null; resumeLine = null; } },
  };
}
