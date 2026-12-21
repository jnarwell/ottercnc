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
  try { const u = globalThis.localStorage && globalThis.localStorage.getItem('studio.tolUnit'); return TOL_UNITS.some(x => x[0] === u) ? u : 'mm'; } catch { return 'mm'; }
}
/** a length in mm, in a tolerance unit: fmtTol(0.015, 'µm') = "15 µm" */
export const fmtTol = (mm, unit = tolUnit(), { sign = false } = {}) => {
  const v = fromBase(mm, unit), t = v.toFixed(unitDigits(unit));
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
