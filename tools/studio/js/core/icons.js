// Icon set: 24-unit grid drawn at 20 px, 1.5 stroke, square caps (UX-SPEC §1.3). Base shapes in
// the Lucide manner; the CAM pictograms (pocket, profile, face, ...) are drawn here on the same
// grid. Parts with class "acc" take the accent colour (the active element, e.g. the tool).
const P = {
  menu: 'M4 6h16M4 12h16M4 18h16',
  undo: 'M9 14 4 9l5-5M4 9h11a5 5 0 0 1 0 10h-3',
  redo: 'M15 14l5-5-5-5M20 9H9a5 5 0 0 0 0 10h3',
  save: 'M5 3h11l3 3v15H5zM8 3v5h7V3M8 21v-7h8v7',
  open: 'M3 7V5h7l2 2h9v12H3zM3 9h18',
  new: 'M6 3h9l4 4v14H6zM14 3v5h5M12 11v6M9 14h6',
  bell: 'M6 16V11a6 6 0 0 1 12 0v5l2 2H4zM10 20a2 2 0 0 0 4 0',
  more: 'M5 12h.01M12 12h.01M19 12h.01',
  close: 'M6 6l12 12M18 6 6 18',
  check: 'M5 12.5 10 17 19 7',
  plus: 'M12 5v14M5 12h14', minus: 'M5 12h14',
  search: 'M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM16 16l5 5',
  chevron: 'M9 6l6 6-6 6', chevdown: 'M6 9l6 6 6-6', chevup: 'M6 15l6-6 6 6',
  warning: 'M12 3 22 20H2zM12 10v4M12 17v.5',
  error: 'M12 2 22 12 12 22 2 12zM12 8v5M12 16v.5',
  info: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM12 11v6M12 7.5v.5',
  help: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM9.5 9.5a2.5 2.5 0 1 1 3.5 2.3c-.7.3-1 .9-1 1.7M12 17v.5',
  keyboard: 'M3 6h18v12H3zM7 10h.01M11 10h.01M15 10h.01M7 14h10',
  palette: 'M4 4h16v16H4zM8 9h8M8 13h5',
  // machine / control
  plug: 'M9 2v5M15 2v5M6 7h12v4a6 6 0 0 1-12 0zM12 17v5',
  home: 'M3 11 12 3l9 8M6 9v12h12V9',
  unlock: 'M5 11h14v10H5zM8 11V7a4 4 0 0 1 7.5-2',
  rearm: 'M20 12a8 8 0 1 1-2.3-5.6M20 4v5h-5',
  stop: 'M6 6h12v12H6z',
  pause: 'M8 5v14M16 5v14',
  play: 'M7 4l13 8-13 8z',
  zero: 'M12 3v18M3 12h18M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8z',
  zeroz: 'M4 18h16M12 4v10M8 10l4 4 4-4',
  pin: 'M12 21s-6-6-6-11a6 6 0 0 1 12 0c0 5-6 11-6 11zM12 8v4',
  goto: 'M4 12h13M13 6l6 6-6 6',
  probe: 'M12 2v10M9 12h6l-3 6zM5 21h14',
  job: 'M6 3h9l4 4v14H6zM9 12h6M9 16h4',
  air: 'M3 9h11a3 3 0 1 0-3-3M3 15h15a3 3 0 1 1-3 3M3 12h7',
  cut: 'M6 3v8l6 3 6-3V3M12 14v7',
  camera: 'M3 7h4l2-3h6l2 3h4v13H3zM12 10a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7z',
  mic: 'M9 3h6v10H9zM5 11a7 7 0 0 0 14 0M12 18v3',
  terminal: 'M3 4h18v16H3zM7 9l3 3-3 3M12 15h5',
  rec: 'M12 6a6 6 0 1 0 0 12 6 6 0 0 0 0-12z',
  follow: 'M12 2v4M12 18v4M2 12h4M18 12h4M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8z',
  toolview: 'M3 6h12v12H3zM15 10l6-3v10l-6-3',
  mark: 'M5 21V4h11l-2 4 2 4H5',
  feed: 'M4 18 10 8l4 6 6-10',
  layers: 'M12 3 2 8l10 5 10-5zM2 13l10 5 10-5',
  // view
  orbit: 'M12 3a9 4 0 1 0 0 .01M3 12a9 4 0 0 0 18 0M12 3v18',
  pan: 'M12 3v18M3 12h18M9 6l3-3 3 3M9 18l3 3 3-3M6 9l-3 3 3 3M18 9l3 3-3 3',
  zoom: 'M10 4a6 6 0 1 0 0 12 6 6 0 0 0 0-12zM15 15l6 6M10 7v6M7 10h6',
  fit: 'M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5',
  lookat: 'M3 12s3.5-6 9-6 9 6 9 6-3.5 6-9 6-9-6-9-6zM12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6z',
  display: 'M12 3 21 8v8l-9 5-9-5V8zM3 8l9 5 9-5M12 13v8',
  section: 'M12 3 21 8v8l-9 5-9-5V8zM3 14h18',
  eye: 'M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12zM12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6z',
  grid: 'M3 3h18v18H3zM3 9h18M3 15h18M9 3v18M15 3v18',
  cube: 'M12 3 21 8v8l-9 5-9-5V8zM3 8l9 5 9-5M12 13v8',
  // workspaces
  design: 'M3 21l4-1L19 8l-3-3L4 17zM14 7l3 3',
  manufacture: 'M9 2h6v4H9zM12 6v5M8 11h8l-1 4H9zM12 15v6',
  learn: 'M2 9l10-5 10 5-10 5zM6 11v5c3 2 9 2 12 0v-5',
  optimize: 'M4 20V4M4 20h16M7 16c3-1 4-8 7-9s4 2 6 2',
  control: 'M4 6h16v10H4zM8 20h8M12 16v4M8 10l2 2-2 2M12 14h4',
  // CAM features (isometric pictograms of the result)
  setup: 'M3 9l9-5 9 5v7l-9 5-9-5zM3 9l9 5 9-5M12 14v7M16 4v5',
  stock: 'M3 9l9-5 9 5v7l-9 5-9-5zM3 9l9 5 9-5M12 14v7',
  wcs: 'M5 19V7M5 19h12M5 19l-3 3M5 7l-2 2M5 7l2 2M17 19l-2-2M17 19l-2 2',
  fixture: 'M4 18h16M6 18v-6h4v6M6 12h10v-3H6M14 18v-6',
  keepout: 'M4 4h16v16H4zM4 12 12 4M4 20 20 4M12 20l8-8',
  pocket: 'M3 9l9-5 9 5v7l-9 5-9-5zM3 9l9 5 9-5M8 9.5l4-2 4 2-4 2z',
  profile: 'M6 8l6-3 6 3v6l-6 3-6-3zM6 8l6 3 6-3M12 11v6M19.5 15.5a1.5 1.5 0 1 0 0 .01',
  slot: 'M3 9l9-5 9 5v7l-9 5-9-5zM7 11.5l9-5M9 12.5l9-5',
  face: 'M3 11l9-5 9 5v5l-9 5-9-5zM3 11l9 5 9-5M12 16v5M5 9l9-5',
  hole: 'M3 9l9-5 9 5v7l-9 5-9-5zM3 9l9 5 9-5M12 7a2.5 1.3 0 1 0 0 .01',
  engrave: 'M3 15l9-5 9 5-9 5zM8 14l3-1.6M12 12.6l3 1.6M14 4v6',
  vcarve: 'M3 15l9-5 9 5-9 5zM9 15l3-2 3 2M12 3v7l-2-3M12 10l2-3',
  chamfer: 'M4 20V9l5-5h11v16zM4 9h5V4',
  thread: 'M8 4h8M8 8h8M8 12h8M8 16h8M8 20h8M12 4v16',
  recognize: 'M3 3h5M3 3v5M21 3h-5M21 3v5M3 21h5M3 21v-5M21 21h-5M21 21v-5M8 10l4-2 4 2v4l-4 2-4-2z',
  solve: 'M12 3l2 5 5 .5-4 3.5 1.3 5L12 14l-4.3 3 1.3-5L5 8.5l5-.5z',
  solveall: 'M8 3l1.5 3.5 3.5.5-2.7 2.5.8 3.5L8 11l-3.1 2 .8-3.5L3 7l3.5-.5zM16 11l1.5 3.5 3.5.5-2.7 2.5.8 3.5-3.1-2-3.1 2 .8-3.5L11 15l3.5-.5z',
  lock: 'M5 11h14v10H5zM8 11V7a4 4 0 0 1 8 0v4',
  simulate: 'M3 5h18v12H3zM10 8v6l5-3zM8 21h8',
  compare: 'M4 20V9M10 20V4M16 20v-8M22 20H2',
  nc: 'M5 3h14v18H5zM8 8h3M8 12h8M8 16h5',
  sheet: 'M6 3h12v18H6zM9 7h6M9 11h6M9 15h3',
  send: 'M3 12l18-8-6 18-3-7z',
  tool: 'M10 2h4v8h-4zM9 10h6v3l-3 9-3-9z',
  material: 'M3 7l9-4 9 4-9 4zM3 12l9 4 9-4M3 17l9 4 9-4',
  machine: 'M3 4h18v3H3zM6 7v13M18 7v13M10 7v6h4V7M12 13v3',
  template: 'M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z',
  explain: 'M3 20h18M5 16l4-6 4 3 6-8',
  select: 'M5 3l14 9-6 1.5L16 21l-3 1-3-7.5L5 17z',
  // design
  sketch: 'M4 20h16M6 16l9-9 3 3-9 9H6z',
  line: 'M5 19 19 5M5 19h.01M19 5h.01',
  rect: 'M4 6h16v12H4z',
  poly: 'M5 18 4 9l7-5 8 4-2 10z',
  dim: 'M4 8v8M20 8v8M4 12h16M7 10l-3 2 3 2M17 10l3 2-3 2',
  circle: 'M12 4a8 8 0 1 0 0 16 8 8 0 0 0 0-16z',
  text: 'M5 5h14M12 5v14M9 19h6',
  import: 'M12 3v12M7 10l5 5 5-5M4 19h16', export: 'M12 15V3M7 8l5-5 5 5M4 19h16', folder: 'M3 6h6l2 2h10v11H3z', list: 'M8 6h13M8 12h13M8 18h13M3 6h1M3 12h1M3 18h1',
  extrude: 'M4 16l8 4 8-4M4 16V9l8 4 8-4v7M12 13v7M12 3v6M9 6l3-3 3 3',
  measure: 'M3 17 17 3l4 4L7 21zM7 13l2 2M10 10l2 2M13 7l2 2',
  dimension: 'M4 8v8M20 8v8M4 12h16M7 9l-3 3 3 3M17 9l3 3-3 3',
  region: 'M4 6l7-2 9 4-2 9-9 3-5-6z',
  trash: 'M4 7h16M9 7V4h6v3M6 7l1 14h10l1-14',
  // player
  first: 'M6 5v14M19 5 9 12l10 7z', last: 'M18 5v14M5 5l10 7-10 7z',
  prevop: 'M5 5v14M20 5l-7 7 7 7zM13 5l-7 7 7 7z', nextop: 'M19 5v14M4 5l7 7-7 7zM11 5l7 7-7 7z',
  prevmv: 'M17 5l-8 7 8 7zM7 5v14', nextmv: 'M7 5l8 7-8 7zM17 5v14',
  loop: 'M17 2l3 3-3 3M4 11V9a4 4 0 0 1 4-4h12M7 22l-3-3 3-3M20 13v2a4 4 0 0 1-4 4H4',
  issues: 'M12 3 22 20H2zM12 10v4M12 17v.5',
  sun: 'M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.5 1.5M17.5 17.5 19 19M5 19l1.5-1.5M17.5 6.5 19 5',
  approve: 'M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6zM8.5 12l2.5 2.5 4.5-5',
  agent: 'M7 8h10v10H7zM12 4v4M9.5 12h.01M14.5 12h.01M10 15h4M4 12h3M17 12h3',
  ruler: 'M3 17 17 3l4 4L7 21zM7 13l2 2M10 10l2 2M13 7l2 2',
  wizard: 'M4 20 16 8M14 4v3M19 9h-3M18 5l-2 2M7 3v2M3 7h2',
  library: 'M4 4h4v16H4zM10 4h4v16h-4zM16 5l3.8-1 3.2 15.2-3.8.8z',
  history: 'M3 12a9 9 0 1 0 3-6.7M3 4v5h5M12 7v5l3 2',
  chart: 'M4 20V4M4 20h16M8 16v-5M12 16V8M16 16v-3',
  dot: 'M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6z',
  gear: 'M19.06 10.57L21.42 10.77L21.42 13.23L19.06 13.43L18 15.98L19.53 17.79L17.79 19.53L15.98 18L13.43 19.06L13.23 21.42L10.77 21.42L10.57 19.06L8.02 18L6.21 19.53L4.47 17.79L6 15.98L4.94 13.43L2.58 13.23L2.58 10.77L4.94 10.57L6 8.02L4.47 6.21L6.21 4.47L8.02 6L10.57 4.94L10.77 2.58L13.23 2.58L13.43 4.94L15.98 6L17.79 4.47L19.53 6.21L18 8.02zM12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6z',
};
// fills for a few icons (read as solid shapes)
const FILLED = new Set(['play', 'rec', 'first', 'last', 'prevmv', 'nextmv', 'prevop', 'nextop', 'stop', 'dot']);

export function svg(name, { size = 20, cls = '' } = {}) {
  const d = P[name] || P.dot;
  const fill = FILLED.has(name);
  return `<svg class="ic ${cls}" viewBox="0 0 24 24" width="${size}" height="${size}" aria-hidden="true"><path d="${d}"${fill ? ' fill="currentColor" stroke-linejoin="round"' : ''}/></svg>`;
}

export function iconEl(name, opts) {
  const t = document.createElement('template');
  t.innerHTML = svg(name, opts);
  return t.content.firstChild;
}

/** Replace every <i data-i="name"> under root with its svg. */
export function hydrate(root = document) {
  for (const el of root.querySelectorAll('i[data-i]')) el.replaceWith(iconEl(el.dataset.i));
}

export const ICONS = Object.keys(P);
