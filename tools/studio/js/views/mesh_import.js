// A flat part's STL -> its outline, holes and pockets. The mesh is cut level by level between its flat faces;
// what those slices rebuild is then compared with the mesh's own volume, so a slope, a round-over or a cut from
// underneath is said, never dropped in silence. Pure functions, no DOM (test/mesh_import.test.mjs).

const EPS = 1e-3;             // mm: levels and corners this close are one
export const EXACT = 0.005;   // of the volume: a mesh's flats round a hole are under this
export const CLOSE = 0.03;    // small chamfers and rounded edges: the flat features still came in

const area2 = pts => pts.reduce((a, p, i) => { const q = pts[(i + 1) % pts.length]; return a + p[0] * q[1] - q[0] * p[1]; }, 0) / 2;

function inside(pt, poly) {
  let c = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const [xi, yi] = poly[i], [xj, yj] = poly[j];
    if ((yi > pt[1]) !== (yj > pt[1]) && pt[0] < ((xj - xi) * (pt[1] - yi)) / (yj - yi) + xi) c = !c;
  }
  return c;
}
/** inner's corners pulled a hair toward its middle, so a wall two loops share does not read as crossing */
function holds(outer, inner) {
  const m = inner.reduce((a, p) => [a[0] + p[0] / inner.length, a[1] + p[1] / inner.length], [0, 0]);
  return inner.every(p => inside([p[0] + (m[0] - p[0]) * 1e-3, p[1] + (m[1] - p[1]) * 1e-3], outer));
}

/** corners only: points on a straight run (the diagonal of each facet) are dropped */
function corners(all) {
  const pts = all.filter((p, i) => { const q = all[(i + all.length - 1) % all.length]; return Math.hypot(p[0] - q[0], p[1] - q[1]) > 1e-5; });
  const out = [];
  for (let i = 0; i < pts.length; i++) {
    const a = out.length ? out[out.length - 1] : pts[pts.length - 1], b = pts[i], c = pts[(i + 1) % pts.length];
    const L = Math.hypot(c[0] - a[0], c[1] - a[1]);
    if (L > 1e-9 && Math.abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])) / L < 1e-4) continue;
    out.push(b);
  }
  return out;
}

/** closed loops of the solid at height z, material on the left (outer loops anticlockwise); null when they do not close */
export function slice(tris, z) {
  const next = new Map(), at = new Map();
  const vk = p => `${Math.round(p[0] / EPS)},${Math.round(p[1] / EPS)},${Math.round(p[2] / EPS)}`;
  for (const t of tris) {
    const cut = [];
    for (let i = 0; i < 3; i++) {
      const a = t[i], b = t[(i + 1) % 3];
      if ((a[2] > z) === (b[2] > z)) continue;
      const f = (z - a[2]) / (b[2] - a[2]), ka = vk(a), kb = vk(b), key = ka < kb ? `${ka}|${kb}` : `${kb}|${ka}`;
      at.set(key, [a[0] + f * (b[0] - a[0]), a[1] + f * (b[1] - a[1])]);
      cut.push([key, a[2] > z]);   // the edge going down starts the piece: with the outward normal, material is on its left
    }
    if (cut.length !== 2) continue;
    const [from, to] = cut[0][1] ? [cut[0][0], cut[1][0]] : [cut[1][0], cut[0][0]];
    if (from === to) continue;
    if (next.has(from)) return null;   // two solids sharing an edge, or a mesh that crosses itself
    next.set(from, to);
  }
  const loops = [];
  while (next.size) {
    const start = next.keys().next().value, pts = [];
    let k = start;
    do {
      const n = next.get(k);
      if (n === undefined) return null;   // a hole in the mesh
      pts.push(at.get(k)); next.delete(k); k = n;
    } while (k !== start);
    const c = corners(pts);
    if (c.length >= 3 && Math.abs(area2(c)) > 1e-4) loops.push({ pts: c, a: area2(c) });
  }
  return loops;
}

function triangles(verts) {
  const out = [];
  for (let i = 0; i + 8 < verts.length; i += 9) out.push([0, 3, 6].map(k => [verts[i + k], verts[i + k + 1], verts[i + k + 2]]));
  return out;
}
const volume = tris => tris.reduce((s, [a, b, c]) => s + (a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0]) + a[2] * (b[0] * c[1] - b[1] * c[0])) / 6, 0);
const same = (p, q) => {
  if (Math.abs(p.a - q.a) > Math.max(0.01, Math.abs(q.a) * 0.002)) return false;
  const m = l => l.pts.reduce((b, [x, y]) => [Math.min(b[0], x), Math.min(b[1], y), Math.max(b[2], x), Math.max(b[3], y)], [1e9, 1e9, -1e9, -1e9]);
  const a = m(p), b = m(q);
  return a.every((v, i) => Math.abs(v - b[i]) < 0.02);
};

function read(tris) {
  let z0 = Infinity, z1 = -Infinity;
  for (const t of tris) for (const p of t) { z0 = Math.min(z0, p[2]); z1 = Math.max(z1, p[2]); }
  const zs = [z0, z1];
  for (const [a, b, c] of tris) if (Math.abs(a[2] - b[2]) < EPS && Math.abs(b[2] - c[2]) < EPS) zs.push(a[2]);
  const levels = [...zs].sort((p, q) => p - q).filter((z, i, all) => !i || z - all[i - 1] > EPS);
  if (levels.length > 60) return null;   // a sculpted surface, not a plate with cuts in it
  const slabs = [];
  for (let i = 0; i + 1 < levels.length; i++) {
    const loops = slice(tris, (levels[i] + levels[i + 1]) / 2);
    if (!loops || !loops.length) return null;
    slabs.push({ lo: levels[i], h: levels[i + 1] - levels[i], outer: loops.filter(l => l.a > 0), cuts: loops.filter(l => l.a < 0) });
  }
  const outline = slabs.flatMap(s => s.outer).reduce((p, q) => (q.a > p.a ? q : p));
  let clean = true, vol = 0;
  const feats = [];
  for (const s of slabs) {
    const main = s.outer.find(o => same(o, outline));
    if (!main) clean = false;           // a step at the edge, or a second body
    for (const c of s.cuts) c.islands = s.outer.filter(o => o !== main && holds(c.pts, o.pts));
    if (s.outer.some(o => o !== main && !s.cuts.some(c => c.islands.includes(o)))) clean = false;
    // what is cut lower down must be open from above
    for (const f of feats) if (!s.cuts.some(c => (same(c, f) || holds(c.pts, f.pts)) && !c.islands.some(i => holds(i.pts, f.pts) || holds(f.pts, i.pts) && !f.islands.some(j => same(i, j))))) clean = false;
    for (const c of s.cuts) if (!feats.some(f => same(f, c) && f.islands.length === c.islands.length && f.islands.every(i => c.islands.some(j => same(i, j))))) feats.push({ ...c, depth: z1 - s.lo, through: s.lo - z0 < EPS });
    vol += s.h * [...s.outer, ...s.cuts].reduce((t, l) => t + l.a, 0);
  }
  const V = Math.abs(volume(tris));
  return { outline, feats, clean, off: V > 0 ? Math.abs(vol - V) / V : 1, thickness: z1 - z0 };
}

/** -> {outline, feats: [{pts, islands, depth, through}], thickness, off, exact, turned} in the mesh's own X and Y, or null when
 *  the mesh is not closed or is no plate. off: the share of its volume the features do not account for. */
export function featuresFromMesh(verts) {
  const tris = triangles(verts);
  const up = read(tris);
  if (up && up.clean && up.off <= EXACT) return { ...up, exact: true, turned: false };
  const over = read(tris.map(t => t.map(([x, y, z]) => [x, -y, -z])));   // its pockets may be underneath
  if (over && over.clean && over.off <= EXACT) return { ...over, exact: true, turned: true };
  if (up && up.clean && up.off <= CLOSE) return { ...up, exact: false, turned: false };
  if (over && over.clean && over.off <= CLOSE) return { ...over, exact: false, turned: true };
  return null;
}
