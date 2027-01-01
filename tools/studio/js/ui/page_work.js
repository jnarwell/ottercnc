// Work only this page's code does, for the person's assistant (agentapi/page_relay.py on the server):
// reading an SVG, DXF or STL file into a part. The server has no reader of these formats; the
// assistant's file comes here, is read by the same functions the Part step's drop zone uses
// (views/file_draft.js), and the draft goes back. Nothing here changes a job: the assistant's tool
// posts the draft through the route the page uses (POST /api/jobs/<job>/draft).
import { draftFromDrawing, draftFromSTL, artworkQuestion, looksInches, meshSize } from '../views/file_draft.js';

const POLL_WAIT_S = 20;

function bytes(b64) {
  const s = atob(b64);
  const u = new Uint8Array(s.length);
  for (let i = 0; i < s.length; i++) u[i] = s.charCodeAt(i);
  return u;
}

/** one piece of work -> its result ({draft, notes, units_question?}); throws with the reason */
export function doWork(w, { step = false } = {}) {
  if (w.kind !== 'import') throw new Error(`the page has no work of kind ${w.kind}`);
  const raw = bytes(w.data_b64);
  if (w.format === 'svg' || w.format === 'dxf') {
    const { draft, notes, unitless, outside } = draftFromDrawing(w.format, new TextDecoder().decode(raw), w.thickness, { units: w.units, artwork: !!w.artwork });
    const out = { format: w.format, draft, notes };
    if (outside) out.artwork_question = `${artworkQuestion(outside)} It was read as one part, so ${outside === 1 ? 'that shape is' : 'those shapes are'} missing; to carve everything, import it again with artwork=true.`;
    if (unitless) {
      const [x, y] = meshSize(draft);
      out.units_question = `This DXF does not say its units. Read as mm the part is ${+x.toFixed(2)} x ${+y.toFixed(2)} mm; in inches it would be ${+(x * 25.4).toFixed(1)} x ${+(y * 25.4).toFixed(1)} mm. Ask the person which, and import it again with units.`;
    }
    return out;
  }
  if (w.format === 'stl') {
    const buf = raw.buffer.slice(raw.byteOffset, raw.byteOffset + raw.byteLength);
    const { draft, notes } = draftFromSTL(buf, { step, inches: w.units === 'in' });
    const out = { format: 'stl', draft, notes, units: w.units || 'mm' };
    // the Part step asks the person here; an assistant is told, and says units 'in' if it was inches
    if (!w.units && looksInches(draft)) {
      const [x, y, z] = meshSize(draft).map(v => +v.toFixed(2));
      out.units_question = `An STL file has no units. Read as mm this part is ${x} x ${y} x ${z} mm. If it was drawn in inches, import it again with units 'in'.`;
    }
    return out;
  }
  throw new Error(`the page reads SVG, DXF and STL, not ${w.format}`);
}

let looping = null;

/** the page's work loop, for its whole life */
export function installPageWork(app) {
  if (!app || app.mock || looping === app) return;
  looping = app;
  (async () => {
    for (;;) {
      const r = await app.get(`/api/page/work?wait=${POLL_WAIT_S}`);
      const w = r && r.ok && r.data ? r.data.work : null;
      if (w) {
        let body;
        try { body = { id: w.id, ok: true, result: doWork(w, { step: !!(app.getState().caps || {}).step_import }) }; } catch (e) { body = { id: w.id, ok: false, error: String((e && e.message) || e) }; }
        await app.post('/api/page/result', body);
      } else if (!r || !r.ok) await new Promise(res => setTimeout(res, r && r.status === 404 ? 60000 : 2000));   // an older server, or it is restarting
    }
  })();
}
