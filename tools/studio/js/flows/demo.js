// Development only (?setupdemo=1): one flow that shows every page type of the setup assistant
// (js/ui/setup.js) so the frame can be checked against the references (docs/ux/SETUP-FRAME.md).
// Nothing here moves a machine: the "move" and the dial reading are simulated in the page.
// ?setupdemo=fail makes the first move attempt fail, to show the error, Try again and Get help.
import { runSetup } from '../ui/setup.js';

const wait = (ms, signal) => new Promise((res, rej) => {
  const t = setTimeout(res, ms);
  if (signal) signal.addEventListener('abort', () => { clearTimeout(t); rej(new Error('stopped')); }, { once: true });
});

const SHOP = [
  { value: 'dial', title: 'Dial indicator', icon: 'fl-gauge' },
  { value: 'probe', title: 'Touch probe', icon: 'fl-target' },
  { value: 'camera', title: 'Camera', icon: 'fl-camera' },
  { value: 'mic', title: 'Microphone', icon: 'fl-mic' },
  { value: 'calipers', title: 'Calipers', icon: 'fl-ruler' },
  { value: 'micrometer', title: 'Micrometer', icon: 'fl-scan' },
  { value: 'setter', title: 'Tool setter', icon: 'fl-pin' },
  { value: 'none', title: 'None of these', icon: 'fl-dismiss', only: true },
];

export function demoFlow(app, mode = '1') {
  let failOnce = mode === 'fail';
  return {
    id: 'demo',
    title: 'Setup assistant demo',
    state: { tools: [] },
    steps: [
      { id: 'welcome', title: 'Welcome to OtterCNC', line: 'Set up the app, your machine and a first test in a few minutes.',
        visual: { image: 'img/ottercnc.png', alt: 'OtterCNC', height: 96 } },
      { id: 'machine', title: 'What kind of machine is it?', line: 'This picks the right model and tests for it.',
        visual: { icon: 'fl-cube' },
        body: { type: 'choice', key: 'machine', options: [
          { value: 'router', title: 'CNC router', sub: 'A gantry over a bed, like a Shapeoko or X-Carve', icon: 'fl-arrow-move' },
          { value: 'mill', title: 'Vertical mill', sub: 'A spindle over a moving table, like a Haas VF or Tormach', icon: 'fl-wrench' },
          { value: 'lathe', title: 'Lathe', sub: 'The part turns and the tool moves', icon: 'fl-settings' },
        ] } },
      { id: 'shop', title: 'What do you have in your shop?', line: 'Choose everything you can use; tests that need something else are hidden.',
        body: { type: 'tiles', key: 'tools', options: SHOP } },
      { id: 'ztravel', title: 'How far does Z travel?', line: 'Jog Z from the top to the bed and type the distance.',
        when: s => s.machine !== 'lathe',
        body: { type: 'field', key: 'z_travel', unit: 'mm', number: true, min: 10, max: 600, placeholder: '95' } },
      { id: 'assistant', title: 'Connect your AI assistant', line: 'Your own Claude can read the machine and ask before anything moves.',
        visual: { icon: 'fl-bot' }, later: { label: 'Set up later', set: { assistant: 'later' } } },
      { id: 'clear', title: 'Is the bed clear?', line: 'Take clamps, tools and hands off the bed; the machine moves next.',
        action: { kind: 'confirm', ok: 'Clear', key: 'bed_clear' } },
      { id: 'move', title: 'Moving to the test start', line: 'Stay clear of the machine until it stops.',
        visual: { icon: 'fl-arrow-move' }, moves: true,
        action: { kind: 'run', working: 'Moving to the test start…', done: 'At the test start.', stoppedText: 'Stopped. The machine is holding where it is.',
          async run(ctx) {
            await wait(2200, ctx.signal);
            if (failOnce) { failOnce = false; throw new Error('the machine did not answer: check the USB cable and power'); }
          } } },
      { id: 'attach', title: 'Clamp the dial here', line: 'Fix the dial to the left rail at the marked point, stem pointing at the spindle.',
        visual: { view: (el, c) => machineView(el, c) },
        action: { kind: 'confirm', ok: 'Clamped' } },
      { id: 'contact', title: 'Bring the dial to the tool', line: 'Jog until the needle moves; this page goes on by itself.',
        when: s => (s.tools || []).includes('dial'),
        visual: { reading: { unit: 'mm', label: 'Dial reading', digits: 3 } },
        action: { kind: 'wait', waiting: 'Waiting for the needle to move…', met: 'Contact.', timeoutMs: 60000,
          timeoutText: 'No contact after a minute. Check the dial is clamped and touching.',
          watch(ctx, push) {
            const t0 = Date.now();
            const iv = setInterval(() => {
              const s = (Date.now() - t0) / 1000;
              push({ value: s < 3 ? (Math.random() - 0.5) * 0.004 : Math.min(0.2, (s - 3) * 0.12) });
            }, 100);
            return () => clearInterval(iv);
          },
          until: r => r.value > 0.05 } },
      { id: 'camera', title: 'Point the camera at the dial', line: 'The whole face should be in the picture and in focus.',
        when: s => (s.tools || []).includes('camera'),
        visual: { camera: el => cameraFeed(el) },
        action: { kind: 'confirm', ok: 'In view' } },
      { id: 'review', title: 'Check your setup', line: 'Change anything that is wrong, then finish.',
        next: 'Finish',
        body: { type: 'review', rows: s => [
          { label: 'Machine', value: { router: 'CNC router', mill: 'Vertical mill', lathe: 'Lathe' }[s.machine], step: 'machine' },
          { label: 'In your shop', value: (s.tools || []).map(v => SHOP.find(o => o.value === v).title).join(', '), step: 'shop' },
          { label: 'Z travel', value: s.z_travel != null ? `${s.z_travel} mm` : null, step: 'ztravel' },
          { label: 'AI assistant', value: s.assistant === 'later' ? 'Later' : 'Now' },
        ] } },
    ],
    onDone: () => import('../ui/overlay.js').then(o => o.toast('Setup demo finished.', 'ok')),
  };
}

export function openSetupDemo(app, mode) {
  return runSetup(app, demoFlow(app, mode));
}

// ---------------------------------------------------------------- visual slots for the demo
/** the real camera endpoint of this server (the Simulator's is a drawn picture, no device) */
function cameraFeed(el) {
  const img = document.createElement('img');
  img.alt = 'Camera';
  img.src = `/api/live.jpg?t=${Date.now()}`;
  let live = true;
  img.onload = () => { if (live) setTimeout(() => { if (live) img.src = `/api/live.jpg?t=${Date.now()}`; }, 150); };
  img.onerror = () => { img.remove(); const n = document.createElement('div'); n.className = 'sa-v-none'; n.textContent = 'No camera picture.'; el.append(n); };
  el.append(img);
  return () => { live = false; img.src = ''; };
}

/** the machine's own 3D model with the attach point marked */
function machineView(el, { app }) {
  let stop = false, renderer = null;
  (async () => {
    const THREE = await import('/twin/vendor/three.module.js');
    const { buildFor } = await import('/twin/js/machines3d.js');
    if (stop) return;
    THREE.Object3D.DEFAULT_UP.set(0, 0, 1);
    const kind = (app.getState().model || {}).kind || 'router';
    renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    renderer.setPixelRatio(Math.min(2, devicePixelRatio || 1));
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    el.append(renderer.domElement);
    const scene = new THREE.Scene();
    scene.add(new THREE.HemisphereLight(0xffffff, 0xdbcabc, 1.6));
    const sun = new THREE.DirectionalLight(0xffffff, 1.6); sun.position.set(-600, -900, 1400); scene.add(sun);
    const m = buildFor(...(app.scene && app.scene.drawn ? app.scene.drawn : [kind, app.travel]));
    scene.add(m.root);
    const box = new THREE.Box3().setFromObject(m.root);
    const c = box.getCenter(new THREE.Vector3()), size = box.getSize(new THREE.Vector3());
    // the attach point: on the left rail, a third of the way back
    const p = new THREE.Vector3(box.min.x + size.x * 0.04, box.min.y + size.y * 0.33, box.min.z + size.z * 0.42);
    const mark = new THREE.Group();
    const dot = new THREE.Mesh(new THREE.SphereGeometry(size.x * 0.014, 24, 16), new THREE.MeshBasicMaterial({ color: 0xf08c00, depthTest: false }));
    const ring = new THREE.Mesh(new THREE.RingGeometry(size.x * 0.022, size.x * 0.03, 48), new THREE.MeshBasicMaterial({ color: 0xf08c00, transparent: true, side: THREE.DoubleSide, depthTest: false }));
    dot.renderOrder = ring.renderOrder = 10;
    mark.add(dot, ring); mark.position.copy(p); scene.add(mark);
    const cam = new THREE.PerspectiveCamera(30, 1, 1, 20000);
    // close on the attach point, the rest of the machine for context
    const d = Math.max(size.x, size.y) * 0.62;
    const look = new THREE.Vector3(p.x + size.x * 0.16, p.y + size.y * 0.06, p.z);
    cam.position.set(look.x - d * 0.75, look.y - d * 0.95, look.z + d * 0.7);
    cam.lookAt(look);
    const t0 = performance.now();
    const frame = () => {
      if (stop) return;
      const w = el.clientWidth, hgt = el.clientHeight;
      if (renderer.domElement.width !== Math.round(w * renderer.getPixelRatio())) { renderer.setSize(w, hgt, false); cam.aspect = w / hgt; cam.updateProjectionMatrix(); }
      const k = ((performance.now() - t0) / 1200) % 1;
      ring.scale.setScalar(1 + k * 1.6); ring.material.opacity = 1 - k; ring.quaternion.copy(cam.quaternion);
      renderer.render(scene, cam);
      requestAnimationFrame(frame);
    };
    frame();
  })().catch(e => { console.warn('setup demo view', e); const n = document.createElement('div'); n.className = 'sa-v-none'; n.textContent = '3D view unavailable on this computer.'; el.append(n); });
  return () => { stop = true; if (renderer) { renderer.dispose(); renderer.domElement.remove(); } };
}
