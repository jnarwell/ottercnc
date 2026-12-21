// Control dock panes and PiPs: Preview (the player), Console (server log; MDI is not on this
// server), Sound (level, spindle / tooth / chatter, spectrogram with those lines), Camera (the
// server's annotated frame), Recording (what is being kept). Camera and sound also float as
// draggable PiPs over the viewport. Nothing here touches a device: the server owns them.
import { h, icon, $, fmt } from '../core/dom.js';
import { playerView } from '../ui/player.js';
import { segmented, chips } from '../ui/components.js';
import { toast } from '../ui/overlay.js';

const DB_FLOOR = -110, DB_SPAN = 90;
/** resolves once `el` is in the document (the views are built before they are attached: a loop
 *  that checked isConnected on its first tick exited at once, B10); false if it never is */
async function attached(el, ms = 5000) {
  const end = Date.now() + ms;
  while (!el.isConnected) { if (Date.now() > end) return false; await new Promise(res => requestAnimationFrame(res)); }
  return true;
}
const heat = v => { v = Math.max(0, Math.min(1, v)); return `hsl(${Math.round(260 + 150 * v) % 360},${Math.round(60 + 40 * v)}%,${Math.round(3 + 62 * v * v)}%)`; };

export function createPanes(app, tools = null, tests = null) {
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

  // ---------------------------------------------------------------- sound
  function soundView({ compact = false } = {}) {
    const gram = h('canvas', { class: 'gram', width: 600, height: 128 });
    const reads = h('div', { class: 'reads' });
    const level = h('div', { class: 'meter big' }, h('i'));
    const note = h('div', { class: 'note' });
    const flutes = chips([1, 2, 3, 4].map(n => ({ value: n, label: `${n} FL`, tip: `${n}-flute tool: tooth pass = ${n} × spindle` })), null,
      v => app.act('/api/audio/config', { flutes: v }, { what: 'flutes' }), { label: 'Flutes' });
    const el = h('div', { class: `sound${compact ? ' compact' : ''}` },
      h('div', { class: 'row' }, h('span', { class: 'lab' }, 'Level'), level, note), reads, h('div', { class: 'stage' }, gram, h('div', { class: 'axis mono' }, h('span', {}, '50 Hz'), h('span', {}, '1 kHz'), h('span', {}, '20 kHz'))),
      compact ? null : h('div', { class: 'row' }, h('span', { class: 'lab' }, 'Tool'), flutes));
    let lastT = null, alive = true;
    const fy = (f, H) => H - (Math.log(f / 50) / Math.log(20000 / 50)) * H;
    async function poll() {
      if (!(await attached(el))) return;
      while (alive && el.isConnected) {
        const a = (app.getState().bench || {}).audio || {};
        if (a.available) {
          const r = await app.get('/api/audio/spectrum');
          if (r.ok && r.data && Array.isArray(r.data.db) && r.data.t !== lastT) { lastT = r.data.t; column(r.data); }
        }
        await new Promise(res => setTimeout(res, 90));
      }
    }
    function column(sp) {
      const g = gram.getContext('2d'), W = gram.width, H = gram.height, n = sp.db.length;
      g.drawImage(gram, -2, 0);
      const f = sp.f || [];
      for (let i = 0; i < n; i++) {
        const y0 = f.length ? fy(Math.max(50, f[i]), H) : H - (i / n) * H;
        const y1 = f.length && f[i + 1] ? fy(Math.max(50, f[i + 1]), H) : y0 - H / n;
        g.fillStyle = heat((sp.db[i] - DB_FLOOR) / DB_SPAN);
        g.fillRect(W - 2, Math.min(y0, y1), 2, Math.max(1, Math.abs(y0 - y1)));
      }
      const fe = ((app.getState().bench || {}).audio || {}).features || {};
      for (const [hz, c] of [[fe.spindle_hz, '#7ee0a6'], [fe.tooth_hz, '#b9a8ff'], [fe.chatter_hz, '#ff9a6b']]) {
        if (!hz) continue;
        g.fillStyle = c;
        g.fillRect(W - 2, fy(hz, H) - 1, 2, 2);
      }
    }
    function paint() {
      const a = (app.getState().bench || {}).audio || {};
      if (!a.available) { note.textContent = a.error || 'No audio in this app'; reads.replaceChildren(); return; }
      const lv = a.level_db;
      level.firstChild.style.width = `${lv == null ? 0 : Math.max(0, Math.min(100, (lv + 80) * 1.25))}%`;
      level.firstChild.style.background = a.clipping ? 'var(--err)' : 'var(--ok)';
      note.textContent = `${lv == null ? '—' : `${lv.toFixed(1)} dBFS`}${a.clipping ? ' · CLIPPING' : ''} · ${a.device || 'mic'}${a.recording ? ' · recording' : ''}`;
      const f = a.features || {};
      const cell = (k, v, s, c) => h('div', { class: 'read' }, h('small', {}, k), h('b', { style: c ? { color: c } : null }, v), h('small', { class: 'mono' }, s));
      reads.replaceChildren(
        cell('Spindle', f.rpm == null ? 'not heard' : `${Math.round(f.rpm).toLocaleString('en-US')} rpm`, f.spindle_hz ? `${fmt(f.spindle_hz, 1)} Hz` : 'searching', '#2f9e50'),
        cell('Tooth pass', f.tooth_hz == null ? '—' : `${fmt(f.tooth_hz, 1)} Hz`, `${a.flutes || '?'} flutes`, '#7b61d6'),
        cell('Chatter', f.chatter_db == null ? '—' : `${fmt(f.chatter_db, 1)} dB`, f.chatter_hz ? `@ ${Math.round(f.chatter_hz)} Hz` : '', '#d1453b'),
        cell('Governor', a.governor && a.governor.active ? 'ON' : 'off', (a.governor && a.governor.why) || ''));
      flutes.set(a.flutes || null);
    }
    paint();
    poll();
    el.update = paint;
    el.dispose = () => { alive = false; };
    return el;
  }

  // ---------------------------------------------------------------- camera
  function cameraView() {
    const img = h('img', { alt: 'Camera (server frame)' });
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
        } catch { na.hidden = false; na.textContent = 'Server unreachable'; }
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
      h('button', { class: 'btn', type: 'button', onclick: () => app.act('/api/camera/restart', {}, { what: 'camera restart', okMsg: 'Camera restarted' }), 'data-tip': 'Restart the server\'s camera feed' }, icon('rearm', 14), 'Reconnect')), v);
    host.leaveFn = () => v.dispose();
  }

  // ---------------------------------------------------------------- recording
  function recordingPane(host) {
    function paint() {
      const b = app.getState().bench || {};
      const cam = b.camera || {}, rec = cam.rec || {}, au = b.audio || {};
      host.replaceChildren(h('div', { class: 'pg recgrid' },
        h('div', { class: 'l' }, 'Camera'), h('div', { class: 'v' }, cam.recording ? h('span', {}, h('span', { class: 'badge bad' }, 'REC'), ` ${cam.recording}`) : h('span', { class: 'muted' }, 'not recording (server started with recording off)')),
        h('div', { class: 'l' }, 'Frames'), h('div', { class: 'v mono' }, `${rec.written ?? 0} written · ${rec.dropped ?? 0} dropped · ${rec.idle_skipped ?? 0} idle-skipped`),
        h('div', { class: 'l' }, 'Sound'), h('div', { class: 'v' }, au.recording ? h('span', {}, h('span', { class: 'badge bad' }, 'REC'), ` ${au.recording}`) : h('span', { class: 'muted' }, au.available ? 'not recording' : 'no audio')),
        h('div', { class: 'l' }, 'Segments'), h('div', { class: 'v mono' }, `${au.segments ?? 0} · ${au.dropped_blocks ?? 0} dropped blocks${au.disk_paused ? ' · DISK PAUSED' : ''}`)));
    }
    paint();
    host.update = paint;
  }

  // ---------------------------------------------------------------- PiPs
  const pips = { camera: null, sound: null };
  function togglePip(kind, on) {
    const want = on ?? !pips[kind];
    if (!want) { if (pips[kind]) { pips[kind].body.dispose(); pips[kind].el.remove(); pips[kind] = null; } localStorage.setItem(`studio.pip.${kind}`, '0'); return; }
    if (pips[kind]) return;
    const body = kind === 'camera' ? cameraView() : soundView({ compact: true });
    const head = h('div', { class: 'ph' }, icon(kind === 'camera' ? 'camera' : 'mic', 14), kind === 'camera' ? 'Camera' : 'Sound', h('span', { class: 'grow' }),
      h('button', { class: 'ib sm', type: 'button', 'aria-label': `Open ${kind} in the dock`, 'data-tip': 'Dock it', onclick: () => { togglePip(kind, false); app.layout.showTab(kind); } }, icon('layers', 12)),
      h('button', { class: 'ib sm', type: 'button', 'aria-label': `Close ${kind}`, onclick: () => togglePip(kind, false) }, icon('close', 12)));
    const el = h('div', { class: 'pip', 'data-pip': kind }, head, h('div', { class: 'pb' }, body));
    $('pips').append(el);
    draggable(el, head);
    pips[kind] = { el, body };
    localStorage.setItem(`studio.pip.${kind}`, '1');
  }
  function draggable(el, handle) {
    handle.addEventListener('pointerdown', e => {
      if (e.target.closest('button')) return;
      const r = el.getBoundingClientRect();
      const dx = e.clientX - r.left, dy = e.clientY - r.top;
      el.classList.add('floating');
      el.style.left = `${r.left}px`; el.style.top = `${r.top}px`;
      handle.setPointerCapture(e.pointerId);
      const move = ev => { el.style.left = `${ev.clientX - dx}px`; el.style.top = `${ev.clientY - dy}px`; };
      const up = () => { handle.removeEventListener('pointermove', move); handle.removeEventListener('pointerup', up); };
      handle.addEventListener('pointermove', move);
      handle.addEventListener('pointerup', up);
    });
  }

  return {
    dockTabs: () => [
      { id: 'preview', label: 'Preview', icon: 'simulate', render: host => host.append(playerView(app.player, { empty: 'Nothing to preview' })) },
      { id: 'console', label: 'Console', icon: 'terminal', render: consolePane },
      ...(tests ? [{ id: 'tests', label: 'Tests', icon: 'measure', render: host => tests.pane(host) }] : []),
      ...(tools ? [{ id: 'sequence', label: 'Sequence', icon: 'layers', render: host => { host.classList.add('seqpane'); tools.seqPane(host); } }] : []),
      { id: 'sound', label: 'Sound', icon: 'mic', render: host => host.append(soundView()) },
      { id: 'camera', label: 'Camera', icon: 'camera', render: cameraPane },
      { id: 'recording', label: 'Recording', icon: 'rec', render: recordingPane },
    ],
    togglePip,
    pipOpen: k => !!pips[k],
    update() {
      const pane = document.querySelector('#dockBody .dockpane');
      if (pane && pane.update) pane.update();
      const sv = pane && pane.querySelector('.sound');
      if (sv && sv.update) sv.update();
      if (pips.sound) pips.sound.body.update();
    },
    restorePips() { for (const k of ['camera', 'sound']) if (localStorage.getItem(`studio.pip.${k}`) === '1') togglePip(k, true); },
    closePips() { for (const k of ['camera', 'sound']) if (pips[k]) { pips[k].body.dispose(); pips[k].el.remove(); pips[k] = null; } },
  };
}
