// The setup assistant: the one frame every setup in OtterCNC runs in (first run, add a machine,
// import, every machine test). Built on the macOS Setup Assistant and Windows 11 OOBE structure
// (docs/ux/SETUP-FRAME.md): one question per page, the same layout on every page, nothing on a
// page that the page does not need.
//
//   runSetup(app, flow) -> Promise<state | null>       (null when the person closes it)
//
// flow  = { id, title, state?: {}, steps: [step...], closable?: true, onDone?(state), onClose?(state),
//           onHelp?(snapshot) }
// step  = { id, title, line,                         title + ONE sentence, always (either may be a function of state)
//           visual?: { icon } | { image, alt, height? } | { view(el, ctx) -> cleanup } | { camera(el, ctx) -> cleanup }
//                    (ctx = { app, state, refresh() }: refresh asks canContinue again when the machine changed)
//                    | { reading: { unit, label?, digits?, key? } }  (optional; most pages have none; key: shows state[key]
//                      on a page with no wait action)
//           body?:   { type: 'choice', key, options: [{ value, title, sub?, icon?, note?, footprint?: [x, y] }], grid? }
//                    (footprint: a size tile drawn as its bed, X x Y, to one scale across the grid)
//                  | { type: 'tiles',  key, options: [{ value, title, icon?, only? }], min? }   (only: 'None of these')
//                    options may be a function (state) -> [...]: the page redraws when the list changes
//                    (found machines). note: a line in the list that cannot be chosen ("Looking…").
//                    art: () -> an element drawn on a tile in place of its icon (tiles and grid)
//                    grid: a single choice drawn as tiles (a picture grid, Apple's region page as icons)
//                  | { type: 'field',  key, label?, unit?, number?, min?, max?, placeholder?, optional?, multiline?, minItems?, itemWord? }
//                  | { type: 'review', rows(state) -> [{ label, value, step? }] }
//                  | { type: 'actions', buttons: [{ label, icon?, run(ctx) -> Promise }] }   (nudge buttons: one runs at a time)
//           action?: { kind: 'confirm', ok? }
//                  | { kind: 'run',  run(ctx) -> Promise, working, done?, advance?: 'auto'|'manual', onCancel?(ctx) }
//                  | { kind: 'wait', watch(ctx, push) -> unsubscribe, until(reading, state), waiting, met?,
//                      timeoutMs?, timeoutText?, onCancel?(ctx) }
//           when?(state) -> bool,  later?: { label, set?, onError? },  next?: label,  canContinue?(state) -> true | reason,
//           onNext?(state),         (called once the page's Continue is accepted, before the next page; not on Back or later)
//           noBack?,                (a page after something that should not run twice, e.g. a result)
//           enter?(ctx) -> cleanup  (runs while the page is shown: a live scan; ctx.set redraws the page),
//           save?(state, app)       (the page's answer is kept as soon as the person goes on: save as you go) }
//   later.onError: the link shows only once the step's action failed or was stopped ("Skip this test").
//   A wait's push(r) may be an Error: the page shows it as its error (Try again).
//   A run may ask the person something while it works: ctx.prompt({ text, field?, unit?, answer(value) }) shows
//   it under the working words with a Continue (or Send, with a number field); ctx.prompt(null) clears it.
//
// What only the person may make happen (the facts an agent's command is checked against on the server,
// agentapi/setup_relay.py; true or a function of the answers so far):
//   step.moves     the page moves the machine (its run, its wait, its buttons): an agent never lands on it,
//                  retries it or presses its buttons
//   step.approves  the page's run approves as the person (a Learn session approval): an agent never lands on it
//   step.human     going on from this page (Continue or its later link) is the person's word (a reason string,
//                  or true): saving a result to the profile, consent to share data
//   step.confirms  (Learn) the page records the person's check at the machine
//   flow.cuts      the flow ends in a real cut: every confirm page in it is the person's
//   flow.readOnlyMachine  the machine is only read (a Haas): the sheet carries no STOP of its own
//   A confirm page with a page that moves anywhere after it is the person's too (bed clear, path clear).
//
// The buttons and the keyboard call the same runner functions an agent reaches through
// app.setup (current(), next(), back(), choose(v), toggle(v), field(text), later(), retry(),
// cancel(), help(), goTo(id), close(), press(i), answer(value)). No dropdown anywhere: choices are rows, tiles or fields
// (test/setup.test.mjs fails the build if this file or a flow makes one).
import { h, icon } from '../core/dom.js';
import { parseExpr } from '../core/expr.js';
import { plainError } from '../core/humane.js';
import { startRelay } from './setup_relay.js';

const LENGTH = new Set(['mm', 'in', 'cm', 'um', 'µm']);
/** a body's options now (a list, or a list made from the answers so far) */
export const optionsOf = (b, state) => (typeof b.options === 'function' ? b.options(state || {}) || [] : b.options || []);
/** a page's title or line: a string, or one made from the answers so far (the last page says what was added) */
export const textOf = (t, state) => (typeof t === 'function' ? t(state || {}) : t) || '';
const pickable = (b, state) => optionsOf(b, state).filter(o => !o.note);
const ACTIVE = new Set(['running', 'waiting']);

// ------------------------------------------------------------------ field values (pure)
/** a field's placeholder reads as an example, never as a value already typed: "e.g. 12". A
 *  placeholder that is words ("Not known") is shown as written. */
export function placeholderOf(b) {
  const p = String((b && b.placeholder) || '');
  return /^[-+]?[\d.,/ ]+$/.test(p) || /^\d+(\.\d+){3}$/.test(p) ? `e.g. ${p}` : p;
}

/** a typed field value -> { value, error }. Lengths take expressions and units ("1/4 in"), stored in
 *  the field's unit; other units take a plain number. */
export function parseField(body, text) {
  const t = String(text ?? '').trim();
  if (!t) return { value: null, error: '' };   // empty: Continue stays off unless optional
  if (body.multiline || (!body.number && !body.unit)) return { value: t, error: '' };
  let v;
  try {
    if (LENGTH.has(body.unit)) {
      const scale = body.unit === 'in' ? 25.4 : body.unit === 'cm' ? 10 : body.unit === 'mm' ? 1 : 0.001;
      v = parseExpr(t, {}, { unitScale: scale }) / scale;
    } else {
      const m = /^[-+]?(\d+\.?\d*|\.\d+)(e[-+]?\d+)?/i.exec(t.replace(/,/g, ''));
      if (!m) throw new Error('nan');
      v = parseFloat(m[0]);
    }
  } catch { return { value: null, error: 'Type a number.' }; }
  if (!Number.isFinite(v)) return { value: null, error: 'Type a number.' };
  const u = body.unit ? ` ${body.unit}` : '';
  if (body.min != null && v < body.min) return { value: null, error: `Use ${body.min}${u} or more.` };
  if (body.max != null && v > body.max) return { value: null, error: `Use ${+Number(body.max).toPrecision(4)}${u} or less.`, over: true };
  return { value: v, error: '' };
}

// ------------------------------------------------------------------ the runner (pure, no DOM)
/** The flow as a state machine. opts: { app, onChange(snapshot), timers: { set, clear } } */
export function createRunner(flow, opts = {}) {
  const app = opts.app || null;
  const timers = opts.timers || { set: (f, ms) => setTimeout(f, ms), clear: t => clearTimeout(t) };
  // a page that went on by itself ignores Continue for a moment: a press meant for the page that just
  // left must not confirm the one that replaced it (e.g. "Clamped" right after "At the test spot")
  const now = opts.now || (() => Date.now());
  const SETTLE_MS = opts.settleMs ?? 0;   // the real window (runSetup) passes 450: a click meant for the page that just left is ignored
  let autoAt = -Infinity;
  const steps = flow.steps || [];
  const state = { ...(flow.state || {}) };
  const history = [];          // indices of the pages actually shown, for Back
  const fieldText = {};        // what the person typed, per field key (kept when they go back)
  let index = -1, status = 'idle', message = '', error = '', reading = null, fieldError = '';
  let returnTo = -1, token = 0, ctl = null, unwatch = null, timer = 0, finished = false, closed = false;
  let leave = null, leaveCtl = null;   // the shown page's enter() cleanup
  let tried = false;           // a field's error shows once Continue was pressed or the box was left, not on every key
  let ask = null;              // what a running action asks the person now (ctx.prompt)
  let pressing = -1;           // the actions button whose run is going
  let result = null;
  const done = new Promise(r => { result = r; });

  const step = () => steps[index] || null;
  const visibleIn = (i, st) => { const s = steps[i]; return !!s && (!s.when || !!s.when(st)); };
  const visible = i => visibleIn(i, state);
  const emit = () => { if (opts.onChange) opts.onChange(snapshot()); };

  function clearAction() {
    token++;
    timers.clear(timer); timer = 0;
    if (ctl) { ctl.abort(); ctl = null; }
    ask = null;
    if (unwatch) { try { unwatch(); } catch { /* the source is gone already */ } unwatch = null; }
  }

  function ctx(signal) {
    return {
      app, state, signal, flow: flow.id, step: step() && step().id,
      set(patch) { Object.assign(state, patch); emit(); },
      say(text) { message = text; emit(); },      // a plain-language progress update
      prompt(p) { if (signal && signal.aborted) return; ask = p || null; emit(); },
    };
  }

  function stopPage() {
    if (leaveCtl) { leaveCtl.abort(); leaveCtl = null; }
    if (leave) { const f = leave; leave = null; try { f(); } catch { /* the page's source is gone */ } }
  }

  function enter(i) {
    clearAction();
    stopPage();
    index = i; status = 'idle'; message = ''; error = ''; reading = null; pressing = -1;
    const s = step(), b = s.body;
    tried = false; fieldError = '';
    if (s.enter) {
      leaveCtl = new AbortController();
      try { const f = s.enter(ctx(leaveCtl.signal)); if (typeof f === 'function') leave = f; } catch (e) { console.warn('setup enter', e); }
    }
    if (s.action && s.action.kind === 'run') startRun();
    else if (s.action && s.action.kind === 'wait') startWait();
    else emit();
  }

  function startRun() {
    const a = step().action, my = ++token;
    ctl = new AbortController();
    status = 'running'; message = a.working || 'Working…'; error = ''; emit();
    let p;
    try { p = Promise.resolve(a.run(ctx(ctl.signal))); } catch (e) { p = Promise.reject(e); }
    p.then(() => {
      if (my !== token) return;
      ctl = null; status = 'done'; message = a.done || 'Done.'; emit();
      if (a.advance !== 'manual') timer = timers.set(() => { if (my === token && status === 'done') { next(true); autoAt = now(); } }, a.doneMs ?? 900);
    }, e => {
      if (my !== token) return;
      ctl = null; status = 'error'; error = sentence(e); emit();
    });
  }

  function startWait() {
    const a = step().action, my = ++token;
    ctl = new AbortController();
    status = 'waiting'; message = a.waiting || 'Waiting…'; error = ''; emit();
    const push = r => {
      if (my !== token || status !== 'waiting') return;
      if (r instanceof Error) { clearAction(); status = 'error'; error = sentence(r); emit(); return; }
      reading = r;
      if (a.until(r, state)) {
        status = 'met'; message = a.met || 'Done.'; emit();
        if (unwatch) { const u = unwatch; unwatch = null; try { u(); } catch { /* gone */ } }
        timers.clear(timer);
        timer = timers.set(() => { if (my === token && status === 'met') { next(true); autoAt = now(); } }, a.metMs ?? 700);
      } else emit();
    };
    if (a.timeoutMs) timer = timers.set(() => {
      if (my !== token || status !== 'waiting') return;
      clearAction(); status = 'error'; error = a.timeoutText || `Nothing yet after ${Math.round(a.timeoutMs / 1000)} s.`; emit();
    }, a.timeoutMs);
    try {
      const u = a.watch(ctx(ctl.signal), push);
      if (my === token && status === 'waiting') unwatch = typeof u === 'function' ? u : null;
      else if (typeof u === 'function') u();
    } catch (e) { if (my === token) { clearAction(); status = 'error'; error = sentence(e); emit(); } }
  }

  function sentence(e) {
    let s = plainError(e && e.message ? e.message : e) || 'Something went wrong.';
    s = s.charAt(0).toUpperCase() + s.slice(1);
    return /[.!?]$/.test(s) ? s : `${s}.`;
  }

  /** true, or the reason Continue is off (shown nowhere as an error: the button is just off) */
  function canContinue() {
    const s = step();
    if (!s || finished || closed) return 'closed';
    if (s.action && (s.action.kind === 'run' || s.action.kind === 'wait')) {
      if (!['done', 'met'].includes(status)) return status === 'error' ? error : 'Not finished yet.';
    }
    if (pressing >= 0) return 'Moving.';
    const b = s.body;
    if (b && b.type === 'choice' && !pickable(b, state).some(o => o.value === state[b.key])) return 'Choose one.';
    if (b && b.type === 'tiles' && (state[b.key] || []).length < (b.min || 0)) return `Choose at least ${b.min}.`;
    if (b && b.type === 'field') {
      const t = fieldText[b.key] ?? (state[b.key] != null ? String(state[b.key]) : '');
      const r = parseField(b, t);
      if (r.error) return r.error;
      if (r.value == null && !b.optional) return 'Fill this in.';
      if (b.minItems && r.value != null) {   // rows: one per line; any other itemWord: separated by spaces or commas
        const n = String(r.value).split((b.itemWord || 'rows') === 'rows' ? /\n/ : /[\s,]+/).filter(x => x.trim()).length;
        if (n < b.minItems) return `At least ${b.minItems} ${b.itemWord || 'rows'}; ${n} so far.`;
      }
    }
    if (s.canContinue) { const c = s.canContinue(state); if (c !== true) return c || 'Not ready.'; }
    return true;
  }

  function forwardFrom(i) {
    if (returnTo >= 0 && visible(returnTo)) { const r = returnTo; returnTo = -1; return r; }
    for (let j = i + 1; j < steps.length; j++) if (visible(j)) return j;
    return -1;
  }

  function advance() {
    const nx = forwardFrom(index);
    history.push(index);
    if (nx < 0) { finish(); return true; }
    enter(nx);
    return true;
  }

  function finish() {
    clearAction(); stopPage(); finished = true; status = 'finished';
    emit();
    if (flow.onDone) flow.onDone(state);
    result(state);
  }

  // ---------------------------------------------------------------- the verbs (buttons, keys, agents)
  // pressedAt: when the button went down (a click). A press that began before the page went on by itself
  // was meant for the page that left and is ignored; a later one always counts. Without it (Enter, an agent),
  // the settle window applies.
  function next(auto = false, pressedAt = null) {
    if (finished || closed) return false;
    if (auto !== true && (pressedAt != null ? pressedAt < autoAt : now() - autoAt < SETTLE_MS)) return false;
    const ok = canContinue();
    if (ok !== true) { const b = step().body; if (b && b.type === 'field') { tried = true; fieldError = ok; emit(); } return false; }
    const s = step(), b = s.body;
    if (b && b.type === 'field') {
      const r = parseField(b, fieldText[b.key] ?? (state[b.key] != null ? String(state[b.key]) : ''));
      state[b.key] = r.value;
    }
    if (s.action && s.action.kind === 'confirm' && s.action.key) state[s.action.key] = true;
    if (s.onNext) { try { s.onNext(state); } catch (e) { console.warn('setup onNext', e); } }
    keep(s);
    return advance();
  }

  function keep(s) {
    if (!s.save) return;
    try { Promise.resolve(s.save(state, app)).catch(e => console.warn('setup save', e)); } catch (e) { console.warn('setup save', e); }
  }

  function back() {
    if (finished || closed) return false;
    if (ACTIVE.has(status)) { cancel(); return true; }
    if (step() && step().noBack) return false;
    if (!history.length) { if (flow.closable !== false) close(); return false; }
    returnTo = -1;
    let prev = history.pop();
    while (history.length && !visible(prev)) prev = history.pop();   // an answer since made a page moot
    if (!visible(prev)) return false;
    enter(prev);
    return true;
  }

  function choose(value) {
    const b = step() && step().body;
    if (!b || b.type !== 'choice' || !pickable(b, state).some(o => o.value === value)) return false;
    state[b.key] = value; emit();
    return true;
  }

  function toggle(value) {
    const b = step() && step().body;
    const opts = b && b.type === 'tiles' ? pickable(b, state) : [];
    if (!opts.some(o => o.value === value)) return false;
    const only = new Set(opts.filter(o => o.only).map(o => o.value));
    let cur = new Set(state[b.key] || []);
    if (cur.has(value)) cur.delete(value);
    else if (only.has(value)) cur = new Set([value]);                       // "None of these" clears the rest
    else { cur.add(value); only.forEach(v => cur.delete(v)); }
    state[b.key] = opts.map(o => o.value).filter(v => cur.has(v));   // in the page's order
    emit();
    return true;
  }

  function field(text) {
    const b = step() && step().body;
    if (!b || b.type !== 'field') return false;
    fieldText[b.key] = String(text ?? '');
    const r = parseField(b, text);
    fieldError = tried || r.over ? r.error : '';   // more typing never makes a too-large number fit
    if (!r.error) state[b.key] = r.value;
    emit();
    return !r.error;
  }

  /** the person left the box: a value that cannot be used says why (Continue is off, so it never could) */
  function leaveField() {
    const b = step() && step().body;
    if (!b || b.type !== 'field' || finished || closed) return;
    const e = parseField(b, fieldText[b.key] ?? '').error;
    if (e && e !== fieldError) { tried = true; fieldError = e; emit(); }
  }

  const laterShown = () => { const s = step(); return !!(s && s.later) && !finished && !closed && (!s.later.onError || ['error', 'stopped'].includes(status)); };
  function later() {
    const s = step();
    if (!laterShown()) return false;
    clearAction();
    if (s.later.set) Object.assign(state, s.later.set);
    keep(s);
    return advance();
  }

  function retry() {
    const a = step() && step().action;
    if (!a || !['error', 'stopped'].includes(status)) return false;
    if (a.kind === 'run') startRun(); else if (a.kind === 'wait') startWait(); else return false;
    return true;
  }

  function cancel() {
    if (!ACTIVE.has(status)) return false;
    const a = step().action, c = ctx(ctl ? ctl.signal : undefined);
    clearAction();
    status = 'stopped'; message = ''; error = a.stoppedText || 'Stopped.';
    if (a.onCancel) { try { a.onCancel(c); } catch { /* still stopped here */ } }
    emit();
    return true;
  }

  /** an actions button: its run goes on its own (one at a time); a failure is one sentence on the page */
  function press(i) {
    const b = step() && step().body;
    if (!b || b.type !== 'actions' || !b.buttons[i] || pressing >= 0 || finished || closed) return false;
    const my = token;
    pressing = i; error = ''; emit();
    let p;
    try { p = Promise.resolve(b.buttons[i].run(ctx())); } catch (e) { p = Promise.reject(e); }
    p.then(() => { if (my !== token) return; pressing = -1; emit(); },
      e => { if (my !== token) return; pressing = -1; error = sentence(e); emit(); });
    return true;
  }

  /** the person's answer to what a running action asked (ctx.prompt) */
  function answer(value) {
    if (!ask || status !== 'running') return false;
    const a = ask;
    try { a.answer(value); } catch (e) { error = sentence(e); emit(); return false; }
    return true;
  }

  function goTo(id) {
    const i = steps.findIndex(s => s.id === id);
    if (i < 0 || !visible(i) || finished || closed) return false;
    history.push(index);
    returnTo = index;
    enter(i);
    return true;
  }

  function help() {
    const snap = snapshot();
    if (flow.onHelp) flow.onHelp(snap);
    else if (opts.onHelp) opts.onHelp(snap);
    return snap;
  }

  function close() {
    if (finished || closed) return false;
    const a = step() && step().action;
    const wasActive = ACTIVE.has(status);
    const c = ctx(ctl ? ctl.signal : undefined);
    clearAction();
    stopPage();
    if (wasActive && a && a.onCancel) { try { a.onCancel(c); } catch { /* closing anyway */ } }
    closed = true; status = 'closed';
    emit();
    if (flow.onClose) flow.onClose(state);
    result(null);
    return true;
  }

  // ---------------------------------------------------------------- what an agent may make happen (facts)
  const flag = (v, st) => { try { return typeof v === 'function' ? v(st) : v; } catch { return true; } };   // a marker that fails counts as set
  const movesAt = (i, st) => !!(steps[i] && flag(steps[i].moves, st));
  const approvesAt = (i, st) => !!(steps[i] && flag(steps[i].approves, st));
  const goesOn = s => !!(s && s.action && ((s.action.kind === 'run' && s.action.advance !== 'manual') || s.action.kind === 'wait'));
  /** landing on page i, and on through the pages that go on by themselves (every later page counts
   *  until one that waits for the person and shows now: a run may change which pages show) */
  function reach(i, st = state) {
    if (i < 0) return { to: 'finish', moves: false, approves: false };
    const out = { to: steps[i].id, moves: false, approves: false };
    for (let j = i; j < steps.length; j++) {
      if (j > i && !goesOn(steps[j]) && visibleIn(j, st)) break;
      out.moves = out.moves || movesAt(j, st);
      out.approves = out.approves || approvesAt(j, st);
      if (j === i && !goesOn(steps[i])) break;
    }
    return out;
  }
  function firstAfter(i, st) {
    if (returnTo >= 0 && visibleIn(returnTo, st)) return returnTo;
    for (let j = i + 1; j < steps.length; j++) if (visibleIn(j, st)) return j;
    return -1;
  }
  function backTarget() {
    if (ACTIVE.has(status)) return null;   // Back is Cancel while it works
    if (!history.length || (step() && step().noBack)) return null;
    const h2 = history.slice();
    let prev = h2.pop();
    while (h2.length && !visible(prev)) prev = h2.pop();
    return visible(prev) ? prev : null;
  }
  function agentFacts() {
    const s = step();
    if (!s || finished || closed) return null;
    const a = s.action;
    const human = flag(s.human, state);
    const cur = { step: s.id, confirm: !!(a && a.kind === 'confirm'), attests: !!(s.confirms && s.confirms.length),
      measured: !!s.measured || !!(s.confirms && s.confirms.length),   // a reading the person takes off an instrument
      human: human ? (typeof human === 'string' ? human : true) : false, moves: movesAt(index, state),
      leads_to_motion: !!flow.cuts || steps.some((_, j) => j > index && movesAt(j, state)) };
    const out = { cur, next: canContinue() === true ? reach(firstAfter(index, state)) : null, later: null, back: null, retry: null, goTo: {} };
    if (laterShown()) { const st2 = { ...state, ...(s.later.set || {}) }; out.later = reach(firstAfter(index, st2), st2); }
    const b = backTarget();
    if (b != null) out.back = reach(b);
    if (a && ['error', 'stopped'].includes(status) && (a.kind === 'run' || a.kind === 'wait')) out.retry = reach(index);
    steps.forEach((x, j) => { if (visible(j)) out.goTo[x.id] = reach(j); });
    return out;
  }

  // a page's words may read the open setup (app.setup.current()) while this snapshot is being made:
  // that inner read gets the answers only, not another full snapshot
  let snapping = 0;
  function snapshot() {
    if (snapping) return { flow: flow.id, step: step() ? step().id : null, index, state: JSON.parse(JSON.stringify(state)), status, inner: true };
    snapping++;
    try { return fullSnapshot(); } finally { snapping--; }
  }
  function fullSnapshot() {
    const s = step();
    const ok = s ? canContinue() : 'closed';
    const a = s && s.action;
    const b = s && s.body;
    const opts = b && b.options ? optionsOf(b, state) : null;
    return {
      heading: s ? textOf(s.title, state) : '', line: s ? textOf(s.line, state) : '',
      choices: opts ? opts.map(o => ({ value: o.value, title: o.title, ...(o.sub ? { sub: o.sub } : {}), ...(o.note ? { note: true } : {}), ...(o.only ? { only: true } : {}) })) : null,
      selected: b && b.key ? (state[b.key] ?? null) : null,
      field: b && b.type === 'field' ? { key: b.key, label: b.label || '', unit: b.unit || '', number: !!(b.number || LENGTH.has(b.unit)), optional: !!b.optional, multiline: !!b.multiline, placeholder: b.placeholder || '' } : null,
      buttons: b && b.type === 'actions' ? b.buttons.map(x => x.label) : null,
      nextLabel: s ? s.next || (a && a.kind === 'confirm' ? a.ok || 'OK' : 'Continue') : '',
      laterLabel: s && s.later ? s.later.label || 'Set up later' : '',
      agent: agentFacts(),
      flow: flow.id, title: flow.title || '', step: s ? s.id : null, index,
      body: s && s.body ? s.body.type : null, action: a ? a.kind : null,   // what the page asks for (an agent reads this)
      options: opts ? opts.map(o => o.value) : null,
      page: history.length + 1,
      state: JSON.parse(JSON.stringify(state)),
      status, message, error, reading, fieldError, pressing,
      prompt: ask ? { text: ask.text, field: ask.field || null, unit: ask.unit || '' } : null,
      text: s && s.body && s.body.type === 'field' ? fieldText[s.body.key] ?? (state[s.body.key] != null ? String(state[s.body.key]) : '') : null,
      canContinue: ok === true, reason: ok === true ? '' : ok,
      can: {
        back: !finished && !closed && (ACTIVE.has(status) || (history.length > 0 && !(s && s.noBack))),
        close: !finished && !closed && flow.closable !== false,
        next: ok === true, later: laterShown(),
        retry: !!a && ['error', 'stopped'].includes(status), cancel: ACTIVE.has(status), help: !!s && !finished && !closed,
      },
      finished, closed,
    };
  }

  function start() {
    const first = steps.findIndex((_, i) => visible(i));
    if (first < 0) { finish(); return; }
    enter(first);
  }

  // refresh: a page whose canContinue reads something outside the answers (the machine) asks again
  return { start, next, back, choose, toggle, field, leaveField, later, retry, cancel, goTo, help, close, press, answer, snapshot, done,
    step, get state() { return state; }, refresh: () => { if (!finished && !closed) emit(); } };
}

// ------------------------------------------------------------------ keys (pure)
/** which runner verb a key press means on the sheet: 'next' | 'back' | 'cancel' | null */
export function keyCommand(e, snap) {
  if (!e || e.isComposing) return null;
  const mod = e.metaKey || e.ctrlKey;
  if (e.key === 'Escape') return snap && snap.can.cancel ? 'cancel' : 'back';
  if (mod && e.key === '[') return snap && snap.can.cancel ? 'cancel' : 'back';
  if (e.key === 'Enter' && !mod && !e.shiftKey && !e.altKey) {
    const t = e.target;
    const tag = t && t.tagName;
    if (tag === 'TEXTAREA') return null;
    if (tag === 'BUTTON' && !(t.classList && t.classList.contains('sa-row'))) return null;   // the focused button clicks itself
    return 'next';
  }
  return null;
}

// ------------------------------------------------------------------ the sheet (DOM)
let open = null;   // the one sheet on screen: { runner, flow, root }

/** The agent-facing view of the open setup: the same verbs the buttons use. */
export function installSetup(app) {
  const r = () => (open ? open.runner : null);
  const call = (verb, ...a) => (r() ? r()[verb](...a) : false);
  app.setup = {
    run: flow => runSetup(app, flow),
    current: () => (r() ? r().snapshot() : null),
    next: () => call('next'), back: () => call('back'), choose: v => call('choose', v), toggle: v => call('toggle', v),
    field: t => call('field', t), later: () => call('later'), retry: () => call('retry'), cancel: () => call('cancel'),
    help: () => call('help'), goTo: id => call('goTo', id), close: () => call('close'),
    press: i => call('press', i), answer: v => call('answer', v),
    lastHelp: null,
  };
  return app.setup;
}

export function runSetup(app, flow) {
  if (!app.setup) installSetup(app);
  if (open) open.runner.close();
  const layer = document.getElementById('layer') || document.body;
  const prevFocus = document.activeElement;
  const root = h('div', { class: 'sa', role: 'dialog', 'aria-modal': 'true', 'aria-label': flow.title || 'Setup', 'data-flow': flow.id });
  const card = h('div', { class: 'sa-card' });
  root.append(card);
  layer.append(root);

  let shown = -1, cleanup = null, paintBody = null, paintVisual = null, last = null, bodySig = '', bodyNode = null;
  let helpFor = null;   // the page Get help was pressed on: its one sentence shows under the status
  let relay = null;     // the person's own agent (agentapi/setup_relay.py): it reads this page and acts on it
  const runner = createRunner(flow, { settleMs: 450,
    app,
    onChange: snap => { last = snap; if (helpFor !== null && helpFor !== snap.index) helpFor = null; paint(snap); if (relay) relay.push(); },
    onHelp: snap => {
      app.setup.lastHelp = snap;
      window.dispatchEvent(new CustomEvent('setup-help', { detail: snap }));
      if (app.post) app.post('/api/setup/help', { snapshot: snap }).catch(() => {});   // the agent's setup_help_requests
      helpFor = snap.index;
      if (last) paint(last);
    },
  });
  open = { runner, flow, root };

  const main = h('div', { class: 'sa-main' });
  const foot = h('footer', { class: 'sa-foot' });
  const closeB = flow.closable === false ? null
    : h('button', { class: 'sa-x', type: 'button', 'aria-label': 'Close', 'data-tip': 'Close', onclick: () => runner.close() }, icon('fl-dismiss', 16));
  // STOP on the sheet itself: the sheet covers the title bar's STOP, and a flow that moves the machine must
  // keep one on screen (same app.stop as the title bar and Esc)
  // (a Haas job's sheet ends in a program file, not a cut: OtterCNC never moves a Haas, so no STOP there)
  const movesSomewhere = !flow.readOnlyMachine && (!!flow.cuts || (flow.steps || []).some(st => st && st.moves));
  const stopB = movesSomewhere && app.stop
    ? h('button', { class: 'stop sa-stop', type: 'button', 'aria-label': 'STOP', 'data-tip': 'STOP: feed hold + reset (Esc)',
        onclick: () => app.stop('STOP button on the setup sheet') }, h('span', { class: 'sq' }), 'STOP')
    : null;
  // shown only where something can move: this page moves the machine, or it is moving now (Jamie, build 38)
  const paintStop = () => { if (stopB) { const st = runner.step(); stopB.hidden = !((st && (typeof st.moves === 'function' ? st.moves(runner.state) : st.moves)) || (app.motionPossible && app.motionPossible())); } };
  const stopT = stopB ? setInterval(() => { if (root.isConnected) paintStop(); else clearInterval(stopT); }, 200) : 0;
  card.append(...[stopB, closeB, main, foot].filter(Boolean));

  const laterB = h('button', { class: 'sa-link sa-later', type: 'button', onclick: () => runner.later() });
  const backB = h('button', { class: 'sa-btn sa-back', type: 'button', onclick: () => runner.back() }, 'Back');
  let downAt = null;   // when Continue went down, so a press begun on the previous page does not count here
  const nextB = h('button', { class: 'sa-btn primary sa-next', type: 'button',
    onpointerdown: () => { downAt = Date.now(); },
    onclick: () => { const t = downAt ?? Date.now(); downAt = null; runner.next(false, t); } }, 'Continue');
  foot.append(laterB, h('span', { class: 'sa-fill' }), backB, nextB);

  function teardown() {
    if (cleanup) { try { cleanup(); } catch { /* the view is gone */ } cleanup = null; }
  }

  function buildStep() {
    teardown();
    const s = runner.step();
    paintStop();
    main.replaceChildren();
    main.scrollTop = 0;
    paintBody = null; paintVisual = null;
    const vis = visualEl(s, (fn) => { cleanup = fn; }, p => { paintVisual = p; });
    const body = s.body ? bodyEl(s.body) : null;
    bodyNode = body; bodySig = s.body ? optSig(s.body) : '';
    main.append(...[vis,
      h('h1', { class: 'sa-title', id: 'sa-title' }, textOf(s.title, runner.state)),
      s.line ? h('p', { class: 'sa-line' }, textOf(s.line, runner.state)) : null,
      body,
      h('div', { class: 'sa-status', 'aria-live': 'polite' })].filter(Boolean));
    root.setAttribute('aria-labelledby', 'sa-title');
    card.dataset.step = s.id;
    card.classList.toggle('has-visual', !!vis);
    card.classList.toggle('big-visual', !!(s.visual && (s.visual.view || s.visual.camera)));
    // focus: the chosen answer, else the first one, else Continue (Enter continues from anywhere but
    // a button). One selector at a time: a selector list matches in page order, which put the focus
    // on the first tile while another was chosen (the focus ring then read as a second choice).
    requestAnimationFrame(() => {
      // nothing chosen yet: focus the list itself, not its first row, so an unanswered question
      // shows no ring that reads as a default (arrow keys still start at the first row)
      const f = ['.sa-row[aria-selected="true"]', '.sa-tile[aria-checked="true"]', '.sa-input', '.sa-list', '.sa-tiles'].map(q => main.querySelector(q)).find(Boolean);
      (f || nextB).focus({ preventScroll: true });
    });
  }

  function visualEl(s, setCleanup, setPaint) {
    const v = s.visual;
    if (!v) return null;
    if (v.icon) return h('div', { class: 'sa-visual sa-v-icon' }, icon(v.icon, 72));
    if (v.image) return h('div', { class: 'sa-visual sa-v-image' }, h('img', { src: v.image, alt: v.alt || '', style: { height: `${v.height || 128}px` } }));
    if (v.view || v.camera) {
      const slot = h('div', { class: `sa-visual sa-v-slot ${v.camera ? 'sa-v-camera' : 'sa-v-view'}` });
      requestAnimationFrame(() => {
        if (!slot.isConnected) return;
        try { const c = (v.view || v.camera)(slot, { app, state: runner.state, refresh: () => runner.refresh() }); if (typeof c === 'function') setCleanup(c); }
        catch (e) { console.warn('setup visual', e); slot.append(h('div', { class: 'sa-v-none' }, v.camera ? 'No camera picture.' : '3D view unavailable on this computer.')); }
      });
      return slot;
    }
    if (v.reading) {
      const val = h('b', {}, '-'), unit = h('span', { class: 'sa-unit' }, v.reading.unit || '');
      const el = h('div', { class: 'sa-visual sa-v-reading' }, h('div', { class: 'sa-num' }, val, unit), v.reading.label ? h('div', { class: 'sa-numlabel' }, v.reading.label) : null);
      setPaint(snap => {
        const r = snap.reading != null ? snap.reading : v.reading.key ? snap.state[v.reading.key] : null;
        const n = r == null ? null : typeof r === 'number' ? r : r.value;
        const txt = n == null || !Number.isFinite(+n) ? '-' : (+n).toFixed(v.reading.digits ?? 3);
        val.textContent = /^-0\.?0*$/.test(txt) ? txt.slice(1) : txt;   // no "-0.000" from noise
        el.classList.toggle('met', snap.status === 'met');
      });
      return el;
    }
    return null;
  }

  function optSig(b) {
    return typeof b.options === 'function' ? JSON.stringify(optionsOf(b, runner.state).map(o => [o.value, o.title, o.sub, o.icon, !!o.note])) : '';
  }

  function bodyEl(b) {
    if (b.type === 'choice' && b.grid) return choiceGrid(b);
    if (b.type === 'choice') {
      const opts = optionsOf(b, runner.state);
      const list = h('div', { class: 'sa-list', role: 'listbox', tabindex: '-1', 'aria-labelledby': 'sa-title' });
      const rows = opts.map(o => {
        if (o.note) return h('div', { class: 'sa-row sa-note', 'aria-disabled': 'true' }, o.spin ? h('span', { class: 'sa-ri' }, h('span', { class: 'sa-spin', 'aria-hidden': 'true' })) : o.icon ? h('span', { class: 'sa-ri' }, icon(o.icon, 24)) : null,
          h('span', { class: 'sa-rt' }, h('b', {}, o.title), o.sub ? h('small', {}, o.sub) : null));
        const r = h('div', { class: 'sa-row', role: 'option', tabindex: '-1', 'data-value': String(o.value) },
          o.icon ? h('span', { class: 'sa-ri' }, icon(o.icon, 24)) : null,
          h('span', { class: 'sa-rt' }, h('b', {}, o.title), o.sub ? h('small', {}, o.sub) : null),
          h('span', { class: 'sa-check' }, icon('fl-checkmark', 18)));
        r.addEventListener('click', () => { runner.choose(o.value); r.focus(); });
        r.addEventListener('dblclick', () => { runner.choose(o.value); runner.next(); });
        return r;
      });
      list.addEventListener('keydown', e => {
        const k = { ArrowDown: 1, ArrowUp: -1, Home: -1e9, End: 1e9 }[e.key];
        if (k == null && e.key !== ' ') return;
        e.preventDefault();
        const pick = opts.map((o, j) => j).filter(j => !opts[j].note);
        if (!pick.length) return;
        const cur = pick.findIndex(j => opts[j].value === runner.state[b.key]);
        const n = pick.length;
        const p = e.key === ' ' ? Math.max(0, cur) : Math.max(0, Math.min(n - 1, (cur < 0 ? (k > 0 ? -1 : n) : cur) + Math.sign(k) * (Math.abs(k) > 1 ? n : 1)));
        runner.choose(opts[pick[p]].value);
        rows[pick[p]].focus();
      });
      list.append(...rows);
      const firstPick = opts.findIndex(o => !o.note);
      paintBody = () => rows.forEach((r, i) => {
        if (opts[i].note) return;
        const on = opts[i].value === runner.state[b.key];
        r.setAttribute('aria-selected', String(on));
        r.tabIndex = on || (runner.state[b.key] == null && i === firstPick) ? 0 : -1;
      });
      return list;
    }
    if (b.type === 'tiles') {
      const opts = optionsOf(b, runner.state);
      const cols = tileCols(opts.length);
      const grid = h('div', { class: `sa-tiles n${cols}`, role: 'group', tabindex: '-1', 'aria-labelledby': 'sa-title' });
      const tiles = opts.map(o => {
        const t = h('button', { class: 'sa-tile', type: 'button', 'aria-pressed': 'false', 'data-value': String(o.value) },
          h('span', { class: 'sa-badge' }, icon('fl-checkmark', 12)),
          o.art ? h('span', { class: 'sa-art' }, o.art()) : o.icon ? icon(o.icon, 32) : null, h('b', {}, unbroken(o.title)), o.sub ? h('small', {}, unbroken(o.sub)) : null);
        t.addEventListener('click', () => runner.toggle(o.value));
        return t;
      });
      grid.addEventListener('keydown', e => {
        const i = tiles.indexOf(document.activeElement);   // -1: the grid itself (nothing chosen yet)
        const d = { ArrowRight: 1, ArrowLeft: -1, ArrowDown: cols, ArrowUp: -cols }[e.key];
        if (!d) return;
        e.preventDefault();
        const j = i < 0 ? 0 : i + d;
        if (j >= 0 && j < tiles.length) tiles[j].focus();
      });
      grid.append(...tiles);
      paintBody = () => tiles.forEach((t, i) => t.setAttribute('aria-pressed', String((runner.state[b.key] || []).includes(opts[i].value))));
      return grid;
    }
    if (b.type === 'field') {
      const snap = runner.snapshot();
      const inp = b.multiline
        ? h('textarea', { class: 'sa-input sa-ta', rows: '6', spellcheck: 'false', placeholder: placeholderOf(b), 'aria-label': b.label || runner.step().title, 'aria-describedby': 'sa-ferr' })
        : h('input', { class: 'sa-input', type: 'text', inputmode: b.number || LENGTH.has(b.unit) ? 'decimal' : 'text', autocomplete: 'off',
          spellcheck: 'false', placeholder: placeholderOf(b), 'aria-label': b.label || runner.step().title, 'aria-describedby': 'sa-ferr' });
      inp.value = snap.text || '';
      inp.addEventListener('input', () => runner.field(inp.value));
      inp.addEventListener('blur', () => runner.leaveField());
      const err = h('div', { class: 'sa-ferr', id: 'sa-ferr' });
      const wrap = h('label', { class: `sa-field${b.multiline ? ' wide' : ''}` },
        b.label ? h('span', { class: 'sa-flabel' }, b.label) : null,
        h('span', { class: 'sa-inwrap' }, inp, b.unit ? h('span', { class: 'sa-funit' }, b.unit) : null), err);
      paintBody = s2 => {
        err.textContent = s2.fieldError || '';
        inp.setAttribute('aria-invalid', s2.fieldError ? 'true' : 'false');
        if (inp.value !== (s2.text ?? '')) inp.value = s2.text ?? '';   // typed by an agent (app.setup.field) or kept from before
      };
      return wrap;
    }
    if (b.type === 'actions') {
      const row = h('div', { class: 'sa-acts' });
      const bs = b.buttons.map((x, i) => h('button', { class: 'sa-btn sa-nudge', type: 'button', onclick: () => runner.press(i) }, x.icon ? icon(x.icon, 16) : null, x.label));
      const err = h('div', { class: 'sa-ferr' });
      row.append(...bs);
      paintBody = s2 => { bs.forEach((x, i) => { x.disabled = s2.pressing >= 0; x.classList.toggle('busy', s2.pressing === i); }); err.textContent = s2.status === 'idle' ? s2.error || '' : ''; };
      return h('div', { class: 'sa-actwrap' }, row, err);
    }
    if (b.type === 'review') {
      const list = h('div', { class: 'sa-review' });
      paintBody = () => list.replaceChildren(...b.rows(runner.state).map(r =>
        h('div', { class: 'sa-rrow' }, h('span', { class: 'sa-rl' }, r.label), h('span', { class: 'sa-rv' }, r.value == null || r.value === '' ? 'None' : String(r.value)),
          r.step ? h('button', { class: 'sa-link', type: 'button', onclick: () => runner.goTo(r.step) }, 'Change') : h('span'))));
      return list;
    }
    return null;
  }

  /** five columns when four would need a fourth row (the shop page), else up to four */
  function tileCols(n) { return n > 12 ? 5 : n === 6 || n === 5 ? 3 : Math.min(n, 4); }

  /** "X-35" or "10-pocket" stays whole in a narrow tile (a no-break hyphen, for show only) */
  const unbroken = t => String(t).replace(/(\w)-(?=\w)/g, '$1\u2011');

  /** a single choice as a grid of tiles: the picture grid of machines */
  function choiceGrid(b) {
    const opts = optionsOf(b, runner.state);
    const cols = tileCols(opts.length);
    const grid = h('div', { class: `sa-tiles sa-grid n${cols}${b.compact ? ' compact' : ''}${b.pics ? ' pics' : ''}`, role: 'radiogroup', tabindex: '-1', 'aria-labelledby': 'sa-title' });
    const big = Math.max(1, ...opts.filter(o => o.footprint).map(o => Math.max(...o.footprint)));
    const tiles = opts.map(o => {
      const t = h('button', { class: 'sa-tile', type: 'button', role: 'radio', 'aria-checked': 'false', 'data-value': String(o.value) },
        o.art ? h('span', { class: 'sa-art' }, o.art()) : o.footprint ? footprintEl(o.footprint, big) : o.icon ? icon(o.icon, 32) : null, h('b', {}, unbroken(o.title)), o.sub ? h('small', {}, unbroken(o.sub)) : null);
      t.addEventListener('click', () => runner.choose(o.value));
      t.addEventListener('dblclick', () => { runner.choose(o.value); runner.next(); });
      return t;
    });
    grid.addEventListener('keydown', e => {
      const i = tiles.indexOf(document.activeElement);   // -1: the grid itself (nothing chosen yet)
      const d = { ArrowRight: 1, ArrowLeft: -1, ArrowDown: cols, ArrowUp: -cols }[e.key];
      if (!d) return;
      e.preventDefault();
      const j = i < 0 ? 0 : i + d;
      if (j >= 0 && j < tiles.length) { tiles[j].focus(); runner.choose(opts[j].value); }
    });
    grid.append(...tiles);
    paintBody = () => tiles.forEach((t, i) => t.setAttribute('aria-checked', String(opts[i].value === runner.state[b.key])));
    return grid;
  }

  /** a size tile's picture: the bed's X x Y drawn to one scale across the page's sizes */
  function footprintEl([x, y], big) {
    const box = 40;   // the largest size fills this square (px); the rest to the same scale
    return h('span', { class: 'sa-bed', 'aria-hidden': 'true' },
      h('i', { style: { width: `${Math.max(6, Math.round(box * x / big))}px`, height: `${Math.max(6, Math.round(box * y / big))}px` } }));
  }

  /** after Get help: one sentence. Assistant on: it sees this page; off: how to connect one, and the switch */
  function helpNote() {
    const on = !!(((app.settings && app.settings()) || {}).assistant || {}).enabled;
    const link = app.openAssistant ? h('button', { class: 'sa-link', type: 'button', style: { whiteSpace: 'nowrap' }, onclick: () => app.openAssistant() }, on ? 'AI Assistant' : 'Turn it on') : null;
    return h('div', { class: 'sa-st sa-help', role: 'status' }, icon('fl-bot', 20),
      h('span', {}, on ? 'Your AI assistant can see this page now: ask it in your own chat. '
        : 'Your own AI assistant (Claude Desktop, Claude Code or another MCP app) can see this page and help once assistant access is on. ', link));
  }

  function statusEl(snap) {
    const s = runner.step(), a = s && s.action;
    if (helpFor === snap.index && !(snap.status === 'running' && snap.prompt)) return [...statusCore(snap, s, a), helpNote()];
    return statusCore(snap, s, a);
  }
  function statusCore(snap, s, a) {
    if (!a || a.kind === 'confirm') return [];
    const helpL = h('button', { class: 'sa-link', type: 'button', onclick: () => runner.help() }, 'Get help');
    if (snap.status === 'running' && snap.prompt) return [promptEl(snap.prompt)];
    if (snap.status === 'running' || snap.status === 'waiting')
      return [h('div', { class: 'sa-st' }, h('span', { class: 'sa-spin', 'aria-hidden': 'true' }), h('span', {}, snap.message)),
        snap.status === 'waiting' ? h('div', { class: 'sa-st-acts' }, helpL) : null];
    if (snap.status === 'done' || snap.status === 'met')
      return [h('div', { class: 'sa-st ok' }, icon('fl-checkmark-circle-filled', 20), h('span', {}, snap.message))];
    if (snap.status === 'error' || snap.status === 'stopped')
      return [h('div', { class: `sa-st ${snap.status === 'error' ? 'bad' : ''}` }, icon(snap.status === 'error' ? 'fl-error-circle' : 'fl-info', 20), h('span', {}, snap.error)),
        h('div', { class: 'sa-st-acts' }, h('button', { class: 'sa-btn', type: 'button', onclick: () => runner.retry() }, icon('fl-arrow-clockwise', 16), 'Try again'), helpL)];
    return [];
  }

  /** what the running action asks: the question, a number if it needs one, and the answer button */
  let promptKey = '', promptNode = null;
  function promptEl(p) {
    const k = JSON.stringify(p);
    if (k === promptKey && promptNode) return promptNode;
    promptKey = k;
    const inp = p.field ? h('input', { class: 'sa-input sa-pin', type: 'text', inputmode: 'decimal', autocomplete: 'off', placeholder: p.field, 'aria-label': p.field }) : null;
    const send = () => runner.answer(inp ? inp.value : null);
    if (inp) inp.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); e.stopPropagation(); send(); } });
    promptNode = h('div', { class: 'sa-ask', role: 'alert' }, h('div', { class: 'sa-st' }, icon('fl-hand-wave', 20), h('span', {}, p.text)),
      h('div', { class: 'sa-st-acts' }, inp ? h('span', { class: 'sa-inwrap' }, inp, p.unit ? h('span', { class: 'sa-funit' }, p.unit) : null) : null,
        h('button', { class: 'sa-btn primary', type: 'button', onclick: send }, inp ? 'Send' : 'Continue')));
    requestAnimationFrame(() => { if (inp && inp.isConnected) inp.focus(); });
    return promptNode;
  }

  function paint(snap) {
    if (snap.closed || snap.finished) { finishSheet(); return; }
    if (snap.index !== shown) { shown = snap.index; buildStep(); }
    const s = runner.step();
    if (s.body && bodyNode && typeof s.body.options === 'function' && optSig(s.body) !== bodySig) {   // the list changed (a scan found something)
      const had = bodyNode.contains(document.activeElement);
      const nb = bodyEl(s.body);
      bodyNode.replaceWith(nb); bodyNode = nb; bodySig = optSig(s.body);
      if (had) { const f = nb.querySelector('[aria-selected="true"], [aria-checked="true"], .sa-row:not(.sa-note), .sa-tile'); if (f) f.focus({ preventScroll: true }); }
    }
    if (paintBody) paintBody(snap);
    if (paintVisual) paintVisual(snap);
    const st = main.querySelector('.sa-status');
    if (st) st.replaceChildren(...statusEl(snap).filter(Boolean));
    card.dataset.status = snap.status;
    // footer: the same three places on every page
    laterB.textContent = s.later ? s.later.label || 'Set up later' : '';
    laterB.hidden = !snap.can.later;
    const active = snap.can.cancel;
    backB.textContent = active ? 'Cancel' : 'Back';
    backB.style.visibility = snap.can.back ? 'visible' : 'hidden';
    const a = s.action;
    nextB.textContent = s.next || (a && a.kind === 'confirm' ? a.ok || 'OK' : 'Continue');
    nextB.disabled = !snap.canContinue;
    nextB.hidden = !!snap.prompt;   // the run's question has its own button; one Continue on screen
    if (nextB.disabled) nextB.dataset.why = snap.reason; else delete nextB.dataset.why;
  }

  function onKey(e) {
    if (!root.isConnected) return;
    const snap = runner.snapshot();
    if (e.key === 'Enter' && e.target && e.target.classList && e.target.classList.contains('sa-pin')) return;   // the answer field sends itself
    const cmd = keyCommand(e, snap);
    if (e.key === 'Escape' && app.motionPossible && app.motionPossible()) {
      // Esc is STOP while anything can move: let the app's handler have it too
      if (snap.can.cancel) runner.cancel();
      return;
    }
    if (!cmd) {
      // keys meant for the app behind the sheet stay there; Tab stays inside the sheet
      if (e.key === 'Tab') trapTab(e);
      else if ((e.metaKey || e.ctrlKey) && !['c', 'v', 'x', 'a', 'z'].includes(e.key.toLowerCase())) e.stopPropagation();
      return;
    }
    e.preventDefault(); e.stopPropagation();
    if (cmd === 'next') runner.next();
    else if (cmd === 'back') runner.back();
    else if (cmd === 'cancel') runner.cancel();
  }
  function trapTab(e) {
    const f = [...card.querySelectorAll('button:not([disabled]), input, [tabindex="0"]')].filter(x => x.offsetParent !== null && x.style.visibility !== 'hidden');
    if (!f.length) return;
    const i = f.indexOf(document.activeElement);
    const j = e.shiftKey ? (i <= 0 ? f.length - 1 : i - 1) : (i >= f.length - 1 ? 0 : i + 1);
    e.preventDefault(); e.stopPropagation();
    f[j].focus();
  }
  window.addEventListener('keydown', onKey, true);

  let ended = false;
  function finishSheet() {
    if (ended) return;
    ended = true;
    teardown();
    window.removeEventListener('keydown', onKey, true);
    if (relay) { relay.stop(); relay = null; }
    // a flow that opens the app for the first time lifts away over the machine (Jamie, build 38: 2.7)
    const lift = flow.flourish && runner.snapshot().finished && !matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (lift) { root.classList.add('sa-leave'); root.setAttribute('aria-hidden', 'true'); setTimeout(() => root.remove(), 1000); }
    else root.remove();
    if (open && open.runner === runner) open = null;
    if (prevFocus && prevFocus.focus && prevFocus.isConnected) prevFocus.focus();
  }

  relay = startRelay(app, runner);
  runner.start();
  return runner.done;
}
