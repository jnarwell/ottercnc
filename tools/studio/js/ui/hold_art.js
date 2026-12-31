// Small cross-sections for the job setup's choices: what is under the stock, what holds it, and how a
// cut through it ends. One drawing language: stock pale, sheet and spoilboard darker, steel grey,
// the cutter and its slot blue. Pictures only, not to scale.
const NS = 'http://www.w3.org/2000/svg';
const C = { stock: '#e3c495', edge: '#8a6a3f', board: '#b18e60', sheet: '#cfae7d', steel: '#8b95a3', dark: '#4a5361', cut: '#1769e0', air: 'none' };
const r = (x, y, w, h, f, extra = '') => `<rect x="${x}" y="${y}" width="${w}" height="${h}" fill="${f}" stroke="${f === C.stock ? C.edge : 'none'}" stroke-width="1" ${extra}/>`;
const p = (d, f = 'none', s = 'none', w = 1.5) => `<path d="${d}" fill="${f}" stroke="${s}" stroke-width="${w}" stroke-linejoin="round" stroke-linecap="round"/>`;
const stock = (x = 40, w = 80, y = 38, h = 18) => r(x, y, w, h, C.stock);
const board = r(8, 56, 144, 18, C.board);
const cutter = (x, tip) => `${r(x - 5, 6, 10, tip - 6, C.steel)}${p(`M${x - 5},${tip - 8} l10,-6 M${x - 5},${tip - 1} l10,-6`, 'none', C.dark, 1.2)}`;
const clamp = (x, dir) => `${r(dir > 0 ? x - 22 : x, 44, 22, 12, C.steel, 'rx="2"')}${p(`M${x - dir * 1},46 l${dir * 4},2 v5 l${-dir * 4},2 z`, C.dark)}${r(x - dir * 11 - 3, 33, 6, 11, C.dark)}${r(x - dir * 11 - 6, 30, 12, 5, C.dark, 'rx="2"')}`;
const screw = x => `${p(`M${x - 5},36 h10 l-3,4 h-4 z`, C.dark)}${r(x - 1.6, 38, 3.2, 28, C.dark)}`;
// through-cuts: two slots seen from the side, the part between them
const slot = (x, y1) => `${r(x, 24, 12, y1 - 24, '#fff')}${p(`M${x},24 V${y1} H${x + 12} V24`, 'none', C.cut, 1.8)}`;
const thick = `${r(14, 24, 132, 34, C.stock)}`, under2 = r(8, 58, 144, 16, C.board);

const ART = {
  spoilboard: board + stock(),
  sheet: r(8, 62, 144, 12, C.board) + r(24, 54, 112, 8, C.sheet) + stock(40, 80, 36),
  plate: r(8, 56, 144, 18, C.steel) + [24, 60, 96, 132].map(x => r(x, 56, 6, 10, C.dark)).join('') + stock(),
  parallels: r(8, 68, 144, 8, C.dark) + r(42, 50, 7, 18, C.steel) + r(111, 50, 7, 18, C.steel) + stock(40, 80, 32),
  open: r(16, 56, 22, 20, C.steel) + r(122, 56, 22, 20, C.steel) + stock(26, 108),
  clamps: board + stock() + clamp(40, 1) + clamp(120, -1),
  vise: r(8, 66, 144, 10, C.dark) + r(14, 40, 26, 26, C.steel) + r(120, 40, 26, 26, C.steel) + r(42, 54, 6, 12, C.dark) + r(112, 54, 6, 12, C.dark) + stock(40, 80, 36),
  screws: board + stock() + screw(50) + screw(110),
  tape: board + r(40, 53, 80, 3, C.cut) + stock(40, 80, 35),
  vacuum: r(8, 56, 144, 18, C.steel) + stock() + [56, 80, 104].map(x => p(`M${x},60 v11 m-3.5,-4 l3.5,4 l3.5,-4`, 'none', '#fff', 1.8)).join(''),
  skin: thick + under2 + slot(40, 55) + slot(108, 55),
  tabs: thick + under2 + slot(40, 58) + slot(108, 58) + r(40, 47, 12, 11, C.stock) + r(108, 47, 12, 11, C.stock),
  onion: thick + under2 + slot(40, 51) + slot(108, 51) + p('M46,51 v7 M114,51 v7', 'none', C.cut, 1.6) + p('M40,57.5 h12 M108,57.5 h12', 'none', C.cut, 1.4),
};
export const hasHoldArt = k => k in ART;
export function holdArt(k) {
  const el = document.createElementNS(NS, 'svg');
  el.setAttribute('viewBox', '0 0 160 80'); el.setAttribute('width', 160); el.setAttribute('height', 80);
  el.setAttribute('class', 'holdart'); el.setAttribute('aria-hidden', 'true');
  el.innerHTML = ART[k] || '';
  return el;
}

/** the real part on its blank, from above and to scale; draw({x, y}, [left, front, right, back], 'x'|'y'|null, words) */
export function blankArt(part) {
  const el = document.createElementNS(NS, 'svg');
  el.setAttribute('viewBox', '0 0 420 200'); el.setAttribute('width', 420); el.setAttribute('height', 200); el.setAttribute('class', 'holdart');
  const draw = (b, m, mark, words) => {
    const W = part.x + m[0] + m[2], D = part.y + m[1] + m[3], k = Math.min(270 / W, 146 / D);
    const w = W * k, h = D * k, x = (420 - w) / 2, y = 8 + (150 - h) / 2;
    const at = ([px, py]) => `${(x + (m[0] + px) * k).toFixed(1)},${(y + h - (m[1] + py) * k).toFixed(1)}`;
    const rings = part.rings.length ? part.rings : [[[0, 0], [part.x, 0], [part.x, part.y], [0, part.y], [0, 0]]];
    const tx = x + (m[0] + part.x / 2) * k, ty = y + h - (m[1] + part.y) * k;
    const big = part.x * k > 84 && part.y * k > 34 && rings.length < 2;
    el.innerHTML = `${r(x, y, w, h, C.stock)}<path d="${rings.map(q => `M${q.map(at).join('L')}`).join('')}" fill="#fff" fill-opacity=".55" fill-rule="evenodd" stroke="${C.cut}" stroke-width="1.6" stroke-linejoin="round"/>
      ${big ? `<text x="${tx}" y="${ty + part.y * k / 2 + 5}" text-anchor="middle" class="cutdimt" fill="${C.cut}">Your part</text>` : ''}
      ${mark === 'x' ? `${p(`M${x},${y + h + 12} h${w} M${x},${y + h + 6} v12 M${x + w},${y + h + 6} v12`, 'none', C.dark)}<text x="210" y="${y + h + 32}" text-anchor="middle" class="cutdimt" fill="currentColor">${words}</text>` : ''}
      ${mark === 'y' ? `${p(`M${x + w + 12},${y} v${h} M${x + w + 6},${y} h12 M${x + w + 6},${y + h} h12`, 'none', C.dark)}<text x="${x + w + 24}" y="${y + h / 2 + 5}" class="cutdimt" fill="currentColor">${words}</text>` : ''}`;
  };
  return { el, draw };
}
