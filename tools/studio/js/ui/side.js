// The right column: the tab's own panel (Jog and the rest in Control, history in Machines, decisions
// in a job) and Claude, the person's own Claude Code (ws/terminal.js). Two tabs, or both at once, so
// the machine can be jogged while Claude works. Claude stays open across the app's tabs; what runs in
// it never ends when it is hidden. The title bar's Claude button opens it where the panel is closed.
import { h, icon, $, clamp } from '../core/dom.js';

const TITLES = { control: 'Machine', machines: 'Details', job: 'Decisions' };
const MIN_W = 440;            // about 55 columns of terminal text
const store = { get: (k, d) => localStorage.getItem(`studio.side.${k}`) ?? d, set: (k, v) => localStorage.setItem(`studio.side.${k}`, v) };

/** what the column shows: pure, for the tests */
export function sideState({ kind, open, sel, split, panelEmpty, panelOn }) {
  if (!TITLES[kind]) return { visible: false, panel: false, claude: false };
  const hasPanel = panelOn && !panelEmpty;
  if (!open) return { visible: hasPanel, panel: hasPanel, claude: false };
  if (!hasPanel) return { visible: true, panel: false, claude: true };
  if (split) return { visible: true, panel: true, claude: true };
  return { visible: true, panel: sel !== 'claude', claude: sel === 'claude' };
}

export function createSide(app, { getKind }) {
  let open = store.get('open', '0') === '1', panelEmpty = false, mounted = false;
  let share = clamp(Number(store.get('share', '0.5')) || 0.5, 0.2, 0.8);
  const sel = {};             // per tab kind, this session
  const strip = $('sideTabs'), pane = $('agentPane'), bar = $('agentSplit'), side = $('side');
  const splitOf = k => store.get(`split.${k}`, k === 'control' ? '1' : '0') === '1';
  const now = () => { const kind = getKind(); return { kind, ...sideState({ kind, open, sel: sel[kind] || 'claude', split: splitOf(kind), panelEmpty: kind === 'job' && panelEmpty, panelOn: app.layout.flags().inspector !== false }) }; };

  function apply() {
    const s = now();
    const body = $('body'), hide = !s.visible;
    const changed = body.classList.contains('no-inspector') !== hide;
    body.classList.toggle('no-inspector', hide);
    $('inspector').hidden = !s.panel;
    pane.hidden = !s.claude;
    bar.hidden = !(s.panel && s.claude);
    side.style.setProperty('--agent-share', String(share));
    side.classList.toggle('both', s.panel && s.claude);
    const tab = (id, label, ic, on) => h('button', { class: 'dtab', role: 'tab', type: 'button', 'data-side': id, 'aria-selected': String(on), onclick: () => pick(id) }, icon(ic, 14), label);
    const canPanel = !(s.kind === 'job' && panelEmpty);
    strip.replaceChildren(...[canPanel ? tab('panel', TITLES[s.kind] || '', s.kind === 'control' ? 'home' : 'history', s.panel) : null, tab('claude', 'Claude', 'agent', s.claude), h('span', { class: 'spacer' }),
      open && canPanel ? h('button', { class: 'ib sm', type: 'button', 'aria-pressed': String(splitOf(s.kind)), 'aria-label': 'Show both', 'data-tip': splitOf(s.kind) ? 'Show one at a time' : 'Show both at once', onclick: () => { store.set(`split.${s.kind}`, splitOf(s.kind) ? '0' : '1'); apply(); } }, icon('layers', 14)) : null,
      open ? h('button', { class: 'ib sm', type: 'button', 'aria-label': 'Hide Claude', 'data-tip': 'Hide Claude. What it is doing keeps going.', onclick: () => hideClaude() }, icon('close', 14)) : null].filter(Boolean));
    const b = $('claudeBtn');
    if (b) b.setAttribute('aria-pressed', String(s.claude));
    if (s.claude) { if (!mounted) { mounted = true; app.terminal.mount(pane); } app.layout.ensureSide(MIN_W); }
    if (changed || s.claude) window.dispatchEvent(new Event('resize'));
  }
  function pick(id) {
    const k = getKind();
    if (id === 'claude') { if (!open) { show(); return; } sel[k] = 'claude'; } else sel[k] = 'panel';
    apply();
  }
  function show({ focus = true } = {}) {
    if (!TITLES[getKind()]) return;
    open = true; store.set('open', '1'); sel[getKind()] = 'claude';
    apply();
    if (focus) requestAnimationFrame(() => app.terminal.focus());
  }
  function hideClaude() { open = false; store.set('open', '0'); apply(); }

  bar.addEventListener('pointerdown', e => {
    e.preventDefault();
    bar.setPointerCapture(e.pointerId);
    const move = ev => { const r = side.getBoundingClientRect(); share = clamp((r.bottom - ev.clientY) / r.height, 0.2, 0.8); side.style.setProperty('--agent-share', String(share)); window.dispatchEvent(new Event('resize')); };
    const up = () => { bar.removeEventListener('pointermove', move); store.set('share', String(share)); };
    bar.addEventListener('pointermove', move);
    bar.addEventListener('pointerup', up, { once: true });
  });
  const btn = $('claudeBtn');
  if (btn) btn.addEventListener('click', () => { if (now().claude) hideClaude(); else show(); });

  return { apply, show, hide: hideClaude, shown: () => now().claude,
    setPanelEmpty(v) { if (panelEmpty !== !!v) { panelEmpty = !!v; } apply(); } };
}
