// A stand-in for Cloudflare D1 in tests: real SQLite (Python's sqlite3, run per call) on a temp
// file, with D1's prepare().bind().run/all/first and batch(). Nothing touches the live database.
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const PY = `
import json, sqlite3, sys
req = json.load(sys.stdin)
con = sqlite3.connect(req["db"])
con.row_factory = sqlite3.Row
out = []
try:
    with con:
        if req.get("script"):
            con.executescript(req["script"])
        for op in req.get("ops", []):
            cur = con.execute(op["sql"], op["params"])
            rows = [dict(r) for r in cur.fetchall()] if cur.description else []
            out.append({"results": rows, "meta": {"changes": con.total_changes}})
    print(json.dumps({"ok": out}))
except Exception as e:
    print(json.dumps({"error": f"{type(e).__name__}: {e}"}))
`;

function py(req) {
  const r = JSON.parse(execFileSync("python3", ["-c", PY], { input: JSON.stringify(req) }).toString());
  if (r.error) throw new Error(r.error);
  return r.ok;
}

class Stmt {
  constructor(db, sql, params = []) { this.db = db; this.sql = sql; this.params = params; }
  bind(...params) { return new Stmt(this.db, this.sql, params.map((p) => (p === undefined ? null : p))); }
  op() { return { sql: this.sql, params: this.params }; }
  async run() { return { success: true, ...py({ db: this.db.path, ops: [this.op()] })[0] }; }
  async all() { return { success: true, results: py({ db: this.db.path, ops: [this.op()] })[0].results }; }
  async first() { return (await this.all()).results[0] ?? null; }
}

export class FakeD1 {
  constructor(schemaPath) {
    this.path = join(mkdtempSync(join(tmpdir(), "fake-d1-")), "d1.sqlite");
    py({ db: this.path, script: readFileSync(schemaPath, "utf8") });
  }
  prepare(sql) { return new Stmt(this, sql); }
  async batch(stmts) { return py({ db: this.path, ops: stmts.map((s) => s.op()) }); }
  rows(sql, ...params) { return py({ db: this.path, ops: [{ sql, params }] })[0].results; }
}
