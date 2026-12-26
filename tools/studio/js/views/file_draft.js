// A dropped SVG, DXF or STL file -> the 2.5D draft POST /api/jobs/<job>/draft takes. One reader for both
// ways a file comes in: the Part step's drop zone (job_part.js, which asks the person the thickness and,
// for a small STL, mm or inches) and an assistant's import (ui/page_work.js, which is given both).
import { parseSVG, parseDXF } from '../ws/importers.js';
import { draftFromPolys, draftFromMesh, parseSTL } from './part_import.js';

/** SVG or DXF text and the plate thickness -> {draft, notes} */
export function draftFromDrawing(format, text, thickness) {
  const polys = format === 'dxf' ? parseDXF(text) : parseSVG(text);
  return draftFromPolys(polys, thickness);
}

/** the STL's size read as mm: [x, y, thickness] */
export function meshSize(draft) {
  const [bx, by] = draft.outline.polygon.reduce(([a, b], p) => [Math.max(a, p[0]), Math.max(b, p[1])], [0, 0]);
  return [bx, by, draft.thickness];
}

/** an STL has no units: a part under an inch on every side was most likely drawn in inches (n7) */
export const looksInches = draft => Math.max(...meshSize(draft)) < 25.4;

/** STL bytes -> {draft, notes}; inches: scale by 25.4 (the person said it was drawn in inches) */
export function draftFromSTL(buf, { step = false, inches = false } = {}) {
  let { draft, notes } = draftFromMesh(parseSTL(buf), { step });
  if (inches) {
    const k = 25.4;
    draft = { ...draft, thickness: +(draft.thickness * k).toFixed(4), outline: { polygon: draft.outline.polygon.map(([x, y]) => [+(x * k).toFixed(4), +(y * k).toFixed(4)]) } };
    notes = [...notes, 'read in inches'];
  }
  return { draft, notes };
}
