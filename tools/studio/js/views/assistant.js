// Help > AI assistant: connect the user's own Claude over MCP (OtterCNC runs no model and holds no
// API key). The access switch is at the top for every client. One click adds OtterCNC to Claude
// Desktop (/api/assistant/install, which also turns access on); other clients get a copy-paste
// setup that already carries the pairing token. Off: the server refuses every agent request and
// the job panel shows a Connect card.
import { h, icon } from '../core/dom.js';
import { button, checkbox } from '../ui/components.js';
import { toast } from '../ui/overlay.js';
import { snippets } from './flow_logic.js';

export function openAssistant(app) {
  let info = null, tab = 0, busy = false, added = null, moreOpen = false;
  const box = h('div', { class: 'modal wide assistant', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'AI assistant' });
  const scrim = h('div', { class: 'scrim' }, box);
  const close = () => { scrim.remove(); document.removeEventListener('keydown', onKey, true); clearInterval(t); app.refreshAll(); };
  function onKey(e) { if (e.key === 'Escape' && !app.motionPossible()) { e.preventDefault(); e.stopPropagation(); close(); } }
  document.addEventListener('keydown', onKey, true);
  document.getElementById('layer').append(scrim);

  async function load() { const r = await app.get('/api/assistant'); info = r.ok ? r.data : { error: r.error }; paint(); }
  async function setOn(v) { await app.saveSettings({ assistant: { enabled: v } }); load(); }
  const t = setInterval(load, 4000);

  async function addClaude() {
    busy = true; paint();
    const r = await app.post('/api/assistant/install', {});
    busy = false;
    if (!r.ok) { toast(r.error, 'bad', { title: 'Add to Claude Desktop' }); paint(); return; }
    added = r.data.path;
    load();
  }

  function paint() {
    if (!info) { box.replaceChildren(h('div', { class: 'mb' }, 'Loading…')); return; }
    if (info.error) { box.replaceChildren(h('div', { class: 'mb' }, `This server has no assistant settings: ${info.error}`), h('div', { class: 'mf' }, button('Close', { onClick: close }))); return; }
    const on = info.enabled;
    const plat = document.documentElement.dataset.platform === 'mac' ? 'mac' : /Win/.test(navigator.platform) ? 'win' : 'linux';
    const sn = snippets({ launch: info.mcp_launch, platform: plat });
    const [name, where, text] = sn[tab];
    const connected = info.agents.length ? h('div', { class: 'row' }, h('span', { class: 'dot ok' }), h('b', {}, `${info.agents.map(a => a.name).join(', ')} connected`)) : null;
    const copy = (label, txt) => button(label, { icon: 'nc', onClick: () => navigator.clipboard.writeText(txt).then(() => toast('Copied', 'ok'), () => toast('Copy failed: select the text and copy it', 'warn')) });
    const other = h('details', { class: 'asst-more' }, h('summary', {}, 'Claude Code, Cursor, VS Code and others'),
      h('div', { class: 'seg' }, sn.map(([n], i) => { const b = h('button', { type: 'button', 'aria-pressed': String(i === tab) }, n); b.addEventListener('click', () => { tab = i; moreOpen = true; paint(); }); return b; })),
      h('div', { class: 'note' }, where), h('pre', { class: 'snippet mono' }, text), h('div', { class: 'row' }, copy(`Copy for ${name}`, text)),
      h('h3', { class: 'subh' }, 'Pairing'),
      checkbox('Require the pairing token (recommended)', info.require_token, v => app.saveSettings({ assistant: { require_token: v } }).then(load), { tip: 'Without it, any program on this computer that knows the address can act as an assistant' }),
      info.require_token ? h('div', { class: 'row' }, h('code', { class: 'mono token' }, info.token), button('New token', { icon: 'redo', onClick: async () => { await app.post('/api/assistant/token', {}); added = null; load(); toast('New token. Copy the setup into your assistant again: the old token no longer works.', 'warn'); } })) : null);
    if (moreOpen) other.open = true;
    other.addEventListener('toggle', () => { moreOpen = other.open; });
    box.replaceChildren(
      h('div', { class: 'mh2' }, icon('agent', 18), 'AI assistant'),
      h('div', { class: 'mb' },
        h('p', { class: 'lead' }, 'Use your own Claude to plan jobs and draft parts with you. It runs on your Claude account; OtterCNC never sees a key, and anything that would move the machine waits for you.'),
        h('div', { class: 'row between switchrow' },
          h('div', { class: 'note' }, on ? 'Assistant access is on.' : 'Assistant access is off: OtterCNC refuses every assistant. Other programs on this computer can still read machine status, jobs and the camera.'),
          button(on ? 'Turn off' : 'Turn on', { kind: on ? '' : 'primary', onClick: () => setOn(!on) })),
        connected,
        h('div', { class: 'asst-main' },
          h('div', { class: 'grow' }, h('b', {}, 'Claude Desktop'), h('div', { class: 'note' }, added ? 'Added. Quit and reopen Claude Desktop, then ask it about your OtterCNC job.' : 'Adds OtterCNC to Claude Desktop in one step.')),
          button(busy ? 'Adding…' : added ? 'Add again' : 'Add to Claude Desktop', { kind: added ? '' : 'primary', disabled: busy ? 'Adding' : '', onClick: addClaude })),
        other,
        h('p', { class: 'note' }, 'ChatGPT only connects to servers on the internet, not to an app on your computer, so it cannot connect to OtterCNC yet.')),
      h('div', { class: 'mf' }, button('Close', { kind: 'primary', onClick: close })));
  }
  paint();
  load();
}
