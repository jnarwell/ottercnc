// node --test tools/twin/test: the Tormach 1100MX model meets the model contract
// (docs/machines/PROCESS.md): id, dims, build -> { root, dims, setTip, setTool, workOffset },
// moving parts as separate groups, the table frame, the ATC tray and the A axis.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as M from '../js/models/tormach-1100mx.js';

const TRAVEL = { X: 457, Y: 279, Z: 413 };

test('contract: id, dims and build return the shape machines3d models return', () => {
  assert.equal(M.id, 'tormach-1100mx');
  const m = M.build(TRAVEL);
  for (const k of ['root', 'dims', 'setTip', 'setTool', 'workOffset', 'setAxes', 'setToolChanger']) assert.ok(m[k], k);
  assert.equal(m.dims.kind, 'vmc');
  for (const k of ['deck', 'floor', 'top', 'front', 'depth', 'cx', 'frame', 'span', 'travel']) assert.ok(m.dims[k] !== undefined, k);
});

test('dimensions from the published specs', () => {
  const d = M.dims(TRAVEL);
  assert.equal(d.deck, -438); // spindle nose to table 17.25 in at the top of Z (UM10586 2.2)
  assert.deepEqual([d.table.L, d.table.W, d.table.slots], [864, 241, 3]);
  assert.equal(d.table.pitch, 60.3);
  assert.ok(Math.abs(d.top - d.floor - 96 * 25.4) < 1e-6); // 96 in overall height
  assert.ok(Math.abs(d.width - 69 * 25.4) < 1e-6 && Math.abs(d.depth - 56 * 25.4) < 1e-6);
  assert.equal(d.colY, 279); // spindle centreline to column 11 in
  assert.equal(d.taper, 'BT30');
  assert.equal(d.pockets, 12);
});

test('moving parts are separate groups and move the way the machine does', () => {
  const m = M.build(TRAVEL);
  const names = [];
  m.root.traverse(o => o.isGroup && names.push(o.name));
  for (const n of ['Saddle (Y)', 'Table (X)', 'Spindle head (Z)', 'ATC tray', '4th axis (A)', 'A platter']) assert.ok(names.includes(n), n);
  m.setTip([-100, -50, -200]);
  assert.deepEqual(m.workOffset(), [100, 50, 0]); // moving table
  assert.equal(m.parts.table.position.x, 100);
  assert.equal(m.parts.saddle.position.y, 50);
  assert.equal(m.parts.head.position.z, -200);
  m.setAxes({ A: 90 });
  assert.ok(Math.abs(m.parts.platter.rotation.x - Math.PI / 2) < 1e-9);
  const out = m.parts.tray.position.x;
  m.setToolChanger({ trayIn: true, pocket: 4 });
  assert.ok(m.parts.tray.position.x > out, 'the tray slides in toward the spindle');
  assert.ok(Math.abs(m.parts.tray.rotation.z + (3 / 12) * 2 * Math.PI) < 1e-9);
  m.setToolChanger({ trayIn: false });
  assert.equal(m.parts.tray.position.x, out);
});

test('options off: no ATC, no rotary', () => {
  const m = M.build(TRAVEL, { atc: false, rotary: null });
  assert.equal(m.parts.tray, null);
  assert.equal(m.parts.rotary, null);
  m.setToolChanger({ trayIn: true });
  m.setAxes({ A: 10 });
  const microarc = M.build(TRAVEL, { rotary: 'microarc-4' });
  assert.ok(microarc.parts.rotary);
});

test('the model stays small', async () => {
  const { statSync } = await import('node:fs');
  const size = statSync(new URL('../js/models/tormach-1100mx.js', import.meta.url)).size;
  assert.ok(size < 60_000, `${size} bytes`);
});
