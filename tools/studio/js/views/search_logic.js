// "I tried N combinations, optimised to this": the plan's own search (POST /api/intent/solve
// returns search[feature] = {tried, feasible, searched axes, the time-vs-error Pareto front, the
// chosen point, rejection counts}) as counts, a chart and the rule that picked the winner.
// Nothing here is computed beyond what the planner reported. Pure, tested in node.
import { fmt } from '../core/dom.js';
import { fmtSecs } from './flow_logic.js';
import { fmtTol, fmtLen, lenUnit, lenText, mmInText } from '../ws/units.js';

const REASON = { chatter: 'chatter', chip_max: 'chip too thick', min_chip: 'chip too thin (rubbing)', heat: 'tool heat', tool_wear: 'tool wear',
  tolerance: 'misses the tolerance', deflection: 'deflection', power: 'spindle power' };
const reasonWord = k => REASON[k] || String(k).replace(/_/g, ' ');

/** totals over the features, or null when the plan carries no search */
export function searchSummary(res, doc) {
  const s = res && res.search;
  if (!s || !Object.keys(s).length) return null;
  const names = Object.fromEntries(((doc && doc.setups) || []).flatMap(x => x.features).map(f => [f.id, f.name]));
  const features = Object.entries(s).map(([fid, x]) => ({ fid, name: names[fid] || fid, ...x }));
  const strategies = new Set(features.flatMap(f => (f.searched && f.searched.strategies) || []));
  const tools = [...new Set(features.flatMap(f => (f.searched && f.searched.tools) || []))].sort();
  return { tried: features.reduce((a, f) => a + (f.tried || 0), 0), feasible: features.reduce((a, f) => a + (f.feasible || 0), 0),
    strategies: strategies.size, strategyNames: [...strategies], tools, features };
}

const um = mm => fmtTol(mm); // a prediction in the unit the tolerance was typed in
/** the rule that picked this feature's plan, with the numbers that decided it */
export function whyChosen(f) {
  const c = f.chosen;
  if (!c) {
    const top = Object.entries(f.rejected || {}).slice(0, 2).map(([k, n]) => `${reasonWord(k)} (${n.toLocaleString('en')})`);
    const hint = f.stickout_hint ? ` ${f.stickout_hint.text}.` : '';
    return `None of the ${(f.tried || 0).toLocaleString('en')} combinations holds ±${fmtTol(f.tolerance_mm)}${top.length ? `: most failed on ${top.join(' and ')}` : ''}.${hint}`;
  }
  const front = f.frontier || [];
  const fastest = front[0];
  const best = front.reduce((a, p) => (!a || p.pred_error_mm < a.pred_error_mm ? p : a), null);
  const tol = `±${fmtTol(f.tolerance_mm)}`;
  const parts = [];
  if (f.priority === 'time') parts.push(`Fastest: the least time among the plans that hold ${tol}.`);
  else if (f.priority === 'accuracy') parts.push(`Safest: the fastest plan whose predicted error is within 5 % of the ${tol} tolerance of the least there is.`);
  else parts.push(`Balanced: the fastest plan that keeps at least 25 % of the ${tol} tolerance unused, among plans at most twice the fastest's time.`);
  if (fastest && fastest !== c && fastest.time_s < c.time_s) parts.push(`The fastest on the front, ${fmtSecs(fastest.time_s)}, predicts ${um(fastest.pred_error_mm)}.`);
  if (best && best.pred_error_mm < c.pred_error_mm && f.priority !== 'accuracy') parts.push(`The most accurate, ${um(best.pred_error_mm)}, takes ${fmtSecs(best.time_s)}.`);
  parts.push(`Chosen: ${fmtSecs(c.time_s)}, predicted ${um(c.pred_error_mm)}, ${/^\d+$/.test(String(c.tool)) ? 'T' : ''}${c.tool} ${c.strategy === 'single' ? `cutting the wall at ${lenText(c.ap_mm, lenUnit(), 2)} per pass, no separate finish` : mmInText(String(c.strategy).replace('rough+finish', 'roughed then finished, leaving'))}.`);
  const rej = Object.entries(f.rejected || {});
  if (rej.length) parts.push(`${((f.tried || 0) - (f.feasible || 0)).toLocaleString('en')} combinations were refused, most for ${rej.slice(0, 2).map(([k]) => reasonWord(k)).join(' and ')}.`);
  return parts.join(' ');
}

/** chart geometry: time (x) against predicted error (y), the tolerance as a line */
export function frontierChart(f, { w = 320, h = 170, pad = 30 } = {}) {
  const front = f.frontier || [];
  if (!front.length) return null;
  const ts = front.map(p => p.time_s), es = front.map(p => p.pred_error_mm);
  const t0 = Math.min(...ts) * 0.9, t1 = Math.max(...ts) * 1.05 || 1;
  const e1 = Math.max(...es, f.tolerance_mm || 0) * 1.12 || 1;
  const X = t => pad + ((t - t0) / Math.max(1e-9, t1 - t0)) * (w - pad - 8);
  const Y = e => h - pad + 8 - (e / e1) * (h - pad - 8);
  const at = p => ({ x: X(p.time_s), y: Y(p.pred_error_mm), p });
  // the reported front is over time, error and tool wear; the line is its time-vs-error edge
  const edge = [...front].sort((a, b) => a.time_s - b.time_s || a.pred_error_mm - b.pred_error_mm)
    .reduce((acc, p) => (!acc.length || p.pred_error_mm < acc[acc.length - 1].pred_error_mm ? [...acc, p] : acc), []);
  return { w, h, pad, points: front.map(at), edge: edge.map(at), chosen: f.chosen ? at(f.chosen) : null, tolY: Y(f.tolerance_mm || 0),
    xTicks: [t0, (t0 + t1) / 2, t1].map(t => ({ x: X(t), label: fmtSecs(t) })), yTicks: [0, e1 / 2, e1].map(e => ({ y: Y(e), label: um(e) })) };
}

/** the chosen spindle speed and what set it (optimize.speed_note), or '' */
export function speedLine(f) {
  const v = f && f.speed;
  if (!v || !v.rpm) return '';
  const n = x => Math.round(x).toLocaleString('en');
  const ceiling = `${v.material} surface-speed ceiling ${n(v.vc_max_m_min)} m/min (${v.vc_source_short || v.vc_source})`;
  if (v.capped_by === 'machine') {
    return `Spindle ${n(v.rpm)} rpm: the machine's maximum. The ${ceiling} would allow ${n(v.rpm_at_vc_max)} rpm on this tool.`;
  }
  if (v.capped_by === 'heat') return `Spindle ${n(v.rpm)} rpm: held to the ${ceiling}.`;
  return `Spindle ${n(v.rpm)} rpm, ${n(v.vc_m_min)} m/min: the fastest plan the search found below the ${ceiling} and the machine's ${n(v.machine_max_rpm)} rpm.`;
}

const HOLDER_WORD = { 'router-collet': 'router collet', 'er-collet': 'ER collet', 'shrink-fit': 'shrink fit', other: 'holder' };
/** the chosen tool as held: stick-out, holder, runout and its share of the tolerance, the bend's source */
export function assemblyLine(f, u = lenUnit()) {
  const tk = f.chosen && f.chosen.tool;
  const a = tk != null && f.assembly ? f.assembly[tk] : null;
  if (!a) return '';
  const tt = /^\d+$/.test(String(tk)) ? `T${tk}` : String(tk);   // a Haas tool is already "T6"
  const held = a.stickout_mm ? `${tt} at ${+fmtLen(a.stickout_mm, u, 1)} ${u} stick-out in the ${HOLDER_WORD[a.holder] || 'router collet'}` : tt;
  const run = a.runout_um > 0
    ? `runout ${fmtTol(a.runout_um / 1000)} of the ±${fmtTol(f.tolerance_mm)} tolerance, and it caps the chip`
    : 'no runout measured';
  const bend = a.compliance_confidence === 'measured' ? 'bend measured on this assembly'
    : a.stickout_mm ? 'bend estimated from the stick-out' : 'bend estimated';
  return `${held}; ${run}; ${bend}.`;
}

/** the cut direction and what the model cannot tell apart yet: {text, tip} or null */
export function directionLine(f) {
  if (!f || !f.cut_direction) return null;
  const th = (f.open_theses || []).find(t => t.id === 'cut-direction');
  return { text: `Cuts ${f.cut_direction}. Conventional is not compared: the model can't tell them apart yet.`,
    tip: th ? `${th.text} Test: ${th.test}.` : '' };
}
