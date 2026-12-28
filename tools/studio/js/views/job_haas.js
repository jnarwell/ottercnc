// The Cut step for a Haas: Studio does not run the machine. It writes the job as a Haas program
// (cam/posts/haas.py) to a folder the machinist chose (USB stick or Net Share); he loads it at the
// control and proves it out. Streaming (DNC) exists but is off unless turned on in the machine's
// settings, so its button shows disabled with the reason.
import { h, fmt } from '../core/dom.js';
import { button, checkbox, field, segmented, setDisabled, stepper } from '../ui/components.js';
import { modal, toast } from '../ui/overlay.js';
import { programStale } from './flow_logic.js';
import { nextSetup, programName } from '../ws/setups.js';
import { nameInUnits } from '../ws/toollib.js';

const OFFSETS = ['G54', 'G55', 'G56', 'G57', 'G58', 'G59'];

export function haasCut(app, job) {
  const st = { mid: null, status: null, form: null, preview: null, plan: null, err: '', saved: null, busy: false, key: '', desk: null };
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
    const ss = st.status || {};
    st.form = { folder: ss.save_folder || '', number: ss.next_program || 1001, units: null, work_offset: 'G54', tool_map: { ...(((doc().job || {}).setup || {}).pockets || {}) }, rpm: {},
      optional_stop: ss.optional_stop !== false };
    if (!st.desk) { const d = await app.get('/api/desktop'); st.desk = d.ok ? d.data : { desktop: false }; }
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
    return { job_id: jobId(), name: programName(app.getState().doc, job.setupId()), number: f.number, units: f.units || undefined, work_offset: f.work_offset, tool_map: f.tool_map, rpm: f.rpm,
      optional_stop: f.optional_stop };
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

  /** the folder programs go to: the app's own folder chooser, or (in a browser) the path typed in a box */
  async function changeFolder() {
    const f = st.form;
    let path = null;
    if (st.desk && st.desk.pick_folder) {
      const r = await app.post('/api/desktop/pick-folder', { start: f.folder });
      if (!r.ok) { toast(r.error, 'bad', { title: 'Folder' }); return; }
      path = r.data.path;
    } else {
      const inp = h('input', { class: 'tin', type: 'text', value: f.folder, 'aria-label': 'Folder path', style: { width: '100%', minWidth: '360px' } });
      setTimeout(() => { inp.focus(); inp.select(); }, 0);
      const ok = await modal({ title: 'Where should programs be saved?', icon: 'save', ok: 'Use this folder',
        body: h('div', {}, h('p', {}, 'The USB stick or the Net Share folder, as this computer sees it.'), inp) });
      path = ok ? inp.value.trim() : null;
    }
    if (!path || path === f.folder) return;
    const r = await app.post(`/api/haas/${st.mid}/folder`, { folder: path });
    if (!r.ok) { toast(r.error, 'bad', { title: 'Folder' }); return; }
    f.folder = r.data.save_folder;
    job.paint();
  }
  async function setStop(on) {
    st.form.optional_stop = on;
    const r = await app.post(`/api/haas/${st.mid}/options`, { optional_stop: on });
    if (!r.ok) toast(r.error, 'bad', { title: 'Optional stop' });
    await refresh();
  }

  function render() {
    load();
    const head = h('h3', {}, 'Cut');
    if (!jobId()) return h('div', { class: 'cutview' }, head, h('div', { class: 'note' }, 'Write the job in Setup first'),
      button('Go to Setup', { icon: 'setup', kind: 'primary', onClick: () => job.go('setup') }));
    if (!st.form) return h('div', { class: 'cutview' }, head, h('div', { class: 'note' }, 'Loading…'));
    const f = st.form, pv = st.preview;
    const isDefault = !!(st.status && f.folder && f.folder === st.status.default_folder);
    const folder = h('div', { class: 'row', style: { alignItems: 'center', gap: '8px' } },
      h('span', { class: 'mono folderpath', 'aria-label': 'Folder', title: f.folder, style: { overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', maxWidth: '420px' } }, f.folder || 'No folder yet'),
      button('Change…', { icon: 'folder', onClick: changeFolder, tip: 'Pick the USB stick or the Net Share folder' }));
    // the part or the plan changed since this program was written: it is not the part on screen (haas M5)
    const stale = programStale(doc());
    const why = () => stale ? stale.why : !pv ? 'Fix the program first' : !f.folder ? 'Choose a folder' : st.busy ? 'Saving' : '';
    let saveBtn = null;
    const rows = (st.plan && st.plan.tools) || [];
    const maxRpm = ((st.status || {}).spindle_max_rpm) || 99999;
    const tools = rows.map(t => h('div', { class: 'row' },
      h('span', { class: 'grow' }, nameInUnits(t.name, t.diameter_mm, app.units()) || t.plan_tool),
      field('T', stepper({ value: t.number ?? null, allowEmpty: true, step: 1, min: 1, max: 200, digits: 0, unit: '', label: `Tool number for ${t.name || t.plan_tool}`, width: '90px',
        onChange: v => { f.tool_map = { ...f.tool_map, [t.plan_tool]: v }; refresh(); } })),
      field('Speed', stepper({ value: f.rpm[t.plan_tool] ?? t.rpm ?? null, allowEmpty: true, step: 50, min: 1, max: maxRpm, digits: 0, unit: 'rpm', label: `Spindle speed for ${t.name || t.plan_tool}`, width: '120px',
        onChange: v => { f.rpm = { ...f.rpm }; if (v) f.rpm[t.plan_tool] = v; else delete f.rpm[t.plan_tool]; refresh(); } })),
      (t.rpms || []).length > 1 && f.rpm[t.plan_tool] == null ? h('span', { class: 'muted', 'data-tip': 'The plan sets each feature\'s speed; the program changes S between them' }, `S changes: ${t.rpms.map(x => fmt(x, 0)).join(', ')}`) : null));
    const madeFor = st.plan && st.plan.made_for;
    const madeName = madeFor ? (((app.settings() || {}).machines || []).find(m => m.id === madeFor) || {}).name || madeFor : '';
    return h('div', { class: 'cutview haascut' }, head,
      madeFor ? h('div', { class: 'card warn' }, h('div', { class: 'note bad' }, `This plan was made for ${madeName}, not this Haas: its feeds, speeds and step-downs are that machine's. Plan the job again for this machine before you cut.`),
        h('div', { class: 'row' }, button('Plan again', { icon: 'solve', onClick: () => job.go('plan') }))) : null,
      stale ? h('div', { class: 'card warn' }, h('div', { class: 'note bad' }, `${stale.why}. Saving it now would give the control the old part.`),
        h('div', { class: 'row' }, button(stale.step === 'plan' ? 'Plan again' : 'Go to Setup', { icon: stale.step === 'plan' ? 'solve' : 'setup', kind: 'primary', onClick: () => job.go(stale.step) }))) : null,
      pv && pv.hold ? h('div', { class: 'card warn' }, h('div', { class: 'note' }, h('b', {}, 'Not calibrated. '), `You can save this program, but it stops before its first move: ${pv.hold}. Connect to the real control, then save it again.`),
        h('div', { class: 'row' }, button('Go to Machines', { icon: 'machine', onClick: () => app.setTab('machines') }))) : null,
      field('Folder', folder),
      isDefault ? h('small', { class: 'muted' }, 'OtterCNC\'s own folder. Change it to the USB stick or the Net Share.') : null,
      h('div', { class: 'row wrap' },
        field('Program', stepper({ value: f.number, step: 1, min: 1, max: 99999, digits: 0, unit: '', label: 'Program number', width: '110px', onChange: v => { f.number = v; refresh(); } })),
        field('Units', segmented([{ value: 'inch', label: 'in', tip: 'G20' }, { value: 'mm', label: 'mm', tip: 'G21' }], f.units, v => { f.units = v; refresh(); }, { label: 'Units' })),
        field('Work offset', segmented(OFFSETS.map(o => ({ value: o, label: o })), f.work_offset, v => { f.work_offset = v; refresh(); }, { label: 'Work offset' }))),
      tools.length ? field('Tools', h('div', {}, tools)) : null,
      checkbox('Optional stop (M01) between tools', f.optional_stop, setStop,
        { tip: 'The control stops there only when OPTION STOP is on, so you can check the part before the next tool' }),
      st.err ? h('div', { class: 'note bad' }, st.err) : null,
      h('div', { class: 'row' },
        saveBtn = button(st.busy ? 'Saving…' : 'Save for the machine', { icon: 'save', kind: 'primary', tip: 'Writes O#####.nc there. Load and prove it out at the control.',
          disabled: why(), onClick: () => save(false) }),
        st.err && /already there/.test(st.err) ? button('Replace it', { kind: 'danger', onClick: () => save(true) }) : null),
      st.saved ? h('div', { class: 'note ok' }, `Saved ${st.saved.filename} · ${st.saved.lines} lines${st.saved.hold ? ' · not calibrated, will not run' : ''}. Program ${f.number} above is the next one.`) : null,
      nextCard(),
      // the whole program, scrolled in place, so it can be read before it is saved (haas m14)
      pv ? h('pre', { class: 'ncprev mono', 'aria-label': 'Program preview' }, pv.text) : null);
  }
  /** once this setup's program is saved: the next setup, one click away, with why (haas path gap 5) */
  function nextCard() {
    const j = doc().job || {};
    if (!(st.saved || (j.cut && j.cut.saved))) return null;
    const nx = nextSetup(app.getState().doc, job.setupId());
    if (!nx) return null;
    return h('div', { class: 'card nextsetup' }, h('b', {}, `Next: ${nx.label}`), h('div', { class: 'note' }, nx.why),
      h('div', { class: 'row' }, button(nx.go, { icon: nx.fixture ? 'fixture' : 'solve', kind: 'primary', onClick: () => job.toSetup(nx.id, 'plan') })));
  }
  return { render, reset() { st.key = ''; st.status = null; st.form = null; st.plan = null; } };
}
