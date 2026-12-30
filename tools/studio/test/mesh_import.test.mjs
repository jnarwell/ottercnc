// A flat part's STL gives its outline, holes and pockets, and anything it cannot give is said (js/views/mesh_import.js).
import test from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { draftFromMesh } from '../js/views/part_import.js';
import { draftFromSTL } from '../js/views/file_draft.js';

/** a solid from stacked slabs [{z0, z1, cells}] on a grid of unit squares: walls and faces only where a neighbour is empty */
function voxels(nx, ny, nz, solid, s = [1, 1, 1], flip = false) {
  const v = [], full = (x, y, z) => x >= 0 && y >= 0 && z >= 0 && x < nx && y < ny && z < nz && solid(x, y, z);
  const quad = (a, b, c, d) => v.push(...a, ...b, ...c, ...a, ...c, ...d);
  for (let x = 0; x < nx; x++) for (let y = 0; y < ny; y++) for (let z = 0; z < nz; z++) {
    if (!full(x, y, z)) continue;
    const X = x + 1, Y = y + 1, Z = z + 1;
    if (!full(X, y, z)) quad([X, y, z], [X, Y, z], [X, Y, Z], [X, y, Z]);
    if (!full(x - 1, y, z)) quad([x, y, z], [x, y, Z], [x, Y, Z], [x, Y, z]);
    if (!full(x, Y, z)) quad([x, Y, z], [x, Y, Z], [X, Y, Z], [X, Y, z]);
    if (!full(x, y - 1, z)) quad([x, y, z], [X, y, z], [X, y, Z], [x, y, Z]);
    if (!full(x, y, Z)) quad([x, y, Z], [X, y, Z], [X, Y, Z], [x, Y, Z]);
    if (!full(x, y, z - 1)) quad([x, y, z], [x, Y, z], [X, Y, z], [X, y, z]);
  }
  const out = v.map((c, i) => c * s[i % 3]);
  if (flip) for (let i = 0; i < out.length; i += 3) { out[i + 1] *= -1; out[i + 2] *= -1; }
  return { verts: Float32Array.from(out) };
}
const box = (x, y, a, b, c, d) => x >= a && x < c && y >= b && y < d;

const COVER = new URL('../qa/aigate/files/3 cover.stl', import.meta.url);   // not in the public source
test('the sample cover: its outline and all three holes, true to size', { skip: !existsSync(COVER) }, () => {
  const b = readFileSync(COVER);
  const { draft, notes } = draftFromSTL(b.buffer.slice(b.byteOffset, b.byteOffset + b.length));
  assert.equal(draft.thickness, 3);
  const h = draft.holes.map(x => [+x.x.toFixed(1), +x.y.toFixed(1), +x.dia.toFixed(1)]).sort((p, q) => p[0] - q[0]);
  assert.deepEqual(h, [[5, 5, 3.4], [17, 17, 18], [29, 29, 3.4]]);
  assert.match(notes[0], /3 holes/);
});

test('an L keeps its inward corner (the footprint used to fill it)', () => {
  const { draft } = draftFromMesh(voxels(10, 10, 2, (x, y) => !box(x, y, 4, 4, 10, 10), [5, 5, 3]));
  assert.equal(draft.outline.polygon.length, 6);
  assert.equal(draft.thickness, 6);
});

test('a pocket with an island and a through slot, at their own depths', () => {
  const { draft, notes } = draftFromMesh(voxels(20, 12, 4, (x, y, z) => !(z >= 2 && box(x, y, 2, 2, 10, 10) && !box(x, y, 5, 5, 7, 7)) && !box(x, y, 13, 3, 15, 9), [2, 2, 1.5]));
  assert.equal(draft.pockets.length, 2);
  const deep = draft.pockets.find(p => p.depth === 6), pk = draft.pockets.find(p => p.depth === 3);
  assert.ok(deep && !deep.islands && pk && pk.islands.length === 1);
  assert.ok(!notes.some(n => /did not come in/.test(n)));
});

test('a step inside a pocket is two pockets at two depths', () => {
  const { draft } = draftFromMesh(voxels(12, 12, 4, (x, y, z) => !(z >= 3 && box(x, y, 2, 2, 10, 10)) && !(z >= 1 && box(x, y, 4, 4, 8, 8)), [2, 2, 2]));
  assert.deepEqual(draft.pockets.map(p => p.depth).sort(), [2, 6]);
});

test('pockets underneath: the part is turned over and says so', () => {
  const m = voxels(12, 8, 4, (x, y, z) => !(z >= 2 && box(x, y, 1, 1, 5, 4)), [2, 2, 2], true);
  const { draft, notes } = draftFromMesh(m);
  assert.equal(draft.pockets.length, 1);
  assert.ok(notes.some(n => /turned over/.test(n)));
});

test('a cut from both sides, or a cavity, is never passed off as read', () => {
  const both = voxels(12, 8, 4, (x, y, z) => !(z >= 3 && box(x, y, 1, 1, 4, 4)) && !(z < 1 && box(x, y, 7, 1, 10, 4)), [2, 2, 2]);
  const hollow = voxels(8, 8, 4, (x, y, z) => !(z >= 1 && z < 3 && box(x, y, 2, 2, 6, 6)), [2, 2, 2]);
  const step = voxels(10, 6, 4, (x, y, z) => !(z >= 2 && x >= 7), [2, 2, 2]);
  for (const m of [both, hollow, step]) assert.match(draftFromMesh(m).notes.join(' '), /only its outline/);
});

test('a pyramid is no plate: its footprint, and it says so', () => {
  const [a, b, c, d, t] = [[0, 0, 0], [20, 0, 0], [20, 20, 0], [0, 20, 0], [10, 10, 9]];
  const v = Float32Array.from([a, c, b, a, d, c, a, b, t, b, c, t, c, d, t, d, a, t].flat());
  assert.match(draftFromMesh({ verts: v }).notes.join(' '), /sloped or curved/);
});

/** binary STL of a 20 x 20 x 4 plate with one round 8 mm hole (n flats), as CAD writes it */
function ring(n = 64) {
  const at = (r, a) => [10 + r * Math.cos(a), 10 + r * Math.sin(a)];
  const edge = a => { const k = 10 / Math.max(Math.abs(Math.cos(a)), Math.abs(Math.sin(a))); return at(k, a); };
  const t = [], quad = (a, b, c, d) => t.push([a, b, c], [a, c, d]);
  for (let i = 0; i < n; i++) {
    const [p, q] = [(i * 2 * Math.PI) / n, ((i + 1) * 2 * Math.PI) / n], [a, b, c, d] = [at(4, p), edge(p), edge(q), at(4, q)];
    quad([...a, 4], [...b, 4], [...c, 4], [...d, 4]); quad([...a, 0], [...d, 0], [...c, 0], [...b, 0]);
    quad([...b, 0], [...c, 0], [...c, 4], [...b, 4]); quad([...a, 0], [...a, 4], [...d, 4], [...d, 0]);
  }
  const buf = new ArrayBuffer(84 + 50 * t.length), v = new DataView(buf);
  v.setUint32(80, t.length, true);
  t.forEach((f, k) => f.flat().forEach((x, m) => v.setFloat32(84 + 50 * k + 12 + 4 * m, x, true)));
  return buf;
}

test('a round hole in a binary STL is a hole, and inches scale it with the part', () => {
  const mm = draftFromSTL(ring()).draft, inch = draftFromSTL(ring(), { inches: true }).draft;
  assert.deepEqual(mm.holes.map(h => [h.x, h.y]), [[10, 10]]);
  assert.ok(Math.abs(mm.holes[0].dia - 8) < 0.01 && !('depth' in mm.holes[0]));
  assert.ok(Math.abs(inch.holes[0].dia - 8 * 25.4) < 0.1);
  assert.equal(inch.thickness, 101.6);
});
