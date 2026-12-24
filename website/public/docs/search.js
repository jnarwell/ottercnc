// docs search: the index is built with the pages (search-index.js); nothing leaves the browser
(function () {
  const idx = window.OTTER_DOCS || [];
  const norm = s => s.toLowerCase().normalize('NFKD').replace(/[^a-z0-9 ]+/g, ' ');
  for (const d of idx) { d._t = norm(d.t); d._x = norm(d.t + ' ' + d.s + ' ' + d.x); }
  function find(q) {
    const words = norm(q).split(/\s+/).filter(Boolean);
    if (!words.length) return [];
    const out = [];
    for (const d of idx) {
      let score = 0, ok = true;
      for (const w of words) {
        const inT = d._t.includes(w), inX = d._x.includes(w);
        if (!inX) { ok = false; break; }
        score += inT ? 10 : 1;
        if (new RegExp('\\b' + w).test(d._t)) score += 5;
      }
      if (ok && d._t.trim() === words.join(' ')) score += 50;   // the page with exactly that name first
      if (ok) out.push([score, d]);
    }
    return out.sort((a, b) => b[0] - a[0]).slice(0, 8).map(x => x[1]);
  }
  for (const box of document.querySelectorAll('.find')) {
    box.hidden = false;
    const input = box.querySelector('input'), list = box.querySelector('.hits');
    let hits = [], on = 0;
    function show() {
      list.innerHTML = '';
      if (!input.value.trim()) return;
      if (!hits.length) { const li = document.createElement('li'); li.className = 'none'; li.textContent = 'Nothing found'; list.append(li); return; }
      hits.forEach((d, i) => {
        const li = document.createElement('li'), a = document.createElement('a');
        a.href = d.u; a.textContent = d.t; if (i === on) a.className = 'on';
        const sm = document.createElement('small'); sm.textContent = d.s; a.append(sm); li.append(a); list.append(li);
      });
    }
    input.addEventListener('input', () => { hits = find(input.value); on = 0; show(); });
    input.addEventListener('keydown', e => {
      if (e.key === 'ArrowDown') { on = Math.min(on + 1, hits.length - 1); show(); e.preventDefault(); }
      else if (e.key === 'ArrowUp') { on = Math.max(on - 1, 0); show(); e.preventDefault(); }
      else if (e.key === 'Enter' && hits[on]) { location.href = hits[on].u; }
      else if (e.key === 'Escape') { input.value = ''; hits = []; show(); }
    });
  }
  // the sidebar scrolls to the page you are on
  const cur = document.querySelector('aside.side a[aria-current="page"]');
  if (cur) { const side = cur.closest('aside.side'); side.scrollTop = cur.offsetTop - side.clientHeight / 2; }
  document.addEventListener('keydown', e => {
    if (e.key === '/' && document.activeElement.tagName !== 'INPUT') {
      const i = [...document.querySelectorAll('.find input')].find(x => x.offsetParent);
      if (i) { i.focus(); e.preventDefault(); }
    }
  });
})();
