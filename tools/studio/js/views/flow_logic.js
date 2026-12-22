// The job flow's rules with no DOM: step states, what a change makes stale, the plan in words,
// setup progress, what Check measures, and the assistant setup snippets. Tested in node.
import { fmt } from '../core/dom.js';
import { TOOLS } from '../ws/doc.js';
import { bindWord } from '../ws/bindings.js';
import { fmtTol, tolUnit, lenText } from '../ws/units.js';

export const STEPS = [['part', 'Part'], ['plan', 'Plan'], ['setup', 'Setup'], ['cut', 'Cut'], ['check', 'Check']];
export const PRIORITY = [['fastest', 'Fastest'], ['balanced', 'Balanced'], ['accurate', 'Safest']];

export const fmtSecs = s => (s == null || !Number.isFinite(+s) ? '-' : s < 60 ? `${Math.round(s)} s` : `${Math.floor(s / 60)} min ${String(Math.round(s % 60)).padStart(2, '0')} s`);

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
  const cutDone = !!(cut.done || cut.real_done);
  // a cut on this job's program means its setup happened, whatever was ticked (C7)
  // (a run on the program written since the last change counts even when setup was marked stale)
  const ranCurrent = (cutDone || cut.air_done) && cut.job_id && j.setup && cut.job_id === j.setup.job_id;
  if (st.setup !== 'done' && (ranCurrent || ((cutDone || cut.air_done) && st.setup !== 'stale' && !stale.has('setup')))) st.setup = 'done';
  st.cut = cutDone ? (stale.has('cut') ? 'stale' : 'done') : st.setup === 'done' || cut.air_done ? 'needs' : 'todo';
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
  // a newly written program starts its own record: an older program's air or real cut does not count
  const cut = job.cut && job.cut.job_id === id ? job.cut : {};
  const pr = js.progress || {};
  const next = { ...cut, job_id: id };
  let changed = false;
  if ((js.air_done || (pr.mode === 'air' && pr.state === 'done')) && !cut.air_done) { next.air_done = now; changed = true; }
  if (pr.mode === 'real' && pr.state === 'done' && !cut.real_done) { next.real_done = now; next.air_done = next.air_done || now; changed = true; }
  return changed ? next : null;
}

/** is the program loaded in Control this job's own? */
export function ownProgram(job, js) {
  const id = job && job.setup && job.setup.job_id;
  return { id: id || null, mine: !!(id && js && js.loaded && js.id === id), other: !!(js && js.loaded && js.id !== id) ? String(js.id).split('/').pop() : null };
}

/** a change at one step makes every later step stale */
export function markStale(job, from) {
  const order = STEPS.map(s => s[0]);
  const later = order.slice(order.indexOf(from) + 1);
  return { ...job, stale: [...new Set([...(job.stale || []), ...later])] };
}

/** how the feature is cut, in passes: "12 passes of 0.50 mm" (the passes form the wall), or
 *  "roughed in 12 passes of 0.50 mm, then finished in 2 passes of 3.00 mm" */
function passWords(c, depth) {
  const n = (k, one, many) => `${k} ${k === 1 ? one : many}`;
  const levels = depth > 0 && c.ap_mm > 0 ? Math.max(1, Math.ceil(depth / c.ap_mm - 1e-9)) : null;
  const rough = levels ? `${n(levels, 'pass', 'passes')} of ${fmt(c.ap_mm, 2)} mm` : `${fmt(c.ap_mm, 2)} mm per pass`;
  if (!String(c.strategy || '').startsWith('rough+finish')) return rough;
  const fin = c.finish_passes ? `${n(c.finish_passes, 'pass', 'passes')} of ${fmt(c.finish_ap_mm, 2)} mm` : 'a light pass';
  return `roughed in ${rough}${c.allowance_mm > 0 ? ` leaving ${fmt(c.allowance_mm, 2)} mm` : ''}, then finished in ${fin}`;
}
const STRAT = s => String(s || '').replace('rough+finish', 'roughed, then finished').replace(/^single$/, 'in one pass');
const toolName = k => { const t = TOOLS.find(x => x.value === String(k)); return t ? t.label.replace(/^T\d+ · /, '') : /^\d+$/.test(String(k)) ? `T${k}` : String(k); };  // a Haas's tools are already T<n>

/** the plan's tools in the order the programs run them (result.jobs: one program per tool, in
 *  cutting order), so Setup's "first tool" is the one Cut loads (beginner M9) */
export function toolsInOrder(result) {
  const fromJobs = ((result && result.jobs) || []).map(j => j && j.tool).filter(x => x != null);
  const fromChoices = plannedChoices(result).map(([, c]) => c.tool).filter(x => x != null);
  return [...new Set((fromJobs.length ? fromJobs : fromChoices).map(String))];
}
/** a tool in words: "#102 (1/8" 2FL flat)" */
export const toolWords = k => { const n = toolName(k); if (!/^\d+$/.test(String(k))) return n; return n === `T${k}` ? `#${k}` : `#${k} (${n})`; };  // a Haas's tools are already T<n>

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

export function planErrors(result, doc) {
  const byId = Object.fromEntries((doc ? doc.setups.flatMap(s => s.features) : []).map(f => [f.id, f.name]));
  return ((result && result.errors) || []).map(e => String(e).replace(/^([A-Za-z0-9_-]+):\s*/, (m, id) => (byId[id] ? `${byId[id]}: ` : m)));
}

/** the plan in words, one line per feature; ok is false where the prediction misses the tolerance
 *  or the solver found no plan for it */
export function planWords(result, doc, unit = tolUnit()) {
  const byId = Object.fromEntries(doc.setups.flatMap(s => s.features).map(f => [f.id, f]));
  return Object.entries(result.choices || {}).map(([fid, c]) => {
    const f = byId[fid] || { name: fid, intent: {} };
    if (!c || typeof c !== 'object') return { fid, name: f.name, ok: false, text: `${f.name}: no plan holds what you asked for on this machine.` };
    const tol = f.intent && f.intent.tolerance_mm;
    if (!c) return { fid, name: f.name, ok: false, text: `${f.name}: no plan the model predicts holds ${tol ? `±${fmtTol(tol, unit)}` : 'what it needs'} on this machine. Loosen the tolerance, or see how it was chosen below.` };
    const misses = c.pred_error_mm != null && tol ? c.pred_error_mm > tol : false;
    const holds = c.pred_error_mm != null && tol
      ? ` ${misses ? 'MISSES' : 'Holds'} ±${fmtTol(tol, unit)} (predicted ${fmtTol(c.pred_error_mm, unit)})` : '';
    const bound = c.binding ? `${holds ? ';' : ''} feed set by ${bindWord(c.binding).split(' (')[0]}` : '';
    const tail = holds || bound ? `${holds}${holds ? bound : ` ${bound.trim().replace(/^f/, 'F')}`}.` : '';
    return { fid, name: f.name, ok: !misses,
      text: `${f.name}: ${toolName(c.tool)}, ${passWords(c, +f.depth)}, about ${fmtSecs(c.time_s)}.${tail}` };
  });
}

const PARAM_WORDS = { kn_per_mm2: 'cutting force per chip area', stiffness: 'stiffness', chatter: 'chatter limits', runout: 'runout', lost_motion: 'lost motion' };
/** a profile parameter key in a machinist's words */
export function paramWord(p) {
  const q = String(p).replace(/[^a-z0-9]/gi, '').toLowerCase();
  const k = Object.keys(PARAM_WORDS).find(x => q.includes(x.replace(/_/g, '')));
  return k ? PARAM_WORDS[k] : String(p).replace(/[_.]/g, ' ');
}

export const SETUP_ITEMS = [
  ['material', 'Material', 'Put the stock on the bed and measure it.'],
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
  ['space', 'Space', 'The stock and its workholding must sit inside the travels, clear of the tool changer.'],
  ['clamps', 'Workholding', 'Vise jaws, parallels and clamps clear of every cut, including where the profile breaks through.'],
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
  if (g.a && g.b) return { what: 'length', mm: +Math.hypot(g.b[0] - g.a[0], g.b[1] - g.a[1]).toFixed(4) };
  return { what: 'depth', mm: f.depth };
}

/** why Check cannot send yet ('' = it can): measurements go into the machine's history next to the
 *  plan's prediction, so they must come from a real cut of the current plan (beginner M10) */
export function checkBlocked(doc) {
  const j = (doc && doc.job) || {};
  const cut = j.cut || {};
  const stale = new Set(j.stale || []);
  if (!j.plan || !j.plan.ok) return 'Plan the part first: Check compares the cut part with its plan';
  if (!(cut.real_done || cut.done)) return 'Cut the part first: Check measures a part this plan made';
  if (stale.has('plan') || stale.has('setup') || stale.has('cut')) return 'The part changed since it was cut: plan, set up and cut it again before checking';
  if (cut.job_id && j.setup && j.setup.job_id && cut.job_id !== j.setup.job_id) return 'This cut ran an older program: cut the current one before checking';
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
  const anyEnv = platform === 'win'
    ? `${Object.entries(base).map(([k, v]) => `set ${k}=${v} && `).join('')}${qa(command)} ${args.map(qa).join(' ')}`
    : `${Object.entries(base).map(([k, v]) => `${k}=${v} `).join('')}${qa(command)} ${args.map(qa).join(' ')}`;
  return [
    ['Claude Code', 'Run once in a terminal:', `claude mcp add --scope user ottercnc ${Object.entries(named('Claude Code')).map(([k, v]) => `-e ${k}=${q(v)} `).join('')}-- ${qa(command)} ${args.map(qa).join(' ')}`],
    ['Cursor', '~/.cursor/mcp.json, inside "mcpServers":', JSON.stringify({ ottercnc: server(named('Cursor')) }, null, 2)],
    ['VS Code', '.vscode/mcp.json, inside "servers":', JSON.stringify({ ottercnc: { type: 'stdio', ...server(named('VS Code')) } }, null, 2)],
    ['Other', 'A stdio MCP server: command and environment', anyEnv],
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
