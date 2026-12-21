// Setup, Cut and Check: the shop-floor steps. Setup is a guided list (material, space, stock on
// the twin, clamps -> re-plan, tool, zero, post + load the job); Cut reuses Control's job runner
// UI (gate chain, air cut first, real cut with the router tick and hold-to-confirm, feed hold,
// override, abort) beside the live twin; Check measures only the features marked fit / tolerance
// and sends the result against the prediction to the machine's profile history.
import { h, icon, fmt } from '../core/dom.js';
import { button, stepper, field } from '../ui/components.js';
import { toast } from '../ui/overlay.js';
import * as C from '../core/commands.js';
import { runTask, taskBar } from '../ws/tasks.js';
import { stockFrame } from '../ws/doc.js';
import { fmtTol } from '../ws/units.js';
import { SETUP_ITEMS as ITEMS, setupProgress, checkRows, ownProgram } from './flow_logic.js';
import { playerView } from '../ui/player.js';
import { emptyState } from '../ws/mfg_sim.js';
import { isHaas } from '../ws/control_haas.js';
import { haasCut } from './job_haas.js';

export function setupStep(app, job) {
  let emitting = null;
  const items = () => (job.doc().job.setup && job.doc().job.setup.items) || {};
  const tick = (k, v = true) => {
    job.setJob(`setup: ${k}`, j => { const it = { ...((j.setup || {}).items || {}), [k]: v }; return { ...j, setup: { ...(j.setup || {}), items: it, done: ITEMS.every(([x]) => it[x]) } }; });
    if (v) job.log('setup', `${(ITEMS.find(x => x[0] === k) || [k, k])[1]} done`);
    job.paint();
  };
  const tw = () => app.getState().twin || {};

  function body(k) {
    const doc = job.doc();
    const st = doc.setups[0].stock;
    if (k === 'material') {
      const fr = stockFrame(doc.setups[0]);
      return h('div', { class: 'row wrap' }, h('span', {}, `Needs a blank of at least ${fmt(fr.x, 1)} × ${fmt(fr.y, 1)} × ${fmt(fr.z, 2)} mm.`),
        st.mode === 'model' ? field('Margin each side', stepper({ value: st.sides || 0, step: 1, min: 0, max: 100, unit: 'mm', digits: 1, label: 'Margin each side', width: '110px',
          onChange: v => { job.edit('stock margin', d => Object.freeze({ ...d, setups: d.setups.map((s, i) => (i ? s : { ...s, stock: { ...s.stock, sides: v } })) })); job.stale('part'); } })) : null,
        button('My blank is at least this', { icon: 'check', onClick: () => tick('material') }));
    }
    if (k === 'space') return h('div', { class: 'row wrap' }, button('Jog in Control', { icon: 'control', onClick: () => app.setTab('control') }), button('It fits', { icon: 'check', onClick: () => tick('space') }));
    if (k === 'stock') return h('div', { class: 'row wrap' }, h('span', { class: 'note' }, tw().work_zero && tw().work_zero.every(v => v != null) ? 'Drawn at your work zero.' : 'Drawn at the bed centre until work zero is set.'), button('Looks right', { icon: 'check', onClick: () => tick('stock') }));
    if (k === 'clamps') {
      const fx = app.getState().fixtures || {};
      const warn = (fx.warnings || []).length;
      return h('div', { class: 'row wrap' },
        h('span', { class: `note ${warn ? 'bad' : ''}` }, fx.clamps ? `${(fx.clamps.clamps || []).length} clamps seen by the camera${warn ? `, ${warn} in the way` : ''}.` : 'No camera clamp estimate on this server: check by eye.'),
        button('Show the camera', { icon: 'camera', onClick: () => { app.setTab('control'); C.run('studio.control.camera'); } }),
        warn ? button('Re-plan around them', { icon: 'solve', kind: 'primary', onClick: () => { job.stale('part'); job.go('plan'); } }) : null,
        button('Clamped clear of the cut', { icon: 'check', onClick: () => tick('clamps') }));
    }
    if (k === 'tool') {
      const p = job.doc().job.plan;
      const res = p && app.views.job.planResults()[p.alt];
      const tools = res ? [...new Set(Object.values(res.choices || {}).filter(Boolean).map(c => c.tool))] : [];
      return h('div', { class: 'row wrap' }, h('span', {}, tools.length ? `Tools: ${tools.map(t => `T${t}`).join(', ')} (first: T${tools[0]})` : 'Plan again to see which tool goes in first.'),
        button('Tool is in', { icon: 'check', onClick: () => tick('tool') }));
    }
    if (k === 'zero') {
      const wz = tw().work_zero;
      const set = wz && wz.every(v => v != null);
      return h('div', { class: 'row wrap' }, h('span', { class: `note ${set ? 'ok' : ''}` }, set ? `Work zero set (machine ${wz.map(v => fmt(v, 2)).join(', ')}).` : 'Work zero not set.'),
        button('Jog in Control', { icon: 'control', onClick: () => app.setTab('control') }),
        button('Zero X Y here', { icon: 'zero', onClick: () => app.act('/api/workzero/set', { axes: 'xy' }, { what: 'zero XY', okMsg: 'Work zero X Y set here' }) }),
        button('Zero Z here', { icon: 'zeroz', onClick: () => app.act('/api/workzero/set', { axes: 'z' }, { what: 'zero Z', okMsg: 'Work zero Z set here' }) }),
        button('Zero is right', { icon: 'check', disabled: set ? '' : 'Set work zero first', onClick: () => tick('zero') }));
    }
    if (k === 'post') {
      const p = job.doc().job.plan;
      const res = p && app.views.job.planResults()[p.alt];
      if (emitting) return taskBar(emitting.t, { label: 'Writing the job', onCancel: () => emitting.ctl && emitting.ctl.cancel() });
      const posted = job.doc().job.setup && job.doc().job.setup.job_id;
      // the plan's moves live only while Studio is open: say so and offer the way back, never a grey button alone
      if (!res) return h('div', { class: 'row wrap' }, h('span', { class: 'note' }, posted ? 'The job is written. To write it again, plan it again first: Studio keeps the plan\'s moves only while it is open.' : 'Studio was restarted since this plan was made, so its moves are gone. Plan again (the same choices come back), then write the job.'),
        button('Plan again', { icon: 'solve', kind: posted ? '' : 'primary', onClick: () => job.go('plan') }));
      return h('div', { class: 'row wrap' }, posted ? h('span', { class: 'note ok' }, 'Written and loaded in Control.') : null,
        button(posted ? 'Write it again' : 'Write and load the job', { icon: 'nc', kind: posted ? '' : 'primary', onClick: () => post(res) }));
    }
    return null;
  }
  async function post(res) {
    // onUpdate runs once inside runTask before it returns, so ctl is filled in afterwards
    const box = { ctl: null, t: null };
    emitting = box;
    box.ctl = runTask(app, '/api/intent/emit', { plan: res, name: job.name() }, { onUpdate: t => { box.t = t; job.paint(); } });
    const ctl = box.ctl;
    const r = await ctl.promise;
    emitting = null;
    if (!r.ok) { toast(r.error, 'bad', { title: 'Write the job' }); job.paint(); return; }
    const id = ((r.data && r.data.job_ids) || [])[0];
    if (!id) { toast('The server wrote the job but did not say its id', 'warn'); job.paint(); return; }
    const l = await app.act('/api/job/load', { id }, { what: 'load job', okMsg: `Loaded ${id}` });
    if (l.ok) {
      job.setJob('setup: job loaded', j => ({ ...j, setup: { ...(j.setup || {}), job_id: id } }));
      tick('post');
    }
  }

  return {
    view: 'split',
    render() {
      const it = items();
      const pr = setupProgress(job.doc().job.setup);
      placeStock();
      return h('div', { class: 'setupview' }, h('h3', {}, `Set up the machine · ${pr.done} of ${pr.total}`),
        h('ol', { class: 'setuplist' }, ITEMS.map(([k, label, hint]) => h('li', { class: it[k] ? 'done' : '', 'data-item': k },
          h('div', { class: 'row between' }, h('b', {}, it[k] ? '✓ ' : '', label), it[k] ? h('button', { class: 'linkbtn', type: 'button', onclick: () => tick(k, false) }, 'undo') : null),
          h('div', { class: 'note' }, hint), it[k] ? null : body(k)))),
        pr.complete ? button('Go to Cut', { icon: 'cut', kind: 'primary', onClick: () => job.go('cut') }) : null);
    },
    enter() {},
    leave() { app.scene.setStock(null, null); },
    update(s, ch) { if (ch.includes('fixtures') || ch.includes('twin')) placeStock(); },
    drawing() { return {}; },
  };
  function placeStock() {
    if (!job.doc()) return;
    const st = stockFrame(job.doc().setups[0]);
    const wz = tw().work_zero;
    const z = wz && wz.every(v => v != null) ? wz : [-app.travel.X / 2 - st.x / 2, -app.travel.Y / 2 - st.y / 2, -app.travel.Z + 20];
    app.scene.setStock({ x: st.x, y: st.y, z: st.z }, z);
  }
}

export function cutStep(app, job) {
  const run = () => app.views.control.run;
  const hc = haasCut(app, job);
  const onHaas = () => isHaas(app, job.doc().machine);   // a Haas: save the program for the machine
  let sig = '', pv = null;
  const js = () => app.getState().jobStatus || {};
  const own = () => ownProgram(job.doc().job, js());
  /** the job's own program only (C6): another program loaded in Control is not this job's cut */
  function narration() {
    const j = js(), o = own(), t = app.getState().twin || {};
    if (!o.id) return 'This job has no program yet: Setup writes it and loads it.';
    if (!o.mine) return j.running ? `Control is running another program (${o.other}). This job's program can load when it ends.`
      : o.other ? `Control has another program loaded (${o.other}). Load this job's program to cut it.` : 'This job\'s program is not loaded in Control.';
    const cut = job.doc().job.cut || {};
    if (j.running) {
      // the numbers live once, in the progress line under the card (C8: no second copy here)
      const mode = (j.progress || {}).mode === 'real' ? 'real cut' : 'air cut';
      return t.state === 'Hold' ? `The ${mode} is held: Resume, or press Space.` : `The ${mode} is running. Space holds it; Esc stops the machine.`;
    }
    if (cut.real_done) return 'The real cut is done. Take the part off, then check it.';
    if (j.air_done) return 'Air cut done at this zero. Turn the router on at speed, tick the box, then hold to start the real cut.';
    return 'Loaded. Play the path through to its end below, then run the air cut: it traces the whole job above the stock.';
  }
  function player() {
    // one player view for the step, kept between paints (C18): the same track Control previews
    if (!pv) pv = playerView(app.player, { empty: 'The path appears here once work zero is set.' });
    return pv;
  }
  return {
    view: 'split',
    render() {
      if (onHaas()) return hc.render();
      const j = js(), o = own();
      const head = [h('h3', {}, 'Cut'), h('p', { class: 'lead narr' }, narration())];
      if (!o.id) return h('div', { class: 'cutview' }, ...head, h('div', { class: 'row' }, button('Go to Setup', { icon: 'setup', kind: 'primary', onClick: () => job.go('setup') })));
      if (!o.mine) return h('div', { class: 'cutview' }, ...head,
        button('Load this job\'s program', { icon: 'job', kind: 'primary', disabled: j.running ? 'Control is running another program' : '', onClick: () => app.act('/api/job/load', { id: o.id }, { what: 'load job', okMsg: 'Loaded this job\'s program' }) }));
      const cut = job.doc().job.cut || {};
      return h('div', { class: 'cutview' }, ...head, h('div', { class: 'cutplayer' }, player()),
        run().jobBody(), app.views.control.resumeCard(), run().liveControls(),
        h('div', { class: 'row' }, button('Finished: the part is off the machine', { icon: 'check', disabled: j.running ? 'still running' : cut.real_done || cut.done ? '' : 'Run the real cut first', onClick: () => {
          job.setJob('cut done', jj => ({ ...jj, cut: { ...(jj.cut || {}), done: true, at: new Date().toISOString(), job_id: (jj.setup || {}).job_id }, stale: (jj.stale || []).filter(x => x !== 'cut') }));
          job.log('cut', 'cut finished');
          job.go('check');
        } })));
    },
    enter() {},
    update(s, ch) {
      if (onHaas()) return;
      if (!ch.some(k => ['jobStatus', 'twin', 'bench'].includes(k))) return;
      if (own().mine) run().refreshJobPath();
      const n = JSON.stringify([run().liveSig(), run().uiSig(), app.views.control.toolsSig(), own(), (s.jobStatus || {}).check, (s.jobStatus || {}).air_done, (s.jobStatus || {}).previewed, ((s.jobStatus || {}).progress || {}).state, !!(s.jobStatus || {}).running]);
      if (n !== sig) { sig = n; job.paint(); } else {
        run().patchLive();
        const el = document.querySelector('.cutview .narr');
        if (el) el.textContent = narration();
      }
    },
    drawing() { return !onHaas() && own().mine ? app.views.control.drawing() : {}; },
    leave() { if (app.player.track && app.player.track.kind === 'job') app.player.clear(); },
  };
}

export function checkStep(app, job) {
  const meas = new Map();
  async function submit(rows) {
    const doc = job.doc();
    const r = await app.post(`/api/studio/machines/${doc.machine}/check`, { job: job.name(), title: doc.name, features: rows });
    if (!r.ok) { toast(r.error, 'bad', { title: 'Check' }); return; }
    job.setJob('check submitted', j => ({ ...j, check: { submitted: true, at: new Date().toISOString(), rows } }));
    job.log('check', `${rows.filter(x => x.ok).length} of ${rows.length} in tolerance`);
    toast('Sent to the machine\'s history: the next plans learn from it.', 'ok', { title: 'Check' });
    job.paint();
  }
  return {
    view: 'center',
    render() {
      const doc = job.doc();
      const fs = doc.setups[0].features.filter(f => ['fit', 'tolerance'].includes(f.matters));
      const done = doc.job.check && doc.job.check.submitted;
      const all = doc.setups[0].features;
      if (!fs.length) return h('div', { class: 'checkview' }, emptyState('measure', 'Nothing to measure',
        h('div', { class: 'note' }, all.length ? `Check measures only the features marked Fit or Tolerance. This part's ${all.length === 1 ? 'feature is' : `${all.length} features are`} all cosmetic (${all.slice(0, 4).map(f => f.name).join(', ')}${all.length > 4 ? ' …' : ''}).` : 'The part has no features yet.'),
        button('Mark what matters', { icon: 'measure', kind: 'primary', onClick: () => job.go('part') })));
      const p = doc.job.plan;
      const res = p && app.views.job.planResults()[p.alt];
      const rows = checkRows(fs, res && res.choices, meas);
      return h('div', { class: 'checkview' }, h('h3', {}, 'Check what matters'),
        h('p', { class: 'lead' }, 'Measure only these. The result goes to the machine\'s history next to what the plan predicted.'),
        h('table', { class: 'kvt' }, h('tr', {}, ...['Feature', 'Size', 'Nominal', 'Tolerance', 'Predicted', 'Measured', 'Result'].map(x => h('th', {}, x))),
          rows.map(r => h('tr', {}, h('td', {}, r.feature), h('td', {}, r.what), h('td', { class: 'n mono' }, fmt(r.nominal_mm, 3)), h('td', { class: 'n mono' }, `±${fmtTol(r.tolerance_mm)}`),
            h('td', { class: 'n mono' }, r.predicted_error_mm == null ? '-' : `±${fmtTol(r.predicted_error_mm)}`),
            h('td', {}, done ? fmt(r.measured_mm, 3) : stepper({ value: r.measured_mm, step: 0.01, min: 0, max: 5000, unit: 'mm', digits: 3, label: `${r.feature} measured`, onChange: v => { meas.set(r.id, v); job.paint(); } })),
            h('td', { class: r.ok == null ? '' : r.ok ? 'ok' : 'bad' }, r.ok == null ? '' : `${r.ok ? 'in' : 'OUT'} (${fmtTol(r.error_mm, undefined, { sign: true })})`)))),
        done ? h('div', { class: 'note ok' }, 'Sent to the machine\'s history.') : button('Send to the machine\'s profile', { icon: 'send', kind: 'primary', disabled: rows.every(r => r.measured_mm != null) ? '' : 'Measure every feature first', onClick: () => submit(rows) }));
    },
  };
}
