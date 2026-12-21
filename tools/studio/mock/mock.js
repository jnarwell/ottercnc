// Studio mock backend (?mock=1): the twin's in-page machine mock (/twin/mock.js) plus the
// families Studio adds: /api/studio/* (settings with one machine, its page), /api/guide/*, /api/learn/* (a small in-page copy of learn/programme.py's phases over
// fixtures taken from the real learn API), /api/intent/* (replies recorded from the real intent
// engine on the default document), /api/approvals (one pending agent request). Nothing here
// touches a network or a device. Everything it serves is labelled MOCK in the status bar.
import '/twin/mock.js';

const q = new URLSearchParams(location.search);
const base = new URL('.', import.meta.url);
const load = name => fetch(new URL(name, base)).then(r => (r.ok ? r.json() : null)).catch(() => null);
// the machine's profile is data, not a fixture: the shipped example (examples/machines, CC BY 4.0)
const EXAMPLE = '/examples/machines/shapeoko-4xl/profile.json';
const [LEARN0, SOLVE, OPT, PROFILE] = await Promise.all([load('learn.json'), load('intent_solve.json'), load('intent_optimize.json'),
  fetch(EXAMPLE).then(r => (r.ok ? r.json() : null)).catch(() => null)]);
const LEARN = { ...LEARN0, profile: PROFILE };
const noIntent = q.get('mockintent') === '0';
const noApprovals = q.get('mockapprovals') === '0';

const now = () => new Date().toISOString().slice(0, 19);
class Refuse extends Error {}
const need = (c, m) => { if (!c) throw new Refuse(m); };
const clone = o => JSON.parse(JSON.stringify(o));

// ---------------------------------------------------------------- learn
const L = { profile: clone(LEARN.profile), programme: clone(LEARN.programme), session: null };
const testOf = id => LEARN.catalog.tests.find(t => t.id === id);
const RUN_STAGES = ['moving to the start', 'running the test moves', 'recording', 'analysing the recording'];
function runTick(s) {
  if (!s || !s.run || s.run.state !== 'running') return s;
  const el = (Date.now() - s.run.t0) / 1000, r = s.run;
  r.elapsed_s = el; r.progress = Math.min(0.99, el / r.dur); r.eta_s = Math.max(0, r.dur - el);
  r.stage = RUN_STAGES[Math.min(RUN_STAGES.length - 1, Math.floor(r.progress * RUN_STAGES.length))];
  if (r.fail && el > r.dur * 0.6) { r.state = 'failed'; r.error = "need 'ends' per axis: the recording has no dial readings (mock failure)"; r.stage = 'failed'; return s; }
  if (el >= r.dur) {
    r.state = 'done'; r.progress = 1; r.eta_s = 0; r.stage = 'submitted';
    r.run_dir = `${now().slice(0, 10)}/runs/${now().slice(11, 19).replace(/:/g, '')}-${s.test_id}${r.mode === 'sim' ? '-sim' : ''}`;
    if (s.phase === 'real_run' || r.mode === 'sim') learn['POST session/submit']({ result: { run_dir: r.run_dir, mode: r.mode }, force: true });
  }
  return s;
}
function evalCheck(chk, observations) {
  const v = (observations || {})[chk.observe];
  if (v === undefined || v === null) return { status: 'pending', value: null, message: `waiting for ${chk.observe}` };
  const ok = chk.op === '==' ? v === chk.threshold : chk.op === '<=' ? v <= chk.threshold : chk.op === '>=' ? v >= chk.threshold
    : chk.op === 'between' ? v >= chk.threshold[0] && v <= chk.threshold[1] : true;
  return { status: ok ? 'pass' : 'fail', value: v, message: `${chk.observe} = ${JSON.stringify(v)} (${ok ? 'ok' : 'needs'} ${chk.op} ${JSON.stringify(chk.threshold)})` };
}
function learnTask(id, cancel) {
  const s = L.session, r = s && s.run;
  if (!r || r.task !== id) return undefined;
  if (cancel && r.state === 'running') { r.state = 'cancelled'; r.stage = 'cancelled'; }
  runTick(s);
  return { id, kind: 'learn-run', state: r.state, progress: r.progress, stage: r.stage, eta_s: r.eta_s, elapsed_s: r.elapsed_s, error: r.error || null, result: r.run_dir ? { run_dir: r.run_dir } : null };
}
const learn = {
  'GET machines': () => ({ machines: LEARN.machines }),
  'GET profile': () => L.profile,
  'GET catalog': () => LEARN.catalog,
  'GET programme': () => ({ ...L.programme, session: L.session }),
  'GET session': () => ({ session: runTick(L.session) }),
  'GET observations': () => {
    const age = L.session ? (Date.now() - Date.parse(L.session.started)) / 1000 : 99;
    return { at: now(), observations: { state: 'Idle', homed: true, work_zero_set: true, setup_in_keep_out: false, dial_conf: age < 4 ? 0.8 : 1.62, gauge_readable: age >= 4, mic_peak: 0.42, mic_clipping: false },
      sources: { dial_conf: 'camera dial lock', gauge_readable: 'camera gauge read', setup_in_keep_out: 'tool vs the machine keep-out zones', work_zero_set: 'status' } };
  },
  'GET runs': () => ({ runs: [{ dir: '2026-12-19/runs/141502-lost-motion-y', at: '2026-12-19 14:15', test: 'lost-motion-y' }, { dir: '2026-12-18/runs/101500-travel-check', at: '2026-12-18 10:15', test: 'travel-check' }] }),
  'POST session/run': b => {
    const s = L.session; need(s && ['sim', 'approval', 'real_run'].includes(s.phase), `nothing to run in phase ${s ? s.phase : 'none'}`);
    need(['sim', 'real'].includes(b.mode), 'mode must be sim or real');
    if (b.mode === 'real') { need(s.phase === 'real_run', 'a real run needs the approval first'); need(b.by && String(b.by).trim(), 'a person must start the real run (by=...)'); }
    const fail = q.get('mockrunfail') === '1' && !L.failedOnce;
    if (fail) L.failedOnce = true;
    s.run = { mode: b.mode, state: 'running', t0: Date.now(), dur: b.mode === 'sim' ? 3 : 5, fail, by: b.by || null, progress: 0, stage: 'starting', task: `lr${Date.now() % 100000}` };
    // the server's contract (fix1-backend): 202 {task}; progress comes from GET .../tasks/<id>
    return { task: s.run.task, state: 'running', planned_s: s.run.dur };
  },
  'GET history': () => ({ history: [] }),
  'GET proposals': () => { need(L.session && L.session.phase === 'review', 'no session under review'); return { proposals: L.session.proposals }; },
  'POST session/start': b => {
    L.failedOnce = false;
    need(!L.session || ['done', 'aborted', 'failed'].includes(L.session.phase), 'a session is already open: finish or abort it first');
    const t = testOf(b.test_id);
    need(t, `unknown test ${b.test_id}`);
    L.session = { id: Math.random().toString(16).slice(2, 14), test_id: t.id, phase: t.equipment.length ? 'equipment' : 'setup', started: now(),
      equipment: Object.fromEntries(t.equipment.map(e => [e.id, false])),
      steps: t.setup.map(st => ({ status: st.check ? 'pending' : 'todo', value: null, by: null, at: null, message: '' })), context: {}, sim: null, approval: null, result: null, proposals: null, decision: null };
    return L.session;
  },
  'POST session/confirm': b => {
    const s = L.session; need(s, 'no session');
    const t = testOf(s.test_id);
    if (s.phase === 'equipment') {
      need(b.item in s.equipment, `${b.item} is not on this test's equipment list`);
      s.equipment[b.item] = true;
      if (Object.values(s.equipment).every(Boolean)) s.phase = 'setup';
      return s;
    }
    need(s.phase === 'setup', `nothing to confirm in phase ${s.phase}`);
    const i = b.item ?? s.steps.findIndex(x => x.status !== 'pass');
    const chk = t.setup[i].check;
    need(!(chk && chk.kind === 'auto'), `step ${i} is checked by the machine (${chk && chk.observe}); it cannot be confirmed by hand`);
    need(b.by && String(b.by).trim(), 'say who confirms it (by=...)');
    if (chk && chk.kind === 'measure') {
      const v = Number(b.value);
      const o = evalCheck(chk, { [chk.observe]: v });
      s.steps[i] = { ...s.steps[i], ...o, by: b.by, at: now() };
      if (o.status === 'pass') s.context[chk.observe] = v;
    } else s.steps[i] = { ...s.steps[i], status: 'pass', by: b.by, at: now(), message: 'done' };
    if (s.steps.every(x => x.status === 'pass')) s.phase = 'sim';
    return s;
  },
  'POST session/step': b => {
    const s = L.session; need(s, 'no session');
    const t = testOf(s.test_id);
    if (s.phase === 'setup') {
      t.setup.forEach((st, i) => { if (st.check && st.check.kind === 'auto') { const o = evalCheck(st.check, b.observations); s.steps[i] = { ...s.steps[i], ...o, by: o.status !== 'pending' ? 'machine' : null, at: now() }; } });
      if (s.steps.every(x => x.status === 'pass')) s.phase = 'sim';
    } else if (s.phase === 'sim') {
      s.sim = { ok: true, at: now(), full_sim: t.sim_ok, note: 'plan check (mock): moves inside the homed box, keep-out zones clear', est_s: t.minutes * 60 };
      s.phase = 'approval';
    } else throw new Refuse(`step does nothing in phase ${s.phase}`);
    return s;
  },
  'POST session/approve': b => {
    const s = L.session; need(s && s.phase === 'approval', `cannot approve in phase ${s ? s.phase : 'none'} (setup and sim must pass first)`);
    need(b.by && String(b.by).trim(), 'type your name to approve the real run');
    s.approval = { by: b.by, at: now() }; s.phase = 'real_run';
    return s;
  },
  'POST session/submit': b => {
    const s = L.session; need(s && (s.phase === 'real_run' || (b.force && s.phase !== 'review')), 'no approved real run to submit a result for');
    need(b.result && b.result.run_dir, 'which run folder? (the recording of the real run)');
    const t = testOf(s.test_id);
    s.result = b.result;
    s.proposals = t.measures.slice(0, 3).map((k, i) => {
      const before = L.profile.params[k] || { value: null, unit: '', confidence: 'default' };
      const v = before.value == null ? 1 : Math.round(before.value * (1 + (i % 2 ? -0.031 : 0.018)) * 100) / 100;
      return { key: k, before, after: { ...before, value: v, confidence: 'measured', sigma: Math.abs(v) * 0.01, source: `${b.result.run_dir} (mock analysis)`, date: now().slice(0, 10) }, note: 'mock analysis', changes_value: v !== before.value, raises_confidence: before.confidence !== 'measured' };
    });
    s.phase = 'review';
    return s;
  },
  'POST session/abort': b => { need(L.session, 'no session'); L.session = { ...L.session, phase: 'aborted', abort_reason: b.reason || '' }; return L.session; },
  'POST accept': b => {
    const s = L.session; need(s && s.phase === 'review', 'nothing to accept');
    const chosen = s.proposals.filter(p => !b.keys || b.keys.includes(p.key));
    for (const p of chosen) L.profile.params[p.key] = p.after;
    s.decision = { accepted: chosen.map(p => p.key), by: b.by || 'user', at: now() };
    L.programme.tests[s.test_id] = { status: 'done', date: now().slice(0, 10), session: s.id };
    L.programme.coverage.keys = Object.fromEntries(Object.entries(L.programme.coverage.keys).map(([k, v]) => [k, chosen.some(p => p.key === k) ? { ...v, confidence: 'measured', has_value: true } : v]));
    s.phase = 'done';
    return s;
  },
  'POST reject': b => { const s = L.session; need(s && s.phase === 'review', 'nothing to reject'); s.decision = { accepted: [], rejected_by: b.by || 'user', at: now() }; s.phase = 'done'; return s; },
  'POST equipment': b => { L.programme.equipment_owned = b.owned || []; return { equipment_owned: L.programme.equipment_owned }; },
  'POST select': b => ({ selected: b.machine }),
};

// ---------------------------------------------------------------- intent
// Contract (fix1-backend): async tasks with progress / stage / eta_s, pins, kinds profile / face /
// engrave / vcarve / chamfer, priority time | balanced | accuracy. The geometry of the recorded
// fixture stands in for every kind (labelled mock); pins overwrite the chosen point.
const KIND_TO_FIX = { pocket: 'pocket1', bore: 'hole1', slot: 'slot1', profile: 'pocket1', face: 'pocket1', engrave: 'slot1', vcarve: 'slot1', chamfer: 'slot1' };
const PRI = ['time', 'balanced', 'accuracy'];
function solveFor(spec) {
  need(spec && Array.isArray(spec.features), 'job_spec needs features');
  const fixF = SOLVE.features;
  const features = {}, choices = {};
  for (const f of spec.features) {
    need(KIND_TO_FIX[f.kind], `${f.id}: kind ${f.kind} not in ${Object.keys(KIND_TO_FIX).join(', ')}`);
    need(!f.intent || !f.intent.priority || PRI.includes(f.intent.priority), `priority ${f.intent && f.intent.priority} not in ${PRI.join(', ')}`);
    const src = clone(fixF[KIND_TO_FIX[f.kind]]);
    if (f.pin && Object.keys(f.pin).length) {
      const p = f.pin;
      src.chosen = { ...src.chosen, tool: p.tool ?? src.chosen.tool, dial: p.dial ?? src.chosen.dial, ap_mm: p.ap ?? src.chosen.ap_mm, ae_frac: p.ae ?? src.chosen.ae_frac, strategy: p.strategy ?? src.chosen.strategy, ...(p.feed ? { feed_clear: p.feed } : {}) };
      src.binding = 'pin'; src.pinned = { ...p };
    }
    src.heights = f.heights || null; src.linking = f.linking || null;
    features[f.id] = { ...src, id: f.id };
    choices[f.id] = src.chosen;
  }
  const back = Object.fromEntries(spec.features.map(f => [KIND_TO_FIX[f.kind], f.id]));
  const jobs = SOLVE.jobs.map(j => ({ ...j, segments: j.segments.map(sg => ({ ...sg, feature: back[sg.feature] || sg.feature, op: back[sg.op] || sg.op })) }));
  return { ...clone(SOLVE), job_spec: spec, features, choices, jobs, mock: true, solve_id: Math.random().toString(16).slice(2, 10) };
}
function optimizeFor(spec) {
  const out = clone(OPT);
  const feats = {};
  for (const f of spec.features || []) {
    const src = OPT.features[KIND_TO_FIX[f.kind]];
    if (!src) continue;
    const c = clone(src);
    c.frontier = c.frontier.map(p => ({ ...p, pins: { tool: p.tool, dial: p.dial, ap: p.ap_mm, ae: p.ae_frac, strategy: p.strategy, feed: p.feed_clear } }));
    if (c.chosen) c.chosen.pins = { tool: c.chosen.tool, dial: c.chosen.dial, ap: c.chosen.ap_mm, ae: c.chosen.ae_frac, strategy: c.chosen.strategy, feed: c.chosen.feed_clear };
    feats[f.id] = c;
  }
  return { ...out, features: feats, mock: true };
}
function emitFor(b) {
  need(b.plan && b.plan.job_spec, 'plan must be the dict solve() returned');
  need(/^[a-z0-9-]+$/.test(String(b.name || '')), 'name must be lowercase letters, digits and dashes');
  return { reused_plan: true, jobs: (b.plan.jobs || []).map(j => ({ name: j.name, tool: j.tool, dials: j.dials, dir: `jobs/${now().slice(0, 10)}/${b.name}/T${j.tool} (mock: nothing written)`, nc: 'job.nc', dfm_ok: true, dfm_text: 'DFM: OK (mock)' })) };
}
// tasks: a fake clock walks through stages; ?mockslow=N makes solve take N seconds
const TASKS = new Map();
const STAGES = { solve: ['reading the profile', 'sweeping candidates', 'planning toolpaths', 'explaining segments'], optimize: ['building the grid', 'evaluating the model', 'finding the frontier'], emit: ['re-using the solved plan', 'writing job files', 'DFM checks'] };
const DUR = { solve: +(q.get('mockslow') || 3), optimize: 1.5, emit: 1.2 };
function startTask(kind, fn) {
  const id = `t${Math.random().toString(16).slice(2, 10)}`;
  TASKS.set(id, { id, kind, t0: performance.now(), dur: DUR[kind] || 2, fn, state: 'running', result: null, error: null });
  return { task: id };
}
function taskState(id) {
  const t = TASKS.get(id);
  need(t, `no task ${id}`);
  const el = (performance.now() - t.t0) / 1000;
  if (t.state === 'running' && el >= t.dur) {
    try { t.result = t.fn(); t.state = 'done'; } catch (e) { t.state = 'error'; t.error = String(e.message || e); }
  }
  const prog = t.state === 'running' ? Math.min(0.99, el / t.dur) : 1;
  const st = STAGES[t.kind] || ['working'];
  return { id, kind: t.kind, state: t.state, progress: prog, stage: t.state === 'running' ? st[Math.min(st.length - 1, Math.floor(prog * st.length))] : t.state, eta_s: t.state === 'running' ? Math.max(0, t.dur - el) : 0, elapsed_s: el, msg: '', ...(t.state === 'done' ? { result: t.result } : {}), ...(t.error ? { error: t.error } : {}) };
}
const intentTask = (kind, fn) => b => (b.async ? startTask(kind, () => fn(b)) : fn(b));
const intent = {
  'GET profile': () => L.profile,
  'POST solve': intentTask('solve', b => solveFor(b.job_spec || b)),
  'POST optimize': intentTask('optimize', b => optimizeFor(b.job_spec || b)),
  'POST emit': intentTask('emit', emitFor),
};
function intentRoute(method, sub, body) {
  const m = /^tasks\/([^/]+)(\/cancel)?$/.exec(sub);
  if (m && method === 'GET' && !m[2]) return taskState(m[1]);
  if (m && method === 'POST' && m[2]) { const t = TASKS.get(m[1]); need(t, 'no such task'); if (t.state === 'running') t.state = 'cancelled'; return { id: t.id, state: t.state }; }
  return (intent[`${method} ${sub}`] || (() => undefined))(body);
}

// ---------------------------------------------------------------- CAM documents + tool library
const DOCS = new Map();
function camDocs(method, p, body) {
  if (p === '/api/cam/docs' && method === 'GET') return { docs: [...DOCS.values()].map(d => ({ name: d.name, title: d.doc.name, saved: d.saved, setups: d.doc.setups.length })) };
  const m = /^\/api\/cam\/docs\/([a-z0-9-]+)$/.exec(p);
  if (!m) return undefined;
  if (method === 'GET') { const d = DOCS.get(m[1]); need(d, `no document ${m[1]}`); return { name: m[1], saved: d.saved, doc: d.doc }; }
  if (method === 'PUT') { need(body && (body.doc || body).setups, 'doc must be a Studio document'); const saved = now(); DOCS.set(m[1], { name: m[1], saved, doc: body.doc || body }); return { name: m[1], saved }; }
  if (method === 'DELETE') { DOCS.delete(m[1]); return { deleted: m[1] }; }
  return undefined;
}
const TOOL_LIB = { tools: [
  { key: '102', label: '1/8" 2-flute flat', dia: 3.175, flutes: 2, stickout: 12, kind: 'flat' },
  { key: '201', label: '1/4" 3-flute flat', dia: 6.35, flutes: 3, stickout: 19, kind: 'flat' },
  { key: '112', label: '1/16" 2-flute flat', dia: 1.5875, flutes: 2, stickout: 6, kind: 'flat' },
  { key: '301', label: '90° V-bit 1/4"', dia: 6.35, flutes: 2, stickout: 15, kind: 'vbit', angle: 90 },
] };

// ---------------------------------------------------------------- approvals
const A = { list: noApprovals ? null : [{
  id: 'apv-1', action: 'move.run', command_id: 'cmd-7f3a', status: 'pending', title: 'Demo: Square 40 mm at Z −30',
  summary: ['Rectangle at Z −20 around the saved area corners', '4 moves, ~31 s at 1000 mm/min', 'Inside the homed box; keep-out zones clear'],
  requested_by: 'agent: shop-assistant', reason: 'Check the clamps clear the toolpath before the real cut', params: { id: 'square' }, preview: { kind: 'demo', path: [[-300, -120, -30, 0], [-260, -120, -30, 1000], [-260, -80, -30, 1000], [-300, -80, -30, 1000], [-300, -120, -30, 1000]], est_s: 31, max_feed: 1000, spindle: false },
  needs_confirm: false, confirm_text: '', checklist: [{ id: 'connected', label: 'Machine connected', ok: true }, { id: 'homed', label: 'Homed (box and keep-out zones enforced)', ok: true }, { id: 'watchdog', label: 'Watchdog armed (no trip)', ok: true }, { id: 'keep_out', label: 'Path inside the allowed region', ok: true }],
  created_at: now(), expires_in_s: 300, binding: 'human approval', decided_by: null,
}] };
function approvalsRoute(method, path, body) {
  need(A.list, null);
  if (method === 'GET' && path === '/api/approvals') return { version: 1, approvals: A.list.filter(a => a.status === 'pending') };
  const m = /^\/api\/approvals\/([^/]+)\/(approve|deny)$/.exec(path);
  if (method === 'POST' && m) {
    const a = A.list.find(x => x.id === m[1]);
    need(a && a.status === 'pending', 'no such pending request');
    if (m[2] === 'approve' && a.needs_confirm) need(body.confirm === true, 'tick the confirmation first');
    a.status = m[2] === 'approve' ? 'approved' : 'denied';
    a.decided_by = 'you (mock)';
    return { ok: true, approval: a };
  }
  return undefined;
}


// ---------------------------------------------------------------- Studio settings, machine page, guide
// The mock user has finished first run with the learn fixture's machine; the assistant is off.
const M0 = LEARN.machines[0];
const S = { version: 1, first_run_done: true, goals: ['aluminium'], machines: [{ id: M0.id, name: `${M0.name} (mock)`, kind: M0.kind, connection: { kind: 'this-server' } }],
  active_machine: M0.id, equipment: [], tools: [], assistant: { enabled: false, require_token: true, token: null }, recent_jobs: [], open_jobs: [] };
const GUIDE = new Map();
let PROBE = { kind: 'none', thickness_mm: null, location_mpos: null };
const ageOf = d => Math.max(0, Math.round((Date.now() - Date.parse(d)) / 864e5));
function studioRoute(method, p, body) {
  if (p === '/api/studio/settings') {
    if (method === 'POST') { const a = body.assistant ? { ...S.assistant, ...body.assistant } : S.assistant; Object.assign(S, body, { assistant: a.enabled && !a.token ? { ...a, token: 'mock-token' } : a }); }
    return clone(S);
  }
  if (p === '/api/studio/capabilities') return { step_import: false, sim: true, mock: true };
  if (p === '/api/assistant') return { ...clone(S.assistant), agents: [], url: location.origin, tools_dir: '<repo>/tools', sim: true };
  if (p === '/api/discover') return { serial: [], this_server: { sim: true, machine: { id: M0.id, name: M0.name }, connected: false }, network: { mdns: false }, platform: 'mock' };
  // the probe entry (studioapi/probe.py): recorded only; the mock keeps it in memory
  if (/^\/api\/studio\/machines\/[^/]+\/probe$/.test(p)) {
    if (method === 'PUT' || method === 'POST') PROBE = { ...PROBE, ...body };
    const th = PROBE.thickness_mm;
    const ifOn = PROBE.kind === 'touch-plate' ? `If enabled: probe down onto the plate (bounded G38.2), then set work Z to its thickness${th ? ` (${th} mm)` : ' (its thickness is not set yet)'}. Clip the lead to the tool first.`
      : PROBE.kind === 'bitsetter' ? 'If enabled: after each tool change, probe down on the BitSetter (bounded G38.2) to measure the new tool. A missed trip stops at the bound.'
        : 'No probe or tool setter is recorded for this machine.';
    return { ...clone(PROBE), kinds: ['none', 'bitsetter', 'touch-plate'], moves_enabled: false,
      why_off: 'Probing is off in this version of Studio: it never sends probe moves (G38.2), whatever this entry says. Zero Z by paper or Zero in Control meanwhile.', if_enabled: ifOn };
  }
  const pg = /^\/api\/studio\/machines\/([^/]+)\/page$/.exec(p);
  if (pg) {
    const params = Object.entries(L.profile.params).map(([key, v]) => ({ key, ...v, age_days: ageOf(v.date) }));
    const tests = (L.programme.recommended || []).slice(0, 6).map(r => { const t = testOf(r.id) || {}; return { id: r.id, title: t.title, why: t.why, minutes: t.minutes, cuts_metal: t.cuts_metal, blocked_by: r.blocked_by || [], for_goals: [], missing_equipment: [] }; });
    return { capabilities: { id: M0.id, name: M0.name, kind: M0.kind, controller: M0.controller, params, coverage: L.programme.coverage }, next: { tests, coverage: L.programme.coverage }, history: [] };
  }
  const g = /^\/api\/guide\/([^/]+)(\/post)?$/.exec(p);
  if (g) {
    const list = GUIDE.get(g[1]) || [];
    if (method === 'POST' && g[2]) { const e = { id: list.length + 1, t: Date.now() / 1000, from: 'user', kind: 'message', text: body.text, answer_to: body.answer_to }; GUIDE.set(g[1], [...list, e]); return e; }
    return { job: g[1], entries: list, last: list.length, agents: [] };
  }
  return undefined;
}
// ---------------------------------------------------------------- fetch wrapper (over the twin mock's)
const inner = window.fetch;
window.fetch = async (input, init = {}) => {
  const url = new URL(typeof input === 'string' ? input : input.url, location.href);
  const p = url.pathname;
  const method = (init.method || 'GET').toUpperCase();
  if (p === '/api/agent') {
    if (noApprovals) return new Response(JSON.stringify({ error: 'not found (mock: agentapi off)' }), { status: 404, headers: { 'Content-Type': 'application/json' } });
    return new Response(JSON.stringify({ api_version: 1, namespaces: { learn: true, intent: !noIntent && !!SOLVE }, mock: true }), { status: 200, headers: { 'Content-Type': 'application/json' } });
  }
  const fam = p.startsWith('/api/learn/') ? 'learn' : p.startsWith('/api/intent/') ? 'intent' : p.startsWith('/api/approvals') ? 'approvals' : p.startsWith('/api/cam/') ? 'cam' : p === '/api/tools' ? 'tools' : (p.startsWith('/api/studio/') || p === '/api/assistant' || p === '/api/discover' || p.startsWith('/api/guide/')) ? 'studio' : null;
  if (!fam) return inner(input, init);
  const reply = (code, obj) => new Response(JSON.stringify(obj), { status: code, headers: { 'Content-Type': 'application/json' } });
  await new Promise(r => setTimeout(r, fam === 'intent' ? 60 : 20));
  let body = {};
  try { body = init.body ? JSON.parse(init.body) : {}; } catch { return reply(400, { error: 'bad json' }); }
  try {
    let out;
    if (fam === 'approvals') { if (!A.list) return reply(404, { error: 'not found (mock: approvals off)' }); out = approvalsRoute(method, p, body); }
    else if (fam === 'intent') { if (noIntent || !SOLVE) return reply(404, { error: 'not found (mock: intent off)' }); out = intentRoute(method, p.slice(12), body); }
    else if (fam === 'cam') { if (q.get('mockdocs') === '0') return reply(404, { error: 'not found (mock: docs off)' }); out = camDocs(method, p, body); }
    else if (fam === 'tools') out = TOOL_LIB;
    else if (fam === 'studio') out = studioRoute(method, p, body);
    else {
      const parts = p.slice(11).split('/');
      const sub = ['machines', 'catalog'].includes(parts[0]) ? parts[0] : parts.slice(1).join('/');
      const key = { state: 'programme', proposal: 'proposals' }[sub] || sub;
      if (parts[1] === 'tasks' && parts[2]) out = learnTask(parts[2], parts[3] === 'cancel');
      else out = (learn[`${method} ${key}`] || (() => undefined))(body);
    }
    return out === undefined ? reply(404, { error: `not found (mock): ${method} ${p}` }) : reply(200, out);
  } catch (e) {
    return reply(e instanceof Refuse ? 409 : 500, { error: String(e.message || e) });
  }
};
window.__studioMock = { L, A, TASKS, DOCS };
console.info('[studio] mock backend active (learn, intent, approvals)');
