// JSON for the /stats dashboard. Behind the password gate in _middleware.js.
const RANGES = { "24h": 1, "7d": 7, "30d": 30, "90d": 90, "365d": 365 };
const TOP_COLUMNS = {
  sources: "COALESCE(utm_source, ref_host, '(direct)')",
  referrers: "ref",
  campaigns: "utm_campaign",
  countries: "country",
  cities: "CASE WHEN city IS NULL THEN NULL ELSE city || ', ' || COALESCE(region, country) END",
  orgs: "org",
  devices: "device",
  browsers: "browser",
  os: "os",
  languages: "lang",
  pages: "path",
};

const all = (db, sql, ...args) => db.prepare(sql).bind(...args).all().then((r) => r.results || []);
const one = (db, sql, ...args) => db.prepare(sql).bind(...args).first();

function topList(db, expr, since) {
  return all(db,
    `SELECT ${expr} AS k, COUNT(DISTINCT day || vid) AS n FROM events
     WHERE type = 'pv' AND ts >= ? AND ${expr} IS NOT NULL GROUP BY k ORDER BY n DESC LIMIT 12`, since);
}

// Testers (app telemetry, functions/api/telemetry.js): one row per install, newest first. The
// tables may not exist yet on a database made before them: then the section says so.
export async function testers(db) {
  try {
    return await all(db,
      `SELECT i.install, i.first_seen, i.last_seen, i.app_version, i.os, i.build, i.sim, i.events, i.country,
         q.role, q.experience, q.machine_type, q.controller, q.probing, q.materials, q.tolerance_mm, q.problem,
         p.kind, p.controller AS machine_controller, p.measured, p.total, p.schema_version, p.ts AS profile_ts,
         (SELECT COUNT(DISTINCT machine) FROM profiles x WHERE x.install = i.install) AS machines,
         (SELECT COUNT(*) FROM tester_events e WHERE e.install = i.install AND e.kind = 'calibration'
            AND json_extract(e.data, '$.confidence') = 'measured') AS measured_points,
         (SELECT COUNT(*) FROM tester_events e WHERE e.install = i.install AND e.kind = 'learn'
            AND json_extract(e.data, '$.phase') = 'done') AS learn_done,
         (SELECT COUNT(*) FROM tester_events e WHERE e.install = i.install AND e.kind = 'learn'
            AND json_extract(e.data, '$.phase') IN ('aborted', 'failed')) AS learn_stuck,
         (SELECT name FROM tester_events e WHERE e.install = i.install AND e.kind = 'learn'
            AND json_extract(e.data, '$.phase') IN ('aborted', 'failed') ORDER BY e.ts DESC LIMIT 1) AS stuck_on,
         (SELECT COUNT(*) FROM outcomes o WHERE o.install = i.install) AS checks,
         (SELECT COUNT(DISTINCT capture) FROM captures c WHERE c.install = i.install) AS captures,
         (SELECT SUM(in_tolerance) || '/' || SUM(n) FROM outcomes o WHERE o.install = i.install) AS in_tol
       FROM installs i
       LEFT JOIN intake q ON q.id = (SELECT id FROM intake WHERE install = i.install ORDER BY ts DESC, id DESC LIMIT 1)
       LEFT JOIN profiles p ON p.id = (SELECT id FROM profiles WHERE install = i.install ORDER BY ts DESC, id DESC LIMIT 1)
       ORDER BY i.last_seen DESC LIMIT 100`);
  } catch (err) {
    return { error: String(err && err.message || err).slice(0, 200) };
  }
}

export async function onRequestGet({ request, env }) {
  const url = new URL(request.url);
  const range = RANGES[url.searchParams.get("range")] ? url.searchParams.get("range") : "30d";
  const days = RANGES[range];
  const now = Date.now();
  const since = now - days * 86400000;
  const prevSince = since - days * 86400000;
  const hourly = days <= 2;
  const bucket = hourly ? "strftime('%Y-%m-%d %H:00', ts / 1000, 'unixepoch')" : "day";
  const db = env.DB;

  const summary = (from, to) => one(db,
    `SELECT COUNT(DISTINCT day || vid) AS visitors, SUM(type = 'pv') AS pageviews,
            SUM(type = 'click') AS clicks FROM events WHERE ts >= ? AND ts < ?`, from, to);
  const bounce = (from, to) => one(db,
    `SELECT COUNT(*) AS visits, SUM(pvs = 1 AND clicks = 0) AS bounces FROM (
       SELECT day, vid, SUM(type = 'pv') AS pvs, SUM(type = 'click') AS clicks
       FROM events WHERE ts >= ? AND ts < ? GROUP BY day, vid) WHERE pvs > 0`, from, to);
  const engagement = (from, to) => one(db,
    `SELECT AVG(secs) AS secs, AVG(sc) AS scroll FROM (
       SELECT pvid, MAX(value) AS secs, MAX(scroll) AS sc FROM events
       WHERE type = 'end' AND ts >= ? AND ts < ? GROUP BY pvid)`, from, to);

  const tops = Object.entries(TOP_COLUMNS);
  const [cur, prev, b, pb, eng, peng, live, series, sections, clicks, recent, ...topResults] = await Promise.all([
    summary(since, now), summary(prevSince, since),
    bounce(since, now), bounce(prevSince, since),
    engagement(since, now), engagement(prevSince, since),
    one(db, "SELECT COUNT(DISTINCT vid) AS n FROM events WHERE ts >= ?", now - 5 * 60000),
    all(db,
      `SELECT ${bucket} AS k, COUNT(DISTINCT day || vid) AS visitors, SUM(type = 'pv') AS pageviews
       FROM events WHERE ts >= ? GROUP BY k ORDER BY k`, since),
    all(db,
      `SELECT label AS k, COUNT(DISTINCT pvid) AS n FROM events
       WHERE type = 'sec' AND ts >= ? GROUP BY k ORDER BY n DESC`, since),
    all(db,
      `SELECT label AS k, COUNT(*) AS n, COUNT(DISTINCT day || vid) AS people FROM events
       WHERE type = 'click' AND ts >= ? GROUP BY k ORDER BY n DESC LIMIT 15`, since),
    all(db,
      `SELECT p.ts, p.vid, p.path, p.ref, p.utm_source, p.country, p.region, p.city, p.org, p.device, p.browser, p.os,
         (SELECT MAX(value) FROM events e WHERE e.pvid = p.pvid AND e.type = 'end') AS secs,
         (SELECT MAX(scroll) FROM events e WHERE e.pvid = p.pvid AND e.type = 'end') AS scroll,
         (SELECT group_concat(label, ' | ') FROM events e WHERE e.pvid = p.pvid AND e.type = 'click') AS clicks
       FROM events p WHERE p.type = 'pv' AND p.ts >= ? ORDER BY p.ts DESC LIMIT 80`, since),
    ...tops.map(([, expr]) => topList(db, expr, since)),
  ]);
  const testerRows = await testers(db);

  const kpis = (s, bo, en) => ({
    visitors: s?.visitors || 0,
    pageviews: s?.pageviews || 0,
    clicks: s?.clicks || 0,
    bounce: bo?.visits ? Math.round((100 * (bo.bounces || 0)) / bo.visits) : null,
    secs: en?.secs == null ? null : Math.round(en.secs),
    scroll: en?.scroll == null ? null : Math.round(en.scroll),
  });

  return Response.json({
    range, hourly, generated: now,
    live: live?.n || 0,
    now: kpis(cur, b, eng),
    before: kpis(prev, pb, peng),
    series, sections, clicks, recent, testers: testerRows,
    top: Object.fromEntries(tops.map(([name], i) => [name, topResults[i]])),
  });
}
