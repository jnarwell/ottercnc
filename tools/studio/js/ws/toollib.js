// The shop's tool library on the client (GET /api/tools: in_library rows first, then catalog
// tools the shop does not own). Pure helpers, mirrored from tools/intent/toollib.py.
import { MATERIALS } from './doc.js';

export const KINDS = [['flat', 'Flat end mill'], ['ball', 'Ball end mill'], ['vee', 'V-bit'], ['chamfer', 'Chamfer mill'], ['drill', 'Twist drill'], ['spot', 'Spot drill']];
export const PLANNED = ['flat', 'vee', 'chamfer', 'drill', 'spot']; // kinds the planner cuts with today (ball: not yet)
const INCH = 25.4;

export function fraction(mm) {
  for (const d of [2, 4, 8, 16, 32, 64]) {
    const n = (mm / INCH) * d;
    if (Math.abs(n - Math.round(n)) < 1e-3) { const k = Math.round(n); return k % d ? `${k}/${d}"` : `${k / d}"`; }
  }
  return `${+(+mm).toFixed(3)} mm`;
}
const kindWord = t => (t.kind === 'vee' ? `${t.angle_deg ?? ''}° V` : t.kind === 'chamfer' ? `${t.angle_deg ?? ''}° chamfer` : t.kind === 'spot' ? `${t.angle_deg ?? ''}° spot` : t.kind === 'drill' && t.angle_deg ? `${t.angle_deg}° drill` : t.kind);
export const toolTag = k => (/^\d+$/.test(String(k)) ? `T${k}` : String(k));
export const toolLabel = t => `${toolTag(t.key)} · ${fraction(t.dia_mm)} ${t.flutes}FL ${kindWord(t)}`;

/** keys a plan may use for this material: in the library, on the shelf, a kind the planner cuts, allowed here */
export function forMaterial(lib, material) {
  const m = MATERIALS.find(x => x.value === material);
  const g = m ? m.group : null;
  return lib.filter(t => t.in_library && (t.count ?? 1) > 0 && PLANNED.includes(t.kind) && (!t.materials || !t.materials.length || t.materials.includes(g))).map(t => t.key);
}
/** keys not on the shelf (not in the library, or none left) */
export function missingTools(lib, keys) {
  const have = new Set(lib.filter(t => t.in_library && (t.count ?? 1) > 0).map(t => t.key));
  return [...new Set(keys.map(String))].filter(k => !have.has(k));
}

/** what an import did, in one line: machines added or already here, tools added or renumbered */
export function importWords(d, from) {
  const nm = id => (d.names && d.names[id]) || id;  // the machine's name, not its id (round 2, m17)
  if (!d.added_all && !d.already_here) return `Added ${nm(d.added)} from ${from}`;
  const list = a => a.map(nm).join(', ');
  const parts = [];
  if ((d.added_all || []).length) parts.push(`Added ${list(d.added_all)}`);
  if ((d.already_here || []).length) parts.push(`${list(d.already_here)} already here`);
  const ta = d.tools_added || [], tr = d.tools_renumbered || [];
  if (ta.length) parts.push(`${ta.length} ${ta.length === 1 ? 'tool' : 'tools'} added to the library${tr.length ? ` (${tr.map(([a, b]) => `their ${a} is your ${b}`).join(', ')})` : ''}`);
  else if ((d.tools_same || []).length) parts.push('Its tools are already in the library');
  return `${parts.join('. ')}. From ${from}.`;
}
