// Part step: bring the part in (STEP via the server, DXF / SVG / STL here, a simple outline form,
// or the user's assistant drafting it through MCP), then say what matters on it: click a feature
// and mark it fit / tolerance / cosmetic / don't care. Every import becomes the same 2.5D draft
// the assistant writes (POST /api/jobs/<job>/draft), so one path turns geometry into features.
import { h, icon } from '../core/dom.js';
import { button, stepper, field } from '../ui/components.js';
import { toast, menu } from '../ui/overlay.js';
import { parseSVG, parseDXF } from '../ws/importers.js';
import { draftFromPolys, draftFromMesh, parseSTL, MATTERS } from './part_import.js';
import { MATERIALS } from '../ws/doc.js';
import { addMenu, featureInspector, jobIntent } from './part_edit.js';

export function partStep(app, job) {
  let busy = '', thickness = 6, w = 80, hgt = 50, sel = null;
  const select = id => { sel = id; job.paint(); };

  async function importFile(f) {
    const ext = f.name.toLowerCase().split('.').pop();
    busy = `Reading ${f.name}…`; job.paint();
    try {
      let draft = null, notes = [];
      if (ext === 'step' || ext === 'stp') {
        if (!(app.getState().caps || {}).step_import) throw new Error('This copy of OtterCNC cannot open STEP files. Export the part as DXF or STL instead.');
        const b64 = await toB64(f);
        const r = await app.post('/api/studio/import/step', { name: f.name, data_b64: b64 });
        if (!r.ok) throw new Error(r.error);
        draft = r.data.draft;
        if (r.data.skipped.length) notes.push(`Not 2.5D, left out: ${r.data.skipped.join(', ')}`);
      } else if (ext === 'dxf' || ext === 'svg') {
        const text = await f.text();
        const polys = ext === 'dxf' ? parseDXF(text) : parseSVG(text);
        ({ draft, notes } = draftFromPolys(polys, thickness));
      } else if (ext === 'stl') {
        const mesh = parseSTL(await f.arrayBuffer());
        ({ draft, notes } = draftFromMesh(mesh));
      } else throw new Error(`${f.name}: Studio reads STEP, DXF, SVG and STL`);
      draft = { ...draft, material: mat() };
      if (await job.draft(draft, `imported ${f.name}`)) toast(`${f.name}: ${countWords(job.doc())}${notes.length ? ` · ${notes.join(' · ')}` : ''}`, 'ok', { title: 'Part' });
    } catch (e) { toast(String(e.message || e), 'bad', { title: `Import · ${f.name}` }); }
    busy = ''; job.paint();
  }
  const mat = () => { const m = job.doc().job.material; return MATERIALS.some(x => x.value === m) ? m : '6061'; };
  function pick() {
    const inp = h('input', { type: 'file', accept: '.step,.stp,.dxf,.svg,.stl', style: { display: 'none' } });
    inp.addEventListener('change', () => { if (inp.files[0]) importFile(inp.files[0]); inp.remove(); });
    document.body.append(inp); inp.click();
  }

  function empty() {
    const step = !!(app.getState().caps || {}).step_import;
    const drop = h('div', { class: 'dropzone', tabindex: '0' }, icon('import', 28), h('b', {}, step ? 'Drop a STEP, DXF, SVG or STL file here' : 'Drop a DXF, SVG or STL file here'),
      h('div', { class: 'row' }, button('Choose a file…', { icon: 'import', kind: 'primary', onClick: pick })),
      step ? null : h('small', { class: 'muted' }, 'STEP files cannot be opened in this copy.'));
    drop.addEventListener('dragover', e => { e.preventDefault(); drop.classList.add('over'); });
    drop.addEventListener('dragleave', () => drop.classList.remove('over'));
    drop.addEventListener('drop', e => { e.preventDefault(); drop.classList.remove('over'); const f = e.dataTransfer.files[0]; if (f) importFile(f); });
    const form = h('div', { class: 'card simplepart' }, h('b', {}, 'Or start from a plate'),
      h('div', { class: 'row wrap' },
        field('Width', stepper({ value: w, step: 1, min: 1, max: 2000, unit: 'mm', digits: 1, label: 'Width', onChange: v => { w = v; } })),
        field('Depth', stepper({ value: hgt, step: 1, min: 1, max: 2000, unit: 'mm', digits: 1, label: 'Depth', onChange: v => { hgt = v; } })),
        field('Thickness', stepper({ value: thickness, step: 0.5, min: 0.5, max: 100, unit: 'mm', digits: 2, label: 'Thickness', onChange: v => { thickness = v; } })),
        button('Make the plate', { icon: 'rect', onClick: async () => { if (await job.draft({ thickness, material: mat(), outline: { rect: [w, hgt] } }, `plate ${w} × ${hgt} × ${thickness}`)) job.paint(); } })),
      h('small', { class: 'muted' }, 'Then add holes, pockets, slots, profiles and text to it, and set each one\'s size and depth.'));
    return h('div', { class: 'partempty' }, busy ? h('div', { class: 'card' }, busy) : drop, form);
  }

  // ---------------------------------------------------------------- the part, clickable
  function canvas(doc) {
    const s = doc.setups[0];
    const fs = s.features;
    const st = s.stock || {};
    const box = bounds(fs, st);
    const pad = 8, W = box.x1 - box.x0 + pad * 2, H = box.y1 - box.y0 + pad * 2;
    const tx = x => x - box.x0 + pad, ty = y => box.y1 - y + pad;
    const els = [];
    els.push(svg('rect', { x: tx(0), y: ty(st.y || box.y1), width: st.x || box.x1, height: st.y || box.y1, class: 'stockr' }));
    for (const f of fs) {
      const g = f.geometry || {};
      const cls = `feat m-${f.matters || 'dontcare'} k-${f.kind}${f.id === sel ? ' sel' : ''}`;
      let el = null;
      if (g.rect) el = svg('rect', { x: tx(g.rect[0]), y: ty(g.rect[3]), width: g.rect[2] - g.rect[0], height: g.rect[3] - g.rect[1] });
      else if (g.polygon) el = svg('polygon', { points: g.polygon.map(p => `${tx(p[0])},${ty(p[1])}`).join(' ') });
      else if (g.cx != null) el = svg('circle', { cx: tx(g.cx), cy: ty(g.cy), r: g.dia / 2 });
      else if (g.a) el = svg('line', { x1: tx(g.a[0]), y1: ty(g.a[1]), x2: tx(g.b[0]), y2: ty(g.b[1]) });
      else if (g.text) { el = svg('text', { x: tx(g.x || 0), y: ty(g.y || 0), 'font-size': g.cap_height || 6 }); el.textContent = g.text; }
      if (!el) continue;
      el.setAttribute('class', cls);
      el.dataset.feature = f.id;
      const t = svg('title', {}); t.textContent = `${f.name}: ${(MATTERS.find(m => m[0] === (f.matters || 'dontcare')) || [])[1]}`; el.append(t);
      el.addEventListener('click', () => select(f.id));
      els.push(el);
    }
    const root = svg('svg', { viewBox: `0 0 ${W} ${H}`, class: 'partsvg', role: 'img', 'aria-label': 'The part, top view' });
    root.append(...els);
    return root;
  }
  function list(doc) {
    const fs = doc.setups[0].features;
    return h('div', { class: 'featlist' }, h('div', { class: 'panehead row between' }, h('span', {}, `${fs.length} feature${fs.length === 1 ? '' : 's'}`),
      button('Add', { icon: 'plus', onClick: e => addMenu(job, e.currentTarget, select) })),
    fs.map(f => {
      const r = h('button', { class: `frow${f.id === sel ? ' on' : ''}`, type: 'button', 'data-feature': f.id },
        h('span', { class: `swatch m-${f.matters || 'dontcare'}` }), h('span', { class: 'grow' }, f.name, h('small', { class: 'muted' }, ` ${f.kind} · ${f.depth} mm deep`)),
        h('small', { class: 'chipbtn' }, (MATTERS.find(m => m[0] === (f.matters || 'dontcare')) || [])[1]));
      r.addEventListener('click', () => select(f.id));
      return r;
    }));
  }

  return {
    view: 'center',
    render() {
      const doc = job.doc();
      const fs = doc.setups[0].features;
      if (!fs.length) return empty();
      const j = doc.job;
      const cur = sel ? fs.find(f => f.id === sel) || null : null;
      return h('div', { class: 'partview' },
        h('div', { class: 'partcanvas' }, canvas(doc), h('div', { class: 'legend2' }, MATTERS.map(([v, l]) => h('span', {}, h('span', { class: `swatch m-${v}` }), l)), h('span', { class: 'muted' }, 'Click a feature to edit it'))),
        h('div', { class: 'partside' },
          h('div', { class: 'row wrap partact' }, button('Replace the part…', { icon: 'import', onClick: pick }),
            button('Plan it', { icon: 'solve', kind: 'primary', disabled: j.material ? '' : 'Pick the material first', onClick: () => job.go('plan') })),
          !j.material ? h('div', { class: 'card warn' }, 'Pick the material above: the plan depends on it.') : null,
          cur ? featureInspector(app, job, cur, { onClose: () => select(null) }) : list(doc),
          cur ? null : jobIntent(job)));
    },
  };
}

function countWords(doc) {
  const fs = doc.setups[0].features;
  const n = k => fs.filter(f => f.kind === k).length;
  return [['profile', 'outline'], ['hole', 'holes'], ['pocket', 'pockets'], ['slot', 'slots'], ['engrave', 'text']].filter(([k]) => n(k)).map(([k, w]) => `${n(k)} ${w}`).join(', ') || 'no features';
}
function bounds(fs, st) {
  const xs = [0, st.x || 0], ys = [0, st.y || 0];
  for (const f of fs) {
    const g = f.geometry || {};
    if (g.rect) { xs.push(g.rect[0], g.rect[2]); ys.push(g.rect[1], g.rect[3]); }
    if (g.polygon) g.polygon.forEach(p => { xs.push(p[0]); ys.push(p[1]); });
    if (g.cx != null) { xs.push(g.cx - g.dia / 2, g.cx + g.dia / 2); ys.push(g.cy - g.dia / 2, g.cy + g.dia / 2); }
    if (g.a) { xs.push(g.a[0], g.b[0]); ys.push(g.a[1], g.b[1]); }
  }
  return { x0: Math.min(...xs), x1: Math.max(...xs), y0: Math.min(...ys), y1: Math.max(...ys) };
}
function svg(tag, attrs) {
  const el = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  return el;
}
async function toB64(f) {
  const bytes = new Uint8Array(await f.arrayBuffer());
  let s = '';
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(s);
}
