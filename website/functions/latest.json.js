// The app's update feed (desktop/studio_desktop/update.py): newest release's version, build and links.
import { latestRelease } from "./download/[os].js";

export async function onRequestGet() {
  const rel = await latestRelease();
  const m = rel && /^v([\d.]+)\+(\d+)$/.exec(rel.tag_name || "");
  if (!m) return Response.json({ error: "no release yet" }, { status: 503 });
  const files = Object.fromEntries((rel.assets || []).map((a) => [a.name, { name: a.name, url: a.browser_download_url, size: a.size }]));
  // The app checks every download against this release's SHA256SUMS before installing it.
  const sha256sums = files.SHA256SUMS ? files.SHA256SUMS.url : null;
  return Response.json(
    { version: m[1], build: Number(m[2]), date: (rel.published_at || "").slice(0, 10), page: "https://www.ottercnc.org/download.html", notes: rel.name || "", sha256sums, files },
    { headers: { "Cache-Control": "public, max-age=300", "Access-Control-Allow-Origin": "*" } });
}
