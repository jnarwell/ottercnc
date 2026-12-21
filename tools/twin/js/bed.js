// "On the bed": what the twin knows is on the plate (GET /api/fixtures) as three rows for the
// Machine tab, each saying what to do when it is not known yet. Clamps are always an estimate.
const mm = v => Number(v.toFixed(Math.abs(v) < 10 ? 2 : 1)).toLocaleString('en-US', { maximumFractionDigits: 2 });

/** fx: /api/fixtures reply or null -> [{k, label, text, empty, stale?, warn?}] */
export function bedRows(fx) {
  const f = fx || {};
  const rows = [];
  const st = f.stock;
  rows.push(st
    ? { k: 'stock', label: 'Stock', text: `${st.size.map(mm).join(' × ')} mm${st.material ? ` ${st.material}` : ''}, at work zero`, empty: false }
    : { k: 'stock', label: 'Stock', empty: true,
      text: !fx ? 'Waiting for the server' : f.stock_why === 'no job loaded' ? 'No job loaded' : f.stock_why === 'the job has no stock size' ? 'No stock size in the job' : 'Needs work zero' });
  const a = f.area;
  rows.push(a
    ? { k: 'area', label: 'Usable area', empty: false, text: `${mm(a.hi[0] - a.lo[0])} × ${mm(a.hi[1] - a.lo[1])} mm · X ${mm(a.lo[0])}..${mm(a.hi[0])} · Y ${mm(a.lo[1])}..${mm(a.hi[1])}` }
    : { k: 'area', label: 'Usable area', empty: true, text: 'Not set', tip: "Save two positions named 'area corner 1' and 'area corner 2'" });
  const c = f.clamps || {};
  const cal = c.calibration || {};
  const n = (c.clamps || []).length;
  const warn = (f.warnings || [])[0];
  rows.push({
    k: 'clamps', label: 'Clamps', empty: n === 0, stale: !!cal.stale, warn: warn ? warn.text : null,
    text: !fx ? 'Waiting for the server' : c.status === 'ok'
      ? (n ? `${n} estimated from the camera${cal.stale ? ' · camera fit stale' : ''}` : 'None seen by the camera')
      : ({ 'no-colour': 'Needs a colour camera', 'no-frame': 'No camera picture' }[c.status] || 'No estimate'),
    why: (cal.reasons || []).join('; '),
  });
  return rows;
}
