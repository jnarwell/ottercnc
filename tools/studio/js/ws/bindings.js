// What limited each feed, in words and as a colour (shared by the plan view and the explain strip).

const BIND_WORDS = {
  machine_rate: 'the machine\'s rate limit (max rate / runner feed cap)', deflection: 'the deflection budget at the wall', chatter: 'the chatter onset at this dial',
  chip: 'the chip load per tooth', min_chip: 'the minimum chip (rubbing)', power: 'spindle power', heat: 'surface speed (heat)', ramp: 'the ramp feed cap',
  rapid: 'rapid moves (no cutting)', link: 'a linking move', tolerance: 'the tolerance budget', allowance: 'the finishing allowance', pin: 'your locked choice (pin)',
};
export const bindWord = b => BIND_WORDS[b] || String(b || '—').replace(/_/g, ' ');
export function bindVar(b) {
  return { machine_rate: '--b-machine', rapid: '--tp-rapid', link: '--tp-link', ramp: '--tp-ramp', deflection: '--b-deflection', chatter: '--b-chatter', power: '--b-power', chip: '--b-life', min_chip: '--b-life', heat: '--b-power', tolerance: '--b-tol', pin: '--b-pin' }[b] || '--text-3';
}
