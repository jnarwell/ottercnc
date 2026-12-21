// The /stats dashboard page. Served by a function so it sits behind _middleware.js.
const PAGE = /* html */ `<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<title>OtterCNC · Stats</title><link rel="icon" href="/img/favicon.svg">
<style>
:root { --navy:#0A3042; --navy2:#123F55; --cream:#FFF4E0; --ink:#0A3042; --muted:#5d7380; --line:rgba(10,48,66,.12);
  --up:#1f7a4d; --down:#b4402f; --accent:#2b7fb8; --radius:12px; }
* { box-sizing:border-box; }
body { margin:0; font:14px/1.45 Inter, system-ui, -apple-system, "Segoe UI", sans-serif; color:var(--ink); background:#f7f2e8; }
header { background:var(--navy); color:var(--cream); }
.wrap { max-width:1240px; margin:0 auto; padding:0 24px; }
.bar { display:flex; align-items:center; gap:18px; height:60px; }
.bar img { height:26px; }
.bar h1 { font-size:15px; font-weight:600; margin:0; opacity:.8; }
.live { display:flex; align-items:center; gap:8px; margin-left:auto; font-weight:600; }
.dot { width:9px; height:9px; border-radius:50%; background:#53d38b; box-shadow:0 0 0 0 rgba(83,211,139,.6); animation:p 2s infinite; }
.dot.off { background:#6c8794; animation:none; }
@keyframes p { 70% { box-shadow:0 0 0 8px rgba(83,211,139,0); } 100% { box-shadow:0 0 0 0 rgba(83,211,139,0); } }
.chips { display:flex; gap:4px; background:rgba(255,244,224,.08); padding:4px; border-radius:999px; }
.chips button { border:0; background:none; color:var(--cream); opacity:.7; font:inherit; font-weight:600; padding:6px 12px; border-radius:999px; cursor:pointer; }
.chips button[aria-pressed=true] { background:var(--cream); color:var(--navy); opacity:1; }
main.wrap { padding-top:24px; padding-bottom:60px; }
.kpis { display:grid; grid-template-columns:repeat(6, 1fr); gap:12px; }
.kpi { background:#fff; border:1px solid var(--line); border-radius:var(--radius); padding:14px 16px; }
.kpi b { display:block; font-size:26px; letter-spacing:-.02em; margin-top:2px; }
.kpi span { color:var(--muted); font-size:12px; font-weight:600; text-transform:uppercase; letter-spacing:.06em; }
.kpi i { font-style:normal; font-size:12px; font-weight:600; }
.up { color:var(--up); } .down { color:var(--down); } .flat { color:var(--muted); }
.card { background:#fff; border:1px solid var(--line); border-radius:var(--radius); padding:16px 18px; }
.card h2 { font-size:12px; text-transform:uppercase; letter-spacing:.08em; color:var(--muted); margin:0 0 12px; }
.row { display:grid; gap:12px; margin-top:12px; }
.r2 { grid-template-columns:2fr 1fr; } .r3 { grid-template-columns:repeat(3, 1fr); }
svg text { font:11px Inter, system-ui, sans-serif; fill:var(--muted); }
.list { list-style:none; margin:0; padding:0; }
.list li { position:relative; display:flex; justify-content:space-between; gap:12px; padding:5px 8px; border-radius:6px; overflow:hidden; }
.list li .fill { position:absolute; inset:0 auto 0 0; background:rgba(43,127,184,.12); z-index:0; }
.list li span { position:relative; z-index:1; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.list li span:last-child { font-variant-numeric:tabular-nums; font-weight:600; flex:none; }
.empty { color:var(--muted); padding:6px 8px; }
table { width:100%; border-collapse:collapse; font-size:13px; }
th { text-align:left; color:var(--muted); font-size:11px; text-transform:uppercase; letter-spacing:.06em; padding:6px 8px; border-bottom:1px solid var(--line); }
td { padding:7px 8px; border-bottom:1px solid var(--line); vertical-align:top; }
td.n { font-variant-numeric:tabular-nums; white-space:nowrap; }
.who { display:inline-block; width:10px; height:10px; border-radius:3px; margin-right:6px; vertical-align:-1px; }
.small { color:var(--muted); font-size:12px; }
.tabs { display:flex; gap:4px; margin-bottom:10px; flex-wrap:wrap; }
.tabs button { border:1px solid var(--line); background:#fff; font:inherit; font-size:12px; font-weight:600; padding:4px 10px; border-radius:999px; cursor:pointer; color:var(--muted); }
.tabs button[aria-pressed=true] { background:var(--navy); color:var(--cream); border-color:var(--navy); }
.steps { display:flex; gap:3px; } .steps i { font-style:normal; font-size:11px; font-weight:600; padding:1px 6px; border-radius:999px; background:rgba(10,48,66,.06); color:var(--muted); white-space:nowrap; }
.steps i.on { background:rgba(31,122,77,.14); color:var(--up); } .steps i.stuck { background:rgba(180,64,47,.12); color:var(--down); }
.cov { display:inline-block; width:60px; height:6px; border-radius:3px; background:rgba(10,48,66,.08); vertical-align:middle; margin-right:6px; overflow:hidden; }
.cov b { display:block; height:100%; background:var(--accent); }
td.why { max-width:260px; color:var(--muted); }
@media (max-width:900px) { .kpis { grid-template-columns:repeat(2, 1fr); } .r2, .r3 { grid-template-columns:1fr; } }
</style></head>
<body>
<header><div class="wrap bar">
  <img src="/img/logo-dark.svg" alt="OtterCNC"><h1>Stats</h1>
  <div class="chips" id="ranges"></div>
  <div class="live"><span class="dot" id="dot"></span><span id="live">–</span></div>
</div></header>
<main class="wrap">
  <section class="kpis" id="kpis"></section>
  <div class="row r2">
    <div class="card"><h2>Visitors and page views</h2><div id="chart"></div></div>
    <div class="card"><h2>How far people get</h2><ul class="list" id="sections"></ul></div>
  </div>
  <div class="row r3">
    <div class="card"><div class="tabs" data-group="a"></div><ul class="list" id="ta"></ul></div>
    <div class="card"><div class="tabs" data-group="b"></div><ul class="list" id="tb"></ul></div>
    <div class="card"><div class="tabs" data-group="c"></div><ul class="list" id="tc"></ul></div>
  </div>
  <div class="row"><div class="card"><h2>Clicks</h2><ul class="list" id="clicks"></ul></div></div>
  <div class="row"><div class="card"><h2>Recent visits</h2>
    <table><thead><tr><th>When</th><th>Where</th><th>Network</th><th>From</th><th>Device</th><th>Time</th><th>Scroll</th><th>Clicked</th></tr></thead>
    <tbody id="recent"></tbody></table></div></div>
  <div class="row"><div class="card"><h2>Testers</h2>
    <table><thead><tr><th>Install</th><th>Who</th><th>Machine</th><th>Tightest</th><th>How far</th><th>Profile</th><th>Last seen</th><th>What goes wrong</th></tr></thead>
    <tbody id="testers"></tbody></table></div></div>
  <p class="small" id="foot"></p>
</main>
<script>
const RANGES = ["24h", "7d", "30d", "90d", "365d"];
const GROUPS = {
  a: [["sources", "Sources"], ["referrers", "Referrers"], ["campaigns", "Campaigns"]],
  b: [["countries", "Countries"], ["cities", "Cities"], ["orgs", "Networks"]],
  c: [["devices", "Devices"], ["browsers", "Browsers"], ["os", "Systems"], ["languages", "Languages"], ["pages", "Pages"]],
};
const SECTION_NAMES = { hero: "Top of page", how: "How it works", features: "Features", learn: "Learn your machine",
  forever: "Free and open", involve: "Get involved", get: "Get OtterCNC", footer: "Footer" };
let range = new URLSearchParams(location.search).get("range") || "7d";
let data = null;
const pick = { a: "sources", b: "countries", c: "devices" };
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const fmt = (n) => n == null ? "–" : n >= 10000 ? (n / 1000).toFixed(1) + "k" : String(n);
const dur = (s) => s == null ? "–" : s < 60 ? s + "s" : Math.floor(s / 60) + "m " + String(s % 60).padStart(2, "0") + "s";
const ago = (ts) => { const m = Math.round((Date.now() - ts) / 60000); return m < 1 ? "now" : m < 60 ? m + "m ago" : m < 1440 ? Math.round(m / 60) + "h ago" : new Date(ts).toLocaleDateString(undefined, { month: "short", day: "numeric" }); };
const flag = (cc) => cc && cc.length === 2 ? String.fromCodePoint(...[...cc.toUpperCase()].map((c) => 127397 + c.charCodeAt(0))) + " " : "";
const hue = (vid) => "hsl(" + (parseInt(vid.slice(0, 6), 16) % 360) + " 55% 55%)";

function chips() {
  const el = document.getElementById("ranges");
  el.innerHTML = RANGES.map((r) => '<button aria-pressed="' + (r === range) + '">' + r + "</button>").join("");
  el.querySelectorAll("button").forEach((b, i) => b.onclick = () => { range = RANGES[i]; history.replaceState(null, "", "?range=" + range); chips(); load(); });
}
function delta(now, before, lowerIsBetter) {
  if (now == null || before == null || before === 0) return '<i class="flat">new</i>';
  const pct = Math.round(((now - before) / before) * 100);
  if (pct === 0) return '<i class="flat">no change</i>';
  const good = lowerIsBetter ? pct < 0 : pct > 0;
  return '<i class="' + (good ? "up" : "down") + '">' + (pct > 0 ? "▲ " : "▼ ") + Math.abs(pct) + "%</i>";
}
function kpis() {
  const n = data.now, b = data.before;
  const items = [["Visitors", fmt(n.visitors), delta(n.visitors, b.visitors)], ["Page views", fmt(n.pageviews), delta(n.pageviews, b.pageviews)],
    ["Time on page", dur(n.secs), delta(n.secs, b.secs)], ["Scroll depth", n.scroll == null ? "–" : n.scroll + "%", delta(n.scroll, b.scroll)],
    ["Bounce", n.bounce == null ? "–" : n.bounce + "%", delta(n.bounce, b.bounce, true)], ["Clicks", fmt(n.clicks), delta(n.clicks, b.clicks)]];
  document.getElementById("kpis").innerHTML = items.map(([k, v, d]) => '<div class="kpi"><span>' + k + "</span><b>" + v + "</b>" + d + "</div>").join("");
}
function chart() {
  const s = data.series, W = 720, H = 220, P = { l: 34, r: 8, t: 10, b: 24 };
  if (!s.length) { document.getElementById("chart").innerHTML = '<p class="empty">No visits in this range yet.</p>'; return; }
  const max = Math.max(1, ...s.map((d) => d.pageviews));
  const x = (i) => P.l + (s.length === 1 ? (W - P.l - P.r) / 2 : (i * (W - P.l - P.r)) / (s.length - 1));
  const y = (v) => H - P.b - (v / max) * (H - P.t - P.b);
  const bw = Math.max(2, Math.min(24, ((W - P.l - P.r) / s.length) * 0.6));
  const bars = s.map((d, i) => '<rect x="' + (x(i) - bw / 2) + '" y="' + y(d.pageviews) + '" width="' + bw + '" height="' + (H - P.b - y(d.pageviews)) + '" rx="2" fill="rgba(43,127,184,.22)"><title>' + esc(d.k) + ": " + d.pageviews + " page views</title></rect>").join("");
  const line = s.map((d, i) => (i ? "L" : "M") + x(i) + " " + y(d.visitors)).join(" ");
  const dots = s.map((d, i) => '<circle cx="' + x(i) + '" cy="' + y(d.visitors) + '" r="3" fill="#0A3042"><title>' + esc(d.k) + ": " + d.visitors + " visitors</title></circle>").join("");
  const fr = max >= 4 ? [0, 0.5, 1] : [0, 1];
  const ticks = fr.map((f) => '<text x="' + (P.l - 6) + '" y="' + (y(max * f) + 4) + '" text-anchor="end">' + Math.round(max * f) + '</text><line x1="' + P.l + '" x2="' + (W - P.r) + '" y1="' + y(max * f) + '" y2="' + y(max * f) + '" stroke="rgba(10,48,66,.08)"/>').join("");
  const every = Math.ceil(s.length / 8);
  const labels = s.map((d, i) => i % every ? "" : '<text x="' + x(i) + '" y="' + (H - 6) + '" text-anchor="middle">' + esc(data.hourly ? d.k.slice(11, 16) : d.k.slice(5)) + "</text>").join("");
  document.getElementById("chart").innerHTML = '<svg viewBox="0 0 ' + W + " " + H + '" width="100%">' + ticks + bars + '<path d="' + line + '" fill="none" stroke="#0A3042" stroke-width="2"/>' + dots + labels + "</svg>" +
    '<p class="small">Line: visitors. Bars: page views.</p>';
}
function list(id, rows, total, label) {
  const el = document.getElementById(id);
  if (!rows.length) { el.innerHTML = '<li class="empty">Nothing yet</li>'; return; }
  const max = total || Math.max(...rows.map((r) => r.n));
  el.innerHTML = rows.map((r) => '<li><i class="fill" style="width:' + Math.round((100 * r.n) / max) + '%"></i><span title="' + esc(r.k) + '">' + (label ? label(r) : esc(r.k)) + "</span><span>" + fmt(r.n) + (r.people != null ? ' <span class="small">(' + r.people + ")</span>" : "") + "</span></li>").join("");
}
function tabs() {
  document.querySelectorAll(".tabs").forEach((t) => {
    const g = t.dataset.group;
    t.innerHTML = GROUPS[g].map(([k, name]) => '<button aria-pressed="' + (pick[g] === k) + '">' + name + "</button>").join("");
    t.querySelectorAll("button").forEach((b, i) => b.onclick = () => { pick[g] = GROUPS[g][i][0]; tabs(); });
    list("t" + g, data.top[pick[g]] || [], null, pick[g] === "countries" ? (r) => flag(r.k) + esc(r.k) : null);
  });
}
function sections() {
  const pv = data.now.pageviews || 0;
  const rows = data.sections.map((r) => ({ k: SECTION_NAMES[r.k] || r.k, n: r.n }));
  const el = document.getElementById("sections");
  if (!rows.length) { el.innerHTML = '<li class="empty">Nothing yet</li>'; return; }
  el.innerHTML = rows.map((r) => { const pct = pv ? Math.min(100, Math.round((100 * r.n) / pv)) : 0;
    return '<li><i class="fill" style="width:' + pct + '%"></i><span>' + esc(r.k) + "</span><span>" + pct + "%</span></li>"; }).join("");
}
function recent() {
  const rows = data.recent;
  document.getElementById("recent").innerHTML = rows.length ? rows.map((r) => "<tr><td class='n'>" + ago(r.ts) + "</td><td><span class='who' style='background:" + hue(r.vid) + "' title='Same colour = same visitor that day'></span>" +
    flag(r.country) + esc([r.city, r.region, r.country].filter(Boolean).join(", ")) + "</td><td>" + esc(r.org || "") + "</td><td>" + esc(r.utm_source || r.ref || "direct") + "</td><td>" +
    esc([r.device, r.browser, r.os].join(" · ")) + "</td><td class='n'>" + dur(r.secs) + "</td><td class='n'>" + (r.scroll == null ? "–" : r.scroll + "%") + "</td><td>" + esc(r.clicks || "") + "</td></tr>").join("")
    : '<tr><td colspan="8" class="empty">No visits in this range yet.</td></tr>';
}
const WHO = { hobbyist: "Hobbyist", machinist: "Machinist", engineer: "Engineer", student: "Student" };
const OS = { darwin: "macOS", windows: "Windows", linux: "Linux" };
const YEARS = { new: "under 1 y", "1-5": "1–5 y", "5-15": "5–15 y", "15+": "15+ y" };
function testers() {
  const el = document.getElementById("testers"), rows = data.testers;
  if (rows && rows.error) { el.innerHTML = '<tr><td colspan="8" class="empty">Tester tables are not in this database yet (apply schema.sql).</td></tr>'; return; }
  if (!rows || !rows.length) { el.innerHTML = '<tr><td colspan="8" class="empty">No testers yet.</td></tr>'; return; }
  el.innerHTML = rows.map((r) => {
    const step = (on, label, cls) => '<i class="' + (cls || (on ? "on" : "")) + '">' + esc(label) + "</i>";
    const how = '<span class="steps">' + step(r.role, "intake") + step(r.machines, "machine") +
      step(r.learn_done, "learn " + (r.learn_done || 0)) + step(r.checks, "checked " + (r.checks || 0)) + (r.captures ? step(true, "captures " + r.captures) : "") +
      (r.learn_stuck ? step(true, "stuck: " + (r.stuck_on || r.learn_stuck), "stuck") : "") + "</span>";
    const pct = r.total ? Math.round((100 * (r.measured || 0)) / r.total) : 0;
    const prof = r.total ? '<span class="cov"><b style="width:' + pct + '%"></b></span>' + r.measured + "/" + r.total +
      (r.schema_version ? ' <span class="small">v' + esc(r.schema_version) + "</span>" : "") : "–";
    const mach = [r.machine_type, r.controller].filter(Boolean).join(" · ") || "–";
    const prof2 = r.kind ? '<div class="small">profile: ' + esc([r.kind, r.machine_controller].filter(Boolean).join(" · ")) + "</div>" : "";
    return "<tr><td><span class='who' style='background:" + hue(r.install.replace(/[^0-9a-f]/gi, "0").padEnd(6, "0")) + "'></span><span class='small'>" + esc(r.install.slice(0, 8)) + "</span>" +
      (r.sim ? ' <span class="small">sim</span>' : "") + "<div class='small'>" + flag(r.country) + esc([r.build, r.app_version, OS[r.os] || r.os].filter(Boolean).join(" · ")) + "</div></td>" +
      "<td>" + esc(WHO[r.role] || "–") + "<div class='small'>" + esc(YEARS[r.experience] || "") + "</div></td>" +
      "<td>" + esc(mach) + prof2 + "</td><td class='n'>" + (r.tolerance_mm ? "±" + r.tolerance_mm + " mm" : "–") + "</td>" +
      "<td>" + how + "</td><td class='n'>" + prof + "</td><td class='n'>" + ago(r.last_seen) + "</td>" +
      "<td class='why' title='" + esc(r.problem || "") + "'>" + esc((r.problem || "").slice(0, 90)) + "</td></tr>";
  }).join("");
}
async function load() {
  try {
    const res = await fetch("/stats/api?range=" + range, { cache: "no-store" });
    if (!res.ok) throw new Error("HTTP " + res.status);
    data = await res.json();
  } catch (e) { document.getElementById("foot").textContent = "Could not load stats: " + e.message + ". Retrying in 30 s."; return; }
  document.getElementById("live").textContent = data.live + " on the site now";
  document.getElementById("dot").className = "dot" + (data.live ? "" : " off");
  kpis(); chart(); sections(); tabs(); recent(); testers();
  list("clicks", data.clicks);
  document.getElementById("foot").textContent = "Updated " + new Date(data.generated).toLocaleTimeString() + ". Refreshes every 30 s. Compared with the previous " + range + ". Visitors are counted per day without cookies or IP addresses.";
}
chips(); load(); setInterval(load, 30000);
</script></body></html>`;

export const onRequestGet = () => new Response(PAGE, { headers: { "Content-Type": "text/html; charset=utf-8" } });
