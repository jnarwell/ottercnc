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
