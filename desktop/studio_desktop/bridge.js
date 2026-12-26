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
    // The update chip (studio_desktop/updater.py drives it; s = {kind, version, page, pct, text,
    // direct, force}). Drawn with Studio's own buttons and tokens, at the right end of the bottom
    // panel's tab strip, left of its collapse button: clear of STOP (top right), the panel's tabs and
    // the toasts (always above the panel's top edge). With the panel hidden it sits in a bottom corner
    // the toasts are not using. Clicks are queued for the app to collect (takeUpdateAction), the same way on every OS.
    // With no file for this computer (direct false) the button opens the download page.
    _updateActions: [],
    takeUpdateAction() { return this._updateActions.shift() || null; },
    _placeChip() {
      const chip = document.getElementById('ottercnc-update');
      if (!chip || chip.style.display === 'none') return;
      const vis = el => { if (!el) return null; const r = el.getBoundingClientRect(); return r.width > 2 && r.height > 2 && getComputedStyle(el).visibility !== 'hidden' ? r : null; };
      // the strip even under the setup assistant: toasts always stay above the panel's top edge
      const strip = vis(document.getElementById('dockTabs'));
      const st = chip.style;
      st.top = st.bottom = st.left = st.right = 'auto';
      if (strip) {
        // left of the strip's own controls at its right end (the collapse button), centred in the strip
        const tail = [...document.querySelectorAll('#dockTabs > .spacer ~ *')].map(vis).filter(Boolean);
        const edge = tail.length ? Math.min(...tail.map(r => r.left)) : strip.right;
        const spacer = vis(document.querySelector('#dockTabs > .spacer'));
        st.right = `${Math.max(8, innerWidth - edge + 8)}px`;
        st.top = `${Math.round(strip.top + (strip.height - chip.offsetHeight) / 2)}px`;
        st.maxWidth = `${Math.max(240, edge - 16 - (spacer ? spacer.left : strip.left))}px`;
        chip.dataset.at = 'dock';
      } else {
        // the panel hidden: the bottom right corner above the status bar, or the left one while toasts are there
        const sb = vis(document.getElementById('statusbar'));
        st.bottom = `${(sb ? innerHeight - sb.top : 0) + 12}px`;
        st.right = '12px';
        st.maxWidth = '560px';
        chip.dataset.at = 'corner';
        const host = document.getElementById('toasts');
        const t = host && host.children.length ? vis(host) : null, c = chip.getBoundingClientRect();
        if (t && t.left < c.right && c.left < t.right && t.top < c.bottom && c.top < t.bottom) { st.right = 'auto'; st.left = '12px'; }
      }
    },
    async updateChip(s) {
      await whenReady().catch(() => null);
      if (!document.body) return false;
      let ic = null;
      try { ic = (await import('/studio/js/core/dom.js')).icon; } catch (e) { /* no Studio page: text glyphs */ }
      let chip = document.getElementById('ottercnc-update');
      if (chip && chip.dataset.dismissed === '1' && s.kind === 'offer' && !s.force) return true;
      if (!chip) {
        chip = document.createElement('div');
        chip.id = 'ottercnc-update';
        chip.setAttribute('role', 'status');
        chip.setAttribute('aria-live', 'polite');
        // Studio's tokens (tools/studio/css/tokens.css); the fallbacks are the light theme's values
        chip.style.cssText = 'position:fixed;z-index:2147483000;display:flex;align-items:center;gap:var(--sp-2,8px);box-sizing:border-box;'
          + 'height:28px;padding:0 2px 0 var(--sp-2,8px);border:1px solid var(--line,#cdd1d8);border-radius:var(--r,4px);'
          + 'background:var(--float,#fff);color:var(--text,#1f2328);box-shadow:var(--shadow-sm,0 2px 8px rgba(0,0,0,.08));'
          + 'font:var(--fs-label,12px)/var(--lh-tight,1.2) var(--font,-apple-system,system-ui,sans-serif);white-space:nowrap;';
        document.body.append(chip);
        addEventListener('resize', () => this._placeChip());
        setInterval(() => this._placeChip(), 500);   // the panel opens, closes and is dragged
      }
      chip.dataset.kind = s.kind;
      chip.replaceChildren();
      const small = el => { el.style.height = 'var(--ctl-h-sm,24px)'; el.style.padding = '0 var(--sp-2,8px)'; el.style.fontSize = 'var(--fs-label,12px)'; return el; };
      const btn = (label, title, act, kind = 'primary') => {
        const b = small(document.createElement('button'));
        b.type = 'button';
        b.className = `btn ${kind}`;
        b.textContent = label;
        b.title = title;
        b.onclick = () => { this._updateActions.push(act); b.disabled = true; };
        return b;
      };
      const tone = { offer: 'var(--info,#0969da)', downloading: 'var(--info,#0969da)', verifying: 'var(--info,#0969da)', installing: 'var(--info,#0969da)',
        waiting: 'var(--warn,#b7791f)', manual: 'var(--ok,#1f883d)', error: 'var(--err,#cf222e)' }[s.kind] || 'var(--text-3,#8d949e)';
      const dot = document.createElement('span');
      dot.style.cssText = `flex:none;width:7px;height:7px;border-radius:50%;background:${tone}`;
      const span = (t, title = '') => {
        const e = document.createElement('span');
        e.textContent = t;
        e.title = title || t;
        e.style.cssText = 'min-width:0;overflow:hidden;text-overflow:ellipsis;font-variant-numeric:tabular-nums';
        return e;
      };
      const v = s.version;
      chip.append(dot);
      if (s.kind === 'offer' && !s.direct) {
        const a = small(document.createElement('a'));
        a.className = 'btn primary';
        a.href = s.page; a.target = '_blank'; a.rel = 'noopener';
        a.textContent = `Download ${v}`;
        a.title = 'Opens the OtterCNC download page';
        a.style.textDecoration = 'none';
        chip.append(span('Update available'), a);
      } else if (s.kind === 'offer') {
        const b = btn(`Update to ${v}`, 'Download, check, install and restart OtterCNC', 'install');
        b.id = 'ottercnc-update-go';
        chip.append(span('Update available'), b);
      } else if (s.kind === 'downloading') {
        chip.append(span(`Downloading ${v}…`));
        if (s.pct >= 0) {
          const m = document.createElement('span');
          m.style.cssText = 'flex:none;width:48px;height:6px;border-radius:1px;background:var(--bg-3,#e1e4e9);overflow:hidden';
          const f = document.createElement('i');
          f.style.cssText = `display:block;height:100%;width:${Math.max(0, Math.min(100, s.pct))}%;background:var(--accent,#0b6bd8)`;
          m.append(f);
          chip.append(m, span(`${s.pct}%`));
        }
      } else if (s.kind === 'verifying') {
        chip.append(span('Checking the download…'));
      } else if (s.kind === 'waiting') {
        chip.append(span('Update after this job', `Installs when the machine is idle, or when you quit (${s.text})`));
      } else if (s.kind === 'installing') {
        chip.append(span(`Installing ${v}… OtterCNC restarts`));
      } else if (s.kind === 'manual') {
        chip.append(span(`Downloaded ${v}: ${s.text}`));
      } else if (s.kind === 'error') {
        chip.append(span(`Update failed: ${s.text}`), btn('Retry', 'Download again', 'install', ''));
      }
      if (s.kind === 'offer' || s.kind === 'error' || s.kind === 'manual') {
        const x = document.createElement('button');
        x.type = 'button';
        x.className = 'ib sm';
        x.title = 'Hide';
        x.setAttribute('aria-label', 'Hide update notice');
        if (ic) x.append(ic('close', 14)); else x.textContent = '×';
        x.onclick = () => { chip.dataset.dismissed = '1'; chip.style.display = 'none'; this._updateActions.push('dismiss'); };
        chip.append(x);
      } else {
        chip.style.paddingRight = 'var(--sp-2,8px)';
      }
      if (s.kind === 'offer' || s.kind === 'error' || s.kind === 'manual') chip.style.paddingRight = '2px';
      if (s.kind !== 'offer' || s.force) { chip.style.display = 'flex'; chip.dataset.dismissed = ''; }
      this._placeChip();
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
