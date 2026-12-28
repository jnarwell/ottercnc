// Watch the toolpath (Plan step): every program of the plan in cutting order, played on the machine's
// own 3D model with the blank lying where it will be cut and carved as the tool passes. Nothing is
// sent anywhere: the machine drawn is moved by the player, and goes back to its real position on leave.
import { h } from '../core/dom.js';
import { stockFrame, TOOLS } from '../ws/doc.js';
import { trackFromPlan, colourFn } from '../ws/mfg_sim.js';
import { createHeightmap, resetHeightmap, carveTo } from '../ws/stocksim.js';
import { mergedJob } from '../ws/removal.js';
import { playerView } from '../ui/player.js';
import { lookAtStock, veeOf } from './plan_extra.js';

const AHEAD = 150;   // path segments drawn in front of the tool
const diaOf = k => (TOOLS.find(t => t.value === String(k)) || {}).dia || 3.175;
const nameOf = k => (TOOLS.find(t => t.value === String(k)) || {}).label || (/^\d+$/.test(k) ? `T${k}` : k);

export function createWatch(app, { onStop }) {
  let w = null;
  const zero = () => {
    const z = (app.getState().twin || {}).work_zero;
    return z && z.every(v => v != null) ? z.slice() : [-app.travel.X / 2, -app.travel.Y / 2, -app.travel.Z + 20];
  };
  const toMachine = p => [p[0] + w.off[0], p[1] + w.off[1], p[2] + w.off[2]];

  function start(res, doc) {
    const setup = doc.setups[0], m = mergedJob(res);
    const tr = m && trackFromPlan({ ...res, jobs: [m.job] }, doc, setup, app.limits(), 0);
    if (!tr) return false;
    const fr = stockFrame(setup);
    w = { off: zero(), parts: m.parts, size: [fr.x, fr.y, fr.z], hm: createHeightmap(fr.x, fr.y, fr.z, 0.2), idx: -1, now: h('b', {}, ''), el: null };
    w.stock = tr.pts.map(p => [p[0], p[1], Math.max(p[2], -fr.z)]);
    w.pts = tr.pts.map(toMachine);
    w.track = { ...tr, id: `watch-${tr.id}`, title: '', kind: 'sim', segs: tr.segs || [] };
    w.colour = colourFn(w.track, 'kind');
    app.player.load(w.track);
    app.scene.setLayers({ stock: true });
    show(0);
    app.player.play();
    return true;
  }
  /** carve up to point idx, each tool at its own width; a jump back starts from the whole blank */
  function show(idx) {
    if (idx < w.idx) { resetHeightmap(w.hm); w.idx = -1; }
    for (const p of w.parts) {
      if (idx < p.from || w.idx >= p.to) continue;
      w.hm.upTo = Math.max(p.from + 1, w.idx + 1);
      carveTo(w.hm, w.stock, Math.min(idx, p.to), Math.max(0.05, diaOf(p.tool) / 2), veeOf(p.tool));
    }
    w.idx = idx;
    app.scene.setSolidStock({ lo: [w.off[0], w.off[1], w.off[2] - w.size[2]], size: w.size, hm: w.hm });
    const p = w.parts.find(q => idx <= q.to) || w.parts[w.parts.length - 1];
    w.now.textContent = nameOf(p.tool);
  }
  const live = () => !!(w && app.player.track && app.player.track.id === w.track.id);
  function stop() {
    if (!w) return;
    if (live()) app.player.clear();
    app.scene.setSolidStock(null);
    w = null;
  }
  return {
    start, stop,
    get on() { return !!w; },
    /** the camera on the stock, once the 3D view has taken its place beside the plan */
    look() { setTimeout(() => { if (w) lookAtStock(app.scene, [w.off[0], w.off[1], w.off[2] - w.size[2]], w.size, 3.6); }, 120); },
    /** where the drawn machine stands while a path plays: null puts it back on its live position */
    pose() {
      if (!live()) return null;
      const s = app.player.sample();
      if (!s || !s.p) return null;
      if (s.idx !== w.idx) show(s.idx);
      return toMachine(s.p);
    },
    drawing() {
      if (!w) return {};
      const s = live() ? app.player.sample() : null;
      return { toolpath: { pts: w.pts, upTo: s ? s.idx : w.pts.length - 1, at: s && s.p ? toMachine(s.p) : null,
        // only the cut just ahead: the whole path drawn over the blank hid what had been cut
        hidden: i => { const u = s ? s.idx : 0; return i < u - 1 || i > u + AHEAD; },
        colorOf: w.colour, dashed: i => (w.track.segs[i + 1] || {}).kind === 'air' } };
    },
    /** the player under the plan, kept across repaints */
    el() {
      if (!w) return null;
      if (!w.el) {
        const v = playerView(app.player, {});
        const close = h('button', { class: 'btn', type: 'button', onclick: () => { stop(); onStop(); } }, 'Close');
        w.el = h('div', { class: 'card watchbar', 'data-watch': '1' },
          h('div', { class: 'row between' }, h('span', {}, w.now, h('span', { class: 'muted' }, ' · preview, your machine is not moving')), close), v.el || v);
      }
      return w.el;
    },
  };
}
