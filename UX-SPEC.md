# Studio: interface spec

Draft 2026-12-20. Companion to PRODUCT.md (what the product is) and PLATFORM.md (what runs
underneath). This file says what the screen looks like and how it behaves, concretely enough
to build. Sources for every borrowed convention are in docs/ux-refs.md.

## 0. Why the current twin reads as "a web page"

Measured from tools/twin/css/app.css and index.html, not guessed:

| Web-page tell in the twin today | Desktop-tool rule in this spec |
|---|---|
| Light theme, white body, radial-gradient viewport | Dark chrome, neutral grey viewport, light theme optional later |
| 66 px header, 23 px brand wordmark, 14 px body, 19 px panel titles | 36 px title bar, no wordmark, 12 px UI text, 11 px labels |
| 34–38 px buttons, 7–10 px radii, soft drop shadows on every card | 24 px controls, 3 px radii, 1 px borders, shadow only on floating panels |
| 23 px inspector padding, 17 px gaps between sections | 8 px panel padding, 4 px row gap, property-grid rows of 24 px |
| Native `<select>` with a chevron icon, `<input type=range>` for the timeline | Custom picker / segmented / stepper, custom timeline with marks |
| `@media` breakpoints down to 425 px; layout reflows to a phone column | Fixed desktop frame, min window 1280×760; panels resize and collapse, never reflow |
| Three nav tabs (Machine/Test/Cut) styled as page navigation | Workspace switcher + ribbon whose contents change per workspace |
| `<details>` disclosure sections with prose explanations in the inspector | Browser tree on the left, property grid on the right; prose goes to tooltips and the Explain dock |
| Round 41 px purple play button | Fusion-style player row: 8 transport buttons, speed control, timeline with marks |

Keep from the twin: the 3D machine scene, the safety refusal banner, the position readout with
coloured axis letters (X red, Y green, Z blue), the pinned waypoints, the camera/sound PiPs, the
status bar idea. They move into the frame below.

## 1. App frame

### 1.1 Regions (px at 100 % zoom; all splitters draggable, sizes persisted per workspace)

```
┌─ Title bar 36 ───────────────────────────────────────────────────────────────────────────┐
│ ≡ │ ⟲ ⟳ ⎙ │ [doc tabs ……………] │      [Machine ▾ Shapeoko 4 XL ● Idle ◐]  │ state │ ■ STOP │
├─ Ribbon 84 = tab row 24 + panel 60 ──────────────────────────────────────────────────────┤
│ [MANUFACTURE ▾] │ Milling  Drilling  Inspect  Utilities                                    │
│                 │ SETUP▾ │ FEATURES▾ │ SOLVE▾ │ SIMULATE▾ │ OUTPUT▾ │ MANAGE▾ │ SELECT▾     │
├─ Browser 264 ─┬─ Viewport (flex) ─────────────────────────────────────┬─ Inspector 320 ───┤
│ tree           │ ViewCube 96 top-right; nav bar 32 bottom-centre;      │ property grid     │
│                │ overlays (legend, PiPs, readout)                       │ or open dialog    │
├────────────────┴─ Bottom dock: 28 collapsed (tab strip) / 200 default ─┴───────────────────┤
│ Timeline · Simulation · Explain · Console · Sound                                         │
├─ Status bar 22 ──────────────────────────────────────────────────────────────────────────┤
│ link ● │ machine state │ WCS │ X Y Z │ feed / ovr │ mic ▮▮ │ cal │ units │ hint for focus   │
└──────────────────────────────────────────────────────────────────────────────────────────┘
```

- **Title bar (36):** app menu (≡: File, Edit, View, Machine, Help; the native menu bar on
  macOS), quick access (Undo, Redo, Save), document tabs (one per project; Ctrl+Tab cycles),
  centre-right the **machine switcher** (searchable picker: machine name, connection dot, state
  word, profile confidence ring), the machine-state chip, and a fixed **STOP** button (red,
  28 px tall, never hidden, never moved by layout, never covered by a modal).
- **Workspace switcher:** the leftmost ribbon cell, as in Fusion: a 120 px button showing the
  workspace name in caps with a caret; opens a list Design / Manufacture / Learn / Optimize /
  Control with icon, name and shortcut (Ctrl+1..5). Switching keeps document, selection, camera.
- **Ribbon (84):** tab row (24) with workspace-specific tabs; panel row (60) of **groups**.
  Each group: a row of 32 px icon buttons (icon 20, label 11 px under, max 2 lines) and a
  group label in 10 px caps at the bottom with ▾, which opens the full command list of that
  group (including commands not pinned to the ribbon). A group's primary command may be a
  48 px "large" button. **Contextual tabs** (Simulation, Sketch, Wizard) replace the normal
  tabs while active and end with a green FINISH button, as Fusion's simulation environment
  does.
- **Browser (264, min 200, Ctrl+Shift+B):** the tree (§3.1). 24 px header with title and ⋯.
  Optional lower section with a splitter (Manufacture: Issues list; Control: Positions).
- **Viewport (flex):** WebGL scene. ViewCube top-right (96 px; faces, edges and corners
  clickable; Home icon at its top-left; drag to orbit). Nav bar bottom-centre (32 px, floating,
  1 px border): Orbit, Pan, Zoom, Fit, Look at, Display style ▾ (shaded / shaded+edges / wire /
  X-ray), Section ▾, Visibility ▾ (stock, fixtures, keep-outs, toolpaths, tool, holder,
  machine, camera frustum, sensors), Grid ▾. Overlays: legend (bottom-left), PiPs (top-left,
  stacked), position readout (bottom-left, Control only), selection info (bottom-right).
- **Inspector (320, min 280, Ctrl+Shift+I):** properties of the selection, or the open command
  dialog docked. Fusion floats its dialogs; Studio docks them here by default (one place to
  look) and allows undocking to a floating 360 px panel.
- **Bottom dock (200 default):** 28 px tab strip; tabs vary per workspace; double-click a tab
  maximises; Ctrl+J toggles. Collapsed shows only the strip.
- **Status bar (22):** server link dot, machine state word (Idle / Run / Hold / Alarm / Door /
  Sim), active WCS, live X Y Z (mono), feed and override %, mic level, calibration in use,
  units toggle (mm / in), right-aligned hint line for the focused control or hovered item.
  Every cell is a button that opens its panel.

### 1.2 Dark theme tokens

```
--bg-0   #16181d   title bar, behind the scene
--bg-1   #1d2026   panels (browser, inspector, dock, ribbon)
--bg-2   #252932   inputs, hovered rows
--bg-3   #2e333d   pressed, selected-but-unfocused
--line   #353a45   1 px borders and splitters (splitter hit area 6 px)
--text   #d7dae0   primary    --text-2 #9aa1ad secondary    --text-3 #6b7280 disabled/hint
--accent #3d8bfd   selection, focus ring, active tab underline      --accent-bg #1f3a5f selected row
--ok #3fb950   --warn #e3a008   --err #f85149   --info #58a6ff
--stop #d92d2d     STOP only; nothing else uses this red
--x #e5534b  --y #57ab5a  --z #539bf5   axis letters, gizmo, ViewCube edge tint
scene: background gradient #2b2f36 → #1f2227; grid #3a3f49 major / #30343c minor;
  stock #b9a27c at 85 %; part #8f99a8; fixtures #7c6fd6 at 60 %; keep-outs hatched #f85149 at 25 %
```
Toolpath colours, default "Move type" mode, matching Fusion so users read them without a legend:
cutting feed blue `#3d7bfd`, rapid yellow `#e8c547`, lead-in/out green `#3fb950`, ramp and
plunge red `#f85149`, stay-down / no-engagement linking orange `#f0883e`.

Type: system UI font (SF Pro / Segoe UI, Inter fallback). Scale: 10 group labels (caps) · 11
labels · 12 body and controls · 13 section headers (600) · 15 dialog titles (600). Numbers in
mono (SF Mono / Cascadia / JetBrains Mono) 12 px, tabular, right-aligned, units in `--text-2`.
Spacing: 4 px base; panel padding 8; rows 24; tree rows 20. Radii: controls 3, floating panels
4, docked panels 0. Shadow only on floating things: `0 4px 16px #0008`. Motion 80–120 ms,
opacity/translate only; never animate data.

### 1.3 Icons

20 px grid, 1.5 px stroke, square caps, monochrome `--text` with one accent-filled part for the
active element (the tool tip in a feature icon). Every ribbon command has icon AND label
("compact ribbon" preference may hide labels). Feature icons are small isometric pictograms of
the result (pocket = block with recessed floor, profile = outline with tool outside, face =
block with top skimmed), the same idea as Fusion's strategy icons. Base set from one library
(Lucide or Phosphor); draw the 30–40 CAM/measurement pictograms by hand on the same grid. No
emoji in the product.

## 2. Workspaces

Common to all: STOP, machine switcher, status bar, command palette, marking menu, undo.

### 2.1 Design (light CAD)

Ribbon tabs **Solid · Sketch · Inspect**.
- Solid: CREATE (New sketch, Extrude, Cut, Hole, Text, Import ▾ SVG / DXF / STEP / STL),
  MODIFY (Fillet, Chamfer, Offset face, Move/Copy, Delete), CONSTRUCT (Plane, Axis, Point),
  INSPECT (Measure, Section), INSERT (Reference image, Coupon from library).
- Sketch (contextual while editing): CREATE (Line, Rectangle, Circle, Arc, Slot, Polygon,
  Text, Spline), MODIFY (Trim, Offset, Fillet, Mirror, Pattern), CONSTRAINTS (Coincident,
  Horizontal/Vertical, Parallel, Equal, Tangent, Fix), DIMENSION, FINISH SKETCH.

Browser: Document → Units, Named views, Origin, Sketches, Bodies, **Regions** (2.5D faces and
areas recognised for CAM), Parameters. Inspector: selected entity; dimensions are steppers that
accept expressions (`=width/2`). Viewport: sketch grid, constraint glyphs, dimensions editable in
place (double-click). Bottom dock: **Timeline** (Fusion-style history chips; drag the end marker
to roll back), Console.
Flow (nameplate): Import ▸ SVG → file → placement preview with scale stepper and units → Text
(font picker, size stepper) → regions recognised automatically → Ctrl+2 to Manufacture.

### 2.2 Manufacture (the core)

Ribbon tabs **Milling · Drilling · Inspect · Utilities** (Turning and Additive appear only when
the selected machine can do them).

Milling groups (★ = large button):
- SETUP: ★New setup, Edit setup, Fixtures, Keep-outs, Zero from probe.
- FEATURES: Pocket, Profile, Slot, Face, Hole, Engrave, V-carve, Chamfer, Thread mill (later);
  ▾ list adds **Recognize features** (SolidWorks-CAM-style automatic recognition from Design
  regions: one click creates a feature node for every pocket, hole and profile found, each with
  default intent, then the user edits intent).
- SOLVE: ★Solve (Fusion's Generate), Solve all, Re-solve stale, Lock solution.
- SIMULATE: ★Simulate, Simulate with machine, Compare to measured.
- OUTPUT: NC program / post, Setup sheet, ★Send to Control.
- MANAGE: Tool library, Material library, Machine profile (opens Learn), Templates.
- SELECT: Same type, By tool, Stale items.

Browser tree:
```
▾ CAM Root (mm)                                             ⋯
  ▾ Setup1 · Shapeoko 4 XL · 6061 120×80×12                  ✓
      Stock      box, +0.5 sides, +1 top
      WCS        top, stock front-left, Z at stock top
      Fixtures   2 toe clamps
      Keep-outs  front 30 %
    ▾ Pocket1 · ±0.02 walls · Ra 1.6 · balanced              ✓  4:12  ◐82
        Rough   T2 6 mm 2FL · adaptive                       ✓
        Finish  T2 · spring pass                             ▲  deflection 18 of 20 µm
    ▸ Profile1 · ±0.1 · any finish · fastest                 ⟳  stale
    ▸ Hole1–4 · Ø6 H7                                        ◆  needs a reamer not in library
  ▾ NC Programs
      NCProgram1 → grbl-shapeoko · Setup1
```
Features are the user's objects; operations under them are solver output (read-only; right-click
▸ Override… turns a field into a user pin, shown with a pin glyph). Each feature row shows
predicted time and a confidence ring. Drag to reorder; the solver respects order. Suppressed
items use Fusion's horizontal-line icon, strike-through label at 50 % text.

Inspector with a feature selected (no dialog): Intent summary; Solved summary (tool, rpm, feed
range, stepdown, passes); Predictions (time, worst wall error vs tolerance, finish, tool wear,
risk), each with a confidence badge; buttons Edit (Enter), Explain (X), Simulate.

**Setup dialog** (Fusion's Setup / Stock / Post Process tabs, plus Fixtures):
1. *Setup*: Machine (picker of fleet machines, shows envelope and profile age), Operation type
   segmented [Milling | Turning | Additive] (incapable ones disabled with reason), WCS
   orientation segmented [Model | Select Z & X | Stock box], Origin via a clickable 3×3×3
   stock-box point diagram (Fusion's "Stock box point"), Model bodies as selection chips
   ("2 bodies ✕").
2. *Stock*: mode segmented [Relative box | Fixed box | From solid | Cylinder]; offsets as
   steppers (Sides, Top, Bottom); Material (searchable picker; badge measured/assumed);
   "Measure stock" (calipers entry or probe cycle).
3. *Fixtures*: clamps and vises from the fixtures library, placed by dragging in the viewport
   with snap to stock edges; keep-out boxes; clearance stepper; "Check with camera"
   (clampvision).
4. *Post*: program name/number, comment, WCS offset (G54…), post processor picker, output
   folder (persisted, a known Fusion annoyance).
Footer: Cancel (Esc) · OK (Enter).

**Feature dialog** (intent, not feeds). Same frame as Fusion's operation dialog so the habit
transfers; tabs map:

| Fusion tab | Studio tab | Contents |
|---|---|---|
| Geometry | **Feature** | selection chips (faces / edges / sketch regions), feature type, depth from model or stepper, stock contours, rest machining, orientation |
| (none) | **Intent** | tolerance, finish, priority, tool choice, limits |
| Tool + Passes | **Solution** | solver output, read-only, every field pinnable |
| Heights | **Heights** | clearance, retract, top, bottom, each "from" picker + offset, as Fusion |
| Linking | **Linking** | retract policy, ramp type, lead-in/out; solver defaults; under "Advanced" |

Intent tab (property grid, label column 112 px):
- **Tolerance**: rows per surface class: Walls ± stepper (0.005–1 mm, scrub), Floors ±,
  Position ±. Preset chips [Rough ±0.2] [General ±0.1] [Fit ±0.02] [Precision ±0.01]. Picking a
  face in the viewport while the field is focused adds a row ("Wall 3 ±0.01").
- **Finish**: segmented [Any | Machined | Smooth | Fine] with Ra under each (6.3 / 3.2 / 1.6 /
  0.8 µm), and "Show sample" (photo of the Learn finish coupon if one exists).
- **Priority**: segmented [Fastest | Balanced | Safest]; "Custom…" opens a triangle (Time ·
  Accuracy · Tool life) with the current point and the Optimize frontier drawn on it.
- **Tools**: chips [Auto (library)] [Loaded now] [Pick…]; default Loaded now when connected.
- **Limits** (optional): max time, max tool wear, max spindle rpm, no climb, etc.
- **Live footer** (updates 200 ms after an edit): predicted time · worst error vs tolerance as a
  bar · finish · risk · confidence. Infeasible → red inline message with actions, e.g. "Cannot
  hold ±0.01 on Wall 3 with available tools: best ±0.018 (deflection). [Relax to ±0.02]
  [Add tool…] [Measure stiffness Y →]".

Solution tab: tool card (picture, Ø, flutes, stickout, "why this tool"), pass table (Rough /
Semi / Finish × stepdown, engagement, rpm, feed min–max, ramp). Each cell has a pin; pinned cells
are user overrides, the solver solves around them, the footer shows the cost ("pinned 18 000 rpm:
+40 s, chatter risk up").

**Explain** (dock tab; key X; also a collapsed section in the inspector). Strip chart along
toolpath time for the selected feature or op:
- Row 1: **binding constraint** per segment: deflection `#c678dd`, chatter `#e5534b`, spindle
  power `#e3a008`, machine feed/accel `#58a6ff`, tool life `#3fb950`, tolerance budget
  `#d7dae0`, user pin `#9aa1ad`.
- Row 2: feed actually planned, with each limit as a line.
- Row 3: predicted wall error vs the tolerance band.
- Row 4: predicted sound (tooth-pass and chatter lines).
Hover a segment → viewport highlights it; tooltip: "Seg 214–260 · 1180 mm/min · bound by
deflection 17.6 of 20 µm · stiffness Y 75 N/mm (fitted 12-17, ±12 %) · next limit chatter at
1420". Click → inspector shows "What would relax it": raise tolerance, shorter stickout, other
tool, measure the weak quantity (Learn link).

Viewport colour modes (segmented switch on top of the legend, bottom-left): Move type (default)
· Binding · Feed (gradient) · Predicted error · Confidence · Chatter risk · Operation. Legend rows
show swatch, name, time share and length (PrusaSlicer/Orca legend pattern); clicking a row hides
that class.

**Simulation** (contextual environment as in Fusion; ribbon becomes SIMULATION: DISPLAY (tool,
holder, toolpath, stock, machine), STOCK (colour by material / operation / deviation from
model), INSPECT (measure, section, shortest distance stock↔model), INFO (Issues, NC code),
FINISH):
- Player row (32 px, bottom dock "Simulation" tab, opens automatically): start · previous op ·
  previous move · play/pause · next move · next op · end (Fusion's eight controls); speed
  stepper with presets 0.25× / **1× real time** / 4× / 16× / 64× / max (Fusion users ask for
  real-time); time `01:12.4 / 04:12.0`; loop toggle.
- Timeline (48 px): operation blocks with names; issue marks: red = error (collision, gouge,
  keep-out breach), orange = warning (tolerance at risk, chatter risk, low-confidence region);
  hover = tooltip, click = jump, wheel = zoom. Thin tracks under it: binding colour per segment,
  predicted sound level.
- Issues list (browser lower section): time, type, pair ("holder vs clamp 2"), op; click jumps.
  Settings: stop on error, hide warnings.
- Scrub: Alt+drag in the viewport (Fusion scrubs on plain drag; Studio keeps drag = orbit).

Flow (aluminium pocket): New setup → machine, 6061, box +0.5 → OK → select pocket region →
Pocket → Intent ±0.02 walls, Smooth, Balanced → footer 4:12, worst wall 14 µm, ◐82 → OK (solves)
→ ▲ on Finish → X: finish pass bound by deflection → Simulate → no issues → Send to Control
(opens Control with the job loaded, gate chain at "Simulated ✓").

### 2.3 Learn

Ribbon tab **Learn**: TESTS (★Guided calibration, Test library, Custom test), PROFILE (Machine
profile, Compare profiles, History), EQUIPMENT (Instruments, Calibrate camera, Mic check).
Browser: profile tree: Kinematics (lost motion ✓ 132 µm, repeatability ✓), Stiffness (X ✓,
Y ◐, Z ✕ unmeasured), Spindle map ◐, Chatter map ✓ (6 speeds, 1 tool), Force per chip ✕,
Accuracy ✓. Unmeasured leaves end with a "Measure" link. Inspector: value, uncertainty, the
sessions it rests on (links to recordings), who depends on it ("used by 3 features in 2 docs").

**Wizard** (contextual; left step rail, content centre, fixed 48 px footer with Back / Next and
the reason Next is disabled; browser hidden; dock shows Console + Sound):
1. *Choose test*: cards with what it measures, time, equipment icons, and value ("reduces
   wall-error uncertainty on 3 features by ~40 %", from Optimize).
2. *Equipment*: rows with picture, "I have it" check, alternatives ("no dial indicator: camera +
   printed scale, lower confidence"). Next needs the required items.
3. *Setup*: split view: the twin with the instrument placed (dial along X, mic position, scrap
   plate clamped) and numbered instructions with photos, each ticked; camera PiP with an overlay
   of where the instrument should be; "Check with camera".
4. *Simulate*: test program in the twin at 4×; envelope and keep-outs drawn; refusals shown in
   the refusal banner with the kernel's text.
5. *Run*: approval card: motion summary (box, max feed, spindle on/off, duration), kernel
   checklist (homed, front keep-out, watchdog, router switch), **hold-to-confirm** "Run on
   machine". During the run: progress, live readings plot, Hold (Space), STOP.
6. *Results*: value ± uncertainty, plot, comparison with previous value and with the simulator's
   prediction; Accept into profile / Discard / Repeat. Accept shows the profile diff and which
   predictions moved ("Pocket1 worst wall 14 → 11 µm, ◐82 → ◐93").

### 2.4 Optimize

Ribbon tab **Optimize**: STUDY (★New sweep, From feature, From test), SPACE (Variables, Ranges,
Constraints), RUN (Run, Stop, Resume), RESULT (Apply chosen, Export report).
Browser: studies → variables, objectives, constraints, result sets.
Centre (viewport becomes a split, chart left, 3D right): **frontier chart**: X predicted time,
Y predicted worst error (axis pair chosen by segmented switch; tool wear as point colour).
Header: "4 812 combinations tried in the fitted model · 61 on the frontier". Evaluated points
grey, frontier joined, infeasible hollow red, chosen = blue ring; hover = parameters and binding
constraints; click = preview in 3D and Explain.
Inspector: chosen point and **why** (one paragraph from the binding constraints), named
alternatives (fastest within tolerance, most robust), and the card **"The one test that would most
reduce uncertainty"** with Learn link and expected effect ("wall error ±31 % → ±12 %").
Dock: runs table (sortable grid), log.

### 2.5 Control

Ribbon tab **Control**: CONNECTION (Connect, ★Home, Unlock, Re-arm), ZERO (Zero XY, Zero Z,
Z below by…, Probe ▾ BitSetter / corner / Z plate, Restore last), POSITIONS (Save, Go to,
Manage), JOB (Load, ★Air cut, ★Real cut, Resume at line), SENSORS (Camera, Sound, Instruments,
Mark), VIEW (Follow machine, Tool view).

Viewport = the live twin following the machine (planner-predicted between status reports),
stock and toolpath with progress drawn on it. Inspector = control panel, 24 px collapsible
section headers, state persisted:
1. *Machine*: state word (16 px), homed/limits, work zero, alarm reason with fix buttons.
2. *Jog*: mode segmented [Continuous | Step | Go to]; step chips [0.01 0.1 1 10 50] mm; feed
   chips [300 1000 3000] mm/min; XY pad (3×3 grid of 40 px buttons, centre = go to work XY 0)
   and a Z column (Z+, Z−, Z safe). Go to: X Y Z steppers, [Machine | Work] segmented, Preview
   (draws the planned move in the twin), Go.
3. *Positions*: list (name, coords, Go, ⋯); "Save current".
4. *Run*: job card (name, tool, est. time, predicted risk) and the **gate chain** as a
   horizontal stepper: Simulated ✓ → Air cut ✓ (Z +N mm) → Real cut (hold-to-confirm; router
   switch checked by the kernel). A gate opens only when the previous one is done for this
   job + zero + tool; changing any of them resets it. Feed override stepper 10–100 % (down only,
   as the twin's policy) with chips [50 75 100]. Hold / Resume (Space), Abort, M0 continue.
5. *Live*: spindle rpm (measured from sound vs commanded), chatter indicator, predicted vs
   measured position error.
Dock tabs: Console (sender log, filter, MDI line with history), Sound (level, spectrogram with
predicted tooth-pass and chatter lines), Camera (full view), Recording (session markers, re-run
analysis). Overlays: camera and sound PiPs (320×180, draggable, dockable), position readout
(machine/work toggle), refusal banner (top centre, red, role=alert, stays until resolved).
Disabled buttons give the missing gate in their tooltip; kernel refusals are shown verbatim;
agent motion requests arrive as an "Approval requested" toast with Approve (hold) / Deny.

## 3. Component inventory

Every component: keyboard reachable (Tab order; arrows inside groups; Enter/Space activate; Esc
closes), 2 px `--accent` focus ring, ARIA role, edits go through the undo stack. **No native
`<select>`, no native range input, no `alert`/`confirm`.**

1. **Icon button** (24 / 32 / 48): icon, optional label; tooltip after 500 ms with name,
   shortcut and one line; extended tooltip after 1.5 s may show an illustration (Fusion's
   extended tooltips). States: hover, pressed, toggled (`aria-pressed`), disabled with the
   reason in the tooltip.
2. **Segmented control**: 2–5 options, 24 px, equal widths, `role=radiogroup`.
3. **Stepper with units**: mono field, unit suffix, ▲▼ on hover; ↑/↓ ±step, Shift ×10, Alt ÷10;
   **scrub** by dragging the label; accepts expressions (`6.35`, `1/4in`, `=d/2`); invalid →
   red border + message; out of range → clamp + hint. Shows document units, stores SI.
4. **Searchable picker** (the select replacement): shows value + caret; 320 px popover, search
   focused, grouped list, recents on top, rich rows (icon, name, secondary, badge), "Manage…"
   footer (e.g. Tool library).
5. **Chip group**: single/multi-select chips 22 px; removable selection chips ("Face 3 ✕").
6. **Tree**: virtualised, 20 px rows, indent 14, ←/→ expand, Shift/Ctrl multi-select,
   type-ahead, drag reorder, status-icon column, right metric column, context menu, F2 rename,
   Delete with undo.
7. **Context menu**: icons, right-aligned shortcuts, separators, submenus; right-click or
   Shift+F10.
8. **Property grid**: label 112 px / value; section headers 24 px; rows 24 px;
   modified-from-default dot; pin toggle for solver overrides; per-row reset.
9. **Command dialog with tabs**: docked or floating; title with help (?) and close; icon tab
   row; OK / Cancel footer; live viewport preview while open; Enter OK, Esc Cancel (idle).
10. **Modal**: destructive or blocking choices only; focus trapped; never covers STOP.
11. **Hold-to-confirm**: fills over 1.0 s; release cancels; keyboard hold Enter; used for every
    start of real motion.
12. **Toast + notification centre**: bottom-right, 320 px; info auto-dismiss 6 s; warnings and
    errors sticky; history behind a bell in the status bar.
13. **Progress**: inline bar in tree rows (solving), bar in dock tab, status-bar spinner with
    text; never a full-screen spinner.
14. **Radial marking menu**: right-click in the viewport; 8 slots + context list under it, as
    Fusion: N Repeat last, NE Simulate, E Solve, SE Explain, S Feature ▸ (Pocket, Profile,
    Hole, Face, Slot, Engrave, Chamfer, V-carve), SW Delete, W Undo, NW Redo; flick gestures
    work without waiting. Control: Go to here, Zero XY here, Save position, Jog Z to here,
    Measure here.
15. **Command palette** (S as in Fusion, and Ctrl/Cmd+K): fuzzy search over commands, settings,
    tree items and help; shows shortcut and command id; Enter runs; favourites pin to a personal
    toolbar.
16. **Charts**: strip chart (Explain), frontier scatter, spectrogram, live plot; one shared
    axis/legend/crosshair component; values in mono.
17. **Confidence badge** (§5) and **status icons** (below).
18. **Player + timeline**: Manufacture simulation, Control recording playback; Design history uses
    the chip variant.
19. **PiP pane**: draggable, resizable, dockable media pane (camera, sound, tool view).
20. **Splitter + dock tab strip** with persistence.

Status icons (Fusion's set, so CAM users read them at once): green tick valid · orange recycle
stale · orange triangle warning · red diamond error (caret variant: a child has it) · dashed
circle queued · diamond generating · grey padlock protected · grey pencil manually modified ·
diagonal line optional · horizontal line suppressed. Most severe wins (error > stale > warning).
Studio adds: **confidence ring** and **sensor dot** (has camera/sound recordings).

Undo/redo: one stack per document across workspaces (geometry, setups, features, intent, pins,
fixtures, saved positions). Not undoable, and labelled as such: machine motion and controller
state (they go to the session log). History list under Edit.

## 4. Keyboard map

Fusion-compatible where Fusion has a binding (S palette, sketch letters, Ctrl+Z/Y, Enter OK,
Esc cancel). User-editable in Preferences ▸ Shortcuts; every tooltip shows the current binding.

| Key | Action | Scope |
|---|---|---|
| **Esc** | **STOP (feed hold + reset) whenever the machine is moving or a run is active**; otherwise cancel command / close popover / clear selection | global; STOP always wins |
| Space | Feed hold / resume during a real run; play / pause simulation otherwise | global |
| Shift+Esc | Abort job (after hold) | Control |
| S, Ctrl/Cmd+K | Command palette | global |
| Ctrl+1 … 5 | Design, Manufacture, Learn, Optimize, Control | global |
| Ctrl+Z / Ctrl+Y, Ctrl+Shift+Z | Undo / redo | global |
| Ctrl+S / O / N | Save / open / new | global |
| F | Fit view | viewport |
| Home | Home view (iso) | viewport |
| 1 2 3 4 5 6, 0 | Top, front, right, back, left, bottom; iso | viewport |
| Ctrl+L | Look at selection | viewport |
| Middle-drag, Shift+middle-drag | Pan, orbit (Fusion mouse scheme; Preferences offers SolidWorks/Mastercam schemes) | viewport |
| Right-click | Marking menu (right-drag is not bound) | viewport |
| Alt+drag | Scrub simulation time | simulation |
| Enter / Esc | OK / Cancel | dialog |
| F2 / Delete | Rename / delete (undoable) | tree |
| Ctrl+G; Shift+S or Ctrl+Shift+G | Solve selected; solve all | Manufacture |
| Alt+S | Simulate selected | Manufacture |
| X | Explain selected | Manufacture |
| P, Shift+P, H | New pocket, profile, hole | Manufacture |
| Ctrl+E | Suppress / unsuppress | Manufacture tree |
| [ / ] | Playback speed down / up | simulation |
| , / . | Previous / next move | simulation |
| Ctrl+, / Ctrl+. | Previous / next operation | simulation |
| L R C D T O | Line, rectangle, circle, dimension, trim, offset | Sketch |
| E | Extrude | Design |
| ← → ↑ ↓ | Jog XY (hold = continuous, tap = one step) | Control, viewport focused |
| Shift+↑↓, PgUp/PgDn | Jog Z | Control |
| Alt+1 … 4 | Select jog step chip (0.01, 0.1, 1, 10 mm: the server's step cap is 10 mm XY, 5 mm Z) | Control |
| Ctrl+J | Toggle bottom dock | global |
| Ctrl+Shift+B / Ctrl+Shift+I | Toggle browser / inspector | global |
| ? | Shortcut sheet | global |

Today the twin maps Esc to STOP everywhere (tools/twin/js/keys.js). This keeps that while
motion is possible and frees Esc for cancel only when nothing can move. Jamie decides (§7).

## 5. What Studio adds beyond those tools, and where it lives

1. **Intent fields** instead of feeds: Feature dialog ▸ Intent (§2.2). Feeds appear only as solver
   output, pinnable.
2. **Confidence badge** on every prediction: ring + percentage + word (Measured · Fitted ·
   Extrapolated · Assumed). ≥ 90 % `--ok`, 60–90 % `--warn`, < 60 % `--err`, Assumed grey
   dashed. Hover: evidence chain ("stiffness Y 75 N/mm ±12 %, session 2026-12-17 #3, 41
   points"); click: that quantity in Learn. Shown in inspector predictions, tree metric column,
   Explain tooltips, Optimize point opacity, setup sheet.
3. **"Measure this" links** wherever a prediction rests on a weak or unmeasured quantity:
   "Measure stiffness Y (12 min, dial indicator) →" opens the wizard at that test and returns to
   the same feature after Accept.
4. **Explain**: binding constraint per segment (§2.2). Fusion reports results (warnings,
   collisions), never which limit set the feed.
5. **Live sound and vision**: Sound tab / PiP with predicted tooth-pass and chatter lines;
   camera PiP with clamp and instrument overlays; recorded every session; sensor dot in the tree.
6. **Predicted vs measured**: after a real run, Results overlays measured sizes (calipers or
   probe) on predictions and offers a refit.
7. **Fleet**: title-bar machine switcher; each setup bound to a machine; switching machine
   re-solves with that profile and shows the diff.
8. **Agent parity**: every command has a stable id (`studio.manufacture.solve`) shown in the
   palette, the same verb in HTTP / MCP / CLI; agent actions are tagged in the Console; real
   motion requested by an agent arrives as an approval toast.

## 6. Build order for the UI agent

Each step ends with screenshots on disk checked against this file before the next.
1. **Tokens + frame**: dark tokens, title bar with STOP and machine switcher, workspace
   switcher, ribbon shell (tabs, groups, icon buttons with tooltips), browser / inspector / dock /
   status regions with splitters and persistence. Move the existing twin scene into the
   viewport. Remove the mobile breakpoints.
2. **Core components**: icon button, segmented, stepper (units, scrub, expressions), searchable
   picker, chip group, property grid, context menu, toast, modal, hold-to-confirm. Replace every
   native select and range input in the twin. Keyboard and focus tests per component.
3. **Control workspace** (most logic exists in machine_tab, jog, cut_tab, pane_*): inspector
   sections, jog pad, positions, gate chain, Space/Esc rules, Console / Sound / Camera dock
   tabs, status-bar cells. The live tool becomes professional first.
4. **ViewCube, nav bar, standard views, marking menu, command palette, shortcut sheet.**
5. **Manufacture tree + Setup dialog** (stock, WCS, fixtures, post) over cam/ and fixtures.py;
   status icons.
6. **Feature dialog: Feature / Intent / Solution / Heights / Linking** over feedsched +
   machine_model; live prediction footer with confidence badges.
7. **Simulation environment**: player, timeline with op blocks and issue marks, Issues list,
   colour modes and legend.
8. **Explain** strip chart and Binding colour mode.
9. **Learn wizard** over suites / program / executor; profile tree.
10. **Optimize** frontier chart and report.
11. **Design** light CAD (import SVG/DXF, sketch, text, regions) with history timeline.
12. Setup sheet, NC program output, Recognize features, light theme.

## 7. Decisions that are Jamie's

Decided by Jamie, 2026-12-20:
- **Theme: light first.** Light is the default that ships and is screenshotted; dark stays as a
  token swap (`data-theme="dark"`, same tokens) selectable in preferences.
- **Dialogs: docked in the inspector by default**, and floating (Fusion-style) is built too,
  switchable per user preference.
- **Space = pause**: feed hold during a real run; play / pause in simulation and previews.
- **Esc = STOP only while the machine can move or a run is active**; otherwise cancel command /
  close popover / clear selection.

Still open:
- Intent preset values (tolerance steps, finish names and Ra numbers).
