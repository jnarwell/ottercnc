// Wires the unified machine app: polling, the shell, the 3D twin, the transport, the three
// tabs, STOP and the keyboard. Every motion request goes to the existing server endpoints;
// every STOP says which control sent it.
import { get, post, normTwin, normPositions, normDemos } from './api.js';
import { getState, set, subscribe, pushSample, sampleAt } from './store.js';
import { createScene } from './scene.js';
import { limitsFromModel } from './motion.js';
import { installTooltips, toast } from './dom.js';
import { $, $$, hydrateIcons, pressed, message, typingOrDialog } from './ui.js';
import { installKeyHelp } from './keys.js';
import { createTransport } from './transport.js';
import { transportLayout } from './transport_layout.js';
import { createPlanRunner } from './planrun.js';
import { createJog } from './jog.js';
import { createSequence } from './sequence.js';
import { createMachineTab } from './machine_tab.js';
import { createTestTab } from './test_tab.js';
import { createCutTab } from './cut_tab.js';
import { createPaneHost } from './panes.js';
import { createShell } from './shell.js';
import { cameraPane } from './pane_camera.js';
import { logPane } from './pane_log.js';
import { soundPane } from './pane_sound.js';

const POLL_MS = 66; // ~15 Hz twin state
const STATUS_MS = 250; // suites, prompts, dial, gauge, camera, job, log (as jog.html)
const FALLBACK_TRAVEL = { X: 865, Y: 456, Z: 95 }; // only until /api/machine/model answers

export async function start({ mock }) {
  hydrateIcons();
  installTooltips();
  const modelReply = await get('/api/machine/model');
  const model = modelReply.ok ? modelReply.data : null;
  const travel = model ? { X: model.axes.X.travel_mm, Y: model.axes.Y.travel_mm, Z: model.axes.Z.travel_mm } : FALLBACK_TRAVEL;
  if (model) $('machineName').textContent = model.name;
  $('machineName').title = `${model ? model.name : 'machine'} · travel ${travel.X} × ${travel.Y} × ${travel.Z} mm · home back-right-top${mock ? ' · MOCK backend' : ''}`;
  set({ model });

  const scene = createScene({ host: $('scene'), overlay: $('overlay'), labels: $('labels'), pip: $('toolCam') }, travel);
  const transport = createTransport();

  // ------------------------------------------------------------ context shared by the tabs
  const ctx = {
    get, post, getState, set, scene, transport,
    model: () => getState().model,
    limits: () => limitsFromModel(getState().model),
    dims: () => scene.dims,
    refuse(what, error) { set({ refusal: { what, error, at: Date.now() } }); },
    async act(path, body = {}, { what, quiet = false, okMsg } = {}) {
      const r = await post(path, body);
      if (!r.ok) ctx.refuse(what || path.replace('/api/', ''), r.error);
      else { if (okMsg) toast(okMsg, 'ok'); kick(); }
      if (!r.ok && !quiet) toast(r.error, 'bad', 4500);
      return r;
    },
    stop: source => stop(source),
    refreshPositions, refreshPins: () => refreshPins(),
    host: () => $('seqHost'),
    panesChanged: () => paneHost.changed(),
  };
  ctx.plans = createPlanRunner(ctx);
  const shell = createShell(ctx);

  // ------------------------------------------------------------ panes kept from the old twin
  const paneHost = createPaneHost({
    isShown: n => (n === 'camera' ? shell.camOpen() : n === 'sound' ? shell.audOpen() : n === 'log' ? !$('logDrawer').hidden : n === 'job' ? getState().mode === 'cut' : getState().mode === 'test'),
    show: (n, on) => { if (on && (n === 'tests' || n === 'results')) setMode('test'); if (n === 'camera') shell.setCamera(on); if (n === 'sound') shell.setSound(on); },
  });
  paneHost.make('camera', 'Camera', { body: $('camBody'), sub: $('camSub') });
  paneHost.make('log', 'Log', { body: $('logBody') });
  const camera = cameraPane(ctx, paneHost.ws);
  paneHost.make('sound', 'Sound', { body: $('audBody'), sub: $('audSub') });
  const log = logPane(ctx, paneHost.ws);
  const sound = soundPane(ctx, paneHost.ws);
  if (localStorage.getItem('twin.aud') === '1') shell.setSound(true);

  // ------------------------------------------------------------ tabs
  const insMachine = document.createElement('div');
  const insTest = document.createElement('div');
  const insCut = document.createElement('div');
  insMachine.id = 'insMachine';
  $('inspector').append(insMachine, insTest, insCut);
  const jog = createJog(ctx);
  const sequence = createSequence(ctx);
  const machineTab = createMachineTab(ctx, jog, sequence);
  const testTab = createTestTab(ctx, insTest, paneHost);
  const cutTab = createCutTab(ctx, insCut, paneHost);

  function setMode(mode) {
    const prev = getState().mode;
    if (prev === mode && insMachine.childElementCount) return;
    jog.stop();
    sequence.leave();
    if (prev === 'test') testTab.leave();
    if (prev === 'cut') cutTab.leave();
    set({ mode });
    localStorage.setItem('twin.mode', mode);
    pressed('[data-mode]', b => b.dataset.mode === mode);
    insMachine.style.display = mode === 'machine' ? 'contents' : 'none';
    insTest.style.display = mode === 'test' ? 'contents' : 'none';
    insCut.style.display = mode === 'cut' ? 'contents' : 'none';
    $('inspector').className = mode === 'machine' ? (getState().motion === 'sequence' ? 'program' : 'manual') : 'manual tabbed';
    transport.clear();
    layoutTransport();
    if (mode === 'machine') { machineTab.render(); if (getState().plan) ctx.plans.show(getState().plan); }
    if (mode === 'test') testTab.enter();
    if (mode === 'cut') cutTab.enter();
    shell.cameraForMode(mode);
    refreshPins();
    paneHost.changed();
    $('inspector').scrollTop = 0;
  }
  for (const b of $$('[data-mode]')) b.onclick = () => setMode(b.dataset.mode);

  // ------------------------------------------------------------ pins
  function refreshPins() {
    const s = getState();
    if (s.mode !== 'machine') { scene.setPins([], null); $('pinAction').hidden = true; return; }
    if (s.motion === 'sequence') { scene.setPins(sequence.pins(), null); return; }
    const items = s.positions.map((q, i) => ({ name: q.name, p: q.mpos, token: `s${i}`, onSelect: it => selectSaved(it, q) }));
    scene.setPins(items, selectedSaved);
  }
  let selectedSaved = null;
  function selectSaved(item, q) {
    selectedSaved = selectedSaved === item.token ? null : item.token;
    const el = $('pinAction');
    el.hidden = !selectedSaved;
    if (selectedSaved) {
      el.innerHTML = `<span>${q.name}  ${q.mpos.map(v => (+v).toFixed(2)).join('  ')}</span><button id="pinGo">Go to (preview)</button>`;
      $('pinGo').onclick = () => { machineTab.goTo(q); selectedSaved = null; el.hidden = true; refreshPins(); };
    }
    refreshPins();
  }
  scene.onEmptyClick(() => { if (selectedSaved) { selectedSaved = null; $('pinAction').hidden = true; refreshPins(); } sequence.deselect(); });
  scene.onSegment(i => {
    const tr = transport.track;
    if (!tr || transport.live) return;
    const seg = tr.profile.segs.find(sg => sg.idx >= i + 1);
    if (seg) transport.seek(seg.t0);
    const plan = getState().plan;
    if (plan && plan.step_of && getState().motion === 'sequence') sequence.focusStep(plan.step_of[i]);
  });

  // ------------------------------------------------------------ STOP
  async function stop(source) {
    $('stop').classList.add('pressed');
    setTimeout(() => $('stop').classList.remove('pressed'), 400);
    jog.stop();
    transport.pause();
    const r = await post('/api/stop', { source });
    if (!r.ok) ctx.refuse('STOP', r.error);
    else toast('STOP sent: feed hold + reset. Re-arm, then home again.', 'bad', 5000);
    kick();
  }
  $('stop').onclick = () => stop('Stop button on twin');
  // a transport button with keyboard focus: Space must not also "click" it on keyup
  document.addEventListener('keyup', e => { if (e.key === ' ' && e.target.closest && e.target.closest('#transport button')) e.preventDefault(); });
  for (const b of $$('#transport button')) b.addEventListener('mousedown', e => e.preventDefault()); // a click leaves no focus
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape') {
      if (typingOrDialog(e.target)) return; // Esc leaves a field or closes a dialog; STOP is the button
      e.preventDefault();
      stop('Esc key on twin');
      return;
    }
    if (typingOrDialog(e.target) || e.metaKey || e.ctrlKey || e.altKey) return;
    // Space plays / pauses the preview, also right after a click on a transport button (those keep
    // no focus); any other focused button keeps Space for itself
    if (e.key === ' ' && !e.repeat && !(e.target.matches('button') && !e.target.closest('#transport'))) { e.preventDefault(); transport.toggle(); }
    if (e.key.toLowerCase() === 'f') { scene.applyPose('iso'); pressed('[data-pose]', b => b.dataset.pose === 'iso'); }
  });

  installKeyHelp(typingOrDialog);
  hydrateIcons($('keyHelp'));

  // ------------------------------------------------------------ views
  for (const b of $$('[data-pose]')) b.onclick = () => scene.applyPose(b.dataset.pose);
  scene.onPose(p => pressed('[data-pose]', b => b.dataset.pose === p));
  $('fit').onclick = () => scene.applyPose('iso');
  $('cancelPick').onclick = () => { sequence.leave(); if (getState().motion === 'sequence') sequence.render(); };
  pressed('[data-pose]', b => b.dataset.pose === 'iso');

  // ------------------------------------------------------------ overlay drawing + ghost + live progress
  let liveIdx = 0, prevLive = null, speed = null;
  function planIndexNear(path, p, from) {
    let best = from, bd = Infinity;
    for (let i = Math.max(1, from); i < path.length; i++) {
      const a = path[i - 1], b = path[i];
      const d = [b[0] - a[0], b[1] - a[1], b[2] - a[2]], L2 = d[0] ** 2 + d[1] ** 2 + d[2] ** 2 || 1;
      const k = Math.max(0, Math.min(1, ((p[0] - a[0]) * d[0] + (p[1] - a[1]) * d[1] + (p[2] - a[2]) * d[2]) / L2));
      const dist = Math.hypot(a[0] + d[0] * k - p[0], a[1] + d[1] * k - p[1], a[2] + d[2] * k - p[2]);
      if (dist < bd - 1e-6) { bd = dist; best = i; }
      if (bd < 0.02 && i > best + 3) break;
    }
    return best;
  }
  function liveStatus(now) {
    const s = getState(), tw = s.twin, m = tw && tw.motion;
    if (!m || m.kind === 'jog' || m.kind == null) { liveIdx = 0; return null; }
    const plan = s.plan;
    let title = m.kind === 'job' ? `${(s.jobStatus && String(s.jobStatus.id || '').split('/').pop()) || 'job'} · ${m.mode || ''}` : m.kind;
    let step = m.of ? `line ${m.at || m.line || 0} of ${m.of}` : '';
    if (plan && plan.running && plan.plan_id === m.plan_id && tw.mpos) {
      liveIdx = planIndexNear(plan.path, sampleAt(now) || tw.mpos, liveIdx);
      title = plan.title;
      if (plan.step_of) { const k = plan.step_of[liveIdx - 1]; if (k != null && plan.blocks) step = `${k + 1} of ${plan.blocks.length}`; }
    }
    const frac = m.of ? Math.min(1, (m.at || m.line || 0) / m.of) : 0;
    return { title, step, frac, elapsed: m.elapsed_s || 0, total: m.est_s || 0, v: speed, state: m.state === 'paused' ? 'Paused (M0)' : tw.state === 'Hold' ? 'Held' : 'Running' };
  }
  scene.setDrawing(() => {
    const s = getState();
    if (s.mode === 'cut') { const d = cutTab.drawing(); return d ? { job: d } : {}; }
    if (s.mode !== 'machine') return {};
    const plan = s.plan;
    if (!plan || plan.path.length < 2) return {};
    const tw = s.twin || {};
    if (plan.running && tw.motion && tw.motion.plan_id === plan.plan_id) return { plan: { pts: plan.path, upTo: liveIdx, at: tw.mpos } };
    const smp = transport.track && transport.track.kind === 'plan' ? transport.sample() : null;
    let focus = null;
    if (plan.step_of && s.motion === 'sequence' && transport.t === 0 && !transport.playing) {
      focus = new Set();
      plan.step_of.forEach((k, i) => { if (k === sequence.edit) focus.add(i); });
    }
    return { plan: { pts: plan.path, upTo: smp ? smp.idx : 0, at: smp && transport.t > 0 ? smp.p : null, focus } };
  });

  // ------------------------------------------------------------ which transport bar (transport_layout.js)
  function layoutTransport() {
    const s = getState();
    const cls = transportLayout({ mode: s.mode, motion: s.motion, track: transport.track, live: transport.live });
    if ($('transport').className !== cls) $('transport').className = cls;
    $('closePreview').hidden = !transport.track || !!transport.live;
  }
  transport.onChange(layoutTransport);
  $('closePreview').onclick = () => { if (getState().plan) ctx.plans.clear(); else transport.clear(); };

  scene.onFrame((now, dt) => {
    const live = liveStatus(now);
    if (!live !== !transport.live) { transport.setLive(live); layoutTransport(); } else transport.setLive(live);
    transport.frame(dt);
    const p = sampleAt(now);
    if (p) { scene.setLive(p); shell.paintPosition(p); }
    const tr = transport.track;
    const showGhost = !live && tr && (tr.kind === 'plan' || tr.kind === 'job') && (transport.t > 0 || transport.playing);
    scene.setGhost(showGhost ? transport.sample().p : null);
    if (getState().mode === 'test') testTab.frame();
    if (tr || live) scene.invalidate();
  });

  // ------------------------------------------------------------ polling
  let kickNow = null;
  function kick() { if (kickNow) kickNow(); }
  async function pollTwin() {
    for (;;) {
      const r = await get('/api/twin/state');
      if (r.ok && r.data) {
        const tw = normTwin(r.data);
        if (tw.mpos) {
          const t = performance.now();
          if (prevLive) {
            const d = Math.hypot(...tw.mpos.map((v, i) => v - prevLive.p[i]));
            const ds = (t - prevLive.t) / 1000;
            if (ds > 0.02) speed = (speed == null ? 0 : speed * 0.5) + ((d / ds) * 60) * 0.5;
          }
          prevLive = { p: tw.mpos, t };
          pushSample(tw.mpos);
        }
        set({ twin: tw, link: 'ok' });
        endPlanIfDone(tw);
      } else set({ link: r.status === 0 ? 'down' : getState().link });
      await new Promise(res => { kickNow = res; setTimeout(res, r.ok ? POLL_MS : 1000); });
    }
  }
  function endPlanIfDone(tw) {
    const plan = getState().plan;
    if (plan && plan.running && !(tw.motion && tw.motion.plan_id === plan.plan_id) && performance.now() - plan.startedAt > 800) {
      const lm = tw.last_motion;
      if (lm && lm.plan_id === plan.plan_id && lm.state !== 'done') message(`${plan.title} ${lm.state}${lm.error ? `: ${lm.error}` : ''}`, 5000);
      ctx.plans.clear();
      liveIdx = 0;
    }
  }
  async function pollStatus() {
    for (;;) {
      const r = await get('/api/status');
      if (r.ok && r.data) set({ bench: r.data, jobStatus: r.data.job || null });
      await new Promise(res => setTimeout(res, r.ok ? STATUS_MS : 1500));
    }
  }
  async function refreshPositions() {
    const r = await get('/api/positions');
    if (r.ok) set({ positions: normPositions(r.data) });
  }
  // ------------------------------------------------------------ fixtures (stock, usable area, clamps)
  const FIXTURES_MS = 3000;
  async function pollFixtures() {
    for (;;) {
      const r = await get('/api/fixtures');
      if (r.ok && r.data) set({ fixtures: r.data });
      await new Promise(res => setTimeout(res, r.ok ? FIXTURES_MS : 6000));
    }
  }
  function applyFixtures() {
    const s = getState(), fx = s.fixtures;
    if (!fx) return;
    if (s.mode !== 'cut') { // the Cut tab draws its own job's stock
      const st = fx.stock;
      scene.setStock(st ? { x: st.size[0], y: st.size[1], z: st.size[2] } : null, st ? fx.work_zero : null);
    }
    const cl = fx.clamps || {};
    const warned = new Set([...(fx.warnings || []), ...((s.plan && s.plan.clamp_warnings) || [])].map(w => w.clamp));
    scene.setFixtures({ area: fx.area, outline: fx.job_outline, clamps: cl.clamps || [], plateZ: cl.plate_z,
      warned, stale: !!(cl.calibration && cl.calibration.stale) });
  }

  async function refreshDemos() {
    const r = await get('/api/demos');
    if (r.ok) set({ demos: normDemos(r.data) });
  }

  // ------------------------------------------------------------ reacting to state
  subscribe((s, ch) => {
    if (ch.includes('refusal')) shell.showRefusal(s.refusal);
    if (ch.includes('twin') || ch.includes('link')) { shell.paintState(s); shell.paintFeed(s, speed); scene.setBox(s.twin && s.twin.box); }
    if (ch.includes('bench')) { shell.paintLog(s); shell.paintBench(s); }
    if (ch.includes('positions')) refreshPins();
    if (ch.includes('fixtures') || ch.includes('plan') || ch.includes('mode')) applyFixtures();
    if (ch.includes('motion')) refreshPins();
    if (ch.includes('mode') || ch.includes('motion')) {
      layoutTransport();
      $('inspector').className = s.mode !== 'machine' ? 'manual tabbed' : s.motion === 'sequence' ? 'program' : 'manual';
    }
    if (ch.includes('plan') && s.mode === 'machine' && s.motion === 'sequence') sequence.render();
    machineTab.update(ch);
    testTab.update(s, ch);
    cutTab.update(s, ch);
    camera.update(s, ch);
    log.update(s, ch);
    sound.update(s, ch);
  });

  // a server plan that runs shows its live progress; the jog bar shows only in jog modes
  set({ motion: localStorage.getItem('twin.motion') || 'continuous' });
  setMode(['machine', 'test', 'cut'].includes(localStorage.getItem('twin.mode')) ? localStorage.getItem('twin.mode') : 'machine');
  scene.applyPose('iso', true);
  pollTwin().catch(e => console.error('twin poll stopped', e));
  pollStatus().catch(e => console.error('status poll stopped', e));
  pollFixtures().catch(e => console.error('fixtures poll stopped', e));
  refreshPositions();
  refreshDemos();
  window.__twin = { getState, scene, transport, ctx };
}
