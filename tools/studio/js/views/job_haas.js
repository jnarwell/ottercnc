// The Cut step for a Haas: Studio does not run the machine. It writes the job as a Haas program
// (cam/posts/haas.py) to a folder the machinist chose (USB stick or Net Share); he loads it at the
// control and proves it out. Streaming (DNC) exists but is off unless turned on in the machine's
// settings, so its button shows disabled with the reason.
import { h, fmt } from '../core/dom.js';
import { button, field, segmented, setDisabled, stepper } from '../ui/components.js';
import { toast } from '../ui/overlay.js';
import { programStale } from './flow_logic.js';

const OFFSETS = ['G54', 'G55', 'G56', 'G57', 'G58', 'G59'];

export function haasCut(app, job) {
  const st = { mid: null, status: null, form: null, preview: null, plan: null, err: '', saved: null, busy: false, key: '' };
  const doc = () => job.doc();
  const jobId = () => ((doc().job || {}).setup || {}).job_id;

  async function load() {
    const mid = doc().machine;
    const key = `${mid}|${jobId()}`;
    if (st.key === key && st.status) return;
    st.key = key; st.mid = mid; st.saved = null;
    const r = await app.get(`/api/haas/${mid}/status`);
    st.status = r.ok ? r.data : null;
    st.err = r.ok ? '' : r.error;
    st.form = { folder: (st.status || {}).save_folder || '', number: (st.status || {}).next_program || 1001, units: null, work_offset: 'G54', tool_map: {}, rpm: {} };
    await refresh();
  }
  async function refresh() {
    if (!jobId()) { job.paint(); return; }
    const f = st.form;
    const r = await app.post(`/api/haas/${st.mid}/preview`, body());
    // a program that cannot be written yet still comes back with the plan's tools, so the rows to fill show
    st.preview = r.ok && r.data.ok ? r.data : null;
    st.plan = r.ok ? r.data : null;
    st.err = r.ok ? (r.data.ok ? '' : r.data.error) : r.error;
    if (r.ok && !f.units) f.units = r.data.units;
    job.paint();
  }
  const body = () => {
    const f = st.form;
    return { job_id: jobId(), name: doc().name || undefined, number: f.number, units: f.units || undefined, work_offset: f.work_offset, tool_map: f.tool_map, rpm: f.rpm };
  };
  async function save(overwrite = false) {
    const f = st.form;
    st.busy = true; job.paint();
    const r = await app.post(`/api/haas/${st.mid}/save`, { ...body(), folder: f.folder, overwrite });
    st.busy = false;
    if (!r.ok) { st.err = r.error; toast(r.error, 'bad', { title: 'Save for the machine' }); job.paint(); return; }
    st.saved = r.data;
    st.err = '';
    f.number = f.number + 1;
    job.setJob('cut: saved for the machine', j => ({ ...j, cut: { ...(j.cut || {}), saved: { file: r.data.filename, at: new Date().toISOString() } } }));
    job.log('cut', `saved ${r.data.filename}`);
    toast(`Saved ${r.data.filename}`, 'ok');
    await refresh();   // the preview follows the next program number
  }

  function render() {
    load();
    const head = h('h3', {}, 'Cut');
    if (!jobId()) return h('div', { class: 'cutview' }, head, h('div', { class: 'note' }, 'Write the job in Setup first'),
      button('Go to Setup', { icon: 'setup', kind: 'primary', onClick: () => job.go('setup') }));
    if (!st.form) return h('div', { class: 'cutview' }, head, h('div', { class: 'note' }, 'Loading…'));
    const f = st.form, pv = st.preview;
    const folder = h('input', { class: 'tin', type: 'text', value: f.folder, placeholder: 'USB stick or Net Share folder', 'aria-label': 'Folder', style: { minWidth: '280px' } });
    // the part or the plan changed since this program was written: it is not the part on screen (haas M5)
    const stale = programStale(doc());
    const why = () => stale ? stale.why : !pv ? 'Fix the program first' : !f.folder ? 'Choose a folder' : st.busy ? 'Saving' : '';
    let saveBtn = null;
    folder.addEventListener('input', () => { f.folder = folder.value.trim(); if (saveBtn) setDisabled(saveBtn, why()); });
    const rows = (st.plan && st.plan.tools) || [];
    const maxRpm = ((st.status || {}).spindle_max_rpm) || 99999;
    const tools = rows.map(t => h('div', { class: 'row' },
      h('span', { class: 'grow' }, t.name || t.plan_tool),
      field('T', stepper({ value: t.number ?? null, allowEmpty: true, step: 1, min: 1, max: 200, digits: 0, unit: '', label: `Tool number for ${t.name || t.plan_tool}`, width: '90px',
        onChange: v => { f.tool_map = { ...f.tool_map, [t.plan_tool]: v }; refresh(); } })),
      field('Speed', stepper({ value: f.rpm[t.plan_tool] ?? t.rpm ?? null, allowEmpty: true, step: 50, min: 1, max: maxRpm, digits: 0, unit: 'rpm', label: `Spindle speed for ${t.name || t.plan_tool}`, width: '120px',
        onChange: v => { f.rpm = { ...f.rpm }; if (v) f.rpm[t.plan_tool] = v; else delete f.rpm[t.plan_tool]; refresh(); } })),
      (t.rpms || []).length > 1 && f.rpm[t.plan_tool] == null ? h('span', { class: 'muted', 'data-tip': 'The plan sets each feature\'s speed; the program changes S between them' }, `S changes: ${t.rpms.map(x => fmt(x, 0)).join(', ')}`) : null));
    const madeFor = st.plan && st.plan.made_for;
    const madeName = madeFor ? (((app.settings() || {}).machines || []).find(m => m.id === madeFor) || {}).name || madeFor : '';
    const dnc = !!(st.status || {}).dnc_enabled;
    return h('div', { class: 'cutview haascut' }, head,
      madeFor ? h('div', { class: 'card warn' }, h('div', { class: 'note bad' }, `This plan was made for ${madeName}, not this Haas: its feeds, speeds and step-downs are that machine's. Plan the job again for this machine before you cut.`),
        h('div', { class: 'row' }, button('Plan again', { icon: 'solve', onClick: () => job.go('plan') }))) : null,
      stale ? h('div', { class: 'card warn' }, h('div', { class: 'note bad' }, `${stale.why}. Saving it now would give the control the old part.`),
        h('div', { class: 'row' }, button(stale.step === 'plan' ? 'Plan again' : 'Go to Setup', { icon: stale.step === 'plan' ? 'solve' : 'setup', kind: 'primary', onClick: () => job.go(stale.step) }))) : null,
      field('Folder', folder),
      h('div', { class: 'row wrap' },
        field('Program', stepper({ value: f.number, step: 1, min: 1, max: 99999, digits: 0, unit: '', label: 'Program number', width: '110px', onChange: v => { f.number = v; refresh(); } })),
        field('Units', segmented([{ value: 'inch', label: 'in', tip: 'G20' }, { value: 'mm', label: 'mm', tip: 'G21' }], f.units, v => { f.units = v; refresh(); }, { label: 'Units' })),
        field('Work offset', segmented(OFFSETS.map(o => ({ value: o, label: o })), f.work_offset, v => { f.work_offset = v; refresh(); }, { label: 'Work offset' }))),
      tools.length ? field('Tools', h('div', {}, tools)) : null,
      st.err ? h('div', { class: 'note bad' }, st.err) : null,
      h('div', { class: 'row' },
        saveBtn = button(st.busy ? 'Saving…' : 'Save for the machine', { icon: 'save', kind: 'primary', tip: 'Writes O#####.nc there. Load and prove it out at the control.',
          disabled: why(), onClick: () => save(false) }),
        st.err && /already there/.test(st.err) ? button('Replace it', { kind: 'danger', onClick: () => save(true) }) : null,
        button('Send to the machine', { icon: 'send', disabled: dnc ? 'No DNC link is set up in this build' : 'Off in this build: save the program and load it at the control' })),
      st.saved ? h('div', { class: 'note ok' }, `Saved ${st.saved.filename} · ${st.saved.lines} lines`) : null,
      // the whole program, scrolled in place, so it can be read before it is saved (haas m14)
      pv ? h('pre', { class: 'ncprev mono', 'aria-label': 'Program preview', style: { maxHeight: '420px', overflow: 'auto' } }, pv.text) : null);
  }
  return { render, reset() { st.key = ''; st.status = null; st.form = null; st.plan = null; } };
}
