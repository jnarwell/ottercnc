// The tab row as data (no DOM): two pinned tabs (Control, Machines) then job tabs 3..n.
// Every function returns a new frozen model; nothing mutates its argument.
//   model = { tabs: [{ id, kind: 'control'|'machines'|'job', name?, title?, dirty? }], active, recent: [{ name, title }] }

export const PINNED = Object.freeze([
  Object.freeze({ id: 'control', kind: 'control', title: 'Control' }),
  Object.freeze({ id: 'machines', kind: 'machines', title: 'Machines' }),
]);
// as many job tabs as Studio keeps open (settings refuse more: studioapi/settings.py MAX_OPEN_JOBS)
export const MAX_OPEN = 40;
/** true when one more job tab would be past MAX_OPEN (a job already open only takes focus) */
export const full = (m, name) => !tab(m, jobId(name)) && jobs(m).length >= MAX_OPEN;
export const MAX_RECENT = 12; // the File > Recent list (settings keep up to 24 so open tabs keep their titles)
export const jobId = name => `job:${name}`;
export const isJob = id => typeof id === 'string' && id.startsWith('job:');

const freeze = m => Object.freeze({ ...m, tabs: Object.freeze(m.tabs.map(t => Object.freeze({ ...t }))), recent: Object.freeze((m.recent || []).map(r => Object.freeze({ ...r }))) });

export function createModel({ jobs = [], active = 'control', recent = [] } = {}) {
  const tabs = [...PINNED, ...jobs.map(j => ({ id: jobId(j.name), kind: 'job', name: j.name, title: j.title || j.name, dirty: false }))];
  return freeze({ tabs, active: tabs.some(t => t.id === active) ? active : 'control', recent: recent.slice(0, MAX_RECENT) });
}

export const tab = (m, id) => m.tabs.find(t => t.id === id) || null;
export const jobs = m => m.tabs.filter(t => t.kind === 'job');

/** a slug not already open: "job-2", "job-3"... from a base */
/** 'MM-DD' of the person's own calendar day (toISOString is UTC: an evening job got tomorrow's date) */
export function localMonthDay(d = new Date()) {
  return `${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

export function freeName(m, base = 'job', taken = []) {
  const used = new Set([...jobs(m).map(t => t.name), ...taken]);
  const b = String(base || 'job').toLowerCase().replace(/[^a-z0-9-]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 56) || 'job';
  if (!used.has(b)) return b;
  for (let i = 2; i < 1000; i++) if (!used.has(`${b}-${i}`)) return `${b}-${i}`;
  throw new Error('too many jobs with this name');
}

/** open (or focus) a job tab */
export function openJob(m, { name, title }) {
  const id = jobId(name);
  if (tab(m, id)) return freeze({ ...m, active: id });
  return freeze({ ...m, tabs: [...m.tabs, { id, kind: 'job', name, title: title || name, dirty: false }], active: id });
}

export function activate(m, id) { return tab(m, id) ? freeze({ ...m, active: id }) : m; }

export function patchTab(m, id, patch) {
  return freeze({ ...m, tabs: m.tabs.map(t => (t.id === id ? { ...t, ...patch, id: t.id, kind: t.kind } : t)) });
}

/** close a job tab (pinned tabs never close); the neighbour to the left becomes active; it joins Recent */
export function closeTab(m, id) {
  const i = m.tabs.findIndex(t => t.id === id);
  if (i < 0 || m.tabs[i].kind !== 'job') return m;
  const t = m.tabs[i];
  const tabs = m.tabs.filter(x => x.id !== id);
  const active = m.active === id ? tabs[Math.min(i, tabs.length) - 1].id : m.active;
  return freeze({ ...m, tabs, active, recent: pushRecent(m.recent, { name: t.name, title: t.title }) });
}

export function pushRecent(recent, r) {
  return [r, ...(recent || []).filter(x => x.name !== r.name)].slice(0, MAX_RECENT);
}

/** drag reorder among job tabs: pinned tabs stay first whatever the drop index says */
export function moveTab(m, id, toIndex) {
  const t = tab(m, id);
  if (!t || t.kind !== 'job') return m;
  const rest = m.tabs.filter(x => x.id !== id);
  const lo = PINNED.length;
  const at = Math.max(lo, Math.min(rest.length, toIndex));
  return freeze({ ...m, tabs: [...rest.slice(0, at), t, ...rest.slice(at)] });
}

/** the tab N positions away (Ctrl+Tab style), wrapping */
export function neighbour(m, step) {
  const i = m.tabs.findIndex(t => t.id === m.active);
  const n = m.tabs.length;
  return m.tabs[(((i + step) % n) + n) % n].id;
}

/** the first "Job N" title no open or recent job uses */
export function nextTitle(used) {
  const taken = new Set((used || []).filter(Boolean).map(t => String(t).trim().toLowerCase()));
  for (let n = 1; ; n++) if (!taken.has(`job ${n}`)) return `Job ${n}`;
}
