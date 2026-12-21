// The position readout (DRO) in Control and the status bar (A13). Display only: choosing what
// the readout shows never sends anything to the controller (no G10, no G92, no G5x).
//   Work (G54) = the server's work zero, the only work coordinate system Studio keeps
//   Machine (G53) = machine coordinates from homing
// "auto" shows Work once a work zero is set and Machine until then. Before homing the machine
// position is only relative to where the controller started, and the readout says so.

export const DRO_FRAMES = [
  { value: 'auto', label: 'Auto', tip: 'Work coordinates once a work zero is set, machine coordinates until then' },
  { value: 'work', label: 'Work G54', tip: 'Work coordinates: the work zero Studio keeps (G54). Showing them changes nothing on the machine.' },
  { value: 'machine', label: 'Machine G53', tip: 'Machine coordinates from homing. Showing them changes nothing on the machine.' },
];

const zeroSet = tw => !!(tw && Array.isArray(tw.work_zero) && tw.work_zero.length === 3 && tw.work_zero.every(v => v != null));

/**
 * @param {object|null} tw    normalised twin state
 * @param {string} pref       'auto' | 'work' | 'machine'
 * @returns {{frame:'work'|'machine', label:string, values:(number|null)[]|null, note:string, unknown:boolean}}
 */
export function droView(tw, pref = 'auto') {
  const hasZero = zeroSet(tw);
  const frame = pref === 'machine' ? 'machine' : pref === 'work' ? 'work' : hasZero ? 'work' : 'machine';
  if (!tw || !tw.connected) return { frame, label: frame === 'work' ? 'Work G54' : 'Machine', values: null, note: 'not connected', unknown: true };
  if (frame === 'work') {
    if (!hasZero) {
      const part = tw.wpos && tw.work_zero ? tw.wpos.map((v, i) => (tw.work_zero[i] == null ? null : v)) : [null, null, null];
      return { frame, label: 'Work G54', values: part, note: 'work zero not set', unknown: false };
    }
    return { frame, label: 'Work G54', values: tw.wpos, note: tw.homed ? '' : 'not homed', unknown: false };
  }
  return { frame, label: 'Machine', values: tw.mpos, note: tw.homed ? '' : 'not homed: from where it started', unknown: !tw.homed };
}

/** What the readout reads: the twin's controller, or for an active Haas its polled position
 * (machine coordinates; Studio keeps no work zero for a Haas). */
export function droSource(s) {
  const st = s.settings || {};
  const m = (st.machines || []).find(x => x.id === st.active_machine);
  if (!(m && m.connection && m.connection.kind === 'haas')) return { tw: s.twin, pref: s.frame };
  const p = s.haasLink && s.haasLink !== 'down' ? s.haasPos : null;
  return { tw: p ? { connected: true, homed: true, mpos: p, wpos: null, work_zero: null } : null, pref: 'machine' };
}

export function nextPref(pref) {
  const i = DRO_FRAMES.findIndex(f => f.value === pref);
  return DRO_FRAMES[(i + 1) % DRO_FRAMES.length].value;
}
