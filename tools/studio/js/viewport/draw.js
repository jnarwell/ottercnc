// Overlay drawing Studio adds to the twin's (tools/twin/js/overlay.js): solved toolpaths in a
// colour mode (move type by default, Fusion's colours; or binding constraint, feed, error...),
// the setup's stock box and keep-outs. proj(p) -> [x, y, depth] in CSS px.

function seg(g, a, b, color, width, dash = []) {
  g.lineWidth = width;
  g.strokeStyle = color;
  g.setLineDash(dash);
  g.beginPath();
  g.moveTo(a[0], a[1]);
  g.lineTo(b[0], b[1]);
  g.stroke();
}

/**
 * tp: {pts: [[x,y,z]...], colorOf(i) -> css colour of segment i (from point i to i+1),
 *      hidden(i) -> bool, upTo (index reached in a simulation), at (tool point), highlight: Set}
 * Returns [[a,b], ...] projected segments for click hit-testing.
 */
export function drawToolpath(g, proj, tp) {
  const P = tp.pts.map(proj);
  const out = [];
  const N = P.length;
  const stride = N > 20000 ? Math.ceil(N / 20000) : 1;
  for (let i = 0; i + stride < N; i += stride) {
    const a = P[i], b = P[i + stride];
    out.push([a, b]);
    if (a[2] > 1 || b[2] > 1 || (tp.hidden && tp.hidden(i))) continue;
    const done = tp.upTo != null && i < tp.upTo;
    const hl = tp.highlight && (typeof tp.highlight === 'function' ? tp.highlight(i) : tp.highlight.has(i));
    if (hl) seg(g, a, b, '#ffffffdd', 5);
    seg(g, a, b, tp.colorOf(i), hl ? 3 : 1.6, tp.dashed && tp.dashed(i) ? [4, 3] : []);
    if (tp.upTo != null && !done) { g.globalAlpha = 1; }
    if (done && tp.fadeDone) { seg(g, a, b, '#ffffff99', 1.6); }
  }
  if (tp.at) {
    const c = proj(tp.at);
    if (c[2] < 1) {
      g.setLineDash([]);
      g.beginPath();
      g.arc(c[0], c[1], 5, 0, Math.PI * 2);
      g.fillStyle = '#0b6bd8';
      g.fill();
      g.lineWidth = 2;
      g.strokeStyle = '#fff';
      g.stroke();
    }
  }
  return out;
}

/** stock box in machine mm: {lo:[3], hi:[3], color}: dashed edges */
export function drawStockBox(g, proj, { lo, hi, color = '#8a6d3b' }) {
  const c = [];
  for (const z of [lo[2], hi[2]]) c.push([lo[0], lo[1], z], [hi[0], lo[1], z], [hi[0], hi[1], z], [lo[0], hi[1], z]);
  const P = c.map(proj);
  if (P.some(p => p[2] > 1)) return;
  const E = [[0, 1], [1, 2], [2, 3], [3, 0], [4, 5], [5, 6], [6, 7], [7, 4], [0, 4], [1, 5], [2, 6], [3, 7]];
  for (const [a, b] of E) seg(g, P[a], P[b], color, 1.2, [5, 3]);
}

/** keep-out rectangles at a Z: [{lo:[x,y], hi:[x,y], z}] hatched red */
export function drawKeepouts(g, proj, list) {
  for (const k of list) {
    const P = [[k.lo[0], k.lo[1]], [k.hi[0], k.lo[1]], [k.hi[0], k.hi[1]], [k.lo[0], k.hi[1]]].map(p => proj([p[0], p[1], k.z]));
    if (P.some(p => p[2] > 1)) continue;
    g.save();
    g.beginPath();
    P.forEach(([x, y], i) => (i ? g.lineTo(x, y) : g.moveTo(x, y)));
    g.closePath();
    g.fillStyle = 'rgba(207,34,46,.12)';
    g.fill();
    g.clip();
    g.strokeStyle = 'rgba(207,34,46,.35)';
    g.lineWidth = 1;
    const xs = P.map(p => p[0]), ys = P.map(p => p[1]);
    const x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = Math.min(...ys), y1 = Math.max(...ys);
    g.setLineDash([]);
    for (let x = x0 - (y1 - y0); x < x1; x += 8) { g.beginPath(); g.moveTo(x, y1); g.lineTo(x + (y1 - y0), y0); g.stroke(); }
    g.restore();
    for (let i = 0; i < 4; i++) seg(g, P[i], P[(i + 1) % 4], 'rgba(207,34,46,.7)', 1.2, [4, 3]);
  }
}

/** a machine's keep-out zones as translucent boxes, in machine coordinates; an axis left open
 *  (null) spans the homed box on that axis */
export function drawZones(g, proj, zones, box) {
  if (!box) return;
  for (const z of zones || []) {
    const r = ['x', 'y', 'z'].map((a, i) => z[a] || [box.lo[i], box.hi[i]]);
    const c = (i, j, k) => proj([r[0][i], r[1][j], r[2][k]]);
    const V = [c(0, 0, 0), c(1, 0, 0), c(1, 1, 0), c(0, 1, 0), c(0, 0, 1), c(1, 0, 1), c(1, 1, 1), c(0, 1, 1)];
    if (V.some(p => p[2] > 1)) continue;
    const faces = [[0, 1, 2, 3], [4, 5, 6, 7], [0, 1, 5, 4], [1, 2, 6, 5], [2, 3, 7, 6], [3, 0, 4, 7]];
    g.save();
    g.fillStyle = 'rgba(207,34,46,.07)';
    for (const f of faces) { g.beginPath(); f.forEach((n, i) => (i ? g.lineTo(V[n][0], V[n][1]) : g.moveTo(V[n][0], V[n][1]))); g.closePath(); g.fill(); }
    g.restore();
    for (const [a, b] of [[0, 1], [1, 2], [2, 3], [3, 0], [4, 5], [5, 6], [6, 7], [7, 4], [0, 4], [1, 5], [2, 6], [3, 7]]) seg(g, V[a], V[b], 'rgba(207,34,46,.6)', 1.1, [4, 3]);
    const top = [4, 5, 6, 7].map(n => V[n]);
    g.save(); g.font = '600 11px system-ui, sans-serif'; g.fillStyle = 'rgba(160,20,30,.9)';
    g.fillText(z.name, Math.min(...top.map(p => p[0])) + 4, Math.min(...top.map(p => p[1])) - 4); g.restore();
  }
}

/** where a STOP left the machine: a red ring with a cross and a label, in machine mm */
export function drawStopMark(g, proj, { at, label = 'STOP' }) {
  const c = proj(at);
  if (c[2] > 1) return;
  g.save();
  g.setLineDash([]);
  g.lineWidth = 3;
  g.strokeStyle = '#fff';
  g.beginPath(); g.arc(c[0], c[1], 9, 0, Math.PI * 2); g.stroke();
  g.lineWidth = 2;
  g.strokeStyle = '#cf222e';
  g.beginPath(); g.arc(c[0], c[1], 9, 0, Math.PI * 2); g.stroke();
  g.beginPath(); g.moveTo(c[0] - 5, c[1] - 5); g.lineTo(c[0] + 5, c[1] + 5); g.moveTo(c[0] + 5, c[1] - 5); g.lineTo(c[0] - 5, c[1] + 5); g.stroke();
  g.font = '600 11px system-ui, sans-serif';
  const w = g.measureText(label).width;
  g.fillStyle = 'rgba(207,34,46,.92)';
  g.fillRect(c[0] + 13, c[1] - 9, w + 10, 18);
  g.fillStyle = '#fff';
  g.fillText(label, c[0] + 18, c[1] + 4);
  g.restore();
}
