// A cutter drawn from its own numbers (diameter, flute length, stick-out, point angle), to one scale,
// so two cutters side by side compare as they do in the hand. Used by Tools and gauges, the add
// sheet and the job setup's tool page. The shank is drawn at the cutter's diameter (1/8" for a
// smaller one, at most 1/4" for a V): the library does not record it, so it is never dimensioned.
const NS = 'http://www.w3.org/2000/svg';
let uid = 0;

/** the outline of the cutting end in mm: x from the axis, y down from the collet (pure) */
export function cutterShape(t) {
  const d = Math.max(0.2, +t.dia_mm || 0), r = d / 2;
  const cone0 = t.kind === 'vee' || t.kind === 'chamfer';
  const shankR = (cone0 ? Math.max(Math.min(d, 6.35), 3.175) : Math.max(d, 3.175)) / 2;
  const ang = +t.angle_deg > 0 ? (+t.angle_deg * Math.PI) / 180 : null;
  const pointed = ['vee', 'chamfer', 'spot', 'drill'].includes(t.kind) && ang;
  const cone = pointed ? r / Math.tan(ang / 2) : 0;
  const flute = Math.max(t.kind === 'vee' || t.kind === 'chamfer' ? cone : 0, +t.flute_len_mm || (pointed ? cone : 3 * d));
  const out = Math.max(+t.stickout_mm || 0, flute + 1);
  return { r, shankR, cone, flute, out, ball: t.kind === 'ball' };
}

/** an <svg> of the cutter in a w x h box. pxmm: a fixed scale (cards share one); it shrinks only when
 *  the cutter would not fit. collet: draw the nut above it. dims: write the stick-out beside it. */
export function cutterArt(t, { w = 96, h = 96, pxmm = 4, collet = false, dims = '' } = {}) {
  const s = cutterShape(t);
  if (!collet) s.out = Math.max(s.out, s.flute + 7);   // out of the machine: some shank, so it reads as a cutter
  const id = `cut${++uid}`;
  const top = collet ? 34 : 4, room = h - top - 6;
  const k = Math.min(pxmm, room / s.out, (w * (dims ? 0.4 : 0.8)) / (2 * Math.max(s.r, s.shankR)));
  const cx = w / 2, y = v => top + v * k;
  const R = Math.max(1, s.r * k), SR = Math.max(1.4, s.shankR * k);
  const dx = cx + Math.max(34, R + 10);   // the dimension stands clear of a wide V
  const yF = y(s.out - s.flute), yT = y(s.out), yC = y(s.out - s.cone);
  const tip = s.ball ? `L${cx + R},${yT - R} A${R},${R} 0 0 1 ${cx - R},${yT - R}`
    : s.cone ? `L${cx + R},${yC} L${cx},${yT} L${cx - R},${yC}` : `L${cx + R},${yT} L${cx - R},${yT}`;
  const body = `M${cx - R},${yF} L${cx + R},${yF} ${tip} Z`;
  // the flutes' edges: slanted bands, straight for a V-bit or engraver
  const bands = [];
  const n = Math.max(1, +t.flutes || 2), pitch = Math.max(5, (Math.PI * 2 * R) / n / Math.tan((30 * Math.PI) / 180));
  if (t.kind === 'vee' || t.kind === 'chamfer') bands.push(`M${cx},${yF} L${cx},${yT}`);
  else for (let v = yF - pitch; v < yT + 2 * R; v += pitch) bands.push(`M${cx - R - 1},${v + 1.7 * R} L${cx + R + 1},${v - 1.7 * R}`);
  const el = document.createElementNS(NS, 'svg');
  el.setAttribute('viewBox', `0 0 ${w} ${h}`); el.setAttribute('width', w); el.setAttribute('height', h);
  el.setAttribute('class', 'cutart'); el.setAttribute('aria-hidden', 'true');
  el.innerHTML = `<defs><linearGradient id="${id}g"><stop offset="0" stop-color="#6d7684"/><stop offset=".3" stop-color="#e9edf2"/><stop offset=".6" stop-color="#aeb6c2"/><stop offset="1" stop-color="#5b6472"/></linearGradient>
    <clipPath id="${id}c"><path d="${body}"/></clipPath></defs>
    ${collet ? `<path d="M${cx - 26},4 h52 v16 l-9,12 h-34 l-9,-12 z" fill="#3a414d"/><path d="M${cx - 26},12 h52" stroke="#596271" stroke-width="1.5"/>` : ''}
    <rect x="${cx - SR}" y="${top}" width="${2 * SR}" height="${Math.max(0, yF - top)}" fill="url(#${id}g)"/>
    <path d="${body}" fill="url(#${id}g)" stroke="#4b5462" stroke-width=".75" stroke-linejoin="round"/>
    <g clip-path="url(#${id}c)"><path d="${bands.join(' ')}" stroke="#3f4754" stroke-width="${Math.max(1, Math.min(3.2, R * 0.38))}" opacity=".62" fill="none"/></g>
    ${dims ? `<g class="cutdim" stroke="currentColor" fill="none"><path d="M${dx + 0},${top} h22 M${dx + 0},${yT} h22 M${dx + 14},${top + 1} V${yT - 1} M${dx + 11},${top + 6} l3,-5 l3,5 M${dx + 11},${yT - 6} l3,5 l3,-5"/></g>` : ''}`;
  if (dims) {
    const tx = document.createElementNS(NS, 'text');
    tx.setAttribute('x', dx + 24); tx.setAttribute('y', (top + yT) / 2 + 4); tx.setAttribute('class', 'cutdimt'); tx.textContent = dims;
    el.append(tx);
  }
  return el;
}
