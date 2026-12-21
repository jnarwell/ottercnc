// Collector for website/public/a.js. Stores no IP address and sets no cookie.
const TYPES = new Set(["pv", "end", "click", "sec"]);
const BOT = /bot|crawl|spider|slurp|facebookexternalhit|embedly|preview|headless|lighthouse|pingdom|uptime|monitor|curl|wget|python|go-http|java\/|axios|node-fetch/i;
const MAX_BODY = 4096;

const clip = (v, n = 200) => (typeof v === "string" ? v.slice(0, n) : "");
const int = (v, lo, hi) => (Number.isFinite(Number(v)) ? Math.max(lo, Math.min(hi, Math.round(Number(v)))) : null);

function device(ua, w) {
  if (/iPad|Tablet|Nexus 7|Nexus 10|SM-T/i.test(ua) || (/Android/i.test(ua) && !/Mobile/i.test(ua))) return "tablet";
  if (/Mobi|iPhone|Android/i.test(ua)) return "phone";
  return w && w < 700 ? "phone" : "desktop";
}
function browser(ua) {
  if (/Edg\//.test(ua)) return "Edge";
  if (/OPR\/|Opera/.test(ua)) return "Opera";
  if (/SamsungBrowser/.test(ua)) return "Samsung";
  if (/Firefox\//.test(ua)) return "Firefox";
  if (/Chrome\//.test(ua)) return "Chrome";
  if (/Safari\//.test(ua)) return "Safari";
  return "Other";
}
function os(ua) {
  if (/iPhone|iPad|iPod/.test(ua)) return "iOS";
  if (/Android/.test(ua)) return "Android";
  if (/CrOS/.test(ua)) return "ChromeOS";
  if (/Windows/.test(ua)) return "Windows";
  if (/Mac OS X|Macintosh/.test(ua)) return "macOS";
  if (/Linux/.test(ua)) return "Linux";
  return "Other";
}
async function hash(text) {
  const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return [...new Uint8Array(buf)].slice(0, 12).map((b) => b.toString(16).padStart(2, "0")).join("");
}

export async function onRequestPost({ request, env }) {
  const none = new Response(null, { status: 204 });
  const ua = request.headers.get("user-agent") || "";
  if (!ua || BOT.test(ua)) return none;
  const origin = request.headers.get("origin");
  if (origin && !/^https:\/\/(www\.)?ottercnc\.org$|\.ottercnc\.pages\.dev$|^http:\/\/localhost(:\d+)?$/.test(origin)) return none;

  const raw = await request.text();
  if (raw.length > MAX_BODY) return new Response(null, { status: 413 });
  let b;
  try { b = JSON.parse(raw); } catch { return new Response(null, { status: 400 }); }
  if (!b || !TYPES.has(b.t) || typeof b.pvid !== "string" || b.pvid.length > 40) return new Response(null, { status: 400 });

  const now = Date.now();
  const day = new Date(now).toISOString().slice(0, 10);
  const ip = request.headers.get("cf-connecting-ip") || "";
  const vid = await hash(`${env.STATS_SALT || ""}|${day}|${ip}|${ua}`);
  const cf = request.cf || {};
  const ref = clip(b.ref, 300);

  await env.DB.prepare(
    `INSERT INTO events (ts, day, vid, pvid, type, path, title, ref, ref_host, utm_source, utm_medium, utm_campaign,
       country, region, city, org, device, browser, os, lang, screen, label, value, scroll)
     VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)`
  ).bind(
    now, day, vid, b.pvid, b.t, clip(b.path, 200), b.t === "pv" ? clip(b.title, 120) : null,
    ref || null, ref ? ref.split("/")[0].replace(/^www\./, "") : null,
    clip(b.us, 80) || null, clip(b.um, 80) || null, clip(b.uc, 80) || null,
    cf.country || null, cf.region || null, cf.city || null, cf.asOrganization || null,
    device(ua, int(b.w, 0, 10000)), browser(ua), os(ua), clip(b.lang, 20) || null, int(b.w, 0, 10000),
    clip(b.label, 160) || null, b.t === "end" ? int(b.v, 0, 86400) : null, b.t === "end" ? int(b.s, 0, 100) : null
  ).run();
  return none;
}

export const onRequest = () => new Response("POST only", { status: 405 });
