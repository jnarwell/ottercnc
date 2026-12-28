// Adding a cutter as a setup sheet (js/ui/setup.js): kind, size, flutes, cutting length, what it is
// made of, then the cutter drawn from the answers. One question a page, like every other setup.
// The cutting length has no default: makers' lengths differ for the same size, and the planner checks
// every cut's depth against it.
import { runSetup } from '../ui/setup.js';
import { cutterArt } from '../ui/cutter_art.js';
import { cutterName, cutterSub, fraction } from '../ws/toollib.js';
import { lenText } from '../ws/units.js';

export const KIND_TILES = [
  { value: 'flat', title: 'Flat end mill', like: { dia_mm: 6, flutes: 2, flute_len_mm: 14, stickout_mm: 19 } },
  { value: 'ball', title: 'Ball end mill', like: { dia_mm: 6, flutes: 2, flute_len_mm: 14, stickout_mm: 19 } },
  { value: 'vee', title: 'V-bit', like: { dia_mm: 10, flutes: 2, angle_deg: 60, stickout_mm: 17 } },
  { value: 'drill', title: 'Twist drill', like: { dia_mm: 5, flutes: 2, angle_deg: 118, flute_len_mm: 16, stickout_mm: 19 } },
  { value: 'chamfer', title: 'Chamfer mill', like: { dia_mm: 10, flutes: 4, angle_deg: 90, stickout_mm: 17 } },
  { value: 'spot', title: 'Spot drill', like: { dia_mm: 8, flutes: 2, angle_deg: 90, flute_len_mm: 12, stickout_mm: 19 } },
];
const INCHES = [1 / 32, 1 / 16, 1 / 8, 3 / 16, 1 / 4, 3 / 8, 1 / 2].map(v => +(v * 25.4).toFixed(4));
const METRIC = [1, 2, 3, 4, 6, 8, 10];
const ANGLES = { vee: [30, 45, 60, 90, 120], chamfer: [60, 82, 90, 120], spot: [90, 120, 142], drill: [118, 135, 140] };
const MADE_OF = [['carbide', 'Carbide'], ['HSS', 'High-speed steel'], ['cobalt', 'Cobalt'], ['diamond', 'Diamond']];
const POINTED = new Set(['vee', 'chamfer', 'spot', 'drill']);
const CONE_ONLY = new Set(['vee', 'chamfer']);   // the cutting edges are the cone itself: no length to ask

/** the tool the answers describe, as POST /api/tools takes it (lengths typed in the shop's units) */
export function toolFromAnswers(s, unit = 'mm', known = []) {
  const k = s.known && s.known !== 'new' ? known.find(t => t.key === s.known) : null;
  if (k) return { key: k.key };
  const mm = v => +(unit === 'in' ? v * 25.4 : v).toFixed(4);
  const dia = s.size === 'other' ? mm(s.dia) : +s.size;
  const angle = POINTED.has(s.kind) ? +(s.angle === 'other' ? s.anglev : s.angle) : null;
  const cone = angle ? dia / 2 / Math.tan((angle * Math.PI) / 360) : 0;
  const flute = CONE_ONLY.has(s.kind) ? +cone.toFixed(2) : mm(s.length);
  const t = { kind: s.kind, dia_mm: dia, flutes: s.kind === 'drill' ? 2 : +s.flutes, flute_len_mm: flute,
    stickout_mm: s.stick != null ? mm(s.stick) : +(flute + 2.3).toFixed(1), tool_material: s.made || 'carbide', coating: 'uncoated', count: 1 };
  if (angle) t.angle_deg = angle;
  return { ...t, name: cutterName(t) };
}

export function addToolFlow(app, { rows = [], add }) {
  const u = app.units();
  const spare = kind => rows.filter(t => !t.in_library && t.kind === kind);
  const isNew = s => !s.known || s.known === 'new' || !spare(s.kind).some(t => t.key === s.known);
  const shown = s => { const t = toolFromAnswers(isNew(s) ? { ...s, known: null } : s, u, rows); return t.kind ? t : rows.find(r => r.key === t.key); };
  const [first, second] = u === 'in' ? [INCHES, METRIC] : [METRIC, INCHES];
  const field = (key, max, extra = {}) => ({ type: 'field', key, unit: u, number: true, min: u === 'in' ? 0.004 : 0.1, max: u === 'in' ? +(max / 25.4).toFixed(2) : max, ...extra });
  return {
    id: 'add-tool', title: 'Add a cutter', state: { flutes: null }, closable: true,
    steps: [
      { id: 'kind', title: 'What kind of cutter is it?', line: 'Match the shape of its tip.',
        body: { type: 'choice', grid: true, key: 'kind', options: KIND_TILES.map(k => ({ value: k.value, title: k.title, art: () => cutterArt({ kind: k.value, ...k.like }, { w: 90, h: 84, pxmm: 3.4 }) })) },
        onNext: s => { s.known = null; } },
      { id: 'known', when: s => spare(s.kind).length > 0, title: 'Is it one of these?', line: 'OtterCNC already has the maker\'s cutting data for them.',
        body: { type: 'choice', key: 'known', options: s => [...spare(s.kind).map(t => ({ value: t.key, title: cutterName(t), sub: `${cutterSub(t)}, Carbide 3D #${t.key}` })), { value: 'new', title: 'A different one' }] } },
      { id: 'size', when: isNew, title: 'What is its cutting diameter?', line: 'It is usually marked on the shank.',
        body: { type: 'choice', grid: true, compact: true, key: 'size', options: [...first, ...second].map(v => ({ value: v, title: fraction(v, 'mm') })).concat({ value: 'other', title: 'Another size' }) } },
      { id: 'dia', when: s => isNew(s) && s.size === 'other', title: 'What is its cutting diameter?', line: 'Type the size it is sold as; you can measure it later.', body: field('dia', 50) },
      { id: 'angle', when: s => isNew(s) && POINTED.has(s.kind), title: 'What is the angle of its point?', line: 'The full angle, from one side of the tip to the other.',
        body: { type: 'choice', grid: true, compact: true, key: 'angle', options: s => (ANGLES[s.kind] || []).map(v => ({ value: v, title: `${v}°` })).concat({ value: 'other', title: 'Another angle' }) } },
      { id: 'anglev', when: s => isNew(s) && POINTED.has(s.kind) && s.angle === 'other', title: 'What is the angle of its point?', line: 'The full angle, from one side of the tip to the other.',
        body: { type: 'field', key: 'anglev', number: true, unit: '°', min: 10, max: 179 } },
      { id: 'flutes', when: s => isNew(s) && s.kind !== 'drill', title: 'How many flutes?', line: 'Count the cutting edges at the tip.',
        body: { type: 'choice', grid: true, compact: true, key: 'flutes', options: [1, 2, 3, 4, 5, 6].map(n => ({ value: n, title: String(n) })) } },
      { id: 'length', when: s => isNew(s) && !CONE_ONLY.has(s.kind), title: 'How long are the cutting edges?', line: 'From the tip to where the flutes end; no cut is planned deeper than this.',
        body: field('length', 150, { placeholder: u === 'in' ? '0.75' : '19' }) },
      { id: 'made', when: isNew, title: 'What is it made of?', line: 'Most router bits and end mills are carbide, and most twist drills are high-speed steel.',
        body: { type: 'choice', key: 'made', options: MADE_OF.map(([value, title]) => ({ value, title })) } },
      { id: 'add', title: s => (shown(s) ? cutterName(shown(s)) : 'Your cutter'), line: 'Plans can use it as soon as you add it.', next: 'Add it',
        visual: { view: (el, ctx) => { const t = shown(ctx.state); if (t) el.append(cutterArt(t, { w: 220, h: 170, pxmm: 14 })); } },
        body: { type: 'review', rows: s => { const t = shown(s); if (!t) return []; const nw = isNew(s); return [
          { label: 'Diameter', value: fraction(t.dia_mm, u), step: nw ? 'size' : 'known' },
          t.angle_deg ? { label: 'Point', value: `${t.angle_deg}°`, step: nw ? 'angle' : null } : null,
          { label: 'Flutes', value: t.flutes, step: nw && s.kind !== 'drill' ? 'flutes' : null },
          CONE_ONLY.has(t.kind) ? null : { label: 'Cutting length', value: lenText(t.flute_len_mm, u, 1), step: nw ? 'length' : null },
        ].filter(Boolean); } } },
    ],
    async onDone(s) { await add(toolFromAnswers(isNew(s) ? { ...s, known: null } : s, u, rows)); },
  };
}
export const runAddTool = (app, opts) => runSetup(app, addToolFlow(app, opts));
