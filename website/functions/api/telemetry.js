// Tester telemetry from the OtterCNC app (tools/studioapi/telemetry.py). The app sends only after
// the tester agrees; this endpoint checks every batch against the known event kinds, caps its size,
// refuses anything else whole (the app logs the refusal and drops the batch), and stores to D1.
// Tables: website/schema.sql (installs, intake, tester_events, profiles, outcomes). No IP is stored.
export const MAX_BODY = 256 * 1024;
export const MAX_EVENTS = 200;
export const MAX_EVENT = 64 * 1024;

const USAGE = new Set(["app_open", "tab", "first_run_step", "first_run_done", "add_machine_step", "configure_step", "plan_view", "plan_step", "learn_start", "job_new", "settings_open"]);
const INTAKE = {
  role: ["hobbyist", "machinist", "engineer", "student"],
  experience: ["new", "1-5", "5-15", "15+"],
  machine_type: ["router", "mill", "lathe", "other"],
  controller: ["grbl", "grblhal", "fluidnc", "linuxcnc", "haas", "fanuc", "siemens", "mach", "centroid", "other", "unknown"],
  probing: ["probe", "tool_setter", "none"],
  materials: ["wood", "plastic", "aluminium", "brass", "steel", "stainless", "titanium", "composite"],
  instruments: ["calipers", "micrometer", "dial_indicator", "test_indicator", "height_gauge", "pin_gauges",
    "gauge_blocks", "block_123", "bore_gauge", "steel_rule_300", "surface_plate", "square",
    "spindle_probe", "touch_plate", "tool_sensor", "edge_finder",
    "camera", "usb_microscope", "microphone", "force_gauge"],
};
// these lists are tools/studioapi/tester.py's (ROLES ... INSTRUMENTS); website/test checks they match
const CONFIDENCE = new Set(["measured", "estimated", "default"]);
const INSTALL_RE = /^[A-Za-z0-9_-]{16,64}$/;
const EID_RE = /^[A-Za-z0-9_-]{6,40}$/;
const MACHINE_RE = /^m-[a-f0-9]{12}$/;
const WORD_RE = /^[a-z0-9][a-z0-9_.-]{0,63}$/;
const B64_RE = /^[A-Za-z0-9+/]*={0,2}$/;
export const MAX_CAPTURE_PART = 46000;   // base64 characters per control_capture event
export const MAX_CAPTURE_PARTS = 40;

class Bad extends Error {}
const fail = (msg) => { throw new Bad(msg); };
const isObj = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
const isNum = (v) => typeof v === "number" && Number.isFinite(v);
const optNum = (v, name) => (v == null || isNum(v) ? (v ?? null) : fail(`${name}: a number`));
const str = (v, name, max, { opt = true } = {}) =>
  v == null && opt ? null : typeof v === "string" && v.length <= max ? v : fail(`${name}: text up to ${max}`);
const word = (v, name, { opt = false } = {}) =>
  v == null && opt ? null : typeof v === "string" && WORD_RE.test(v) ? v : fail(`${name}: a short lowercase word`);
const value = (v, name) =>
  v == null || isNum(v) || (Array.isArray(v) && v.length <= 64 && v.every((x) => x == null || isNum(x))) ? (v ?? null) : fail(`${name}: a number or list of numbers`);
const conf = (v, name) => (v == null || CONFIDENCE.has(v) ? (v ?? null) : fail(`${name}: measured, estimated or default`));
const machine = (v) => (typeof v === "string" && MACHINE_RE.test(v) ? v : fail("machine: m- and 12 hex digits"));

function only(e, keys) {
  const extra = Object.keys(e).filter((k) => !keys.includes(k));
  if (extra.length) fail(`${e.kind}: unknown field ${extra[0]}`);
}

const COMMON = ["id", "kind", "ts"];
export { INTAKE };
export const KINDS = {
  usage(e) {
    only(e, [...COMMON, "name", "detail"]);
    if (!USAGE.has(e.name)) fail("usage: unknown name");
    return { name: e.name, detail: word(e.detail, "detail", { opt: true }) };
  },
  intake(e) {
    only(e, [...COMMON, "answers"]);
    const a = isObj(e.answers) ? e.answers : fail("intake: answers");
    const out = {};
    for (const [k, v] of Object.entries(a)) {
      if (v == null) { out[k] = null; continue; }
      if (k === "probing" || k === "materials" || k === "instruments") {
        if (!Array.isArray(v) || v.length > INTAKE[k].length || !v.every((x) => INTAKE[k].includes(x))) fail(`intake: ${k}`);
        out[k] = v;
      } else if (INTAKE[k]) {
        if (!INTAKE[k].includes(v)) fail(`intake: ${k}`);
        out[k] = v;
      } else if (k === "tolerance_mm") {
        if (!isNum(v) || v < 0.001 || v > 5) fail("intake: tolerance_mm");
        out[k] = v;
      } else if (k === "problem") out[k] = str(v, "intake: problem", 600);
      else if (k === "controller_other") out[k] = str(v, "intake: controller_other", 60);
      else if (k === "machine_model") out[k] = str(v, "intake: machine_model", 60);
      else if (k === "tolerance_unsure") out[k] = typeof v === "boolean" ? v : fail("intake: tolerance_unsure");
      else fail(`intake: unknown answer ${k}`);
    }
    return { answers: out };
  },
  profile(e) {
    only(e, [...COMMON, "machine", "schema_version", "sha", "measured", "total", "profile"]);
    const p = isObj(e.profile) ? e.profile : fail("profile: the snapshot");
    if (!isObj(p.params)) fail("profile: params");
    if (p.name !== undefined || p.id !== undefined) fail("profile: name and id stay on the computer");
    const sv = e.schema_version;
    if (!(sv == null || (Number.isInteger(sv) && sv >= 0) || (typeof sv === "string" && sv.length <= 20))) fail("profile: schema_version");
    if (typeof e.sha !== "string" || !/^[a-f0-9]{8,64}$/.test(e.sha)) fail("profile: sha");
    return {
      machine: machine(e.machine), schema_version: sv == null ? null : String(sv), sha: e.sha,
      measured: Number.isInteger(e.measured) ? e.measured : null, total: Number.isInteger(e.total) ? e.total : null,
      machine_kind: str(p.kind, "profile: kind", 20), controller: str(p.controller, "profile: controller", 80), profile: p,
    };
  },
  calibration(e) {
    only(e, [...COMMON, "machine", "key", "unit", "before", "before_confidence", "after", "confidence", "sigma", "test", "session", "at"]);
    return {
      machine: machine(e.machine), key: word(e.key, "calibration: key"), unit: str(e.unit, "unit", 16),
      before: value(e.before, "before"), before_confidence: conf(e.before_confidence, "before_confidence"),
      after: value(e.after, "after"), confidence: conf(e.confidence, "confidence"), sigma: optNum(e.sigma, "sigma"),
      test: word(e.test, "test", { opt: true }), session: str(e.session, "session", 40), at: str(e.at, "at", 19),
    };
  },
  learn(e) {
    only(e, [...COMMON, "machine", "test", "phase", "started", "ended", "error"]);
    return {
      machine: machine(e.machine), test: word(e.test, "learn: test"), phase: word(e.phase, "learn: phase"),
      started: str(e.started, "started", 19), ended: str(e.ended, "ended", 19), error: str(e.error, "error", 300),
    };
  },
  control_capture(e) {
    only(e, [...COMMON, "machine", "capture", "source", "taken", "bytes", "sha", "encoding", "part", "parts", "data"]);
    if (e.encoding !== "gzip+base64") fail("control_capture: encoding gzip+base64");
    if (typeof e.data !== "string" || e.data.length > MAX_CAPTURE_PART || !B64_RE.test(e.data)) fail("control_capture: data");
    if (!Number.isInteger(e.parts) || e.parts < 1 || e.parts > MAX_CAPTURE_PARTS) fail("control_capture: parts");
    if (!Number.isInteger(e.part) || e.part < 1 || e.part > e.parts) fail("control_capture: part");
    if (!Number.isInteger(e.bytes) || e.bytes < 0 || e.bytes > 8e6) fail("control_capture: bytes");
    if (typeof e.sha !== "string" || !/^[a-f0-9]{8,64}$/.test(e.sha)) fail("control_capture: sha");
    if (typeof e.capture !== "string" || !/^[A-Za-z0-9_.-]{1,40}$/.test(e.capture)) fail("control_capture: capture");
    return { machine: machine(e.machine), capture: e.capture, source: word(e.source, "control_capture: source"),
      taken: str(e.taken, "taken", 19), bytes: e.bytes, sha: e.sha, part: e.part, parts: e.parts, data: e.data };
  },
  outcome(e) {
    only(e, [...COMMON, "machine", "at", "features", "n", "in_tolerance"]);
    if (!Array.isArray(e.features) || e.features.length > 200) fail("outcome: features, up to 200");
    const features = e.features.map((f) => {
      if (!isObj(f)) fail("outcome: a feature");
      only({ ...f, kind: "outcome feature" }, ["kind", "what", "tolerance_mm", "predicted_error_mm", "error_mm", "ok"]);
      return { what: str(f.what, "what", 40), tolerance_mm: optNum(f.tolerance_mm, "tolerance_mm"),
        predicted_error_mm: optNum(f.predicted_error_mm, "predicted_error_mm"), error_mm: optNum(f.error_mm, "error_mm"),
        ok: f.ok == null ? null : typeof f.ok === "boolean" ? f.ok : fail("ok: true or false") };
    });
    return { machine: machine(e.machine), at: str(e.at, "at", 19), features, n: features.length,
      in_tolerance: features.filter((f) => f.ok).length };
  },
};

/** The batch checked and normalised, or {error}. now: ms. */
export function validate(body, now = Date.now()) {
  try {
    if (!isObj(body)) fail("body: a JSON object");
    if (body.v !== 1) fail("v: 1");
    if (typeof body.install !== "string" || !INSTALL_RE.test(body.install)) fail("install: the app's random id");
    const app = isObj(body.app) ? body.app : {};
    if (!Array.isArray(body.events) || !body.events.length || body.events.length > MAX_EVENTS) fail(`events: 1 to ${MAX_EVENTS}`);
    const seen = new Set();
    const events = body.events.map((e) => {
      if (!isObj(e)) fail("event: an object");
      if (!Object.hasOwn(KINDS, e.kind)) fail(`event kind ${String(e.kind).slice(0, 20)} is not known`);
      if (typeof e.id !== "string" || !EID_RE.test(e.id) || seen.has(e.id)) fail("event id");
      seen.add(e.id);
      if (!Number.isInteger(e.ts) || e.ts < 1.6e12 || e.ts > now + 86400000) fail("event ts");
      if (JSON.stringify(e).length > MAX_EVENT) fail("event too large");
      return { ...KINDS[e.kind](e), id: e.id, kind: e.kind, ts: e.ts };
    });
    return {
      install: body.install, events,
      app: { version: str(app.version, "app.version", 32), os: str(app.os, "app.os", 16),
        build: app.build === "tester" ? "tester" : "public", sim: app.sim === true },
    };
  } catch (err) {
    if (err instanceof Bad) return { error: err.message };
    throw err;
  }
}

/** Statements for one checked batch (run together with db.batch). */
export function statements(db, b, now, country = null) {
  const J = JSON.stringify;
  const out = [db.prepare(
    `INSERT INTO installs (install, first_seen, last_seen, app_version, os, build, sim, batches, events, country)
     VALUES (?,?,?,?,?,?,?,1,?,?)
     ON CONFLICT(install) DO UPDATE SET last_seen = excluded.last_seen, app_version = excluded.app_version,
       os = excluded.os, build = excluded.build, sim = excluded.sim, batches = batches + 1,
       events = events + excluded.events, country = COALESCE(excluded.country, country)`
  ).bind(b.install, now, now, b.app.version, b.app.os, b.app.build, b.app.sim ? 1 : 0, b.events.length, country)];
  for (const e of b.events) {
    if (e.kind === "intake") {
      const a = e.answers;
      out.push(db.prepare(
        `INSERT OR IGNORE INTO intake (install, eid, ts, role, experience, machine_type, controller, probing, materials,
           tolerance_mm, problem, answers) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)`
      ).bind(b.install, e.id, e.ts, a.role ?? null, a.experience ?? null, a.machine_type ?? null,
        a.controller === "other" && a.controller_other ? `other: ${a.controller_other}` : a.controller ?? null,
        a.probing ? J(a.probing) : null, a.materials ? J(a.materials) : null, a.tolerance_mm ?? null, a.problem ?? null, J(a)));
    } else if (e.kind === "profile") {
      out.push(db.prepare(
        `INSERT OR IGNORE INTO profiles (install, eid, machine, ts, schema_version, sha, kind, controller, measured, total, profile)
         VALUES (?,?,?,?,?,?,?,?,?,?,?)`
      ).bind(b.install, e.id, e.machine, e.ts, e.schema_version, e.sha, e.machine_kind, e.controller, e.measured, e.total, J(e.profile)));
    } else if (e.kind === "control_capture") {
      out.push(db.prepare(
        `INSERT OR IGNORE INTO captures (install, eid, machine, ts, capture, source, taken, bytes, sha, part, parts, data)
         VALUES (?,?,?,?,?,?,?,?,?,?,?,?)`
      ).bind(b.install, e.id, e.machine, e.ts, e.capture, e.source, e.taken, e.bytes, e.sha, e.part, e.parts, e.data));
    } else if (e.kind === "outcome") {
      out.push(db.prepare(
        `INSERT OR IGNORE INTO outcomes (install, eid, machine, ts, n, in_tolerance, features) VALUES (?,?,?,?,?,?,?)`
      ).bind(b.install, e.id, e.machine, e.ts, e.n, e.in_tolerance, J(e.features)));
    } else {
      const { id, kind, ts, ...data } = e;
      const name = kind === "usage" ? e.name : kind === "calibration" ? e.key : e.test;
      out.push(db.prepare(
        `INSERT OR IGNORE INTO tester_events (install, eid, ts, received, kind, name, machine, data) VALUES (?,?,?,?,?,?,?,?)`
      ).bind(b.install, id, ts, now, kind, name, e.machine ?? null, J(data)));
    }
  }
  return out;
}

const answer = (status, obj) => Response.json(obj, { status, headers: { "Cache-Control": "no-store" } });

export async function onRequestPost({ request, env }) {
  const declared = Number(request.headers.get("content-length") || 0);
  if (declared > MAX_BODY) return answer(413, { ok: false, error: `batch over ${MAX_BODY} bytes` });
  const raw = await request.text();
  if (new TextEncoder().encode(raw).length > MAX_BODY) return answer(413, { ok: false, error: `batch over ${MAX_BODY} bytes` });
  let body;
  try { body = JSON.parse(raw); } catch { return answer(400, { ok: false, error: "not JSON" }); }
  const now = Date.now();
  const b = validate(body, now);
  if (b.error) return answer(400, { ok: false, error: b.error });
  await env.DB.batch(statements(env.DB, b, now, (request.cf && request.cf.country) || null));
  return answer(200, { ok: true, stored: b.events.length });
}

export const onRequest = () => new Response("POST only", { status: 405 });
