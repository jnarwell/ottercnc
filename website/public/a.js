// OtterCNC site metrics. No cookies, nothing stored on your device.
// Opt out on this browser by visiting any page with ?notrack (stored only to remember that choice).
(() => {
  const q = new URLSearchParams(location.search);
  try {
    if (q.has("notrack")) localStorage.setItem("otter-notrack", "1");
    if (q.has("track")) localStorage.removeItem("otter-notrack");
    if (localStorage.getItem("otter-notrack")) return;
  } catch (_) { /* storage blocked: still count */ }

  const ENDPOINT = "/api/e";
  const pvid = Math.random().toString(36).slice(2) + Date.now().toString(36);
  const send = (body) => {
    const data = JSON.stringify({ pvid, path: location.pathname, ...body });
    if (navigator.sendBeacon) navigator.sendBeacon(ENDPOINT, new Blob([data], { type: "text/plain" }));
    else fetch(ENDPOINT, { method: "POST", body: data, keepalive: true });
  };

  let ref = "";
  try {
    const r = document.referrer && new URL(document.referrer);
    if (r && r.host !== location.host) ref = r.host + r.pathname;
  } catch (_) { /* bad referrer */ }

  send({
    t: "pv", title: document.title, ref,
    us: q.get("utm_source") || q.get("ref") || "", um: q.get("utm_medium") || "", uc: q.get("utm_campaign") || "",
    lang: navigator.language || "", w: window.innerWidth,
  });

  // Engaged time counts only while the page is visible.
  let shownAt = document.visibilityState === "visible" ? Date.now() : 0;
  let engaged = 0;
  let maxScroll = 0;
  const measureScroll = () => {
    const h = document.documentElement.scrollHeight - window.innerHeight;
    const pct = h > 0 ? Math.round((window.scrollY / h) * 100) : 100;
    if (pct > maxScroll) maxScroll = Math.min(100, pct);
  };
  addEventListener("scroll", measureScroll, { passive: true });
  measureScroll();

  const flush = () => {
    if (shownAt) { engaged += Date.now() - shownAt; shownAt = 0; }
    send({ t: "end", v: Math.round(engaged / 1000), s: maxScroll });
  };
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") flush();
    else shownAt = Date.now();
  });
  addEventListener("pagehide", flush);

  // Clicks on links and buttons: data-t names a target, else its text.
  document.addEventListener("click", (e) => {
    const el = e.target.closest("a, button");
    if (!el) return;
    const label = (el.dataset.t || el.textContent || "").trim().replace(/\s+/g, " ").slice(0, 60);
    let href = "";
    if (el.href) { try { const u = new URL(el.href); href = u.host === location.host ? u.pathname + u.hash : u.host + u.pathname; } catch (_) {} }
    send({ t: "click", label: href ? `${label} → ${href}` : label });
  }, { capture: true });

  // Which sections people actually reach.
  if ("IntersectionObserver" in window) {
    const seen = new Set();
    const io = new IntersectionObserver((entries) => {
      for (const en of entries) {
        const name = en.target.dataset.sec;
        if (en.isIntersecting && !seen.has(name)) { seen.add(name); send({ t: "sec", label: name }); io.unobserve(en.target); }
      }
    }, { threshold: 0.4 });
    document.querySelectorAll("[data-sec]").forEach((el) => io.observe(el));
  }
})();
