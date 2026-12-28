// Claude, in the right column: a real shell on the server's PTY (studioapi/terminal.py), drawn by
// xterm.js (vendored in studio/vendor). One for the whole app, so switching tabs (or following the
// assistant) never ends what runs in it. Install Claude Code runs Anthropic's installer, Run Claude
// Code runs `cd <folder> && claude`, each first thing in a new shell; signing in happens in Claude
// Code's own flow. OtterCNC never types anything else.
import { Terminal } from '../../vendor/xterm.mjs';
import { FitAddon } from '../../vendor/addon-fit.mjs';
import { h, icon } from '../core/dom.js';
import { button, iconButton } from '../ui/components.js';
import { toast } from '../ui/overlay.js';

const css = v => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
const isMac = () => document.documentElement.dataset.platform === 'mac';

function theme() {
  return { background: css('--bg-2'), foreground: css('--text'), cursor: css('--accent'), cursorAccent: css('--bg-2'),
    selectionBackground: css('--accent-bg'), selectionForeground: css('--text') };
}

export function createTerminal(app) {
  let term = null, fit = null, ws = null, state = 'idle', info = null, infoT = 0, wantOpen = false, lastSize = '';
  const screen = h('div', { class: 'termscreen', 'aria-label': 'Terminal' });
  const bar = h('div', { class: 'panebar termbar' });
  const el = h('div', { class: 'termpane' }, bar, screen);
  const listeners = new Set();
  const emit = () => listeners.forEach(f => f());

  function build() {
    if (term) return;
    term = new Terminal({ fontFamily: css('--mono'), fontSize: parseInt(css('--fs-body'), 10) || 13, lineHeight: 1.2,
      cursorBlink: true, scrollback: 5000, allowProposedApi: false, macOptionIsMeta: true, theme: theme() });
    fit = new FitAddon();
    term.loadAddon(fit);
    term.open(screen);
    // copy and paste: Cmd+C / Cmd+V on a Mac (the browser's own), Ctrl+Shift+C / V elsewhere
    term.attachCustomKeyEventHandler(e => {
      if (e.type !== 'keydown') return true;
      const k = e.key.toLowerCase();
      if (!isMac() && e.ctrlKey && e.shiftKey && k === 'c') { copy(); return false; }
      if (!isMac() && e.ctrlKey && e.shiftKey && k === 'v') { paste(); return false; }
      if (isMac() && e.metaKey && k === 'c' && term.hasSelection()) { copy(); return false; }
      return true;
    });
    term.onData(d => send(new TextEncoder().encode(d)));
    term.onBinary(d => send(Uint8Array.from(d, c => c.charCodeAt(0) & 0xff)));
    term.onResize(({ cols, rows }) => sendSize(cols, rows));
    new ResizeObserver(() => refit()).observe(screen);
    // the theme follows Settings > Theme
    new MutationObserver(() => { if (term) term.options.theme = theme(); }).observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
  }
  function refit() {
    if (!term || !screen.isConnected || !screen.clientWidth || !screen.clientHeight) return;
    try { fit.fit(); } catch { /* not laid out yet */ }
  }
  function sendSize(cols, rows) {
    const k = `${cols}x${rows}`;
    if (!ws || ws.readyState !== 1 || k === lastSize) return;
    lastSize = k;
    ws.send(JSON.stringify({ t: 'resize', cols, rows }));
  }
  function send(bytes) { if (ws && ws.readyState === 1) ws.send(bytes); }
  async function copy() {
    const t = term && term.getSelection();
    if (!t) return;
    try { await navigator.clipboard.writeText(t); toast('Copied', 'ok'); } catch { toast('Copy refused by the browser: select and use Edit > Copy', 'warn'); }
  }
  async function paste() {
    try { const t = await navigator.clipboard.readText(); if (t) term.paste(t); } catch { toast('Paste refused by the browser: use Edit > Paste', 'warn'); }
  }

  function connect() {
    if (app.mock) { state = 'closed'; paintBar(); return; }
    if (ws && ws.readyState <= 1) return;
    build();
    state = 'connecting';
    paintBar();
    const sock = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/api/terminal/ws`);
    sock.binaryType = 'arraybuffer';
    ws = sock;
    lastSize = '';
    sock.onopen = () => { state = 'open'; term.reset(); refit(); sendSize(term.cols, term.rows); paintBar(); loadInfo(); emit(); };
    sock.onmessage = ev => {
      if (typeof ev.data === 'string') {
        let m = null;
        try { m = JSON.parse(ev.data); } catch { return; }
        if (m.t === 'new') { term.reset(); lastSize = ''; sendSize(term.cols, term.rows); state = 'open'; paintBar(); }   // a button or Restart began a new shell
        if (m.t === 'exit') { state = 'ended'; paintBar(); }
        if (m.t === 'error') { state = 'error'; info = { ...(info || {}), why: m.error }; paintBar(); }
        return;
      }
      term.write(new Uint8Array(ev.data));
    };
    sock.onclose = () => { if (ws !== sock) return; if (state !== 'ended' && state !== 'error') state = 'closed'; ws = null; paintBar(); emit(); };
  }
  function reconnect() { if (ws) { const w = ws; ws = null; w.close(); } connect(); }

  async function loadInfo() {
    if (app.mock) return;
    const r = await app.get('/api/terminal');
    if (r.ok) { info = r.data; paintBar(); emit(); }
  }
  async function act(path, body, what) {
    const r = await app.post(path, body);
    if (!r.ok) { toast(r.error, 'bad', { title: what }); return r; }
    info = r.data;
    if (!ws || ws.readyState > 1) connect();   // the last shell had ended; a live page follows to the new one by itself
    paintBar();
    term && term.focus();
    return r;
  }
  const install = () => act('/api/terminal/run', { what: 'install' }, 'Install Claude Code');
  const run = () => act('/api/terminal/run', { what: 'claude' }, 'Run Claude Code');
  const restart = () => act('/api/terminal/restart', {}, 'Restart the terminal');

  function paintBar() {
    const i = info || {};
    const installed = !!(i.claude && i.claude.installed);
    const live = state === 'open';
    const word = { idle: 'Not started', connecting: 'Connecting…', open: i.busy ? 'Running' : 'Ready', closed: 'Disconnected', ended: 'The shell ended', error: i.why || 'Not available' }[state];
    const dot = live ? 'ok' : state === 'connecting' ? 'warn' : 'bad';
    const main = !live ? null : installed
      ? button('Run Claude Code', { icon: 'agent', kind: 'primary', disabled: i.busy ? 'Something is running in the terminal: quit it first (type /exit, or press Ctrl+C)' : '', tip: `Starts Claude Code in ${i.folder || 'the OtterCNC folder'}, connected to OtterCNC. You sign in with your own Claude account there.`, onClick: run })
      : button('Install Claude Code', { icon: 'import', kind: 'primary', disabled: i.busy ? 'Something is running in the terminal' : '', tip: `Runs Anthropic's installer here: ${(i.install || {}).command || ''}`, onClick: install });
    bar.replaceChildren(...[
      h('span', { class: `dot ${dot}` }), h('span', { class: 'termstate' }, word),
      installed && live ? h('span', { class: 'note' }, 'Claude Code installed') : null,
      h('span', { class: 'grow' }),
      main,
      live ? null : button('Reconnect', { icon: 'rearm', onClick: reconnect, tip: 'Connect to the terminal again (what ran in it keeps running)' }),
      iconButton({ icon: 'redo', label: 'Restart the terminal', tip: 'Restart: ends the shell and whatever runs in it, then starts a new one', onClick: restart, size: 'sm' }),
      iconButton({ icon: 'nc', label: 'Copy the selection', tip: isMac() ? 'Copy the selection (Cmd+C)' : 'Copy the selection (Ctrl+Shift+C)', onClick: copy, size: 'sm' })].filter(Boolean));
  }

  /** put the terminal in the right column (ui/side.js), once: hiding the column never moves it */
  function mount(host) {
    host.append(el);
    wantOpen = true;
    paintBar();
    connect();
    clearInterval(infoT);
    infoT = setInterval(() => { if (visible()) loadInfo(); }, 3000);   // Install finishing turns into Run
    requestAnimationFrame(() => { refit(); });
  }
  const visible = () => el.isConnected && el.offsetParent !== null;

  return {
    mount,
    focus: () => { if (term) term.focus(); },
    focused: () => !!(term && el.contains(document.activeElement)),
    shown: visible,
    info: () => info, state: () => state, loadInfo, install, run, restart, reconnect,
    onChange: f => { listeners.add(f); return () => listeners.delete(f); },
    get wanted() { return wantOpen; },
  };
}
