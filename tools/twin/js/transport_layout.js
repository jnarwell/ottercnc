// Which transport bar the twin shows under the 3D view (a class on #transport):
//   'jogging'    Machine tab, Continuous / Step, nothing loaded: state, speed and the jog keys;
//   'previewing' the same tab with a preview loaded (a demo, a Go to) or a plan running: the
//                jog strip plus play / previous / next, the seek rail, the clock and the speed;
//   'sequencing' Machine tab, Sequence: the compact bar with the rail;
//   ''           Test and Cut tabs: the full bar.
// The demo bug (2026-12-19): the Machine tab always used 'jogging', which hides the play row,
// so a demo's preview could only be driven from the keyboard.
export function transportLayout({ mode, motion, track, live }) {
  if (mode !== 'machine') return '';
  if (motion === 'sequence') return 'sequencing';
  return track || live ? 'previewing' : 'jogging';
}
