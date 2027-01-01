// The Studio document: design geometry, setups (stock, WCS, fixtures, keep-outs, post) and
// features with INTENT (not feeds). Plain JSON, immutable: every edit returns a new document
// (undo.js keeps before/after). toJobSpec() turns a setup into the intent solver's job_spec
// (tools/intent/spec.py: stock, tools, features {kind pocket|bore|slot, geometry, depth, intent}).
import { STACK_VERSION, stackForApi } from './stack.js';

// The materials library (tools/intent/spec.py, GET /api/materials). This list is the offline
// fallback; loadMaterials() replaces it in place with the server's (values, source, confidence).
const GUESS = 'starting guess, no citation';
export const MATERIALS = [
  { value: '6061', label: '6061 aluminium', sub: 'Kt 750 N/mm²', group: 'Aluminium' },
  { value: 'brass 360', label: 'Brass 360', sub: 'Kt 900 N/mm²', group: 'Copper alloys' },
  { value: '1018 steel', label: '1018 steel', sub: 'Kt 2100 N/mm²', group: 'Steel' },
  { value: '304 stainless', label: '304 stainless', sub: 'Kt 2600 N/mm²', group: 'Steel' },
  ...[['hard maple', 'Hard maple', 120], ['red oak', 'Red oak', 110], ['walnut', 'Black walnut', 90], ['pine', 'Pine (softwood)', 50],
    ['mdf', 'MDF', 70], ['birch plywood', 'Birch plywood', 100]].map(([value, label, kt]) => ({ value, label, sub: `Kt ${kt} N/mm² · ${GUESS}`, group: 'Wood' })),
  ...[['acrylic', 'Acrylic (cast PMMA)', 150], ['hdpe', 'HDPE', 60], ['delrin', 'Delrin (acetal)', 130]].map(([value, label, kt]) => ({ value, label, sub: `Kt ${kt} N/mm² · ${GUESS}`, group: 'Plastics' })),
  { value: 'fr4', label: 'PCB FR4', sub: `Kt 300 N/mm² · ${GUESS}`, group: 'Composites' },
];
export async function loadMaterials() {
  try {
    const r = await fetch('/api/materials');
    if (!r.ok) return MATERIALS;
    const list = (await r.json()).materials || [];
    const next = list.map(m => ({ value: m.key, label: m.label, group: m.group, confidence: m.confidence, source: m.source,
      sub: `Kt ${m.kt_n_per_mm2} N/mm²${m.confidence === 'default' ? ` · ${GUESS}` : ''}` }));
    if (next.length) MATERIALS.splice(0, MATERIALS.length, ...next);
  } catch (e) { /* offline or mock: keep the fallback */ }
  return MATERIALS;
}
/** the fonts text is cut in (cam/geom.py FONTS). cap: capital height / em, adv: mean letter width / em */
export const FONTS = [
  { value: 'sans', label: 'Sans', cap: 0.7, adv: 0.7 },
  { value: 'serif', label: 'Serif', cap: 0.7, adv: 0.72 },
  { value: 'typewriter', label: 'Typewriter', cap: 0.7, adv: 0.61 },
  { value: 'condensed', label: 'Condensed', cap: 0.81, adv: 0.49 },
  { value: 'handwritten', label: 'Handwritten', cap: 0.659, adv: 0.58 },
];
export const fontOf = g => FONTS.find(f => f.value === (g || {}).font) || FONTS[0];
export const FEATURE_KINDS = {
  pocket: { label: 'Pocket', icon: 'pocket', solver: 'pocket' },
  profile: { label: 'Profile', icon: 'profile', solver: 'profile' },
  slot: { label: 'Slot', icon: 'slot', solver: 'slot' },
  face: { label: 'Face', icon: 'face', solver: 'face' },
  hole: { label: 'Hole', icon: 'hole', solver: 'bore' },
  engrave: { label: 'Engrave', icon: 'engrave', solver: 'engrave' },
  vcarve: { label: 'V-carve', icon: 'vcarve', solver: 'vcarve' },
  chamfer: { label: 'Chamfer', icon: 'chamfer', solver: 'chamfer' },
};
export const FINISHES = [
  { value: 'any', label: 'Any', sub: 'Ra 6.3', api: 'rough' },
  { value: 'machined', label: 'Machined', sub: 'Ra 3.2', api: 'standard' },
  { value: 'smooth', label: 'Smooth', sub: 'Ra 1.6', api: { ra_um: 1.6 } },
  { value: 'fine', label: 'Fine', sub: 'Ra 0.8', api: { ra_um: 0.8 } },
];
// the intent API's priorities: time | balanced (default: fastest that keeps >= 25 % of the
// tolerance as margin) | accuracy. Older documents said "safest" (tool life): read as balanced.
export const PRIORITIES = [
  { value: 'fastest', label: 'Fastest', api: 'time', tip: 'Least time among the choices that hold the tolerance' },
  { value: 'balanced', label: 'Balanced', api: 'balanced', tip: 'Fastest choice that keeps at least 25 % of the tolerance as margin' },
  { value: 'accurate', label: 'Accurate', api: 'accuracy', tip: 'The fastest plan within 5 % of the tolerance of the least predicted error' },
];
export const TOL_PRESETS = [['Rough', 0.2], ['General', 0.1], ['Fit', 0.02], ['Precision', 0.01]];
export const TOOLS = [
  { value: '102', label: 'T102 · 1/8" 2FL flat', sub: 'Ø3.175 · stickout 12', group: 'Flat end mills', dia: 3.175 },
  { value: '201', label: 'T201 · 1/4" 3FL flat', sub: 'Ø6.35 · stickout 19', group: 'Flat end mills', dia: 6.35 },
  { value: '112', label: 'T112 · 1/16" 2FL flat', sub: 'Ø1.5875 · stickout 6', group: 'Flat end mills', dia: 1.5875 },
  { value: '101', label: 'T101 · 1/8" 2FL ball', sub: 'Ø3.175', group: 'Ball end mills', dia: 3.175 },
  { value: '301', label: 'T301 · 1/4" 90° V', sub: 'Ø6.35', group: 'V-bits', dia: 6.35 },
  { value: '302', label: 'T302 · 1/2" 60° V', sub: 'Ø12.7', group: 'V-bits', dia: 12.7 },
  { value: '501', label: 'T501 · 60° engraver', sub: '0.005" tip', group: 'V-bits', dia: 3.175 },
  { value: '502', label: 'T502 · 40° engraver', sub: '0.0025" tip', group: 'V-bits', dia: 3.175 },
];

// The server's tool library (GET /api/tools, from cam/tools.py) is the truth; the list above
// is only the offline fallback. Replace it in place so every importer sees the server's list.
export async function loadTools() {
  try {
    const r = await fetch('/api/tools');
    if (!r.ok) return TOOLS;
    const d = await r.json();
    const list = Array.isArray(d) ? d : (d.tools || []);
    const group = k => ({ flat: 'Flat end mills', ball: 'Ball end mills', vee: 'V-bits' }[k] || 'Other');
    const next = list.map(t => ({
      value: String(t.key),
      label: t.label || `T${t.key}`,
      sub: `Ø${t.dia_mm ?? t.dia}${t.flutes ? ` · ${t.flutes}FL` : ''}`,
      group: group(t.kind), dia: t.dia_mm ?? t.dia, flutes: t.flutes, kind: t.kind, angle: t.angle_deg ?? t.angle,
    }));
    if (next.length) TOOLS.splice(0, TOOLS.length, ...next);
  } catch (e) { /* offline or mock: keep the fallback */ }
  return TOOLS;
}
export const ORIGINS = ['top', 'mid', 'bottom'].flatMap(z => ['back', 'mid', 'front'].flatMap(y => ['left', 'mid', 'right'].map(x => `${z}-${y}-${x}`)));

// what setup answered that a new job starts from (settings "material": the material cut most);
// app.js keeps it current. A job's own choice always wins once made.
const defaults = { material: null };
export function setJobDefaults(d = {}) { defaults.material = typeof d.material === 'string' && d.material ? d.material : null; }

let seq = 0;
const uid = p => `${p}${Date.now().toString(36)}${(seq++).toString(36)}`;

/** A new job: nothing in it until the person imports or draws a part (or their assistant drafts one).
 *  job = the flow's own state: material, quantity, priority, what each step decided, which steps are stale. */
export function newDoc({ title = 'New job', machine = null } = {}) {
  const s = newSetup(1);
  return Object.freeze({
    version: 1, name: title, units: 'mm', machine: machine || 'shapeoko-4xl',
    setups: [{ ...s, machine: machine || s.machine }],
    design: { sketches: [], regions: [], history: [] },
    job: { material: defaults.material, quantity: 1, priority: 'balanced', part: null, plan: null, setup: {}, cut: null, check: null, stale: [], log: [] },
  });
}

export function newSetup(n, from = null) {
  return {
    id: uid('s'), name: `Setup ${n}`, machine: (from && from.machine) || 'shapeoko-4xl', op: 'milling',
    stock: from ? { ...from.stock } : { mode: 'fixed', x: 120, y: 60, z: 12, material: defaults.material || '6061', sides: 2, top: 1, bottom: 0 },
    wcs: { orientation: 'stock', origin: 'top-front-left', probe: [0, 0, 0] },
    fixtures: from ? (from.fixtures || []).map(f => ({ ...f, id: uid('fx') })) : [],
    keepouts: from ? (from.keepouts || []).map(k => ({ ...k })) : [],
    // what is under and around the stock (ws/stack.js): a new setup starts at the machine kind's default
    stack: from && from.stack ? JSON.parse(JSON.stringify(from.stack)) : { version: STACK_VERSION, under: 'auto' },
    heights: { clearance: 5, retract: 2 },
    linking: { ramp: 'helix', lead: 'arc', retract: 'minimum' },
    post: { program: from ? `${from.post.program}-op${n}` : '1001', comment: from ? `flip of ${from.name}` : '', wcs: from ? `G5${Math.min(9, 4 + n - 1)}` : 'G54', post: 'grbl-shapeoko', folder: 'jobs/' },
    tools: from ? from.tools.slice() : ['102', '201', '112'],
    features: [],
  };
}

const DEFAULT_GEOMETRY = {
  hole: () => ({ cx: 20, cy: 20, dia: 6 }),
  slot: () => ({ a: [10, 10], b: [40, 10] }),
  profile: () => ({ rect: [10, 10, 60, 40], side: 'outside', tabs: { count: 4, width: 6, height: 1.5 } }),
  face: () => ({ rect: null }), // null = the whole stock top
  engrave: () => ({ text: 'TEXT', cap_height: 6, x: 10, y: 10 }),
  vcarve: () => ({ text: 'TEXT', cap_height: 10, x: 10, y: 10, angle: 90 }),
  chamfer: () => ({ rect: [10, 10, 40, 30], width: 0.5, edge: 'outside' }),
};
const DEFAULT_DEPTH = { face: 0.3, engrave: 0.3, vcarve: 2, chamfer: 0.5 };

export function newFeature(kind, n, extra = {}) {
  return {
    id: uid('f'), name: `${FEATURE_KINDS[kind].label.replace('-', '')}${n}`, kind,
    geometry: (DEFAULT_GEOMETRY[kind] || (() => ({ rect: [10, 10, 40, 30] })))(),
    depth: DEFAULT_DEPTH[kind] || 2,
    heights: { clearance: null, retract: null }, // null = the setup's
    linking: { ramp: null, lead: null, retract: null },
    pins: {}, suppressed: false,
    ...extra,
    intent: { tolerance_mm: 0.05, finish: 'machined', priority: 'balanced', tools: 'auto', limits: {}, ...(extra.intent || {}) },
  };
}

// ---------------------------------------------------------------- immutable edits
export const mapSetup = (doc, sid, fn) => Object.freeze({ ...doc, setups: doc.setups.map(s => (s.id === sid ? fn(s) : s)) });
export const mapFeature = (doc, fid, fn) => Object.freeze({ ...doc, setups: doc.setups.map(s => ({ ...s, features: s.features.map(f => (f.id === fid ? fn(f) : f)) })) });
export function findFeature(doc, fid) {
  for (const s of doc.setups) { const f = s.features.find(x => x.id === fid); if (f) return { setup: s, feature: f }; }
  return null;
}
export const findSetup = (doc, sid) => doc.setups.find(s => s.id === sid) || null;
export function addSetup(doc, from = null) { const s = newSetup(doc.setups.length + 1, from); return { doc: Object.freeze({ ...doc, setups: [...doc.setups, s] }), setup: s }; }
export function removeSetup(doc, sid) { return doc.setups.length < 2 ? doc : Object.freeze({ ...doc, setups: doc.setups.filter(s => s.id !== sid) }); }
export function addFeature(doc, sid, f) { return mapSetup(doc, sid, s => ({ ...s, features: [...s.features, f] })); }
export function removeFeature(doc, fid) { return Object.freeze({ ...doc, setups: doc.setups.map(s => ({ ...s, features: s.features.filter(f => f.id !== fid) })) }); }
export function moveFeature(doc, fid, dir) {
  return Object.freeze({ ...doc, setups: doc.setups.map(s => {
    const i = s.features.findIndex(f => f.id === fid);
    if (i < 0) return s;
    const j = Math.max(0, Math.min(s.features.length - 1, i + dir));
    const fs = s.features.slice();
    const [f] = fs.splice(i, 1);
    fs.splice(j, 0, f);
    return { ...s, features: fs };
  }) });
}

// ---------------------------------------------------------------- stock, WCS and coordinates
/** bbox [x0, y0, x1, y1] of the features' outlines (design mm on the model top), or null */
export function modelBox(setup) {
  let b = null;
  for (const f of setup.features) {
    if (f.kind === 'face' || f.suppressed) continue;
    for (const pl of outline(f)) for (const [x, y] of pl) b = b ? [Math.min(b[0], x), Math.min(b[1], y), Math.max(b[2], x), Math.max(b[3], y)] : [x, y, x, y];
  }
  return b;
}
/** Where the stock sits in design coordinates: {x0, y0, x, y, z, top}. "fixed" = the box as typed
 *  with its front-left corner at design 0,0; "model" = the features' extent plus side offsets,
 *  the model's thickness (stock.z) plus top and bottom offsets. top = stock above the model top. */
export function stockFrame(setup) {
  const st = setup.stock;
  if (st.mode !== 'model') return { x0: 0, y0: 0, x: st.x, y: st.y, z: st.z, top: 0 };
  const b = modelBox(setup) || [0, 0, st.x, st.y];
  const [l, f, r, k] = blankMargins(st, b[2] - b[0], b[3] - b[1]);
  return { x0: b[0] - l, y0: b[1] - f, x: b[2] - b[0] + l + r, y: b[3] - b[1] + f + k, z: st.z + (+st.top || 0) + (+st.bottom || 0), top: +st.top || 0 };
}
/** spare stock past the part on each side [left, front, right, back], mm. stock.blank {x, y, at} is the blank as
 *  the person measured it, the part in its middle or by its front-left corner; without one, stock.sides all round.
 *  tools/intent/fixture.py blank_margins is the same rule (test_blank.py holds the two equal). */
export const CORNER_MM = 15;   // room for the cutter and a tab outside the part (studioapi/draft.py OUTLINE_SIDES_MM)
export function blankMargins(st, w, d) {
  const k = st.blank;
  if (!k || !(+k.x > 0) || !(+k.y > 0)) { const s = +st.sides || 0; return [s, s, s, s]; }
  const sx = Math.max(0, k.x - w), sy = Math.max(0, k.y - d);
  const l = k.at === 'corner' ? Math.min(CORNER_MM, sx / 2) : sx / 2, f = k.at === 'corner' ? Math.min(CORNER_MM, sy / 2) : sy / 2;
  return [l, f, sx - l, sy - f];
}
export const ORIGIN_WORDS = { x: { left: 'left', mid: 'centre', right: 'right' }, y: { front: 'front', mid: 'centre', back: 'back' }, z: { top: 'top', mid: 'middle', bottom: 'bottom' } };
export function originLabel(wcs) {
  if (!wcs || wcs.origin === 'probe') return `probe point ${(wcs && wcs.probe || [0, 0, 0]).map(v => +(+v).toFixed(2)).join(', ')} mm`;
  const [z, y, x] = wcs.origin.split('-');
  return `stock ${ORIGIN_WORDS.z[z]}, ${ORIGIN_WORDS.y[y]}-${ORIGIN_WORDS.x[x]}`.replace('centre-centre', 'centre');
}
/** the WCS origin in stock coordinates (front-left-top corner = 0,0,0; Z down is negative) */
export function wcsOffset(setup) {
  const fr = stockFrame(setup), w = setup.wcs || {};
  if (w.origin === 'probe') return (w.probe || [0, 0, 0]).map(v => +v || 0);
  const [z, y, x] = String(w.origin || 'top-front-left').split('-');
  return [{ left: 0, mid: fr.x / 2, right: fr.x }[x] ?? 0, { front: 0, mid: fr.y / 2, back: fr.y }[y] ?? 0, { top: 0, mid: -fr.z / 2, bottom: -fr.z }[z] ?? 0];
}
export function shiftGeometry(g, dx, dy) {
  if (!g) return g;
  const P = p => [p[0] + dx, p[1] + dy];
  const o = { ...g };
  if (g.rect) o.rect = [g.rect[0] + dx, g.rect[1] + dy, g.rect[2] + dx, g.rect[3] + dy];
  if (g.polygon) o.polygon = g.polygon.map(P);
  if (g.islands) o.islands = g.islands.map(r => (r.length === 4 && typeof r[0] === 'number' ? [r[0] + dx, r[1] + dy, r[2] + dx, r[3] + dy] : r.map(P)));
  if (g.paths) o.paths = g.paths.map(pl => pl.map(P));
  if (g.cx != null) { o.cx = g.cx + dx; o.cy = g.cy + dy; }
  if (g.a) { o.a = P(g.a); o.b = P(g.b); }
  if (g.x != null && g.text != null) { o.x = g.x + dx; o.y = g.y + dy; }
  return o;
}

/** pins (a forced choice) in the API's form: {tool, dial, ap, ae, strategy, feed} */
export function pinsFromPoint(p) {
  if (!p) return {};
  if (p.pins) return { ...p.pins };
  const out = { tool: p.tool, dial: p.dial, ap: p.ap_mm ?? p.ap, ae: p.ae_frac ?? p.ae, strategy: p.strategy };
  const feed = p.feed ?? p.feed_clear;
  if (feed != null) out.feed = feed;
  return Object.fromEntries(Object.entries(out).filter(([, v]) => v != null));
}
export const hasPins = f => !!(f.pins && Object.keys(f.pins).length);

/** The setup as the solver's job_spec, in stock coordinates (front-left-top corner 0,0,0). stock.bottom:
 *  the stock left under the part (a hole to the part's bottom goes through the part: it may be drilled). */
export function toJobSpec(setup, only = null, { tools: libTools = null } = {}) {
  const skipped = [];
  const feats = [];
  const fr = stockFrame(setup);
  const hs = setup.heights || { clearance: 5, retract: 2 };
  const lk = setup.linking || {};
  for (const f of setup.features) {
    if (f.suppressed || (only && !only.includes(f.id))) continue;
    const k = FEATURE_KINDS[f.kind];
    if (!k || !k.solver) { skipped.push({ id: f.id, name: f.name, why: `${k ? k.label : f.kind}: not a feature kind the solver knows` }); continue; }
    const fin = FINISHES.find(x => x.value === f.intent.finish) || FINISHES[1];
    const pri = PRIORITIES.find(x => x.value === f.intent.priority) || PRIORITIES[1];
    const intent = { tolerance_mm: f.intent.tolerance_mm, finish: f.intent.ra_um > 0 ? { ra_um: f.intent.ra_um } : fin.api, priority: pri.api };
    if (f.intent.limits && f.intent.limits.max_tool_wear) intent.max_tool_wear = f.intent.limits.max_tool_wear;
    if (setup.keepouts && setup.keepouts.length) intent.keep_out = setup.keepouts.map(k2 => [k2.x0 - fr.x0, k2.y0 - fr.y0, k2.x1 - fr.x0, k2.y1 - fr.y0]);
    let geometry = shiftGeometry(f.geometry, -fr.x0, -fr.y0);
    if (f.kind === 'face' && !(f.geometry && (f.geometry.rect || f.geometry.polygon))) geometry = { ...geometry, rect: [0, 0, fr.x, fr.y] };
    const fh = f.heights || {}, fl = f.linking || {};
    const out = { id: f.id, kind: k.solver, geometry, depth: +(f.depth + (f.kind === 'face' ? 0 : fr.top)).toFixed(4), intent,
      heights: { clearance_mm: fh.clearance ?? hs.clearance, retract_mm: fh.retract ?? hs.retract },
      linking: { ramp: fl.ramp || lk.ramp || 'helix', lead: fl.lead || lk.lead || 'arc', retract: fl.retract || lk.retract || 'minimum' } };
    if (hasPins(f)) out.pin = { ...f.pins };
    feats.push(out);
  }
  const pool = libTools && libTools.length ? libTools : setup.tools; // the shop's library when the caller has it
  const tools = setup.features.some(f => f.intent.tools === 'loaded') ? pool.slice(0, 1) : pool.slice();
  const wo = wcsOffset(setup);
  const stack = stackForApi(setup.stack);  // none on a job made before the stack: it plans as it always did
  return { spec: { name: setup.name, machine: setup.machine, stock: { x: +fr.x.toFixed(3), y: +fr.y.toFixed(3), z: +fr.z.toFixed(3), material: setup.stock.material, ...(+setup.stock.bottom > 0 ? { bottom: +(+setup.stock.bottom).toFixed(3) } : {}) }, tools, features: feats,
    wcs: { origin: setup.wcs.origin, offset_mm: wo.map(v => +v.toFixed(3)), register: setup.post.wcs || 'G54' }, ...(stack ? { stack } : {}) }, skipped };
}
export const wcsIsDefault = setup => (setup.wcs || {}).origin === 'top-front-left' || (setup.wcs.origin === 'probe' && wcsOffset(setup).every(v => Math.abs(v) < 1e-9));

function islandRings(g) {
  return (g.islands || []).map(r => (r.length === 4 && typeof r[0] === 'number'
    ? [[r[0], r[1]], [r[2], r[1]], [r[2], r[3]], [r[0], r[3]], [r[0], r[1]]] : [...r, r[0]]));
}

/** feature outline in design XY (for drawing): list of polylines [[x,y],...] */
export function outline(f) {
  const g = f.geometry || {};
  if (g.rect) { const [x0, y0, x1, y1] = g.rect; return [[[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]], ...islandRings(g)]; }
  if (g.polygon) return [[...g.polygon, g.polygon[0]], ...islandRings(g)];
  if (g.cx != null) return [Array.from({ length: 41 }, (_, i) => { const a = (i / 40) * Math.PI * 2; return [g.cx + (g.dia / 2) * Math.cos(a), g.cy + (g.dia / 2) * Math.sin(a)]; })];
  if (g.a && g.b && g.width > 0) {  // a slot of a drawn width: the line widened, round ends
    const [ax, ay] = g.a, [bx, by] = g.b, r = g.width / 2, t = Math.atan2(by - ay, bx - ax);
    const arc = (cx, cy, a0) => Array.from({ length: 17 }, (_, i) => { const a = a0 + (i / 16) * Math.PI; return [cx + r * Math.cos(a), cy + r * Math.sin(a)]; });
    const ring = [...arc(bx, by, t - Math.PI / 2), ...arc(ax, ay, t + Math.PI / 2)];
    return [[...ring, ring[0]]];
  }
  if (g.a && g.b) return [[g.a, g.b]];
  if (g.paths) return g.paths;
  if (g.text != null) { const w = String(g.text).length * g.cap_height * fontOf(g).adv / fontOf(g).cap, x = g.x, y = g.y, hh = g.cap_height; return [[[x, y], [x + w, y], [x + w, y + hh], [x, y + hh], [x, y]]]; }
  return [];
}

/** a stored document brought up to date (older fields, renamed priorities) */
export function normalizeDoc(d) {
  if (!d || d.version !== 1 || !Array.isArray(d.setups)) return null;
  const pri = p => (p === 'safest' ? 'balanced' : PRIORITIES.some(x => x.value === p) ? p : 'balanced');
  const job = { material: null, quantity: 1, priority: 'balanced', part: null, plan: null, setup: {}, cut: null, check: null, stale: [], log: [], ...(d.job || {}) };
  return Object.freeze({ ...d, job, design: d.design || { sketches: [], regions: [], history: [] }, setups: d.setups.map(s => ({
    heights: { clearance: s.clearance ?? 5, retract: 2 }, linking: { ramp: 'helix', lead: 'arc', retract: 'minimum' }, ...s,
    stock: { sides: 2, top: 1, bottom: 0, ...s.stock, mode: s.stock.mode === 'model' ? 'model' : 'fixed' },
    wcs: { orientation: 'stock', origin: 'top-front-left', probe: [0, 0, 0], ...(s.wcs || {}) },
    features: s.features.map(f => ({ heights: { clearance: null, retract: null }, linking: { ramp: null, lead: null, retract: null }, pins: {}, ...f, intent: { ...f.intent, priority: pri(f.intent.priority) } })),
  })) });
}

const KEY = 'studio.doc.v1';
/** this browser's copy; Ctrl+S (no opts) also hands the document to the server store (docstore.js) */
export function saveDoc(doc, { local = false } = {}) {
  try { localStorage.setItem(KEY, JSON.stringify(doc)); } catch { /* storage full or private mode: the server copy still goes */ }
  if (!local && saveDoc.hook) saveDoc.hook(doc);
}
export function loadDoc() {
  try { return normalizeDoc(JSON.parse(localStorage.getItem(KEY))); } catch { return null; }
}
/** a file-safe server name for the document */
export const docSlug = name => String(name || 'untitled').toLowerCase().replace(/[^a-z0-9-]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 64) || 'untitled';

// ---------------------------------------------------------------- Design sketches → features
/** Sketch entities (design mm, model top): rect {x,y,w,h}, circle {cx,cy,r}, poly {pts, closed},
 *  text {x,y,text,cap}. e.as picks what a shape becomes (default in brackets):
 *    rect / closed poly  pocket | profile-outside | profile-inside | engrave | chamfer   [pocket]
 *    circle              hole | pocket | profile-outside | profile-inside | engrave     [hole]
 *    text                engrave | vcarve                                              [engrave]
 *    two-point line      slot | engrave                                                [slot]
 *    open polyline       engrave | vcarve                                              [engrave]  */
export const MAKE_AS = {
  closed: [['pocket', 'Pocket'], ['profile-outside', 'Cut out'], ['profile-inside', 'Inside profile'], ['engrave', 'Engrave'], ['vcarve', 'V-carve'], ['chamfer', 'Chamfer']],
  circle: [['hole', 'Hole'], ['pocket', 'Pocket'], ['profile-outside', 'Cut out'], ['profile-inside', 'Inside profile'], ['engrave', 'Engrave'], ['vcarve', 'V-carve']],
  text: [['engrave', 'Engrave'], ['vcarve', 'V-carve']],
  line: [['slot', 'Slot'], ['engrave', 'Engrave']],
  open: [['engrave', 'Engrave']],   // a V-carve needs a closed shape
};
export const shapeClass = e => (e.kind === 'text' ? 'text' : e.kind === 'circle' ? 'circle' : e.kind === 'rect' || (e.kind === 'poly' && e.closed) ? 'closed' : e.kind === 'poly' && e.pts.length === 2 ? 'line' : 'open');
export const makeAs = e => { const opts = MAKE_AS[shapeClass(e)]; return opts.some(([v]) => v === e.as) ? e.as : opts[0][0]; };

function closedGeom(e) {
  if (e.kind === 'rect') return { rect: [e.x, e.y, e.x + e.w, e.y + e.h] };
  if (e.kind === 'circle') return { cx: e.cx, cy: e.cy, dia: 2 * e.r };
  return { polygon: e.pts };
}
function circlePoly(e) { return Array.from({ length: 48 }, (_, i) => { const a = (i / 48) * Math.PI * 2; return [e.cx + e.r * Math.cos(a), e.cy + e.r * Math.sin(a)]; }); }

export function sketchToFeature(e, n, depth = 1) {
  const base = { depth: e.depth || depth, source: e.id, ...(e.name ? { name: e.name } : {}) };
  const as = makeAs(e);
  const cls = shapeClass(e);
  if (cls === 'text') {
    const g = { text: e.text, cap_height: e.cap, x: e.x, y: e.y };
    return as === 'vcarve' ? newFeature('vcarve', n, { ...base, depth: e.depth || 2, geometry: { ...g, angle: 90 }, name: e.name || `V-carve ${e.text}` })
      : newFeature('engrave', n, { ...base, depth: e.depth || 0.3, geometry: g, name: e.name || `Text ${e.text}` });
  }
  if (cls === 'line' && as === 'slot') return newFeature('slot', n, { ...base, geometry: { a: e.pts[0], b: e.pts[1] } });
  if (cls === 'line' || cls === 'open') {
    return newFeature('engrave', n, { ...base, depth: e.depth || 0.3, geometry: { paths: [e.pts] } });
  }
  // closed shapes
  if (as === 'hole') return newFeature('hole', n, { ...base, geometry: closedGeom(e) });
  if (as === 'engrave') return newFeature('engrave', n, { ...base, depth: e.depth || 0.3, geometry: { paths: [e.kind === 'circle' ? [...circlePoly(e), circlePoly(e)[0]] : outlineOf(e)] } });
  if (as === 'vcarve') return newFeature('vcarve', n, { ...base, depth: e.depth || 2, geometry: e.kind === 'circle' ? { polygon: circlePoly(e) } : closedGeom(e) });
  if (as === 'chamfer') return newFeature('chamfer', n, { ...base, depth: e.depth || 0.5, geometry: { ...closedGeom(e), width: 0.5, edge: 'outside' } });
  if (as.startsWith('profile')) return newFeature('profile', n, { ...base, geometry: { ...closedGeom(e), side: as === 'profile-inside' ? 'inside' : 'outside', tabs: { count: as === 'profile-inside' ? 0 : 4, width: 6, height: 1.5 } } });
  if (e.kind === 'circle') return newFeature('pocket', n, { ...base, geometry: { polygon: circlePoly(e) } });
  return newFeature('pocket', n, { ...base, geometry: closedGeom(e) });
}
function outlineOf(e) { if (e.kind === 'rect') return [[e.x, e.y], [e.x + e.w, e.y], [e.x + e.w, e.y + e.h], [e.x, e.y + e.h], [e.x, e.y]]; return [...e.pts, e.pts[0]]; }
export const isRegion = e => e.kind === 'rect' || e.kind === 'circle' || e.kind === 'text' || (e.kind === 'poly' && e.closed);
