// What is under and around the stock: the setup's `stack` (tools/intent/stack.py has the rules,
// their sources and the checks). Stored on the setup with its version. A setup with no stack is a
// job made before the stack existed: it plans as it always did (a router: the stock bottom and a
// thin skin; a mill: 0.25 mm below the stock everywhere). A new job starts at "auto", the machine
// kind's default (router: spoilboard; mill: a vise on two parallels).

export const STACK_VERSION = 1;
export const UNDER = [
  ['spoilboard', 'Spoilboard', 'The machine\'s MDF bed, straight under the stock'],
  ['sheet', 'Sacrificial sheet', 'A sheet you do not mind cutting into, on the spoilboard'],
  ['plate', 'Fixture plate', 'A tooling plate that must never be cut'],
  ['parallels', 'Parallels', 'Steel bars under the stock in a vise, open space between them'],
  ['open', 'Nothing', 'The stock overhangs or sits on a frame: open space under the cut'],
];
export const HOLD = [
  ['clamps', 'Clamps'], ['vise', 'Vise'], ['screws', 'Screws'], ['tape', 'Tape'], ['vacuum', 'Vacuum'],
];
export const THROUGH = [
  ['skin', 'Leave a skin', 'Stop at the stock bottom; a thin skin is cut by hand (spares the spoilboard)'],
  ['tabs', 'Tabs', 'Cut to the bottom with tabs holding the part'],
  ['onion', 'Onion skin', 'Stop 0.5 mm short, then one final pass after every other cut'],
];
export const SHEETS = [['mdf', 'MDF'], ['plywood', 'Plywood'], ['hdpe', 'HDPE'], ['other', 'Other']];
// 1/8 in wide, 1/2 in tall: the narrowest and shortest pair of a common set (Haas 09-0087)
export const PARALLEL_W = 3.175, PARALLEL_H = 12.7;
// the sacrificial sheet: .020 in (0.508 mm, rounded) past the stock (Laguna Tools)
export const SHEET_INTO = 0.5;

/** the machine kind's default stack for a stock frame {x, y, z} */
/** the fixture pocket as numbers: one polygon [[x, y], ...], or one per piece the part stands on */
export const fixturePocket = pk => (Array.isArray(pk[0] && pk[0][0]) ? pk.map(fixturePocket) : pk.map(p => [+p[0], +p[1]]));

export function defaultStack(kind, fr) {
  if (kind === 'mill') {
    const w = Math.min(PARALLEL_W, fr.y / 4);
    return { version: STACK_VERSION, under: 'parallels', hold: 'vise', through: 'skin', above_jaws_mm: 0,
      parallels: [{ y0: 0, y1: +w.toFixed(3), height_mm: PARALLEL_H }, { y0: +(fr.y - w).toFixed(3), y1: +fr.y.toFixed(3), height_mm: PARALLEL_H }], around: [] };
  }
  return { version: STACK_VERSION, under: 'spoilboard', hold: 'clamps', through: 'skin', layer: { material: 'mdf', thickness_mm: null }, around: [] };
}

/** the stack the plan uses for this setup, and whether the person has set it ({stack, legacy, auto}) */
export function stackOf(setup, kind, fr) {
  const s = setup && setup.stack;
  if (!s) return { stack: kind === 'mill' ? { ...defaultStack(kind, fr), legacy: true } : defaultStack('router', fr), legacy: true, auto: false };
  if (s.under === 'auto') return { stack: defaultStack(kind, fr), legacy: false, auto: true };
  return { stack: s, legacy: false, auto: false };
}

/** the setup's stack as the planner reads it (spec.stack), or null for an old job */
export function stackForApi(s) {
  if (!s) return null;
  if (s.under === 'auto') return { version: STACK_VERSION, under: 'auto' };
  const out = { version: STACK_VERSION, under: s.under, hold: s.hold || 'clamps', through: s.through || 'skin' };
  if (s.layer && (s.layer.thickness_mm || s.layer.material)) out.layer = { material: s.layer.material || null, thickness_mm: s.layer.thickness_mm || null };
  if (s.under === 'sheet') out.into_mm = s.into_mm ?? SHEET_INTO;
  if (s.under === 'parallels') out.parallels = (s.parallels || []).map(p => ({ y0: +p.y0, y1: +p.y1, height_mm: +(p.height_mm ?? PARALLEL_H) }));
  if (out.hold === 'vise') out.above_jaws_mm = +(s.above_jaws_mm || 0);
  if ((s.around || []).length) out.around = s.around.map(a => ({ kind: a.kind, rect: a.rect.map(Number) }));
  // soft jaws or a fixture plate OtterCNC designed (tools/intent/fixture.py): no cut goes into them
  if (s.fixture) out.fixture = { kind: s.fixture.kind, top_mm: +s.fixture.top_mm, outer: s.fixture.outer.map(Number), pocket: fixturePocket(s.fixture.pocket) };
  return out;
}

/** one plain line for the stack (Setup and Plan say it the same way) */
export function stackWords(s) {
  const u = UNDER.find(x => x[0] === s.under);
  const lay = s.layer && s.layer.thickness_mm ? ` ${s.layer.thickness_mm} mm` : '';
  const under = s.under === 'sheet' ? `a${lay} ${(SHEETS.find(x => x[0] === (s.layer || {}).material) || ['', 'sacrificial'])[1]} sheet` : s.under === 'parallels' ? `${(s.parallels || []).length} parallels` : u ? u[1].toLowerCase() : s.under;
  const hold = (HOLD.find(x => x[0] === s.hold) || ['', s.hold])[1].toLowerCase();
  const thr = s.under === 'spoilboard' ? `, through-cuts: ${(THROUGH.find(x => x[0] === s.through) || THROUGH[0])[1].toLowerCase()}` : '';
  return `On ${under}, held by ${hold}${thr}`;
}

/** boxes to draw under and beside the stock, stock mm (top face Z 0, Z down negative):
 *  [{name, x0, y0, x1, y1, z0, z1, color}]. A layer whose thickness was not given is drawn 6 mm
 *  (sheet) or 12 mm (spoilboard, plate) thick, and a clamp 12 mm tall: picture sizes only, the
 *  planner never reads them. */
export function stackBoxes(s, fr) {
  const out = [];
  const below = -fr.z;
  const pad = Math.max(10, Math.min(40, 0.15 * Math.max(fr.x, fr.y)));
  const wide = (t, name, color, z) => out.push({ name, x0: -pad, y0: -pad, x1: fr.x + pad, y1: fr.y + pad, z0: z - t, z1: z, color });
  let z = below;
  if (s.under === 'sheet') { const t = +(s.layer || {}).thickness_mm || 6; wide(t, 'sacrificial sheet', '#d9b98c', z); z -= t; wide(12, 'spoilboard', '#a98a63', z); }
  else if (s.under === 'spoilboard') wide(+(s.layer || {}).thickness_mm || 12, 'spoilboard', '#a98a63', z);
  else if (s.under === 'plate' && !s.fixture) wide(+(s.layer || {}).thickness_mm || 12, 'fixture plate', '#8d96a6', z);
  else if (s.under === 'parallels' && !s.fixture) {
    for (const p of s.parallels || []) out.push({ name: 'parallel', x0: 0, y0: +p.y0, x1: fr.x, y1: +p.y1, z0: z - (+p.height_mm || PARALLEL_H), z1: z, color: '#7f8796' });
  }
  if (s.hold === 'vise' && !s.fixture) {
    const jt = -(+s.above_jaws_mm || 0), jb = below - Math.max(...(s.parallels || [{ height_mm: PARALLEL_H }]).map(p => +p.height_mm || PARALLEL_H)) - 5;
    out.push({ name: 'vise jaw', x0: -10, y0: -25, x1: fr.x + 10, y1: 0, z0: jb, z1: jt, color: '#5b6577' });
    out.push({ name: 'vise jaw', x0: -10, y0: fr.y, x1: fr.x + 10, y1: fr.y + 25, z0: jb, z1: jt, color: '#5b6577' });
  }
  // a fixture OtterCNC designed draws its own screws and clamps at their real height (fixture.boxes)
  if (!s.fixture) for (const a of s.around || []) out.push({ name: a.kind, x0: a.rect[0], y0: a.rect[1], x1: a.rect[2], y1: a.rect[3], z0: 0, z1: a.kind === 'screw' ? 1 : 12, color: a.kind === 'screw' ? '#c7a23a' : '#3c8f5a' });
  return out;
}
