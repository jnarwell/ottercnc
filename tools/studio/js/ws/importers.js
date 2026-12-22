// SVG and DXF import into sketch entities (work mm, Y up). Supported: SVG rect, circle, ellipse
// (as polygon), line, polyline, polygon, path (M L H V C S Q T A Z, curves flattened); DXF ASCII
// LINE, LWPOLYLINE, POLYLINE/VERTEX, CIRCLE, ARC. Anything else is counted and reported.

let n = 0;
const id = () => `k${Date.now().toString(36)}${(n++).toString(36)}`;
const SEG = 12;

/** SVG text → {entities, skipped, scale, note}. Units: mm if the root says so, else 1 user unit = 1 mm. */
export function parseSVG(text) {
  const docx = new DOMParser().parseFromString(text, 'image/svg+xml');
  const svg = docx.querySelector('svg');
  if (!svg || docx.querySelector('parsererror')) throw new Error('not an SVG file');
  const vb = (svg.getAttribute('viewBox') || '').split(/[\s,]+/).map(Number);
  const wAttr = svg.getAttribute('width') || '';
  let scale = 1, note = '1 SVG unit = 1 mm (no physical size in the file)';
  const m = /^([\d.]+)\s*(mm|cm|in|px|pt)?$/.exec(wAttr.trim());
  if (m && vb.length === 4 && vb[2] > 0) {
    const mm = { mm: 1, cm: 10, in: 25.4, px: 25.4 / 96, pt: 25.4 / 72, undefined: 25.4 / 96 }[m[2]];
    scale = (Number(m[1]) * mm) / vb[2];
    note = `width ${wAttr} over viewBox ${vb[2]}: ${scale.toFixed(4)} mm per unit`;
  }
  const H = vb.length === 4 ? vb[1] + vb[3] : Number(svg.getAttribute('height')) || 0;
  const tf = p => [round(p[0] * scale), round((H - p[1]) * scale)];
  const out = [], skipped = {};
  const num = (el, a) => Number(el.getAttribute(a) || 0);
  for (const el of svg.querySelectorAll('rect, circle, ellipse, line, polyline, polygon, path, text')) {
    const tag = el.tagName.toLowerCase();
    if (el.closest('defs, clipPath, mask, symbol')) continue;
    // the element's own transform and every enclosing group's, outermost first
    const chain = [];
    for (let a = el; a && a !== svg; a = a.parentElement) if (a.getAttribute && a.getAttribute('transform')) chain.unshift(a.getAttribute('transform'));
    let M = IDENT;
    try { for (const t of chain) M = mul(M, parseTransform(t)); } catch (e) { skipped[`${tag} with a transform OtterCNC cannot read`] = (skipped[`${tag} with a transform OtterCNC cannot read`] || 0) + 1; continue; }
    const T = p => tf(apply(M, p));
    const sim = similarity(M); // {s} when M keeps circles circles and rects axis-aligned rects
    if (tag === 'rect') {
      const x = num(el, 'x'), y = num(el, 'y'), w = num(el, 'width'), hh = num(el, 'height');
      if (sim && sim.axis) {
        const a = T([x, y]), b = T([x + w, y + hh]);
        out.push({ id: id(), kind: 'rect', x: Math.min(a[0], b[0]), y: Math.min(a[1], b[1]), w: round(Math.abs(b[0] - a[0])), h: round(Math.abs(b[1] - a[1])) });
      } else out.push({ id: id(), kind: 'poly', closed: true, pts: [[x, y], [x + w, y], [x + w, y + hh], [x, y + hh]].map(T) });
    } else if (tag === 'circle' || tag === 'ellipse') {
      const cx = num(el, 'cx'), cy = num(el, 'cy');
      const rx = tag === 'circle' ? num(el, 'r') : num(el, 'rx'), ry = tag === 'circle' ? rx : num(el, 'ry');
      if (tag === 'circle' && sim) {
        const [x, y] = T([cx, cy]);
        out.push({ id: id(), kind: 'circle', cx: x, cy: y, r: round(rx * sim.s * scale) });
      } else out.push({ id: id(), kind: 'poly', closed: true, pts: Array.from({ length: 48 }, (_, i) => T([cx + rx * Math.cos((i / 48) * 2 * Math.PI), cy + ry * Math.sin((i / 48) * 2 * Math.PI)])) });
    } else if (tag === 'line') {
      out.push({ id: id(), kind: 'poly', closed: false, pts: [T([num(el, 'x1'), num(el, 'y1')]), T([num(el, 'x2'), num(el, 'y2')])] });
    } else if (tag === 'polyline' || tag === 'polygon') {
      const v = (el.getAttribute('points') || '').trim().split(/[\s,]+/).map(Number);
      const pts = [];
      for (let i = 0; i + 1 < v.length; i += 2) pts.push(T([v[i], v[i + 1]]));
      if (pts.length >= 2) out.push({ id: id(), kind: 'poly', closed: tag === 'polygon', pts });
    } else if (tag === 'path') {
      for (const sub of pathToPolys(el.getAttribute('d') || '')) if (sub.pts.length >= 2) out.push({ id: id(), kind: 'poly', closed: sub.closed, pts: sub.pts.map(T) });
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

/** SVG path data → [{pts, closed}] in user units (curves flattened to SEG segments). */
export function pathToPolys(d) {
  const toks = d.match(/[a-zA-Z]|-?(?:\d*\.\d+|\d+\.?)(?:e[-+]?\d+)?/g) || [];
  const polys = [];
  let i = 0, cmd = null, cur = [0, 0], start = [0, 0], poly = null, lastCtrl = null;
  const nextNum = () => Number(toks[i++]);
  const isNum = () => i < toks.length && !/^[a-zA-Z]$/.test(toks[i]);
  const begin = p => { if (poly && poly.pts.length > 1) polys.push(poly); poly = { pts: [p], closed: false }; };
  const to = p => { if (!poly) begin(cur); poly.pts.push(p); cur = p; };
  while (i < toks.length) {
    if (/^[a-zA-Z]$/.test(toks[i])) cmd = toks[i++];
    const rel = cmd === cmd.toLowerCase();
    const C = cmd.toUpperCase();
    const pt = () => { const x = nextNum(), y = nextNum(); return rel ? [cur[0] + x, cur[1] + y] : [x, y]; };
    if (C === 'Z') { if (poly) { poly.closed = true; polys.push(poly); poly = null; } cur = start; lastCtrl = null; continue; }
    if (!isNum()) { i++; continue; }
    if (C === 'M') { const p = pt(); begin(p); cur = p; start = p; cmd = rel ? 'l' : 'L'; lastCtrl = null; }
    else if (C === 'L') { to(pt()); lastCtrl = null; }
    else if (C === 'H') { const x = nextNum(); to([rel ? cur[0] + x : x, cur[1]]); lastCtrl = null; }
    else if (C === 'V') { const y = nextNum(); to([cur[0], rel ? cur[1] + y : y]); lastCtrl = null; }
    else if (C === 'C' || C === 'S') {
      const c1 = C === 'C' ? pt() : lastCtrl ? [2 * cur[0] - lastCtrl[0], 2 * cur[1] - lastCtrl[1]] : cur;
      const c2 = pt(), p = pt(), p0 = cur;
      for (let k = 1; k <= SEG; k++) { const t = k / SEG, u = 1 - t; to([0, 1].map(j => u * u * u * p0[j] + 3 * u * u * t * c1[j] + 3 * u * t * t * c2[j] + t * t * t * p[j])); }
      lastCtrl = c2;
    } else if (C === 'Q' || C === 'T') {
      const c = C === 'Q' ? pt() : lastCtrl ? [2 * cur[0] - lastCtrl[0], 2 * cur[1] - lastCtrl[1]] : cur;
      const p = pt(), p0 = cur;
      for (let k = 1; k <= SEG; k++) { const t = k / SEG, u = 1 - t; to([0, 1].map(j => u * u * p0[j] + 2 * u * t * c[j] + t * t * p[j])); }
      lastCtrl = c;
    } else if (C === 'A') {
      const rx = nextNum(), ry = nextNum(); nextNum(); const large = nextNum(), sweep = nextNum(); const p = pt();
      for (const q of arcPoints(cur, p, rx, ry, large, sweep)) to(q);
      lastCtrl = null;
    } else i++;
  }
  if (poly && poly.pts.length > 1) polys.push(poly);
  return polys;
}

function arcPoints(p0, p1, rx, ry, large, sweep) {
  // endpoint parameterisation, circular approximation (rx = ry assumed when unequal: mean)
  const r = Math.max((rx + ry) / 2, Math.hypot(p1[0] - p0[0], p1[1] - p0[1]) / 2);
  const mx = (p0[0] + p1[0]) / 2, my = (p0[1] + p1[1]) / 2, dx = p1[0] - p0[0], dy = p1[1] - p0[1], d = Math.hypot(dx, dy) || 1;
  const hgt = Math.sqrt(Math.max(0, r * r - (d / 2) ** 2)) * (large === sweep ? -1 : 1);
  const cx = mx - (dy / d) * hgt, cy = my + (dx / d) * hgt;
  let a0 = Math.atan2(p0[1] - cy, p0[0] - cx), a1 = Math.atan2(p1[1] - cy, p1[0] - cx);
  if (sweep && a1 < a0) a1 += 2 * Math.PI;
  if (!sweep && a1 > a0) a1 -= 2 * Math.PI;
  return Array.from({ length: SEG }, (_, k) => { const a = a0 + ((a1 - a0) * (k + 1)) / SEG; return [cx + r * Math.cos(a), cy + r * Math.sin(a)]; });
}

/** ASCII DXF → {entities, skipped, note}. Units from $INSUNITS (4 = mm, 1 = in), default mm. */
export function parseDXF(text) {
  const L = text.split(/\r?\n/);
  const pairs = [];
  for (let i = 0; i + 1 < L.length; i += 2) pairs.push([Number(L[i].trim()), L[i + 1].trim()]);
  if (!pairs.some(([c, v]) => c === 0 && v === 'SECTION')) throw new Error('not an ASCII DXF file');
  let scale = 1, note = 'DXF units: mm (no $INSUNITS)';
  const iu = pairs.findIndex(([c, v]) => c === 9 && v === '$INSUNITS');
  if (iu >= 0 && pairs[iu + 1]) { const u = Number(pairs[iu + 1][1]); scale = { 1: 25.4, 4: 1, 5: 10, 6: 1000 }[u] || 1; note = `DXF units code ${u}: ${scale} mm per unit`; }
  const out = [], skipped = {};
  let k = pairs.findIndex(([c, v]) => c === 2 && v === 'ENTITIES');
  if (k < 0) return { entities: out, skipped, note };
  const s = v => round(v * scale);
  while (++k < pairs.length) {
    const [c, v] = pairs[k];
    if (c === 0 && v === 'ENDSEC') break;
    if (c !== 0) continue;
    const props = [];
    let j = k + 1;
    for (; j < pairs.length && pairs[j][0] !== 0; j++) props.push(pairs[j]);
    const get = code => { const p = props.find(q => q[0] === code); return p ? Number(p[1]) : 0; };
    if (v === 'LINE') out.push({ id: id(), kind: 'poly', closed: false, pts: [[s(get(10)), s(get(20))], [s(get(11)), s(get(21))]] });
    else if (v === 'CIRCLE') out.push({ id: id(), kind: 'circle', cx: s(get(10)), cy: s(get(20)), r: s(get(40)) });
    else if (v === 'ARC') {
      const cx = get(10), cy = get(20), r = get(40);
      let a0 = (get(50) * Math.PI) / 180, a1 = (get(51) * Math.PI) / 180;
      if (a1 < a0) a1 += 2 * Math.PI;
      out.push({ id: id(), kind: 'poly', closed: false, pts: arcPts(cx, cy, r, a0, a1, scale).map(p => [s(p[0]), s(p[1])]) });
    } else if (v === 'LWPOLYLINE') {
      // vertices in order: 10 starts one, 20 its y, 42 its bulge (the arc to the next vertex)
      const verts = [];
      for (const [pc, pv] of props) {
        if (pc === 10) verts.push([Number(pv), 0, 0]);
        else if (pc === 20 && verts.length) verts[verts.length - 1][1] = Number(pv);
        else if (pc === 42 && verts.length) verts[verts.length - 1][2] = Number(pv);
      }
      const closed = (get(70) & 1) === 1;
      out.push({ id: id(), kind: 'poly', closed, pts: bulgePts(verts, closed, scale).map(p => [s(p[0]), s(p[1])]) });
    } else if (v === 'POLYLINE') {
      const closed = (get(70) & 1) === 1, verts = [];
      let q = j;
      while (q < pairs.length && !(pairs[q][0] === 0 && pairs[q][1] === 'SEQEND')) {
        if (pairs[q][0] === 0 && pairs[q][1] === 'VERTEX') {
          let x = 0, y = 0, b = 0;
          for (let r = q + 1; r < pairs.length && pairs[r][0] !== 0; r++) { if (pairs[r][0] === 10) x = Number(pairs[r][1]); if (pairs[r][0] === 20) y = Number(pairs[r][1]); if (pairs[r][0] === 42) b = Number(pairs[r][1]); }
          verts.push([x, y, b]);
        }
        q++;
      }
      out.push({ id: id(), kind: 'poly', closed, pts: bulgePts(verts, closed, scale).map(p => [s(p[0]), s(p[1])]) });
      j = q;
    } else if (!['SEQEND', 'VERTEX'].includes(v)) skipped[v] = (skipped[v] || 0) + 1;
    k = j - 1;
  }
  return { entities: out.filter(e => e.kind !== 'poly' || e.pts.length >= 2), skipped, note };
}
