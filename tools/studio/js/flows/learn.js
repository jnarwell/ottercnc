// Every Learn test runs in the setup assistant (js/ui/setup.js), as pages made from the test's own
// definition (GET /api/learn/catalog: equipment, setup steps with their checks, how it runs, its
// readings). One action per page, the Touch ID pattern: the wizard connects, homes and moves the
// machine itself (the motion API Control uses: /api/move/plan + /api/move/run, /api/move/step),
// a picture only where it helps (the machine's 3D model with the attach point marked, the camera,
// a live reading, an icon), pages that go on by themselves when a reading confirms, the result in
// plain words.
//
// The server's own gates stay as they are (learn/programme.py, learn/run.py): setup checks pass on
// the server's observations, the plan check runs, a person approves (this page, no agent header),
// the run re-checks homing, the box, keep-out zones and the watchdog. The approval is the press on
// "Is the path clear?" (or the read / readings page for a test that moves nothing).
//
//   learnPages(test, env) -> steps       pure: the pages a definition makes (env: what is known now)
//   openLearnTest(app, machineId, testId, { onEnd }) -> Promise   opens it over the app
import { runSetup } from '../ui/setup.js';
import { attachView, cameraView } from './attach3d.js';
import { keyWords, fmtVal, fmtPm, plainError } from '../core/humane.js';

// the profile keys a machinist would not read as words
const NAMES = { runner_feed_cap_xy_mm_min: 'Fastest feed on X and Y', runner_feed_cap_z_mm_min: 'Fastest feed on Z', deflection_tool_mm_per_n: 'Bit deflection per newton',
  surface_tilt_mm_per_m: 'Bed tilt', surface_residual_mm: 'Bed flatness after tilt', pitch_error_x_um_per_m: 'X position error',
  squareness_xy_deg: 'Gantry squareness', mic_clipped_dials: 'Dials where the microphone clipped', periodic_error_x_um: 'X repeating error',
  lost_motion_x_um: 'Lost motion on X', lost_motion_y_um: 'Lost motion on Y', spindle_dial_rpm: 'Spindle speed at each dial', spindle_power_w: 'Spindle power',
  travel_x_mm: 'X travel', travel_y_mm: 'Y travel', travel_z_mm: 'Z travel', chatter_lines_hz: 'Ringing frequencies',
  steps_per_mm_x: 'Steps per mm on X', steps_per_mm_y: 'Steps per mm on Y', steps_per_mm_z: 'Steps per mm on Z' };
export const prettyKey = k => NAMES[k] || keyWords(k).replace(/\s+(mm|um|hz|n|w|deg|s|s2)(\s|$).*/i, '');
export const unitWords = u => String(u || '').replace(/\bum\b/g, 'µm').replace(/\^2/g, '²').replace(/\^3/g, '³').replace(/^deg$/, '°');

const DONE = new Set(['done', 'aborted', 'failed']);
const MACHINE_CHECKS = new Set(['idle', 'homed', 'connected']);
const PATH_CHECKS = new Set(['path_clear', 'clear_travel']);
const SPOT_PAGES = /^(dial\.mount|gauge\.mount|dial\.on_bit|block\.)/;
const Z_SPOT_BELOW_TOP = 20;
const PROBE_TESTS = /^(surface-map|probe-repeatability|tool-length-sensor)$/;
const PROBE_START_ABOVE = 10;     // mm above the plate or sensor top where a probe test starts (probetest.SEEK_MM looks 20 down)      // mm below the top of Z for the test spot (pin in reach of a dial on the table)
// the travel check's distances and feeds come from the catalog (learn/catalog.py TRAVEL_VERIFY); these are
// only what a catalog without them would mean
const TRAVEL_VERIFY = { short_mm: 10, margin_mm: 5, feed_xy: 1000, feed_z: 300 };
const sleep = (ms, signal) => new Promise((res, rej) => {
  const t = setTimeout(res, ms);
  if (signal) signal.addEventListener('abort', () => { clearTimeout(t); rej(new Error('stopped')); }, { once: true });
});
const up = s => s.charAt(0).toUpperCase() + s.slice(1);
const firstSentence = s => { const m = /^.*?[.!?](?=\s|$)/.exec(String(s || '').trim()); return m ? m[0] : String(s || '').trim(); };

const ICONS = { dial_indicator: 'fl-gauge', camera: 'fl-camera', microphone: 'fl-mic', calipers: 'fl-ruler', micrometer: 'fl-scan', force_gauge: 'fl-gauge',
  pin_quarter: 'fl-pin', pin_gauges: 'fl-pin', block_123: 'fl-box', ear_protection: 'fl-shield-checkmark', plate_6061: 'fl-box', plate_steel: 'fl-box',
  scrap_sheet: 'fl-box', clamps: 'fl-wrench', screwdriver: 'fl-wrench', tool_102: 'fl-wrench', tool_201: 'fl-wrench', v_bit: 'fl-pin',
  steel_rule_300: 'fl-ruler', steel_rule_600: 'fl-ruler', usb_microscope: 'fl-scan', touch_plate: 'fl-target', tool_sensor: 'fl-target',
  tram_arm: 'fl-settings', surfacing_bit: 'fl-wrench', shim: 'fl-ruler' };
const ALWAYS_THERE = new Set(['computer', 'network']);

/** the same comparison the server's checks make (learn/checks.py _compare) */
export function meets(check, v) {
  if (v === undefined || v === null) return false;
  const th = check.threshold;
  if (check.op === '==') return v === th;
  if (typeof v !== 'number' || Number.isNaN(v)) return false;
  if (check.op === '>=') return v >= th;
  if (check.op === '<=') return v <= th;
  if (check.op === 'between') return v >= th[0] && v <= th[1];
  return false;
}

/** the proposals worth showing: a value that changed or got better evidence (never Before = After) */
export function changedRows(proposals) {
  return (proposals || []).filter(p => !p.lowers_confidence && (p.changes_value || p.raises_confidence)).map(p => {
    const u = unitWords(p.after.unit || p.before.unit);
    const scalar = typeof p.after.value !== 'object' || p.after.value === null;
    const verified = !p.changes_value && /^verified\b/.test(p.note || '');   // the travel check: the same value, now checked on the machine
    const was = !scalar || verified ? '' : p.changes_value ? `was ${fmtVal(p.before.value)}${u ? ` ${u}` : ''}` : `was ${p.before.confidence === 'default' ? 'a typical value' : p.before.confidence}`;
    return { key: p.key, label: verified ? `${prettyKey(p.key)} verified` : prettyKey(p.key), value: `${fmtPm(p.after.value, p.after.sigma)}${u ? ` ${u}` : ''}${was ? ` (${was})` : ''}` };
  });
}

// ------------------------------------------------------------------ what each setup step is, as a page
// keyed by the catalog's illustration key; anything not here is a plain confirm page with the step's own words
function wordsFor(stp, t) {
  const axis = /-x$/.test(t.id) || /along X|on X\b/.test(stp.text) ? 'X' : 'Y';
  const ill = stp.illustration;
  if (ill === 'dial.plunger_axis' && t.id === 'spindle-tram') return { title: 'Is the plunger vertical?', line: 'On the table only, with no side load while you turn the arm by hand.', icon: 'fl-target', ok: 'Vertical' };
  const W = {
    'collet.pin': { title: 'Put the 1/4 in pin in the collet', line: 'Tighten the collet nut; the pin is what touches the instrument.', icon: 'fl-pin', ok: 'Pin is in' },
    'collet.tool': { title: 'Put the test tool in the collet', line: `${stp.text}.`, icon: 'fl-wrench', ok: 'It is in' },
    'collet.tool_clear': { title: 'Is the bit clear of everything?', line: 'Bit in the collet, clear of the plate, the machine still.', icon: 'fl-wrench', ok: 'Clear' },
    'dial.plunger_axis': { title: `Is the plunger square to the pin?`, line: `It moves along ${axis} only, with no side or Z load on it.`, icon: 'fl-target', ok: 'Square' },
    'gauge.axis': { title: 'Is the gauge square to the pin?', line: `Its tip takes the load along ${axis} only, with no side or Z load.`, icon: 'fl-target', ok: 'Square' },
    'mic.mount': { title: 'Fix the microphone to the frame', line: 'Near the spindle, its cable clear of the gantry.', icon: 'fl-mic', ok: 'Fixed' },
    'mic.gain': { title: 'Set the microphone gain', line: 'Run the router at the fastest speed you will use and turn the gain down until it stops clipping.', icon: 'fl-mic', ok: 'Gain is set' },
    'operator.ears': { title: 'Put on ear protection', line: 'The router runs at full speed during the test.', icon: 'fl-shield-checkmark', ok: 'On' },
    'router.off': { title: 'Is the spindle off?', line: 'Switched off and stopped: you tap the bit by hand in this test.', icon: 'fl-settings', ok: 'Off' },
    'machine.clear_25': { title: 'Is the spindle off?', line: 'Switched off and stopped; the machine moves to a clear spot next.', icon: 'fl-settings', ok: 'Off' },
    'stock.clamp': { title: 'Clamp the plate', line: `${stp.text}.`, icon: 'fl-box', ok: 'Clamped' },
    'stock.scrap': { title: 'Clamp the scrap sheet', line: 'Flat over the area that is marked; only 0.2 mm deep plunges are made.', icon: 'fl-box', ok: 'Clamped' },
    'job.air_cut': { title: 'Air cut it first', line: 'You run the job in Control with Z raised and watch it end to end before any cut.', icon: 'fl-shield-checkmark', ok: 'I will' },
    'tram.arm': { title: 'Fit the dial on the tram arm', line: 'Spindle off; the dial at a measured radius from the spindle.', icon: 'fl-gauge', ok: 'Fitted' },
    'rule.along_x': { title: 'Tape the rule along X', line: 'Flat, the graduations under the crosshair at both ends.', icon: 'fl-ruler', ok: 'Taped' },
    'microscope.focus': { title: 'Focus the microscope on the rule', line: 'On the spindle mount, the graduations sharp across the picture.', icon: 'fl-scan', ok: 'Sharp' },
    'gauge.hand': { title: 'Have the force gauge in your hand', line: 'You push the bit near its tip along X when the test asks.', icon: 'fl-gauge', ok: 'I have it' },
  };
  return W[ill] || { title: up(stp.text.replace(/\s*\(.*?\)\s*$/, '')), line: stp.check && stp.check.text && stp.check.text !== stp.text ? `${firstSentence(stp.check.text).replace(/[.!?]?$/, '.')}` : 'Confirm when it is done.', icon: 'fl-checkmark', ok: 'Done' };
}

/** where the tool goes for an instrument test, and where the instrument is attached (machine coordinates) */
export function testSpot(t, env) {
  const box = env.box, h = env.hint;
  const onX = /-x$/.test(t.id) || t.id === 'deflection-tool';
  const block = /^scale-/.test(t.id);
  const z = box ? box.z[1] - Z_SPOT_BELOW_TOP : -20;
  if (PROBE_TESTS.test(t.id)) {   // above the plate or the sensor; only the simulator knows where they are
    const p = h && (t.id === 'tool-length-sensor' ? h.sensor : h.plate);
    return p ? { at: [p.at[0], p.at[1], +(p.top_z + PROBE_START_ABOVE).toFixed(3)], mark: null, sim: true, probe: true } : null;
  }
  const hint = h && (/^stiffness/.test(t.id) ? (onX ? h.gauge_x : h.gauge_y) : (onX ? h.dial_x : h.dial_y));
  if (hint && /^(lost-motion|scale-[xy]|stiffness)/.test(t.id)) {
    const p = block && hint.pin_block ? hint.pin_block : hint.pin;
    return { at: [p[0], p[1], z], mark: [hint.tip[0], hint.tip[1], z], along: onX ? 'x' : 'y', sim: true, gauge: /^stiffness/.test(t.id) };
  }
  if (t.id === 'motion-timing') {
    const x = box ? box.x[1] - 100 : -100, y = box ? box.y[1] - 100 : -100;
    return { at: [x, y, box ? box.z[1] - 30 : -30], mark: null };
  }
  const x = box ? (box.x[0] + box.x[1]) / 2 : -400, y = box ? box.y[0] + 150 : -300;
  const reach = block ? 27.4 : /^stiffness|deflection/.test(t.id) ? 2 : 1;   // a 1-2-3 block is 25.4 mm, then 1 mm to the tip
  const mark = onX ? [x + reach, y, z] : [x, y - reach, z];
  return { at: [x, y, z], mark, along: onX ? 'x' : 'y' };
}

/**
 * The pages for one test. env: { owned: Set of equipment ids, equipment: catalog list, twin, box, hint,
 * blocked: words or '', other: title of another open test or '', resume: 'review' | 'readings' | '' }
 * and the actions (env.act) the pages call; learnPages itself does nothing.
 */
export function learnPages(t, env) {
  const A = env.act;
  const kind = t.run;
  const setup = t.setup.map((s, i) => ({ ...s, i }));
  const has = id => setup.some(s => s.check && s.check.id === id);
  const needsHome = has('homed');
  const spotNeeded = setup.some(s => SPOT_PAGES.test(s.illustration) || s.illustration === 'machine.clear_25');
  const travel = t.id === 'travel-check';
  const tw = env.twin || {};
  const moves = !!(t.moves || travel || spotNeeded || (needsHome && !(tw.homed && !tw.tripped)));
  const live = s => !s.skipped && !s.lacks;
  const pages = [];
  const page = p => pages.push({ ...p, when: p.when ? (s => live(s) && p.when(s)) : live,
    onNext: p.confirms || p.onNext ? (st => { if (p.confirms) A.queue(p.confirms, st); if (p.onNext) p.onNext(st); }) : undefined });
  const skip = { label: 'Skip this test', onError: true, set: { skipped: true } };

  // what is still open from before
  if (env.resume === 'review') return resultPages(t, env);
  if (env.blocked) {
    pages.push({ id: 'blocked', title: 'This test cannot run yet', line: env.blocked, visual: { icon: 'fl-info' }, next: 'Close' });
    return pages;
  }
  if (env.hint && !t.sim_ok && (kind === 'suite' || kind === 'observe')) {   // the simulator has no model of this instrument (catalog sim_ok)
    pages.push({ id: 'blocked', title: 'This test needs the real machine', line: t.id === 'deflection-tool'
      ? 'You push the bit by hand with the force gauge, and the simulator has no hand or bit to bend: run it on your machine.'
      : 'The simulator has no model of what this test measures: run it on your machine.', visual: { icon: 'fl-info' }, next: 'Close' });
    return pages;
  }
  if (kind === 'probe' && !env.probe) {
    pages.push({ id: 'blocked', title: 'This test needs a probe', line: 'Probing is off in this version of OtterCNC, so this test cannot run yet.', visual: { icon: 'fl-target' }, next: 'Close' });
    return pages;
  }
  if (travel) {
    const unknown = travelAxes(env).filter(x => !x.mm).map(x => x.A);
    if (unknown.length || !travelAxes(env).length) {
      pages.push({ id: 'blocked', title: 'OtterCNC does not know the travel yet', line: `Where ${unknown.join(', ') || 'each axis'} ends is not in the controller's settings or the machine profile: run Read the controller's settings first, then this test.`,
        visual: { icon: 'fl-info' }, next: 'Close' });
      return pages;
    }
  }
  // on the simulator: said before anything runs, not only at the end
  if (env.hint && !env.resume) pages.push({ id: 'practice', title: 'This is a practice run', line: 'It runs on the simulator, so nothing it reads is saved.',
    when: s => !s.skipped && !s.lacks, visual: { icon: 'fl-info' }, next: 'Start practice' });
  if (env.other) page({ id: 'other', title: 'Another test is still open', line: `${env.other} is not finished; starting this one ends it, and nothing from it is saved.`, visual: { icon: 'fl-info' }, action: { kind: 'confirm', ok: 'End it' } });

  // 1. equipment: only what the shop does not have yet (Tools and gauges is the one list)
  const missing = (t.equipment || []).filter(e => !ALWAYS_THERE.has(e.id) && !env.owned.has(e.id));
  if (missing.length && env.resume !== 'readings') {
    pages.push({ id: 'need', title: missing.length === 1 ? `Do you have ${article(missing[0].label)}?` : 'Do you have these?',
      line: `This test needs ${missing.length === 1 ? 'it' : 'them'}; OtterCNC remembers what you have.`, when: s => !s.skipped,
      body: { type: 'tiles', key: 'have', options: missing.map(e => ({ value: e.id, title: shortLabel(e.label), sub: e.detail && firstSentence(e.detail).length <= 40 ? firstSentence(e.detail) : '', icon: ICONS[e.id] || 'fl-toolbox' })) },
      canContinue: s => ((s.have || []).length === missing.length ? true : missing.length === 1 ? 'Choose it if you have it.' : 'Choose each one you have.'),
      later: { label: missing.length === 1 ? 'I don\'t have it' : 'I don\'t have these', set: { lacks: true } },
      onNext: st => A.saveHave(st.have || []) });
    pages.push({ id: 'lacks', title: `This test needs ${missing.map(e => article(shortLabel(e.label).toLowerCase())).join(' and ')}`, line: 'It stays in your plan; start it again once you have it.',
      when: s => !!s.lacks, visual: { icon: 'fl-toolbox' }, next: 'Close' });
  }
  if (env.resume === 'readings') { readingsPages(t, env, page, A, skip); pages.push(...resultPages(t, env)); return pages; }

  // 2. a test that only reads: one page to say what it does, then it reads, then the result
  if (kind === 'read') {
    page({ id: 'read', title: t.title, line: t.controllers && t.controllers.includes('haas') ? 'OtterCNC reads what the Haas reports; nothing moves and nothing is sent to it.' : 'OtterCNC asks the controller for its settings; nothing moves and nothing is changed.',
      visual: { icon: 'fl-settings' }, action: { kind: 'confirm', ok: 'Read settings' } });
    for (const s of setup) if (s.check && s.check.kind === 'auto' && !MACHINE_CHECKS.has(s.check.id)) waitPage(s, t, page, A, skip, env);
    page({ id: 'run', title: 'Reading the settings', line: 'This takes a few seconds.', visual: { icon: 'fl-settings' }, later: skip, approves: true,
      action: { kind: 'run', working: 'Connecting…', done: 'Read.', doneMs: 500, run: ctx => A.run(ctx), onCancel: ctx => A.cancelRun(ctx) } });
    pages.push(...resultPages(t, env));
    return pages;
  }
  // 3. the machine: one approval before anything moves, then the wizard connects and homes it
  if (moves) {
    page({ id: 'bed', title: 'Is the bed clear?', line: tw.tripped ? 'OtterCNC re-arms and homes the machine next: take clamps and tools off the bed and keep a hand near STOP.'
      : 'The machine moves next: take clamps and tools off the bed and keep a hand near STOP.', visual: { icon: 'fl-shield-checkmark' },
      action: { kind: 'confirm', ok: 'Bed is clear', key: 'bed_clear' }, onNext: () => A.allowRearm() });
    page({ id: 'ready', title: needsHome || travel ? 'Homing the machine' : 'Getting the machine ready', line: 'Stay clear of the machine until it stops.', visual: { icon: 'fl-arrow-move' }, later: skip, moves: true,
      action: { kind: 'run', working: 'Connecting…', done: 'Ready.', doneMs: 600, stoppedText: 'Stopped. Try again re-arms and homes it.', run: ctx => A.ready(ctx, { home: true, travel }), onCancel: ctx => A.stopMotion(ctx) } });
  }

  // 4. setup, one step per page, in the definition's order
  let moved = false;
  const pathSteps = setup.filter(s => s.check && PATH_CHECKS.has(s.check.id));
  for (const s of setup) {
    const c = s.check;
    if (c && (MACHINE_CHECKS.has(c.id) || c.id === 'keep_out')) continue;         // the wizard does these and the server checks them
    if (c && PATH_CHECKS.has(c.id)) continue;                                       // asked once, right before the run
    if (s.illustration === 'dial.approach' || s.illustration === 'gauge.approach') continue;   // the wizard moved the pin; the clamp page confirms it
    if (s.illustration === 'machine.travel_ends') { travelPages(t, env, page, A, skip, s); continue; }
    if (!moved && spotNeeded && (SPOT_PAGES.test(s.illustration))) { movePage(t, env, page, A, skip); moved = true; }
    if (c && c.kind === 'auto') { waitPage(s, t, page, A, skip, env); continue; }
    if (c && c.kind === 'measure') {
      page({ id: `s${s.i}`, title: measureTitle(s), line: up(firstSentence(c.lesson || 'Type what you measured.').replace(/[.!?]?$/, '.')),
        visual: { icon: 'fl-ruler' }, body: { type: 'field', key: `m${s.i}`, unit: c.unit || '', number: true, min: c.threshold && c.op === 'between' ? c.threshold[0] : undefined, max: c.threshold && c.op === 'between' ? c.threshold[1] : undefined, placeholder: '' },
        confirms: [{ item: s.i, valueKey: `m${s.i}` }] });
      continue;
    }
    const w = wordsFor(s, t);
    const attach = SPOT_PAGES.test(s.illustration);
    const spot = attach ? testSpot(t, env) : null;
    page({ id: `s${s.i}`, title: attach ? attachTitle(s) : w.title, line: attach ? attachLine(s, t) : w.line,
      visual: attach && spot && spot.mark ? { view: attachView({ tip: spot.at, mark: spot.mark, along: spot.along }) } : { icon: w.icon },
      action: { kind: 'confirm', ok: attach ? attachOk(s) : w.ok }, confirms: [{ item: s.i }].concat(attach ? approachSteps(setup) : []) });
    if (s.illustration === 'machine.clear_25' && !moved) { movePage(t, env, page, A, skip); moved = true; }
  }

  // 5. the run
  if (kind === 'probe') {   // the tool over the plate or the sensor: the wizard moves it there where it knows the spot
    const spot = testSpot(t, env);
    const where = t.id === 'tool-length-sensor' ? 'the tool-length sensor' : 'the plate';
    if (spot) movePage(t, env, page, A, skip);
    else page({ id: 'over', title: `Jog the tool over ${where}`, line: `In Control, about ${PROBE_START_ABOVE} mm above it; the test probes straight down from there.`,
      visual: { icon: 'fl-target' }, action: { kind: 'confirm', ok: 'It is there' } });
  }
  const runsOnMachine = kind === 'suite' || kind === 'gauge' || kind === 'observe' || kind === 'probe';
  if (runsOnMachine) {
    page({ id: 'start', title: t.moves ? 'Is the path clear?' : 'Ready to start', line: t.moves ? `${moveWords(t)} keep hands off the machine until it stops.`
      : 'The test asks you for each step as it goes; nothing moves.', visual: { icon: t.moves ? 'fl-shield-checkmark' : 'fl-pulse' },
      action: { kind: 'confirm', ok: 'Start the test', key: 'approved' }, confirms: pathSteps.map(s => ({ item: s.i })) });
    const seesDial = setup.some(s => s.check && (s.check.id === 'dial_lock' || s.check.id === 'gauge_readable'));
    page({ id: 'run', title: `Running: ${t.title}`, line: t.moves ? 'Stay clear; Esc or Cancel stops the machine at once.' : 'Follow each step as it shows here.',
      visual: seesDial ? { camera: el => cameraView(el) } : { icon: 'fl-pulse' }, later: skip, moves: true, approves: true,
      action: { kind: 'run', working: 'Starting…', done: 'Finished.', doneMs: 600, stoppedText: 'Stopped. Nothing was saved; Try again runs it from the start.', run: ctx => A.run(ctx), onCancel: ctx => A.cancelRun(ctx) } });
    pages.push(...resultPages(t, env));
    return pages;
  }
  if (kind === 'job') {
    if (pathSteps.length) page({ id: 'path', title: 'Is the cut area clear?', line: 'Clamps outside the area the test cuts, nothing in the machine\'s path.', visual: { icon: 'fl-shield-checkmark' },
      action: { kind: 'confirm', ok: 'Clear' }, confirms: pathSteps.map(s => ({ item: s.i })) });
    page({ id: 'write', title: 'Writing the test job', line: 'OtterCNC writes the job; nothing moves here.', visual: { icon: 'fl-clipboard-task' }, later: skip, approves: true,
      action: { kind: 'run', working: 'Writing the job…', done: 'The job is written.', doneMs: 600, run: ctx => A.run(ctx) } });
    page({ id: 'cut', title: 'Cut it in Control', line: 'Air cut it first, then cut it; open this test again to enter what the cut shows.', visual: { icon: 'fl-wrench' },
      next: 'Open in Control', noBack: true, action: { kind: 'confirm', ok: 'Open in Control', key: 'to_control' } });
    return pages;
  }
  // form: you do the work at the machine and type the readings
  if (pathSteps.length) page({ id: 'path', title: 'Is the path clear?', line: 'Nothing on the table where you work, the machine still.', visual: { icon: 'fl-shield-checkmark' },
    action: { kind: 'confirm', ok: 'Clear' }, confirms: pathSteps.map(s => ({ item: s.i })) });
  if (!travel) readingsPages(t, env, page, A, skip);
  pages.push(...resultPages(t, env));
  return pages;
}

function article(label) {
  const l = /^[A-Z][a-z]/.test(label) ? label[0].toLowerCase() + label.slice(1) : label;   // "Force gauge" -> "a force gauge"; "USB camera" stays
  if (/(protection|s)$/i.test(shortLabel(l))) return l;                                    // mass or plural: "ear protection", "clamps"
  return /^(usb|one|uni)/i.test(l) ? `a ${l}` : /^[aeiou]/i.test(l) ? `an ${l}` : `a ${l}`;
}
function shortLabel(l) { return String(l).replace(/\s*\(.*\)\s*$/, ''); }
function measureTitle(s) { return /thickness/i.test(s.text) ? 'How thick is the plate?' : up(s.text.split(';')[0]); }
function attachTitle(s) {
  if (/^gauge\.mount/.test(s.illustration)) return 'Clamp the force gauge here';
  if (/^block\./.test(s.illustration)) return 'Put the 1-2-3 block here';
  return 'Clamp the dial here';
}
function attachLine(s, t) {
  const x = /\.x$/.test(s.illustration) || /-x$/.test(t.id) || t.id === 'deflection-tool';
  const side = x ? 'to the right of the pin' : 'in front of the pin';
  if (/^gauge\.mount/.test(s.illustration)) return `On the table ${side}, its tip lightly touching the pin and its body out of the machine's path.`;
  if (/^block\./.test(s.illustration)) return `Between the pin and the dial tip, its 1 in side along ${x ? 'X' : 'Y'} and square.`;
  if (s.illustration === 'dial.on_bit') return 'Base on the table, the dial tip on the bit shank 5 mm above the flutes, along X.';
  return /^scale-/.test(t.id) ? `Base on the table ${side}, its tip 1 mm past where the block goes and out of the machine's path.`
    : `Base on the table ${side}, its tip about 1 mm from the pin and out of the machine's path.`;
}
function attachOk(s) { return /^block\./.test(s.illustration) ? 'In place' : 'Clamped'; }
/** the "jog to about 1 mm from the tip" steps: the wizard moved the pin there, the clamp page is where the person says so */
function approachSteps(setup) { return setup.filter(s => s.illustration === 'dial.approach' || s.illustration === 'gauge.approach').map(s => ({ item: s.i })); }
function moveWords(t) {
  if (/^lost-motion|^scale-[xy]/.test(t.id)) return 'The pin moves a few millimetres into the dial and back;';
  if (/^stiffness/.test(t.id)) return 'The pin pushes into the gauge up to 50 N;';
  if (t.id === 'surface-map') return 'The tool probes a grid of points on the plate;';
  if (PROBE_TESTS.test(t.id)) return 'The tool probes straight down, slowly, several times;';
  if (t.id === 'motion-timing') return 'The axes move fast around this spot;';
  return 'The machine moves for this test;';
}

function movePage(t, env, page, A, skip) {
  const spot = testSpot(t, env);
  const simLine = spot.probe ? `In the simulator the ${t.id === 'tool-length-sensor' ? 'sensor' : 'plate'} is already on the table; the tool goes ${PROBE_START_ABOVE} mm above it.`
    : spot.gauge ? 'In the simulator the gauge is already on the table; the pin goes just short of its tip.'
      : 'In the simulator the dial is already on the table; the pin goes 1 mm from its tip.';
  page({ id: 'move', title: 'Moving to the test spot', line: spot.sim ? simLine : 'Stay clear of the machine until it stops.',
    visual: { icon: 'fl-arrow-move' }, later: skip, moves: true,
    action: { kind: 'run', working: 'Moving to the test spot…', done: 'At the test spot.', doneMs: 600, stoppedText: 'Stopped. Try again re-arms the machine and moves again.',
      run: ctx => A.moveTo(ctx, spot.at), onCancel: ctx => A.stopMotion(ctx) } });
}

function waitPage(s, t, page, A, skip, env = {}) {
  const c = s.check;
  const base = { id: `s${s.i}`, later: skip };
  if (c.id === 'dial_lock' || c.id === 'gauge_readable') {
    const dial = c.id === 'dial_lock';
    const noSimGauge = !dial && env.hint && !t.sim_ok;   // a simulator with no model of the gauge (sim.SimGauge) has no display to read
    page({ ...base, title: dial ? 'Point the camera at the dial' : 'Point the camera at the gauge display', line: dial ? 'The whole dial face in the picture; this page goes on once OtterCNC reads the needle.'
      : 'The whole display in the picture; this page goes on once OtterCNC reads the number.',
    visual: { camera: el => cameraView(el) },
    action: { kind: 'wait', waiting: dial ? 'Looking for the dial…' : 'Looking for the display…', met: dial ? 'OtterCNC reads the dial.' : 'OtterCNC reads the display.',
      timeoutMs: noSimGauge ? 8000 : 120000, timeoutText: noSimGauge ? 'The simulator has no force gauge display to read: this test needs the real gauge, so skip it here.' : dial ? 'OtterCNC cannot read the dial yet: aim the camera square at its face, light it evenly, then Try again.' : 'OtterCNC cannot read the display yet: aim the camera at it, then Try again.',
      watch: (ctx, push) => A.watch(ctx, push, c, { lock: dial ? '/api/dial/lock' : noSimGauge ? null : '/api/gauge/lock' }), until: r => r.ok } });
    return;
  }
  if (c.observe === 'mic_peak') {
    page({ ...base, title: 'Checking the microphone level', line: 'With the router at its fastest speed the level stays below 90 %; this page goes on by itself.',
      visual: { reading: { unit: '%', label: 'Microphone peak', digits: 0 } },
      action: { kind: 'wait', waiting: 'Listening…', met: 'The microphone does not clip.', timeoutMs: 90000, timeoutText: 'The microphone still clips: turn its gain down, then Try again.',
        watch: (ctx, push) => A.watch(ctx, push, c, { scale: 100 }), until: r => r.ok } });
    return;
  }
  const words = {
    work_zero: ['Set work zero', `${s.text.replace(/^Work zero/, 'In Control, zero')}; this page goes on once it is set.`, 'fl-target'],
    probe_configured: ['Is the probe wired?', 'The probe input on the controller; this page goes on once OtterCNC sees it.', 'fl-target'],
    haas_answering: ['Reaching the Haas', 'OtterCNC reads it over the network; this page goes on once it answers.', 'fl-globe'],
    haas_cutting: ['Run one of your programs', 'Run a program OtterCNC wrote as you normally would; this page goes on once it has seen it cut.', 'fl-pulse'],
  }[c.id] || [up(s.text), 'This page goes on by itself once OtterCNC sees it.', 'fl-checkmark'];
  const slow = c.id === 'work_zero' || c.id === 'haas_cutting';
  page({ ...base, title: words[0], line: words[1], visual: { icon: words[2] },
    action: { kind: 'wait', waiting: 'Waiting…', met: 'Done.', timeoutMs: slow ? 600000 : 60000,
      timeoutText: c.id === 'work_zero' ? 'Work zero is not set yet: set X, Y and Z in Control, then Try again.' : `Not seen yet: ${firstSentence(c.lesson || s.text)}`, watch: (ctx, push) => A.watch(ctx, push, c, {}), until: r => r.ok } });
}

/** the configured travel per axis (env.travel from the profile: the controller's $130-$132 once read,
 *  or the machine's own profile); mm null when only a typical value is known. An axis the machine
 *  does not have (no value at all) is left out. */
function travelAxes(env) {
  const tr = env.travel || {};
  return [['x', 'X', 'left'], ['y', 'Y', 'front'], ['z', 'Z', 'bottom']].filter(([a]) => tr[a] !== undefined && tr[a] !== null)
    .map(([a, A, word]) => ({ a, A, word, mm: tr[a].mm || null, from: tr[a].from || 'the machine profile' }));
}
const mmWords = v => `${Math.round(v * 10) / 10} mm`;

/** the travel check (verify, not measure): each axis drives slowly to short_mm short of its configured
 *  end and the person says how it went. Stepping on toward the hard stop is offered only after "It has
 *  more room than this"; after a touch the travel is set short of where it got only once the person
 *  says so, and nothing drives that axis further. */
function travelPages(t, env, page, A, skip, s) {
  const V = { ...TRAVEL_VERIFY, ...((t.form && t.form.verify) || {}) };
  const SAW = 'what the machine did at the end of its travel is what the person at the machine saw';
  for (const { a, A: A1, word, mm, from } of travelAxes(env)) {
    const feed = a === 'z' ? V.feed_z : V.feed_xy;
    const chk = `chk_${a}`, stop = st => !!st[`stop_${a}`], reach = st => st[`reach_${a}`];
    const setTo = st => Math.max(0, Math.floor(reach(st) - V.margin_mm));
    if (a === 'z') page({ id: 'bitout', title: 'Take the bit out of the collet', line: 'Z goes down near the bottom of its travel next, so nothing may hang below the collet.', visual: { icon: 'fl-wrench' }, action: { kind: 'confirm', ok: 'Collet is empty' } });
    page({ id: `go-${a}`, title: `Moving ${A1} to ${V.short_mm} mm short of its end`,
      line: `It moves slowly toward the end of its ${mmWords(mm)} of travel (from ${from}). Press STOP if it is about to touch anything.`,
      visual: { icon: 'fl-arrow-move' }, later: skip, moves: true,
      action: { kind: 'run', working: `Moving ${A1} toward its ${word} end…`, done: `${V.short_mm} mm short of the end.`, doneMs: 500,
        stoppedText: `Stopped where it is. Try again moves nothing: it asks what happened.`,
        run: ctx => A.verifyEnd(ctx, A1, mm, V), onCancel: ctx => A.stopAt(ctx, A1) } });
    page({ id: `chk-${a}`, measured: true, human: SAW,
      title: st => (stop(st) ? `You stopped ${A1} ${mmWords(reach(st))} from home` : 'Did it get there without touching anything?'),
      line: st => (stop(st) ? 'Stopping it was the safe call; this axis does not drive again, and the machine re-arms and homes before the next move.' : `${A1} is ${mmWords(reach(st) ?? mm - V.short_mm)} from home, ${V.short_mm} mm short of where it is meant to end.`),
      visual: { icon: 'fl-target' },
      body: { type: 'choice', key: chk, options: st => (stop(st)
        ? [{ value: 'touched', title: 'It touched or nearly did' }, { value: 'other', title: `Something else: leave ${A1} unchecked` }]
        : [{ value: 'clear', title: 'Yes, clear' }, { value: 'touched', title: 'It touched or nearly did' }, { value: 'more', title: 'It has more room than this' }]) },
      onNext: () => A.allowRearm() });
    page({ id: `hit-${a}`, when: st => st[chk] === 'touched', human: 'changing the machine\'s travel is the person\'s call',
      title: st => (stop(st) ? 'STOP was the right move' : `Then ${A1} ends sooner than its settings say`),
      line: st => `${A1} got ${mmWords(reach(st))} from home, so its travel can be set ${V.margin_mm} mm short of that; nothing drives it further either way.`,
      visual: { icon: 'fl-shield-checkmark' },
      body: { type: 'choice', key: `set_${a}`, options: st => [
        { value: 'set', title: `Set ${A1} travel to ${setTo(st)} mm`, sub: `${V.margin_mm} mm short of where it got` },
        { value: 'keep', title: `Keep ${mmWords(mm)}`, sub: 'The touch is still recorded with the test' }] } });
    const step = d => ({ label: `${Math.abs(d) < 1 ? d.toFixed(1).replace('-', '') : Math.abs(d)} mm ${d < 0 ? 'closer' : 'back'}`, run: ctx => A.nudge(ctx, A1, d) });
    page({ id: `end-${a}`, when: st => st[chk] === 'more', title: `Step ${A1} on to its end (optional)`, line: 'Step until it is just short of the hard stop; OtterCNC keeps where it stops.',
      visual: { reading: { unit: 'mm', label: `${A1} position`, digits: 2, key: `pos_${a}` } },
      body: { type: 'actions', buttons: [step(-5), step(-1), step(-0.1), step(1)] }, next: 'At the end', moves: true,
      later: { label: 'Skip stepping', set: { [`nostep_${a}`]: true } } });
  }
  page({ id: 'save', title: 'Saving the travel', line: 'Z goes back to the top first.', visual: { icon: 'fl-arrow-move' }, later: skip, moves: true, approves: true,
    action: { kind: 'run', working: 'Raising Z…', done: 'Saved.', doneMs: 500, run: ctx => A.travelSubmit(ctx, s.i), onCancel: ctx => A.stopMotion(ctx) } });
}

/** a form test's readings: one per page (a number, a choice of rows, or a list typed one row per line) */
function readingsPages(t, env, page, A, skip) {
  const f = t.form || { fields: [] };
  f.fields.forEach((fl, i) => {
    const id = `r-${fl.key}`, key = `f_${fl.key}`;
    const line = i === 0 && f.intro ? firstSentence(f.intro) : fl.unit ? `In ${unitWords(fl.unit)}.` : 'As you read it.';
    if (fl.kind === 'choice') page({ id, title: fl.label, line, measured: true, body: { type: 'choice', key, options: fl.options.map(o => ({ value: o, title: o.toUpperCase() })) } });
    else if (fl.kind === 'list' || fl.kind === 'rows') page({ id, title: fl.label, measured: true, line: fl.kind === 'rows' ? `One reading per line: ${fl.columns.join(', ')}.` : `Numbers in ${unitWords(fl.unit || 'mm')}, separated by spaces.`,
      body: { type: 'field', key, multiline: true, placeholder: fl.kind === 'rows' ? fl.columns.join('  ') : '0.02 0.03 0.01', optional: (fl.min ?? 1) === 0,
        minItems: fl.min || 0, itemWord: fl.kind === 'rows' ? 'rows' : 'numbers' } });
    else page({ id, title: fl.label, line, measured: true, visual: { icon: 'fl-ruler' }, body: { type: 'field', key, unit: fl.unit || '', number: true, placeholder: fl.default != null ? String(fl.default) : '' } });
  });
  page({ id: 'submit', title: 'Working it out', line: 'OtterCNC turns your readings into values for the profile.', visual: { icon: 'fl-pulse' }, later: skip, approves: true,
    action: { kind: 'run', working: 'Working it out…', done: 'Done.', doneMs: 500, run: ctx => A.submitForm(ctx) } });
}

const SAVE_IS_THE_PERSONS = 'saving a test result to the machine profile (or not) is the person\'s call: they press it in OtterCNC';
function resultPages(t, env) {
  // the simulator's numbers are its own settings read back: shown, never kept as this machine's
  if (env && env.hint) return [{ id: 'result', title: 'Practice run finished', line: 'These numbers come from the simulator, not your machine, so nothing is saved.', when: s => !s.skipped && !s.lacks && !!s.rows && s.rows.length > 0,
    visual: { icon: 'fl-checkmark-circle-filled' }, next: 'Done', noBack: true, human: SAVE_IS_THE_PERSONS, body: { type: 'review', rows: s => s.rows || [] }, onNext: s => { s.reject = true; } },
  { id: 'same', title: 'Practice run finished', line: 'This ran on the simulator, so nothing is saved.', when: s => !s.skipped && !s.lacks && !!s.rows && s.rows.length === 0,
    visual: { icon: 'fl-checkmark-circle-filled' }, next: 'Done', noBack: true, human: SAVE_IS_THE_PERSONS, onNext: s => { s.reject = true; } }];
  return [{ id: 'result', title: 'Here is what OtterCNC measured', line: 'Save it to the machine\'s profile; plans use it from now on.', when: s => !s.skipped && !s.lacks && !!s.rows && s.rows.length > 0,
    visual: { icon: 'fl-checkmark-circle-filled' }, next: 'Save', noBack: true, human: SAVE_IS_THE_PERSONS, body: { type: 'review', rows: s => s.rows || [] }, later: { label: 'Don\'t Save', set: { reject: true } } },
  { id: 'same', title: 'Nothing changed', line: 'The machine matches its profile. The test is marked done.', when: s => !s.skipped && !s.lacks && !!s.rows && s.rows.length === 0,
    visual: { icon: 'fl-checkmark-circle-filled' }, next: 'Done', noBack: true, human: SAVE_IS_THE_PERSONS }];
}

// ------------------------------------------------------------------ the actions (talk to the server)
export function learnActions(app, mid, t, S) {
  const get = p => app.get(p), post = (p, b = {}) => app.post(p, b);
  const L = p => `/api/learn/${mid}/${p}`;
  const by = () => ((app.settings() || {}).operator || '').trim() || 'the operator';
  const ok = r => { if (!r.ok) throw new Error(r.error || 'OtterCNC did not answer'); return r.data; };
  const twin = async () => ok(await get('/api/twin/state'));

  async function session() {
    if (S.session && !DONE.has(S.session.phase) && S.session.test_id === t.id) return S.session;
    const cur = ok(await get(L('session'))).session;
    if (cur && !DONE.has(cur.phase)) {
      if (cur.test_id === t.id && S.keep) { S.session = cur; return cur; }
      ok(await post(L('session/abort'), { reason: cur.test_id === t.id ? 'started again in the wizard' : `ended to start ${t.id}` }));
    }
    let s = ok(await post(L('session/start'), { test_id: t.id }));
    for (const e of Object.keys(s.equipment || {})) if (!s.equipment[e]) s = ok(await post(L('session/confirm'), { item: e, value: true }));
    S.session = s;
    return s;
  }
  /** what the person confirmed on the pages so far, sent in order with their name (a page's Continue queues it) */
  async function flush() {
    await session();
    while (S.queue.length) {
      const x = S.queue[0];
      const body = { item: x.item, by: by() };
      if ('value' in x) body.value = x.value;
      const s = ok(await post(L('session/confirm'), body));
      S.session = s;
      S.queue.shift();
      const rec = s.steps && s.steps[x.item];
      if (rec && rec.status === 'fail') throw new Error(rec.message || 'that value is outside what the test can use');
    }
  }
  /** setup -> plan check -> approval, on the server's own checks; the reason in words when one fails */
  async function approve(state) {
    await flush(state);
    let s = S.session;
    for (let n = 0; n < 3 && s.phase === 'setup'; n++) s = ok(await post(L('session/step'), {}));
    if (s.phase === 'setup') {
      const bad = s.steps.map((x, i) => ({ ...x, i })).find(x => x.status !== 'pass');
      throw new Error(bad ? `${t.setup[bad.i].text}: ${bad.message || 'not done yet'}` : 'a setup step is not done yet');
    }
    if (s.phase === 'sim') s = ok(await post(L('session/step'), {}));
    if (s.phase === 'sim') throw new Error(s.sim && s.sim.error ? s.sim.error : 'the plan check did not pass');
    if (s.phase === 'approval') s = ok(await post(L('session/approve'), { by: by() }));
    S.session = s;
    return s;
  }

  async function ensureMachine(ctx, { home = true, rehome = false } = {}) {
    let tw = await twin();
    if (!tw.connected) {
      ctx.say('Connecting…');
      ok(await post('/api/connect', {}));
      for (let i = 0; i < 40 && !(tw = await twin()).connected; i++) await sleep(250, ctx.signal);
      if (!tw.connected) throw new Error('the machine does not answer: check its cable and power');
    }
    if (tw.tripped) {
      if (!S.rearm) throw new Error('the machine is stopped (STOP): press Back, then say the bed is clear to re-arm it');
      ctx.say('Re-arming…');
      ok(await post('/api/rearm', {}));
      S.rearm = false;
      for (let i = 0; i < 40 && (tw = await twin()).tripped; i++) await sleep(250, ctx.signal);
    }
    if (home && (rehome || !tw.homed || tw.state === 'Alarm')) {
      ctx.say('Homing… stay clear.');
      ok(await post('/api/home', {}));
      if (rehome) await sleep(600, ctx.signal);   // the homing cycle has started before it reads as homed again
      for (let i = 0; i < 240 && !((tw = await twin()).homed && tw.state === 'Idle'); i++) await sleep(250, ctx.signal);
      if (!tw.homed) throw new Error('homing did not finish: check the limit switches, then Try again');
    }
    return tw;
  }
  async function waitStill(ctx, pid) {
    const t0 = Date.now();
    for (;;) {
      await sleep(200, ctx.signal);
      const tw = await twin();
      if (tw.tripped) throw new Error(`the machine stopped (${tw.tripped})`);
      if (!tw.motion && tw.state === 'Idle' && (!pid || (tw.last_motion && tw.last_motion.plan_id === pid))) {
        if (pid && tw.last_motion.state !== 'done') throw new Error(tw.last_motion.error || `the move ${tw.last_motion.state}`);
        return tw;
      }
      if (Date.now() - t0 > 180000) throw new Error('the move did not finish in 3 minutes');
    }
  }
  async function moveTo(ctx, at, feeds = {}) {
    const tw = await ensureMachine(ctx);
    const target = { x: at[0], y: at[1], z: at[2] };
    if (tw.mpos && Math.hypot(at[0] - tw.mpos[0], at[1] - tw.mpos[1], at[2] - tw.mpos[2]) < 0.01) return tw;
    ctx.say('Planning the move…');
    const plan = ok(await post('/api/move/plan', { target, frame: 'machine', ...feeds }));
    if (!plan.ok || !plan.plan_id) throw new Error((plan.why || [])[0] || 'the move was refused');
    ctx.say(`Moving… about ${Math.max(1, Math.round(plan.est_s || 1))} s.`);
    ok(await post('/api/move/run', { plan_id: plan.plan_id }));
    return waitStill(ctx, plan.plan_id);
  }
  return {
    session, flush, approve,
    queue(list, state) {
      for (const x of list) {
        S.queue = S.queue.filter(q => q.item !== x.item);   // Back and Continue again: the latest answer counts
        S.queue.push(x.valueKey ? { item: x.item, value: state[x.valueKey] } : { item: x.item });
      }
    },
    saveHave(ids) {
      const eq = [...new Set([...((app.settings() || {}).equipment || []), ...ids])];
      return app.saveSettings({ equipment: eq });
    },
    allowRearm() { S.rearm = true; },
    async ready(ctx, { travel }) {
      await session();
      // the travel check homes even when the machine is homed: every distance it drives is from a fresh home
      await ensureMachine(ctx, { home: true, rehome: travel });
    },
    moveTo,
    stopMotion: () => { S.rearm = true; post('/api/motion/abort', {}); },
    /** drive A1 to short_mm short of its configured end (machine coordinates: home 0, the end -travel),
     *  never past OtterCNC's own box; a STOP on the way records where it got and the page goes on to ask why */
    async verifyEnd(ctx, A1, travelMm, V) {
      const a = A1.toLowerCase(), i = 'XYZ'.indexOf(A1);
      if (S.stopAt[A1] != null) {   // stopped on the last try: this axis does not drive again
        ctx.set({ [`stop_${a}`]: true, [`reach_${a}`]: +Math.abs(S.stopAt[A1]).toFixed(1) });
        return;
      }
      const tw = await ensureMachine(ctx);
      const at = tw.mpos.slice();
      at[i] = Math.max(-travelMm + V.short_mm, tw.box[a][0]);
      ctx.set({ [`stop_${a}`]: false });
      let done;
      try {
        done = await moveTo(ctx, at, { feed: V.feed_xy, feed_z: V.feed_z });
      } catch (e) {
        const now = await twin().catch(() => null);
        if (!now || !now.tripped || !now.mpos) throw e;
        S.stopAt[A1] = now.mpos[i];   // STOP (the button, the machine's own): where it got, and nothing more
        S.rearm = true;
        ctx.set({ [`stop_${a}`]: true, [`reach_${a}`]: +Math.abs(now.mpos[i]).toFixed(1) });
        return;
      }
      S.pos[A1] = done.mpos[i];
      ctx.set({ [`pos_${a}`]: +done.mpos[i].toFixed(3), [`reach_${a}`]: +Math.abs(done.mpos[i]).toFixed(1) });
    },
    /** Esc or Cancel while an axis drives: STOP, then keep where it stopped so Try Again moves nothing */
    async stopAt(ctx, A1) {
      S.rearm = true;
      await post('/api/motion/abort', {});
      let tw = null;
      for (let n = 0; n < 20; n++) { tw = await twin().catch(() => null); if (tw && !tw.motion) break; await sleep(150); }
      if (tw && tw.mpos) S.stopAt[A1] = tw.mpos['XYZ'.indexOf(A1)];
    },
    async nudge(ctx, A1, d) {
      const r = await post('/api/move/step', { axis: A1, dist: d });
      ok(r);
      const tw = await waitStill(ctx);
      S.pos[A1] = tw.mpos['XYZ'.indexOf(A1)];
      ctx.set({ [`pos_${A1.toLowerCase()}`]: +S.pos[A1].toFixed(3) });
    },
    async travelSubmit(ctx, stepIndex) {
      const st = ctx.state, form = {};
      for (const A1 of 'XYZ') {
        const a = A1.toLowerCase(), c = st[`chk_${a}`];
        const at = S.stopAt[A1] != null ? S.stopAt[A1] : S.pos[A1];
        if (!c || c === 'other' || at == null) continue;
        form[`${a}_check`] = c === 'more' && st[`nostep_${a}`] ? 'clear' : c;
        form[`${a}_min`] = +at.toFixed(3);
        if (c === 'touched' && st[`set_${a}`] === 'set') form[`${a}_travel`] = Math.max(0, Math.floor(Math.abs(at) - (t.form && t.form.verify ? t.form.verify.margin_mm : TRAVEL_VERIFY.margin_mm)));
      }
      const tw = await ensureMachine(ctx);   // after a STOP: re-armed and homed, as the setup's own check needs
      await moveTo(ctx, [tw.mpos[0], tw.mpos[1], tw.box.z[1]]);
      ctx.say('Saving…');
      S.queue.push({ item: stepIndex });
      await approve(ctx.state);
      await submit(ctx, form);
    },
    async run(ctx) {
      if (t.run !== 'read' && t.run !== 'job') await ensureMachine(ctx, { home: t.setup.some(s => s.check && s.check.id === 'homed') });
      else { await session(); if (t.run === 'read' && !(t.controllers || []).includes('haas')) await ensureMachine(ctx, { home: false }); }
      ctx.say('Checking the setup…');
      await approve(ctx.state);
      ctx.say(t.run === 'read' ? 'Reading…' : t.run === 'job' ? 'Writing the job…' : 'Starting…');
      const r = await post(L('session/run'), { mode: 'real' });
      ok(r);
      S.task = r.data.task;
      let answered = 0;
      for (;;) {
        await sleep(400, ctx.signal);
        const tr = ok(await get(`/api/learn/tasks/${S.task}`));
        if (tr.state !== 'running') {
          S.task = null;
          const res = tr.result || {};
          if (tr.state !== 'done' || res.ok === false) throw new Error((res.run && res.run.error) || (res.session && res.session.error) || tr.error || 'the run gave no result');
          S.session = res.session || ok(await get(L('session'))).session;
          break;
        }
        ctx.say(stageWords(tr));
        const bs = await get('/api/status');
        const p = bs.ok ? bs.data.prompt : null;
        if (p && p.since !== answered) {
          const since = p.since;
          ctx.prompt({ text: p.text, field: p.field, unit: p.unit, answer: v => { answered = since; ctx.prompt(null); post('/api/prompt', { value: p.field ? Number(String(v).replace(',', '.')) : null }); } });
        } else if (!p) ctx.prompt(null);
      }
      ctx.prompt(null);
      if (t.run === 'job') return;
      setRows(ctx);
    },
    async cancelRun() {
      if (S.task) await post(`/api/learn/tasks/${S.task}/cancel`, {});
      else post('/api/motion/abort', {});
      S.rearm = true;
    },
    async submitForm(ctx) {
      await approve(ctx.state);
      const form = {};
      for (const fl of (t.form || { fields: [] }).fields) if (ctx.state[`f_${fl.key}`] != null) form[fl.key] = ctx.state[`f_${fl.key}`];
      await submit(ctx, form);
    },
    watch(ctx, push, c, { lock = null, scale = 1 }) {
      let live = true, n = 0;
      (async () => {
        await session();
        while (live) {
          if (lock && n % 3 === 0) await post(lock, {});
          n++;
          const r = await get(L('observations'));
          if (!live) return;
          const o = r.ok ? r.data.observations || {} : {};
          const why = (o._missing || {})[c.observe];
          if (why) { push(new Error(why)); return; }
          const v = o[c.observe];
          push({ ok: meets(c, v), value: typeof v === 'number' ? v * scale : null });
          await sleep(lock ? 700 : 500);
        }
      })().catch(e => { if (live) push(e instanceof Error ? e : new Error(String(e))); });
      return () => { live = false; };
    },
  };
  async function submit(ctx, form) {
    const r = await post(L('session/submit'), { form, by: by() });
    const s = ok(r);
    S.session = s;
    if (s.phase !== 'review') throw new Error(s.error || 'the readings did not give a result');
    setRows(ctx);
  }
  function setRows(ctx) {
    const s = S.session;
    if (!s || s.phase !== 'review') throw new Error((s && s.error) || 'the run gave no result');
    ctx.set({ rows: changedRows(s.proposals) });
  }
}

function stageWords(tr) {
  const left = tr.eta_s != null && tr.eta_s > 5 ? `, about ${tr.eta_s >= 90 ? `${Math.round(tr.eta_s / 60)} min` : `${Math.round(tr.eta_s)} s`} left` : '';
  const st = String(tr.stage || tr.msg || 'working').replace(/ - waiting for you:.*$/, '');
  return `${up(st)}${left}.`;
}

/** the configured travel per axis from the profile: a value with real evidence (the controller's $130-$132,
 *  the machine's own profile, a control's read), or mm null when only a typical value is there */
export function travelKnown(prof) {
  const out = {};
  for (const a of 'xyz') {
    const p = ((prof && prof.params) || {})[`travel_${a}_mm`];
    if (!p || p.value == null) continue;
    const typical = p.confidence === 'default' || p.source === 'template';
    out[a] = { mm: typical ? null : p.value, from: /controller[- ]settings|controller \$\$/.test(String(p.source || '')) ? 'the controller\'s settings' : 'the machine profile' };
  }
  return out;
}

// ------------------------------------------------------------------ opening a test
/** Open a test as a setup flow over the app. Resolves when it closes or finishes. */
export async function openLearnTest(app, mid, testId, { onEnd } = {}) {
  const pr = await app.get(`/api/learn/${mid}/profile`);
  if (!pr.ok) throw new Error(pr.error);
  const ctl = encodeURIComponent(pr.data.controller || '');
  const [cat, ses, ob, tw, pg] = await Promise.all([app.get(`/api/learn/catalog?kind=${pr.data.kind}&controller=${ctl}&machine=${mid}`), app.get(`/api/learn/${mid}/session`),
    app.get(`/api/learn/${mid}/observations`), app.get('/api/twin/state'), app.get(`/api/learn/${mid}/state`)]);
  const t = cat.ok ? cat.data.tests.find(x => x.id === testId) : null;
  if (!t) throw new Error(`no test ${testId} for this machine`);
  const cur = ses.ok ? ses.data.session : null;
  const open = cur && !DONE.has(cur.phase) ? cur : null;
  const S = { session: null, queue: [], pos: {}, stopAt: {}, task: null, rearm: false, keep: false };
  let resume = '';
  if (open && open.test_id === testId && open.phase === 'review') { resume = 'review'; S.keep = true; S.session = open; }
  else if (open && open.test_id === testId && (open.jobs || []).length) { resume = 'readings'; S.keep = true; S.session = open; }
  const blockedIds = pg.ok && pg.data.tests[testId] ? pg.data.tests[testId].blocked_by || [] : [];
  const title = id => ((cat.data.tests.find(x => x.id === id) || {}).title || keyWords(id));
  const blocked = blockedIds.length ? (blockedIds.some(b => /^probe/.test(b)) ? 'It needs a probe, and probing is off in this version of OtterCNC.' : `It runs after ${blockedIds.map(title).join(' and ')}: run that first.`) : '';
  const twin = tw.ok ? tw.data : {};
  const env = {
    owned: new Set([...((app.settings() || {}).equipment || [])]), twin, box: twin.box || null, hint: ob.ok ? ob.data.sim : null,
    probe: !!(ob.ok && (ob.data.observations || {}).probe_configured),
    blocked, other: open && open.test_id !== testId ? title(open.test_id) : '', resume, travel: travelKnown(pr.data),
  };
  env.act = learnActions(app, mid, t, S);
  const steps = learnPages(t, env);
  const state = resume === 'review' ? { rows: changedRows(open.proposals) } : {};
  const flow = {
    id: `learn-${testId}`, title: t.title, state, steps,
    onDone: st => finish(st), onClose: st => closeIt(st),
  };
  async function finish(st) {
    const L = p => `/api/learn/${mid}/${p}`;
    if (st.to_control) {
      const jobs = (S.session && S.session.jobs) || [];
      if (jobs[0]) { const r = await app.post('/api/job/load', { id: jobs[0].id }); if (r.ok) app.setWs('control'); else app.refuse('load the test job', r.error); }
    } else if (st.skipped || st.lacks || st.blockedEnd) {
      if (S.session && !DONE.has(S.session.phase)) await app.post(L('session/abort'), { reason: st.lacks ? 'equipment missing' : 'skipped in the wizard' });
    } else if (S.session && S.session.phase === 'review') {
      const r = st.reject ? await app.post(L('reject'), { by: ((app.settings() || {}).operator || '').trim() || 'the operator' })
        : await app.post(L('accept'), { ...(st.rows && st.rows.length ? { keys: st.rows.map(x => x.key) } : {}), by: ((app.settings() || {}).operator || '').trim() || 'the operator' });
      if (!r.ok) app.refuse('save the result', r.error);
    }
    if (onEnd) onEnd(st);
  }
  async function closeIt() {
    // a test closed part way: nothing is saved, the session ends (a cutting test waits for its readings)
    const s = S.session;
    if (s && !DONE.has(s.phase) && !(s.jobs || []).length && s.phase !== 'review') await app.post(`/api/learn/${mid}/session/abort`, { reason: 'closed in the wizard' });
    if (onEnd) onEnd(null);
  }
  return runSetup(app, flow);
}
