// The Studio viewport: the twin's 3D machine (machines3d picks the gantry or the VMC by the
// machine's kind; fixtures3d from tools/twin), studio
// lighting, orbit controls with standard views (Top / Front / Right / Back / Left / Bottom /
// Iso / Follow, eased), the 2D overlay canvas, HTML pins, picking on the bed and the
// simulated tool view. The solid machine always shows the LIVE position; previews and
// simulations move only a translucent ghost tool.
import * as THREE from '/twin/vendor/three.module.js';
import { OrbitControls } from '/twin/vendor/OrbitControls.js';
import { buildFor, loadModel, modelId } from '/twin/js/machines3d.js';
import { machineDims } from '/twin/js/machine3d.js';
import { vmcDims } from '/twin/js/vmc3d.js';
import { studioEnvironment, floor, stockModel, ghostTool, clampModels } from '/twin/js/fixtures3d.js';
import { drawTravel, drawPath, drawJobPath, nearestSegment, drawFixtures } from '/twin/js/overlay.js';
import { createCarve, carveSupported } from './carve3d.js';
import { drawToolpath, drawStockBox, drawKeepouts, drawZones, drawStopMark } from './draw.js';

const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
const VIEWS = {
  top: [0, -0.0001, 1], bottom: [0, 0.0001, -1], front: [0, -1, 0.0001], back: [0, 1, 0.0001],
  right: [1, 0, 0.0001], left: [-1, 0, 0.0001], iso: [0.343, -0.89, 0.493],
};

// Without WebGL (no GPU, broken driver, remote desktop) the app still works: every scene call is a
// no-op and the viewport says so in one line, instead of the whole page failing to start.
function noScene(host, travel, err, kind = 'router', info = {}) {
  console.warn('3D view unavailable:', err);
  const note = document.createElement('div');
  note.className = 'no3d';
  note.textContent = '3D view unavailable on this computer';
  note.style.cssText = 'position:absolute;inset:0;display:grid;place-items:center;color:var(--muted,#6b7c86);font-size:13px';
  host.append(note);
  const noop = () => {};
  const base = {
    available: false, dims: kind === 'mill' ? vmcDims(travel, info) : machineDims(travel), kind, pose: {}, layers: {},
    camera: { position: new THREE.Vector3() }, controls: { target: new THREE.Vector3(), update: noop, addEventListener: noop },
    bedPoint: () => null,
  };
  return new Proxy(base, { get: (t, k) => (k in t ? t[k] : noop) });
}

export function createScene({ host, overlay, labels }, travel, kind = 'router', info = {}) {
  THREE.Object3D.DEFAULT_UP.set(0, 0, 1);
  let renderer;
  try {
    renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: 'high-performance', preserveDrawingBuffer: true });
  } catch (err) {
    return noScene(host, travel, err, kind, info);
  }
  const g2 = overlay.getContext('2d');
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(29, 1, 1, 20000);
  renderer.setPixelRatio(Math.min(2, devicePixelRatio || 1));
  renderer.setClearColor(0, 0);
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFShadowMap;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  host.append(renderer.domElement);
  scene.environment = studioEnvironment();
  scene.environmentIntensity = 0.9;
  scene.add(new THREE.HemisphereLight(0xffffff, 0xdbcabc, 1.05));

  let machine = buildFor(kind, travel, info);
  let dims = machine.dims;
  const sun = new THREE.DirectionalLight(0xffeeee, 2);
  sun.castShadow = true;
  sun.shadow.mapSize.set(2048, 2048);
  function placeLights() {   // the shadow box fits the machine drawn (a VMC is three times a router)
    const cy = dims.front + dims.depth / 2, k = dims.kind === 'vmc' ? dims.span / 1800 : 1;
    sun.position.set(dims.cx - 1050 * k, cy - 620 * k, 1680 * k);
    sun.target.position.set(dims.cx, cy, dims.kind === 'vmc' ? dims.floor : 0);
    Object.assign(sun.shadow.camera, { left: -888 * k, right: 888 * k, top: 890 * k, bottom: -890 * k, near: 50, far: 4000 * k });
    sun.shadow.camera.updateProjectionMatrix();
  }
  placeLights();
  sun.shadow.bias = -0.0003;
  sun.shadow.normalBias = 0.7;
  const fill = new THREE.DirectionalLight(0xdde6ff, 1.05);
  fill.position.set(400, 300, 730);
  scene.add(sun, sun.target, fill);

  scene.add(machine.root);
  let floorParts = floor(scene, dims);
  // what lives in machine coordinates on the bed / table: it moves with a VMC's table
  const work = new THREE.Group();
  work.name = 'work (machine coordinates)';
  scene.add(work);
  const stock = stockModel();
  const ghost = ghostTool();
  const clampsModel = clampModels();
  work.add(stock.group, ghost, clampsModel.group);
  let stockOn = false;
  let stockHidden = false; // Manufacture hides the Control job's plate and shows its own solid stock

  // ---------------------------------------------------------------- solid setup stock + heightmap
  // spec: {lo:[x,y,z] machine mm of the stock's front-left-bottom, size:[x,y,z], hm:{nx,ny,cell,h,version}}
  const solid = { group: new THREE.Group(), top: null, box: null, key: '', version: -1 };
  solid.group.renderOrder = 2;
  work.add(solid.group);
  const C_TOP = new THREE.Color('#c9ced6'), C_CUT = new THREE.Color('#7d8fa8'), C_DEEP = new THREE.Color('#566a87');
  function setSolidStock(spec) {
    if (!spec) { solid.group.visible = false; solid.key = ''; st.dirty = true; return; }
    const { lo, size, hm } = spec;
    const key = JSON.stringify([lo, size, hm.nx, hm.ny, hm.cell]);
    if (key !== solid.key) {
      solid.group.clear();
      solid.key = key; solid.version = -1;
      const g = new THREE.BufferGeometry();
      const n = hm.nx * hm.ny;
      const pos = new Float32Array(n * 3), col = new Float32Array(n * 3);
      for (let j = 0; j < hm.ny; j++) for (let i = 0; i < hm.nx; i++) {
        const k = j * hm.nx + i;
        pos[k * 3] = lo[0] + Math.min(size[0], i * hm.cell); pos[k * 3 + 1] = lo[1] + Math.min(size[1], j * hm.cell); pos[k * 3 + 2] = lo[2] + size[2];
      }
      const idx = [];
      for (let j = 0; j < hm.ny - 1; j++) for (let i = 0; i < hm.nx - 1; i++) { const a = j * hm.nx + i, b = a + 1, c = a + hm.nx, d = c + 1; idx.push(a, b, d, a, d, c); }
      g.setIndex(idx);
      g.setAttribute('position', new THREE.BufferAttribute(pos, 3));
      g.setAttribute('color', new THREE.BufferAttribute(col, 3));
      solid.top = new THREE.Mesh(g, new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.45, metalness: 0.35, transparent: true, opacity: 0.88, side: THREE.DoubleSide }));
      const bg = new THREE.BoxGeometry(size[0], size[1], size[2]);
      solid.box = new THREE.Mesh(bg, new THREE.MeshStandardMaterial({ color: '#b8c0cc', roughness: 0.5, metalness: 0.2, transparent: true, opacity: 0.32, depthWrite: false }));
      solid.box.position.set(lo[0] + size[0] / 2, lo[1] + size[1] / 2, lo[2] + size[2] / 2 - 0.02);
      const edges = new THREE.LineSegments(new THREE.EdgesGeometry(bg), new THREE.LineBasicMaterial({ color: '#6b7685', transparent: true, opacity: 0.8 }));
      edges.position.copy(solid.box.position);
      solid.group.add(solid.box, edges, solid.top);
    }
    if (hm.version !== solid.version) {
      solid.version = hm.version;
      const g = solid.top.geometry, pos = g.attributes.position.array, col = g.attributes.color.array;
      const top = lo[2] + size[2], d = Math.max(0.001, size[2]);
      for (let k = 0; k < hm.nx * hm.ny; k++) {
        const z = hm.h[k];
        pos[k * 3 + 2] = top + z;
        const c = z < -1e-3 ? C_CUT.clone().lerp(C_DEEP, Math.min(1, -z / d)) : C_TOP;
        col[k * 3] = c.r; col[k * 3 + 1] = c.g; col[k * 3 + 2] = c.b;
      }
      g.attributes.position.needsUpdate = true; g.attributes.color.needsUpdate = true;
      g.computeVertexNormals();
    }
    solid.group.visible = st.layers.stock;
    st.dirty = true;
  }

  // the plan's stock, carved on the graphics card with its toolpath in the scene (viewport/carve3d.js); null where
  // the card cannot (the page then carves the coarse heightmap above)
  const carve = carveSupported(renderer) ? createCarve(renderer) : null;
  if (carve) work.add(carve.group);

  const controls = new OrbitControls(camera, renderer.domElement);
  Object.assign(controls, { enableDamping: true, dampingFactor: 0.17, minDistance: 60, maxDistance: 9000, zoomToCursor: true });
  // Fusion mouse scheme: middle-drag pans, Shift+middle orbits; left-drag orbits too (Studio keeps drag = orbit)
  controls.mouseButtons = { LEFT: THREE.MOUSE.ROTATE, MIDDLE: THREE.MOUSE.PAN, RIGHT: null };
  const pipCam = new THREE.PerspectiveCamera(34, 600 / 360, 1, 5000);

  const st = {
    W: 1, H: 1, A: 1, dpr: 1, pose: 'iso', tween: null, orbiting: false, dirty: true, settle: 2,
    tip: new THREE.Vector3(), live: null, ghost: null, box: null, off: [0, 0, 0],
    layers: { path: true, pins: true, stock: true, travel: true, fixtures: true, machine: true },
    fixtures: null, pins: [], pinEls: [], selected: null, pip: null,
    draw: () => ({}), segs: [], onSeg: null, onEmpty: null, onPose: [], frameHooks: [], focus: null, nav: 'orbit',
  };
  const tmp = new THREE.Vector3();
  // machine coordinates -> world: the work frame's offset now (zero on a gantry)
  const world = p => new THREE.Vector3(p[0] + st.off[0], p[1] + st.off[1], p[2] + st.off[2]);
  const followAt = () => (st.ghost ? world(st.ghost) : world(st.tip.toArray()));
  const proj = p => {
    tmp.set(p[0] + st.off[0], p[1] + st.off[1], p[2] + st.off[2]).project(camera);
    return [((tmp.x + 1) * st.W) / 2, ((1 - tmp.y) * st.H) / 2, tmp.z];
  };

  // ---------------------------------------------------------------- views
  function frameOf() {
    if (st.focus) return st.focus; // {c:[x,y,z], r}
    if (dims.frame) return dims.frame;
    return { c: [dims.cx, dims.front + dims.depth / 2 - 40, -40], r: 620 };
  }
  // fits r in the narrower of the two fields of view: a tall window is narrow side to side
  function distFor(r) { return (r / (Math.tan((camera.fov * Math.PI) / 360) * Math.min(1, st.A))) * (st.A < 1.2 ? 1.25 : 1.0) * 1.08; }
  function poseOf(name, dir) {
    if (name === 'follow') return [followAt().add(new THREE.Vector3(0, 0, 29)), new THREE.Vector3(197, -460, 235)];
    const f = frameOf();
    const d = new THREE.Vector3(...(dir || VIEWS[name] || VIEWS.iso)).normalize();
    return [new THREE.Vector3(...f.c), d.multiplyScalar(distFor(f.r))];
  }
  function applyPose(name, instant = false, dir = null) {
    st.pose = name;
    st.moved = false;
    const [to, off] = poseOf(name, dir);
    st.tween = { time: performance.now(), to, off, prev: camera.position.clone().sub(controls.target), from: controls.target.clone() };
    if (instant) {
      camera.position.copy(to).add(off);
      controls.target.copy(to);
      st.tween = null;
      controls.update();
    }
    st.dirty = true;
    st.onPose.forEach(fn => fn(name));
  }
  controls.addEventListener('change', () => { st.dirty = true; st.settle = 2; });
  controls.addEventListener('start', () => { st.tween = null; st.orbiting = true; st.moved = true; });
  controls.addEventListener('end', () => { st.orbiting = false; });

  function resize() {
    st.W = host.clientWidth;
    st.H = host.clientHeight;
    if (!st.W || !st.H) return;
    const was = st.A;
    st.A = st.W / st.H;
    st.dpr = renderer.getPixelRatio();
    renderer.setSize(st.W, st.H, false);
    camera.aspect = st.A;
    camera.updateProjectionMatrix();
    overlay.width = st.W * st.dpr;
    overlay.height = st.H * st.dpr;
    g2.setTransform(st.dpr, 0, 0, st.dpr, 0, 0);
    st.dirty = true;
    // the window changed shape and the person has not moved the view: fit the machine again
    if (Math.abs(st.A - was) > 0.05 && !st.moved && st.pose && st.pose !== 'follow') applyPose(st.pose, true);
  }

  // ---------------------------------------------------------------- picking on the bed
  const ray = new THREE.Raycaster();
  function bedPoint(clientX, clientY, z = dims.deck) {
    const r = overlay.getBoundingClientRect();
    ray.setFromCamera(new THREE.Vector2((2 * (clientX - r.left)) / st.W - 1, 1 - (2 * (clientY - r.top)) / st.H), camera);
    const hit = ray.ray.intersectPlane(new THREE.Plane(new THREE.Vector3(0, 0, 1), -(z + st.off[2])), new THREE.Vector3());
    if (!hit) return null;
    const xy = [hit.x - st.off[0], hit.y - st.off[1]].map(v => Math.round(v * 10) / 10);
    return xy[0] >= -dims.travel.X && xy[0] <= 0 && xy[1] >= -dims.travel.Y && xy[1] <= 0 ? xy : null;
  }
  const surface = renderer.domElement;
  let press = null;
  surface.addEventListener('pointermove', ev => {
    if (press && Math.hypot(ev.clientX - press[0], ev.clientY - press[1]) > 4) {
      press = null;
      if (st.pose !== 'free') { st.pose = 'free'; st.onPose.forEach(fn => fn('free')); }
    }
  });
  surface.addEventListener('pointerdown', ev => { press = [ev.clientX, ev.clientY]; });
  surface.addEventListener('pointerup', ev => {
    if (!press || ev.button !== 0) return;
    press = null;
    const r = overlay.getBoundingClientRect();
    const i = nearestSegment(st.segs, ev.clientX - r.left, ev.clientY - r.top);
    if (i >= 0 && st.onSeg) st.onSeg(i);
    else if (st.onEmpty) st.onEmpty();
  });

  // ---------------------------------------------------------------- pins (saved positions)
  function buildPins() {
    labels.replaceChildren();
    st.pinEls = st.pins.map(item => {
      const selected = item.token === st.selected;
      const el = document.createElement('button');
      el.type = 'button';
      el.className = `pin${selected ? ' selected' : ''}`;
      el.setAttribute('aria-label', item.name);
      el.dataset.tip = item.name;
      el.onclick = ev => { ev.stopPropagation(); if (item.onSelect) item.onSelect(item); };
      labels.append(el);
      return { el, item, selected };
    });
    st.dirty = true;
  }
  function placePins() {
    for (const { el, item } of st.pinEls) {
      const [px, py, depth] = proj(item.p);
      el.hidden = !st.layers.pins || depth > 1 || px < 4 || px > st.W - 4 || py < 4 || py > st.H - 4;
      if (el.hidden) continue;
      el.style.left = `${px}px`;
      el.style.top = `${py}px`;
    }
  }

  // ---------------------------------------------------------------- overlay
  function drawOverlay() {
    g2.clearRect(0, 0, st.W, st.H);
    g2.lineCap = 'round';
    g2.lineJoin = 'round';
    st.segs = [];
    const spec = st.draw() || {};
    if (st.layers.travel) drawTravel(g2, proj, { travel: dims.travel, box: st.box, deck: dims.deck });
    if (st.layers.travel && st.zones && st.zones.length) drawZones(g2, proj, st.zones, st.box);
    if (st.layers.fixtures && st.fixtures) drawFixtures(g2, proj, st.fixtures);
    if (spec.stockBox) drawStockBox(g2, proj, spec.stockBox);
    if (spec.keepouts) drawKeepouts(g2, proj, spec.keepouts);
    if (st.layers.path && spec.job) drawJobPath(g2, proj, spec.job);
    if (spec.stopMark) drawStopMark(g2, proj, spec.stopMark);
    if (st.layers.path && spec.toolpath) st.segs = drawToolpath(g2, proj, spec.toolpath);
    if (st.layers.path && spec.plan && spec.plan.pts.length > 1) st.segs = drawPath(g2, proj, spec.plan);
    placePins();
  }

  function renderPip() {
    const cv = st.pip, g = cv.getContext('2d');
    const w = Math.min(Math.floor(st.W * 0.8), 480), hh = Math.floor(w * 0.6);
    const at = followAt();
    pipCam.position.copy(at).add(new THREE.Vector3(-110, -170, 45));
    pipCam.lookAt(at.clone().add(new THREE.Vector3(0, 0, 9)));
    renderer.setViewport(0, 0, w, hh);
    renderer.setScissor(0, 0, w, hh);
    renderer.setScissorTest(true);
    renderer.render(scene, pipCam);
    g.fillStyle = '#e4e7ee';
    g.fillRect(0, 0, cv.width, cv.height);
    g.drawImage(renderer.domElement, 0, renderer.domElement.height - Math.floor(hh * st.dpr), Math.floor(w * st.dpr), Math.floor(hh * st.dpr), 0, 0, cv.width, cv.height);
    renderer.setScissorTest(false);
    renderer.setViewport(0, 0, st.W, st.H);
  }

  // ---------------------------------------------------------------- frame loop
  let lastT = 0;
  function frame(t) {
    requestAnimationFrame(frame);
    const dt = Math.min(0.12, (t - lastT) / 1000);
    lastT = t;
    for (const fn of st.frameHooks) fn(t, dt);
    if (st.tween) {
      const k = clamp((t - st.tween.time) / 400, 0, 1), e = k * k * (3 - 2 * k), z = st.tween;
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
    fitNear();
    if (st.pip) renderPip();
    renderer.render(scene, camera);
    drawOverlay();
    viewListeners.forEach(fn => fn(camera));
  }
  // The near plane follows the view distance. A fixed 1 mm near plane at a 2 m view leaves about
  // 0.25 mm of depth resolution, so the bed's stacked surfaces (MDF face, insert rings) flickered.
  function fitNear() {
    const near = Math.min(100, Math.max(1, camera.position.distanceTo(controls.target) / 40));
    if (Math.abs(near - camera.near) > camera.near * 0.05) { camera.near = near; camera.updateProjectionMatrix(); }
  }
  const viewListeners = new Set();
  const orig = new Map();

  resize();
  new ResizeObserver(resize).observe(host);
  window.addEventListener('resize', resize);
  requestAnimationFrame(frame);

  function syncWork() {
    const o = machine.workOffset();
    if (o[0] === st.off[0] && o[1] === st.off[1] && o[2] === st.off[2]) return;
    st.off = o.slice();
    work.position.set(o[0], o[1], o[2]);
  }
  syncWork();

  const api = {
    proj, camera, controls, bedPoint,
    get dims() { return dims; },
    get pose() { return st.pose; },
    applyPose,
    lookFrom(dir) { applyPose('free', false, dir); },
    /** turn the view to a box (machine mm as the stock is drawn, lo and hi corners), from the iso side or `dir` */
    frameBox(lo, hi, dir = null) {
      const c = new THREE.Vector3(...lo.map((v, i) => (v + hi[i]) / 2)).add(work.position);  // drawn where the stock is: in the work group
      const r = Math.hypot(...hi.map((v, i) => v - lo[i])) / 2;
      st.pose = 'free';
      st.moved = true;
      st.tween = { time: performance.now(), to: c, off: new THREE.Vector3(...(dir || VIEWS.iso)).normalize().multiplyScalar(distFor(r)), prev: camera.position.clone().sub(controls.target), from: controls.target.clone() };
      st.dirty = true;
    },
    setFocus(f) { st.focus = f; },
    zoom(k) { const off = camera.position.clone().sub(controls.target).multiplyScalar(k); camera.position.copy(controls.target).add(off); st.dirty = true; },
    setNav(mode) { st.nav = mode; controls.mouseButtons = { LEFT: mode === 'pan' ? THREE.MOUSE.PAN : mode === 'zoom' ? THREE.MOUSE.DOLLY : THREE.MOUSE.ROTATE, MIDDLE: THREE.MOUSE.PAN, RIGHT: null }; },
    invalidate() { st.dirty = true; },
    onFrame(fn) { st.frameHooks.push(fn); },
    onPose(fn) { st.onPose.push(fn); },
    onView(fn) { viewListeners.add(fn); },
    onSegment(fn) { st.onSeg = fn; },
    onEmptyClick(fn) { st.onEmpty = fn; },
    setDrawing(fn) { st.draw = fn; st.dirty = true; },
    setLive(p) {
      if (!p) return;
      if (st.live && Math.abs(st.live[0] - p[0]) + Math.abs(st.live[1] - p[1]) + Math.abs(st.live[2] - p[2]) < 1e-4) return;
      st.live = p.slice();
      st.tip.fromArray(p);
      machine.setTip(p);
      syncWork();
      st.dirty = true;
    },
    /** draw another machine: kind 'router' | 'mill' | 'lathe', its travel and what the control said */
    async setMachine(nextKind, nextTravel, nextInfo = {}) {
      const key = JSON.stringify([nextKind, nextTravel, nextInfo]);
      if (key === st.machineKey) return;
      st.machineKey = key;
      // the machine's own model (twin/js/models/<id>.js) is loaded before it is drawn; a later call
      // that asked for another machine meanwhile wins
      await loadModel(modelId(nextInfo));
      if (st.machineKey !== key) return;
      scene.remove(machine.root);
      machine.root.traverse(o => { if (o.geometry) o.geometry.dispose(); });
      for (const o of Object.values(floorParts)) scene.remove(o);
      machine = buildFor(nextKind, nextTravel, nextInfo);
      dims = machine.dims;
      scene.add(machine.root);
      floorParts = floor(scene, dims);
      placeLights();
      machine.root.visible = st.layers.machine;
      orig.clear();
      if (st.display && st.display !== 'shaded') api.setDisplay(st.display);
      st.live = null; // the last machine's position means nothing on this one
      syncWork();
      applyPose(st.pose === 'follow' ? 'follow' : 'iso', true);
    },
    get kind() { return dims.kind; },
    /** what is drawn now, for a page that draws the same machine again: buildFor(...scene.drawn) */
    get drawn() { return st.machineKey ? JSON.parse(st.machineKey) : [kind, travel, info]; },
    /** the axis whose jog moves the table, not the tool ('Y' on a 3018 or Nomad 3), else null: the jog
     *  pad can draw that arrow the way the table goes (G-code signs never change) */
    get movingTable() { return dims.movingTable || null; },
    get machine() { return machine; },
    setGhost(p) {
      st.ghost = p ? p.slice() : null;
      ghost.visible = !!p;
      if (p) ghost.position.set(p[0], p[1], p[2]);
      st.dirty = true;
    },
    setBox(box) { st.box = box; st.dirty = true; },
    setZones(z) { if (JSON.stringify(z || []) !== JSON.stringify(st.zones || [])) { st.zones = z || []; st.dirty = true; } },
    setStock(s, zero) { stock.set(s, zero); stockOn = stock.group.visible; stock.group.visible = stockOn && st.layers.stock && !stockHidden; st.dirty = true; },
    /** hide the Control job's stock plate (Manufacture shows its setup's own stock) */
    hideJobStock(on) { stockHidden = !!on; stock.group.visible = stockOn && st.layers.stock && !stockHidden; st.dirty = true; },
    setSolidStock,
    /** the plan's carved stock: {set, carveTo, show, clear, heights} or null (no float targets) */
    carve,
    setTool(tool) { machine.setTool(tool); st.dirty = true; },
    setLayers(l) {
      st.layers = { ...st.layers, ...l };
      stock.group.visible = stockOn && st.layers.stock && !stockHidden;
      if (solid.key) solid.group.visible = st.layers.stock;
      clampsModel.group.visible = st.layers.fixtures;
      machine.root.visible = st.layers.machine;
      st.dirty = true;
    },
    get layers() { return st.layers; },
    /** where the drawn machine's tool tip stands, machine mm (null before the first reading) */
    get live() { return st.live; },
    setFixtures(fx) {
      st.fixtures = fx;
      clampsModel.set(fx && fx.clamps, fx && fx.plateZ, fx && fx.warned);
      clampsModel.group.visible = st.layers.fixtures;
      st.dirty = true;
    },
    setPip(canvas) { st.pip = canvas; st.dirty = true; },
    setPins(items, selected) { st.pins = items; st.selected = selected; buildPins(); },
    setDisplay(style) {
      st.display = style;
      machine.root.traverse(o => {
        const m = o.material;
        if (!m || !('wireframe' in m)) return;
        if (!orig.has(m)) orig.set(m, { t: m.transparent, o: m.opacity });
        const was = orig.get(m);
        m.wireframe = style === 'wire';
        m.transparent = style === 'xray' ? true : was.t;
        m.opacity = style === 'xray' ? 0.3 : was.o;
        m.needsUpdate = true;
      });
      st.dirty = true;
    },
    snapshot: () => renderer.domElement,
  };
  return api;
}
