// The Test tab: the suites (setup chips X+ / X- / Y- ..., cards with what each needs, Run /
// Stop, live progress, operator prompts) and the results (live dial/gauge chart, per-test
// headlines and plots) from the previous twin's panes; plus the reference's reversal preview,
// simulated with the measured lost motion of the chosen axis. The live camera (click to lock
// the dial or gauge, Reconnect camera) opens beside the model on this tab.
import { h } from './dom.js';
import { svgIcon } from './ui.js';
import { testsPane } from './pane_tests.js';
import { resultsPane } from './pane_results.js';
import { reversalTrack, drawDial, drawTrace } from './reversal.js';

export function createTestTab(ctx, host, paneHost) {
  const testsEl = paneHost.make('tests', 'Tests');
  const revBody = h('div', { class: 'section' });
  const revEl = h('section', { class: 'pane-sec' },
    h('div', { class: 'pane-head' }, h('h3', {}, 'Reversal preview'), h('span', { class: 'pane-sub' }, 'simulated · never moves the machine')), revBody);
  const resultsEl = paneHost.make('results', 'Results');
  host.append(testsEl, revEl, resultsEl);
  const panes = [testsPane(ctx, paneHost.ws), resultsPane(ctx, paneHost.ws)];

  let axis = Number(localStorage.getItem('twin.revAxis')) || 0;
  let track = null;
  const dial = h('canvas', { id: 'dial' });
  const trace = h('canvas', { id: 'trace' });
  const sw = h('div', { class: 'switch', role: 'group', 'aria-label': 'Axis' });
  const note = h('small', { class: 'hint' });
  const play = h('button', { class: 'secondary', type: 'button', html: `${svgIcon('play')}Play in Twin` });
  revBody.append(sw, dial, h('div', { class: 'legend' }, h('span', {}, 'Command'), h('span', {}, 'Indicator')), trace, h('div', { class: 'row' }, play, note));
  function lostUm(a) {
    const m = ctx.model();
    const v = m && m.axes && m.axes['XY'[a]] ? m.axes['XY'[a]].lost_motion_um : null;
    return v == null ? null : +v;
  }
  function renderSwitch() {
    sw.innerHTML = ['X', 'Y'].map((n, i) => `<button data-rev="${i}" aria-pressed="${axis === i}">${n} axis</button>`).join('');
    for (const b of sw.querySelectorAll('[data-rev]')) b.onclick = () => { axis = +b.dataset.rev; localStorage.setItem('twin.revAxis', String(axis)); build(true); };
  }
  function build(load) {
    const gap = lostUm(axis);
    const start = (ctx.getState().twin || {}).mpos || [-400, -150, -60];
    track = reversalTrack(axis, start, gap ?? 0, ctx.limits());
    note.textContent = gap == null ? 'No measured lost motion in the model yet: showing none.' : `Lost motion ${gap.toFixed(1)} µm on ${'XY'[axis]} (models/shapeoko4xl.json), from here.`;
    renderSwitch();
    if (load && ctx.getState().mode === 'test') ctx.transport.load(track);
    draw();
  }
  let drawn = '';
  function draw() {
    if (!track || ctx.getState().mode !== 'test') return;
    const t = ctx.transport.track === track ? ctx.transport.t : 0;
    const key = `${track.id}|${t}|${dial.clientWidth}|${trace.clientWidth}`;
    if (key === drawn) return;
    drawn = key;
    drawDial(dial, track, t);
    drawTrace(trace, track, t);
    ctx.scene.setIndicator(true, track.profile.points[0], track.indicator(t).measured);
  }
  play.onclick = () => { if (ctx.transport.track !== track) ctx.transport.load(track); ctx.transport.restart(); };
  trace.addEventListener('pointerdown', e => {
    if (!track) return;
    if (ctx.transport.track !== track) ctx.transport.load(track);
    const r = trace.getBoundingClientRect();
    ctx.transport.seek(((e.clientX - r.left - 32) / (r.width - 42)) * track.profile.total);
  });
  renderSwitch();

  return {
    enter() { build(true); },
    leave() { ctx.scene.setIndicator(false); },
    frame: draw,
    update(s, ch) {
      panes.forEach(p => p.update(s, ch));
      if (ch.includes('model') && s.mode === 'test') build(ctx.transport.track === track);
    },
  };
}
