// Units for typed intent: tolerances (mm, µm, in, thou), surface finish Ra (µm, µin), deadlines.
// Values are stored in mm and µm; the unit is only how the person types and reads them.
export const TOL_UNITS = [['mm', 1, 3], ['µm', 0.001, 0], ['in', 25.4, 4], ['thou', 0.0254, 1]];
export const RA_UNITS = [['µm', 1, 2], ['µin', 0.0254, 0]];
const ALL = Object.fromEntries([...TOL_UNITS, ...RA_UNITS.slice(1)].map(([u, k]) => [u, k]));
export const toBase = (v, unit) => +(v * (ALL[unit] ?? 1)).toFixed(9);
export const fromBase = (v, unit) => +(v / (ALL[unit] ?? 1)).toFixed(9);
export const unitDigits = unit => ([...TOL_UNITS, ...RA_UNITS].find(u => u[0] === unit) || [0, 0, 3])[2];

/** the unit the person types tolerances in (Part > What matters); every tolerance, prediction and
 *  measured error in the job is shown in it, so a tolerance and its prediction read side by side */
export function tolUnit() {
  // not chosen yet: the person's length units (an inch shop reads tolerances in inches)
  try {
    const ls = globalThis.localStorage, u = ls && ls.getItem('studio.tolUnit');
    return TOL_UNITS.some(x => x[0] === u) ? u : ls && ls.getItem('studio.units') === 'in' ? 'in' : 'mm';
  } catch { return 'mm'; }
}
/** the person's length unit (Settings > Units, mirrored to the page's storage by app.js), for words
 *  written away from the app object (plan sentences) */
export function lenUnit() {
  try { return globalThis.localStorage && globalThis.localStorage.getItem('studio.units') === 'in' ? 'in' : 'mm'; } catch { return 'mm'; }
}
/** an inch value with the precision it has: four places at most, trailing zeros dropped down to
 *  three (inchText(0.004) = "0.004", inchText(0.0005) = "0.0005", inchText(1) = "1.000"); fewer
 *  places asked for are kept as asked */
export function inchText(v, digits = 4) {
  const t = (+v).toFixed(digits);
  if (digits <= 3) return t;
  const [i, f] = t.split('.');
  const kept = f.replace(/0+$/, '');
  return `${i}.${kept.padEnd(3, '0')}`.replace(/^-(0\.0+)$/, '$1');
}
/** a length in mm, in a tolerance unit: fmtTol(0.015, 'µm') = "15 µm", fmtTol(0.1016, 'in') = "0.004 in" */
export const fmtTol = (mm, unit = tolUnit(), { sign = false } = {}) => {
  const v = fromBase(mm, unit), t = unit === 'in' ? inchText(v, unitDigits(unit)) : v.toFixed(unitDigits(unit));
  return `${sign && v > 0 ? '+' : ''}${t} ${unit}`;
};

/** a deadline (YYYY-MM-DD) in words against today */
export function deadlineWords(d, today = new Date()) {
  if (!d) return 'no deadline';
  const t0 = new Date(today.getFullYear(), today.getMonth(), today.getDate());
  const [y, m, dd] = String(d).split('-').map(Number);
  const n = Math.round((new Date(y, m - 1, dd) - t0) / 86400000);
  if (n === 0) return 'today';
  if (n === 1) return 'tomorrow';
  return n > 0 ? `in ${n} days` : `${-n} day${n === -1 ? '' : 's'} late`;
}

// Lengths on a job (blank, plate, positions, sizes, depths): stored in mm, shown in the person's
// units (Settings > Units). mmDigits is the precision in mm; inches get two more, at most four, and
// a fourth place shows only when the value has one (inchText).
export const LEN_SCALE = { mm: 1, in: 25.4 };
export const lenDigits = (unit, mmDigits = 2) => (unit === 'in' ? Math.min(4, mmDigits + 2) : mmDigits);
/** a length in mm as a number string in `unit`: fmtLen(25.4, 'in', 1) = "1.000" */
export const fmtLen = (mm, unit = 'mm', mmDigits = 2) => (mm == null || !Number.isFinite(+mm) ? '-'
  : unit === 'in' ? inchText(+mm / 25.4, lenDigits(unit, mmDigits)) : (+mm / (LEN_SCALE[unit] || 1)).toFixed(lenDigits(unit, mmDigits)));
/** the same with its unit: "1.000 in" */
export const lenText = (mm, unit = 'mm', mmDigits = 2) => `${fmtLen(mm, unit, mmDigits)} ${unit}`;
/** the starting plate (width, depth, thickness in mm) in round stock sizes of each unit */
export const PLATE_DEFAULT = { mm: [80, 50, 6], in: [76.2, 50.8, 6.35] };
/** a few lengths as "W × D × T unit" */
/** planner text in the shop's units: "rough+finish 0.1 mm" reads "rough+finish 0.0039 in" in an inch shop */
export const mmInText = (s, unit = lenUnit()) => (unit === 'in'
  ? String(s).replace(/(\d+(?:\.\d+)?) ?mm\b/g, (_, v) => lenText(+v, 'in', 2)) : String(s));
export const sizeText = (mms, unit = 'mm', mmDigits = 1) => `${mms.map(v => fmtLen(v, unit, mmDigits)).join(' × ')} ${unit}`;
/** an arrow-key step in the unit shown, from the step in mm */
export const lenStep = (unit, mmStep) => (unit === 'in' ? (mmStep >= 1 ? 0.1 : mmStep >= 0.5 ? 0.02 : mmStep >= 0.1 ? 0.005 : 0.001) : mmStep);

// ---- jog chips (Control): round values in the person's units, mm to the server (settings.md 5)
const STEP_CHIPS = [0.01, 0.1, 1, 10];
const HOLD_FEEDS = [100, 300, 1000, 2500];
const STEP_FEEDS = [300, 1000, 2500, 5000, 10000];
// in inch units the chips are round inch values (the server still gets mm): settings.md 5
export const STEP_CHIPS_IN = [0.001, 0.01, 0.1, 1].map(v => +(v * 25.4).toFixed(6));
const HOLD_FEEDS_IN = [4, 12, 40, 100].map(v => +(v * 25.4).toFixed(4));
const STEP_FEEDS_IN = [12, 40, 100, 200, 400].map(v => +(v * 25.4).toFixed(4));
/** a jog length or feed in the person's units: lenWord(25.4, 'in') = "1", feedWord(1016, 'in') = "40" */
export const lenWord = (mm, u) => (u === 'in' ? String(+(mm / 25.4).toFixed(4)) : String(+(+mm).toFixed(3)));
export const feedWord = (mm, u) => (u === 'in' ? String(+(mm / 25.4).toFixed(mm / 25.4 < 10 ? 1 : 0)) : String(Math.round(mm)));
export const FEED_U = u => (u === 'in' ? 'in/min' : 'mm/min');
/** the step chips for the unit, under the server's step cap */
export function stepChips(u, capMm) { return (u === 'in' ? STEP_CHIPS_IN : STEP_CHIPS).filter(v => v <= capMm + 1e-9); }
/** the feed chips for the unit and mode, under the cap, with the cap itself last */
export function feedChips(u, cont, capMm) {
  const base = u === 'in' ? (cont ? HOLD_FEEDS_IN : STEP_FEEDS_IN) : (cont ? HOLD_FEEDS : STEP_FEEDS);
  return [...new Set([...base.filter(v => v < capMm), capMm])].filter(v => v > 0);
}

/** a machine value in the shop's units: [value, unit]. Lengths, speeds, accelerations and steps per
 *  length follow inches in an inch shop; µm (repeatability, lost motion), forces, stiffness and rpm stay as measured.
 *  paramInUnits(5000, 'mm/min', 'in') = [196.85, 'in/min'] */
const PER_IN = { 'mm': ['in', 1 / 25.4], 'mm/min': ['in/min', 1 / 25.4],
  'mm/s': ['in/s', 1 / 25.4], 'mm/s^2': ['in/s²', 1 / 25.4], 'mm/s²': ['in/s²', 1 / 25.4], 'steps/mm': ['steps/in', 25.4] };
export function paramInUnits(value, unit, u) {
  const c = u === 'in' ? PER_IN[String(unit || '').trim()] : null;
  if (!c || value == null || typeof value !== 'number' || !Number.isFinite(value)) return [value, unit];
  const v = value * c[1];
  return [+v.toPrecision(Math.abs(v) < 1 ? 3 : 5), c[0]];
}
/** a parameter name with its unit swapped the same way: "Max rate X (mm/min)" reads "Max rate X (in/min)" */
export const nameInUnits = (name, unit, u) => {
  const c = u === 'in' ? PER_IN[String(unit || '').trim()] : null;
  return c ? String(name).replace(/\bper mm\b/, 'per inch').replace(/\(([^()]*)\)$/, (m, inner) => (inner.trim() === String(unit).trim() || /\bmm\b/.test(inner) ? `(${c[0]})` : m)) : String(name);
};
