// The stock as the plan leaves it, carved on the graphics card, with the toolpath as real lines in the
// scene. Every move is stamped into a height texture (the lowest Z the cutter reaches over each spot:
// MIN blending) with the cutter's own shape: flat, V / engraver / drill point (a cone), ball. The stock
// is then drawn from that texture, so a 0.3 mm deep logo keeps its edges at any zoom; a cut through the
// stock is a hole you see through, and tabs stand. The CPU heightmap (ws/stocksim.js) stays the
// reference the page's tests compare this with, and the fallback on a graphics card without float targets.
import * as THREE from '/twin/vendor/three.module.js';
import { PASS } from '../ws/passes.js';

const MAX_TEX = 2048, MAX_GRID = 800, PATH_W = 2048, CELL = 0.04;

/** a cutter as the shader reads it: radius, and cone (> 0: half-width per mm of depth), ball (-1) or flat (0) */
export function cutterShape(c) {
  const r = Math.max(0.02, (c && c.dia_mm || 3.175) / 2);
  const k = c && ['vee', 'chamfer', 'drill', 'spot'].includes(c.kind) && c.angle_deg > 0 && c.angle_deg < 180 ? Math.tan(c.angle_deg * Math.PI / 360) : 0;
  return { r, k: c && c.kind === 'ball' ? -1 : k };
}

const PATH_GLSL = `
uniform highp sampler2D uPath;
vec4 pt(int i) { return texelFetch(uPath, ivec2(i % ${PATH_W}, i / ${PATH_W}), 0); }`;

const STAMP_V = `precision highp float; precision highp int;
in vec3 position;
uniform int uFrom; uniform int uLast; uniform vec3 uTip; uniform vec4 uBox; uniform float uR;
${PATH_GLSL}
flat out vec3 A; flat out vec3 B; out vec2 P;
void main() {
  int i = uFrom + gl_InstanceID;
  A = pt(i).xyz; B = i == uLast ? uTip : pt(i + 1).xyz;
  vec2 d = B.xy - A.xy; float L = length(d); vec2 u = L > 1e-6 ? d / L : vec2(1.0, 0.0), n = vec2(-u.y, u.x);
  float e = uR + 0.1;
  P = (position.x < 0.0 ? A.xy - u * e : B.xy + u * e) + n * position.y * e;
  bool air = min(A.z, B.z) >= 0.0;
  gl_Position = air ? vec4(2.0, 2.0, 2.0, 1.0) : vec4((P - uBox.xy) / uBox.zw * 2.0 - 1.0, 0.0, 1.0);
}`;
// height over a spot = min over the move of (tip Z + the cutter's profile at that distance). Flat: exact,
// the low end of the stretch whose disc covers the spot. Cone and ball: convex along the move, so a
// ternary search finds the minimum.
const STAMP_F = `precision highp float; precision highp int;
flat in vec3 A; flat in vec3 B; in vec2 P; uniform float uR; uniform float uK; out vec4 o;
float prof(float t) { float d = distance(P, mix(A.xy, B.xy, t)); if (d > uR) return 1e3 + d; return mix(A.z, B.z, t) + (uK > 0.0 ? d / uK : uR - sqrt(max(0.0, uR * uR - d * d))); }
void main() {
  vec2 d = B.xy - A.xy, w = P - A.xy; float L2 = dot(d, d), z;
  float ta = 0.0, tb = 1.0;
  if (L2 < 1e-12) { if (dot(w, w) > uR * uR) discard; }
  else { float wd = dot(w, d), q = wd * wd - L2 * (dot(w, w) - uR * uR); if (q < 0.0) discard; q = sqrt(q); ta = max(0.0, (wd - q) / L2); tb = min(1.0, (wd + q) / L2); if (ta > tb) discard; }
  if (uK == 0.0) z = L2 < 1e-12 ? min(A.z, B.z) : min(mix(A.z, B.z, ta), mix(A.z, B.z, tb));
  else if (L2 < 1e-12) { float r = length(w); z = min(A.z, B.z) + (uK > 0.0 ? r / uK : uR - sqrt(max(0.0, uR * uR - r * r))); }
  else { for (int i = 0; i < 18; i++) { float m1 = mix(ta, tb, 0.3333), m2 = mix(ta, tb, 0.6667); if (prof(m1) < prof(m2)) tb = m2; else ta = m1; } z = prof(0.5 * (ta + tb)); }
  if (z >= 0.0) discard;
  o = vec4(z, 0.0, 0.0, 1.0);
}`;

const LINE_V = `precision highp float; precision highp int;
in vec3 position;
uniform mat4 modelViewMatrix; uniform mat4 projectionMatrix;
uniform vec2 uView; uniform float uWide; uniform int uDone; uniform int uCount; uniform vec3 uTip; uniform bool uShow[${PASS.length}]; uniform int uOnly; uniform vec3 uCol[${PASS.length}]; uniform bool uPlaying;
${PATH_GLSL}
out vec4 C;
void main() {
  int i = gl_InstanceID; vec4 a = pt(i), b = pt(i + 1);
  int code = int(b.w + 0.5), kind = code % 8, feat = code / 8;
  bool off = !uShow[kind] || (uOnly >= 0 && feat != uOnly) || i >= uCount - 1;
  vec4 p = projectionMatrix * modelViewMatrix * vec4(a.xyz, 1.0), q = projectionMatrix * modelViewMatrix * vec4(b.xyz, 1.0);
  if (off || p.w < 0.01 || q.w < 0.01) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); return; }
  vec2 s = (q.xy / q.w - p.xy / p.w) * uView; float L = length(s); s = L > 1e-4 ? s / L : vec2(1.0, 0.0);
  float w = kind == 5 ? uWide * 0.6 : uWide;
  vec4 c = position.x < 0.0 ? p : q;
  c.xy += (vec2(-s.y, s.x) * position.y + s * position.x * 0.5) * w / uView * c.w;
  c.z -= 0.0004 * c.w;   // on the floor it lies on, not inside it
  gl_Position = c;
  C = vec4(uCol[kind], kind == 5 ? 0.45 : (uPlaying && i > uDone ? 0.5 : 0.95));
}`;
const LINE_F = `precision highp float; in vec4 C; out vec4 o; void main() { o = C; }`;

export function carveSupported(renderer) {
  const gl = renderer.getContext();
  return !!(gl.getExtension('EXT_color_buffer_float') || gl.getExtension('EXT_color_buffer_half_float'));
}

export function createCarve(renderer) {
  const group = new THREE.Group();
  group.name = 'carved stock';
  group.visible = false;
  let s = null;      // what is shown now
  const ortho = new THREE.OrthographicCamera(-1, 1, 1, -1, 0, 1);
  const quad = () => { const g = new THREE.InstancedBufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(new Float32Array([-1, -1, 0, 1, -1, 0, 1, 1, 0, -1, 1, 0]), 3)); g.setIndex([0, 1, 2, 0, 2, 3]); return g; };

  function clear() {
    if (!s) return;
    group.traverse(o => { if (o.geometry) o.geometry.dispose(); if (o.material) o.material.dispose(); });
    group.clear();
    s.path.dispose(); s.rt.dispose(); s.stampMat.dispose(); s.stampGeo.dispose();
    s = null; group.visible = false;
  }

  /** spec: {id, lo: [x, y, z] machine mm of the stock's front-left-bottom, size: [x, y, z], pts: [[x, y, z]...]
   *  stock mm (Z 0 the top face), parts: [{from, to, cutter}], code: i -> pass index + 8 * feature index, colour} */
  function set(spec) {
    if (s && s.id === spec.id) { group.position.set(spec.lo[0], spec.lo[1], spec.lo[2] + spec.size[2]); group.visible = true; return; }
    clear();
    const { size, pts, parts } = spec, n = pts.length;
    const data = new Float32Array(PATH_W * Math.ceil(n / PATH_W) * 4);
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (let i = 0; i < n; i++) { data.set(pts[i].slice(0, 3), i * 4); data[i * 4 + 3] = spec.code(i); }
    for (const p of parts) { const { r } = p.shape = cutterShape(p.cutter); for (let i = p.from; i <= p.to; i++) { if (pts[i][2] >= 0 && (pts[i - 1] || pts[i])[2] >= 0) continue; for (const q of [pts[i], pts[i - 1] || pts[i]]) { x0 = Math.min(x0, q[0] - r); x1 = Math.max(x1, q[0] + r); y0 = Math.min(y0, q[1] - r); y1 = Math.max(y1, q[1] + r); } } }
    if (!(x1 > x0)) { x0 = y0 = 0; x1 = size[0]; y1 = size[1]; }
    // the fine grid covers what is cut (plus a rim still at the top face); the rest of a big sheet is flat
    x0 = Math.max(0, x0 - 0.5); y0 = Math.max(0, y0 - 0.5); x1 = Math.min(size[0], x1 + 0.5); y1 = Math.min(size[1], y1 + 0.5);
    const w = x1 - x0, d = y1 - y0, cell = Math.max(CELL, Math.max(w, d) / MAX_TEX);
    const TW = Math.max(2, Math.ceil(w / cell)), TH = Math.max(2, Math.ceil(d / cell));
    const path = new THREE.DataTexture(data, PATH_W, data.length / 4 / PATH_W, THREE.RGBAFormat, THREE.FloatType);
    path.needsUpdate = true;
    const rt = new THREE.WebGLRenderTarget(TW, TH, { type: THREE.HalfFloatType, format: THREE.RGBAFormat, minFilter: THREE.LinearFilter, magFilter: THREE.LinearFilter, depthBuffer: false, generateMipmaps: false });
    const box = new THREE.Vector4(x0, y0, w, d);
    const stampMat = new THREE.RawShaderMaterial({ glslVersion: THREE.GLSL3, vertexShader: STAMP_V, fragmentShader: STAMP_F, depthTest: false, depthWrite: false, transparent: true, side: THREE.DoubleSide,
      blending: THREE.CustomBlending, blendEquation: THREE.MinEquation, blendSrc: THREE.OneFactor, blendDst: THREE.OneFactor,
      uniforms: { uPath: { value: path }, uFrom: { value: 0 }, uLast: { value: -1 }, uTip: { value: new THREE.Vector3() }, uBox: { value: box }, uR: { value: 1 }, uK: { value: 0 } } });
    const stampGeo = quad(), stamp = new THREE.Mesh(stampGeo, stampMat), stampScene = new THREE.Scene();
    stamp.frustumCulled = false; stampScene.add(stamp);
    s = { id: spec.id, size, pts, parts, path, rt, box, stampMat, stampGeo, stampScene, upTo: 0, tw: TW, th: TH, n, fresh: true };
    group.position.set(spec.lo[0], spec.lo[1], spec.lo[2] + size[2]);
    group.add(stockMesh(spec), lines(spec));
    group.visible = true;
  }

  function stockMesh(spec) {
    const { size } = spec, [bx, by, bw, bd] = s.box.toArray();
    // grid lines: fine over the cut, one step out to the stock's edges; a skirt drops to the bottom
    const axis = (a, len, full, max) => { const k = Math.min(max, Math.max(2, Math.ceil(len / 0.1))), v = []; if (a > 1e-6) v.push(0); for (let i = 0; i <= k; i++) v.push(a + len * i / k); if (a + len < full - 1e-6) v.push(full); return v; };
    const X = axis(bx, bw, size[0], MAX_GRID), Y = axis(by, bd, size[1], MAX_GRID), nx = X.length, ny = Y.length;
    const rim = [];
    for (let i = 0; i < nx; i++) rim.push([i, 0]);
    for (let j = 1; j < ny; j++) rim.push([nx - 1, j]);
    for (let i = nx - 2; i >= 0; i--) rim.push([i, ny - 1]);
    for (let j = ny - 2; j > 0; j--) rim.push([0, j]);
    const N = nx * ny, R = rim.length, pos = new Float32Array((N + 2 * R) * 3), nor = new Float32Array((N + 2 * R) * 3), idx = new Uint32Array(((nx - 1) * (ny - 1) + R) * 6);
    for (let j = 0; j < ny; j++) for (let i = 0; i < nx; i++) { const k = (j * nx + i) * 3; pos[k] = X[i]; pos[k + 1] = Y[j]; nor[k + 2] = 1; }
    let q = 0;
    for (let j = 0; j < ny - 1; j++) for (let i = 0; i < nx - 1; i++) { const a = j * nx + i, b = a + 1, c = a + nx, e = c + 1; idx[q++] = a; idx[q++] = b; idx[q++] = e; idx[q++] = a; idx[q++] = e; idx[q++] = c; }
    rim.forEach(([i, j], m) => {
      const out = j === 0 ? [0, -1] : i === nx - 1 ? [1, 0] : j === ny - 1 ? [0, 1] : [-1, 0];
      for (const low of [0, 1]) { const k = (N + 2 * m + low) * 3; pos[k] = X[i]; pos[k + 1] = Y[j]; pos[k + 2] = low ? -size[2] : 0; nor[k] = out[0]; nor[k + 1] = out[1]; }
      const a = N + 2 * m, b = N + 2 * ((m + 1) % R);
      idx[q++] = a; idx[q++] = a + 1; idx[q++] = b + 1; idx[q++] = a; idx[q++] = b + 1; idx[q++] = b;
    });
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.BufferAttribute(pos, 3)); g.setAttribute('normal', new THREE.BufferAttribute(nor, 3)); g.setIndex(new THREE.BufferAttribute(idx, 1));
    g.boundingSphere = new THREE.Sphere(new THREE.Vector3(size[0] / 2, size[1] / 2, -size[2] / 2), Math.hypot(...size) / 2);
    const metal = spec.metal;
    const m = new THREE.MeshStandardMaterial({ color: spec.colour || '#c9ced6', roughness: metal ? 0.42 : 0.8, metalness: metal ? 0.35 : 0, side: THREE.DoubleSide });
    m.onBeforeCompile = sh => {
      Object.assign(sh.uniforms, { uH: { value: s.rt.texture }, uBox: { value: s.box }, uZ: { value: size[2] }, uPx: { value: new THREE.Vector2(1 / s.tw, 1 / s.th) } });
      const H = 'uniform highp sampler2D uH; uniform vec4 uBox; uniform float uZ; uniform vec2 uPx;\nfloat hAt(vec2 p) { vec2 u = (p - uBox.xy) / uBox.zw; if (u.x < 0.0 || u.y < 0.0 || u.x > 1.0 || u.y > 1.0) return 0.0; return min(0.0, texture2D(uH, u).r); }\n';
      sh.vertexShader = `${H}varying vec3 vS; varying float vSkirt;\n${sh.vertexShader}`.replace('#include <begin_vertex>', `vec3 transformed = vec3(position);
        vSkirt = abs(normal.z) < 0.5 ? 1.0 : 0.0;
        if (position.z > -1e-6) transformed.z = max(-uZ, hAt(position.xy));
        vS = transformed;`);
      sh.fragmentShader = `${H}varying vec3 vS; varying float vSkirt;\n${sh.fragmentShader}`
        .replace('#include <color_fragment>', `#include <color_fragment>
        float hh = hAt(vS.xy);
        if (vSkirt < 0.5 && vS.z <= -uZ + 0.012) discard;   // cut through: the table shows
        float cutIn = vSkirt > 0.5 ? 0.0 : smoothstep(0.004, 0.02, -vS.z);
        diffuseColor.rgb *= mix(1.0, 0.8 - 0.18 * clamp(-vS.z / uZ, 0.0, 1.0), cutIn);`)
        .replace('#include <normal_fragment_begin>', `#include <normal_fragment_begin>
        if (vSkirt < 0.5) {
          vec2 e = uPx * uBox.zw;
          vec2 gr = vec2(hAt(vS.xy + vec2(e.x, 0.0)) - hAt(vS.xy - vec2(e.x, 0.0)), hAt(vS.xy + vec2(0.0, e.y)) - hAt(vS.xy - vec2(0.0, e.y))) / (2.0 * e);
          normal = normalize(normalMatrix3 * vec3(-gr, 1.0));
          if (!gl_FrontFacing && abs(gr.x) + abs(gr.y) < 0.2) normal = -normal;
        }`);
      sh.fragmentShader = sh.fragmentShader.replace('uniform highp sampler2D uH;', 'uniform mat3 normalMatrix3; uniform highp sampler2D uH;');
      sh.uniforms.normalMatrix3 = { value: s.nm = new THREE.Matrix3() };
    };
    const mesh = new THREE.Mesh(g, m);
    mesh.receiveShadow = true;
    mesh.onBeforeRender = (r, sc, cam) => { if (s && s.nm) s.nm.getNormalMatrix(new THREE.Matrix4().multiplyMatrices(cam.matrixWorldInverse, mesh.matrixWorld)); };
    mesh.name = 'stock';
    return mesh;
  }

  function lines(spec) {
    const g = quad();
    g.instanceCount = Math.max(0, s.n - 1);
    const m = new THREE.RawShaderMaterial({ glslVersion: THREE.GLSL3, vertexShader: LINE_V, fragmentShader: LINE_F, transparent: true, depthWrite: false, side: THREE.DoubleSide,
      uniforms: { uPath: { value: s.path }, uView: { value: new THREE.Vector2(1, 1) }, uWide: { value: 2 }, uDone: { value: s.n }, uCount: { value: s.n }, uTip: { value: new THREE.Vector3() }, uOnly: { value: -1 }, uPlaying: { value: false },
        uShow: { value: PASS.map(() => true) }, uCol: { value: PASS.map(k => new THREE.Color(spec.colours[k])) } } });
    // written as drawn: these are interface colours, not lit surfaces
    m.uniforms.uCol.value.forEach(c => c.convertLinearToSRGB());
    m.toneMapped = false;
    const mesh = new THREE.Mesh(g, m);
    mesh.frustumCulled = false; mesh.renderOrder = 5; mesh.name = 'toolpath';
    mesh.onBeforeRender = r => { r.getSize(m.uniforms.uView.value); };
    s.line = mesh;
    return mesh;
  }

  /** carve up to move `idx`, and along the next move as far as `tip` (stock mm) */
  function carveTo(idx, tip = null, playing = false) {
    if (!s) return;
    const last = Math.min(idx, s.n - 1);
    const was = { t: renderer.getRenderTarget(), auto: renderer.autoClear, c: renderer.getClearColor(new THREE.Color()), a: renderer.getClearAlpha() };
    renderer.setRenderTarget(s.rt);
    renderer.autoClear = false;
    if (s.fresh || last < s.upTo) { renderer.setClearColor(0, 0); renderer.clear(true, false, false); s.upTo = 0; s.fresh = false; }
    const u = s.stampMat.uniforms;
    for (const p of s.parts) {
      const a = Math.max(p.from, s.upTo), b = Math.min(p.to, last), part = tip && last >= p.from && last < p.to;
      const count = Math.max(0, b - a) + (part ? 1 : 0);
      if (!count) continue;
      u.uFrom.value = a; u.uR.value = p.shape.r; u.uK.value = p.shape.k;
      u.uLast.value = part ? last : -1;
      if (part) u.uTip.value.set(...tip);
      s.stampGeo.instanceCount = count;
      renderer.render(s.stampScene, ortho);
    }
    s.upTo = last;
    renderer.setRenderTarget(was.t); renderer.autoClear = was.auto; renderer.setClearColor(was.c, was.a);
    const l = s.line.material.uniforms;
    l.uDone.value = last; l.uPlaying.value = playing;
  }

  return {
    group, set, clear, carveTo,
    get id() { return s && s.id; },
    /** which pass types are drawn, and one feature alone (its index, -1: all) */
    show({ passes = null, only = null, lines: on = null } = {}) {
      if (!s) return;
      const u = s.line.material.uniforms;
      if (passes) u.uShow.value = PASS.map(k => passes[k] !== false);
      if (only !== null) u.uOnly.value = only;
      if (on !== null) s.line.visible = on;
    },
    /** heights at stock points, mm (0 = the top face): what the tests compare with the CPU carving */
    heights(list) {
      const buf = new Float32Array(s.tw * s.th * 4), half = new Uint16Array(s.tw * s.th * 4);
      renderer.readRenderTargetPixels(s.rt, 0, 0, s.tw, s.th, half);
      for (let i = 0; i < half.length; i++) buf[i] = THREE.DataUtils.fromHalfFloat(half[i]);
      const [bx, by, bw, bd] = s.box.toArray();
      return list.map(([x, y]) => { const i = Math.floor((x - bx) / bw * s.tw), j = Math.floor((y - by) / bd * s.th); return i < 0 || j < 0 || i >= s.tw || j >= s.th ? 0 : Math.max(-s.size[2], buf[(j * s.tw + i) * 4]); });
    },
    get cell() { return s ? s.box.z / s.tw : 0; },
  };
}
