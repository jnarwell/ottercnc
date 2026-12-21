// The stock-removal preview for a 2.5D plan: the plan's tool-centre paths (stock coordinates,
// front-left-top 0,0,0, Z down negative) carved into a heightfield of the stock top, every job
// with its own tool radius. Flat-bottom stamping: a V-bit's or ball's shape is not modelled.
import { createHeightmap, carveTo } from './stocksim.js';
import { stockFrame } from './doc.js';

/** {hm, size [x, y, z], removed_mm3} or null when the plan has no path */
export function removalFromPlan(plan, setup, diaOf) {
  const jobs = ((plan && plan.jobs) || []).filter(j => Array.isArray(j.path) && j.path.length > 1);
  if (!jobs.length) return null;
  const fr = stockFrame(setup);
  const hm = createHeightmap(fr.x, fr.y, fr.z, 0.4);
  for (const j of jobs) {
    hm.upTo = 0;
    carveTo(hm, j.path.map(p => [p[0], p[1], Math.max(p[2], -fr.z)]), j.path.length - 1, Math.max(0.05, (diaOf(j.tool) || 3) / 2));
  }
  hm.version++;
  let removed = 0;
  for (let j = 0; j < hm.ny - 1; j++) for (let i = 0; i < hm.nx - 1; i++) {
    const k = j * hm.nx + i;
    removed += -(hm.h[k] + hm.h[k + 1] + hm.h[k + hm.nx] + hm.h[k + hm.nx + 1]) / 4 * hm.cell * hm.cell;
  }
  return { hm, size: [fr.x, fr.y, fr.z], removed_mm3: removed };
}
