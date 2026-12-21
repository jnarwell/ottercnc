// Tests pane: setup chips (/api/setups), suite cards (/api/suites?setup=) with what each
// needs and how long it takes, Run, live progress, the operator prompt (Continue / typed
// value: POST /api/prompt; a suite waits on it), and Stop (= STOP).
import { h, icon, iconButton, toast } from './dom.js';

export const fmtS = s => (s == null ? '-' : s >= 90 ? `${(s / 60).toFixed(1)} min` : `${Math.round(s)} s`);
const needs = ts => [...new Set(ts.map(t => t.setup).filter(Boolean))].map(x => x.replace(/^Needs:\s*/i, ''));

export function testsPane(ctx, ws) {
  const body = ws.body('tests');
  let setups = {}, catalog = {}, setup = localStorage.getItem('setup') || 'Y-', open = localStorage.getItem('twin.suite') || null;

  const promptHost = h('div', { class: 'prompt-host' });
  const runHost = h('div', { class: 'run-host' });
  const setupRow = h('div', { class: 'chips' });
  const setupNote = h('div', { class: 'muted' });
  const cards = h('div', { class: 'suites' });
  const loadErr = h('div', { class: 'empty', hidden: true });
  body.append(promptHost, runHost, h('div', { class: 'tp-setup' }, h('div', { class: 'lab' }, 'SETUP · where the indicator is'), setupRow, setupNote), loadErr, cards);
  const reload = iconButton({ icon: 'refresh', tip: 'Reload setups and suites', kind: 'ghost', size: 'sm', onClick: () => loadSetups() });
  ws.tools('tests').append(reload);

  // --------------------------------------------------------------- catalog
  async function loadSetups() {
    const r = await ctx.get('/api/setups');
    if (!r.ok || !r.data) { loadErr.hidden = false; loadErr.textContent = `Setups not available: ${r.error}`; return; }
    loadErr.hidden = true;
    setups = r.data;
    if (!(setup in setups)) setup = Object.keys(setups)[0];
    renderSetups();
    await loadCatalog();
  }
  function renderSetups() {
    setupRow.replaceChildren(...Object.keys(setups).map(k => {
      const b = h('button', { class: `chip${k === setup ? ' on' : ''}`, type: 'button', 'data-tip': setups[k] }, k);
      b.addEventListener('click', () => {
        if (b.disabled) return;
        setup = k; localStorage.setItem('setup', k); renderSetups(); loadCatalog();
      });
      return b;
    }));
    setupNote.textContent = setups[setup] || '';
    lockSetup();
  }
  async function loadCatalog() {
    const r = await ctx.get(`/api/suites?setup=${encodeURIComponent(setup)}`);
    if (!r.ok || !r.data) { loadErr.hidden = false; loadErr.textContent = `Suites not available: ${r.error}`; catalog = {}; }
    else { loadErr.hidden = true; catalog = r.data; }
    if (open && !(open in catalog)) open = null;
    lastCardsSig = '';
    renderCards(ctx.getState());
  }

  // --------------------------------------------------------------- run gating (as jog.html)
  function gate(s, name) {
    const b = s.bench || {};
    const su = b.suite || {};
    if (s.link !== 'ok') return 'server not answering';
    if (!b.connected) return 'not connected: Connect in the controller';
    if (b.tripped) return `stopped (${b.tripped}): Re-arm`;
    if (b.busy) return `busy: ${b.busy}`;
    if (su.running) return 'a suite is running';
    if (b.state === 'Alarm') return 'machine in alarm: Unlock or Home';
    if (name !== 'gauge' && name !== 'sound' && !(b.dial || {}).locked) return 'dial not locked: click the dial in the camera pane';
    return null;
  }
  async function run(name) {
    const why = gate(ctx.getState(), name);
    if (why) { toast(why, 'bad'); return; }
    const r = await ctx.act('/api/suite/run', { suite: name, setup }, { what: `run ${name}` });
    if (r.ok) toast(`${name} started`, 'ok');
  }

  // --------------------------------------------------------------- cards
  let lastCardsSig = '';
  function renderCards(s) {
    const names = Object.keys(catalog);
    const gates = names.map(n => gate(s, n));
    const sig = JSON.stringify([setup, open, names, gates]);
    if (sig === lastCardsSig) return;
    lastCardsSig = sig;
    if (!names.length) { cards.replaceChildren(h('div', { class: 'empty' }, 'No suites.')); return; }
    cards.replaceChildren(...names.map((n, i) => {
      const ts = catalog[n] || [];
      const tot = ts.reduce((a, t) => a + (t.est_s || 0), 0);
      const prompts = ts.reduce((a, t) => a + (t.prompts || 0), 0);
      const why = gates[i];
      const isOpen = open === n;
      const runB = h('button', { class: 'btn sm primary', type: 'button', disabled: !!why, 'data-tip': why || `Run ${n} (${ts.length} part${ts.length === 1 ? '' : 's'}, about ${fmtS(tot)})` }, icon('play', 16), 'Run');
      runB.addEventListener('click', e => { e.stopPropagation(); run(n); });
      const nd = needs(ts);
      const head = h('div', { class: 'sc-head' },
        h('div', { class: 'sc-name' }, n),
        h('div', { class: 'sc-meta mono' }, `${ts.length} part${ts.length === 1 ? '' : 's'} · ~${fmtS(tot)}`, prompts ? h('span', { class: 'sc-ask', 'data-tip': `${prompts} time${prompts === 1 ? '' : 's'} it asks you to do something` }, icon('hand', 12), prompts) : null),
        runB);
      const needEl = h('div', { class: 'sc-needs' }, h('b', {}, 'Needs '), nd.join(' · ') || '-');
      const detail = isOpen ? h('div', { class: 'sc-detail' },
        ...ts.map(t => h('div', { class: 'sc-test', 'data-tip': t.purpose || '' },
          h('span', { class: 'mono k' }, t.key), h('span', { class: 't' }, t.title), h('span', { class: 'mono e' }, fmtS(t.est_s)))),
        ts.length && ts[0].max_depth_mm != null ? h('div', { class: 'sc-lim mono' }, `in ≤ ${Math.max(...ts.map(t => t.max_depth_mm))} mm · out ≤ ${Math.max(...ts.map(t => t.max_away_mm))} mm · side ≤ ${Math.max(...ts.map(t => t.max_lateral_mm))} mm`) : null) : null;
      const card = h('div', { class: `suite${isOpen ? ' open' : ''}`, role: 'button', tabindex: 0 }, head, needEl, detail);
      card.addEventListener('click', () => { open = isOpen ? null : n; localStorage.setItem('twin.suite', open || ''); lastCardsSig = ''; renderCards(ctx.getState()); });
      return card;
    }));
  }
  function lockSetup() {
    const running = !!(((ctx.getState().bench || {}).suite || {}).running);
    [...setupRow.children].forEach(b => { b.disabled = running; });
  }

  // --------------------------------------------------------------- running + results summary
  let lastRunSig = '';
  function renderRun(s) {
    const su = (s.bench && s.bench.suite) || {};
    const running = !!su.running;
    const res = su.results || [];
    const sig = JSON.stringify([running, su.suite, su.test, su.step, su.steps, su.msg, su.hold && su.hold.label, res.map(r => [r.key, r.ok])]);
    if (sig === lastRunSig) { updateHold(su); return; }
    lastRunSig = sig;
    if (!running && !su.suite) { runHost.replaceChildren(); return; }
    const test = running && su.test ? (catalog[su.suite] || []).find(t => t.key === su.test) : null;
    const frac = su.steps ? su.step / su.steps : 0;
    const allTests = catalog[su.suite] || [];
    const doneKeys = new Map(res.map(r => [r.key, r.ok]));
    const dots = allTests.length ? h('div', { class: 'run-dots' }, ...allTests.map(t => {
      const st = doneKeys.has(t.key) ? (doneKeys.get(t.key) ? 'ok' : 'bad') : t.key === su.test && running ? 'now' : '';
      return h('span', { class: `rd ${st}`, 'data-tip': `${t.key}: ${t.title}` });
    })) : null;
    const stopB = h('button', { class: 'btn sm danger', type: 'button', 'data-tip': 'STOP: stops the suite and the machine (feed hold + reset). Re-arm afterwards.' }, icon('stop', 16), 'Stop');
    stopB.addEventListener('click', () => ctx.stop('tests Stop button on twin'));
    const holdEl = h('div', { class: 'run-hold', hidden: true });
    runHost.replaceChildren(h('div', { class: `runcard${running ? ' on' : ''}` },
      h('div', { class: 'rc-top' },
        h('span', { class: `rc-st ${running ? 'on' : res.length && res.every(r => r.ok) ? 'ok' : 'bad'}` }, running ? 'RUNNING' : su.msg === 'suite finished' ? 'FINISHED' : 'STOPPED'),
        h('b', {}, su.suite || ''), h('span', { class: 'grow' }), running ? stopB : null),
      running ? h('div', { class: 'rc-test' }, h('span', { class: 'mono' }, su.test || '…'), test ? h('span', { class: 'muted' }, ` ${test.title}`) : null) : null,
      running ? h('div', { class: 'prog' }, h('i', { style: { width: `${Math.round(frac * 100)}%` } })) : null,
      h('div', { class: 'rc-msg' }, running ? `step ${su.step}/${su.steps} · ${su.msg || ''}` : (su.msg || '')),
      holdEl, dots));
    updateHold(su);
  }
  function updateHold(su) {
    const el = runHost.querySelector('.run-hold');
    if (!el) return;
    const hd = su.hold;
    el.hidden = !hd;
    if (hd) el.replaceChildren(icon('clock', 16), h('span', {}, hd.label), h('b', { class: 'mono' }, `${(+hd.left_s).toFixed(1)} s`));
  }

  // --------------------------------------------------------------- operator prompt
  let promptKey = null;
  function renderPrompt(s) {
    const p = s.bench && s.bench.prompt;
    const key = p ? JSON.stringify([p.text, p.field, p.since]) : null;
    if (key === promptKey) return;
    promptKey = key;
    ws.toggle('tests').classList.toggle('attn', !!p);
    if (!p) { promptHost.replaceChildren(); return; }
    if (!ws.isShown('tests')) ws.show('tests', true); // a suite is waiting: never leave it unseen
    const input = p.field ? h('input', { class: 'text-in mono', type: 'text', inputmode: 'decimal', placeholder: p.field, autocomplete: 'off', spellcheck: 'false' }) : null;
    const go = h('button', { class: 'btn primary', type: 'button' }, icon(p.field ? 'check' : 'play', 18), p.field ? 'Send' : 'Continue');
    const err = h('div', { class: 'pr-err' });
    async function send() {
      let value = null;
      if (input) {
        const t = input.value.trim().replace(',', '.').replace('−', '-');
        if (t === '' || !Number.isFinite(Number(t))) { err.textContent = 'Type a number first'; input.focus(); return; }
        value = Number(t);
      }
      go.disabled = true;
      const r = await ctx.post('/api/prompt', { value });
      go.disabled = false;
      if (!r.ok) { err.textContent = r.error; return; }
      err.textContent = '';
      promptHost.classList.add('sent');
    }
    go.addEventListener('click', send);
    if (input) input.addEventListener('keydown', e => { e.stopPropagation(); if (e.key === 'Enter') send(); }); // keys stay in the field (Esc here does not STOP: the red button does)
    promptHost.classList.remove('sent');
    promptHost.replaceChildren(h('div', { class: 'promptcard', role: 'alertdialog', 'aria-label': 'The test is waiting for you' },
      h('div', { class: 'pr-h' }, icon('hand', 18), 'WAITING FOR YOU', h('span', { class: 'grow' }), h('span', { class: 'mono muted' }, (s.bench.suite || {}).test || '')),
      h('div', { class: 'pr-text' }, p.text),
      h('div', { class: 'pr-act' }, input ? h('label', { class: 'pr-in' }, input, p.unit ? h('span', { class: 'mono muted' }, p.unit) : null) : null, go),
      err));
    (input || go).focus({ preventScroll: true });
    promptHost.scrollIntoView({ block: 'nearest' });
  }

  function update(s, ch) {
    if (!ch.includes('bench') && !ch.includes('link')) return;
    renderPrompt(s);
    renderRun(s);
    renderCards(s);
    lockSetup();
    const su = (s.bench && s.bench.suite) || {};
    ws.sub('tests').textContent = su.running ? `${su.suite} · ${su.test || ''}` : setup;
  }
  loadSetups();
  return { update };
}
