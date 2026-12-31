// SVG and DXF import into sketch entities (work mm, Y up). Supported: SVG rect, circle, ellipse
// (as polygon), line, polyline, polygon, path (M L H V C S Q T A Z, curves flattened), use; DXF ASCII
// LINE, LWPOLYLINE, POLYLINE/VERTEX, CIRCLE, ARC, ELLIPSE, SPLINE, INSERT of a block. Anything else is counted and reported.

let n = 0;
const id = () => `k${Date.now().toString(36)}${(n++).toString(36)}`;

/** SVG text → {entities, skipped, scale, note}. Units: mm if the root says so, else 1 user unit = 1 mm. */
export function parseSVG(text) {
  const docx = new DOMParser().parseFromString(text, 'image/svg+xml');
  const svg = docx.querySelector('svg');
  if (!svg || docx.querySelector('parsererror')) throw new Error('not an SVG file');
  const vb = (svg.getAttribute('viewBox') || '').split(/[\s,]+/).map(Number);
  const wAttr = svg.getAttribute('width') || '';
  let scale = 1, note = 'no size in the file: 1 drawing unit read as 1 mm';
  const m = /^([\d.]+)\s*(mm|cm|in|px|pt)?$/.exec(wAttr.trim());
  // a pixel: 1/96 inch, but Illustrator draws at 72 to the inch and Inkscape before 0.92 at 90
  const oldInk = /^0\.(\d+)/.exec(svg.getAttribute('inkscape:version') || '');
  const dpi = /Adobe Illustrator/i.test(text.slice(0, 4000)) ? 72 : oldInk && Number(oldInk[1].slice(0, 2).padEnd(2, '0')) < 92 ? 90 : 96;
  if (m && m[2] && m[2] !== 'px' && vb.length !== 4) { scale = 25.4 / dpi; note = `no drawing area in the file: read at ${dpi} units to the inch`; }
  if (m && vb.length === 4 && vb[2] > 0) {
    const mm = { mm: 1, cm: 10, in: 25.4, px: 25.4 / dpi, pt: 25.4 / 72, undefined: 25.4 / dpi }[m[2]];
    scale = (Number(m[1]) * mm) / vb[2];
    note = Math.abs(scale - 1) < 1e-9 ? '' : `sized from the file's width, ${wAttr}${dpi !== 96 && (!m[2] || m[2] === 'px') ? ` at ${dpi} to the inch` : ''}`;
  }
  const H = vb.length === 4 ? vb[1] + vb[3] : Number(svg.getAttribute('height')) || 0;
  const tf = p => [round(p[0] * scale), round((H - p[1]) * scale)];
  const out = [], skipped = {};
  const num = (el, a) => Number(el.getAttribute(a) || 0);
  const SHAPES = 'rect, circle, ellipse, line, polyline, polygon, path, text';
  const bad = tag => { const k = `${tag} with a transform OtterCNC cannot read`; skipped[k] = (skipped[k] || 0) + 1; };
  // the transform from `el` up to (not including) `stop`: its own and every enclosing group's
  const chainTo = (el, stop) => { let M = IDENT; const ch = []; for (let a = el; a && a !== stop; a = a.parentElement) if (a.getAttribute && a.getAttribute('transform')) ch.unshift(a.getAttribute('transform')); for (const t of ch) M = mul(M, parseTransform(t)); return M; };
  // every shape to read with its full transform: drawn shapes, and shapes placed by <use> (round 2, n1)
  const items = [];
  const hidden = el => { for (let a = el; a && a.getAttribute; a = a.parentElement) if (a.getAttribute('display') === 'none' || /(^|;)\s*display\s*:\s*none/.test(a.getAttribute('style') || '')) return true; return false; };
  for (const el of svg.querySelectorAll(`${SHAPES}, use`)) {
    const tag = el.tagName.toLowerCase();
    if (el.closest('defs, clipPath, mask, symbol, pattern, marker')) continue;
    if (hidden(el)) { skipped['hidden shape'] = (skipped['hidden shape'] || 0) + 1; continue; }
    let M;
    try { M = chainTo(el, svg); } catch (e) { bad(tag); continue; }
    if (tag !== 'use') { items.push([el, M]); continue; }
    const ref = (el.getAttribute('href') || el.getAttributeNS('http://www.w3.org/1999/xlink', 'href') || '').replace(/^#/, '');
    const tgt = ref && docx.getElementById(ref);
    if (!tgt) { skipped['use of a missing shape'] = (skipped['use of a missing shape'] || 0) + 1; continue; }
    const U = mul(M, [1, 0, 0, 1, num(el, 'x'), num(el, 'y')]);
    const inner = tgt.matches(SHAPES) ? [tgt] : [...tgt.querySelectorAll(SHAPES)];
    for (const t of inner) {
      try { items.push([t, mul(U, t === tgt ? chainTo(t, t.parentElement) : chainTo(t, tgt.parentElement))]); } catch (e) { bad(t.tagName.toLowerCase()); }
    }
  }
  for (const [el, M] of items) {
    const tag = el.tagName.toLowerCase();
    const T = p => tf(apply(M, p));
    const k = scale * Math.max(Math.hypot(M[0], M[1]), Math.hypot(M[2], M[3])); // mm per unit of this shape, at most
    const sim = similarity(M); // {s} when M keeps circles circles and rects axis-aligned rects
    if (tag === 'rect') {
      const x = num(el, 'x'), y = num(el, 'y'), w = num(el, 'width'), hh = num(el, 'height');
      // rounded corners (rx, ry; one given means both, each at most half the side): an outline of arcs
      let rx = el.hasAttribute('rx') ? num(el, 'rx') : null, ry = el.hasAttribute('ry') ? num(el, 'ry') : null;
      if (rx == null) rx = ry; if (ry == null) ry = rx;
      rx = Math.min(Math.max(rx || 0, 0), w / 2); ry = Math.min(Math.max(ry || 0, 0), hh / 2);
      if (rx > 0 && ry > 0) {
        const pts = [];
        const N = Math.max(3, arcPts(0, 0, Math.max(rx, ry), 0, Math.PI / 2, k).length - 1);
        const q = (cx, cy, a0) => { for (let i = 0; i <= N; i++) { const a = a0 + (i / N) * (Math.PI / 2); pts.push(T([cx + rx * Math.cos(a), cy + ry * Math.sin(a)])); } };
        q(x + w - rx, y + ry, -Math.PI / 2); q(x + w - rx, y + hh - ry, 0); q(x + rx, y + hh - ry, Math.PI / 2); q(x + rx, y + ry, Math.PI);
        out.push({ id: id(), kind: 'poly', closed: true, pts });
      } else if (sim && sim.axis) {
        const a = T([x, y]), b = T([x + w, y + hh]);
        out.push({ id: id(), kind: 'rect', x: Math.min(a[0], b[0]), y: Math.min(a[1], b[1]), w: round(Math.abs(b[0] - a[0])), h: round(Math.abs(b[1] - a[1])) });
      } else out.push({ id: id(), kind: 'poly', closed: true, pts: [[x, y], [x + w, y], [x + w, y + hh], [x, y + hh]].map(T) });
    } else if (tag === 'circle' || tag === 'ellipse') {
      const cx = num(el, 'cx'), cy = num(el, 'cy');
      const rx = tag === 'circle' ? num(el, 'r') : num(el, 'rx'), ry = tag === 'circle' ? rx : num(el, 'ry');
      if (tag === 'circle' && sim) {
        const [x, y] = T([cx, cy]);
        out.push({ id: id(), kind: 'circle', cx: x, cy: y, r: round(rx * sim.s * scale) });
      } else out.push({ id: id(), kind: 'poly', closed: true, pts: arcPts(0, 0, 1, 0, 2 * Math.PI, k * Math.max(rx, ry)).slice(0, -1).map(([c, s]) => T([cx + rx * c, cy + ry * s])) });
    } else if (tag === 'line') {
      out.push({ id: id(), kind: 'poly', closed: false, pts: [T([num(el, 'x1'), num(el, 'y1')]), T([num(el, 'x2'), num(el, 'y2')])] });
    } else if (tag === 'polyline' || tag === 'polygon') {
      const v = (el.getAttribute('points') || '').trim().split(/[\s,]+/).map(Number);
      const pts = [];
      for (let i = 0; i + 1 < v.length; i += 2) pts.push(T([v[i], v[i + 1]]));
      if (pts.length >= 2) out.push({ id: id(), kind: 'poly', closed: tag === 'polygon', pts });
    } else if (tag === 'path') {
      for (const sub of pathToPolys(el.getAttribute('d') || '', k)) if (sub.pts.length >= 2) out.push({ id: id(), kind: 'poly', closed: sub.closed, pts: sub.pts.map(T) });
    } else skipped[tag] = (skipped[tag] || 0) + 1;
  }
  return { entities: out, skipped, note };
}

function round(v) { return Math.round(v * 1000) / 1000; }

// 2D affine transforms as [a, b, c, d, e, f] (SVG's matrix order): x' = a x + c y + e, y' = b x + d y + f
const IDENT = [1, 0, 0, 1, 0, 0];
export function mul(m, n) {
  return [m[0] * n[0] + m[2] * n[1], m[1] * n[0] + m[3] * n[1], m[0] * n[2] + m[2] * n[3], m[1] * n[2] + m[3] * n[3],
    m[0] * n[4] + m[2] * n[5] + m[4], m[1] * n[4] + m[3] * n[5] + m[5]];
}
export function apply(m, p) { return [m[0] * p[0] + m[2] * p[1] + m[4], m[1] * p[0] + m[3] * p[1] + m[5]]; }
/** an SVG transform attribute (matrix, translate, scale, rotate, skewX, skewY, in a list) -> matrix */
export function parseTransform(t) {
  let M = IDENT;
  const re = /(matrix|translate|scale|rotate|skewX|skewY)\s*\(([^)]*)\)/g;
  let m, seen = 0;
  while ((m = re.exec(t))) {
    seen += m[0].length;
    const v = (m[2].trim().match(/-?(?:\d*\.\d+|\d+\.?)(?:e[-+]?\d+)?/gi) || []).map(Number);
    const r = d => (d * Math.PI) / 180;
    let n;
    if (m[1] === 'matrix') { if (v.length !== 6) throw new Error('matrix needs 6 numbers'); n = v; }
    else if (m[1] === 'translate') n = [1, 0, 0, 1, v[0] || 0, v[1] || 0];
    else if (m[1] === 'scale') n = [v[0] ?? 1, 0, 0, v.length > 1 ? v[1] : (v[0] ?? 1), 0, 0];
    else if (m[1] === 'rotate') {
      const a = r(v[0] || 0), c = Math.cos(a), s2 = Math.sin(a);
      n = [c, s2, -s2, c, 0, 0];
      if (v.length >= 3) n = mul(mul([1, 0, 0, 1, v[1], v[2]], n), [1, 0, 0, 1, -v[1], -v[2]]);
    } else if (m[1] === 'skewX') n = [1, 0, Math.tan(r(v[0] || 0)), 1, 0, 0];
    else n = [1, Math.tan(r(v[0] || 0)), 0, 1, 0, 0];
    M = mul(M, n);
  }
  if (!seen && t.trim()) throw new Error(`transform ${t}`);
  return M;
}
/** {s, axis} when the transform is a uniform scale (with a turn or a mirror): circles stay circles;
 *  axis: it keeps rectangles axis-aligned too. null otherwise. */
export function similarity(m) {
  const [a, b, c, d] = m;
  const sx = Math.hypot(a, b), sy = Math.hypot(c, d);
  if (Math.abs(sx - sy) > 1e-9 * Math.max(1, sx) || Math.abs(a * c + b * d) > 1e-9 * Math.max(1, sx * sy)) return null;
  return { s: sx, axis: Math.abs(b) < 1e-12 && Math.abs(c) < 1e-12 };
}

/** points along a circular arc from angle a0 to a1 (radians, either direction), chord error <= 0.01 mm
 *  in drawing units scaled by `k` (mm per unit); both ends included */
export function arcPts(cx, cy, r, a0, a1, k = 1) {
  const tol = 0.01 / Math.max(k, 1e-9);
  const step = r > tol ? 2 * Math.acos(1 - tol / r) : Math.PI / 4;
  const n = Math.max(2, Math.min(720, Math.ceil(Math.abs(a1 - a0) / Math.min(step, Math.PI / 8))));
  return Array.from({ length: n + 1 }, (_, q) => { const a = a0 + ((a1 - a0) * q) / n; return [cx + r * Math.cos(a), cy + r * Math.sin(a)]; });
}

/** vertices [[x, y, bulge]] of a polyline -> points with every bulged edge as an arc (DXF: bulge =
 *  tan(included angle / 4), positive counter-clockwise) */
export function bulgePts(verts, closed, k = 1) {
  const out = [];
  const n = verts.length;
  for (let i = 0; i < n; i++) {
    const [x0, y0, b] = verts[i];
    out.push([x0, y0]);
    if (i === n - 1 && !closed) break;
    const [x1, y1] = verts[(i + 1) % n];
    if (!b) continue;
    const th = 4 * Math.atan(b);                       // included angle, signed
    const dx = x1 - x0, dy = y1 - y0, L = Math.hypot(dx, dy);
    if (L < 1e-12) continue;
    const r = L / (2 * Math.sin(Math.abs(th) / 2));
    const hgt = r * Math.cos(th / 2) * Math.sign(th); // centre offset from the chord's midpoint, to the left for CCW
    const cx = (x0 + x1) / 2 - (dy / L) * hgt, cy = (y0 + y1) / 2 + (dx / L) * hgt;
    const a0 = Math.atan2(y0 - cy, x0 - cx);
    const pts = arcPts(cx, cy, Math.abs(r), a0, a0 + th, k);
    out.push(...pts.slice(1, -1));
  }
  return out;
}

const CURVE_TOL = 0.01; // mm between a curve and the straight pieces that stand for it
/** how many straight pieces a Bezier of this degree needs (the bound from its second differences) */
function pieces(P, k) {
  const g = P.length - 1;
  let d = 0;
  for (let i = 0; i + 2 < P.length; i++) d = Math.max(d, Math.hypot(P[i][0] - 2 * P[i + 1][0] + P[i + 2][0], P[i][1] - 2 * P[i + 1][1] + P[i + 2][1]));
  return Math.max(2, Math.min(400, Math.ceil(Math.sqrt((g * (g - 1) * d * k) / (8 * CURVE_TOL)))));
}

/** path data -> tokens. An arc's two flags are one digit each and may be written with nothing between
 *  them and the next number ("a5 5 0 015 5"), as Illustrator and SVGO write them. */
function pathTokens(d) {
  const out = [];
  const re = /\s*,?\s*(?:([a-zA-Z])|([-+]?(?:\d*\.\d+|\d+\.?)(?:e[-+]?\d+)?))/gyi;
  const flag = /\s*,?\s*([01])/gy;
  let arc = false, k = 0;
  for (let at = 0; at < d.length;) {
    if (arc && (k % 7 === 3 || k % 7 === 4)) {
      flag.lastIndex = at;
      const f = flag.exec(d);
      if (f) { out.push(f[1]); k++; at = flag.lastIndex; continue; }
    }
    re.lastIndex = at;
    const m = re.exec(d);
    if (!m) break; // the rest is not path data: a reader draws the path up to the error
    if (m[1]) { arc = m[1] === 'A' || m[1] === 'a'; k = 0; out.push(m[1]); } else { k++; out.push(m[2]); }
    at = re.lastIndex;
  }
  return out;
}

/** SVG path data → [{pts, closed}] in user units, curves within CURVE_TOL; k: mm per user unit. */
export function pathToPolys(d, k = 1) {
  const toks = pathTokens(d);
  const polys = [];
  let i = 0, cmd = null, cur = [0, 0], start = [0, 0], poly = null, lastC = null, lastQ = null;
  const nextNum = () => Number(toks[i++]);
  const isNum = () => i < toks.length && !/^[a-zA-Z]$/.test(toks[i]);
  const begin = p => { if (poly && poly.pts.length > 1) polys.push(poly); poly = { pts: [p], closed: false }; };
  const to = p => { if (!poly) begin(cur); poly.pts.push(p); cur = p; };
  const mirror = c => (c ? [2 * cur[0] - c[0], 2 * cur[1] - c[1]] : cur);
  const NEED = { M: 2, L: 2, H: 1, V: 1, C: 6, S: 4, Q: 4, T: 2, A: 7 };
  while (i < toks.length) {
    if (/^[a-zA-Z]$/.test(toks[i])) cmd = toks[i++];
    if (cmd == null) { i++; continue; }
    const rel = cmd === cmd.toLowerCase();
    const C = cmd.toUpperCase();
    const pt = () => { const x = nextNum(), y = nextNum(); return rel ? [cur[0] + x, cur[1] + y] : [x, y]; };
    if (C === 'Z') { if (poly) { poly.closed = true; polys.push(poly); poly = null; } cur = start; lastC = lastQ = null; if (isNum()) i++; continue; }
    if (!isNum()) continue;
    if (!NEED[C]) { i++; continue; }
    if (toks.slice(i, i + NEED[C]).length < NEED[C] || toks.slice(i, i + NEED[C]).some(t => /^[a-zA-Z]$/.test(t))) break; // cut short
    let c3 = null, q3 = null;
    if (C === 'M') { const p = pt(); begin(p); cur = p; start = p; cmd = rel ? 'l' : 'L'; }
    else if (C === 'L') to(pt());
    else if (C === 'H') { const x = nextNum(); to([rel ? cur[0] + x : x, cur[1]]); }
    else if (C === 'V') { const y = nextNum(); to([cur[0], rel ? cur[1] + y : y]); }
    else if (C === 'C' || C === 'S') {
      const c1 = C === 'C' ? pt() : mirror(lastC);
      const c2 = pt(), p = pt(), p0 = cur, N = pieces([p0, c1, c2, p], k);
      for (let q = 1; q <= N; q++) { const t = q / N, u = 1 - t; to(q === N ? p : [0, 1].map(j => u * u * u * p0[j] + 3 * u * u * t * c1[j] + 3 * u * t * t * c2[j] + t * t * t * p[j])); }
      c3 = c2;
    } else if (C === 'Q' || C === 'T') {
      const c = C === 'Q' ? pt() : mirror(lastQ);
      const p = pt(), p0 = cur, N = pieces([p0, c, p], k);
      for (let q = 1; q <= N; q++) { const t = q / N, u = 1 - t; to(q === N ? p : [0, 1].map(j => u * u * p0[j] + 2 * u * t * c[j] + t * t * p[j])); }
      q3 = c;
    } else {
      const rx = nextNum(), ry = nextNum(), turn = nextNum(), large = nextNum(), sweep = nextNum(); const p = pt();
      for (const q of arcPoints(cur, p, rx, ry, turn, large, sweep, k)) to(q);
    }
    lastC = c3; lastQ = q3;
  }
  if (poly && poly.pts.length > 1) polys.push(poly);
  return polys;
}

/** an SVG arc as points, the start left out (SVG 1.1 appendix F.6: endpoint to centre, any ellipse, any turn) */
function arcPoints(p0, p1, rx, ry, turn, large, sweep, k) {
  rx = Math.abs(rx); ry = Math.abs(ry);
  if (!rx || !ry) return [p1];
  if (p0[0] === p1[0] && p0[1] === p1[1]) return [];
  const f = (turn * Math.PI) / 180, cs = Math.cos(f), sn = Math.sin(f);
  const hx = (p0[0] - p1[0]) / 2, hy = (p0[1] - p1[1]) / 2;
  const x = cs * hx + sn * hy, y = -sn * hx + cs * hy;
  const big = (x * x) / (rx * rx) + (y * y) / (ry * ry);
  if (big > 1) { rx *= Math.sqrt(big); ry *= Math.sqrt(big); }
  const den = rx * rx * y * y + ry * ry * x * x;
  const m = Math.sqrt(Math.max(0, (rx * rx * ry * ry - den) / den)) * (!!large === !!sweep ? -1 : 1);
  const ux = (m * rx * y) / ry, uy = (-m * ry * x) / rx;
  const cx = cs * ux - sn * uy + (p0[0] + p1[0]) / 2, cy = sn * ux + cs * uy + (p0[1] + p1[1]) / 2;
  const a0 = Math.atan2((y - uy) / ry, (x - ux) / rx);
  let a1 = Math.atan2((-y - uy) / ry, (-x - ux) / rx);
  if (sweep && a1 < a0) a1 += 2 * Math.PI;
  if (!sweep && a1 > a0) a1 -= 2 * Math.PI;
  const pts = arcPts(0, 0, 1, a0, a1, k * Math.max(rx, ry)).slice(1).map(([c, s]) => [cx + cs * rx * c - sn * ry * s, cy + sn * rx * c + cs * ry * s]);
  pts[pts.length - 1] = p1;
  return pts;
}

/** a DXF SPLINE (clamped or not, weighted or not) as points within CURVE_TOL; k: mm per unit */
export function splinePts(deg, knots, ctrl, weights, k = 1) {
  const n = ctrl.length;
  if (deg < 1 || n < deg + 1 || knots.length !== n + deg + 1) return null;
  const H = ctrl.map(([x, y], i) => { const w = weights.length === n ? weights[i] : 1; return [x * w, y * w, w]; });
  const at = (u, s) => {
    const d = []; for (let j = 0; j <= deg; j++) d.push(H[s - deg + j].slice());
    for (let r = 1; r <= deg; r++) for (let j = deg; j >= r; j--) {
      const lo = knots[s - deg + j], hi = knots[s + 1 + j - r], a = hi > lo ? (u - lo) / (hi - lo) : 0;
      for (let q = 0; q < 3; q++) d[j][q] = (1 - a) * d[j - 1][q] + a * d[j][q];
    }
    return [d[deg][0] / d[deg][2], d[deg][1] / d[deg][2]];
  };
  const out = [];
  for (let s = deg; s < n; s++) {
    const u0 = knots[s], u1 = knots[s + 1];
    if (!(u1 > u0)) continue;
    const f = u => at(u, s);
    if (!out.length) out.push(f(u0));
    // halve until the middle and both quarters lie on the chord
    const go = (a, pa, b, pb, dep) => {
      const off = p => { const dx = pb[0] - pa[0], dy = pb[1] - pa[1], L = Math.hypot(dx, dy); return L < 1e-12 ? Math.hypot(p[0] - pa[0], p[1] - pa[1]) : Math.abs(dx * (p[1] - pa[1]) - dy * (p[0] - pa[0])) / L; };
      const mid = (a + b) / 2, pm = f(mid);
      if (dep < 12 && (dep < 1 || Math.max(off(pm), off(f((a + mid) / 2)), off(f((mid + b) / 2))) * k > CURVE_TOL)) { go(a, pa, mid, pm, dep + 1); go(mid, pm, b, pb, dep + 1); } else out.push(pb);
    };
    go(u0, f(u0), u1, f(u1), 0);
  }
  return out;
}

// DXF $INSUNITS codes (AutoCAD DXF reference, HEADER section): mm per drawing unit. 0 is "unitless".
const DXF_UNITS = { 1: [25.4, 'inches'], 2: [304.8, 'feet'], 4: [1, 'mm'], 5: [10, 'cm'], 6: [1000, 'metres'],
  8: [25.4e-6, 'microinches'], 9: [0.0254, 'mils'], 10: [914.4, 'yards'], 13: [0.001, 'microns'], 14: [100, 'decimetres'] };
// group codes that carry a number (coordinates, sizes, angles, flags, counts)
const DXF_NUMERIC = c => (c >= 10 && c <= 59) || (c >= 60 && c <= 99) || (c >= 140 && c <= 147) || (c >= 210 && c <= 239);

/** ASCII DXF → {entities, skipped, note}. Units from $INSUNITS; a file with none (or 0, unitless) is
 *  read as mm and the note says so. Blocks placed with INSERT come in at their place, scale and turn.
 *  A damaged file (text where a number belongs, a section that never ends) is refused, not guessed. */
export function parseDXF(text, { units = null } = {}) {
  if (text.startsWith('AutoCAD Binary DXF')) throw new Error('this is a binary DXF: save it again as ASCII DXF (in AutoCAD: Save As, DXF, Options, ASCII)');
  const L = text.split(/\r?\n/);
  if (L.length && L[L.length - 1].trim() === '') L.pop();
  const pairs = [];
  for (let i = 0; i + 1 < L.length; i += 2) {
    const c = Number(L[i].trim());
    if (!Number.isInteger(c)) throw new Error(`this DXF is damaged: line ${i + 1} should be a group code and reads "${L[i].trim().slice(0, 20)}"`);
    pairs.push([c, L[i + 1].trim(), i + 2]);
  }
  if (!pairs.some(([c, v]) => c === 0 && v === 'SECTION')) throw new Error('not an ASCII DXF file');
  for (const [c, v, ln] of pairs) {
    if (DXF_NUMERIC(c) && (v === '' || !Number.isFinite(Number(v)))) throw new Error(`this DXF is damaged: line ${ln} should be a number and reads "${v.slice(0, 20)}"`);
  }
  const ends = pairs.filter(([c, v]) => c === 0 && v === 'ENDSEC').length, starts = pairs.filter(([c, v]) => c === 0 && v === 'SECTION').length;
  if (ends < starts) throw new Error('this DXF is cut short: a section never ends. Save it again from the drawing program');
  let scale = 1, note = 'no units in the file: read as mm', unitless = true;
  const iu = pairs.findIndex(([c, v]) => c === 9 && v === '$INSUNITS');
  if (iu >= 0 && pairs[iu + 1]) {
    const u = Number(pairs[iu + 1][1]);
    if (u !== 0) {
      if (!DXF_UNITS[u]) throw new Error(`this DXF is drawn in units OtterCNC does not know (code ${u}). Save it in mm or inches`);
      [scale] = DXF_UNITS[u];
      note = u === 4 ? '' : `read in ${DXF_UNITS[u][1]}`; unitless = false;
    }
  }
  if (unitless && units) { scale = units === 'in' ? 25.4 : 1; note = units === 'in' ? 'no units in the file: read in inches, as you said' : 'no units in the file: read in mm, as you said'; unitless = false; }
  const skipped = {};
  const s = v => round(v * scale);
  // BLOCKS: name -> raw entities (drawing units, block coordinates)
  const blocks = {};
  let b = pairs.findIndex(([c, v]) => c === 2 && v === 'BLOCKS');
  if (b >= 0) {
    let cur = null;
    for (let k = b + 1; k < pairs.length; k++) {
      const [c, v] = pairs[k];
      if (c === 0 && v === 'ENDSEC') break;
      if (c === 0 && v === 'BLOCK') {
        let j = k + 1; const props = [];
        for (; j < pairs.length && pairs[j][0] !== 0; j++) props.push(pairs[j]);
        const nm = (props.find(q => q[0] === 2) || [0, ''])[1];
        const base = [Number((props.find(q => q[0] === 10) || [0, 0])[1]), Number((props.find(q => q[0] === 20) || [0, 0])[1])];
        const end = pairs.findIndex((q, qi) => qi > k && q[0] === 0 && q[1] === 'ENDBLK');
        if (end < 0) throw new Error('this DXF is cut short: a block never ends');
        cur = { base, items: rawEntities(pairs, j, end, skipped, blocks, scale) };
        blocks[nm] = cur;
        k = end;
      }
    }
  }
  const out = [];
  let k = pairs.findIndex(([c, v]) => c === 2 && v === 'ENTITIES');
  if (k < 0) return { entities: out, skipped, note, unitless };
  const endE = pairs.findIndex((q, qi) => qi > k && q[0] === 0 && q[1] === 'ENDSEC');
  const top = rawEntities(pairs, k + 1, endE, skipped, blocks, scale);
  for (const e of top) {
    if (e.kind === 'circle') out.push({ id: id(), kind: 'circle', cx: s(e.cx), cy: s(e.cy), r: s(e.r) });
    else if (e.kind === 'arc') out.push({ id: id(), kind: 'poly', closed: false, pts: arcPts(e.cx, e.cy, e.r, e.a0, e.a1, scale).map(p => [s(p[0]), s(p[1])]) });
    else out.push({ id: id(), kind: 'poly', closed: e.closed, pts: e.pts.map(p => [s(p[0]), s(p[1])]) });
  }
  return { entities: out.filter(e => e.kind !== 'poly' || e.pts.length >= 2), skipped, note, unitless };
}

/** the entities between pairs[from] and pairs[to] in drawing units: {kind circle|arc|poly}; INSERTs
 *  of a block defined earlier in BLOCKS are expanded (place, scale, turn); k0: mm per unit */
function rawEntities(pairs, from, to, skipped, blocks = {}, k0 = 1) {
  const out = [];
  for (let k = from; k < to; k++) {
    const [c, v] = pairs[k];
    if (c !== 0) continue;
    const props = [];
    let j = k + 1;
    for (; j < to && pairs[j][0] !== 0; j++) props.push(pairs[j]);
    const get = (code, dflt = 0) => { const p = props.find(q => q[0] === code); return p ? Number(p[1]) : dflt; };
    // drawn on the back (an extrusion of -Z, as some CAD exports write a flipped sketch): X is mirrored
    const flip = get(230, 1) < -0.5 && v !== 'LINE' && v !== 'SPLINE' && v !== 'ELLIPSE' && v !== 'INSERT' ? out.length : -1;
    if (get(67) === 1) { skipped['shape on a paper layout'] = (skipped['shape on a paper layout'] || 0) + 1; if (v === 'POLYLINE') while (j < to && !(pairs[j][0] === 0 && pairs[j][1] === 'SEQEND')) j++; k = j - 1; continue; }
    if (v === 'LINE') out.push({ kind: 'poly', closed: false, pts: [[get(10), get(20)], [get(11), get(21)]] });
    else if (v === 'CIRCLE') {
      if (!(get(40) > 0)) throw new Error(`this DXF is damaged: a circle has radius ${get(40)} (line ${pairs[k][2]})`);
      out.push({ kind: 'circle', cx: get(10), cy: get(20), r: get(40) });
    } else if (v === 'ARC') {
      if (!(get(40) > 0)) throw new Error(`this DXF is damaged: an arc has radius ${get(40)} (line ${pairs[k][2]})`);
      let a0 = (get(50) * Math.PI) / 180, a1 = (get(51) * Math.PI) / 180;
      if (a1 < a0) a1 += 2 * Math.PI;
      out.push({ kind: 'arc', cx: get(10), cy: get(20), r: get(40), a0, a1 });
    } else if (v === 'SPLINE') {
      const col = c => props.filter(q => q[0] === c).map(q => Number(q[1]));
      const zip = (a, b) => col(a).map((x, q) => [x, col(b)[q] || 0]);
      const fit = zip(11, 21), closed = (get(70) & 1) === 1;
      const pts = splinePts(get(71, 3), col(40), zip(10, 20), col(41), k0);
      if (pts) { const [a, b] = [pts[0], pts[pts.length - 1]]; out.push({ kind: 'poly', closed: closed || Math.hypot(a[0] - b[0], a[1] - b[1]) * k0 < 1e-3, pts }); }
      else skipped[fit.length ? 'SPLINE given only by the points it passes through' : 'SPLINE'] = (skipped[fit.length ? 'SPLINE given only by the points it passes through' : 'SPLINE'] || 0) + 1;
    } else if (v === 'ELLIPSE') {
      const mx = get(11), my = get(21), ratio = get(40, 1) * (get(230, 1) < 0 ? -1 : 1);
      let a0 = get(41, 0), a1 = get(42, 2 * Math.PI);
      if (a1 <= a0) a1 += 2 * Math.PI;
      const full = Math.abs(a1 - a0 - 2 * Math.PI) < 1e-6;
      const pts = arcPts(0, 0, 1, a0, a1, k0 * Math.hypot(mx, my)).map(([c, s]) => [get(10) + mx * c - my * ratio * s, get(20) + my * c + mx * ratio * s]);
      out.push({ kind: 'poly', closed: full, pts: full ? pts.slice(0, -1) : pts });
    } else if (v === 'LWPOLYLINE') {
      // vertices in order: 10 starts one, 20 its y, 42 its bulge (the arc to the next vertex)
      const verts = [];
      for (const [pc, pv] of props) {
        if (pc === 10) verts.push([Number(pv), 0, 0]);
        else if (pc === 20 && verts.length) verts[verts.length - 1][1] = Number(pv);
        else if (pc === 42 && verts.length) verts[verts.length - 1][2] = Number(pv);
      }
      const closed = (get(70) & 1) === 1;
      out.push({ kind: 'poly', closed, pts: bulgePts(verts, closed, k0) });
    } else if (v === 'POLYLINE') {
      const closed = (get(70) & 1) === 1, verts = [];
      let q = j;
      while (q < to && !(pairs[q][0] === 0 && pairs[q][1] === 'SEQEND')) {
        if (pairs[q][0] === 0 && pairs[q][1] === 'VERTEX') {
          let x = 0, y = 0, bb = 0;
          for (let r = q + 1; r < to && pairs[r][0] !== 0; r++) { if (pairs[r][0] === 10) x = Number(pairs[r][1]); if (pairs[r][0] === 20) y = Number(pairs[r][1]); if (pairs[r][0] === 42) bb = Number(pairs[r][1]); }
          verts.push([x, y, bb]);
        }
        q++;
      }
      out.push({ kind: 'poly', closed, pts: bulgePts(verts, closed, k0) });
      j = q;
    } else if (v === 'INSERT') {
      const nm = (props.find(q => q[0] === 2) || [0, ''])[1];
      const blk = blocks[nm];
      if (!blk) { skipped['block with no drawing'] = (skipped['block with no drawing'] || 0) + 1; k = j - 1; continue; }
      const sx = get(41, 1), sy = get(42, 1), th = (get(50) * Math.PI) / 180, ix = get(10), iy = get(20);
      const cs = Math.cos(th), sn = Math.sin(th);
      const T = ([x, y]) => { const u = (x - blk.base[0]) * sx, w = (y - blk.base[1]) * sy; return [ix + u * cs - w * sn, iy + u * sn + w * cs]; };
      const uniform = Math.abs(Math.abs(sx) - Math.abs(sy)) < 1e-9;
      for (const e of blk.items) {
        if (e.kind === 'circle' && uniform) { const [x, y] = T([e.cx, e.cy]); out.push({ kind: 'circle', cx: x, cy: y, r: e.r * Math.abs(sx) }); }
        else if (e.kind === 'circle' || e.kind === 'arc') {
          const pts = e.kind === 'circle' ? arcPts(e.cx, e.cy, e.r, 0, 2 * Math.PI, k0 * Math.abs(sx)) : arcPts(e.cx, e.cy, e.r, e.a0, e.a1, k0 * Math.abs(sx));
          out.push({ kind: 'poly', closed: e.kind === 'circle', pts: (e.kind === 'circle' ? pts.slice(0, -1) : pts).map(T) });
        } else out.push({ kind: 'poly', closed: e.closed, pts: e.pts.map(T) });
      }
    } else if (!['SEQEND', 'VERTEX', 'ENDBLK', 'BLOCK'].includes(v)) skipped[v] = (skipped[v] || 0) + 1;
    if (flip >= 0) for (const e of out.slice(flip)) {
      if (e.kind === 'poly') e.pts = e.pts.map(([x, y]) => [-x, y]);
      else { e.cx = -e.cx; if (e.kind === 'arc') [e.a0, e.a1] = [Math.PI - e.a1, Math.PI - e.a0]; }
    }
    k = j - 1;
  }
  return out;
}
