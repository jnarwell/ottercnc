// Part step, feature editing: add holes, pockets, slots, profiles and text on the top face; select
// a feature and edit its size, position and depth; say what matters with a typed tolerance and
// finish in the person's units. Every edit goes through POST /api/jobs/<job>/features (the route
// agents use: studioapi/features.py), so the intent document is the one record.
import { h, icon } from '../core/dom.js';
import { stepper, segmented, picker, chips, field, iconButton } from '../ui/components.js';
import { menu, modal, toast } from '../ui/overlay.js';
import { stockFrame, FINISHES } from '../ws/doc.js';
import { TOL_UNITS, RA_UNITS, deadlineWords } from '../ws/units.js';
import { MATTERS } from './part_import.js';

const KIND_WORD = { hole: 'Hole', pocket: 'Pocket', slot: 'Slot', profile: 'Profile', engrave: 'Engraved text', vcarve: 'V-carved text', face: 'Face', chamfer: 'Chamfer' };
const FINISH_RA = { any: 6.3, machined: 3.2, smooth: 1.6, fine: 0.8 };
const unitScale = u => (TOL_UNITS.find(x => x[0] === u) || [0, 1])[1];
const raScale = u => (RA_UNITS.find(x => x[0] === u) || [0, 1])[1];
const digitsOf = (list, u) => (list.find(x => x[0] === u) || [0, 0, 3])[2];

/** what the person wants added, at a sensible place on the stock (they edit the numbers after) */
export function addMenu(job, anchor, onAdded) {
  const doc = job.doc();
  const fr = stockFrame(doc.setups[0]);
  const cx = +(fr.x0 + fr.x / 2).toFixed(1), cy = +(fr.y0 + fr.y / 2).toFixed(1);
  const w = Math.max(4, +(fr.x * 0.3).toFixed(1)), hh = Math.max(4, +(fr.y * 0.3).toFixed(1));
  const thick = +fr.z.toFixed(2);
  const add = async (edit, label) => { const r = await job.feature({ op: 'add', ...edit }, label); if (r) onAdded(r.feature.id); };
  menu([{ head: 'Add on the top face' },
    { label: 'Hole', icon: 'hole', run: () => add({ kind: 'hole', x: cx, y: cy, dia: 6, depth: thick }, 'added a hole') },
    { label: 'Pocket', icon: 'pocket', run: () => add({ kind: 'pocket', rect: [cx - w / 2, cy - hh / 2, cx + w / 2, cy + hh / 2], depth: Math.min(2, thick) }, 'added a pocket') },
    { label: 'Slot', icon: 'slot', run: () => add({ kind: 'slot', a: [cx - w / 2, cy], b: [cx + w / 2, cy], depth: Math.min(2, thick) }, 'added a slot') },
    { label: 'Profile (cut-out)', icon: 'profile', run: () => add({ kind: 'profile', rect: [cx - w / 2, cy - hh / 2, cx + w / 2, cy + hh / 2], side: 'inside', depth: thick }, 'added a profile') },
    { label: 'Text…', icon: 'text', run: () => askText(job, fr, add) },
  ], anchor);
}

async function askText(job, fr, add) {
  const inp = h('input', { class: 'tin', type: 'text', maxlength: '200', 'aria-label': 'Text to cut', style: { width: '100%' } });
  const hs = stepper({ value: Math.max(3, Math.min(10, +(fr.y * 0.15).toFixed(1))), step: 0.5, min: 0.5, max: 500, unit: 'mm', digits: 2, label: 'Letter height' });
  const style = segmented([{ value: 'engrave', label: 'Engrave', tip: 'A line along each letter, 0.3 mm deep' }, { value: 'vcarve', label: 'V-carve', tip: 'A V-bit carves the letters, sharp walls' }], 'engrave', null, { label: 'Style' });
  setTimeout(() => inp.focus(), 30);
  const ok = await modal({ title: 'Add text on the top face', ok: 'Add text', body: h('div', { class: 'col', style: { gap: '10px', minWidth: '320px' } }, field('Text', inp), h('div', { class: 'row' }, field('Letter height', hs), field('Style', style))) });
  const text = inp.value.trim();
  if (!ok) return;
  if (!text) { toast('Type the text to cut first', 'warn', { title: 'Text' }); return; }
  const ht = hs.get();
  await add({ kind: 'text', text, x: +Math.max(fr.x0 + 2, fr.x0 + fr.x / 2 - text.length * ht * 0.35).toFixed(1), y: +(fr.y0 + fr.y / 2 - ht / 2).toFixed(1), height: ht, style: style.get() }, `added text "${text.slice(0, 20)}"`);
}

/** the inspector for one feature: name, size, depth, what matters, tolerance and finish */
export function featureInspector(app, job, f, { onClose }) {
  const g = f.geometry || {};
  const upd = (patch, label) => job.feature({ op: 'update', id: f.id, ...patch }, label);
  const mm = (label, value, onChange, o = {}) => field(label, stepper({ value, step: o.step || 0.5, min: o.min ?? -2000, max: o.max ?? 2000, unit: 'mm', digits: 3, label, width: o.width || '110px', onChange }));
  const rows = [];
  if (g.cx != null) {
    rows.push(h('div', { class: 'row wrap' }, mm('X', g.cx, v => upd({ x: v }, `${f.name}: X`)), mm('Y', g.cy, v => upd({ y: v }, `${f.name}: Y`)),
      mm('Diameter', g.dia, v => upd({ dia: v }, `${f.name}: Ø ${v}`), { min: 0.1, step: 0.1 })));
  } else if (g.rect) {
    const [x0, y0, x1, y1] = g.rect;
    const put = (nx0, ny0, w, hh, what) => upd({ rect: [nx0, ny0, nx0 + w, ny0 + hh] }, `${f.name}: ${what}`);
    rows.push(h('div', { class: 'row wrap' }, mm('X', x0, v => put(v, y0, x1 - x0, y1 - y0, 'X')), mm('Y', y0, v => put(x0, v, x1 - x0, y1 - y0, 'Y')),
      mm('Width', +(x1 - x0).toFixed(4), v => put(x0, y0, v, y1 - y0, `width ${v}`), { min: 0.1 }), mm('Length', +(y1 - y0).toFixed(4), v => put(x0, y0, x1 - x0, v, `length ${v}`), { min: 0.1 })));
  } else if (g.a && g.b) {
    rows.push(h('div', { class: 'row wrap' }, mm('Start X', g.a[0], v => upd({ a: [v, g.a[1]] }, `${f.name}: start`)), mm('Start Y', g.a[1], v => upd({ a: [g.a[0], v] }, `${f.name}: start`))),
      h('div', { class: 'row wrap' }, mm('End X', g.b[0], v => upd({ b: [v, g.b[1]] }, `${f.name}: end`)), mm('End Y', g.b[1], v => upd({ b: [g.b[0], v] }, `${f.name}: end`))),
      h('small', { class: 'muted' }, 'Width: the planned tool'));
  } else if (g.text != null) {
    const t = h('input', { class: 'tin', type: 'text', value: g.text, maxlength: '200', 'aria-label': 'Text' });
    t.addEventListener('change', () => { if (t.value.trim()) upd({ text: t.value.trim() }, `${f.name}: text`); });
    rows.push(field('Text', t), h('div', { class: 'row wrap' }, mm('X', g.x, v => upd({ x: v }, `${f.name}: X`)), mm('Y', g.y, v => upd({ y: v }, `${f.name}: Y`)),
      mm('Letter height', g.cap_height, v => upd({ height: v }, `${f.name}: height`), { min: 0.5 })));
  } else if (g.polygon) {
    const xs = g.polygon.map(p => p[0]), ys = g.polygon.map(p => p[1]);
    rows.push(h('small', { class: 'muted' }, `Drawn: ${(Math.max(...xs) - Math.min(...xs)).toFixed(2)} × ${(Math.max(...ys) - Math.min(...ys)).toFixed(2)} mm`));
  }
  if (f.kind === 'profile') {
    rows.push(field('Cut on the', segmented([{ value: 'outside', label: 'Outside', tip: 'The part is inside the line (cut it out)' }, { value: 'inside', label: 'Inside', tip: 'A hole through the part' }], g.side || 'outside', v => upd({ side: v }, `${f.name}: ${v}`), { label: 'Side' })));
  }
  const fr = stockFrame(job.doc().setups[0]);
  rows.push(field('Depth', stepper({ value: f.depth, step: 0.1, min: 0.01, max: +(fr.z + 0.3).toFixed(3), unit: 'mm', digits: 3, label: 'Depth', width: '120px', onChange: v => upd({ depth: v }, `${f.name}: depth ${v}`) })),
    h('small', { class: 'muted' }, f.depth >= fr.z - 1e-6 ? `Through (stock ${fr.z.toFixed(2)} mm)` : `Stock ${fr.z.toFixed(2)} mm`));

  const name = h('input', { class: 'tin fname', type: 'text', value: f.name, maxlength: '80', 'aria-label': 'Feature name' });
  name.addEventListener('change', () => { const v = name.value.trim(); if (v && v !== f.name) upd({ name: v }, `renamed ${f.name}`); });
  return h('div', { class: 'card finsp' },
    h('div', { class: 'row between' }, h('span', { class: 'row', style: { gap: '6px' } }, icon(f.kind === 'engrave' || f.kind === 'vcarve' ? 'text' : f.kind, 16), h('b', {}, KIND_WORD[f.kind] || f.kind)),
      h('span', { class: 'row', style: { gap: '2px' } },
        iconButton({ icon: 'trash', label: 'Remove this feature', onClick: async () => { if (await job.feature({ op: 'remove', id: f.id }, `removed ${f.name}`)) onClose(); } }),
        iconButton({ icon: 'close', label: 'Close', onClick: onClose }))),
    field('Name', name), ...rows, h('div', { class: 'sep' }), matters(app, job, f));
}

/** what matters on the feature, the tolerance and the finish, typed with units; defaults shown */
function matters(app, job, f) {
  const it = f.intent || {};
  const cur = f.matters || 'dontcare';
  let tolU = localStorage.getItem('studio.tolUnit') || 'mm';
  let raU = localStorage.getItem('studio.raUnit') || 'µm';
  const mark = (patch, label) => job.feature({ op: 'mark', id: f.id, matters: cur, tolerance_mm: it.tolerance_mm, finish: it.finish || 'machined', ...(it.ra_um ? { ra_um: it.ra_um } : {}), ...patch }, label);
  const seg = segmented(MATTERS.map(([v, l, sub]) => ({ value: v, label: l, tip: sub })), cur,
    v => job.feature({ op: 'mark', id: f.id, matters: v }, `${f.name}: ${v}`), { label: 'What matters' });
  const tolStep = () => stepper({ value: it.tolerance_mm, step: tolU === 'mm' ? 0.005 : 1, min: 0.0005, max: 10, unit: '', unitScale: unitScale(tolU), digits: digitsOf(TOL_UNITS, tolU), label: 'Tolerance', width: '96px',
    onChange: v => mark({ tolerance_mm: +v.toFixed(5) }, `${f.name}: ±${+v.toFixed(4)} mm`) });
  const tolWrap = h('span', {}, tolStep());
  const tolPick = picker({ items: TOL_UNITS.map(([u]) => ({ value: u, label: u })), value: tolU, label: 'Tolerance unit', width: '72px',
    onChange: u => { tolU = u; localStorage.setItem('studio.tolUnit', u); tolWrap.replaceChildren(tolStep()); } });
  const finChips = chips(FINISHES.map(x => ({ value: x.value, label: x.label, tip: x.sub })), it.ra_um ? null : (it.finish || 'machined'),
    v => job.feature({ op: 'mark', id: f.id, matters: cur, tolerance_mm: it.tolerance_mm, finish: v }, `${f.name}: ${v} finish`), { label: 'Finish' });
  const raNow = it.ra_um || FINISH_RA[it.finish || 'machined'];
  const raStep = () => stepper({ value: raNow, step: raU === 'µm' ? 0.1 : 4, min: 0.05, max: 50, unit: '', unitScale: raScale(raU), digits: digitsOf(RA_UNITS, raU), label: 'Surface roughness Ra', width: '86px',
    onChange: v => mark({ ra_um: +v.toFixed(3) }, `${f.name}: Ra ${+v.toFixed(2)} µm`) });
  const raWrap = h('span', {}, raStep());
  const raPick = picker({ items: RA_UNITS.map(([u]) => ({ value: u, label: u })), value: raU, label: 'Ra unit', width: '72px',
    onChange: u => { raU = u; localStorage.setItem('studio.raUnit', u); raWrap.replaceChildren(raStep()); } });
  const preset = (MATTERS.find(m => m[0] === cur) || [])[2];
  return h('div', { class: 'col', style: { gap: '8px' } },
    h('div', { class: 'fl' }, 'What matters'), seg,
    h('div', { class: 'row wrap', style: { alignItems: 'flex-end' } },
      field('Tolerance ±', h('span', { class: 'row', style: { gap: '4px' } }, tolWrap, tolPick)),
      field('Ra', h('span', { class: 'row', style: { gap: '4px' } }, raWrap, raPick))),
    h('div', { class: 'fl' }, 'Finish'), finChips,
    h('small', { class: 'muted' }, `Default ${((preset || '').split(': ').pop() || '±0.2 mm').replace(' mm', 'mm')} · ${(FINISHES.find(x => x.value === (it.finish || 'machined')) || {}).sub || 'Ra 3.2'}µm`));
}

/** the job's own target date (quantity sits in the job header) */
export function jobIntent(job) {
  const j = job.doc().job || {};
  const d = h('input', { class: 'tin', type: 'text', value: j.deadline || '', inputmode: 'numeric', maxlength: '10', 'aria-label': 'Deadline (YYYY-MM-DD)', style: { width: '112px' } });
  const setDl = async (v, label) => { if (await job.feature({ op: 'job', deadline: v }, label)) job.paint(); };
  d.addEventListener('change', () => {
    const v = d.value.trim();
    if (v && !/^\d{4}-\d{2}-\d{2}$/.test(v)) { toast('Type the date as YYYY-MM-DD', 'warn', { title: 'Deadline' }); return; }
    setDl(v || null, v ? `deadline ${v}` : 'no deadline');
  });
  const iso = x => `${x.getFullYear()}-${String(x.getMonth() + 1).padStart(2, '0')}-${String(x.getDate()).padStart(2, '0')}`;
  const soon = n => { const x = new Date(); x.setDate(x.getDate() + n); return iso(x); };
  return h('div', { class: 'card jobint' },
    h('div', { class: 'row', style: { alignItems: 'flex-end', gap: '8px' } }, field('Deadline', d), h('small', { class: 'muted dlw' }, deadlineWords(j.deadline))),
    h('div', { class: 'row wrap', style: { gap: '4px' } },
      ...[['Tomorrow', 1], ['In a week', 7]].map(([l, n]) => h('button', { class: 'chipbtn', type: 'button', onclick: () => setDl(soon(n), `deadline ${soon(n)}`) }, l)),
      j.deadline ? h('button', { class: 'chipbtn', type: 'button', onclick: () => setDl(null, 'no deadline') }, 'No deadline') : null));
}
