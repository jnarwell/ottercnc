// Part step, feature editing: add holes, pockets, slots, profiles and text on the top face; select
// a feature and edit its size, position and depth; say what matters with a typed tolerance and
// finish in the person's units. Every edit goes through POST /api/jobs/<job>/features (the route
// agents use: studioapi/features.py), so the intent document is the one record.
import { h, icon } from '../core/dom.js';
import { stepper, segmented, chips, field, iconButton } from '../ui/components.js';
import { menu, modal, toast } from '../ui/overlay.js';
import { stockFrame, FINISHES, FONTS, fontOf } from '../ws/doc.js';
import { TOL_UNITS, RA_UNITS, tolUnit, deadlineWords, fmtTol, LEN_SCALE, lenDigits, lenStep, fmtLen, lenText, sizeText } from '../ws/units.js';
import { MATTERS, mattersIntent, recognisedText } from './part_import.js';
import { positionDefault } from '../ws/setups.js';

const KIND_WORD = { hole: 'Hole', pocket: 'Pocket', slot: 'Slot', profile: 'Profile', engrave: 'Engraving', vcarve: 'V-carve', face: 'Face', chamfer: 'Chamfer' };
const FINISH_RA = { any: 6.3, machined: 3.2, smooth: 1.6, fine: 0.8 };
const unitScale = u => (TOL_UNITS.find(x => x[0] === u) || [0, 1])[1];
// one arrow press, in the unit shown (an inch is not a tolerance step)
const TOL_STEP = { mm: 0.005, 'µm': 1, in: 0.0005, thou: 0.5 };
const raScale = u => (RA_UNITS.find(x => x[0] === u) || [0, 1])[1];
const digitsOf = (list, u) => (list.find(x => x[0] === u) || [0, 0, 3])[2];

/** a spot on the part for a new feature of size w × hh that does not sit on the ones already there:
 *  the centre, then the quarters, then the thirds (the person moves it after) */
export function freeSpot(doc, w, hh) {
  const fr = stockFrame(doc.setups[0]);
  const ob = outlineBox(doc) || { x0: fr.x0, y0: fr.y0, x1: fr.x0 + fr.x, y1: fr.y0 + fr.y };
  const taken = doc.setups[0].features.filter(f => !(outlineBox(doc) && f.id === outlineBox(doc).id)).map(f => featBox(f.geometry || {})).filter(Boolean);
  const W = ob.x1 - ob.x0, H = ob.y1 - ob.y0;
  const fx = [0.5, 0.25, 0.75, 1 / 6, 5 / 6], fy = [0.5, 0.25, 0.75, 1 / 6, 5 / 6];
  const cands = [[0.5, 0.5], ...fy.flatMap(y => fx.map(x => [x, y]))];
  const clear = 1;   // mm between features
  for (const [px, py] of cands) {
    const cx = ob.x0 + W * px, cy = ob.y0 + H * py;
    const b = { x0: cx - w / 2 - clear, y0: cy - hh / 2 - clear, x1: cx + w / 2 + clear, y1: cy + hh / 2 + clear };
    const inside = b.x0 >= ob.x0 && b.y0 >= ob.y0 && b.x1 <= ob.x1 && b.y1 <= ob.y1;
    if (inside && !taken.some(t => t.x0 < b.x1 && t.x1 > b.x0 && t.y0 < b.y1 && t.y1 > b.y0)) return [+cx.toFixed(1), +cy.toFixed(1)];
  }
  return [+(ob.x0 + W / 2).toFixed(1), +(ob.y0 + H / 2).toFixed(1)];
}

/** what the person wants added, at a free place on the part. It starts as "don't care" (±0.2 mm,
 *  any finish): the person marks the features that matter, so a first plan is one a router holds */
export function addMenu(job, anchor, onAdded) {
  const doc = job.doc();
  const fr = stockFrame(doc.setups[0]);
  const w = Math.max(4, +(fr.x * 0.3).toFixed(1)), hh = Math.max(4, +(fr.y * 0.3).toFixed(1));
  const thick = +fr.z.toFixed(2);
  const add = async (edit, label, opts) => { const r = await job.feature({ op: 'add', ...edit }, label, opts); if (r) onAdded(r.feature.id); return r; };
  const at = (ww, hgt) => freeSpot(job.doc(), ww, hgt);
  menu([{ head: 'Add on the top face' },
    { label: 'Hole', icon: 'hole', run: () => { const [cx, cy] = at(6, 6); add({ kind: 'hole', x: cx, y: cy, dia: 6, depth: thick }, 'added a hole'); } },
    { label: 'Pocket', icon: 'pocket', run: () => { const [cx, cy] = at(w, hh); add({ kind: 'pocket', rect: [cx - w / 2, cy - hh / 2, cx + w / 2, cy + hh / 2], depth: Math.min(2, thick) }, 'added a pocket'); } },
    { label: 'Slot', icon: 'slot', run: () => { const [cx, cy] = at(w, 6); add({ kind: 'slot', a: [cx - w / 2, cy], b: [cx + w / 2, cy], depth: Math.min(2, thick) }, 'added a slot'); } },
    { label: 'Profile (cut-out)', icon: 'profile', run: () => { const [cx, cy] = at(w, hh); add({ kind: 'profile', rect: [cx - w / 2, cy - hh / 2, cx + w / 2, cy + hh / 2], side: 'inside', depth: thick }, 'added a profile'); } },
    { label: 'Text…', icon: 'text', run: () => askText(job, add) },
    { label: 'V-carved shape', icon: 'vcarve', run: () => { const [cx, cy] = at(w, hh); add({ kind: 'vcarve', rect: [cx - w / 2, cy - hh / 2, cx + w / 2, cy + hh / 2], depth: Math.min(2, thick) }, 'added a V-carved shape'); } },
    { label: 'Chamfer the edge', icon: 'chamfer', run: () => { const o = outlineBox(job.doc()), of = o && featureOf(job.doc(), o.id).geometry; add({ kind: 'chamfer', width: 1, ...(of ? (of.rect ? { rect: of.rect } : { polygon: of.polygon }) : { rect: [fr.x0, fr.y0, fr.x0 + fr.x, fr.y0 + fr.y] }) }, 'added a chamfer'); } },
    { label: 'Face the top', icon: 'face', run: () => add({ kind: 'face', depth: Math.min(0.5, thick / 2) }, 'added facing') },
  ], anchor);
}

/** the font of a text feature: each name in the letters it cuts */
function fontPicker(value, onChange) {
  const el = h('div', { class: 'fontpick', role: 'radiogroup', 'aria-label': 'Font' });
  const bs = FONTS.map(f => h('button', { type: 'button', role: 'radio', 'data-font': f.value, 'aria-checked': String(f.value === value),
    style: { fontFamily: `"cut-${f.value}"`, ...(f.value === 'condensed' ? { fontWeight: '600' } : {}) },
    onclick: () => { value = f.value; bs.forEach(b => b.setAttribute('aria-checked', String(b.dataset.font === value))); if (onChange) onChange(value); } }, f.label));
  el.append(...bs);
  el.get = () => value;
  return el;
}

async function askText(job, add, hint = '', prev = null) {
  const fr = stockFrame(job.doc().setups[0]);
  // what was typed comes back with the reason when the text cannot go on the part (round 2, n5)
  const inp = h('input', { class: 'tin', type: 'text', maxlength: '200', 'aria-label': 'Text to cut', style: { width: '100%' }, value: prev && prev.text ? prev.text : '' });
  const hs = stepper({ value: prev ? prev.height : Math.max(3, Math.min(10, +(fr.y * 0.15).toFixed(1))), step: 0.5, min: 0.5, max: 500, unit: 'mm', digits: 2, label: 'Letter height' });
  const style = segmented([{ value: 'engrave', label: 'Engrave', tip: 'A line along each letter, 0.3 mm deep' }, { value: 'vcarve', label: 'V-carve', tip: 'A V-bit carves the letters, sharp walls' }], prev ? prev.style : 'engrave', null, { label: 'Style' });
  const font = fontPicker(prev && prev.font ? prev.font : 'sans');
  setTimeout(() => inp.focus(), 30);
  const ok = await modal({ title: 'Add text on the top face', ok: 'Add text', body: h('div', { class: 'col', style: { gap: '10px', minWidth: '320px' } }, field('Text', inp), field('Font', font), hint ? h('div', { class: 'note bad' }, hint) : null, h('div', { class: 'row' }, field('Letter height', hs), field('Style', style))) });
  const text = inp.value.trim();
  if (!ok) return;
  if (!text) { askText(job, add, 'Type the text to cut.', { height: hs.get(), style: style.get(), font: font.get() }); return; }
  const ht = hs.get(), sty = style.get();
  // a free line on the part, below the texts already there, so a second text never lands on the first (n6)
  // the cut letters are about one letter height wide each (0.72 put "OTTER" at 9 mm off an 80 mm plate),
  // and the line is kept inside the part on both sides
  const w = Math.min(fr.x - 4, text.length * ht * 1.05 * fontOf({ font: font.get() }).adv / fontOf({ font: font.get() }).cap);
  const [cx, cy] = freeSpot(job.doc(), w, ht);
  const x = Math.max(fr.x0 + 2, Math.min(cx - w / 2, fr.x0 + fr.x - 2 - w));
  let err = null;
  const r = await add({ kind: 'text', text, x: +x.toFixed(1), y: +(cy - ht / 2).toFixed(1), height: ht, style: sty, font: font.get() },
    `added text "${text.slice(0, 20)}"`, { onError: e => { err = e; } });
  if (!r && err) askText(job, add, err, { text, height: ht, style: sty, font: font.get() });
}

/** a length field: the value is mm, shown and typed in the person's units (Units: mm / in) */
export function lenStepper(app, { value, step = 0.5, min = -2000, max = 2000, digits = 3, label, width = '110px', onChange }) {
  const u = app.units();
  return stepper({ value, step: lenStep(u, step), min, max, unit: u, unitScale: LEN_SCALE[u] || 1, digits: lenDigits(u, digits), label, width, onChange });
}

const featureOf = (doc, id) => (doc ? doc.setups.flatMap(s => s.features).find(x => x.id === id) : null) || null;

/** the part's outline (the outside profile) as a box, or null */
function outlineBox(doc) {
  const o = doc.setups[0].features.find(x => x.kind === 'profile' && (x.geometry || {}).side !== 'inside');
  const g = o && o.geometry;
  if (!g) return null;
  if (g.rect) return { x0: g.rect[0], y0: g.rect[1], x1: g.rect[2], y1: g.rect[3], id: o.id };
  if (g.polygon) { const xs = g.polygon.map(p => p[0]), ys = g.polygon.map(p => p[1]); return { x0: Math.min(...xs), y0: Math.min(...ys), x1: Math.max(...xs), y1: Math.max(...ys), id: o.id }; }
  return null;
}
/** a feature's footprint as a box, or null (text has none worth checking) */
function featBox(g) {
  if (g.cx != null) return { x0: g.cx - g.dia / 2, y0: g.cy - g.dia / 2, x1: g.cx + g.dia / 2, y1: g.cy + g.dia / 2 };
  if (g.rect) return { x0: g.rect[0], y0: g.rect[1], x1: g.rect[2], y1: g.rect[3] };
  if (g.a && g.b) { const r = (g.width || 0) / 2; return { x0: Math.min(g.a[0], g.b[0]) - r, y0: Math.min(g.a[1], g.b[1]) - r, x1: Math.max(g.a[0], g.b[0]) + r, y1: Math.max(g.a[1], g.b[1]) + r }; }
  if (g.polygon) { const xs = g.polygon.map(p => p[0]), ys = g.polygon.map(p => p[1]); return { x0: Math.min(...xs), y0: Math.min(...ys), x1: Math.max(...xs), y1: Math.max(...ys) }; }
  // text: about 0.72 of the letter height per character (the same estimate doc.js outline() draws)
  if (g.paths) { const q = g.paths.flat(), xs = q.map(p => p[0]), ys = q.map(p => p[1]); return { x0: Math.min(...xs), y0: Math.min(...ys), x1: Math.max(...xs), y1: Math.max(...ys) }; }
  if (g.text != null) return { x0: g.x, y0: g.y, x1: g.x + String(g.text).length * g.cap_height * fontOf(g).adv / fontOf(g).cap, y1: g.y + g.cap_height };
  return null;
}

/** the inspector for one feature: name, size, depth, what matters, tolerance and finish */
export function featureInspector(app, job, f, { onClose }) {
  const g = f.geometry || {};
  const u = app.units();
  // a fixture's features are designed from the part (intent/fixture.py): shown, never edited or marked
  if (job.doc().setups[0].role === 'fixture') return fixtureFeature(app, f, onClose);
  // every edit is built from the feature as it is when the edit is sent, not as this form drew it:
  // typing X, Tab, Y, Tab keeps both (each waits for the one before)
  const upd = (patch, label) => job.feature(d => {
    const lf = featureOf(d, f.id);
    if (!lf) return null;
    return { op: 'update', id: f.id, ...(typeof patch === 'function' ? patch(lf.geometry || {}, lf) : patch) };
  }, label);
  const mm = (label, value, onChange, o = {}) => field(`${label}`, lenStepper(app, { value, step: o.step || 0.5, min: o.min ?? -2000, max: o.max ?? 2000, label, width: o.width || '110px', onChange }));
  const rows = [];
  if (g.cx != null) {
    rows.push(h('div', { class: 'row wrap' }, mm('X', g.cx, v => upd({ x: v }, `${f.name}: X`)), mm('Y', g.cy, v => upd({ y: v }, `${f.name}: Y`)),
      mm('Diameter', g.dia, v => upd({ dia: v }, `${f.name}: Ø ${lenText(v, u, 2)}`), { min: 0.1, max: 500, step: 0.1 })));
  } else if (g.rect) {
    const [x0, y0, x1, y1] = g.rect;
    // fn(x0, y0, width, length) -> the new [x0, y0, width, length], from the rect as it is now
    const put = (fn, what) => upd(lg => { const [a0, b0, a1, b1] = lg.rect; const [nx, ny, w, hh] = fn(a0, b0, a1 - a0, b1 - b0); return { rect: [nx, ny, nx + w, ny + hh] }; }, `${f.name}: ${what}`);
    rows.push(h('div', { class: 'row wrap' }, mm('X', x0, v => put((a, b, w, hh) => [v, b, w, hh], 'X')), mm('Y', y0, v => put((a, b, w, hh) => [a, v, w, hh], 'Y')),
      mm('Width', +(x1 - x0).toFixed(4), v => put((a, b, w, hh) => [a, b, v, hh], `width ${lenText(v, u, 2)}`), { min: 0.1 }),
      mm('Length', +(y1 - y0).toFixed(4), v => put((a, b, w) => [a, b, w, v], `length ${lenText(v, u, 2)}`), { min: 0.1 })));
  } else if (g.a && g.b) {
    rows.push(h('div', { class: 'row wrap' }, mm('Start X', g.a[0], v => upd(lg => ({ a: [v, lg.a[1]] }), `${f.name}: start`)), mm('Start Y', g.a[1], v => upd(lg => ({ a: [lg.a[0], v] }), `${f.name}: start`))),
      h('div', { class: 'row wrap' }, mm('End X', g.b[0], v => upd(lg => ({ b: [v, lg.b[1]] }), `${f.name}: end`)), mm('End Y', g.b[1], v => upd(lg => ({ b: [lg.b[0], v] }), `${f.name}: end`))),
      h('div', { class: 'row wrap' }, field('Width', stepper({ value: g.width ?? null, allowEmpty: true, step: lenStep(u, 0.5), min: 0.1, max: 500, unit: u, unitScale: LEN_SCALE[u] || 1, digits: lenDigits(u, 3), label: 'Width', width: '110px', placeholder: 'tool',
        onChange: v => upd({ width: v }, v == null ? `${f.name}: width of the tool` : `${f.name}: width ${lenText(v, u, 2)}`) }))),
      h('small', { class: 'muted' }, g.width ? 'Cut with a smaller tool and finished to the width.' : 'Empty: one pass, as wide as the planned tool.'));
  } else if (g.text != null) {
    const t = h('input', { class: 'tin', type: 'text', value: g.text, maxlength: '200', 'aria-label': 'Text' });
    t.addEventListener('change', () => { if (t.value.trim()) upd({ text: t.value.trim() }, `${f.name}: text`); });
    rows.push(field('Text', t), field('Font', fontPicker(fontOf(g).value, v => upd({ font: v }, `${f.name}: font`))), h('div', { class: 'row wrap' }, mm('X', g.x, v => upd({ x: v }, `${f.name}: X`)), mm('Y', g.y, v => upd({ y: v }, `${f.name}: Y`)),
      mm('Letter height', g.cap_height, v => upd({ height: v }, `${f.name}: height`), { min: 0.5 })));
  } else if (g.polygon) {
    const xs = g.polygon.map(p => p[0]), ys = g.polygon.map(p => p[1]);
    rows.push(h('small', { class: 'muted' }, `Drawn: ${sizeText([Math.max(...xs) - Math.min(...xs), Math.max(...ys) - Math.min(...ys)], u, 2)}`));
  }
  // a feature that sits off the part makes the blank grow to reach it: say so where it is typed
  const ob = outlineBox(job.doc()), fb = featBox(g);
  if (ob && fb && ob.id !== f.id && (fb.x1 <= ob.x0 || fb.x0 >= ob.x1 || fb.y1 <= ob.y0 || fb.y0 >= ob.y1)) {
    rows.push(h('div', { class: 'card warn' }, `Off the part: the outline spans X ${fmtLen(ob.x0, u, 1)} to ${fmtLen(ob.x1, u, 1)}, Y ${fmtLen(ob.y0, u, 1)} to ${fmtLen(ob.y1, u, 1)} ${u}. The blank grows to reach this feature.`));
  }
  if ((f.kind === 'pocket' || f.kind === 'vcarve') && g.text == null) {
    rows.push(field('Cut with', segmented([{ value: 'pocket', label: 'Flat cutter', tip: 'A flat floor and straight walls; inside corners as round as the cutter' }, { value: 'vcarve', label: 'V-bit', tip: 'Sloped walls and sharp corners: logos and signs. Depth is the deepest it may go' }], f.kind, v => upd({ as: v }, `${f.name}: ${v === 'vcarve' ? 'V-bit' : 'flat cutter'}`), { label: 'Cut with' })));
  }
  if (f.kind === 'chamfer') rows.push(h('div', { class: 'row wrap' }, mm('Bevel', g.width, v => upd({ width: v }, `${f.name}: ${lenText(v, u, 2)} bevel`), { min: 0.05, max: 10, step: 0.1 })));
  if (f.kind === 'profile') {
    rows.push(field('Cut on the', segmented([{ value: 'outside', label: 'Outside', tip: 'The part is inside the line (cut it out)' }, { value: 'inside', label: 'Inside', tip: 'A hole through the part' }], g.side || 'outside', v => upd({ side: v }, `${f.name}: ${v}`), { label: 'Side' })));
  }
  const fr = stockFrame(job.doc().setups[0]);
  const depthF = field(f.depth >= fr.z - 1e-6 ? 'Depth (through)' : `Depth of ${+fmtLen(fr.z, u, 2)}`, lenStepper(app, { value: f.depth, step: 0.1, min: 0.01, max: +(fr.z + 0.3).toFixed(3), label: 'Depth', width: '120px', onChange: v => upd({ depth: v }, `${f.name}: depth ${lenText(v, u, 2)}`) }));
  // beside a number that stands alone on its row (a hole's diameter, a text's height), else on its own
  const lastRow = [...rows].reverse().find(r => r.classList.contains('wrap'));
  if (f.kind === 'chamfer') { /* its depth follows from the bevel and the V-bit's angle */ } else if (lastRow && lastRow === rows[rows.length - 1] && lastRow.children.length % 2) lastRow.append(depthF); else rows.push(depthF);

  const name = h('input', { class: 'tin fname', type: 'text', value: f.name, maxlength: '80', 'aria-label': 'Feature name' });
  name.addEventListener('change', () => { const v = name.value.trim(); if (v && v !== f.name) upd({ name: v }, `renamed ${f.name}`); });
  const remove = async () => {
    const label = `removed ${f.name}`;
    if (!(await job.feature({ op: 'remove', id: f.id }, label))) return;
    onClose();
    // the feature is one Undo away (Edit > Undo, Cmd+Z), and the toast says so with the button
    const undoB = h('button', { class: 'btn sm', type: 'button', onclick: () => { if (app.undo.undoLabel() === label) { app.undo.undo(); job.paint(); } undoB.closest('.toast') && undoB.closest('.toast').remove(); } }, 'Undo');
    toast(`Removed ${f.name}.`, 'info', { title: 'Part', actions: [undoB] });
  };
  return h('div', { class: 'card finsp' },
    h('div', { class: 'row between' }, h('span', { class: 'row grow', style: { gap: '6px' }, 'data-tip': KIND_WORD[f.kind] || f.kind }, icon(g.text != null ? 'text' : f.kind, 16), name),
      h('span', { class: 'row', style: { gap: '2px' } },
        iconButton({ icon: 'trash', label: 'Remove this feature', onClick: remove }),
        iconButton({ icon: 'close', label: 'Close', onClick: onClose }))),
    ...rows, h('div', { class: 'sep' }), recognisedNote(f), matters(app, job, f));
}

function recognisedNote(f) {
  const t = recognisedText(f);
  return t ? h('div', { class: 'note', 'data-recognised': f.recognised.label }, t) : null;
}

/** a feature of a fixture OtterCNC designed: what it is, read only (the server refuses edits and marks on it) */
function fixtureFeature(app, f, onClose) {
  const u = app.units(), g = f.geometry || {}, it = f.intent || {};
  const fb = featBox(g);
  return h('div', { class: 'card finsp', 'data-fixture-feature': f.id },
    h('div', { class: 'row between' }, h('span', { class: 'row', style: { gap: '6px' } }, icon(f.kind, 16), h('b', {}, f.name)),
      iconButton({ icon: 'close', label: 'Close', onClick: onClose })),
    fb ? h('div', { class: 'note' }, `${sizeText([fb.x1 - fb.x0, fb.y1 - fb.y0], u, 2)}, ${lenText(f.depth, u, 2)} deep, to ±${fmtTol(it.tolerance_mm)}`) : null,
    h('small', { class: 'muted' }, 'Designed from the part and this machine: its size and tolerance follow the part\'s. Change the part\'s features to change it.'));
}

/** what matters on the feature, the tolerance and the finish, typed with units; defaults shown */
function matters(app, job, f) {
  const it = f.intent || {};
  const cur = f.matters || 'dontcare';
  let tolU = tolUnit();   // the person's choice, else their length units
  let raU = localStorage.getItem('studio.raUnit') || 'µm';
  const mark = (patch, label) => job.feature(d => {
    const lf = featureOf(d, f.id);
    if (!lf) return null;
    const li = lf.intent || {};
    return { op: 'mark', id: f.id, matters: lf.matters || 'dontcare', tolerance_mm: li.tolerance_mm, finish: li.finish || 'machined', ...(li.ra_um ? { ra_um: li.ra_um } : {}), ...patch };
  }, label);
  const seg = segmented(MATTERS.map(([v, l, sub]) => ({ value: v, label: l, tip: sub })), cur,
    v => job.feature({ op: 'mark', id: f.id, matters: v }, `${f.name}: ${v}`), { label: 'What matters' });
  const tolStep = () => stepper({ value: it.tolerance_mm, step: TOL_STEP[tolU] || 1, min: 0.0005, max: 10, unit: '', unitScale: unitScale(tolU), digits: digitsOf(TOL_UNITS, tolU), label: 'Tolerance', width: '96px',
    onChange: v => mark({ tolerance_mm: +v.toFixed(5) }, `${f.name}: ±${fmtTol(v, tolU)}`) });
  const tolWrap = h('span', {}, tolStep());
  // the units beside each number: a small segmented control, every choice in sight (no dropdown, G14)
  const tolPick = segmented(TOL_UNITS.map(([u]) => ({ value: u, label: u })), tolU,
    u => { tolU = u; localStorage.setItem('studio.tolUnit', u); tolWrap.replaceChildren(tolStep()); if (posWrap) posWrap.replaceChildren(posStep()); }, { label: 'Tolerance unit' });
  let posWrap = null;
  const finChips = chips(FINISHES.map(x => ({ value: x.value, label: x.label, tip: x.sub })), it.ra_um ? null : (it.finish || 'machined'),
    v => mark({ finish: v, ra_um: undefined }, `${f.name}: ${v} finish`), { label: 'Finish' });
  const raNow = it.ra_um || FINISH_RA[it.finish || 'machined'];
  const raStep = () => stepper({ value: raNow, step: raU === 'µm' ? 0.1 : 4, min: 0.05, max: 50, unit: '', unitScale: raScale(raU), digits: digitsOf(RA_UNITS, raU), label: 'Surface roughness Ra', width: '86px',
    onChange: v => mark({ ra_um: +v.toFixed(3) }, `${f.name}: Ra ${+v.toFixed(2)} µm`) });
  const raWrap = h('span', {}, raStep());
  // a setup held by a fixture OtterCNC designs: where the feature must sit relative to the faces it
  // is held by, apart from its size (intent/fixture.py); ISO 2768-m until the person says otherwise
  const held = ((job.doc() || {}).setups || [])[0] && job.doc().setups[0].held;
  const posNow = held ? (it.position_mm || positionDefault(held.x, held.y)) : null;
  const posStep = () => stepper({ value: posNow, step: (TOL_STEP[tolU] || 1) * 2, min: 0.001, max: 10, unit: '', unitScale: unitScale(tolU), digits: digitsOf(TOL_UNITS, tolU), label: 'Position', width: '96px',
    onChange: v => job.feature({ op: 'mark', id: f.id, position_mm: +v.toFixed(5) }, `${f.name}: position ±${fmtTol(v, tolU)}`) });
  const raPick = segmented(RA_UNITS.map(([u]) => ({ value: u, label: u })), raU,
    u => { raU = u; localStorage.setItem('studio.raUnit', u); raWrap.replaceChildren(raStep()); }, { label: 'Ra unit' });
  return h('div', { class: 'col', style: { gap: '8px' } },
    h('div', { class: 'fl' }, 'What matters'), seg,
    h('div', { class: 'row wrap', style: { alignItems: 'flex-end' }, 'data-tip': `Default for ${(MATTERS.find(m => m[0] === cur) || [])[1]}: ±${fmtTol((mattersIntent(cur) || { tolerance_mm: 0.2 }).tolerance_mm, tolU)}${cur === 'tolerance' ? ', wider on a machine that cannot hold it' : ''}` },
      field(held ? 'Size ±' : 'Tolerance ±', h('span', { class: 'row', style: { gap: '4px' } }, tolWrap, tolPick)),
      held ? field('Position ±', (posWrap = h('span', { class: 'row', style: { gap: '4px' }, 'data-field': 'position' }, posStep()))) : null),
    held ? h('small', { class: 'muted' }, `Position: how far it may sit from where it should, measured from the faces this setup is held by. Default ±${fmtTol(positionDefault(held.x, held.y), tolU)} (ISO 2768-m).`) : null,
    // one control for the surface: a named finish, or its exact roughness (Ra) beside it, not two separate fields
    h('div', { class: 'fl' }, 'Finish'), h('div', { class: 'row wrap', style: { gap: '8px', alignItems: 'center' } }, finChips,
      h('span', { class: 'row', style: { gap: '4px', alignItems: 'center' } }, h('small', { class: 'muted' }, 'or Ra'), raWrap, raPick)));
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
