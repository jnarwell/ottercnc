// The Sequence regime (reference): a list of moves picked on the model or added from the shelf,
// edited in place (reorder, duplicate, delete, Undo, Clear, Save set), then
//   Preview      -> the SERVER plans it (/api/move/plan {steps}); the plan is drawn and played
//                   at the preview speed. A refused plan shows why, per step, and has no id.
//   Run in Twin  -> the same plan played from the start at machine speed (1×) as a ghost.
//   Run          -> /api/move/run {plan_id}, only after the plan was watched to its end and only
//                   while it is fresh and the machine has not moved.
import { $, $$, svgIcon, esc, message, field } from './ui.js';
import {
  KINDS, AXES_OF, block, resolve, toSteps, summary, endpointText, errorsByStep, isOffset, isZMove,
  withPoint, withFeed, withSeconds, withApproach, setPoint, loadSets, coordStr,
} from './seqmodel.js';
import { shelfHTML, bindShelf } from './seqshelf.js';

const HISTORY = 60;

export function createSequence(ctx) {
  const st = {
    blocks: [], edit: 0, history: [], picking: '', shelf: '', sets: loadSets(), selectedPin: null,
  };
  try {
    const saved = JSON.parse(localStorage.getItem('twin.seq.v1') || '[]');
    if (Array.isArray(saved)) st.blocks = saved.filter(b => b && b.kind in AXES_OF && Array.isArray(b.point)).map(b => block(b.kind, b.point, b.feed, b.seconds, b.approach || null));
  } catch { /* fresh */ }

  const twin = () => ctx.getState().twin || {};
  const start = () => twin().mpos || [-ctx.dims().travel.X / 2, -ctx.dims().travel.Y / 2, -10];
  const box = () => twin().box || null;
  const routes = () => resolve(st.blocks, start(), box());
  const endPoint = () => { const r = routes(); return r.length ? r[r.length - 1].end : start().slice(); };
  const safeZ = () => (box() ? Math.min(box().hi[2], -5) : -5);
  const zLow = () => (box() ? box().lo[2] : -90);
  const pickArea = () => {
    const b = box(), t = ctx.dims().travel;
    return b ? { lo: b.lo.slice(0, 2), hi: b.hi.slice(0, 2) } : { lo: [-t.X, -t.Y], hi: [0, 0] };
  };
  const myPlan = () => { const p = ctx.getState().plan; return p && p.source === 'sequence' ? p : null; };

  // ------------------------------------------------------------ changes
  function change(fn, { keepPicking = false, remember = true } = {}) {
    if (remember) st.history = [...st.history.slice(-(HISTORY - 1)), { blocks: st.blocks, edit: st.edit }];
    fn();
    st.edit = Math.max(0, Math.min(st.edit, st.blocks.length - 1));
    localStorage.setItem('twin.seq.v1', JSON.stringify(st.blocks));
    if (myPlan()) ctx.plans.clear();
    if (!keepPicking) endPicking();
    closeShelf(false);
    render();
  }
  function add(items, keepPicking = false) {
    change(() => {
      st.blocks = [...st.blocks.slice(0, st.edit + 1), ...items, ...st.blocks.slice(st.edit + 1)];
      st.edit = st.blocks.length ? Math.min(st.blocks.length - 1, st.edit + items.length) : 0;
      if (st.blocks.length === items.length) st.edit = items.length - 1;
    }, { keepPicking });
  }
  function reorder(from, to) {
    if (to < 0 || to >= st.blocks.length || from === to) return;
    change(() => {
      const b = st.blocks.slice();
      const [m] = b.splice(from, 1);
      b.splice(to, 0, m);
      st.blocks = b;
      st.edit = to;
    });
  }
  function replaceAt(i, nb) { change(() => { st.blocks = st.blocks.map((b, j) => (j === i ? nb : b)); }); }

  // ------------------------------------------------------------ picking on the model
  function beginPicking(mode) {
    st.picking = mode;
    const a = pickArea();
    ctx.scene.setPicking({
      lo: a.lo, hi: a.hi, z: ctx.dims().deck,
      onPick: xy => {
        if (!xy) { message(box() ? 'Outside the homed box' : 'Outside the XY travel'); return; }
        const z = endPoint()[2];
        if (st.picking === 'replace') {
          const b = st.blocks[st.edit];
          replaceAt(st.edit, setPoint(b, [xy[0], xy[1], b.kind === 'to' ? b.point[2] : z]));
          return;
        }
        const single = st.picking === 'single';
        add([block('xy', [xy[0], xy[1], z], 1500)], !single);
      },
    });
    $('pickNotice').hidden = false;
    $('pickHelp').textContent = mode === 'replace' ? 'Click the model to move this point' : mode === 'single' ? 'Click the model to add a point' : 'Click the model to add points';
    syncPickButton();
  }
  function endPicking() {
    if (!st.picking) return;
    st.picking = '';
    ctx.scene.setPicking(null);
    $('pickNotice').hidden = true;
    syncPickButton();
  }
  function syncPickButton() {
    const b = $('pick');
    if (!b) return;
    b.setAttribute('aria-pressed', String(st.picking === 'append'));
    $('pickLabel').textContent = st.picking === 'append' ? 'Done picking' : 'Pick points';
  }

  // ------------------------------------------------------------ shelf
  function openShelf(view) {
    endPicking();
    st.shelf = view;
    const el = $('moveShelf');
    el.hidden = false;
    el.dataset.view = view;
    $('stepEditor').hidden = true;
    $(view === 'save' ? 'saveMoves' : 'addMove').setAttribute('aria-expanded', 'true');
    el.innerHTML = shelfHTML(view, { blocks: st.blocks, sets: st.sets, positions: ctx.getState().positions });
    bindShelf(view, {
      blocks: st.blocks, sets: st.sets, positions: ctx.getState().positions, endPoint, safeZ, zLow,
      add: items => add(items), open: openShelf, close: () => closeShelf(true), setSets: s => { st.sets = s; },
    });
    if (view !== 'save') beginPicking('single');
    el.scrollIntoView({ block: 'nearest' });
  }
  function closeShelf(redraw = true) {
    if (!st.shelf) return;
    st.shelf = '';
    endPicking();
    if (redraw) render();
  }

  // ------------------------------------------------------------ pins (saved positions + sequence points)
  function pins() {
    const out = ctx.getState().positions.map((q, i) => ({
      name: q.name, p: q.mpos, token: `s${i}`, saved: i,
      onSelect: it => selectPin(it),
    }));
    const used = new Set(out.map(o => o.p.join()));
    const rows = routes();
    for (const r of rows) {
      if (!['to', 'xy'].includes(r.block.kind) || used.has(r.end.join())) continue;
      used.add(r.end.join());
      const a = pickArea();
      out.push({ name: `Point ${r.index + 1}`, p: r.end, token: `p${r.index}`, index: r.index, waypoint: true, lo: a.lo, hi: a.hi,
        onSelect: it => selectPin(it),
        onDrag: (it, p) => { if (!p) { message('Outside the homed box'); return; } const b = st.blocks[it.index]; replaceAt(it.index, setPoint(b, [p[0], p[1], b.point[2]])); } });
    }
    return out;
  }
  function selectPin(item) {
    st.selectedPin = st.selectedPin === item.token ? null : item.token;
    if (item.index != null) st.edit = item.index;
    render();
  }
  function pinAction() {
    const el = $('pinAction');
    const item = st.selectedPin && pins().find(p => p.token === st.selectedPin);
    el.hidden = !item;
    if (!item) return;
    el.innerHTML = `<span>${esc(item.name)}  ${item.p.map(v => coordStr(v)).join('  ')}</span>` +
      (item.waypoint ? '<span class="muted">Drag XY to move it</span>' : '<button id="pinAdd">Add point</button><button id="pinApproach">Approach set</button>');
    if (!item.waypoint) {
      $('pinAdd').onclick = () => { st.selectedPin = null; add([block('to', item.p, 1000)]); };
      $('pinApproach').onclick = () => { st.selectedPin = null; add([block('lift', [0, 0, safeZ()], 400), block('xy', item.p, 1500), block('down', item.p, 300)]); };
    }
  }

  // ------------------------------------------------------------ rendering
  function rowHTML(row, err) {
    const b = row.block, i = row.index, active = i === st.edit;
    const detail = err || row.error || summary(b);
    return `<div class="moveRow${active ? ' focused' : ''}${err || row.error ? ' invalid' : ''}" id="row${i}" data-row="${i}">` +
      `<button class="grip" title="Drag to reorder" aria-label="Move step ${i + 1}" data-grab="${i}"><svg viewBox="0 0 12 18" width="12" height="18" fill="currentColor"><path d="M2 3h2v2H2zM7 3h2v2H7zM2 8h2v2H2zM7 8h2v2H7zM2 13h2v2H2zM7 13h2v2H7z"/></svg></button>` +
      `<button class="choose" data-index="${i}" aria-pressed="${active}"><i>${i + 1}</i><strong>${KINDS[b.kind]}${b.kind === 'down' ? ' ↓' : b.kind === 'lift' ? ' ↑' : ''}</strong><small>${esc(detail)}</small></button></div>`;
  }
  const tiny = (id, desc, ic, off) => `<button id="${id}" class="tiny" aria-label="${desc}" title="${desc}" ${off ? 'disabled' : ''}>${svgIcon(ic)}</button>`;
  function editorHTML(row) {
    if (!row) return '';
    const b = row.block, k = b.kind, rel = isOffset(b), t = ctx.dims().travel;
    const range = [[-t.X, 0], [-t.Y, 0], [-t.Z, 0]];
    let fields = AXES_OF[k].map(a => field(`mAxis${a}`, isZMove(k) ? 'Target Z · machine' : `${rel ? 'Δ' : ''}${'XYZ'[a]}`, b.point[a], 'mm', ...(rel ? [-900, 900] : range[a])));
    if (k === 'wait') fields.push(field('waitSec', 'Duration', b.seconds, 's', 0.01, 10));
    else {
      const L = (ctx.getState().twin || {}).limits || (ctx.model() || {}).limits || {}; // the server's speed limits
      fields.push(field('mFeed', 'Feed', b.feed, 'mm/min', 1, (AXES_OF[k].length === 1 ? L.plan_feed_z : L.plan_feed_xy) || (AXES_OF[k].length === 1 ? 1000 : 10000)));
    }
    const positions = ctx.getState().positions;
    const target = ['xy', 'to'].includes(k)
      ? `<div class="row"><div class="sel flex"><select aria-label="Use saved position" id="preset"><option value="">Saved positions…</option>${positions.map((q, i) => `<option value="${i}">${esc(q.name)}</option>`).join('')}</select>${svgIcon('down')}</div><button id="repick" class="secondary">${svgIcon('cross')}Repick</button></div>` : '';
    const ap = b.approach;
    const stepIn = ['down', 'to', 'xy'].includes(k)
      ? `<label class="jconfirm"><input type="checkbox" id="apOn" ${ap ? 'checked' : ''}><span>Step in over the last part of this move</span></label>` +
        (ap ? `<div class="editFields four">${field('apDist', 'Last', ap.dist, 'mm', 0.005, 20)}${field('apStep', 'Step', ap.step, 'mm', 0.001, 5)}${field('apFeed', 'Feed', ap.feed, 'mm/min', 1, 600)}${field('apDwell', 'Pause each step', ap.dwell_s, 's', 0, 10)}</div>` : '')
      : '';
    const [l1, l2] = endpointText(row);
    return `<div class="row between editHead"><h3>${st.edit + 1} · ${KINDS[k]}</h3><div class="row">` +
      tiny('earlier', 'Move earlier', 'up', !st.edit) + tiny('later', 'Move later', 'down', st.edit === st.blocks.length - 1) +
      tiny('duplicate', 'Duplicate step', 'copy') + tiny('deleteMove', 'Remove step', 'trash') + '</div></div>' +
      target + `<div class="editFields ${fields.length === 4 ? 'four' : fields.length === 3 ? 'three' : ''}">${fields.join('')}</div>` + stepIn +
      `<div class="fact endPoint"><span>${l1}</span><b>${l2}</b></div>`;
  }
  function render() {
    const host = ctx.host();
    if (!host) return;
    const rows = routes();
    const plan = myPlan();
    const serverErr = plan && !plan.ok ? errorsByStep(plan.why) : new Map();
    const count = st.blocks.length;
    const length = rows.reduce((a, r) => a + r.len, 0);
    const why = ctx.plans.blocker(plan);
    const local = rows.find(r => r.error);
    host.innerHTML = `<div id="editing"><div class="row programBar"><h3>${count} ${count === 1 ? 'move' : 'moves'}</h3><div class="flex"></div>` +
      `<button class="text" id="undoMove" ${st.history.length ? '' : 'disabled'}>Undo</button>` +
      `<button class="text" id="saveMoves" aria-controls="moveShelf" aria-expanded="false" ${count ? '' : 'disabled'}>${svgIcon('bookmark')}Save set</button>` +
      `<button class="text" id="clearMoves" ${count ? '' : 'disabled'}>Clear</button></div>` +
      `<div id="blockList">${rows.map(r => rowHTML(r, serverErr.get(r.index))).join('')}</div>` +
      (count ? '' : '<div class="empty">Pick points on the model, or Add move.<br>Moves start from where the machine is now.</div>') +
      `<div class="grid2 addLine"><button class="secondary" id="addMove" aria-controls="moveShelf" aria-expanded="false">${svgIcon('plus')}Add move</button>` +
      `<button class="secondary" id="pick">${svgIcon('cross')}<span id="pickLabel">Pick points</span></button></div>` +
      `<section class="editFieldsWrap" id="moveShelf" aria-label="Move options" hidden></section><div class="editFieldsWrap" id="stepEditor">${editorHTML(rows[st.edit])}</div></div>` +
      `<div id="sequenceFooter"><div class="fact"><span>Path</span><b>${length.toFixed(1)} mm</b>${plan && plan.ok ? `<b>~${plan.est_s ?? '?'} s</b>` : ''}</div>` +
      `<div class="grid2 runGroup"><button id="preview" class="secondary" ${count && !local ? '' : 'disabled'}>Preview</button><button class="secondary" id="twinRun" ${plan && plan.ok ? '' : 'disabled'}>${svgIcon('replay')}Run in Twin</button></div>` +
      `<button class="primary" id="run" ${why ? 'disabled' : ''}>${svgIcon('play')}Run on machine</button>` +
      `<small id="runHint" role="status" class="${plan && !plan.ok ? 'hint bad' : 'hint'}">${esc(local ? `Step ${local.index + 1}: ${local.error}` : plan && !plan.ok ? plan.why.join(' · ') : why)}</small></div>`;
    bind(rows);
    syncPickButton();
    ctx.refreshPins();
    pinAction();
  }

  // ------------------------------------------------------------ binding
  function bind(rows) {
    $('undoMove').onclick = () => { const h = st.history[st.history.length - 1]; if (!h) return; st.history = st.history.slice(0, -1); change(() => { st.blocks = h.blocks; st.edit = h.edit; }, { remember: false }); };
    $('saveMoves').onclick = () => (st.shelf === 'save' ? closeShelf() : openShelf('save'));
    $('clearMoves').onclick = () => change(() => { st.blocks = []; });
    $('addMove').onclick = () => (st.shelf && st.shelf !== 'save' ? closeShelf() : openShelf('add'));
    $('pick').onclick = () => (st.picking === 'append' ? endPicking() : beginPicking('append'));
    $('preview').onclick = () => preview(false);
    $('twinRun').onclick = () => preview(true);
    $('run').onclick = () => ctx.plans.run();
    for (const b of $$('[data-index]')) b.onclick = () => { st.edit = +b.dataset.index; st.selectedPin = null; render(); };
    for (const g of $$('[data-grab]')) bindGrip(g);
    const i = st.edit, b = st.blocks[i];
    if (!b) return;
    $('earlier').onclick = () => reorder(i, i - 1);
    $('later').onclick = () => reorder(i, i + 1);
    $('duplicate').onclick = () => change(() => { st.blocks = [...st.blocks.slice(0, i + 1), b, ...st.blocks.slice(i + 1)]; st.edit = i + 1; });
    $('deleteMove').onclick = () => change(() => { st.blocks = st.blocks.filter((_, j) => j !== i); });
    if ($('preset')) {
      $('preset').onchange = e => { if (e.target.value !== '') replaceAt(i, setPoint(b, ctx.getState().positions[+e.target.value].mpos)); };
      $('repick').onclick = () => beginPicking('replace');
    }
    if ($('apOn')) $('apOn').onchange = e => replaceAt(i, withApproach(b, e.target.checked ? { dist: 1, step: 0.1, feed: 60, dwell_s: 0 } : null));
    for (const f of $$('.editFields input')) {
      f.onkeydown = e => { if (e.key === 'Enter') f.blur(); };
      f.onchange = () => {
        if (f.value === '' || !f.checkValidity()) { f.value = f.defaultValue; message(`Enter a value from ${f.min} to ${f.max}`); return; }
        const v = +f.value;
        const ap = b.approach || {};
        const next = f.id === 'mFeed' ? withFeed(b, v) : f.id === 'waitSec' ? withSeconds(b, v)
          : f.id.startsWith('ap') ? withApproach(b, { ...ap, [{ apDist: 'dist', apStep: 'step', apFeed: 'feed', apDwell: 'dwell_s' }[f.id]]: v })
            : withPoint(b, +f.id.at(-1), v);
        replaceAt(i, next);
      };
    }
  }
  function bindGrip(handle) {
    const from = +handle.dataset.grab;
    handle.onkeydown = e => { if (['ArrowUp', 'ArrowDown'].includes(e.key)) { e.preventDefault(); e.stopPropagation(); reorder(from, from + (e.key === 'ArrowUp' ? -1 : 1)); } };
    handle.onpointerdown = e => {
      if (e.button !== 0) return;
      e.preventDefault();
      handle.setPointerCapture(e.pointerId);
      let to = from;
      const mark = ev => {
        const list = $$('.moveRow');
        to = list.findIndex(el => el.getBoundingClientRect().bottom >= ev.clientY);
        if (to < 0) to = list.length - 1;
        list.forEach((el, k) => { el.classList.toggle('before', k === to && to < from); el.classList.toggle('after', k === to && to > from); });
      };
      handle.onpointermove = mark;
      handle.onpointerup = ev => { mark(ev); handle.onpointermove = null; if (to !== from) reorder(from, to); else { st.edit = from; render(); } };
    };
  }

  // ------------------------------------------------------------ preview + run
  async function preview(inTwin) {
    endPicking();
    let plan = myPlan();
    if (!plan || !ctx.plans.blocker(plan).match(/^(|Watch the preview.*)$/)) {
      plan = await ctx.plans.request({
        path: '/api/move/plan', title: 'Sequence', source: 'sequence', blocks: st.blocks,
        body: { name: 'sequence', steps: toSteps(st.blocks), frame: 'machine' },
      });
      render();
    }
    if (!plan.ok) { message('The server refused the plan: see the steps marked in red'); return; }
    if (inTwin) ctx.transport.restart(1);
    else ctx.transport.play();
  }

  /** Run button and hint follow the clock (plan age, watched, machine moved) without a re-render. */
  let lastFoot = '';
  function updateFooter() {
    const run = $('run');
    if (!run) return;
    const plan = myPlan();
    const local = routes().find(r => r.error);
    const why = ctx.plans.blocker(plan);
    const hint = local ? `Step ${local.index + 1}: ${local.error}` : plan && !plan.ok ? plan.why.join(' · ') : why;
    const key = `${!!why}|${hint}|${!!(plan && plan.ok)}`;
    if (key === lastFoot) return;
    lastFoot = key;
    run.disabled = !!why;
    $('twinRun').disabled = !(plan && plan.ok);
    $('runHint').textContent = hint;
  }

  return {
    render,
    updateFooter,
    pins,
    leave() { endPicking(); closeShelf(false); st.selectedPin = null; $('pinAction').hidden = true; },
    focusStep(k) { if (k != null && k !== st.edit && st.blocks[k]) { st.edit = k; render(); } },
    get edit() { return st.edit; },
    deselect() { if (st.selectedPin) { st.selectedPin = null; render(); } },
  };
}
