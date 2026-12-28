// Which machine the viewport draws for the active machine: its kind, its travel and the info that
// names its own 3D model (twin/js/machines3d.js: info.model3d / info.preset, loaded from
// twin/js/models/<id>.js). The server says which model a machine has
// (GET /api/studio/machines/<id>/model: the simulator's own machine, else the preset the profile
// was made from); a Haas adds what its control reported (pockets, changer). No model known: the
// generic router or VMC, as before.

/** { kind: 'router' | 'mill' | 'lathe', travel: {X, Y, Z} | null (null: the router's live travel, when its own is unknown), info } */
export async function machineModel(m, get, { haasInfo = null } = {}) {
  if (!m) return { kind: 'router', travel: null, info: {} };
  const pr = await get(`/api/learn/${m.id}/profile`);
  const prof = pr.ok && pr.data ? pr.data : null;
  const kind = prof && ['mill', 'lathe'].includes(prof.kind) ? prof.kind : 'router';
  let info = {};
  if (haasInfo && m.connection && m.connection.kind === 'haas') {
    const c = await get(`/api/haas/${m.id}/control`);
    if (c.ok) info = haasInfo(c.data);
  }
  const mr = await get(`/api/studio/machines/${m.id}/model`);
  if (mr.ok && mr.data && mr.data.model3d) info = { ...info, ...mr.data };
  // a router is drawn at its own travel when the server knows it (a Nomad 3 added on a Shapeoko XXL
  // simulator was drawn with the XXL's travel, its head outside the enclosure); else the live travel
  const own = mr.ok && mr.data && mr.data.travel;
  if (kind === 'router') return { kind, travel: own && ['X', 'Y', 'Z'].every(k => +own[k] > 0) ? { X: +own.X, Y: +own.Y, Z: +own.Z } : null, info };
  const v = k => (((prof && prof.params) || {})[k] || {}).value;
  return { kind, travel: { X: v('travel_x_mm'), Y: v('travel_y_mm'), Z: v('travel_z_mm') }, info };
}
