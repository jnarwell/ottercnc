import { test } from "node:test";
import assert from "node:assert/strict";
import { onRequestGet } from "../functions/download/[os].js";

const rel = (tag, names) => ({ tag_name: tag, assets: names.map((n) => ({ name: n, browser_download_url: `https://x/${tag}/${n}` })) });

function fakeGitHub(latest, list) {
  globalThis.fetch = async (url) => ({ ok: true, json: async () => (String(url).endsWith("/releases/latest") ? latest : list) });
}

test("a platform missing from the newest release falls back to the newest release that has it", async () => {
  const b19 = rel("b19", ["OtterCNC-mac-intel.dmg"]);
  const b18 = rel("b18", ["OtterCNC-mac-apple-silicon.dmg", "OtterCNC-mac-intel.dmg"]);
  fakeGitHub(b19, [b19, b18]);
  const mac = await onRequestGet({ params: { os: "mac" } });
  assert.equal(mac.status, 302);
  assert.equal(mac.headers.get("Location"), "https://x/b18/OtterCNC-mac-apple-silicon.dmg");
  const intel = await onRequestGet({ params: { os: "mac-intel" } });
  assert.equal(intel.headers.get("Location"), "https://x/b19/OtterCNC-mac-intel.dmg");
});

test("no release has the file: the download page", async () => {
  fakeGitHub(rel("b1", []), [rel("b1", [])]);
  const r = await onRequestGet({ params: { os: "linux" } });
  assert.equal(r.headers.get("Location"), "https://www.ottercnc.org/download.html#soon");
});
