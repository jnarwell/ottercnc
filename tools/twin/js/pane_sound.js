// Sound pane: the old page's audio strip in a floating panel beside the twin and the camera.
// Live level (dBFS, peak, clipping), what the analysis hears (spindle rpm, tooth pass,
// engagement, chatter), the governor's state, a live spectrogram (one column per new
// /api/audio/spectrum, newest at the right, 50 Hz - 20 kHz log) or the current spectrum with
// the spindle / tooth / chatter lines marked, and the analysis settings the old page had
// (flutes of the tool, the dial's rpm as a hint; blank = search): POST /api/audio/config.
// Polls the spectrum only while the panel is open.
import { h, icon, chips, numField, segmented } from './dom.js';

const SPEC_MS = 70;
const STALE_S = 1.0;
const DB_FLOOR = -110, DB_SPAN = 90; // colour scale, as jog.html
const RPM_MIN = 8000, RPM_MAX = 35000; // audio.configure limits
const r1 = v => (v == null ? '-' : (+v).toFixed(1));

/** violet -> magenta -> orange, as jog.html */
function heat(v) {
  v = Math.max(0, Math.min(1, v));
  return `hsl(${Math.round(260 + 150 * v) % 360},${Math.round(60 + 40 * v)}%,${Math.round(3 + 62 * v * v)}%)`;
}

export function soundPane(ctx, ws) {
  const body = ws.body('sound');
  const micChip = h('span', { class: 'badge' }, h('span', { class: 'bd' }), 'mic');
  ws.sub('sound').replaceWith(micChip);

  // --------------------------------------------------------------- picture
  let view = localStorage.getItem('twin.aud.view') === 'spectrum' ? 'spectrum' : 'gram';
  const gram = h('canvas', { class: 'aud-canvas', width: 600, height: 128 });
  const line = h('canvas', { class: 'aud-canvas', hidden: true });
  const axis = h('div', { class: 'aud-axis mono' }, h('span', {}, '50 Hz'), h('span', {}, '1 kHz'), h('span', {}, '20 kHz'));
  const stageNote = h('div', { class: 'aud-note', hidden: true });
  const stage = h('div', { class: 'aud-stage' }, gram, line, stageNote);
  const viewSw = segmented([{ value: 'gram', label: 'Spectrogram', tip: 'Time runs left to right, newest at the right; frequency up (log)' }, { value: 'spectrum', label: 'Spectrum', tip: 'The latest spectrum, with spindle / tooth / chatter marked' }], view, v => {
    view = v; localStorage.setItem('twin.aud.view', v); showView();
  });

  // --------------------------------------------------------------- level + features
  const levelBar = h('div', { class: 'aud-level' }, h('i'));
  const levelTxt = h('div', { class: 'small mono aud-lt' }, '-');
  const read = (ic, label) => {
    const v = h('div', { class: 'big' }, '-'), s = h('div', { class: 'small mono' }, '');
    return { el: h('div', { class: 'cam-read aud-read' }, h('div', { class: 'cr-h' }, icon(ic, 14), label), v, s), v, s };
  };
  const rSpin = read('target', 'Spindle'), rTooth = read('chart', 'Tooth pass'), rChat = read('warning', 'Chatter'), rEng = read('sliders', 'Engagement');
  const reads = h('div', { class: 'aud-reads' }, rSpin.el, rTooth.el, rChat.el, rEng.el);
  const govLine = h('div', { class: 'aud-gov small' });

  // --------------------------------------------------------------- settings
  let editing = false;
  const flutes = chips([1, 2, 3, 4].map(n => ({ value: n, label: String(n), tip: `${n}-flute tool: the tooth pass is ${n} × the spindle frequency` })), null,
    v => ctx.act('/api/audio/config', { flutes: v }, { what: 'flutes', quiet: false }));
  const rpm = numField({ tag: 'rpm', value: null, step: 500, unit: '', digits: 0, min: RPM_MIN, max: RPM_MAX, placeholder: 'search', width: '120px',
    tip: `The router dial's rpm, as a hint for finding the spindle (${RPM_MIN}..${RPM_MAX}). Blank = search 9k - 33.6k rpm.`,
    onChange: v => { clearTimeout(rpmT); rpmT = setTimeout(() => ctx.act('/api/audio/config', { rpm: v == null ? null : Math.round(v) }, { what: 'dial rpm' }), 350); } });
  let rpmT = 0;
  rpm.input.addEventListener('focus', () => { editing = true; });
  rpm.input.addEventListener('blur', () => { editing = false; });
  const settings = h('div', { class: 'aud-set' }, h('span', { class: 'lab' }, 'Flutes'), flutes, h('span', { class: 'lab' }, 'Dial'), rpm);

  body.append(h('div', { class: 'aud-top' }, viewSw, h('span', { class: 'grow' }), axis), stage,
    h('div', { class: 'aud-lv' }, levelBar, levelTxt), reads, govLine, settings);

  function showView() {
    gram.hidden = view !== 'gram';
    line.hidden = view !== 'spectrum';
    viewSw.set(view);
    if (view === 'spectrum' && last) drawLine(last);
  }

  // --------------------------------------------------------------- spectrum polling
  let lastT = null, busy = false, timer = 0, last = null, fails = 0;
  const g = gram.getContext('2d');
  g.fillStyle = '#0c0f16';
  g.fillRect(0, 0, gram.width, gram.height);
  async function tick() {
    clearTimeout(timer);
    if (!ws.isShown('sound') || document.hidden) { timer = setTimeout(tick, 400); return; }
    if (busy) return;
    busy = true;
    const r = await ctx.get('/api/audio/spectrum');
    busy = false;
    if (r.ok && r.data && Array.isArray(r.data.db)) {
      fails = 0;
      if (r.data.t !== lastT) { lastT = r.data.t; last = r.data; column(r.data); if (view === 'spectrum') drawLine(r.data); }
    } else fails++;
    stageNote.hidden = !fails || !!last && fails < 4;
    if (!stageNote.hidden) stageNote.textContent = r.status === 503 ? 'No spectrum yet (microphone starting or down)' : `No spectrum: ${r.error || '?'}`;
    timer = setTimeout(tick, fails ? 800 : SPEC_MS);
  }
  function column(sp) {
    const W = gram.width, H = gram.height, n = sp.db.length, w = 2;
    g.drawImage(gram, -w, 0);
    for (let i = 0; i < n; i++) {
      const y0 = Math.floor(H - (i + 1) * H / n), y1 = Math.floor(H - i * H / n);
      g.fillStyle = heat((sp.db[i] - DB_FLOOR) / DB_SPAN);
      g.fillRect(W - w, y0, w, Math.max(1, y1 - y0));
    }
  }
  function drawLine(sp) {
    const rect = stage.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    const W = Math.max(1, Math.round(rect.width * dpr)), H = Math.max(1, Math.round(rect.height * dpr));
    if (line.width !== W || line.height !== H) { line.width = W; line.height = H; }
    const c = line.getContext('2d');
    c.fillStyle = '#0c0f16';
    c.fillRect(0, 0, W, H);
    const f = sp.f || [], db = sp.db, n = db.length;
    const lf0 = Math.log10(f[0] || 50), lf1 = Math.log10(f[n - 1] || 20000);
    const X = hz => ((Math.log10(hz) - lf0) / (lf1 - lf0 || 1)) * W;
    const Y = d => H - Math.max(0, Math.min(1, (d - DB_FLOOR) / DB_SPAN)) * H;
    c.strokeStyle = '#ffffff14';
    c.lineWidth = 1;
    for (const hz of [100, 1000, 10000]) { c.beginPath(); c.moveTo(X(hz), 0); c.lineTo(X(hz), H); c.stroke(); }
    const fe = ((ctx.getState().bench || {}).audio || {}).features || {};
    const mark = (hz, col) => { if (!hz) return; c.strokeStyle = col; c.setLineDash([4 * dpr, 4 * dpr]); c.beginPath(); c.moveTo(X(hz), 0); c.lineTo(X(hz), H); c.stroke(); c.setLineDash([]); };
    mark(fe.spindle_hz, '#7ee0a6');
    mark(fe.tooth_hz, '#b9a8ff');
    mark(fe.chatter_hz, '#ff9a6b');
    c.strokeStyle = '#ffb35c';
    c.lineWidth = 1.5 * dpr;
    c.beginPath();
    for (let i = 0; i < n; i++) { const x = f.length === n ? X(f[i]) : (i / (n - 1)) * W; i ? c.lineTo(x, Y(db[i])) : c.moveTo(x, Y(db[i])); }
    c.stroke();
  }
  new ResizeObserver(() => { if (view === 'spectrum' && last) drawLine(last); }).observe(stage);

  // --------------------------------------------------------------- status
  let lastSig = '';
  function update(s, ch) {
    if (!ch.includes('bench') && !ch.includes('jobStatus')) return;
    const a = (s.bench && s.bench.audio) || {};
    const gv = (s.jobStatus && s.jobStatus.governor) || a.governor || {};
    const sig = JSON.stringify([a.level_db, a.peak, a.running, a.age_s != null && a.age_s < STALE_S, a.error, a.features, a.flutes, a.rpm_hint, gv.active, gv.why, a.recording]);
    if (sig === lastSig) return;
    lastSig = sig;
    const live = !!a.available && a.running && a.age_s != null && a.age_s < STALE_S;
    micChip.className = `badge ${!a.available ? '' : live ? (a.clipping ? 'warn' : 'ok') : 'bad'}`;
    micChip.lastChild.textContent = !a.available ? 'no mic' : live ? `${r1(a.level_db)} dB${a.recording ? ' · rec' : ''}` : 'MIC DOWN';
    micChip.dataset.tip = (a.device || 'no audio in this app') + (a.error ? ` · ${a.error}` : '') + (a.features_fps != null ? ` · ${a.features_fps} analyses/s` : '');
    levelBar.firstChild.style.width = a.level_db == null ? '0' : `${Math.max(0, Math.min(100, ((a.level_db + 80) / 80) * 100))}%`;
    levelBar.classList.toggle('clip', !!a.clipping);
    levelTxt.textContent = !a.available ? (a.error || 'no audio in this app')
      : `${a.device || '?'} · level ${r1(a.level_db)} dBFS · peak ${a.peak == null ? '-' : (+a.peak).toFixed(2)}${a.clipping ? ' · CLIPPING' : ''}${a.error ? ` · ${a.error}` : ''}`;
    const f = a.features || {};
    const put = (r, v, sub) => { r.v.textContent = v; r.v.classList.toggle('dim', v === '-' || v === 'not heard'); r.s.textContent = sub; };
    put(rSpin, f.rpm == null ? 'not heard' : `${Math.round(f.rpm).toLocaleString('en-US')} rpm`, f.spindle_hz == null ? (a.rpm_hint ? `hint ${a.rpm_hint} rpm` : 'searching 9k - 33.6k rpm') : `${r1(f.spindle_hz)} Hz`);
    put(rTooth, f.tooth_hz == null ? '-' : `${r1(f.tooth_hz)} Hz`, f.tooth_db == null ? `${a.flutes || '?'} flutes` : `${r1(f.tooth_db)} dB · ${a.flutes || '?'} flutes`);
    put(rChat, f.chatter_db == null ? '-' : `${r1(f.chatter_db)} dB`, f.chatter_hz ? `@ ${Math.round(f.chatter_hz)} Hz` : '');
    put(rEng, f.broadband_db == null ? '-' : `${r1(f.broadband_db)} dB`, f.flatness == null ? '' : `flatness ${(+f.flatness).toFixed(2)}`);
    govLine.replaceChildren(icon(gv.active ? 'flag' : 'info', 14), h('b', {}, `Governor ${gv.active ? 'ON' : 'off'}`), gv.why && gv.why !== 'off' ? h('span', { class: 'muted' }, gv.why) : null);
    govLine.classList.toggle('on', !!gv.active);
    flutes.set(a.flutes ?? null);
    flutes.buttons.forEach(b => { b.disabled = !a.available; });
    rpm.input.disabled = !a.available;
    if (!editing) rpm.set(a.rpm_hint ?? null);
  }

  ws.onChange(() => { if (ws.isShown('sound')) tick(); });
  document.addEventListener('visibilitychange', () => { if (!document.hidden) tick(); });
  showView();
  tick();
  return { update };
}
