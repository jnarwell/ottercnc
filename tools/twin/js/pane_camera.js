// Camera pane: the server's annotated frame (/api/live.jpg, half size) drawn into a canvas
// (decode off-screen, then draw: no flicker), ~10 fps while visible. Click the picture to lock
// on the dial or the gauge (the server picks from the click point, in full-resolution frame
// px). Big dial + gauge readouts overlaid, Zero view, Lock gauge, Reconnect camera.
import { h, icon, toast } from './dom.js';

const FRAME_MS = 100; // ~10 fps
const STREAM_SCALE = 0.5; // /api/live.jpg is the frame at half size (gserve: cam.jpeg(0.5))
const STALE_S = 1.0;

const sgn = (v, d) => (v >= 0 ? '+' : '−') + Math.abs(v).toFixed(d);

export function cameraPane(ctx, ws) {
  const body = ws.body('camera');
  const canvas = h('canvas', { class: 'cam-canvas', 'data-tip': 'Click the dial or the gauge display to lock on it' });
  const g = canvas.getContext('2d');
  const marker = h('div', { class: 'cam-click', hidden: true });
  const nofeed = h('div', { class: 'cam-nofeed', hidden: true });

  const dialV = h('div', { class: 'big' }, '—');
  const dialS = h('div', { class: 'small mono' }, '');
  const dialState = h('span', { class: 'lk' });
  const dialBox = h('div', { class: 'cam-read dial' }, h('div', { class: 'cr-h' }, icon('dial', 14), 'Dial', dialState), dialV, dialS);
  const gaugeV = h('div', { class: 'big' }, '—');
  const gaugeS = h('div', { class: 'small mono' }, '');
  const gaugeState = h('span', { class: 'lk' });
  const gaugeBox = h('div', { class: 'cam-read gauge' }, h('div', { class: 'cr-h' }, icon('gauge', 14), 'Gauge', gaugeState), gaugeV, gaugeS);
  const reads = h('div', { class: 'cam-reads' }, dialBox, gaugeBox);
  const stage = h('div', { class: 'cam-stage' }, canvas, marker, nofeed, reads);

  const btn = (ic, label, tip, fn) => { const b = h('button', { class: 'btn sm', type: 'button', 'data-tip': tip }, icon(ic, 16), h('span', {}, label)); b.addEventListener('click', () => { if (!b.disabled) fn(); }); return b; };
  const btnZero = btn('zero', 'Zero', 'Dial: call the current reading zero (view zero)', () => ctx.act('/api/dial/zero', {}, { what: 'zero view', okMsg: 'Dial view zeroed' }));
  const btnGauge = btn('gauge', 'Find gauge', 'Find the force gauge display in the whole frame and lock on it', lockGauge);
  const btnRecam = btn('refresh', 'Reconnect camera', 'Restart the camera on the server and reload the live picture', reconnect);
  const camChip = h('span', { class: 'badge' }, h('span', { class: 'bd' }), 'camera');
  const bar = h('div', { class: 'cam-bar' }, btnZero, btnGauge, h('span', { class: 'grow' }), btnRecam);
  ws.sub('camera').replaceWith(camChip); // camera health lives in the pane header
  body.append(stage, bar);

  // --------------------------------------------------------------- frames
  let bmp = null, fit = null, lastOk = 0, fails = 0, timer = 0, busy = false, frames = 0, fpsShown = 0, fpsT = performance.now();
  async function nextFrame() {
    clearTimeout(timer);
    if (!ws.isShown('camera') || document.hidden) { timer = setTimeout(nextFrame, 400); return; }
    if (busy) return;
    busy = true;
    const t0 = performance.now();
    try {
      const r = await fetch(`/api/live.jpg?t=${Date.now()}`, { cache: 'no-store' });
      if (r.ok && (r.headers.get('Content-Type') || '').startsWith('image/')) {
        const nb = await createImageBitmap(await r.blob());
        if (bmp) bmp.close();
        bmp = nb;
        draw();
        lastOk = performance.now();
        fails = 0;
        frames++;
      } else fails++;
    } catch { fails++; }
    busy = false;
    const now = performance.now();
    if (now - fpsT > 1000) { fpsShown = (frames * 1000) / (now - fpsT); frames = 0; fpsT = now; }
    renderNoFeed();
    timer = setTimeout(nextFrame, fails ? 600 : Math.max(0, FRAME_MS - (performance.now() - t0)));
  }
  function draw() {
    const r = stage.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    const W = Math.max(1, Math.round(r.width * dpr)), H = Math.max(1, Math.round(r.height * dpr));
    if (canvas.width !== W || canvas.height !== H) { canvas.width = W; canvas.height = H; }
    g.fillStyle = '#000';
    g.fillRect(0, 0, W, H);
    if (!bmp) { fit = null; return; }
    // fit above the readouts when that costs little; else under them (they are translucent)
    const rh = reads.offsetHeight ? (reads.offsetHeight + 16) * dpr : 0;
    const kFull = Math.min(W / bmp.width, H / bmp.height);
    const kAbove = Math.min(W / bmp.width, Math.max(1, H - rh) / bmp.height);
    const above = kAbove >= 0.82 * kFull;
    const k = above ? kAbove : kFull;
    const dw = bmp.width * k, dh = bmp.height * k;
    const ox = (W - dw) / 2, oy = above ? Math.max(0, (H - rh - dh) / 2) : (H - dh) / 2;
    // readouts right under the picture when it fits above them, else along the bottom
    reads.style.top = above ? `${Math.round((oy + dh) / dpr) + 8}px` : '';
    reads.style.bottom = above ? 'auto' : '';
    g.imageSmoothingQuality = 'high';
    g.drawImage(bmp, ox, oy, dw, dh);
    fit = { k: k / dpr, ox: ox / dpr, oy: oy / dpr, w: bmp.width, h: bmp.height };
    canvas._fit = fit; // for tests: stream px -> CSS px
  }
  new ResizeObserver(() => draw()).observe(stage);

  // --------------------------------------------------------------- click to lock
  canvas.addEventListener('click', async e => {
    if (!fit) return;
    const r = canvas.getBoundingClientRect();
    const sx = (e.clientX - r.left - fit.ox) / fit.k, sy = (e.clientY - r.top - fit.oy) / fit.k;
    if (sx < 0 || sy < 0 || sx > fit.w || sy > fit.h) return;
    const x = sx / STREAM_SCALE, y = sy / STREAM_SCALE; // full-resolution frame px, as jog.html
    marker.style.left = `${e.clientX - r.left}px`;
    marker.style.top = `${e.clientY - r.top}px`;
    marker.hidden = false;
    marker.classList.remove('go'); void marker.offsetWidth; marker.classList.add('go');
    setTimeout(() => { marker.hidden = true; }, 900);
    const res = await ctx.act('/api/dial/lock', { x: Math.round(x), y: Math.round(y) }, { what: 'lock' });
    if (res.ok && res.data) {
      if (res.data.locked === 'gauge') toast('Locked on the gauge display', 'ok');
      else toast(`Locked on the dial${res.data.tilt_ratio != null ? ` · tilt ${(+res.data.tilt_ratio).toFixed(2)}` : ''}${res.data.ellipse_ok === false ? ' · ellipse poor' : ''}`, 'ok');
    }
  });
  async function lockGauge() {
    const r = await ctx.act('/api/gauge/lock', {}, { what: 'gauge lock' });
    if (r.ok) toast('Gauge display found and locked', 'ok');
  }
  async function reconnect() {
    btnRecam.disabled = true;
    const r = await ctx.act('/api/camera/restart', {}, { what: 'camera restart' });
    btnRecam.disabled = false;
    if (r.ok) toast('Camera restarted', 'ok');
    fails = 0;
    nextFrame();
  }

  // --------------------------------------------------------------- readouts
  function renderNoFeed() {
    const s = ctx.getState().bench;
    const cam = (s && s.camera) || {};
    const age = performance.now() - lastOk;
    let msg = null;
    if (fails && !bmp) msg = 'No picture from the server';
    else if (fails > 2) msg = 'Picture stopped arriving';
    else if (cam.error) msg = `Camera: ${cam.error}`;
    else if (bmp && age > 3000) msg = 'Picture is stale';
    nofeed.hidden = !msg;
    if (msg) nofeed.replaceChildren(icon('warning', 18), h('span', {}, msg), h('button', { class: 'btn sm', type: 'button', onclick: reconnect }, icon('refresh', 16), 'Reconnect camera'));
  }
  function update(s, ch) {
    if (!ch.includes('bench')) return;
    const b = s.bench || {};
    const cam = b.camera || {};
    const live = cam.running && (cam.age_s ?? 99) < STALE_S;
    camChip.className = `badge ${live ? 'ok' : 'bad'}`;
    camChip.lastChild.textContent = cam.running ? `${Math.round(cam.fps ?? 0)} fps · ${fpsShown.toFixed(0)} shown${cam.recording ? ' · rec' : ''}` : (cam.error ? 'NO CAMERA' : 'camera off');
    camChip.dataset.tip = cam.error || `server camera ${cam.fps ?? '?'} fps, frame ${cam.age_s ?? '?'} s old${cam.reconnects ? ` · ${cam.reconnects} reconnects` : ''}`;
    const d = b.dial || {};
    dialState.textContent = d.locked ? 'locked' : 'not locked';
    dialState.className = `lk ${d.locked ? (d.um == null ? 'warn' : 'ok') : 'off'}`;
    dialV.textContent = d.um == null ? (d.locked ? 'unreadable' : 'click dial') : `${sgn(d.um, 1)} µm`;
    dialV.classList.toggle('dim', d.um == null);
    dialS.textContent = d.locked ? [d.div == null ? null : `${sgn(d.div, 2)} div`, d.conf == null ? null : `conf ${d.conf}`, d.tilt_ratio == null ? null : `tilt ${d.tilt_ratio}`, d.shift_px ? `shift ${d.shift_px}px` : null].filter(Boolean).join(' · ') : 'click the dial face';
    const gs = b.gauge || {};
    gaugeState.textContent = gs.locked ? 'locked' : 'not locked';
    gaugeState.className = `lk ${gs.locked ? (gs.newton == null ? 'warn' : 'ok') : 'off'}`;
    gaugeV.textContent = gs.newton == null ? (gs.locked ? 'unreadable' : 'click gauge') : `${gs.newton.toFixed(1)} N`;
    gaugeV.classList.toggle('dim', gs.newton == null);
    gaugeS.textContent = gs.locked ? [gs.text != null && gs.newton == null ? `reads "${gs.text}"` : null, gs.margin != null ? `margin ${gs.margin}` : null].filter(Boolean).join(' · ') : 'click its display, or Find gauge';
    const running = !!(b.suite && b.suite.running);
    btnZero.disabled = !d.locked;
    canvas.classList.toggle('locked-out', running);
    canvas.dataset.tip = running ? 'A suite is running: stop it before re-locking' : 'Click the dial or the gauge display to lock on it';
  }
  ws.onChange(() => { if (ws.isShown('camera')) { nextFrame(); requestAnimationFrame(draw); } });
  document.addEventListener('visibilitychange', () => { if (!document.hidden) nextFrame(); });
  nextFrame();
  return { update };
}
