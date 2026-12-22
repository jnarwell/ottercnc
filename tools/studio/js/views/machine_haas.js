// What a Haas said about itself, read from the control (never typed in): model, serial, software,
// control generation, options, and the raw replies OtterCNC keeps so a real control's formats can
// be checked. Used by the Machines summary and the Control panel. /api/haas/<id>/control.
import { h } from '../core/dom.js';
import { button } from '../ui/components.js';

const GEN_WORD = { NGC: 'Next Generation Control', classic: 'classic control', unknown: 'not yet known' };

/** "2026-12-21 10:39" from an ISO time */
export const readAt = iso => String(iso || '').slice(0, 16).replace('T', ' ');

/** The rows of identity, generation and links, from /api/haas/<id>/control */
export function identityRows(c) {
  const id = c.identity || {}, sv = c.services || {}, gen = (c.generation || {}).generation || id.generation || 'unknown';
  const ev = ((c.generation || {}).evidence || []).join('; ');
  const src = id.source || {};
  const row = (l, v, tip) => [h('div', { class: 'l' }, l), h('div', { class: 'v mono', 'data-tip': tip || null }, v || '-')];
  return [
    ...row('Model', id.model, src.model ? `read from ${src.model}` : null),
    ...row('Serial', id.serial, src.serial ? `read from ${src.serial}` : null),
    ...row('Software', id.software, src.software ? `read from ${src.software}` : null),
    ...row('Control', gen === 'unknown' ? 'not yet known' : `Haas ${gen}`, ev ? `${GEN_WORD[gen] || gen}: ${ev}` : null),
    ...row('Links', [sv.mtconnect ? 'MTConnect' : null, sv.mdc ? 'MDC' : null].filter(Boolean).join(' + ') || 'none'),
  ];
}

// Haas's MTConnect option names, in a machinist's words (the control's name stays in the tooltip)
const OPTION_WORD = { MaxPurchSpindleSpeed: 'Max spindle speed', RigidTapping: 'Rigid tapping', ThroughSpindleCoolant: 'Through-spindle coolant',
  HighSpeedMachining: 'High speed machining', Macros: 'Macros', ToolChangerPockets: 'Tool changer pockets' };
const optWord = k => OPTION_WORD[k] || k.replace(/([a-z])([A-Z])/g, '$1 $2').replace(/ ([A-Z])(?=[a-z])/g, (m, c) => ` ${c.toLowerCase()}`);

/** options as chips: name (value), named as a machinist would; the control's own words on hover */
export function optionChips(opts) {
  const ks = Object.keys(opts || {});
  if (!ks.length) return h('div', { class: 'note muted' }, 'The control lists no options');
  return h('div', { class: 'row wrap haas-opts' }, ks.map(k => {
    const v = String(opts[k] ?? '');
    const off = /^(off|no|0|disabled|false)$/i.test(v);
    return h('span', { class: `badge${off ? '' : ' info'}`, 'data-tip': `${k}: ${v || 'listed'} (read from the control)` }, `${optWord(k)}${v && !/^(on|yes|enabled|true)$/i.test(v) ? ` · ${v}` : ''}`);
  }));
}

/** the Machines summary card for a Haas; cache[mid] holds the reply between paints */
export function haasCard(app, mid, paint, cache, { onRead } = {}) {
  if (!cache[mid]) {
    cache[mid] = { loading: true };
    app.get(`/api/haas/${mid}/control`).then(r => { cache[mid] = r.ok ? r.data : { error: r.error }; paint(); });
  }
  const c = cache[mid];
  const head = (extra = null) => h('div', { class: 'row between' }, h('b', {}, 'Read from the control'), extra);
  if (c.loading) return h('div', { class: 'card haas-id' }, head(), h('p', { class: 'note' }, 'Reading…'));
  if (c.error || !c.identity) return h('div', { class: 'card haas-id' }, head(), h('p', { class: 'note' }, c.error || 'Not read yet: connect the machine in Control'));
  const caps = c.captures || [];
  const read = async () => {
    const r = await app.post(`/api/haas/${mid}/relearn`, {});
    delete cache[mid];
    if (onRead) onRead(r);
    paint();
  };
  return h('div', { class: 'card haas-id' },
    head(h('span', { class: 'badge ok', 'data-tip': `OtterCNC read these from the Haas at ${c.host || ''}: nothing here was typed in` }, `read ${readAt(c.read_at)}`)),
    h('div', { class: 'pg' }, ...identityRows(c)),
    h('div', { class: 'l', style: { marginTop: '6px' } }, 'Options'), optionChips(c.options),
    h('div', { class: 'row between', style: { marginTop: '6px' } },
      h('span', { class: 'note muted', 'data-tip': 'The exact replies, kept so a real control\'s formats can be checked. They go out only with the data you agreed to share.' },
        caps.length ? `Raw replies kept: ${caps.map(x => `${x.stage} ${readAt(x.taken)}`).join(', ')}` : 'Raw replies: on first connect'),
      button('Read the control again', { icon: 'learn', kind: 'ghost', onClick: read })));
}
