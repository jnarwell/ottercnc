// Injected by the desktop shell (WKUserScript, document end). The native menus and Finder
// "open" events call these; every machine or document action goes through Studio's own
// command registry (window.__studio.C), so refusals and safety gates are the page's own.
(() => {
  if (window.studioDesktop) return;
  const ready = () => !!(window.__studio && window.__studio.app && window.__studio.C);
  const whenReady = (ms = 20000) => new Promise((res, rej) => {
    const t0 = Date.now();
    (function poll() { if (ready()) res(window.__studio); else if (Date.now() - t0 > ms) rej(new Error('OtterCNC did not start')); else setTimeout(poll, 50); })();
  });
  const typingIn = el => !!el && (el.isContentEditable || /^(input|textarea|select)$/i.test(el.tagName));
  const toast = async (msg, kind = 'info', title = 'OtterCNC') => {
    try { const o = await import('/studio/js/ui/overlay.js'); o.toast(msg, kind, { title }); } catch (e) { console.warn(msg); }
  };

  window.studioDesktop = {
    ready,
    async run(id) { const s = await whenReady(); return s.C.run(id); },
    async ws(id) { const s = await whenReady(); s.app.setWs(id); return true; },
    async machine(id) { const s = await whenReady(); s.app.setWs('control'); return s.C.run(id); },
    async stop() { const s = await whenReady(); s.app.stop('Machine menu STOP (desktop app)'); return true; },
    async undo() { if (typingIn(document.activeElement)) { document.execCommand('undo'); return true; } return this.run('studio.edit.undo'); },
    async redo() { if (typingIn(document.activeElement)) { document.execCommand('redo'); return true; } return this.run('studio.edit.redo'); },
    async openDoc(json, name) {
      const s = await whenReady();
      const { normalizeDoc } = await import('/studio/js/ws/doc.js');
      const doc = normalizeDoc(JSON.parse(json));
      if (!doc) { toast(`${name}: not a Studio document`, 'bad', 'Open'); return false; }
      s.app.undo.reset();
      s.set({ doc, selection: null, solve: null });
      s.app.setWs('manufacture');
      toast(`Opened ${name}`, 'ok', 'Open');
      return true;
    },
    async importDesign(name, text) {
      const s = await whenReady();
      s.app.setWs('design');
      s.app.workspace('design').importText(name, text);
      return true;
    },
    async loadJob(id, name) {
      const s = await whenReady();
      s.app.setWs('control');
      const r = await s.app.act('/api/job/load', { id }, { what: 'load job', okMsg: `Loaded ${name || id}` });
      return !!(r && r.ok);
    },
    docJSON() { return ready() ? JSON.stringify(window.__studio.getState().doc, null, 1) : ''; },
    docName() { return ready() ? String(window.__studio.getState().doc.name || 'Untitled') : 'Untitled'; },
    storage() { const o = {}; for (let i = 0; i < localStorage.length; i++) { const k = localStorage.key(i); o[k] = localStorage.getItem(k); } return JSON.stringify(o); },
    state() {
      if (!ready()) return JSON.stringify({ ready: false });
      const g = window.__studio.getState();
      const tw = g.twin || {};
      return JSON.stringify({ ready: true, ws: g.ws, link: g.link, connected: !!tw.connected, state: tw.state || null, doc: g.doc && g.doc.name, job: g.jobStatus || null });
    },
    toast,
    // One quiet chip when the release feed names a newer build (core.Controller.check_for_update).
    // The link opens the download page in the system browser; × hides it until the next launch.
    async updateChip(version, page) {
      await whenReady().catch(() => null);
      if (document.getElementById('ottercnc-update')) return true;
      const chip = document.createElement('div');
      chip.id = 'ottercnc-update';
      chip.setAttribute('role', 'status');
      chip.style.cssText = 'position:fixed;right:14px;bottom:14px;z-index:2147483000;display:flex;align-items:center;gap:8px;padding:5px 8px 5px 12px;border-radius:999px;background:#0A3042;color:#FFF4E0;font:12px system-ui,-apple-system,sans-serif;box-shadow:0 2px 10px rgba(0,0,0,.25);opacity:.92';
      const a = document.createElement('a');
      a.href = page;
      a.target = '_blank';
      a.rel = 'noopener';
      a.textContent = `Update available: ${version}`;
      a.title = 'Opens the OtterCNC download page';
      a.style.cssText = 'color:#FFF4E0;text-decoration:none';
      const x = document.createElement('button');
      x.textContent = '×';
      x.title = 'Hide';
      x.setAttribute('aria-label', 'Hide update notice');
      x.style.cssText = 'border:0;background:transparent;color:#FFF4E0;font-size:14px;line-height:1;cursor:pointer;padding:0 4px;opacity:.7';
      x.onclick = () => chip.remove();
      chip.append(a, x);
      document.body.append(chip);
      return true;
    },
    // The quit-mid-motion question for shells without a sheet (Windows, Linux). In the page, so
    // Cancel can be the default (Enter and Esc keep Studio running: stopping takes a click) and
    // no native dialog steals the keyboard from another app. Resolves true = stop and quit.
    confirmQuit(title, text) {
      return new Promise((resolve) => {
        const old = document.getElementById('studio-desktop-quit');
        if (old) old.remove();
        const wrap = document.createElement('div');
        wrap.id = 'studio-desktop-quit';
        wrap.setAttribute('role', 'alertdialog');
        wrap.style.cssText = 'position:fixed;inset:0;z-index:2147483647;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;font:13px system-ui,sans-serif';
        const box = document.createElement('div');
        box.style.cssText = 'background:#1f2228;color:#e6e8ec;border:1px solid #3a3f48;border-radius:8px;padding:20px 22px;max-width:460px;box-shadow:0 12px 40px rgba(0,0,0,.5)';
        const h = document.createElement('div');
        h.textContent = title;
        h.style.cssText = 'font-size:15px;font-weight:600;margin-bottom:8px';
        const t = document.createElement('div');
        t.textContent = text;
        t.style.cssText = 'white-space:pre-wrap;line-height:1.45;color:#b8bec9';
        const row = document.createElement('div');
        row.style.cssText = 'display:flex;gap:10px;justify-content:flex-end;margin-top:18px';
        const cancel = document.createElement('button');
        cancel.textContent = 'Cancel';
        cancel.style.cssText = 'padding:7px 16px;border-radius:6px;border:1px solid #4a90e2;background:#2b5d9b;color:#fff';
        const stop = document.createElement('button');
        stop.textContent = 'Stop and Quit';
        stop.style.cssText = 'padding:7px 16px;border-radius:6px;border:1px solid #a33;background:#5a1d1d;color:#fff';
        const done = (v) => { document.removeEventListener('keydown', key, true); wrap.remove(); resolve(v); };
        const key = (e) => { if (e.key === 'Enter' || e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); done(false); } };
        const how = (e) => { window.__studioQuitHow = { trusted: e.isTrusted, type: e.type, x: e.screenX, y: e.screenY, detail: e.detail, pointer: e.pointerType || '' }; };
        cancel.onclick = (e) => { how(e); done(false); };
        stop.onclick = (e) => { how(e); done(true); };
        document.addEventListener('keydown', key, true);
        row.append(stop, cancel);
        box.append(h, t, row);
        wrap.append(box);
        document.body.append(wrap);
        cancel.focus();
      });
    },
  };
})();
