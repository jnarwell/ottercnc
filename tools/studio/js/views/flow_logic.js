// The job flow's rules with no DOM: step states, what a change makes stale, the plan in words,
// setup progress, what Check measures, and the assistant setup snippets. Tested in node.
import { fmt } from '../core/dom.js';
import { TOOLS } from '../ws/doc.js';
import { bindWord } from '../ws/bindings.js';
import { fmtTol, tolUnit, lenText, lenUnit, mmInText } from '../ws/units.js';

export const STEPS = [['part', 'Part'], ['plan', 'Plan'], ['setup', 'Setup'], ['cut', 'Cut'], ['check', 'Check']];
export const PRIORITY = [['fastest', 'Fastest'], ['balanced', 'Balanced'], ['accurate', 'Safest']];

// rounded to the second first: 419.6 s read "6 min 60 s" when minutes and seconds were rounded apart
export const fmtSecs = s => {
  if (s == null || !Number.isFinite(+s)) return '-';
  const t = Math.round(+s);
  return t < 60 ? `${t} s` : `${Math.floor(t / 60)} min ${String(t % 60).padStart(2, '0')} s`;
};

/** the job's plan in a line: "Safest, about 8 min 44 s", or "no plan" when nothing could be planned */
export function planSummary(plan) {
  if (!plan) return 'not made';
  const label = (PRIORITY.find(p => p[0] === plan.alt) || [plan.alt, plan.alt])[1];
  if (!(plan.time_s > 0)) return `${label}: nothing could be planned`;
  return `${label}, about ${fmtSecs(plan.time_s)}${plan.ok ? '' : ' (not everything)'}`;
}

/** done | needs | stale | todo for each step, from the document alone */
export function stepStates(doc) {
  const j = (doc && doc.job) || {};
  const feats = doc ? doc.setups.flatMap(s => s.features) : [];
  const stale = new Set(j.stale || []);
  const st = {};
  st.part = feats.length && j.material ? 'done' : 'needs';
  st.plan = stale.has('plan') && j.plan ? 'stale' : j.plan && j.plan.ok ? 'done' : feats.length ? 'needs' : 'todo';
  const begun = !!(j.setup && j.setup.items && Object.values(j.setup.items).some(Boolean));
  st.setup = stale.has('setup') && j.setup && j.setup.done ? 'stale' : j.setup && j.setup.done ? 'done' : st.plan === 'done' || begun ? 'needs' : 'todo';
  const cut = j.cut || {};
  const cutDone = cutAllDone(j);
  // a cut on this job's program means its setup happened, whatever was ticked (C7)
  // (a run on the program written since the last change counts even when setup was marked stale;
  // while the plan itself is stale no program written from it is current: beginner N11)
  const ranCurrent = (cutDone || cut.real_done || cut.air_done) && cut.job_id && j.setup && cut.job_id === j.setup.job_id && !stale.has('plan') && !writtenForOtherPlan(j);
  if (st.setup !== 'done' && (ranCurrent || ((cutDone || cut.real_done || cut.air_done) && st.setup !== 'stale' && !stale.has('setup')))) st.setup = 'done';
  st.cut = cutDone ? (stale.has('cut') ? 'stale' : 'done') : st.setup === 'done' || cut.air_done || cut.real_done ? 'needs' : 'todo';
  st.check = j.check && j.check.submitted ? (stale.has('check') ? 'stale' : 'done') : st.cut === 'done' ? 'needs' : 'todo';
  // a later step that is done means the earlier ones happened: never "later" behind a "done"
  const order = STEPS.map(s => s[0]);
  for (let i = order.length - 2; i >= 0; i--) {
    if (st[order[i + 1]] === 'done' && (st[order[i]] === 'needs' || st[order[i]] === 'todo') && order[i] !== 'part') st[order[i]] = 'done';
  }
  return st;
}

/**
 * What the machine did with this job's program, as a change to doc.job.cut (C7), or null.
 * js = /api/status job. Only the program this job wrote and loaded counts (C6).
 */
export function cutFromRun(job, js, now = new Date().toISOString()) {
  const id = job && job.setup && job.setup.job_id;
  if (!id || !js || !js.loaded || js.id !== id) return null;
  // a newly written program starts its own record: an older program's air or real cut does not count;
  // the programs of this job already cut (done_ids) stay cut while the next tool's program runs
  const list = programsOf(job);
  const same = job.cut && job.cut.job_id === id;
  const cut = same ? job.cut : {};
  const pr = js.progress || {};
  const doneIds = ((job.cut || {}).done_ids || []).filter(x => list.includes(x));
  const next = { ...cut, job_id: id };
  if (doneIds.length) next.done_ids = doneIds; else delete next.done_ids;
  let changed = !same && doneIds.length !== ((cut.done_ids || []).length);
  // an air cut resumed part-way by hand alone did not trace the whole path (covers_start false)
  if ((js.air_done || (pr.mode === 'air' && pr.state === 'done' && pr.covers_start !== false)) && !cut.air_done) { next.air_done = now; changed = true; }
  if (pr.mode === 'real' && pr.state === 'done' && !cut.real_done) {
    next.real_done = now; next.air_done = next.air_done || now; changed = true;
    if (!doneIds.includes(id)) next.done_ids = [...doneIds, id];
  }
  return changed ? next : null;
}

/** the programs were written from another plan than the one the job holds now */
export function writtenForOtherPlan(j) {
  const a = j && j.setup && j.setup.plan_id, b = j && j.plan && j.plan.plan_id;
  return !!(a && b && a !== b);
}
/** the job's programs in cutting order (one per tool, Setup writes them; an older job has one) */
export function programsOf(job) {
  const st = (job && job.setup) || {};
  const ps = Array.isArray(st.programs) && st.programs.length ? st.programs.map(p => (typeof p === 'string' ? p : p.id)) : [];
  return ps.length ? ps : st.job_id ? [st.job_id] : [];
}
/** the programs whose real cut ran, in order */
export function programsCut(job) {
  const list = programsOf(job), cut = (job && job.cut) || {};
  const ids = new Set(cut.done_ids || []);
  if (cut.real_done && cut.job_id) ids.add(cut.job_id);
  return list.filter(x => ids.has(x));
}
/** every program of the job has had its real cut (beginner N1: one program cut is not the part) */
export function cutAllDone(job) {
  const list = programsOf(job), cut = (job && job.cut) || {};
  // "Finished" on a one-program job (cut.done) counts, as it always did
  if (list.length <= 1 && cut.done && (!cut.job_id || !list.length || cut.job_id === list[0])) return true;
  return !!list.length && programsCut(job).length === list.length;
}
/** where the job's cut stands: {list, cut, index of the loaded program, next program to load or null, tools} */
export function cutPlan(job) {
  const list = programsOf(job), done = programsCut(job);
  const cur = job && job.setup && job.setup.job_id;
  const next = list.find(x => !done.includes(x)) || null;
  const progs = ((job && job.setup && job.setup.programs) || []).filter(p => p && typeof p === 'object');
  const info = id => progs.find(p => p.id === id) || { id };
  return { list, done, index: Math.max(0, list.indexOf(cur)), next, info, all: !!list.length && done.length === list.length };
}
/** why the written program is not the job on screen, or null: {step to redo, why} */
export function programStale(doc) {
  const st = stepStates(doc);
  if (st.plan === 'stale') return { step: 'plan', why: (doc.job.setup || {}).job_id ? 'The part or its setup changed since this program was written: plan it and write it again' : 'The part or its setup changed since this plan was made: plan it again' };
  if (st.setup === 'stale' || (st.plan === 'done' && writtenForOtherPlan(doc.job) && (doc.job.setup || {}).job_id)) return { step: 'setup', why: 'The plan changed since this program was written: write it again in Setup' };
  return null;
}

/** is the program loaded in Control this job's own? */
export function ownProgram(job, js) {
  const id = job && job.setup && job.setup.job_id;
  return { id: id || null, mine: !!(id && js && js.loaded && js.id === id), other: !!(js && js.loaded && js.id !== id) ? String(js.id).split('/').pop() : null };
}

/** why the part and its plan cannot change now ('' = they can): this job's own program is running,
 *  so the part, the plan and what they were made from stay as they were cut (UX inventory G43) */
export function cutLock(job, js) {
  const o = ownProgram(job, js);
  return o.mine && js && js.running ? 'This part is being cut: change it after the cut ends' : '';
}

/** the material a new job starts with: the one the person named as their main material.
 *  settings.material (a materials-library key) wins; else the first-run answer (tester intake
 *  materials[0], a family such as "aluminium") picks that family's usual stock. null when neither
 *  names one this library has: a job never gets a material nobody chose. */
export const FAMILY_MATERIAL = { aluminium: '6061', brass: 'brass 360', steel: '1018 steel', stainless: '304 stainless', wood: 'birch plywood', plastic: 'acrylic', composite: 'fr4' };   // no titanium stock in MATERIALS: a titanium shop picks its own
export function defaultMaterial(settings, intake, list) {
  const has = v => !!v && (list || []).some(m => m.value === v);
  const s = settings || {};
  if (has(s.material)) return s.material;
  if (has(s.main_material)) return s.main_material;
  const fam = ((intake || {}).materials || [])[0];
  const v = FAMILY_MATERIAL[fam] || fam;
  return has(v) ? v : null;
}

/** a change at one step makes every later step stale */
export function markStale(job, from) {
  const order = STEPS.map(s => s[0]);
  const later = order.slice(order.indexOf(from) + 1);
  return { ...job, stale: [...new Set([...(job.stale || []), ...later])] };
}

/** where a job's plans are kept: per job and setup */
export const planRunKey = (name, setupId) => `${name}|${setupId || ''}`;
/** a setup's plan results, without the chosen alternative when its plan_id is not the one this setup chose */
export function ownPlanResults(results, chosen) {
  const r = results || {};
  if (!chosen || !r[chosen.alt] || r[chosen.alt].plan_id === chosen.plan_id) return r;
  const { [chosen.alt]: _other, ...rest } = r;   // another setup's plan is not this setup's program
  return rest;
}

/** a change that holds for the whole job (machine, material, priority): every setup's later steps
 *  are stale, the first setup's in job and each later setup's in job.per_setup */
export function markStaleAll(job, from) {
  const top = markStale(job, from);
  if (!top.per_setup) return top;
  return { ...top, per_setup: Object.fromEntries(Object.entries(top.per_setup).map(([id, st]) => [id, markStale(st || {}, from)])) };
}

/** how the feature is cut, in passes: "12 passes of 0.50 mm" (the passes form the wall), or
 *  "roughed in 12 passes of 0.50 mm, then finished in 2 passes of 3.00 mm" */
function passWords(c, depth) {
  const n = (k, one, many) => `${k} ${k === 1 ? one : many}`;
  const L = mm => lenText(mm, lenUnit(), 2);   // in the person's units (an inch shop reads 0.0098 in)
  if (c.cycle) {   // a drilled hole (tools/intent/drilling.py): the spot, then the drill's canned cycle
    const how = c.cycle === 'G81' ? 'drilled in one feed (G81)' : `peck drilled (${c.cycle}) in pecks of ${L(c.peck_mm)} (one drill diameter, OtterCNC's choice)`;
    return `${c.spot ? `spot drilled with ${toolName(c.spot)}, then ` : ''}${how} to ${L(c.tip_depth_mm)} at the point`;
  }
  const levels = depth > 0 && c.ap_mm > 0 ? Math.max(1, Math.ceil(depth / c.ap_mm - 1e-9)) : null;
  const rough = levels ? `${n(levels, 'pass', 'passes')} of ${L(c.ap_mm)}` : `${L(c.ap_mm)} per pass`;
  if (!String(c.strategy || '').startsWith('rough+finish')) return rough;
  const fin = c.finish_passes ? `${n(c.finish_passes, 'pass', 'passes')} of ${L(c.finish_ap_mm)}` : 'a light pass';
  return `roughed in ${rough}${c.allowance_mm > 0 ? ` leaving ${L(c.allowance_mm)}` : ''}, then finished in ${fin}`;
}
/** how the feature is cut, without numbers: the plan's one line per feature ("12 passes",
 *  "roughed, then finished", "spot drilled, then peck drilled"); passWords is the full line in Plan details */
function howWords(c, depth) {
  if (c.cycle) return `${c.spot ? 'spot drilled, then ' : ''}${c.cycle === 'G81' ? 'drilled' : 'peck drilled'}`;
  if (String(c.strategy || '').startsWith('rough+finish')) return 'roughed, then finished';
  const levels = depth > 0 && c.ap_mm > 0 ? Math.max(1, Math.ceil(depth / c.ap_mm - 1e-9)) : null;
  return levels ? `${levels} ${levels === 1 ? 'pass' : 'passes'}` : 'in passes';
}
const STRAT = s => mmInText(String(s || '').replace('rough+finish', 'roughed, then finished').replace(/^single$/, 'in one pass'));
const toolName = k => { const t = TOOLS.find(x => x.value === String(k)); return t ? t.label.replace(/^T\d+ · /, '') : /^\d+$/.test(String(k)) ? `T${k}` : String(k); };  // a Haas's tools are already T<n>

/** the plan's tools in the order the programs run them (result.jobs: one program per tool, in
 *  cutting order), so Setup's "first tool" is the one Cut loads (beginner M9) */
export function toolsInOrder(result) {
  const fromJobs = ((result && result.jobs) || []).map(j => j && j.tool).filter(x => x != null);
  const fromChoices = plannedChoices(result).map(([, c]) => c.tool).filter(x => x != null);
  return [...new Set((fromJobs.length ? fromJobs : fromChoices).map(String))];
}
/** what each tool cuts, in cutting order: [{tool, features}] (a Haas's load-the-tools page). A drilled
 *  hole names its spot drill too (choice.spot), which runs before the drill: the hole is not only the drill's. */
export function toolUses(result, names = {}) {
  const out = new Map();
  const add = (t, fid) => { if (t == null) return; const k = String(t); out.set(k, [...(out.get(k) || []), names[fid] || fid]); };
  for (const [fid, c] of plannedChoices(result)) { add(c.spot, fid); add(c.tool, fid); }
  const order = toolsInOrder(result);
  const rank = k => { const i = order.indexOf(k); return i < 0 ? order.length : i; };
  return [...out].sort((a, b) => rank(a[0]) - rank(b[0])).map(([tool, features]) => ({ tool, features }));
}
/** a tool in words: "T102 (1/8" 2FL flat)", the T number the tool library and Plan details use */
export const toolWords = k => { const n = toolName(k); if (!/^\d+$/.test(String(k))) return n; return n === `T${k}` ? n : `T${k} (${n})`; };  // a Haas's tools are already T<n>

/** a tool on a Haas, where T is the pocket: "T7 (1/4" 3FL flat)" once its pocket is known, the cutter alone
 *  before ("1/4" 3FL flat"), and a tool from the control's own table as it is ("T6") */
export function haasToolWords(k, pockets = {}) {
  if (!/^\d+$/.test(String(k))) return toolWords(k);
  const name = toolName(k), n = (pockets || {})[k];
  if (name === `T${k}`) return n ? `T${n}` : `tool ${k}`;
  return n ? `T${n} (${name})` : name;
}

/** the features that got a plan: a feature the solver could not plan has choice null (C2) */
export const plannedChoices = result => Object.entries((result && result.choices) || {}).filter(([, c]) => c && typeof c === 'object');

/** the worst predicted error over the planned features, or null when nothing was planned */
export function worstError(result) {
  const errs = plannedChoices(result).map(([, c]) => c.pred_error_mm).filter(v => v != null && Number.isFinite(+v));
  return errs.length ? Math.max(0, ...errs) : null;
}

/** the solver's reasons in words, with feature names instead of ids: "Outline: no plan meets …" */
/** "Loosen what matters": per feature the planner could not hold, the tolerance it says would hold
 *  on this machine (the server's tolerance_hint, the loosest over the strategies tried), only
 *  where that opens the feature's present tolerance. [{fid, tolerance_mm, from_mm}] */
export function loosenTargets(results, doc) {
  const feats = new Map(((doc && doc.setups && doc.setups[0].features) || []).map(f => [f.id, f]));
  const want = new Map();
  for (const res of Object.values(results || {})) {
    for (const [fid, sx] of Object.entries((res && res.search) || {})) {
      const th = sx && sx.tolerance_hint;
      if (!th || !(th.tolerance_mm > 0)) continue;
      const prev = want.get(fid);
      if (!prev || th.tolerance_mm < prev.tolerance_mm) want.set(fid, { fid, tolerance_mm: th.tolerance_mm, from_mm: th.from_mm });
    }
  }
  return [...want.values()].filter(t => { const f = feats.get(t.fid); return f && t.tolerance_mm > ((f.intent || {}).tolerance_mm || 0) + 1e-9; });
}

/** names for a group of features: "Hole1", "Hole1 and Hole2", "Hole1, Hole2 and Hole3", "900 features (Hole1 to Hole900)" */
export function nameList(names) {
  if (names.length <= 3) return names.length < 2 ? (names[0] || '') : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`;
  return `${names.length} features (${names[0]} to ${names[names.length - 1]})`;
}

/** The refusals of one or more plans (Fastest, Balanced, Safest), said once: features that share the
 *  same plain reason are one group. [{fids, names, text, add}] in feature order. Errors that are not a
 *  feature's (travel, keep-outs) come as their own groups with fids []. */
export function refusalGroups(results, doc) {
  const feats = doc ? doc.setups.flatMap(s => s.features) : [];
  const byId = Object.fromEntries(feats.map(f => [f.id, f.name]));
  const pos = Object.fromEntries(feats.map((f, i) => [f.id, i]));
  const groups = new Map();
  const seen = new Set();
  const loose = new Set();
  for (const res of (Array.isArray(results) ? results : [results]).filter(Boolean)) {
    const rows = res.no_plan || [];
    const covered = new Set(rows.map(r => r.message));
    for (const r of rows) {
      if (seen.has(r.feature)) continue;  // the same feature under another strategy: said once
      seen.add(r.feature);
      const text = r.plain || String(r.message || '').replace(/^[A-Za-z0-9_-]+:\s*/, '').replace(/\.$/, '');
      const key = `${text}|${r.add_tool || ''}`;
      if (!groups.has(key)) groups.set(key, { fids: [], names: [], text, add: r.add_tool || null });
      const g = groups.get(key);
      g.fids.push(r.feature);
      g.names.push(byId[r.feature] || r.feature);
    }
    for (const e of res.errors || []) if (!covered.has(e)) loose.add(planErrors({ errors: [e] }, doc)[0]);
  }
  for (const g of groups.values()) {
    g.fids.sort((a, b) => (pos[a] ?? 1e9) - (pos[b] ?? 1e9));
    g.names = g.fids.map(f => byId[f] || f);
  }
  const out = [...groups.values()].sort((a, b) => (pos[a.fids[0]] ?? 1e9) - (pos[b.fids[0]] ?? 1e9));
  for (const e of loose) out.push({ fids: [], names: [], text: e, add: null });
  return out;
}

/** one group as a sentence: "Hole1 to Hole900 (900 features): <reason>. <what to add>" */
export function refusalText(g) {
  const who = g.names.length ? `${nameList(g.names)}: ` : '';
  return mmInText(`${who}${g.text.replace(/\.$/, '')}.${g.add ? ` ${g.add}` : ''}`);   // the server's mm in the shop's units
}

export function planErrors(result, doc) {
  const byId = Object.fromEntries((doc ? doc.setups.flatMap(s => s.features) : []).map(f => [f.id, f.name]));
  return ((result && result.errors) || []).map(e => String(e).replace(/^([A-Za-z0-9_-]+):\s*/, (m, id) => (byId[id] ? `${byId[id]}: ` : m)));
}

/** the plan in words, one line per feature; ok is false where the prediction misses the tolerance
 *  or the solver found no plan for it */
export function planWords(result, doc, unit = tolUnit(), words = toolWords) {
  const byId = Object.fromEntries(doc.setups.flatMap(s => s.features).map(f => [f.id, f]));
  const order = result.cut_order || [];
  const rank = fid => { const i = order.indexOf(fid); return i < 0 ? order.length : i; };
  // in the order they are cut (the server's cut_order: inside features first, the cut-out last)
  return Object.entries(result.choices || {}).sort((a, b) => rank(a[0]) - rank(b[0])).map(([fid, c]) => {
    const f = byId[fid] || { name: fid, intent: {} };
    if (!c || typeof c !== 'object') return { fid, name: f.name, ok: false, text: `${f.name}: no plan holds what you asked for on this machine.` };
    const tol = f.intent && f.intent.tolerance_mm;
    if (!c) return { fid, name: f.name, ok: false, text: `${f.name}: no plan the model predicts holds ${tol ? `±${fmtTol(tol, unit)}` : 'what it needs'} on this machine. Loosen the tolerance, or see how it was chosen below.` };
    const misses = c.pred_error_mm != null && tol ? c.pred_error_mm > tol : false;
    // the line says what it is cut with, how long, and whether it holds; the numbers behind it
    // (passes, pecks, the prediction, what set the feed) are the detail line under Plan details
    const holds = c.pred_error_mm != null && tol
      ? ` ${misses ? `MISSES ±${fmtTol(tol, unit)} (predicted ${fmtTol(c.pred_error_mm, unit)})` : `Holds ±${fmtTol(tol, unit)}`}.` : '';
    const pred = c.pred_error_mm != null ? `predicted error ${fmtTol(c.pred_error_mm, unit)}` : '';
    const bound = c.binding ? `feed set by ${bindWord(c.binding).split(' (')[0]}` : '';
    const more = [pred, bound].filter(Boolean).join('; ');
    // what the cut does at the stock bottom and why (the server's line for each through-feature: tools/intent/stack.py)
    const bottom = ((result.stack || {}).lines || {})[fid];
    // a wide V-carve: a flat cutter clears its floor before the V-bit (tools/intent/kinds.py clearing)
    const tool = c.clearing ? `${words(c.clearing.tool)} clears, then ${words(c.tool)}` : words(c.tool);
    const bt = bottom ? ` ${mmInText(bottom[0].toUpperCase() + bottom.slice(1))}.` : '';
    return { fid, name: f.name, ok: !misses, bottom: bottom || null, tool, how: howWords(c, +f.depth), time: fmtSecs(c.path_s ?? c.time_s),
      tol: tol && c.pred_error_mm != null ? `±${fmtTol(tol, unit)}` : '', pred: c.pred_error_mm != null ? `±${fmtTol(c.pred_error_mm, unit)}` : '', bottomText: bt.trim(),
      text: `${f.name}: ${tool}, ${howWords(c, +f.depth)}, about ${fmtSecs(c.path_s ?? c.time_s)}.${holds}${bt}`,
      detail: `${f.name}: ${passWords(c, +f.depth)}${more ? `; ${more}` : ''}.` };
  });
}

const PARAM_WORDS = { kn_per_mm2: 'cutting force per chip area', stiffness: 'stiffness', chatter: 'chatter limit', runout: 'runout', lost_motion: 'lost motion' };
/** a profile parameter key in a machinist's words */
export function paramWord(p) {
  const q = String(p).replace(/[^a-z0-9]/gi, '').toLowerCase();
  const k = Object.keys(PARAM_WORDS).find(x => q.includes(x.replace(/_/g, '')));
  return k ? PARAM_WORDS[k] : String(p).replace(/[_.]/g, ' ');
}

/** The Plan step's question for a mill part whose outline goes through it (tools/intent/fixture.py
 *  hold_question): one choice row per way the planner can hold it, in the person's units. */
export const HOLD_WORDS = {
  softjaws: (t, part) => [`Leave ${t} under it and face it off in soft jaws`, `Setup 2 flips it into soft jaws OtterCNC designs from the part and faces the ${t} off.`],
  vise: (t, part) => [`Leave ${t} under it and face it off flipped in the vise`, `Setup 2 flips it onto parallels in the vise, held by its square sides, and faces the ${t} off.`],
  mine: (t, part) => [`Leave ${t} under it; I'll take it off my own way`, `One setup: the outline stops at the part's bottom (${part}) and the rest is yours to remove.`],
  blank: () => ['No extra stock; I\'ll hold it my own way', 'The outline cuts the blank\'s full depth: say on Setup what is under and around it, and the plan checks the cutter clears them.'],
};
export function holdQuestion(ask, unit = lenUnit()) {
  const t = lenText(ask.faceoff_mm, unit, 2), part = lenText(ask.part_mm, unit, 2);
  return {
    title: 'The outline goes through the part. How do you want to hold it?',
    line: 'A vise holds the blank by its sides, so the cut that frees the part needs stock under it or another way to hold it.',
    options: (ask.options || []).filter(o => HOLD_WORDS[o]).map(o => { const [title, sub] = HOLD_WORDS[o](t, part); return { value: o, title, sub }; }),
  };
}

export const SETUP_ITEMS = [
  ['material', 'Material', 'Put the stock on the bed and measure it.'],
  ['stack', 'Under and around', 'What the stock sits on and what holds it. The plan cuts to match: into a sacrificial sheet, clear of parallels and clamps.'],
  ['space', 'Space', 'The stock must sit inside the machine\'s reach, clear of the keep-out zones.'],
  ['stock', 'Stock position', 'Check where the stock sits in the 3D view against the real bed.'],
  ['clamps', 'Clamps', 'Clamp it outside the cut. A clamp the camera sees inside the toolpath sends you back to the plan.'],
  ['tool', 'Tool', 'Put the plan\'s first tool in the spindle.'],
  ['zero', 'Zero', 'Jog to the stock\'s front-left top corner and set work zero.'],
  ['post', 'Job', 'Write the job for this machine and load it.'],
];
/** a Haas: the machinist jogs, loads tools and sets offsets at the control; OtterCNC writes the program */
export const HAAS_SETUP_ITEMS = [
  ['material', 'Material', 'Put the stock in the vise or on the table and measure it.'],
  ['stack', 'Workholding', 'What the stock sits on and what holds it: vise, parallels, clamps or a fixture. The plan keeps every cut off them, including where the profile breaks through.'],
  ['space', 'Space', 'The stock and its workholding must sit inside the travels, clear of the tool changer.'],
  ['tool', 'Tools', 'Load the plan\'s tools at the control with their length offsets set.'],
  ['zero', 'Work offset', 'Set the work offset at the control on the stock\'s front-left top corner (G54 unless you pick another on Cut).'],
  ['post', 'Program', 'Write the job. Cut saves it as a Haas program for the control.'],
];
/** how many setup items are done and whether all are */
export function setupProgress(setup, list = SETUP_ITEMS) {
  const items = (setup && setup.items) || {};
  const done = list.filter(([k]) => items[k]).length;
  return { done, total: list.length, complete: done === list.length };
}

// the program lifts this far above the top of the stock between cuts (tools/cam/tools.py SAFE_Z)
export const SAFE_Z_MM = 3;
/**
 * Will the cut fit the machine at this work zero? Work zero is the stock's front-left top corner;
 * the blank runs +X and +Y from it and the cut goes `depth` down from it, with the tool lifting
 * SAFE_Z_MM above. box = the homed box {lo: [x, y, z], hi: [x, y, z]} in machine mm.
 * -> [] when it fits, else one plain line per axis that does not (Setup says it before Cut does).
 */
export function reachProblems(wz, blank, box, depth, unit = 'mm', clear = SAFE_Z_MM) {
  const L = mm => lenText(mm, unit, 1);
  if (!wz || wz.some(v => v == null) || !box || !box.lo || !box.hi) return [];
  const span = [[wz[0], wz[0] + blank.x], [wz[1], wz[1] + blank.y], [wz[2] - depth, wz[2] + clear]];
  const words = ['X', 'Y', 'Z'];
  const out = [];
  span.forEach(([lo, hi], i) => {
    const under = box.lo[i] - lo, over = hi - box.hi[i];
    if (under > 1e-6 || over > 1e-6) {
      const by = Math.max(under, over);
      out.push(i === 2
        ? (over > 1e-6 ? `Z: the tool needs ${L(clear)} above the stock top to move between cuts; this zero leaves ${L(Math.max(0, clear - over))}. Set Z zero at least ${L(over)} lower.`
          : `Z: the cut goes ${L(depth)} down and the machine reaches only ${L(Math.max(0, depth - under))} below this zero.`)
        : `${words[i]}: the stock reaches ${L(by)} past the machine's travel at this zero.`);
    }
  });
  return out;
}

/** the size Check measures on a feature */
export function nominal(f) {
  const g = f.geometry || {};
  if (g.dia != null) return { what: 'diameter', mm: g.dia };
  if (g.rect) return { what: 'width', mm: +(g.rect[2] - g.rect[0]).toFixed(4) };
  if (g.a && g.b && g.width > 0) return { what: 'width', mm: g.width }; // a slot of a drawn width: the size it is held to
  if (g.a && g.b) return { what: 'length', mm: +Math.hypot(g.b[0] - g.a[0], g.b[1] - g.a[1]).toFixed(4) };
  // an outline drawn as a polygon (an imported part): its overall width, what calipers measure
  if (Array.isArray(g.polygon) && g.polygon.length > 2) {
    const xs = g.polygon.map(p => +p[0]);
    return { what: 'width', mm: +(Math.max(...xs) - Math.min(...xs)).toFixed(4) };
  }
  return { what: 'depth', mm: f.depth };
}

/** why Check cannot send yet ('' = it can): measurements go into the machine's history next to the
 *  plan's prediction, so they must come from a real cut of the current plan (beginner M10) */
export function checkBlocked(doc) {
  const j = (doc && doc.job) || {};
  const cut = j.cut || {};
  const stale = new Set(j.stale || []);
  if (!j.plan || !j.plan.ok) return 'Plan the part first: Check compares the cut part with its plan';
  const older = cut.job_id && j.setup && j.setup.job_id && !programsOf(j).includes(cut.job_id);
  if (!cutAllDone(j) && !(older && (cut.real_done || cut.done))) {
    const n = programsOf(j).length, k = programsCut(j).length;
    return n > 1 && k ? `Cut every tool's program first: ${k} of ${n} are cut` : 'Cut the part first: Check measures a part this plan made';
  }
  if (stale.has('plan') || stale.has('setup') || stale.has('cut')) return 'The part changed since it was cut: plan, set up and cut it again before checking';
  if (older) return 'This cut ran an older program: cut the current one before checking';
  return '';
}

/** Check: only the features marked fit or tolerance, with nominal, prediction and result */
export function checkRows(features, choices, measured) {
  return features.filter(f => ['fit', 'tolerance'].includes(f.matters)).map(f => {
    const n = nominal(f);
    const m = measured.get(f.id);
    const tol = f.intent.tolerance_mm;
    const pred = choices && choices[f.id] ? choices[f.id].pred_error_mm : null;
    const err = m == null ? null : +(m - n.mm).toFixed(4);
    return { feature: f.name, id: f.id, what: n.what, nominal_mm: n.mm, tolerance_mm: tol, predicted_error_mm: pred,
      measured_mm: m ?? null, error_mm: err, ok: m == null ? null : Math.abs(err) <= tol + 1e-9 };
  });
}

/** the MCP launch for each client, as text to paste (the token only when pairing is required) */
export function snippets({ launch, platform }) {
  // launch: the server's mcp_launch (the packaged app runs itself with --mcp; a checkout runs uv).
  // Each client's setup names it (STUDIO_AGENT), so Studio says "Claude Code connected".
  const { command, args = [], env: base = {} } = launch || {};
  const named = n => ({ ...base, STUDIO_AGENT: n });
  const server = env => (Object.keys(env).length ? { command, args, env } : { command, args });
  const q = s => (platform === 'win' ? `"${s}"` : `'${s}'`);
  const qa = a => (/[\s"']/.test(a) ? q(a) : a);
  // Windows: a PowerShell line (the default terminal). cmd's `set K=v && ...` kept the space before
  // && in the value, so the token never matched (hunt 2, settings minor 7).
  const anyEnv = platform === 'win'
    ? `${Object.entries(base).map(([k, v]) => `$env:${k}='${v}'; `).join('')}& ${q(command)} ${args.map(qa).join(' ')}`
    : `${Object.entries(base).map(([k, v]) => `${k}=${v} `).join('')}${qa(command)} ${args.map(qa).join(' ')}`;
  return [
    ['Claude Code', 'Run once in a terminal:', `claude mcp add --scope user ottercnc ${Object.entries(named('Claude Code')).map(([k, v]) => `-e ${k}=${q(v)} `).join('')}-- ${qa(command)} ${args.map(qa).join(' ')}`],
    ['Cursor', '~/.cursor/mcp.json, inside "mcpServers":', JSON.stringify({ ottercnc: server(named('Cursor')) }, null, 2)],
    ['VS Code', '.vscode/mcp.json, inside "servers":', JSON.stringify({ ottercnc: { type: 'stdio', ...server(named('VS Code')) } }, null, 2)],
    ['Other', platform === 'win' ? 'A stdio MCP server: command and environment (as one PowerShell line)' : 'A stdio MCP server: command and environment', anyEnv],
  ];
}

/** the tools in the order the written jobs run them (the first is the job Write and load puts in
 *  Control, so the Setup step's "first" matches what Cut runs); the feature order only when the
 *  result has no jobs */
export function jobTools(res) {
  const fromJobs = ((res && res.jobs) || []).map(j => j.tool).filter(Boolean);
  const fromChoices = Object.values((res && res.choices) || {}).filter(Boolean).map(c => c.tool);
  return [...new Set(fromJobs.length ? fromJobs : fromChoices)];
}

/** an M0 prompt in the person's words: the feature's name, not its id, and no line number
 *  ("Set the router to DIAL 4 (~22000 rpm) for Hole1, let it settle, then press Continue.") */
export function pauseWords(text, doc) {
  let t = String(text || '').trim();
  if (!t) return 'The program stopped for you (M0): press Continue when ready.';
  const feats = doc ? doc.setups.flatMap(s => s.features) : [];
  for (const f of feats) if (f.id && f.name) t = t.split(f.id).join(f.name);
  t = t.replace(/\s*\(M0, line \d+\)\s*$/, '').replace(/^M0\/M1 at line \d+: press Continue$/, 'The program stopped for you');
  t = t.charAt(0).toUpperCase() + t.slice(1);
  return /continue/i.test(t) ? `${t.replace(/\.$/, '')}.` : `${t.replace(/\.$/, '')}, then press Continue.`;
}
