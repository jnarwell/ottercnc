// Two edits of one job at once (the person on the page, their assistant on the server): what each side
// changed since the copy they share is kept. Where both changed the same thing, the person's stands and
// its name is returned, so the page can say so. Before this, a clash refused every later save of the job.
const same = (a, b) => a === b || JSON.stringify(a) === JSON.stringify(b);
const isObj = v => !!v && typeof v === 'object' && !Array.isArray(v);
const byId = v => Array.isArray(v) && v.every(x => isObj(x) && x.id != null);
const WHOLE = new Set(['plan', 'geometry', 'stack', 'cut', 'check', 'part', 'fixture', 'held']);   // means something only as one piece

function merge3(base, mine, theirs, path, clash) {
  if (same(mine, base) || same(mine, theirs)) return theirs;
  if (same(theirs, base)) return mine;
  const key = path[path.length - 1];
  if (key === 'log' && Array.isArray(mine) && Array.isArray(theirs)) {
    const seen = new Set((base || []).map(x => JSON.stringify(x)));
    return [...theirs, ...mine.filter(x => !seen.has(JSON.stringify(x)))].slice(-200);
  }
  if (key === 'stale' && Array.isArray(mine) && Array.isArray(theirs)) return [...new Set([...theirs, ...mine.filter(x => !(base || []).includes(x))])];
  if (isObj(mine) && isObj(theirs) && !WHOLE.has(key)) {
    const b = isObj(base) ? base : {}, out = {};
    for (const k of new Set([...Object.keys(theirs), ...Object.keys(mine)])) {
      const v = merge3(b[k], mine[k], theirs[k], [...path, k], clash);
      if (v !== undefined) out[k] = v;
    }
    return out;
  }
  if (byId(mine) && byId(theirs) && (base == null || byId(base))) {
    const at = list => new Map((list || []).map(x => [x.id, x]));
    const b = at(base), m = at(mine), t = at(theirs), out = [];
    for (const id of new Set([...t.keys(), ...m.keys()])) {
      const v = merge3(b.get(id), m.get(id), t.get(id), [...path, (m.get(id) || t.get(id)).name || id], clash);
      if (v !== undefined) out.push(v);
    }
    return out;
  }
  if (mine === undefined) return theirs;   // removed here, changed there: the change is kept
  if (theirs !== undefined) clash.push(path.join(' > '));
  return mine;
}

/** {doc, clash: [what both changed]}: base is the copy both sides started from */
/** mergeDocs for a job this page may never have loaded (saved null): its empty stand-in gives way to the
 *  server's job, and only something drawn here is worth merging */
export function adopt(saved, mine, theirs) {
  if (!saved && !(mine.setups || []).some(s => (s.features || []).length)) return { doc: theirs, clash: [] };
  return mergeDocs(saved || theirs, mine, theirs);
}

export function mergeDocs(base, mine, theirs) {
  const clash = [];
  const doc = merge3(base, mine, theirs, [], clash);
  // a plan made for one side's part does not cover the other side's change to it
  if (doc.job && !same(doc.setups, theirs.setups) && !same(theirs, base)) {
    doc.job = { ...doc.job, stale: [...new Set([...(doc.job.stale || []), ...((mine.job || {}).stale || [])])] };
  }
  return { doc, clash };
}
