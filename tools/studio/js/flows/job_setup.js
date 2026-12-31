// A job's Setup as a setup assistant (js/ui/setup.js): one decision per page, the way a new Mac
// is set up. It replaces the eight-item checklist that scrolled under the job (UX inventory G22 to
// G31). Each page records the same item the checklist did (flow_logic SETUP_ITEMS, or
// HAAS_SETUP_ITEMS on a Haas), so the step boxes, Cut and Check read the setup as before.
//
//   blank      put the blank on the bed (3D: the stock where it will be)
//   under..    what is under the stock and what holds it (choice rows, a field when a size is needed)
//   save       the stack changed: saved, and planned again when there is a plan (run)
//   clamp      hold it down clear of the cut (3D: the clamps where the plan expects them)
//   tool       put in the plan's first tool
//   post       write the job and load it (run), so the zero page can check the program itself
//   connect / home / zero   reach the machine, home it, jog to the corner and set work zero, all on
//              the page (jog pad and zero buttons; the stock, the cut and the air cut checked
//              against the machine's reach at that zero, by the server's own job checks)
//   check      the stock, where work zero puts it, against the real bed (3D with the live tool)
//   review     what was set, with Change
//
// Nothing here moves the machine except the jog pad (Control's own jog: same server paths, same
// refusals) and Home (the same /api/home Control sends, after the same "path clear" confirmation).
// Esc while anything can move is still STOP (the sheet hands it to the app), and the zero page
// carries the app's own STOP button so it is never hidden behind the sheet.
import { runSetup } from '../ui/setup.js';
import { h, icon } from '../core/dom.js';
import * as C from '../core/commands.js';
import { createJog } from '../ws/control_jog.js';
import { UNDER, HOLD, THROUGH, SHEETS, PARALLEL_W, PARALLEL_H, STACK_VERSION, stackWords, stackBoxes } from '../ws/stack.js';
import { MATERIALS } from '../ws/doc.js';
import { sizeText, lenText } from '../ws/units.js';
import { holdArt, hasHoldArt, blankArt } from '../ui/hold_art.js';
import { cutterArt } from '../ui/cutter_art.js';
import { cutterName, cutterSub } from '../ws/toollib.js';
import { toolWords, haasToolWords as haasWords } from '../views/flow_logic.js';

const HOLD_SUB = {
  clamps: 'Toe clamps or hold-downs beside the stock',
  vise: 'Jaws on the front and back faces',
  screws: 'Screws through the stock into the spoilboard',
  tape: 'Double-sided tape under the stock',
  vacuum: 'A vacuum table holds it from below',
};
// a Haas: a vise on parallels or toe clamps on the table (soft jaws are designed by OtterCNC for the
// setup that needs them: intent/fixture.py); no spoilboard, sheet, screws, tape or vacuum
const HAAS_UNDER = ['parallels', 'plate', 'open'];
const HAAS_HOLD = ['vise', 'clamps'];
const HAAS_HOLD_SUB = { clamps: 'Toe clamps on the table, beside the stock', vise: 'Hard jaws on the front and back faces' };
const LAYER_WORD = { sheet: 'sacrificial sheet', spoilboard: 'spoilboard', plate: 'fixture plate' };
const toMm = (v, u) => (v == null ? null : u === 'in' ? +(v * 25.4).toFixed(4) : +v);
const fromMm = (mm, u) => (mm == null ? null : u === 'in' ? +(mm / 25.4).toFixed(4) : +mm);

/** the stack the answers describe, from the one the setup has now (ws/stack.js format) */
export function stackFromAnswers(base, a, fr, unit = 'mm', { margins = null, pitch = 0, moved = false } = {}) {
  const s = JSON.parse(JSON.stringify(base || {}));
  delete s.legacy;
  s.version = STACK_VERSION;
  s.under = a.under || s.under || 'spoilboard';
  s.hold = a.hold || s.hold || 'clamps';
  if (s.under === 'spoilboard') s.through = a.through || s.through || 'skin';
  if (['sheet', 'spoilboard', 'plate'].includes(s.under) && (a.layer != null || s.layer || s.under === 'sheet')) {
    s.layer = { ...(s.layer || {}), thickness_mm: toMm(a.layer, unit) ?? null };
    if (s.under === 'sheet') s.layer.material = a.sheet || s.layer.material || 'mdf';
  }
  if (s.under === 'parallels') {
    const hgt = toMm(a.par_h, unit) ?? PARALLEL_H;
    const w = Math.min(PARALLEL_W, fr.y / 4);
    const pars = (s.parallels || []).length ? s.parallels : [{ y0: 0, y1: +w.toFixed(3) }, { y0: +(fr.y - w).toFixed(3), y1: +fr.y.toFixed(3) }];
    s.parallels = pars.map(p => ({ ...p, height_mm: hgt }));
  }
  if (s.hold === 'vise') s.above_jaws_mm = toMm(a.jaws, unit) ?? 0;
  // clamps at the sides of the stock, screws at its corners (the places the old "+ clamp" used):
  // the count is the answer; places the person set earlier are kept
  const kind = s.hold === 'screws' ? 'screw' : s.hold === 'clamps' ? 'clamp' : null;
  // what holds it is one answer: clamps and screws that no longer hold it go; anything else stays
  const others = (s.around || []).filter(x => x.kind !== 'clamp' && x.kind !== 'screw');
  if (kind) {
    const mine = (s.around || []).filter(x => x.kind === kind);
    let n = Math.max(0, Math.min(4, Math.round(a.count ?? mine.length)));
    if (kind === 'clamp' && pitch && n > 2 && fr.x < pitch + 24) n = 2;   // only one T-slot runs under it
    // another count or another blank: every clamp has a new place, and the ones it had are wrong
    const out = moved || n !== mine.length ? [] : mine;
    for (let i = out.length; i < n; i++) out.push({ kind, rect: aroundAt(kind, i, fr, { margins, pitch, n }) });
    s.around = [...others, ...out];
  } else s.around = others;
  return s;
}
/** a clamp's bar (Carbide's Essential Clamp, estimated from its photo: no drawing is published) and how much
 *  of its nose rests on the stock */
export const CLAMP = { length: 80, width: 20, height: 20, nose: 10 };
/** what the n-th clamp or screw covers, stock mm: the plan keeps every move off it. A clamp lies on top of the
 *  stock's edge, so the box reaches onto the stock; on a table with T-slots it lies along the slot it bolts into. */
export function aroundAt(k, n, fr, { margins = null, pitch = 0, n: count = 2 } = {}) {
  if (k === 'clamp') {
    const m = margins || [0, 0, 0, 0], w = CLAMP.width / 2;
    const nose = side => Math.max(4, Math.min(CLAMP.nose, m[side] - 6.6));   // a 1/4 in cutter still passes between it and the part
    const two = pitch && count > 2 ? pitch / 2 : !pitch && fr.x > 160 && count > 2 ? fr.x / 4 : 0;
    const front = x => [x - w, nose(1) - CLAMP.length, x + w, nose(1)], back = x => [x - w, fr.y - nose(3), x + w, fr.y - nose(3) + CLAMP.length];
    const left = [nose(0) - CLAMP.length, fr.y / 2 - w, nose(0), fr.y / 2 + w], right = [fr.x - nose(2), fr.y / 2 - w, fr.x - nose(2) + CLAMP.length, fr.y / 2 + w];
    const at = pitch || two ? [front(fr.x / 2 - two), back(fr.x / 2 + two), back(fr.x / 2 - two), front(fr.x / 2 + two)] : [left, right, front(fr.x / 2), back(fr.x / 2)];
    return at[n % 4].map(v => +v.toFixed(1));
  }
  const r = [[-8, -8, -2, -2], [fr.x + 2, -8, fr.x + 8, -2], [-8, fr.y + 2, -2, fr.y + 8], [fr.x + 2, fr.y + 2, fr.x + 8, fr.y + 8]][n % 4];
  return r.map(v => +v.toFixed(1));
}
/** the answers the pages start from: what the setup says now */
export function answersFrom(stack, unit = 'mm') {
  const s = stack || {};
  const kind = s.hold === 'screws' ? 'screw' : 'clamp';
  return {
    under: s.under, hold: s.hold, through: s.through || 'skin', sheet: (s.layer || {}).material || 'mdf',
    layer: fromMm((s.layer || {}).thickness_mm ?? null, unit),
    par_h: fromMm(((s.parallels || [])[0] || {}).height_mm ?? PARALLEL_H, unit),
    jaws: fromMm(s.above_jaws_mm ?? 0, unit),
    count: (s.around || []).filter(x => x.kind === kind).length || (s.hold === 'screws' ? 4 : 2),   // held another way until now: clamps start at two, never none
  };
}
/** the parts of a stack the plan reads, to tell whether answers changed it */
const stackKey = s => JSON.stringify([s.under, s.hold, s.through, s.layer && [s.layer.thickness_mm, s.layer.material], (s.parallels || []).map(p => [p.y0, p.y1, p.height_mm]), s.above_jaws_mm, (s.around || []).map(a => [a.kind, a.rect])]);

/**
 * The flow for the job open now. S (from job_shop.js setupStep) knows the job: S.job (the job api),
 * S.haas(), S.kind(), S.frame(), S.stack(), S.applyStack(stack), S.at(stack) -> {fr, z, boxes},
 * S.result() (the chosen plan's result), S.tools() (tools in cutting order), S.post(res, load),
 * S.tick(key), S.reach() (why the cut does not fit at this zero), S.haasOffset(), S.replan(),
 * S.items() (what is ticked), S.blank() / S.setBlank({x, y, at}) and S.margins(blank) (model stock only).
 */
export function jobSetupFlow(app, S) {
  const u = app.units();
  const doc = S.job.doc();
  const s0 = doc.setups[0];
  const haas = S.haas();
  const fx = s0.fixture && !s0.fixture.refused ? s0.fixture : null;
  const base = S.stack();
  let startKey = stackKey(base);   // what the plan was made for; a save moves it
  const tw = () => app.getState().twin || {};
  const sized = !!(s0.stock && s0.stock.mode === 'model' && !haas);   // the person says how big their blank is
  const blank0 = sized ? S.blank() : null;
  const blankOf = st => (sized && st && st.bw != null && st.bd != null && blankChanged(st) ? { x: toMm(st.bw, u), y: toMm(st.bd, u), at: st.bat } : null);
  const fr = st => S.frame(blankOf(st));
  const blankWords = st => sizeText([fr(st).x, fr(st).y, fr(st).z], u, 1);
  const res = S.result();
  const tools = S.tools();
  // a metric margin shown in an inch shop as a round inch value (5 mm reads 0.2, not 0.1969); it is only
  // written back when the person changes it, so the plan keeps the exact value until then
  const niceIn = v => { if (v == null || u !== 'in') return v; const r2 = Math.round(v * 100) / 100; return Math.abs(r2 - v) < 0.004 ? r2 : Math.round(v * 1000) / 1000; };
  const state = { ...answersFrom(base, u), ...(sized ? { bw: niceIn(fromMm(blank0.x, u)), bd: niceIn(fromMm(blank0.y, u)), bat: blank0.at || 'middle' } : {}), fxpick: fx ? fx.pick : null };
  let had = sized ? { bw: state.bw, bd: state.bd, bat: state.bat } : {};
  function blankChanged(st) { return sized && ['bw', 'bd', 'bat'].some(k => st[k] !== had[k]); }
  const current = st => stackFromAnswers(base, st, fr(st), u, { margins: sized ? S.margins(blankOf(st)) : null, pitch: haas ? 0 : S.slotPitch(), moved: blankChanged(st) });
  const changed = st => !fx && stackKey(current(st)) !== startKey;
  const view3d = (opts = {}) => ({ view: (el, ctx) => stockView(el, app, () => S.at(fx ? null : current(ctx.state), blankOf(ctx.state)), opts) });
  const tick = (...ks) => () => ks.forEach(k => S.tick(k));

  const drawn = ([value, title, sub]) => ({ value, title, sub, ...(hasHoldArt(value) ? { art: () => holdArt(value) } : {}) });
  const steps = [];
  // ---------------------------------------------------------------- the blank
  if (sized) {
    const pt = S.part(), up = mm => (u === 'in' ? Math.ceil(mm / 25.4 * 1000) / 1000 : Math.ceil(mm * 10) / 10), max = u === 'in' ? 120 : 3000;
    const visual = mark => ({ view: (el, ctx) => blankView(el, pt, ctx, u, mark, S.margins) });
    steps.push({ id: 'blankw', title: 'How wide is your blank?', line: `Measure the piece you will clamp down, left to right. The part is ${lenText(pt.x, u, 1)} wide.`,
      visual: visual('x'), body: { type: 'field', key: 'bw', unit: u, number: true, min: up(pt.x), max } });
    steps.push({ id: 'blankd', title: 'How deep is it, front to back?', line: `The part is ${lenText(pt.y, u, 1)} front to back.`,
      visual: visual('y'), body: { type: 'field', key: 'bd', unit: u, number: true, min: up(pt.y), max } });
    // only a blank with room to choose is asked where on it the part goes
    steps.push({ id: 'blankat', when: st => toMm(st.bw, u) - pt.x > 45 || toMm(st.bd, u) - pt.y > 45, title: 'Where on the blank should it be cut?', line: 'By the corner leaves the rest in one piece for another part.',
      visual: visual(null), body: { type: 'choice', key: 'bat', options: [{ value: 'middle', title: 'In the middle' }, { value: 'corner', title: 'By the front-left corner' }] } });
  }
  steps.push({ id: 'blank', title: haas ? 'Put the blank in the vise' : 'Put the blank on the bed',
    line: `It needs to be at least ${blankWords()}: the part plus what the plan cuts around it.`,
    visual: view3d(), action: { kind: 'confirm', ok: sized ? 'It is on the bed' : 'My blank is at least this' }, onNext: tick('material') });

  // ---------------------------------------------------------------- what holds it
  if (fx) {
    const opts = (fx.options || []).filter(o => o.can);
    const what = fx.kind === 'plate' ? 'fixture plate' : 'soft jaws';
    steps.push({ id: 'fixture', title: `Hold it in the ${what} OtterCNC designed`,
      line: 'Cut the fixture first: it is its own setup, and no cut of this one goes into it.',
      visual: opts.length > 1 ? null : view3d(),
      body: opts.length > 1 ? { type: 'choice', key: 'fxpick', options: opts.map(o => ({ value: o.value, title: o.label })) } : null,
      action: opts.length > 1 ? null : { kind: 'confirm', ok: 'It is held' },
      onNext: st => {
        if (st.fxpick && st.fxpick !== fx.pick) S.job.feature({ op: 'hold', setup: s0.id, pick: st.fxpick }, `held with ${st.fxpick}`).then(() => S.job.paint());
        S.tick('stack');
      } });
  } else {
    steps.push({ id: 'under', title: 'What is under the stock?', line: haas ? 'The plan cuts to match: through-cuts stop short of the parallels, never into a plate.' : 'The plan cuts to match: into a sheet you can cut, never into a plate.',
      // a VMC has no spoilboard or sacrificial sheet: parallels in the vise, a fixture plate, or nothing
      body: { type: 'choice', grid: true, pics: true, key: 'under', options: UNDER.filter(([v]) => !haas || HAAS_UNDER.includes(v)).map(drawn) } });
    steps.push({ id: 'layer', when: st => st.under === 'sheet', title: 'How thick is the sheet?', line: 'The plan cuts into it and never through it.',
      body: { type: 'field', key: 'layer', unit: u, number: true, min: u === 'in' ? 0.02 : 0.5, max: u === 'in' ? 4 : 100, placeholder: u === 'in' ? '0.25' : '6' } });
    // optional: empty means "not known", and the field says so instead of showing a number
    steps.push({ id: 'layer2', when: st => st.under === 'spoilboard' || st.under === 'plate', title: 'How thick is it?', line: 'Leave it empty if you do not know: the plan then stops at the stock bottom.',
      body: { type: 'field', key: 'layer', unit: u, number: true, min: u === 'in' ? 0.02 : 0.5, max: u === 'in' ? 4 : 100, optional: true, placeholder: 'Not known' } });
    steps.push({ id: 'sheet', when: st => st.under === 'sheet', title: 'What is the sheet made of?', line: 'The plan cuts half a millimetre into it, past the stock.',
      body: { type: 'choice', key: 'sheet', options: SHEETS.map(([value, title]) => ({ value, title })) } });
    steps.push({ id: 'through', when: st => st.under === 'spoilboard', title: 'How should cuts through the stock end?', line: 'Straight under the stock is the spoilboard, so a through-cut needs a choice.',
      body: { type: 'choice', grid: true, pics: true, key: 'through', options: THROUGH.map(drawn) } });
    steps.push({ id: 'parallels', when: st => st.under === 'parallels', title: 'How tall are the parallels?', line: 'Two parallels under the front and back edges; the plan keeps every cut off them.',
      body: { type: 'field', key: 'par_h', unit: u, number: true, min: u === 'in' ? 0.04 : 1, max: u === 'in' ? 12 : 300, placeholder: u === 'in' ? '0.5' : '12.7' } });
    steps.push({ id: 'hold', title: 'What holds it down?', line: 'The plan keeps every move off what holds the stock.',
      body: { type: 'choice', grid: true, pics: true, key: 'hold', options: HOLD.filter(([v]) => !haas || HAAS_HOLD.includes(v)).map(([value, title]) => drawn([value, title, (haas && HAAS_HOLD_SUB[value]) || HOLD_SUB[value]])) } });
    steps.push({ id: 'jaws', when: st => st.hold === 'vise', title: 'How much stands above the jaws?', line: 'From the jaw tops to the stock top. 0 means nothing may cut past the front and back faces.',
      body: { type: 'field', key: 'jaws', unit: u, number: true, min: 0, max: fromMm(Math.max(1, fr().z), u), placeholder: '0' } });
    steps.push({ id: 'count', when: st => st.hold === 'clamps' || st.hold === 'screws', title: 'How many clamps hold it?', line: S.slotPitch() && !haas ? 'They bolt into the T-slots, in front of the blank and behind it. The plan keeps every move off them.' : 'OtterCNC puts them at the edges of the stock and keeps every move off them.',
      body: { type: 'field', key: 'count', number: true, min: 1, max: 4, placeholder: '2' } });
  }
  steps.push({ id: 'save', when: st => changed(st) || blankChanged(st),
    title: S.job.doc().job.plan ? 'Planning again for this setup' : 'Saving the setup', line: 'The plan follows what is under and around the stock.',
    action: { kind: 'run', working: S.job.doc().job.plan ? 'Planning it three ways for this setup…' : 'Saving…', done: 'Done: the plan keeps clear of it.',
      stoppedText: 'Stopped. The setup is saved; plan again on the Plan step.',
      async run(ctx) {
        const nx = current(ctx.state), was = changed(ctx.state);   // both read before either is written
        if (blankChanged(ctx.state)) { S.setBlank(blankOf(ctx.state)); had = { bw: ctx.state.bw, bd: ctx.state.bd, bat: ctx.state.bat }; }
        if (was) { S.applyStack(nx); startKey = stackKey(nx); }
        if (S.job.doc().job.plan) {
          const ok = await S.replan(ctx.signal);
          if (!ok) throw new Error(S.planWhy() || 'the plan cannot hold everything with this setup: open the Plan step to see why');
        }
      } } });
  steps.push({ id: 'clamp', title: haas ? 'Hold it as shown' : 'Clamp it down clear of the cut',
    line: S.clampWords() || 'Put what holds it where the 3D view shows it: the plan keeps every move off it.',
    visual: view3d(), action: { kind: 'confirm', ok: haas ? 'It is held' : 'Held down' },
    canContinue: () => (S.clampWarn() ? 'The camera sees a clamp inside the toolpath: move it, or plan again around it.' : true),
    later: S.clampWarn() ? { label: 'Plan around them', set: { replanClamps: true } } : null,
    onNext: haas ? tick('stack') : tick('stack', 'clamps') });
  steps.push({ id: 'replan2', when: st => !!st.replanClamps, title: 'Planning around the clamps', line: 'The plan moves its cuts off the clamps the camera sees.',
    action: { kind: 'run', working: 'Planning again…', done: 'Planned around them.', async run(ctx) { S.job.stale('part'); if (!(await S.replan(ctx.signal))) throw new Error(S.planWhy() || 'the plan cannot go around them: move the clamps'); ctx.set({ replanClamps: false }); } } });
  if (haas) {
    steps.push({ id: 'space', title: 'Does it fit the travels?', line: 'The stock and what holds it must sit inside the travels, clear of the tool changer.',
      visual: view3d(), action: { kind: 'confirm', ok: 'It fits' }, onNext: tick('space') });
  }

  // ---------------------------------------------------------------- the tool
  // a Haas runs tools by pocket number. A tool from the control's own table is already T<pocket>; a tool
  // from the shop's library (102 = 1/8" flat) is not, so ask its T number, once per tool
  // (T is the pocket on a changer; a toolroom mill has none, and the person changes tools at M06)
  const uses = haas && S.toolUses ? S.toolUses() : [];
  const libTool = k => !/^T\d+$/.test(String(k));
  // the cutter without its library number: on a Haas "T201" would read as a pocket
  const cutter = k => (libTool(k) ? `the ${haasWords(k)}` : k);
  for (const u of uses.filter(x => libTool(x.tool))) {
    const key = `pk_${u.tool}`;
    if (S.pockets()[u.tool]) state[key] = S.pockets()[u.tool];   // set up again: the pocket given before stays
    steps.push({ id: key, title: `Which T number is ${cutter(u.tool)}?`,
      line: `The program calls it by this number (${u.features.join(', ')}). With a tool changer, it is the pocket the tool is in. Set its length offset (H).`,
      visual: { icon: 'fl-wrench' },
      body: { type: 'field', key, number: true, min: 1, max: 200, placeholder: String(S.pockets()[u.tool] || 1) },
      onNext: st => { const n = Math.round(+st[key] || +S.pockets()[u.tool] || 0); if (n >= 1) S.setPocket(u.tool, n); } });
  }
  const pocketOf = k => (libTool(k) ? (S.pockets()[k] ? `T${S.pockets()[k]}` : haasWords(k)) : k);
  // the review names a shop tool by the pocket it went in: "T7 (1/8" 2FL flat)", not its library number
  const haasToolWords = k => haasWords(k, S.pockets && S.pockets());
  const toolT = haas ? (tools.length ? 'Load the plan\'s tools at the control' : 'Load the tools at the control')
    : tools.length ? `Put in ${toolWords(tools[0])}` : 'Put in the first tool';
  steps.push({ id: 'tool', title: toolT,
    // a Haas plans with the control's own tool table, so the T numbers are the pockets he already has
    line: haas ? (S.toolUses && S.toolUses().length
      ? () => `${S.toolUses().map(u => `${pocketOf(u.tool)}: ${u.features.join(', ')}`).join('. ')}. Each has its length offset (H) set; the program calls them by these numbers.`
      : `${tools.length ? `${tools.map(haasToolWords).join(', ')}, ` : ''}each with its length offset (H) set. The program calls them by these numbers.`)
      : tools.length > 1 ? `It is the first of ${tools.length}. Cut says when to change to ${tools.slice(1).map(toolWords).join(', then ')}.` : 'Tighten it so it sticks out of the collet as shown.',
    visual: !haas && tools.length ? { view: el => toolView(el, app, tools[0], u) } : { icon: 'fl-wrench' }, action: { kind: 'confirm', ok: haas ? 'Tools are loaded' : 'Tool is in' }, onNext: tick('tool') });

  // ---------------------------------------------------------------- the program
  steps.push({ id: 'post', title: haas ? 'Writing the program' : 'Writing the job', line: haas ? 'Cut saves it as a Haas program for the control.' : 'One program per tool, in cutting order. The first is loaded in Control.',
    visual: { icon: 'fl-clipboard-task' },
    action: { kind: 'run', working: haas ? 'Writing the program…' : 'Writing the job and loading it…', done: haas ? 'Written.' : 'Written and loaded.',
      async run() {
        const r = S.result();
        if (!r) throw new Error('OtterCNC was restarted since this plan was made, so its moves are gone: plan again, then set it up');
        const ok = await S.post(r, !haas);
        if (!ok) throw new Error(S.postWhy() || 'the job could not be written');
      } } });
  // ---------------------------------------------------------------- work zero
  if (haas) {
    const c = S.haasOffset();
    const g54 = c && c.work_offsets && c.work_offsets.G54;
    steps.push({ id: 'zero', title: 'Set the work offset at the control', line: g54 ? `G54 on the control now: X ${g54[0]}, Y ${g54[1]}, Z ${g54[2]} mm. Set it on the stock's front-left top corner.`
      : 'On the stock\'s front-left top corner, G54 unless you pick another on Cut. OtterCNC reads it when it reads the control.',
    visual: { icon: 'fl-target' }, action: { kind: 'confirm', ok: 'Work offset is set' }, onNext: tick('zero') });
  } else {
    steps.push({ id: 'connect', when: () => !tw().connected, title: 'Connect the machine', line: 'Work zero is set on the machine itself, so OtterCNC needs it connected.',
      visual: { icon: 'fl-plug-connected' },
      action: { kind: 'run', working: 'Connecting…', done: 'Connected.', async run(ctx) {
        const r = await app.post('/api/connect', {});
        if (!r.ok && r.status !== 409) throw new Error(r.error || 'the machine did not answer');
        await until(() => tw().connected, ctx.signal, 15000, 'the machine did not answer: check the USB cable and power');
      } } });
    steps.push({ id: 'homeok', when: () => !tw().homed || !!tw().tripped, title: 'Home the machine first', line: 'Z goes up first, then X and Y run to their home switches. Keep the path clear and a hand near STOP.',
      visual: { icon: 'fl-arrow-move' }, action: { kind: 'confirm', ok: 'Path is clear', key: 'homeok_seen' } });
    steps.push({ id: 'homing', when: st => !!st.homeok_seen && (!tw().homed || !!tw().tripped), title: 'Homing', line: 'Stay clear of the machine until it stops. Esc is STOP.',
      visual: { icon: 'fl-arrow-move' }, moves: true,
      action: { kind: 'run', working: 'Homing…', done: 'Homed.', stoppedText: 'Stopped. Home again before setting zero.',
        async run(ctx) {
          // after a STOP the server refuses every move until it is re-armed; "Path is clear" was just said
          if (tw().tripped) {
            ctx.say('Re-arming…');
            const a = await app.post('/api/rearm', {});
            if (!a.ok) throw new Error(a.error || 'the machine is not still yet: wait, then try again');
            await until(() => !tw().tripped, ctx.signal, 10000, 'the machine did not re-arm: try again');
            ctx.say('Homing…');
          }
          const r = await app.post('/api/home', {});
          if (!r.ok) throw new Error(r.error || 'the machine did not home');
          await until(() => tw().homed && !tw().busy, ctx.signal, 180000, 'homing did not finish: check the machine, then try again');
        },
        onCancel: () => C.run('studio.machine.stop') } });
    steps.push({ id: 'zero', title: 'Set work zero on the stock\'s front-left top corner', line: 'Jog the tool tip to that corner, then set X Y and Z there.',
      visual: { view: (el, ctx) => zeroView(el, app, S, ctx) },
      canContinue: () => {
        const t = tw();
        if (!(t.work_zero && t.work_zero.every(v => v != null))) return 'Set work zero first.';
        const r = S.reach();
        return r.length ? r[0] : true;
      },
      onNext: tick('zero') });
    steps.push({ id: 'check', title: 'Does this match your machine?', line: 'The stock is drawn where work zero puts it, with what holds it. It must sit inside the machine\'s reach.',
      visual: view3d({ tool: true }), action: { kind: 'confirm', ok: 'It matches' }, onNext: tick('space', 'stock') });
  }

  steps.push({ id: 'review', title: 'Ready to cut', line: 'Change anything that is wrong, then go to Cut.', next: 'Go to Cut',
    body: { type: 'review', rows: st => [
      { label: 'Blank', value: `${sized ? '' : 'at least '}${blankWords(st)}`, step: 'blank' },
      fx ? { label: 'Held in', value: fx.kind === 'plate' ? 'the fixture plate OtterCNC designed' : 'the soft jaws OtterCNC designed' }
        : { label: 'Under and around', value: stackWords(current(st)), step: 'under' },
      { label: haas ? 'Tools' : 'First tool', value: tools.length ? (haas ? tools.map(haasToolWords).join(', ') : toolWords(tools[0])) : null, step: 'tool' },
      haas ? { label: 'Work offset', value: 'set at the control', step: 'zero' }
        : { label: 'Work zero', value: zeroWords(app), step: 'zero' },
      { label: 'Program', value: haas ? 'written' : 'written and loaded' },
    ] } });

  // a page's title is read as it opens: two pages name what the answer before them chose
  const titled = (id, fn, prop = 'title') => { const x = steps.find(y => y.id === id); if (x) Object.defineProperty(x, prop, { get: () => fn(flowState() || {}), enumerable: true }); };
  titled('clamp', () => S.clampWords() || 'Put what holds it where the 3D view shows it: the plan keeps every move off it.', 'line');
  titled('blank', st => (sized ? `${blankWords(st)}, turned the way you measured it: left to right, then front to back.` : `It needs to be at least ${blankWords(st)}: the part plus what the plan cuts around it.`), 'line');
  if (haas) titled('blank', st => (st.hold && st.hold !== 'vise' ? 'Put the blank on the table' : 'Put the blank in the vise'));
  titled('count', st => (st.hold === 'screws' ? 'How many screws hold it?' : 'How many clamps hold it?'));
  titled('layer2', st => (st.under === 'plate' ? 'How thick is the fixture plate?' : 'How thick is the spoilboard?'));
  let flow = null;
  const flowState = () => (flow && app.setup && app.setup.current() ? app.setup.current().state : state);

  flow = {
    id: 'job-setup', title: 'Set up the machine', state, steps, cuts: true, readOnlyMachine: haas,   // it ends at Cut: its confirms are the person's
    onDone: () => { S.job.paint(); S.job.go('cut'); },
    onClose: () => S.job.paint(),
  };
  return flow;
}

export function openJobSetup(app, S) { return runSetup(app, jobSetupFlow(app, S)); }

function zeroWords(app) {
  const t = app.getState().twin || {};
  const wz = t.work_zero;
  if (!(wz && wz.every(v => v != null))) return null;
  const u = app.units();
  const n = v => (u === 'in' ? (v / 25.4).toFixed(3) : v.toFixed(2));
  return `set at machine X ${n(wz[0])}, Y ${n(wz[1])}, Z ${n(wz[2])} ${u}`;
}

/** wait for cond() (polled), or throw `why` after ms; a cancelled page throws 'stopped' */
function until(cond, signal, ms, why) {
  return new Promise((res, rej) => {
    const t0 = Date.now();
    const iv = setInterval(() => {
      if (signal && signal.aborted) { clearInterval(iv); rej(new Error('stopped')); return; }
      if (cond()) { clearInterval(iv); res(); return; }
      if (Date.now() - t0 > ms) { clearInterval(iv); rej(new Error(why)); }
    }, 150);
  });
}

// ------------------------------------------------------------------ the 3D slot
/** the machine with the stock (and what is under and around it) where it will be; opts.tool draws
 *  the tool at its live position; the view follows the answers as they change */
/** the cutter to put in, drawn from its own numbers, with how far it sticks out */
export function toolView(el, app, key, u) {
  let on = true;
  app.get('/api/tools').then(r => {
    const t = on && r.ok ? r.data.tools.find(x => String(x.key) === String(key)) : null;
    if (t) el.append(cutterArt(t, { w: 300, h: 138, pxmm: Math.min(8, 100 / (t.stickout_mm || 20)), collet: true, dims: lenText(t.stickout_mm, u, 1) }), h('div', { class: 'sa-numlabel' }, `${cutterName(t)}, ${cutterSub(t)}`));
  });
  return () => { on = false; };
}
/** the blank around the part, redrawn as the number is typed */
function blankView(el, part, ctx, u, mark, margins) {
  const m = blankArt(part);
  el.append(m.el);
  let on = true, was = null;
  const tick = () => {
    if (!on) return;
    const s = ctx.state, typed = el.closest('.sa-page, .sa, body').querySelector('.sa-input'), key = mark === 'x' ? 'bw' : mark === 'y' ? 'bd' : null;
    const live = key && typed ? parseFloat(typed.value) : NaN;   // drawn as it is typed, before Continue
    const b = { x: toMm(s.bw, u), y: toMm(s.bd, u), at: s.bat }, now = [s.bw, s.bd, s.bat, live].join();
    if (Number.isFinite(live) && live > 0) b[mark] = toMm(live, u);
    if (now !== was) { was = now; m.draw(b, margins(b), mark, mark ? `${+(+fromMm(b[mark], u)).toFixed(u === 'in' ? 3 : 1)} ${u}` : ''); }
    requestAnimationFrame(tick);
  };
  tick();
  return () => { on = false; };
}
/** the stock's colour by what it is made of (a picture, not a material model) */
const LOOK = { Wood: 0xd6b07a, Plastic: 0xe6ebf0, Plastics: 0xe6ebf0, 'Copper alloys': 0xcaa24c, Steel: 0x8f98a5, Composites: 0x4d7a5a };
export const stockLook = material => { const m = MATERIALS.find(x => x.value === material); return m ? LOOK[m.group] : undefined; };

export function stockView(el, app, at, opts = {}) {
  let stop = false, renderer = null;
  (async () => {
    const THREE = await import('/twin/vendor/three.module.js');
    const { buildFor } = await import('/twin/js/machines3d.js');
    const { stockModel } = await import('/twin/js/fixtures3d.js');
    if (stop) return;
    THREE.Object3D.DEFAULT_UP.set(0, 0, 1);
    const kind = (app.getState().model || {}).kind || 'router';
    renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    renderer.setPixelRatio(Math.min(2, devicePixelRatio || 1));
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    const host = opts.host || el;
    host.append(renderer.domElement);
    const scene = new THREE.Scene();
    scene.add(new THREE.HemisphereLight(0xffffff, 0xdbcabc, 1.6));
    const sun = new THREE.DirectionalLight(0xffffff, 1.6); sun.position.set(-600, -900, 1400); scene.add(sun);
    const m = buildFor(...(app.scene && app.scene.drawn ? app.scene.drawn : [kind, app.travel]));   // the machine in the main view, with its own bed
    scene.add(m.root);
    const work = new THREE.Group();
    scene.add(work);
    const stock = stockModel();
    work.add(stock.group);
    const cam = new THREE.PerspectiveCamera(30, 1, 1, 20000);
    let key = '';
    const look = new THREE.Vector3();
    const frame = () => {
      if (stop) return;
      const w = host.clientWidth, hgt = host.clientHeight;
      if (w && renderer.domElement.width !== Math.round(w * renderer.getPixelRatio())) { renderer.setSize(w, hgt, false); cam.aspect = w / hgt; cam.updateProjectionMatrix(); }
      const o = m.workOffset ? m.workOffset() : [0, 0, 0];
      work.position.set(o[0], o[1], o[2]);
      const t = app.getState().twin || {};
      if (opts.tool && t.mpos && m.setTip) m.setTip(t.mpos);
      const a = at();
      const k = JSON.stringify(a ? [a.fr.x, a.fr.y, a.fr.z, a.z, a.boxes, a.color] : null);
      if (k !== key) {
        key = k;
        if (a) stock.set({ x: a.fr.x, y: a.fr.y, z: a.fr.z, layers: a.boxes, color: a.color }, a.z);
        else stock.set(null, null);
      }
      // close on the stock, the machine around it for context; with the tool drawn, on the tool
      // and the stock together (the tool alone before work zero puts the stock anywhere)
      const size = a ? Math.max(a.fr.x, a.fr.y, 60, ...(a.boxes || []).filter(b => b.name === 'clamp').flatMap(b => [b.x1 - Math.min(0, b.x0), b.y1 - Math.min(0, b.y0)])) : 60;
      const sc = a ? [o[0] + a.z[0] + a.fr.x / 2, o[1] + a.z[1] + a.fr.y / 2, o[2] + a.z[2] - a.fr.z / 2] : null;
      const tip = opts.tool && t.mpos ? [o[0] + t.mpos[0], o[1] + t.mpos[1], o[2] + t.mpos[2]] : null;
      const tgt = tip && sc ? sc.map((v, i) => (v + tip[i]) / 2) : tip || sc;
      if (tgt) {
        const span = tip && sc ? Math.hypot(tip[0] - sc[0], tip[1] - sc[1], tip[2] - sc[2]) : 0;
        const d = Math.max(size * 2.6, span * 1.6, opts.tool ? (a ? 420 : 640) : 230);
        const want = new THREE.Vector3(...tgt);
        look.lerp(want, look.lengthSq() ? 0.15 : 1);
        cam.position.set(look.x - d * 0.55, look.y - d * 0.95, look.z + d * 0.78);
        cam.lookAt(look);
      }
      renderer.render(scene, cam);
      requestAnimationFrame(frame);
    };
    frame();
  })().catch(e => { console.warn('job setup view', e); el.append(h('div', { class: 'sa-v-none' }, '3D view unavailable on this computer.')); });
  return () => { stop = true; if (renderer) { renderer.dispose(); renderer.domElement.remove(); } };
}

// ------------------------------------------------------------------ the zero page
let jogger = null;   // one jog controller for the setup pages (Control's own: createJog)
function zeroView(el, app, S, ctx) {
  if (!jogger) jogger = createJog(app, { onGoto: () => app.refuse('go to', 'use Go to in Control') });
  if (app.getState().jog === 'goto') app.set({ jog: 'continuous' });
  const view = h('div', { class: 'jz-view' });
  const pad = h('div', { class: 'jz-pad' });
  const zxy = h('button', { class: 'sa-btn', type: 'button', onclick: () => app.act('/api/workzero/set', { axes: 'xy' }, { what: 'Zero X Y', okMsg: 'Work zero X Y set here' }) }, icon('fl-target', 14), 'Zero XY here');
  const zz = h('button', { class: 'sa-btn', type: 'button', onclick: () => app.act('/api/workzero/set', { axes: 'z' }, { what: 'Zero Z', okMsg: 'Work zero Z set here' }) }, icon('fl-target', 14), 'Zero Z here');
  const stopB = h('button', { class: 'sa-btn jz-stop', type: 'button', 'data-tip': 'STOP: feed hold + reset (Esc)', onclick: () => C.run('studio.machine.stop') }, 'STOP');
  const say = h('div', { class: 'jz-say', 'aria-live': 'polite' });
  // STOP first: it stays in sight however the panel is cut by a short window
  const side = h('div', { class: 'jz-side' }, stopB, pad, h('div', { class: 'jz-zero' }, zxy, zz), say);
  el.append(h('div', { class: 'jz' }, view, side));
  const zeroSet = () => { const wz = (app.getState().twin || {}).work_zero; return !!(wz && wz.every(v => v != null)); };
  const undo3d = stockView(view, app, () => (zeroSet() ? S.at(null) : null), { tool: true, host: view });
  let sig = '', okSig = '';
  const paint = () => {
    const s = JSON.stringify([jogger.uiSig(), app.getState().jog]);
    if (s !== sig) { sig = s; pad.replaceChildren(jogger.render()); }
    jogger.patch();
    const t = app.getState().twin || {};
    const set = t.work_zero && t.work_zero.every(v => v != null);
    const reach = set ? S.reach() : [];
    const why = jogger.why();
    say.className = `jz-say ${set ? (reach.length ? 'bad' : 'ok') : why ? 'bad' : ''}`;
    say.textContent = why ? `Jog: ${why}.` : !set ? 'Work zero is not set yet.' : reach.length ? reach.join(' ') : `Work zero set. The cut fits the machine here.${t.box ? '' : ' Home the machine so OtterCNC can check it fits.'}`;
    for (const b of [zxy, zz]) b.disabled = !t.connected || !!t.tripped || !!(t.motion && t.motion.kind !== 'jog');
    const k = JSON.stringify([set, reach]);
    if (k !== okSig) { okSig = k; if (ctx.refresh) ctx.refresh(); }   // Continue follows the zero
  };
  paint();
  const iv = setInterval(paint, 250);
  return () => { clearInterval(iv); jogger.stop(); undo3d(); };
}
