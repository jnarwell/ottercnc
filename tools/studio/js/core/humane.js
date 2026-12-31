// Text from the server or the browser shown to a person: no file paths, no Python exception
// names, no errno, no internal ids (B3). The full text still goes to the Console.

const KNOWN = [
  // a missing lost-motion calibration: say what to do, not which file is missing
  [/comp(ensation)?[^.]*(\.json)?[^.]*(No such file|not found|missing|unavailable)|No such file[^']*'[^']*comp\.json'|no compensation file/i,
    'no lost-motion calibration yet: run the lost-motion test on Machines'],
  // the runner's travel check: which axes, in words (beginner M11)
  [/\b([XYZ](?:\/[XYZ])*) outside the allowed region(?: \([^)]*\))?(?:: (.+))?/,
    m => `the cut runs past the machine's ${m[1].split('/').join(', ')} travel at this work zero${m[2] ? `: ${m[2]}` : ''}`],
  [/^already connected$/i, 'it is connected already'],
];

/** a reason or error as a person reads it */
export function plainError(text) {
  if (text == null) return '';
  let s = String(text);
  for (const [re, say] of KNOWN) if (re.test(s)) return typeof say === 'function' ? say(s.match(re)) : say;
  s = s
    .replace(/\s*\(?<urlopen error [^>]*>\)?/g, '')
    .replace(/\[Errno \d+\]\s*/g, '')
    .replace(/\b(TypeError|ValueError|KeyError|AttributeError|RuntimeError|IndexError|AssertionError|ZeroDivisionError|Exception)\b:?\s*/g, '')
    .replace(/'?(\/(private|Users|home|tmp|var|opt|Volumes|Applications)[^\s'",)]*)'?/g, (_, p) => `"${p.split('/').filter(Boolean).pop()}"`)
    .replace(/[A-Za-z]:\\[^\s'",)]+/g, p => `"${p.split('\\').pop()}"`)
    .replace(/\s{2,}/g, ' ')
    .trim();
  // a bare interpreter message with no words a person can act on
  if (/not supported between instances|object has no attribute|NoneType|unexpected keyword|Traceback/i.test(s))
    return 'Studio hit an internal error and logged it.';
  return s;
}

/** a snake_case key as words: "max_rate_x_mm_min" -> "max rate X (mm/min)" */
export function keyWords(k) {
  const units = { n_per_mm2: 'N/mm²', n_per_mm: 'N/mm', n_per_um: 'N/µm', um_per_n: 'µm/N', mm_min: 'mm/min', mm_s2: 'mm/s²', mm_s: 'mm/s', um: 'µm', mm: 'mm', n: 'N', w: 'W', rpm: 'rpm', s: 's', deg: '°', pct: '%', hz: 'Hz' };
  let s = String(k);
  let unit = '';
  for (const [suf, u] of Object.entries(units)) { if (s.endsWith(`_${suf}`)) { unit = u; s = s.slice(0, -suf.length - 1); break; } }
  const words = s.split('_').map(w => (/^[xyz]$/.test(w) ? w.toUpperCase() : w)).join(' ');
  return `${words.charAt(0).toUpperCase()}${words.slice(1)}${unit ? ` (${unit})` : ''}`;
}

/** a description for people: drops bracketed lab notes that carry numbers or settings,
 *  e.g. "(12-13: $131=850 on a 456 mm axis)", and keeps plain-word asides such as "(the cutting force)" */
export function plainNote(text) {
  return String(text == null ? '' : text).replace(/\s*\([^()]*(\d|\$)[^()]*\)/g, '').replace(/\s+([.,;:])/g, '$1').trim();
}

/** a profile value as a person reads it: a number, or a list or table as its numbers (never "6 values") */
/** "value ± sigma" with the uncertainty to two significant figures and the reading to the same
 * decimal place, so the ± never shows more digits than the reading (3.01 ± 0.185 was shown). */
export function fmtPm(v, sigma) {
  if (typeof v !== 'number' || typeof sigma !== 'number' || !(sigma > 0)) return sigma ? `${fmtVal(v)} ± ${fmtVal(sigma)}` : fmtVal(v);
  const dp = Math.max(0, Math.min(6, 1 - Math.floor(Math.log10(sigma))));
  return `${v.toFixed(dp)} ± ${sigma.toFixed(dp)}`;
}

export function fmtVal(v) {
  if (v == null) return '-';
  if (typeof v === 'number') return Math.abs(v) >= 100 ? v.toFixed(1).replace(/\.0$/, '') : Math.abs(v) >= 1 ? v.toFixed(3).replace(/0+$/, '').replace(/\.$/, '') : v.toPrecision(3);
  // a list or a table is shown as its numbers, never "6 values" (hunt2 learn M3, haas N7)
  const MAX = 8;
  const more = n => (n > MAX ? `, +${n - MAX} more` : '');
  if (Array.isArray(v)) return v.length ? `${v.slice(0, MAX).map(fmtVal).join(', ')}${more(v.length)}` : 'none';
  if (typeof v === 'object') {
    const ks = Object.keys(v);
    return ks.length ? `${ks.slice(0, MAX).map(k => `${String(k).replace('|', ' with ')}: ${fmtVal(v[k])}`).join(', ')}${more(ks.length)}` : 'none';
  }
  return String(v);
}
