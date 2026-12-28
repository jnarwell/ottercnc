// Jog (UX-SPEC §2.5 inspector 2): mode [Continuous | Step | Go to]; step chips; feed chips; XY
// pad (3×3, centre = go to work XY 0) and a Z column (Z+, Z−, Z safe). Same server paths as the
// twin:
//   Continuous = POST /api/jog/hold {axis, dir, feed} now and every 100 ms while held,
//                POST /api/jog/release on release, blur or hidden (the server stops by itself
//                if the heartbeat stops, and ignores a second axis).
//   Step       = POST /api/jog {axis, dist, feed} (the server caps the step and feed).
// The chips come from the server's caps in force now (GET /api/twin/state limits: they change with
// homing and the session speed limit), so nothing here offers a value the server would clamp or
// refuse. Room to the limits (homed box, keep-out zones, excursion cap) is shown under the pad.
//   Go to      = a server plan (/api/move/plan), previewed, then run by id.
import { padDir } from './jog_dir.js';
import { h, icon, fmt } from '../core/dom.js';
import { segmented, chips, stepper, button } from '../ui/components.js';
import { toast } from '../ui/overlay.js';
import { stepChips, lenWord, feedWord, FEED_U } from './units.js';
import { profileOnly } from './dro.js';

const BEAT_MS = 100;
const nearest = (list, v) => list.reduce((a, b) => (Math.abs(b - v) < Math.abs(a - v) ? b : a), list[0]);
const AX = ['X', 'Y', 'Z'];
const KEY_DIR = { ArrowRight: 'X+', ArrowLeft: 'X−', ArrowUp: 'Y+', ArrowDown: 'Y−', PageUp: 'Z+', PageDown: 'Z−' };
const axisOf = d => d[0];
const signOf = d => (d[1] === '+' ? 1 : -1);

export function createJog(app, { onGoto }) {
  const pref = (k, d) => { const v = Number(localStorage.getItem(`studio.jog.${k}`)); return Number.isFinite(v) && v > 0 ? v : d; };
  let step = pref('step', 1), feedC = pref('feedC', 1000), feedS = pref('feedS', 1000);
  const feedOf = () => (mode() === 'step' ? feedS : feedC);
  let goto = { x: null, y: null, z: null };
  // Go to types in the readout's frame (Work G54 / Machine above the view): one switch for both
  // (inventory C11); work needs a work zero, else machine
  const frameNow = () => {
    const s = app.getState(), tw = s.twin || {};
    const zero = tw.work_zero && tw.work_zero.every(v => v != null);
    return s.frame === 'machine' || !zero ? 'machine' : 'work';
  };
  let held = null; // {token, dir, msg, timer}
  const FALLBACK = { jog_feed_xy: 1000, jog_feed_z: 300, step_cap_mm: { X: 10, Y: 10, Z: 5 }, step_feed_max: 1000, step_feed: { X: 1000, Y: 1000, Z: 1000 } };
  const lim = () => { const l = (app.getState().twin || {}).limits || (app.getState().model && app.getState().model.limits) || {}; return { ...FALLBACK, ...Object.fromEntries(Object.entries(l).filter(([, v]) => v != null)) }; };
  const stepFeedCap = a => (lim().step_feed && lim().step_feed[a]) || lim().step_feed_max;
  /** why a jog can't run now ('' = it can); the server decides again */
  function jogWhy() {
    const s = app.getState(), t = s.twin || {};
    if (s.link !== 'ok') return 'OtterCNC is not answering';
    if (!t.connected) return 'not connected: press Connect first';
    const st = s.settings || {}, act = (st.machines || []).find(m => m.id === st.active_machine);
    if (act && act.connection && act.connection.kind === 'profile-only') return `${act.name} is not connected yet: press Connect`;
    if (mode() !== 'goto' && feedOf() == null) return 'type a jog speed first';
    if (t.tripped) return `stopped (${t.tripped}): Re-arm first`;
    if (t.state === 'Alarm') return 'alarm: Home, or Unlock to jog near here';
    if ((s.jobStatus || {}).running || (t.motion && t.motion.kind !== 'jog')) return 'a job or move is running';
    if (t.limits && t.limits.known === false) return `machine speed limits unknown: motion refused${t.limits.error ? ` (${t.limits.error})` : ''}`;
    return '';
  }
  function refuse(what, why) { app.refuse(what, why); }
  const mode = () => app.getState().jog;
  const padButtons = [];

  // ---------------------------------------------------------------- continuous
  async function beat() {
    if (!held) return;
    const r = await app.post('/api/jog/hold', held.msg);
    if (!r.ok && held) { stopHold('refused'); refuse(`jog ${held ? held.dir : ''}`.trim(), r.error); }
  }
  function startHold(token, dir) {
    if (held) { if (held.dir !== dir) toast('One axis at a time: release the other first', 'info'); return; }
    const why = jogWhy();
    if (why) { refuse(`jog ${dir}`, why); return; }
    const a = axisOf(dir);
    const f = Math.min(feedC, a === 'Z' ? lim().jog_feed_z : lim().jog_feed_xy);
    held = { token, dir, msg: { axis: a, dir: signOf(dir), feed: f }, timer: setInterval(beat, BEAT_MS) };
    beat();
    mark();
  }
  function stopHold(why = 'release') {
    if (!held) return;
    clearInterval(held.timer);
    held = null;
    app.post('/api/jog/release', { why });
    mark();
  }
  function releaseToken(token) { if (held && held.token === token) stopHold(); }

  // ---------------------------------------------------------------- step
  async function doStep(dir) {
    const why = jogWhy();
    if (why) { refuse(`step ${dir}`, why); return; }
    const a = axisOf(dir);
    const cap = lim().step_cap_mm[a];
    const dist = Math.min(step, cap);
    const f = Math.min(feedS, stepFeedCap(a));
    const room = roomFor(dir);
    if (room != null && room < STEP_EPS) { refuse(`step ${dir}`, `${dir} is ${endWord()}`); return; }
    flash(dir);
    await app.act('/api/jog', { axis: a, dist: signOf(dir) * dist, feed: f }, { what: `step ${dir}` });
  }
  const STEP_EPS = 0.004;
  function roomFor(dir) {
    const r = (app.getState().twin || {}).jog_room;
    const v = r && r[axisOf(dir).toLowerCase()];
    return v ? v[signOf(dir) < 0 ? 0 : 1] : null;
  }
  /** why it goes no further: the travel once homed; before that, how far the server lets it go */
  const endWord = () => ((app.getState().twin || {}).homed ? 'at the end of its travel' : 'as far as it goes before homing');
  function press(token, dir) { if (mode() === 'step') doStep(dir); else startHold(token, dir); }

  function mark() { for (const b of padButtons) b.classList.toggle('held', !!held && b.dataset.jog === held.dir); }
  function flash(dir) {
    const b = padButtons.find(x => x.dataset.jog === dir);
    if (!b) return;
    b.classList.add('held');
    setTimeout(() => b.classList.remove('held'), 160);
  }

  // ---------------------------------------------------------------- UI
  function padButton(dir, ic, rot, col, row, keys) {
    const b = h('button', { class: 'jogb', type: 'button', 'data-jog': dir, 'aria-label': dir, 'data-tip': `Jog ${dir}`, 'data-key': keys,
      style: { gridColumn: col, gridRow: row } }, ic ? h('span', { class: 'arr', style: { transform: `rotate(${rot}deg)` } }, icon(ic, 16)) : null, h('span', { class: 'jl' }, dir));
    b.addEventListener('pointerdown', e => { if (e.button !== 0) return; e.preventDefault(); b.focus({ preventScroll: true }); b.setPointerCapture(e.pointerId); press(`p${e.pointerId}`, dir); });
    b.addEventListener('pointerup', e => releaseToken(`p${e.pointerId}`));
    b.addEventListener('lostpointercapture', e => releaseToken(`p${e.pointerId}`));
    b.addEventListener('pointercancel', () => stopHold());
    b.addEventListener('keydown', e => { if ([' ', 'Enter'].includes(e.key)) { e.preventDefault(); e.stopPropagation(); if (!e.repeat) press('button', dir); } });
    b.addEventListener('keyup', e => { if ([' ', 'Enter'].includes(e.key)) releaseToken('button'); });
    b.addEventListener('blur', () => releaseToken('button'));
    padButtons.push(b);
    return b;
  }

  const roomRefs = {};
  function render() {
    padButtons.length = 0;
    const l = lim();
    const why = jogWhy();
    const sw = segmented([{ value: 'continuous', label: 'Continuous', tip: 'Hold a button or arrow key to move; release to stop' }, { value: 'step', label: 'Step', tip: 'One step per press' }, { value: 'goto', label: 'Go to', tip: 'Plan a move to coordinates, preview it, then run' }],
      mode(), v => { stopHold('mode'); app.set({ jog: v }); localStorage.setItem('studio.jog.mode', v); }, { full: true, label: 'Jog mode' });
    if (mode() === 'goto') return h('div', { class: 'jog' }, sw, h('div', { class: 'gap8' }), gotoForm());
    const cont = mode() !== 'step';
    const xyCap = cont ? l.jog_feed_xy : Math.min(stepFeedCap('X'), stepFeedCap('Y'));
    const zCap = cont ? l.jog_feed_z : stepFeedCap('Z');
    const u = app.units();
    // typed, not picked: anything from 1 to the fastest the machine allows now; empty shows that range
    const cur = cont ? feedC : feedS, scale = app.unitScale();
    const feedBox = stepper({ value: cur == null ? null : Math.min(cur, xyCap), min: scale, max: xyCap, step: u === 'in' ? 5 * scale : 100, unit: FEED_U(u), unitScale: scale, digits: 1, allowEmpty: true, width: '100%',
      label: 'Jog speed', placeholder: `${feedWord(scale, u)} to ${feedWord(xyCap, u)}`, onChange: v => {
        if (cont) feedC = v; else feedS = v;
        if (v != null) localStorage.setItem(cont ? 'studio.jog.feedC' : 'studio.jog.feedS', String(v));
        app.workspace('control').refresh();
      } });
    feedBox.dataset.tip = `Up to ${feedWord(xyCap, u)} ${FEED_U(u)} in X and Y, ${feedWord(zCap, u)} in Z`;
    const steps = stepChips(u, Math.max(l.step_cap_mm.X, l.step_cap_mm.Y));
    if (steps.length && !steps.includes(step)) step = nearest(steps, step);
    const sChips = chips(steps.map((v, i) => ({ value: v, label: lenWord(v, u), tip: `${lenWord(v, u)} ${u} (Alt+${i + 1})${v > l.step_cap_mm.Z ? `; Z steps at most ${lenWord(l.step_cap_mm.Z, u)} ${u}` : ''}` })), step,
      v => { step = v; localStorage.setItem('studio.jog.step', String(v)); }, { label: 'Step distance' });
    const bed = app.scene ? app.scene.movingTable : null;
    const pad = h('div', { class: 'jogpad', role: 'group', 'aria-label': 'Jog XY' },
      padButton(padDir('Y+', bed), 'goto', -90, 2, 1, '↑'), padButton('X−', 'goto', 180, 1, 2, '←'), padButton('X+', 'goto', 0, 3, 2, '→'), padButton(padDir('Y−', bed), 'goto', 90, 2, 3, '↓'),
      h('button', { class: 'jogb centre', type: 'button', style: { gridColumn: 2, gridRow: 2 }, 'aria-label': 'Go to work XY 0', 'data-tip': 'Go to work X0 Y0 at the current Z (preview first)', onclick: () => gotoWorkXY0() }, icon('zero', 16)));
    const zcol = h('div', { class: 'jogz', role: 'group', 'aria-label': 'Jog Z' },
      padButton('Z+', 'goto', -90, 1, 1, 'Shift+↑ / PgUp'), padButton('Z−', 'goto', 90, 1, 3, 'Shift+↓ / PgDn'),
      h('button', { class: 'jogb', type: 'button', style: { gridColumn: 1, gridRow: 2 }, 'aria-label': 'Z safe', 'data-tip': 'Z to safe height: preview a move to the top of the homed box', onclick: () => zSafe() }, h('span', { class: 'jl' }, 'Z safe')));
    // greyed with the reason, but still pressable: a press explains the refusal (C6)
    for (const b of padButtons) { b.classList.toggle('off', !!why); b.dataset.tip = why ? `Jog ${b.dataset.jog}: ${why}` : `Jog ${b.dataset.jog}`; }
    // the two move buttons plan a move: off, with the same reason, whenever a jog could not run
    for (const b of [pad.querySelector('.centre'), zcol.querySelector('[aria-label="Z safe"]')]) { b.classList.toggle('off', !!why); if (why) b.dataset.tip = `${b.getAttribute('aria-label')}: ${why}`; }
    roomRefs.line = h('div', { class: 'jogroom', 'data-live': 'room', 'aria-live': 'polite' });
    roomRefs.held = h('div', { class: 'note', 'data-live': 'held' });
    const el = h('div', { class: 'jog' }, sw,
      h('div', { class: 'pg jogpg' },
        mode() === 'step' ? h('div', { class: 'l' }, `Step (${u})`) : null, mode() === 'step' ? h('div', { class: 'v' }, sChips) : null,
        h('div', { class: 'l' }, 'Speed'), h('div', { class: 'v' }, feedBox)),
      h('div', { class: 'padrow', 'data-tip': mode() === 'step' ? `One step per press: at most ${lenWord(l.step_cap_mm.X, u)} ${u} XY, ${lenWord(l.step_cap_mm.Z, u)} ${u} Z` : `Hold to move, release to stop: up to ${feedWord(xyCap, u)} ${FEED_U(u)} XY, ${feedWord(zCap, u)} Z` }, pad, zcol),
      roomRefs.line, roomRefs.held,
      );
    patch();
    return el;
  }
  /** the room line and the held-jog line, in place (no element replaced) */
  function patch() {
    if (!roomRefs.line || !roomRefs.line.isConnected) return;
    const t = app.getState().twin || {};
    // a machine with no link has no room to report (the twin is the simulator's, not this machine's)
    const r = profileOnly(app.getState()) ? null : t.jog_room;
    if (!r) { roomRefs.line.textContent = ''; roomRefs.held.textContent = ''; return; }
    const hj = t.hold_jog;
    const zone = hj ? hj.slow_zone_mm : null;
    // only what matters: a direction with little room left (the full numbers are in the tooltip)
    const NEAR_MM = 10;
    const near = AX.flatMap(a => { const [m, p] = r[a.toLowerCase()]; return [[`${a}−`, m], [`${a}+`, p]]; }).filter(([, v]) => v < NEAR_MM);
    const u = app.units();
    roomRefs.line.title = AX.map(a => { const [m, p] = r[a.toLowerCase()]; return `${a} −${fmtRoom(m)} / +${fmtRoom(p)} ${u}`; }).join(' · ');
    roomRefs.line.replaceChildren(...(near.length && !hj ? [h('span', { class: 'near' }, `${t.homed ? 'Close to the end of travel' : 'Home first to go further'}: ${near.map(([d]) => d).join(', ')}`)] : []));
    roomRefs.line.dataset.tip = near.map(([d, v]) => `${d} ${fmtRoom(v)} ${u} left`).join(', ');
    if (hj) {
      const dir = `${hj.axis}${hj.dir > 0 ? '+' : '−'}`;
      const left = roomFor(dir);
      roomRefs.held.className = `note ${hj.at_limit ? 'warn' : left != null && left < zone ? 'warn' : ''}`;
      roomRefs.held.textContent = hj.at_limit ? `${dir} is ${endWord()}`
        : left == null ? '' : `${dir}: ${fmtRoom(left)} ${u} left${left < zone + 0.01 ? ', slowing down' : ''}`;
    } else roomRefs.held.textContent = '';
  }
  const fmtRoom = v => (v > 999 ? '∞' : app.units() === 'in' ? (v / 25.4).toFixed(v >= 100 ? 1 : 2) : v >= 100 ? v.toFixed(0) : v.toFixed(1));

  function gotoForm() {
    const tw = app.getState().twin || {};
    const s = app.unitScale(), u = app.units();
    const st = (k, i) => stepper({ value: goto[k], step: 1, unit: u, unitScale: s, digits: 3, label: `Go to ${k.toUpperCase()}`, allowEmpty: true, placeholder: 'keep', onChange: v => { goto = { ...goto, [k]: v }; } });
    const fr = frameNow();
    const fill = button('Here', { icon: 'pin', kind: 'ghost', tip: 'Fill with the current position', onClick: () => {
      const p = frameNow() === 'work' ? tw.wpos : tw.mpos;
      if (!p) return;
      goto = { ...goto, x: p[0], y: p[1], z: p[2] };
      app.workspace('control').refresh();
    } });
    return h('div', {},
      h('div', { class: 'note' }, fr === 'work' ? 'Work coordinates (from work zero)' : 'Machine coordinates'),
      h('div', { class: 'pg' }, ...['x', 'y', 'z'].flatMap((k, i) => [h('div', { class: 'l' }, h('b', { class: `ax-${k}` }, k.toUpperCase())), h('div', { class: 'v' }, st(k, i))])),
      h('div', { class: 'row', style: { marginTop: '6px' } }, fill, h('span', { class: 'grow' }),
        button('Preview', { icon: 'simulate', kind: 'primary', tip: 'Plans the move and plays it in the 3D view; Run after watching it', onClick: () => previewGoto() })));
  }

  function previewGoto() {
    const tw = app.getState().twin || {};
    const frame = frameNow();
    const base = frame === 'work' ? tw.wpos : tw.mpos;
    if (!base) { app.refuse('go to', 'not connected'); return; }
    const t = ['x', 'y', 'z'].map((k, i) => (goto[k] == null ? base[i] : goto[k]));
    onGoto({ target: { x: t[0], y: t[1], z: t[2] }, frame, title: `Go to ${frame} ${t.map(v => lenWord(+v.toFixed(3), app.units())).join(' ')} ${app.units()}` });
  }
  function gotoWorkXY0() {
    const why = jogWhy();
    if (why) { refuse('go to work XY 0', why); return; }
    const tw = app.getState().twin || {};
    if (!(tw.work_zero && tw.work_zero[0] != null && tw.work_zero[1] != null)) { app.refuse('go to work XY 0', 'set work zero XY first'); return; }
    onGoto({ target: { x: 0, y: 0, z: tw.wpos ? tw.wpos[2] : 0 }, frame: 'work', title: 'Go to work X0 Y0' });
  }
  function zSafe() {
    const why = jogWhy();
    if (why) { refuse('Z safe', why); return; }
    const tw = app.getState().twin || {};
    if (!tw.box || !tw.mpos) { app.refuse('Z safe', 'needs the machine homed'); return; }
    onGoto({ target: { x: tw.mpos[0], y: tw.mpos[1], z: tw.box.hi[2] }, frame: 'machine', title: 'Z to safe height' });
  }

  // ---------------------------------------------------------------- keyboard (Control, nothing else focused)
  function canKeyJog(e) {
    const t = e.target;
    if (app.getState().ws !== 'control' || mode() === 'goto') return false;
    return t === document.body || !!(t.closest && t.closest('#viewport, [data-jog], .jogpad, .jogz'));
  }
  function key(e) {
    if (e.altKey && /^Digit[1-4]$/.test(e.code)) { const sc = stepChips(app.units(), Infinity); step = sc[+e.code.slice(5) - 1]; localStorage.setItem('studio.jog.step', String(step)); app.workspace('control').refresh(); return true; }
    if (!(e.key in KEY_DIR) || e.metaKey || e.ctrlKey || e.altKey || !canKeyJog(e)) return false;
    const dir = e.shiftKey && e.key === 'ArrowUp' ? 'Z+' : e.shiftKey && e.key === 'ArrowDown' ? 'Z−' : padDir(KEY_DIR[e.key], app.scene ? app.scene.movingTable : null);
    if (!e.repeat) press(e.key, dir);
    return true;
  }
  // macOS: a key released while Cmd is down sends no keyup, and the page keeps beating, so a hold
  // would run to the excursion cap (CNCjs #167, gSender #489/#423). Any modifier ends a hold,
  // decided in the capture phase before anything else sees the key.
  const modifierStop = e => { if (held && (e.key === 'Meta' || e.metaKey || e.ctrlKey || e.altKey)) stopHold('modifier'); };
  document.addEventListener('keydown', modifierStop, true);
  document.addEventListener('keyup', e => { if (e.key === 'Meta') stopHold('meta'); releaseToken(e.key); });
  window.addEventListener('blur', () => stopHold('blur'));
  document.addEventListener('visibilitychange', () => { if (document.hidden) stopHold('hidden'); });

  return { render, key, patch, held: () => !!held, stop: () => stopHold('mode'), uiSig: () => [step, feedC, feedS, goto, jogWhy(), app.scene ? app.scene.movingTable : null],
    step: dir => doStep(dir), stepSize: a => Math.min(step, lim().step_cap_mm[a]), why: () => jogWhy() };
}
