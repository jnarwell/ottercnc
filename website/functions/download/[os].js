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

export async function onRequestGet({ params }) {
  const want = FILES[params.os];
  if (!want) return new Response("Unknown platform", { status: 404 });
  const rel = await latestRelease();
  const asset = rel && (rel.assets || []).find((a) => a.name === want);
  if (!asset) return Response.redirect("https://www.ottercnc.org/download.html#soon", 302);
  return new Response(null, { status: 302, headers: { Location: asset.browser_download_url, "Cache-Control": "no-store" } });
}
