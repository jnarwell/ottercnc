// Tests dock pane (parity with the old twin's Test tab) and the instruments it needs:
//   Instruments  dial: lock (POST /api/dial/lock, found in the camera frame) and zero the view
//                (/api/dial/zero); gauge: lock its display (/api/gauge/lock). Live readings.
//   Suites       setup chips (/api/setups), suite cards (/api/suites?setup=) with what each needs
//                and the server's own time estimate per test, Run (/api/suite/run), the operator
//                prompt (/api/prompt) and STOP.
//   Progress     a real bar and ETA from the server's per-test estimates (preflight est_s):
//                finished tests count whole, the running one by its step / steps.
import { h, icon } from '../core/dom.js';
import { button, chips } from '../ui/components.js';
import { toast } from '../ui/overlay.js';

export const fmtS = s => (s == null || !Number.isFinite(s) ? '—' : s >= 90 ? `${(s / 60).toFixed(1)} min` : `${Math.round(s)} s`);

/** {frac, eta_s, elapsed_s} for a running suite from the catalog's est_s per test */
export function suiteProgress(su, tests, t0, now = Date.now() / 1000) {
  if (!su || !su.running || !tests || !tests.length) return null;
  const done = new Set((su.results || []).map(r => r.key));
  const total = tests.reduce((a, t) => a + (t.est_s || 0), 0) || 1;
  let left = 0, did = 0;
  for (const t of tests) {
    const e = t.est_s || 0;
    if (done.has(t.key)) did += e;
    else if (t.key === su.test) { const f = su.steps ? Math.min(1, su.step / su.steps) : 0; did += e * f; left += e * (1 - f); } else left += e;
  }
  const elapsed = t0 ? Math.max(0, now - t0) : 0;
  // scale the remaining estimate by how the run is tracking so far (never below the plain estimate's 50%)
  const pace = did > 5 && elapsed > 5 ? Math.max(0.5, Math.min(3, elapsed / did)) : 1;
  return { frac: Math.min(1, did / total), eta_s: left * pace, elapsed_s: elapsed };
}

export function createTests(app) {
  let setups = {}, catalog = {}, setup = localStorage.getItem('setup') || 'Y-', err = '';
  let host = null, t0 = null, runKey = '';
  const bench = () => app.getState().bench || {};

  async function load() {
    const r = await app.get('/api/setups');
    if (!r.ok || !r.data) { err = `Setups not available: ${r.error}`; paint(true); return; }
    setups = r.data;
    if (!(setup in setups)) setup = Object.keys(setups)[0];
    const c = await app.get(`/api/suites?setup=${encodeURIComponent(setup)}`);
    catalog = c.ok && c.data ? c.data : {};
    err = c.ok ? '' : `Suites not available: ${c.error}`;
    paint(true);
  }
  function gate(name) {
    const s = app.getState(), b = bench(), su = b.suite || {};
    if (s.link !== 'ok') return 'server not answering';
    if (!b.connected) return 'not connected: Connect first';
    if (b.tripped) return `stopped (${b.tripped}): Re-arm`;
    if (b.busy) return `busy: ${b.busy}`;
    if (su.running) return 'a suite is running';
    if (b.state === 'Alarm') return 'machine in alarm: Unlock or Home';
    if (name !== 'gauge' && name !== 'sound' && !(b.dial || {}).locked) return 'dial not locked: Lock dial (Instruments, above)';
    return '';
  }
  async function runSuite(name) {
    const why = gate(name);
    if (why) { app.refuse(`run ${name}`, why); return; }
    const r = await app.act('/api/suite/run', { suite: name, setup }, { what: `run ${name}`, okMsg: `${name} started` });
    if (r.ok) { t0 = Date.now() / 1000; paint(true); }
  }

  function instruments() {
    const b = bench(), d = b.dial || {}, g = b.gauge || {}, cam = b.camera || {};
    const camWhy = !cam.running ? 'camera not running' : '';
    return h('div', { class: 'instr pg' },
      h('div', { class: 'l' }, 'Dial'), h('div', { class: 'v row' },
        h('span', { class: 'mono', 'data-k': 'dial' }, d.locked ? `${d.um ?? '—'} µm · ${d.div ?? '—'} div · conf ${d.conf ?? '—'}` : 'not locked'),
        button(d.locked ? 'Re-lock' : 'Lock dial', { icon: 'lock', tip: 'Find the dial in the camera frame', disabled: camWhy || ((b.suite || {}).running ? 'a suite is running' : ''), onClick: () => app.act('/api/dial/lock', {}, { what: 'lock dial', okMsg: 'Dial locked' }).then(() => paint(true)) }),
        button('Zero', { kind: 'ghost', tip: 'Zero the dial reading here (view only)', disabled: d.locked ? '' : 'lock the dial first', onClick: () => app.act('/api/dial/zero', {}, { what: 'zero dial', okMsg: 'Dial zeroed' }) })),
      h('div', { class: 'l' }, 'Gauge'), h('div', { class: 'v row' },
        h('span', { class: 'mono', 'data-k': 'gauge' }, g.locked ? `${g.newton ?? '—'} N` : 'not locked'),
        button(g.locked ? 'Re-lock' : 'Lock gauge', { icon: 'lock', tip: 'Find the force gauge display in the camera frame', disabled: camWhy, onClick: () => app.act('/api/gauge/lock', {}, { what: 'lock gauge', okMsg: 'Gauge locked' }).then(() => paint(true)) })));
  }

  function runCard() {
    const su = bench().suite || {};
    if (!su.running && !su.suite) return null;
    if (su.running && (!t0 || runKey !== su.suite)) { runKey = su.suite; t0 = t0 || Date.now() / 1000; }
    if (!su.running) t0 = null;
    const tests = catalog[su.suite] || [];
    return h('div', { class: `runcard${su.running ? ' on' : ''}` },
      h('div', { class: 'row' }, h('b', {}, su.running ? 'RUNNING' : su.msg === 'suite finished' ? 'FINISHED' : 'STOPPED'), h('span', {}, ` ${su.suite || ''}`), h('span', { class: 'grow' }),
        su.running ? button('Stop', { kind: 'danger', icon: 'stop', tip: 'STOP: stops the suite and the machine. Re-arm afterwards.', onClick: () => app.stop('tests Stop in Studio') }) : null),
      su.running ? h('div', { class: 'prog' }, h('i', { 'data-k': 'bar' })) : null,
      h('div', { class: 'note mono', 'data-k': 'ptext' }),
      h('div', { class: 'run-dots' }, ...tests.map(t => { const r = (su.results || []).find(x => x.key === t.key); return h('span', { class: `rd ${r ? (r.ok ? 'ok' : 'bad') : t.key === su.test && su.running ? 'now' : ''}`, 'data-tip': `${t.key}: ${t.title}${r ? ` · ${r.headline || ''}` : ''}` }); })));
  }
  function patchProgress() {
    if (!host || !host.isConnected) return;
    const su = bench().suite || {};
    const p = suiteProgress(su, catalog[su.suite] || [], t0);
    const bar = host.querySelector('[data-k="bar"]'), txt = host.querySelector('[data-k="ptext"]');
    if (bar && p) bar.style.width = `${Math.round(p.frac * 100)}%`;
    if (txt) txt.textContent = p ? `${Math.round(p.frac * 100)}% · ${su.test || ''} step ${su.step}/${su.steps} · ${fmtS(p.elapsed_s)} elapsed · about ${fmtS(p.eta_s)} left${su.hold ? ` · ${su.hold.label} ${(+su.hold.left_s).toFixed(1)} s` : ''}` : su.msg || '';
    const b = bench(), d = b.dial || {}, g = b.gauge || {};
    const de = host.querySelector('[data-k="dial"]'), ge = host.querySelector('[data-k="gauge"]');
    if (de) de.textContent = d.locked ? `${d.um ?? '—'} µm · ${d.div ?? '—'} div · conf ${d.conf ?? '—'}` : 'not locked';
    if (ge) ge.textContent = g.locked ? `${g.newton ?? '—'} N` : 'not locked';
  }

  function promptCard() {
    const p = bench().prompt;
    if (!p) return null;
    const input = p.field ? h('input', { class: 'tin mono', type: 'text', inputmode: 'decimal', placeholder: p.field, autocomplete: 'off', spellcheck: 'false' }) : null;
    const e = h('div', { class: 'note bad' });
    async function send() {
      let value = null;
      if (input) { const t = input.value.trim().replace(',', '.').replace('−', '-'); if (t === '' || !Number.isFinite(Number(t))) { e.textContent = 'Type a number first'; return; } value = Number(t); }
      const r = await app.post('/api/prompt', { value });
      e.textContent = r.ok ? '' : r.error;
    }
    if (input) input.addEventListener('keydown', ev => { ev.stopPropagation(); if (ev.key === 'Enter') send(); });
    return h('div', { class: 'promptcard', role: 'alertdialog', 'aria-label': 'The test is waiting for you' },
      h('b', {}, 'WAITING FOR YOU'), h('div', {}, p.text), h('div', { class: 'row' }, input, p.unit ? h('span', { class: 'mono dim' }, p.unit) : null, button(p.field ? 'Send' : 'Continue', { kind: 'primary', icon: p.field ? 'check' : 'play', onClick: send })), e);
  }

  function cards() {
    const names = Object.keys(catalog);
    if (!names.length) return h('div', { class: 'empty' }, err || 'No suites.');
    return h('div', { class: 'suites' }, ...names.map(n => {
      const ts = catalog[n] || [];
      const tot = ts.reduce((a, t) => a + (t.est_s || 0), 0);
      const why = gate(n);
      return h('div', { class: 'suite row' }, h('b', {}, n), h('span', { class: 'mono dim' }, `${ts.length} part${ts.length === 1 ? '' : 's'} · ~${fmtS(tot)}`),
        h('span', { class: 'note grow' }, [...new Set(ts.map(t => t.setup).filter(Boolean))].join(' · ')),
        button('Run', { kind: 'primary', icon: 'play', disabled: why, onClick: () => runSuite(n) }));
    }));
  }

  let sig = '';
  function paint(force = false) {
    if (!host || !host.isConnected) return;
    const b = bench(), su = b.suite || {};
    const s = JSON.stringify([setup, Object.keys(catalog), err, Object.keys(catalog).map(gate), su.running, su.suite, su.test, (su.results || []).map(r => [r.key, r.ok]), su.msg, b.prompt && [b.prompt.text, b.prompt.since], (b.dial || {}).locked, (b.gauge || {}).locked, !!(b.camera || {}).running]);
    if (!force && s === sig) { patchProgress(); return; }
    if (host.contains(document.activeElement) && document.activeElement.tagName === 'INPUT') { patchProgress(); return; }
    sig = s;
    const setupRow = chips(Object.keys(setups).map(k => ({ value: k, label: k, tip: setups[k] })), setup, k => { setup = k; localStorage.setItem('setup', k); load(); }, { label: 'Setup' });
    if (su.running) setupRow.querySelectorAll('button').forEach(x => { x.disabled = true; });
    host.replaceChildren(h('div', { class: 'testspane scroll' }, ...[promptCard(), runCard(), h('div', { class: 'lab' }, 'Instruments'), instruments(),
      h('div', { class: 'lab' }, 'Setup: where the indicator is'), setupRow, h('div', { class: 'note dim' }, setups[setup] || ''), cards()].filter(Boolean)));
    patchProgress();
  }

  return {
    pane(el) { host = el; el.update = () => paint(); load(); },
    update: () => paint(),
  };
}
