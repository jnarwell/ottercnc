// open-on-mac.html: starts the download it was opened for (?get=mac or mac-intel), then walks the steps.
(() => {
  const $ = (id) => document.getElementById(id);
  const steps = Array.from(document.querySelectorAll(".step"));
  document.documentElement.classList.add("js");

  const get = new URLSearchParams(location.search).get("get");
  if (get === "mac" || get === "mac-intel") {
    history.replaceState(null, "", location.pathname); // a reload or Back doesn't download again
    const other = get === "mac" ? ["mac-intel", "Intel Mac"] : ["mac", "Apple silicon Mac"];
    $("dl-status").innerHTML = `Your download is starting. <a href="/download/${get}" data-direct>Try again</a> if it doesn't, or get the <a href="/download/${other[0]}" data-direct>${other[1]}</a> version.`;
    // after load, so the page is on screen first; the file is an attachment, so this page stays
    addEventListener("load", () => setTimeout(() => { location.href = `/download/${get}`; }, 400));
  }

  let at = 0;
  const dots = steps.map(() => $("dots").appendChild(document.createElement("i")));
  const show = (n) => {
    at = Math.max(0, Math.min(steps.length - 1, n));
    steps.forEach((s, i) => s.classList.toggle("on", i === at));
    dots.forEach((d, i) => d.classList.toggle("on", i === at));
    document.querySelectorAll(".go").forEach((e) => e.classList.remove("go"));
    $("hint").textContent = "";
    $("back").disabled = at === 0;
    $("next").disabled = at === steps.length - 1;
  };
  $("steps").addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.dataset.wrong) { $("hint").textContent = b.dataset.wrong; return; }
    if (at === 0) { b.classList.add("go"); setTimeout(() => show(1), 450); } else show(at + 1);
  });
  $("back").addEventListener("click", () => show(at - 1));
  $("next").addEventListener("click", () => show(at + 1));
  $("walk").hidden = false;
  show(0);
})();
