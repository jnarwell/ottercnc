// Machines additions: profile import from a URL and the export bundle (every machine's profile file
// plus the tool library). The probe entry's card is gone: probing is off in this version and the entry
// changed nothing (the server keeps /api/studio/machines/<id>/probe and the profile file carries it).
import { h } from '../core/dom.js';
import { field } from '../ui/components.js';
import { toast, modal } from '../ui/overlay.js';
import { importWords } from '../ws/toollib.js';

/** POST /api/studio/machines {from: url}: a profile or bundle file someone published */
export async function importFromUrl(app, onAdded) {
  const inp = h('input', { class: 'tin', type: 'url', placeholder: 'https://…/shop.studio-machine.json', 'aria-label': 'Profile file address', style: { width: '100%', boxSizing: 'border-box' } });
  setTimeout(() => inp.focus(), 30);
  const ok = await modal({ title: 'Import a machine profile from a URL', ok: 'Import', icon: 'import',
    body: h('div', { class: 'col', style: { gap: '8px', width: '100%' } }, field('Profile or bundle URL', inp),
      h('small', { class: 'muted' }, 'JSON, up to 2 MB. Unmeasured values stay default.')) });
  const url = inp.value.trim();
  if (!ok || !url) return;
  const r = await app.post('/api/studio/machines', { from: 'url', url });
  if (!r.ok) { toast(r.error, 'bad', { title: 'Import from URL' }); return; }
  app.set({ settings: r.data });
  toast(importWords(r.data, url), 'ok', { title: 'Import from URL' });
  onAdded(r.data.added);
}

// today's date where the person is (toISOString is UTC: late in the evening it named tomorrow, p4)
const localDay = (d = new Date()) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;

/** GET /api/studio/bundle as a file download */
export async function exportBundle(app) {
  const r = await app.get('/api/studio/bundle');
  if (!r.ok) { toast(r.error, 'bad', { title: 'Export bundle' }); return; }
  const a = h('a', { href: URL.createObjectURL(new Blob([JSON.stringify(r.data, null, 1)], { type: 'application/json' })), download: `ottercnc-shop-${localDay()}.studio-bundle.json` });
  document.body.append(a); a.click(); a.remove();
  toast(`Exported ${r.data.machines.length} machine${r.data.machines.length === 1 ? '' : 's'} and ${r.data.tools.length} tools`, 'ok', { title: 'Export bundle' });
}

