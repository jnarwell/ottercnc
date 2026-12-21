// Job pane: the bench page's job section. Pick a job from /api/jobs (a list, not a dropdown),
// preview, DFM, work zero, machine-box check, air cut, real cut and run controls. The real-cut
// gate is the old page's, unchanged: connected, free, homed, DFM OK, real check OK and the
// "router is ON at speed and the plate is clamped" box ticked, then a confirmation dialog;
// the server checks `confirm` again.
import { h, icon, iconButton, numField, confirmDialog, toast, loadImg } from './dom.js';
import { fmtS } from './pane_tests.js';

const f3 = v => (v == null ? '—' : (+v).toFixed(3));
const box3 = (lo, hi) => ['X', 'Y', 'Z'].map((a, i) => `${a} ${(+lo[i]).toFixed(1)}..${(+hi[i]).toFixed(1)}`).join(', ');

export function jobPane(ctx, ws) {
  const body = ws.body('job');
  let jobs = [], listErr = null, showList = true, previewId = null;

  const refresh = iconButton({ icon: 'refresh', tip: 'Reload the job list (jobs/<date>/<name>/job.nc)', kind: 'ghost', size: 'sm', onClick: () => loadJobs() });
  const listToggle = iconButton({ icon: 'list', tip: 'Show / hide the job list', kind: 'ghost', size: 'sm', onClick: () => { showList = !showList; renderList(); } });
  ws.tools('job').append(listToggle, refresh);

  const listEl = h('div', { class: 'jlist' });
  const prev = h('img', { class: 'jprev', alt: 'job preview' });
  const dfm = h('pre', { class: 'jdfm' });
  const dfmBox = h('details', { class: 'jdfm-box' }, h('summary', {}, 'DFM report'), dfm);
  const head = h('div', { class: 'jhead' });
  const zeroEl = h('div', { class: 'mono jz' });
  const btnZxy = h('button', { class: 'btn sm', type: 'button', 'data-tip': 'Work zero X and Y = where the machine is now (held by the app, not written to Grbl)' }, icon('zero', 16), 'Zero XY here');
  const btnZz = h('button', { class: 'btn sm', type: 'button', 'data-tip': 'Work zero Z = where the tool is now (touch the plate top first)' }, icon('zero', 16), 'Zero Z here');
  btnZxy.addEventListener('click', () => ctx.act('/api/job/zero', { axes: 'XY' }, { what: 'job zero XY', okMsg: 'Work zero XY set' }));
  btnZz.addEventListener('click', () => ctx.act('/api/job/zero', { axes: 'Z' }, { what: 'job zero Z', okMsg: 'Work zero Z set' }));
  // as jog.html's "Restore last zero": the last zero set, back after a STOP/Abort reset and a re-home
  const btnZr = h('button', { class: 'btn sm', type: 'button', 'data-tip': 'Put back the last work zero set (after a STOP/Abort reset and a re-home). Z only holds if the same tool is still in.' }, icon('rearm', 16), 'Restore last zero');
  btnZr.addEventListener('click', () => ctx.act('/api/workzero/restore', { axes: 'xyz' }, { what: 'restore work zero', okMsg: 'Last work zero restored' }));
  const checkEl = h('div', { class: 'jcheck' });

  const airF = numField({ tag: 'gap', value: 10, step: 1, unit: 'mm', digits: 0, min: 2, max: 50, tip: 'Air cut: the smallest gap between the path\'s lowest point and the plate top', width: '120px', onChange: v => { clearTimeout(airT); if (v != null) airT = setTimeout(() => ctx.act('/api/job/air', { mm: v }, { what: 'air offset', quiet: true }), 350); } });
  let airT = 0;
  const btnAir = h('button', { class: 'btn sm outline', type: 'button', 'data-tip': 'The same path lifted so its lowest point clears the plate by the gap. Router ON records the governor baseline; OFF just checks the path' }, icon('air', 16), 'Air cut');
  btnAir.addEventListener('click', airCut);
  const confirmBox = h('input', { type: 'checkbox', id: 'jconfirm' });
  const confirmLbl = h('label', { class: 'jconfirm', for: 'jconfirm' }, confirmBox, h('span', {}, 'router is ON at speed and the plate is clamped'));
  confirmBox.addEventListener('change', () => render(ctx.getState(), true));
  const btnReal = h('button', { class: 'btn sm danger', type: 'button' }, icon('cut', 16), 'Run real cut');
  // lost-motion compensation (calibration/comp.json), as jog.html: sent with air and real runs
  const compBox = h('input', { type: 'checkbox', id: 'jcomp' });
  const compVal = h('span', { class: 'muted mono jcompv' });
  const compLbl = h('label', { class: 'jconfirm jcomp', for: 'jcomp', 'data-tip': 'Sender-side lost-motion compensation (calibration/comp.json): a take-up move at each X/Y reversal. MPos then reads the motor, up to the lost motion away from the tool.' },
    compBox, h('span', {}, 'lost-motion compensation '), compVal);
  compBox.addEventListener('change', () => render(ctx.getState(), true));
  btnReal.addEventListener('click', realCut);
  // acoustic feed governor, as jog.html: opt-in for this run only (unticked again once a run is sent)
  const govBox = h('input', { type: 'checkbox', id: 'jgov' });
  const govLbl = h('label', { class: 'jconfirm', for: 'jgov', 'data-tip': 'Opt-in, this run only. Lowers the feed override in 10% steps (never below 50%, never above your setting) while the chatter metric is over the threshold, and steps back toward your setting after 3 s of quiet. Never stops or moves the machine; no audio = it does nothing. Threshold blank = learned from this job\'s air cut run with the router ON.' },
    govBox, h('span', {}, 'acoustic feed governor'));
  const govDb = numField({ tag: 'over', value: null, step: 1, unit: 'dB', digits: 1, placeholder: 'from air cut', width: '150px', tip: 'Chatter threshold for this run. Blank = learned from this job\'s air cut with the router ON.' });
  const govVal = h('span', { class: 'muted small jgovv' });
  const govState = h('div', { class: 'small jgovs' });
  govBox.addEventListener('change', () => render(ctx.getState(), true));

  const btnHold = iconButton({ icon: 'pause', tip: 'Hold', size: 'sm', onClick: () => ctx.act('/api/job/hold', {}, { what: 'job hold' }) });
  const btnResume = iconButton({ icon: 'play', tip: 'Resume', size: 'sm', onClick: () => ctx.act('/api/job/resume', {}, { what: 'job resume' }) });
  const feedBtn = (op, label, tip) => { const b = h('button', { class: 'chip', type: 'button', 'data-tip': tip }, label); b.addEventListener('click', () => ctx.act('/api/job/feed', { op }, { what: 'job feed' })); return b; };
  const feeds = [feedBtn('-10', '−10%', 'Feed −10%'), feedBtn('100', '100%', 'Feed back to 100%'), feedBtn('+10', '+10%', "Up to Grbl's 200%; refused if any axis of this job would pass its speed limit")];
  const btnAbort = h('button', { class: 'btn sm danger', type: 'button', 'data-tip': '= STOP: feed hold + reset; home again before cutting' }, icon('stop', 16), 'Abort');
  btnAbort.addEventListener('click', () => ctx.act('/api/job/abort', {}, { what: 'job abort' }));
  const pauseCard = h('div', { class: 'jpause', hidden: true });
  const progBar = h('div', { class: 'prog' }, h('i', { style: { width: '0%' } }));
  const progTxt = h('div', { class: 'mono jprog' });

  const runBlock = h('div', { class: 'jblock jrun' }, h('div', { class: 'lab' }, 'RUNNING'), progBar, progTxt, govState, pauseCard,
    h('div', { class: 'row tight' }, btnHold, btnResume, ...feeds, h('span', { class: 'grow' }), btnAbort));
  const detail = h('div', { class: 'jdetail' },
    head, prev, dfmBox,
    h('div', { class: 'jblock' }, h('div', { class: 'lab' }, 'WORK ZERO'), zeroEl, h('div', { class: 'row tight' }, btnZxy, btnZz, btnZr)),
    h('div', { class: 'jblock' }, h('div', { class: 'lab' }, 'CHECK'), checkEl),
    h('div', { class: 'jblock' }, h('div', { class: 'lab' }, 'COMPENSATION'), compLbl),
    h('div', { class: 'jblock' }, h('div', { class: 'lab' }, 'AIR CUT · router on or off'), h('div', { class: 'row tight' }, airF, btnAir)),
    h('div', { class: 'jblock' }, h('div', { class: 'lab' }, 'GOVERNOR · this run only'), h('div', { class: 'row tight' }, govLbl, govDb), govVal),
    h('div', { class: 'jblock realcut' }, h('div', { class: 'lab' }, 'REAL CUT'), confirmLbl, h('div', { class: 'row tight' }, btnReal, h('span', { class: 'muted jwhy' }))),
    runBlock);
  const empty = h('div', { class: 'empty' }, 'No job loaded. Pick one above.');
  body.append(listEl, detail, empty);

  // --------------------------------------------------------------- list
  async function loadJobs() {
    const r = await ctx.get('/api/jobs');
    jobs = r.ok && Array.isArray(r.data) ? r.data : [];
    listErr = r.ok ? null : r.error;
    renderList();
  }
  function renderList() {
    listToggle.classList.toggle('on', showList);
    listEl.hidden = !showList || !!(ctx.getState().jobStatus || {}).running; // out of the way while cutting
    const js = ctx.getState().jobStatus || {};
    const running = !!js.running;
    if (listErr) { listEl.replaceChildren(h('div', { class: 'empty' }, `Job list not available: ${listErr}`)); return; }
    if (!jobs.length) { listEl.replaceChildren(h('div', { class: 'empty' }, 'No jobs in jobs/<date>/<name>/job.nc')); return; }
    listEl.replaceChildren(...jobs.map(j => {
      const on = js.loaded && js.id === j.id;
      const b = h('button', { class: `jrow${on ? ' on' : ''}`, type: 'button', disabled: running && !on, 'data-tip': j.dfm || '' },
        icon('job', 14), h('span', { class: 'jn' }, j.name || j.id), h('span', { class: 'mono muted' }, j.date || ''),
        h('span', { class: `dfm ${j.dfm_ok ? 'ok' : 'bad'}` }, j.dfm_ok ? 'DFM OK' : 'DFM NOT OK'));
      b.addEventListener('click', () => { if (!on) ctx.act('/api/job/load', { id: j.id }, { what: 'load job', okMsg: `Loaded ${j.name || j.id}` }); });
      return b;
    }));
  }

  // --------------------------------------------------------------- actions
  async function airCut() {
    const mm = airF.get() ?? 10;
    const r0 = await ctx.act('/api/job/air', { mm }, { what: 'air offset' });
    if (!r0.ok) return;
    const ok = await confirmDialog({
      title: 'Air cut?',
      body: [h('div', {}, `The job with every Z raised ${mm} mm. Router OFF, or ON at the cut's dial to record the acoustic baseline for the governor.`), h('ul', {}, h('li', {}, 'Hand at STOP (Esc)'), h('li', {}, 'Watch the path against the plate'))],
      ok: 'Air cut', okIcon: 'air',
    });
    if (ok) ctx.act('/api/job/run', { mode: 'air', comp: compBox.checked }, { what: 'air cut', okMsg: 'Air cut running' });
  }
  async function realCut() {
    if (!confirmBox.checked) { toast('Tick the box first: router on at speed, plate clamped', 'bad'); return; }
    const gov = govBox.checked && !govBox.disabled, govThr = gov ? govDb.get() : null;
    const ok = await confirmDialog({
      title: 'REAL CUT',
      body: [h('div', {}, `This cuts the plate, ${compBox.checked ? 'WITH' : 'without'} lost-motion compensation${gov ? `, acoustic governor ON (threshold ${govThr == null ? 'from the air cut' : `${govThr} dB`})` : ', governor off'}.`), h('ul', {}, h('li', {}, 'Router ON at speed'), h('li', {}, 'Plate clamped'), h('li', {}, 'Glasses on'), h('li', {}, 'Hand at STOP (Esc)'))],
      ok: 'Cut', okIcon: 'cut', danger: true,
    });
    if (!ok) return;
    const r = await ctx.act('/api/job/run', { mode: 'real', confirm: confirmBox.checked, comp: compBox.checked, gov, gov_db: govThr }, { what: 'real cut', okMsg: `Real cut running${gov ? ' · governor ON' : ''}` });
    if (r.ok) { govBox.checked = false; render(ctx.getState(), true); } // off unless ticked, every run
  }

  // --------------------------------------------------------------- render
  let lastSig = '';
  function render(s, force = false) {
    const j = s.jobStatus || {};
    const b = s.bench || {};
    const free = !!b.connected && !b.busy && !b.tripped;
    const au = b.audio || {};
    const sig = JSON.stringify([j, free, b.homed, confirmBox.checked, compBox.checked, govBox.checked, au.available, (b.suite || {}).running]);
    if (!force && sig === lastSig) return;
    lastSig = sig;
    detail.hidden = !j.loaded;
    empty.hidden = !!j.loaded || jobs.length === 0;
    renderList();
    if (!j.loaded) { previewId = null; ws.sub('job').textContent = ''; return; }
    if (previewId !== j.id) {
      previewId = j.id;
      loadImg(prev, `/api/job/preview.png?id=${encodeURIComponent(j.id)}`);
      dfm.textContent = j.dfm_text || '';
      confirmBox.checked = false; // a new job needs a fresh tick
      compBox.checked = !!(j.comp && j.comp.job_default); // as jog.html: the job says how it is meant to run
      govBox.checked = false; // the governor is opt-in per run
    }
    const cp = j.comp || {};
    compBox.disabled = !cp.available || !!j.running;
    if (!cp.available) compBox.checked = false;
    compVal.textContent = cp.available
      ? `(X ${f3((cp.mm || {}).X || 0)} · Y ${f3((cp.mm || {}).Y || 0)} mm${cp.job_default ? '; this job is meant to run with it' : '; this job runs without it'})`
      : `(unavailable: ${cp.error || '?'})`;
    head.replaceChildren(icon('job', 16), h('b', {}, String(j.id).split('/').pop()), h('span', { class: 'mono muted' }, String(j.id).split('/')[0]), h('span', { class: 'grow' }),
      h('span', { class: `dfm ${j.dfm_ok ? 'ok' : 'bad'}` }, j.dfm_ok ? 'DFM OK' : 'DFM NOT OK'),
      iconButton({ icon: 'close', tip: 'Unload this job', kind: 'ghost', size: 'sm', onClick: () => ctx.act('/api/job/unload', {}, { what: 'unload job' }) }));
    const z = j.work_zero || {};
    zeroEl.textContent = `X ${f3(z.X)}  Y ${f3(z.Y)}  Z ${f3(z.Z)}` + (z.X == null || z.Z == null ? '  · set XY and Z here' : '');
    zeroEl.classList.toggle('warn', z.X == null || z.Z == null);
    const c = j.check, a = c && c.air;
    const r = c && (compBox.checked ? c.real_comp : c.real); // the check for the run that would go
    const ln = (ok, txt) => h('div', { class: `ck ${ok ? 'ok' : 'bad'}` }, icon(ok ? 'check' : 'warning', 14), h('span', {}, txt));
    checkEl.replaceChildren(...(!c ? [h('div', { class: 'muted' }, 'Set work zero XY and Z to see the machine box.')] : [
      h('div', { class: 'muted mono' }, `${j.segments} segments${j.pauses ? `, ${j.pauses} M0/M1 pause(s)` : ''}`),
      r && r.lo ? h('div', { class: 'mono small' }, `real box ${box3(r.lo, r.hi)} · ~${fmtS(r.est_s)} · ${r.lines} lines${r.clamped ? ` · ${r.clamped} feeds lowered to the cap` : ''}`) : null,
      ln(r && r.ok, `real${compBox.checked ? ' + comp' : ''}: ${r && r.ok ? 'OK' : (r && r.error) || '?'}`),
      ln(a && a.ok, `air (lowest point ${j.air_mm} mm over the plate): ${a && a.ok ? 'OK' : (a && a.error) || '?'}`),
      ln(!!j.dfm_ok, `DFM ${j.dfm_ok ? 'OK' : 'NOT OK'}`),
      ln(!!j.air_done, `air cut done for this zero: ${j.air_done ? 'yes' : 'no'}`),
    ].filter(Boolean)));
    if (j.air_mm != null && document.activeElement !== airF.input) airF.set(j.air_mm);
    const run = !!j.running, pr = j.progress;
    // while a job runs, its controls (and an M0 pause) come first
    if (run && runBlock.previousElementSibling !== head) { head.after(runBlock); body.scrollTop = 0; }
    else if (!run && detail.lastElementChild !== runBlock) detail.append(runBlock);
    runBlock.classList.toggle('on', run);
    btnZxy.disabled = btnZz.disabled = !free || run;
    btnZr.disabled = !free || run || !b.homed || !!(b.suite || {}).running; // as jog.html: homed, nothing running
    btnZr.dataset.tip = !b.homed ? 'Restore last zero needs the machine homed' : 'Put back the last work zero set (after a STOP/Abort reset and a re-home). Z only holds if the same tool is still in.';
    // governor: as jog.html, needs audio; never changed while a job runs
    const gv = j.governor || au.governor || {};
    govBox.disabled = !au.available || run;
    if (!au.available) govBox.checked = false;
    govDb.input.disabled = govBox.disabled || !govBox.checked;
    const base = (gv.baselines || {})[j.id];
    govVal.textContent = !au.available ? '(no audio in this app)' : base ? `air-cut baseline: ${(+base.threshold).toFixed(1)} dB` : 'no air-cut baseline for this job yet (air cut with the router ON records one)';
    govState.hidden = !run;
    govState.className = `small jgovs${gv.active ? ' on' : ''}`;
    govState.textContent = `governor ${gv.active ? 'ON' : 'off'}${gv.why && gv.why !== 'off' ? `: ${gv.why}` : ''}`;
    btnAir.disabled = !free || run || !(a && a.ok);
    const why = !b.connected ? 'not connected' : b.tripped ? 'stopped: re-arm and home' : b.busy ? `busy: ${b.busy}` : run ? 'running'
      : !b.homed ? 'needs homing' : !j.dfm_ok ? 'DFM not OK' : !(r && r.ok) ? `real check: ${(r && r.error) || 'set work zero'}` : !confirmBox.checked ? 'tick the box' : '';
    btnReal.disabled = !!why;
    btnReal.dataset.tip = why ? `Real cut needs: ${why}` : 'Real cut: asks once more';
    detail.querySelector('.jwhy').textContent = why ? `needs: ${why}` : 'ready';
    confirmBox.disabled = run;
    btnHold.disabled = !run || j.held; btnResume.disabled = !run || !j.held;
    feeds.forEach(f => { f.disabled = !run || (f.textContent === '+10%' && j.feed_ovr + 10 > (j.feed_max ?? 100)); f.classList.toggle('on', run && f.textContent === '100%' && j.feed_ovr === 100); });
    btnAbort.disabled = !run;
    const paused = pr && pr.state === 'paused';
    pauseCard.hidden = !paused;
    if (paused) {
      const cont = h('button', { class: 'btn sm primary', type: 'button' }, icon('play', 16), 'Continue');
      cont.addEventListener('click', () => ctx.act('/api/job/continue', {}, { what: 'job continue' }));
      pauseCard.replaceChildren(icon('hand', 16), h('span', { class: 'grow' }, pr.pause || 'paused (M0/M1)'), cont);
    }
    const k = pr && pr.N ? pr.n / pr.N : 0;
    progBar.firstChild.style.width = `${Math.round(k * 100)}%`;
    const m = j.mpos || [];
    progTxt.textContent = !pr ? 'not running' :
      `${String(pr.mode).toUpperCase()}${pr.comp && Object.keys(pr.comp).length ? ' +COMP' : ''} ${pr.state}${j.held ? ' (HELD)' : ''} · line ${pr.n} of ${pr.N} · ${fmtS(pr.elapsed_s)} elapsed · ETA ${fmtS(pr.eta_s)} · feed ${j.feed_ovr}%` +
      (j.feed_operator != null && j.feed_operator !== j.feed_ovr ? ` (yours ${j.feed_operator}%)` : '') + (pr.gov ? ' · GOVERNOR' : '') +
      `\nMPos ${f3(m[0])} ${f3(m[1])} ${f3(m[2])}` + (pr.error ? `\nlast error: ${pr.error}` : '');
    ws.sub('job').textContent = run ? `${String(pr && pr.mode).toUpperCase()} ${Math.round(k * 100)}%` : String(j.id).split('/').pop();
  }
  function update(s, ch) {
    if (ch.includes('jobStatus') || ch.includes('bench')) render(s);
  }
  loadJobs();
  render(ctx.getState(), true);
  return { update };
}
