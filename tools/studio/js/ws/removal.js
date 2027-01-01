// The stock-removal preview for a 2.5D plan: the plan's tool-centre paths (stock coordinates,
// front-left-top 0,0,0, Z down negative) carved into a heightfield of the stock top, every job
// with its own tool radius. Flat tools and V-bits; a ball's shape is not modelled.
import { createHeightmap, carveTo } from './stocksim.js';
import { stockFrame, TOOLS } from './doc.js';

/** a V-bit's half-width per mm of depth (0 = flat), read from the angle in its name */
export const veeOf = k => { const m = /(\d+)° (V|engraver)/.exec((TOOLS.find(t => t.value === String(k)) || {}).label || ''); return m ? Math.tan(+m[1] * Math.PI / 360) : 0; };
/** the cutter a program was planned with: its own record, or for a plan kept from before there was one, the list's */
export function cutterOf(job) {
  if (job.cutter) return job.cutter;
  const vee = veeOf(job.tool);
  return { kind: vee ? 'vee' : 'flat', dia_mm: (TOOLS.find(t => t.value === String(job.tool)) || {}).dia || 3.175, angle_deg: vee ? Math.atan(vee) * 360 / Math.PI : 0 };
}

/** {hm, size [x, y, z], removed_mm3} or null when the plan has no path */
export function removalFromPlan(plan, setup, diaOf, veeOf = () => 0) {
  const jobs = ((plan && plan.jobs) || []).filter(j => Array.isArray(j.path) && j.path.length > 1);
  if (!jobs.length) return null;
  const fr = stockFrame(setup);
  const hm = createHeightmap(fr.x, fr.y, fr.z, 0.2);
  for (const j of jobs) {
    hm.upTo = 0;
    carveTo(hm, j.path.map(p => [p[0], p[1], Math.max(p[2], -fr.z)]), j.path.length - 1, Math.max(0.05, (diaOf(j.tool) || 3) / 2), veeOf(j.tool));
  }
  hm.version++;
  let removed = 0;
  for (let j = 0; j < hm.ny - 1; j++) for (let i = 0; i < hm.nx - 1; i++) {
    const k = j * hm.nx + i;
    removed += -(hm.h[k] + hm.h[k + 1] + hm.h[k + hm.nx] + hm.h[k + hm.nx + 1]) / 4 * hm.cell * hm.cell;
  }
  return { hm, size: [fr.x, fr.y, fr.z], removed_mm3: removed };
}

/** the plan's programs as one: {job: {path, segments, ...}, parts: [{tool, from, to}]} (point indices) */
export function mergedJob(plan) {
  const jobs = ((plan && plan.jobs) || []).filter(j => Array.isArray(j.path) && j.path.length > 1);
  if (!jobs.length) return null;
  const path = [], segments = [], pauses = {}, parts = [];
  for (const j of jobs) {
    const from = path.length;
    if (from) {   // the next tool starts over the blank: up first, then across, never through it
      const up = Math.max(5, path[from - 1][2], j.path[0][2]), a = path[from - 1], b = j.path[0];
      path.push([a[0], a[1], up, 5000], [b[0], b[1], up, 5000]);
      segments.push({ kind: 'air' }, { kind: 'air' });
    }
    const at = path.length;
    j.path.forEach((p, i) => { path.push(p); segments.push((j.segments || [])[i] || {}); });
    for (const [k, v] of Object.entries(j.pauses || {})) pauses[at + +k] = v;
    parts.push({ tool: String(j.tool), from: at, to: path.length - 1, cutter: cutterOf(j) });
  }
  return { job: { ...jobs[0], name: jobs.length > 1 ? 'All tools' : jobs[0].name, path, segments, pauses }, parts };
}
