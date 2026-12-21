// ViewCube (UX-SPEC §1.1): a CSS 3D cube turned with the camera. Each face is a 3×3 grid: the
// centre cell looks at that face, edge cells at the edge, corner cells at the corner (the view
// direction is the sum of the touched normals). Home (iso) at its top-left; drag on it orbits.
// Nav bar: orbit / pan / zoom modes, fit, look at, display style, visibility, standard views.
import * as THREE from '/twin/vendor/three.module.js';
import { h, icon } from '../core/dom.js';
import { menu } from '../ui/overlay.js';

const S = 26; // half size, px
// face: [label, normal n, local x (u)]; local y-down v = u × n (see the derivation in the commit)
const FACES = [
  ['TOP', [0, 0, 1], [1, 0, 0]], ['BOTTOM', [0, 0, -1], [1, 0, 0]],
  ['FRONT', [0, -1, 0], [1, 0, 0]], ['BACK', [0, 1, 0], [-1, 0, 0]],
  ['RIGHT', [1, 0, 0], [0, 1, 0]], ['LEFT', [-1, 0, 0], [0, -1, 0]],
];
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const NAMED = { '0,0,1': 'top', '0,0,-1': 'bottom', '0,-1,0': 'front', '0,1,0': 'back', '1,0,0': 'right', '-1,0,0': 'left' };

export function createViewCube(host, scene) {
  const cube = h('div', { class: 'vc-cube' });
  for (const [label, n, u] of FACES) {
    const v = cross(u, n);
    const m = [...u, 0, ...v, 0, ...n, 0, n[0] * S, n[1] * S, n[2] * S, 1];
    // a face is a click target, not a button: the cube is a picture you click or drag (the View menu
    // and the number keys carry the same views for the keyboard), so no hit boxes overlap
    const face = h('div', { class: 'vc-face', 'data-n': n.join(','), style: { transform: `matrix3d(${m.join(',')})` } }, h('span', {}, label));
    cube.append(face);
  }
  host.addEventListener('click', e => { // the face under the pointer (pointer capture can retarget the click to the host)
    if (dragged || e.target.closest('.vc-home')) return;
    const f = document.elementsFromPoint(e.clientX, e.clientY).find(x => x.classList && x.classList.contains('vc-face'));
    if (f) look(f.dataset.n.split(',').map(Number));
  });
  const home = h('button', { class: 'vc-home ib sm', type: 'button', 'aria-label': 'Home view', 'data-tip': 'Home view (Home)' }, icon('home', 14));
  home.addEventListener('click', () => scene.applyPose('iso'));
  const axes = h('div', { class: 'vc-axes' });
  host.replaceChildren(h('div', { class: 'vc-stage', role: 'img', 'aria-label': 'View cube: click a face to look from it, drag to orbit' }, cube), home, axes);

  function look(d) {
    const key = d.map(x => Math.sign(Math.round(x))).join(',');
    if (NAMED[key]) scene.applyPose(NAMED[key]);
    else scene.lookFrom(d);
  }

  // drag on the cube orbits the main camera
  let dragged = false;
  host.addEventListener('pointerdown', e => {
    if (e.target.closest('.vc-home')) return;
    dragged = false;
    const x0 = e.clientX, y0 = e.clientY;
    const c = scene.controls;
    const off0 = scene.camera.position.clone().sub(c.target);
    const sph = new THREE.Spherical().setFromVector3(new THREE.Vector3(off0.x, off0.z, -off0.y)); // y-up spherical
    host.setPointerCapture(e.pointerId);
    const move = ev => {
      const dx = ev.clientX - x0, dy = ev.clientY - y0;
      if (Math.hypot(dx, dy) > 3) dragged = true;
      if (!dragged) return;
      const s = sph.clone();
      s.theta -= dx * 0.012;
      s.phi = Math.max(0.01, Math.min(Math.PI - 0.01, s.phi - dy * 0.012));
      const v = new THREE.Vector3().setFromSpherical(s);
      scene.camera.position.copy(c.target).add(new THREE.Vector3(v.x, -v.z, v.y));
      scene.invalidate();
    };
    const up = () => { host.removeEventListener('pointermove', move); host.removeEventListener('pointerup', up); setTimeout(() => { dragged = false; }, 0); };
    host.addEventListener('pointermove', move);
    host.addEventListener('pointerup', up);
  });

  const m4 = new THREE.Matrix4();
  scene.onView(camera => {
    m4.extractRotation(camera.matrixWorldInverse);
    const e = m4.elements.slice();
    e[1] = -e[1]; e[5] = -e[5]; e[9] = -e[9]; e[13] = -e[13]; // CSS y points down
    cube.style.transform = `matrix3d(${e.map(x => x.toFixed(5)).join(',')})`;
  });
}

const VIEW_ITEMS = [['top', 'Top', '1'], ['front', 'Front', '2'], ['right', 'Right', '3'], ['back', 'Back', '4'], ['left', 'Left', '5'], ['bottom', 'Bottom', '6'], ['iso', 'Iso (home)', '0']];

export function createNavBar(host, scene, { onLookAt, layerItems }) {
  let mode = 'orbit', display = 'shaded';
  const modeBtn = (m, ic, label, key) => {
    const b = h('button', { class: 'ib', type: 'button', 'aria-label': label, 'data-tip': label, 'data-key': key || null, 'aria-pressed': String(mode === m) }, icon(ic, 16));
    b.addEventListener('click', () => { mode = m; scene.setNav(m); host.querySelectorAll('[data-mode]').forEach(x => x.setAttribute('aria-pressed', String(x.dataset.mode === m))); });
    b.dataset.mode = m;
    return b;
  };
  const btn = (ic, label, fn, key) => h('button', { class: 'ib', type: 'button', 'aria-label': label, 'data-tip': label, 'data-key': key || null, onclick: fn }, icon(ic, 16));
  const sep = () => h('span', { class: 'nb-sep' });
  const displayB = btn('display', 'Display style', e => menu(['shaded', 'wire', 'xray'].map(s => ({ label: { shaded: 'Shaded', wire: 'Wireframe', xray: 'X-ray' }[s] + (s === display ? '  ✓' : ''), icon: 'display', run: () => { display = s; scene.setDisplay(s); } })), e.currentTarget));
  const visB = btn('eye', 'Visibility', e => menu(layerItems().map(it => ({ label: `${it.on ? '✓ ' : '   '}${it.label}`, icon: 'eye', run: it.toggle })), e.currentTarget));
  const viewsB = btn('cube', 'Standard views', e => menu(VIEW_ITEMS.map(([k, l, key]) => ({ label: l, key, icon: 'cube', run: () => scene.applyPose(k) })), e.currentTarget));
  host.replaceChildren(
    modeBtn('orbit', 'orbit', 'Orbit (drag)'), modeBtn('pan', 'pan', 'Pan (middle-drag)'), modeBtn('zoom', 'zoom', 'Zoom (wheel)'), sep(),
    btn('fit', 'Fit', () => scene.applyPose(scene.pose === 'free' || scene.pose === 'follow' ? 'iso' : scene.pose), 'F'),
    btn('lookat', 'Look at selection', onLookAt, 'Ctrl+L'),
    btn('follow', 'Follow machine', () => scene.applyPose('follow')), sep(),
    viewsB, displayB, visB);
}
