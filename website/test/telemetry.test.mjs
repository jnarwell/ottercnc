// /api/telemetry: schema checks, caps, refusals, and storage into the real schema (fake D1).
import { test } from "node:test";
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { FakeD1 } from "./fake_d1.mjs";
import { onRequestPost, validate, MAX_BODY, MAX_EVENTS } from "../functions/api/telemetry.js";

const SCHEMA = fileURLToPath(new URL("../schema.sql", import.meta.url));
const NOW = Date.UTC(2026, 11, 21);
const M = "m-0123456789ab";
let n = 0;
const ev = (kind, data) => ({ id: `e${(++n).toString(16).padStart(8, "0")}`, kind, ts: NOW - 1000, ...data });

function batch(events, extra = {}) {
  return { v: 1, install: "Abc_def-0123456789xyz", sent_at: NOW, app: { version: "0.2.0", os: "darwin", build: "tester", sim: false }, events, ...extra };
}
const good = () => [
  ev("usage", { name: "tab", detail: "machines" }),
  ev("intake", { answers: { role: "machinist", experience: "15+", machine_type: "mill", controller: "haas", controller_other: null,
    probing: ["probe"], materials: ["aluminium", "steel"], tolerance_mm: 0.01, problem: "Bores drift as it warms up" } }),
  ev("profile", { machine: M, schema_version: 2, sha: "e59a74da572f36eb", measured: 3, total: 43,
    profile: { kind: "mill", controller: "Haas NGC", params: { travel_x_mm: { value: 762, unit: "mm", confidence: "measured" } } } }),
  ev("calibration", { machine: M, key: "lost_motion_x_mm", unit: "mm", before: 0.1, before_confidence: "default", after: 0.042,
    confidence: "measured", sigma: 0.003, test: "lost-motion-x", session: "s1", at: "2026-12-20T10:00:00" }),
  ev("learn", { machine: M, test: "lost-motion-x", phase: "done", started: "2026-12-20T09:40:00", ended: "2026-12-20T10:00:00" }),
  ev("outcome", { machine: M, at: "2026-12-20T11:00:00", n: 1, in_tolerance: 1,
    features: [{ what: "bore", tolerance_mm: 0.02, predicted_error_mm: 0.01, error_mm: 0.012, ok: true }] }),
];

function post(db, body, raw) {
  const text = raw ?? JSON.stringify(body);
  const request = new Request("https://www.ottercnc.org/api/telemetry", { method: "POST", body: text, headers: { "content-type": "application/json" } });
  return onRequestPost({ request, env: { DB: db } });
}

test("a good batch is stored in every table, and a resent batch is not stored twice", async () => {
  const db = new FakeD1(SCHEMA);
  const body = batch(good());
  const r = await post(db, body);
  assert.equal(r.status, 200);
  assert.deepEqual(await r.json(), { ok: true, stored: 6 });
  await post(db, body);
  const inst = db.rows("SELECT * FROM installs")[0];
  assert.equal(inst.batches, 2); assert.equal(inst.build, "tester"); assert.equal(inst.app_version, "0.2.0");
  const intake = db.rows("SELECT * FROM intake");
  assert.equal(intake.length, 1); assert.equal(intake[0].controller, "haas"); assert.equal(intake[0].tolerance_mm, 0.01);
  const prof = db.rows("SELECT * FROM profiles");
  assert.equal(prof.length, 1); assert.equal(prof[0].schema_version, "2"); assert.equal(JSON.parse(prof[0].profile).params.travel_x_mm.value, 762);
  assert.equal(db.rows("SELECT * FROM outcomes")[0].in_tolerance, 1);
  const evs = db.rows("SELECT kind, name FROM tester_events ORDER BY id");
  assert.deepEqual(evs.map((e) => [e.kind, e.name]), [["usage", "tab"], ["calibration", "lost_motion_x_mm"], ["learn", "lost-motion-x"]]);
});

test("unknown event kinds, unknown fields and names refuse the whole batch", async () => {
  const db = new FakeD1(SCHEMA);
  for (const bad of [
    [ev("keystrokes", { keys: "abc" })],
    [ev("usage", { name: "tab", extra: 1 })],
    [ev("usage", { name: "screen_recording" })],
    [ev("usage", { name: "tab", detail: "My Customer Job" })],
    [ev("profile", { machine: M, sha: "abcdef12", profile: { name: "Pat's VF-2", params: {} } })],
    [ev("calibration", { machine: "shapeoko-4xl", key: "x" })],
    [ev("intake", { answers: { role: "astronaut" } })],
    [ev("intake", { answers: { address: "1 Main St" } })],
    [ev("outcome", { machine: M, features: [{ what: "bore", geometry: [1, 2, 3] }] })],
    [{ ...ev("usage", { name: "tab" }), ts: Date.now() + 10 * 86400000 }],  // the endpoint reads the real clock, so a fixed date expires
  ]) {
    const r = await post(db, batch([...good().slice(0, 1), ...bad]));
    assert.equal(r.status, 400, JSON.stringify(bad));
  }
  assert.equal(db.rows("SELECT COUNT(*) AS n FROM tester_events")[0].n, 0);
  assert.equal(db.rows("SELECT COUNT(*) AS n FROM installs")[0].n, 0);
});

test("batch-level checks: version, install id, empty, too many, duplicate ids, not JSON", async () => {
  const db = new FakeD1(SCHEMA);
  const one = good().slice(0, 1);
  assert.equal((await post(db, batch(one, { v: 2 }))).status, 400);
  assert.equal((await post(db, batch(one, { install: "short" }))).status, 400);
  assert.equal((await post(db, batch([]))).status, 400);
  assert.equal((await post(db, batch(Array.from({ length: MAX_EVENTS + 1 }, () => ev("usage", { name: "tab" }))))).status, 400);
  assert.equal((await post(db, batch([one[0], one[0]]))).status, 400);
  assert.equal((await post(db, null, "{not json")).status, 400);
});

test("size caps", async () => {
  const db = new FakeD1(SCHEMA);
  assert.equal((await post(db, null, "x".repeat(MAX_BODY + 1))).status, 413);
  const big = ev("intake", { answers: { problem: "x".repeat(601) } });
  assert.equal(validate(batch([big]), NOW).error, "intake: problem: text up to 600");
});

test("control captures: parts stored in order and rebuild the raw reply; bad data refused", async () => {
  const { gzipSync, gunzipSync } = await import("node:zlib");
  const db = new FakeD1(SCHEMA);
  const raw = Buffer.from("<MTConnectStreams>" + "<Sample>1.0</Sample>".repeat(4000) + "</MTConnectStreams>");
  const text = gzipSync(raw).toString("base64");
  const half = Math.ceil(text.length / 2);
  const parts = [text.slice(0, half), text.slice(half)];
  const capEv = (data, i) => ev("control_capture", { machine: M, capture: "haas-20261221-1", source: "haas", taken: "2026-12-21T10:00:00",
    bytes: raw.length, sha: "0123456789abcdef", encoding: "gzip+base64", part: i + 1, parts: 2, data });
  assert.equal((await post(db, batch(parts.map(capEv)))).status, 200);
  const rows = db.rows("SELECT data FROM captures WHERE capture = ? ORDER BY part", "haas-20261221-1");
  assert.equal(gunzipSync(Buffer.from(rows.map((r) => r.data).join(""), "base64")).toString(), raw.toString());
  for (const bad of [capEv("not base64!", 0), { ...capEv("AAAA", 0), part: 3 }, { ...capEv("AAAA", 0), encoding: "raw" }, capEv("A".repeat(46004), 0)]) {
    assert.equal((await post(db, batch([bad]))).status, 400);
  }
});

test("an intake with every answer the app can send is accepted", () => {
  const full = ev("intake", { answers: { role: "machinist", experience: "15+", machine_type: "mill", machine_model: "Haas VF-2",
    controller: "unknown", controller_other: null, probing: ["probe", "tool_setter"],
    instruments: ["calipers", "micrometer", "dial_indicator", "spindle_probe", "force_gauge"], materials: ["aluminium"],
    tolerance_mm: null, tolerance_unsure: true, problem: "Bores drift as it warms up" } });
  const out = validate(batch([full]), NOW);
  assert.equal(out.error, undefined);
  assert.equal(out.events[0].answers.machine_model, "Haas VF-2");
  assert.deepEqual(out.events[0].answers.instruments.length, 5);
});

test("the endpoint's answer lists are the app's (tools/studioapi/tester.py)", async () => {
  const { readFileSync } = await import("node:fs");
  const { INTAKE } = await import("../functions/api/telemetry.js");
  const py = readFileSync(new URL("../../tools/studioapi/tester.py", import.meta.url), "utf8");
  const NAMES = { role: "ROLES", experience: "EXPERIENCE", machine_type: "MACHINE_TYPES", controller: "CONTROLLERS",
    probing: "PROBING", materials: "MATERIALS", instruments: "INSTRUMENTS" };
  for (const [k, name] of Object.entries(NAMES)) {
    const m = py.match(new RegExp(`^${name} = \\(([^)]*)\\)`, "ms"));
    assert.ok(m, `${name} in tester.py`);
    const app = [...m[1].matchAll(/"([^"]+)"/g)].map((x) => x[1]);
    assert.deepEqual([...INTAKE[k]].sort(), app.sort(), `${k} differs from tester.py ${name}`);
  }
  const fields = py.match(/^INTAKE_FIELDS = \(([^)]*)\)/ms)[1];
  for (const f of [...fields.matchAll(/"([^"]+)"/g)].map((x) => x[1])) {
    const v = f === "tolerance_unsure" ? true : f === "tolerance_mm" ? 0.05 : INTAKE[f] ? (Array.isArray(INTAKE[f]) && ["probing", "materials", "instruments"].includes(f) ? [INTAKE[f][0]] : INTAKE[f][0]) : "text";
    const out = validate(batch([ev("intake", { answers: { [f]: v } })]), NOW);
    assert.equal(out.error, undefined, `the endpoint refuses the app's ${f}: ${out.error}`);
  }
});
