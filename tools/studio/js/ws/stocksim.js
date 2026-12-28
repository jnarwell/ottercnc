// Stock-removal simulation for Manufacture's player (a 2.5-D heightmap, the same idea as
// tools/cam/stocksim.py) and the issue marks along a solved toolpath: cuts outside every feature
// (gouge), the tool inside a keep-out or a clamp below clearance, rapids below the stock top.
// Pure functions over plain arrays, in stock coordinates (front-left-top corner 0,0,0; Z down
// negative). No DOM, no machine.

const MAX_CELLS = 40000;

/** a heightmap over the stock top: h[j * nx + i] = top Z of cell (i, j); 0 = untouched */
export function createHeightmap(sx, sy, depth, cellHint = 0.5) {
  const cell = Math.max(cellHint, Math.sqrt((sx * sy) / MAX_CELLS));
  const nx = Math.max(2, Math.ceil(sx / cell) + 1), ny = Math.max(2, Math.ceil(sy / cell) + 1);
  return { sx, sy, depth, cell, nx, ny, h: new Float32Array(nx * ny), upTo: 0, version: 0 };
}
export function resetHeightmap(hm) { hm.h.fill(0); hm.upTo = 0; hm.version++; }

function stamp(hm, x, y, z, r, vee) {
  if (vee > 0) r = Math.min(r, -z * vee);   // a V-bit cuts only as wide as it is deep
  const { cell, nx, ny, h } = hm;
  const i0 = Math.max(0, Math.floor((x - r) / cell)), i1 = Math.min(nx - 1, Math.ceil((x + r) / cell));
  const j0 = Math.max(0, Math.floor((y - r) / cell)), j1 = Math.min(ny - 1, Math.ceil((y + r) / cell));
  const r2 = r * r;
  let hit = false;
  for (let j = j0; j <= j1; j++) {
    const dy = j * cell - y;
    for (let i = i0; i <= i1; i++) {
      const dx = i * cell - x;
      if (dx * dx + dy * dy > r2) continue;
      const k = j * nx + i;
      const c = vee > 0 ? z + Math.sqrt(dx * dx + dy * dy) / vee : z;
      if (c < h[k]) { h[k] = c; hit = true; }
    }
  }
  return hit;
}

/** carve the moves from point index hm.upTo to `to` (exclusive end point index) with a flat tool,
 *  or a V-bit when vee (half-width per mm of depth) is given */
export function carveTo(hm, pts, to, r, vee = 0) {
  let changed = false;
  for (let i = Math.max(1, hm.upTo); i <= Math.min(to, pts.length - 1); i++) {
    const a = pts[i - 1], b = pts[i];
    if (a[2] >= 0 && b[2] >= 0) continue;
    const L = Math.hypot(b[0] - a[0], b[1] - a[1]);
    const n = Math.max(1, Math.ceil(L / (hm.cell * 0.5)));
    for (let k = 0; k <= n; k++) {
      const t = k / n;
      const z = a[2] + (b[2] - a[2]) * t;
      if (z >= 0) continue;
      if (stamp(hm, a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, Math.max(z, -hm.depth), r, vee)) changed = true;
    }
  }
  hm.upTo = Math.max(hm.upTo, Math.min(to, pts.length - 1) + 1);
  if (changed) hm.version++;
  return changed;
}

/** bring the heightmap to point index idx (re-starting when the player went backwards) */
export function simulateTo(hm, pts, idx, r) {
  if (idx + 1 < hm.upTo) resetHeightmap(hm);
  return carveTo(hm, pts, idx, r);
}

// ---------------------------------------------------------------- geometry helpers
function distSeg(p, a, b) {
  const vx = b[0] - a[0], vy = b[1] - a[1];
  const L2 = vx * vx + vy * vy;
  const t = L2 ? Math.max(0, Math.min(1, ((p[0] - a[0]) * vx + (p[1] - a[1]) * vy) / L2)) : 0;
  return Math.hypot(p[0] - a[0] - t * vx, p[1] - a[1] - t * vy);
}
function inPoly(p, poly) {
  let inside = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const [xi, yi] = poly[i], [xj, yj] = poly[j];
    if ((yi > p[1]) !== (yj > p[1]) && p[0] < ((xj - xi) * (p[1] - yi)) / (yj - yi || 1e-12) + xi) inside = !inside;
  }
  return inside;
}
const inRect = (p, r, m = 0) => p[0] >= r[0] - m && p[0] <= r[2] + m && p[1] >= r[1] - m && p[1] <= r[3] + m;

/** regions a cut may touch: [{name, test(p) -> bool}] from feature outlines in stock coords */
export function allowedRegions(features, r, tol = 0.05) {
  return features.map(f => {
    const polys = f.polys;
    const closed = f.closed;
    return { name: f.name, test: p => {
      if (f.wholeStock) return true;
      for (const pl of polys) {
        if (closed && pl.length > 2 && inPoly(p, pl)) return true;
        for (let i = 1; i < pl.length; i++) if (distSeg(p, pl[i - 1], pl[i]) <= r + (f.extra || 0) + tol) return true;
      }
      return false;
    } };
  });
}

/**
 * Issue marks along a path (stock coords). opts: {r, regions (allowedRegions), keepouts [{name, rect}],
 * clamps [{name, rect}], clearance (mm above the stock top that clears a clamp), segs (explain
 * records, for the move kind), stockTop 0}. Returns [{i, kind:'error'|'warning', type, text}],
 * one per run of consecutive offending moves.
 */
export function pathIssues(pts, opts) {
  const { r, regions = [], keepouts = [], clamps = [], clearance = 5, segs = [] } = opts;
  const out = [];
  const open = new Map();
  const flag = (key, i, mk) => { if (!open.has(key)) { const m = { i, ...mk() }; open.set(key, m); out.push(m); } open.get(key).last = i; };
  const close = key => open.delete(key);
  for (let i = 1; i < pts.length; i++) {
    const p = pts[i], q = pts[i - 1];
    const kind = (segs[i] || {}).kind;
    const cutting = p[2] < -0.01;
    // a rapid below the stock top
    if (kind === 'air' && Math.min(p[2], q[2]) < -0.01) flag('rapid', i, () => ({ kind: 'error', type: 'rapid', text: `rapid move ${Math.abs(Math.min(p[2], q[2])).toFixed(2)} mm below the stock top` }));
    else close('rapid');
    // gouge: a cut outside every feature
    if (cutting && regions.length && !regions.some(g => g.test(p))) flag('gouge', i, () => ({ kind: 'error', type: 'gouge', text: `cut outside every feature at X ${p[0].toFixed(1)} Y ${p[1].toFixed(1)} Z ${p[2].toFixed(2)} (gouge)` }));
    else close('gouge');
    for (const k of keepouts) {
      const key = `ko:${k.name}`;
      if (p[2] < clearance && inRect(p, k.rect, r)) flag(key, i, () => ({ kind: 'error', type: 'keepout', text: `tool inside ${k.name} at Z ${p[2].toFixed(1)}` }));
      else close(key);
    }
    for (const c of clamps) {
      const key = `cl:${c.name}`;
      if (p[2] < (c.top ?? clearance) && inRect(p, c.rect, r)) flag(key, i, () => ({ kind: 'error', type: 'clamp', text: `tool vs ${c.name} (holder and clamp collide below Z ${(c.top ?? clearance).toFixed(0)})` }));
      else close(key);
    }
  }
  return out;
}
