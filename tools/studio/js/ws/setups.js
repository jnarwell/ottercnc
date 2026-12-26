// A job with more than one setup (a part read from several sides, and the fixtures OtterCNC
// designs to hold it: tools/intent/fixture.py). Every step (Part, Plan, Setup, Cut, Check) works on
// one setup at a time: viewDoc() is the document as that step sees it, the selected setup alone
// with its own step state as doc.job; unview() puts an edit made on the view back into the
// document. The first setup keeps its state in doc.job, so a one-setup job is exactly as before;
// every other setup keeps its own in doc.job.per_setup[setup id]. A fixture setup also keeps its
// own material (its jaws or plate are not the part's material).

/** step state that belongs to one setup */
export const PER = ['plan', 'setup', 'cut', 'check', 'stale', 'log'];
const FRESH = { plan: null, setup: {}, cut: null, check: null, stale: [], log: [] };

export const isFixture = s => !!s && s.role === 'fixture';
const perKeys = s => (isFixture(s) ? [...PER, 'material'] : PER);

/** the setup a view is about: the one asked for, else the first */
export function pickSetup(doc, sid) {
  const ss = (doc && doc.setups) || [];
  return ss.find(s => s.id === sid) || ss[0] || null;
}

export function viewDoc(doc, sid) {
  if (!doc || !Array.isArray(doc.setups) || doc.setups.length < 2) return doc;
  const s = pickSetup(doc, sid);
  if (!s || s === doc.setups[0]) return Object.freeze({ ...doc, setups: [s] });
  const own = ((doc.job || {}).per_setup || {})[s.id] || {};
  const job = { ...doc.job, ...FRESH };
  for (const k of perKeys(s)) if (own[k] !== undefined) job[k] = own[k];
  if (isFixture(s)) job.material = own.material || (s.stock || {}).material || job.material;
  delete job.per_setup;
  return Object.freeze({ ...doc, setups: [s], job });
}

/** the document with the view's edit put back (the view as viewDoc made it, then edited) */
export function unview(view, doc, sid) {
  if (!doc || !Array.isArray(doc.setups) || doc.setups.length < 2) return view;
  const s = pickSetup(doc, sid);
  const nv = view.setups[0];
  const setups = doc.setups.map(x => (x.id === s.id ? nv : x));
  const { setups: _drop, job: vj, ...top } = view;
  if (s === doc.setups[0]) return Object.freeze({ ...doc, ...top, setups, job: { ...vj, per_setup: (doc.job || {}).per_setup } });
  const own = {}, shared = {};
  const keys = perKeys(s);
  for (const [k, v] of Object.entries(vj || {})) (keys.includes(k) ? own : shared)[k] = v;
  const per = { ...((doc.job || {}).per_setup || {}), [s.id]: own };
  return Object.freeze({ ...doc, ...top, setups, job: { ...doc.job, ...shared, per_setup: per } });
}

/** the setups as the job's setup strip lists them: [{id, n, label, fixture, serves, refused}] */
// ISO 2768-1 class m, linear dimensions (up to mm, ± mm): intent/fixture.py ISO_2768_M, same source
const ISO_2768_M = [[3, 0.1], [6, 0.1], [30, 0.2], [120, 0.3], [400, 0.5], [1000, 0.8], [2000, 1.2], [4000, 2.0]];
/** a feature's position tolerance when none is given (intent/fixture.py position_default) */
export function positionDefault(x, y) {
  const n = Math.max(+x || 0, +y || 0);
  const row = ISO_2768_M.find(([top]) => n <= top);
  return row ? row[1] : ISO_2768_M[ISO_2768_M.length - 1][1];
}

/** a setup's name as shown: "Setup1 (top face up)" from an older job reads "Setup 1 (top face up)" */
export const setupName = n => String(n || '').replace(/^Setup(\d+)\b/, 'Setup $1');

export function setupRows(doc) {
  const ss = (doc && doc.setups) || [];
  let n = 0;
  const num = {};
  for (const s of ss) if (!isFixture(s)) num[s.id] = ++n;
  return ss.map(s => {
    if (isFixture(s)) {
      const fx = (ss.find(x => x.id === s.serves) || {}).fixture || {};
      return { id: s.id, fixture: true, serves: s.serves, label: `${fx.kind === 'plate' ? 'Plate' : 'Soft jaws'} for setup ${num[s.serves] || '?'}`, refused: null };
    }
    const fx = s.fixture || {};
    return { id: s.id, n: num[s.id], fixture: false, label: setupName(s.name || `Setup ${num[s.id]}`), refused: fx.refused || null };
  });
}

/** the program's name: the job's, and which setup when the job has more than one
 *  ("haas bracket, soft jaws for setup 2"), so programs at the control say what they cut */
export function programName(doc, sid) {
  const name = (doc && doc.name) || '';
  const rows = setupRows(doc);
  if (rows.length < 2) return name || undefined;
  const r = rows.find(x => x.id === sid) || rows[0];
  const what = r.label.replace(/ \(.*\)$/, '');
  return [name, what.charAt(0).toLowerCase() + what.slice(1)].filter(Boolean).join(', ') || undefined;
}

/** after this setup's program is saved, the setup that comes next in the strip, with one line on why
 *  (the soft jaws before the setup they hold; then that setup, in the jaws): {id, label, fixture,
 *  why, go} or null when this was the last one */
export function nextSetup(doc, sid) {
  const rows = setupRows(doc);
  const i = rows.findIndex(r => r.id === sid);
  if (i < 0 || i >= rows.length - 1) return null;
  const nx = rows[i + 1];
  const ss = (doc && doc.setups) || [];
  if (nx.fixture) {
    const kind = ((ss.find(x => x.id === nx.serves) || {}).fixture || {}).kind === 'plate' ? 'plate' : 'jaws';
    const n = (rows.find(r => r.id === nx.serves) || {}).n || '?';
    return { id: nx.id, label: nx.label, fixture: true, go: `Plan the ${kind === 'plate' ? 'plate' : 'soft jaws'}`,
      why: `Setup ${n} holds the part in ${kind === 'plate' ? 'this plate' : 'these jaws'}, so cut ${kind === 'plate' ? 'it' : 'them'} before you turn the part over.` };
  }
  const prev = rows[i];
  const held = prev.fixture && prev.serves === nx.id;
  return { id: nx.id, label: nx.label, fixture: false, go: `Plan ${nx.label.replace(/ \(.*\)$/, '')}`,
    why: held ? `Hold the part in the ${/plate/i.test(prev.label) ? 'plate' : 'soft jaws'} you just cut and machine the other side.` : 'Turn the part over and machine the other side.' };
}

/** which setup's step state a run of program `id` belongs to (its written programs name it), or null */
export function setupOfProgram(doc, id) {
  if (!doc || !id) return null;
  for (const s of doc.setups || []) {
    const v = viewDoc(doc, s.id);
    const st = (v.job || {}).setup || {};
    const list = [st.job_id, ...((st.programs || []).map(p => (p && typeof p === 'object' ? p.id : p)))].filter(Boolean);
    if (list.includes(id)) return s.id;
  }
  return null;
}
