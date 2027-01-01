// Part step: bring the part in (STEP via the server, DXF / SVG / STL here, a simple outline form,
// or the user's assistant drafting it through MCP), then say what matters on it: click a feature
// and mark it fit / tolerance / cosmetic / don't care. Every import becomes the same 2.5D draft
// the assistant writes (POST /api/jobs/<job>/draft), so one path turns geometry into features.
import { h, icon } from '../core/dom.js';
import { button, field } from '../ui/components.js';
import { toast, menu, modal } from '../ui/overlay.js';
import { MATTERS, jobNameFrom } from './part_import.js';
import { draftFromDrawing, draftFromSTL, artworkQuestion, looksInches, meshSize, notAPart } from './file_draft.js';
import { MATERIALS, outline, fontOf } from '../ws/doc.js';
import { addMenu, featureInspector, lenStepper } from './part_edit.js';
import { lenText, sizeText, PLATE_DEFAULT } from '../ws/units.js';

export function partStep(app, job) {
  // one part step serves every job tab: an import belongs to the job it started in (busy per job),
  // and its result is dropped, never put into another job, when that job is no longer the one shown
  const busyBy = new Map();
  // a job tab's name can be given again after it closes: the name with its document's first setup id is this job
  const jobKey = () => { const d = job.doc(); return `${job.name()}|${(d && d.setups && d.setups[0] && d.setups[0].id) || ''}`; };
  // the plate form's sizes belong to one job: a new job starts at the plate default, never at the
  // last job's numbers, and a DXF or SVG (which carry no thickness) comes in at this job's (round 2, m3).
  // Until the person changes it, the plate is round stock in their units: 80 x 50 x 6 mm or
  // 3 x 2 x 1/4 in (hunt 2, settings minor 6)
  const forms = new Map();
  const form = () => {
    const k = jobKey();
    if (!forms.has(k)) forms.set(k, { touched: false });
    const f = forms.get(k);
    if (!f.touched) [f.w, f.hgt, f.thickness] = PLATE_DEFAULT[app.units()] || PLATE_DEFAULT.mm;
    return f;
  };
  let sel = null;
  const select = id => { sel = id; job.paint(); };

  async function importFile(f) {
    const ext = f.name.toLowerCase().split('.').pop();
    const mine = jobKey();
    busyBy.set(mine, `Reading ${f.name}…`); job.paint();
    const left = () => jobKey() !== mine;
    try {
      let draft = null, notes = [], partName = null;
      if (ext === 'step' || ext === 'stp') {
        if (!(app.getState().caps || {}).step_import) throw new Error(stepWhy(app));
        const b64 = await toB64(f);
        const r = await app.post('/api/studio/import/step', { name: f.name, data_b64: b64 });
        if (!r.ok) throw new Error(r.error);
        draft = r.data.draft;
        partName = r.data.part_name || null;
        if ((r.data.setups || []).length > 1) notes.push(`${r.data.setups.length} setups: a 3-axis machine cuts it from ${r.data.setups.length} sides, each held by a fixture OtterCNC designs`);
        if (r.data.skipped.length) notes.push(`Not 2.5D, left out: ${r.data.skipped.join(', ')}`);
      } else if (ext === 'dxf' || ext === 'svg') {
        const text = await f.text();
        // a DXF or SVG has no thickness: ask for it, starting from this job's plate thickness (m3)
        const fm = form();
        let t = fm.thickness;
        const ok = await modal({ title: `How thick is ${f.name}?`, ok: 'Import', icon: 'import',
          body: h('div', {}, h('p', {}, 'A drawing has no thickness. Give the plate thickness the part is cut from.'),
            field('Thickness', lenStepper(app, { value: t, step: 0.5, min: 0.5, max: 100, digits: 2, label: 'Thickness', onChange: v => { t = v; } }))) });
        if (!ok) return;
        fm.thickness = t; fm.touched = true;
        let unitless, outside, units = null;
        ({ draft, notes, unitless, outside } = draftFromDrawing(ext, text, t));
        if (unitless) {
          const xy = k => sizeText(meshSize(draft).slice(0, 2).map(v => v * k), 'mm', 1);
          const inch = await modal({ title: `${f.name}: inches or mm?`, ok: 'Inches', cancel: 'Millimetres', icon: 'import',
            body: h('p', {}, `This drawing does not say its units. In mm the part is ${xy(1)}; in inches it is ${xy(25.4)}.`) });
          units = inch ? 'in' : 'mm';
          ({ draft, notes } = draftFromDrawing(ext, text, t, { units }));
        }
        if (outside) {
          const carve = await modal({ title: `${f.name}: carve it or cut it out?`, ok: 'Carve it', cancel: 'One part', icon: 'import', body: h('p', {}, artworkQuestion(outside)) });
          if (carve) ({ draft, notes } = draftFromDrawing(ext, text, t, { units, artwork: true }));
        }
      } else if (ext === 'stl') {
        const buf = await f.arrayBuffer(), step = !!(app.getState().caps || {}).step_import;
        ({ draft, notes } = draftFromSTL(buf, { step }));
        // an STL has no units: a part under an inch on every side was most likely drawn in inches (n7)
        if (looksInches(draft)) {
          const inch = await modal({ title: `${f.name}: inches or mm?`, ok: 'Inches', cancel: 'Millimetres', icon: 'import',
            body: h('p', {}, `An STL file has no units. Read as mm this part is ${sizeText(meshSize(draft), 'mm', 2)}. Was it drawn in inches?`) });
          if (inch) ({ draft, notes } = draftFromSTL(buf, { step, inches: true }));
        }
      } else throw new Error(`${f.name}: OtterCNC reads STEP, DXF, SVG and STL`);
      if (left()) { toast(`${f.name} was not added: its job was closed or left while the file was read. Open the job and import it again.`, 'warn', { title: 'Import' }); return; }
      draft = { ...draft, ...matSpec() };
      if (await job.draft(draft, `imported ${f.name}`)) {
        // a job still called "Job 1" takes the part's name, so its tab and its program say what it is
        const named = jobNameFrom(job.doc().name, partName, f.name);
        if (named) { job.rename(named); await job.save(); }
        toast(`${f.name}: ${countWords(job.doc())}${notes.length ? ` · ${notes.join(' · ')}` : ''}`, 'ok', { title: 'Part' });
      }
    } catch (e) { if (!left()) toast(String(e.message || e), 'bad', { title: `Import · ${f.name}` }); } finally { busyBy.delete(mine); job.paint(); }
  }
  // the material the person picked, or none: a part never gets a material nobody chose
  const matSpec = () => { const m = job.doc().job.material; return MATERIALS.some(x => x.value === m) ? { material: m } : {}; };
  /** one job per file: the first goes into this job while it is empty, each other opens its own.
   *  A file dropped on a job that already has a part never replaces it (Jamie, build 38). */
  async function importFiles(files) {
    const parts = files.filter(f => /\.(step|stp|dxf|svg|stl)$/i.test(f.name));
    if (!parts.length) { toast(notAPart(files[0].name), 'bad', { title: 'Import' }); return; }
    const empty = () => { const d = job.doc(); return !!d && !d.setups.some(s => (s.features || []).length); };
    for (const f of parts) {
      if (!app.getState().ws.startsWith('job:') || !empty()) {
        const was = app.getState().ws;
        await app.newJob();
        for (let i = 0; i < 60 && !(app.getState().ws !== was && empty()); i++) await new Promise(r => setTimeout(r, 50));
        if (app.getState().ws === was || !empty()) return;   // no more tabs: app.newJob said so
      }
      await importFile(f);
    }
  }
  function pick() {
    const inp = h('input', { type: 'file', multiple: true, accept: '.step,.stp,.dxf,.svg,.stl', style: { display: 'none' } });
    inp.addEventListener('change', () => { if (inp.files.length) importFiles([...inp.files]); inp.remove(); });
    document.body.append(inp); inp.click();
  }

  function empty() {
    const step = !!(app.getState().caps || {}).step_import;
    const drop = h('div', { class: 'dropzone', tabindex: '0' }, icon('import', 28), h('b', {}, step ? 'Drop a STEP, DXF, SVG or STL file here' : 'Drop a DXF, SVG or STL file here'),
      h('div', { class: 'row' }, button('Choose a file…', { icon: 'import', kind: 'primary', onClick: pick })),
      step ? null : h('small', { class: 'muted' }, stepWhy(app)));
    drop.addEventListener('dragover', e => { e.preventDefault(); drop.classList.add('over'); });
    drop.addEventListener('dragleave', () => drop.classList.remove('over'));
    drop.addEventListener('drop', e => { e.preventDefault(); e.stopPropagation(); drop.classList.remove('over'); if (e.dataTransfer.files.length) importFiles([...e.dataTransfer.files]); });
    const fm = form();
    // the plate drawn to its own proportions, so the three numbers are seen as they are typed
    const pic = h('div', { class: 'platepic', 'aria-hidden': 'true' });
    const draw = () => pic.replaceChildren(platePicture(fm.w, fm.hgt, fm.thickness));
    const size = (label, key, o) => field(label, lenStepper(app, { value: fm[key], width: '100%', label, max: 2000, ...o, onChange: v => { fm[key] = v; fm.touched = true; draw(); } }));
    draw();
    const plate = h('div', { class: 'card simplepart' }, h('b', {}, 'Start from a plate'), pic,
      h('div', { class: 'platesizes' }, size('Width', 'w', { step: 1, min: 1, digits: 1 }), size('Depth', 'hgt', { step: 1, min: 1, digits: 1 }),
        size('Thickness', 'thickness', { step: 0.5, min: 0.5, max: 100, digits: 2 })),
      button('Make the plate', { icon: 'rect', onClick: async () => { const { thickness, w, hgt } = fm; if (await job.draft({ thickness, ...matSpec(), outline: { rect: [w, hgt] } }, `plate ${sizeText([w, hgt, thickness], app.units(), 1)}`)) job.paint(); } }));
    const busy = busyBy.get(jobKey());
    return h('div', { class: 'partempty' }, busy ? h('div', { class: 'card' }, busy) : drop, plate);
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
      else if (g.a && g.width > 0) el = svg('polygon', { points: outline(f)[0].map(p => `${tx(p[0])},${ty(p[1])}`).join(' ') }); // a slot of a drawn width
      else if (g.a) el = svg('line', { x1: tx(g.a[0]), y1: ty(g.a[1]), x2: tx(g.b[0]), y2: ty(g.b[1]) });
      else if (g.text) { el = svg('text', { x: tx(g.x || 0), y: ty(g.y || 0), 'font-size': (g.cap_height || 6) / fontOf(g).cap, style: `font-family: "cut-${fontOf(g).value}"${fontOf(g).value === 'condensed' ? '; font-weight: 600' : ''}` }); el.textContent = g.text; }
      else if (g.paths) el = svg('path', { d: g.paths.map(q => `M${q.map(p => `${tx(p[0])},${ty(p[1])}`).join('L')}`).join(''), style: 'fill: none' });
      if (!el) continue;
      el.setAttribute('class', cls);
      el.dataset.feature = f.id;
      const t = svg('title', {}); t.textContent = `${f.name}: ${(MATTERS.find(m => m[0] === (f.matters || 'dontcare')) || [])[1]}`; el.append(t);
      el.addEventListener('click', () => select(f.id));
      els.push(el);
      for (const r of g.islands || []) { // material left standing inside the pocket
        const ring = r.length === 4 && typeof r[0] === 'number' ? [[r[0], r[1]], [r[2], r[1]], [r[2], r[3]], [r[0], r[3]]] : r;
        const isl = svg('polygon', { points: ring.map(p => `${tx(p[0])},${ty(p[1])}`).join(' '), class: 'stockr island' });
        isl.dataset.feature = f.id;
        isl.addEventListener('click', () => select(f.id));
        els.push(isl);
      }
    }
    const root = svg('svg', { viewBox: `0 0 ${W} ${H}`, class: 'partsvg', role: 'img', 'aria-label': 'The part, top view' });
    root.append(...els);
    return root;
  }
  function list(doc) {
    const fs = doc.setups[0].features;
    return h('div', { class: 'featlist' }, h('div', { class: 'panehead row between' }, h('span', {}, `${fs.length} feature${fs.length === 1 ? '' : 's'}`),
      doc.setups[0].role === 'fixture' ? null : button('Add', { icon: 'plus', onClick: e => addMenu(job, e.currentTarget, select) })),
    fs.map(f => {
      const r = h('button', { class: `frow${f.id === sel ? ' on' : ''}`, type: 'button', 'data-feature': f.id },
        h('span', { class: `swatch m-${f.matters || 'dontcare'}` }), h('span', { class: 'grow' }, f.name, h('small', { class: 'muted' }, ` ${f.kind} · ${lenText(f.depth, app.units(), 1)} deep`)),
        h('small', { class: 'chipbtn' }, (MATTERS.find(m => m[0] === (f.matters || 'dontcare')) || [])[1]));
      r.addEventListener('click', () => select(f.id));
      return r;
    }));
  }

  return {
    view: 'center',
    importFiles,
    select,   // the assistant's feature, when the page follows it (ui/agentfollow.js)
    render() {
      const doc = job.doc();
      const fs = doc.setups[0].features;
      if (!fs.length) return empty();
      const j = doc.job;
      const cur = sel ? fs.find(f => f.id === sel) || null : null;
      const s0 = doc.setups[0];
      const fxSet = s0.role === 'fixture';
      const fxNote = fxSet ? h('div', { class: 'card' }, h('b', {}, 'A fixture OtterCNC designed'), h('div', { class: 'note' }, 'It holds the next setup. Change the part or its tolerances and it is designed again.'))
        : (s0.fixture || {}).refused ? h('div', { class: 'card bad' }, h('b', {}, 'This setup cannot be held'), h('div', { class: 'note' }, s0.fixture.refused))
          : s0.up && (s0.up !== '+Z' || s0.held || / face up\)$/.test(s0.name || '')) ? h('div', { class: 'note' }, `This setup cuts what is reached with the ${({ '+Z': 'top', '-Z': 'bottom', '+X': 'right', '-X': 'left', '+Y': 'back', '-Y': 'front' })[s0.up]} face of the model up.`) : null;
      return h('div', { class: 'partview' },
        h('div', { class: 'partcanvas' }, canvas(doc), h('div', { class: 'legend2' }, MATTERS.map(([v, l]) => h('span', {}, h('span', { class: `swatch m-${v}` }), l)), h('span', { class: 'muted' }, 'Click a feature to edit it'))),
        h('div', { class: 'partside' },
          fxNote,
          h('div', { class: 'row wrap partact' }, fxSet ? null : button('Replace the part…', { icon: 'import', disabled: job.lock(), onClick: pick }),
            button('Plan it', { icon: 'solve', kind: 'primary', disabled: job.lock() || (j.material ? '' : 'Pick the material first'), onClick: () => job.planNow() })),
          !j.material ? h('div', { class: 'card warn' }, 'Pick the material above: the plan depends on it.') : null,
          job.lock() ? h('div', { class: 'card warn' }, `${job.lock()}.`) : null,
          cur ? featureInspector(app, job, cur, { onClose: () => select(null) }) : list(doc)));
    },
  };
}

/** one sentence for a copy that cannot open STEP: the server's own words (a source run without the
 *  build123d extra), so the drop zone and an STL's note never contradict each other */
export const stepWhy = app => ((app.getState().caps || {}).step_import_why) || 'This copy of OtterCNC runs from source without STEP support (the downloaded app has it): use a DXF, SVG or STL here.';

function countWords(doc) {
  const fs = doc.setups[0].features;
  const n = k => fs.filter(f => f.kind === k).length;
  return [['profile', 'outline', 'outlines'], ['hole', 'hole', 'holes'], ['pocket', 'pocket', 'pockets'], ['slot', 'slot', 'slots'], ['engrave', 'text', 'texts']]
    .filter(([k]) => n(k)).map(([k, one, many]) => `${n(k)} ${n(k) === 1 ? one : many}`).join(', ') || 'no features';
}
function bounds(fs, st) {
  const xs = [0, st.x || 0], ys = [0, st.y || 0];
  for (const f of fs) {
    const g = f.geometry || {};
    if (g.rect) { xs.push(g.rect[0], g.rect[2]); ys.push(g.rect[1], g.rect[3]); }
    if (g.polygon) g.polygon.forEach(p => { xs.push(p[0]); ys.push(p[1]); });
    if (g.paths) g.paths.flat().forEach(p => { xs.push(p[0]); ys.push(p[1]); });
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

/** a plate in three shaded faces (an isometric sketch), scaled to fit whatever its size */
export function platePicture(w, d, t) {
  const c = Math.cos(Math.PI / 6), s = 0.5;
  const at = (x, y, z) => [(x + y) * c, (x - y) * s - z];
  const pts = [[0, 0, 0], [w, 0, 0], [w, d, 0], [0, d, 0], [0, 0, t], [w, 0, t], [w, d, t], [0, d, t]].map(p => at(...p));
  const xs = pts.map(p => p[0]), ys = pts.map(p => p[1]), x0 = Math.min(...xs), y0 = Math.min(...ys), W = Math.max(...xs) - x0, H = Math.max(...ys) - y0;
  const m = Math.max(W, H) * 0.02;
  const face = (ids, cls) => svg('polygon', { points: ids.map(i => pts[i].map(v => v.toFixed(2)).join(',')).join(' '), class: cls });
  const el = svg('svg', { viewBox: `${x0 - m} ${y0 - m} ${W + 2 * m} ${H + 2 * m}`, preserveAspectRatio: 'xMidYMid meet' });
  el.append(face([4, 5, 6, 7], 'top'), face([0, 1, 5, 4], 'front'), face([1, 2, 6, 5], 'side'));
  return el;
}
