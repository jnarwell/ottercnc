// A dropped SVG, DXF or STL file -> the 2.5D draft POST /api/jobs/<job>/draft takes. One reader for both
// ways a file comes in: the Part step's drop zone (job_part.js, which asks the person the thickness and,
// for a small STL, mm or inches) and an assistant's import (ui/page_work.js, which is given both).
import { parseSVG, parseDXF } from '../ws/importers.js';
import { draftFromPolys, draftFromMesh, parseSTL } from './part_import.js';

/** SVG or DXF text and the plate thickness -> {draft, notes, unitless}. unitless: a DXF that does not say
 *  what it is drawn in; units ('mm' or 'in') is then the person's answer. */
/** the question when shapes were left outside the biggest one */
export const artworkQuestion = n => `${n === 1 ? 'One shape sits' : `${n} shapes sit`} outside the biggest shape in this drawing. Is it lettering or a logo to carve into a board, or one part to cut out?`;
export function draftFromDrawing(format, text, thickness, { units = null, artwork = false } = {}) {
  const polys = format === 'dxf' ? parseDXF(text, { units }) : parseSVG(text);
  return { ...draftFromPolys(polys, thickness, { artwork }), unitless: !!polys.unitless };
}

/** the STL's size read as mm: [x, y, thickness] */
export function meshSize(draft) {
  const [bx, by] = draft.outline.rect || draft.outline.polygon.reduce(([a, b], p) => [Math.max(a, p[0]), Math.max(b, p[1])], [0, 0]);
  return [bx, by, draft.thickness];
}

/** an STL has no units: a part under an inch on every side was most likely drawn in inches (n7) */
export const looksInches = draft => Math.max(...meshSize(draft)) < 25.4;

/** STL bytes -> {draft, notes}; inches: scale by 25.4 (the person said it was drawn in inches) */
export function draftFromSTL(buf, { step = false, inches = false } = {}) {
  const mesh = parseSTL(buf);
  if (!inches) return draftFromMesh(mesh, { step });
  const { draft, notes } = draftFromMesh({ ...mesh, verts: mesh.verts.map(v => v * 25.4) }, { step });
  return { draft, notes: [...notes, 'read in inches'] };
}

const DESIGN = {
  c2d: ['a Carbide Create design', 'save its toolpath as G-code and open that in Control'], crv: ['a VCarve design', 'export its drawing as DXF, or save its toolpath and open that in Control'],
  crv3d: ['an Aspire design', 'export its drawing as DXF, or save its toolpath and open that in Control'],
  f3d: ['a Fusion design', 'export it as STEP'], f3z: ['a Fusion design', 'export it as STEP'], sldprt: ['a SolidWorks part', 'save it as STEP'], sldasm: ['a SolidWorks assembly', 'save the part as STEP'],
  ipt: ['an Inventor part', 'export it as STEP'], fcstd: ['a FreeCAD file', 'export it as STEP'], skp: ['a SketchUp model', 'export it as STL'], dwg: ['an AutoCAD drawing', 'save it as DXF'],
  ai: ['an Illustrator drawing', 'save it as SVG'], eps: ['a drawing for print', 'save it as SVG or DXF'], pdf: ['a PDF', 'export the drawing as SVG or DXF'], png: ['a picture', 'trace it into an SVG'], jpg: ['a picture', 'trace it into an SVG'], jpeg: ['a picture', 'trace it into an SVG'],
  '3mf': ['a 3D printing file', 'export the part as STEP or STL'], obj: ['a mesh', 'export the part as STEP or STL'],
};
for (const k of ['nc', 'gcode', 'tap', 'ngc', 'cnc', 'gc', 'txt', 'eia', 'mpf']) DESIGN[k] = ['a program, not a part', 'open it in Control, G-code file'];
/** why a dropped file is not a part, and what to do with it */
export function notAPart(name) {
  const d = DESIGN[(/\.([^.]+)$/.exec(name) || [])[1]?.toLowerCase()];
  return d ? `${name} is ${d[0]}: ${d[1]}` : `${name}: OtterCNC reads STEP, DXF, SVG and STL`;
}
