// The assistant's SVG, DXF and STL imports read on the page (js/ui/page_work.js doWork, agentapi/page_relay.py):
// the same readers as the Part step's drop zone, the thickness a drawing needs, and the units question an STL
// with no units gets. No DOM, so the DXF and STL readers (the SVG reader needs the browser's DOMParser).
import test from 'node:test';
import assert from 'node:assert/strict';
import { doWork } from '../js/ui/page_work.js';

const b64 = s => Buffer.from(s).toString('base64');
const dxf = ['0', 'SECTION', '2', 'HEADER', '9', '$INSUNITS', '70', '4', '0', 'ENDSEC', '0', 'SECTION', '2', 'ENTITIES',
  '0', 'LWPOLYLINE', '8', '0', '90', '4', '70', '1', '10', '0', '20', '0', '10', '60', '20', '0', '10', '60', '20', '40', '10', '0', '20', '40',
  '0', 'CIRCLE', '8', '0', '10', '15', '20', '20', '40', '4', '0', 'CIRCLE', '8', '0', '10', '45', '20', '20', '40', '4',
  '0', 'ENDSEC', '0', 'EOF'].join('\n');

function box(x, y, z) {
  const v = [[0, 0, 0], [x, 0, 0], [x, y, 0], [0, y, 0], [0, 0, z], [x, 0, z], [x, y, z], [0, y, z]];
  const f = [[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5], [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]];
  return 'solid s\n' + f.map(t => ' facet normal 0 0 0\n  outer loop\n' + t.map(i => `   vertex ${v[i].join(' ')}\n`).join('') + '  endloop\n endfacet\n').join('') + 'endsolid s\n';
}

test('a DXF becomes the part the drop zone makes: outline, two holes, the given thickness', () => {
  const r = doWork({ kind: 'import', format: 'dxf', name: 'plate.dxf', data_b64: b64(dxf), thickness: 5 });
  assert.equal(r.format, 'dxf');
  assert.equal(r.draft.thickness, 5);
  assert.deepEqual(r.draft.outline.polygon, [[0, 0], [60, 0], [60, 40], [0, 40]]);
  assert.deepEqual(r.draft.holes.map(h => [h.x, h.y, h.dia]), [[15, 20, 8], [45, 20, 8]]);
});

test('a small STL with no units is read as mm and the assistant is asked; units in scales it', () => {
  const small = b64(box(1.5, 1, 0.25));
  const mm = doWork({ kind: 'import', format: 'stl', name: 's.stl', data_b64: small });
  assert.equal(mm.units, 'mm');
  assert.equal(mm.draft.thickness, 0.25);
  assert.match(mm.units_question, /1\.5 x 1 x 0\.25 mm.*units 'in'/);
  const inch = doWork({ kind: 'import', format: 'stl', name: 's.stl', data_b64: small, units: 'in' });
  assert.equal(inch.units_question, undefined);
  assert.ok(Math.abs(inch.draft.thickness - 6.35) < 1e-6, inch.draft.thickness);
  assert.ok(inch.notes.includes('read in inches'));
  const big = doWork({ kind: 'import', format: 'stl', name: 'b.stl', data_b64: b64(box(50, 30, 8)) });
  assert.equal(big.units_question, undefined, 'a part a few cm across is not asked about');
});

test('other work and formats are refused with the reason', () => {
  assert.throws(() => doWork({ kind: 'export' }), /no work of kind export/);
  assert.throws(() => doWork({ kind: 'import', format: 'step', data_b64: b64('x') }), /SVG, DXF and STL/);
});
