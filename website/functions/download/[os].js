// ottercnc.org/download/<os> → the newest release file on GitHub, so the site's buttons never go stale.
const REPO = "jnarwell/ottercnc";
const FILES = {
  mac: "OtterCNC-mac-apple-silicon.dmg",
  "mac-intel": "OtterCNC-mac-intel.dmg",
  windows: "OtterCNC-windows-x64-Setup.exe",
  "windows-zip": "OtterCNC-windows-x64.zip",
  linux: "OtterCNC-linux-x86_64.AppImage",
};

export async function latestRelease() {
  const r = await fetch(`https://api.github.com/repos/${REPO}/releases/latest`, {
    headers: { "User-Agent": "ottercnc-site", Accept: "application/vnd.github+json" },
    cf: { cacheTtl: 300, cacheEverything: true },
  });
  return r.ok ? r.json() : null;
}

/** the newest release's file, or, when that release lacks it (a platform's build failed),
 *  the same file from the newest recent release that has it */
export async function newestAsset(want) {
  const rel = await latestRelease();
  const hit = rel && (rel.assets || []).find((a) => a.name === want);
  if (hit) return hit;
  const r = await fetch(`https://api.github.com/repos/${REPO}/releases?per_page=10`, {
    headers: { "User-Agent": "ottercnc-site", Accept: "application/vnd.github+json" },
    cf: { cacheTtl: 300, cacheEverything: true },
  });
  if (!r.ok) return null;
  for (const x of await r.json()) {
    if (x.draft || x.prerelease) continue;
    const a = (x.assets || []).find((b) => b.name === want);
    if (a) return a;
  }
  return null;
}

export async function onRequestGet({ params }) {
  const want = FILES[params.os];
  if (!want) return new Response("Unknown platform", { status: 404 });
  const asset = await newestAsset(want);
  if (!asset) return Response.redirect("https://www.ottercnc.org/download.html#soon", 302);
  return new Response(null, { status: 302, headers: { Location: asset.browser_download_url, "Cache-Control": "no-store" } });
}
