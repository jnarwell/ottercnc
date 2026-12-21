// Stepper expressions (UX-SPEC §3.3): "6.35", "1/4in", "3 mm", "=d/2", "2*(3+1)". A small
// recursive-descent parser (+ - * / parentheses, unary minus, names from a scope, unit
// suffixes mm / cm / in / " / um). Never eval. Returns a value in the base unit (mm) or throws
// with a message a person can act on.

const UNITS = { mm: 1, cm: 10, m: 1000, in: 25.4, '"': 25.4, um: 0.001, 'µm': 0.001 };

export function parseExpr(text, scope = {}, { unitScale = 1 } = {}) {
  let s = String(text ?? '').trim();
  if (!s) throw new Error('empty');
  if (s.startsWith('=')) s = s.slice(1);
  const fr = /^(\d+)\s*\/\s*(\d+)\s*(mm|cm|um|µm|in|")?$/.exec(s); // 1/4in: the unit applies to the fraction
  if (fr) {
    if (+fr[2] === 0) throw new Error('divide by zero');
    return (+fr[1] / +fr[2]) * (fr[3] ? UNITS[fr[3]] : unitScale);
  }
  let i = 0;
  const peek = () => s[i];
  const ws = () => { while (s[i] === ' ') i++; };
  function num() {
    ws();
    const m = /^(\d+\.?\d*|\.\d+)(e[+-]?\d+)?/i.exec(s.slice(i));
    if (!m) return null;
    i += m[0].length;
    return parseFloat(m[0]);
  }
  function unit(v, explicit) {
    ws();
    const m = /^(mm|cm|um|µm|in|"|m(?![a-z]))/.exec(s.slice(i));
    if (m) { i += m[0].length; return { v: v * UNITS[m[0]], u: true }; }
    return { v: explicit ? v : v * unitScale, u: false };
  }
  function atom() {
    ws();
    if (peek() === '(') {
      i++;
      const v = add();
      ws();
      if (peek() !== ')') throw new Error('missing )');
      i++;
      return v;
    }
    if (peek() === '-') { i++; return -atom(); }
    if (peek() === '+') { i++; return atom(); }
    const n = num();
    if (n != null) return unit(n, false).v;
    const m = /^[A-Za-z_][A-Za-z0-9_]*/.exec(s.slice(i));
    if (m) {
      i += m[0].length;
      if (!(m[0] in scope)) throw new Error(`unknown name ${m[0]}`);
      return +scope[m[0]];
    }
    throw new Error(`unexpected ${peek() ?? 'end'}`);
  }
  function mul() {
    let v = atom();
    for (;;) {
      ws();
      const c = peek();
      if (c === '*') { i++; v *= atom(); } else if (c === '/') {
        i++;
        const d = atom();
        if (d === 0) throw new Error('divide by zero');
        v /= d;
      } else return v;
    }
  }
  function add() {
    let v = mul();
    for (;;) {
      ws();
      const c = peek();
      if (c === '+') { i++; v += mul(); } else if (c === '-') { i++; v -= mul(); } else return v;
    }
  }
  const v = add();
  ws();
  if (i < s.length) throw new Error(`unexpected ${s[i]}`);
  if (!Number.isFinite(v)) throw new Error('not a number');
  return v;
}

/** Display a base-unit value in the document unit. */
export function fmtIn(v, { unitScale = 1, digits = 3 } = {}) {
  if (v == null || !Number.isFinite(+v)) return '';
  const x = +v / unitScale;
  return String(+x.toFixed(digits));
}
