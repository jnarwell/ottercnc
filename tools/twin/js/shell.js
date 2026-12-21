// The frame around the twin: the header status chip, the bottom status bar (state, live feed,
// last log line, keyboard hints), the log drawer, the refusal banner, the layers menu, the
// tool view and live camera panels, fullscreen, and the coordinate readout with its
// Machine / Work toggle.
import { $, $$, svgIcon, esc, fmt3 } from './ui.js';

/** {cls, text} for the machine state, from the fast twin state and the link. */
export function machineState(s) {
  const tw = s.twin;
  if (s.link === 'down') return { cls: 'bad', text: 'Server not answering' };
  if (!tw || s.link !== 'ok') return { cls: '', text: 'Connecting' };
  if (!tw.connected) return { cls: '', text: 'Not connected' };
  if (tw.tripped) return { cls: 'bad', text: 'Stopped · re-arm' };
  const m = tw.motion;
  if (tw.state === 'Hold') return { cls: 'warn', text: 'Hold' };
  if (tw.state === 'Home' || tw.busy === 'homing') return { cls: 'run', text: 'Homing' };
  if (m && m.kind === 'job') return { cls: 'run', text: `${m.mode === 'real' ? 'Cutting' : 'Air cut'} · ${m.at || 0}/${m.of || '?'}` };
  if (m && m.kind === 'jog') return { cls: 'run', text: 'Jogging' };
  if (m) return { cls: 'run', text: `Running ${m.kind}` };
  if (tw.busy) return { cls: 'run', text: `Busy · ${tw.busy}` };
  if (tw.state === 'Alarm') return { cls: 'warn', text: 'Alarm' };
  return tw.homed ? { cls: 'ok', text: `${tw.state || 'Idle'} · homed` } : { cls: 'warn', text: `${tw.state || 'Idle'} · not homed` };
}

export function createShell(ctx) {
  // ------------------------------------------------------------ refusal banner
  let refusalTimer = 0;
  function showRefusal(r) {
    const el = $('refusal');
    el.hidden = !r;
    if (!r) return;
    el.innerHTML = `${svgIcon('warning')}<div><div class="rf-what">Refused · ${esc(r.what)}</div><div>${esc(r.error)}</div></div><button aria-label="Dismiss">${svgIcon('close')}</button>`;
    el.querySelector('button').onclick = () => ctx.set({ refusal: null });
    clearTimeout(refusalTimer);
    refusalTimer = setTimeout(() => { if (ctx.getState().refusal === r) ctx.set({ refusal: null }); }, 9000);
  }

  // ------------------------------------------------------------ chip + status bar
  let lastChip = '';
  function paintState(s) {
    const st = machineState(s);
    const key = st.cls + st.text;
    if (key !== lastChip) {
      lastChip = key;
      $('chip').className = `chip-state ${st.cls}`;
      $('chip').querySelector('b').textContent = st.text;
      $('sbState').className = `sb-state ${st.cls}`;
      $('sbState').querySelector('b').textContent = st.text;
    }
    const age = s.twin && s.twin.status_age_s;
    $('sbLink').textContent = s.link === 'ok' ? (age == null ? 'server ok' : `server ok · status ${age < 10 ? (+age).toFixed(1) : Math.round(age)} s old`) : s.link === 'down' ? 'server down' : 'server …';
    $('sbLink').title = 'Age of the last controller status report' + (s.twin && s.twin.alarm ? ` · ${s.twin.alarm}` : '');
    $('sbLink').className = `sb-link ${s.link === 'down' ? 'bad' : ''}`;
  }
  function paintFeed(s, speed) {
    const tw = s.twin || {};
    const L = tw.limits;
    $('sbFeed').textContent = `feed ${tw.feed_override ?? '—'}% · ${speed == null ? '—' : Math.round(speed)} mm/min` +
      (L ? (L.known ? ` · limit XY ${L.plan_feed_xy} Z ${L.plan_feed_z}${L.session ? ' (session)' : ''}` : ' · LIMITS UNKNOWN') : '');
  }
  /** status bar: microphone and measurement calibration (the old page's mic and cal pills) */
  let lastBench = '';
  function paintBench(s) {
    const b = s.bench || {}, a = b.audio || {}, cal = b.cal || {};
    const key = JSON.stringify([a.available, a.running, a.age_s != null && a.age_s < 1, Math.round(a.level_db ?? -999), a.clipping, a.error, a.recording, cal]);
    if (key === lastBench) return;
    lastBench = key;
    const live = a.available && a.running && a.age_s != null && a.age_s < 1;
    const mic = $('sbMic');
    mic.className = `sb-mic ${!a.available ? '' : live ? (a.clipping ? 'warn' : 'ok') : 'bad'}`;
    mic.querySelector('span').textContent = !a.available ? 'no mic' : live ? `mic ${a.level_db == null ? '—' : (+a.level_db).toFixed(0)} dB${a.clipping ? ' CLIP' : ''}${a.recording ? ' · rec' : ''}` : 'MIC DOWN';
    mic.title = `${a.device || 'no audio in this app'}${a.error ? ` · ${a.error}` : ''} · click for the sound panel`;
    const nominal = String(cal.gain_source || '').includes('nominal');
    $('sbCal').textContent = cal.um_per_div == null ? 'cal —' : `${cal.um_per_div} µm/div · settle ${cal.settle_s} s · ${cal.n_frames} frames`;
    $('sbCal').className = `sb-cal ${nominal ? 'warn' : ''}`;
    $('sbCal').title = `Measurement calibration in use: ${cal.gain_source || '?'}${nominal ? ' (NOMINAL gain: not calibrated)' : ''}`;
  }
  function paintLog(s) {
    const lines = (s.bench && s.bench.log) || [];
    const last = lines[lines.length - 1] || '—';
    $('sbLogLine').textContent = last;
    $('sbLog').classList.toggle('bad', /STOP|FAIL|error|refus|trip/i.test(last));
  }
  $('sbLog').onclick = () => { $('logDrawer').hidden = !$('logDrawer').hidden; ctx.panesChanged(); };
  $('closeLog').onclick = () => { $('logDrawer').hidden = true; };
  $('copyLog').onclick = () => navigator.clipboard.writeText(((ctx.getState().bench || {}).log || []).join('\n')).catch(() => {});

  // ------------------------------------------------------------ position readout
  function paintPosition(p) {
    const s = ctx.getState();
    const work = s.frame === 'work';
    const z = (s.twin && s.twin.work_zero) || [null, null, null];
    ['px', 'py', 'pz'].forEach((id, i) => {
      $(id).textContent = !p ? '—' : work ? (z[i] == null ? 'no zero' : fmt3(p[i] - z[i])) : fmt3(p[i]);
    });
  }
  $('frame').onclick = () => {
    const f = ctx.getState().frame === 'work' ? 'machine' : 'work';
    ctx.set({ frame: f });
    $('frame').innerHTML = `${f === 'work' ? 'Work' : 'Machine'} ${svgIcon('exchange')}`;
    $('frame').title = f === 'work' ? 'Work coordinates (machine minus work zero). Click for machine.' : 'Machine coordinates (home = 0). Click for work.';
  };

  // ------------------------------------------------------------ layers
  const LAYERS = [['path', 'Paths and progress'], ['pins', 'Saved positions'], ['stock', 'Stock at work zero'], ['fixtures', 'Usable area, job outline, clamps (estimated)'], ['travel', 'Homed box and keep-out']];
  function paintLayers() {
    const l = ctx.scene.layers;
    $('layerList').innerHTML = LAYERS.map(([k, t]) => `<label><input type="checkbox" data-layer="${k}" ${l[k] ? 'checked' : ''}>${t}</label>`).join('');
    for (const c of $$('[data-layer]')) c.onchange = () => { ctx.scene.setLayers({ [c.dataset.layer]: c.checked }); localStorage.setItem('twin.layers', JSON.stringify(ctx.scene.layers)); };
  }
  try { const l = JSON.parse(localStorage.getItem('twin.layers') || 'null'); if (l) ctx.scene.setLayers(l); } catch { /* defaults */ }
  $('layers').onclick = () => { paintLayers(); $('layerList').hidden = !$('layerList').hidden; $('layers').setAttribute('aria-pressed', String(!$('layerList').hidden)); };
  document.addEventListener('pointerdown', e => { if (!e.target.closest('#layerList,#layers')) { $('layerList').hidden = true; $('layers').setAttribute('aria-pressed', 'false'); } });

  // ------------------------------------------------------------ panels
  $('lens').onclick = $('closePip').onclick = () => {
    const on = $('pip').hidden;
    $('pip').hidden = !on;
    $('lens').setAttribute('aria-pressed', String(on));
    ctx.scene.setPip(on);
  };
  const camOpen = () => !$('camPip').hidden;
  function setCamera(on) {
    $('camPip').hidden = !on;
    $('camBtn').setAttribute('aria-pressed', String(on));
    ctx.panesChanged();
  }
  $('camBtn').onclick = () => { setCamera(!camOpen()); localStorage.setItem(`twin.cam.${ctx.getState().mode}`, camOpen() ? '1' : '0'); };
  $('closeCam').onclick = () => { setCamera(false); localStorage.setItem(`twin.cam.${ctx.getState().mode}`, '0'); };
  // sound panel: beside the twin and the camera, on any tab; remembered across reloads
  const audOpen = () => !$('audPip').hidden;
  function setSound(on) {
    $('audPip').hidden = !on;
    $('micBtn').setAttribute('aria-pressed', String(on));
    localStorage.setItem('twin.aud', on ? '1' : '0');
    ctx.panesChanged();
  }
  $('micBtn').onclick = () => setSound(!audOpen());
  $('closeAud').onclick = () => setSound(false);
  $('sbMic').onclick = () => setSound(!audOpen());
  $('full').onclick = () => {
    const vp = $('viewport');
    if (document.fullscreenElement) document.exitFullscreen();
    else if (vp.requestFullscreen) vp.requestFullscreen().catch(() => {});
  };
  document.addEventListener('fullscreenchange', () => $('full').setAttribute('aria-pressed', String(!!document.fullscreenElement)));

  return {
    showRefusal, paintState, paintFeed, paintLog, paintBench, paintPosition, setCamera, camOpen, setSound, audOpen,
    /** camera panel default per tab: open on Test unless closed there before */
    cameraForMode(mode) {
      const pref = localStorage.getItem(`twin.cam.${mode}`);
      setCamera(pref == null ? mode === 'test' : pref === '1');
    },
  };
}
