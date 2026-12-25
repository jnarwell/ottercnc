// Control dock panes: Preview (the player), Console (server log and the MDI line), Camera (the
// server's annotated frame, with Reconnect), Terminal (ws/terminal.js: the person's own Claude Code). Nothing here touches a device: the server owns it.
import { h, icon } from '../core/dom.js';
import { playerView } from '../ui/player.js';
import { segmented } from '../ui/components.js';
import { toast } from '../ui/overlay.js';

/** resolves once `el` is in the document (the views are built before they are attached: a loop
 *  that checked isConnected on its first tick exited at once, B10); false if it never is */
async function attached(el, ms = 5000) {
  const end = Date.now() + ms;
  while (!el.isConnected) { if (Date.now() > end) return false; await new Promise(res => requestAnimationFrame(res)); }
  return true;
}

export function createPanes(app, tools = null) {
  // ---------------------------------------------------------------- console
  function consolePane(host) {
    const filter = segmented([{ value: 'all', label: 'All' }, { value: 'warn', label: 'Warnings' }, { value: 'agent', label: 'Agent' }], 'all', () => paint(), { label: 'Log filter' });
    const body = h('div', { class: 'logtxt mono scroll' });
    const mdi = tools ? tools.mdiView() : h('input', { class: 'mdi', type: 'text', placeholder: 'MDI: not available here', disabled: true, 'aria-label': 'MDI line' });
    host.append(h('div', { class: 'panebar' }, filter, h('span', { class: 'grow' }),
      h('button', { class: 'ib sm', type: 'button', 'aria-label': 'Copy log', 'data-tip': 'Copy the log', onclick: () => navigator.clipboard.writeText(lines().join('\n')).then(() => toast('Log copied', 'ok'), () => toast('Copy refused by the browser', 'bad')) }, icon('save', 14))),
    body, mdi);
    const lines = () => ((app.getState().bench || {}).log || []);
    let last = '';
    function paint() {
      const ls = lines();
      const f = filter.get();
      const key = `${f}|${ls.join('\n')}`;
      if (key === last) return;
      last = key;
      const stick = body.scrollTop + body.clientHeight >= body.scrollHeight - 8;
      body.replaceChildren(...ls.filter(l => f === 'all' || (f === 'warn' ? /STOP|FAIL|error|refus|trip|warn|alarm/i.test(l) : /agent|approv/i.test(l))).map(l => {
        const m = /^(\d\d:\d\d:\d\d)\s(.*)$/.exec(l);
        const cls = /STOP|FAIL|error|refus|trip/i.test(l) ? 'bad' : /warn|not homed|alarm/i.test(l) ? 'warn' : /agent|approv/i.test(l) ? 'agent' : '';
        return h('div', { class: `ll ${cls}` }, m ? h('span', { class: 'lt' }, m[1]) : null, m ? m[2] : l);
      }));
      if (!body.childElementCount) body.append(h('div', { class: 'empty' }, 'No log lines yet.'));
      if (stick) body.scrollTop = body.scrollHeight;
    }
    paint();
    host.update = paint;
  }

  // ---------------------------------------------------------------- camera
  function cameraView() {
    const img = h('img', { alt: 'Camera' });
    const na = h('div', { class: 'na', hidden: true });
    const el = h('div', { class: 'camview' }, img, na);
    let alive = true, url = null;
    async function loop() {
      if (!(await attached(el))) return;
      while (alive && el.isConnected) {
        try {
          const r = await fetch(`/api/live.jpg?t=${Date.now()}`, { cache: 'no-store' });
          if (r.ok) {
            const b = await r.blob();
            if (url) URL.revokeObjectURL(url);
            url = URL.createObjectURL(b);
            img.src = url;
            na.hidden = true;
          } else { na.hidden = false; na.textContent = r.status === 503 ? 'No camera frame yet' : `Camera not available (${r.status})`; }
        } catch { na.hidden = false; na.textContent = 'OtterCNC is not answering'; }
        await new Promise(res => setTimeout(res, 300));
      }
    }
    loop();
    el.dispose = () => { alive = false; };
    return el;
  }

  function cameraPane(host) {
    const v = cameraView();
    const cam = (app.getState().bench || {}).camera || {};
    host.append(h('div', { class: 'panebar' }, h('span', { class: 'note' }, `Camera ${cam.running ? `running · ${cam.fps ?? '?'} fps` : cam.error ? `error: ${cam.error}` : 'not running'}`), h('span', { class: 'grow' }),
      h('button', { class: 'btn', type: 'button', onclick: () => app.act('/api/camera/restart', {}, { what: 'camera restart', okMsg: 'Camera restarted' }), 'data-tip': 'Restart the camera feed' }, icon('rearm', 14), 'Reconnect')), v);
    host.leaveFn = () => v.dispose();
  }

  return {
    dockTabs: () => [
      { id: 'preview', label: 'Preview', icon: 'simulate', render: host => host.append(playerView(app.player, { empty: 'Nothing to preview' })) },
      { id: 'console', label: 'Console', icon: 'history', render: consolePane },
      { id: 'camera', label: 'Camera', icon: 'camera', render: cameraPane },
      ...(app.terminal ? [app.terminal.tab()] : []),
    ],
    update() {
      const pane = document.querySelector('#dockBody .dockpane');
      if (pane && pane.update) pane.update();
    },
  };
}
