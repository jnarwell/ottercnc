// node --test tools/twin/test: the Machine tab's "On the bed" summary (bed.js).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { bedRows } from '../js/bed.js';

const fx = (over = {}) => ({
  stock: null, stock_why: 'no job loaded', area: null, area_why: "save 'area corner 1' and 'area corner 2' to show it",
  clamps: { status: 'no-colour', message: 'the camera frames are grey', clamps: [], calibration: { stale: true, reasons: ['camera moved since the fit'] } },
  warnings: [], ...over,
});

test('nothing known yet: every row says what to do', () => {
  const r = bedRows(null);
  assert.deepEqual(r.map(x => x.k), ['stock', 'area', 'clamps']);
  assert.ok(r.every(x => x.empty && x.text.length > 0));
});

test('empty states are short labels; the next step is in the tooltip or reason', () => {
  const [stock, area, clamps] = bedRows(fx());
  assert.equal(stock.text, 'No job loaded');
  assert.equal(area.text, 'Not set');
  assert.match(area.tip, /area corner 1/);
  assert.equal(clamps.text, 'Needs a colour camera');
  assert.match(clamps.why, /camera moved/);
  assert.equal(clamps.stale, true);
  for (const r of [stock, area, clamps]) assert.ok(r.text.split(' ').length <= 4, r.text);
});

test('known stock, area and clamps are summarised in mm', () => {
  const [stock, area, clamps] = bedRows(fx({
    stock: { lo: [-381.4, -280.2, -89.0], hi: [-239.9, -110.2, -85.9], size: [141.5, 169.9, 3.15], material: '6061' }, stock_why: null,
    area: { lo: [-560, -300], hi: [-200, -80], z: -85.9 }, area_why: null,
    clamps: { status: 'ok', message: '2 green blobs as clamps', clamps: [{ conf: 0.62 }, { conf: 0.41 }], calibration: { stale: false, reasons: [] } },
    warnings: [{ clamp: 0, text: 'job outline (+ tool radius) is over estimated clamp 1' }],
  }));
  assert.equal(stock.empty, false);
  assert.match(stock.text, /141\.5 × 169\.9 × 3\.15 mm 6061/);
  assert.match(area.text, /360 × 220 mm/);
  assert.match(clamps.text, /2 estimated/);
  assert.equal(clamps.warn, 'job outline (+ tool radius) is over estimated clamp 1');
});
