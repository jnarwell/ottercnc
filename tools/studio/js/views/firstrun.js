// Opens the setups that add machines: first run (flows/firstrun.js) and Add a machine, which is the
// same machine and connect pages (flows/machine.js), closable. Connect on a machine that has no link
// yet opens only its connect page. All of them run in the setup assistant (js/ui/setup.js).
import { runSetup } from '../ui/setup.js';
import { firstRunFlow } from '../flows/firstrun.js';
import { machinePages, linkedLine, configureFlow } from '../flows/machine.js';

async function context(app) {
  const [lib, desk, tester, tools] = await Promise.all([app.get('/api/studio/library'), app.get('/api/desktop'), app.get('/api/tester'), app.get('/api/tools')]);
  return {
    library: lib.ok ? lib.data.profiles || [] : [],
    desk: desk.ok ? desk.data : { desktop: false },
    caps: app.getState().caps || {},
    tester: tester.ok ? tester.data : null,
    owned: tools.ok && !tools.data.from_control ? (tools.data.tools || []).filter(t => t.in_library).map(t => String(t.key)) : [],
  };
}

/** every page reports that it was shown (the tester dataset's first-run steps; sent only with consent) */
function tracked(app, flow, event) {
  return { ...flow, steps: flow.steps.map(s => ({ ...s, enter: c => { app.track(event, s.id); return s.enter ? s.enter(c) : undefined; } })) };
}

export async function openFirstRun(app, opts = {}) {
  if (opts.step === 'machines' || opts.step === 'connect' || opts.machine) return openAddMachine(app, opts);
  const ctx = await context(app);
  return runSetup(app, tracked(app, firstRunFlow(app, ctx), 'first_run_step'));
}

/** Add a machine (Machines tab), or connect one already added (opts.machine: its id) */
export async function openAddMachine(app, opts = {}) {
  const ctx = await context(app);
  const m = opts.machine ? (app.settings().machines || []).find(x => x.id === opts.machine) : null;
  let existing = null;
  if (m) {
    const p = await app.get(`/api/learn/${m.id}/profile`);
    existing = { id: m.id, name: m.name, kind: p.ok ? p.data.kind : 'router', controller: p.ok ? p.data.controller : null };
  }
  const flow = {
    id: existing ? 'connect' : 'addmachine',
    title: existing ? `Connect ${existing.name}` : 'Add a machine',
    steps: [
      ...machinePages(app, { ...ctx, existing }),
      { id: 'done', title: s => (s.linked === 'sim' ? 'The simulator is ready' : `${s.addedName || (existing && existing.name) || 'Your machine'} is ready`),
        line: s => linkedLine(s, s.addedName || (existing && existing.name) || 'Your machine'), next: 'Done',
        visual: { icon: 'fl-checkmark-circle-filled' } },
    ],
    onDone(s) { app.reenter(); if (s.added && app.views && app.views.machines && app.views.machines.select) app.views.machines.select(s.added); },
  };
  return runSetup(app, tracked(app, flow, 'add_machine_step'));
}

/** Change configuration (Machines, on a machine's page): its model, then the size, spindle and
 *  add-on pages, then the values they set are written to the machine (a measured value is kept) */
export async function openConfigure(app, machineId, opts = {}) {
  const [lib, cur] = await Promise.all([app.get('/api/studio/library'), app.get(`/api/studio/machines/${encodeURIComponent(machineId)}/configuration`)]);
  if (!cur.ok) throw new Error(cur.error);
  const m = (app.settings().machines || []).find(x => x.id === machineId) || { id: machineId, name: machineId };
  const flow = configureFlow(app, { library: lib.ok ? lib.data.profiles || [] : [], current: cur.data, machine: m });
  const withDone = { ...flow, onDone(s) { if (opts.onDone) opts.onDone(s); } };
  return runSetup(app, tracked(app, withDone, 'configure_step'));
}
