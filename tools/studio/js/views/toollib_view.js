// Machines > Tools and gauges: the one list of what the shop has. Cutters (GET /api/tools) drawn to one
// scale, gauges and other equipment (settings.equipment). Press a cutter for its details; press a
// gauge to say you have it. Plans and tests use only what is here. A tool is the shop's, for every
// machine, unless its details say it is kept for one. A Haas's cutters are its control's tool table.
import { h, icon } from '../core/dom.js';
import { button, stepper, picker, field } from '../ui/components.js';
import { toast, modal } from '../ui/overlay.js';
import { cutterArt } from '../ui/cutter_art.js';
import { KINDS, cutterName, cutterSub, testCutters, toolTag, diaText } from '../ws/toollib.js';
import { lenText, lenStep, lenDigits, LEN_SCALE } from '../ws/units.js';
import { MATERIALS, loadTools } from '../ws/doc.js';
import { isHaas } from '../ws/control_haas.js';
import { GAUGES } from '../flows/firstrun.js';
import { runAddTool } from '../flows/add_tool.js';

const GROUPS = () => [...new Set(MATERIALS.map(m => m.group))];
const HOLDER_WORD = { 'router-collet': 'Router collet', 'er-collet': 'ER collet', 'shrink-fit': 'Shrink fit', other: 'Other holder' };
const CONE = new Set(['vee', 'chamfer']);
const POINTED = new Set(['vee', 'chamfer', 'drill', 'spot']);
const cap = s => String(s).charAt(0).toUpperCase() + String(s).slice(1);

export function toolLibrary(app, { paint, onBack, machine = () => null }) {
  const st = { rows: null, meta: null, err: null, busy: false };

  // the machine the page was opened from decides whose tools these are when it is a Haas
  const haasId = () => { const a = machine() || (app.settings() || {}).active_machine; return a && isHaas(app, a) ? a : null; };
  const mid = () => machine() || (app.settings() || {}).active_machine || null;
  const q = () => (mid() ? `?machine=${encodeURIComponent(mid())}` : '');
  const machines = () => ((app.settings() || {}).machines || []);
  const nameOf = id => (machines().find(m => m.id === id) || {}).name || id;

  async function load() {
    const r = await app.get(`/api/tools${q()}`);
    st.rows = r.ok ? r.data.tools : [];
    st.meta = r.ok ? r.data : null;
    st.err = r.ok ? null : r.error;
    paint();
  }
  async function done(r, msg) {
    if (!r.ok) { toast(r.error, 'bad', { title: 'Tools and gauges' }); return false; }
    if (msg) toast(msg, 'ok');
    await loadTools();
    await load();
    await syncTests();
    return true;
  }
  /** a test asks for "a 1/4 in 3-flute flat end mill": the shop has one when any of its cutters is one */
  async function syncTests() {
    if (st.meta && st.meta.from_control) return;
    const have = new Set((app.settings() || {}).equipment || []), was = [...have].sort().join();
    for (const [id, on] of testCutters(st.rows || [])) { if (on) have.add(id); else have.delete(id); }
    if ([...have].sort().join() !== was) await app.saveSettings({ equipment: [...have] });
  }

  // ---------------------------------------------------------------- the page
  function render() {
    const title = h('div', { class: 'row between' }, h('h2', {}, 'Tools and gauges'), onBack ? button('Back to the machine', { icon: 'machine', onClick: onBack }) : null);
    if (!st.rows) { load(); return h('div', { class: 'tlib' }, title, h('p', { class: 'lead' }, st.err || 'Loading…')); }
    const ctl = !!(st.meta && st.meta.from_control);
    const mine = st.rows.filter(t => t.in_library);
    const u = app.units();
    const card = t => {
      const only = (t.machines || []).filter(id => machines().some(m => m.id === id));
      const note = t.count === 0 ? 'None left' : only.length ? `${only.map(nameOf).join(', ')} only` : '';
      const b = h('button', { class: `tcard${t.for_this === false || t.count === 0 ? ' away' : ''}`, type: 'button', 'data-tool': t.key },
        h('span', { class: 'ta' }, cutterArt(t, { w: 104, h: 104, pxmm: 3.6 })),
        h('b', {}, ctl ? `${t.key}, ${diaText(t.dia_mm, u)}` : cutterName(t)), h('small', {}, ctl ? `${(KINDS.find(k => k[0] === t.kind) || [])[1] || t.kind}, ${cutterSub(t)}` : cutterSub(t)),
        note ? h('small', { class: 'tn' }, note) : null);
      b.addEventListener('click', () => details(t));
      return b;
    };
    const have = new Set((app.settings() || {}).equipment || []);
    const gauge = o => {
      const b = h('button', { class: 'eqtile', type: 'button', 'aria-pressed': String(have.has(o.eq)), 'data-value': o.value, disabled: st.busy || null },
        h('span', { class: 'tick' }, icon('fl-checkmark', 12)), icon(o.icon, 28), h('b', {}, o.title));
      b.addEventListener('click', async () => {
        st.busy = true; paint();
        const next = new Set(have);
        if (next.has(o.eq)) next.delete(o.eq); else next.add(o.eq);
        try { await app.saveSettings({ equipment: [...next] }); } finally { st.busy = false; paint(); }
      });
      return b;
    };
    const plus = h('button', { class: 'tcard add', type: 'button', 'data-tool': 'new' }, h('span', { class: 'ta' }, icon('plus', 28)), h('b', {}, 'Add a cutter'));
    plus.addEventListener('click', addOne);
    return h('div', { class: 'tlib' }, title,
      h('p', { class: 'lead' }, 'Plans and tests use only what you have here.'),
      h('h3', { class: 'subh' }, 'Cutters'),
      ctl ? h('p', { class: 'note' }, mine.length ? 'Read from the control\'s tool table: load tools and set their offsets there.' : 'The control reported no tools with a diameter: set the tool offsets at the control, then read it again.') : null,
      h('div', { class: 'tcards' }, mine.map(card), ctl ? null : plus),
      h('h3', { class: 'subh' }, 'Gauges and equipment'),
      h('div', { class: 'eqtiles' }, GAUGES.filter(o => (ctl ? !o.router : !o.mill)).map(gauge)));
  }

  const addOne = () => runAddTool(app, { rows: st.rows || [], add: async tool => { const r = await app.post('/api/tools', { tool: fromCatalog(tool) }); await done(r, r.ok ? `Added ${cutterName(r.data.tool)}` : ''); } });
  /** a cutter OtterCNC has cutting data for comes with its own numbers */
  function fromCatalog(tool) {
    const t = tool.kind ? null : (st.rows || []).find(x => x.key === tool.key);
    return t ? { key: t.key, name: t.name, kind: t.kind, dia_mm: t.dia_mm, flutes: t.flutes, flute_len_mm: t.flute_len_mm, angle_deg: t.angle_deg,
      stickout_mm: CONE.has(t.kind) ? t.flute_len_mm : +(t.flute_len_mm + 2.3).toFixed(1), count: 1 } : tool;
  }

  // ---------------------------------------------------------------- one cutter, in a box of its own
  async function details(t) {
    const v = { ...t, dia_mm: t.nominal_dia_mm ?? t.dia_mm, name: cutterName(t) }, m = {};
    const ctl = !!t.control, cone = CONE.has(t.kind), u = app.units();
    const len = o => (o.unit === undefined ? { unit: u, unitScale: LEN_SCALE[u] || 1, step: lenStep(u, o.step || 0.1), digits: lenDigits(u, o.digits ?? 3) } : { unit: o.unit, step: o.step || 1, digits: o.digits ?? 0 });
    const num = (label, k, o = {}, to = v) => field(label, stepper({ value: to === v ? v[k] ?? null : null, allowEmpty: to === m, placeholder: to === m ? 'Not measured' : '', min: o.min ?? 0.01, max: o.max || 200, ...len(o), label, onChange: x => { to[k] = x; draw(); } }));
    const pick = (label, k, items) => field(label, picker({ items, value: v[k], label, onChange: x => { v[k] = x; draw(); } }));
    // the drawing follows the numbers as they change
    const pic = h('div', { class: 'tpic' }), draw = () => pic.replaceChildren(cutterArt(v, { w: 150, h: 210, pxmm: 5, collet: true }));
    draw();
    const words = list => list.map(c => ({ value: c, label: cap(c) }));
    const name = h('input', { class: 'tin', type: 'text', value: v.name, maxlength: '80', 'aria-label': 'Name' });
    const said = v.name;
    const here = machines().filter(x => !isHaas(app, x.id));
    v.only = (t.machines || []).find(id => here.some(x => x.id === id)) || '*';
    v.mat = t.materials && t.materials.length ? t.materials[0] : '*';
    const bend = t.learn && t.learn.deflection_tool_mm_per_n, last = t.measured;
    const body = h('div', { class: 'tbox' },
      pic,
      h('div', { class: 'tgrid' },
        ctl ? field('Tool number', h('span', { class: 'mono' }, t.key)) : h('div', { class: 'full' }, field('Name', name)),
        ctl ? pick('Kind', 'kind', KINDS.map(([value, label]) => ({ value, label }))) : null,
        ctl ? field('Diameter', h('span', { class: 'mono', 'data-tip': 'From the control\'s diameter offset' }, diaText(t.dia_mm, u))) : num('Diameter', 'dia_mm', { max: 50 }),
        num('Flutes', 'flutes', { unit: '', min: 1, max: 8 }),
        cone ? null : num('Cutting length', 'flute_len_mm', { step: 0.5 }),
        num('Stick-out', 'stickout_mm', { step: 0.5 }),
        POINTED.has(t.kind) || ctl ? num('Point angle', 'angle_deg', { unit: '°', min: 1, max: 179, digits: 1 }) : null,
        pick('Made of', 'tool_material', words(st.meta.tool_materials)), pick('Coating', 'coating', words(st.meta.coatings)),
        pick('Held in', 'holder', st.meta.holders.map(c => ({ value: c, label: HOLDER_WORD[c] || c }))),
        pick('Cuts', 'mat', [{ value: '*', label: 'Any material' }, ...GROUPS().map(g => ({ value: g, label: `${g} only` }))]),
        ctl || here.length < 2 && v.only === '*' ? null : pick('Used on', 'only', [{ value: '*', label: 'Every machine' }, ...here.map(x => ({ value: x.id, label: `${x.name} only` }))]),
        ctl ? null : num('How many', 'count', { unit: '', min: 0, max: 999 }),
        h('h3', { class: 'subh full' }, 'Measured'),
        num('Diameter', 'dia_mm', { step: 0.001, digits: 4, max: 50 }, m), num('Runout', 'runout_um', { unit: 'µm', min: 0, max: 1000 }, m),
        last ? h('small', { class: 'muted full' }, `Last: ${[last.dia_mm != null ? lenText(last.dia_mm, u, 3) : null, last.runout_um != null ? `runout ${last.runout_um} µm` : null].filter(Boolean).join(', ') || 'stick-out only'}, ${String(last.at).slice(0, 10)}`) : null,
        bend ? h('small', { class: 'muted full', 'data-tip': bend.source }, `A test measured its bend: ${(bend.value * 1000).toFixed(3)} µm/N at ${lenText(bend.stickout_mm, u, 1)} stick-out`) : null,
        ctl ? null : h('small', { class: 'muted full' }, `Programs call it ${toolTag(t.key)}.`)));
    const save = async () => {
      if (!CONE.has(v.kind) && !(v.flute_len_mm > 0)) { toast('Type the cutting length: how long the cutting edges are.', 'warn', { title: 'Tool' }); return false; }
      if (!CONE.has(v.kind) && v.flute_len_mm > v.stickout_mm) { toast('The flutes are longer than the stick-out, so the collet would grip them.', 'warn', { title: 'Tool' }); return false; }
      // a name the person never typed follows the numbers: a 6 mm cutter changed to 8 mm says 8 mm
      const auto = t.name === cutterName({ ...t, name: '' });
      const nm = name.value.trim() === said && auto ? cutterName({ ...v, name: '', nominal_dia_mm: v.dia_mm }) : name.value.trim();
      const patch = { kind: v.kind, dia_mm: v.dia_mm, flutes: v.flutes, stickout_mm: v.stickout_mm, tool_material: v.tool_material, coating: v.coating, holder: v.holder,
        count: v.count, materials: v.mat === '*' ? null : [v.mat], machines: v.only === '*' ? null : [v.only],
        ...(CONE.has(v.kind) ? {} : { flute_len_mm: v.flute_len_mm }), ...(POINTED.has(v.kind) ? { angle_deg: v.angle_deg } : {}), ...(!ctl && nm && nm !== said ? { name: nm } : {}) };
      const hq = haasId() ? q() : '';
      const r = await app.put(`/api/tools/${t.key}${hq}`, patch);
      if (!r.ok) return done(r);
      if (m.dia_mm != null || m.runout_um != null) {
        const r2 = await app.post(`/api/tools/${t.key}/measure${hq}`, { ...(m.dia_mm != null ? { dia_mm: m.dia_mm } : {}), ...(m.runout_um != null ? { runout_um: m.runout_um } : {}), by: (app.settings() || {}).operator || 'studio' });
        if (!r2.ok) return done(r2);
      }
      return done(r, `Saved ${cutterName(r.data.tool || { ...t, ...patch })}`);
    };
    const a = await modal({ title: cutterName(t), body, ok: 'Save', wide: true, alt: ctl ? null : 'Remove', check: save });
    if (a === 'alt') await remove(t);
  }
  async function remove(t) {
    if (!(await modal({ title: `Remove ${cutterName(t)}?`, body: 'Plans stop using it. Any cutting data measured with it is kept.', ok: 'Remove', danger: true }))) return;
    await done(await app.del(`/api/tools/${t.key}`), `Removed ${cutterName(t)}`);
  }

  return { render, load, details, state: st };
}
