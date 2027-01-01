// Geometry in, 2.5D draft out (the format POST /api/jobs/<job>/draft takes, studioapi/draft.py).
// Pure functions, no DOM: tested in node (test/logic.test.mjs).

import { featuresFromMesh } from './mesh_import.js';

export const MATTERS = [
  ['fit', 'Fit', 'mates with another part: ±0.02 mm'],
  ['tolerance', 'Tolerance', 'a size that matters: ±0.05 mm, or twice what this machine holds if that is wider'],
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

export const JOIN_TOL = 0.02; // mm: line and arc ends this close are one corner

function closedShapes(entities, extra = []) {
  const out = [];
  for (const e of entities) {
    if (e.kind === 'rect') out.push({ pts: [[e.x, e.y], [e.x + e.w, e.y], [e.x + e.w, e.y + e.h], [e.x, e.y + e.h]], rect: true });
    else if (e.kind === 'circle') out.push({ circle: { cx: e.cx, cy: e.cy, dia: 2 * e.r }, pts: Array.from({ length: 24 }, (_, k) => [e.cx + e.r * Math.cos((k * Math.PI) / 12), e.cy + e.r * Math.sin((k * Math.PI) / 12)]) });
    else if (e.kind === 'poly' && e.closed && e.pts.length >= 3) out.push({ pts: dropRepeat(e.pts) });
  }
  for (const pts of extra) out.push({ pts });
  return out;
}
/** a shape's points for cutting: a circle within 0.005 mm of round (the 24 points above are only for nesting) */
const cutPts = sh => {
  const c = sh.circle;
  if (!c) return sh.pts;
  const r = c.dia / 2, n = Math.min(720, Math.max(24, Math.ceil(Math.PI / Math.acos(Math.max(0, 1 - 0.005 / r)))));
  return Array.from({ length: n }, (_, k) => [c.cx + r * Math.cos((k * 2 * Math.PI) / n), c.cy + r * Math.sin((k * 2 * Math.PI) / n)]);
};
const near = (p, q, tol) => Math.abs(p[0] - q[0]) <= tol && Math.abs(p[1] - q[1]) <= tol;
const dropRepeat = pts => (pts.length > 3 && near(pts[0], pts[pts.length - 1], 1e-9) ? pts.slice(0, -1) : pts);

/** open lines and arcs whose ends meet (within tol) chained into closed loops, as CAD exports draw
 *  outlines. -> {loops: [pts], open: number of pieces left unjoined} */
export function joinOpen(entities, tol = JOIN_TOL) {
  let chains = entities.filter(e => e.kind === 'poly' && !e.closed && e.pts.length >= 2).map(e => e.pts.slice());
  const loops = [];
  const key = p => `${Math.round(p[0] / tol)},${Math.round(p[1] / tol)}`;
  const isLoop = c => c.length >= 4 && near(c[0], c[c.length - 1], tol);
  chains = chains.filter(c => { if (isLoop(c)) { loops.push(c.slice(0, -1)); return false; } return true; });
  let merged = true;
  while (merged && chains.length > 1) {
    merged = false;
    const idx = new Map(); // grid cell -> [chain index, which end]
    chains.forEach((c, i) => { for (const [end, p] of [[0, c[0]], [1, c[c.length - 1]]]) { const k = key(p); if (!idx.has(k)) idx.set(k, []); idx.get(k).push([i, end]); } });
    const dead = new Set();
    const find = (p, self) => {
      const [gx, gy] = [Math.round(p[0] / tol), Math.round(p[1] / tol)];
      for (let dx = -1; dx <= 1; dx++) for (let dy = -1; dy <= 1; dy++) for (const [i, end] of idx.get(`${gx + dx},${gy + dy}`) || []) {
        if (i === self || dead.has(i)) continue;
        const c = chains[i];
        if (near(end ? c[c.length - 1] : c[0], p, tol)) return [i, end];
      }
      return null;
    };
    for (let i = 0; i < chains.length; i++) {
      if (dead.has(i)) continue;
      let c = chains[i];
      for (let hit = find(c[c.length - 1], i); hit && !isLoop(c); hit = find(c[c.length - 1], i)) {
        const [j, end] = hit;
        const o = end ? chains[j].slice().reverse() : chains[j];
        c = c.concat(o.slice(1));
        dead.add(j); merged = true;
      }
      for (let hit = isLoop(c) ? null : find(c[0], i); hit && !isLoop(c); hit = find(c[0], i)) {
        const [j, end] = hit;
        const o = end ? chains[j] : chains[j].slice().reverse();
        c = o.slice(0, -1).concat(c);
        dead.add(j); merged = true;
      }
      chains[i] = c;
    }
    chains = chains.filter((c, i) => !dead.has(i));
    chains = chains.filter(c => { if (isLoop(c)) { loops.push(c.slice(0, -1)); return false; } return true; });
  }
  // the open ends nearest to meeting (round 2, n4): where the drawing almost closes
  let gap = null;
  const ends = chains.flatMap((c, i) => [[i, c[0]], [i, c[c.length - 1]]]);
  if (ends.length <= 4000) {
    for (let a = 0; a < ends.length; a++) for (let b = a + 1; b < ends.length; b++) {
      if (ends[a][0] === ends[b][0] && chains[ends[a][0]].length < 3) continue; // the two ends of one straight line
      const d = Math.hypot(ends[a][1][0] - ends[b][1][0], ends[a][1][1] - ends[b][1][1]);
      if (!gap || d < gap.d) gap = { d, at: [(ends[a][1][0] + ends[b][1][0]) / 2, (ends[a][1][1] + ends[b][1][1]) / 2] };
    }
  }
  return { loops, open: chains.length, gap };
}

function inside(pt, poly) {
  let c = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const [xi, yi] = poly[i], [xj, yj] = poly[j];
    if ((yi > pt[1]) !== (yj > pt[1]) && pt[0] < ((xj - xi) * (pt[1] - yi)) / (yj - yi) + xi) c = !c;
  }
  return c;
}
/** shape a lies inside shape b (a smaller, and its points inside b) */
function within(a, b) {
  if (a.area >= b.area) return false;
  const A = a.box, B = b.box;
  if (A[0] < B[0] || A[1] < B[1] || A[2] > B[2] || A[3] > B[3]) return false;
  const probe = a.pts.length > 6 ? [a.pts[0], a.pts[Math.floor(a.pts.length / 3)], a.pts[Math.floor((2 * a.pts.length) / 3)]] : a.pts;
  return probe.every(p => inside(p, b.pts));
}
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;

/** DXF / SVG entities -> draft. Lines and arcs that meet are joined into closed loops first. The
 *  outline is the closed shape that holds the others (the largest of those that no other shape
 *  holds); shapes outside it are left out and said so. Inside it, nesting decides: a shape directly
 *  inside the outline is cut (a circle is a hole, anything else a pocket cut through), a shape
 *  inside that is an island left standing (its pocket is then cut half the thickness so the island
 *  stays joined to the part), a shape inside an island is cut again. Coordinates move so the
 *  outline's front-left corner is 0, 0.
 *  artwork: lettering or a logo with no plate edge drawn. Every shape is V-carved, openings and all,
 *  into a board 10 mm bigger than the drawing on each side. */
export function draftFromPolys(parsed, thickness, { artwork = false } = {}) {
  const ents = parsed.entities || [];
  const joined = joinOpen(ents);
  // a closed shape with no width (a line drawn there and back) is not a part
  const closed = closedShapes(ents, joined.loops);
  const shapes = closed.filter(sh => [0, 1].every(i => Math.max(...sh.pts.map(p => p[i])) - Math.min(...sh.pts.map(p => p[i])) > 0.01));
  const notes = [];
  if (closed.length > shapes.length) notes.push(`${plural(closed.length - shapes.length, 'line', 'lines')} with no width left out (a slit for a laser, thinner than any cutter)`);
  if (joined.loops.length) notes.push(`${plural(joined.loops.length, 'outline', 'outlines')} joined from lines and arcs`);
  const gapWords = g => (g && g.d < 5 && g.d >= 0.005 ? `: the nearest ends are ${+g.d.toFixed(3)} mm apart at X ${+g.at[0].toFixed(2)}, Y ${+g.at[1].toFixed(2)}` : '');
  if (joined.open) notes.push(`${plural(joined.open, 'open line', 'open lines')} left out (the ends do not meet${gapWords(joined.gap)})`);
  const skipped = Object.entries(parsed.skipped || {});
  if (skipped.length) notes.push(`left out: ${skipped.map(([k, n]) => `${n} ${k}`).join(', ')}`);
  if (!shapes.length) {
    const g = joined.gap;
    if (g && g.d < 0.005) throw new Error(`the lines meet at X ${+g.at[0].toFixed(2)}, Y ${+g.at[1].toFixed(2)} but never close into a shape: OtterCNC needs a closed outline`);
    throw new Error(g && g.d < 5
      ? `the outline does not close: two ends are ${+g.d.toFixed(3)} mm apart at X ${+g.at[0].toFixed(2)}, Y ${+g.at[1].toFixed(2)}. Join them in the drawing and import it again`
      : 'no closed shapes in the drawing: OtterCNC needs an outline');
  }
  for (const sh of shapes) {
    sh.area = area(sh.pts);
    const xs = sh.pts.map(p => p[0]), ys = sh.pts.map(p => p[1]);
    sh.box = [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
  }
  // nesting: each shape's parent is the smallest shape that holds it
  const order = [...shapes].sort((p, q) => q.area - p.area);
  for (let i = 0; i < order.length; i++) { // the smallest holder is the last bigger shape that holds it
    const sh = order[i];
    sh.parent = null;
    for (let j = i - 1; j >= 0; j--) if (within(sh, order[j])) { sh.parent = order[j]; break; }
  }
  const roots = shapes.filter(sh => !sh.parent);
  if (artwork) return { ...carved(shapes, thickness, notes), outside: 0 };
  const outer = roots.reduce((p, q) => (q.area > p.area ? q : p));
  const depthIn = sh => { let d = 0; for (let x = sh; x && x !== outer; x = x.parent) d++; return sh === outer || inTree(sh) ? d : -1; };
  const inTree = sh => { for (let x = sh.parent; x; x = x.parent) if (x === outer) return true; return false; };
  // a shape not inside the outline either crosses its edge (a hole on the edge: a notch the outline
  // should be drawn with) or lies wholly outside; both are left out, and said apart (round 2, n3)
  const stray = shapes.filter(sh => sh !== outer && !inTree(sh));
  const crossing = stray.filter(sh => sh.pts.some(p => inside(p, outer.pts))).length, outside = stray.length - crossing;
  if (crossing) notes.push(`${plural(crossing, 'shape crosses', 'shapes cross')} the outline's edge, left out: draw ${crossing === 1 ? 'it' : 'them'} as part of the outline`);
  if (outside) notes.push(`${plural(outside, 'shape', 'shapes')} outside the outline left out`);
  const x0 = Math.min(...outer.pts.map(p => p[0])), y0 = Math.min(...outer.pts.map(p => p[1]));
  const mv = p => [r4(p[0] - x0), r4(p[1] - y0)];
  const draft = { thickness, holes: [], pockets: [], slots: [], text: [] };
  draft.outline = outer.rect ? { rect: [r4(Math.max(...outer.pts.map(p => p[0])) - x0), r4(Math.max(...outer.pts.map(p => p[1])) - y0)] } : { polygon: cutPts(outer).map(mv) };
  let through = 0, withIslands = 0;
  const half = r4(Math.round((thickness / 2) * 10) / 10 || thickness / 2);
  for (const sh of shapes) {
    const d = depthIn(sh);
    if (d <= 0 || d % 2 === 0) continue; // the outline, shapes outside it, islands
    const islands = shapes.filter(x => x.parent === sh);
    const c = sh.circle || asCircle(sh.pts);
    if (c && !islands.length) { draft.holes.push({ x: r4(c.cx - x0), y: r4(c.cy - y0), dia: r4(c.dia) }); continue; }
    const pk = { polygon: cutPts(sh).map(mv), depth: islands.length ? half : thickness };
    if (islands.length) { pk.islands = islands.map(x => cutPts(x).map(mv)); withIslands++; } else through++;
    draft.pockets.push(pk);
  }
  if (through) notes.push(`${plural(through, 'inner shape', 'inner shapes')} cut through: change the depth on the Part step`);
  if (withIslands) notes.push(`${plural(withIslands, 'pocket keeps its island', 'pockets keep their islands')} standing, cut ${half} mm deep: change the depth on the Part step`);
  // holes that run into each other cut one odd-shaped opening, not two round ones
  let overlap = 0;
  for (let i = 0; i < draft.holes.length && draft.holes.length <= 3000; i++) for (let j = i + 1; j < draft.holes.length; j++) {
    const a = draft.holes[i], b = draft.holes[j];
    if (Math.hypot(a.x - b.x, a.y - b.y) < (a.dia + b.dia) / 2 - 1e-6) overlap++;
  }
  if (overlap) notes.push(`${plural(overlap, 'pair of holes overlaps', 'pairs of holes overlap')}: check the drawing`);
  if (parsed.note) notes.push(parsed.note);
  return { draft, notes, outside };
}

const BOARD_EDGE = 10;
function carved(shapes, thickness, notes) {
  const lo = [0, 1].map(k => Math.min(...shapes.map(s => s.box[k])) - BOARD_EDGE), hi = [2, 3].map(k => Math.max(...shapes.map(s => s.box[k])) + BOARD_EDGE);
  const mv = p => [r4(p[0] - lo[0]), r4(p[1] - lo[1])];
  const level = sh => { let d = 0; for (let x = sh.parent; x; x = x.parent) d++; return d; };
  const depth = r4(Math.min(1.5, thickness / 3));
  const carves = shapes.filter(sh => level(sh) % 2 === 0).map(sh => {
    const islands = shapes.filter(x => x.parent === sh).map(x => cutPts(x).map(mv));
    return { kind: 'vcarve', polygon: cutPts(sh).map(mv), ...(islands.length ? { islands } : {}), depth };
  });
  const size = [r4(hi[0] - lo[0]), r4(hi[1] - lo[1])];
  notes.push(`carved ${depth} mm deep with a V-bit into a ${+size[0].toFixed(1)} x ${+size[1].toFixed(1)} mm board (${BOARD_EDGE} mm around the drawing): remove Outline to leave the board whole`);
  return { draft: { thickness, holes: [], pockets: [], slots: [], text: [], outline: { rect: size }, carves }, notes };
}

/** binary or ASCII STL -> {verts: Float32Array, 9 numbers (three xyz corners) per triangle} */
/** a point that is not a number (a cut-off or edited file) would make the part's size NaN: refused */
const goodVerts = v => { if (!v.every(Number.isFinite)) throw new Error('this STL is damaged: a corner of a triangle is not a number. Export it again'); return { verts: v }; };
export function parseSTL(buf) {
  const u8 = new Uint8Array(buf);
  const head = new TextDecoder().decode(u8.subarray(0, Math.min(256, u8.length)));
  const dv = new DataView(buf);
  const n = u8.length >= 84 ? dv.getUint32(80, true) : 0;
  if (u8.length === 84 + n * 50 && n > 0) {
    const v = new Float32Array(n * 9);
    for (let i = 0; i < n; i++) for (let k = 0; k < 9; k++) v[i * 9 + k] = dv.getFloat32(84 + i * 50 + 12 + k * 4, true);
    return goodVerts(v);
  }
  if (!/^\s*solid/.test(head)) throw new Error('not an STL file');
  const nums = [...new TextDecoder().decode(u8).matchAll(/vertex\s+(\S+)\s+(\S+)\s+(\S+)/g)].flatMap(m => [+m[1], +m[2], +m[3]]);
  if (!nums.length) throw new Error('no triangles in this STL');
  return goodVerts(Float32Array.from(nums));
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

/** a flat part's mesh gives its outline, holes and pockets (mesh_import.js). Any other mesh has no features to read:
 *  Studio uses its top-view footprint (convex hull) and its thickness, and says so.
 *  step: whether this copy opens STEP files (GET /api/studio/capabilities), so the note never points
 *  at a door the same screen says is shut (UX inventory G8) */
export function draftFromMesh(mesh, { step = false } = {}) {
  const v = mesh.verts;
  const pts = [];
  let z0 = Infinity, z1 = -Infinity;
  for (let i = 0; i < v.length; i += 3) { pts.push([v[i], v[i + 1]]); z0 = Math.min(z0, v[i + 2]); z1 = Math.max(z1, v[i + 2]); }
  const hl = hull(pts);
  const x0 = Math.min(...hl.map(p => p[0])), y0 = Math.min(...hl.map(p => p[1]));
  const th = r4(z1 - z0);
  if (!(th > 0)) throw new Error('the mesh is flat (no thickness)');
  const got = featuresFromMesh(v);
  if (got) return draftFromFeatures(got, th);
  return { draft: { thickness: th, outline: { polygon: hl.map(p => [r4(p[0] - x0), r4(p[1] - y0)]) } },
    notes: [stlNote(step)] };
}
function draftFromFeatures(got, th) {
  const o = got.outline.pts, x0 = Math.min(...o.map(p => p[0])), y0 = Math.min(...o.map(p => p[1]));
  const mv = ps => ps.map(p => [r4(p[0] - x0), r4(p[1] - y0)]);
  const draft = { thickness: th, outline: { polygon: mv(o) }, holes: [], pockets: [] };
  for (const f of got.feats) {
    const c = f.islands.length ? null : asCircle(f.pts), depth = f.through ? th : r4(f.depth);
    if (c) draft.holes.push({ x: r4(c.cx - x0), y: r4(c.cy - y0), dia: Math.round(c.dia * 1e3) / 1e3, ...(f.through ? {} : { depth }) });
    else draft.pockets.push({ polygon: mv(f.pts), depth, ...(f.islands.length ? { islands: f.islands.map(i => mv(i.pts)) } : {}) });
  }
  const n = draft.holes.length, m = draft.pockets.length;
  const notes = [`read from the mesh: the outline${n ? `, ${plural(n, 'hole', 'holes')}` : ''}${m ? `, ${plural(m, 'pocket', 'pockets')}` : ''}. Check the sizes: a mesh's curves are short flats`];
  if (got.turned) notes.push('turned over, so its pockets face up');
  if (!got.exact) notes.push(`${(got.off * 100).toFixed(1)} % of its shape did not come in (chamfers, rounded or sloped faces): those are not cut`);
  return { draft, notes };
}

/** the name a job takes from the part imported into it, or null to keep its name: only a job still
 *  called by its default ("Job 3") is renamed, from the STEP product name the server read, else the
 *  file name without its extension ("haas_bracket.step" -> "haas bracket") */
export function jobNameFrom(current, partName, fileName) {
  if (!/^job \d+$/i.test(String(current || '').trim())) return null;
  const stem = String(fileName || '').replace(/\.[a-z0-9]{2,5}$/i, '').replace(/[_]+/g, ' ');
  const n = String(partName || stem).replace(/\s+/g, ' ').trim().slice(0, 80);
  return n || null;
}

export function stlNote(step) {
  return step ? 'this STL has sloped or curved faces, so only its outline (with any inward corners filled) and thickness came in: import the STEP file to get its holes and pockets'
    : 'this STL has sloped or curved faces, so only its outline (with any inward corners filled) and thickness came in: import a DXF or SVG of the top face to get its holes and pockets';
}

/** what an imported hole was taken for ("M6 clearance, normal fit, ISO 273"), so the person can change it */
export function recognisedText(f) {
  const r = f && f.recognised;
  if (!r || !r.label) return '';
  return `Read as ${r.label}${r.standard ? ` (${r.standard})` : ''}. Change what matters below if it is a fit.`;
}
