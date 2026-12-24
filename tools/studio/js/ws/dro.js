// The position readout (DRO) in Control and the status bar (A13). Display only: choosing what
// the readout shows never sends anything to the controller (no G10, no G92, no G5x).
//   Work (G54) = the server's work zero, the only work coordinate system Studio keeps
//   Machine (G53) = machine coordinates from homing
// "auto" shows Work once a work zero is set and Machine until then. Before homing the machine
// position is only relative to where the controller started, and the readout says so.

export const DRO_FRAMES = [
  { value: 'auto', label: 'Auto', tip: 'Work coordinates once a work zero is set, machine coordinates until then' },
  { value: 'work', label: 'Work', tip: 'Work coordinates from G54 (on a Haas, the control\'s G54 and the tool\'s length offset). Showing them changes nothing on the machine.' },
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
  if (!tw || !tw.connected) return { frame, label: frame === 'work' ? 'Work' : 'Machine', values: null, note: 'not connected', unknown: true };
  if (frame === 'work') {
    if (!hasZero) {
      const part = tw.wpos && tw.work_zero ? tw.wpos.map((v, i) => (tw.work_zero[i] == null ? null : v)) : [null, null, null];
      return { frame, label: 'Work', values: part, note: 'work zero not set', unknown: false };
    }
    return { frame, label: 'Work', values: tw.wpos, note: tw.homed ? '' : 'not homed', unknown: false };
  }
  return { frame, label: 'Machine', values: tw.mpos, note: tw.homed ? '' : 'not homed: from where it started', unknown: !tw.homed };
}

/** the active machine has no link yet (added from a preset or a profile file) */
export function profileOnly(s) {
  const st = (s && s.settings) || {};
  const m = (st.machines || []).find(x => x.id === st.active_machine);
  return !!(m && m.connection && m.connection.kind === 'profile-only');
}

/** What the readout reads: the twin's controller, or for an active Haas its polled machine
 * position, with Work G54 worked out from the control's own G54 and the length offset of the tool
 * in the spindle (work = machine - G54, and on Z also - the tool length), as the control reads them. */
export function droSource(s) {
  const st = s.settings || {};
  const m = (st.machines || []).find(x => x.id === st.active_machine);
  // a machine added without a link (a preset, a profile file): nothing reads it, so nothing is shown,
  // whatever else this server is connected to (the simulator's position is not this machine's)
  if (profileOnly(s)) return { tw: null, pref: s.frame };
  if (!(m && m.connection && m.connection.kind === 'haas')) return { tw: s.twin, pref: s.frame };
  const p = s.haasLink && s.haasLink !== 'down' && s.haasLink !== 'connecting' ? s.haasPos : null;
  if (!p) return { tw: null, pref: s.frame };
  const z = haasWorkZero(s.haasControl && s.haasControl.id === m.id ? s.haasControl : null, s.haasTool);
  return { tw: { connected: true, homed: true, mpos: p, wpos: z ? p.map((v, i) => v - z[i]) : null, work_zero: z }, pref: s.frame };
}

/** Machine position of work zero on a Haas: G54 plus, on Z, the length (and wear) of the tool in
 *  the spindle. null when the control did not report G54 or the tool's length. */
export function haasWorkZero(control, tool) {
  const g = control && control.work_offsets && control.work_offsets.G54;
  if (!Array.isArray(g) || g.length < 3 || !g.every(Number.isFinite)) return null;
  const t = tool != null && control.tool_table ? control.tool_table[String(tool)] : null;
  if (!t || !Number.isFinite(t.length_mm)) return [g[0], g[1], null];
  return [g[0], g[1], g[2] + t.length_mm + (t.length_wear_mm || 0)];
}

export function nextPref(pref) {
  const i = DRO_FRAMES.findIndex(f => f.value === pref);
  return DRO_FRAMES[(i + 1) % DRO_FRAMES.length].value;
}
