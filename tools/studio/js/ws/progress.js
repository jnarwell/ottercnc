// One reading of a run's progress for every place that shows it (C8): the run bar in Control,
// the job's Cut step and the state chip all say the same line, from the server's numbers.
//   line  = the line the machine is ON (twin motion.at), not the last line sent (job.progress.n,
//           up to a planner buffer ahead); when finished, all of them
//   ETA   = the server's eta_s while running; none once it has finished
//   time  = the server's elapsed_s while running; frozen at the last running value once it ends
//           (the server's elapsed keeps counting from the start after the end)
import { fmtDur } from '../core/dom.js';
import { plainError } from '../core/humane.js';

const TERMINAL = new Set(['done', 'stopped']);

/** a run's identity, so a frozen time belongs to that run only */
const runKey = pr => (pr ? `${pr.mode}|${pr.N}|${pr.est_s}` : '');

/**
 * @param {object|null} pr     job.progress from /api/status (null when nothing ran)
 * @param {object|null} motion twin.motion (null when nothing moves)
 * @param {object} memo        kept by the caller between calls: {key, elapsed}
 * @returns {{text:string, frac:number, line:number|null, of:number|null, state:string, memo:object}}
 */
export function readProgress(pr, motion, memo = {}) {
  if (!pr || !pr.state) {
    if (motion && motion.kind && motion.kind !== 'jog' && motion.kind !== 'job') {
      const of = motion.of || null, at = motion.at || 0;
      return { text: `${motion.kind === 'move' ? 'Moving' : `Running ${motion.kind}`} · ${fmtDur(motion.elapsed_s || 0)} of about ${fmtDur(motion.est_s || 0)}`,
        frac: of ? Math.min(1, at / of) : 0, line: at, of, state: 'running', memo };
    }
    return { text: 'Nothing running', frac: 0, line: null, of: null, state: 'idle', memo };
  }
  const key = runKey(pr);
  const done = TERMINAL.has(pr.state);
  const N = pr.N || 0;
  let m = memo.key === key ? memo : { key, elapsed: null };
  if (!done && pr.elapsed_s != null) m = { key, elapsed: pr.elapsed_s };
  const line = pr.state === 'done' ? N : motion && motion.kind === 'job' && motion.at != null ? motion.at : Math.min(pr.n || 0, N);
  const mode = String(pr.mode || '').toUpperCase();
  const word = pr.state === 'done' ? 'done' : pr.state === 'stopped' ? 'stopped' : pr.state === 'paused' ? 'paused' : pr.state === 'starting' ? 'starting' : 'running';
  const parts = [`${mode} ${word}`, `line ${line} of ${N}`];
  if (pr.from_line) parts.push(`resumed from program line ${pr.from_line}`);   // the count is of the lines left
  if (done) { if (m.elapsed != null) parts.push(`took ${fmtDur(m.elapsed)}`); }
  else {
    parts.push(`${fmtDur(pr.elapsed_s || 0)} elapsed`);
    if (pr.eta_s != null && Number.isFinite(pr.eta_s)) parts.push(`about ${fmtDur(pr.eta_s)} left`);
  }
  if (pr.state === 'stopped' && pr.error) parts.push(plainError(pr.error));
  return { text: parts.join(' · '), frac: N ? Math.min(1, line / N) : 0, line, of: N, state: word, memo: m };
}

/** the program (job.nc) line to mark in the G-code excerpt: the line the machine is on while a run
 *  goes (progress.src_exec, else twin motion.at_src, else the last line sent), the line it ended on
 *  once it stopped or finished, null when nothing has run */
export function programLine(pr, motion) {
  if (!pr || !pr.state) return null;
  const mv = motion && motion.kind === 'job' ? motion.at_src : null;
  const v = [pr.src_exec, mv, pr.src].find(x => Number.isFinite(x) && x > 0);
  return v ?? null;
}
/** the excerpt's window: `ctx` lines either side of the marked line, or the first lines when none is */
export const programWindow = (line, ctx = 2) => (line ? { at: line, n: ctx } : { at: 1 + ctx, n: ctx });
