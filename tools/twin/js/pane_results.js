// Results pane: a live canvas chart of the dial (µm) and gauge (N) over the last N seconds,
// the current/finished run's per-test headline, flags and plots (/api/file?p=dir/plot), and
// the runs this browser has seen finish (the server has no run listing endpoint).
import { h, icon, iconButton, chips, loadImg } from './dom.js';

const WINDOWS = [{ value: 30, label: '30 s' }, { value: 120, label: '2 min' }, { value: 600, label: '10 min' }];
const KEEP_S = 600;
const HIST_KEY = 'twin.runs.v1';
const HIST_MAX = 12;
const C_DIAL = '#6347db', C_GAUGE = '#d98a1c';

export function resultsPane(ctx, ws) {
  const body = ws.body('results');
  let win = Number(localStorage.getItem('twin.chart.win')) || 30;
  const winSeg = chips(WINDOWS, win, v => { win = v; localStorage.setItem('twin.chart.win', v); }, { cls: 'seg' });
  const canvas = h('canvas', { class: 'chart' });
  const legD = h('span', { class: 'lg' }, h('i', { style: { background: C_DIAL } }), 'dial ', h('b', { class: 'mono' }, '-'));
  const legG = h('span', { class: 'lg' }, h('i', { style: { background: C_GAUGE } }), 'gauge ', h('b', { class: 'mono' }, '-'));
  const chartBox = h('div', { class: 'chartbox' }, h('div', { class: 'ch-top' }, legD, legG, h('span', { class: 'grow' }), winSeg), canvas);
  const runEl = h('div', { class: 'runres' });
  const histEl = h('div', { class: 'hist' });
  body.append(chartBox, runEl, histEl);
  const clearB = iconButton({ icon: 'trash', tip: 'Clear the chart', kind: 'ghost', size: 'sm', onClick: () => { samples.length = 0; } });
  ws.tools('results').append(clearB);

  // --------------------------------------------------------------- samples
  const samples = []; // {t (s), um, n}
  function push(tw) {
    if (!tw) return;
    const um = tw.dial && tw.dial.um != null ? +tw.dial.um : null;
    const n = tw.gauge && tw.gauge.newton != null ? +tw.gauge.newton : null;
    const t = Date.now() / 1000;
    const last = samples[samples.length - 1];
    if (last && t - last.t < 0.05) return;
    samples.push({ t, um, n });
    while (samples.length && samples[0].t < t - KEEP_S) samples.shift();
  }

  // --------------------------------------------------------------- chart
  function niceRange(lo, hi, minSpan) {
    if (lo == null) return [-1, 1];
    let span = Math.max(hi - lo, minSpan);
    const mid = (lo + hi) / 2;
    lo = mid - span * 0.6; hi = mid + span * 0.6;
    const step = niceStep((hi - lo) / 4);
    return [Math.floor(lo / step) * step, Math.ceil(hi / step) * step, step];
  }
  function niceStep(x) {
    const p = 10 ** Math.floor(Math.log10(x));
    const m = x / p;
    return (m < 1.5 ? 1 : m < 3 ? 2 : m < 7 ? 5 : 10) * p;
  }
  function draw() {
    const r = canvas.getBoundingClientRect();
    if (r.width < 10 || r.height < 10) return;
    const dpr = window.devicePixelRatio || 1;
    const W = Math.round(r.width * dpr), H = Math.round(r.height * dpr);
    if (canvas.width !== W || canvas.height !== H) { canvas.width = W; canvas.height = H; }
    const g = canvas.getContext('2d');
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    const w = r.width, hgt = r.height;
    g.clearRect(0, 0, w, hgt);
    const padL = 44, padR = 40, padT = 8, padB = 18;
    const pw = w - padL - padR, ph = hgt - padT - padB;
    const now = Date.now() / 1000, t0 = now - win;
    const vis = samples.filter(s => s.t >= t0 - 1);
    const ums = vis.map(s => s.um).filter(v => v != null), ns = vis.map(s => s.n).filter(v => v != null);
    const [dlo, dhi, dstep] = niceRange(ums.length ? Math.min(...ums) : null, ums.length ? Math.max(...ums) : null, 2);
    const [glo, ghi, gstep] = niceRange(ns.length ? Math.min(...ns) : null, ns.length ? Math.max(...ns) : null, 1);
    const X = t => padL + ((t - t0) / win) * pw;
    const Yd = v => padT + ph - ((v - dlo) / (dhi - dlo)) * ph;
    const Yg = v => padT + ph - ((v - glo) / (ghi - glo)) * ph;
    // grid + axes
    g.font = '10px ui-monospace, Menlo, monospace';
    g.lineWidth = 1;
    g.strokeStyle = '#e6e9f1';
    g.fillStyle = '#6e767f';
    g.textBaseline = 'middle';
    if (dstep) for (let v = dlo; v <= dhi + 1e-9; v += dstep) {
      const y = Math.round(Yd(v)) + 0.5;
      g.beginPath(); g.moveTo(padL, y); g.lineTo(padL + pw, y); g.stroke();
      g.fillStyle = ums.length ? C_DIAL : '#6e767f';
      g.textAlign = 'right'; g.fillText(fmtTick(v, dstep), padL - 6, y);
    }
    if (gstep && ns.length) {
      g.fillStyle = C_GAUGE; g.textAlign = 'left';
      for (let v = glo; v <= ghi + 1e-9; v += gstep) g.fillText(fmtTick(v, gstep), padL + pw + 6, Yg(v));
    }
    g.fillStyle = '#6e767f'; g.textAlign = 'center'; g.textBaseline = 'alphabetic';
    const tstep = win <= 30 ? 5 : win <= 120 ? 20 : 120;
    for (let k = 0; k <= win; k += tstep) {
      const x = X(now - k);
      g.fillText(k === 0 ? 'now' : `-${k >= 60 ? `${k / 60}m` : `${k}s`}`, x, hgt - 4);
    }
    g.textAlign = 'left';
    g.fillText('µm', 4, padT + 6);
    if (ns.length) { g.textAlign = 'right'; g.fillText('N', w - 4, padT + 6); }
    // series (gaps where unreadable)
    const line = (key, Y, color) => {
      g.strokeStyle = color; g.lineWidth = 1.6; g.lineJoin = 'round';
      g.beginPath();
      let pen = false;
      for (const s of vis) {
        const v = s[key];
        if (v == null) { pen = false; continue; }
        const x = X(s.t), y = Y(v);
        if (pen) g.lineTo(x, y); else g.moveTo(x, y);
        pen = true;
      }
      g.stroke();
    };
    g.save();
    g.beginPath(); g.rect(padL, padT - 2, pw, ph + 4); g.clip();
    if (ns.length) line('n', Yg, C_GAUGE);
    if (ums.length) line('um', Yd, C_DIAL);
    g.restore();
    if (!ums.length && !ns.length) {
      g.fillStyle = '#6e767f'; g.textAlign = 'center'; g.font = '12px -apple-system, system-ui, sans-serif';
      g.fillText('No dial or gauge readings: lock them in the camera pane', padL + pw / 2, padT + ph / 2);
    }
    const lastD = [...vis].reverse().find(s => s.um != null), lastG = [...vis].reverse().find(s => s.n != null);
    legD.lastChild.textContent = lastD ? `${lastD.um >= 0 ? '+' : '−'}${Math.abs(lastD.um).toFixed(1)} µm` : '-';
    legG.lastChild.textContent = lastG ? `${lastG.n.toFixed(1)} N` : '-';
  }
  const fmtTick = (v, step) => (Math.abs(v) < 1e-9 ? '0' : v.toFixed(step < 1 ? (step < 0.1 ? 2 : 1) : 0));
  let lastDraw = 0;
  (function loop(t) {
    if (ws.isShown('results') && !document.hidden && t - lastDraw > 90) { lastDraw = t; draw(); }
    requestAnimationFrame(loop);
  })(0);

  // --------------------------------------------------------------- run results
  let history = [];
  try { history = JSON.parse(localStorage.getItem(HIST_KEY)) || []; } catch { history = []; }
  let viewing = null; // index into history, or null = live
  let shownSig = '';
  const fileUrl = (dir, p) => `/api/file?p=${encodeURIComponent(dir ? `${dir}/${p}` : p)}`;

  function resultRow(r) {
    const plots = (r.plots || []).map(p => {
      const url = fileUrl(r.dir, p);
      const img = h('img', { alt: p });
      const a = h('a', { class: 'plot', href: url, target: '_blank', rel: 'noopener', 'data-tip': `${p}: open full size` }, img);
      loadImg(img, url, a);
      return a;
    });
    const sum = r.dir ? h('a', { class: 'link', href: fileUrl(r.dir, 'summary.json'), target: '_blank', rel: 'noopener', 'data-tip': 'summary.json for this test' }, icon('external', 12), 'summary') : null;
    return h('div', { class: `rr ${r.ok ? 'ok' : 'bad'}` },
      h('div', { class: 'rr-h' }, h('span', { class: 'rr-ic' }, icon(r.ok ? 'check' : 'close', 14)), h('span', { class: 'mono k' }, r.key), h('span', { class: 'grow' }), sum),
      h('div', { class: 'rr-head' }, r.headline || r.error || ''),
      r.error && r.headline ? h('div', { class: 'rr-err' }, r.error) : null,
      (r.flags || []).length ? h('div', { class: 'rr-flags' }, ...r.flags.map(f => h('span', { class: 'flag' }, icon('flag', 12), f))) : null,
      plots.length ? h('div', { class: 'rr-plots' }, ...plots) : null);
  }
  function renderRun(s) {
    const su = (s.bench && s.bench.suite) || {};
    const live = { suite: su.suite, running: !!su.running, msg: su.msg, results: su.results || [] };
    const shown = viewing != null && history[viewing] ? history[viewing] : live;
    const sig = JSON.stringify([viewing, shown.suite, shown.running, shown.msg, shown.results.map(r => [r.key, r.ok, r.headline, (r.flags || []).length, (r.plots || []).length])]);
    if (sig === shownSig) return;
    shownSig = sig;
    const title = viewing != null ? `${shown.suite} · ${shown.at}` : shown.suite ? `${shown.suite}${shown.running ? ' · running' : ''}` : null;
    const back = viewing != null ? h('button', { class: 'chip', type: 'button', onclick: () => { viewing = null; shownSig = ''; renderRun(ctx.getState()); renderHist(); } }, icon('left', 14), 'Live') : null;
    runEl.replaceChildren(
      h('div', { class: 'lab row' }, h('span', { class: 'grow' }, title ? `RUN · ${title}` : 'RUN'), back),
      shown.results.length ? h('div', { class: 'rrs' }, ...shown.results.map(resultRow))
        : h('div', { class: 'empty' }, shown.running ? 'Running: results appear here after each test.' : 'No run yet. Start one in the Tests pane.'));
  }
  // remember finished runs in this browser
  let wasRunning = false;
  function track(s) {
    const su = (s.bench && s.bench.suite) || {};
    const running = !!su.running;
    if (wasRunning && !running && (su.results || []).length) {
      const at = new Date().toTimeString().slice(0, 5);
      const entry = { suite: su.suite, at, date: new Date().toISOString().slice(0, 10), msg: su.msg, running: false, results: su.results };
      history = [entry, ...history].slice(0, HIST_MAX);
      localStorage.setItem(HIST_KEY, JSON.stringify(history));
      renderHist();
    }
    wasRunning = running;
  }
  function renderHist() {
    if (!history.length) { histEl.replaceChildren(); return; }
    histEl.replaceChildren(h('div', { class: 'lab' }, 'RECENT RUNS · seen in this browser'),
      h('div', { class: 'hl' }, ...history.map((r, i) => {
        const ok = r.results.every(x => x.ok);
        const b = h('button', { class: `hrow${viewing === i ? ' on' : ''}`, type: 'button', 'data-tip': r.results.map(x => `${x.ok ? '✓' : '✗'} ${x.key}`).join('\n') },
          h('span', { class: `dot ${ok ? 'ok' : 'bad'}` }), h('b', {}, r.suite), h('span', { class: 'mono muted' }, `${r.date || ''} ${r.at}`), h('span', { class: 'grow' }), h('span', { class: 'mono muted' }, `${r.results.filter(x => x.ok).length}/${r.results.length}`));
        b.addEventListener('click', () => { viewing = viewing === i ? null : i; shownSig = ''; renderRun(ctx.getState()); renderHist(); });
        return b;
      })));
  }
  renderHist();

  function update(s, ch) {
    if (ch.includes('twin')) push(s.twin);
    if (ch.includes('bench')) { track(s); renderRun(s); }
    if (ch.includes('bench')) {
      const su = (s.bench && s.bench.suite) || {};
      ws.sub('results').textContent = su.running ? `${(su.results || []).length} done` : '';
    }
  }
  renderRun(ctx.getState());
  return { update };
}
