// 2D overlay drawn over the 3D view each frame (as in the design reference): the path being
// previewed or run (done solid, ahead dashed, the current block highlighted), the job's path
// with its progress, the homed box and any Y keep-out band, the picking footprint with a crosshair,
// and an XYZ gizmo. `proj(p) -> [x, y, depth]` maps machine mm to CSS px.

const TAU = Math.PI * 2;

function line(g, a, b, color, width, dash = []) {
  g.lineWidth = width;
  g.strokeStyle = color;
  g.setLineDash(dash);
  g.beginPath();
  g.moveTo(a[0], a[1]);
  g.lineTo(b[0], b[1]);
  g.stroke();
}

function dot(g, p, r, fill, stroke, w = 1.8) {
  g.setLineDash([]);
  g.beginPath();
  g.arc(p[0], p[1], r, 0, TAU);
  g.fillStyle = fill;
  g.fill();
  if (stroke) { g.lineWidth = w; g.strokeStyle = stroke; g.stroke(); }
}

export function rect(lo, hi, z) {
  return [[lo[0], lo[1], z], [hi[0], lo[1], z], [hi[0], hi[1], z], [lo[0], hi[1], z]];
}

/** The homed box (or the full travel) and the machine's Y keep-out band (if any) at the bed. */
export function drawTravel(g, proj, { travel, box, deck }) {
  const [tx, ty] = [travel.X, travel.Y];
  const full = rect([-tx, -ty], [0, 0], deck).map(proj);
  if (full.some(p => p[2] > 1)) return;
  if (box) {
    const keep = rect([-tx, -ty], [0, box.lo[1]], deck).map(proj);
    g.beginPath();
    keep.forEach(([x, y], i) => (i ? g.lineTo(x, y) : g.moveTo(x, y)));
    g.closePath();
    g.fillStyle = 'rgba(207,53,60,.10)';
    g.fill();
    for (let i = 0; i < 4; i++) line(g, keep[i], keep[(i + 1) % 4], 'rgba(207,53,60,.55)', 1.2, [4, 4]);
    for (const z of [box.lo[2], box.hi[2]]) {
      const pts = rect(box.lo, box.hi, z).map(proj);
      for (let i = 0; i < 4; i++) line(g, pts[i], pts[(i + 1) % 4], '#6743d6aa', 1.3, [6, 4]);
    }
    rect(box.lo, box.hi, box.hi[2]).forEach(p => line(g, proj(p), proj([p[0], p[1], box.lo[2]]), '#6743d688', 1.1, [5, 4]));
  } else {
    for (let i = 0; i < 4; i++) line(g, full[i], full[(i + 1) % 4], '#8a90a2aa', 1.2, [6, 4]);
  }
}

/** Picking: the footprint the operator may pick in, with a crosshair at the hover point. */
export function drawPicking(g, proj, { lo, hi, z, hover, bad }) {
  const pts = rect(lo, hi, z).map(proj);
  const tint = bad ? '#b73336' : '#6443da';
  g.save();
  g.beginPath();
  pts.forEach(([x, y], i) => (i ? g.lineTo(x, y) : g.moveTo(x, y)));
  g.closePath();
  g.fillStyle = 'rgba(101,70,223,.105)';
  g.fill();
  g.setLineDash([]);
  g.strokeStyle = 'rgba(255,255,255,.93)';
  g.lineWidth = 4;
  g.stroke();
  g.strokeStyle = tint;
  g.lineWidth = 2;
  g.stroke();
  for (const p of pts) dot(g, p, 3.3, '#fff', tint);
  if (hover) {
    const p = proj([hover[0], hover[1], z]);
    dot(g, p, 4, '#fff', tint);
    line(g, [p[0] - 9, p[1]], [p[0] + 9, p[1]], tint, 1.3);
    line(g, [p[0], p[1] - 9], [p[0], p[1] + 9], tint, 1.3);
  }
  g.restore();
}

/**
 * A path: pts [[x,y,z,...]], upTo = index of the segment in progress (1-based) and `at` the
 * current point on it. focus: set of segment indices to highlight (the selected block).
 * Returns the projected segments for click hit-testing.
 */
export function drawPath(g, proj, { pts, upTo = 0, at = null, focus = null, color = '#4f3da5', done = '#6240dd', start = true }) {
  const P = pts.map(proj);
  const segs = [];
  for (let i = 1; i < P.length; i++) {
    const a = P[i - 1], b = P[i];
    segs.push([a, b]);
    if (a[2] > 1 || b[2] > 1) continue;
    if (focus && focus.has(i)) {
      line(g, a, b, '#ffffffd9', 6);
      line(g, a, b, '#6743f6', 3.5);
      const dx = b[0] - a[0], dy = b[1] - a[1], L = Math.hypot(dx, dy);
      if (L > 21) {
        const m = [a[0] + dx * 0.55, a[1] + dy * 0.55], ux = dx / L, uy = dy / L;
        for (const s of [-1, 1]) line(g, m, [m[0] - ux * 6 + s * uy * 4, m[1] - uy * 6 - s * ux * 4], '#6743f6', 2.4);
      }
      continue;
    }
    const past = i < upTo;
    line(g, a, b, '#ffffffa8', 3.5);
    line(g, a, b, past ? done : color, 2.1, past ? [] : [5, 5]);
    if (i === upTo && at) line(g, a, proj(at), '#6b44f7', 3.2);
  }
  if (start && P[0] && P[0][2] < 1) dot(g, P[0], 4.1, '#fff', '#6443d8');
  if (at) {
    const c = proj(at);
    if (c[2] < 1) dot(g, c, 5, '#6847f3', '#fff', 2);
  }
  return segs;
}

/** A long job path, cheaper: one stroke for done, one for ahead (cut moves solid, air thin). */
export function drawJobPath(g, proj, { pts, upTo = 0, at = null, zCut = null }) {
  if (!pts || pts.length < 2) return;
  const P = pts.map(proj);
  const stroke = (from, to, color, width, dash, cutOnly) => {
    g.lineWidth = width;
    g.strokeStyle = color;
    g.setLineDash(dash);
    g.beginPath();
    for (let i = Math.max(1, from); i < Math.min(P.length, to); i++) {
      const cut = zCut != null && Math.min(pts[i - 1][2], pts[i][2]) <= zCut;
      if (cutOnly != null && cut !== cutOnly) continue;
      if (P[i - 1][2] > 1 || P[i][2] > 1) continue;
      g.moveTo(P[i - 1][0], P[i - 1][1]);
      g.lineTo(P[i][0], P[i][1]);
    }
    g.stroke();
  };
  stroke(upTo, P.length, '#ffffff99', 2.6, [], null);
  stroke(upTo, P.length, '#7451eb', 1.4, [], true);
  stroke(upTo, P.length, '#8b84b5', 1, [4, 4], false);
  stroke(1, upTo + 1, '#ffffffcc', 3.4, [], null);
  stroke(1, upTo + 1, '#2f9e6a', 2.2, [], null);
  if (at) {
    const c = proj(at);
    if (c[2] < 1) dot(g, c, 5, '#2f9e6a', '#fff', 2);
  }
}

/** XYZ gizmo in the lower-left, from the camera's current orientation. */
export function drawGizmo(g, proj, { target, scale, h }) {
  const o = [56, h - 56];
  const c = proj(target);
  const axis = (k, label, color) => {
    const p = target.slice();
    p[k] += scale;
    const q = proj(p);
    const v = [o[0] + q[0] - c[0], o[1] + q[1] - c[1]];
    const L = Math.hypot(v[0] - o[0], v[1] - o[1]);
    if (L < 6) return;
    line(g, o, v, color, 2.1);
    g.fillStyle = color;
    g.textAlign = 'center';
    g.font = '600 11px -apple-system,BlinkMacSystemFont,Arial';
    g.fillText(label, v[0] + ((v[0] - o[0]) / L) * 9, v[1] + ((v[1] - o[1]) / L) * 9 + 3);
  };
  axis(0, 'X', '#cd5a4c');
  axis(1, 'Y', '#21805e');
  axis(2, 'Z', '#4570c6');
}

/** Distance in px from point to a segment, for click hit-testing. */
export function nearestSegment(segs, x, y, within = 11) {
  let best = within, idx = -1;
  segs.forEach(([a, b], i) => {
    const dx = b[0] - a[0], dy = b[1] - a[1];
    const k = Math.max(0, Math.min(1, ((x - a[0]) * dx + (y - a[1]) * dy) / (dx * dx + dy * dy || 1)));
    const d = Math.hypot(x - a[0] - dx * k, y - a[1] - dy * k);
    if (d < best) { best = d; idx = i; }
  });
  return idx;
}

/** Usable area (dashed teal rectangle between the saved corners), the job outline (+ tool
 *  radius) and a label on each estimated clamp: "Clamp 2 · est. 54%", red when a plan or the
 *  job outline passes over it, "camera fit stale" when the calibration is. */
export function drawFixtures(g, proj, { area, outline, clamps, plateZ, warned, stale }) {
  g.save();
  g.font = '600 11px ui-sans-serif, system-ui, sans-serif';
  if (area) {
    const P = rect(area.lo, area.hi, area.z).map(proj);
    if (P.every(p => p[2] < 1)) {
      g.setLineDash([7, 5]);
      g.lineWidth = 1.6;
      g.strokeStyle = '#108a8a';
      g.fillStyle = '#108a8a14';
      g.beginPath();
      P.forEach(([x, y], i) => (i ? g.lineTo(x, y) : g.moveTo(x, y)));
      g.closePath();
      g.fill();
      g.stroke();
      const top = P.reduce((a, b) => (b[1] < a[1] ? b : a));
      tag(g, top[0], top[1] - 8, 'Usable area', '#0d6f6f', '#e8f6f6');
    }
  }
  if (outline && outline.pts && plateZ != null) {
    const P = outline.pts.map(([x, y]) => proj([x, y, plateZ]));
    if (P.every(p => p[2] < 1)) {
      g.setLineDash([3, 3]);
      g.lineWidth = 1.3;
      g.strokeStyle = '#7451eb';
      g.beginPath();
      P.forEach(([x, y], i) => (i ? g.lineTo(x, y) : g.moveTo(x, y)));
      g.stroke();
    }
  }
  const taken = [];
  (clamps || []).forEach((c, i) => {
    if (!c.poly || plateZ == null) return;
    const cx = c.poly.reduce((s, p) => s + p[0], 0) / c.poly.length, cy = c.poly.reduce((s, p) => s + p[1], 0) / c.poly.length;
    const p = proj([cx, cy, plateZ + (c.height_mm || 20)]);
    if (p[2] > 1) return;
    const bad = warned && warned.has(i);
    const text = `Clamp ${i + 1} · est. ${Math.round((c.conf || 0) * 100)}%${stale ? ' · stale fit' : ''}`;
    let y = p[1] - 10;
    const w = g.measureText(text).width + 12;
    while (taken.some(t => Math.abs(t[0] - p[0]) < (t[2] + w) / 2 && Math.abs(t[1] - y) < 20)) y -= 21; // no overlaps
    taken.push([p[0], y, w]);
    tag(g, p[0], y, text, bad ? '#b4232c' : '#1f6e3c', bad ? '#fdeceb' : '#eaf6ee');
  });
  g.restore();
}

function tag(g, x, y, text, ink, bg) {
  const w = g.measureText(text).width + 12, h = 18;
  g.setLineDash([]);
  g.fillStyle = bg;
  g.strokeStyle = ink;
  g.lineWidth = 1;
  g.beginPath();
  g.roundRect(x - w / 2, y - h, w, h, 5);
  g.fill();
  g.stroke();
  g.fillStyle = ink;
  g.textAlign = 'center';
  g.textBaseline = 'middle';
  g.fillText(text, x, y - h / 2 + 0.5);
}
