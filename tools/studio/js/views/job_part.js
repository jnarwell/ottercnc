// Part step: bring the part in (STEP via the server, DXF / SVG / STL here, a simple outline form,
// or the user's assistant drafting it through MCP), then say what matters on it: click a feature
// and mark it fit / tolerance / cosmetic / don't care. Every import becomes the same 2.5D draft
// the assistant writes (POST /api/jobs/<job>/draft), so one path turns geometry into features.
import { h, icon } from '../core/dom.js';
import { button, stepper, field } from '../ui/components.js';
import { toast, menu } from '../ui/overlay.js';
import { parseSVG, parseDXF } from '../ws/importers.js';
import { draftFromPolys, draftFromMesh, parseSTL, MATTERS, mattersIntent } from './part_import.js';

export function partStep(app, job) {
  let busy = '', thickness = 6, w = 80, hgt = 50;

  async function importFile(f) {
    const ext = f.name.toLowerCase().split('.').pop();
    busy = `Reading ${f.name}…`; job.paint();
    try {
      let draft = null, notes = [];
      if (ext === 'step' || ext === 'stp') {
        if (!(app.getState().caps || {}).step_import) throw new Error('STEP import needs the optional STEP support on this server (in tools/: uv sync --extra step, then restart Studio)');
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
  const mat = () => { const m = job.doc().job.material; return ['6061', 'brass 360', '1018 steel', '304 stainless'].includes(m) ? m : '6061'; };
  function pick() {
    const inp = h('input', { type: 'file', accept: '.step,.stp,.dxf,.svg,.stl', style: { display: 'none' } });
    inp.addEventListener('change', () => { if (inp.files[0]) importFile(inp.files[0]); inp.remove(); });
    document.body.append(inp); inp.click();
  }

  function empty() {
    const drop = h('div', { class: 'dropzone', tabindex: '0' }, icon('import', 28), h('b', {}, 'Drop a STEP, DXF, SVG or STL file here'),
      h('div', { class: 'row' }, button('Choose a file…', { icon: 'import', kind: 'primary', onClick: pick })),
      (app.getState().caps || {}).step_import ? null : h('small', { class: 'muted' }, 'STEP needs the optional STEP support on this server (tools/: uv sync --extra step).'));
    drop.addEventListener('dragover', e => { e.preventDefault(); drop.classList.add('over'); });
    drop.addEventListener('dragleave', () => drop.classList.remove('over'));
    drop.addEventListener('drop', e => { e.preventDefault(); drop.classList.remove('over'); const f = e.dataTransfer.files[0]; if (f) importFile(f); });
    const form = h('div', { class: 'card simplepart' }, h('b', {}, 'Or start from a plate'),
      h('div', { class: 'row wrap' },
        field('Width', stepper({ value: w, step: 1, min: 1, max: 2000, unit: 'mm', digits: 1, label: 'Width', onChange: v => { w = v; } })),
        field('Depth', stepper({ value: hgt, step: 1, min: 1, max: 2000, unit: 'mm', digits: 1, label: 'Depth', onChange: v => { hgt = v; } })),
        field('Thickness', stepper({ value: thickness, step: 0.5, min: 0.5, max: 100, unit: 'mm', digits: 2, label: 'Thickness', onChange: v => { thickness = v; } })),
        button('Make the plate', { icon: 'rect', onClick: async () => { if (await job.draft({ thickness, material: mat(), outline: { rect: [w, hgt] } }, `plate ${w} × ${hgt} × ${thickness}`)) job.paint(); } })),
      h('small', { class: 'muted' }, 'Holes, pockets and text: import a drawing, or ask your assistant to draft them.'));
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
      const cls = `feat m-${f.matters || 'dontcare'} k-${f.kind}`;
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
      el.addEventListener('click', e => mark(f, e));
      els.push(el);
    }
    const root = svg('svg', { viewBox: `0 0 ${W} ${H}`, class: 'partsvg', role: 'img', 'aria-label': 'The part, top view' });
    root.append(...els);
    return root;
  }
  function mark(f, e) {
    menu([{ head: `${f.name}: what matters?` }, ...MATTERS.map(([v, label, sub]) => ({ label, sub, icon: (f.matters || 'dontcare') === v ? 'check' : 'dot', run: () => setMatters(f.id, v) }))], null, { at: [e.clientX, e.clientY] });
  }
  function setMatters(fid, v) {
    job.edit(`mark ${v}`, d => Object.freeze({ ...d, setups: d.setups.map(s => ({ ...s, features: s.features.map(f => (f.id === fid ? { ...f, matters: v, intent: { ...f.intent, ...mattersIntent(v) } } : f)) })),
      job: { ...d.job, stale: [...new Set([...(d.job.stale || []), 'plan', 'setup', 'cut', 'check'])] } }));
    job.paint();
  }
  function list(doc) {
    const fs = doc.setups[0].features;
    return h('div', { class: 'featlist' }, h('div', { class: 'panehead' }, `${fs.length} features`), fs.map(f => h('div', { class: 'frow' },
      h('span', { class: `swatch m-${f.matters || 'dontcare'}` }), h('span', { class: 'grow' }, f.name, h('small', { class: 'muted' }, ` ${f.kind} · ${f.depth} mm deep`)),
      h('button', { class: 'chipbtn', type: 'button', onclick: e => mark(f, e) }, (MATTERS.find(m => m[0] === (f.matters || 'dontcare')) || [])[1]))));
  }

  return {
    view: 'center',
    render() {
      const doc = job.doc();
      const fs = doc.setups[0].features;
      if (!fs.length) return empty();
      const j = doc.job;
      return h('div', { class: 'partview' },
        h('div', { class: 'partcanvas' }, canvas(doc), h('div', { class: 'legend2' }, MATTERS.map(([v, l]) => h('span', {}, h('span', { class: `swatch m-${v}` }), l)), h('span', { class: 'muted' }, 'Click a feature to say what matters'))),
        h('div', { class: 'partside' }, list(doc),
          !j.material ? h('div', { class: 'card warn' }, 'Pick the material above: the plan depends on it.') : null,
          h('div', { class: 'row wrap' }, button('Replace the part…', { icon: 'import', onClick: pick }),
            button('Plan it', { icon: 'solve', kind: 'primary', disabled: j.material ? '' : 'Pick the material first', onClick: () => job.go('plan') }))));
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
