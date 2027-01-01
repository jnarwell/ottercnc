// Setup, Cut and Check: the shop-floor steps. Setup is a setup assistant (js/flows/job_setup.js:
// one decision per page, the 3D view where it helps, work zero set on the page); Cut reuses Control's job runner
// UI (gate chain, air cut first, real cut with the router tick and hold-to-confirm, feed hold,
// override, abort) beside the live twin; Check measures only the features marked fit / tolerance
// and sends the result against the prediction to the machine's profile history.
import { h, icon, fmt } from '../core/dom.js';
import { button } from '../ui/components.js';
import { toast } from '../ui/overlay.js';
import * as C from '../core/commands.js';
import { runTask } from '../ws/tasks.js';
import { stockFrame, modelBox, outline, blankMargins } from '../ws/doc.js';
import { fmtTol, sizeText, lenText, inchText } from '../ws/units.js';
import { SETUP_ITEMS, HAAS_SETUP_ITEMS, setupProgress, checkRows, ownProgram, reachProblems, checkBlocked, toolsInOrder, toolUses, toolWords, haasToolWords, cutPlan, programStale, pauseWords, stepStates } from './flow_logic.js';
import { lenStepper } from './part_edit.js';
import { playerView } from '../ui/player.js';
import { emptyState } from '../ws/mfg_sim.js';
import { isHaas } from '../ws/control_haas.js';
import { haasCut } from './job_haas.js';
import { plainError } from '../core/humane.js';
import { STACK_VERSION, stackOf, stackWords, stackBoxes } from '../ws/stack.js';
import { openJobSetup, stockLook } from '../flows/job_setup.js';
import { createStopCard, stopNext } from './job_stop.js';

const fmtLenU = (mm, u) => (u === 'in' ? inchText(mm / 25.4) : fmt(mm, 2));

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
  const withBlank = blank => { const s = job.doc().setups[0]; return blank ? { ...s, stock: { ...s.stock, blank } } : s; };
  const frame0 = blank => stockFrame(withBlank(blank));
  const curStack = () => stackOf(job.doc().setups[0], machineKind(), frame0());
  let postErr = '';
  /** write the job (and load it, on a machine OtterCNC drives): true when it is written and ticked */
  async function post(res, load = true) {
    postErr = '';
    // onUpdate runs once inside runTask before it returns, so ctl is filled in afterwards
    const box = { ctl: null, t: null };
    emitting = box;
    // by its id: the server keeps every plan, and a carved sign's is over 10 MB to send back
    box.ctl = runTask(app, '/api/intent/emit', { ...(res.plan_id ? { plan_id: res.plan_id } : { plan: res }), name: job.name() }, { onUpdate: t => { box.t = t; } });
    const r = await box.ctl.promise;
    emitting = null;
    if (!r.ok) { postErr = r.error; job.paint(); return false; }
    if (r.data && r.data.note) toast(r.data.note, 'warn');   // a passive refinement since planning: written as planned
    // one program per tool, in the plan's cutting order: Cut runs every one, with a tool change between
    const progs = (r.data && r.data.programs) || ((r.data && r.data.job_ids) || []).map(x => ({ id: x }));
    const id = progs.length ? progs[0].id : null;
    if (!id) { postErr = 'the job was written but has no id'; job.paint(); return false; }
    const programs = progs.map(p => ({ id: p.id, tool: p.tool ?? null, tool_name: p.tool_name || null, name: p.name || null }));
    if (!load) {   // a Haas: nothing loads into Control; Cut writes the program for the control
      job.setJob('setup: job written', j => ({ ...j, setup: { ...(j.setup || {}), job_id: id, programs, plan_id: res.plan_id || null } }));
      tick('post');
      return true;
    }
    const l = await app.act('/api/job/load', { id }, { what: 'Load the job', quiet: true });
    if (!l.ok) { postErr = l.error || 'the job was written but could not be loaded'; return false; }
    // a new program starts a new cut record: an earlier program's air or real cut is not this one's
    job.setJob('setup: job loaded', j => ({ ...j, setup: { ...(j.setup || {}), job_id: id, programs, plan_id: res.plan_id || null }, cut: null }));
    tick('post');
    return true;
  }

  // ---------------------------------------------------------------- the setup assistant (js/flows/job_setup.js)
  const result = () => { const p = job.doc().job.plan; return p ? app.views.job.planResults()[p.alt] || null : null; };
  const toolList = () => {
    const res = result();
    if (!res) return [];
    return onHaas() ? toolUses(res).map(u => u.tool) : toolsInOrder(res);
  };
  const S = {
    job, haas: onHaas, kind: machineKind, frame: frame0,
    stack: () => curStack().stack,
    applyStack(next) {
      job.edit('stack: set up', d => Object.freeze({ ...d, setups: d.setups.map((s, i) => (i ? s : { ...s, stack: { ...next, version: STACK_VERSION } })) }));
      if (job.doc().job.plan) job.stale('part');   // the plan was made for the stack it had
      placeStock();
    },
    at: (st, blank) => { const a = onTable() ? tableStockAt(st) : stockAt(st, blank); return a ? { ...a, color: stockLook(job.doc().job.material) } : a; },
    // the finished part as drawn: its size and its outlines, from its own front-left corner
    part: () => {
      const s = job.doc().setups[0], b = modelBox(s) || [0, 0, 1, 1];
      return { x: Math.max(1, b[2] - b[0]), y: Math.max(1, b[3] - b[1]), rings: s.features.filter(f => f.kind !== 'face' && !f.suppressed && f.geometry && f.geometry.text == null).flatMap(f => outline(f)).map(pl => pl.map(([x, y]) => [x - b[0], y - b[1]])) };
    },
    // the blank: as the person measured it, else what the plan assumed around the part
    blank: () => { const k = (job.doc().setups[0].stock || {}).blank, f = frame0(); return k ? { ...k } : { x: +f.x.toFixed(3), y: +f.y.toFixed(3), at: 'middle' }; },
    margins: blank => { const s = withBlank(blank), b = modelBox(s) || [0, 0, 1, 1]; return blankMargins(s.stock, b[2] - b[0], b[3] - b[1]); },
    // a hybrid table's T-slots run front to back this far apart (mm), else 0: clamps bolt into those and nowhere else
    slotPitch: () => (app.scene && app.scene.dims && app.scene.dims.slots ? app.scene.dims.slots.pitch : 0),
    result, tools: toolList, post, postWhy: () => postErr,
    // a Haas: what each control tool cuts, in plan order ("T6: Outline"), for the load-the-tools page
    toolUses: () => {
      const names = {};
      for (const s of job.doc().setups) for (const f of s.features) names[f.id] = f.name;
      return toolUses(result(), names);
    },
    // a Haas whose tool table OtterCNC has not read: the pocket the person put each plan tool in, kept on the job
    pockets: () => ({ ...(((job.doc().job || {}).setup || {}).pockets || {}) }),
    setPocket: (tool, n) => job.setJob(`setup: ${tool} in pocket ${n}`, j => ({ ...j, setup: { ...(j.setup || {}), pockets: { ...((j.setup || {}).pockets || {}), [tool]: n } } })),
    tick: k => tick(k), reach: () => reach0(), haasOffset: () => haasOffset(),
    replan: () => job.replan(), planWhy: () => job.planWhy(),
    setBlank: blank => { job.edit('blank size', d => Object.freeze({ ...d, setups: d.setups.map((s, i) => (i ? s : { ...s, stock: { ...s.stock, blank } })) })); job.stale('part'); },
    clampWarn: () => ((app.getState().fixtures || {}).warnings || []).length,
    clampWords: () => {
      const st = curStack().stack, n = (st.around || []).length;
      if (st.hold === 'clamps' && n) return S.slotPitch() ? `Slide the blank until a T-slot runs under each pair of clamps. Bolt ${n > 1 ? `the ${n} clamps` : 'the clamp'} into the slots, the nose${n > 1 ? 's' : ''} on top of the blank.`
        : `${n} clamp${n > 1 ? 's' : ''} where the 3D view shows them, the nose${n > 1 ? 's' : ''} on top of the blank and clear of the cut.`;
      if (st.hold === 'screws' && n) return `${n} screw${n > 1 ? 's' : ''} at the corners the 3D view shows, outside the cut.`;
      return '';
    },
  };
  function open() {
    if (job.lock()) { toast(job.lock(), 'warn', { title: 'Setup' }); return null; }
    if (!result()) { job.go('plan'); return null; }
    if (onHaas()) haasOffset();
    return openJobSetup(app, S);
  }
  // Setup's own page: where the setup stands, and the one button that opens the assistant
  function overview() {
    const doc = job.doc();
    const it = items();
    const pr = setupProgress(doc.job.setup, ITEMS_());
    const stale = programStale(doc);
    const res = result();
    const lock = job.lock();
    const go = (label, kind = 'primary') => button(label, { icon: 'setup', kind, disabled: lock, onClick: () => open() });
    if (!res) {
      const planned = !!doc.job.plan;
      return h('div', { class: 'setupview' }, h('h3', {}, 'Set up the machine'),
        h('p', { class: 'lead' }, planned ? 'OtterCNC was restarted since this plan was made, so its moves are gone. Plan again (the same choices come back), then set it up.' : 'Plan the job first: the setup follows the plan.'),
        button(planned ? 'Plan again' : 'Go to Plan', { icon: 'solve', kind: 'primary', onClick: () => job.go('plan') }));
    }
    const st = curStack().stack;
    const fx = doc.setups[0].fixture;
    const tools = toolList();
    const rows = [
      ['Blank', `${doc.setups[0].stock.blank ? '' : 'at least '}${sizeText([frame0().x, frame0().y, frame0().z], app.units(), 1)}`, it.material],
      ['Under and around', fx && !fx.refused ? `the ${fx.kind === 'plate' ? 'fixture plate' : 'soft jaws'} OtterCNC designed` : stackWords(st), it.stack],
      [onHaas() ? 'Tools' : 'First tool', tools.length ? (onHaas() ? tools.map(k => haasToolWords(k, (doc.job.setup || {}).pockets)).join(', ') : toolWords(tools[0])) : '-', it.tool],
      [onHaas() ? 'Work offset' : 'Work zero', it.zero ? 'set' : 'not set', it.zero],
      ['Program', it.post && stale ? 'written for an earlier plan' : it.post ? (onHaas() ? 'written' : 'written and loaded') : 'not written', it.post && !stale],
    ];
    return h('div', { class: 'setupview' }, h('h3', {}, pr.complete && !stale ? 'The machine is set up' : 'Set up the machine'),
      h('p', { class: 'lead' }, pr.complete && !stale ? (onHaas() ? 'You confirmed everything below at the machine.' : 'Everything below was checked on the machine.') : pr.done ? `${stale ? '' : `${pr.done} of ${pr.total} checked. `}The pages you have answered keep your answers.` : 'One page per decision: the blank, what holds it, the tool, work zero and the program.'),
      stale ? h('div', { class: 'card warn' }, h('div', { class: 'note bad' }, `${stale.why}.`)) : null,
      h('div', { class: 'pg setupsum' }, ...rows.flatMap(([l, v, ok]) => [h('div', { class: 'l' }, ok ? icon('check', 14) : null, l), h('div', { class: 'v' }, v)])),
      h('div', { class: 'row' }, pr.complete && !stale ? [button('Go to Cut', { icon: 'cut', kind: 'primary', onClick: () => job.go('cut') }), go('Set up again', '')]
        : stale && stale.step === 'plan' ? button('Plan again', { icon: 'solve', kind: 'primary', onClick: () => job.go('plan') })
          : go('Set up the machine')));
  }

  return {
    view: 'split',
    placeStock,
    render() { placeStock(); return overview(); },
    open,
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
    const out = reachProblems(tw().work_zero, fr, tw().box, depth || fr.z, app.units());
    // the written program, checked by the server at this zero: its real moves and the air cut
    // (lifted by the air gap) both inside the machine box (the same checks Cut's gates use)
    const js = app.getState().jobStatus || {};
    const c = ownProgram(doc.job, js).mine ? js.check : null;
    if (!out.length && c) {
      if (c.real && !c.real.ok && c.real.error) out.push(`The cut: ${plainError(c.real.error)}.`);
      if (c.air && !c.air.ok && c.air.error) {
        const b = tw().box, over = b && c.air.hi ? c.air.hi[2] - b.hi[2] : null;
        out.push(`The air cut runs ${js.air_mm ?? 10} mm above the cut and leaves the machine's Z travel at this zero.${over > 0 ? ` Set Z zero at least ${lenText(over, app.units(), 1)} lower, or lower the air gap on Cut.` : ` ${plainError(c.air.error)}.`}`);
      }
    }
    return out;
  }
  /** where the stock is drawn: {fr (stock frame), z (machine mm of its top front-left corner), boxes (stack)} */
  /** the 3D scene is a VMC (any mill profile, connected to a Haas or not): its work group is the table */
  function onTable() { return !!(app.scene && app.scene.dims && app.scene.dims.kind === 'vmc') && machineKind() === 'mill'; }
  /** a VMC: the stock, its jaws or plate, the parallels and the vise standing on the table. The scene's
   * work group is the table's machine-coordinate frame (twin/js/vmc3d.js) and moves with X and Y, so all of
   * it moves with the table. The control's work offset is not read here (its Z carries the tool length
   * convention): the stock stands at the table's centre, its lowest part on the table top. */
  function tableStockAt(over = null) {
    if (!job.doc() || !app.scene || !app.scene.dims || app.scene.dims.kind !== 'vmc') return null;
    const d = app.scene.dims;
    const fr = stockFrame(job.doc().setups[0]);
    const s0 = job.doc().setups[0];
    const stack = over || stackOf(s0, 'mill', fr).stack;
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
  function stockAt(over = null, blank = null) {
    if (!job.doc()) return null;
    const fr = frame0(blank);
    const wz = tw().work_zero;
    const s0 = job.doc().setups[0];
    const stack = over || stackOf(s0, machineKind(), fr).stack;
    // the soft jaws or fixture plate OtterCNC designed for this setup (tools/intent/fixture.py)
    // the spoilboard is the machine's own bed, already drawn: a second slab of it under the stock read as a block
    const boxes = [...stackBoxes(stack, fr).filter(b => b.name !== 'spoilboard'), ...(((s0.fixture || {}).boxes) || [])];
    // no work zero yet: it stands on the bed as drawn (a machine with no bed height drawn: its top 20 mm up, or higher when it is taller)
    const deck = app.scene && app.scene.dims && Number.isFinite(app.scene.dims.deck) ? app.scene.dims.deck : null;
    const below = Math.max(fr.z, ...boxes.map(b => -b.z0));
    const slots = (app.scene && app.scene.dims && app.scene.dims.slots) || null;
    // before there is a work zero the blank stands mid-bed, shifted so the clamps meet the table's T-slots
    let mid = -app.travel.X / 2;
    const bar = (stack.around || []).find(a => a.kind === 'clamp');
    if (slots && bar && bar.rect[3] - bar.rect[1] > bar.rect[2] - bar.rect[0]) {
      const at = (bar.rect[0] + bar.rect[2]) / 2 - fr.x / 2;
      mid = slots.x.reduce((a, b) => (Math.abs(b - mid) < Math.abs(a - mid) ? b : a)) - at;
    }
    if (/^shapeoko/.test(((app.scene || {}).dims || {}).model || ((app.scene || {}).dims || {}).id || '')) for (const b of boxes) if (b.name === 'clamp') b.look = 'essential';
    const z = wz && wz.every(v => v != null) ? wz : [mid - fr.x / 2, -app.travel.Y / 2 - fr.y / 2, deck != null ? deck + below : -app.travel.Z + Math.max(20, below)];
    return { fr, z, boxes };
  }
  function placeStock() {
    const at = onTable() ? tableStockAt() : stockAt();
    if (!at) return null;
    app.scene.setStock({ x: at.fr.x, y: at.fr.y, z: at.fr.z, layers: at.boxes, color: at.color || stockLook(job.doc().job.material || job.doc().setups[0].stock.material) }, at.z);
    return at;
  }
}

export function cutStep(app, job) {
  const run = () => app.views.control.run;
  const hc = haasCut(app, job);
  const sc = createStopCard(app, job, run);
  let framed = '';
  let showPlayer = false;   // after the path is watched the player folds away (Watch the path again opens it)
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
    const so = j.stop, nx = sc.active() ? stopNext(so, t) : null;
    if (nx) {
      const what = so.mode === 'real' ? 'real cut' : 'air cut';
      const next = { resume: so.mode === 'real' ? 'Check the tool and the stock, then hold Resume to carry on from there.' : 'Hold Resume to carry on from there.',
        rearm: so.clean ? 'Re-arm, then home: the re-entry is close to the machine\'s travel limit.' : 'Re-arm, then home and restore work zero before resuming.',
        home: 'Home the machine next.', zero: 'Restore work zero next, then resume.', restart: 'Run it again from the beginning.',
        blocked: 'It cannot resume from here yet: see below.', wait: 'Connect the machine first.' }[nx.step];
      return `${of}the ${what} stopped. ${next}`;   // where and whether it kept its position: the card below
    }
    const pr0 = j.progress || {};
    const stopLine = (j.stop && j.stop.line) || pr0.src || null;   // the program's line, not the count sent
    const zeroOk = Array.isArray(t.work_zero) && t.work_zero.every(v => v != null);
    if (pr0.state === 'stopped' && pr0.kind !== 'demo' && t.homed && !t.tripped && !zeroOk) return `${of}stopped${stopLine ? ` at line ${stopLine}` : ''}. Restore work zero below, then run the air cut again.`;
    if (pr0.state === 'stopped' && pr0.kind !== 'demo') {
      const where = stopLine ? ` at line ${stopLine}` : '';
      return t.tripped ? `${of}the ${pr0.mode === 'real' ? 'real cut' : 'air cut'} stopped${where}. Re-arm below, then run the air cut again, or resume at the line it stopped on.`
        : !t.homed ? `${of}the ${pr0.mode === 'real' ? 'real cut' : 'air cut'} stopped${where}. Home below before cutting again.`
          : run().airDone(j) ? `${of}stopped${where}. Hold to start the real cut again, or resume at the line it stopped on.` : `${of}stopped${where}. Run the air cut again first, or resume at the line it stopped on.`;
    }
    if (run().airDone(j)) return `${of}air cut done at this zero. Turn the router on at speed, tick the box, then hold to start the real cut.`;
    if (run().simulated()) return `${of}path watched. Now hold the air cut button: it runs the whole ${n > 1 ? 'program' : 'job'} ${j.air_mm ?? 10} mm above the stock.`;
    return `${of}loaded. Play the path through to its end below (or press End).`;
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
    pose: () => (onHaas() || sc.active() ? null : app.views.control.pose()),
    render() {
      if (onHaas()) return hc.render();
      const j = js(), o = own();
      // the stock where it will be cut, and the view turned to it: once per zero, never over the person's own view
      const at = job.placeStock();
      const key = at ? JSON.stringify([job.name(), at.z, at.fr.x, at.fr.y]) : '';
      if (at && key !== framed) {
        framed = key;
        const room = Math.max(0, 130 - Math.max(at.fr.x, at.fr.y)) / 2 + 10;   // a small part keeps the cutter in the picture
        setTimeout(() => app.scene.frameBox([at.z[0] - room, at.z[1] - room, at.z[2] - at.fr.z], [at.z[0] + at.fr.x + room, at.z[1] + at.fr.y + room, at.z[2] + 45]), 60);
      }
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
      const stopped = sc.active();
      const going = j.running || pr.state === 'running' || pr.state === 'paused';
      // the player is for watching the path: shown while that is the next step, folded away after
      const needPlayer = !stopped && !going && !run().simulated();
      return h('div', { class: 'cutview' }, ...head,
        // an M0 waits for the person: the prompt sits under the words that say so, not below the fold (beginner N6)
        j.running && pr.state === 'paused' ? h('div', { class: 'card warn cutpause' }, h('b', {}, pauseWords(pr.pause, job.doc())),
          h('div', { class: 'row' }, button('Continue', { icon: 'play', kind: 'primary', onClick: () => app.act('/api/job/continue', {}, { what: 'continue' }) }))) : null,
        stale ? h('div', { class: 'card warn' }, h('div', { class: 'note bad' }, `${stale.why}. The program loaded is the old part's.`),
          h('div', { class: 'row' }, button(stale.step === 'plan' ? 'Plan again' : 'Go to Setup', { icon: stale.step === 'plan' ? 'solve' : 'setup', onClick: () => job.go(stale.step) }))) : null,
        // after a STOP or Abort the machine is put right here, without leaving the job for Control
        stopped ? sc.render() : null,
        !stopped && !j.running && t.connected && (t.tripped || !t.homed || (!zeroSet && pr.state === 'stopped')) ? h('div', { class: 'card warn' },
          h('b', {}, t.tripped ? 'Stopped: re-arm before cutting again.' : !t.homed ? 'Home the machine before cutting again.' : 'The stop cleared work zero. Put it back where it was (Z holds only with the same tool in).'),
          h('div', { class: 'row' }, t.tripped ? button('Re-arm', { icon: 'rearm', kind: 'primary', onClick: () => C.run('studio.control.rearm') })
            : !t.homed ? button('Home', { icon: 'home', kind: 'primary', onClick: () => C.run('studio.control.home') })
              : button('Restore last work zero', { icon: 'history', kind: 'primary', onClick: () => C.run('studio.control.restorezero') }))) : null,
        cp.list.length > 1 ? programList(cp, j) : null,
        needPlayer || showPlayer ? h('div', { class: 'cutplayer' }, player()) : null,
        why ? h('div', { class: 'card warn' }, `No path to show at this work zero: ${plainError(why)}. Go back to Setup and set zero on the stock.`) : null,
        stopped ? null : run().jobBody({ job: true }),
        // "Resume at line" by hand, only after a run stopped part-way (UX inventory G38): under the stop
        // card for another line than the one it stopped on, or after Start over instead
        !j.running && pr.state === 'stopped' ? app.views.control.resumeCard() : null,
        !needPlayer && !going ? h('div', { class: 'row' }, button(showPlayer ? 'Hide the path player' : 'Watch the path again', { kind: 'ghost', icon: 'simulate', onClick: () => { showPlayer = !showPlayer; job.paint(); } })) : null,
        // Hold, Abort and the feed override, while a run is going or held (css: .cutview .runbar keeps them in sight)
        !t.tripped && (j.running || pr.state === 'running' || pr.state === 'paused' || t.state === 'Hold') ? run().liveControls({ pause: false }) : null,
        // offered once there is something cut; before that the gate chain says what comes first
        !(cp.all || cp.done.length || cut.real_done) ? null : h('div', { class: 'row' }, button('Finished: the part is off the machine', { icon: 'check', disabled: j.running ? 'still running' : cp.all ? '' : cp.list.length > 1 && cp.done.length ? `Cut every program first: ${cp.done.length} of ${cp.list.length} are cut` : 'Run the real cut first', onClick: () => {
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
      const n = JSON.stringify([sc.active() && sc.sig(), (s.jobStatus || {}).carried, !!(s.twin || {}).tripped, !!(s.twin || {}).homed, (s.twin || {}).work_zero, run().liveSig(), run().uiSig(), app.views.control.toolsSig(), own(), (s.jobStatus || {}).check, (s.jobStatus || {}).air_done, (s.jobStatus || {}).previewed, ((s.jobStatus || {}).progress || {}).state, !!(s.jobStatus || {}).running]);
      const paused = (((s.jobStatus || {}).progress || {}).state === 'paused');
      if (n !== sig) { sig = n; job.paint(); if (paused) { const el = document.querySelector('.cutview .cutpause'); if (el) el.scrollIntoView({ block: 'nearest' }); } } else {
        run().patchLive();
        const el = document.querySelector('.cutview .narr');
        if (el) el.textContent = narration();
      }
    },
    drawing() {
      if (onHaas() || !own().mine) return {};
      const d = app.views.control.drawing();
      const m = sc.marker();
      if (!m) return d;
      // the stop: a marker where the machine stood, the path done up to the line it was on
      const jp = run().jobPath;
      let upTo = d.job ? d.job.upTo : 0;
      if (d.job && jp && jp.line_index_map && m.line) { const map = jp.line_index_map; let k = 0; while (k < map.length && map[k] < m.line) k++; upTo = k; }
      return { ...d, ...(d.job ? { job: { ...d.job, upTo, at: null } } : {}), stopMark: { at: m.at, label: m.line ? `STOP · line ${m.line}` : 'STOP' } };
    },
    leave() { framed = ''; app.scene.setStock(null, null); if (app.player.track && app.player.track.kind === 'job') app.player.clear(); },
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
        h('p', { class: 'lead' }, 'Measure only these.'),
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
