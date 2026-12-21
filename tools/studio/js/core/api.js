// JSON API client. Every call resolves to {ok, status, data, error} and never throws. Routes
// from backends that may not be on this server (intent, learn, approvals) are probed once:
// a 404 marks the family unavailable so controls can say "not available on this server".
export { normTwin, normPositions, normDemos, normPlan, xyz } from '/twin/js/api.js';

async function call(method, path, body) {
  try {
    const r = await fetch(path, {
      method,
      cache: 'no-store',
      headers: body !== undefined ? { 'Content-Type': 'application/json' } : undefined,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
    let data = null;
    try { data = await r.json(); } catch { data = null; }
    const error = r.ok ? null : (data && (data.error || data.detail)) || `${r.status} ${r.statusText || 'error'}`;
    if (r.status === 404) markMissing(path);
    return { ok: r.ok, status: r.status, data, error };
  } catch {
    return { ok: false, status: 0, data: null, error: 'server unreachable' };
  }
}

export const get = path => call('GET', path);
export const post = (path, body = {}) => call('POST', path, body);
export const put = (path, body = {}) => call('PUT', path, body);
export const del = path => call('DELETE', path);

// ---------------------------------------------------------------- backend availability
const FAMILIES = { intent: '/api/intent/', learn: '/api/learn/', approvals: '/api/approvals', agent: '/api/agent', linuxcnc: '/api/linuxcnc/' };
const missing = new Set();
const listeners = new Set();
function familyOf(path) {
  return Object.keys(FAMILIES).find(k => path.startsWith(FAMILIES[k])) || null;
}
function markMissing(path) {
  const f = familyOf(path);
  if (f && !missing.has(f)) { missing.add(f); listeners.forEach(fn => fn(f)); }
}
/** true / false once known; null before the first answer */
const known = new Map();
export function available(family) {
  if (missing.has(family)) return false;
  return known.has(family) ? true : null;
}
export function markAvailable(family) { known.set(family, true); }
export function onMissing(fn) { listeners.add(fn); }
export const NOT_HERE = family => `Not available on this server: the ${family} backend (/api/${family}/…) did not answer.`;

/** Ask the server which families it mounts (GET /api/agent: agentapi's capabilities, whose
 *  namespaces say whether learn.api / intent.api are installed), so the page never has to
 *  provoke 404s to find out. Without agentapi, every family is marked missing. */
export async function discover() {
  const r = await get('/api/agent');
  const ns = (r.ok && r.data && r.data.namespaces) || {};
  const fam = { learn: !!ns.learn, intent: !!ns.intent, approvals: r.ok };
  for (const [f, on] of Object.entries(fam)) {
    if (on) known.set(f, true);
    else if (!missing.has(f)) { missing.add(f); listeners.forEach(fn => fn(f)); }
  }
  return fam;
}

/** GET with the family marked available on success. */
export async function probe(family, path) {
  const r = await get(path);
  if (r.ok) markAvailable(family);
  return r;
}
