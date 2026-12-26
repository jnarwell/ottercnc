// Plan step additions: "how it was chosen" (the planner's search: combinations, strategies, the
// time-vs-error Pareto front and the rule that picked the winner) and the stock-removal preview
// (the plan carved into a heightfield of the stock, shown on the twin).
import { h, icon } from '../core/dom.js';
import { searchSummary, whyChosen, frontierChart, assemblyLine, directionLine, speedLine } from './search_logic.js';
import { removalFromPlan } from '../ws/removal.js';
import { TOOLS } from '../ws/doc.js';
import { fmtTol, mmInText } from '../ws/units.js';

const NS = 'http://www.w3.org/2000/svg';
function s(tag, attrs, text) {
  const el = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs || {})) el.setAttribute(k, v);
  if (text != null) el.textContent = text;
  return el;
}

function chart(f) {
  const c = frontierChart(f, { w: 340, h: 180, pad: 44 });
  if (!c) return h('div', { class: 'muted' }, 'No plan held the tolerance, so there is no front to draw.');
  const root = s('svg', { viewBox: `0 0 ${c.w} ${c.h}`, class: 'fchart', role: 'img', 'aria-label': 'Time against predicted error' });
  root.append(s('line', { x1: c.pad, y1: c.h - c.pad + 8, x2: c.w - 6, y2: c.h - c.pad + 8, class: 'ax' }), s('line', { x1: c.pad, y1: 6, x2: c.pad, y2: c.h - c.pad + 8, class: 'ax' }));
  c.xTicks.forEach((t, i) => root.append(s('text', { x: t.x, y: c.h - c.pad + 22, 'text-anchor': i === c.xTicks.length - 1 ? 'end' : 'middle' }, t.label)));
  for (const t of c.yTicks) root.append(s('text', { x: c.pad - 4, y: t.y + 3, 'text-anchor': 'end' }, t.label));
  root.append(s('text', { x: (c.w + c.pad) / 2, y: c.h - 4, 'text-anchor': 'middle' }, 'cutting time'));
  if (f.tolerance_mm) {
    root.append(s('line', { x1: c.pad, y1: c.tolY, x2: c.w - 6, y2: c.tolY, class: 'tl' }), s('text', { x: c.w - 8, y: c.tolY - 3, 'text-anchor': 'end', class: 'tlt' }, `tolerance ±${fmtTol(f.tolerance_mm)}`));
  }
  root.append(s('polyline', { points: c.edge.map(p => `${p.x},${p.y}`).join(' '), class: 'fl2' }));
  for (const p of c.points) {
    const dot = s('circle', { cx: p.x, cy: p.y, r: 2.6, class: 'pt' });
    dot.append(s('title', {}, `${/^\d+$/.test(String(p.p.tool)) ? 'T' : ''}${p.p.tool}, ${p.p.strategy}: ${p.p.time_s} s, ${fmtTol(p.p.pred_error_mm)}`));
    root.append(dot);
  }
  if (c.chosen) root.append(s('circle', { cx: c.chosen.x, cy: c.chosen.y, r: 5, class: 'ch' }));
  return root;
}

/** the collapsible "how it was chosen" block, or null when the plan carries no search */
export function searchView(res, doc) {
  const sum = searchSummary(res, doc);
  if (!sum) return null;
  const d = h('details', { class: 'search' }, h('summary', {}, icon('chart', 14),
    h('span', {}, h('b', {}, 'How this plan was chosen'), ` (${sum.tried.toLocaleString('en')} tried, ${sum.feasible.toLocaleString('en')} held the tolerance)`)));
  const body = h('div', { class: 'sbody' });
  for (const f of sum.features) {
    const a = f.searched || {};
    body.append(h('div', { class: 'sfeat' }, chart(f),
      h('div', {}, h('h4', {}, `${f.name}: ${f.tried.toLocaleString('en')} tried, ${f.feasible.toLocaleString('en')} feasible, ${(f.frontier || []).length} on the time / error / tool-wear front`),
        h('p', { class: 'why' }, whyChosen(f)),
        speedLine(f) ? h('div', { class: 'axes', 'data-speed': f.speed.capped_by, 'data-tip': f.speed.vc_source }, speedLine(f)) : null,
        directionLine(f) ? h('div', { class: 'axes', 'data-tip': directionLine(f).tip }, directionLine(f).text) : null,
        assemblyLine(f) ? h('div', { class: 'axes', 'data-tip': ((f.assembly || {})[f.chosen && f.chosen.tool] || {}).compliance_source || '' }, assemblyLine(f)) : null,
        h('div', { class: 'axes' }, 'Dots: plans no other beats on time, error and tool wear together. Line: the time-vs-error edge. Blue: chosen.'),
        h('div', { class: 'axes' }, `Searched: tools ${(a.tools || []).map(t => (/^\d+$/.test(String(t)) ? `T${t}` : t)).join(', ') || 'none'} · ${a.dials || 0} spindle speeds · ${a.step_downs || 0} step-downs · ${a.engagements || 0} step-overs · ${mmInText((a.strategies || []).join(', '))}`))));
  }
  d.append(body);
  return d;
}

const diaOf = k => (TOOLS.find(t => t.value === String(k)) || {}).dia || 3.175;

/** the plan's stock removal on the twin (machine mm: the stock's top-front-left sits at `zero`), or off */
export function showRemoval(app, res, setup, zero, on) {
  if (!on || !res) { app.scene.setSolidStock(null); return null; }
  const r = removalFromPlan(res, setup, diaOf);
  if (!r) { app.scene.setSolidStock(null); return null; }
  const lo = [zero[0], zero[1], zero[2] - r.size[2]];
  app.scene.setSolidStock({ lo, size: r.size, hm: r.hm });
  lookAtStock(app.scene, lo, r.size);
  return r;
}

/** bring the camera to the carved stock: same viewing direction, about three stock-widths away */
function lookAtStock(scene, lo, size) {
  const { camera, controls } = scene;
  if (!camera || !controls) return;
  const c = [lo[0] + size[0] / 2, lo[1] + size[1] / 2, lo[2] + size[2]];
  const dir = camera.position.clone().sub(controls.target).normalize();
  const dist = Math.max(size[0], size[1]) * 2.2;
  controls.target.set(c[0], c[1], c[2]);
  camera.position.set(c[0] + dir.x * dist, c[1] + dir.y * dist, c[2] + dir.z * dist);
  controls.update && controls.update();
  scene.invalidate();
}
