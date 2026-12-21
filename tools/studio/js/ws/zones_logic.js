// Keep-out zone helpers with no DOM: words for a zone, and the API body from two corners.

export const AXES = ['x', 'y', 'z'];

/** one zone's extents in words: "X −400 to −300 · Y any · Z any" */
export function zoneWords(z) {
  return AXES.map(a => `${a.toUpperCase()} ${z[a] ? `${Math.round(z[a][0])} to ${Math.round(z[a][1])}` : 'any'}`).join(' · ');
}

/** two corners -> the API body: each axis [lo, hi], or omitted when both corners leave it empty */
export function zoneBody(name, c1, c2) {
  const out = { name: String(name || '').trim() };
  AXES.forEach((a, i) => {
    const p = c1[i], q = c2[i];
    if (p == null && q == null) return;
    if (p == null || q == null) throw new Error(`${a.toUpperCase()}: give both corners or neither`);
    if (p === q) throw new Error(`${a.toUpperCase()}: the corners are the same`);
    out[a] = [Math.min(p, q), Math.max(p, q)];
  });
  if (!out.name) throw new Error('name the zone');
  if (!AXES.some(a => out[a])) throw new Error('give at least one axis');
  return out;
}
