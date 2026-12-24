// "Get the most from your machine": a full-page guide over the app, one thing per page, in the
// setup wizard's look (firstrun.js, .setup classes). It reads the machine (GET /api/getmore/<id>,
// reads only), shows what is on and what is off, gives the exact steps for each thing that is off
// with where each step comes from, and "Check again" reads the machine again to confirm the change.
// The last page says what OtterCNC can do on this machine now and what it still cannot.
// OtterCNC never changes the controller: every step is done by the person at the machine.
import { h, icon } from '../core/dom.js';
import { button } from '../ui/components.js';
import { toast } from '../ui/overlay.js';

const WORD = { on: 'On', off: 'Off', unknown: 'Not known', info: 'For your information' };
const KIND = { on: 'ok', off: 'warn', unknown: 'info', info: 'info' };
const FAMILY = { haas: 'Haas', grbl: 'Grbl', linuxcnc: 'LinuxCNC' };

/** the status of one item as a badge */
const badge = st => h('span', { class: `badge ${KIND[st] || 'info'} gm-badge` }, WORD[st] || st);

export function openGetMore(app, { machine } = {}) {
  const mid = machine || app.settings().active_machine;
  const layer = document.getElementById('layer');
  const root = h('div', { class: 'setup getmore', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Get more from this machine' });
  layer.append(root);
  let g = null, err = null, cur = 0, busy = false, checked = {}, folder = null;

  function close() {
    root.remove();
    document.removeEventListener('keydown', onKey, true);
  }
  function onKey(e) {
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(); }
  }
  document.addEventListener('keydown', onKey, true);

  async function load() {
    busy = true; paint();
    const r = await app.get(`/api/getmore/${encodeURIComponent(mid)}`);
    busy = false;
    if (r.ok) { g = r.data; err = null; } else err = r.error;
    if (g && folder === null) folder = g.folder || '';
    paint();
    return r;
  }
  const checks = () => (g ? g.checks : []);
  const pages = () => ['intro', ...checks().map(c => c.id), 'summary'];

  /** read the machine again and say whether this item changed */
  async function checkAgain(c) {
    const before = c.status;
    const r = await load();
    if (!r.ok) return;
    const now = checks().find(x => x.id === c.id) || {};
    checked[c.id] = { before, now: now.status, at: new Date().toLocaleTimeString() };
    paint();
  }
  async function useFolder(c) {
    busy = true; paint();
    const r = await app.post(`/api/haas/${encodeURIComponent(mid)}/folder`, { folder: (folder || '').trim() });
    busy = false;
    if (!r.ok) { toast(r.error, 'bad', { title: 'Program folder' }); paint(); return; }
    await checkAgain(c);
  }

  function sourceList(keys) {
    const src = (g && g.sources) || {};
    return h('ul', { class: 'gm-sources' }, keys.map(k => {
      const s = src[k] || { label: k };
      const link = /^https?:/.test(s.url || '') ? h('a', { href: s.url, target: '_blank', rel: 'noopener' }, s.label) : h('span', {}, `${s.label}${s.url ? ` (${s.url})` : ''}`);
      return h('li', {}, link, s.read ? h('span', { class: 'setup-note' }, ` · ${s.read}`) : null);
    }));
  }

  // ---- pages: [title, lead, body]
  function intro() {
    const fam = FAMILY[g.family] || g.family;
    const offs = checks().filter(c => c.status === 'off' || c.status === 'unknown').length;
    if (g.family === 'none') return [`Get more from ${g.name}`, 'OtterCNC has no link to this machine yet: connect it, then come back here to see what its controller offers.', null];
    return [`Get more from ${g.name}`,
      `${offs ? `${offs} thing${offs > 1 ? 's' : ''} on this ${fam} ${offs > 1 ? 'are' : 'is'} off or not known yet. Each page shows how to turn one on at the machine.` : `Everything OtterCNC checks on this ${fam} is on.`} You make each change yourself.`,
      [h('div', { class: 'setup-list' }, checks().map((c, i) => h('button', { class: 'setup-found gm-row', type: 'button', onclick: () => go(i + 1) },
        h('div', { class: 'grow' }, h('b', {}, c.title), h('div', { class: 'setup-note' }, c.found)), badge(c.status))))]];
  }
  function itemPage(c) {
    const ck = checked[c.id];
    const off = c.status === 'off' || c.status === 'unknown';
    const body = [
      h('div', { class: 'setup-found' }, h('div', { class: 'grow' }, h('div', { class: 'setup-note' }, 'What OtterCNC saw'), h('b', {}, c.found)), badge(c.status)),
      h('div', {}, h('div', { class: 'setup-sub' }, 'What it gives you'), h('p', { class: 'gm-p' }, c.gives)),
    ];
    if (c.steps.length && c.status !== 'info') {
      body.push(h('div', {}, h('div', { class: 'setup-sub' }, off ? 'How to turn it on, at the machine' : 'If you need to set it up again'),
        h('ol', { class: 'gm-steps' }, c.steps.map(s => h('li', {}, s)))));
    } else if (c.steps.length) {
      body.push(h('div', {}, h('div', { class: 'setup-sub' }, 'To change it'), h('ol', { class: 'gm-steps' }, c.steps.map(s => h('li', {}, s)))));
    }
    if (c.notes && c.notes.length) body.push(h('div', { class: 'gm-p' }, ...c.notes.map(n => h('div', {}, n))));
    if (c.unverified.length) {
      body.push(h('div', { class: 'gm-unverified' }, h('b', {}, 'Unverified'), ...c.unverified.map(u => h('div', {}, u))));
    }
    if (c.id === 'programs' && g.family === 'haas') {
      const inp = h('input', { class: 'setup-in', type: 'text', value: folder || '', placeholder: '/Volumes/USB, or the mounted share', 'aria-label': 'Program folder' });
      inp.addEventListener('input', () => { folder = inp.value; });
      inp.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); useFolder(c); } });
      body.push(h('div', {}, h('div', { class: 'setup-sub' }, 'The folder OtterCNC saves programs to'),
        h('div', { class: 'setup-row' }, inp, button(busy ? 'Checking…' : 'Use this folder', { kind: 'primary', disabled: busy ? 'Checking' : '', onClick: () => useFolder(c) }))));
    }
    if (c.check !== 'person') {
      const what = c.check === 'folder' ? 'Checks the folder on this computer again' : 'Reads the machine again: nothing is sent that changes it';
      body.push(h('div', { class: 'setup-row' }, button(busy ? 'Reading…' : 'Check again', { icon: 'loop', disabled: busy ? 'Reading' : '', tip: what, onClick: () => checkAgain(c) }),
        ck ? h('span', { class: `gm-result ${ck.now === 'on' ? 'ok' : ''}` }, icon(ck.now === 'on' ? 'check' : 'info', 14),
          ck.now === 'on' ? (ck.before === 'on' ? `Still on (checked ${ck.at})` : `Confirmed: it is on now (checked ${ck.at})`)
            : `Still ${WORD[ck.now].toLowerCase()} (checked ${ck.at})`) : null));
    } else {
      body.push(h('div', { class: 'setup-note' }, 'The controller does not report this, so Check again cannot confirm it.'));
    }
    body.push(h('details', { class: 'setup-more' }, h('summary', {}, `Where these steps come from (${c.sources.length})`), sourceList(c.sources)));
    return [c.title, null, body];
  }
  function summaryPage() {
    const s = g.summary;
    const list = (items, ok) => h('ul', { class: `gm-sum ${ok ? 'ok' : ''}` }, items.map(x => h('li', {}, icon(ok ? 'check' : 'close', 14), h('span', {}, x))));
    return ['What OtterCNC can do on this machine', `From the read at ${new Date().toLocaleTimeString()}. Change something at the machine, then come back and check again.`, [
      s.can.length ? h('div', {}, h('div', { class: 'setup-sub' }, 'Now'), list(s.can, true)) : h('div', { class: 'setup-note' }, 'Nothing yet: the machine did not answer.'),
      s.cannot.length ? h('div', {}, h('div', { class: 'setup-sub' }, 'Still unavailable'), list(s.cannot, false)) : null,
      h('div', {}, ...s.always.map(x => h('div', { class: 'setup-note' }, x))),
      h('div', { class: 'setup-row' }, button(busy ? 'Reading…' : 'Check everything again', { icon: 'loop', disabled: busy ? 'Reading' : '', onClick: load }))]];
  }

  function go(k) { cur = Math.max(0, Math.min(k, pages().length - 1)); paint(); }
  function paint() {
    let title, lead, body;
    if (!g) {
      title = err ? 'OtterCNC could not read this machine' : 'Reading the machine…';
      lead = err || 'OtterCNC is asking the controller what it offers. It only reads.';
      body = err ? [h('div', { class: 'setup-row' }, button('Try again', { icon: 'loop', kind: 'primary', onClick: load }))] : null;
    } else {
      const k = pages()[cur];
      [title, lead, body] = k === 'intro' ? intro() : k === 'summary' ? summaryPage() : itemPage(checks().find(c => c.id === k));
    }
    const n = g ? pages().length : 1;
    const last = g && cur === n - 1;
    const actions = h('div', { class: 'setup-actions' },
      g && cur > 0 ? button('Back', { onClick: () => go(cur - 1) }) : h('span'),
      h('span', { class: 'grow' }),
      g ? button(cur === 0 ? 'Start' : last ? 'Done' : 'Continue', { kind: 'primary', onClick: () => (last ? close() : go(cur + 1)) }) : button('Close', { onClick: close }));
    root.replaceChildren(
      h('header', { class: 'setup-top' }, h('img', { src: 'img/ottercnc.png', alt: '', width: '28', height: '28' }), h('b', {}, 'Get more from this machine'),
        h('span', { class: 'grow' }),
        g && cur > 0 && cur < n - 1 ? h('span', { class: 'setup-count' }, `Step ${cur} of ${n - 2}`) : h('span'),
        h('button', { class: 'setup-x', type: 'button', 'aria-label': 'Close', 'data-tip': 'Close (the machine page opens it again)', onclick: close }, icon('close', 16))),
      h('div', { class: 'setup-bar' }, h('i', { style: { width: `${g ? Math.round(100 * cur / (n - 1)) : 0}%` } })),
      h('main', { class: 'setup-main' }, h('div', { class: 'setup-col' },
        h('h1', {}, title), lead ? h('p', { class: 'setup-lead' }, lead) : h('span'),
        body ? h('div', { class: 'setup-body' }, body) : h('span'),
        actions)));
  }
  load();
}
