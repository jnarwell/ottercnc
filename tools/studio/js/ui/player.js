// Player + timeline (UX-SPEC §2.2 Simulation, §3.18): Fusion's eight transport controls, a
// speed control with presets (0.25× / 1× real time / 4× / 16× / 64× / max), time, loop, and a
// timeline with operation blocks, issue marks (red error, orange warning), thin tracks under
// it (binding colour per segment), hover tooltip, click to jump, drag to scrub, wheel to zoom.
// The model knows when a track has been watched (Control's preview gate): playback counts when
// every part of the timeline was played through; End (the button or the End key) also counts, by
// the owner's decision (UX inventory G33: a 7-minute path at 4x was 108 s of watching before the
// air cut). A scrub or a click on the timeline still adds nothing. The air cut, which traces the
// whole path above the stock, stays the gate before a real cut.
import { h, icon, fmtTime, clamp } from '../core/dom.js';

export const SPEEDS = [0.25, 1, 4, 16, 64, 'max'];

export function createPlayer() {
  let track = null; // {id, title, profile, ops:[{label,t0,t1,color}], marks:[{t,kind,text}], tracks:[{colorAt(t)}], kind}
  let t = 0, playing = false, speedIdx = 2, loop = false;
  const watched = new Set();
  const BINS = 400;
  let cover = null; // Uint8Array(BINS) for the current track: which parts were played through
  const subs = new Set();
  const emit = () => subs.forEach(fn => fn());
  const total = () => (track ? track.profile.total : 0);
  const rate = () => (SPEEDS[speedIdx] === 'max' ? Math.max(1, total() / 4) : SPEEDS[speedIdx]);
  return {
    get track() { return track; },
    get t() { return t; },
    get playing() { return playing; },
    get speed() { return SPEEDS[speedIdx]; },
    get loop() { return loop; },
    total,
    load(tr, { keepT = false } = {}) { if (!track || !tr || track.id !== tr.id) cover = new Uint8Array(BINS); track = tr; if (!keepT) t = 0; playing = false; emit(); },
    clear() { track = null; cover = null; t = 0; playing = false; emit(); },
    play() { if (!track) return; if (t >= total()) t = 0; playing = true; emit(); },
    pause() { playing = false; emit(); },
    toggle() { if (playing) this.pause(); else this.play(); },
    seek(nt) { t = clamp(nt, 0, total()); emit(); }, // a seek never counts as watching
    /** End: to the end of the track, and the track counts as watched */
    end() { if (!track) return; t = total(); playing = false; if (cover) cover.fill(1); watched.add(track.id); emit(); },
    setSpeed(i) { speedIdx = clamp(i, 0, SPEEDS.length - 1); emit(); },
    faster() { this.setSpeed(speedIdx + 1); }, slower() { this.setSpeed(speedIdx - 1); },
    setLoop(v) { loop = v; emit(); },
    watched: id => watched.has(id),
    /** fraction of the current track played through (0..1) */
    covered() { return cover ? cover.reduce((a, b) => a + b, 0) / BINS : 0; },
    sample() { return track ? track.profile.sample(t) : null; },
    /** move by one segment (dir ±1) */
    step(dir) {
      if (!track) return;
      const segs = track.profile.segs;
      const s = track.profile.sample(t);
      const k = clamp(s.seg + (dir > 0 ? 1 : (t > segs[s.seg].t0 + 1e-6 ? 0 : -1)), 0, segs.length - 1);
      this.seek(dir > 0 ? segs[k].t0 + segs[k].T : segs[k].t0);
    },
    /** previous / next operation block */
    op(dir) {
      if (!track || !track.ops || !track.ops.length) { this.seek(dir > 0 ? total() : 0); return; }
      const ops = track.ops;
      if (dir > 0) { const n = ops.find(o => o.t0 > t + 1e-3); this.seek(n ? n.t0 : total()); } else {
        const p = [...ops].reverse().find(o => o.t0 < t - 0.25);
        this.seek(p ? p.t0 : 0);
      }
    },
    frame(dt) {
      if (!playing || !track) return;
      const t0 = t;
      t += dt * rate();
      const T = total() || 1;
      if (cover) for (let i = Math.floor((t0 / T) * BINS), e = Math.min(BINS - 1, Math.floor((Math.min(t, T) / T) * BINS)); i <= e; i++) cover[i] = 1;
      if (t >= total()) {
        if (cover && cover.every(Boolean)) watched.add(track.id);
        if (loop) t = 0; else { t = total(); playing = false; }
      }
      emit();
    },
    onChange(fn) { subs.add(fn); return () => subs.delete(fn); },
  };
}

/** The 32 px player row + 48 px timeline, bound to a player model. */
export function playerView(player, { empty = 'Nothing to play.', extra = null } = {}) {
  const b = (ic, label, key, fn) => h('button', { class: 'ib', type: 'button', 'aria-label': label, 'data-tip': label, 'data-key': key || null, onclick: fn }, icon(ic, 16));
  const playB = b('play', 'Play / pause', 'Space', () => player.toggle());
  const speedL = h('span', { class: 'mono spd' });
  const speedDown = h('button', { class: 'ib sm', type: 'button', 'aria-label': 'Slower', 'data-tip': 'Slower', 'data-key': '[', onclick: () => player.slower() }, icon('minus', 12));
  const speedUp = h('button', { class: 'ib sm', type: 'button', 'aria-label': 'Faster', 'data-tip': 'Faster', 'data-key': ']', onclick: () => player.faster() }, icon('plus', 12));
  const time = h('span', { class: 'mono ptime' });
  const loopB = b('loop', 'Loop', '', () => player.setLoop(!player.loop));
  const title = h('span', { class: 'ptitle' });
  const row = h('div', { class: 'prow' },
    b('first', 'Start', 'Home', () => player.seek(0)), b('prevop', 'Previous operation', 'Ctrl+,', () => player.op(-1)),
    b('prevmv', 'Previous move', ',', () => player.step(-1)), playB, b('nextmv', 'Next move', '.', () => player.step(1)),
    b('nextop', 'Next operation', 'Ctrl+.', () => player.op(1)), b('last', 'End', 'End', () => player.end()),
    h('span', { class: 'psep' }), h('span', { class: 'speed', 'data-tip': 'Playback speed ([ and ])' }, speedDown, speedL, speedUp), time, loopB,
    h('span', { class: 'psep' }), title, h('span', { class: 'grow' }), extra);
  const cv = h('canvas', { class: 'tl', height: 48, 'aria-label': 'Timeline: click to jump, drag to scrub, wheel to zoom', role: 'slider', tabindex: '0' });
  const tipEl = h('div', { class: 'tltip', hidden: true });
  const tl = h('div', { class: 'tlwrap' }, cv, tipEl);
  const none = h('div', { class: 'empty' }, empty);
  const el = h('div', { class: 'player' }, row, tl, none);
  let zoom = 1, pan = 0; // visible window [pan, pan + total/zoom]

  const tx = x => { const T = player.total(); const w = cv.clientWidth || 1; return pan + (x / w) * (T / zoom); };
  const xt = s => { const T = player.total() || 1; return ((s - pan) / (T / zoom)) * (cv.clientWidth || 1); };
  function draw() {
    const w = cv.clientWidth, dpr = devicePixelRatio || 1;
    if (!w) return;
    if (cv.width !== Math.round(w * dpr)) { cv.width = Math.round(w * dpr); cv.height = 48 * dpr; }
    const g = cv.getContext('2d');
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    const css = getComputedStyle(document.documentElement);
    g.fillStyle = css.getPropertyValue('--bg-2');
    g.fillRect(0, 0, w, 48);
    const tr = player.track;
    if (!tr) return;
    const T = player.total();
    for (const o of tr.ops || [{ label: tr.title, t0: 0, t1: T }]) {
      const x0 = xt(o.t0), x1 = xt(o.t1);
      // pastel op colours are for the light theme: on dark they are dimmed and the label turns light (B15)
      const dark = document.documentElement.dataset.theme === 'dark';
      g.fillStyle = o.color || css.getPropertyValue('--accent-bg');
      g.globalAlpha = dark && o.color ? 0.35 : 1;
      g.fillRect(x0 + 0.5, 4, Math.max(1, x1 - x0 - 1), 20);
      g.globalAlpha = 1;
      g.fillStyle = o.color && !dark ? '#1f2328' : css.getPropertyValue('--text');
      g.font = '10px system-ui';
      if (x1 - x0 > 30) g.fillText(o.label, x0 + 4, 17, x1 - x0 - 8);
    }
    (tr.tracks || []).forEach((trk, k) => {
      const y = 27 + k * 6;
      for (let x = 0; x < w; x += 2) { g.fillStyle = trk.colorAt(tx(x)) || 'transparent'; g.fillRect(x, y, 2, 4); }
    });
    for (const m of tr.marks || []) {
      const x = xt(m.t);
      g.fillStyle = m.kind === 'error' ? '#cf222e' : '#e8890c';
      g.beginPath(); g.moveTo(x, 2); g.lineTo(x + 4, 8); g.lineTo(x - 4, 8); g.fill();
      g.fillRect(x - 0.5, 8, 1, 38);
    }
    const x = xt(player.t);
    g.fillStyle = css.getPropertyValue('--accent');
    g.fillRect(x - 1, 0, 2, 48);
  }
  function paint() {
    const tr = player.track;
    none.hidden = !!tr;
    row.style.visibility = tl.style.visibility = tr ? 'visible' : 'hidden';
    playB.replaceChildren(icon(player.playing ? 'pause' : 'play', 16));
    playB.setAttribute('aria-pressed', String(player.playing));
    loopB.setAttribute('aria-pressed', String(player.loop));
    const sp = player.speed;
    speedL.textContent = sp === 'max' ? 'max' : `${sp}×`;
    time.textContent = `${fmtTime(player.t)} / ${fmtTime(player.total())}`;
    title.textContent = tr ? tr.title : '';
    cv.setAttribute('aria-valuenow', String(Math.round(player.t * 10) / 10));
    draw();
  }
  let drag = false;
  cv.addEventListener('pointerdown', e => { drag = true; cv.setPointerCapture(e.pointerId); player.seek(tx(e.offsetX)); });
  cv.addEventListener('pointermove', e => {
    if (drag) player.seek(tx(e.offsetX));
    const tr = player.track;
    if (!tr) return;
    const s = tx(e.offsetX);
    const m = (tr.marks || []).find(k => Math.abs(xt(k.t) - e.offsetX) < 5);
    const o = (tr.ops || []).find(k => s >= k.t0 && s <= k.t1);
    const extraTip = tr.tipAt ? tr.tipAt(s) : '';
    tipEl.hidden = false;
    tipEl.textContent = m ? `${m.kind === 'error' ? 'Error' : 'Warning'} · ${m.text}` : `${fmtTime(s)}${o ? ` · ${o.label}` : ''}${extraTip ? ` · ${extraTip}` : ''}`;
    tipEl.style.left = `${clamp(e.offsetX, 60, cv.clientWidth - 60)}px`;
  });
  cv.addEventListener('pointerleave', () => { tipEl.hidden = true; });
  cv.addEventListener('pointerup', () => { drag = false; });
  cv.addEventListener('wheel', e => {
    e.preventDefault();
    const at = tx(e.offsetX);
    zoom = clamp(zoom * (e.deltaY < 0 ? 1.25 : 0.8), 1, 200);
    const T = player.total();
    pan = clamp(at - (e.offsetX / cv.clientWidth) * (T / zoom), 0, T - T / zoom);
    draw();
  }, { passive: false });
  cv.addEventListener('keydown', e => {
    if (e.key === 'ArrowRight') { player.step(1); e.preventDefault(); } else if (e.key === 'ArrowLeft') { player.step(-1); e.preventDefault(); }
  });
  const off = player.onChange(paint);
  new ResizeObserver(draw).observe(cv);
  paint();
  el.dispose = off;
  return el;
}
