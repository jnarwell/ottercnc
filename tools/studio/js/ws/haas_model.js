// What the 3D machine model needs from a Haas's read (pure: no DOM, tested under node).
/** What the 3D model needs from the control's read: the model, the tool changer and the taper.
 *  A side-mount changer shows as 24 or more pockets, or an option naming it; else the standard
 *  umbrella. BT40 when an option or the model says so; CAT40 otherwise (the US standard). */
export function modelInfo(control) {
  const c = control || {}, id = c.identity || {}, opts = c.options || {};
  const keys = Object.keys(opts);
  const pk = keys.find(k => /pocket/i.test(k));
  const pockets = pk ? parseInt(opts[pk], 10) || 0 : 0;
  const side = pockets >= 24 || keys.some(k => /side.?mount|smtc/i.test(k) && !/^(off|no|0)$/i.test(String(opts[k])));
  const bt = keys.some(k => /bt.?40|taper/i.test(k) && /bt/i.test(`${k} ${opts[k]}`)) || /BT/i.test(id.model || '');
  return { model: (id.model || '').replace(/^VF(\d)/i, 'VF-$1') || 'VF-2', pockets: pockets || 20, changer: side ? 'side' : 'umbrella', taper: bt ? 'BT40' : 'CAT40' };
}
