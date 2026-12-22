// CAM documents on the server (GET /api/cam/docs, GET / PUT / DELETE /api/cam/docs/<name>),
// with this browser's localStorage as the fallback. doc.js's format is stored as is. Ctrl+S
// (app.js) calls saveDoc, which writes locally; this module also writes to the server, autosaves
// 4 s after the last edit, and adds File ▸ Open (a searchable list of the server's documents).
// A server without the route says so once and the document keeps living in the browser.
import { h } from '../core/dom.js';
import * as C from '../core/commands.js';
import { toast, menu } from '../ui/overlay.js';
import { normalizeDoc, docSlug, saveDoc } from './doc.js';

const AUTOSAVE_MS = 4000;
let installed = false;

export function installDocStore(app) {
  if (installed) return;
  installed = true;
  const st = { available: null, lastSaved: null, timer: 0, saving: false, lastDoc: null, warned: false };
  app.docStore = st;

  async function put(doc, { quiet = false } = {}) {
    if (st.available === false) return false;
    const name = docSlug(doc.name);
    st.saving = true;
    const r = await call('PUT', `/api/cam/docs/${name}`, { doc });
    st.saving = false;
    if (r.status === 404 || r.status === 405) { markMissing(); return false; }
    if (!r.ok) { if (!quiet) toast(`Saved in this browser only: the server said ${r.error}`, 'warn', { title: 'Save' }); return false; }
    st.available = true;
    st.lastSaved = { name, at: Date.now(), doc };
    return true;
  }
  function markMissing() {
    st.available = false;
    if (!st.warned) { st.warned = true; toast('Documents are kept in this browser: this server has no document store (/api/cam/docs) yet.', 'info', { title: 'Save' }); }
  }
  async function call(method, path, body) {
    try {
      const r = await fetch(path, { method, cache: 'no-store', headers: body ? { 'Content-Type': 'application/json' } : undefined, body: body ? JSON.stringify(body) : undefined });
      let data = null;
      try { data = await r.json(); } catch { data = null; }
      return { ok: r.ok, status: r.status, data, error: r.ok ? null : (data && (data.error || data.detail)) || `${r.status}` };
    } catch { return { ok: false, status: 0, data: null, error: 'server unreachable' }; }
  }

  // Ctrl+S: app.js saves locally through doc.saveDoc and says "Saved"; the server copy follows.
  saveDoc.hook = doc => { put(doc).then(ok => { if (ok) app.shell && app.shell.paintDocs(app.getState()); }); };

  // autosave: locally and to the server, a few seconds after the last edit
  app.undo.onChange(() => {
    clearTimeout(st.timer);
    st.timer = setTimeout(() => {
      const d = app.getState().doc;
      if (d === st.lastDoc) return;
      st.lastDoc = d;
      saveDoc(d, { local: true });
      if (st.available === true) put(d, { quiet: true }); // the server copy once Ctrl+S or Open found the store
    }, AUTOSAVE_MS);
  });

  async function list() {
    const r = await call('GET', '/api/cam/docs');
    if (r.status === 404) { markMissing(); return null; }
    if (!r.ok) { toast(r.error, 'bad', { title: 'Open' }); return null; }
    st.available = true;
    return (r.data && (r.data.docs || r.data)) || [];
  }
  async function open(name) {
    const r = await call('GET', `/api/cam/docs/${name}`);
    if (!r.ok) { toast(r.error, 'bad', { title: `Open ${name}` }); return; }
    const d = normalizeDoc((r.data && r.data.doc) || r.data);
    if (!d) { toast(`${name} is not an OtterCNC job file`, 'bad', { title: 'Open' }); return; }
    if (app.dirty() && !confirmLeave()) return;
    app.undo.reset();
    app.set({ doc: d, selection: null, solve: null });
    saveDoc(d, { local: true });
    st.lastDoc = d;
    toast(`Opened ${d.name}`, 'ok');
    app.refreshAll();
  }
  const confirmLeave = () => true; // unsaved edits are autosaved before they can be lost
  async function remove(name) {
    const r = await call('DELETE', `/api/cam/docs/${name}`);
    toast(r.ok ? `Deleted ${name} from the server` : r.error, r.ok ? 'ok' : 'bad', { title: 'Documents' });
  }

  C.register({ id: 'studio.file.open', label: 'Open document…', icon: 'open', key: 'Ctrl+O',
    enabled: () => (st.available === false ? 'This server has no document store yet: documents live in this browser (File ▸ Export writes a file)' : ''),
    run: async () => {
      const docs = await list();
      if (!docs) return;
      const anchor = document.getElementById('appMenu');
      if (!docs.length) { toast('No documents on the server yet: Ctrl+S saves this one there.', 'info', { title: 'Open' }); return; }
      menu([{ head: 'Documents on the server' }, ...docs.slice(0, 30).map(d => ({ label: d.title || d.name, sub: `${d.name}${d.saved ? ` · ${String(d.saved).slice(0, 16).replace('T', ' ')}` : ''}`, icon: 'manufacture', run: () => open(d.name) })),
        { sep: true }, { label: `Delete "${docSlug(app.getState().doc.name)}" from the server`, icon: 'trash', run: () => remove(docSlug(app.getState().doc.name)) }], anchor);
    } });
  return { put, list, open, el: () => h('span') };
}
