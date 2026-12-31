// download.html (and the home page's OS links): offer the build for this visitor's OS, list the rest. Links work without this
// script (/download/<os> always redirects to the newest release); with it, the button names the OS and
// latest.json fills in the version, sizes and versioned URLs.
(() => {
  const FEED = "/latest.json";
  const ASSET = {
    "macos-arm64": "OtterCNC-mac-apple-silicon.dmg", "macos-x86_64": "OtterCNC-mac-intel.dmg",
    "windows-x64": "OtterCNC-windows-x64-Setup.exe", "windows-x64-zip": "OtterCNC-windows-x64.zip",
    "linux-x86_64": "OtterCNC-linux-x86_64.AppImage",
  };
  const LABEL = {
    "macos-arm64": "Download for Mac (Apple silicon)",
    "macos-x86_64": "Download for Mac (Intel)",
    "windows-x64": "Download for Windows",
    "linux-x86_64": "Download for Linux",
  };
  const $ = (id) => document.getElementById(id);
  const items = () => Array.from(document.querySelectorAll("#dl-list li[data-key]"));

  // Apple silicon or Intel: Chromium says so directly; Safari and Firefox only through the GPU name.
  async function macArch() {
    try {
      const d = navigator.userAgentData;
      if (d && d.getHighEntropyValues) {
        const v = await d.getHighEntropyValues(["architecture"]);
        if (v.architecture) return v.architecture === "arm" ? "arm64" : "x86_64";
      }
    } catch (_) { /* fall through */ }
    try {
      const gl = document.createElement("canvas").getContext("webgl");
      const ext = gl && gl.getExtension("WEBGL_debug_renderer_info");
      const r = ext ? String(gl.getParameter(ext.UNMASKED_RENDERER_WEBGL)) : "";
      if (/Apple M\d|Apple GPU/i.test(r)) return "arm64";
      if (/Intel|AMD|Radeon|NVIDIA/i.test(r)) return "x86_64";
    } catch (_) { /* fall through */ }
    return "arm64"; // every Mac sold since 2021
  }

  // The user-agent string first (every browser sends one), the platform hint only when it is vague.
  async function detect() {
    const ua = navigator.userAgent || "";
    const plat = (navigator.userAgentData && navigator.userAgentData.platform) || navigator.platform || "";
    const from = (s) => (/iPhone|iPad|iPod|Android/i.test(s) ? "mobile" : /CrOS/.test(s) ? "other"
      : /Windows|Win32|Win64/i.test(s) ? "windows" : /Macintosh|Mac OS X|^mac/i.test(s) ? "mac"
      : /Linux|X11/i.test(s) ? "linux" : "");
    const os = from(ua) || from(plat) || "other";
    if (os === "mac") return { os, key: `macos-${await macArch()}` };
    if (os === "windows") return { os, key: "windows-x64" };
    if (os === "linux") return { os, key: "linux-x86_64" };
    return { os };
  }

  const mib = (n) => `${Math.round(n / 1048576)} MB`;

  async function feed() {
    try {
      const r = await fetch(FEED, { cache: "no-cache" });
      if (!r.ok) return null;
      const f = await r.json();
      return f && typeof f.version === "string" && f.files ? f : null;
    } catch (_) {
      return null; // offline or no release yet: the fixed links still work
    }
  }

  async function main() {
    const [who, f] = await Promise.all([detect(), feed()]);
    for (const li of items()) {
      const e = f && f.files[ASSET[li.dataset.key]];
      const a = li.querySelector("a");
      if (e) {
        li.querySelector("span").textContent += ` · ${mib(e.size)}`;
      } else if (f) {
        li.classList.add("dl-missing");
        li.querySelector("span").textContent = "not in this release";
        const card = document.querySelector(`.oscard[href="${a.getAttribute("href")}"]`);
        if (card) { card.classList.add("missing"); card.querySelector("span").textContent = "coming soon"; }
      }
    }
    if (f && $("dl-version")) $("dl-version").textContent = `Version ${f.version}${f.build ? ` (build ${f.build})` : ""}${f.date ? `, released ${f.date}` : ""}. Free and open source.`;

    const li = who.key && document.querySelector(`#dl-list li[data-key="${who.key}"]`);
    if (li && !li.classList.contains("dl-missing")) li.classList.add("dl-this");
    // the icon for this computer stands out; an Intel Mac gets the Intel build behind the Mac icon
    const mine = document.querySelector(`.os a[href="/download/${who.os}"]`);
    if (mine) mine.classList.add("mine");
    if (who.key === "macos-x86_64") {
      if (mine) {
        mine.href = "/download/mac-intel";
        const sub = mine.querySelector("span");
        if (sub) sub.textContent = "Intel · .dmg";
      }
      const home = document.querySelector('.oslinks a[href="/download/mac"]');
      if (home) home.href = "/download/mac-intel";
    }
  }

  // A Mac download goes to the first-launch guide, which starts the file itself. Without this script
  // (or with Cmd/Ctrl/middle click) the link still downloads directly.
  document.addEventListener("click", (e) => {
    const a = e.target.closest('a[href="/download/mac"], a[href="/download/mac-intel"]');
    if (!a || e.defaultPrevented || e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    location.href = `/open-on-mac?get=${a.getAttribute("href").split("/").pop()}`;
  });

  main();
})();
