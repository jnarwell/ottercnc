// Keep-out zones and the home checklist of the machine Control drives, edited in Control's Details.
// The server keeps both per machine (GET /api/studio/machines/<id>/rules); writes are person-only.
// Zones are boxes in machine coordinates; an axis left empty spans the whole travel on that axis.

import { h } from '../core/dom.js';
import { button, stepper } from '../ui/components.js';
import { modal, toast } from '../ui/overlay.js';

import { AXES, zoneWords, zoneBody } from './zones_logic.js';

export { zoneWords, zoneBody };

export function createZones(app) {
  let rules = null, forMachine = null, loading = false;
  const mid = () => (app.settings() || {}).active_machine;
  const base = () => `/api/studio/machines/${encodeURIComponent(mid())}`;

  async function load(force = false) {
    const m = mid();
    if (!m || loading || (!force && forMachine === m && rules)) return;
    loading = true;
    const r = await app.get(`${base()}/rules`);
    loading = false;
    if (r.ok) { rules = r.data; forMachine = m; app.scene.setZones(rules.keep_out); app.workspace('control').refresh(); }
  }
  async function write(path, body, what) {
    const r = await app.post(`${base()}${path}`, body);
    if (!r.ok) { app.refuse(what, r.error); return false; }
    await load(true);
    app.kick();
    return true;
  }

  function corner(label) {
    const vals = [null, null, null];
    const steps = AXES.map((a, i) => stepper({ value: null, allowEmpty: true, step: 1, digits: 1, unit: 'mm', label: `${label} ${a.toUpperCase()}`, onChange: v => { vals[i] = v; } }));
    const here = button('Use current position', { icon: 'zero', kind: 'ghost', onClick: () => {
      const p = (app.getState().twin || {}).mpos;
      if (!p) { app.refuse('use current position', 'no position from the machine'); return; }
      p.forEach((v, i) => { vals[i] = v; steps[i].set(v); });
    } });
    const el = h('div', { class: 'zcorner' }, h('div', { class: 'row between' }, h('b', {}, label), here),
      h('div', { class: 'pg' }, AXES.map((a, i) => [h('div', { class: 'l' }, a.toUpperCase()), h('div', { class: 'v' }, steps[i])])));
    return { el, vals };
  }

  async function addZone() {
    const name = h('input', { class: 'tin', type: 'text', placeholder: 'e.g. Vise', 'aria-label': 'Zone name' });
    const a = corner('Corner 1'), b = corner('Corner 2');
    const ok = await modal({ title: 'Add keep-out zone', icon: 'keepout', ok: 'Add zone',
      body: h('div', { class: 'zform' }, h('div', { class: 'pg' }, h('div', { class: 'l' }, 'Name'), h('div', { class: 'v' }, name)), a.el, b.el) });
    if (!ok) return;
    let body;
    try { body = zoneBody(name.value, a.vals, b.vals); } catch (e) { app.refuse('add keep-out zone', e.message); return; }
    if (await write('/keep-out', body, 'add keep-out zone')) toast(zoneWords(body), 'ok', { title: `Keep-out: ${body.name}` });
  }

  async function editChecklist() {
    const items = [...((rules && rules.home_checklist) || [])];
    const list = h('div', { class: 'hclist' });
    const paint = () => list.replaceChildren(...items.map((t, i) => h('div', { class: 'row between' }, h('span', {}, t),
      h('button', { class: 'ib sm', type: 'button', 'aria-label': `Remove ${t}`, 'data-tip': 'Remove', onclick: () => { items.splice(i, 1); paint(); } }, '×'))));
    paint();
    const add = h('input', { class: 'tin', type: 'text', placeholder: 'Add an item, then Enter', 'aria-label': 'New checklist item' });
    add.addEventListener('keydown', e => { if (e.key === 'Enter' && add.value.trim()) { items.push(add.value.trim()); add.value = ''; paint(); } });
    const ok = await modal({ title: 'Home checklist', icon: 'home', ok: 'Save', body: h('div', { class: 'zform' }, list, add) });
    if (ok) await write('/home-checklist', { items }, 'save home checklist');
  }

  /** the Details block: named zones with remove, Add zone, and the home checklist */
  function render() {
    load();
    const zones = (rules && rules.keep_out) || [];
    const n = rules ? rules.home_checklist.length : 0;
    return h('div', { class: 'zones' },
      zones.map(z => h('div', { class: 'zrow' }, h('b', { 'data-tip': z.why || null }, z.name), h('span', { class: 'note mono' }, zoneWords(z)),
        h('button', { class: 'ib sm', type: 'button', 'aria-label': `Remove ${z.name}`, 'data-tip': 'Remove this zone',
          onclick: () => write(`/keep-out/${encodeURIComponent(z.name)}/remove`, {}, 'remove keep-out zone') }, '×'))),
      h('div', { class: 'row wrap' }, button('Add zone', { icon: 'plus', kind: 'ghost', disabled: mid() ? '' : 'no machine', onClick: addZone }),
        button(`Home checklist (${n})`, { icon: 'home', kind: 'ghost', disabled: rules ? '' : 'loading', onClick: editChecklist })));
  }
  const sig = () => [forMachine, rules && rules.home_checklist.length, rules && rules.keep_out.map(z => z.name)];
  return { render, sig, load };
}
