// The /stats Testers section: one row per install from the telemetry tables (fake D1, real SQL).
import { test } from "node:test";
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { FakeD1 } from "./fake_d1.mjs";
import { onRequestPost } from "../functions/api/telemetry.js";
import { testers, onRequestGet } from "../functions/stats/api.js";

const SCHEMA = fileURLToPath(new URL("../schema.sql", import.meta.url));
const M = "m-0123456789ab";
let n = 0;
const ev = (kind, data) => ({ id: `s${(++n).toString(16).padStart(8, "0")}`, kind, ts: Date.now() - 5000, ...data });
const send = (db, install, events) => onRequestPost({ env: { DB: db }, request: new Request("https://x/api/telemetry", {
  method: "POST", body: JSON.stringify({ v: 1, install, app: { version: "0.2.0", os: "darwin", build: "tester" }, events }) }) });

test("testers: intake, machine, learn progress, stuck, checks and coverage per install", async () => {
  const db = new FakeD1(SCHEMA);
  const mach = "MachinistInstl-000000000";
  await send(db, mach, [
    ev("intake", { answers: { role: "machinist", experience: "15+", machine_type: "mill", controller: "haas", tolerance_mm: 0.01, problem: "Bores drift" } }),
    ev("profile", { machine: M, schema_version: 1, sha: "aaaaaaaa", measured: 2, total: 40, profile: { kind: "mill", controller: "Haas NGC", params: {} } }),
    ev("calibration", { machine: M, key: "travel_x_mm", after: 762, confidence: "measured" }),
    ev("learn", { machine: M, test: "haas-control", phase: "done" }),
    ev("learn", { machine: M, test: "haas-passive-load", phase: "aborted" }),
    ev("outcome", { machine: M, features: [{ what: "bore", error_mm: 0.004, ok: true }, { what: "slot", error_mm: 0.03, ok: false }], n: 2, in_tolerance: 1 }),
  ]);
  await send(db, "NewInstall-00000000000", [ev("usage", { name: "app_open" })]);
  const rows = await testers(db);
  assert.equal(rows.length, 2);
  const j = rows.find((r) => r.install === mach);
  assert.equal(j.role, "machinist"); assert.equal(j.controller, "haas"); assert.equal(j.kind, "mill");
  assert.equal(j.measured, 2); assert.equal(j.total, 40); assert.equal(j.machines, 1);
  assert.equal(j.learn_done, 1); assert.equal(j.learn_stuck, 1); assert.equal(j.stuck_on, "haas-passive-load");
  assert.equal(j.measured_points, 1); assert.equal(j.checks, 1); assert.equal(j.in_tol, "1/2");
  const fresh = rows.find((r) => r.install !== mach);
  assert.equal(fresh.role, null); assert.equal(fresh.machines, 0);
});

test("testers: a database without the tester tables says so instead of failing the dashboard", async () => {
  const bare = { prepare: () => ({ bind: () => ({ all: async () => { throw new Error("no such table: installs"); } }) }) };
  assert.match((await testers(bare)).error, /no such table/);
});

test("the stats API returns the testers with the site metrics", async () => {
  const db = new FakeD1(SCHEMA);
  await send(db, "AnInstall-000000000000", [ev("usage", { name: "tab", detail: "control" })]);
  const r = await onRequestGet({ request: new Request("https://x/stats/api?range=7d"), env: { DB: db } });
  const body = await r.json();
  assert.equal(body.testers.length, 1); assert.equal(body.now.visitors, 0);
});
