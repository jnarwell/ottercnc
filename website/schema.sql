-- OtterCNC site metrics. One row per event. No IP addresses, no cookies:
-- vid is a one-way hash of (secret, UTC day, IP, user agent) and changes every day.
CREATE TABLE IF NOT EXISTS events (
  id           INTEGER PRIMARY KEY,
  ts           INTEGER NOT NULL,          -- ms since epoch
  day          TEXT    NOT NULL,          -- UTC yyyy-mm-dd
  vid          TEXT    NOT NULL,          -- daily visitor hash
  pvid         TEXT,                      -- page view id, ties end/click/sec rows to their page view
  type         TEXT    NOT NULL,          -- pv | end | click | sec
  path         TEXT,
  title        TEXT,
  ref          TEXT,                      -- referrer host + path, no query
  ref_host     TEXT,
  utm_source   TEXT,
  utm_medium   TEXT,
  utm_campaign TEXT,
  country      TEXT,
  region       TEXT,
  city         TEXT,
  org          TEXT,                      -- network operator (ISP, company or university)
  device       TEXT,
  browser      TEXT,
  os           TEXT,
  lang         TEXT,
  screen       INTEGER,
  label        TEXT,                      -- click target or section name
  value        INTEGER,                   -- engaged seconds (end)
  scroll       INTEGER                    -- max scroll percent (end)
);
CREATE INDEX IF NOT EXISTS events_ts      ON events (ts);
CREATE INDEX IF NOT EXISTS events_type_ts ON events (type, ts);
CREATE INDEX IF NOT EXISTS events_pvid    ON events (pvid);

-- Tester telemetry from the app (functions/api/telemetry.js). Sent only after the tester agrees in
-- the app; install is a random id made on their computer. No names, IPs, paths, geometry or G-code.
-- The app's own events go in tester_events: "events" above is the site's visit log.
CREATE TABLE IF NOT EXISTS installs (
  install      TEXT PRIMARY KEY,
  first_seen   INTEGER NOT NULL,          -- ms since epoch
  last_seen    INTEGER NOT NULL,
  app_version  TEXT,
  os           TEXT,
  build        TEXT,                      -- tester | public
  sim          INTEGER NOT NULL DEFAULT 0, -- last batch came from the simulator
  batches      INTEGER NOT NULL DEFAULT 0,
  events       INTEGER NOT NULL DEFAULT 0,
  country      TEXT
);
CREATE TABLE IF NOT EXISTS intake (
  id           INTEGER PRIMARY KEY,
  install      TEXT NOT NULL,
  eid          TEXT NOT NULL,             -- the app's event id (a resent batch is not stored twice)
  ts           INTEGER NOT NULL,
  role         TEXT,
  experience   TEXT,
  machine_type TEXT,
  controller   TEXT,
  probing      TEXT,                      -- JSON list
  materials    TEXT,                      -- JSON list
  tolerance_mm REAL,
  problem      TEXT,
  answers      TEXT NOT NULL,             -- the whole answer set, JSON
  UNIQUE (install, eid)
);
CREATE INDEX IF NOT EXISTS intake_install ON intake (install, ts);
CREATE TABLE IF NOT EXISTS tester_events (
  id           INTEGER PRIMARY KEY,
  install      TEXT NOT NULL,
  eid          TEXT NOT NULL,
  ts           INTEGER NOT NULL,
  received     INTEGER NOT NULL,
  kind         TEXT NOT NULL,             -- usage | calibration | learn
  name         TEXT,                      -- usage name, calibration key, or learn test id
  machine      TEXT,                      -- per-install machine hash
  data         TEXT NOT NULL,             -- the event, JSON
  UNIQUE (install, eid)
);
CREATE INDEX IF NOT EXISTS tester_events_install ON tester_events (install, kind, ts);
CREATE TABLE IF NOT EXISTS profiles (
  id             INTEGER PRIMARY KEY,
  install        TEXT NOT NULL,
  eid            TEXT NOT NULL,
  machine        TEXT NOT NULL,
  ts             INTEGER NOT NULL,
  schema_version TEXT,                    -- the profile file's own schema version (null before versioning)
  sha            TEXT NOT NULL,
  kind           TEXT,
  controller     TEXT,
  measured       INTEGER,
  total          INTEGER,
  profile        TEXT NOT NULL,           -- the full snapshot, JSON
  UNIQUE (install, eid)
);
CREATE INDEX IF NOT EXISTS profiles_install ON profiles (install, machine, ts);
CREATE TABLE IF NOT EXISTS outcomes (
  id           INTEGER PRIMARY KEY,
  install      TEXT NOT NULL,
  eid          TEXT NOT NULL,
  machine      TEXT NOT NULL,
  ts           INTEGER NOT NULL,
  n            INTEGER NOT NULL,
  in_tolerance INTEGER NOT NULL,
  features     TEXT NOT NULL,             -- [{what, tolerance_mm, predicted_error_mm, error_mm, ok}], JSON
  UNIQUE (install, eid)
);
CREATE INDEX IF NOT EXISTS outcomes_install ON outcomes (install, ts);
CREATE TABLE IF NOT EXISTS captures (       -- raw replies of a networked control (Haas), gzip + base64, in parts
  id           INTEGER PRIMARY KEY,
  install      TEXT NOT NULL,
  eid          TEXT NOT NULL,
  machine      TEXT NOT NULL,
  ts           INTEGER NOT NULL,
  capture      TEXT NOT NULL,             -- the capture's id; its parts share it
  source       TEXT NOT NULL,             -- haas, ...
  taken        TEXT,
  bytes        INTEGER NOT NULL,          -- raw size before gzip
  sha          TEXT NOT NULL,             -- of the raw bytes
  part         INTEGER NOT NULL,
  parts        INTEGER NOT NULL,
  data         TEXT NOT NULL,             -- join parts in order, base64-decode, gunzip
  UNIQUE (install, eid)
);
CREATE INDEX IF NOT EXISTS captures_install ON captures (install, capture, part);
