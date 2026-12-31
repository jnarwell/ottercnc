// The Machine tab's inspector: the machine card (Connect, Unlock, Home, Re-arm), the motion
// switch (Continuous / Step / Sequence, from the reference), and under the jog pad the parts
// the old pages had: work zero (XY, Z, and Z a set distance below here for paper), saved
// positions (save, go to, delete) and demos. Go-to and demos are server plans (preview, then
// run by id), the same path as a sequence.
import { $, $$, svgIcon, esc, fmt3, message } from './ui.js';
import { h, confirmDialog } from './dom.js';
import { bedRows } from './bed.js';

const MODES = [['continuous', 'Continuous'], ['step', 'Step'], ['sequence', 'Sequence']];

export function createMachineTab(ctx, jog, sequence) {
  let open = { bed: true, ...JSON.parse(localStorage.getItem('twin.open.v1') || '{"zero":true,"pos":true,"demo":false,"speed":false}') };
  let paper = Number(localStorage.getItem('twin.paper')) || 0.1;
  let lastCard = '', lastPlan = '', lastBed = '';

  function cardHTML() {
    const tw = ctx.getState().twin || {}, link = ctx.getState().link;
    const conn = !!tw.connected, tripped = tw.tripped, alarm = tw.state === 'Alarm';
    let why = '', bad = false;
    if (link !== 'ok') { why = 'The server is not answering.'; bad = true; }
    else if (!conn) why = 'Not connected to the controller.';
    else if (tripped) { why = `Stopped: ${tripped}. Re-arm, then Home.`; bad = true; }
    else if (alarm) why = `Alarm${tw.alarm ? `: ${tw.alarm}` : ''}. Home (or Unlock to jog near here).`;
    else if (!tw.homed) why = 'Not homed: jogs stay within 150 mm of where you connected; plans need homing.';
    else why = `Homed. Box X ${fmt3(tw.box.lo[0])}..${fmt3(tw.box.hi[0])} · Y ${fmt3(tw.box.lo[1])}..${fmt3(tw.box.hi[1])} · Z ${fmt3(tw.box.lo[2])}..${fmt3(tw.box.hi[2])}`;
    const b = (id, label, ic, hot, show = true, dis = false) => (show ? `<button id="${id}" class="${hot ? 'hot' : ''}" ${dis ? 'disabled' : ''}>${svgIcon(ic)}${label}</button>` : '');
    return `<div class="mcard"><div class="row">` +
      b('mConnect', conn ? 'Disconnect' : 'Connect', 'plug', !conn, true, !!(conn && tw.busy)) +
      b('mUnlock', 'Unlock', 'unlock', false, conn && alarm && !tripped) +
      b('mHome', 'Home', 'home', conn && !tw.homed && !tripped, conn, !!tripped || !!tw.busy) +
      b('mRearm', 'Re-arm', 'rearm', true, conn && !!tripped) +
      `</div><div class="why ${bad ? 'bad' : ''}">${esc(why)}</div>` +
      (conn ? `<div class="why ${tw.limits && tw.limits.known === false ? 'bad' : ''}">${esc(speedText(tw.limits))}</div>` : '') + '</div>';
  }

  /** the server's speed limits right now (twin state .limits), one line */
  function speedText(L) {
    if (!L) return '';
    if (!L.known) return `Speed limits unknown: ${L.error || 'motion refused'}`;
    const m = L.machine || {};
    return `Speed limits XY ${L.plan_feed_xy} · Z ${L.plan_feed_z} mm/min (machine ${m.X}/${m.Y}/${m.Z}, ${L.source})` +
      (L.session ? ` · session limit` : '') + (L.homed ? '' : ` · not homed: jog ${L.jog_feed_xy} (Z ${L.jog_feed_z})`);
  }

  function speedHTML() {
    const L = (ctx.getState().twin || {}).limits || {}, se = L.session || {};
    return `<details class="sub" data-k="speed" ${open.speed ? 'open' : ''}><summary>Speed limit <small class="muted">${L.session ? `session XY ${se.xy} · Z ${se.z}` : "the machine's own"}</small></summary><div class="body">` +
      `<small class="hint">A lower limit for this session: jobs, jogs and planned moves. Never above the machine's own (from its $$ at connect). Instrument approaches, probing and homing keep their own slow caps.</small>` +
      `<div class="grid2"><label class="field">XY<span class="fieldBox"><input type="number" id="slXY" min="1" step="100" value="${se.xy ?? ''}" placeholder="${(L.machine || {}).X ?? ''}"><small>mm/min</small></span></label>` +
      `<label class="field">Z<span class="fieldBox"><input type="number" id="slZ" min="1" step="50" value="${se.z ?? ''}" placeholder="${(L.machine || {}).Z ?? ''}"><small>mm/min</small></span></label></div>` +
      `<div class="grid2"><button class="secondary" id="slSet">Set limit</button><button class="secondary" id="slClear">Machine's own</button></div></div></details>`;
  }

  function zeroHTML() {
    const tw = ctx.getState().twin || {};
    const z = tw.work_zero || [null, null, null];
    return `<details class="sub" data-k="zero" ${open.zero ? 'open' : ''}><summary>Work zero <small class="muted">held by the server, not written to Grbl</small></summary><div class="body">` +
      `<div class="facts">${['X', 'Y', 'Z'].map((a, i) => `<div class="fact"><span>${a}</span><b>${fmt3(z[i])}</b></div>`).join('')}</div>` +
      `<div class="grid2"><button class="secondary" id="zXY">${svgIcon('zero')}Zero XY here</button><button class="secondary" id="zZ">${svgIcon('zero')}Zero Z here</button></div>` +
      `<div class="zrow"><label class="field">Z zero below here (paper, shim)<span class="fieldBox"><input type="number" id="zOff" value="${paper}" min="0" max="5" step="0.01"><small>mm</small></span></label>` +
      `<button class="secondary" id="zZoff" title="Work Z = the current Z minus this. Needs homing.">Set Z</button></div>` +
      `<div class="zrestore"><span title="Put back the last work zero set (after a STOP/Abort reset and a re-home). Z only holds if the same tool is still in.">Restore last zero</span>` +
      ['xy', 'z', 'xyz'].map(a => `<button class="chip" data-zrestore="${a}" ${restoreBlocker() ? 'disabled' : ''} title="${esc(restoreBlocker() || `Restore the last ${a.toUpperCase()} work zero set`)}">${a.toUpperCase()}</button>`).join('') +
      '</div></div></details>';
  }

  /** as jog.html's Restore last zero: connected, homed and nothing running (the server checks again) */
  function restoreBlocker() {
    const s = ctx.getState(), tw = s.twin || {}, su = ((s.bench || {}).suite) || {};
    if (!tw.connected) return 'Not connected';
    if (tw.tripped) return 'Stopped: re-arm and home first';
    if (!tw.homed) return 'Needs homing first';
    if (tw.busy || tw.motion || su.running) return 'Something is running';
    return '';
  }

  function posHTML() {
    const ps = ctx.getState().positions;
    return `<details class="sub" data-k="pos" ${open.pos ? 'open' : ''}><summary>Positions <small class="muted">${ps.length} saved</small></summary><div class="body">` +
      `<div class="zrow"><span class="fieldBox"><input id="posName" maxlength="40" placeholder="Name this position" style="font-family:inherit"></span><button class="secondary" id="posSave">${svgIcon('pin')}Save here</button></div>` +
      `<div class="poslist">${ps.map((p, i) => `<div class="posrow"><b title="${esc(p.name)}">${esc(p.name)}</b><small>${p.mpos.map(v => (+v).toFixed(1)).join(' ')}</small>` +
        `<button class="go" data-goto="${i}" title="Plan a move there: preview, then run">Go to</button><button data-delpos="${i}" title="Delete">${svgIcon('trash')}</button></div>`).join('') ||
        '<div class="empty">None yet. Home, move to a place, name it, Save here.</div>'}</div></div></details>`;
  }

  /** On the bed: stock, usable area (with Save-corner chips), estimated clamps (bed.js) */
  function bedHTML() {
    const rows = bedRows(ctx.getState().fixtures);
    const body = rows.map(r => `<div class="bedRow ${r.empty ? 'unknown' : ''}" data-bed="${r.k}"><span>${esc(r.label)}</span>` +
      `<div><b title="${esc(r.why || r.tip || '')}">${esc(r.text)}</b>${r.warn ? `<small class="bedWarn">${svgIcon('warning')}${esc(r.warn)}</small>` : ''}` +
      (r.k === 'area' ? `<div class="chips">${[1, 2].map(n => `<button class="chip" data-corner="${n}" title="Save the current position as 'area corner ${n}' (the tool centre at one corner of the usable area)">${svgIcon('pin')}Corner ${n} here</button>`).join('')}</div>` : '') +
      (r.k === 'clamps' ? '<small class="muted">Estimated from the camera: check by eye before cutting.</small>' : '') +
      '</div></div>').join('');
    return `<details class="sub" data-k="bed" ${open.bed ? 'open' : ''}><summary>On the bed <small class="muted">stock, usable area, clamps</small></summary><div class="body bed">${body}</div></details>`;
  }

  function demoHTML() {
    const ds = ctx.getState().demos;
    return `<details class="sub" data-k="demo" ${open.demo ? 'open' : ''}><summary>Demos <small class="muted">${ds.length}</small></summary><div class="body"><div class="demos">` +
      (ds.map(d => `<div class="demo"><b>${esc(d.title)}</b><small>${esc(d.desc || '')}</small><button data-demo="${esc(d.id)}" title="Plan it here and play it in the twin; Run on the machine after watching it to the end">Preview</button></div>`).join('') ||
        '<div class="empty">No demos from the server.</div>') + '</div></div></details>';
  }

  function planHTML() {
    const plan = ctx.getState().plan;
    if (!plan || plan.source === 'sequence') return '';
    const why = ctx.plans.blocker(plan);
    return `<div class="planbox ${plan.ok ? '' : 'bad'}"><div class="row between"><h3>${esc(plan.title)}</h3><button class="tiny" id="planClose" aria-label="Discard plan">${svgIcon('close')}</button></div>` +
      (plan.ok ? `<div class="fact"><span>${plan.path.length - 1} moves</span><b>~${plan.est_s ?? '?'} s</b></div>` : `<div class="why">${esc(plan.why.join(' · '))}</div>`) +
      (plan.clamp_warnings || []).map(w => `<div class="clampWarn">${svgIcon('warning')}<span>${esc(w.text)}. Check the clamps before Run.</span></div>`).join('') +
      `<div class="grid2"><button class="secondary" id="planPlay" ${plan.ok ? '' : 'disabled'}>${svgIcon('replay')}Run in Twin</button><button class="primary" id="planRun" ${why ? 'disabled' : ''}>${svgIcon('play')}Run</button></div>` +
      `<small class="hint">${esc(plan.ok ? why || 'Watched: ready to run on the machine.' : 'Refused by the server.')}</small></div>`;
  }

  function render() {
    const host = $('insMachine');
    const motion = ctx.getState().motion;
    $('inspector').className = motion === 'sequence' ? 'program' : 'manual';
    host.innerHTML = `<div class="switch motionSwitch" role="group" aria-label="Motion mode">${MODES.map(([k, l]) => `<button data-motion="${k}" aria-pressed="${motion === k}">${l}</button>`).join('')}</div>` +
      `<div id="mcardHost">${cardHTML()}</div>` +
      (motion === 'sequence' ? '<div id="seqHost" class="seqHost"></div>' : `${jog.html(motion === 'step')}<div id="planHost">${planHTML()}</div>${zeroHTML()}<div id="bedHost">${bedHTML()}</div>${speedHTML()}${posHTML()}${demoHTML()}`);
    lastCard = cardHTML();
    lastPlan = planHTML();
    lastBed = motion === 'sequence' ? '' : bedHTML();
    for (const b of $$('[data-motion]')) b.onclick = () => setMotion(b.dataset.motion);
    bindCard();
    if (motion === 'sequence') sequence.render();
    else { jog.bind(); bindLower(); ctx.refreshPins(); }
  }

  function setMotion(m) {
    if (m === ctx.getState().motion) return;
    jog.stop();
    sequence.leave();
    ctx.set({ motion: m });
    localStorage.setItem('twin.motion', m);
    render();
  }

  function bindCard() {
    const tw = ctx.getState().twin || {};
    const on = (id, fn) => { const el = $(id); if (el) el.onclick = fn; };
    on('mConnect', () => ctx.act(tw.connected ? '/api/disconnect' : '/api/connect', {}, { what: tw.connected ? 'disconnect' : 'connect' }));
    on('mUnlock', () => ctx.act('/api/unlock', {}, { what: 'unlock' }));
    on('mHome', async () => { // the old page's check before homing: the machine moves to a corner
      let items = ['Path clear', 'Hand near STOP']; // this machine's checklist (GET /api/machines)
      try { const ms = await (await fetch('/api/machines')).json(); if (ms[0] && Array.isArray(ms[0].home_checklist) && ms[0].home_checklist.length) items = ms[0].home_checklist; } catch (e) { /* keep the generic list */ }
      const ok = await confirmDialog({
        title: 'Home?',
        body: [h('div', {}, 'Z goes up first, then X and Y run to the back-right corner.'), h('ul', {}, ...items.map(t => h('li', {}, t)))],
        ok: 'Home', okIcon: 'home',
      });
      if (ok) ctx.act('/api/home', {}, { what: 'home', okMsg: 'Homing' });
    });
    on('mRearm', () => ctx.act('/api/rearm', {}, { what: 're-arm', okMsg: 'Re-armed: home before cutting' }));
  }

  function bindLower() {
    for (const d of $$('details.sub')) d.ontoggle = () => { open = { ...open, [d.dataset.k]: d.open }; localStorage.setItem('twin.open.v1', JSON.stringify(open)); };
    $('zXY').onclick = () => ctx.act('/api/workzero/set', { axes: 'xy' }, { what: 'work zero XY', okMsg: 'Work zero XY set here' });
    $('zZ').onclick = () => ctx.act('/api/workzero/set', { axes: 'z' }, { what: 'work zero Z', okMsg: 'Work zero Z set here' });
    for (const b of $$('[data-zrestore]')) {
      const ax = b.dataset.zrestore;
      b.onclick = () => ctx.act('/api/workzero/restore', { axes: ax }, { what: `restore work zero ${ax.toUpperCase()}`, okMsg: `Last work zero ${ax.toUpperCase()} restored` });
    }
    $('zOff').onchange = e => { paper = Math.max(0, Math.min(5, +e.target.value || 0)); e.target.value = paper; localStorage.setItem('twin.paper', String(paper)); };
    $('zZoff').onclick = () => {
      const m = (ctx.getState().twin || {}).mpos;
      if (!m) { message('Not connected'); return; }
      const mpos = [m[0], m[1], Math.round((m[2] - paper) * 1000) / 1000];
      ctx.act('/api/workzero/set', { axes: 'z', mpos }, { what: `work zero Z ${paper} mm below`, okMsg: `Work Z = ${paper} mm below here` });
    };
    $('slSet').onclick = () => {
      const v = id => ($(id).value === '' ? null : +$(id).value);
      ctx.act('/api/speed/limit', { xy: v('slXY'), z: v('slZ') }, { what: 'speed limit', okMsg: 'Session speed limit set' });
    };
    $('slClear').onclick = () => {
      $('slXY').value = ''; $('slZ').value = '';
      ctx.act('/api/speed/limit', { clear: true }, { what: 'speed limit', okMsg: "Machine's own speed limits" });
    };
    $('posSave').onclick = async () => {
      const name = $('posName').value.trim();
      if (!name) { $('posName').focus(); message('Name the position first'); return; }
      const r = await ctx.act('/api/positions/save', { name }, { what: 'save position', okMsg: `Saved "${name}"` });
      if (r.ok) { $('posName').value = ''; ctx.refreshPositions(); }
    };
    $('posName').onkeydown = e => { if (e.key === 'Enter') $('posSave').click(); };
    for (const b of $$('[data-goto]')) b.onclick = () => goTo(ctx.getState().positions[+b.dataset.goto]);
    for (const b of $$('[data-delpos]')) {
      b.onclick = async () => {
        const p = ctx.getState().positions[+b.dataset.delpos];
        if (b.dataset.confirm !== 'yes') { b.dataset.confirm = 'yes'; b.textContent = 'Delete?'; return; }
        const r = await ctx.act('/api/positions/delete', { name: p.name }, { what: 'delete position' });
        if (r.ok) ctx.refreshPositions();
      };
    }
    for (const b of $$('[data-demo]')) {
      b.onclick = async () => {
        const d = ctx.getState().demos.find(x => x.id === b.dataset.demo);
        b.blur(); // Space then plays / pauses the preview instead of pressing Preview again
        await ctx.plans.request({ path: '/api/demo/plan', body: { id: d.id }, title: d.title, source: 'demo' });
        previewShown();
      };
    }
    bindPlan();
    bindBed();
  }

  function bindBed() {
    const d = $$('details[data-k=bed]')[0];
    if (d) d.ontoggle = () => { open = { ...open, bed: d.open }; localStorage.setItem('twin.open.v1', JSON.stringify(open)); };
    for (const b of $$('[data-corner]')) {
      b.onclick = async () => {
        const name = `area corner ${b.dataset.corner}`;
        const had = ctx.getState().positions.some(p => p.name === name);
        if (had && b.dataset.confirm !== 'yes') { b.dataset.confirm = 'yes'; b.textContent = `Replace corner ${b.dataset.corner}?`; return; }
        const r = await ctx.act('/api/positions/save', { name }, { what: `save ${name}`, okMsg: `Saved "${name}"` });
        if (r.ok) ctx.refreshPositions();
      };
    }
  }

  async function goTo(p) {
    if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
    await ctx.plans.request({ path: '/api/move/plan', body: { target: { x: p.mpos[0], y: p.mpos[1], z: p.mpos[2] }, frame: 'machine' }, title: `Go to ${p.name}`, source: 'goto' });
    previewShown();
  }

  /** after a demo / Go to plan: play it in the twin and bring its card (Run in Twin, Run) into view */
  function previewShown() {
    update(['plan']);
    const card = $('planHost') && $('planHost').firstElementChild;
    if (card) card.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    if (ctx.getState().plan && ctx.getState().plan.ok) ctx.transport.play();
  }

  function bindPlan() {
    const on = (id, fn) => { const el = $(id); if (el) el.onclick = fn; };
    on('planClose', () => ctx.plans.clear());
    on('planPlay', () => ctx.transport.restart(1));
    on('planRun', () => ctx.plans.run());
  }

  /** Cheap refresh on state changes: only the card, the plan box and the zero facts. */
  function update(changed) {
    if (ctx.getState().mode !== 'machine') return;
    if (changed.includes('positions') || changed.includes('demos')) { render(); return; }
    if (ctx.getState().motion === 'sequence') sequence.updateFooter();
    const card = $('mcardHost');
    if (card) {
      const html = cardHTML();
      if (html !== lastCard) { card.innerHTML = html; lastCard = html; bindCard(); }
    }
    const bh = $('bedHost');
    if (bh && (changed.includes('fixtures') || changed.includes('positions'))) {
      const html = bedHTML();
      if (html !== lastBed) { bh.innerHTML = html; lastBed = html; bindBed(); }
    }
    const ph = $('planHost');
    if (ph) {
      const html = planHTML();
      if (html !== lastPlan) { ph.innerHTML = html; lastPlan = html; bindPlan(); }
    }
    if (changed.includes('twin')) jog.refreshLimits();
    if (changed.includes('twin') && $('zXY')) {
      const z = (ctx.getState().twin || {}).work_zero || [null, null, null];
      $$('details[data-k=zero] .facts b').forEach((b, i) => { b.textContent = fmt3(z[i]); });
    }
    if (changed.includes('twin') || changed.includes('bench')) {
      const why = restoreBlocker();
      for (const b of $$('[data-zrestore]')) { b.disabled = !!why; b.title = why || `Restore the last ${b.dataset.zrestore.toUpperCase()} work zero set`; }
    }
  }

  return { render, update, goTo, setMotion };
}
