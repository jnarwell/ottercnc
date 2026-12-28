// The shop's tool library on the client (GET /api/tools: in_library rows first, then catalog
// tools the shop does not own). Pure helpers, mirrored from tools/intent/toollib.py.
import { MATERIALS } from './doc.js';
import { lenUnit, lenText, inchText } from './units.js';

export const KINDS = [['flat', 'Flat end mill'], ['ball', 'Ball end mill'], ['vee', 'V-bit'], ['chamfer', 'Chamfer mill'], ['drill', 'Twist drill'], ['spot', 'Spot drill']];
export const PLANNED = ['flat', 'vee', 'chamfer', 'drill', 'spot']; // kinds the planner cuts with today (ball: not yet)
const INCH = 25.4;

/** an inch fraction ('3/8"') when the size is one, else null */
export function inchFraction(mm) {
  for (const d of [2, 4, 8, 16, 32, 64]) {
    const n = (mm / INCH) * d;
    if (Math.abs(n - Math.round(n)) < 1e-3) { const k = Math.round(n); return k % d ? `${k}/${d}"` : `${k / d}"`; }
  }
  return null;
}
/** a tool's size in a few characters: its inch fraction when it is one, else in the shop's units */
export function fraction(mm, unit = lenUnit()) {
  return inchFraction(mm) || (unit === 'in' ? `${+(mm / INCH).toFixed(4)} in` : `${+(+mm).toFixed(3)} mm`);
}
/** a diameter in the shop's units, with the size it is sold as when that differs ("0.2598 in (6.6 mm)",
 *  "9.525 mm (3/8")"): the length follows Settings > Units, the tool keeps its name */
export function diaText(mm, unit = lenUnit()) {
  if (mm == null || !Number.isFinite(+mm)) return '-';
  const f = inchFraction(mm);
  const main = lenText(mm, unit, 3);
  if (f) return `${main} (${f})`;
  return unit === 'in' ? `${main} (${+(+mm).toFixed(3)} mm)` : main;
}
const kindWord = t => (t.kind === 'vee' ? `${t.angle_deg ?? ''}° V` : t.kind === 'chamfer' ? `${t.angle_deg ?? ''}° chamfer` : t.kind === 'spot' ? `${t.angle_deg ?? ''}° spot` : t.kind === 'drill' && t.angle_deg ? `${t.angle_deg}° drill` : t.kind);
/** a cutter as a person says it: '1/4" flat end mill', '60° V-bit, 1/2"'. A name the person typed wins;
 *  the catalog's own names ("#201 1/4" 3-flute flat") carry a maker's number, so they are not used. */
export function cutterName(t) {
  const nm = String(t.name || '');
  if (nm && !/^#\d/.test(nm)) return nm;
  const d = fraction(t.nominal_dia_mm ?? t.dia_mm), a = t.angle_deg ? `${+t.angle_deg}° ` : '';
  if (t.kind === 'vee') return /engraver/i.test(nm) ? `${a}engraver` : `${a}V-bit, ${d}`;
  if (t.kind === 'chamfer') return `${a}chamfer mill, ${d}`;
  if (t.kind === 'spot') return `${a}spot drill, ${d}`;
  if (t.kind === 'drill') return `${d} twist drill`;
  return `${d} ${/downcut/i.test(nm) ? 'downcut ' : t.kind === 'ball' ? 'ball ' : 'flat '}end mill`;
}
export const cutterSub = t => (t.kind === 'drill' ? (t.angle_deg ? `${+t.angle_deg}° point` : 'Drill') : `${t.flutes} ${+t.flutes === 1 ? 'flute' : 'flutes'}`);

/** the shop's cutters as the equipment ids tests ask for (learn/catalog.py: "1/8 in 2-flute flat end
 *  mill", "1/4 in 3-flute flat end mill", "V-bit"): any cutter that is one counts, whoever made it */
export function testCutters(rows) {
  const has = f => rows.some(t => t.in_library && (t.count ?? 1) > 0 && f(t));
  const is = (mm, n) => t => t.kind === 'flat' && Math.abs((t.nominal_dia_mm ?? t.dia_mm) - mm) < 0.01 && +t.flutes === n;
  return [['tool_102', has(is(3.175, 2))], ['tool_201', has(is(6.35, 3))], ['v_bit', has(t => t.kind === 'vee')]];
}
export const toolTag = k => (/^\d+$/.test(String(k)) ? `T${k}` : String(k));
export const toolLabel = t => `${toolTag(t.key)} · ${fraction(t.dia_mm)} ${t.flutes}FL ${kindWord(t)}`;

/** keys a plan may use for this material: in the library, on the shelf, a kind the planner cuts, allowed here */
export function forMaterial(lib, material) {
  const m = MATERIALS.find(x => x.value === material);
  const g = m ? m.group : null;
  return lib.filter(t => t.in_library && t.for_this !== false && (t.count ?? 1) > 0 && PLANNED.includes(t.kind) && (!t.materials || !t.materials.length || t.materials.includes(g))).map(t => t.key);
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

/** a tool's name as shown, with its diameter in the shop's units when the name says another unit
 *  ("6.6 mm" in an inch shop reads "6.6 mm (0.2598 in)"; "1/4 in" stays as it is) */
export function nameInUnits(name, mm, unit = lenUnit()) {
  const n = String(name || '');
  if (!(mm > 0)) return n;
  const other = unit === 'in' ? /\bmm\b/i : /\bin\b|"/i;
  if (n && !other.test(n)) return n;
  const d = unit === 'in' ? `${inchText(mm / 25.4)} in` : `${+mm.toFixed(3)} mm`;
  return n ? `${n} (${d})` : d;
}
