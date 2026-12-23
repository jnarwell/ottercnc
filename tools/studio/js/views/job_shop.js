// Setup, Cut and Check: the shop-floor steps. Setup is a guided list (material, space, stock on
// the twin, clamps -> re-plan, tool, zero, post + load the job); Cut reuses Control's job runner
// UI (gate chain, air cut first, real cut with the router tick and hold-to-confirm, feed hold,
// override, abort) beside the live twin; Check measures only the features marked fit / tolerance
// and sends the result against the prediction to the machine's profile history.
import { h, icon, fmt } from '../core/dom.js';
import { button, field, picker } from '../ui/components.js';
import { toast } from '../ui/overlay.js';
import * as C from '../core/commands.js';
import { runTask, taskBar } from '../ws/tasks.js';
import { stockFrame } from '../ws/doc.js';
import { fmtTol, sizeText, lenText } from '../ws/units.js';
import { SETUP_ITEMS, HAAS_SETUP_ITEMS, setupProgress, checkRows, ownProgram, reachProblems, checkBlocked, toolsInOrder, toolWords, cutPlan, programStale, pauseWords, stepStates } from './flow_logic.js';
import { lenStepper } from './part_edit.js';
import { playerView } from '../ui/player.js';
import { emptyState } from '../ws/mfg_sim.js';
import { isHaas } from '../ws/control_haas.js';
import { haasCut } from './job_haas.js';
import { plainError } from '../core/humane.js';
import { UNDER, HOLD, THROUGH, SHEETS, SHEET_INTO, PARALLEL_W, PARALLEL_H, STACK_VERSION, stackOf, stackWords, stackBoxes } from '../ws/stack.js';

const fmtLenU = (mm, u) => (u === 'in' ? (mm / 25.4).toFixed(4) : fmt(mm, 2));

export function setupStep(app, job) {
  let emitting = null, zeroSig = null, haasCtl = null;
  const onHaas = () => isHaas(app, job.doc().machine);   // jog, tools and offsets happen at the control
  const ITEMS_ = () => (onHaas() ? HAAS_SETUP_ITEMS : SETUP_ITEMS);
  const items = () => (job.doc().job.setup && job.doc().job.setup.items) || {};
  const tick = (k, v = true) => {
    // every item ticked again after a change: the setup is redone, so it is no longer stale
    job.setJob(`setup: ${k}`, j => { const it = { ...((j.setup || {}).items || {}), [k]: v }; const done = ITEMS_().every(([x]) => it[x]);
      return { ...j, setup: { ...(j.setup || {}), items: it, done }, stale: done ? (j.stale || []).filter(x => x !== 'setup') : j.stale }; });
    if (v) job.log('setup', `${(ITEMS_().find(x => x[0] === k) || [k, k])[1]} done`);
    job.paint();
  };
  const tw = () => app.getState().twin || {};
  /** the Haas's own work offset, as read from the control (machines/<id>/control.json) */
  function haasOffset() {
    const mid = job.doc().machine;
    if (!haasCtl || haasCtl.id !== mid) {
      haasCtl = { id: mid, data: null };
      app.get(`/api/haas/${mid}/control`).then(r => { if (haasCtl.id === mid) { haasCtl.data = r.ok ? r.data : {}; job.paint(); } });
    }
    return haasCtl.data;
  }

  // ---------------------------------------------------------------- what is under and around the stock
  let kindInfo = null;   // GET /api/intent/stack for the job's machine: {machine, machine_kind, rules}
  function machineKind() {
    const mid = job.doc().machine;
    if (!kindInfo || kindInfo.machine !== mid) {
      kindInfo = { machine: mid, machine_kind: onHaas() ? 'mill' : null, rules: {} };
      if (!app.mock) app.get(`/api/intent/stack?machine=${encodeURIComponent(mid)}`).then(r => { if (r.ok && kindInfo.machine === mid) { kindInfo = r.data; job.paint(); placeStock(); } });
    }
    return kindInfo.machine_kind || 'router';
  }
  const frame0 = () => stockFrame(job.doc().setups[0]);
  const curStack = () => stackOf(job.doc().setups[0], machineKind(), frame0());
  function setStack(label, fn) {
    const { stack } = curStack();
    const { legacy: _l, ...base } = stack;
    const next = { ...fn(JSON.parse(JSON.stringify(base))), version: STACK_VERSION };
    job.edit(`stack: ${label}`, d => Object.freeze({ ...d, setups: d.setups.map((s, i) => (i ? s : { ...s, stack: next })) }));
    // the plan was made for the stack it had: plan again (Setup says so at the top)
    if (job.doc().job.plan) job.stale('part');
    job.paint();
    placeStock();
  }
  /** the 3D view turned to the stock and what is under and around it */
  function lookAtStack() {
    const at = onTable() ? tableStockAt() : stockAt();
    if (!at || !app.scene.frameBox) return;
    const { fr, z, boxes } = at;
    const xs = [0, fr.x, ...boxes.flatMap(b => [b.x0, b.x1])], ys = [0, fr.y, ...boxes.flatMap(b => [b.y0, b.y1])], zz = [0, -fr.z, ...boxes.flatMap(b => [b.z0, b.z1])];
    app.scene.frameBox([z[0] + Math.min(...xs), z[1] + Math.min(...ys), z[2] + Math.min(...zz)], [z[0] + Math.max(...xs), z[1] + Math.max(...ys), z[2] + Math.max(...zz)], [0.5, -1.2, 1.3]);
  }
  const num = (v, label, onChange, opt = {}) => lenStepper(app, { value: v, step: opt.step || 0.5, min: opt.min ?? 0, max: opt.max ?? 500, digits: 2, label, width: opt.width || '96px', onChange });
  function stackBody() {
    const fx = job.doc().setups[0].fixture;
    if (fx && !fx.refused) return fixtureBody(fx);
    const kind = machineKind();
    const { stack: s, legacy, auto } = curStack();
    const fr = frame0();
    const items = arr => arr.map(([value, label, sub]) => ({ value, label, sub }));
    const rows = [];
    rows.push(h('div', { class: 'stackrow' },
      field('Under the stock', picker({ items: items(UNDER), value: s.under, label: 'Under the stock', width: '190px', onChange: v => setStack(`under ${v}`, x => {
        const y = { ...x, under: v };
        if (v === 'parallels' && !(y.parallels || []).length) { const w = Math.min(PARALLEL_W, fr.y / 4); y.parallels = [{ y0: 0, y1: +w.toFixed(3), height_mm: PARALLEL_H }, { y0: +(fr.y - w).toFixed(3), y1: +fr.y.toFixed(3), height_mm: PARALLEL_H }]; }
        if (v === 'sheet') y.layer = { material: 'mdf', thickness_mm: (x.layer && x.layer.thickness_mm) || null, ...(x.under === 'sheet' ? x.layer : {}) };
        if (v === 'parallels' && x.hold === 'clamps') y.hold = 'vise';
        return y;
      }) })),
      field('Held by', picker({ items: items(HOLD), value: s.hold, label: 'Held by', width: '130px', onChange: v => setStack(`held by ${v}`, x => ({ ...x, hold: v, above_jaws_mm: x.above_jaws_mm ?? 0 })) }))));
    const lay = s.layer || {};
    if (s.under === 'sheet') {
      rows.push(h('div', { class: 'stackrow' },
        field('Sheet', picker({ items: items(SHEETS), value: lay.material || 'mdf', label: 'Sheet material', width: '120px', onChange: v => setStack('sheet material', x => ({ ...x, layer: { ...(x.layer || {}), material: v } })) })),
        field('Sheet thickness', num(lay.thickness_mm ?? null, 'Sheet thickness', v => setStack('sheet thickness', x => ({ ...x, layer: { ...(x.layer || {}), thickness_mm: v } })), { min: 0.5 })),
        field('Cut into it', num(s.into_mm ?? SHEET_INTO, 'Cut into the sheet', v => setStack('cut into the sheet', x => ({ ...x, into_mm: v })), { step: 0.1, min: 0.05, max: 25 }))));
      if (!lay.thickness_mm) rows.push(h('div', { class: 'note bad' }, "Give the sheet's thickness: the plan needs it to keep the cut inside the sheet."));
    }
    if (s.under === 'spoilboard') {
      rows.push(h('div', { class: 'stackrow' },
        field('Through-cuts', picker({ items: items(THROUGH), value: s.through || 'skin', label: 'Through-cuts', width: '150px', onChange: v => setStack(`through-cuts ${v}`, x => ({ ...x, through: v })) })),
        field('Spoilboard', num(lay.thickness_mm ?? null, 'Spoilboard thickness', v => setStack('spoilboard thickness', x => ({ ...x, layer: { ...(x.layer || {}), thickness_mm: v } })), { min: 0.5 }))));
    }
    if (s.under === 'plate') rows.push(h('div', { class: 'stackrow' }, field('Plate thickness', num(lay.thickness_mm ?? null, 'Plate thickness', v => setStack('plate thickness', x => ({ ...x, layer: { ...(x.layer || {}), thickness_mm: v } })), { min: 0.5 }))));
    if (s.under === 'parallels') {
      (s.parallels || []).forEach((p, i) => rows.push(h('div', { class: 'stackrow', 'data-par': i },
        h('span', { class: 'fl' }, `Parallel ${i + 1}`),
        field('Y from', num(p.y0, `Parallel ${i + 1} Y from`, v => setStack('parallel', x => ({ ...x, parallels: x.parallels.map((q, j) => (j === i ? { ...q, y0: v, y1: Math.max(q.y1, v + 0.5) } : q)) })), { min: -50, max: fr.y + 50, width: '84px' })),
        field('to', num(p.y1, `Parallel ${i + 1} Y to`, v => setStack('parallel', x => ({ ...x, parallels: x.parallels.map((q, j) => (j === i ? { ...q, y1: v } : q)) })), { min: -50, max: fr.y + 50, width: '84px' })),
        field('Height', num(p.height_mm, `Parallel ${i + 1} height`, v => setStack('parallel', x => ({ ...x, parallels: x.parallels.map((q, j) => (j === i ? { ...q, height_mm: v } : q)) })), { min: 1, max: 300, width: '84px' })),
        (s.parallels || []).length > 1 ? h('button', { class: 'linkbtn', type: 'button', onclick: () => setStack('parallel removed', x => ({ ...x, parallels: x.parallels.filter((_, j) => j !== i) })) }, 'remove') : null)));
      rows.push(h('div', { class: 'row' }, h('button', { class: 'linkbtn', type: 'button', onclick: () => setStack('parallel added', x => ({ ...x, parallels: [...(x.parallels || []), { y0: +(fr.y / 2 - PARALLEL_W / 2).toFixed(2), y1: +(fr.y / 2 + PARALLEL_W / 2).toFixed(2), height_mm: PARALLEL_H }] })) }, '+ parallel'),
        h('span', { class: 'note' }, "Y from the stock's front face; each runs the stock's length.")));
    }
    if (s.hold === 'vise') rows.push(h('div', { class: 'stackrow' }, field('Stock above the jaws', num(s.above_jaws_mm ?? 0, 'Stock above the jaws', v => setStack('stock above the jaws', x => ({ ...x, above_jaws_mm: v })), { min: 0, max: Math.max(1, fr.z) })),
      h('span', { class: 'note' }, 'Jaws on the front and back faces. 0 means the jaws reach the stock top: nothing may cut past those faces.')));
    // clamps and screws on or beside the stock: the plan keeps every move off them
    (s.around || []).forEach((a, i) => rows.push(h('div', { class: 'stackrow', 'data-around': i }, h('span', { class: 'fl' }, `${a.kind === 'screw' ? 'Screw' : 'Clamp'} ${s.around.slice(0, i + 1).filter(q => q.kind === a.kind).length}`),
      ...['X from', 'Y from', 'X to', 'Y to'].map((lab, k) => field(lab, num(a.rect[k], `${a.kind} ${i + 1} ${lab}`, v => setStack(`${a.kind} moved`, x => ({ ...x, around: x.around.map((q, j) => (j === i ? { ...q, rect: q.rect.map((r, kk) => (kk === k ? v : r)) } : q)) })), { min: -500, max: 2000, width: '78px' }))),
      h('button', { class: 'linkbtn', type: 'button', onclick: () => setStack(`${a.kind} removed`, x => ({ ...x, around: x.around.filter((_, j) => j !== i) })) }, 'remove'))));
    const addAround = k => setStack(`${k} added`, x => ({ ...x, around: [...(x.around || []), { kind: k, rect: nextAround(k, (x.around || []).filter(q => q.kind === k).length) }] }));
    // a new clamp or screw does not land on the last one: clamps go left, right, front, back of the stock; screws at its corners
    function nextAround(k, n) {
      const r = k === 'screw'
        ? [[-8, -8, -2, -2], [fr.x + 2, -8, fr.x + 8, -2], [-8, fr.y + 2, -2, fr.y + 8], [fr.x + 2, fr.y + 2, fr.x + 8, fr.y + 8]][n % 4]
        : [[-30, fr.y / 2 - 10, -2, fr.y / 2 + 10], [fr.x + 2, fr.y / 2 - 10, fr.x + 30, fr.y / 2 + 10], [fr.x / 2 - 10, -30, fr.x / 2 + 10, -2], [fr.x / 2 - 10, fr.y + 2, fr.x / 2 + 10, fr.y + 30]][n % 4];
      return r.map(v => +v.toFixed(1));
    }
    rows.push(h('div', { class: 'row' }, h('button', { class: 'linkbtn', type: 'button', onclick: () => addAround('clamp') }, '+ clamp'), h('button', { class: 'linkbtn', type: 'button', onclick: () => addAround('screw') }, '+ screw'),
      h('span', { class: 'note' }, "From the stock's front-left corner. No move of the plan crosses one.")));
    const said = legacy && kind === 'mill' ? 'Not described yet: the plan cuts 0.25 mm below the stock everywhere and does not check parallels. Change anything here to plan with this stack.'
      : legacy ? 'Read as a bare spoilboard, the default for a router.' : auto ? `The default for a ${kind}. Change anything to make it yours.` : '';
    const refused = fx && fx.refused;   // no fixture could hold this setup: say why above the stack it falls back to
    return h('div', { class: 'col stackform', style: { gap: '6px' } },
      refused ? h('div', { class: 'note bad', 'data-refused': '' }, `OtterCNC designed no fixture for this setup. ${refused}.`) : null,
      h('div', { class: 'note' }, h('b', {}, stackWords(s)), said ? ` · ${said}` : ''),
      ...rows,
      h('div', { class: 'row wrap' }, button('Show it in 3D', { icon: 'layers', onClick: () => lookAtStack() }), button('This is my setup', { icon: 'check', onClick: () => tick('stack') })));
  }

  /** the Setup list's line for what holds the stock: the fixture's own holding when OtterCNC designed one */
  function holdingHint(hint) {
    const fx = job.doc().setups[0].fixture;
    if (fx && !fx.refused && fx.holding) return `This setup is ${fx.holding}. The plan keeps every cut off the fixture${fx.clamps ? ' and the clamps' : ''}.`;
    return hint;
  }

  /** a setup held by the soft jaws or plate OtterCNC designed: what it is and where each number comes from */
  function fixtureBody(fx) {
    const what = fx.kind === 'plate' ? `a fixture plate (${fx.material === 'mdf' ? 'MDF' : 'aluminium'}, ${fx.blank_mm.join(' x ')} mm)` : `soft jaws (two blanks, ${fx.material})`;
    const sid = job.doc().setups[0].id;
    const opts = (fx.options || []).map(o => ({ value: o.value, label: o.label, tip: o.can ? '' : o.why, disabled: !o.can }));
    const pickRow = opts.length > 1 ? h('div', { class: 'stackrow', 'data-hold': fx.pick || '' }, field('Hold it with',
      picker({ items: opts.filter(o => !o.disabled), value: fx.pick, label: 'Hold it with', width: '280px',
        onChange: v => job.feature({ op: 'hold', setup: sid, pick: v }, `held with ${v}`).then(() => job.paint()) })),
      ...opts.filter(o => o.disabled).map(o => h('span', { class: 'note' }, `${o.label}: ${o.tip}.`))) : null;
    return h('div', { class: 'col stackform', style: { gap: '6px' } },
      h('div', { class: 'note' }, h('b', {}, `Held in ${what}`), ' · OtterCNC designed it from the part as it is after the setups before this one. Cut it first: it is its own setup in the list above.'),
      pickRow,
      h('ul', { class: 'fxlines' }, (fx.lines || []).map(l => h('li', {}, l.text, h('small', {}, l.source)))),
      h('div', { class: 'row wrap' }, button('Show it in 3D', { icon: 'layers', onClick: () => lookAtStack() }), button('This is my setup', { icon: 'check', onClick: () => tick('stack') })));
  }

  function haasBody(k) {
    const p = job.doc().job.plan;
    const res = p && app.views.job.planResults()[p.alt];
    if (k === 'tool') {
      const tools = res ? [...new Set(Object.values(res.choices || {}).filter(Boolean).map(c => c.tool))] : [];
      return h('div', { class: 'row wrap' }, h('span', {}, tools.length ? `Tools: ${tools.join(', ')}. Cut shows the T number each one gets.` : 'Plan the job to see which tools it uses.'),
        button('Tools are loaded', { icon: 'check', onClick: () => tick('tool') }));
    }
    if (k === 'zero') {
      const c = haasOffset();
      const g54 = c && c.work_offsets && c.work_offsets.G54;
      const at = c && c.read_at ? ` (read ${String(c.read_at).slice(0, 16).replace('T', ' ')})` : '';
      return h('div', { class: 'row wrap' },
        h('span', { class: 'note' }, g54 ? `G54 on the control: X${fmt(g54[0], 3)} Y${fmt(g54[1], 3)} Z${fmt(g54[2], 3)} mm${at}.` : 'Set it at the control. OtterCNC reads offsets when it reads the control.'),
        button('Work offset is set', { icon: 'check', onClick: () => tick('zero') }));
    }
    if (k === 'post') return postBody(res, false);
    if (k === 'stack') return stackBody();
    const label = { material: 'My blank is at least this', space: 'It fits', clamps: 'Clear of every cut' }[k];
    // the blank to measure against, in the person's units (haas m16)
    const fr = k === 'material' ? stockFrame(job.doc().setups[0]) : null;
    return label ? h('div', { class: 'row wrap' }, fr ? h('span', {}, `Needs a blank of at least ${sizeText([fr.x, fr.y, fr.z], app.units(), 1)}.`) : null,
      button(label, { icon: 'check', onClick: () => tick(k) })) : null;
  }
  function postBody(res, load) {
    if (emitting) return taskBar(emitting.t, { label: 'Writing the job', onCancel: () => emitting.ctl && emitting.ctl.cancel() });
    const posted = job.doc().job.setup && job.doc().job.setup.job_id;
    const planned = !!job.doc().job.plan;
    // the plan's moves live only while the app is open: say so and offer the way back, never a grey button alone
    if (!res) return h('div', { class: 'row wrap' }, h('span', { class: 'note' }, posted ? 'The job is written. To write it again, plan it again first: OtterCNC keeps the plan\'s moves only while it is open.'
      : planned ? 'OtterCNC was restarted since this plan was made, so its moves are gone. Plan again (the same choices come back), then write the job.' : 'Plan the job first, then write it here.'),
      button(planned ? 'Plan again' : 'Go to Plan', { icon: 'solve', kind: posted ? '' : 'primary', onClick: () => job.go('plan') }));
    return h('div', { class: 'row wrap' }, posted ? h('span', { class: 'note ok' }, load ? 'Written and loaded in Control.' : 'Written. Cut saves it as a program for the control.') : null,
      button(posted ? 'Write it again' : load ? 'Write and load the job' : 'Write the job', { icon: 'nc', kind: posted ? '' : 'primary', onClick: () => post(res, load) }));
  }

  function body(k) {
    if (onHaas()) return haasBody(k);
    const doc = job.doc();
    const st = doc.setups[0].stock;
    if (k === 'material') {
      const fr = stockFrame(doc.setups[0]);
      return h('div', { class: 'row wrap' }, h('span', {}, `Needs a blank of at least ${sizeText([fr.x, fr.y, fr.z], app.units(), 1)}.`),
        st.mode === 'model' ? field('Margin each side', lenStepper(app, { value: st.sides || 0, step: 1, min: 0, max: 100, digits: 1, label: 'Margin each side', width: '110px',
          onChange: v => { job.edit('stock margin', d => Object.freeze({ ...d, setups: d.setups.map((s, i) => (i ? s : { ...s, stock: { ...s.stock, sides: v } })) })); job.stale('part'); } })) : null,
        button('My blank is at least this', { icon: 'check', onClick: () => tick('material') }));
    }
    if (k === 'stack') return stackBody();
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
      const tools = res ? toolsInOrder(res) : [];
      return h('div', { class: 'row wrap' }, h('span', {}, tools.length ? `First: ${toolWords(tools[0])}${tools.length > 1 ? `. Then ${tools.slice(1).map(toolWords).join(', ')}` : ''}.` : 'Plan again to see which tool goes in first.'),
        button('Tool is in', { icon: 'check', onClick: () => tick('tool') }));
    }
    if (k === 'zero') {
      const wz = tw().work_zero;
      const set = wz && wz.every(v => v != null);
      const reach = set ? reach0() : [];
      const u = app.units();
      return h('div', { class: 'col', style: { gap: '6px' } },
        h('div', { class: 'row wrap' }, h('span', { class: `note ${set ? (reach.length ? 'bad' : 'ok') : ''}` }, set ? `Work zero set (machine ${wz.map(v => fmtLenU(v, u)).join(', ')} ${u}).` : 'Work zero not set.'),
          button('Jog in Control', { icon: 'control', onClick: () => app.setTab('control') }),
          button('Zero X Y here', { icon: 'zero', onClick: () => app.act('/api/workzero/set', { axes: 'xy' }, { what: 'Zero X Y', okMsg: 'Work zero X Y set here' }) }),
          button('Zero Z here', { icon: 'zeroz', onClick: () => app.act('/api/workzero/set', { axes: 'z' }, { what: 'Zero Z', okMsg: 'Work zero Z set here' }) }),
          button('Zero is right', { icon: 'check', disabled: !set ? 'Set work zero first' : reach.length ? 'The cut does not fit the machine at this zero' : '', onClick: () => tick('zero') })),
        reach.length ? h('div', { class: 'card warn' }, h('b', {}, 'The cut does not fit the machine at this zero.'), ...reach.map(x => h('div', {}, x)),
          h('div', { class: 'note' }, 'Jog to the stock\'s front-left top corner and set zero there.')) : null,
        set && !tw().box ? h('div', { class: 'note' }, 'Home the machine so OtterCNC can check the cut fits its travel.') : null);
    }
    if (k === 'post') {
      const p = job.doc().job.plan;
      return postBody(p && app.views.job.planResults()[p.alt], true);
    }
    return null;
  }
  async function post(res, load = true) {
    // onUpdate runs once inside runTask before it returns, so ctl is filled in afterwards
    const box = { ctl: null, t: null };
    emitting = box;
    box.ctl = runTask(app, '/api/intent/emit', { plan: res, name: job.name() }, { onUpdate: t => { box.t = t; job.paint(); } });
    const ctl = box.ctl;
    const r = await ctl.promise;
    emitting = null;
    if (!r.ok) { toast(r.error, 'bad', { title: 'Write the job' }); job.paint(); return; }
    // one program per tool, in the plan's cutting order: Cut runs every one, with a tool change between
    const progs = (r.data && r.data.programs) || ((r.data && r.data.job_ids) || []).map(x => ({ id: x }));
    const id = progs.length ? progs[0].id : null;
    if (!id) { toast('The server wrote the job but did not say its id', 'warn'); job.paint(); return; }
    const programs = progs.map(p => ({ id: p.id, tool: p.tool ?? null, tool_name: p.tool_name || null, name: p.name || null }));
    if (!load) {   // a Haas: nothing loads into Control; Cut writes the program for the control
      job.setJob('setup: job written', j => ({ ...j, setup: { ...(j.setup || {}), job_id: id, programs, plan_id: res.plan_id || null } }));
      tick('post');
      return;
    }
    const l = await app.act('/api/job/load', { id }, { what: 'Load the job', okMsg: programs.length > 1 ? `The job is written: ${programs.length} programs, one per tool. The first is loaded in Control.` : 'The job is written and loaded in Control.' });
    if (l.ok) {
      // a new program starts a new cut record: an earlier program's air or real cut is not this one's
      job.setJob('setup: job loaded', j => ({ ...j, setup: { ...(j.setup || {}), job_id: id, programs, plan_id: res.plan_id || null }, cut: null }));
      tick('post');
    }
  }

  return {
    view: 'split',
    render() {
      const it = items();
      const pr = setupProgress(job.doc().job.setup, ITEMS_());
      placeStock();
      const stale = programStale(job.doc());
      return h('div', { class: 'setupview' }, h('h3', {}, `Set up the machine · ${pr.done} of ${pr.total}`),
        stale ? h('div', { class: 'card warn' }, h('div', { class: 'note bad' }, `${stale.why}.`),
          h('div', { class: 'row' }, stale.step === 'plan' ? button('Plan again', { icon: 'solve', kind: 'primary', onClick: () => job.go('plan') })
            : button('Write the job again', { icon: 'nc', kind: 'primary', onClick: () => tick('post', false) }))) : null,
        h('ol', { class: 'setuplist' }, ITEMS_().map(([k, label, hint]) => h('li', { class: it[k] ? 'done' : '', 'data-item': k },
          h('div', { class: 'row between' }, h('b', {}, it[k] ? '✓ ' : '', label), it[k] ? h('button', { class: 'linkbtn', type: 'button', onclick: () => tick(k, false) }, 'undo') : null),
          h('div', { class: 'note' }, k === 'stack' ? holdingHint(hint) : hint), it[k] ? null : body(k)))),
        pr.complete && !stale ? button('Go to Cut', { icon: 'cut', kind: 'primary', onClick: () => job.go('cut') }) : null);
    },
    enter() {},
    leave() { app.scene.setStock(null, null); },
    update(s, ch) {
      if (!(ch.includes('fixtures') || ch.includes('twin'))) return;
      placeStock();
      if (onHaas()) return;
      // zero set or moved, homed or not: the Zero item says so at once
      const t = s.twin || {};
      const zs = JSON.stringify([t.work_zero, t.box]);
      if (zs !== zeroSig) { const first = zeroSig === null; zeroSig = zs; if (!first) job.paint(); }
    },
    drawing() { return {}; },
  };
  /** what keeps the cut from fitting the machine at the current work zero ([] = it fits) */
  function reach0() {
    const doc = job.doc();
    const fr = stockFrame(doc.setups[0]);
    const depth = Math.max(0, ...doc.setups[0].features.map(f => +f.depth || 0));
    return reachProblems(tw().work_zero, fr, tw().box, depth || fr.z, app.units());
  }
  /** where the stock is drawn: {fr (stock frame), z (machine mm of its top front-left corner), boxes (stack)} */
  /** the 3D scene is a VMC (any mill profile, connected to a Haas or not): its work group is the table */
  function onTable() { return !!(app.scene && app.scene.dims && app.scene.dims.kind === 'vmc') && machineKind() === 'mill'; }
  /** a VMC: the stock, its jaws or plate, the parallels and the vise standing on the table. The scene's
   * work group is the table's machine-coordinate frame (twin/js/vmc3d.js) and moves with X and Y, so all of
   * it moves with the table. The control's work offset is not read here (its Z carries the tool length
   * convention): the stock stands at the table's centre, its lowest part on the table top. */
  function tableStockAt() {
    if (!job.doc() || !app.scene || !app.scene.dims || app.scene.dims.kind !== 'vmc') return null;
    const d = app.scene.dims;
    const fr = stockFrame(job.doc().setups[0]);
    const s0 = job.doc().setups[0];
    const { stack } = stackOf(s0, 'mill', fr);
    const fx = s0.fixture && !s0.fixture.refused ? s0.fixture : null;
    const boxes = [...stackBoxes(stack, fr), ...((fx && fx.boxes) || [])];
    const jaws = boxes.filter(b => /jaw/.test(b.name));
    if (stack.hold === 'vise' && jaws.length) boxes.push(viseBody(fr, jaws));
    const bottom = Math.min(-fr.z, ...boxes.map(b => b.z0));
    return { fr, boxes, z: [-d.travel.X / 2 - fr.x / 2, -d.travel.Y / 2 - fr.y / 2, d.deck - bottom] };
  }
  /** the vise under the jaws: Haas 05-0404 (Kurt DX6), haastooling.com/p/05-0404: body 187.73 mm wide (OAW,
   * along X) and 426.97 mm long (BL, along Y, the screw's direction), 110.74 mm overall height less the
   * 44.07 mm jaw height = 66.67 mm from the table to the jaw seat; centred under the jaws */
  function viseBody(fr, jaws) {
    const seat = Math.min(...jaws.map(b => b.z0));
    const cx = fr.x / 2, cy = (Math.min(...jaws.map(b => b.y0)) + Math.max(...jaws.map(b => b.y1))) / 2;
    return { name: 'vise (Haas 05-0404)', x0: cx - 187.73 / 2, y0: cy - 426.97 / 2, x1: cx + 187.73 / 2, y1: cy + 426.97 / 2, z0: seat - 66.67, z1: seat, color: '#3d5a80' };
  }
  function stockAt() {
    if (!job.doc()) return null;
    const fr = stockFrame(job.doc().setups[0]);
    const wz = tw().work_zero;
    const s0 = job.doc().setups[0];
    const { stack } = stackOf(s0, machineKind(), fr);
    // the soft jaws or fixture plate OtterCNC designed for this setup (tools/intent/fixture.py)
    const boxes = [...stackBoxes(stack, fr), ...(((s0.fixture || {}).boxes) || [])];
    // no work zero yet: the stock top 20 mm up, or higher when the stock and what stands under it are taller
    const below = Math.max(fr.z, ...boxes.map(b => -b.z0));
    const z = wz && wz.every(v => v != null) ? wz : [-app.travel.X / 2 - fr.x / 2, -app.travel.Y / 2 - fr.y / 2, -app.travel.Z + Math.max(20, below)];
    return { fr, z, boxes };
  }
  function placeStock() {
    const at = onTable() ? tableStockAt() : stockAt();
    if (!at) return;
    app.scene.setStock({ x: at.fr.x, y: at.fr.y, z: at.fr.z, layers: at.boxes }, at.z);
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
  const narration = () => { const x = narr0(); return x.charAt(0).toUpperCase() + x.slice(1); };
  function narr0() {
    const j = js(), o = own(), t = app.getState().twin || {};
    if (!o.id) return 'This job has no program yet: Setup writes it and loads it.';
    if (!o.mine) return j.running ? `Control is running another program (${o.other}). This job's program can load when it ends.`
      : o.other ? `Control has another program loaded (${o.other}). Load this job's program to cut it.` : 'This job\'s program is not loaded in Control.';
    const cut = job.doc().job.cut || {};
    const cp = cutPlan(job.doc().job), n = cp.list.length;
    const of = n > 1 ? `Program ${cp.index + 1} of ${n}: ` : '';
    if (j.running) {
      // the numbers live once, in the progress line under the card (C8: no second copy here)
      const pr = j.progress || {};
      const mode = pr.mode === 'real' ? 'real cut' : 'air cut';
      if (pr.state === 'paused') return `${of}the ${mode} is waiting for you. Do what the card below says, then press Continue.`;
      return t.state === 'Hold' ? `${of}the ${mode} is held: Resume, or press Space.` : `${of}the ${mode} is running. Space holds it; Esc stops the machine.`;
    }
    if (cp.all) return n > 1 ? `All ${n} programs are cut. Take the part off, then check it.` : 'The real cut is done. Take the part off, then check it.';
    if (cut.real_done && cp.next) {
      const nx = cp.info(cp.next);
      return `${of}cut. Tool change: stop the spindle, put in ${nx.tool != null ? toolWords(nx.tool) : 'the next tool'}, set Z zero on the stock top again, then load program ${cp.list.indexOf(cp.next) + 1}.`;
    }
    if (j.air_done) return `${of}air cut done at this zero. Turn the router on at speed, tick the box, then hold to start the real cut.`;
    return `${of}loaded. Play the path through to its end below, then run the air cut: it traces the whole ${n > 1 ? 'program' : 'job'} above the stock.`;
  }
  function player() {
    // one player view for the step, kept between paints (C18): the same track Control previews.
    // Leaving the step (or Control) clears the player; the job's track comes back when it is
    // shown again, so a STOP, re-arm, home and restored zero never leave the step without a path (beginner N3)
    if (!pv) pv = playerView(app.player, { empty: 'The path appears here once work zero is set.' });
    if (!app.player.track && own().mine && run().jobTrack) run().reloadJobTrack();
    return pv;
  }
  /** the job's programs, one per tool, in cutting order: which are cut, which is loaded, what is next */
  function programList(cp, j) {
    const cur = job.doc().job.setup.job_id;
    const loadNext = async () => {
      const id = cp.next;
      const l = await app.act('/api/job/load', { id }, { what: 'Load the next program', okMsg: `Program ${cp.list.indexOf(id) + 1} of ${cp.list.length} loaded` });
      if (!l.ok) return;
      job.setJob('cut: next program loaded', jj => ({ ...jj, setup: { ...(jj.setup || {}), job_id: id }, cut: { done_ids: cutPlan(jj).done, job_id: id } }));
      job.log('cut', `program ${cp.list.indexOf(id) + 1} of ${cp.list.length} loaded`);
      job.paint();
    };
    const cutCur = cp.done.includes(cur);
    return h('div', { class: 'card' }, h('b', {}, `${cp.list.length} programs, one per tool`),
      h('ol', { class: 'proglist' }, cp.list.map(id => {
        const p = cp.info(id);
        const state = cp.done.includes(id) ? 'cut' : id === cur ? 'loaded' : id === cp.next ? 'next' : 'later';
        return h('li', { class: state, 'data-program': id }, `${p.tool != null ? toolWords(p.tool) : String(id).split('/').pop()}: ${state === 'cut' ? '✓ cut' : state === 'loaded' ? 'loaded now' : state}`);
      })),
      cutCur && cp.next ? button(`Load program ${cp.list.indexOf(cp.next) + 1}: ${cp.info(cp.next).tool != null ? toolWords(cp.info(cp.next).tool) : 'next tool'}`,
        { icon: 'job', kind: 'primary', disabled: j.running ? 'still running' : '', tip: 'After the tool change and a new Z zero', onClick: loadNext }) : null);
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
      const cp = cutPlan(job.doc().job);
      // no path while zero is set: say why (a zero outside the machine's reach, say), not "set zero"
      const t = app.getState().twin || {};
      const zeroSet = Array.isArray(t.work_zero) && t.work_zero.every(v => v != null);
      const why = !app.player.track && zeroSet && run().pathError ? run().pathError() : '';
      const pr = j.progress || {};
      const stale = programStale(job.doc());
      return h('div', { class: 'cutview' }, ...head,
        // an M0 waits for the person: the prompt sits under the words that say so, not below the fold (beginner N6)
        j.running && pr.state === 'paused' ? h('div', { class: 'card warn cutpause' }, h('b', {}, pauseWords(pr.pause, job.doc())),
          h('div', { class: 'row' }, button('Continue', { icon: 'play', kind: 'primary', onClick: () => app.act('/api/job/continue', {}, { what: 'continue' }) }))) : null,
        stale ? h('div', { class: 'card warn' }, h('div', { class: 'note bad' }, `${stale.why}. The program loaded is the old part's.`),
          h('div', { class: 'row' }, button(stale.step === 'plan' ? 'Plan again' : 'Go to Setup', { icon: stale.step === 'plan' ? 'solve' : 'setup', onClick: () => job.go(stale.step) }))) : null,
        cp.list.length > 1 ? programList(cp, j) : null,
        h('div', { class: 'cutplayer' }, player()),
        why ? h('div', { class: 'card warn' }, `No path to show at this work zero: ${plainError(why)}. Go back to Setup and set zero on the stock.`) : null,
        run().jobBody(), app.views.control.resumeCard(), run().liveControls({ pause: false }),
        h('div', { class: 'row' }, button('Finished: the part is off the machine', { icon: 'check', disabled: j.running ? 'still running' : cp.all ? '' : cp.list.length > 1 && cp.done.length ? `Cut every program first: ${cp.done.length} of ${cp.list.length} are cut` : 'Run the real cut first', onClick: () => {
          job.setJob('cut done', jj => ({ ...jj, cut: { ...(jj.cut || {}), done: true, at: new Date().toISOString(), job_id: (jj.setup || {}).job_id }, stale: (jj.stale || []).filter(x => x !== 'cut') }));
          job.log('cut', 'cut finished');
          job.go('check');
        } })));
    },
    enter() { if (!onHaas() && own().mine) run().refreshJobPath(true); },
    update(s, ch) {
      if (onHaas()) return;
      if (!ch.some(k => ['jobStatus', 'twin', 'bench'].includes(k))) return;
      if (own().mine) run().refreshJobPath();
      const n = JSON.stringify([run().liveSig(), run().uiSig(), app.views.control.toolsSig(), own(), (s.jobStatus || {}).check, (s.jobStatus || {}).air_done, (s.jobStatus || {}).previewed, ((s.jobStatus || {}).progress || {}).state, !!(s.jobStatus || {}).running]);
      const paused = (((s.jobStatus || {}).progress || {}).state === 'paused');
      if (n !== sig) { sig = n; job.paint(); if (paused) { const el = document.querySelector('.cutview .cutpause'); if (el) el.scrollIntoView({ block: 'nearest' }); } } else {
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
  // what was typed is kept in the job (doc.job.check.measured), so a reload or a closed tab keeps it
  const typed = () => new Map(Object.entries(((job.doc().job.check || {}).measured) || {}));
  const setMeasured = (id, v) => job.setJob('check: measured', j => {
    const ch = j.check || {};
    const m = { ...(ch.measured || {}) };
    if (v == null) delete m[id]; else m[id] = v;
    return { ...j, check: { ...ch, measured: m } };
  });
  async function submit(rows) {
    const doc = job.doc();
    const why = checkBlocked(doc);
    if (why) { toast(why, 'warn', { title: 'Check' }); job.paint(); return; }
    const r = await app.post(`/api/studio/machines/${doc.machine}/check`, { job: job.name(), title: doc.name, features: rows });
    if (!r.ok) { toast(r.error, 'bad', { title: 'Check' }); return; }
    job.setJob('check submitted', j => ({ ...j, check: { ...(j.check || {}), submitted: true, at: new Date().toISOString(), rows, job_id: (j.cut || {}).job_id || null } }));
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
        h('div', { class: 'note' }, all.length ? `Check measures only the features marked Fit or Tolerance. ${all.length === 1 ? `This part has one feature (${all[0].name}) and it is marked Cosmetic or Don't care.` : `All ${all.length} features of this part are marked Cosmetic or Don't care (${all.slice(0, 4).map(f => f.name).join(', ')}${all.length > 4 ? ' …' : ''}).`}` : 'The part has no features yet.'),
        button('Mark what matters', { icon: 'measure', kind: 'primary', onClick: () => job.go('part') })));
      const p = doc.job.plan;
      const res = p && app.views.job.planResults()[p.alt];
      const rows = checkRows(fs, res && res.choices, typed());
      const blocked = done ? '' : checkBlocked(doc);
      const u = app.units();
      return h('div', { class: 'checkview' }, h('h3', {}, 'Check what matters'),
        h('p', { class: 'lead' }, 'Measure only these. The result goes to the machine\'s history next to what the plan predicted.'),
        blocked ? h('div', { class: 'card warn' }, `${blocked}.`) : null,
        h('table', { class: 'kvt' }, h('tr', {}, ...['Feature', 'Size', 'Nominal', 'Tolerance', 'Predicted', 'Measured', 'Result'].map(x => h('th', {}, x))),
          rows.map(r => h('tr', {}, h('td', {}, r.feature), h('td', {}, r.what), h('td', { class: 'n mono' }, lenText(r.nominal_mm, u, 3)), h('td', { class: 'n mono' }, `±${fmtTol(r.tolerance_mm)}`),
            h('td', { class: 'n mono' }, r.predicted_error_mm == null ? '-' : `±${fmtTol(r.predicted_error_mm)}`),
            h('td', {}, done ? lenText(r.measured_mm, u, 3) : lenStepper(app, { value: r.measured_mm, step: 0.01, min: 0, max: 5000, digits: 3, label: `${r.feature} measured`, onChange: v => { setMeasured(r.id, v); job.paint(); } })),
            h('td', { class: r.ok == null ? '' : r.ok ? 'ok' : 'bad' }, r.ok == null ? '' : `${r.ok ? 'in' : 'OUT'} (${fmtTol(r.error_mm, undefined, { sign: true })})`)))),
        done ? h('div', { class: 'note ok' }, 'Sent to the machine\'s history.') : button('Send to the machine\'s profile', { icon: 'send', kind: 'primary', disabled: blocked || (rows.every(r => r.measured_mm != null) ? '' : 'Measure every feature first'), onClick: () => submit(rows) }));
    },
  };
}
