// The job flow's rules with no DOM: step states, what a change makes stale, the plan in words,
// setup progress, what Check measures, and the assistant setup snippets. Tested in node.
import { fmt } from '../core/dom.js';
import { TOOLS } from '../ws/doc.js';
import { bindWord } from '../ws/bindings.js';

export const STEPS = [['part', 'Part'], ['plan', 'Plan'], ['setup', 'Setup'], ['cut', 'Cut'], ['check', 'Check']];
export const PRIORITY = [['fastest', 'Fastest'], ['balanced', 'Balanced'], ['accurate', 'Safest']];

export const fmtSecs = s => (s == null || !Number.isFinite(+s) ? '—' : s < 60 ? `${Math.round(s)} s` : `${Math.floor(s / 60)} min ${String(Math.round(s % 60)).padStart(2, '0')} s`);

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
  const cut = job.cut || {};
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

const STRAT = s => String(s || '').replace('rough+finish', 'roughed, then finished').replace(/^single$/, 'in one pass');
const toolName = k => { const t = TOOLS.find(x => x.value === String(k)); return t ? t.label.replace(/^T\d+ · /, '') : `T${k}`; };

/** the features that got a plan: a feature the solver could not plan has choice null (C2) */
export const plannedChoices = result => Object.entries((result && result.choices) || {}).filter(([, c]) => c && typeof c === 'object');

/** the worst predicted error over the planned features, or null when nothing was planned */
export function worstError(result) {
  const errs = plannedChoices(result).map(([, c]) => c.pred_error_mm).filter(v => v != null && Number.isFinite(+v));
  return errs.length ? Math.max(0, ...errs) : null;
}

/** the solver's reasons in words, with feature names instead of ids: "Outline: no plan meets …" */
export function planErrors(result, doc) {
  const byId = Object.fromEntries((doc ? doc.setups.flatMap(s => s.features) : []).map(f => [f.id, f.name]));
  return ((result && result.errors) || []).map(e => String(e).replace(/^([A-Za-z0-9_-]+):\s*/, (m, id) => (byId[id] ? `${byId[id]}: ` : m)));
}

/** the plan in words, one line per feature; ok is false where the prediction misses the tolerance
 *  or the solver found no plan for it */
export function planWords(result, doc) {
  const byId = Object.fromEntries(doc.setups.flatMap(s => s.features).map(f => [f.id, f]));
  return Object.entries(result.choices || {}).map(([fid, c]) => {
    const f = byId[fid] || { name: fid, intent: {} };
    if (!c || typeof c !== 'object') return { fid, name: f.name, ok: false, text: `${f.name}: no plan holds what you asked for on this machine.` };
    const tol = f.intent && f.intent.tolerance_mm;
    if (!c) return { fid, name: f.name, ok: false, text: `${f.name}: no plan the model predicts holds ${tol ? `±${fmt(tol, 3)} mm` : 'what it needs'} on this machine. Loosen the tolerance, or see how it was chosen below.` };
    const misses = c.pred_error_mm != null && tol ? c.pred_error_mm > tol : false;
    const holds = c.pred_error_mm != null && tol
      ? `${misses ? 'MISSES' : 'holds'} ±${fmt(tol, 2)} (predicted ${fmt(c.pred_error_mm * 1000, 0)} µm)` : '';
    const bound = c.binding ? `; feed set by ${bindWord(c.binding).split(' (')[0]}` : '';
    return { fid, name: f.name, ok: !misses,
      text: `${f.name}: ${toolName(c.tool)}, ${STRAT(c.strategy)}, ${fmt(c.ap_mm, 2)} mm per pass, about ${fmtSecs(c.time_s)}. ${holds}${bound}.` };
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
  ['stock', 'Stock on the twin', 'Check where the stock sits on the twin (right) against the real bed.'],
  ['clamps', 'Clamps', 'Clamp it outside the cut. Clamps the camera sees inside the toolpath send you back to the plan.'],
  ['tool', 'Tool', 'Put the plan\'s first tool in the spindle.'],
  ['zero', 'Zero', 'Jog to the stock\'s front-left top corner and set work zero.'],
  ['post', 'Job', 'Write the job for this machine and load it.'],
];
/** how many setup items are done and whether all are */
export function setupProgress(setup) {
  const items = (setup && setup.items) || {};
  const done = SETUP_ITEMS.filter(([k]) => items[k]).length;
  return { done, total: SETUP_ITEMS.length, complete: done === SETUP_ITEMS.length };
}

/** the size Check measures on a feature */
export function nominal(f) {
  const g = f.geometry || {};
  if (g.dia != null) return { what: 'diameter', mm: g.dia };
  if (g.rect) return { what: 'width', mm: +(g.rect[2] - g.rect[0]).toFixed(4) };
  if (g.a && g.b) return { what: 'length', mm: +Math.hypot(g.b[0] - g.a[0], g.b[1] - g.a[1]).toFixed(4) };
  return { what: 'depth', mm: f.depth };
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
export function snippets({ toolsDir, url, token, platform }) {
  const env = token ? { STUDIO_URL: url, STUDIO_TOKEN: token } : { STUDIO_URL: url };
  const args = ['run', '--directory', toolsDir, 'python', '-m', 'agentapi.mcp_server'];
  const server = { command: 'uv', args, env };
  const q = s => (platform === 'win' ? `"${s}"` : `'${s}'`);
  const anyEnv = platform === 'win'
    ? `${Object.entries(env).map(([k, v]) => `set ${k}=${v}`).join(' && ')} && uv ${args.join(' ')}`
    : `${Object.entries(env).map(([k, v]) => `${k}=${v}`).join(' ')} uv ${args.join(' ')}`;
  return [
    ['Claude Code', 'Run once in a terminal:', `claude mcp add studio ${Object.entries(env).map(([k, v]) => `-e ${k}=${q(v)}`).join(' ')} -- uv ${args.map(a => (a.includes(' ') ? q(a) : a)).join(' ')}`],
    ['Claude Desktop', 'Settings > Developer > Edit Config, add inside "mcpServers":', JSON.stringify({ studio: server }, null, 2)],
    ['Cursor', '.cursor/mcp.json (project) or ~/.cursor/mcp.json, inside "mcpServers":', JSON.stringify({ studio: server }, null, 2)],
    ['VS Code', '.vscode/mcp.json, inside "servers":', JSON.stringify({ studio: { type: 'stdio', ...server } }, null, 2)],
    ['Any MCP client', 'A stdio MCP server: command and environment', anyEnv],
  ];
}
