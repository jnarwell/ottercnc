// The corner tag while an assistant works: "Claude is working: <what>" and a Follow toggle (on by
// default, remembered in the settings: assistant.follow). The server announces every assistant
// request as it arrives (studioapi/activity.py, in GET /api/status every 250 ms). With Follow on the
// page goes where the assistant acts: the job tab, the step, the feature; Control for motion it
// plans; the machine's page. With Follow off the tag still says what it does, and a click goes there.
// Never takes focus from a field the person is typing in: the move waits until they pause, and the
// terminal keeps its cursor through it. Approval cards come to the front either way (shell.js).
import { h, icon, $, typing } from '../core/dom.js';
import * as T from '../tabmodel.js';
import { subscribe } from '../core/store.js';

const TYPING_PAUSE_MS = 1500;   // a field typed in this recently: the page waits before it moves

export function installAgentFollow(app) {
  let lastKey = 0, seenSeq = -1, seenId = 0, seenTarget = '', pending = null, latest = null;
  document.addEventListener('keydown', () => { lastKey = Date.now(); }, true);

  const following = () => ((app.settings() || {}).assistant || {}).follow !== false;
  app.following = following;

  const text = h('button', { class: 'agtext', type: 'button' });
  const follow = h('button', { class: 'agfollow', type: 'button', 'aria-pressed': 'true' }, icon('follow', 14), h('span', {}, 'Follow'));
  const tag = h('div', { class: 'agenttag', role: 'status', 'aria-live': 'polite', hidden: true }, h('span', { class: 'agdot' }), text, follow);
  const right = document.querySelector('#titlebar .tb-right');
  right.insertBefore(tag, $('approvalHost'));

  text.addEventListener('click', () => { if (latest) go(latest.target, { force: true }); });
  follow.addEventListener('click', async () => {
    const on = !following();
    await app.saveSettings({ assistant: { follow: on } });
    paint(latest);
    if (on && latest) go(latest.target);
  });

  const who = name => (/claude/i.test(name || '') ? 'Claude' : name || 'The assistant');
  function paint(ev) {
    const feed = (app.getState().bench || {}).agent || {};
    const show = !!(ev && feed.active);
    tag.hidden = !show;
    if (!show) return;
    const on = following();
    follow.setAttribute('aria-pressed', String(on));
    follow.dataset.tip = on ? 'Following: the page goes where the assistant works. Click to stop following and keep working.' : 'Not following: click to have the page go where the assistant works';
    tag.classList.toggle('refused', ev.status === 'refused');
    text.textContent = `${who(ev.agent)} is working: ${titled(ev)}`;
    text.dataset.tip = ev.status === 'refused' ? `Refused: ${ev.error || 'see the Console'}` : (navigable(ev.target) ? 'Show me where' : ev.text);
  }

  /** the server names a job by its document name; the person knows it by its title */
  function titled(ev) {
    const j = ev.target && ev.target.job;
    if (!j || !ev.text.endsWith(` · ${j}`)) return ev.text;
    const t = T.tab(app.getState().tabs, T.jobId(j)) || (app.settings().recent_jobs || []).find(x => x.name === j);
    return t && t.title ? `${ev.text.slice(0, -j.length)}${t.title}` : ev.text;
  }
  const navigable = t => !!t && ['job', 'control', 'machine', 'approval'].includes(t.kind);
  /** someone is typing in a field other than the terminal right now */
  const busyTyping = () => {
    const a = document.activeElement;
    return !!a && typing(a) && !(a.closest && a.closest('.xterm')) && Date.now() - lastKey < TYPING_PAUSE_MS;
  };

  /** the assistant's planned motion: drawn in Control's twin (dashed amber, as an approval's) and framed */
  function frame(path) {
    app.set({ approvalPreview: { id: 'agent-plan', path, until: Date.now() + 30000 } });
    const lo = [0, 1, 2].map(i => Math.min(...path.map(q => q[i]))), hi = [0, 1, 2].map(i => Math.max(...path.map(q => q[i])));
    const r = Math.max(30, ...[0, 1, 2].map(i => (hi[i] - lo[i]) / 2)) * 1.3;
    app.scene.setFocus({ c: lo.map((v, i) => (v + hi[i]) / 2), r });
    app.scene.applyPose('iso');
  }

  function go(t, { force = false } = {}) {
    if (!navigable(t)) return;
    if (!force && busyTyping()) { pending = t; return; }   // after the pause (tick below)
    pending = null;
    const ae = document.activeElement;
    const termWasShown = app.terminal && app.terminal.shown();
    const termFocused = app.terminal && app.terminal.focused();
    const ws = app.getState().ws;
    if (t.kind === 'job' && t.job) {
      const id = T.jobId(t.job);
      if (!T.tab(app.getState().tabs, id)) {
        const r = (app.settings().recent_jobs || []).find(x => x.name === t.job);
        app.openJob(t.job, r ? r.title : t.job);
      } else if (ws !== id) app.setTab(id);
      if (t.step || t.feature) app.views.job.follow(t.job, { step: t.step || null, feature: t.feature || null });
    } else if (t.kind === 'control') {
      if (ws !== 'control') app.setTab('control');
      if (t.plan && Array.isArray(t.path) && t.path.length > 1) frame(t.path);
    } else if (t.kind === 'machine' && t.machine) {
      if (ws !== 'machines') app.setTab('machines');
      if (app.views.machines.current && app.views.machines.current() !== t.machine) app.views.machines.select(t.machine);
    } else if (t.kind === 'approval') {
      const a = ((app.getState().approvals || {}).items || []).find(x => x.id === t.approval);
      if (a) app.shell.showRequested(a, { go: true });
      else if (ws !== 'control') app.setTab('control');
    }
    // the person's Claude Code stays in view and keeps the cursor
    if (termWasShown && app.workspace(app.getState().ws).dockTabs) app.layout.showTab('terminal');
    if (termFocused) requestAnimationFrame(() => app.terminal.focus());
    else if (ae && ae !== document.body && ae.isConnected && document.activeElement !== ae) ae.focus();
  }

  function tick(s) {
    const feed = (s.bench || {}).agent;
    if (!feed) return;
    if (feed.seq === seenSeq && !pending) { if (tag.hidden === !!(latest && feed.active)) paint(latest); return; }   // the tag hides once the assistant goes quiet
    seenSeq = feed.seq;
    const ev = (feed.events || [])[feed.events.length - 1] || null;
    latest = ev;
    paint(ev);
    if (!ev) return;
    const key = JSON.stringify(ev.target);
    const changed = ev.id !== seenId || key !== seenTarget;
    seenId = ev.id;
    seenTarget = key;
    if (pending && !busyTyping() && following()) { go(pending); return; }
    if (changed && following() && ev.status !== 'refused' && feed.active) go(ev.target);
  }
  // what happened before this page opened is shown, never followed: the first reading only seeds
  let seeded = false;
  function seed(feed) {
    seeded = true;
    seenSeq = feed.seq;
    const e = (feed.events || []).slice(-1)[0] || null;
    if (e) { seenId = e.id; seenTarget = JSON.stringify(e.target); }
    latest = e;
    paint(e);
  }
  subscribe((s, ch) => {
    if (ch.includes('settings')) paint(latest);
    if (!ch.includes('bench')) return;
    const feed = (s.bench || {}).agent;
    if (!feed) return;
    if (!seeded) seed(feed); else tick(s);
  });
}
