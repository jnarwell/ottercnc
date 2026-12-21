// Continuous and Step jogging (the reference's jog pad, XY / Z feed steppers and step keys),
// on our server's jog paths only:
//   Continuous = hold-jog: POST /api/jog/hold {axis, dir, feed} now and every 100 ms while held,
//                POST /api/jog/release on key up, pointer up, window blur or the tab hiding.
//                The server stops by itself if the heartbeat stops (and ignores a second axis).
//   Step       = POST /api/jog {axis, dist, feed}: the server caps the step (10 mm, Z 5) and feed.
// Feed caps come from the server's twin state (.limits): homed = the machine's speed limits (its
// $$, or a lower session limit), not homed = the old 1000 (hold Z 300). A feed above the cap is
// sent at the cap; the server refuses anything over it anyway.
import { $, $$, svgIcon, esc, message, typingOrDialog } from './ui.js';

const BEAT_MS = 100;
const PAD = [
  [2, 1, 'Y+', 'ArrowUp', 0], [1, 2, 'X−', 'ArrowLeft', -90], [3, 2, 'X+', 'ArrowRight', 90],
  [2, 3, 'Y−', 'ArrowDown', 180], [5, 1, 'Z+', 'Shift+ArrowUp PageUp', 0], [5, 3, 'Z−', 'Shift+ArrowDown PageDown', 180],
];
const STEP_KEYS = [0.01, 0.1, 1, 5, 10];
const KEY_DIR = { ArrowRight: 'X+', ArrowLeft: 'X−', ArrowUp: 'Y+', ArrowDown: 'Y−', PageUp: 'Z+', PageDown: 'Z−' };
const axisOf = d => d[0];
const signOf = d => (d[1] === '+' ? 1 : -1);

export function createJog(ctx) {
  const pref = k => Number(localStorage.getItem(`twin.jog.${k}`));
  const opts = { xy: pref('xy') || 600, z: pref('z') || 200, step: pref('step') || 1 };
  let held = null; // {token, dir, timer}

  const FALLBACK = { jog_feed_xy: 1000, jog_feed_z: 300, step_cap_mm: { X: 10, Y: 10, Z: 5 }, step_feed_max: 1000, step_feed: { X: 1000, Y: 1000, Z: 1000 } };
  const lim = () => {
    const live = (ctx.getState().twin || {}).limits, mod = ctx.model() && ctx.model().limits;
    const L = (live && live.known) ? live : (mod && mod.known) ? mod : null;
    return L ? { ...FALLBACK, ...Object.fromEntries(Object.entries(L).filter(([, v]) => v != null)) } : FALLBACK;
  };
  const save = () => { for (const k of ['xy', 'z', 'step']) localStorage.setItem(`twin.jog.${k}`, String(opts[k])); };

  // ------------------------------------------------------------ continuous (hold-jog)
  async function beat() {
    if (!held) return;
    const r = await ctx.post('/api/jog/hold', held.msg);
    if (!r.ok && held) {
      stopHold('refused');
      ctx.refuse('jog', r.error);
    }
  }
  function startHold(token, dir) {
    if (held) {
      if (held.dir !== dir) message('One axis at a time: release the other first');
      return;
    }
    const a = axisOf(dir);
    const feed = Math.min(a === 'Z' ? opts.z : opts.xy, a === 'Z' ? lim().jog_feed_z : lim().jog_feed_xy);
    held = { token, dir, msg: { axis: a, dir: signOf(dir), feed }, timer: setInterval(beat, BEAT_MS) };
    beat();
    mark();
  }
  function stopHold(why = 'release') {
    if (!held) return;
    clearInterval(held.timer);
    held = null;
    ctx.post('/api/jog/release', { why });
    mark();
  }
  function releaseToken(token) { if (held && held.token === token) stopHold(); }

  // ------------------------------------------------------------ step
  async function step(dir) {
    const a = axisOf(dir);
    const cap = lim().step_cap_mm[a];
    const dist = Math.min(opts.step, cap);
    if (opts.step > cap) message(`${a} steps are capped at ${cap} mm`);
    const L = lim();
    const feed = Math.min(a === 'Z' ? opts.z : opts.xy, (L.step_feed && L.step_feed[a]) || L.step_feed_max);
    flash(dir);
    await ctx.act('/api/jog', { axis: a, dist: signOf(dir) * dist, feed }, { what: `step ${dir}`, quiet: true });
  }

  function press(token, dir) {
    if (ctx.getState().motion === 'step') step(dir);
    else startHold(token, dir);
  }

  // ------------------------------------------------------------ DOM
  function mark() {
    for (const b of $$('[data-jog]')) b.classList.toggle('held', !!held && b.dataset.jog === held.dir);
  }
  function flash(dir) {
    const b = document.querySelector(`[data-jog="${dir}"]`);
    if (!b) return;
    b.classList.add('held');
    setTimeout(() => b.classList.remove('held'), 160);
  }
  function speedField(key, label, max, inc) {
    const nudge = s => `<button data-nudge="${key}" data-change="${s * inc}" aria-label="${s > 0 ? 'Increase' : 'Decrease'} ${label} feed by ${inc}">${svgIcon(s > 0 ? 'plus' : 'minus')}</button>`;
    return `<div class="feedControl" title="1 to ${max} mm/min (server cap)"><label for="jog_${key}">${label}<small>max ${max}</small></label>` +
      `<div class="fieldBox">${nudge(-1)}<input type="number" aria-label="${label} feed in millimetres per minute" id="jog_${key}" value="${opts[key]}" min="1" max="${max}" step="any">${nudge(1)}</div></div>`;
  }
  function html(isStep) {
    const L = lim();
    const btn = ([x, y, dir, keys, angle]) => {
      const glyph = `<svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" style="transform:rotate(${angle}deg)"><path d="M12 20V4m-7 7 7-7 7 7"/></svg>`;
      return `<button style="grid-column:${x};grid-row:${y}" data-jog="${dir}" aria-label="${dir}" aria-keyshortcuts="${keys}" title="${esc(keys.replace(' ', ' or '))}">${dir === 'X+' ? dir + glyph : glyph + dir}</button>`;
    };
    const cap = L.step_cap_mm;
    const distance = `<div class="subSection stepLine"><label class="field">Step distance<span class="fieldBox"><input type="number" id="jogIncrement" value="${opts.step}" min="0.001" max="${cap.X}" step="any"><small>mm</small></span></label>` +
      `<div class="stepKeys" role="group" aria-label="Step distance in millimetres">${STEP_KEYS.map(v => `<button data-group="step" aria-pressed="${opts.step === v}">${v}</button>`).join('')}</div>` +
      `<small>Each step is one /api/jog: at most ${cap.X} mm in X and Y, ${cap.Z} mm in Z, ${L.step_feed_max} mm/min.</small></div>`;
    return `<div class="padSection"><div id="jogPad" role="group" aria-label="Jog axes">${PAD.map(btn).join('')}` +
      `<button id="haltJog" aria-label="Stop jogging" title="Stop jogging (release)" style="grid-column:2;grid-row:2"><i></i></button></div></div>` +
      `<div class="subSection"><div class="row between"><h3>Feed rate</h3><small>mm/min</small></div><div class="jogFields">` +
      speedField('xy', 'XY', L.jog_feed_xy, 100) + speedField('z', 'Z', L.jog_feed_z, 25) + '</div></div>' +
      (isStep ? distance : `<small class="hint">Hold a key or button to move; release to stop. The server stops on its own if this page goes quiet for ${0.35} s.</small>`);
  }
  function bind() {
    for (const key of ['xy', 'z']) {
      const input = $(`jog_${key}`);
      const commit = v => {
        // the field may hold more than the hold cap (a step jog's cap can be higher); each send is capped
        const L = lim(), max = Math.max(key === 'z' ? L.jog_feed_z : L.jog_feed_xy, (L.step_feed || {})[key === 'z' ? 'Z' : 'X'] || 0);
        opts[key] = v !== '' && Number.isFinite(+v) ? Math.max(1, Math.min(max, Math.round(+v))) : opts[key];
        input.value = opts[key];
        save();
      };
      input.onchange = () => commit(input.value);
      input.onkeydown = e => { if (e.key === 'Enter') input.blur(); };
      for (const b of $$(`[data-nudge="${key}"]`)) b.onclick = () => commit(opts[key] + Number(b.dataset.change));
    }
    const inc = $('jogIncrement');
    if (inc) {
      const setStep = v => {
        opts.step = Math.max(0.001, Math.min(lim().step_cap_mm.X, Math.round(v * 1000) / 1000 || opts.step));
        inc.value = opts.step;
        for (const b of $$('[data-group=step]')) b.setAttribute('aria-pressed', String(+b.textContent === opts.step));
        save();
      };
      inc.onchange = () => setStep(+inc.value);
      inc.onkeydown = e => { if (e.key === 'Enter') inc.blur(); };
      for (const b of $$('[data-group=step]')) b.onclick = () => setStep(+b.textContent);
    }
    $('haltJog').onclick = () => stopHold();
    for (const b of $$('[data-jog]')) {
      b.onpointerdown = e => {
        if (e.button !== 0) return;
        e.preventDefault();
        b.focus({ preventScroll: true });
        b.setPointerCapture(e.pointerId);
        press(`p${e.pointerId}`, b.dataset.jog);
      };
      b.onpointerup = b.onlostpointercapture = e => releaseToken(`p${e.pointerId}`);
      b.onpointercancel = () => stopHold();
      b.onkeydown = e => { if ([' ', 'Enter'].includes(e.key)) { e.preventDefault(); e.stopPropagation(); if (!e.repeat) press('button', b.dataset.jog); } };
      b.onkeyup = e => { if ([' ', 'Enter'].includes(e.key)) releaseToken('button'); };
      b.onblur = () => releaseToken('button');
      b.oncontextmenu = e => e.preventDefault();
    }
  }

  // ------------------------------------------------------------ keyboard
  const active = () => ctx.getState().mode === 'machine' && ctx.getState().motion !== 'sequence';
  document.addEventListener('keydown', e => {
    if (!active() || e.isComposing || e.metaKey || e.ctrlKey || e.altKey || typingOrDialog(e.target)) return;
    if (!(e.key in KEY_DIR)) return;
    const dir = e.shiftKey && e.key === 'ArrowUp' ? 'Z+' : e.shiftKey && e.key === 'ArrowDown' ? 'Z−' : KEY_DIR[e.key];
    e.preventDefault();
    if (!e.repeat) press(e.key, dir);
  }, true);
  document.addEventListener('keyup', e => releaseToken(e.key));
  window.addEventListener('blur', () => stopHold('blur'));
  document.addEventListener('visibilitychange', () => { if (document.hidden) stopHold('hidden'); });

  /** the caps change with homing and the session limit: update the fields' max in place */
  let lastLim = '';
  function refreshLimits() {
    const L = lim(), key = JSON.stringify([L.jog_feed_xy, L.jog_feed_z, L.step_feed]);
    if (key === lastLim) return;
    lastLim = key;
    for (const [k, max] of [['xy', L.jog_feed_xy], ['z', L.jog_feed_z]]) {
      const input = $(`jog_${k}`);
      if (!input) continue;
      input.max = String(Math.max(max, (L.step_feed || {})[k === 'z' ? 'Z' : 'X'] || 0));
      const small = input.closest('.feedControl') && input.closest('.feedControl').querySelector('small');
      if (small) small.textContent = `max ${max}`;
    }
  }

  return { html, bind, refreshLimits, stop: () => stopHold('mode') };
}
