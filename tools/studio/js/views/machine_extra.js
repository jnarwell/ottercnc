// Machines additions: the probe entry (BitSetter / touch plate, recorded; probing stays off), profile
// import from a URL, and the export bundle (every machine's profile file plus the tool library).
import { h } from '../core/dom.js';
import { stepper, picker, field } from '../ui/components.js';
import { toast, modal } from '../ui/overlay.js';
import { isHaas } from '../ws/control_haas.js';
import { importWords } from '../ws/toollib.js';

const PROBE_WORD = { none: 'None', bitsetter: 'BitSetter (tool length setter)', 'touch-plate': 'Touch plate (Z zero)',
  'spindle-probe': 'Spindle probe', 'tool-setter': 'Tool setter', 'probe-and-setter': 'Spindle probe and tool setter' };
const VMC_PROBES = ['none', 'spindle-probe', 'tool-setter', 'probe-and-setter'];
const ROUTER_PROBES = ['none', 'bitsetter', 'touch-plate'];

/** the probe card for a machine page; loads itself, repaints through paint() */
export function probeCard(app, mid, paint, cache, { mill = isHaas(app, mid) } = {}) {
  if (!cache[mid]) {
    cache[mid] = { loading: true };
    app.get(`/api/studio/machines/${mid}/probe`).then(r => { cache[mid] = r.ok ? r.data : { error: r.error }; paint(); });
  }
  const p = cache[mid];
  if (p.loading) return h('div', { class: 'card probe' }, h('b', {}, 'Probe and tool setter'), h('p', { class: 'note' }, 'Loading…'));
  if (p.error) return h('div', { class: 'card probe' }, h('b', {}, 'Probe and tool setter'), h('p', { class: 'note' }, p.error));
  const draft = { ...p };
  const save = async patch => {
    const r = await app.post(`/api/studio/machines/${mid}/probe`, { kind: draft.kind, thickness_mm: draft.thickness_mm, location_mpos: draft.location_mpos, ...patch });
    if (!r.ok) { toast(r.error, 'bad', { title: 'Probe' }); return; }
    cache[mid] = r.data;
    paint();
  };
  const offer = p.kinds.filter(k => (mill ? VMC_PROBES : ROUTER_PROBES).includes(k) || k === p.kind);
  const kind = picker({ items: offer.map(k => ({ value: k, label: PROBE_WORD[k] || k })), value: p.kind, label: 'Probe', width: '250px', onChange: k => save({ kind: k }) });
  const extra = [];
  if (p.kind === 'touch-plate') {
    extra.push(field('Plate thickness', stepper({ value: p.thickness_mm ?? null, allowEmpty: true, step: 0.01, min: 0.01, max: 100, unit: 'mm', digits: 3, label: 'Plate thickness', width: '120px', onChange: v => save({ thickness_mm: v }) })));
  }
  if (p.kind === 'bitsetter') {
    const loc = p.location_mpos || [null, null];
    const at = (x, y) => save({ location_mpos: x == null && y == null ? null : [x ?? 0, y ?? 0] });
    extra.push(field('Machine X', stepper({ value: loc[0], allowEmpty: true, step: 1, min: -5000, max: 5000, unit: 'mm', digits: 2, label: 'BitSetter machine X', width: '120px', onChange: v => at(v, loc[1]) })),
      field('Machine Y', stepper({ value: loc[1], allowEmpty: true, step: 1, min: -5000, max: 5000, unit: 'mm', digits: 2, label: 'BitSetter machine Y', width: '120px', onChange: v => at(loc[0], v) })));
  }
  return h('div', { class: 'card probe' },
    h('div', { class: 'row between' }, h('b', {}, 'Probe and tool setter'), h('span', { class: 'badge', 'data-tip': p.why_off }, 'probing off')),
    h('div', { class: 'row wrap' }, field('On this machine', kind), ...extra),
    p.kind !== 'none' ? h('p', { class: 'msg' }, p.if_enabled) : h('p', { class: 'msg muted' }, 'OtterCNC sends no probe moves.'));
}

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

