// Geometry in, 2.5D draft out (the format POST /api/jobs/<job>/draft takes, studioapi/draft.py).
// Pure functions, no DOM: tested in node (test/logic.test.mjs).

export const MATTERS = [
  ['fit', 'Fit', 'mates with another part: ±0.02 mm'],
  ['tolerance', 'Tolerance', 'a size that matters: ±0.05 mm'],
  ['cosmetic', 'Cosmetic', 'seen, not measured: smooth finish'],
  ['dontcare', "Don't care", 'anything that holds together'],
];
export function mattersIntent(v) {
  return { fit: { tolerance_mm: 0.02, finish: 'machined' }, tolerance: { tolerance_mm: 0.05, finish: 'machined' }, cosmetic: { tolerance_mm: 0.2, finish: 'smooth' }, dontcare: { tolerance_mm: 0.2, finish: 'any' } }[v];
}

const area = pts => Math.abs(pts.reduce((a, p, i) => { const q = pts[(i + 1) % pts.length]; return a + p[0] * q[1] - q[0] * p[1]; }, 0)) / 2;
const centroid = pts => [pts.reduce((a, p) => a + p[0], 0) / pts.length, pts.reduce((a, p) => a + p[1], 0) / pts.length];
const r4 = v => Math.round(v * 1e4) / 1e4;

/** a closed polygon that is a circle (all points within 2 % of one radius) -> {cx, cy, dia} */
export function asCircle(pts) {
  if (pts.length < 8) return null;
  const [cx, cy] = centroid(pts);
  const rs = pts.map(p => Math.hypot(p[0] - cx, p[1] - cy));
  const r = rs.reduce((a, b) => a + b, 0) / rs.length;
  return r > 0 && rs.every(x => Math.abs(x - r) / r < 0.02) ? { cx: r4(cx), cy: r4(cy), dia: r4(2 * r) } : null;
}

function closedShapes(entities) {
  const out = [];
  for (const e of entities) {
    if (e.kind === 'rect') out.push({ pts: [[e.x, e.y], [e.x + e.w, e.y], [e.x + e.w, e.y + e.h], [e.x, e.y + e.h]], rect: true });
    else if (e.kind === 'circle') out.push({ circle: { cx: e.cx, cy: e.cy, dia: 2 * e.r }, pts: Array.from({ length: 24 }, (_, k) => [e.cx + e.r * Math.cos((k * Math.PI) / 12), e.cy + e.r * Math.sin((k * Math.PI) / 12)]) });
    else if (e.kind === 'poly' && e.closed && e.pts.length >= 3) out.push({ pts: e.pts });
  }
  return out;
}

/** DXF / SVG entities -> draft: the largest closed shape is the outline, circles inside are holes,
 *  other closed shapes inside are through cut-outs (pockets cut to full depth). Coordinates move so the
 *  outline's front-left corner is 0, 0. Open lines are counted and left out. */
export function draftFromPolys(parsed, thickness) {
  const ents = parsed.entities || [];
  const shapes = closedShapes(ents);
  const notes = [];
  const open = ents.filter(e => e.kind === 'poly' && !e.closed).length;
  if (open) notes.push(`${open} open lines left out`);
  if (!shapes.length) throw new Error('no closed shapes in the drawing: Studio needs an outline');
  const outer = shapes.reduce((a, b) => (area(b.pts) > area(a.pts) ? b : a));
  const x0 = Math.min(...outer.pts.map(p => p[0])), y0 = Math.min(...outer.pts.map(p => p[1]));
  const mv = p => [r4(p[0] - x0), r4(p[1] - y0)];
  const draft = { thickness, holes: [], pockets: [], slots: [], text: [] };
  const oc = outer.circle;
  draft.outline = outer.rect ? { rect: [r4(Math.max(...outer.pts.map(p => p[0])) - x0), r4(Math.max(...outer.pts.map(p => p[1])) - y0)] } : { polygon: (oc ? outer.pts : outer.pts).map(mv) };
  for (const s of shapes) {
    if (s === outer) continue;
    const c = s.circle || asCircle(s.pts);
    if (c) draft.holes.push({ x: r4(c.cx - x0), y: r4(c.cy - y0), dia: r4(c.dia) });
    else draft.pockets.push({ polygon: s.pts.map(mv), depth: thickness });
  }
  if (draft.pockets.length) notes.push(`${draft.pockets.length} inner shapes cut through: change their depth by asking your assistant or editing the drawing`);
  if (parsed.note) notes.push(parsed.note);
  return { draft, notes };
}

/** binary or ASCII STL -> {verts: Float32Array, 9 numbers (three xyz corners) per triangle} */
export function parseSTL(buf) {
  const u8 = new Uint8Array(buf);
  const head = new TextDecoder().decode(u8.subarray(0, Math.min(256, u8.length)));
  const dv = new DataView(buf);
  const n = u8.length >= 84 ? dv.getUint32(80, true) : 0;
  if (u8.length === 84 + n * 50 && n > 0) {
    const v = new Float32Array(n * 9);
    for (let i = 0; i < n; i++) for (let k = 0; k < 9; k++) v[i * 9 + k] = dv.getFloat32(84 + i * 50 + 12 + k * 4, true);
    return { verts: v };
  }
  if (!/^\s*solid/.test(head)) throw new Error('not an STL file');
  const nums = [...new TextDecoder().decode(u8).matchAll(/vertex\s+(\S+)\s+(\S+)\s+(\S+)/g)].flatMap(m => [+m[1], +m[2], +m[3]]);
  if (!nums.length) throw new Error('no triangles in this STL');
  return { verts: Float32Array.from(nums) };
}

/** convex hull (monotone chain) of 2D points */
export function hull(pts) {
  const p = [...pts].sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  const cross = (o, a, b) => (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);
  const lo = [], up = [];
  for (const q of p) { while (lo.length >= 2 && cross(lo[lo.length - 2], lo[lo.length - 1], q) <= 0) lo.pop(); lo.push(q); }
  for (const q of p.reverse()) { while (up.length >= 2 && cross(up[up.length - 2], up[up.length - 1], q) <= 0) up.pop(); up.push(q); }
  return lo.slice(0, -1).concat(up.slice(0, -1));
}

/** a mesh has no features: Studio uses its top-view footprint (convex hull) and its thickness, and says so */
export function draftFromMesh(mesh) {
  const v = mesh.verts;
  const pts = [];
  let z0 = Infinity, z1 = -Infinity;
  for (let i = 0; i < v.length; i += 3) { pts.push([v[i], v[i + 1]]); z0 = Math.min(z0, v[i + 2]); z1 = Math.max(z1, v[i + 2]); }
  const hl = hull(pts);
  const x0 = Math.min(...hl.map(p => p[0])), y0 = Math.min(...hl.map(p => p[1]));
  const th = r4(z1 - z0);
  if (!(th > 0)) throw new Error('the mesh is flat (no thickness)');
  return { draft: { thickness: th, outline: { polygon: hl.map(p => [r4(p[0] - x0), r4(p[1] - y0)]) } },
    notes: ['STL is a mesh: Studio took its outline and thickness only (holes and pockets: import STEP or DXF, or ask your assistant)'] };
}
