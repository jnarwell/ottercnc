// The reversal test preview (reference Test mode): three cycles of +0.25 mm and back on one
// axis at 6 mm/min with 0.4 s dwells, timed by the motion planner, and a simulated dial that
// lags by the axis's MEASURED lost motion from the machine model (models/shapeoko4xl.json,
// lost_motion_um). It shows what the X+/X- reversal suites do and what the dial should read;
// it never moves the machine. Dial face and trace drawing are the reference's.
import { buildProfile } from './motion.js';

const AMP_UM = 250, FEED = 6, DWELL = 0.4, CYCLES = 3;

export function reversalTrack(axis, start, gapUm, limits) {
  const pts = [[...start, 0]];
  for (let c = 0; c < CYCLES; c++) {
    const out = start.slice();
    out[axis] += AMP_UM / 1000;
    pts.push([...out, FEED], [...out, 0, DWELL], [...start, FEED], [...start, 0, DWELL]);
  }
  const profile = buildProfile(pts, { limits });
  const phases = Array.from({ length: CYCLES }, (_, c) => ({ label: `Cycle ${c + 1}`, t: profile.segs[c * 4] ? profile.segs[c * 4].t0 : 0 }));
  const gap = Math.max(0, Math.min(AMP_UM, gapUm));
  const indicator = t => {
    const s = profile.sample(t);
    const q = (s.p[axis] - start[axis]) * 1000;
    const k = s.seg % 4;
    return { cmd: q, measured: k < 2 ? Math.max(0, q - gap) : Math.min(AMP_UM - gap, q) };
  };
  return { id: `reversal-${'XY'[axis]}-${gap}`, title: `${'XY'[axis]} reversal (simulated, lost motion ${gap.toFixed(1)} µm)`, profile, phases, indicator, kind: 'reversal' };
}

function fit(canvas) {
  const g = canvas.getContext('2d'), w = canvas.clientWidth, h = canvas.clientHeight;
  if (canvas.width !== w * 2 || canvas.height !== h * 2) { canvas.width = w * 2; canvas.height = h * 2; }
  g.setTransform(2, 0, 0, 2, 0, 0);
  g.clearRect(0, 0, w, h);
  return { g, w, h };
}

export function drawDial(canvas, track, t) {
  if (!canvas.clientWidth) return;
  const { cmd, measured } = track.indicator(t);
  const { g, w, h } = fit(canvas);
  const R = Math.min(h * 0.46, w * 0.232), cx = R + 6, cy = h / 2;
  g.save();
  g.translate(cx, cy);
  const disc = (r, c) => { g.beginPath(); g.arc(0, 0, r, 0, 2 * Math.PI); g.fillStyle = c; g.fill(); };
  const grad = g.createLinearGradient(-R, -R, R, R);
  ['#71788a', '#f1f3fb', '#737888', '#373b47'].forEach((c, i) => grad.addColorStop(i / 3, c));
  disc(R, grad); disc(R - 3, '#3f414d'); disc(R - 5, '#f8f9fd');
  g.textAlign = 'center';
  g.font = '500 10px -apple-system,Arial';
  for (let i = 0; i < 50; i++) {
    g.fillStyle = '#343843';
    g.fillRect(-0.55, -R + 7, 1.1, i % 5 ? 4 : 8);
    if (!(i % 10)) { g.save(); g.translate(0, -R + 23); g.rotate((-i * Math.PI) / 25); g.fillText(String(i * 5), 0, 3); g.restore(); }
    g.rotate(Math.PI / 25);
  }
  g.fillStyle = '#73788a';
  g.fillText('µm', 0, 17);
  g.rotate((Math.PI * 2 * measured) / AMP_UM);
  g.fillStyle = '#6547db';
  g.beginPath(); g.moveTo(-2.3, 11); g.lineTo(0, -R + 10); g.lineTo(2.3, 11); g.closePath(); g.fill();
  disc(4, '#36384b');
  g.restore();
  const x = 2 * R + 25;
  ['Command', 'Indicator', 'Difference'].forEach((label, i) => {
    const y = h / 2 - 34 + 34 * i;
    g.textAlign = 'left';
    g.font = '12px -apple-system,Arial';
    g.fillStyle = '#636d7d';
    g.fillText(label, x, y - 6);
    g.fillStyle = i === 1 ? '#6547db' : '#1d2330';
    g.font = '500 14px ui-monospace,Menlo,monospace';
    g.fillText(`${[cmd, measured, cmd - measured][i].toFixed(1)} µm`, x, y + 10);
  });
}

export function drawTrace(canvas, track, t) {
  if (!canvas.clientWidth) return;
  const { g, w, h } = fit(canvas);
  const T = track.profile.total;
  const X = s => 32 + ((w - 42) * s) / T, Y = v => h - 25 - ((h - 40) * v) / AMP_UM;
  g.font = '11px -apple-system,Arial';
  g.textAlign = 'right';
  g.fillStyle = '#667085';
  g.strokeStyle = '#e6e9f1';
  for (const v of [0, 125, 250]) { g.beginPath(); g.moveTo(32, Y(v)); g.lineTo(w - 10, Y(v)); g.stroke(); g.fillText(v, 25, Y(v) + 4); }
  for (let i = 0; i <= 3; i++) { const s = (i * T) / 3; g.textAlign = i === 3 ? 'right' : 'center'; g.fillText(`${Number(s.toFixed(1))} s`, X(s), h - 6); }
  for (const k of ['cmd', 'measured']) {
    g.strokeStyle = k === 'cmd' ? '#8a93aa' : '#6547db';
    g.lineWidth = 1.9;
    g.setLineDash(k === 'cmd' ? [4, 3] : []);
    g.beginPath();
    for (let i = 0; i <= 360; i++) { const s = (T * i) / 360; g.lineTo(X(s), Y(track.indicator(s)[k])); }
    g.stroke();
  }
  g.setLineDash([]);
  g.lineWidth = 1;
  g.strokeStyle = '#3d4256';
  g.beginPath(); g.moveTo(X(t), 5); g.lineTo(X(t), h - 22); g.stroke();
  g.beginPath(); g.arc(X(t), Y(track.indicator(t).measured), 4, 0, Math.PI * 2); g.fillStyle = '#6547db'; g.fill();
  g.strokeStyle = 'white'; g.lineWidth = 1.5; g.stroke();
}
