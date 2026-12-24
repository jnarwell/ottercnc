// After a STOP, with no DOM (node --test): the next step from the server's stop offer
// (jobrun.JobRunner.stop_offer), and the words a stop is described in (as tools/stoprec.words).
/** The one next step after a stop, from the server's offer and the machine state. No DOM (node --test).
 *  {step: 'rearm' | 'home' | 'zero' | 'resume' | 'restart' | 'blocked' | 'wait', why} */
export function stopNext(offer, tw) {
  if (!offer) return null;
  if (!tw || !tw.connected) return { step: 'wait', why: 'Connect the machine first.' };
  if (!offer.line) return { step: 'restart', why: 'It stopped before the first line of the program: start it again from the beginning.' };
  if (offer.clean) {
    if (tw.tripped) return offer.home_first ? { step: 'rearm', why: '' } : { step: 'resume', why: '' };
    if (offer.home_first) return { step: 'home', why: `${up(offer.home_first)}.` };
  } else {
    if (tw.tripped) return { step: 'rearm', why: '' };
    if (!offer.homed_since) return { step: 'home', why: '' };
  }
  const w = offer.why_not || '';
  if (/work zero/.test(w)) return { step: 'zero', why: '' };
  if (/Home/.test(w) && !tw.homed) return { step: 'home', why: '' };
  if (w && !/re-arm/.test(w)) return { step: 'blocked', why: `${up(w)}.` };
  return { step: 'resume', why: '' };
}

const up = s => (s ? s.charAt(0).toUpperCase() + s.slice(1) : s);

/** "Stopped at line 517 of 1533, X 41.20 Y 12.05 Z -0.50 in work coordinates" (stoprec.words) */
export function stopWords(offer, rec) {
  const run = (rec && rec.running) || {};
  const line = offer ? offer.line : run.line;
  let s = 'Stopped';
  if (line) s += ` at line ${line}${run.of_line ? ` of ${run.of_line}` : ''}`;
  const p = rec && (rec.wpos || rec.mpos);
  if (p) s += `, ${['X', 'Y', 'Z'].map((a, i) => `${a} ${(+p[i]).toFixed(2)}`).join(' ')} in ${rec.wpos ? 'work' : 'machine'} coordinates`;
  return s;
}

/** The sentence under it: whether position survived, in one sentence. */
export function stopState(offer) {
  if (!offer) return '';
  if (putRight(offer)) return 'It has been homed and work zero restored since the stop.';
  if (offer.clean) return `The machine kept its position${offer.mode === 'real' ? '' : ': no homing needed'}.`;
  return `Its position may be lost (${offer.why_not_clean || 'not known'}): home it and restore work zero before resuming.`;
}

export function stopNoteText(rec) {
  const run = rec.running || {};
  const what = run.kind === 'test' ? `the test${run.name ? ` (${run.name})` : ''}` : run.mode === 'real' ? 'the real cut' : run.mode === 'air' ? 'the air cut' : 'the run';
  const p = rec.wpos || rec.mpos;
  const at = p ? ` at ${['X', 'Y', 'Z'].map((a, i) => `${a} ${(+p[i]).toFixed(2)}`).join(' ')} (${rec.wpos ? 'work' : 'machine'})` : '';
  const line = run.line ? ` line ${run.line}${run.of_line ? ` of ${run.of_line}` : ''},` : '';
  const pos = rec.clean ? 'The machine kept its position: re-arm and carry on, no homing needed.'
    : `Its position may be lost (${rec.why_not_clean || 'not known'}): re-arm, then home before going on.`;
  return { head: `STOP during ${what}:${line}${at}`.replace(/,$/, ''), pos };
}


/** an unclean stop the person has put right: homed since, and nothing left in the way (work zero back).
 *  The card then stops saying the position may be lost (the manual build found it still saying so). */
export const putRight = offer => !!offer && !offer.clean && !!offer.homed_since && !offer.why_not;
