// The setup page's 3D picture for a machine test: the machine's own model (/twin/js/machines3d.js)
// with the tool where it is now and the exact point where something is attached marked (the dial
// tip on the pin, the gauge, the block). Coordinates are machine coordinates (MPos, mm): for a
// gantry router the model's world frame is the machine frame (studio/js/viewport/scene.js setLive).
//
//   attachView({ tip, mark, along? }) -> (el, { app }) -> cleanup
//     tip    where the tool tip is drawn ([x, y, z]); null: the model's resting pose
//     mark   the attach point ([x, y, z]); the camera frames it, the machine around it for context
//     along  'x' | 'y' | 'z': draws a short arrow from the mark along that axis (the plunger's line)

export function attachView({ tip = null, mark, along = null }) {
  return (el, { app }) => {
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
      if (tip && m.setTip) m.setTip(tip);
      scene.add(m.root);
      const off = m.workOffset ? m.workOffset() : [0, 0, 0];
      const p = new THREE.Vector3(mark[0] + off[0], mark[1] + off[1], mark[2] + off[2]);
      const box = new THREE.Box3().setFromObject(m.root);
      const size = box.getSize(new THREE.Vector3());
      const r = Math.max(6, size.x * 0.012);
      const orange = 0xf08c00;
      const grp = new THREE.Group();
      const dot = new THREE.Mesh(new THREE.SphereGeometry(r, 24, 16), new THREE.MeshBasicMaterial({ color: orange, depthTest: false }));
      const ring = new THREE.Mesh(new THREE.RingGeometry(r * 1.6, r * 2.2, 48), new THREE.MeshBasicMaterial({ color: orange, transparent: true, side: THREE.DoubleSide, depthTest: false }));
      dot.renderOrder = ring.renderOrder = 10;
      grp.add(dot, ring);
      if (along) {
        const dir = new THREE.Vector3(along === 'x' ? 1 : 0, along === 'y' ? 1 : 0, along === 'z' ? 1 : 0);
        const arrow = new THREE.ArrowHelper(dir, new THREE.Vector3(), r * 9, orange, r * 3, r * 2);
        arrow.traverse(o => { if (o.material) { o.material.depthTest = false; o.renderOrder = 11; } });
        grp.add(arrow);
      }
      grp.position.copy(p);
      scene.add(grp);
      const cam = new THREE.PerspectiveCamera(30, 1, 1, 20000);
      // close on the attach point, from the front-left and above, the gantry behind it for context
      const d = Math.max(size.x, size.y) * 0.42;
      cam.position.set(p.x - d * 0.55, p.y - d * 1.0, p.z + d * 0.75);
      cam.lookAt(p);
      const t0 = performance.now();
      const frame = () => {
        if (stop) return;
        const w = el.clientWidth, hgt = el.clientHeight;
        if (w && renderer.domElement.width !== Math.round(w * renderer.getPixelRatio())) { renderer.setSize(w, hgt, false); cam.aspect = w / hgt; cam.updateProjectionMatrix(); }
        const k = ((performance.now() - t0) / 1200) % 1;
        ring.scale.setScalar(1 + k * 1.6); ring.material.opacity = 1 - k; ring.quaternion.copy(cam.quaternion);
        renderer.render(scene, cam);
        requestAnimationFrame(frame);
      };
      frame();
    })().catch(e => {
      console.warn('attach view', e);
      const n = document.createElement('div'); n.className = 'sa-v-none'; n.textContent = '3D view unavailable on this computer.'; el.append(n);
    });
    return () => { stop = true; if (renderer) { renderer.dispose(); renderer.domElement.remove(); } };
  };
}

/** the server's camera picture, refreshed (the Simulator's is drawn, no device) */
export function cameraView(el) {
  const img = document.createElement('img');
  img.alt = 'Camera';
  let live = true;
  const load = () => { if (live) img.src = `/api/live.jpg?t=${Date.now()}`; };
  img.onload = () => { if (live) setTimeout(load, 150); };
  img.onerror = () => {
    if (!live) return;
    img.remove();
    const n = document.createElement('div'); n.className = 'sa-v-none'; n.textContent = 'No camera picture.'; el.append(n);
  };
  el.append(img);
  load();
  return () => { live = false; img.src = ''; };
}
