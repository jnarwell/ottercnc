// The transport bar under the 3D view (reference): play / pause, previous / next phase, a
// seek rail with phase breaks, the clock and the preview speed. It plays a "track" (a server
// plan, a job path or the reversal test) through the motion planner, and drives the ghost.
// While the machine itself is moving, the same bar shows the live progress read-only.
import { $, $$, svgIcon } from './ui.js';
import { fmtClock } from './motion.js';

const RATES = [0.1, 0.25, 0.5, 1, 2, 5, 10, 25, 50, 100];

export function createTransport() {
  let track = null; // {id, title, profile, phases:[{label, t}], phaseOf(sample) -> index, kind}
  let t = 0, playing = false, rate = Number(localStorage.getItem('twin.rate')) || 2, live = null;
  const watched = new Set();
  const listeners = new Set();
  const emit = () => listeners.forEach(fn => fn());

  const total = () => (track ? track.profile.total : 0);
  function phaseIndex(time) {
    if (!track || !track.phases.length) return 0;
    let k = 0;
    track.phases.forEach((p, i) => { if (p.t <= time + 1e-9) k = i; });
    return k;
  }
  const fmtRate = r => `${r < 1 ? r : Math.round(r * 10) / 10}×`;
  function setRate(r) {
    if (live) return;
    rate = Math.max(RATES[0], Math.min(RATES[RATES.length - 1], Number(r) || rate));
    localStorage.setItem('twin.rate', String(rate));
    $('rate').textContent = fmtRate(rate);
    $('rateDown').disabled = rate <= RATES[0];
    $('rateUp').disabled = rate >= RATES[RATES.length - 1];
  }
  /** one notch faster (+1) or slower (-1) through RATES, from wherever the rate is now */
  function stepRate(dir) {
    const next = dir > 0 ? RATES.find(v => v > rate + 1e-9) : [...RATES].reverse().find(v => v < rate - 1e-9);
    if (next != null) setRate(next);
  }

  const api = {
    get track() { return track; },
    get t() { return t; },
    get playing() { return playing; },
    get rate() { return rate; },
    get live() { return live; },
    load(tr, { keepTime = false } = {}) {
      track = tr;
      if (!keepTime) t = 0;
      t = Math.min(t, total());
      playing = false;
      drawBreaks();
      emit();
    },
    clear() { track = null; t = 0; playing = false; drawBreaks(); emit(); },
    play(atRate) {
      if (!track || live) return;
      if (atRate) setRate(atRate);
      if (t >= total() - 1e-6) t = 0;
      playing = true;
      emit();
    },
    pause() { if (playing) { playing = false; emit(); } },
    toggle() { if (playing) api.pause(); else api.play(); },
    seek(time) { if (!track || live) return; t = Math.max(0, Math.min(total(), time)); emit(); },
    restart(atRate) { if (!track || live) return; t = 0; api.play(atRate); },
    /** has this track id been played through to its end? */
    watched: id => watched.has(id),
    sample() { return track ? track.profile.sample(t) : null; },
    phase: () => phaseIndex(t),
    /** live: {title, step, frac, elapsed, total, v} while the machine runs something; null otherwise */
    setLive(l) { live = l; if (l) playing = false; },
    onChange(fn) { listeners.add(fn); },
    setRate,
    stepRate,
    frame(dt) {
      if (playing && track) {
        t = Math.min(total(), t + dt * rate);
        if (t >= total()) { playing = false; watched.add(track.id); emit(); }
      }
      paint();
    },
  };

  // ------------------------------------------------------------ DOM
  function drawBreaks() {
    const tot = total();
    $('breaks').innerHTML = track && tot > 0 ? track.phases.slice(1).map(p => `<i style="left:${(100 * p.t) / tot}%"></i>`).join('') : '';
  }
  let lastPaint = '';
  function paint() {
    let title, step, frac, now, tot, v, stateText, run;
    if (live) {
      ({ title, step, frac } = live);
      now = live.elapsed; tot = live.total; v = live.v; stateText = live.state || 'Running'; run = true;
    } else {
      const s = track ? track.profile.sample(t) : null;
      tot = total(); now = t; frac = tot ? t / tot : 0;
      title = track ? track.title : '';
      step = track && track.phases.length ? track.phases[phaseIndex(t)].label : '';
      if (step === title) step = ''; // a one-phase plan: its only phase is named after it
      v = s ? s.v : null;
      stateText = playing ? 'Preview' : track ? (t >= tot - 1e-6 && tot > 0 ? 'Previewed' : 'Paused') : 'Ready';
      run = playing;
    }
    const key = [title, step, Math.round(frac * 2000), now != null ? now.toFixed(1) : '', tot, v == null ? '' : Math.round(v), stateText, run, !!track, rate].join('|');
    if (key === lastPaint) return;
    lastPaint = key;
    $('title').textContent = title || '';
    $('step').textContent = step || '';
    $('time').textContent = fmtClock(now || 0);
    $('total').textContent = fmtClock(tot || 0);
    $('fill').style.width = `${Math.round((frac || 0) * 1000) / 10}%`;
    if (document.activeElement !== $('seek')) $('seek').value = Math.round((frac || 0) * 10000);
    $('speedRead').textContent = v == null ? '-' : Number(v.toFixed(0)).toLocaleString('en-US');
    $('playState').textContent = stateText;
    $('status').classList.toggle('run', !!run);
    $('play').innerHTML = svgIcon(playing ? 'pause' : 'play');
    $('play').disabled = !!live || !track;
    $('seek').disabled = !!live || !track;
    $('prev').disabled = $('next').disabled = !!live || !track;
  }

  // ------------------------------------------------------------ controls
  $('rateDown').onclick = () => stepRate(-1);
  $('rateUp').onclick = () => stepRate(1);
  $('rateCtl').addEventListener('wheel', e => { e.preventDefault(); stepRate(e.deltaY < 0 ? 1 : -1); }, { passive: false });
  document.addEventListener('keydown', e => {
    if (e.target.closest('input,textarea,select,[contenteditable]')) return;
    if (e.key === ']') { e.preventDefault(); stepRate(1); }
    else if (e.key === '[') { e.preventDefault(); stepRate(-1); }
  });
  $('seek').oninput = e => api.seek((+e.target.value / 1e4) * total());
  $('play').onclick = () => api.toggle();
  $('prev').onclick = () => {
    if (!track) return;
    const k = phaseIndex(t);
    const ph = track.phases;
    api.seek(ph[Math.max(0, k - (t - ph[k].t < 0.3 ? 1 : 0))].t);
  };
  $('next').onclick = () => { if (track) { const n = track.phases[phaseIndex(t) + 1]; api.seek(n ? n.t : total()); } };
  setRate(rate);
  paint();
  return api;
}
