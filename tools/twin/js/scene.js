// The 3D twin, ported from the design reference's scene: renderer, studio lighting, orbit
// controls with the Iso / Top / Front / Follow poses (eased), the overlay canvas, HTML pins,
// picking on the bed, and the simulated tool view (picture-in-picture). The machine model is
// the Shapeoko 4 XL sized from our travel. The solid machine always shows the LIVE position;
// previews move only a translucent ghost tool.
import * as THREE from '../vendor/three.module.js';
import { OrbitControls } from '../vendor/OrbitControls.js';
import { buildMachine, machineDims } from './machine3d.js';
import { studioEnvironment, floor, stockModel, ghostTool, dialIndicator, clampModels } from './fixtures3d.js';
import { drawTravel, drawPicking, drawPath, drawJobPath, drawGizmo, nearestSegment, drawFixtures } from './overlay.js';

const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

export function createScene({ host, overlay, labels, pip }, travel) {
  THREE.Object3D.DEFAULT_UP.set(0, 0, 1);
  const g2 = overlay.getContext('2d');
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(29, 1, 1, 15000);
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: 'high-performance', preserveDrawingBuffer: true });
  renderer.setPixelRatio(Math.min(2, devicePixelRatio || 1));
  renderer.setClearColor(0, 0);
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFShadowMap;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.02;
  host.append(renderer.domElement);
  scene.environment = studioEnvironment();
  scene.environmentIntensity = 0.91;
  scene.add(new THREE.HemisphereLight(0xffffff, 0xdbcabc, 1.05));

  const dims = machineDims(travel);
  const cy = dims.front + dims.depth / 2;
  const sun = new THREE.DirectionalLight(0xffeeee, 2);
  sun.position.set(-1050, cy - 620, 1680);
  sun.target.position.set(dims.cx, cy, 0);
  sun.castShadow = true;
  sun.shadow.mapSize.set(2048, 2048);
  Object.assign(sun.shadow.camera, { left: -888, right: 888, top: 890, bottom: -890, near: 50, far: 4000 });
  sun.shadow.bias = -0.0003;
  sun.shadow.normalBias = 0.7;
  sun.shadow.radius = 3;
  const fill = new THREE.DirectionalLight(0xdde6ff, 1.05);
  fill.position.set(400, 300, 730);
  scene.add(sun, sun.target, fill);

  const machine = buildMachine(dims);
  scene.add(machine.root);
  floor(scene, dims);
  const stock = stockModel();
  const ghost = ghostTool();
  const indicator = dialIndicator();
  indicator.group.visible = false;
  const clampsModel = clampModels();
  scene.add(stock.group, ghost, indicator.group, clampsModel.group);
  let stockOn = false; // a stock is set (the layer toggle only hides it)

  const controls = new OrbitControls(camera, renderer.domElement);
  Object.assign(controls, { enableDamping: true, dampingFactor: 0.17, minDistance: 130, maxDistance: 6250, maxPolarAngle: Math.PI * 0.493, zoomToCursor: true });
  const pipCam = new THREE.PerspectiveCamera(34, 600 / 360, 1, 5000);
  const pipG = pip.getContext('2d');

  const st = {
    W: 1, H: 1, A: 1, dpr: 1, pose: 'iso', tween: null, orbiting: false, dirty: true, settle: 2,
    tip: new THREE.Vector3(), live: null, ghost: null, box: null, layers: { path: true, pins: true, stock: true, travel: true, fixtures: true }, fixtures: null,
    picking: null, hover: null, pins: [], pinEls: [], selected: null, drag: null, pip: false,
    draw: () => ({}), segs: [], onSeg: null, onEmpty: null, onPose: null, frameHooks: [],
  };
  const reduced = matchMedia('(prefers-reduced-motion:reduce)');
  const tmp = new THREE.Vector3();
  /** Follow tracks the preview ghost while a preview shows, else the live tool. */
  const followAt = () => (st.ghost ? new THREE.Vector3(...st.ghost) : st.tip.clone());
  const proj = p => {
    tmp.set(p[0], p[1], p[2]).project(camera);
    return [((tmp.x + 1) * st.W) / 2, ((1 - tmp.y) * st.H) / 2, tmp.z];
  };

  // ------------------------------------------------------------ poses (reference framing, XL depth)
  function poseOf(name) {
    const headroom = Math.max(1, st.H / Math.max(180, st.H - (st.W > 550 ? 116 : 100)));
    const far = Math.max(1750 / st.A, 1140 * headroom) * 1.947;
    if (name === 'top') return [new THREE.Vector3(dims.cx, cy - 23, 0), new THREE.Vector3(0, -0.01, Math.max(1460 / st.A, 1100 * headroom) * 1.97)];
    if (name === 'front') return [new THREE.Vector3(dims.cx, cy - 16, 45), new THREE.Vector3(0, -Math.max(1635 / st.A, 850 * headroom) * 1.97, 65)];
    if (name === 'follow') return [followAt().add(new THREE.Vector3(0, 0, 29)), new THREE.Vector3(197, -460, 235)];
    return [new THREE.Vector3(dims.cx, cy - 49, -42), new THREE.Vector3(0.343, -0.89, 0.493).normalize().multiplyScalar(far)];
  }
  function applyPose(name, instant = false) {
    st.pose = name;
    const [to, off] = poseOf(name);
    st.tween = { time: performance.now(), to, off, prev: camera.position.clone().sub(controls.target), from: controls.target.clone() };
    if (instant || reduced.matches) {
      camera.position.copy(to).add(off);
      controls.target.copy(to);
      st.tween = null;
      controls.update();
    }
    st.dirty = true;
    if (st.onPose) st.onPose(name);
  }
  controls.addEventListener('change', () => { st.dirty = true; st.settle = 2; });
  controls.addEventListener('start', () => { st.tween = null; st.orbiting = true; });
  controls.addEventListener('end', () => { st.orbiting = false; });

  function resize() {
    st.W = host.clientWidth;
    st.H = host.clientHeight;
    if (!st.W || !st.H) return;
    st.A = st.W / st.H;
    st.dpr = renderer.getPixelRatio();
    renderer.setSize(st.W, st.H, false);
    camera.aspect = st.A;
    camera.updateProjectionMatrix();
    overlay.width = st.W * st.dpr;
    overlay.height = st.H * st.dpr;
    g2.setTransform(st.dpr, 0, 0, st.dpr, 0, 0);
    if (st.pose !== 'free') applyPose(st.pose, true);
    st.dirty = true;
  }

  // ------------------------------------------------------------ picking on the bed
  const ray = new THREE.Raycaster();
  function bedPoint(ev, z) {
    const r = overlay.getBoundingClientRect();
    ray.setFromCamera(new THREE.Vector2((2 * (ev.clientX - r.left)) / st.W - 1, 1 - (2 * (ev.clientY - r.top)) / st.H), camera);
    const hit = ray.ray.intersectPlane(new THREE.Plane(new THREE.Vector3(0, 0, 1), -z), new THREE.Vector3());
    if (!hit) return null;
    const pk = st.picking || st.drag;
    const lo = pk ? pk.lo : [-dims.travel.X, -dims.travel.Y], hi = pk ? pk.hi : [0, 0];
    const xy = [hit.x, hit.y].map(v => Math.round(v * 10) / 10);
    return xy[0] >= lo[0] && xy[0] <= hi[0] && xy[1] >= lo[1] && xy[1] <= hi[1] ? xy : null;
  }
  const surface = renderer.domElement;
  let press = null;
  surface.addEventListener('pointermove', ev => {
    if (press && Math.hypot(ev.clientX - press[0], ev.clientY - press[1]) > 4) {
      press = null;
      if (st.pose !== 'free') { st.pose = 'free'; if (st.onPose) st.onPose('free'); }
    }
    if (!st.picking || st.drag) return;
    st.hover = bedPoint(ev, st.picking.z);
    surface.style.cursor = st.hover ? 'crosshair' : 'not-allowed';
    st.dirty = true;
  });
  surface.addEventListener('pointerleave', () => { st.hover = null; surface.style.cursor = ''; st.dirty = true; });
  surface.addEventListener('pointerdown', ev => { press = [ev.clientX, ev.clientY]; });
  surface.addEventListener('pointerup', ev => {
    if (!press || ev.button !== 0) return;
    press = null;
    if (st.picking) {
      const xy = bedPoint(ev, st.picking.z);
      st.picking.onPick(xy);
      return;
    }
    const r = overlay.getBoundingClientRect();
    const i = nearestSegment(st.segs, ev.clientX - r.left, ev.clientY - r.top);
    if (i >= 0 && st.onSeg) st.onSeg(i);
    else if (st.onEmpty) st.onEmpty();
  });

  // ------------------------------------------------------------ pins (saved positions, sequence points)
  function buildPins() {
    labels.replaceChildren();
    st.pinEls = st.pins.map(item => {
      const selected = item.token === st.selected;
      const el = document.createElement('button');
      el.type = 'button';
      el.className = `pin${item.waypoint ? ' waypoint' : ''}${selected ? ' selected' : ''}`;
      el.setAttribute('aria-label', item.name);
      el.setAttribute('aria-pressed', String(selected));
      el.dataset.pin = item.token;
      const span = document.createElement('span');
      span.textContent = item.name;
      span.hidden = !selected;
      el.append(span);
      el.onclick = ev => { ev.stopPropagation(); if (item.onSelect) item.onSelect(item); };
      if (selected && item.onDrag) bindDrag(el, item);
      labels.append(el);
      return { el, item, selected };
    });
    st.dirty = true;
  }
  function bindDrag(el, item) {
    el.onpointerdown = ev => {
      if (ev.button !== 0) return;
      st.drag = { item, start: [ev.clientX, ev.clientY], moved: false, bad: false, p: item.p.slice(), lo: item.lo, hi: item.hi };
      el.setPointerCapture(ev.pointerId);
      st.dirty = true;
    };
    el.onpointermove = ev => {
      const d = st.drag;
      if (!d || (!d.moved && Math.hypot(ev.clientX - d.start[0], ev.clientY - d.start[1]) < 4)) return;
      const xy = bedPoint(ev, item.p[2]);
      d.moved = true;
      d.bad = !xy;
      if (xy) d.p = [xy[0], xy[1], item.p[2]];
      st.dirty = true;
    };
    el.onpointerup = () => {
      const d = st.drag;
      st.drag = null;
      st.dirty = true;
      if (d && d.moved) item.onDrag(item, d.bad ? null : d.p);
    };
    el.onpointercancel = () => { st.drag = null; st.dirty = true; };
  }
  function placePins() {
    const taken = [];
    const order = st.pinEls.slice().sort((a, b) => Number(b.selected) - Number(a.selected));
    for (const { el, item, selected } of order) {
      const p = selected && st.drag && st.drag.moved ? st.drag.p : item.p;
      const [px, py, depth] = proj(p);
      el.hidden = !st.layers.pins || depth > 1 || px < 10 || px > st.W - 10 || py < 54 || py > st.H - 63 ||
        (!selected && taken.some(t => Math.hypot(t[0] - px, t[1] - py) < 12));
      if (el.hidden) continue;
      el.style.left = `${px}px`;
      el.style.top = `${py}px`;
      if (selected) {
        el.classList.toggle('low', py < 112);
        el.style.setProperty('--slide', `${clamp(px, 63, st.W - 63) - px}px`);
      }
      taken.push([px, py]);
    }
  }

  // ------------------------------------------------------------ overlay
  function drawOverlay() {
    g2.clearRect(0, 0, st.W, st.H);
    g2.lineCap = 'round';
    g2.lineJoin = 'round';
    st.segs = [];
    const spec = st.draw() || {};
    if (st.picking) drawPicking(g2, proj, { ...st.picking, hover: st.hover });
    else if (st.drag) drawPicking(g2, proj, { lo: st.drag.lo, hi: st.drag.hi, z: st.drag.item.p[2], bad: st.drag.bad });
    else if (st.layers.travel) drawTravel(g2, proj, { travel: dims.travel, box: st.box, deck: dims.deck });
    if (st.layers.fixtures && st.fixtures && !st.picking) drawFixtures(g2, proj, st.fixtures);
    if (st.layers.path && spec.job) drawJobPath(g2, proj, spec.job);
    if (st.layers.path && spec.plan && spec.plan.pts.length > 1) st.segs = drawPath(g2, proj, spec.plan);
    placePins();
    if (st.W > 580) drawGizmo(g2, proj, { target: controls.target.toArray(), scale: (camera.position.distanceTo(controls.target) / st.H) * 14, h: st.H });
  }

  function renderPip() {
    const w = Math.min(Math.floor(st.W * 0.8), 480), h = Math.floor(w * 0.6);
    const at = st.ghost ? new THREE.Vector3(...st.ghost) : st.tip;
    pipCam.position.copy(at).add(new THREE.Vector3(-110, -170, 45));
    pipCam.lookAt(at.clone().add(new THREE.Vector3(0, 0, 9)));
    renderer.setViewport(0, 0, w, h);
    renderer.setScissor(0, 0, w, h);
    renderer.setScissorTest(true);
    renderer.render(scene, pipCam);
    pipG.fillStyle = '#e4e7ee';
    pipG.fillRect(0, 0, pip.width, pip.height);
    pipG.drawImage(renderer.domElement, 0, renderer.domElement.height - Math.floor(h * st.dpr), Math.floor(w * st.dpr), Math.floor(h * st.dpr), 0, 0, pip.width, pip.height);
    renderer.setScissorTest(false);
    renderer.setViewport(0, 0, st.W, st.H);
  }

  // ------------------------------------------------------------ frame loop
  let lastT = 0;
  function frame(t) {
    requestAnimationFrame(frame);
    const dt = Math.min(0.12, (t - lastT) / 1000);
    lastT = t;
    for (const fn of st.frameHooks) fn(t, dt);
    if (st.tween) {
      const k = clamp((t - st.tween.time) / 470, 0, 1), e = k * k * (3 - 2 * k), z = st.tween;
      if (st.pose === 'follow') z.to.copy(followAt()).add(new THREE.Vector3(0, 0, 29));
      controls.target.lerpVectors(z.from, z.to, e);
      const a = z.prev.clone().normalize();
      const q = new THREE.Quaternion().setFromUnitVectors(a, z.off.clone().normalize());
      a.applyQuaternion(new THREE.Quaternion().slerp(q, e)).multiplyScalar(z.prev.length() * (1 - e) + z.off.length() * e);
      camera.position.copy(controls.target).add(a);
      st.dirty = true;
      if (k === 1) st.tween = null;
    } else if (st.pose === 'follow' && !st.orbiting) {
      const d = followAt().add(new THREE.Vector3(0, 0, 29)).sub(controls.target);
      if (d.length() > 0.005) {
        d.multiplyScalar(1 - Math.exp(-dt * 12));
        controls.target.add(d);
        camera.position.add(d);
        st.dirty = true;
      }
    }
    if (st.orbiting || st.settle || st.tween || st.dirty) { st.settle = Math.max(0, st.settle - 1); controls.update(); }
    if (!st.dirty) return;
    st.dirty = false;
    if (st.pip) renderPip();
    renderer.render(scene, camera);
    drawOverlay();
  }

  resize();
  new ResizeObserver(resize).observe(host);
  requestAnimationFrame(frame);

  return {
    proj,
    dims,
    get pose() { return st.pose; },
    applyPose,
    invalidate() { st.dirty = true; },
    onFrame(fn) { st.frameHooks.push(fn); },
    onPose(fn) { st.onPose = fn; },
    onSegment(fn) { st.onSeg = fn; },
    onEmptyClick(fn) { st.onEmpty = fn; },
    setDrawing(fn) { st.draw = fn; st.dirty = true; },
    setLive(p) {
      if (!p) return;
      if (st.live && Math.abs(st.live[0] - p[0]) + Math.abs(st.live[1] - p[1]) + Math.abs(st.live[2] - p[2]) < 1e-4) return;
      st.live = p.slice();
      st.tip.fromArray(p);
      machine.setTip(p);
      st.dirty = true;
    },
    setGhost(p) {
      st.ghost = p ? p.slice() : null;
      ghost.visible = !!p;
      if (p) ghost.position.set(p[0], p[1], p[2]);
      st.dirty = true;
    },
    setBox(box) { st.box = box; st.dirty = true; },
    setStock(s, zero) { stockOn = stock.set(s, zero) !== false && stock.group.visible; stock.group.visible = stockOn && st.layers.stock; st.dirty = true; },
    setTool(tool) { machine.setTool(tool); st.dirty = true; },
    setLayers(l) { st.layers = { ...st.layers, ...l }; stock.group.visible = stockOn && st.layers.stock; clampsModel.group.visible = st.layers.fixtures; st.dirty = true; },
    /** fx: {area, outline, clamps, plateZ, warned:Set, stale} from GET /api/fixtures (app.js) */
    setFixtures(fx) {
      st.fixtures = fx;
      clampsModel.set(fx && fx.clamps, fx && fx.plateZ, fx && fx.warned);
      clampsModel.group.visible = st.layers.fixtures;
      st.dirty = true;
    },
    get layers() { return st.layers; },
    setPip(on) { st.pip = on; st.dirty = true; },
    setPins(items, selected) { st.pins = items; st.selected = selected; buildPins(); },
    setPicking(spec) { st.picking = spec; st.hover = null; surface.style.cursor = ''; st.dirty = true; },
    setIndicator(on, at, um) {
      indicator.group.visible = !!on;
      if (on && at) indicator.group.position.set(at[0], at[1] - 70, at[2] - 2);
      if (on) indicator.set(um || 0);
      st.dirty = true;
    },
  };
}
