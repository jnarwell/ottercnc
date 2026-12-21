// Mock bench for the twin page (?mock=1): the camera (a drawn dial + force gauge with the
// server's overlay), click-to-lock, setups, suites that walk through moves / reads / holds /
// operator prompts (Continue and typed values), per-test results with SVG plots served from
// /api/file, the job list, preview, work zero, air/real cut with an M0 pause, and /api/status.
// Shapes follow tools/gserve.py and tools/jobrun.py. Nothing here leaves the page.

const STREAM_W = 960, STREAM_H = 540; // /api/live.jpg is the full frame at half size
const DIAL = { x: 330, y: 280, r: 170 }; // stream px
const LCD = { x: 700, y: 236, w: 176, h: 64 }; // stream px
const UM_PER_DIV = 12.7;
const SETUPS = {
  'Y-': 'indicator in front of the pin: pin moves -Y into the tip',
  'X+': 'indicator to the RIGHT of the pin: pin moves +X into the tip',
  'X-': 'indicator to the LEFT of the pin: pin moves -X into the tip',
};
const WZ0 = [-640, -175, -86]; // work zero the sample job was drawn for

const sleep = ms => new Promise(r => setTimeout(r, ms));

export function installBench(M) {
  const { S, routes, note, need, free, startRun, now, r3, Refuse } = M;
  const B = {
    cam: { running: true, error: null, reconnects: 0, frame: 0, t0: now() },
    dial: { locked: false, zero: null, push: 0, target: 0 },
    gauge: { locked: false, force: 0, target: 0 },
    prompt: null, answer: null,
    suite: { suite: null, test: null, step: 0, steps: 0, msg: 'idle', hold: null, results: [], running: false },
    abort: false,
    files: new Map(), // run-relative path -> {type, body}
  };

  // ---------------------------------------------------------------- instruments
  setInterval(() => {
    B.dial.push += (B.dial.target - B.dial.push) * 0.18;
    B.gauge.force += (B.gauge.target - B.gauge.force) * 0.2;
  }, 50);
  const rawDiv = () => { const t = now(); return B.dial.push + 0.04 * Math.sin(t * 2.1) + 0.03 * Math.sin(t * 7.7); };
  function dialState() {
    if (!B.dial.locked) return { locked: false, div: null, um: null, conf: null, shift_px: 0, tilt_ratio: null };
    const d = rawDiv();
    if (B.dial.zero == null) B.dial.zero = d;
    const rel = d - B.dial.zero;
    return { locked: true, div: Math.round(rel * 100) / 100, um: Math.round(rel * UM_PER_DIV * 10) / 10, conf: 0.93, shift_px: 0.4, tilt_ratio: 0.962 };
  }
  function gaugeState() {
    if (!B.gauge.locked) return { locked: false, newton: null, text: null, margin: null, test: null };
    const n = Math.round((B.gauge.force + 0.03 * Math.sin(now() * 3.1)) * 10) / 10;
    return { locked: true, newton: n, text: n.toFixed(1), margin: 22.5, test: null };
  }

  // ---------------------------------------------------------------- camera frame
  const cv = new OffscreenCanvas(STREAM_W, STREAM_H);
  const g = cv.getContext('2d');
  function drawFrame() {
    const t = now();
    const bg = g.createLinearGradient(0, 0, 0, STREAM_H);
    bg.addColorStop(0, '#4a4b4d'); bg.addColorStop(1, '#2b2c2e');
    g.fillStyle = bg; g.fillRect(0, 0, STREAM_W, STREAM_H);
    g.fillStyle = 'rgba(255,255,255,0.04)';
    for (let x = -40; x < STREAM_W; x += 46) g.fillRect(x + ((t * 3) % 1), 0, 2, STREAM_H); // table grain
    // indicator body + stem
    g.fillStyle = '#9a9ca0'; g.fillRect(DIAL.x - 14, DIAL.y + DIAL.r, 28, 90);
    g.beginPath(); g.arc(DIAL.x, DIAL.y, DIAL.r + 16, 0, Math.PI * 2); g.fillStyle = '#b8babd'; g.fill();
    g.beginPath(); g.arc(DIAL.x, DIAL.y, DIAL.r, 0, Math.PI * 2); g.fillStyle = '#f4f3ee'; g.fill();
    g.strokeStyle = '#222'; g.lineWidth = 1.2;
    for (let k = 0; k < 100; k++) {
      const a = (k / 100) * Math.PI * 2, L = k % 10 === 0 ? 22 : k % 5 === 0 ? 15 : 9;
      g.beginPath();
      g.moveTo(DIAL.x + Math.sin(a) * (DIAL.r - 4), DIAL.y - Math.cos(a) * (DIAL.r - 4));
      g.lineTo(DIAL.x + Math.sin(a) * (DIAL.r - 4 - L), DIAL.y - Math.cos(a) * (DIAL.r - 4 - L));
      g.stroke();
    }
    g.fillStyle = '#222'; g.font = '600 15px Helvetica, Arial'; g.textAlign = 'center'; g.textBaseline = 'middle';
    for (let k = 0; k < 100; k += 10) { const a = (k / 100) * Math.PI * 2; g.fillText(String(k), DIAL.x + Math.sin(a) * (DIAL.r - 42), DIAL.y - Math.cos(a) * (DIAL.r - 42)); }
    const div = 7.3 + rawDiv();
    const na = (div / 100) * Math.PI * 2;
    g.strokeStyle = '#111'; g.lineWidth = 3; g.lineCap = 'round';
    g.beginPath(); g.moveTo(DIAL.x - Math.sin(na) * 26, DIAL.y + Math.cos(na) * 26); g.lineTo(DIAL.x + Math.sin(na) * (DIAL.r - 14), DIAL.y - Math.cos(na) * (DIAL.r - 14)); g.stroke();
    g.beginPath(); g.arc(DIAL.x, DIAL.y, 9, 0, Math.PI * 2); g.fillStyle = '#333'; g.fill();
    // force gauge
    g.fillStyle = '#d9d4c7'; roundRect(LCD.x - 30, LCD.y - 70, LCD.w + 60, 230, 18); g.fill();
    g.fillStyle = '#9fb08a'; g.fillRect(LCD.x, LCD.y, LCD.w, LCD.h);
    g.fillStyle = '#1c2416'; g.font = '700 44px "Courier New", monospace'; g.textAlign = 'right';
    g.fillText(Math.max(0, B.gauge.force).toFixed(1), LCD.x + LCD.w - 34, LCD.y + LCD.h / 2 + 2);
    g.font = '700 18px Helvetica, Arial'; g.fillText('N', LCD.x + LCD.w - 10, LCD.y + LCD.h / 2 + 6);
    g.fillStyle = '#555'; g.font = '600 12px Helvetica, Arial'; g.textAlign = 'center';
    g.fillText('FORCE GAUGE  FG-50', LCD.x + LCD.w / 2, LCD.y - 40);
    g.fillStyle = '#c33'; g.beginPath(); g.arc(LCD.x + 40, LCD.y + 120, 12, 0, Math.PI * 2); g.fill();
    g.fillStyle = '#555'; g.beginPath(); g.arc(LCD.x + LCD.w - 40, LCD.y + 120, 12, 0, Math.PI * 2); g.fill();
    // the server's overlay (DialMeter.overlay + the green readout line)
    if (B.dial.locked) {
      g.strokeStyle = '#00ff00'; g.lineWidth = 2;
      g.beginPath(); g.ellipse(DIAL.x, DIAL.y, DIAL.r, DIAL.r * 0.962, 0, 0, Math.PI * 2); g.stroke();
      g.beginPath(); g.moveTo(DIAL.x, DIAL.y); g.lineTo(DIAL.x + Math.sin(na) * (DIAL.r - 14), DIAL.y - Math.cos(na) * (DIAL.r - 14)); g.strokeStyle = '#ff3b3b'; g.stroke();
      const d = dialState();
      g.fillStyle = '#00ff00'; g.font = '700 22px Helvetica, Arial'; g.textAlign = 'left'; g.textBaseline = 'alphabetic';
      g.fillText(`${d.div >= 0 ? '+' : ''}${d.div.toFixed(2)} div  ${d.um >= 0 ? '+' : ''}${d.um.toFixed(1)} um`, 12, 32);
    }
    if (B.gauge.locked) { g.strokeStyle = '#00ff00'; g.lineWidth = 2; g.strokeRect(LCD.x - 4, LCD.y - 4, LCD.w + 8, LCD.h + 8); }
    g.fillStyle = 'rgba(255,255,255,.55)'; g.font = '11px Menlo, monospace'; g.textAlign = 'right'; g.textBaseline = 'alphabetic';
    g.fillText(`MOCK CAMERA  frame ${B.cam.frame++}  ${new Date().toTimeString().slice(0, 8)}`, STREAM_W - 10, STREAM_H - 10);
  }
  function roundRect(x, y, w, hh, r) { g.beginPath(); g.roundRect(x, y, w, hh, r); }

  // ---------------------------------------------------------------- suites
  const row = (key, title, est_s, prompts, setup, purpose, lim = [0.15, 1.5, 0]) => ({ key, title, purpose, setup, est_s, moves: 6, reads: 6, prompts, max_depth_mm: lim[0], max_away_mm: lim[1], max_lateral_mm: lim[2] });
  const TIP = 'Indicator tip in front of the pin; dial in the camera view';
  function catalog(setup) {
    const ax = setup;
    return {
      calibrate: [
        row(`C0-free-noise-${ax}`, 'Camera + reader noise, tip free', 31, 0, 'Indicator tip free (not touching); dial in the camera view', 'How much the reading jitters with nothing moving.', [0, 0, 0]),
        row('C1-dial-scale', 'Dial graduations from the picture', 5, 0, 'Dial face square to the camera', 'Fits the printed ticks: divisions per turn, eccentricity.', [0, 0, 0]),
        row(`C3-step-response-${ax}`, 'Settle time after a step', 34, 0, TIP, 'Steps of 20 um in and out, watches how long the reading takes to settle.'),
      ],
      gain: [row('G1-gain-shim', 'What one division is really worth (shim)', 46, 3, `Indicator tip on the pin (${ax} into it), shim + micrometer at hand`, 'Shim of known thickness between tip and pin: thickness / reading change = um per division.', [0.6, 1.01, 0])],
      extras: [row('C4-reader-vs-eye', 'Reader against your eye', 28, 2, TIP, 'At two positions you read the dial and type it in.')],
      machine: [
        row(`M1-repeat-${ax}`, 'Repeatability: same move, 10 times', 29, 0, TIP, 'Back off 1 mm and come back 10 times.'),
        row(`M2-reversal-${ax}`, 'Lost motion on reversal', 43, 0, TIP, 'Approach from both sides; the gap is the backlash.'),
      ],
      gauge: [row('G2-gauge-machine', 'Machine pushes the force gauge', 40, 0, 'Needs: force gauge clamped in front of the pin, its display in the camera view; dial NOT needed', 'Stiffness of the whole drive from force vs commanded travel.', [2, 3.5, 0.5])],
    };
  }
  const SCRIPTS = {
    C0: () => [read('tip free', 5)],
    C1: () => [step('fit ticks', 1200)],
    C3: () => [touch(), ...[0.02, 0.04, 0.02, 0].flatMap(d => [move(d), hold('settle', 1.5), read(`depth ${d}`)])],
    G1: () => [ask('Measure the shim with the micrometer and type its thickness in mm (0.05-0.50 mm, e.g. a 0.004 in feeler blade = 0.10). Thin, flat and stiff: feeler blade or shim stock, not paper.', 'shim_mm', 'mm', 0.05, 0.5),
      touch(), read('bare 0'), move(-1, 'away'),
      ask("Slide the shim between the indicator tip and the pin, flat on the pin's face. Hold it loosely by its end (don't push). Hand out of the camera view, then Continue."),
      move(0.1, 'back', { shim: true }), read('shim 0'), move(-1, 'away'),
      ask('Take the shim out. Hand out of the camera view, then Continue.'),
      move(0, 'back'), read('bare 1')],
    C4: () => [touch(), read('depth 0.00'), ask('Read the dial by eye and type the number of divisions you see (clockwise from 0 positive, e.g. 7.5).', 'eye_div', 'div'),
      move(0.05), read('depth 0.05'), ask('Read the dial by eye and type the number of divisions you see (clockwise from 0 positive, e.g. 7.5).', 'eye_div', 'div')],
    M1: () => [touch(), ...Array.from({ length: 4 }, (_, k) => [move(-1, 'away'), move(0, 'back'), read(`rep ${k}`)]).flat()],
    M2: () => [touch(), move(0.05), read('+side'), move(-0.05), read('-side'), move(0.05), read('+side 2')],
    G2: () => [step('axis search', 1500), ...[10, 25, 40, 0].flatMap(n => [force(n), hold(`load ${n} N`, 1.2)])],
  };
  function read(label, n = 3) { return { kind: 'read', label, ms: 300 * n }; }
  function step(label, ms) { return { kind: 'step', label, ms }; }
  function touch() { return { kind: 'touch' }; }
  function move(depthMm, label, extra = {}) { return { kind: 'move', depth: depthMm, label: label || `to ${depthMm} mm`, ...extra }; }
  function hold(label, s) { return { kind: 'hold', label, s }; }
  function ask(text, field = null, unit = '', lo = null, hi = null) { return { kind: 'prompt', text, field, unit, lo, hi }; }
  function force(n) { return { kind: 'force', n }; }

  class Aborted extends Error {}
  const check = () => { if (B.abort) throw new Aborted('stopped by operator'); };
  async function wait(ms) { const end = performance.now() + ms; while (performance.now() < end) { check(); await sleep(Math.min(100, end - performance.now())); } }
  function say(msg) { B.suite = { ...B.suite, msg }; note(msg); }

  async function askOperator(p) {
    B.answer = null;
    B.prompt = { text: p.text, field: p.field, unit: p.unit, since: Date.now() / 1000 };
    try {
      while (B.answer == null) { check(); await sleep(100); }
      return B.answer.value;
    } finally { B.prompt = null; }
  }
  async function runStep(st, data) {
    const pre = 7.3;
    if (st.kind === 'read') { say(`read: ${st.label}`); await wait(st.ms); data.reads.push([st.label, dialState().div]); }
    else if (st.kind === 'step') { say(st.label); await wait(st.ms); }
    else if (st.kind === 'touch') { say('touch-off: pin into the tip until it reads'); B.dial.target = 0.8; await wait(900); B.dial.target = 2.0; await wait(500); }
    else if (st.kind === 'move') {
      say(`move ${st.label}`);
      const depth = st.depth < 0 ? -0.5 : 2 + st.depth / (UM_PER_DIV / 1000) * 0.01 + (st.shim ? 7.9 : 0);
      B.dial.target = depth; await wait(600);
      void pre;
    } else if (st.kind === 'hold') {
      const end = performance.now() + st.s * 1000;
      while (performance.now() < end) { check(); B.suite = { ...B.suite, hold: { label: st.label, left_s: Math.round((end - performance.now()) / 100) / 10 } }; await sleep(100); }
      B.suite = { ...B.suite, hold: null };
    } else if (st.kind === 'force') { say(`push to ${st.n} N`); B.gauge.target = st.n; await wait(900); }
    else if (st.kind === 'prompt') {
      say(`${B.suite.test}: waiting for you - ${st.text}`);
      const v = await askOperator(st);
      data.answers.push([st.field || 'continue', v]);
      if (st.field && (st.lo != null || st.hi != null) && (v == null || v < st.lo || v > st.hi)) throw new Aborted(`${st.field} = ${v} ${st.unit} is outside ${st.lo}..${st.hi} ${st.unit}: stopped before moving`);
    }
  }
  function summarize(key, data, dir) {
    const p = key.split('-')[0];
    const flags = [];
    let headline = '', plots = ['readings.svg'];
    if (p === 'C0') headline = '1 frame = 0.02 div 1-sigma (0.3 um); drift -0.04 div/min; average 3 frames per reading', plots = ['noise.svg'];
    else if (p === 'C1') headline = '100 divisions per turn found, residual 0.06 div rms; once-per-turn 0.11 div', plots = ['ticks.svg'];
    else if (p === 'C3') headline = 'settles to 0.1 div in 0.42 s (in) / 0.55 s (out); use settle 0.6 s', plots = ['step.svg', 'settle.svg'];
    else if (p === 'G1') { const shim = (data.answers.find(a => a[0] === 'shim_mm') || [])[1]; headline = `shim ${shim} mm -> 1 div = 12.9 um (nominal 12.7, +1.6%); 1 repeat, spread 0.4 um`; flags.push('ONE_REPEAT_ONLY'); }
    else if (p === 'C4') { const eyes = data.answers.filter(a => a[0] === 'eye_div').map(a => a[1]); headline = `reader vs eye: change ${eyes.length > 1 ? (eyes[1] - eyes[0]).toFixed(1) : '?'} div by eye, 3.9 div by camera`; }
    else if (p === 'M1') headline = 'repeat 10 x: spread 1.8 um (1-sigma 0.6 um) at the tip';
    else if (p === 'M2') { headline = 'lost motion on reversal 38 um (Y), 41 um second pass'; flags.push('REVERSAL_ABOVE_25_UM'); plots = ['reversal.svg']; }
    else if (p === 'G2') headline = 'load 1: 182 N/mm, 4.1 um not returned; load 2: 179 N/mm', plots = ['force.svg', 'hysteresis.svg'];
    plots.forEach(f => B.files.set(`${dir}/${f}`, { type: 'image/svg+xml', body: plotSvg(`${key} · ${f.replace('.svg', '')}`, dir + f) }));
    return { headline, flags, plots };
  }
  async function runSuite(name, setup) {
    const tests = catalog(setup)[name];
    const hh = new Date().toTimeString().slice(0, 8).replace(/:/g, '');
    const root = `${hh}-${name}`;
    B.abort = false;
    B.suite = { suite: name, test: null, step: 0, steps: 0, msg: `${name}: starting`, hold: null, results: [], running: true };
    note(`suite ${name} (${setup}): ${tests.length} test(s)`);
    const results = [];
    for (let i = 0; i < tests.length; i++) {
      const t = tests[i];
      const script = SCRIPTS[t.key.split('-')[0]]();
      const dir = `${root}/${String(i + 1).padStart(2, '0')}-${t.key}`;
      B.suite = { ...B.suite, test: t.key, step: 0, steps: script.length, hold: null };
      say(`${t.key}: ${t.title}`);
      const data = { reads: [], answers: [] };
      let ok = true, error = null;
      try {
        for (let k = 0; k < script.length; k++) { check(); B.suite = { ...B.suite, step: k + 1 }; await runStep(script[k], data); }
      } catch (e) { ok = false; error = e.message; say(`${t.key} FAILED: ${e.message}`); }
      B.dial.target = 0; B.gauge.target = 0;
      const sm = ok ? summarize(t.key, data, dir) : { headline: '', flags: [], plots: [] };
      const res = { key: t.key, ok, error, dir, headline: sm.headline, flags: sm.flags, plots: sm.plots };
      B.files.set(`${dir}/summary.json`, { type: 'application/json', body: JSON.stringify({ ...res, title: t.title, answers: data.answers, reads: data.reads }, null, 2) });
      results.push(res);
      B.suite = { ...B.suite, results: results.slice() };
      if (!ok) break;
    }
    const all = results.every(r => r.ok);
    B.suite = { ...B.suite, running: false, test: null, hold: null, msg: all ? 'suite finished' : 'suite stopped' };
    note(all ? `suite ${name} finished` : `suite ${name} stopped`);
  }

  function plotSvg(title, seed) {
    let hsh = 0; for (const c of seed) hsh = (hsh * 31 + c.charCodeAt(0)) | 0;
    const rnd = () => { hsh = (hsh * 1103515245 + 12345) & 0x7fffffff; return hsh / 0x7fffffff; };
    const W = 480, H = 300, n = 60;
    const pts = Array.from({ length: n }, (_, i) => [40 + (i / (n - 1)) * (W - 60), H / 2 + Math.sin(i / 6 + rnd()) * 60 + (rnd() - 0.5) * 30]);
    const d = pts.map((p, i) => `${i ? 'L' : 'M'}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(' ');
    const grid = Array.from({ length: 5 }, (_, i) => `<line x1="40" x2="${W - 20}" y1="${40 + i * 55}" y2="${40 + i * 55}" stroke="#e3e3e3"/>`).join('');
    return `<svg xmlns="http://www.w3.org/2000/svg" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}"><rect width="100%" height="100%" fill="#fff"/><text x="40" y="24" font-family="Helvetica" font-size="13" fill="#222">${title}</text>${grid}<line x1="40" y1="260" x2="${W - 20}" y2="260" stroke="#888"/><line x1="40" y1="40" x2="40" y2="260" stroke="#888"/><path d="${d}" fill="none" stroke="#1f6fd1" stroke-width="1.6"/>${pts.filter((_, i) => i % 6 === 0).map(p => `<circle cx="${p[0].toFixed(1)}" cy="${p[1].toFixed(1)}" r="2.6" fill="#d1491f"/>`).join('')}</svg>`;
  }

  // ---------------------------------------------------------------- jobs
  const badge = S.jobDef.points.map(p => [r3(p[0] - WZ0[0]), r3(p[1] - WZ0[1]), r3(p[2] - WZ0[2])]);
  const plate = (() => {
    const P = [[0, 0, 5], [0, 0, -1.5]];
    [[100, 0], [100, 30], [0, 30], [0, 0]].forEach(([x, y]) => P.push([x, y, -1.5]));
    P.push([0, 0, 5], [10, 10, 5], [10, 10, -0.3]);
    for (let k = 0; k < 8; k++) P.push([12 + k * 10, k % 2 ? 20 : 10, -0.3]);
    P.push([90, 20, 5]);
    return P;
  })();
  const ring = (() => { const P = [[30, 0, 5], [30, 0, -2]]; for (let i = 1; i <= 64; i++) { const a = (i / 64) * Math.PI * 2; P.push([r3(30 * Math.cos(a)), r3(30 * Math.sin(a)), -2]); } P.push([30, 0, 5]); return P; })();
  const JOBS = [
    { id: '2026-12-17/badge', name: 'badge', date: '2026-12-17', dfm_ok: true, dfm: 'DFM: badge: OK', pts: badge, pauseAt: 0.42, pauseMsg: 'M0: pocket done. Check the chips and the clamps, then Continue for the outline.' },
    { id: '2026-12-18/nameplate-100x30', name: 'nameplate-100x30', date: '2026-12-18', dfm_ok: true, dfm: 'DFM: nameplate-100x30: OK', pts: plate },
    { id: '2026-12-18/thin-ring', name: 'thin-ring', date: '2026-12-18', dfm_ok: false, dfm: 'DFM: thin-ring: 2 problems (wall 0.4 mm < 0.8 mm; depth 2.0 mm > 1.5 x tool)', pts: ring },
  ];
  const J = { id: null, air_mm: 10, air_done_key: null, prog: null };
  const zeroArr = () => [S.work_zero.X, S.work_zero.Y, S.work_zero.Z];
  const jobDef = () => JOBS.find(j => j.id === J.id);
  const machinePts = (dz = 0) => { const wz = zeroArr(); return jobDef().pts.map(p => [r3(p[0] + wz[0]), r3(p[1] + wz[1]), r3(p[2] + wz[2] + dz)]); };
  function checkMode(dz, real) {
    const pts = machinePts(dz);
    const lo = [0, 1, 2].map(i => Math.min(...pts.map(p => p[i]))), hi = [0, 1, 2].map(i => Math.max(...pts.map(p => p[i])));
    let err = null;
    if (S.box) {
      const bad = ['X', 'Y', 'Z'].filter((a, i) => lo[i] < S.box[a][0] - 1e-6 || hi[i] > S.box[a][1] + 1e-6);
      if (bad.length) err = `${bad.join('/')} outside the allowed region (homed box)`;
    }
    if (real && !S.box) err = err || 'needs homing';
    return { ok: !err, error: err, lo, hi, est_s: real ? 95 : 88, lines: pts.length, clamped: 0 };
  }
  function jobStatus() {
    const j = jobDef();
    if (!j) return { loaded: false, jobs_root: 'mock/jobs' };
    const zeroSet = zeroArr().every(v => v != null);
    const key = JSON.stringify([J.id, zeroArr(), J.air_mm]);
    const run = S.job && S.job.running;
    const p = S.job ? { mode: S.job.mode, state: S.job.paused ? 'paused' : S.job.running ? 'running' : S.job.state, n: S.job.n, N: S.job.N, elapsed_s: Math.round(now() - S.job.t0), eta_s: Math.max(0, Math.round(S.run && S.run.kind === 'job' ? S.run.profile.total - S.run.t : 0)), pause: S.job.paused ? j.pauseMsg : null, error: S.job.error || null } : null;
    return {
      loaded: true, id: j.id, segments: j.pts.length - 1, pauses: j.pauseAt ? 1 : 0, dfm_ok: j.dfm_ok,
      dfm_text: `${j.dfm}\n  tool: 1/8 in flat, 2 flute\n  min wall: ${j.dfm_ok ? '1.2' : '0.4'} mm\n  max depth: ${j.dfm_ok ? '1.5' : '2.0'} mm\n  feeds within caps: yes`,
      work_zero: { ...S.work_zero }, air_mm: J.air_mm,
      check: zeroSet ? { real: checkMode(0, true), real_comp: checkMode(0, true), air: checkMode(J.air_mm, false) } : null,
      stock: { x: 141.5, y: 169.9, z: 3.01, material: '6061' }, tool: { key: '301', name: '#301 1/4" 90 deg V-bit', kind: 'vee', dia: 6.35, angle: 90 },
      comp: { available: true, mm: { X: 0.129, Y: 0.003 }, um: { X: 129.2, Y: 3.3 }, source: {}, job_default: false, error: null },
      running: !!run, progress: p, feed_ovr: S.fo, held: S.state === 'Hold' && !!run, air_done: J.air_done_key === key, mpos: S.mpos,
    };
  }
  function startJob(mode, confirm = false) {
    free();
    const j = jobDef();
    need(j, 'no job loaded');
    need(zeroArr().every(v => v != null), 'set work zero XY and Z first');
    if (mode === 'real') {
      need(S.homed, 'real cut needs homing');
      need(j.dfm_ok, 'DFM not OK: fix the job');
      need(confirm === true, 'confirm that the router is on and the plate clamped');
      const c = checkMode(0, true); need(c.ok, c.error);
    } else {
      need(S.homed, 'home first');
      const c = checkMode(J.air_mm, false); need(c.ok, c.error);
    }
    const pts = machinePts(mode === 'air' ? J.air_mm : 0).map(p => [...p, p[2] < zeroArr()[2] ? 900 : 1000]);
    const lift = Math.max(S.mpos[2], zeroArr()[2] + 10);
    const path = [[...S.mpos, 0], [S.mpos[0], S.mpos[1], lift, 1000], [pts[0][0], pts[0][1], lift, 1000], ...pts];
    S.job = { running: true, mode, n: 0, N: path.length, t0: now(), state: 'running', lead: 2, paused: false, pauseDone: !j.pauseAt };
    const key = JSON.stringify([J.id, zeroArr(), J.air_mm]);
    note(`JOB ${mode.toUpperCase()} start: ${j.name}, ${pts.length} lines`);
    startRun('job', path, { label: `job ${mode}`, onDone: () => { S.job = { ...S.job, running: false, state: 'done', n: S.job.N }; if (mode === 'air') J.air_done_key = key; note(`JOB ${mode.toUpperCase()} done`); } });
  }
  setInterval(() => { // M0 pause partway through
    const j = jobDef();
    if (!j || !S.job || !S.job.running || S.job.pauseDone || S.job.paused) return;
    if (S.job.n >= j.pauseAt * S.job.N) { S.job = { ...S.job, paused: true }; S.state = 'Idle'; note(`job paused: ${j.pauseMsg}`); }
  }, 50);
  function loadJob(id) { const j = JOBS.find(x => x.id === id); need(j, `unknown job ${id}`); need(!(S.job && S.job.running), 'a job is running'); J.id = id; S.job = null; note(`job loaded: ${id}`); }
  function preview(id) {
    const j = JOBS.find(x => x.id === id);
    if (!j) return null;
    const W = 640, H = 400, c = new OffscreenCanvas(W, H), x = c.getContext('2d');
    x.fillStyle = '#fff'; x.fillRect(0, 0, W, H);
    const lo = [0, 1].map(i => Math.min(...j.pts.map(p => p[i]))), hi = [0, 1].map(i => Math.max(...j.pts.map(p => p[i])));
    const k = Math.min((W - 60) / (hi[0] - lo[0] || 1), (H - 60) / (hi[1] - lo[1] || 1));
    const X = v => 30 + (v - lo[0]) * k, Y = v => H - 30 - (v - lo[1]) * k;
    x.lineWidth = 1.4;
    for (let i = 1; i < j.pts.length; i++) {
      const a = j.pts[i - 1], b = j.pts[i];
      x.strokeStyle = b[2] > 0 ? '#c9c9c9' : '#1f6fd1';
      x.setLineDash(b[2] > 0 ? [4, 4] : []);
      x.beginPath(); x.moveTo(X(a[0]), Y(a[1])); x.lineTo(X(b[0]), Y(b[1])); x.stroke();
    }
    x.setLineDash([]); x.fillStyle = '#d1491f'; x.beginPath(); x.arc(X(0), Y(0), 4, 0, Math.PI * 2); x.fill();
    x.fillStyle = '#333'; x.font = '12px Helvetica'; x.fillText(`${j.name} · work zero`, 10, 16);
    return c.convertToBlob({ type: 'image/png' });
  }

  // ---------------------------------------------------------------- routes
  const origStop = routes['POST /api/stop'];
  const binary = async (blobP, type) => new Response(await blobP, { status: 200, headers: { 'Content-Type': type } });
  Object.assign(routes, {
    'GET /api/status': () => ({
      connected: S.connected, state: S.connected ? S.state : null, mpos: S.mpos, status_age_s: S.connected ? 0.05 : null, alarm: S.alarm, tripped: S.tripped, busy: S.busy, last_error: null,
      log: S.log, steps_mm: [0.025, 0.1, 0.5, 1, 5, 10], homed: S.homed, work_zero: { ...S.work_zero }, box: S.box,
      camera: { running: B.cam.running, fps: B.cam.running ? 29.8 : 0, age_s: B.cam.running ? 0.03 : null, recording: null, error: B.cam.error, reconnects: B.cam.reconnects, rec: { written: 0, dropped: 0 } },
      dial: dialState(), gauge: gaugeState(), prompt: B.prompt,
      suite: { ...B.suite },
      cal: { settle_s: 0.6, n_frames: 3, noise_div: 0.02, um_per_div: UM_PER_DIV, gain_source: 'nominal (0.0005 in/div)' },
      job: jobStatus(),
    }),
    'GET /api/live.jpg': async () => {
      if (!B.cam.running) return new Response(JSON.stringify({ error: 'no camera frame yet' }), { status: 503, headers: { 'Content-Type': 'application/json' } });
      drawFrame();
      return binary(cv.convertToBlob({ type: 'image/jpeg', quality: 0.8 }), 'image/jpeg');
    },
    'POST /api/camera/restart': async () => { B.cam.running = false; await sleep(400); B.cam.running = true; B.cam.reconnects++; note('camera restarted'); },
    'POST /api/dial/lock': b => {
      need(!B.suite.running, 'a suite is running; stop it before re-locking the dial');
      const sx = Number(b.x) * 0.5, sy = Number(b.y) * 0.5; // back to stream px
      if (Math.hypot(sx - (LCD.x + LCD.w / 2), sy - (LCD.y + LCD.h / 2)) < 160) { B.gauge.locked = true; note('gauge display locked'); return { locked: 'gauge', n_at: [LCD.x * 2, LCD.y * 2], scale: 1.0 }; }
      if (Math.hypot(sx - DIAL.x, sy - DIAL.y) < DIAL.r) { B.dial.locked = true; B.dial.zero = null; note('dial locked'); return { tilt_ratio: 0.962, ellipse_ok: true, r_px: DIAL.r * 2, centre: 'ok' }; }
      throw new Refuse('no dial under that point: click the middle of the dial face');
    },
    'POST /api/dial/zero': () => { B.dial.zero = null; },
    'POST /api/gauge/lock': () => { B.gauge.locked = true; note('gauge display locked'); return { n_at: [LCD.x * 2, LCD.y * 2], scale: 1.0 }; },
    'GET /api/setups': () => SETUPS,
    'GET /api/suites': (b, q) => { const s = q.get('setup') || 'Y-'; need(s in SETUPS, `unknown setup '${s}'`); return catalog(s); },
    'POST /api/suite/run': b => {
      const name = String(b.suite || ''), setup = String(b.setup || 'Y-');
      need(setup in SETUPS, `unknown setup '${setup}'`);
      need(name in catalog(setup), `unknown suite '${name}'`);
      need(!B.suite.running, 'a suite is already running');
      need(S.connected, 'not connected');
      need(!S.tripped, `stopped (${S.tripped}): Re-arm first`);
      if (name === 'gauge') B.gauge.locked = true;
      else need(B.dial.locked, 'dial not found in the camera view');
      runSuite(name, setup);
      return { started: name, setup, tests: catalog(setup)[name].map(t => t.key) };
    },
    'POST /api/prompt': b => {
      need(B.prompt, 'nothing is waiting for an answer');
      let v = b.value;
      if (B.prompt.field) { need(!(v == null || v === ''), 'type a number first'); v = Number(v); need(Number.isFinite(v), 'type a number first'); }
      B.answer = { value: v };
    },
    'GET /api/file': (b, q) => {
      const f = B.files.get(q.get('p') || '');
      if (!f) return new Response(JSON.stringify({ error: 'not found' }), { status: 404, headers: { 'Content-Type': 'application/json' } });
      return new Response(f.body, { status: 200, headers: { 'Content-Type': f.type } });
    },
    'GET /api/jobs': () => JOBS.map(({ id, name, date, dfm_ok, dfm }) => ({ id, name, date, dfm_ok, dfm, preview: true })),
    'GET /api/job/preview.png': async (b, q) => { const p = preview(q.get('id') || J.id); if (!p) return new Response('{"error":"no preview"}', { status: 404 }); return binary(p, 'image/png'); },
    'GET /api/job/path': (b, q) => {
      need(jobDef(), 'no job loaded');
      need(zeroArr().every(v => v != null), 'work zero not set (XY and Z)');
      const air = q.get('mode') === 'air' ? J.air_mm : 0;
      const pts = machinePts(air);
      return { id: J.id, path: pts, line_index_map: pts.map((_, i) => i + 1), decimated_every: 1, n_lines: pts.length, air_mm: air || null, mode: air ? 'air' : 'real', est_s: 95 };
    },
    'POST /api/job/load': b => { loadJob(String(b.id)); },
    'POST /api/job/unload': () => { need(!(S.job && S.job.running), 'a job is running'); J.id = null; S.job = null; },
    'POST /api/job/zero': b => {
      need(S.connected && S.mpos, 'not connected'); need(!S.run && !B.suite.running, 'something is running');
      const axes = String(b.axes || '').toUpperCase();
      need(axes === 'XY' || axes === 'Z', `bad axes ${b.axes}`);
      const wz = { ...S.work_zero };
      for (const a of axes) wz[a] = r3(S.mpos['XYZ'.indexOf(a)]);
      S.work_zero = wz;
      note(`work zero ${axes === 'XY' ? `X = MPos ${wz.X}, Y = MPos ${wz.Y}` : `Z = MPos ${wz.Z}`}`);
    },
    'POST /api/job/air': b => { const mm = Number(b.mm); need(mm >= 1 && mm <= 50, `air offset ${mm} outside 1..50 mm`); J.air_mm = mm; },
    'POST /api/job/run': b => { need(!B.suite.running, 'a suite is running'); startJob(String(b.mode), b.confirm === true); },
    'POST /api/job/hold': () => { need(S.job && S.job.running, 'no job running'); S.state = 'Hold'; note('job: feed hold'); },
    'POST /api/job/resume': () => { need(S.state === 'Hold', 'not held'); S.state = 'Run'; note('job: resumed'); },
    'POST /api/job/continue': () => { need(S.job && S.job.paused, 'not paused'); S.job = { ...S.job, paused: false, pauseDone: true }; S.state = 'Run'; note('job: continued after M0'); },
    'POST /api/job/feed': b => {
      need(S.job && S.job.running, 'no job running');
      const op = String(b.op);
      S.fo = op === '100' ? 100 : Math.max(10, Math.min(100, S.fo + Number(op)));
    },
    'POST /api/job/abort': () => origStop(),
    'POST /api/stop': () => {
      B.abort = true;
      if (S.job && S.job.running) S.job = { ...S.job, error: 'operator STOP' };
      return origStop();
    },
  });

  return {
    dialTwin: () => (B.dial.locked ? { um: dialState().um, locked: true } : null),
    gaugeTwin: () => (B.gauge.locked ? { newton: gaugeState().newton } : null),
    loadJob, startJob: mode => startJob(mode, false), B,
  };
}
