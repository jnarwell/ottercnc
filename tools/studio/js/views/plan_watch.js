// The cut in 3D (Plan step): the stock as the plan leaves it, carved with each cutter's own shape, and the
// whole toolpath in the scene, coloured by pass. It is there as soon as there is a plan; Watch it cut plays
// it on the drawn machine. Nothing is sent anywhere: the machine drawn goes back to its real position after.
import { h, icon } from '../core/dom.js';
import { stockFrame, TOOLS, MATERIALS } from '../ws/doc.js';
import { stockLook } from '../flows/job_setup.js';
import { trackFromPlan, colourFn } from '../ws/mfg_sim.js';
import { createHeightmap, resetHeightmap, carveTo } from '../ws/stocksim.js';
import { mergedJob } from '../ws/removal.js';
import { playerView } from '../ui/player.js';
import { PASS } from '../ws/passes.js';

const AHEAD = 150;   // without the 3D toolpath: path segments drawn in front of the tool
const nameOf = k => (TOOLS.find(t => t.value === String(k)) || {}).label || (/^\d+$/.test(k) ? `T${k}` : k);
const PASS_VAR = { cut: '--tp-feed', finish: '--tp-lead', ramp: '--tp-ramp', link: '--tp-link', drill: '--accent', air: '--tp-rapid' };
export const PASS_WORD = { cut: 'Clearing and cutting', finish: 'Finishing', ramp: 'Ramping in', link: 'Linking', drill: 'Drilling', air: 'Rapids' };
const METAL = /aluminium|copper|steel|metal/i;

/** the pass type of a move, from the planner's record of it */
export function passOf(seg) {
  const k = (seg || {}).kind;
  if (k === 'air') return 'air';
  if (k === 'drill' || k === 'ramp') return k;
  if (k === 'lift' || k === 'link') return 'link';
  return /( finish| final pass)$/.test((seg || {}).op || '') ? 'finish' : 'cut';
}
export function createWatch(app, { onStop, material = () => null }) {
  let w = null, playing = false;
  const passes = { ...Object.fromEntries(PASS.map(k => [k, true])), air: false };
  let only = null;    // one feature's toolpath alone
  let paths = true;
  const carve = () => app.scene.carve || null;
  const zero = () => {
    const z = (app.getState().twin || {}).work_zero;
    return z && z.every(v => v != null) ? z.slice() : [-app.travel.X / 2, -app.travel.Y / 2, -app.travel.Z + 20];
  };
  const toMachine = p => [p[0] + w.off[0], p[1] + w.off[1], p[2] + w.off[2]];
  const css = v => getComputedStyle(document.documentElement).getPropertyValue(v).trim() || '#888';

  /** draw this plan's result (once per plan: a repaint keeps the camera, the play position and the toggles) */
  function show(res, doc) {
    const setup = doc.setups[0], fr = stockFrame(setup), mat = material() || setup.stock.material;
    const id = `${res.plan_id || ''}|${mat}|${[fr.x, fr.y, fr.z]}`;
    const off = zero();
    if (w && w.id === id) { if (off.some((v, i) => Math.abs(v - w.off[i]) > 1e-6)) { w.off = off; w.pts = w.stock.map(toMachine); place(); } apply(); return true; }
    const m = mergedJob(res);
    const tr = m && trackFromPlan({ ...res, jobs: [m.job] }, doc, setup, app.limits(), 0);
    if (!tr) { stop(); return false; }
    stop();
    const segs = tr.segs || [], feats = [...new Set(segs.map(s => s.feature).filter(Boolean))];
    w = { id, off, parts: m.parts, size: [fr.x, fr.y, fr.z], feats, segs, idx: -1, now: h('b', {}, ''), el: null, kinds: new Set(segs.slice(1).map(passOf)) };
    w.stock = tr.pts.map(p => [p[0], p[1], p[2]]);
    w.pts = w.stock.map(toMachine);
    w.track = { ...tr, id: `watch-${tr.id}`, title: '', kind: 'sim', segs };
    w.look = stockLook(mat);
    w.metal = METAL.test((MATERIALS.find(x => x.value === mat) || {}).group || '');
    if (!carve()) { w.hm = createHeightmap(fr.x, fr.y, fr.z, 0.2); w.colour = colourFn(w.track, 'kind'); }
    app.scene.setLayers({ stock: true });
    place();
    upTo(w.stock.length - 1);
    apply();
    look();
    return true;
  }
  function place() {
    if (!carve()) return;
    carve().set({ id: w.id, lo: [w.off[0], w.off[1], w.off[2] - w.size[2]], size: w.size, pts: w.stock, colour: w.look, metal: w.metal,
      parts: w.parts.map(p => ({ from: p.from, to: p.to, cutter: p.cutter })),
      code: i => PASS.indexOf(passOf(w.segs[i])) + 8 * Math.max(0, w.feats.indexOf((w.segs[i] || {}).feature)),
      colours: Object.fromEntries(PASS.map(k => [k, css(PASS_VAR[k])])) });
  }
  function apply() {
    if (carve() && w) carve().show({ passes, only: only == null ? -1 : w.feats.indexOf(only), lines: paths });
    app.scene.invalidate();
  }
  /** carve up to point idx, each tool at its own shape; a jump back starts from the whole blank */
  function upTo(idx, tip = null) {
    if (carve()) carve().carveTo(idx, tip, playing);
    else {
      if (idx < w.idx) { resetHeightmap(w.hm); w.idx = -1; }
      const flat = w.stock.map(p => [p[0], p[1], Math.max(p[2], -w.size[2])]);
      for (const p of w.parts) {
        if (idx < p.from || w.idx >= p.to) continue;
        w.hm.upTo = Math.max(p.from + 1, w.idx + 1);
        carveTo(w.hm, flat, Math.min(idx, p.to), Math.max(0.05, p.cutter.dia_mm / 2), p.cutter.kind === 'vee' ? Math.tan(p.cutter.angle_deg * Math.PI / 360) : 0);
      }
      app.scene.setSolidStock({ lo: [w.off[0], w.off[1], w.off[2] - w.size[2]], size: w.size, hm: w.hm });
    }
    w.idx = idx;
    const p = w.parts.find(q => idx <= q.to) || w.parts[w.parts.length - 1];
    w.now.textContent = nameOf(p.tool);
    app.scene.invalidate();
  }
  const live = () => !!(w && playing && app.player.track && app.player.track.id === w.track.id);
  function play() {
    if (!w) return false;
    playing = true;
    app.player.load(w.track);
    upTo(0);
    app.player.play();
    return true;
  }
  /** end the playback: the finished stock again, the drawn machine back where it really is */
  function finish() {
    if (!w || !playing) return;
    if (live()) app.player.clear();
    playing = false; w.el = null;
    upTo(w.stock.length - 1);
  }
  function stop() {
    if (!w) return;
    if (live()) app.player.clear();
    playing = false;
    if (carve()) carve().clear();
    app.scene.setSolidStock(null);
    app.scene.invalidate();
    w = null;
  }
  function look() {
    const id = w.id, lo = [w.off[0], w.off[1], w.off[2] - w.size[2]];
    const go = () => { if (w && w.id === id && app.scene.frameBox) app.scene.frameBox(lo, [lo[0] + w.size[0], lo[1] + w.size[1], lo[2] + w.size[2]], [0.18, -0.72, 0.68]); };
    setTimeout(go, 160);   // once the 3D view has taken its place beside the plan
  }
  return {
    show, play, stop, finish,
    get on() { return !!w; },
    get playing() { return playing; },
    look: () => { if (w) look(); },
    get only() { return only; },
    /** one feature's toolpath alone; the same again shows them all */
    pick(fid) { only = only === fid ? null : fid; apply(); },
    /** where the drawn machine stands: along the path while it plays. Otherwise its live position, unless it
     *  stands over the stock drawn here, where it would hide the cut: then it is drawn at its home corner */
    pose() {
      if (live()) {
        const s = app.player.sample();
        if (!s || !s.p) return null;
        if (s.idx !== w.idx || carve()) upTo(s.idx, s.p.slice(0, 3));
        return toMachine(s.p);
      }
      const p = w && ((app.getState().twin || {}).mpos);
      if (!p || !p.every(v => v != null)) return null;
      const m = 120, over = p[0] > w.off[0] - m && p[0] < w.off[0] + w.size[0] + m && p[1] > w.off[1] - m && p[1] < w.off[1] + w.size[1] + m;
      return over ? [0, 0, 0] : null;
    },
    drawing() {
      if (!w || carve()) return {};
      const s = live() ? app.player.sample() : null;
      return { toolpath: { pts: w.pts, upTo: s ? s.idx : w.pts.length - 1, at: s && s.p ? toMachine(s.p) : null,
        hidden: i => { const u = s ? s.idx : 0; return i < u - 1 || i > u + AHEAD; },
        colorOf: w.colour, dashed: i => (w.track.segs[i + 1] || {}).kind === 'air' } };
    },
    /** the pass types in this plan, each a switch for its lines */
    legend() {
      if (!w || !carve()) return null;
      const chip = (on, label, colour, run) => h('button', { class: `passchip${on ? ' on' : ''}`, type: 'button', 'aria-pressed': String(on), 'data-pass': label, onclick: run },
        colour ? h('span', { class: 'swatch', style: { background: colour } }) : icon('explain', 12), label);
      return h('div', { class: 'passes row wrap', role: 'group', 'aria-label': 'Toolpath shown' },
        chip(paths, 'Toolpath', null, () => { paths = !paths; apply(); onStop(); }),
        ...(paths ? PASS.filter(k => w.kinds.has(k)).map(k => chip(passes[k], PASS_WORD[k], css(PASS_VAR[k]), () => { passes[k] = !passes[k]; apply(); onStop(); })) : []));
    },
    /** the player under the plan while it plays, kept across repaints */
    el() {
      if (!w || !playing) return null;
      if (!w.el) {
        const v = playerView(app.player, {});
        const close = h('button', { class: 'btn', type: 'button', onclick: () => { finish(); onStop(); } }, 'Close');
        w.el = h('div', { class: 'card watchbar', 'data-watch': '1' },
          h('div', { class: 'row between' }, h('span', {}, w.now, h('span', { class: 'muted' }, ' · preview, your machine is not moving')), close), v.el || v);
      }
      return w.el;
    },
  };
}
