// The Sequence regime's data: a list of blocks, as in the design reference (Back off, Move by,
// Retract, Move XY, Approach, Go to, Wait), resolved from where the machine is now. This file
// only describes and checks the blocks for the editor; the plan that runs is built and checked
// by the server (/api/move/plan with `steps`), and only a plan id the server issued can run.

export const KINDS = {
  back: 'Back off',
  by: 'Move by',
  lift: 'Retract',
  xy: 'Move XY',
  down: 'Approach',
  to: 'Go to',
  wait: 'Wait',
};
export const AXES_OF = { back: [0, 1, 2], by: [0, 1, 2], lift: [2], xy: [0, 1], down: [2], to: [0, 1, 2], wait: [] };
export const ADD_ORDER = ['by', 'xy', 'to', 'back', 'lift', 'down', 'wait'];
export const MAX_WAIT_S = 10; // the server's MAX_DWELL_S

export const isOffset = b => b.kind === 'by' || b.kind === 'back';
export const isZMove = k => k === 'down' || k === 'lift';
export const roundMM = v => Math.round(v * 10000) / 10000;
export const coordStr = v => (Number.isFinite(v) ? String(+(+v).toFixed(3)).replace('-', '−') : '-');
export const xyzStr = p => p.map((v, i) => 'XYZ'[i] + ' ' + coordStr(v)).join('  ');
const dist3 = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);

/** A new block (immutable values). approach: {dist, step, feed, dwell_s} or null. */
export const block = (kind, point, feed = 600, seconds = 1, approach = null) =>
  Object.freeze({ kind, point: Object.freeze(point.slice(0, 3)), feed, seconds, approach });

export const withPoint = (b, i, v) => block(b.kind, b.point.map((x, j) => (j === i ? roundMM(v) : x)), b.feed, b.seconds, b.approach);
export const withFeed = (b, feed) => block(b.kind, b.point, feed, b.seconds, b.approach);
export const withSeconds = (b, s) => block(b.kind, b.point, b.feed, s, b.approach);
export const withApproach = (b, a) => block(b.kind, b.point, b.feed, b.seconds, a);
export const setPoint = (b, p) => block(b.kind, p, b.feed, b.seconds, b.approach);

/** Retract to a safe Z, travel in XY, approach down to the point (the reference's approach set). */
export function approachSet(p, safeZ) {
  return [block('lift', [0, 0, safeZ], 400), block('xy', p, 1500), block('down', p, 300)];
}

function boxBad(p, box, axes) {
  if (!box) return null;
  for (const i of axes) {
    if (!Number.isFinite(p[i])) return `${'XYZ'[i]} is not a number`;
    if (p[i] < box.lo[i] - 1e-6 || p[i] > box.hi[i] + 1e-6) {
      return `Outside the allowed ${'XYZ'[i]} range`;
    }
  }
  return null;
}

/**
 * Resolve blocks from `start` (machine coords). box: {lo, hi} of the homed box or null.
 * Returns rows {index, block, start, end, len, error, stationary}.
 */
export function resolve(blocks, start, box) {
  let pos = start ? start.slice() : [0, 0, 0];
  return blocks.map((b, index) => {
    const s = pos.slice();
    const axes = AXES_OF[b.kind];
    const rel = isOffset(b);
    for (const a of axes) pos[a] = roundMM((rel ? s[a] : 0) + b.point[a]);
    let error = boxBad(pos, box, axes.length ? [0, 1, 2] : []);
    if (!error && b.kind === 'lift' && pos[2] < s[2] - 1e-9) error = 'Retract must raise Z';
    if (!error && b.kind === 'down' && pos[2] > s[2] + 1e-9) error = 'Approach must lower Z';
    if (!error && b.kind !== 'wait' && !(b.feed > 0)) error = 'Feed must be positive';
    if (!error && b.kind === 'wait' && !(b.seconds > 0 && b.seconds <= MAX_WAIT_S)) error = `Wait 0..${MAX_WAIT_S} s`;
    if (!error && b.approach && dist3(s, pos) < b.approach.dist - 1e-9) error = 'Step-in longer than the move';
    const len = dist3(s, pos);
    return { index, block: b, start: s, end: pos.slice(), len, error, stationary: b.kind !== 'wait' && len < 1e-5 };
  });
}

/** The server request for a sequence: /api/move/plan {name, steps, frame:'machine'}. */
export function toSteps(blocks) {
  return blocks.map(b => {
    if (b.kind === 'wait') return { kind: 'wait', s: b.seconds };
    const step = { kind: b.kind, feed: b.feed };
    if (isOffset(b)) Object.assign(step, { dx: b.point[0], dy: b.point[1], dz: b.point[2] });
    else for (const i of AXES_OF[b.kind]) step['xyz'[i]] = b.point[i];
    if (b.approach && (b.kind === 'down' || b.kind === 'to' || b.kind === 'xy')) step.approach = { ...b.approach };
    return step;
  });
}

/** One-line summary of a block for its row. */
export function summary(b) {
  if (b.kind === 'wait') return `${b.seconds} s`;
  const parts = AXES_OF[b.kind]
    .filter(i => !isOffset(b) || b.point[i])
    .map(i => 'XYZ'[i] + (isOffset(b) && b.point[i] > 0 ? '+' : '') + coordStr(b.point[i]));
  const s = parts.join('  ') || '0 mm';
  return b.approach ? `${s}  · step-in ${b.approach.dist} mm` : s;
}

/** The text under the editor: where the block ends. */
export function endpointText(row) {
  if (!isZMove(row.block.kind)) return [row.error ? 'Check' : row.stationary ? 'No travel' : 'Ends at', xyzStr(row.end)];
  const dz = roundMM(row.end[2] - row.start[2]);
  return [`From Z ${coordStr(row.start[2])}`, !dz ? 'No travel' : `${dz < 0 ? '↓ ' : '↑ '}${coordStr(Math.abs(dz))} mm`];
}

/** Server refusals name "step N: ..."; map them back to rows. */
export function errorsByStep(why) {
  const out = new Map();
  for (const w of why || []) {
    const m = /^step (\d+): (.*)$/.exec(w);
    if (m) out.set(+m[1] - 1, m[2]);
  }
  return out;
}

/** Saved sets (this browser). Only well-formed entries survive a reload. */
const SETS_KEY = 'twin.sets.v1';
export function loadSets() {
  try {
    const v = JSON.parse(localStorage.getItem(SETS_KEY) || '[]');
    if (!Array.isArray(v)) return [];
    return v.filter(s => s && typeof s.name === 'string' && Array.isArray(s.blocks) && s.blocks.length &&
      s.blocks.every(b => b && b.kind in AXES_OF && Array.isArray(b.point) && b.point.length === 3 &&
        b.point.every(Number.isFinite) && Number.isFinite(b.feed) && Number.isFinite(b.seconds)))
      .map(s => ({ name: s.name.slice(0, 48), blocks: s.blocks.map(b => block(b.kind, b.point, b.feed, b.seconds, b.approach || null)) }));
  } catch {
    return [];
  }
}
export function storeSets(sets) {
  try {
    localStorage.setItem(SETS_KEY, JSON.stringify(sets));
    return true;
  } catch {
    return false;
  }
}
