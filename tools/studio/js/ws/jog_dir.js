// On a machine whose bed carries the work (scene.movingTable), Y+ brings the bed to the front: the up
// arrow sends Y− there, so what moves goes the way the arrow points. The signs sent never change.
export const padDir = (dir, movingTable) => (movingTable === 'Y' && dir[0] === 'Y' ? (dir === 'Y+' ? 'Y−' : 'Y+') : dir);
