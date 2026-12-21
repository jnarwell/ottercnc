// Help > AI assistant: the single Off / On switch, the pairing token, who is connected, and
// copy-paste setup for the user's own assistant over MCP (Studio runs no model and holds no API
// key). Off: the guide pane is hidden and the server refuses every agent request.
import { h, icon } from '../core/dom.js';
import { button, checkbox } from '../ui/components.js';
import { toast } from '../ui/overlay.js';
import { snippets } from './flow_logic.js';

export function openAssistant(app) {
  let info = null, tab = 0;
  const box = h('div', { class: 'modal wide assistant', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'AI assistant' });
  const scrim = h('div', { class: 'scrim' }, box);
  const close = () => { scrim.remove(); document.removeEventListener('keydown', onKey, true); clearInterval(t); app.refreshAll(); };
  function onKey(e) { if (e.key === 'Escape' && !app.motionPossible()) { e.preventDefault(); e.stopPropagation(); close(); } }
  document.addEventListener('keydown', onKey, true);
  document.getElementById('layer').append(scrim);

  async function load() { const r = await app.get('/api/assistant'); info = r.ok ? r.data : { error: r.error }; paint(); }
  async function setOn(v) { await app.saveSettings({ assistant: { enabled: v } }); load(); }
  const t = setInterval(load, 4000);

  function paint() {
    if (!info) { box.replaceChildren(h('div', { class: 'mb' }, 'Loading…')); return; }
    if (info.error) { box.replaceChildren(h('div', { class: 'mb' }, `This server has no assistant settings: ${info.error}`), h('div', { class: 'mf' }, button('Close', { onClick: close }))); return; }
    const on = info.enabled;
    const plat = document.documentElement.dataset.platform === 'mac' ? 'mac' : /Win/.test(navigator.platform) ? 'win' : 'linux';
    const sn = snippets({ toolsDir: info.tools_dir, url: info.url || location.origin, token: info.require_token ? info.token : null, platform: plat });
    const [name, where, text] = sn[tab];
    const pre = h('pre', { class: 'snippet mono' }, text);
    box.replaceChildren(
      h('div', { class: 'mh2' }, icon('agent', 18), 'AI assistant'),
      h('div', { class: 'mb' },
        h('div', { class: 'row between switchrow' }, h('div', {}, h('b', {}, on ? 'On' : 'Off'), h('div', { class: 'note' }, on ? 'Assistants you connect can read Studio, plan, draft parts and talk to you in each job\'s side panel. Machine motion always waits for your approval.' : 'Studio refuses every assistant request and hides the assistant panel. Everything else works the same.')),
          button(on ? 'Turn off' : 'Turn on', { kind: on ? '' : 'primary', onClick: () => setOn(!on) })),
        on ? h('div', {},
          h('h3', { class: 'subh' }, 'Connected'),
          info.agents.length ? h('div', {}, info.agents.map(a => h('div', { class: 'row' }, h('span', { class: 'dot ok' }), h('b', {}, a.name), h('span', { class: 'note' }, a.job ? `working on ${a.job}` : '')))) : h('div', { class: 'note' }, 'Nothing connected in the last two minutes.'),
          h('h3', { class: 'subh' }, 'Connect your assistant'),
          h('p', { class: 'note' }, 'Studio speaks MCP, which Claude, Cursor, VS Code and other assistants use. Pick yours and paste this once. Your assistant runs on your own account; Studio never sees a key.'),
          h('div', { class: 'seg' }, sn.map(([n], i) => { const b = h('button', { type: 'button', 'aria-pressed': String(i === tab) }, n); b.addEventListener('click', () => { tab = i; paint(); }); return b; })),
          h('div', { class: 'note' }, where), pre,
          h('div', { class: 'row' }, button('Copy', { icon: 'nc', onClick: () => navigator.clipboard.writeText(text).then(() => toast(`Copied the ${name} setup`, 'ok'), () => toast('Copy failed: select the text and copy it', 'warn')) })),
          h('h3', { class: 'subh' }, 'Pairing'),
          checkbox('Require the pairing token (recommended)', info.require_token, v => app.saveSettings({ assistant: { require_token: v } }).then(load), { tip: 'Without it, any program on this computer that knows the address can act as an assistant' }),
          info.require_token ? h('div', { class: 'row' }, h('code', { class: 'mono token' }, info.token || '-'), button('New token', { icon: 'redo', onClick: async () => { await app.post('/api/assistant/token', {}); load(); toast('New token: update your assistant\'s setup (the old one stops working now)', 'warn'); } })) : null,
          h('p', { class: 'note' }, `Studio answers at ${info.url || location.origin}, on this computer only (127.0.0.1).`)) : null),
      h('div', { class: 'mf' }, button('Close', { kind: 'primary', onClick: close })));
  }
  paint();
  load();
}
