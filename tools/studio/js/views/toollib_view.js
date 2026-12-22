// Machines > Tool library: the cutters on the shop's shelf (GET /api/tools, in_library rows),
// with count, coating, stick-out and what was measured. Add, edit, measure and remove; plans
// choose from these (Plan step), and a plan that uses anything else is flagged.
import { h, fmt } from '../core/dom.js';
import { button, stepper, picker, field, iconButton } from '../ui/components.js';
import { toast, modal } from '../ui/overlay.js';
import { KINDS, toolLabel, toolTag, fraction } from '../ws/toollib.js';
import { MATERIALS, loadTools } from '../ws/doc.js';
import { isHaas } from '../ws/control_haas.js';

const KIND_WORD = Object.fromEntries(KINDS);
const GROUPS = () => [...new Set(MATERIALS.map(m => m.group))];

export function toolLibrary(app, { paint, onBack }) {
  const st = { rows: null, meta: null, sel: null, form: null, err: null };

  // a Haas has its own tools: the ones its control's tool table reports (not the shop's router shelf)
  const haasId = () => { const a = (app.settings() || {}).active_machine; return a && isHaas(app, a) ? a : null; };
  const q = () => (haasId() ? `?machine=${encodeURIComponent(haasId())}` : '');
  async function load() {
    const r = await app.get(`/api/tools${q()}`);
    st.rows = r.ok ? r.data.tools : [];
    st.meta = r.ok ? r.data : null;
    st.err = r.ok ? null : r.error;
    paint();
  }
  async function done(r, msg) {
    if (!r.ok) { toast(r.error, 'bad', { title: 'Tool library' }); return false; }
    if (msg) toast(msg, 'ok');
    await loadTools();
    await load();
    return true;
  }
  const HOLDER_WORD = { 'router-collet': 'Router collet', 'er-collet': 'ER collet', 'shrink-fit': 'Shrink fit', other: 'Other holder' };
  const lib = () => (st.rows || []).filter(t => t.in_library);
  const cat = () => (st.rows || []).filter(t => !t.in_library);

  // ---------------------------------------------------------------- centre: the shelf
  function render() {
    if (!st.rows) { load(); return h('div', { class: 'tlib' }, h('h2', {}, 'Tool library'), h('p', { class: 'lead' }, st.err || 'Loading the tool library…')); }
    const L = lib();
    const ctl = !!(st.meta && st.meta.from_control);
    const dia = t => (ctl ? `${fmt(t.dia_mm, 3)} mm${/"/.test(fraction(t.dia_mm)) ? ` (${fraction(t.dia_mm)})` : ''}` : `${fraction(t.dia_mm)}`);
    const head = () => h('tr', {}, ...['Tool', 'Kind', 'Ø', 'Flutes', 'Flute length', 'Stick-out', 'Coating', 'Count', 'For'].map((x, i) => h('th', { class: i >= 2 && i <= 5 || i === 7 ? 'n' : '' }, x)));
    const row = t => {
      const meas = t.measured && t.measured.dia_mm;
      const tr = h('tr', { class: `${st.sel === t.key ? 'on' : ''}${t.in_library ? '' : ' cat'}`, 'data-tool': t.key },
        h('td', {}, h('b', {}, toolTag(t.key)), ` ${String(t.name).replace(new RegExp(`^#${t.key} `), '')}`), h('td', {}, KIND_WORD[t.kind] || t.kind),
        h('td', { class: 'n mono' }, meas ? h('span', { 'data-tip': `nominal ${fmt(t.nominal_dia_mm, 3)} mm, measured ${t.measured.at.slice(0, 10)} by ${t.measured.by}` }, `${fmt(meas, 3)} mm`) : dia(t)),
        h('td', { class: 'n' }, t.flutes), h('td', { class: 'n mono' }, t.flute_len_mm != null && t.kind !== 'vee' && t.kind !== 'chamfer' ? `${fmt(t.flute_len_mm, 1)} mm` : '-'), h('td', { class: 'n mono' }, t.stickout_mm != null ? `${fmt(t.stickout_mm, 1)} mm` : '-'),
        h('td', {}, t.coating || '-'), h('td', { class: `n${t.count === 0 ? ' bad' : ''}` }, t.count ?? '-'),
        h('td', {}, t.materials && t.materials.length ? `${t.materials.join(', ')} only` : t.in_library ? 'any material' : ''));
      tr.addEventListener('click', () => { st.sel = t.key; st.form = null; paint(); });
      return tr;
    };
    if (ctl) {
      return h('div', { class: 'tlib' },
        h('div', { class: 'row between' }, h('h2', {}, 'Tool library'), onBack ? button('Back to the machine', { icon: 'machine', onClick: onBack }) : null),
        h('p', { class: 'lead' }, L.length ? `${L.length} tools read from the control: numbers, diameters and length offsets. Plans for this machine use only these. Set each tool's kind and flutes; they are assumed until you do.`
          : 'The control reported no tools with a diameter. Set the tool offsets at the control, then read the control again.'),
        h('table', { class: 'kvt', style: { whiteSpace: 'nowrap' } }, h('tr', {}, ...['Tool', 'Kind', 'Ø', 'Flutes', 'Length offset', 'Stick-out', 'Coating'].map((x, i) => h('th', { class: i >= 2 && i <= 5 ? 'n' : '' }, x))),
          L.map(t => { const tr = h('tr', { class: st.sel === t.key ? 'on' : '', 'data-tool': t.key },
            h('td', {}, h('b', {}, t.key)), h('td', {}, KIND_WORD[t.kind] || t.kind), h('td', { class: 'n mono' }, dia(t)), h('td', { class: 'n' }, t.flutes),
            h('td', { class: 'n mono' }, t.control && t.control.length_mm != null ? `${fmt(t.control.length_mm, 3)} mm` : '-'),
            h('td', { class: 'n mono' }, `${fmt(t.stickout_mm, 1)} mm`), h('td', {}, t.coating === 'other' ? 'not set' : t.coating));
          tr.addEventListener('click', () => { st.sel = t.key; st.form = null; paint(); }); return tr; })));
    }
    return h('div', { class: 'tlib' },
      h('div', { class: 'row between' }, h('h2', {}, 'Tool library'),
        h('div', { class: 'row' }, button('Add a tool', { icon: 'plus', kind: 'primary', onClick: () => { st.sel = null; st.form = { mode: 'add' }; paint(); } }),
          onBack ? button('Back to the machine', { icon: 'machine', onClick: onBack }) : null)),
      h('p', { class: 'lead' }, `${L.length} cutters. Plans use only these.`),
      h('table', { class: 'kvt' }, head(), L.map(row)),
      cat().length ? h('h3', { class: 'subh' }, 'Known cutters, not on your shelf') : null,
      cat().length ? h('table', { class: 'kvt' }, head(), cat().map(row)) : null);
  }

  // ---------------------------------------------------------------- inspector: one tool, add / edit / measure
  function inspector() {
    if (st.form && st.form.mode === 'add') return form(null);
    const t = (st.rows || []).find(x => x.key === st.sel);
    if (!t) return h('div', { class: 'card' }, h('b', {}, 'Tool library'), h('p', { class: 'note' }, 'Select a tool to edit or measure it.'));
    if (!t.in_library) {
      return h('div', { class: 'card tform' }, h('b', {}, toolLabel(t)), h('p', { class: 'note' }, 'Not on your shelf: plans skip it.'),
        button('I have this one', { icon: 'plus', kind: 'primary', onClick: () => add({ key: t.key, name: t.name, kind: t.kind, dia_mm: t.dia_mm, flutes: t.flutes, flute_len_mm: t.flute_len_mm, angle_deg: t.angle_deg, stickout_mm: t.flute_len_mm + 2, count: 1 }) }));
    }
    return h('div', { class: 'col', style: { gap: '10px' } }, form(t), measureCard(t));
  }

  function form(t) {
    const dk = t ? t.key : '__new';
    if (!st.draft || st.draft.key !== dk) {
      st.draft = { key: dk, v: t ? { ...t, dia_mm: t.nominal_dia_mm ?? t.dia_mm, angle_deg: t.angle_deg ?? 90 }
        : { kind: 'flat', dia_mm: 6.35, flutes: 2, stickout_mm: 20, flute_len_mm: null, coating: 'uncoated', tool_material: 'carbide', count: 1, materials: null, angle_deg: 90, name: '', key: '' } };
    }
    const v = st.draft.v;
    const name = h('input', { class: 'tin', type: 'text', value: v.name || '', maxlength: '80', 'aria-label': 'Tool name' });
    name.addEventListener('input', () => { v.name = name.value; });
    const key = t ? null : h('input', { class: 'tin', type: 'text', value: v.key || '', maxlength: '32', 'aria-label': 'Tool number', style: { width: '90px' } });
    if (key) key.addEventListener('input', () => { v.key = key.value; });
    const num = (label, val, o) => stepper({ value: val, step: o.step || 0.1, min: o.min ?? 0.01, max: o.max || 200, unit: o.unit ?? 'mm', digits: o.digits ?? 3, label, width: o.width || '104px', onChange: x => { v[o.k] = x; } });
    const kindP = picker({ items: KINDS.map(([k, l]) => ({ value: k, label: l })), value: v.kind, label: 'Kind', width: '150px', onChange: k => { v.kind = k; paint(); } });
    const coatP = picker({ items: (st.meta ? st.meta.coatings : ['uncoated']).map(c => ({ value: c, label: c })), value: v.coating, label: 'Coating', width: '120px', onChange: c => { v.coating = c; } });
    const matP = picker({ items: (st.meta ? st.meta.tool_materials : ['carbide']).map(c => ({ value: c, label: c })), value: v.tool_material, label: 'Tool material', width: '120px', onChange: c => { v.tool_material = c; } });
    const forP = picker({ items: [{ value: '*', label: 'Any material' }, ...GROUPS().map(g => ({ value: g, label: `${g} only` }))], value: v.materials && v.materials.length ? v.materials[0] : '*', label: 'For', width: '150px', onChange: g => { v.materials = g === '*' ? null : [g]; } });
    const holdP = picker({ items: (st.meta && st.meta.holders ? st.meta.holders : ['router-collet']).map(c => ({ value: c, label: HOLDER_WORD[c] || c })), value: v.holder || 'router-collet', label: 'Held in', width: '150px', onChange: c => { v.holder = c; } });
    const helix = h('input', { class: 'tin', type: 'text', inputmode: 'decimal', value: v.helix_deg != null ? String(v.helix_deg) : '', maxlength: '5', 'aria-label': 'Helix angle in degrees', style: { width: '64px' } });
    helix.addEventListener('input', () => { v.helix_txt = helix.value; });
    const bend = t && t.learn && t.learn.deflection_tool_mm_per_n;
    const angle = v.kind === 'vee' || v.kind === 'chamfer';
    async function saveIt() {
      const hx = helix.value.trim();
      if (hx && !(Number(hx) > 0 && Number(hx) <= 60)) { toast('Helix angle: a number of degrees, up to 60', 'warn', { title: 'Tool' }); return; }
      if (!angle && !(v.flute_len_mm > 0)) { toast('Type the flute length: how long the cutting edges are. The plan checks every cut\'s depth against it.', 'warn', { title: 'Tool' }); return; }
      if (!angle && v.flute_len_mm > v.stickout_mm) { toast('The flutes are longer than the stick-out: the collet would grip the flutes. Set the stick-out to at least the flute length.', 'warn', { title: 'Tool' }); return; }
      const body = { name: name.value.trim(), kind: v.kind, dia_mm: v.dia_mm, flutes: v.flutes, stickout_mm: v.stickout_mm, ...(angle ? {} : { flute_len_mm: v.flute_len_mm }), coating: v.coating, tool_material: v.tool_material,
        count: v.count, materials: v.materials, holder: v.holder || (t && t.control ? 'other' : 'router-collet'), helix_deg: hx ? Number(hx) : null, ...(angle ? { angle_deg: v.angle_deg } : {}) };
      if (t) { if (await done(await app.put(`/api/tools/${t.key}${q()}`, body), `Saved ${toolTag(t.key)}`)) { st.draft = null; paint(); } return; }
      const k = key.value.trim();
      await add({ ...body, ...(k ? { key: k } : {}) });
    }
    return h('div', { class: 'card tform' },
      h('div', { class: 'row between' }, h('b', {}, t ? toolLabel(t) : 'Add a tool'),
        t && t.control ? null : t ? iconButton({ icon: 'trash', label: 'Remove from the library', onClick: () => remove(t) }) : iconButton({ icon: 'close', label: 'Cancel', onClick: () => { st.form = null; paint(); } })),
      h('div', { class: 'row' }, key ? field('Number', key) : null, field('Name', name)),
      h('div', { class: 'row wrap' }, field('Kind', kindP), t && t.control ? field('Diameter', h('span', { class: 'mono', 'data-tip': 'From the control\'s diameter offset' }, `${fmt(t.dia_mm, 3)} mm`)) : field('Diameter', num('Diameter', v.dia_mm, { k: 'dia_mm', step: 0.1, max: 50 })), field('Flutes', num('Flutes', v.flutes, { k: 'flutes', step: 1, min: 1, max: 8, unit: '', digits: 0, width: '76px' }))),
      h('div', { class: 'row wrap' }, field('Held in', holdP), field('Stick-out', num('Stick-out', v.stickout_mm, { k: 'stickout_mm', step: 0.5 })), angle ? null : field('Flute length', stepper({ value: v.flute_len_mm, allowEmpty: true, step: 0.5, min: 0.5, max: 200, unit: 'mm', digits: 2, label: 'Flute length', width: '104px', onChange: x => { v.flute_len_mm = x; } })), angle ? field('Angle', num('Angle', v.angle_deg, { k: 'angle_deg', step: 5, max: 179, unit: '°', digits: 1, width: '90px' })) : null),
      h('div', { class: 'row wrap' }, field('Helix', h('span', { class: 'row', style: { gap: '4px' } }, helix, h('span', { class: 'muted' }, '°'))),
        field('How many', num('How many', v.count, { k: 'count', step: 1, min: 0, max: 999, unit: '', digits: 0, width: '76px' }))),
      h('small', { class: 'muted' }, 'Helix: recorded, not used yet.'),
      bend ? h('small', { class: 'muted', 'data-tip': bend.source }, `Bend measured: ${(bend.value * 1000).toFixed(3)} µm/N at ${+Number(bend.stickout_mm).toFixed(1)} mm stick-out`) : null,
      h('div', { class: 'row wrap' }, field('Coating', coatP), field('Tool material', matP), field('For', forP)),
      t && t.notes ? h('small', { class: 'muted' }, t.notes) : null,
      t ? h('small', { class: 'muted', 'data-tip': t.source }, 'Where these values come from') : null,
      h('div', { class: 'row' }, button(t ? 'Save' : 'Add to the library', { icon: t ? 'save' : 'plus', kind: 'primary', onClick: saveIt }),
        t ? button('Duplicate', { icon: 'plus', onClick: () => add(duplicateOf(t)) }) : null));
  }

  function measureCard(t) {
    const m = {};
    const by = h('input', { class: 'tin', type: 'text', value: localStorage.getItem('studio.operator') || '', maxlength: '60', 'aria-label': 'Measured by', style: { width: '140px' } });
    const num = (label, k, o = {}) => field(label, stepper({ value: null, allowEmpty: true, step: o.step || 0.001, min: 0, max: o.max || 50, unit: o.unit || 'mm', digits: o.digits ?? 4, label, width: '110px', onChange: x => { m[k] = x; } }));
    const last = t.measured;
    return h('div', { class: 'card tform' }, h('b', {}, 'Measure it'),
      h('small', { class: 'muted' }, 'Plans use the measured diameter.'),
      h('div', { class: 'row wrap' }, num('Diameter', 'dia_mm'), num('Stick-out', 'stickout_mm', { step: 0.1, max: 200, digits: 2 }), num('Runout', 'runout_um', { step: 1, max: 1000, unit: 'µm', digits: 0 })),
      h('div', { class: 'row' }, field('By', by), button('Record', { icon: 'measure', onClick: async () => {
        if (m.dia_mm == null && m.stickout_mm == null && m.runout_um == null) { toast('Type at least one measured value', 'warn', { title: 'Measure' }); return; }
        await done(await app.post(`/api/tools/${t.key}/measure${q()}`, { ...m, by: by.value.trim() || 'studio' }), `Recorded on ${toolTag(t.key)}`);
      } })),
      last ? h('small', { class: 'muted' }, `Last: ${[last.dia_mm != null ? `Ø ${last.dia_mm} mm` : null, last.stickout_mm != null ? `stick-out ${last.stickout_mm} mm` : null, last.runout_um != null ? `runout ${last.runout_um} µm` : null].filter(Boolean).join(', ')} · ${String(last.at).slice(0, 16).replace('T', ' ')} · ${last.by}`) : null);
  }

  /** the same tool under the next free number: a second holder or a longer stick-out of a cutter
   *  you have. What was measured on this one stays with it. */
  function duplicateOf(t) {
    const { key, measured, learn, in_library, source, notes, nominal_dia_mm, ...rest } = t;
    const keep = ['name', 'kind', 'dia_mm', 'flutes', 'flute_len_mm', 'stickout_mm', 'coating', 'tool_material', 'count', 'materials', 'holder', 'helix_deg', 'angle_deg'];
    const body = Object.fromEntries(keep.filter(k => rest[k] !== undefined).map(k => [k, rest[k]]));
    body.dia_mm = nominal_dia_mm ?? t.dia_mm;
    // "Name (copy)", then "Name (copy 2)": a copy of a copy never reads "(copy) (copy)" (n13)
    const stem = String(t.name || toolTag(key)).replace(/ \(copy(?: \d+)?\)$/, '');
    const names = new Set((st.rows || []).map(x => x.name));
    let nm = `${stem} (copy)`;
    for (let i = 2; names.has(nm); i++) nm = `${stem} (copy ${i})`;
    body.name = nm.slice(0, 80);
    if (body.kind !== 'vee' && body.kind !== 'chamfer') delete body.angle_deg;
    return body;
  }
  async function add(body) {
    const r = await app.post('/api/tools', { tool: body });
    if (await done(r, r.ok ? `Added ${toolTag(r.data.tool.key)}` : '')) { st.sel = r.data.tool.key; st.form = null; st.draft = null; paint(); }
  }
  async function remove(t) {
    if (!(await modal({ title: `Remove ${toolTag(t.key)} from your library?`, body: 'Plans stop using it. Any cutting data measured with it is kept.', ok: 'Remove', danger: true }))) return;
    if (await done(await app.del(`/api/tools/${t.key}`), `Removed ${toolTag(t.key)}`)) { st.sel = null; paint(); }
  }

  return { render, inspector, load, state: st };
}

